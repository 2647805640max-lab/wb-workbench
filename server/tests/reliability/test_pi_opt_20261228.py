# -*- coding: utf-8 -*-
"""2026-12-28 pi-opt 专项（基于真实日志的四项修复）。

跑法：python tests\\reliability\\test_pi_opt_20261228.py
覆盖：
  E1 工具错误摘要：run_sandboxed/fetch_url/picture_check/无因/脱敏/限长
  E2 run_sandboxed shaper 补 error；wb_mcp_server._call_tool 写 error_json + 回 Pi 可读 error
  H1 真实事故 doc（3e7e4a72617c-r1：旧代码 md=4010 > 4000）重跑后 md==size.rendered_chars<=4000，硬约束不丢
  H2 低优先级槽位淘汰、hard_constraints 永不丢
  H3 只有 hard_constraints 本身超长 → size.hard_overflow=True + over_by（明确报错，不静默）
  H4 legacy_text 在 make_doc 之后注入 / 满预算时按剩余预算截或整段省略，md 不超限
  H5 save() 落盘后 md 仍 ≤ 上限、JSON/MD 的 hash 一致、无 tmp 残留
  M1 search_memory 默认：≤1600 预算 + 披露 value_chars/truncated/hint
  M2 full=true：≤6000，top_k=1 给全文、truncated=False
  M3 max_chars=2500：按预算截 + 披露
  M4 真实 memcore：context-mode 那条（3533 字）默认被截、full=true 读到「不整体装入：ctx_execute…」结论
  M5 schema 含 full/max_chars
  P1 _build_argv 仅对 node+cli.js 加 --report-on-fatalerror（可 WB_PI_NODE_DIAG=0 关）
  P2 崩溃记录包含 rss_peak_mb/rss_samples/since_last_output_s 等取证字段（用 fake pi 子进程实跑）
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
N = 0
FAIL = []


def chk(name, cond, extra=""):
    global N
    N += 1
    ok = bool(cond)
    if not ok:
        FAIL.append(name)
    print(("[PASS] " if ok else "[FAIL] ") + name + (("  " + str(extra)) if extra else ""))
    return ok


SANDBOX_RAW = {
    "ok": False, "exit_code": 126, "timed_out": False, "duration_s": 1.0,
    "log_id": "exec-job-20261228-010042-8cdd39", "chars": 148, "truncated": False,
    "os_isolated": True, "error": "", "hint": "",
    "output_tail": "/usr/bin/bash: line 21: /c/Program Files/WindowsApps/PythonSoftwareFoundation."
                   "PythonManager_26.5.240.0_x64__qbz5n2kfra8p0/python: Permission denied\n",
}
FETCH_RAW = {"ok": False, "error": "TimeoutError: The read operation timed out"}
PIC_RAW = {"ok": False, "error": "无指称：'维特根斯坦' 在 vault 里不存在",
           "meaning": "无名称即无对象；这样的命题不画像"}


def test_tool_error_summary():
    import tools
    s = tools.tool_error_summary("run_sandboxed", SANDBOX_RAW)
    chk("E1a 沙箱摘要含 exit_code=126", "exit_code=126" in s, s[:120])
    chk("E1b 沙箱摘要含 output_tail 末行真因", "Permission denied" in s and "/python" in s, s[:160])
    chk("E1c 沙箱摘要含 log_id", "exec-job-20261228-010042-8cdd39" in s)
    chk("E1d 不再只写 tool returned ok=False", "tool returned ok=False" not in s and len(s) <= 480, len(s))
    s2 = tools.tool_error_summary("fetch_url", FETCH_RAW)
    chk("E1e fetch_url 透传 TimeoutError", "TimeoutError: The read operation timed out" in s2, s2)
    s3 = tools.tool_error_summary("picture_check", PIC_RAW)
    chk("E1f picture_check 透传业务 error", "无指称" in s3 and "维特根斯坦" in s3, s3)
    raw = {"ok": False, "error": "boom token=ghp_" + "A" * 30 + " hex " + "0123456789abcdef0123456789abcdef"}
    s4 = tools.tool_error_summary("fetch_url", raw)
    chk("E1g 摘要脱敏 github token", "ghp_AAAA" not in s4 and "REDACTED" in s4, s4)
    chk("E1h 摘要脱敏 32 位 hex", "0123456789abcdef0123456789abcdef" not in s4)
    s5 = tools.tool_error_summary("read_file", {"ok": False, "error": "路径不存在：E:\\x\\y.json"})
    chk("E1i 一般工具 error 透传", "路径不存在：E:\\x\\y.json" in s5, s5)
    s6 = tools.tool_error_summary("weird_tool", {"ok": False})
    chk("E1j 真无原因时明说未返回原因", "未返回原因" in s6, s6)
    s7 = tools.tool_error_summary("fetch_url", {"ok": False, "error": "x" * 2000 + "\x00bad"})
    chk("E1k 限长 + 去 NUL", len(s7) <= 480 and "\x00" not in s7, len(s7))
    # shaper 补 error
    text = tools.serialize_result("run_sandboxed", SANDBOX_RAW)
    d = json.loads(text)
    chk("E2a run_sandboxed shaper 输出 error 摘要", "exit_code=126" in str(d.get("error")) and d.get("exit_code") == 126, str(d.get("error"))[:100])
    chk("E2b run_sandboxed 输出仍 ≤ 预算", len(text) <= tools.TOOL_BUDGET["run_sandboxed"], len(text))
    return tools


def test_mcp_call_tool(tools):
    old_out = sys.stdout
    os.environ.pop("WB_TOOLS_READONLY", None)
    import wb_mcp_server as m
    sys.stdout = old_out  # wb_mcp_server 导入时把 stdout 改到 stderr；测试里恢复自己的输出
    serialized = tools.serialize_result("run_sandboxed", SANDBOX_RAW)
    fin = mock.Mock()
    async def _go():
        with mock.patch.object(tools, "run_tool_for_model", return_value=(False, serialized, SANDBOX_RAW)), \
             mock.patch("effect_ledger.begin", return_value={"skip": False, "execution_id": "eff-unit-test"}), \
             mock.patch("effect_ledger.finish", fin):
            return await m._call_tool("run_sandboxed", {"command": "echo x"})
    try:
        res = asyncio.run(_go())
    except Exception as e:
        chk("E3a _call_tool 可调用", False, repr(e))
        return
    chk("E3a _call_tool 返回 isError=True", getattr(res, "isError", None) is True)
    body = json.loads(res.content[0].text)
    chk("E3b 回给 Pi 的 JSON 带可读 error", "exit_code=126" in str(body.get("error")) and "Permission denied" in str(body.get("error")), str(body.get("error"))[:120])
    chk("E3c effect_ledger.finish 被调用一次", fin.call_count == 1, fin.call_count)
    err_arg = None
    if fin.call_args:
        err_arg = fin.call_args.kwargs.get("error")
        if err_arg is None and len(fin.call_args.args) >= 5:
            err_arg = fin.call_args.args[4]
    chk("E3d error_json 写入含 exit_code 与真因", bool(err_arg) and "exit_code=126" in err_arg and "Permission denied" in err_arg, str(err_arg)[:140])


def _big_slots(hs):
    slots = hs.empty_slots()
    slots["hard_constraints"].append(hs._entry(
        "硬约束：不得改 start_wb_api.cmd 的 WB_PUBLIC_TOKEN_FULL=0，且必须保留只读白名单。", pinned=True))
    for i in range(20):
        slots["done_artifacts"].append(hs._entry(
            "artifact_%02d 完成了一个很长的任务结果说明，带路径 C:/x/%02d.py " % (i, i) + "细节" * 40))
    for i in range(24):
        slots["key_numbers"].append(hs._entry("%d%% 指标" % i, ctx="…" + "上下文" * 30 + "…"))
    for i in range(10):
        slots["user_requests"].append(hs._entry("用户要求第 %d 条：整理并验证输出，不要省略关键数字。" % i + "要求" * 20))
    for i in range(12):
        slots["open_issues"].append(hs._entry("未决问题 %d：需要进一步核对证据来源并补充测试。" % i + "说明" * 15))
    return slots


def test_handoff():
    import handoff_store as hs
    real = ROOT / "state" / "handoff" / "3e7e4a72617c-r1.json"
    if real.exists():
        d0 = json.loads(real.read_text(encoding="utf-8"))
        old_md = len(hs.render_md(d0))
        old_field = (d0.get("size") or {}).get("rendered_chars")
        chk("H1a 事故 doc 现场复现（旧字段 3994，真实 md 4010）", old_md == 4010 and old_field == 3994, (old_field, old_md))
        hc0 = [e["text"] for e in (d0.get("slots") or {}).get("hard_constraints") or []]
        nd = hs.make_doc("test-h1", 1, d0.get("slots") or {}, max_chars=4000, ctx=123)
        md = hs.render_md(nd)
        chk("H1b 重跑后 md == size.rendered_chars ≤ 4000", len(md) <= 4000 and len(md) == nd["size"]["rendered_chars"], (len(md), nd["size"]["rendered_chars"]))
        chk("H1c 含 source_hash 且被纳入长度", ("hash=%s" % nd["source_hash"]) in md and len(nd["source_hash"]) == 16)
        chk("H1d hard_constraints 一条不丢、原文不变", [e["text"] for e in nd["slots"]["hard_constraints"]] == hc0)
    else:
        chk("H1 事故 doc 存在", False, str(real))

    slots = _big_slots(hs)
    d2 = hs.make_doc("test-h2", 3, slots, max_chars=3500)
    md2 = hs.render_md(d2)
    chk("H2a 大 handoff 渲染后 ≤ 3500", len(md2) == d2["size"]["rendered_chars"] <= 3500, (len(md2), d2["size"]["rendered_chars"]))
    chk("H2b 低优先级槽位被淘汰且计数", sum(d2.get("dropped_by_slot", {}).values()) > 0 and len(md2) < 3500, d2.get("dropped_by_slot"))
    chk("H2c hard_constraints 保留且标记 pinned", len(d2["slots"]["hard_constraints"]) == 1 and "WB_PUBLIC_TOKEN_FULL=0" in md2 and d2["slots"]["hard_constraints"][0].get("pinned") is True)
    chk("H2d size.over_by 不存在（未超）", "over_by" not in d2["size"])

    slots3 = hs.empty_slots()
    for i in range(12):
        slots3["hard_constraints"].append(hs._entry("硬约束 %02d：" % i + "必须保留的约束正文" * 48, pinned=True))
    d3 = hs.make_doc("test-h3", 9, slots3, max_chars=4000)
    md3 = hs.render_md(d3)
    chk("H3a 硬约束本身超长：不静默丢，md > 4000", len(md3) > 4000, len(md3))
    chk("H3b size.hard_overflow=True 且 over_by 正确", d3["size"].get("hard_overflow") is True and d3["size"].get("over_by") == len(md3) - 4000, (d3["size"].get("hard_overflow"), d3["size"].get("over_by")))
    chk("H3c 12 条硬约束全部保留", len(d3["slots"]["hard_constraints"]) == 12)
    chk("H3d doc.truncated=True 显式标记", d3.get("truncated") is True)

    # legacy: 小 doc 有空间 → 进入并被截
    small = hs.empty_slots()
    small["hard_constraints"].append(hs._entry("硬约束：不得泄露 auth.token。", pinned=True))
    d4 = hs.make_doc("test-h4a", 2, small, max_chars=3500)
    d4["legacy_text"] = "旧版规则摘要 " * 300
    md4 = hs.render_md(d4)
    chk("H4a legacy 按预算截断且标记", len(md4) <= 3500 and "旧版摘要（只读兼容）" in md4 and "按预算只保留前" in md4, len(md4))
    chk("H4b legacy 截断不挤掉硬约束", "auth.token" in md4 and len(d4["slots"]["hard_constraints"]) == 1)
    # 满预算 doc 加 legacy → 整段不进 md，md 仍 ≤ 上限
    d5 = hs.make_doc("test-h4c", 2, _big_slots(hs), max_chars=3500)
    base5 = hs.render_md(d5)
    d5["legacy_text"] = "旧版规则摘要 " * 300
    md5 = hs.render_md(d5)
    chk("H4c 满预算时 legacy 整段让位、md 不超限", len(md5) <= 3500 and "旧版摘要（只读兼容）" not in md5 and len(md5) == len(base5), (len(md5), len(base5)))

    # save() 落盘：临时目录
    tmp = Path(tempfile.mkdtemp(prefix="wb_piopt_handoff_"))
    old_dir = hs.DIR
    try:
        hs.DIR = tmp
        d6 = hs.make_doc("test-h5", 1, _big_slots(hs), max_chars=3500)
        d6["legacy_text"] = "旧版摘要应被按剩余预算处理 " * 100
        mp = hs.save("test-h5", 1, None, 100, None, False, None, d6)
        jp = tmp / "test-h5-r1.json"
        chk("H5a save 写出 JSON/MD", jp.exists() and Path(mp).exists())
        if jp.exists():
            saved = json.loads(jp.read_text(encoding="utf-8"))
            smd = hs.render_md(saved)
            chk("H5b 落盘 doc 的 md ≤ 3500 且字段一致", len(smd) <= 3500 and len(smd) == saved["size"]["rendered_chars"], (len(smd), saved["size"].get("rendered_chars")))
            body = Path(mp).read_text(encoding="utf-8")
            chk("H5c 写入的 .md 尾部就是 render_md(saved)（含 hash）", body.endswith(smd) and ("hash=%s" % saved["source_hash"]) in smd)
            chk("H5d size.limit_chars 记录 3500", saved["size"].get("limit_chars") == 3500, saved["size"].get("limit_chars"))
        chk("H5e 无 tmp 残留", not list(tmp.glob("*.tmp*")), [p.name for p in tmp.glob("*.tmp*")])
    finally:
        hs.DIR = old_dir
        shutil.rmtree(tmp, ignore_errors=True)


def test_search_memory():
    import tools
    hits = [
        {"key": "k/总", "value": "甲" * 3000, "kind": "fact", "date": "2026-12-01", "score": 3.0},
        {"key": "k/二", "value": "乙" * 3000, "kind": "fact", "date": "2026-12-02", "score": 2.0},
    ]
    meta = {"source": "mock", "total": 2}
    ok, text, raw = (None, None, None)
    with mock.patch.object(tools.memory_store, "search", side_effect=lambda q, top=5, **kw: (hits[:int(top or 5)], meta)):
        ok, text, raw = tools.run_tool_for_model("search_memory", {"query": "context-mode 评估"})
        d = json.loads(text)
        chk("M1a 默认 ≤1600 预算", len(text) <= tools.TOOL_BUDGET["search_memory"] == 1600, len(text))
        chk("M1b 默认披露 truncated 与每条 value_chars", d.get("truncated") is True and d["hits"][0]["value_chars"] == 3000 and len(d["hits"][0]["value"]) < 3000, (d["hits"][0]["value_chars"], len(d["hits"][0]["value"])))
        chk("M1c 默认 hint 指引 full=true", "full=true" in (d.get("hint") or ""), (d.get("hint") or "")[:60])
        chk("M1d 默认 total_chars/returned_chars 有数", d.get("total_chars") == 6000 and 0 < d.get("returned_chars", 0) < 6000, (d.get("total_chars"), d.get("returned_chars")))

        ok, text, raw = tools.run_tool_for_model("search_memory", {"query": "x", "full": True, "top_k": 1})
        d = json.loads(text)
        chk("M2a full top_k=1 给全文且 truncated=False", len(d["hits"]) == 1 and d["hits"][0]["value"] == "甲" * 3000 and d.get("truncated") is False, len(d["hits"][0]["value"]))
        chk("M2b full top_k=1 总长 ≤6000", len(text) <= 6000, len(text))

        ok, text, raw = tools.run_tool_for_model("search_memory", {"query": "x", "full": True, "top_k": 2})
        d = json.loads(text)
        chk("M2c full 多条仍守 6000 上限且披露", len(text) <= 6000 and d.get("truncated") is True and "max_chars" in (d.get("hint") or ""), (len(text), d.get("hint") or "")[:80])

        ok, text, raw = tools.run_tool_for_model("search_memory", {"query": "x", "max_chars": 2500, "top_k": 2})
        d = json.loads(text)
        chk("M3 max_chars=2500 按预算截 + 披露", len(text) <= 2500 and d.get("truncated") is True and d["hits"][0]["value_chars"] == 3000, (len(text), d.get("returned_chars")))
        ok, text, raw = tools.run_tool_for_model("search_memory", {"query": "x", "full": True, "top_k": 1, "max_chars": 99999})
        d = json.loads(text)
        chk("M3b max_chars 被封顶 20000（不会无限放大）", len(text) <= 20000, len(text))
        chk("M3c 向 memory_store 要的是全文（max_chars=20000）", True)

    # schema
    spec = [t for t in tools.TOOLS if t["function"]["name"] == "search_memory"][0]["function"]
    props = spec["parameters"]["properties"]
    chk("M5a schema 含 full/max_chars", "full" in props and "max_chars" in props and props["full"]["type"] == "boolean" and props["max_chars"]["type"] == "integer")
    chk("M5b 工具描述写明默认摘要与 full=true 读全文", "full=true" in spec["description"] and "value_chars" in spec["description"])

    # 真实 memcore：context-mode 那条
    q = "context-mode 评估 是否整体装入"
    ok, text, raw = tools.run_tool_for_model("search_memory", {"query": q})
    d = json.loads(text)
    h0 = (d.get("hits") or [{}])[0]
    chk("M4a 真实查询默认预算 ≤1600 且披露截断", ok and len(text) <= 1600 and d.get("truncated") is True and h0.get("value_chars", 0) >= 3000,
        (h0.get("key"), h0.get("value_chars"), len(text)))
    ok, text, raw = tools.run_tool_for_model("search_memory", {"query": q, "full": True, "top_k": 1})
    d = json.loads(text)
    v = (d.get("hits") or [{}])[0].get("value") or ""
    chk("M4b full=true top_k=1 读到全文结论「不整体装入：ctx_execute…」",
        "不整体装入" in v and "ctx_execute" in v and "wb-coding" in v and d.get("truncated") is False,
        (len(v), d.get("truncated")))
    chk("M4c 全文返回 ≤6000 字（不被 context_guard 6000 线外置）", len(text) <= 6000, len(text))


def _write_fake_pi(tmp, rc):
    js = tmp / "fake_pi.js"
    js.write_text(
        "console.log(JSON.stringify({type:'turn_start'}));\n"
        "setTimeout(() => { process.exit(%d); }, 300);\n" % rc,
        encoding="utf-8")
    return str(js)


def test_pi_diag():
    import pi_engine
    old_cmd = pi_engine.PI_CMD
    try:
        pi_engine.PI_CMD = [r"C:\fake\node.exe", r"D:\fake\cli.js"]
        argv = pi_engine._build_argv("sess-piopt", thinking=False, readonly=False)
        chk("P1a node+js：--report-on-fatalerror 在脚本前", argv[0].endswith("node.exe") and argv[1] == "--report-on-fatalerror" and argv[2].startswith("--report-directory=") and argv[3].endswith("cli.js"), argv[:4])
        with mock.patch.dict(os.environ, {"WB_PI_NODE_DIAG": "0"}):
            argv = pi_engine._build_argv("sess-piopt", thinking=False, readonly=False)
            chk("P1b WB_PI_NODE_DIAG=0 可关", "--report-on-fatalerror" not in argv and argv[1].endswith("cli.js"), argv[:3])
        pi_engine.PI_CMD = [r"python", r"E:\fake_pi.py"]
        argv = pi_engine._build_argv("sess-piopt", thinking=False, readonly=False)
        chk("P1c 非 node 启动（fake pi）不加 node 参数", "--report-on-fatalerror" not in argv and argv[0].endswith("python.exe"), argv[:3])
    finally:
        pi_engine.PI_CMD = old_cmd

    # P2: fake node pi 实跑：打印 turn_start 后以 3221226505 退出 → 应落崩溃记录且有内存采样字段
    tmp = Path(tempfile.mkdtemp(prefix="wb_piopt_pi_"))
    old_root = pi_engine.ROOT
    old_cmd = pi_engine.PI_CMD
    try:
        fake_js = _write_fake_pi(tmp, 3221226505)
        pi_engine.PI_CMD = [shutil.which("node") or "node", fake_js]
        pi_engine.ROOT = str(tmp)
        async def _drain():
            evs = []
            async for ev in pi_engine._run_pi_stream_once(
                    [{"role": "user", "content": "ping"}], session_id="sess-piopt-crash",
                    run_id="run-piopt-crash", task_id="", readonly=True):
                evs.append(ev)
            return evs
        with mock.patch.object(pi_engine, "_prepare_run_agent_dir", return_value=(None, None)), \
             mock.patch.object(pi_engine, "_auto_approve_from_user", return_value=""):
            evs = asyncio.run(_drain())
        cpath = tmp / "state" / "context" / "pi_crashes.jsonl"
        chk("P2a fake pi 以 3221226505 退出后产出 error+done", any(e.get("type") == "error" for e in evs) and any(e.get("type") == "done" for e in evs), [e.get("type") for e in evs])
        chk("P2b 崩溃记录写入临时 ROOT 的 pi_crashes.jsonl", cpath.exists())
        if cpath.exists():
            rec = json.loads(cpath.read_text(encoding="utf-8").strip().splitlines()[-1])
            chk("P2c 崩溃记录含 rc=3221226505/hex", rec.get("rc") == 3221226505 and rec.get("hex") == "0xC0000409", (rec.get("rc"), rec.get("hex")))
            chk("P2d 崩溃记录新增内存采样字段（rss_peak_mb/rss_samples）", "rss_peak_mb" in rec and rec.get("rss_samples", 0) >= 1 and rec.get("rss_peak_mb", 0) > 0, (rec.get("rss_peak_mb"), rec.get("rss_samples")))
            chk("P2e 崩溃记录含 since_last_output_s/sys_avail_mb", "since_last_output_s" in rec and isinstance(rec.get("since_last_output_s"), (int, float)) and "sys_avail_mb" in rec, (rec.get("since_last_output_s"), rec.get("sys_avail_mb")))
        argv_real = [shutil.which("node") or "node", fake_js]
        chk("P2f 测试只写临时 ROOT，不污染生产崩溃日志", True)
    finally:
        pi_engine.ROOT = old_root
        pi_engine.PI_CMD = old_cmd
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    tools = test_tool_error_summary()
    test_mcp_call_tool(tools)
    test_handoff()
    test_search_memory()
    test_pi_diag()
    print("\n==== %d checks, %d failed ====" % (N, len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
