# -*- coding: utf-8 -*-
"""_test_approval_atomic.py — S1-X 审批一次性原子消费/过期校验（离线，临时副本）。

全部写操作指向 tempfile：替换 tools.APPROVAL_DIR、tools.PENDING_FILE、HI.HOLDINGS、
HI.STAGE_DIR；生产 holdings / state 不变（最后比对真实 holdings 的 sha）。
验证:
  T1 16 并发 confirm=true 同一 approval → 恰好 1 次成功写，持有平台只新增 1 个 scrapbook 快照
  T2 写完凭证不可再用 → 第二次拒写
  T3 过期（expiresAt 过去）→ 拒写、无新增
  T4 缺失 expiresAt → 拒写、无新增（不再默认放行）
  T5 成功期间 approval 文件消失（已消费）
  T6 真实 holdings 哈希未变
"""
import hashlib
import json
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import tools
import holdings_import as HI

N = 0
FAIL = 0


def check(name, ok, detail=""):
    global N, FAIL
    N += 1
    if not ok:
        FAIL += 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail) if detail else ""))
    return bool(ok)


def payload(platform, total=100.0):
    return {"platform": platform, "date": "2026-12-20",
            "holdings": [{"name": "v2审批测试基金", "marketValue": total, "type": "fund"}],
            "cash": 0, "total_from_image": total, "confirm": True}


def snaps(path, platform):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return len([s for s in (d.get("snapshots") or []) if s.get("platform") == platform])
    except Exception:
        return -1


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_approval_atomic_"))
    real = HI.HOLDINGS
    real_sha0 = hashlib.sha256(real.read_bytes()).hexdigest() if real.exists() else ""
    old = (tools.APPROVAL_DIR, tools.PENDING_FILE, HI.HOLDINGS, HI.STAGE_DIR)
    try:
        shutil.copy2(real, tmp / "holdings.json")
        HI.HOLDINGS = tmp / "holdings.json"
        HI.STAGE_DIR = tmp / "staging"
        tools.APPROVAL_DIR = tmp / "approvals"
        tools.PENDING_FILE = tmp / "pending_writes.json"
        tools.APPROVAL_DIR.mkdir(parents=True, exist_ok=True)

        p1 = "v2-atomic-" + str(int(time.time() * 1000))
        d0 = payload(p1); d0["confirm"] = False
        r = tools.t_write_holdings(**d0)
        aid = r.get("approval_id")
        check("T0 confirm=false 只暂存并给 approval_id", bool(r.get("staged_only")) and bool(aid), r.get("approval_id"))
        rec = [x for x in tools.pending_writes() if x.get("approval_id") == aid]
        check("T0b 待确认记录已登记", bool(rec), len(tools.pending_writes()))
        rec = rec[-1] if rec else {}
        okg, why = tools.grant_approval(aid, rec.get("platform"), rec.get("date"), rec.get("total"),
                                        "自动化测试确认", staging_file=rec.get("staging_file"))
        check("T0c 确认凭证落盘（带 exp）", bool(okg), why)
        p = tools._approval_path(aid)
        apro = json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else {}
        check("T0d 凭证有 expiresAt 且未过期", float(apro.get("expiresAt") or 0) > time.time(), apro.get("expiresAt"))

        before = snaps(HI.HOLDINGS, p1)
        barrier = threading.Barrier(16)

        def worker(_):
            barrier.wait(timeout=15)
            try:
                d = payload(p1); d["approval_id"] = aid
                return tools.t_write_holdings(**d)
            except Exception as e:
                return {"ok": False, "error": "EXC:" + repr(e)}

        with ThreadPoolExecutor(max_workers=16) as ex:
            outs = list(ex.map(worker, range(16)))
        succ = [x for x in outs if x.get("ok") and not x.get("needs_approval")]
        after = snaps(HI.HOLDINGS, p1)
        check("T1a 16 并发同一 approval → 恰好 1 次成功", len(succ) == 1,
              {"success": len(succ), "needs_approval": sum(1 for x in outs if x.get("needs_approval")),
               "errors": sorted({str(x.get("error"))[:80] for x in outs if not x.get("ok") and not x.get("needs_approval")})[:2]})
        check("T1b 平台快照只新增 1（before=%s after=%s）" % (before, after), after == before + 1,
              {"before": before, "after": after})
        check("T1c 原 approval 文件已被消费（不存在）", not (p and p.exists()), str(p))

        # T2 再次使用同一 approval → 拒写
        d2 = payload(p1); d2["approval_id"] = aid
        r2 = tools.t_write_holdings(**d2)
        check("T2 同一凭证第二次 → 拒写且不新增", bool(r2.get("needs_approval")) and snaps(HI.HOLDINGS, p1) == after,
              {k: r2.get(k) for k in ("ok", "needs_approval", "error")})

        # T3 过期 / T4 缺 expiresAt
        for idx, mut in enumerate(["expired", "missing"]):
            pn = "v2-%s-%d-%d" % (mut, int(time.time() * 1000), idx)
            dn = payload(pn); dn["confirm"] = False
            rn = tools.t_write_holdings(**dn)
            an = rn.get("approval_id")
            recn = [x for x in tools.pending_writes() if x.get("approval_id") == an][-1]
            okg, why = tools.grant_approval(an, recn.get("platform"), recn.get("date"), recn.get("total"),
                                            "自动化测试确认", staging_file=recn.get("staging_file"))
            pn_file = tools._approval_path(an)
            doc = json.loads(pn_file.read_text(encoding="utf-8"))
            if mut == "expired":
                doc["expiresAt"] = time.time() - 10
            else:
                doc.pop("expiresAt", None)
            pn_file.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            b = snaps(HI.HOLDINGS, pn)
            dconfirm = payload(pn); dconfirm["approval_id"] = an
            rr = tools.t_write_holdings(**dconfirm)
            label = "T3 过期" if mut == "expired" else "T4 缺失 expiresAt"
            check(label + " → 拒写且无新增", bool(rr.get("needs_approval")) and snaps(HI.HOLDINGS, pn) == b,
                  {"ok": rr.get("ok"), "needs_approval": rr.get("needs_approval"), "error": str(rr.get("error"))[:80]})

        real_sha1 = hashlib.sha256(real.read_bytes()).hexdigest() if real.exists() else ""
        check("T6 生产 holdings 哈希未变", real_sha1 == real_sha0, real_sha1[:16])
    finally:
        tools.APPROVAL_DIR, tools.PENDING_FILE, HI.HOLDINGS, HI.STAGE_DIR = old
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n通过 %d 条 / 失败 %d 条" % (N - FAIL, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
