# -*- coding: utf-8 -*-
"""wb_api(:8210) 守护：挂了就拉起来。正常时静默（不出声、不写日志）。

为什么需要它（2026-12-11）：
    桥是手机端的唯一后端。之前它只靠"会话里临时起的后台进程"活着，
    会话一收就被回收 —— 手机看到 502/超时，重试几次又"通"了。
    隧道那头（wb_tunnel）只保证 VPS→本机这段，本机进程死了它帮不上。

判定规则：
    · /api/health 免鉴权，用它判活；一次失败可能是瞬时，5 秒后复测。
    · 两次都失败才重启，避免把正在跑 agent 任务的桥拽掉。
    · 只拉桥，不拉 LLM（18102）—— 模型加载吃显存，可能和出图抢卡，
      所以只把它"挂了"这件事写进日志，由人/白天决定。
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(r"<WB_ROOT>")
HEALTH = "http://127.0.0.1:8210/api/health"
LLM_HEALTH = "http://127.0.0.1:18102/health"
LOG = BASE / "logs" / "watch_wb_api.log"
START = BASE / "start_wb_api.cmd"
DETACHED = 0x00000008
NEW_GROUP = 0x00000200
NO_WINDOW = 0x08000000


def probe(url, timeout=5):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as r:
            body = r.read(400)
            return int(getattr(r, "status", 0) or 0) == 200, body[:200]
    except Exception as e:
        return False, str(e).encode()[:200]


def log(msg):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def main():
    ok, _ = probe(HEALTH)
    if ok:
        return 0
    time.sleep(5)
    ok, why = probe(HEALTH)
    if ok:
        return 0

    llm_ok, _ = probe(LLM_HEALTH, timeout=3)
    log("wb_api 两次探测失败（%s）→ 拉起；同时 18102=%s" % (why.decode("utf-8", "ignore")[:80], llm_ok))
    try:
        subprocess.Popen(["cmd", "/c", str(START)], cwd=str(BASE),
                         stdin=subprocess.DEVNULL,
                         creationflags=DETACHED | NEW_GROUP | NO_WINDOW)
    except Exception as e:
        log("拉起失败：%r" % e)
        return 1
    for i in range(20):
        time.sleep(1.5)
        ok, _why = probe(HEALTH, timeout=3)
        if ok:
            log("已恢复（耗时约 %ds）" % int((i + 1) * 1.5))
            return 0
    log("拉起后 30 秒仍不通，需人工看 logs/console.log")
    return 1


if __name__ == "__main__":
    sys.exit(main())
