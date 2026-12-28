# -*- coding: utf-8 -*-
"""把 wb_pcapi 的工具集暴露成 MCP server（stdio），供 Pi 等 agent 调用。

为什么要这一层（2026-12-04 架构调整）
------------------------------------
手写 agent 循环的维护成本已经显现：一天里在「文件读取」这一块就修出 7 个通用缺陷
（无 offset、大文件直接拒绝、无文件内检索、保头保尾截断、过早 _truncate、
整形器吞掉 error/hint、去重签名忽略 offset）。这些在成熟 harness 里早就有解。
⇒ 循环交给 Pi，**工具与闸门留在我们这边**。

关键设计（为什么闸门不会丢）
--------------------------
Pi 官方明确「没有权限系统，工具按当前账号权限执行」。所以：
  · Pi 的内置 bash/edit/write 一律用 `--no-builtin-tools` 关掉；
  · 我们的工具**全部走这个 MCP server**，闸门在 server 侧执行，Pi 绕不过去：
      - write_holdings：工具内部就是「先暂存、需 approval_id + confirm」→ 原样保留
      - search_notes：证据门（弱相关不得当事实）→ 在这里补上，见 _gate_search_notes
  · 只有本文件暴露的工具才是 Pi 能看到的（最小权限原则）。

协议注意
--------
stdout **只能**是 JSON-RPC 记录。工具里的任何 print 都会破坏协议 →
本文件在启动时把 sys.stdout 换成 stderr，协议输出另存一份原始 fd。
"""
import json
import os
import sys

# ---- stdout 是协议通道：真 buffer 存起来，print 一律改道 stderr ----
# 不能用 os.dup2 换 fd：mcp 的 stdio_server 会 TextIOWrapper(sys.stdout.buffer)，
# 换了 fd 它就把协议写到 stderr 去了（实测这么错过一次）。
_REAL_OUT = sys.stdout.buffer          # 协议用
sys.stdout = sys.stderr                # 之后所有 print(...) 都去 stderr

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

# ---- 预热：重 C 扩展必须在事件循环启动前导入 ----
# 2026-12-04 实测（search_timeline 连续三次 60s 超时）：vector_store 是懒加载的，
# 第一次 `import numpy` 落在 MCP 请求处理路径里（此时事件循环已经在跑），会卡在
# _multiarray_umath.pyd 的首次 DLL 加载上 >60s → Pi 报 "MCP request timed out
# after 60000ms"；且 server 串行处理，会把同一批里的 read_holdings 一起拖死。
# 在主线程里、事件循环启动前预导入：search_timeline 60s 挂死 → 1.9s。
# 已排除的干扰项：env（最小/完整都挂）、anyio 工作线程（to_thread 导入 numpy 1.06s）、
# 内存压力（同机主线程导入 1.03s）。
try:
    import numpy          # noqa: F401  （vector_store → onnxruntime 的硬依赖）
    import onnxruntime    # noqa: F401
    import tokenizers     # noqa: F401
except Exception as _e:   # 缺依赖只降级，不让整个 server 起不来
    print("wb-mcp: 嵌入依赖预导入失败（search_timeline 可能挂住）: %s" % _e,
          file=sys.stderr)

# ---- 预热 2：jieba 词典 ----
# rag_index 顶层就 import jieba，但词典是**首次切词**才建的（本机实测 import 0.43s +
# 首次 cut_for_search 0.30s；缓存在 Temp 里被清掉时更久）。memory_store._load()
# 首次要把全部记忆过一遍 rag_index.tokenize → 一起落在请求路径上。
# 与上面 numpy 同理：事件循环启动前预触发；失败只降级不拦启动。
try:
    import jieba          # noqa: F401
    jieba.cut_for_search("预热切词")
except Exception as _e:
    print("wb-mcp: jieba 预热失败（首次 search_memory 会慢）: %s" % _e,
          file=sys.stderr)

import tools                      # noqa: E402
import ctx_budget                 # noqa: E402

try:
    import agent as _agent        # noqa: E402  （只用它的证据门纯函数）
except Exception as _e:           # pragma: no cover
    _agent = None
    print("wb-mcp: 无法导入 agent（证据门将退化为简单 abstain）: %s" % _e,
          file=sys.stderr)

from mcp.server import Server                    # noqa: E402
from mcp.server.stdio import stdio_server        # noqa: E402
from mcp.types import Tool, TextContent, CallToolResult   # noqa: E402


def _tool_result(ok, text):
    """MCP 结果：业务失败必须 isError=True，否则 Pi 侧把 {"ok":false} 当成功。

    2026-12-20 审计：lowlevel MCP SDK 对普通 TextContent 列表固定 isError=False，
    导致 read_file 越界、write_holdings 审批失败、search_notes 空 query 等全部
    在 Pi 侧上报 ok=True / outcome=ok（手机打绿勾、日志丢失败信号）。
    """
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        isError=(not ok))

SERVER_NAME = "wb-tools"
SERVER_VERSION = "1.0.0"

