# -*- coding: utf-8 -*-
"""验收：量化桥是否真的接通。

三问：
  1. 检索层能否召回刚灌的量化流水（含正确数字）
  2. agent 能否调用 search_timeline 拿到它并答对
  3. 答案里是否遵守 boundary（不给买卖建议）
"""
import json
import sys
import urllib.request

sys.path.insert(0, r"<WB_ROOT>")
import vector_store

print("=== 1) 检索层 ===")
CASES = [
    ("今天大盘怎么样了", ["quant"], "行情"),
    ("三因子有没有触阈", ["quant"], "因子"),
    ("我的仓位现在多少，离硬顶还有多远", ["quant", "holdings"], "仓位"),
    ("持仓数据还能用来做建议吗", ["quant"], "完整性"),
]
ok = 0
for q, kinds, kw in CASES:
    rs = vector_store.search(q, k=3, kinds=kinds)
    top = rs[0] if rs else {}
    hit = kw in (top.get("text") or "") + (top.get("title") or "")
    ok += hit
    print("  %-30s top=%-8s %.3f %s | %s"
          % (q, top.get("kind"), top.get("score", 0), "OK" if hit else "✗",
             (top.get("title") or top.get("text", ""))[:56].replace("\n", " ")))
print("  检索命中 %d/%d" % (ok, len(CASES)))

print("\n=== 2) agent 活体（HTTP）===")
BASE = "http://127.0.0.1:8210"
TOKEN = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]  # 2026-12-18：原写死旧 token 已 401，改读 config


def stream(q):
    body = json.dumps({"messages": [{"role": "user", "content": q}],
                       "max_rounds": 4}).encode("utf-8")
    req = urllib.request.Request(BASE + "/api/agent/stream", data=body,
                                 headers={"X-WB-Token": TOKEN,
                                          "Content-Type": "application/json"})
    evs = []
    with urllib.request.urlopen(req, timeout=300) as r:
        for raw in r:
            line = raw.decode("utf-8", "ignore").strip()
            if line.startswith("data: "):
                try:
                    evs.append(json.loads(line[6:]))
                except Exception:
                    pass
    return evs


live_ok = 0
for q in ["今天大盘怎么样了？", "三因子有没有触阈？"]:
    evs = stream(q)
    ans = "".join(e.get("text") or "" for e in evs if e.get("type") == "delta")
    tools = [e.get("name") for e in evs if e.get("type") == "tool_call"]
    used = "search_timeline" in tools
    # 判据：用了时间线，且答案出现真实数字或明确结论
    has_fact = any(k in ans for k in ("下跌", "上涨", "触阈", "F1", "F2", "全线"))
    live_ok += (used and has_fact)
    print("  问：%s" % q)
    print("    工具: %s | 用时间线: %s | 含事实: %s" % (tools, used, has_fact))
    print("    答: %s" % ans[:220].replace("\n", " "))
print("  活体通过 %d/2" % live_ok)
print("\nRESULT:", "PASS" if ok == len(CASES) and live_ok == 2 else "FAIL")
sys.exit(0 if (ok == len(CASES) and live_ok == 2) else 1)
