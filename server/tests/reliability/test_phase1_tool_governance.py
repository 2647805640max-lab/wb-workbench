# -*- coding: utf-8 -*-
"""v2.0 Phase 1 工具治理专项（全临时文件/目录，不触发真实外发/子进程/生产 estop）。

跑法：python tests\reliability\test_phase1_tool_governance.py
覆盖：
  G1 中央 estop 闸门：READ 工具放行；send_to_phone / brief_refresh / edit_file /
     run_sandboxed / github_pull 在急停时统一 E_EMERGENCY_STOP（不落盘/不启动）
  G2 旧 custom agent 公网白名单收紧为 19 个只读工具（无 write/exec/external）
  G3 holdings_import 原子落盘：写入成功、JSON 完整、备份存在
  G4 brief_refresh 跨进程锁：fresh lock → already_running；stale lock 且无脚本 → 清理并报失败
  G5 send_to_phone 内容去重：同任务同参数重复调用→缓存命中（不重复写账本执行）
"""
import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import uuid
from pathlib import Path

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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_toolgov_"))
    old_estop = os.environ.get("WB_ESTOP_FILE")
    old_db = os.environ.get("WB_TASKS_DB")
    old_brief = None
    old_holdings = None
    try:
        # isolated stop file + task DB before importing tools/agent
        os.environ["WB_ESTOP_FILE"] = str(tmp / "estop.json")
        os.environ["WB_TASKS_DB"] = str(tmp / "tasks.db")
        import estop, tools, effect_ledger, holdings_import, importlib
        import agent
        import tasks
        tasks.DB_PATH = Path(os.environ["WB_TASKS_DB"]); tasks.init()
        effect_ledger.DB_PATH = tasks.DB_PATH; effect_ledger.RUNS_DIR = tmp / "runs"; effect_ledger.RUNS_DIR.mkdir()

        # G2 whitelist
        ro19 = {"search_notes", "web_search", "fetch_url", "read_file", "list_dir", "search_files",
                "search_prompts", "read_holdings", "fetch_news", "search_timeline", "read_rules",
                "truth_check", "picture_check", "search_memory", "get_runtime_info", "read_output",
                "sandbox_status", "list_pending", "show_patch"}
        chk("G2a PUBLIC_ALLOWED == 19 个 READ 工具", len(ro19) == 19 and agent.PUBLIC_ALLOWED == ro19,
            sorted(agent.PUBLIC_ALLOWED - ro19) + sorted(ro19 - agent.PUBLIC_ALLOWED))
        chk("G2b 公网旧 loop 不再含 write/exec/external",
            not ({"write_holdings", "commit_patch", "run_sandboxed", "edit_file", "github_pull",
                  "send_to_phone", "brief_refresh"} & agent.PUBLIC_ALLOWED))

        # G1 estop central gate
        try:
            estop.clear()
        except Exception:
            pass
        estop.activate("toolgov-test", "unit")
        for nm, args in [("send_to_phone", {"text": "x"}), ("brief_refresh", {}),
                         ("edit_file", {}), ("run_sandboxed", {"command": "echo hi"}),
                         ("github_pull", {"repo": "x/y"}), ("commit_patch", {})]:
            ok, r = tools.run_tool(nm, args)
            chk("G1 %s 急停时被中央闸门拒绝 E_EMERGENCY_STOP" % nm,
                (not ok) and r.get("code") == "E_EMERGENCY_STOP" and r.get("emergency_stop") is True,
                (ok, r.get("code"), r.get("error")))
        ok, r = tools.run_tool("list_pending", {})
        chk("G1 READ 工具 list_pending 急停时仍放行（非 E_EMERGENCY_STOP）",
            not (isinstance(r, dict) and r.get("code") == "E_EMERGENCY_STOP"), (ok, r.get("code")))
        estop.clear()
        # after clear, send_to_phone with no files must fail validation E_NO_PATH (not estop), no send
        ok, r = tools.run_tool("send_to_phone", {})
        chk("G1 解除急停后 send_to_phone 回到正常参数校验 E_NO_PATH", (not ok) and r.get("error") == "E_NO_PATH", r)

        # G3 holdings atomic write on temp copy
        old_holdings = holdings_import.HOLDINGS
        hpath = tmp / "holdings.json"
        hpath.write_text(json.dumps({"snapshots": []}, ensure_ascii=False), encoding="utf-8")
        holdings_import.HOLDINGS = hpath
        out = {"platform": "测试平台", "date": "2099-01-01", "cash": 100.0,
               "total": 300.0, "holdings": [{"name": "测试标的", "marketValue": 200.0, "type": "fund"}]}
        wrote, ev = holdings_import.apply_to_holdings(out)
        doc = json.loads(hpath.read_text(encoding="utf-8"))
        leftovers = list(tmp.glob("holdings.json.tmp.*"))
        chk("G3a apply_to_holdings 成功且 JSON 可解析、无 tmp 残留",
            wrote and len(doc.get("snapshots") or []) == 1 and not leftovers, (wrote, ev, leftovers))
        chk("G3b 备份文件存在且与原子写无关（写前备份）", Path(ev.get("backup") or "").exists(), ev.get("backup"))
        chk("G3c 复读校验 totals 正确", ev.get("ok") is True and abs(float(doc["snapshots"][0]["totals"]["total"]) - 300.0) < 0.01)

        # G4 brief_refresh lock (no scripts in temp dir -> won't spawn)
        old_brief = tools._BRIEF_DIR
        bdir = tmp / "brief"; bdir.mkdir()
        tools._BRIEF_DIR = str(bdir)
        lp = bdir / ".brief_refresh.lock"; lp.write_text("123", encoding="utf-8")
        r = tools.t_brief_refresh()
        chk("G4a fresh 锁存在 → already_running（不重复启动）", r.get("ok") is True and r.get("already_running") is True, r)
        os.utime(lp, (time.time() - 301, time.time() - 301))
        r2 = tools.t_brief_refresh()
        chk("G4b stale 锁且脚本不在 → 失败并清理锁", r2.get("ok") is False and not lp.exists(), (r2, lp.exists()))

        # G5 natural-key dedupe for send_to_phone within same task/run
        t = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="dedupe"); tid = t["id"]
        (effect_ledger.RUNS_DIR / "runTOOLGOV.json").write_text(json.dumps({"meta": {"task_id": tid}}), encoding="utf-8")
        a = effect_ledger.begin("runTOOLGOV", "send_to_phone", {"text": "same", "path": r"<PATH>"})
        effect_ledger.finish(a["execution_id"], True, "sent-once", {"ok": True})
        b = effect_ledger.begin("runTOOLGOV", "send_to_phone", {"text": "same", "path": r"<PATH>"})
        c = effect_ledger.begin("runTOOLGOV", "send_to_phone", {"text": "different", "path": r"<PATH>"})
        chk("G5a 同任务同内容第二次 → 命中缓存（不再执行）", b.get("skip") and not b.get("blocked") and b.get("cached_text") == "sent-once", b)
        chk("G5b 不同内容 → 新操作（不被误缓存）", (not c.get("skip")) and c.get("execution_id"))
        # brief_refresh natural dedupe (no spawn, pure ledger)
        br1 = effect_ledger.begin("runTOOLGOV", "brief_refresh", {})
        effect_ledger.finish(br1["execution_id"], True, "started-once", {"ok": True})
        br2 = effect_ledger.begin("runTOOLGOV", "brief_refresh", {})
        chk("G5c brief_refresh 同任务重复调用 → 命中缓存", br2.get("skip") and br2.get("cached_text") == "started-once", br2)

    finally:
        try:
            if old_brief is not None:
                tools._BRIEF_DIR = old_brief
        except Exception:
            pass
        try:
            if old_holdings is not None:
                holdings_import.HOLDINGS = old_holdings
        except Exception:
            pass
        try:
            import estop as _es
            _es.clear()
        except Exception:
            pass
        if old_estop is None:
            os.environ.pop("WB_ESTOP_FILE", None)
        else:
            os.environ["WB_ESTOP_FILE"] = old_estop
        if old_db is None:
            os.environ.pop("WB_TASKS_DB", None)
        else:
            os.environ["WB_TASKS_DB"] = old_db
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n通过 %d 条 / 失败 %d 条" % (N - len(FAIL), len(FAIL)))
    print("=== RESULT: %d passed, %d failed ===" % (N - len(FAIL), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
