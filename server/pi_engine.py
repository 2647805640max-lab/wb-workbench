# -*- coding: utf-8 -*-
"""Pi 引擎：把 Pi（earendil-works/pi）的 agent 循环接到手机 SSE 协议上。

为什么这么接（2026-12-04 实测决策）
----------------------------------
手写循环在「文件读取」上一天修出 7 个通用缺陷；而把循环换成 Pi、工具换成我们的
MCP server 后，同一个「读 README 第 40 章」任务：
    Pi + Pi 内置 read     505s（顺序翻，慢）
    手写编排 + pattern     210s
    **Pi + 我们的 MCP 工具  66.6s** ← 快 3.2 倍，且一次答对
⇒ 循环用 Pi 的，工具用我们的（pattern 检索一次定位到第 3243 行）。

接口
----
`run_pi_stream(history, session_id)` 产出与 agent.py 同构的 SSE 事件，所以
wb_api 的 /api/agent/stream 不用改，手机端零改动。

进程模型
--------
每个请求起一次 `pi --mode json -p`，会话由 `--session-id` 让 Pi 自己维护
（实测：同 id 第二轮能回忆起第一轮的数字）。不常驻、不需要处理并发与回收。

★ 安全：一律 `--no-builtin-tools` —— Pi 自带的 bash/edit/write 没有审批，
  在用户机器上不可接受。只有 MCP 暴露的 12 个工具可用，闸门在 MCP server 侧。
"""
import asyncio
import json
import os
import re
import shlex
import shutil
import sys
import time
from pathlib import Path

import imgstore

try:
    import witness as _witness          # 等待登记表（同目录，独立模块，无副作用）
except Exception:                       # 单独跑 pi_engine 时也不能因为缺它而崩
    _witness = None

ROOT = os.path.dirname(os.path.abspath(__file__))

# ★ 2026-12-04 实测踩坑：Windows 上 shutil.which("pi") 返回的是 pi.CMD（批处理包装器），
#   asyncio.create_subprocess_exec 直接跑 .CMD 会立刻退出（0.4s、无输出）。
#   正确做法是直接用 node 跑真正的入口 dist/bundle/cli.js。
def _resolve_pi_cmd():
    explicit = os.environ.get("WB_PI_BIN")
    if explicit:
        # ★ 2026-12-09：支持完整命令行（如 "python 假pi.py"），shlex.split 处理带空格路径；
        #   拆不出内容时退回原行为（当单个可执行文件）。不设 WB_PI_BIN 时仍走 node + cli.js。
        parts = shlex.split(explicit)
        if parts:
            return parts
        return [explicit]
    node = shutil.which("node") or "node"
    cand = os.environ.get("WB_PI_JS")
    if not cand:
        # 从 npm 全局目录推断
        for base in (os.environ.get("APPDATA", ""),
                     os.path.expanduser(r"~\AppData\Roaming")):
            g = os.path.join(base, "npm", "node_modules",
                             "@earendil-works", "pi-coding-agent",
                             "dist", "bundle", "cli.js")
            if os.path.exists(g):
                cand = g
                break
    if not cand:
        # 常见安装位置兜底
        for g in (r"<PI_CLI_DIR>\cli.js",):
            if os.path.exists(g):
                cand = g
                break
    if cand and os.path.exists(cand):
        return [node, cand]
    return [shutil.which("pi") or "pi"]


PI_CMD = _resolve_pi_cmd()
PI_PROVIDER = os.environ.get("WB_PI_PROVIDER", "qwen4-local")
PI_MODEL = os.environ.get("WB_PI_MODEL", "qwen4")
# 2026-12-20：官方 Qwen4 卡默认 reasoning_effort=high，并警告多轮 agentic 任务
# 里 low 可能省单轮时间但增加失败/重试。此前默认 low；用户要求提到 high 实测。
# WB_PI_THINKING 仍可覆盖（low / high / xhigh / off）。
PI_THINKING = os.environ.get("WB_PI_THINKING", "high")   # Qwen4 只认 low/high/xhigh
PI_SESSION_PREFIX = "wb-"
# ★ 2026-12-06：900 → 1800。读到整本书/长表这类任务，15 分钟档会中途被杀，
#   表现就是「先吐字后失败」。超时只防真卡死，不防慢任务。
PI_TIMEOUT = int(os.environ.get("WB_PI_TIMEOUT", "1800"))
# ★ 2026-12-09：超时从「总时长一刀切」改成「空闲超时 + 硬上限」双闸。
#   原来不管任务是否在推进，到点就杀；实测两个长任务在正常推进、正写交接单时被腰斩。
#   空闲闸 PI_IDLE_TIMEOUT：连续这么多秒**没有任何输出行**才杀。注意 pi 的
#   run_sandboxed 单命令可合法静默 600s，所以默认 900s 是下限，别调更小。
#   硬上限 PI_HARD_CAP：绝对上限。兼容规则：WB_PI_HARD_CAP 优先；只设了
#   WB_PI_TIMEOUT 时硬上限取其值（现有调用方行为不变）；都不设默认 4 小时。
PI_IDLE_TIMEOUT = int(os.environ.get("WB_PI_IDLE_TIMEOUT", "900"))
if "WB_PI_HARD_CAP" in os.environ:
    PI_HARD_CAP = int(os.environ["WB_PI_HARD_CAP"])
elif "WB_PI_TIMEOUT" in os.environ:
    PI_HARD_CAP = PI_TIMEOUT
else:
    PI_HARD_CAP = 14400
# ★ 2026-12-05：手机桥改用沙箱的 agent 目录 —— 那里同时挂了 wb-tools（全机只读）
#   和 wb-coding（workspace 可写可执行）。默认值可用 WB_PI_AGENT_DIR 覆盖。
PI_AGENT_DIR = os.environ.get("WB_PI_AGENT_DIR", r"<SANDBOX>/pi-agent-dir")
# 2026-12-08：公网入口专用。只挂 wb-tools（纯只读），没有 wb-coding，
# 所以 run_sandboxed / edit_file / apply_patch / github_pull 都不存在。
PI_AGENT_DIR_RO = os.environ.get("WB_PI_AGENT_DIR_RO", r"<SANDBOX>/pi-agent-dir-ro")

