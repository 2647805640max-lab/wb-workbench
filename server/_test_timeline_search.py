# -*- coding: utf-8 -*-
"""混合检索验收：同一批真实问题，纯向量 vs 混合，对比排序是否正确。

判据（可数）：
  · 「持仓怎么变」必须返回 holdings 类（纯向量时全是 news → 这就是要修的）
  · 「一万六券商理财」目标条目进入前 2
  · 新闻类问题仍返回 news
"""
import sys

sys.path.insert(0, r"<WB_ROOT>")
import vector_store as vs

CASES = [
    ("我的持仓最近怎么变化的", "holdings"),
    ("那笔一万六的券商理财是怎么回事", "holdings"),
    ("最近的新闻都在说什么", "news"),
    ("支付宝账户现在多少钱", "holdings"),
]

print("=== 纯向量（auto_kind=False, vec_weight=1.0）===")
pure_ok = 0
for q, want in CASES:
    rs = vs.search(q, k=3, kinds=None, auto_kind=False, vec_weight=1.0)
    kinds = [r["kind"] for r in rs]
    good = bool(rs) and kinds[0] == want
    pure_ok += good
    print("  %-28s want=%-8s got=%-22s %s" % (q, want, kinds, "OK" if good else "✗"))
print("  纯向量命中: %d/%d" % (pure_ok, len(CASES)))

print("\n=== 混合（auto_kind=True, vec 0.7 + kw 0.3）===")
hyb_ok = 0
for q, want in CASES:
    rs = vs.search(q, k=3)
    kinds = [r["kind"] for r in rs]
    good = bool(rs) and kinds[0] == want
    hyb_ok += good
    top = rs[0] if rs else {}
    print("  %-28s want=%-8s got=%-22s %s | [%.3f] v=%.3f kw=%.2f | %s"
          % (q, want, kinds, "OK" if good else "✗",
             top.get("score", 0), top.get("vector", 0), top.get("keyword", 0),
             (top.get("title") or top.get("text", ""))[:40].replace("\n", " ")))
print("  混合命中: %d/%d" % (hyb_ok, len(CASES)))

print("\nRESULT:", "PASS" if hyb_ok == len(CASES) and hyb_ok > pure_ok else "FAIL")
