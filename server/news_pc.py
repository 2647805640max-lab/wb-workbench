# -*- coding: utf-8 -*-
"""PC 侧新闻抓取（给 agent 的 fetch_news 工具用）。

为什么在 PC 抓：手机 news 插件的数据存在手机 SQLite 里，PC 读不到；
PC 有代理和外网，直接抓同样的 RSS 源即可，**不依赖手机在线**。
源列表取自 APK dex 里内置的 RSS 列表（2026-12-02 抄录）。

注意：本模块只抓取、**不做摘要**。llama-server 是 -np 1 单槽，
工具内部再调模型会和 agent 的流式请求死锁；摘要由 agent 的模型自己做。
"""
import re
import urllib.request
import xml.etree.ElementTree as ET

PROXY = "http://127.0.0.1:7890"

FEEDS = [
    ("华尔街见闻", "https://dedicated.wallstreetcn.com/rss.xml"),
    ("界面新闻", "https://a.jiemian.com/index.php?m=article&a=rss"),
    ("36氪", "https://36kr.com/feed"),
    ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/simp/rss.xml"),
    ("联合早报-中国", "https://plink.anyfeeder.com/zaobao/realtime/china"),
    ("纽约时报中文", "https://cn.nytimes.com/rss/"),
]


def _opener(use_proxy=True):
    if use_proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url, timeout=20):
    """先走代理，失败再直连。返回 (bytes, via) 或 (None, None)。"""
    for use_proxy in (True, False):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (compatible; wb-news/1.0)"})
            raw = _opener(use_proxy).open(req, timeout=timeout).read()
            if raw:
                return raw, use_proxy
        except Exception:
            continue
    return None, None


def parse_rss(raw):
    """解析 RSS/Atom，返回 [{title, link, desc, pub}]。"""
    items = []
    try:
        root = ET.fromstring(raw)
    except Exception:
        # 有些源不是合法 XML，用正则兜底抓 <item>...<title>
        text = raw.decode("utf-8", "replace")
        for m in re.finditer(r"<item[^>]*>(.*?)</item>", text, re.S):
            blob = m.group(1)
            t = re.search(r"<title[^>]*>(.*?)</title>", blob, re.S)
            l = re.search(r"<link[^>]*>(.*?)</link>", blob, re.S)
            if t:
                title = re.sub(r"<!\[CDATA\[|\]\]>", "", t.group(1)).strip()
                if title:
                    items.append({"title": title,
                                  "link": (l.group(1).strip() if l else ""),
                                  "desc": "", "pub": ""})
        return items

    for it in root.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        title = link = desc = pub = ""
        for ch in it:
            tag = ch.tag.split("}")[-1]
            if tag == "title":
                title = (ch.text or "").strip()
            elif tag == "link":
                link = (ch.text or ch.get("href") or "").strip()
            elif tag in ("description", "summary", "content"):
                desc = re.sub(r"<[^>]+>", "", ch.text or "").strip()
            elif tag in ("pubDate", "published", "updated"):
                pub = (ch.text or "").strip()
        if title:
            items.append({"title": title, "link": link, "desc": desc[:200], "pub": pub})
    return items


def fetch_headlines(max_items=12, only=None):
    """抓所有源，按源轮流取（保证多样性），返回前 max_items 条。"""
    per_source = []
    for name, url in FEEDS:
        if only and name not in only:
            continue
        raw, _via = _get(url)
        if not raw:
            continue
        items = parse_rss(raw)
        for it in items:
            it["source"] = name
        if items:
            per_source.append(items)

    # 轮流取，避免某一个源霸占
    out = []
    idx = 0
    while len(out) < max_items:
        added = False
        for items in per_source:
            if idx < len(items):
                out.append(items[idx])
                added = True
                if len(out) >= max_items:
                    break
        if not added:
            break
        idx += 1
    return out