# 系统提示词：Pi 默认是「编码助手」，对私人助理场景不合适，换掉。
# 内容刻意精简 —— 实测精简后同一任务从 505s 降到 352s。
SYSTEM_PROMPT = ("""你是用户的私人助理，运行在他自己的电脑上。工具分两组：wb-tools（个人数据）/ wb-coding（沙箱），目录见上下文自我认知区（公网只读模式下不挂 wb-coding：read_file/list_dir/search_files/fetch_url 用 wb-tools 同名工具，没有写/执行工具）。
工具边界：wb-coding 只有 workspace 内可写可执行；docs/notes/dev/scripts/_audit 等其它可写根只暂存，须用户「批准 <id>」后 commit_patch；其余位置只读。工具输出有预算：单条返回按各工具预算裁剪（看返回里的 truncated/hint）；超过轮内护栏（单条 6000 tokens / 单轮 24000 tokens）会外置成文件、只回 summary+saved_path，按 hint 用 read_file(saved_path, offset=…, limit=…) 精读关键行，别整篇重读。search_memory 默认每条只回摘要（hits 里 value_chars/truncated 标明原文长度）：看到 truncated=true 且结论要靠原文时，用 search_memory(full=true, top_k=1) 再读一次全文，不许拿残缺片段下「结论被截断/没结案」的判断。用户说「发给我/传手机/发到工作台」必须真的调 send_to_phone，别只在正文里写文件路径。沙箱命令跑在受限令牌里：tasklist 已接到 Get-Process（可列全机进程，验证用 `tasklist //FI "IMAGENAME eq msedge.exe"`）；弹浏览器/开 GUI 用 `cmd //c start "" <地址或程序>` 即可（实测可用）；「用户名或密码不正确」是旧 tasklist 的错报，不是权限被拒；taskkill 同理已接到 Stop-Process（//PID 或 //IM 都能用）。
铁律：
0. 只能用**原生工具调用**（tool call）动手。绝对不许在正文里写 "<tool_call>"、"read_file(...)"、"tool_calls_1:" 这种伪代码 —— 那样系统不会执行，等于什么都没做。工具真名带前缀，例如 mcp__wb_coding__read_file、mcp__wb_tools__read_holdings。
1. 需要本地文件内容用 read_file；大文件先用 search_files/pattern 定位行号，再用 offset/limit 精读，不要顺序整篇读。
2. 用户给链接、或要读文章全文/GitHub README 时用 fetch_url；只有标题摘要不够时也必须用它。
3. 同一工具连续失败 2 次就停手，照 error/hint 改参数再试一次；还不行就说没查到。
4. 工具返回什么就说什么。查不到就直说查不到，绝不编造数字、日期或结论。
5. write_holdings 同样默认只暂存，必须用户明确同意后才 confirm。
6. 回答用中文，简洁直接；引用资料时说明来自哪个文件或 URL。
7. 状态类结论必须带当前证据（代码行 / state/tasks.db 查询 / 日志时间）；docs/ 里的旧架构快照只作历史背景，先在当前代码/DB/日志核对再下结论；没查到的别声称查过。

8. 路径速查（2026-12-28 实测；不确定先用 search_files/list_dir 查真实目录，别按习惯猜）：工作台生产代码 <WB_ROOT>；金标准提示词 state/golden_prompts.json 在该代码目录下（不是 pi-sandbox/workspace/state）；ComfyUI 输出在 E:/ComfyUI_QW21/ComfyUI_windows_portable/ComfyUI/output 与 <WB_ROOT>/state/images（不是 E:/ComfyUI/output）；生产工作流模板在 <WB_ROOT>/workflows/；<SANDBOX>/workspace/moss-image-8gb-ref.json 是实验流，非生产模板。
动态上下文（每次任务现场做）：①把用户的话拆成 1–4 条**可判真假**的命题；拆不出就先问一句。②一条命题一次检索：规则/持仓/决策 → search_notes(library=invest)、read_rules、read_holdings；旧问答 → library=qa；读书/哲学笔记 → library=kb。每条最多 2 轮，两轮都 weak 就记「无依据」，不许拿别的凑。③真值不许自己判：调 truth_check，它说 T/S/U/冲突就照抄，只能引用不能改判；有 anchor 但无对应断言 = U（只能当参考，不得当数字依据，不得说「按规则」）；问「有没有 X / 是什么类型 / 有没有关系」调 picture_check（原子式 EXISTS/TYPE/SLOT/LINK/DOMAIN）。④组装：只用 T/S 作答；数字紧跟来源和时间（如 15%，rules.json，2026-11-09）；有冲突或全 U 时第一句说明「没有可核验依据」。禁止：把笔记当事实、拿旧记忆拼今天的数字、用「根据文档」「按规则」代替具体来源。
""")


def _ensure_provider_keys(env=None):
    """把 models.json 里 ${ENV} 引用的密钥补齐到子进程环境。

    ★ 2026-12-04 实测踩到：密钥改成 `${WB_PI_*_KEY}` 环境变量引用后，
      如果启动桥的父进程早于 setx（或用户环境未重载），环境里没有这些变量，
      **Pi 会静默丢掉对应 provider**（`pi --list-models` 从 5 个变 3 个，不报错）。
      这类「静默失效」比报错危险得多，所以在这里兜一层：缺谁就从注册表读谁补上。
    """
    env = dict(env or os.environ)
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            # 扫一遍注册表里所有 WB_PI_*_KEY
            i = 0
            while True:
                try:
                    name, val, _typ = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                if not name.startswith("WB_PI_"):
                    continue
                if not val:
                    continue
                env.setdefault(name, val)      # 已存在的以进程环境为准
    except Exception as e:
        print("pi_engine: 读注册表环境失败（将依赖进程环境）: %s" % e, file=sys.stderr)
    return env


def _kill_tree_win(pid):
    """用 Toolhelp32 快照递归终止整棵进程树（★ 2026-12-09）。

    为什么不用 taskkill：沙箱受限令牌下 taskkill 直接报「用户名或密码不正确」
    （实测 regress/_test_taskkill.py），杀不掉树。这里先递归杀所有后代
    （TerminateProcess），最后杀 pid 本身。非 Windows / 失败时返回 False，
    由调用方退回单进程 kill。
    """
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_char * 260)]

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)      # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return False
    try:
        children = {}
        pe = PROCESSENTRY32()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32)
        ok = k32.Process32First(snap, ctypes.byref(pe))
        while ok:
            children.setdefault(pe.th32ParentProcessID, []).append(pe.th32ProcessID)
            ok = k32.Process32Next(snap, ctypes.byref(pe))

        def _term(p, depth=0):
            if depth > 12:
                return
            for c in children.get(p, ()):
                _term(c, depth + 1)
            h = k32.OpenProcess(0x00000001, False, int(p))   # PROCESS_TERMINATE
            if h:
                k32.TerminateProcess(h, 1)
                k32.CloseHandle(h)
        _term(int(pid))
        return True
    except Exception:
        return False
    finally:
        k32.CloseHandle(snap)


