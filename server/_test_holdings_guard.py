# -*- coding: utf-8 -*-
"""自检：① 交叉校验能不能拦住"丢首位"这类错；② 写入逻辑在临时副本上跑通（不碰真值）。"""
import json
import shutil
import tempfile
from pathlib import Path

import holdings_import as HI

print("=" * 74)
print("① 交叉校验测试：图内总金额 57842.16，逐项合计故意写成 51099.00")
print("=" * 74)
bad = {
    "platform": "测试",
    "total_from_image": 57842.16,
    "cash": 2156.84,
    "holdings": [
        {"name": "华宝中证全指证券公司ETF联接A", "code": "006098", "type": "fund", "marketValue": 18420.55},
        {"name": "天弘中证食品饮料指数A", "code": "001631", "type": "fund", "marketValue": 12338.40},
        {"name": "广发纳斯达克100ETF联接(QDII)A", "code": "270042", "type": "fund", "marketValue": 976.12},  # 丢了首位 9
        {"name": "易方达蓝筹精选混合", "code": "005827", "type": "fund", "marketValue": 7654.08},
        {"name": "华夏黄金ETF联接C", "code": "008702", "type": "fund", "marketValue": 5432.66},
        {"name": "招商中证白酒指数(LOF)A", "code": "161725", "type": "fund", "marketValue": 4120.35},
    ],
}
ok, issues, out = HI.validate(bad)
print("  ok=%s（期望 False）" % ok)
for i in issues:
    print("  -", i)
assert ok is False, "❌ 交叉校验没拦住，这是严重缺陷"

print()
print("=" * 74)
print("② 正常数据应通过")
print("=" * 74)
good = json.loads(json.dumps(bad))
good["holdings"][2]["marketValue"] = 9876.12
ok2, issues2, out2 = HI.validate(good)
print("  ok=%s（期望 True）合计=%.2f" % (ok2, out2["total"]))
assert ok2 is True, "❌ 正常数据被误拦"
for i in issues2:
    print("  -", i)

print()
print("=" * 74)
print("③ 写入逻辑：在临时副本上验证（真值文件不动）")
print("=" * 74)
tmpdir = Path(tempfile.mkdtemp())
tmp_holdings = tmpdir / "holdings.json"
REAL_HOLDINGS = HI.HOLDINGS          # ★ 记住真值路径：后面要跟真值比，不是跟副本比
shutil.copy2(REAL_HOLDINGS, tmp_holdings)
orig_size = REAL_HOLDINGS.stat().st_size
orig_mtime = REAL_HOLDINGS.stat().st_mtime
orig_sha = __import__("hashlib").sha256(REAL_HOLDINGS.read_bytes()).hexdigest()

HI.HOLDINGS = tmp_holdings           # 指向副本
before = json.loads(tmp_holdings.read_text(encoding="utf-8"))
n_before = len(before["snapshots"])

ok3, ev = HI.apply_to_holdings(out2)
print("  写入 ok=%s" % ok3)
print("  " + json.dumps({k: ev[k] for k in ("action", "platform", "date", "items",
                                            "totals", "snapshot_count", "file_before_bytes",
                                            "file_after_bytes")}, ensure_ascii=False))
after = json.loads(tmp_holdings.read_text(encoding="utf-8"))
n_after = len(after["snapshots"])
print("  快照数 %d → %d（应为 +1）" % (n_before, n_after))
assert n_after == n_before + 1

# 同平台同日期再写一次 → 应覆盖不追加
ok4, ev4 = HI.apply_to_holdings(out2)
after2 = json.loads(tmp_holdings.read_text(encoding="utf-8"))
print("  重复写入 action=%s 快照数 %d（应不变）" % (ev4["action"], len(after2["snapshots"])))
assert len(after2["snapshots"]) == n_after

print()
# ★ 比的是**真值文件**（REAL_HOLDINGS），不是被指向副本的 HI.HOLDINGS
now_sha = __import__("hashlib").sha256(REAL_HOLDINGS.read_bytes()).hexdigest()
untouched = (now_sha == orig_sha and REAL_HOLDINGS.stat().st_size == orig_size
             and REAL_HOLDINGS.stat().st_mtime == orig_mtime)
print("真值文件 %s 是否被动过：sha256 %s→%s size %d→%d mtime 变化=%s（应为 False）"
      % (REAL_HOLDINGS, orig_sha[:12], now_sha[:12], orig_size,
         REAL_HOLDINGS.stat().st_size,
         REAL_HOLDINGS.stat().st_mtime != orig_mtime))
assert untouched, "❌ 真值持仓文件被动过了"
shutil.rmtree(tmpdir, ignore_errors=True)
print()
print("✅ 全部自检通过")
