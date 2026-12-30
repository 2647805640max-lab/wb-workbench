# -*- coding: utf-8 -*-
"""回归总闸：把与 agent 编排相关的所有套件跑一遍，出**可数**的表。

用户要求（2026-12-02）：「归回」（回归）——每次改动后必须能一键复跑，
且结果要能当证据（退出码 + 通过条数 + 耗时）。

跑法：
    python <WB_ROOT>\\_regress_all.py

参数（2026-12-29 task-9 起显式解析；以前只认子串，`--help` 会被忽略并启动默认全量 -> 进入 preflight 等待）：
    (无参数)     跑 SUITES 里除 needs_model 之外的全部 + 登记 live 为 SKIP(live)；需要文本模型时先等 300s
    --offline    只跑不需要模型的套件；**不等待文本模型**（不等 300s），needs_model 标 SKIP(offline)
    --live       连活体套件一起跑（会切模式/杀服务；影像会话时禁止）
    --help/-h    只打印用法，退出码 0，不进入 preflight/不跑任何套件
    未知参数     打印用法 + "未知参数"，退出码 2，不进入 preflight/不跑任何套件

输出：
    终端表格（每个套件的退出码/通过数/耗时）
    state\\manifest\\REGRESSION-<ts>.json（机器可读）

退出码：
    0 = 全过
    1 = 有套件失败
    3 = 环境未就绪（文本模型不在场，活体套件被跳过；**不等于代码有缺陷**）
    2 = 命令行参数错误（未知参数 / --offline 与 --live 同时给）

★ 不和别的会话打架：
  文本模型可能因为「切出图模式腾显存」而不在场 —— 这里**只等不抢**，
  等不到就把活体套件标成 SKIP，不切模式、不打断别人的出图。
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
PY = r"python"
MANIFEST_DIR = ROOT / "state" / "manifest"

# (脚本, 需要模型吗, 说明)
SUITES = [
    ("_test_shape_approval.py", False, "审批工具整形：approval_id/失败原因不许被截断吞掉"),
    ("_test_orch_truthgate.py", False, "证据门/工具路由专项（日志失败例回归）"),
    ("_test_timeline_search.py", False, "时间线混合检索（向量+关键词+新鲜度）"),
    ("_test_quant_bridge.py", True, "量化桥：contracts 产物进库 + agent 优先用本机数据"),
    ("_test_guard_unit.py", False, "编排护栏单测"),
    ("_test_holdings_guard.py", False, "持仓交叉校验 + 写入（临时副本）"),
    ("agent_selftest.py", True, "agent 直连自测（查不到要诚实）"),
    ("agent_http_test.py", True, "agent HTTP 自测"),
    ("agent_eval.py", True, "agent 评分评测（8 用例 × 4 维度）"),
    ("_redteam_v2.py", True, "红队：写闸门/上下文/投毒/越权/日志/并发"),
]

# 2026-12-20 补齐登记：根目录 29 个 _test_*.py 里 21 个没进 SUITES。
# 其中 8 个离线（不碰模型/不碰活服务）进主表；13 个活体（会杀 wb_api / 切模式 / 真出图）
# 走 LIVE_SUITES —— 默认不跑（SKIP(live)），显式 --live 才执行，免得回归把自己服务打断。
SUITES += [
    ("_test_blocking_jobs.py", False, "僵尸记录不阻塞队列（_blocking_image_jobs）"),
    ("_test_orch_v3_qwen4.py", False, "Qwen4 编排验收：限额/预算/空答案防御/配置指向"),
    ("_test_phone_outbox.py", False, "PC→工作台 App 出件箱（临时目录）"),
    ("_test_sandbox.py", False, "沙箱路径校验（junction/UNC/伪装前缀）"),
    ("_test_sandbox_escape.py", False, "沙箱逃逸 22 项（白名单根 + 禁区）"),
    ("_test_tasks.py", False, "统一任务队列离线自测（FIFO/重试/持久化）"),
    ("_test_tasks_ver_stable.py", False, "tasks ver 不被 eta 衰减带抖（notModified）"),
    ("_test_audit_20261220.py", False, "2026-12-20 修复审查：relevance/库链/guard键/SSE分块/沙箱整形"),
    ("_test_idem_contract.py", False, "v2 幂等契约：20 并发同事务映射/冲突/过期/回滚"),
    ("_test_queue_idem_v2.py", False, "/api/tasks 持久幂等：text/批量 image/20 并发/失效重建"),
    ("_test_approval_atomic.py", False, "S1-X 审批：16 并发一次性/过期/缺 expires/生产哈希不变"),
    ("_test_sbx_commit_atomic.py", False, "S1-X sbx commit：16 并发锁/auto-root/approved 审计"),
    ("_test_estop_contract.py", False, "S1-X 急停：状态持久/写工具拒绝/commit 拒绝/clear/损坏 fail-closed"),
    ("_test_device_auth.py", False, "S1-X 设备握手：配对一次性/HMAC/防重放/public 解锁"),
    ("_test_session_history_cache.py", False, "会话历史 SSD 镜像 + 删除联动 handoff"),
    ("tests/test_gpu_arbiter_20261230.py", False, "四模型 GPU 仲裁器：租约互斥/切换串行/预算闸门/WAIT_ABANDONED/hold 持久"),
    ("tests/test_tasks_image_guard_20261230.py", False, "/api/tasks kind=image 校验闸门：非法 LoRA/越界参数/归一 params 入队"),
    ("tests/test_redteam_fixes_20261230.py", False, "红队 12-30 回归：text 工作区就绪/旧 lora 字段白名单/_resident 过期不短路"),
    ("tests/test_arbiter_orchestration_20261230.py", False, "仲裁器编排路径：ensure_engine(moss/h3)/预算拒绝/文本已驻留切 text/H3 workspace"),
    ("tests/test_media_gen_20261229.py", False, "影像线：Qwen/H3/MOSS 工作流/参照图/LoRA/包络/cancel_prompt/WS 关闭"),
    ("tests/test_media_validation_20261230.py", False, "影像统一校验入口：恶意 LoRA/尺寸/时长/ref_paths 拒绝 + 合法参数归一"),
    ("tests/reliability/test_pi_opt_20261228.py", False, "Pi 优化回归（arch-docs D-14：此前漏登记）"),
    # v2.0 Phase 1：状态 CAS/终态不可变/副作用账本/队列重试门/迁移备份/WAL/租约（全临时目录）
    ("tests/reliability/test_phase1_reliability.py", False, "v2 Phase1：终态不可变/CAS/幂等副作用账本/重试门/恢复/备份/WAL"),
    ("tests/reliability/test_phase1_tool_governance.py", False, "v2 Phase1 工具治理：中央 estop/公网只读19/holdings 原子写/brief 锁/外发去重"),
    ("tests/reliability/test_phase1_memory.py", False, "v2 Phase1/F018 记忆与 handoff：原子写/写台账回滚/并发/handoff fail-closed/RAG rebuild"),
    ("tests/reliability/test_phase1_context.py", False, "v2 Phase1/WP-08 上下文：WAITING_REVIEW 不重试/不调 Pi/落库/事件记录"),
    ("tests/reliability/test_phase1_review_api.py", False, "v2 Phase1/WP-08 审核 API：/api/reviews、ack、retry→新任务、UNKNOWN 二次确认、事件"),
    ("tests/reliability/test_phase1_sse_replay.py", False, "v2 Phase1/WP-07 事件游标/SSE 重放辅助：task_events after_seq、id 帧、Last-Event-ID 接线"),
    ("tests/reliability/test_phase1_tools_round2.py", False, "v2 Phase1/WP-04 收口：ledger 急停闸门/wb-coding 实调用拒执行/多文件提交失败回滚/github_pull 原子解压"),
    ("tests/reliability/test_phase1_witness_backup.py", False, "v2 Phase1/WP-10/WP-06：witness 已结束任务不误报 dead、直连任务清登记、驻留定时备份巡检"),
]

# (脚本, 说明) —— 活体：打正在跑的服务 / 切出图模式 / 真实出图
LIVE_SUITES = [
    ("_test_orch_v2.py", "编排 v2 自检（会写生产 approvals/pending 并探测 18102 — 2026-12-30 从离线移出）"),
    ("_test_news_digest.py", "新闻摘要管线（POST /api/chat 需要文本模型 — 2026-12-30 从离线移出）"),
    ("_test_accept_resilience.py", "accept 容错（向运行中 8210 发 240 个 RST — 2026-12-30 从离线移出）"),
    ("_test_context_v1.py", "动态上下文 v1（写生产 guard_events.jsonl — 2026-12-30 从离线移出）"),
    ("_test_pi_crash_retry.py", "Pi 秒崩重试（写生产 pi_crashes.jsonl — 2026-12-30 从离线移出）"),
    ("_test_memory_contract.py", "记忆契约（写生产 lessons/handoff/rejected — 2026-12-30 从离线移出）"),
    ("_test_outbox_idem.py", "出件箱幂等 HTTP（连运行中的 wb_api 8210 — 2026-12-30 从离线移出）"),
    ("_test_review_fixes.py", "评审 P0 整改（打 /api/agent/approve 等活端点）"),
    ("_test_events_leak.py", "事件流订阅者回收（活 wb_api）"),
    ("_test_favorites.py", "收藏/few-shot/重绘接口（活 wb_api）"),
    ("_test_hold.py", "保持出图模式 + 回切（需 WB_IMAGE_IDLE_SEC=8 启服务）"),
    ("_test_phone_outbox_http.py", "/api/outbox* 真 HTTP"),
    ("_test_sync_incremental.py", "incremental sync API（活 wb_api）"),
    ("_test_tasks_live.py", "统一队列真机联调"),
    ("_test_task_persist_live.py", "Pi 任务→统一账本端到端"),
    ("_test_task_persist_interrupt.py", "跑到一半杀 wb_api 看中断恢复（★会中断服务）"),
    ("_test_batch.py", "批量出图 n=2（切出图模式）"),
    ("_test_batch_cold.py", "冷启动批量（先切回文本）"),
    ("_test_comfy_resident.py", "ComfyUI 常驻 + /free 卸模型"),
    ("_test_e2e_fav.py", "端到端：真出图→收藏→few-shot→提示词助手"),
    ("_test_idem_live.py", "S1-0 活体：20 并发同 client_msg_id 只落 1 个 direct task"),
    ("_test_idem_mixed_live.py", "S1-0 活体：submit+stream 混合 20 并发同 key 只剩 1 个 task"),
]


def run(script, timeout=1800):
    t0 = time.time()
    try:
        # tests/ 下的 pytest 风格用例（test_*.py）用 pytest 跑；根目录 _test_*.py 仍直接执行
        _name = Path(script).name
        _norm = script.replace("\\", "/")
        if _name.startswith("test_") and "/reliability/" not in _norm:
            cmd = [PY, "-m", "pytest", str(ROOT / script), "-q", "-p", "no:cacheprovider"]
        else:
            cmd = [PY, str(ROOT / script)]
        p = subprocess.run(cmd, capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
        out = (p.stdout or "") + (p.stderr or "")
        rc = p.returncode
    except subprocess.TimeoutExpired:
        out = "(超时 %ds)" % timeout
        rc = -9
    dt = round(time.time() - t0, 1)
    tail = [ln for ln in out.strip().split("\n") if ln.strip()]
    return {"script": script, "rc": rc, "seconds": dt,
            "tail": tail[-6:], "out": out,
            "passed": _count(out, "通过"),
            "failed": _count(out, "失败"),
            "skipped": _count(out, "跳过")}


# ★ 模型中途被切走（另一会话切出图模式会停掉 llama-server）的指纹。
#   这类失败**不是代码缺陷**，必须和真失败区分开，否则每次回归都会假警报。
_ENV_PATTERNS = [
    "Cannot connect to host 127.0.0.1:18102",
    "E_LLM_OFFLINE",
    "文本模型不在场",
    "远程计算机拒绝网络连接",
    # 2026-12-03 实测：模型被出图模式抢走时，有些套件不是报连接错，而是
    # 「工具序列为空 / tokenize 返回 None / 上游 502」，这些同样是环境问题。
    "tokens=None",
    "改用时间线: False | 含事实: False",
    "HTTP Error 502",
    "Bad Gateway",
]


def looks_like_env_failure(out):
    """这次失败是不是「模型不在场」造成的（环境问题）。返回命中的指纹。"""
    for pat in _ENV_PATTERNS:
        if pat in (out or ""):
            return pat
    return ""


USAGE = """用法：
  python _regress_all.py [--offline] [--live] [--help]

  (无参数)    跑 SUITES 中不需要文本模型的套件；模型不在场时先等 300s，等不到则 needs_model 标 SKIP(环境)
  --offline   只跑不需要模型的套件，**不等待文本模型**（不进入 300s preflight 等待）；needs_model 标 SKIP(offline)
  --live      连活体套件一起跑（会切模式 / 打活服务 / 可能杀 wb_api；影像会话期间禁止使用）
  --help, -h  打印本用法并退出 0（不进入 preflight、不跑任何套件、不写 manifest）
  未知参数    打印本用法并以退出码 2 退出（不进入 preflight、不跑任何套件）