def _raw_sid(session_id):
    return re.sub(r"[^A-Za-z0-9_.-]", "", str(session_id or ""))


def _safe_sid(session_id):
    return PI_SESSION_PREFIX + (_raw_sid(session_id) or "anon")


def _last_user_text(history):
    for m in reversed(history or []):
        if m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                return " ".join(str(x.get("text", "")) for x in c
                                if isinstance(x, dict))
            return str(c or "")
    return ""


def _last_user_images(history):
    """取最后一条 user 消息里的图片 URL（data URL 或 /api/img/chat/... 短引用）。"""
    for m in reversed(history or []):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if not isinstance(c, list):
            return []
        urls = []
        for x in c:
            if isinstance(x, dict) and x.get("type") == "image_url":
                iu = x.get("image_url")
                u = (iu.get("url") if isinstance(iu, dict) else iu) or ""
                if isinstance(u, str) and u:
                    urls.append(u)
        return urls
    return []


def _materialize_images(urls):
    """把本轮图片换成 pi 能直接吃的磁盘路径。

    ★ 2026-12-06 实测的 bug：原来只把 text 块拼进 -p，图片被完全丢掉，
      模型只收到一句「看看这几张图」，于是回「我没看到图」。
      而 pi 支持在 prompt 里写 @<文件> 自动把图喂给 mmproj（实测 input 2,929 token
      就准确描述了画面）。所以这里把图落盘、再把路径以 @ 引用拼进 prompt。
    """
    paths = []
    for u in urls:
        try:
            p = imgstore.to_local_path(u)          # 已是短引用
            if not p:
                ref = imgstore.put_data_url(u)     # 还是 data URL → 现落盘
                p = imgstore.to_local_path(ref) if ref else None
            if p:
                paths.append(p)
        except Exception as e:
            print("pi_engine: 图片落盘失败 %s: %s" % (str(u)[:60], e), file=sys.stderr)
    return paths


def _history_transcript(history, keep=10):
    """Pi 的 session 丢失时，用这份文字把上下文补回去（兜底，不常用）。"""
    lines = []
    for m in (history or [])[-keep:]:
        role = m.get("role")
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
        c = " ".join(str(c or "").split())
        if not c:
            continue
        who = "用户" if role == "user" else "你"
        lines.append("%s：%s" % (who, c[:400]))
    return "\n".join(lines)


def _build_argv(session_id, thinking=None, readonly=False, pi_sid=None,
                agent_dir=None, session_dir=None, tools=None):
    # ★ 2026-12-13 修既有 bug：原来 `thinking or PI_THINKING` 会把**布尔值**原样塞进命令行，
    #   subprocess 收到 True 直接 TypeError（expected str...not bool）→ 手机一勾「思考」就整轮崩。
    #   现在统一成字符串档位：True→默认档，False→off（真正关掉），字符串原样透传。
    _lvl = thinking
    if isinstance(_lvl, bool):
        _lvl = PI_THINKING if _lvl else "off"
    elif not _lvl:
        _lvl = PI_THINKING
    _lvl = str(_lvl)
    # 2026-12-28：无损诊断增强 —— 仅在 node + cli.js 启动方式下给 node 加
    # `--report-on-fatalerror`（正常路径无行为变化；V8 致命错误/OOM 时由 node 自己写一份
    # 诊断报告到 state/context/node_reports/，含 JS/native 栈与堆统计）。可用 WB_PI_NODE_DIAG=0 关。
    _node_diag = []
    try:
        if (len(PI_CMD) >= 2 and os.environ.get("WB_PI_NODE_DIAG", "1") != "0"
                and os.path.basename(str(PI_CMD[0])).lower().startswith("node")
                and str(PI_CMD[1]).lower().endswith(".js")):
            _rdir = Path(ROOT) / "state" / "context" / "node_reports"
            _rdir.mkdir(parents=True, exist_ok=True)
            _node_diag = ["--report-on-fatalerror", "--report-directory=" + str(_rdir)]
    except Exception:
        _node_diag = []
    argv = ([PI_CMD[0]] + _node_diag + list(PI_CMD[1:])) if _node_diag else list(PI_CMD)
    argv += [
        "--mode", "json",
        "--provider", PI_PROVIDER, "--model", PI_MODEL,
        "--thinking", _lvl,
        "--agent-dir", (agent_dir or (PI_AGENT_DIR_RO if readonly else PI_AGENT_DIR)),
        # ★ 沙箱 agent 目录：wb-tools + wb-coding 两套工具；readonly 时只有 wb-tools
        "--no-builtin-tools",          # ★ 安全：Pi 自带动手工具无审批，全关
        "--no-context-files",          # 别自动吃 AGENTS.md/CLAUDE.md
    ]
    # v1.0：每轮临时 agent-dir 时，session 仍写回共享目录（L4 工作记忆不丢）
    if session_dir:
        argv += ["--session-dir", str(session_dir)]
    # v1.0：工具路由白名单（仅 active；空=旧行为全量 schema）
    if tools:
        argv += ["--tools", ",".join(str(x) for x in tools if x)]
    # ★ 2026-12-13：C 上下文轮换用 —— phone 侧 session 不变，pi 侧换新会话
    if pi_sid:
        argv += ["--session-id", _safe_sid(pi_sid)]
    elif _raw_sid(session_id):
        argv += ["--session-id", _safe_sid(session_id)]
    else:
        # ★ 2026-12-11：无 session_id 的请求实测占 turn_end 的 27%（324/1213）。
        #   原来全部挂到同一个 wb-anon：手机 + 公网入口会互相串上下文，
        #   且 Pi 把它当同一个会话越写越大。改用 --no-session（官方 ephemeral）：
        #   每次一次性、不留痕，也不会在 sessions/ 下堆出上万个 anon 目录。
        argv += ["--no-session"]
    return argv + ["--system-prompt", SYSTEM_PROMPT, "-p"]


