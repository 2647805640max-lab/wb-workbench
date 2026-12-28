# -*- coding: utf-8 -*-
"""v2.0 Phase 1 / F018 记忆与 handoff 原子性专项（全临时目录）。

跑法：python tests\reliability\test_phase1_memory.py
覆盖：
  M1 lesson 原子写成功（唯一 tmp 清理、JSONL 校验、write_log 同步写入）
  M2 write_log 失败 → 主记录原子回滚（旧字节恢复），不留下孤儿记录
  M3 并发 6 线程 × 5 条 lesson → 30 行全部合法、无丢失/无半行
  M4 os.replace 故障 → 旧文件不变、临时文件清理（原子替换语义）
  M5 handoff 契约闸门异常 → fail-closed：不写任何 JSON/MD 文件
  M6 handoff 正常落盘：JSON/MD 一致、无 tmp 残留、rebuild=True 调用 _rebuild
"""
import json
import os
import shutil
import sys
import tempfile
import threading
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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_memory_"))
    import memory_contract as mc
    import handoff_store as hs
    old = {k: getattr(mc, k) for k in ("LESSONS", "FACTS", "WRITE_LOG", "FAIL_LOG", "HANDOFF_REJ")}
    old_ks = dict(mc.KIND_STORE); old_dir = hs.DIR; old_rebuild = hs._rebuild
    try:
        mc.LESSONS = tmp / "state/context/lessons.jsonl"
        mc.FACTS = tmp / "state/facts.jsonl"
        mc.WRITE_LOG = tmp / "state/context/memory_writes.jsonl"
        mc.FAIL_LOG = tmp / "state/context/memory_write_fail.jsonl"
        mc.HANDOFF_REJ = tmp / "state/context/handoff_rejected.jsonl"
        mc.KIND_STORE.update({"lesson": mc.LESSONS, "fact": mc.FACTS})
        mc.LESSONS.parent.mkdir(parents=True, exist_ok=True); mc.WRITE_LOG.parent.mkdir(parents=True, exist_ok=True)

        def rec(i=1):
            return {"id": "l_%d" % i, "text": "记忆原子写测试记录 %d 号（含足够长度）" % i,
                    "trigger": "运行 F018 测试时", "fix": "改用原子替换并验证"}

        # M1
        out = mc.write("lesson", rec(1), writer="test", source="unit-test-M1")
        lines = [json.loads(x) for x in mc.LESSONS.read_text(encoding="utf-8").splitlines() if x.strip()]
        wl = [json.loads(x) for x in mc.WRITE_LOG.read_text(encoding="utf-8").splitlines() if x.strip()]
        leftovers = list(mc.LESSONS.parent.glob("lessons.jsonl.tmp.*")) + list(mc.LESSONS.parent.glob("*.lock"))
        chk("M1a lesson 写入 1 行且 JSON 可解析、_prov 存在", len(lines) == 1 and lines[0].get("id") == "l_1" and lines[0].get("_prov", {}).get("source") == "unit-test-M1")
        chk("M1b write_log 同步 1 行", len(wl) == 1 and wl[0].get("kind") == "lesson")
        chk("M1c 无 tmp/lock 残留", not leftovers, leftovers)

        # M2 write_log failure -> rollback main
        before = mc.LESSONS.read_bytes()
        blocker = tmp / "state/context/write_log_blocker"
        blocker.mkdir()
        mc.WRITE_LOG = blocker  # path is a directory -> _append_jsonl raises IsADirectoryError
        raised = False
        try:
            mc.write("lesson", rec(2), writer="test", source="unit-test-M2")
        except Exception as e:
            raised = True
        chk("M2a write_log 失败 → write 抛错（不静默）", raised)
        chk("M2b 主记录已回滚到写前字节（rec2 不存在）", mc.LESSONS.read_bytes() == before and b"l_2" not in mc.LESSONS.read_bytes())

        # M3 concurrent writes
        mc.WRITE_LOG = tmp / "state/context/memory_writes.jsonl"
        errs = []
        def worker(base):
            try:
                for i in range(5):
                    mc.write("lesson", rec(base + i), writer="test", source="unit-test-M3")
            except Exception as e:
                errs.append(repr(e))
        ths = [threading.Thread(target=worker, args=(100 + k * 10,)) for k in range(6)]
        for t in ths: t.start()
        for t in ths: t.join()
        all_lines = mc.LESSONS.read_text(encoding="utf-8").splitlines()
        parsed = []
        bad = 0
        for ln in all_lines:
            try:
                parsed.append(json.loads(ln))
            except Exception:
                bad += 1
        ids = {p.get("id") for p in parsed}
        chk("M3a 并发 30 条无异常、无坏行", not errs and bad == 0 and len(all_lines) == 1 + 30, (errs, bad, len(all_lines)))
        chk("M3b 并发 30 条无丢失（31 个 id 全在）", len(ids) == 31 and all(("l_%d" % (100 + k * 10 + j)) in ids for k in range(6) for j in range(5)), len(ids))

        # M4 os.replace failure leaves old intact
        p4 = tmp / "state/context/atomic-test.jsonl"
        p4.write_text('{"old": true}\n', encoding="utf-8")
        with mock.patch("memory_contract.os.replace", side_effect=OSError("injected replace failure")):
            raised4 = False
            try:
                mc._append_jsonl(p4, {"new": True})
            except Exception:
                raised4 = True
        tmp4 = list(p4.parent.glob("atomic-test.jsonl.tmp.*"))
        chk("M4 os.replace 故障：旧文件不变、捕获失败、无 tmp 残留", raised4 and p4.read_text(encoding="utf-8") == '{"old": true}\n' and not tmp4, (raised4, p4.read_text(encoding="utf-8"), tmp4))

        # M5 handoff gate exception fail-closed
        hs.DIR = tmp / "state/handoff"
        hs.DIR.mkdir(parents=True, exist_ok=True)
        doc = {"schema_version": "1.0", "sid": "s1", "round": 1,
               "slots": {"goal_acceptance": [{"text": "完成可靠审计并提交报告"}],
                         "hard_constraints": [{"text": "不修改旧接口字段与配置"}]}}
        def boom(*a, **k):
            raise RuntimeError("injected gate crash")
        with mock.patch.object(mc, "gate_handoff_slots", side_effect=boom):
            raised5 = False
            try:
                hs.save("s1", 1, None, doc=doc, rebuild=False)
            except Exception:
                raised5 = True
        files5 = [p.name for p in hs.DIR.iterdir()]
        chk("M5 闸门异常 → fail-closed：抛错且不写任何 json/md/tmp", raised5 and not files5, (raised5, files5))

        # M6 valid handoff + rebuild called
        calls = []
        def fake_rebuild():
            calls.append(1)
        hs._rebuild = fake_rebuild
        p = hs.save("s1", 1, None, doc=doc, rebuild=True)
        jp = hs.DIR / "s1-r1.json"
        mp = hs.DIR / "s1-r1.md"
        files6 = sorted(x.name for x in hs.DIR.iterdir())
        docj = json.loads(jp.read_text(encoding="utf-8")) if jp.exists() else {}
        md = mp.read_text(encoding="utf-8") if mp.exists() else ""
        chk("M6a handoff 正常落盘 JSON+MD、契约版本存在", jp.exists() and mp.exists() and docj.get("contract", {}).get("version") == mc.CONTRACT_VERSION, (str(p), files6))
        chk("M6b 无 tmp/lock 残留", not any((".tmp." in n or n.endswith(".lock")) for n in files6), files6)
        chk("M6c rebuild=True 调用了 _rebuild", len(calls) == 1, calls)
        chk("M6d MD 包含关键约束文本", "不修改旧接口字段与配置" in md)

    finally:
        hs._rebuild = old_rebuild; hs.DIR = old_dir
        for k, v in old.items():
            setattr(mc, k, v)
        mc.KIND_STORE.clear(); mc.KIND_STORE.update(old_ks)
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n通过 %d 条 / 失败 %d 条" % (N - len(FAIL), len(FAIL)))
    print("=== RESULT: %d passed, %d failed ===" % (N - len(FAIL), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
