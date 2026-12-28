# -*- coding: utf-8 -*-
"""一次性迁移（2026-12-28）：config.json 的 links.public 从旧 VPS plain-ip:8443 切到 https://example.com。

字节级替换，保留原文件的 BOM / 换行 / 其余全部内容；只打印 links 段做校验，
不打印任何 token。断言旧串恰好出现 1 次，否则不写盘。
"""
import json
from pathlib import Path

P = Path(r"<WB_ROOT>\config.json")
OLD = b'"public": "https://203.0.113.10.example.com:8443"'
NEW = b'"public": "https://example.com"'

data = P.read_bytes()
had_bom = data.startswith(b"\xef\xbb\xbf")
n = data.count(OLD)
print("bom_before=%s old_count=%d" % (had_bom, n))
if n != 1:
    raise SystemExit("expected exactly 1 old link, got %d; not writing" % n)
new_data = data.replace(OLD, NEW)
P.write_bytes(new_data)
cfg = json.loads(new_data.decode("utf-8-sig"))
links = cfg["links"]
print("bom_after=%s public=%s" % (P.read_bytes().startswith(b"\xef\xbb\xbf"), links["public"]))
print("tailnet=%s" % links["tailnet"])
