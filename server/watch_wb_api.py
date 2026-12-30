# -*- coding: utf-8 -*-
"""wb_api(:8210) 守护：挂了就拉起来。正常时静默（不出声、不写日志）。

判定规则（2026-12-30 加固后的版本）：
    · /api/health 免鉴权，用它判活；一次失败可能是瞬时，5 秒后复测。
    · 两次都失败才进入恢复流程。恢复流程先看 8210 的监听者：
        - 没有监听者 → 直接拉起（python 直接 Popen，不经 cmd；见下）。
        - 有监听者但 health 连续超时 → 先多给 ~25s 观察（可能只是瞬时卡顿/事件循环忙），
          仍无响应才判定“卡死”，杀掉该监听 PID 后重启。**不再对仍在监听的实例盲目再起一个**
          —— Windows 上 aiohttp 的 SO_REUSEADDR 可能让第二个实例也绑上 8210，
          而它拿不到 tasks 单实例锁（不跑队列 worker）→ 双实例抢连接 = 更糟。
    · 只拉桥，不拉 LLM（18102）—— 模型加载吃显存，可能和出图抢卡。

2026-12-30 03:0x 加固（针对 00:59–01:40 连续重拉失败）：
    · 不再经 cmd/start_wb_api.cmd 启动：直接 Popen([python, wb_api.py])，env 显式带
      WB_REASONING_RESERVE / WB_PUBLIC_TOKEN_FULL，stdout/stderr append logs/console.log。
    · 单实例锁 logs/watch_wb_api.lock（90 秒过期）。
    · 记录子进程 PID/退出码/console 尾；健康恢复时记录“当前实际监听 PID”
      （新子进程失败但旧实例恢复时不再误报“新 pid 已恢复”）。
2026-12-30 10:5x 现场日志补记：10:37–10:55 出现多次 health 超时→拉起→1s 后“恢复”，
而真正在服务的是旧实例（16092），新子进程因端口占用 rc=1 退出。旧逻辑会把这类情况
误记为“新 pid 已恢复”。本版先观察/确认监听者，再决定是否重启，并如实记录监听 PID。
"""
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(r"<WB_ROOT>")
PY = r"python"
HEALTH = "http://127.0.0.1:8210/api/health"
LLM_HEALTH = "http://127.0.0.1:18102/health"
LOG = BASE / "logs" / "watch_wb_api.log"
CONSOLE = BASE / "logs" / "console.log"
LOCK = BASE / "logs" / "watch_wb_api.lock"
DETACHED = 0x00000008
NEW_GROUP = 0x00000200
NO_WINDOW = 0x08000000
WAIT_SEC = 40
PORT = 8210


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


def _tail_console(n=8):
    try:
        with open(CONSOLE, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 16384))
            txt = f.read().decode("utf-8", "replace")
        lines = [x for x in txt.splitlines() if x.strip()]
        return " | ".join(lines[-n:])[-1200:]
    except Exception as e:
        return "(读 console.log 失败：%r)" % (e,)


def _listener_pids(port=PORT):
    """127.0.0.1:<port> 上处于 LISTENING 的 PID 集合。"""
    pids = set()
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, timeout=10,
                             creationflags=0x08000000)
        for line in out.stdout.decode("utf-8", "replace").splitlines():
            if "LISTENING" not in line:
                continue
            if ("127.0.0.1:%d " % port) not in line:
                continue
            parts = line.split()
            if parts and parts[-1].isdigit():
                pids.add(int(parts[-1]))
    except Exception:
        pass
    return pids


def _lock_acquire():
    try:
        if LOCK.exists():
            age = time.time() - LOCK.stat().st_mtime
            if age < 90:
                return False
            try:
                LOCK.unlink()
            except Exception:
                pass
        fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except Exception:
        return True          # 锁本身出问题不能让守护瘫痪


def _lock_release():
    try:
        LOCK.unlink()
    except Exception:
        pass


def _spawn():
    """直接拉起 wb_api.py（不经过 cmd）。返回 Popen。"""
    env = os.environ.copy()
    env["WB_REASONING_RESERVE"] = "2048"
    env["WB_PUBLIC_TOKEN_FULL"] = "0"
    try:
        CONSOLE.parent.mkdir(parents=True, exist_ok=True)
        logf = open(CONSOLE, "ab", buffering=0)
    except Exception:
        logf = None
    try:
        return subprocess.Popen(
            [PY, str(BASE / "wb_api.py")], cwd=str(BASE),
            stdin=subprocess.DEVNULL,
            stdout=(logf if logf is not None else subprocess.DEVNULL),
            stderr=(subprocess.STDOUT if logf is not None else subprocess.DEVNULL),
            env=env, creationflags=DETACHED | NEW_GROUP | NO_WINDOW,
        )
    finally:
        if logf is not None:
            try:
                logf.close()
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

    if not _lock_acquire():
        return 0                    # 另一个守护实例正在处理

    try:
        llm_ok, _ = probe(LLM_HEALTH, timeout=3)
        log("wb_api 两次探测失败（%s）→ 恢复流程；同时 18102=%s"
            % (why.decode("utf-8", "ignore")[:80], llm_ok))

        # ① 有监听者但没响应 → 先观察，不急着起第二个
        listeners = _listener_pids()
        if listeners:
            log("8210 仍有监听者 pid=%s 但 health 无响应 → 观察最多 25s（不立即拉起）"
                % sorted(listeners))
            for i in range(5):
                time.sleep(5)
                ok2, _w2 = probe(HEALTH, timeout=5)
                if ok2:
                    log("监听进程 pid=%s 已恢复响应（观察 %ds 后）；不重启" % (sorted(_listener_pids()), (i + 1) * 5))
                    return 0
            listeners = _listener_pids()
            if listeners:
                log("监听进程 pid=%s 连续约 35s 无健康响应 → 判定卡死，终止后重启" % sorted(listeners))
                for pid in listeners:
                    try:
                        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                                       capture_output=True, timeout=20, creationflags=0x08000000)
                    except Exception as e:
                        log("终止卡死 pid=%s 失败：%r" % (pid, e))
                time.sleep(2)

        # ② 拉起新实例
        try:
            p = _spawn()
        except Exception as e:
            log("拉起失败：%r" % (e,))
            return 1
        log("已拉起子进程 pid=%s（直接 python，不经 cmd；等待最多 %ds）" % (p.pid, WAIT_SEC))
        t0 = time.time()
        while time.time() - t0 < WAIT_SEC:
            time.sleep(1.0)
            rc = p.poll()
            ok3, _w3 = probe(HEALTH, timeout=3)
            if rc is not None:
                lp = _listener_pids()
                if ok3 and lp:
                    log("子进程 pid=%s 已退出 rc=%s（端口被旧实例占用）；旧实例 pid=%s 已恢复响应"
                        % (p.pid, rc, sorted(lp)))
                    return 0
                log("子进程 pid=%s 提前退出 rc=%s；health=%s；console 尾：%s"
                    % (p.pid, rc, ok3, _tail_console()))
                return 1
            if ok3:
                lp = _listener_pids()
                log("已恢复（耗时约 %ds；新子进程 pid=%s；当前监听 pid=%s）"
                    % (int(time.time() - t0) + 1, p.pid, sorted(lp)))
                return 0
        log("拉起后 %ds 仍不通（子进程 pid=%s 存活=%s）；console 尾：%s"
            % (WAIT_SEC, p.pid, (p.poll() is None), _tail_console()))
        return 1
    finally:
        _lock_release()


if __name__ == "__main__":
    sys.exit(main())
