#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""scripts/test_unread_fix_20261230.py — 未读修复验收（2026-12-29 审计 C / 用户反馈「任务栏 20 个未读点不掉」）

验证契约（FIX-BRIEF §C）：
  * /api/agent/unread（wb_api.h_agent_unread）与 /api/sessions/unread（sessions.h_unread）共用
    sessions.unread_bundle()：
      count    = 真实未读总数（旧 bug：把 list_unread(limit=20) 的 20 当 count）；
      unread   = 前 20 条全文；hasMore = total > len(unread)；sids = 全部未读 session_id（≤500）；
      ver      = 覆盖 {count, unread, sids} 的 16 位；ver 命中且非 clear → notModified 仍带 count/hasMore/ver；
      clear=1              → 清**全部**未读，cleared=<n>，count=0 / unread=[] / sids=[]；
      clear=1&sid=<id>     → 只清该 sid，cleared=0|1，count=<剩余总数>，sids 不含它；
      空结果 clear=1       → cleared=0，不报错。

★ 隔离方式（不碰生产）：
  - 把 sessions.DIR / sessions.INDEX 指到 tempfile.mkdtemp() 的临时目录，用真实 sessions.append/mark_unread
    造 54 个未读；history_ssd.mirror 打桩（否则 save() 会把临时会话镜像到生产 SSD 缓存目录）。
  - 不启动任何监听端口；不调用生产 8210 的任何 clear；生产 state/sessions/index.json 只读哈希前后对照。
  - 只调用 handler 协程本身（FakeReq 带 .query），不起 aiohttp 服务。