def _prepare_run_agent_dir(base_dir, run_id, readonly=False, direct_tools=None):
    """v1.0：每轮一个临时 pi agent-dir（复制 4 个小文件 + 改 mcp.json 头/exposure）。

    为什么不能改共享 mcp.json：手工 pi TUI 也用它；header 里的 ${WB_CONTEXT_RUN}
    未定义会让整条 MCP server 配置解析失败（pi 实测行为）。所以按轮生成副本：
      · X-WB-Context-Run: <run_id>  → MCP HTTP 侧做轮内护栏账本
      · routing active 时：非基础工具 deferred，基础工具 direct（tool_search 才能发现）
      · session 目录用 --session-dir 指回共享目录（同一会话的 L4 仍连续）
    返回 (agent_dir, session_dir)；失败返回 (None, None) → 调用方退回旧行为。
    """
    try:
        import context_config as _cc
        import tool_router as _tr
        base = Path(base_dir)
        run_dir = Path(ROOT) / "state" / "context" / "pi-runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        for fn in ("auth.json", "models.json", "models-store.json", "settings.json"):
            src = base / fn
            if src.exists():
                shutil.copy2(str(src), str(run_dir / fn))
        mcp = json.loads((base / "mcp.json").read_text(encoding="utf-8"))
        cfg = _cc.load()
        tcfg = cfg.get("tools") or {}
        routing_active = (str(tcfg.get("routing_mode") or "off").lower() == "active"
                          and bool(tcfg.get("enabled", True)))
        mcp2 = _tr.patch_mcp_config(mcp, readonly=readonly,
                                    routing_active=routing_active, run_id=run_id,
                                    direct_tools=direct_tools)
        (run_dir / "mcp.json").write_text(
            json.dumps(mcp2, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(run_dir), str(base / "sessions")
    except Exception as e:
        print("pi_engine: 临时 agent-dir 准备失败（本轮退回旧行为）: %r" % (e,),
              file=sys.stderr)
        return None, None


def _cleanup_run_agent_dir(agent_dir):
    try:
        if agent_dir and str(agent_dir).find("context") >= 0 and str(agent_dir).find("pi-runs") >= 0:
            shutil.rmtree(str(agent_dir), ignore_errors=True)
    except Exception:
        pass


# 2026-12-16 修复：必须独占一行 + 行首锚定。原来 `.search` 会把「不批准 abcdef12」
# 或网页/日志里夹的「approve abcdef12」也算成用户批准。
_APPROVE_RE = re.compile(
    r"(?m)^[ \t]*(?:批准|同意|approve|approval)[ \t]*[:：#]?[ \t]*([0-9a-f]{6,16})[ \t]*$", re.I)


def _auto_approve_from_user(text):
    """用户消息里出现「批准 <id>」→ 由**用户原话**触发写审批文件。

    为什么放在 pi_engine 而不是给模型一个 approve 工具：模型不能给自己发审批。
    这里只认用户消息里的明文，模型在回复里伪造不算数。
    """
    m = _APPROVE_RE.search(text or "")
    if not m:
        return ""
    sid = m.group(1)
    try:
        srv = r"<SANDBOX>/server"
        if srv not in sys.path:
            sys.path.insert(0, srv)
        import sbx
        sbx.approve(sid, by="phone-user", note=(text or "")[:160])
        print("pi_engine: 用户批准 %s（审批文件已写入）" % sid, file=sys.stderr)
        return sid
    except Exception as e:
        print("pi_engine: 自动审批失败 %s: %s" % (sid, e), file=sys.stderr)
        return ""


def _tool_name(raw):
    """Pi 里 MCP 工具可能带 mcp__wb-tools__ 前缀，手机端只认原名。"""
    n = str(raw or "")
    for p in ("mcp__wb-tools__", "mcp__wbtools__", "mcp__wb_tools__"):
        if n.startswith(p):
            return n[len(p):]
    if n.startswith("mcp__"):
        return n.split("__")[-1]
    return n


async def _run_pi_stream_once(history, max_rounds=None, temperature=None,
                              max_tokens=None, extra_system="", trace=None,
                              handoff="", pi_sid="",
                              session_id="", thinking=None, readonly=False, task_id="",
                              tools=None, run_id="", routing=None):
    """跑一次 Pi，把它的 JSONL 事件翻译成我们手机端认的 SSE 事件。

    v1.0 新增（都可缺省 → 旧行为）：
      tools   : pi --tools 白名单（基础 + 本轮选中 + tool_search）；None/[] = 不限制
      run_id  : 本轮 id（轮内护栏账本键；空=自动生成）
      routing : 路由结果（只做审计/回传，不下发 pi）
    """
    t0 = time.time()
    user_text = _last_user_text(history)
    # ★ 2026-12-06：先把本轮图片落盘换成路径，再判断「有没有内容」——
    #   只发图不打字也是合法请求，原来会因为 user_text 为空直接报「没有用户消息」。
    imgs = _materialize_images(_last_user_images(history))
    if not user_text.strip() and not imgs:
        yield {"type": "error", "message": "没有用户消息"}
        yield {"type": "done", "rounds": 0, "tools": [], "seconds": 0,
               "model": PI_MODEL, "protocol": "agent-1.2", "engine": "pi"}
        return

    # session 首次使用（历史很短）时把上下文塞进去，避免 Pi 那边是空的
    prompt = user_text
    # ★ 2026-12-13：接力块（A 产物继承 / C 轮换摘要）走**内容层**，不碰 procedure。
    #   格式固定，结束后必须用 read_file 核实路径，不许凭记忆编。
    if handoff:
        prompt = (str(handoff).strip() + "\n\n【本次指令】\n" + user_text)
    if len(history or []) <= 1:
        pass
    elif os.environ.get("WB_PI_REPLAY", "0") == "1":
        tr = _history_transcript(history)
        if tr:
            prompt = ("【之前的对话摘要】\n%s\n\n【本次问题】\n%s" % (tr, user_text))

    # ★ 用户本轮若说「批准 <id>」，在启动 Pi 之前就把审批文件写好。
    #   这样模型随后调 commit_patch 才能通过；模型自己伪造批准不算数。
    # ★ 审计 P1-1：只读（公网）会话不许有磁盘副作用 —— 原来这里无条件执行，
    #   公网会话里一条含「批准 xxxxxxxx」的文本就会写审批文件；
    #   用户粘贴的网页内容若命中该模式，也会被当成「用户批准」。
    if not readonly:
        _auto_approve_from_user(user_text)

    # ★ 图片必须以**独立 argv 位置参数**传（pi 的用法是 [--] [@files...] [messages...]）。
    #   2026-12-06 踩坑：把 "@路径" 拼进 prompt 字符串里，pi 不会展开，模型只看到
    #   一串路径文本，回「我这边没有收到图片的实际画面」。单独作为参数传才转成 image 块。
    #   实测同一张图：拼字符串→模型说没看到；独立参数→准确答出 RED-7419。
    # ---- v1.0 动态上下文：本轮 run_id / 临时 agent-dir / 工具白名单 ----
    _run_agent_dir = None
    _session_dir = None
    _tools_allow = None
    try:
        import context_config as _cc
        import context_guard as _cg
        if _cc.load().get("enabled", True):
            if not run_id:
                run_id = _cg.new_run({"sid": session_id, "readonly": bool(readonly),
                                      "task_id": str(task_id or "")})
            _base = PI_AGENT_DIR_RO if readonly else PI_AGENT_DIR
            _run_agent_dir, _session_dir = _prepare_run_agent_dir(
                _base, run_id, readonly=readonly, direct_tools=list(tools or []))
            if _run_agent_dir is not None and tools:
                _tools_allow = list(tools)
    except Exception as _e:
        print("pi_engine: v1.0 上下文运行准备失败（退回旧行为）: %r" % (_e,),
              file=sys.stderr)
        _run_agent_dir = None
        _session_dir = None
        _tools_allow = None

    # ★ 2026-12-21 实测：**不能**传 `--tools` 的 mcp__ 名单——它会把 MCP 注册表一起过滤掉，
    #   tool_search 随后对所有 deferred 工具都回 "No matching tools found."（表面上有白名单，
    #   实际缺工具回退已死）。改成只靠 per-run mcp.json 的 exposure：
    #   基础 + 本轮选中 = direct（直接声明进 L2），其余 = deferred（tool_search 可见/可加载）。
    # ★ 2026-12-21 真实验收踩坑：prompt/handoff 里带 NUL（OCR 垃圾 chunk）→ subprocess argv
    #   ValueError: embedded null character → 整轮失败。argv 是最后一道闸：先清控制字符。
    try:
        import context_manager as _cm_clean
        prompt = _cm_clean.clean_text(prompt)
        if extra_system:
            extra_system = _cm_clean.clean_text(extra_system)
    except Exception:
        prompt = str(prompt).replace("\x00", "")
        if extra_system:
            extra_system = str(extra_system).replace("\x00", "")
    argv = _build_argv(session_id, thinking, readonly=readonly, pi_sid=pi_sid,
                       agent_dir=_run_agent_dir, session_dir=_session_dir,
                       tools=None)
    if extra_system:
        argv[-1:-1] = ["--append-system-prompt", extra_system]
    if imgs:
        argv.append("--")
        argv.extend("@" + p for p in imgs)
    argv.append(prompt)

    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=ROOT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # ★ 2026-12-06：默认 64KB 行上限会让整轮任务炸在
        #   `ValueError: Separator is found, but chunk is longer than limit`
        #   —— pi 把工具结果（整篇文件/长 diff）当成一行 JSON 吐出来时必超。
        #   给到 32MB，够任何单个工具结果；真超了 readline 也只报错不崩进程（见下）。
        limit=32 * 1024 * 1024,
        env={**_ensure_provider_keys(), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1",
             # v1.0：X-WB-Context-Run 头（per-run mcp.json）由 pi 取这个环境变量
             "WB_CONTEXT_RUN": run_id or "",
             # 审计 P1-2：只读会话让 MCP server 也按只读清单暴露工具（双保险）
             **({"WB_TOOLS_READONLY": "1"} if readonly else {})},
    )

    tools_used = []
    tool_outcomes = []          # 每次 tool_execution_start/end 一一配对（同名多次不互相覆盖）
    # 2026-12-08：除了名字，还把参数和结果留下来 —— 否则 /api/tasks/{id}/trace
    # 只能告诉你「调过 3 个工具」，说不出「读了哪个文件、失败在哪一步」。
    tool_calls_log = []
    tool_results_log = []
    final_text = []
    # 2026-12-13：思考全文累计（原来推理段直接丢弃）。用途：done.reasoning 回传 +
    # 网络波动重连后从会话记录里补回来。
    final_thinking = []
    ctx_tokens = None
    usage_total = None
    rounds = 0
    settled = False
    err_text = []

    async def drain_stderr():
        try:
            while True:
                b = await proc.stderr.readline()
                if not b:
                    break
                s = b.decode("utf-8", "replace").rstrip()
                if s:
                    err_text.append(s)
                    if len(err_text) > 40:
                        err_text.pop(0)
        except Exception:
            pass

    stderr_task = asyncio.create_task(drain_stderr())
    # 2026-12-08：换成最精确的探针 —— pi 子进程的 pid。
    # 子进程退出 = 秒级判定 dead，不需要等任何超时；长任务只要还在吐事件就不会被误判。
    try:
        if _witness is not None and task_id:
            _witness.reregister(task_id, "pi_proc", {"type": "pid", "pid": proc.pid},
                                detail="pi 子进程 %s" % proc.pid)
    except Exception:
        pass
    # ★ 2026-12-09 双闸：hard_deadline=硬上限；last_progress=最近一次输出时间，
    #   从 stdout 读到任意非空行（不论是否 JSON）都算推进。readline 的等待时长
    #   = min(距空闲闸剩余, 距硬上限剩余) + 2s 余量，避免读阻塞绕过闸门。
    t_start = time.time()
    hard_deadline = t_start + PI_HARD_CAP
    last_progress = t_start
    abort_code = ""          # 中止时已给出的错误码（E_PI_IDLE / E_PI_HARD_CAP）
    # 2026-12-28：崩溃取证 —— 每 5s 采一次 pi 子进程树 RSS（含孙进程）。现有 pi_crashes.jsonl
    # 里 3 条真实 0xC0000409 只有 rc/轮数，没有内存曲线，无法区分「V8 堆 OOM」还是
    # 「Node/undici 原生 abort」。下次再崩能从 rss_peak_mb / since_last_output_s 直接判定。
    _mem = {"peak_mb": 0.0, "last_mb": 0.0, "samples": 0, "peak_at_s": 0.0}
    _mem_task = None
    try:
        import psutil as _ps
        _mp = _ps.Process(proc.pid)

        async def _sample_mem():
            while True:
                try:
                    if not _mp.is_running():
                        break
                    rss = _mp.memory_info().rss
                    try:
                        for _c in _mp.children(recursive=True):
                            try:
                                rss += _c.memory_info().rss
                            except Exception:
                                pass
                    except Exception:
                        pass
                    mb = round(rss / 1048576.0, 1)
                    _mem["last_mb"] = mb
                    _mem["samples"] += 1
                    if mb > _mem["peak_mb"]:
                        _mem["peak_mb"] = mb
                        _mem["peak_at_s"] = round(time.time() - t_start, 1)
                except Exception:
                    pass
                await asyncio.sleep(5.0)
        _mem_task = asyncio.create_task(_sample_mem())
    except Exception:
        _mem_task = None

    def _timeout_err(code, now):
        idle_ago = int(now - last_progress)
        ran = int(now - t_start)
        if code == "E_PI_IDLE":
            return {"type": "error", "error": code, "idle_seconds": idle_ago, "run_seconds": ran,
                    "message": "Pi 连续 %d 秒无输出（空闲上限 %d 秒），已中止；"
                               "最后一条输出距今 %d 秒，已跑 %d 秒"
                               % (idle_ago, PI_IDLE_TIMEOUT, idle_ago, ran)}
        return {"type": "error", "error": code, "idle_seconds": idle_ago, "run_seconds": ran,
                "message": "Pi 达到硬上限 %d 秒，已中止；最后一条输出距今 %d 秒，"
                           "已跑 %d 秒" % (PI_HARD_CAP, idle_ago, ran)}

    try:
        while True:
            now = time.time()
            gate_hit = ("E_PI_HARD_CAP" if now >= hard_deadline else
                        ("E_PI_IDLE" if last_progress + PI_IDLE_TIMEOUT <= now else ""))
            wait_s = max(0.5, min(last_progress + PI_IDLE_TIMEOUT - now,
                                  hard_deadline - now) + 2)
            if gate_hit:
                abort_code = gate_hit
                _te = _timeout_err(gate_hit, now)
                yield _te
                break
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=wait_s)
            except ValueError as e:
                # 单行 >32MB（极端大的工具结果）：明确报错退出，不要静默卡死
                yield {"type": "error", "error": "E_PI_LINE",
                       "message": "Pi 单行输出超过 32MB：%s" % str(e)[:80]}
                break
            except asyncio.TimeoutError:
                # readline 阻塞到闸门：按先到的那个闸给错误码（不再用总时长兜底）
                now = time.time()
                abort_code = ("E_PI_HARD_CAP" if now >= hard_deadline else "E_PI_IDLE")
                yield _timeout_err(abort_code, now)
                break
            if not line:
                break
            s = line.decode("utf-8", "replace").strip()
            # ★ 「推进」的定义：任意非空行都算（不论是否 JSON），刷新空闲计时
            if s:
                last_progress = time.time()
            if not s.startswith("{"):
                continue
            try:
                ev = json.loads(s)
            except Exception:
                continue
            t = ev.get("type")
            # 每收到一条 pi 事件 = 一次推进（模型出字 / 工具开始 / 工具结束都会重置空闲计时）
            try:
                if _witness is not None and task_id:
                    _witness.progress(task_id)
            except Exception:
                pass

            if t == "turn_start":
                rounds += 1
                yield {"type": "status", "text": "第 %d 轮：思考中…" % rounds}

            elif t == "message_update":
                u = ev.get("usage") or {}
                if u:
                    usage_total = u
                    ctx_tokens = u.get("totalTokens") or ctx_tokens
                ame = ev.get("assistantMessageEvent") or {}
                at = ame.get("type")
                if at == "text_delta" and ame.get("delta"):
                    final_text.append(ame["delta"])
                    yield {"type": "delta", "text": ame["delta"]}
                elif at == "thinking_delta":
                    # 2026-12-13：思考不再丢弃。流式下发 type=thinking（客户端不认就当未知事件忽略，
                    # 降级安全），同时累计进 done.reasoning —— 后端网络波动断开重连时也能补回。
                    _tk = ame.get("delta") or ""
                    if _tk:
                        final_thinking.append(_tk)
                        yield {"type": "thinking", "text": _tk}

                elif at == "toolcall_start":
                    yield {"type": "status",
                           "text": "第 %d 轮：准备调用 %s…"
                                   % (rounds, _tool_name(ame.get("toolName")))}

            elif t == "tool_execution_start":
                name = _tool_name(ev.get("toolName"))
                tools_used.append(name)
                tool_outcomes.append({"name": name, "ok": None})
                try:
                    _args = json.dumps(ev.get("args") or {}, ensure_ascii=False)[:300]
                except Exception:
                    _args = ""
                tool_calls_log.append({"name": name, "args": _args, "round": rounds})
                yield {"type": "tool_call", "name": name,
                       "args": ev.get("args") or {}, "round": rounds,
                       "repaired": False}

            elif t == "tool_execution_end":
                name = _tool_name(ev.get("toolName"))
                res = ev.get("result") or {}
                is_err = bool(ev.get("isError"))
                chars = 0
                preview = ""
                try:
                    content = res.get("content") or []
                    text = "".join(c.get("text", "") for c in content
                                   if isinstance(c, dict))
                    chars = len(text)
                    preview = text[:160]
                    # 2026-12-20：兜底看一份工具业务结果里的 ok=false（旧版 MCP
                    # server 不设 isError，业务失败会被当成功）。isError 仍然优先。
                    try:
                        _payload = json.loads(text) if text.lstrip().startswith("{") else None
                        if isinstance(_payload, dict) and _payload.get("ok") is False:
                            is_err = True
                    except Exception:
                        pass
                except Exception:
                    pass
                yield {"type": "tool_result", "name": name,
                       "ok": not is_err, "outcome": "failed" if is_err else "ok",
                       "chars": chars, "ms": ev.get("durationMs") or 0,
                       "preview": preview}
                tool_results_log.append({"name": name, "ok": not is_err,
                                         "outcome": "failed" if is_err else "ok",
                                         "chars": chars, "ms": ev.get("durationMs") or 0,
                                         "text": preview})
                for _o in reversed(tool_outcomes):
                    if _o["name"] == name and _o["ok"] is None:
                        _o["ok"] = not is_err
                        break
                else:
                    tool_outcomes.append({"name": name, "ok": not is_err})

            elif t == "message_end":
                m = ev.get("message") or {}
                if m.get("role") == "assistant":
                    c = m.get("content")
                    if isinstance(c, list):
                        txt = "".join(x.get("text", "") for x in c
                                      if isinstance(x, dict) and x.get("type") == "text")
                    else:
                        txt = str(c or "")
                    if txt.strip():
                        final_text = [txt]     # 权威全文覆盖增量

            elif t == "agent_settled":
                settled = True
                break

    except asyncio.TimeoutError:
        yield {"type": "error", "message": "等待 Pi 输出超时"}
    finally:
        try:
            if proc.returncode is None:
                # ★ 2026-12-09：杀整棵进程树（Toolhelp32 递归 TerminateProcess），
                #   pi spawn 的孙进程一起死，不留孤儿；沙箱里 taskkill 被禁故不用它。
                #   失败时退回原来的单进程 kill。
                if sys.platform == "win32":
                    _kill_tree_win(proc.pid)
                if proc.returncode is None:
                    proc.kill()
        except Exception:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=10)
        except Exception:
            pass
        stderr_task.cancel()
        if _mem_task is not None:
            _mem_task.cancel()
        _cleanup_run_agent_dir(_run_agent_dir)

    rc = proc.returncode
    text = "".join(final_text).strip()
    # ★ 2026-12-22：进程秒崩（0xC0000409 / 3221226505）以前只留一句「退出码 x」，
    #   stderr 尾巴直接丢了 → 事后查不出崩在哪。现在落一条崩溃证据到
    #   state/context/pi_crashes.jsonl（stderr 尾 + prompt/会话规模 + 轮数），
    #   并把 stderr 尾带进错误消息，手机端也能看到。
    _crash_ev = None
    if rc not in (None, 0):
        try:
            import context_metrics as _cmet3   # noqa: F401  确保 state/context 已就绪
        except Exception:
            pass
        try:
            _cpath = Path(ROOT) / "state" / "context" / "pi_crashes.jsonl"
            _crash_ev = {
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "rc": rc,
                "hex": ("0x%X" % (rc & 0xFFFFFFFF)),
                "seconds": round(time.time() - t0, 1), "rounds": rounds,
                "settled": bool(settled), "abort_code": abort_code,
                "session_id": session_id, "pi_sid": pi_sid,
                "task_id": task_id, "run_id": run_id,
                "prompt_chars": len(prompt or ""), "handoff_chars": len(handoff or ""),
                "history_msgs": len(history or []),
                "stderr_tail": err_text[-6:],
                # 2026-12-28 新增取证字段（旧记录没有，读的时候按 .get 处理）
                "rss_peak_mb": _mem.get("peak_mb"), "rss_last_mb": _mem.get("last_mb"),
                "rss_samples": _mem.get("samples"), "rss_peak_at_s": _mem.get("peak_at_s"),
                "since_last_output_s": round(time.time() - last_progress, 1),
            }
            try:
                import psutil as _ps2
                _crash_ev["sys_avail_mb"] = int(_ps2.virtual_memory().available / 1048576)
            except Exception:
                pass
            _cpath.parent.mkdir(parents=True, exist_ok=True)
            with open(_cpath, "a", encoding="utf-8") as _f:
                _f.write(json.dumps(_crash_ev, ensure_ascii=False) + "\n")
            print("pi_engine: Pi 非正常退出 rc=%s 0x%X 轮数=%d 秒=%.1f stderr=%s"
                  % (rc, rc & 0xFFFFFFFF, rounds, _crash_ev["seconds"],
                     " | ".join(err_text[-2:])[:400]), file=sys.stderr)
        except Exception as _e:
            print("pi_engine: 崩溃证据落盘失败: %r" % (_e,), file=sys.stderr)
    _err_tail = (" | ".join(err_text[-3:]))[:300]
    if not settled and not text:
        yield {"type": "error",
               "returncode": rc,
               "message": "Pi 未正常结束（可能失败，退出码 %s）：%s"
                          % (rc if rc is not None else "被杀", _err_tail or "无输出")}
    # ★ P2：子进程非 0 退出不当成功。超时中止已有专属错误事件（abort_code 非空），
    #   这里只补「其余非 0 退出码」的错误事件；done 事件里也记账 returncode。
    if not settled and not abort_code and rc not in (None, 0):
        yield {"type": "error", "error": "E_PI_NONZERO_EXIT", "returncode": rc,
               "message": "Pi 子进程退出码 %s（非正常结束，不当成功处理）%s"
                          % (rc, ("：" + _err_tail) if _err_tail else ""),
               "crash_logged": bool(_crash_ev)}

    # 2026-12-08：任务 ↔ 会话映射（task_id 由 wb_api 队列传入；直连请求为空串）
    try:
        import agent_log as _alog
        _alog.write_map(task_id=task_id or "", session_id=session_id or "",
                        sid=_safe_sid(session_id), engine="pi", event="turn_end",
                        rounds=rounds, tools=tools_used[:40],
                        seconds=round(time.time() - t0, 1),
                        answer_chars=len(text), model=PI_MODEL,
                        readonly=bool(readonly), error=("" if settled or text else "未正常结束"))
        # 再把这一轮的工具明细按 agent_log 的标准格式落一份，
        # 这样 /api/tasks/{id}/trace 能直接按 task_id 查到「调了哪些工具、哪个失败了」。
        _alog.write({
            "task_id": task_id or "",
            "session_id": session_id or "",
            "engine": "pi",
            "model": PI_MODEL,
            "question": user_text[:300],
            "history_msgs": len(history or []),
            "rounds": rounds,
            "seconds": round(time.time() - t0, 1),
            "answer_chars": len(text),
            "tool_calls": tool_calls_log,
            "tool_results": tool_results_log,
            "gates": [], "compaction": [], "notices": [],
            "routing": routing if isinstance(routing, dict) else None,
            "context_tokens": ctx_tokens or 0,
            "usage": usage_total or {},
            "error": "" if settled or text else "未正常结束",
        })
    except Exception:
        pass

    # ---- v1.0：轮内护栏汇总 + 观测埋点（done 事件带 guard）----
    _gstats = {}
    try:
        import context_guard as _cg2
        import context_metrics as _cmet
        if run_id:
            _gstats = _cg2.run_stats(run_id)
        _cmet.record("turn_done", context_tokens=ctx_tokens or 0, rounds=rounds,
                     tools=tools_used[:60], seconds=round(time.time() - t0, 1),
                     run_id=run_id or "", readonly=bool(readonly),
                     engine="pi", model=PI_MODEL, returncode=rc,
                     raw_tool_tokens=_gstats.get("raw_tool_tokens", 0),
                     delivered_tool_tokens=_gstats.get("delivered_tool_tokens", 0),
                     single_exceeded=_gstats.get("single_exceeded", 0),
                     externalized=_gstats.get("externalized", 0),
                     turn_limit_hit=_gstats.get("turn_limit_hit", 0))
        _cmet.refresh()
    except Exception:
        pass

    # ★ 审计 P2-2：原来这里把每个工具一律写成 ok=True，失败被掩盖（手机端看不出工具挂了）。
    #   2026-12-16 再修：同名多次调用/没收到 end 的调用不能按名字取「最后一次」或默认 True。
    yield {"type": "done",
           "rounds": rounds,
           "tools": [{"name": o["name"], "ok": o["ok"]} for o in tool_outcomes],
           "seconds": round(time.time() - t0, 1),
           "context_tokens": ctx_tokens or 0,
           "usage": usage_total or {},
           "model": PI_MODEL,
           "protocol": "agent-1.2",
           "engine": "pi",
           "answer_chars": len(text),
           # 2026-12-13：思考全文随 done 一起回传（原来只有 answer_chars）
           "reasoning": "".join(final_thinking),
           "reasoning_chars": len("".join(final_thinking)),
           "ungrounded": [],
           "run_id": run_id or "",
           "guard": _gstats,
           "tools_allow": _tools_allow or [],
           "returncode": proc.returncode}


