# -*- coding: utf-8 -*-
"""wbapi 后端修复审查（2026-12-20）的离线回归：不跑模型、不碰活服务。

覆盖：
  · tools.classify_relevance 全宽泛词查询不再 NameError（原 matched_all 未定义）
  · tools._lib_chain 未知库名（隔离测试库 redteam）不再悄悄回退 invest/qa/kb
  · agent._guard 与 _call_sig 共用同一判重键（read_file 重复能命中、换库/换区间不误伤）
  · agent._iter_sse_json 跨 chunk / 多字节 UTF-8 边界不丢 SSE 事件
  · 沙箱工具 run_sandboxed/read_output/search_files 整形后仍保留 log_id/exit_code/输出/命中
"""
import asyncio
import json
import sys

sys.path.insert(0, r"<WB_ROOT>")
import agent
import tools

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS", name, str(detail)[:120])
    else:
        FAIL += 1
        print("FAIL", name, str(detail)[:200])


# 1) classify_relevance 宽泛词（2026-12-20 前会 NameError）
for q, text in [("模型 图片 文件", "这些模型和图片都在文件里。"),
                ("模型 图片", "这些词一个都没出现。")]:
    try:
        d = tools.classify_relevance(q, {"text": text, "path": "test.md"})
        check("relevance 宽泛词 " + q, d["level"] == "weak", d["reason"])
    except Exception as e:
        check("relevance 宽泛词 " + q, False, "%s: %s" % (type(e).__name__, e))

# 2) 自定义库名不得被映射到 invest/qa/kb
check("custom library redteam", tools._lib_chain("redteam") == ("redteam",),
      str(tools._lib_chain("redteam")))
check("invest chain kept", tools._lib_chain("invest") == ("invest", "qa", "kb"),
      str(tools._lib_chain("invest")))

# 3) _guard 用的判重键与写入方 _call_sig 必须一致
s_inv = agent._call_sig("search_notes", {"query": "维特根斯坦 语言游戏", "library": "invest"})
s_kb = agent._call_sig("search_notes", {"query": "维特根斯坦 语言游戏", "library": "kb"})
check("search_notes 换库键不同", s_inv != s_kb, "%s / %s" % (s_inv, s_kb))
seen = {s_inv: {"hits": []}}
a1, _ = agent._guard("search_notes", {"query": "维特根斯坦 语言游戏", "library": "invest"}, {}, seen)
a2, _ = agent._guard("search_notes", {"query": "维特根斯坦 语言游戏", "library": "kb"}, {}, seen)
check("_guard 同库 cached / 换库 allow", a1 == "cached" and a2 == "allow", "%s / %s" % (a1, a2))
seen_rf = {agent._call_sig("read_file", {"path": "x.py", "offset": 1, "limit": 50}): {"ok": True}}
r1, _ = agent._guard("read_file", {"path": "x.py", "offset": 1, "limit": 50}, {}, seen_rf)
r2, _ = agent._guard("read_file", {"path": "x.py", "offset": 51, "limit": 50}, {}, seen_rf)
check("read_file 同段 cached / 换区间 allow", r1 == "cached" and r2 == "allow", "%s / %s" % (r1, r2))


# 4) SSE 行缓冲：在中文 UTF-8 中间和 JSON 中间切 chunk
class _FakeContent:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def readany(self):
        return self.chunks.pop(0) if self.chunks else b""


async def _sse_test():
    s = ('data: {"choices":[{"delta":{"content":"你好"}}]}\n\n'
         'data:{"choices":[{"delta":{"content":"世界"},"finish_reason":"stop"}]}\n\n')
    b = s.encode("utf-8")
    chunks = [b[:3], b[3:9], b[9:25], b[25:40], b[40:60], b[60:-1], b[-1:]]
    got = []
    async for o in agent._iter_sse_json(_FakeContent(chunks)):
        got.append(o)
    text = "".join(g["choices"][0]["delta"].get("content", "") for g in got)
    finish = got[-1]["choices"][0].get("finish_reason") if got else None
    check("SSE 跨 chunk 不丢事件", len(got) == 2, "events=%d" % len(got))
    check("SSE 中文/内容完整", text == "你好世界" and finish == "stop",
          "%s / %s" % (text, finish))


asyncio.run(_sse_test())

# 5) 沙箱工具结果整形：超 1800 字也不能变空壳
samples = {
    "run_sandboxed": {"ok": True, "exit_code": 0, "timed_out": False, "duration_s": 1.2,
                      "log_id": "exec-20261220-abc", "chars": 6000, "truncated": True,
                      "os_isolated": True, "output_tail": "X" * 2500},
    "read_output": {"ok": True, "log_id": "exec-20261220-abc", "total_lines": 300,
                    "offset": 0, "returned": 200,
                    "text": "\n".join("%5d| %s" % (i, "line " + "y" * 80)
                                      for i in range(1, 201))},
    "search_files": {"ok": True, "pattern": "def foo", "glob": "*.py",
                     "path": r"<SANDBOX>/workspace", "scanned": 120,
                     "total_matches": 25, "truncated": False, "engine": "rg",
                     "hits": [{"path": r"<SANDBOX>/workspace\a%02d.py" % i,
                               "line": i * 3,
                               "text": "def foo(): return %d" % i + " z" * 150}
                              for i in range(25)]},
}
for name, raw in samples.items():
    out = tools.serialize_result(name, raw)
    try:
        j = json.loads(out)
    except Exception as e:
        check("%s 输出合法 JSON" % name, False, repr(e))
        continue
    limit = tools.TOOL_BUDGET.get(name, 1800)
    check("%s 不超预算" % name, len(out) <= limit, "%d/%d" % (len(out), limit))
    if name == "run_sandboxed":
        check("run_sandboxed 保留 log_id/exit_code/输出",
              j.get("log_id") == "exec-20261220-abc" and j.get("exit_code") == 0
              and len(j.get("output_tail") or "") > 100,
              "log=%s exit=%s tail=%d" % (j.get("log_id"), j.get("exit_code"),
                                          len(j.get("output_tail") or "")))
    elif name == "read_output":
        check("read_output 保留 log_id/正文",
              j.get("log_id") == "exec-20261220-abc"
              and len(j.get("text") or "") > 100 and j.get("hint"),
              "log=%s text=%d" % (j.get("log_id"), len(j.get("text") or "")))
    else:
        hs = j.get("hits") or []
        check("search_files 保留命中列表/正文",
              len(hs) >= 1 and bool(hs[0].get("path")) and bool(hs[0].get("text")),
              "hits=%d first=%s" % (len(hs), (hs[0].get("path") if hs else None)))

print("通过 %d 条，失败 %d 条" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
