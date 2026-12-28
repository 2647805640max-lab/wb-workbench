# -*- coding: utf-8 -*-
"""_test_sbx_commit_atomic.py — S1-X：sbx.commit_patch 一次性审批原子 claim（全临时目录）。

验证:
  T1 同一 approval 16 并发 commit → 恰好 1 个成功；写入文件一次；staging 被消费；
     原 approval 文件消失，APPROVALS_USED 只多 1 个 *.claim-* 文件。
  T2 workspace（AUTO_APPROVE_ROOTS）无审批文件提交 → 成功，审计 by=auto-root。
  T3 非 auto-root（只在 WRITE_ROOTS）无审批文件 → 拒绝，文件未变；approve 后提交 → 成功，审计 by=approved。
说明：把 sbx 的 BASE/WORKSPACE/... 全指到 temp，不碰生产样式。
"""
import concurrent.futures
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SBX_SERVER = Path(r"<SANDBOX>/server")
if str(SBX_SERVER) not in sys.path:
    sys.path.insert(0, str(SBX_SERVER))
import sbx  # noqa: E402

NP = NF = 0


def check(name, ok, detail=""):
    global NP, NF
    NP += 1 if ok else 0; NF += 0 if ok else 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:280] if detail != "" else ""), flush=True)
    return bool(ok)


def main():
    if not SBX_SERVER.exists():
        print("SKIP  sbx.py 不存在（非本机）"); return 0
    tmp = Path(tempfile.mkdtemp(prefix="sbx_atomic_"))
    ws = tmp / "workspace"; other = tmp / "other"
    ws.mkdir(); other.mkdir()
    f1 = ws / "target.txt"; f1.write_text("alpha\n", encoding="utf-8")
    f2 = other / "other.txt"; f2.write_text("beta\n", encoding="utf-8")
    # isolate all globals
    old = {k: getattr(sbx, k) for k in (
        "BASE", "WORKSPACE", "STAGING", "DONE", "APPROVALS", "APPROVALS_USED",
        "SNAPSHOTS", "AUDIT", "LOGS", "JOBS", "TMPDIR", "WRITE_ROOTS",
        "AUTO_APPROVE_ROOTS", "AUTO_COMMIT")}
    try:
        sbx.BASE = str(tmp); sbx.WORKSPACE = str(ws)
        sbx.STAGING = str(tmp / ".staging"); sbx.DONE = str(tmp / ".staging" / "done")
        sbx.APPROVALS = str(tmp / ".approvals"); sbx.APPROVALS_USED = str(tmp / ".approvals" / "used")
        sbx.SNAPSHOTS = str(tmp / ".snapshots"); sbx.AUDIT = str(tmp / ".audit")
        sbx.LOGS = str(tmp / ".logs"); sbx.JOBS = str(tmp / ".jobs"); sbx.TMPDIR = str(tmp / ".tmp")
        sbx.WRITE_ROOTS = (str(ws), str(other)); sbx.AUTO_APPROVE_ROOTS = (str(ws),)
        sbx.AUTO_COMMIT = False
        sbx._ensure_dirs()

        # ---- T1 16 并发同一 approval ----
        r1 = sbx.edit_file(str(f1), "alpha", "alpha-1")
        aid = r1["approval_id"]
        ok_ap = sbx.approve(aid, "v2-test", "atomic")["ok"]
        barrier = threading.Barrier(16)

        def one(_):
            barrier.wait(timeout=20)
            try:
                return ("ok", sbx.commit_patch(aid, confirm=True))
            except Exception as e:
                return ("err", type(e).__name__ + ": " + str(e)[:120])

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            outs = list(ex.map(one, range(16)))
        succ = [x for x in outs if x[0] == "ok"]
        errs = [x[1] for x in outs if x[0] == "err"]
        check("T1a 16 并发同一 approval → 恰好 1 个 commit 成功", ok_ap and len(succ) == 1,
              {"ok": len(succ), "err": len(errs), "errs": errs[:2]})
        check("T1b 文件内容是 alpha-1（写入只有 1 次）", f1.read_text(encoding="utf-8") == "alpha-1\n",
              repr(f1.read_text(encoding="utf-8")))
        check("T1c staging 记录已消费，原 approval 文件不存在",
              not (Path(sbx.STAGING) / (aid + ".json")).exists()
              and not (Path(sbx.APPROVALS) / (aid + ".json")).exists(), aid)
        claims = [p.name for p in (Path(sbx.APPROVALS_USED)).glob(aid + ".claim-*")]
        check("T1d APPROVALS_USED 只多 1 个 claim 文件", len(claims) == 1, claims)
        check("T1e 失败全部是可控 SandboxError（无未捕获异常类型）",
              all(e.startswith("SandboxError:") for e in errs), [e.split(":")[0] for e in errs[:4]])
        # 同一 approval 事后重试必须失败
        try:
            sbx.commit_patch(aid, confirm=True); again_ok = True
        except Exception:
            again_ok = False
        check("T1f 成功后再用同 approval → 拒绝", not again_ok)

        # ---- T2 workspace auto-root（无审批）----
        r2 = sbx.edit_file(str(f1), "alpha-1", "alpha-2")
        sid2 = r2["approval_id"]
        out2 = sbx.commit_patch(sid2, confirm=True)
        check("T2a workspace 无审批提交成功（auto-root 保留授权）", bool(out2.get("ok")),
              {"ok": out2.get("ok"), "committed": out2.get("committed")})
        check("T2b 文件变 alpha-2", f1.read_text(encoding="utf-8") == "alpha-2\n")
        def audit_rows(action_id=None):
            rows = []
            for p in Path(sbx.AUDIT).glob("audit-*.jsonl"):
                for line in p.read_text(encoding="utf-8").splitlines():
                    try:
                        d = json.loads(line)
                        if d.get("action") == "commit" and (action_id is None or d.get("id") == action_id):
                            rows.append(d)
                    except Exception:
                        pass
            return rows
        ar2 = audit_rows(sid2)
        check("T2c 审计 by=auto-root", bool(ar2) and ar2[-1].get("by") == "auto-root", ar2[-1] if ar2 else None)

        # ---- T3 非 auto-root 无审批拒绝 → approve 后通过 ----
        r3 = sbx.edit_file(str(f2), "beta", "beta-1")
        sid3 = r3["approval_id"]
        try:
            sbx.commit_patch(sid3, confirm=True); noap_ok = True
        except Exception:
            noap_ok = False
        check("T3a 非 auto-root 无审批提交 → 拒绝，文件未变", (not noap_ok) and f2.read_text(encoding="utf-8") == "beta\n",
              {"noap_ok": noap_ok, "content": f2.read_text(encoding="utf-8")})
        sbx.approve(sid3, "v2-test", "manual")
        out3 = sbx.commit_patch(sid3, confirm=True)
        ar3 = audit_rows(sid3)
        check("T3b approve 后提交成功、审计 by=approved", bool(out3.get("ok")) and bool(ar3) and ar3[-1].get("by") == "approved",
              ar3[-1] if ar3 else None)
    finally:
        for k, v in old.items():
            setattr(sbx, k, v)
        try:
            import shutil; shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    print("\n通过 %d 条 / 失败 %d 条" % (NP, NF))
    return 0 if NF == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
