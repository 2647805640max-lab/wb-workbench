# -*- coding: utf-8 -*-
"""通过 HTTP 测 /api/agent/stream（端到端，含会话落库）。"""
import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8210"
TOKEN = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]
H = {"Content-Type": "application/json", "X-WB-Token": TOKEN}


def call(path, method="GET", body=None, timeout=120):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=H, method=method)
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))


def run(question, sid=None, max_rounds=4):
    print("=" * 70)
    print("提问：%s" % question)
    if sid:
        print("会话：%s" % sid)
    print("-" * 70)
    body = json.dumps({"messages": [{"role": "user", "content": question}],
                       "session_id": sid, "max_rounds": max_rounds}).encode("utf-8")
    req = urllib.request.Request(BASE + "/api/agent/stream", data=body, headers=H, method="POST")
    answer = ""
    tools = []
    with urllib.request.urlopen(req, timeout=400) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data: "):
                continue
            try:
                ev = json.loads(line[6:])
            except Exception:
                continue
            t = ev.get("type")
            if t == "status":
                print("  · %s" % ev["text"])
            elif t == "tool_call":
                print("  → %s %s" % (ev["name"], json.dumps(ev["args"], ensure_ascii=False)[:110]))
            elif t == "tool_result":
                print("  ← %s ok=%s %d字 %dms | %s"
                      % (ev["name"], ev["ok"], ev["chars"], ev["ms"], ev["preview"][:90]))
                tools.append(ev["name"])
            elif t == "delta":
                answer += ev["text"]
            elif t == "done":
                print("  ✓ %d 轮 / %d 次工具 / %.1fs" % (ev["rounds"], len(tools), ev["seconds"]))
            elif t == "error":
                print("  ✗ %s" % ev["message"])
    print("-" * 70)
    print("回答：%s" % (answer[:500] or "（空）"))
    return answer, tools


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "我的无交易带上下限是多少？"
    run(q)