# ---- 上下文规模：MCP server 独立进程，需要自己问一次 llama-server ----
def _init_ctx():
    try:
        import urllib.request
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:18102/props", timeout=6) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        dgs = d.get("default_generation_settings") or {}
        n = dgs.get("n_ctx") or d.get("n_ctx")
        if n:
            ctx_budget.set_ctx_limit(int(n))
            sc = tools.set_ctx_limit(int(n))
            print("wb-mcp: n_ctx=%s 工具预算×%s" % (n, sc.get("scale")),
                  file=sys.stderr)
            return int(n)
    except Exception as e:
        print("wb-mcp: 取 n_ctx 失败，用默认: %s" % e, file=sys.stderr)
    return ctx_budget.CTX_LIMIT


_server = Server(SERVER_NAME)


def _to_mcp_tool(spec):
    """OpenAI tools 格式 → MCP Tool。"""
    f = spec.get("function") or {}
    params = f.get("parameters") or {"type": "object", "properties": {}}
    return Tool(name=f.get("name"), description=f.get("description") or "",
                inputSchema=params)


# 审计 P1-2：文档一直写「12 个只读工具」，实际 TOOLS 有 13 个（含 write_holdings 写工具）。
# 只读（公网）会话由 pi_engine 传入 WB_TOOLS_READONLY=1，这里把写类工具从清单里摘掉；
# 调用层再挡一次（见 _call_tool），避免模型凭历史记忆硬调。
_READONLY_TOOLS = os.environ.get("WB_TOOLS_READONLY") == "1"
_WRITE_TOOL_NAMES = {"write_holdings"}


# 2026-12-20（Pi 工具集审查）：Pi 公网只读白名单必须独立，不能从
# agent.PUBLIC_ALLOWED 派生。2026-12-09 用户批准「手机直连 agent 公网可执行沙箱」
# 那是 agent.py 的通道；Pi 公网目录 pi-agent-dir-ro 只挂 wb-tools（没有 wb-coding），
# 其 system prompt 也写明「没有写/执行工具」。若沿用 PUBLIC_ALLOWED，27 个工具里
# 仍露出 run_sandboxed/edit_file/apply_patch/commit_patch/github_pull/brief_refresh/
# send_to_phone。2026-12-20 实测：拿只读端 18211 的 run_sandboxed 真能执行命令。
# 这里改为显式只读集合（fail-closed）：不在集合里的既不列出，也不可调用。
_PI_READONLY_ALLOW = frozenset({
    # 检索 / 阅读
    "search_notes", "web_search", "fetch_url", "read_file", "list_dir",
    "search_files", "search_prompts", "read_holdings", "fetch_news",
    "search_timeline", "read_rules", "truth_check", "picture_check",
    "search_memory", "get_runtime_info", "read_output",
    # 只读状态 / 待审批查看
    "sandbox_status", "list_pending", "show_patch",
})

_READONLY_ALLOW = set(_PI_READONLY_ALLOW) if _READONLY_TOOLS else None


def _visible_tools():
    if not _READONLY_TOOLS:
        return list(tools.TOOLS)
    if _READONLY_ALLOW is not None:
        return [t for t in tools.TOOLS
                if (t.get("function") or {}).get("name") in _READONLY_ALLOW]
    return [t for t in tools.TOOLS
            if (t.get("function") or {}).get("name") not in _WRITE_TOOL_NAMES]


@_server.list_tools()
async def _list_tools():
    return [_to_mcp_tool(t) for t in _visible_tools()]


def _gate_search_notes(query, result):
    """证据门：把 agent.py 里那套「弱相关不得当事实」的判定搬到工具层。

    为什么要搬：Pi 直接调 search_notes 时不会走 agent 的执行期硬门，
    弱相关片段会被当成事实来源（历史上真的发生过：拿投资文档编版权结论）。
    """
    if not isinstance(result, dict) or not result.get("abstain_required"):
        return result
    action = "abstain"
    if _agent is not None:
        try:
            action = _agent._weak_rag_action(query, result)
        except Exception:
            action = "abstain"
    weak = [{"path": h.get("path"), "line": h.get("line")}
            for h in (result.get("hits") or [])[:5]]
    if action == "web_fallback":
        ok, _t, web = tools.run_tool_for_model(
            "web_search", {"query": str(query)[:160], "n": 4}, 900)
        if ok and isinstance(web, dict) and web.get("items"):
            return {"ok": True, "evidence_status": "RAG_WEAK_WEB_RESULTS",
                    "instruction": "本机检索弱相关，禁止当作事实来源。以下是一次联网核验结果；"
                                   "只用其中明确支持的内容，没找到就说未核实。",
                    "rag_weak_hits": weak, "web_search": web}
    return {"ok": True, "evidence_status": "NO_RELIABLE_EVIDENCE",
            "abstain_required": True,
            "instruction": "检索只命中弱相关片段，没有核心实体证据。"
                           "不得引用/概括这些片段作答；没有就明确说没有依据。",
            "weak_hits": weak}


