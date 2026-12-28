# -*- coding: utf-8 -*-
"""验证：PC 自己抓新闻 + 用 35B 做摘要聚合，可行性与耗时。

为什么在 PC 侧做（不依赖手机）：
  news 插件的数据在手机的 SQLite 里，PC 读不到；但 PC 有代理和外网，
  可以直接抓同样的 RSS 源（源列表从 APK dex 里抄的），
  这样「新闻聚合」这件事就完全不依赖手机是否在线。
"""
import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

PROXY = "http://127.0.0.1:7890"
FEEDS = [
    ("华尔街见闻", "https://dedicated.wallstreetcn.com/rss.xml"),
    ("36氪", "https://36kr.com/feed"),
    ("界面新闻", "https://a.jiemian.com/index.php?m=article&a=rss"),
]

CFG = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))
TOK = CFG["auth"]["token"]
API = "http://127.0.0.1:8210"


def opener(use_proxy=True):
    if use_proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url, timeout=20):
    for use_proxy in (True, False):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (compatible; wb-news/1.0)"})
            raw = opener(use_proxy).open(req, timeout=timeout).read()
            return raw.decode("utf-8", "replace"), use_proxy
        except Exception:
            continue
    return None, None


def parse_rss(xml):
    items = []
    try:
        root = ET.fromstring(xml)
    except Exception:
        return items
    for it in root.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        title = ""
        link = ""
        desc = ""
        pub = ""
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


def chat(messages, max_tokens=1200, timeout=600):
    body = json.dumps({"messages": messages, "max_tokens": max_tokens,
                       "temperature": 0.3}).encode("utf-8")
    req = urllib.request.Request(API + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json",
                                          "X-WB-Token": TOK}, method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode("utf-8"))
    return j.get("text") or "", time.time() - t0


def main():
    print("=== 1) PC 抓 RSS ===")
    all_items = []
    for name, url in FEEDS:
        t0 = time.time()
        xml, via = fetch(url)
        dt = time.time() - t0
        if xml is None:
            print("  %-10s ✗ 抓取失败" % name)
            continue
        items = parse_rss(xml)
        print("  %-10s ✓ %d 条 / %.1fs / %s" % (name, len(items), dt,
                                                "走代理" if via else "直连"))
        for it in items[:6]:
            it["source"] = name
            all_items.append(it)

    print("  合计 %d 条（取前 12 条喂模型）" % len(all_items))
    if not all_items:
        print("✗ 一条都没抓到，无法继续")
        return 1

    pick = all_items[:12]
    lines = []
    for i, it in enumerate(pick, 1):
        lines.append("%d. [%s] %s%s" % (i, it["source"], it["title"],
                                        (" — " + it["desc"][:80]) if it["desc"] else ""))
    feed_text = "\n".join(lines)
    print()
    print("=== 2) 喂给 Qwen3.6 做聚合摘要 ===")
    prompt = (
        "下面是今天从几个财经媒体抓到的新闻标题。请做聚合摘要：\n"
        "1. 先给一句总览（今天财经媒体的主要关注点是什么）\n"
        "2. 再按主题聚类，每个主题 1-2 句话，注明来自哪条\n"
        "3. 只依据下面标题里出现的信息，不要补充你不知道的事实；\n"
        "   标题信息不足的，明确说「标题信息不足」\n\n" + feed_text)
    ans, dt = chat([{"role": "user", "content": prompt}])
    print("  耗时 %.1fs，输出 %d 字" % (dt, len(ans)))
    print("-" * 70)
    print(ans[:1400])
    print("-" * 70)

    out = r"<WB_ROOT>\state\news_digest_test.json"
    open(out, "w", encoding="utf-8").write(json.dumps(
        {"feeds": [f[0] for f in FEEDS], "items": len(all_items),
         "picked": len(pick), "seconds": round(dt, 1), "answer": ans},
        ensure_ascii=False, indent=2))
    print("已存:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