async def run_pi_stream(history, max_rounds=None, temperature=None,
                        max_tokens=None, extra_system="", trace=None,
                        handoff="", pi_sid="",
                        session_id="", thinking=None, readonly=False, task_id="",
                        tools=None, run_id="", routing=None):
    """外层包装：Pi 进程**秒崩**时自动重试（默认最多 2 次尝试）。

    2026-12-22 实测：同一会话、同一上下文，09:53:44 那轮 Pi 子进程 3.3 秒以
    3221226505（0xC0000409）退出、0 轮 0 字；90 秒后重发同一句话就一切正常。
    这种原生层瞬时崩溃不该让用户「装作没发生/自己重发」。
    只在**完全没产出**时重试（0 轮 + 没吐过任何 delta/tool/status），
    已经出过字/调过工具就不重试——免得重复副作用（写文件、提交补丁）。
    重试次数可用 WB_PI_CRASH_RETRIES 调（0 = 关闭重试）。
    """
    try:
        _tries = 1 + max(0, int(os.environ.get("WB_PI_CRASH_RETRIES", "1")))
    except Exception:
        _tries = 2
    _kw = dict(max_rounds=max_rounds, temperature=temperature, max_tokens=max_tokens,
               extra_system=extra_system, trace=trace, handoff=handoff,
               pi_sid=pi_sid, session_id=session_id, thinking=thinking,
               readonly=readonly, task_id=task_id, tools=tools, run_id=run_id,
               routing=routing)
    _attempt = 0
    while True:
        _attempt += 1
        _held = []          # 暂存本轮 error 事件（要等看到 done 才决定放不放）
        _saw_work = False   # 是否出过字 / 调过工具 / 有过轮次
        _retry_rc = None
        async for ev in _run_pi_stream_once(history, **_kw):
            _t = ev.get("type")
            if _t == "error":
                _held.append(ev)
                continue
            if _t == "done":
                _rc = ev.get("returncode")
                _rounds = int(ev.get("rounds") or 0)
                if (_held and _rc not in (None, 0) and _rounds == 0
                        and not _saw_work and _attempt < _tries):
                    # v2.0 Phase 1：副作用门。账本里已有非 READ 工具 intent/结果时，
                    # 即使 stdout 没看到 tool 事件（工具在独立 MCP 进程执行）也不得重试。
                    _fx_block = False
                    try:
                        import effect_ledger as _el
                        _fx_block = _el.run_has_effects(run_id) or (
                            _el.task_has_effects(task_id) if task_id else False)
                    except Exception:
                        _fx_block = True   # 读不到账本按"可能有副作用"处理
                    if not _fx_block:
                        _retry_rc = _rc
                        break
                for _h in _held:
                    yield _h
                yield ev
                return
            if _t in ("delta", "tool_call", "tool_result", "thinking", "assistant"):
                _saw_work = True
            elif _t == "status":
                # 「第 N 轮：思考中…」说明已经进到轮次里了，算有产出
                if "轮" in str(ev.get("text") or ""):
                    _saw_work = True
            yield ev
        if _retry_rc is None:
            return
        yield {"type": "status",
               "text": "Pi 进程异常退出（退出码 %s / 0x%X，0 轮无产出），自动重试第 %d 次…"
                       % (_retry_rc, _retry_rc & 0xFFFFFFFF, _attempt)}
        try:
            print("pi_engine: 秒崩自动重试 att=%d rc=%s sid=%s"
                  % (_attempt, _retry_rc, session_id), file=sys.stderr)
        except Exception:
            pass


if __name__ == "__main__":
    # 自测：python pi_engine.py "问题"
    import sys

    async def _t():
        q = sys.argv[1] if len(sys.argv) > 1 else "用一句话解释复利。"
        hist = [{"role": "user", "content": q}]
        async for ev in run_pi_stream(hist, session_id="selftest"):
            t = ev.get("type")
            if t == "delta":
                print(ev["text"], end="", flush=True)
            elif t in ("tool_call", "tool_result"):
                print("\n[%s] %s" % (t, ev.get("name")), flush=True)
            elif t == "status":
                print("\n[status] %s" % ev.get("text"), flush=True)
            elif t in ("error", "done"):
                print("\n[%s] %s" % (t, json.dumps(
                    {k: v for k, v in ev.items() if k != "tools"},
                    ensure_ascii=False)[:300]), flush=True)

    asyncio.run(_t())