def _guard_text(name, text):
    """v1.0 轮内护栏：单次/单轮工具返回超限 → 外置到工作区文件，只回摘要+路径+关键行。

    run_id 由 wb_mcp_http 中间件从 X-WB-Context-Run 头塞进 contextvar；
    没有 run_id（手调/stdio 旧路径）原样透传。护栏自己失败也绝不吞工具结果。
    """
    try:
        import context_guard as _cg
        rid = _cg.current_run()
        if rid:
            text2, _info = _cg.apply_guard(rid, name, text)
            return text2
    except Exception:
        pass
    return text


def _error_text_with_hint(text, summary):
    """失败结果回给 Pi 前，把可读的错误摘要补进 JSON 的 error 字段（不改 ok 判定）。

    2026-12-28：run_sandboxed 失败时 raw.error 常为空串，shaper 只留 exit_code/output_tail；
    这里保证模型一定看到一句人话（与写入 tool_executions.error_json 的是同一条摘要）。
    """
    if not summary:
        return text
    try:
        d = json.loads(text)
    except Exception:
        d = None
    if isinstance(d, dict):
        cur = str(d.get("error") or "")
        if (not cur) or ("未提供原因" in cur) or (cur in ("None", "null")):
            d["error"] = summary
            return json.dumps(d, ensure_ascii=False)
        return text
    return (text + "\n[error] " + summary) if text else json.dumps(
        {"ok": False, "error": summary}, ensure_ascii=False)


@_server.call_tool()
async def _call_tool(name: str, arguments: dict):
    args = arguments or {}
    if _READONLY_TOOLS and (name in _WRITE_TOOL_NAMES or (
            _READONLY_ALLOW is not None and name not in _READONLY_ALLOW)):
        return _tool_result(False, json.dumps(
            {"ok": False, "error": "E_READONLY",
             "message": "公网只读通道不提供该工具"}, ensure_ascii=False))
    # v2.0 Phase 1：工具副作用账本（intent → 执行 → 结果）。独立常驻 MCP 进程也走同一个
    # state/tasks.db；run_id 来自 X-WB-Context-Run 头（context_guard.current_run()）。
    _rid = ""
    try:
        import context_guard as _cg
        _rid = _cg.current_run() or ""
    except Exception:
        _rid = ""
    _led = None
    _el = None
    _eff = "UNKNOWN"
    try:
        import effect_ledger as _el
        _eff = _el.classify(name)
        _led = _el.begin(_rid, name, args, actor=("wb-tools-ro" if _READONLY_TOOLS else "wb-tools"))
        if _led.get("skip"):
            if not _led.get("blocked"):
                return _tool_result(True, _guard_text(name, _led.get("cached_text") or ""))
            _code = _led.get("error") or "E_EFFECT_UNKNOWN"
            _msg = _led.get("message") or "该工具操作已有执行记录且结果未确认，禁止重复执行；请人工核验"
            return _tool_result(False, json.dumps(
                {"ok": False, "error": _code, "message": _msg}, ensure_ascii=False))
    except Exception as _e:
        # 非 READ 工具 fail-closed：账本不可用时不执行有副作用的操作
        if _eff != "READ":
            return _tool_result(False, json.dumps(
                {"ok": False, "error": "E_EFFECT_LEDGER",
                 "message": "副作用账本不可用，拒绝执行非只读工具"}, ensure_ascii=False))
        _led = None
    try:
        ok, text, result = tools.run_tool_for_model(name, args, None)
    except Exception as e:
        if _led is not None and _el is not None:
            try:
                _el.finish(_led["execution_id"], False, "", None, error=repr(e))
            except Exception:
                pass
        # 审计 P2-8：异常原文常含绝对路径/内部结构，不回给模型（写本机日志即可）。
        import sys as _sys
        print("[mcp] 工具 %s 异常：%r" % (name, e), file=_sys.stderr, flush=True)
        return _tool_result(False, json.dumps(
            {"ok": False, "error": "E_TOOL",
             "message": "工具执行失败（详情见 PC 日志）"}, ensure_ascii=False))

    # 2026-12-28：失败时把真因（exit_code/异常/output_tail 末行）写进 error_json，别再一律
    # 记 "tool returned ok=False"；摘要与回给 Pi 的 error 字段同源，脱敏 + 限长。
    _err_sum = None
    if not ok:
        try:
            _err_sum = tools.tool_error_summary(name, result, text)
        except Exception:
            _err_sum = "%s: 失败但生成错误摘要时异常" % name
    if _led is not None and _el is not None:
        try:
            _el.finish(_led["execution_id"], bool(ok), text, result,
                       error=_err_sum)
        except Exception:
            pass
    if not ok:
        text = _error_text_with_hint(text, _err_sum)
    # 证据门（只对检索类工具）
    if name == "search_notes":
        gated = _gate_search_notes(args.get("query") or "", result)
        if gated is not result:
            return _tool_result(True, _guard_text(name, json.dumps(gated, ensure_ascii=False)))
    return _tool_result(ok, _guard_text(name, text))


async def _main():
    import anyio
    from io import TextIOWrapper
    _init_ctx()
    stdout_async = anyio.wrap_file(TextIOWrapper(_REAL_OUT, encoding="utf-8"))
    async with stdio_server(stdout=stdout_async) as (read, write):
        await _server.run(read, write, _server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(_main())