用法：python scripts\\test_unread_fix_20261230.py
退出码：0=全部 PASS；1=有 FAIL。不打印 token/会话正文。
"""
import argparse
import asyncio
import hashlib
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0
FAILED = []


def ok(cond, name, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS %s%s" % (name, (" | " + str(detail)) if detail != "" else ""))
    else:
        FAIL += 1
        FAILED.append(name)
        print("FAIL %s%s" % (name, (" | " + str(detail)) if detail != "" else ""))
    return bool(cond)


def info(msg):
    print("INFO " + msg)


class FakeReq(object):
    """只给 handler 需要的 request.query（aiohttp 的多重字典：.get 足够）。"""

    def __init__(self, q):
        self.query = dict(q or {})


def call(handler, q):
    """调用 async handler(FakeReq) → (status, json)。handler 返回 web.json_response。"""
    resp = asyncio.run(handler(FakeReq(q)))
    status = getattr(resp, "status", None)
    text = getattr(resp, "text", "")
    try:
        body = json.loads(text)
    except Exception:
        body = {"_raw": text[:200]}
    return status, body


def prod_snapshot():
    """只读生产 state/sessions/index.json：sha256 + 未读条数。不写、不调用 sessions 模块（模块已被指向临时目录）。"""
    p = ROOT / "state" / "sessions" / "index.json"
    try:
        raw = p.read_bytes()
        items = json.loads(raw.decode("utf-8"))
        n = sum(1 for x in items if isinstance(x, dict) and x.get("unread"))
        return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "items": len(items), "unread": n}
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="未读修复验收（临时 state，不碰生产）")
    ap.add_argument("--keep-temp", action="store_true", help="保留临时目录便于排查")
    args = ap.parse_args(argv)
    print("== 未读修复验收（临时 state / 不监听端口 / 不碰生产 8210） ==")
    prod_before = prod_snapshot()
    info("生产 state/sessions/index.json（只读基线）：%s" % json.dumps(prod_before, ensure_ascii=False))

    import sessions as S
    orig_dir, orig_index = S.DIR, S.INDEX
    tried_prod = False
    tmp = Path(tempfile.mkdtemp(prefix="wb-unread-fix-"))
    hssd_stub = types.ModuleType("history_ssd")
    hssd_stub.mirror = lambda sess: None          # 不把临时会话镜像进生产 SSD 缓存
    orig_hssd = sys.modules.get("history_ssd")
    sys.modules["history_ssd"] = hssd_stub
    S.DIR = tmp / "sessions"
    S.INDEX = S.DIR / "index.json"
    try:
        ok(str(S.DIR).startswith(str(tmp)) and str(S.INDEX).startswith(str(tmp)),
           "隔离生效：sessions.DIR/INDEX 指向临时目录", str(S.DIR))

        N = 54
        ids = ["unread-fix-%03d" % i for i in range(N)]
        for i, sid in enumerate(ids):
            S.append(sid, "user", "q-%d" % i)
            S.append(sid, "assistant", "a-%d-" % i + "x" * 180)
            r = S.mark_unread(sid, {"text": "a-%d full text" % i, "status": "done", "chars": 200})
            if not r:
                ok(False, "造未读：mark_unread(%s) 成功" % sid, r)
        # 一个已读会话（无未读）作对照：任何 clear 都不能删/改它
        S.append("unread-fix-read", "user", "hi")
        S.append("unread-fix-read", "assistant", "done")
        ok(S.unread_count() == N, "夹具：临时 state 里真实未读 = %d" % N, S.unread_count())
        ok((S.DIR / "unread-fix-000.json").is_file() and (S.INDEX).is_file(),
           "夹具：会话文件与 index 都在临时目录")

        import wb_api
        ok(callable(getattr(wb_api, "h_agent_unread", None)), "导入 wb_api.h_agent_unread（只 import，不起服务）")

        # ---------- 1. 真实 count / hasMore / sids / ver ----------
        st, p0 = call(wb_api.h_agent_unread, {})
        ok(st == 200 and p0.get("ok") is True, "agent/unread 200 ok", (st, p0.get("error")))
        ok(p0.get("count") == N, "count = 真实未读总数 %d（旧 bug 会返回 20）" % N, p0.get("count"))
        ok(isinstance(p0.get("unread"), list) and len(p0["unread"]) == 20,
           "unread = 前 20 条全文", len(p0.get("unread") or []))
        ok(all(isinstance(u, dict) and u.get("session_id") in ids and str(u.get("text") or "") for u in p0["unread"]),
           "unread 每条含 session_id + 正文 text")
        ok(p0.get("hasMore") is True, "hasMore=True（54 > 20）", p0.get("hasMore"))
        ok(sorted(p0.get("sids") or []) == sorted(ids),
           "sids = 全部 %d 个未读 session_id" % N, len(p0.get("sids") or []))
        ver0 = p0.get("ver")
        ok(isinstance(ver0, str) and len(ver0) == 16, "ver = 16 位摘要", ver0)

        # ---------- 2. notModified（ver 命中）也带 count/hasMore/ver ----------
        st, p1 = call(wb_api.h_agent_unread, {"ver": ver0})
        ok(st == 200 and p1.get("notModified") is True, "ver 命中 → notModified", (st, p1.get("notModified")))
        ok(p1.get("count") == N and p1.get("hasMore") is True and p1.get("ver") == ver0,
           "notModified 响应带 count/hasMore/ver", (p1.get("count"), p1.get("hasMore"), p1.get("ver")))
        ok("unread" not in p1 and "sids" not in p1, "notModified 是轻量响应（不带 unread/sids）", sorted(p1.keys()))
        st, p2 = call(wb_api.h_agent_unread, {"ver": "0000000000000000"})
        ok(p2.get("notModified") is None and p2.get("count") == N and len(p2.get("unread") or []) == 20,
           "ver 不匹配 → 返回完整响应")

        # ---------- 3. clear=1&sid= 单条 ----------
        target = ids[7]
        st, p3 = call(wb_api.h_agent_unread, {"clear": "1", "sid": target})
        ok(st == 200 and p3.get("cleared") == 1, "clear=1&sid=<未读会话> → cleared=1", p3.get("cleared"))
        ok(p3.get("count") == N - 1, "单清后 count = 剩余总数 %d" % (N - 1), p3.get("count"))
        ok(len(p3.get("sids") or []) == N - 1 and target not in (p3.get("sids") or []),
           "单清后 sids 不含该 sid，其余 %d 个仍在" % (N - 1), len(p3.get("sids") or []))
        ok(p3.get("hasMore") is True and len(p3.get("unread") or []) == 20, "单清后 hasMore=True、unread 仍 20 条")
        ok("unread" not in (S.load(target) or {}) and S.load(target) is not None,
           "单清：该会话文件仍在但 unread 已摘掉（不删会话）")
        other = ids[8]
        ok(bool((S.load(other) or {}).get("unread")), "单清只清目标：相邻会话 %s 仍带 unread" % other)
        st, p4 = call(wb_api.h_agent_unread, {"clear": "1", "sid": target})
        ok(p4.get("cleared") == 0 and p4.get("count") == N - 1, "再次单清同一 sid → cleared=0，count 不变", (p4.get("cleared"), p4.get("count")))
        st, p5 = call(wb_api.h_agent_unread, {"clear": "1", "sid": "no-such-session-xyz"})
        ok(p5.get("cleared") == 0 and p5.get("count") == N - 1, "单清不存在 sid → cleared=0，count 不变", (p5.get("cleared"), p5.get("count")))
        st, p6 = call(wb_api.h_agent_unread, {"clear": "1", "sid": "unread-fix-read"})
        ok(p6.get("cleared") == 0 and (S.load("unread-fix-read") or {}).get("messages"),
           "单清已读会话 → cleared=0，会话消息原样保留", (p6.get("cleared"), len((S.load("unread-fix-read") or {}).get("messages") or [])))

        # ---------- 4. clear=1 全清（不是只清前 20） ----------
        remain = N - 1
        st, p7 = call(wb_api.h_agent_unread, {"clear": "1"})
        ok(st == 200 and p7.get("cleared") == remain, "clear=1 无 sid → cleared=%d（清全部剩余，不是只清 20）" % remain, p7.get("cleared"))
        ok(p7.get("count") == 0 and p7.get("unread") == [] and p7.get("sids") == [],
           "全清后 count=0 / unread=[] / sids=[]", (p7.get("count"), len(p7.get("unread") or []), len(p7.get("sids") or [])))
        ok(p7.get("hasMore") is False, "全清后 hasMore=False", p7.get("hasMore"))
        ok(S.unread_count() == 0, "临时 state 全清后 unread_count()=0", S.unread_count())
        ok(not any((S.load(sid) or {}).get("unread") for sid in ids), "全清后 54 个会话文件均无 unread")
        ok((S.load("unread-fix-read") or {}).get("messages"), "全清不删已读会话 unread-fix-read")
        st, p8 = call(wb_api.h_agent_unread, {"clear": "1"})
        ok(p8.get("cleared") == 0 and p8.get("count") == 0, "空结果再 clear=1 → cleared=0，不报错", (p8.get("cleared"), p8.get("count")))
        st, p9 = call(wb_api.h_agent_unread, {})
        ok(p9.get("count") == 0 and p9.get("hasMore") is False and p9.get("unread") == [] and p9.get("sids") == [],
           "全清后普通 GET → 空快照（count=0/hasMore=False）", (p9.get("count"), p9.get("hasMore")))

        # ---------- 5. hasMore 边界 & ver 变化 ----------
        for sid in ids[:20]:
            S.mark_unread(sid, {"text": "again", "status": "done", "chars": 5})
        st, pa = call(wb_api.h_agent_unread, {})
        ok(pa.get("count") == 20 and len(pa.get("unread") or []) == 20 and pa.get("hasMore") is False,
           "边界：20 条未读 → count=20、unread=20、hasMore=False", (pa.get("count"), pa.get("hasMore")))
        ok(pa.get("ver") and pa.get("ver") != ver0, "ver 随内容变化（重新未读后 ver ≠ 旧 ver）", (ver0, pa.get("ver")))
        st, pb = call(wb_api.h_agent_unread, {"ver": pa.get("ver")})
        ok(pb.get("notModified") is True and pb.get("count") == 20 and pb.get("hasMore") is False,
           "新 ver 命中 → notModified 且 hasMore=False", (pb.get("notModified"), pb.get("hasMore")))
        S.mark_unread(ids[20], {"text": "21st", "status": "done", "chars": 4})
        st, pc = call(wb_api.h_agent_unread, {})
        ok(pc.get("count") == 21 and len(pc.get("unread") or []) == 20 and pc.get("hasMore") is True,
           "边界：21 条未读 → count=21、unread=20、hasMore=True", (pc.get("count"), pc.get("hasMore")))

        # ---------- 6. /api/sessions/unread（sessions.h_unread）同一套语义 ----------
        st, q0 = call(S.h_unread, {})
        ok(st == 200 and q0.get("count") == 21 and q0.get("hasMore") is True and len(q0.get("sids") or []) == 21,
           "sessions/unread 同步语义：count=21 / hasMore=True / sids=21", (q0.get("count"), q0.get("hasMore")))
        st, q1 = call(S.h_unread, {"clear": "1", "sid": ids[0]})
        ok(q1.get("cleared") == 1 and q1.get("count") == 20, "sessions/unread clear=1&sid= 单清 → cleared=1、count=20", (q1.get("cleared"), q1.get("count")))
        st, q2 = call(S.h_unread, {"clear": "1"})
        ok(q2.get("cleared") == 20 and q2.get("count") == 0, "sessions/unread clear=1 全清 → cleared=20、count=0", (q2.get("cleared"), q2.get("count")))
        st, q3 = call(S.h_unread, {"ver": q2.get("ver") or ""})
        ok(q3.get("notModified") is True and q3.get("count") == 0 and q3.get("hasMore") is False,
           "sessions/unread notModified 也带 count/hasMore", (q3.get("notModified"), q3.get("count"), q3.get("hasMore")))

        # ---------- 7. 生产 state 未被本测试触碰 ----------
        prod_after = prod_snapshot()
        info("生产 state/sessions/index.json（只读对照）：%s" % json.dumps(prod_after, ensure_ascii=False))
        ok(prod_before == prod_after, "生产 state/sessions/index.json 全程未变（只读对照）",
           (prod_before.get("unread"), prod_after.get("unread"), prod_after.get("error")))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        ok(False, "测试过程未抛异常", repr(e))
    finally:
        S.DIR, S.INDEX = orig_dir, orig_index
        if orig_hssd is None:
            sys.modules.pop("history_ssd", None)
        else:
            sys.modules["history_ssd"] = orig_hssd
        if args.keep_temp:
            info("保留临时目录：%s" % tmp)
        else:
            shutil.rmtree(str(tmp), ignore_errors=True)
            info("已清理临时目录：%s" % tmp)
        ok(not tried_prod, "全程未对生产 8210 发起 clear/写请求（本脚本不发任何 HTTP）")

    print("\n==== unread-fix 汇总：PASS %d / FAIL %d ====" % (PASS, FAIL))
    if FAILED:
        print("失败项：\n - " + "\n - ".join(FAILED))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