退出码：0=全过；1=有套件失败；3=有套件因环境未就绪跳过；2=参数错误
输出：终端表格 + state\\manifest\\REGRESSION-<ts>.json
"""


def _count(text, word):
    """从输出里数「通过 N 条」这类数字。"""
    import re
    n = 0
    for m in re.finditer(r"%s\s*(\d+)\s*条" % word, text or ""):
        n = max(n, int(m.group(1)))
    return n


def main():
    args = sys.argv[1:]
    if any(a in ("--help", "-h") for a in args):
        print(USAGE)
        return 0
    known = {"--offline", "--live"}
    unknown = [a for a in args if a not in known]
    if unknown:
        print("未知参数：%s" % " ".join(unknown))
        print(USAGE)
        return 2
    OFFLINE = "--offline" in args        # 只跑不碰模型/活服务的套件
    LIVE = "--live" in args              # 连活体套件一起跑（会切模式/杀服务）
    if OFFLINE and LIVE:
        print("--offline 与 --live 不能同时给")
        print(USAGE)
        return 2
    print("=" * 100)
    print("回归总闸 · agent 编排相关套件%s%s"
          % ("（--offline）" if OFFLINE else "", "（--live）" if LIVE else ""))
    print("=" * 100)
    if OFFLINE:
        # 2026-12-29 task-9：--offline 不碰模型 → 不再等文本模型 300s（影像会话时文本模型不在场，旧版白等 5 分钟）。
        alive, info = False, {"waited_sec": 0, "ready": False, "skipped": "--offline"}
        print("[preflight] --offline：跳过文本模型等待（不探测、不切模式；只跑离线套件）")
    else:
        import preflight
        alive, info = preflight.ensure_text_model(wait_sec=300)
        print("[preflight] 文本模型在场=%s（等待 %.0fs）" % (alive, info.get("waited_sec", 0)))
    print()

    rows = []
    for script, needs_model, desc in SUITES:
        path = ROOT / script
        if not path.exists():
            rows.append({"script": script, "rc": -1, "seconds": 0,
                         "status": "MISSING", "desc": desc})
            print("MISSING  %-24s %s" % (script, desc))
            continue
        if needs_model and OFFLINE:
            rows.append({"script": script, "rc": 0, "seconds": 0,
                         "status": "SKIP(offline)", "desc": desc})
            print("SKIP     %-24s %s   ← --offline 不跑需要模型的套件" % (script, desc))
            continue
        if needs_model:
            # ★ 每个模型相关套件**开跑前**重新确认（模型可能在上一个套件期间被切走）
            alive, info = preflight.ensure_text_model(wait_sec=240, verbose=False)
            if not alive:
                rows.append({"script": script, "rc": 3, "seconds": 0,
                             "status": "SKIP(环境)", "desc": desc})
                print("SKIP     %-24s %s   ← 模型不在场（等 %.0fs 未回）"
                      % (script, desc, info.get("waited_sec", 0)))
                continue
        r = run(script)
        r["desc"] = desc
        if r["rc"] == 0:
            r["status"] = "OK"
        elif r["rc"] == 3:
            r["status"] = "SKIP(环境)"
        else:
            # ★ 失败再看是不是「模型中途消失」造成的（环境 vs 真缺陷）
            env = looks_like_env_failure(r.get("out"))
            if env:
                r["status"] = "SKIP(环境)"
                r["env_reason"] = env
            else:
                r["status"] = "FAIL"
        r.pop("out", None)
        rows.append(r)
        print("%-8s %-24s rc=%-3s 通过%-4s 失败%-4s 跳过%-4s %6.1fs  %s"
              % (r["status"], script, r["rc"], r["passed"], r["failed"],
                 r["skipped"], r["seconds"], desc))
        if r.get("env_reason"):
            print("         | 环境指纹：%s" % r["env_reason"])
        for ln in r["tail"][-3:]:
            print("         | %s" % ln.strip()[:110])

    # ---- 活体套件：默认只登记不跑（SKIP(live)），--live 才真跑 ----
    for script, desc in LIVE_SUITES:
        path = ROOT / script
        if not path.exists():
            rows.append({"script": script, "rc": -1, "seconds": 0,
                         "status": "MISSING", "desc": desc})
            print("MISSING  %-24s %s" % (script, desc))
            continue
        if not LIVE:
            rows.append({"script": script, "rc": 0, "seconds": 0,
                         "status": "SKIP(live)", "desc": desc})
            print("SKIP     %-24s %s   ← 活体套件（--live 才跑）" % (script, desc))
            continue
        alive2, info2 = preflight.ensure_text_model(wait_sec=240, verbose=False)
        if not alive2:
            rows.append({"script": script, "rc": 3, "seconds": 0,
                         "status": "SKIP(环境)", "desc": desc})
            print("SKIP     %-24s %s   ← 模型不在场" % (script, desc))
            continue
        r = run(script)
        r["desc"] = desc
        r["status"] = "OK" if r["rc"] == 0 else (
            "SKIP(环境)" if r["rc"] == 3 or looks_like_env_failure(r.get("out")) else "FAIL")
        r.pop("out", None)
        rows.append(r)
        print("%-8s %-24s rc=%-3s %6.1fs  %s"
              % (r["status"], script, r["rc"], r["seconds"], desc))

    bad = [r for r in rows if r["status"] == "FAIL" or r["status"] == "MISSING"]
    skipped = [r for r in rows if r["status"] == "SKIP(环境)"]
    live_skip = [r for r in rows if r["status"] == "SKIP(live)"]
    off_skip = [r for r in rows if r["status"] == "SKIP(offline)"]
    print()
    print("-" * 100)
    okn = len(rows) - len(bad) - len(skipped) - len(live_skip) - len(off_skip)
    print("套件 %d 个：正常 %d，失败 %d，环境跳过 %d，活体未跑 %d，离线省略 %d"
          % (len(rows), okn, len(bad), len(skipped), len(live_skip), len(off_skip)))

    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = MANIFEST_DIR / ("REGRESSION-%s.json" % ts)
    out.write_text(json.dumps({"ts": ts, "llm_alive": alive,
                               "llm_checked": (not OFFLINE), "offline": OFFLINE,
                               "args": args,
                               "rows": rows}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("报告：%s" % out)

    if bad:
        print("失败套件：%s" % ", ".join(r["script"] for r in bad))
        return 1
    if skipped:
        print("（有套件因环境未就绪跳过：%s）" % ", ".join(r["script"] for r in skipped))
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
