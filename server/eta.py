# -*- coding: utf-8 -*-
"""队列预计等待（ETA）—— 只读统计，不参与调度、不改队列规则。

口径（全部来自本机真实历史，可复算）：
  · 单任务耗时 = 该 kind 已完成任务 (finished - started) 的中位数；
  · 交接开销 = 相邻两个任务 (本次 started - 上次 finished) 的中位数，
    同 kind 与跨 kind 分开统计（跨 kind 要切引擎，实测更慢）；
  · 正在跑的任务：剩余 = max(中位耗时 - 已跑时长, 0)（中位数的含义是「一半概率已完成」）；
  · 等待任务按 FIFO 依次累加：eta = 前一个的 eta + 自己中位耗时 + 这次交接开销。

刻意不做的事：
  · 不预测「异常长尾」（历史最长 1653s），ETA 是 P50 不是上限；
  · 不查显存/内存闸门，被「按住」的任务会让实际更慢 —— 字段里单独给 basis 说明。

所有数值都可被 dev/test_eta.py 用合成数据逐项复核。
"""
import statistics
import time

import tasks

CACHE_TTL = 120.0            # 历史统计缓存秒数（历史不会秒级变化）
BUCKET_MAX_SEC = 7200.0      # 超过 2 小时的样本视为异常，不参与中位数
FALLBACK_DUR = 120.0         # 没历史时的兜底单任务耗时
FALLBACK_OVERHEAD = 45.0     # 没历史时的兜底交接开销

_cache = {"t": 0.0, "data": None}


def _median(v):
    v = sorted(v)
    n = len(v)
    if n == 0:
        return None
    if n < 4:                      # 样本太少不用插值，取中间那个就行
        return float(v[n // 2])
    return float(statistics.median(v))


def stats(refresh=False):
    """返回 {'dur': {kind: 秒}, 'overhead': {'same': 秒, 'switch': 秒}, 'n': {...}}"""
    now = time.time()
    if not refresh and _cache["data"] and (now - _cache["t"]) < CACHE_TTL:
        return _cache["data"]

    dur, same, diff = {}, [], []
    try:
        with tasks._LOCK, tasks._conn() as c:
            rows = [tasks._row(r) for r in c.execute(
                "SELECT id, kind, state, created, started, finished FROM tasks "
                "WHERE started IS NOT NULL ORDER BY started ASC").fetchall()]
    except Exception:
        rows = []

    for r in rows:
        s, f = r.get("started"), r.get("finished")
        if s and f:
            d = float(f) - float(s)
            if 0 < d <= BUCKET_MAX_SEC:
                dur.setdefault(r.get("kind") or "text", []).append(d)

    for i in range(1, len(rows)):
        prev, cur = rows[i - 1], rows[i]
        if not prev.get("finished") or not cur.get("started"):
            continue
        gap = float(cur["started"]) - float(prev["finished"])
        if gap < 0 or gap > 600:      # 取负/超长说明中间有空闲，不算交接
            continue
        (same if prev.get("kind") == cur.get("kind") else diff).append(gap)

    data = {
        "dur": {k: round(_median(v), 1) for k, v in dur.items() if _median(v)},
        "n_dur": {k: len(v) for k, v in dur.items()},
        "overhead": {
            "same": round(_median(same), 1) if _median(same) is not None else FALLBACK_OVERHEAD,
            "switch": round(_median(diff), 1) if _median(diff) is not None else None,
            "n_same": len(same),
            "n_switch": len(diff),
        },
    }
    _cache.update(t=now, data=data)
    return data


def _dur_of(st, kind):
    return float(st["dur"].get(kind) or FALLBACK_DUR)


def _overhead(st, prev_kind, kind):
    """上一次 kind 与本任务不同 → 要切引擎，用跨类型开销（样本不足则同类型+30%）。"""
    if prev_kind and prev_kind != kind:
        sw = st["overhead"].get("switch")
        return float(sw) if sw is not None else float(st["overhead"]["same"]) * 1.3
    return float(st["overhead"]["same"])


def for_queue(now=None, refresh=False):
    """算出当前队列里每个等待任务的预计等待。

    返回 (per_task, summary)：
      per_task = {task_id: {'eta_sec': int, 'eta_min': float, 'ahead': int}}
      summary  = {'waiting': n, 'running': id|'', 'eta_sec': int, 'eta_min': float, 'basis': {...}}
    """
    now = now or time.time()
    st = stats(refresh=refresh)
    try:
        with tasks._LOCK, tasks._conn() as c:
            rows = [tasks._row(r) for r in c.execute(
                "SELECT * FROM tasks WHERE state IN ('waiting','running') "
                "ORDER BY created ASC").fetchall()]
    except Exception:
        rows = []

    running = next((r for r in rows if r.get("state") == "running"), None)
    waiting = [r for r in rows if r.get("state") == "waiting"]

    carry = 0.0
    prev_kind = None
    if running is not None:
        kind = running.get("kind") or "text"
        elapsed = max(0.0, now - float(running.get("started") or now))
        carry = max(_dur_of(st, kind) - elapsed, 0.0)
        prev_kind = kind

    per_task = {}
    for i, r in enumerate(waiting):
        kind = r.get("kind") or "text"
        carry += _dur_of(st, kind) + _overhead(st, prev_kind, kind)
        per_task[r["id"]] = {
            "eta_sec": int(round(carry)),
            "eta_min": round(carry / 60.0, 1),
            "ahead": i,          # 前面还有几个任务（不含正在跑的那个）
        }
        prev_kind = kind

    total = int(round(carry))
    summary = {
        "waiting": len(waiting),
        "running": (running or {}).get("id") or "",
        "eta_sec": total,
        "eta_min": round(total / 60.0, 1),
        "basis": {
            "dur_median": st["dur"],
            "dur_samples": st["n_dur"],
            "overhead_same": st["overhead"]["same"],
            "overhead_switch": st["overhead"]["switch"],
            "note": "P50 估计；被显存/内存闸门按住、或遇到异常长任务时会更久",
        },
    }
    return per_task, summary


def for_one(tid, now=None):
    """单个任务的 ETA（等待中才返回，其他状态返回 {}）。"""
    per_task, _ = for_queue(now=now)
    return per_task.get(tid) or {}
