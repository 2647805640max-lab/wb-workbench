# -*- coding: utf-8 -*-
"""S1-X 紧急停止最小闸门契约（纯临时文件，不碰生产状态）。

覆盖：未激活不拦；activate 写状态后 write_holdings/commit_patch 立即如实拒绝且不落盘；
不带出“已成功”；clear 后恢复；state 文件损坏时 fail-closed。
"""
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(r"<WB_ROOT>")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SBX_SERVER = pathlib.Path(r"<SANDBOX>/server")
if str(SBX_SERVER) not in sys.path:
    sys.path.insert(0, str(SBX_SERVER))

N = F = 0


def check(name, ok, detail=""):
    global N, F
    N += 1
    F += 0 if ok else 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:260] if detail != "" else ""), flush=True)
    return bool(ok)


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="estop_test_"))
    sp = tmp / "estop.json"
    os.environ["WB_ESTOP_FILE"] = str(sp)
    import estop
    import tools
    import sbx

    check("T1 初始未激活", estop.status().get("active") is False and not estop.is_active() and not sp.exists())
    r = estop.activate("自检急停", "unit")
    check("T2 activate 持久写入，status 回读一致", estop.is_active() and sp.exists() and estop.status().get("reason") == "自检急停",
          estop.status())
    try:
        estop.assert_not_stopped("x")
        raised = False
    except Exception as e:
        raised = getattr(e, "code", "") == "E_EMERGENCY_STOP"
    check("T3 assert_not_stopped 抛 E_EMERGENCY_STOP", raised)
    res = tools.t_write_holdings(platform="急停测试", holdings=[], cash=0, confirm=True, approval_id="no-such")
    check("T4 急停时 write_holdings 如实拒绝且带 E_EMERGENCY_STOP（无落盘）",
          isinstance(res, dict) and res.get("ok") is False and res.get("code") == "E_EMERGENCY_STOP"
          and res.get("emergency_stop") is True and "没有任何落盘" in str(res.get("error")),
          res)
    try:
        sbx.commit_patch("deadbeef", True)
        sm = ""
    except Exception as e:
        sm = str(e)
    check("T5 急停时 commit_patch 在加载暂存前就拒绝（未落盘）", "紧急停止" in sm and "commit_patch 被拒绝" in sm, sm)
    estop.clear()
    check("T6 clear 后恢复 inactive", estop.status().get("active") is False and not sp.exists())
    # fail-closed: corrupted state file must not grant writes
    sp.write_text("not json", encoding="utf-8")
    check("T7 状态文件损坏时 fail-closed（视为激活）", estop.status().get("active") is True and estop.is_active())
    estop.clear()
    try:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        os.environ.pop("WB_ESTOP_FILE", None)
    except Exception:
        pass
    print("\n通过 %d 条 / 失败 %d 条" % (N, F))
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
