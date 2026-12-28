# -*- coding: utf-8 -*-
"""验收：Pi 秒崩（0xC0000409）后自动重试一次，且崩溃证据落盘。

2026-12-22 事故：同一会话/同一上下文，Pi 子进程 3.3s 以 3221226505 退出、0 轮 0 字，
用户只能干等一句「本轮未完成」。这里用一个假 pi 命令复现同样退出码，验证：
  T1 第一次尝试秒崩 → 自动重试 → 第二次成功出字
  T2 出现「自动重试」status 事件
  T3 state/context/pi_crashes.jsonl 里有一条 rc=3221226505 / hex=0xC0000409 的记录
  T4 已有产出（delta）后崩 → 不重试（不重复副作用），错误原样抛出
跑法：python _test_pi_crash_retry.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import pi_engine as PE  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(extra)[:200]) if extra else ""))
    if not ok:
        FAILS.append(name)


FAKE = r'''# -*- coding: utf-8 -*-
import os, sys, json
marker = os.environ["FAKE_PI_MARKER"]
mode = os.environ.get("FAKE_PI_MODE", "crash_first")
n = 0
if os.path.exists(marker):
    n = int(open(marker).read().strip() or "1")
if mode == "crash_first" and n == 0:
    open(marker, "w").write("1")
    sys.stderr.write("FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory\n")
    sys.stderr.flush()
    os._exit(-1073740791)   # = 0xC0000409
if mode == "delta_then_crash":
    print(json.dumps({"type": "session", "version": 3})); sys.stdout.flush()
    print(json.dumps({"type": "turn_start"})); sys.stdout.flush()
    print(json.dumps({"type": "message_end", "message": {"role": "assistant",
          "content": [{"type": "text", "text": "半句"}]}})); sys.stdout.flush()
    sys.stderr.write("FATAL ERROR: boom after work\n"); sys.stderr.flush()
    os._exit(-1073740791)   # = 0xC0000409
print(json.dumps({"type": "session", "version": 3})); sys.stdout.flush()
print(json.dumps({"type": "turn_start"})); sys.stdout.flush()
print(json.dumps({"type": "message_end", "message": {"role": "assistant",
      "content": [{"type": "text", "text": "重试成功"}]}})); sys.stdout.flush()
print(json.dumps({"type": "agent_settled"})); sys.stdout.flush()
'''


async def run_once(mode, tag):
    tmp = Path(tempfile.mkdtemp(prefix="picrash_"))
    fake = tmp / "fake_pi.py"
    fake.write_text(FAKE, encoding="utf-8")
    marker = tmp / "marker.txt"
    os.environ["FAKE_PI_MARKER"] = str(marker)
    os.environ["FAKE_PI_MODE"] = mode
    old = PE.PI_CMD
    PE.PI_CMD = [sys.executable, str(fake)]
    evs = []
    try:
        async for ev in PE.run_pi_stream(
                [{"role": "user", "content": "测试 %s" % tag}],
                session_id="retry-test-%s" % tag, task_id="t-" + tag):
            evs.append(ev)
    finally:
        PE.PI_CMD = old
    return evs


def main():
    crash_file = ROOT / "state" / "context" / "pi_crashes.jsonl"
    before = 0
    if crash_file.exists():
        with open(crash_file, encoding="utf-8") as f0:
            before = sum(1 for l in f0 if l.strip())

    evs = asyncio.run(run_once("crash_first", "a"))
    types = [e.get("type") for e in evs]
    errs = [e for e in evs if e.get("type") == "error"]
    done = [e for e in evs if e.get("type") == "done"]
    status_text = " ".join(str(e.get("text") or "") for e in evs if e.get("type") == "status")

    check("T1 重试后成功出字", len(done) == 1 and done[0].get("returncode") == 0
          and done[0].get("answer_chars", 0) >= 4, done[:1])
    check("T1b 最终没有 error 事件（崩溃那次的 error 被吞掉）", not errs, errs[:1])
    check("T2 有「自动重试」提示", "自动重试" in status_text, status_text[:120])
    _retry_status = [e for e in evs if e.get("type") == "status" and "3221226505" in str(e.get("text"))]
    check("T2b 重试提示里带原退出码 3221226505", bool(_retry_status), status_text[:120])

    after_lines = []
    if crash_file.exists():
        with open(crash_file, encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        after_lines = rows[before:]
    ok3 = any(r.get("rc") == 3221226505 and r.get("hex") == "0xC0000409"
              and any("heap" in str(s).lower() for s in (r.get("stderr_tail") or []))
              for r in after_lines)
    check("T3 崩溃证据落盘（rc/hex/stderr 尾）", ok3, after_lines[-1:] if after_lines else "无新增")

    evs2 = asyncio.run(run_once("delta_then_crash", "b"))
    done2 = [e for e in evs2 if e.get("type") == "done"]
    errs2 = [e for e in evs2 if e.get("type") == "error"]
    check("T4 已出字后崩不重试：保留 error 且只有 1 次 done",
          len(done2) == 1 and any(e.get("returncode") == 3221226505 for e in errs2)
          and "自动重试" not in " ".join(str(e.get("text") or "") for e in evs2
                                       if e.get("type") == "status"),
          (len(done2), len(errs2)))
    check("T5 已出字那半句仍被交付（不吞内容）",
          any(e.get("type") in ("delta", "message_end") or e.get("answer_chars")
              for e in evs2) or done2 and done2[0].get("answer_chars", 0) >= 2,
          done2[:1])

    print("\n%d 项，失败 %d 项" % (5 + 1, len(FAILS)))
    if FAILS:
        print("FAILED:", FAILS)
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
