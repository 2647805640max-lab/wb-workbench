# -*- coding: utf-8 -*-
"""抓网页正文（只读、不写盘）。给 wb-tools / wb-coding 共用。

设计取舍：
  · 直连优先、失败再走本机代理 7890 —— 国内站点直连更快，GitHub 等再走代理；
  · 只接受 http/https；拒绝 localhost / 内网 / 链路本地地址（防 SSRF）；
  · HTML 去掉 script/style 后按块级标签换行，再做实体解码与空白折叠；
  · 单次最多读 2MB、返回正文最多 max_chars 字，超出明确标注截断。
"""
import html as _html
import ipaddress
import re
import socket
import ssl
import urllib.parse
import urllib.request

PROXY = "http://127.0.0.1:7890"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
MAX_BYTES = 2 * 1024 * 1024


class FetchError(Exception):
    pass


def _check_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https"):
        raise FetchError("只允许 http/https：%s" % url)
    if not u.hostname:
        raise FetchError("URL 没有主机名：%s" % url)
    host = u.hostname.lower()
    if host in ("localhost", "0.0.0.0") or host.endswith(".local"):
        raise FetchError("拒绝内网地址：%s" % host)
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise FetchError("拒绝内网地址：%s" % host)
    except ValueError:
        # 域名：解析后检查（防 DNS 指向内网）
        try:
            for info in socket.getaddrinfo(host, None):
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local:
                    raise FetchError("域名解析到内网地址：%s → %s" % (host, ip))
        except FetchError:
            raise
        except Exception:
            pass
    return u


def _open(url, timeout):
    # 本机 Python 的默认证书链校验不过（实测 SSL: CERTIFICATE_VERIFY_FAILED），
    # 系统 curl 正常 → 用 certifi 的 CA 包，别关校验。
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
    last = None
    for proxy in (None, PROXY):
        handlers = [urllib.request.HTTPSHandler(context=ctx),
                    urllib.request.ProxyHandler(
                        {} if proxy is None else {"http": proxy, "https": proxy})]
        try:
            op = urllib.request.build_opener(*handlers)
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept-Encoding": "identity",
            })
            return op.open(req, timeout=timeout)
        except Exception as e:
            last = e
    raise FetchError("请求失败（直连与代理 %s 都不可用）：%s" % (PROXY, last))


def _decode(raw, charset):
    for enc in (charset, "utf-8", "gb18030", "latin-1"):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def html_to_text(html):
    """返回 (title, text)。不依赖 readability，够用且零依赖。"""
    title = ""
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    if m:
        title = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", m.group(1)))).strip()
    h = re.sub(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1>", " ", html)
    h = re.sub(r"(?is)<!--.*?-->", " ", h)
    h = re.sub(r"(?i)<br\s*/?>", "\n", h)
    h = re.sub(r"(?i)</?(p|div|li|tr|h[1-6]|section|article|ul|ol|table|pre|blockquote|header|footer)\b[^>]*>",
               "\n", h)
    t = re.sub(r"(?s)<[^>]+>", " ", h)
    t = _html.unescape(t)
    t = t.replace("\u00a0", " ")
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\n[ \t]+", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return title, t.strip()


def fetch(url="", max_chars=12000, timeout=20):
    url = (url or "").strip()
    if not url:
        return {"ok": False, "error": "url 不能为空"}
    try:
        _check_url(url)
        resp = _open(url, timeout)
        ctype = (resp.headers.get("Content-Type") or "").lower()
        charset = resp.headers.get_content_charset()
        raw = resp.read(MAX_BYTES + 1)
        truncated_bytes = len(raw) > MAX_BYTES
        raw = raw[:MAX_BYTES]
        if "text/html" in ctype or "application/xhtml" in ctype:
            title, text = html_to_text(_decode(raw, charset))
        elif "json" in ctype:
            title, text = "", _decode(raw, charset)
        else:
            title, text = "", _decode(raw, charset)
        text = text.strip()
        try:
            max_chars = max(500, min(int(max_chars or 12000), 40000))
        except Exception:
            max_chars = 12000
        truncated_chars = len(text) > max_chars
        out = {"ok": True, "url": resp.geturl(), "status": getattr(resp, "status", None),
               "content_type": ctype.split(";")[0], "title": title,
               "chars": len(text), "truncated": truncated_chars or truncated_bytes,
               "text": text[:max_chars]}
        if truncated_chars:
            out["hint"] = "正文共 %d 字，只返回前 %d 字" % (len(text), max_chars)
        if truncated_bytes:
            out["hint"] = "响应超过 2MB，已截断"
        return out
    except FetchError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(fetch(sys.argv[1] if len(sys.argv) > 1 else "https://example.com"),
                     ensure_ascii=False)[:800])
