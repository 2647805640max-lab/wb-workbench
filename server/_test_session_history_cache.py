# -*- coding: utf-8 -*-
"""会话历史 SSD 镜像 + 删除联动契约（临时 dir，不碰生产）。"""
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(r"<WB_ROOT>")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
N = F = 0


def check(name, ok, detail=""):
    global N, F
    N += 1
    F += 0 if ok else 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:260] if detail != "" else ""), flush=True)


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hist_ssd_test_"))
    session_dir = tmp / "state_sessions"
    ssd_dir = tmp / "ssd_cache"
    handoff_dir = tmp / "handoff"
    os.environ["WB_HISTORY_SSD_DIR"] = str(ssd_dir)
    os.environ["WB_HANDOFF_DIR"] = str(handoff_dir)

    import history_ssd
    import sessions
    import handoff_store
    old_dir, old_index = sessions.DIR, sessions.INDEX
    old_hdir = handoff_store.DIR
    old_rebuild = handoff_store._rebuild
    sessions.DIR, sessions.INDEX = session_dir, session_dir / "index.json"
    handoff_store.DIR = handoff_dir
    # _rebuild() writes the fixed production rag handoff.db; never let a temp test call it.
    handoff_store._rebuild = lambda: None
    try:
        s = sessions.create("SSD 镜像测试")
        sid = s["id"]
        sessions.append(sid, "user", "hello")
        p = ssd_dir / "sessions" / (sid + ".json")
        check("T1 save 后 SSD 镜像存在且内容含消息", p.exists() and "hello" in p.read_text(encoding="utf-8"), str(p))
        before = json.loads(p.read_text(encoding="utf-8"))
        check("T2 镜像 count/updated 与源会话一致", before.get("id") == sid and before.get("count") == 1
              and float(before.get("updated") or 0) > 0, str(before.get("count")))
        # add handoff files for the session to verify delete cascade
        handoff_dir.mkdir(parents=True, exist_ok=True)
        hp = handoff_dir / (handoff_store._safe(sid) + "-r1.md")
        hp.write_text("handoff", encoding="utf-8")
        hq = handoff_dir / (handoff_store._safe(sid) + "-r1.json")
        hq.write_text("{}", encoding="utf-8")
        other = handoff_dir / "other-sid-r1.md"
        other.write_text("keep", encoding="utf-8")
        sessions.delete(sid)
        check("T3 delete 同时删掉源会话和 SSD 镜像", not (session_dir / (sid + ".json")).exists() and not p.exists())
        check("T4 delete 清掉该会话 handoff，保留其他会话", not hp.exists() and not hq.exists() and other.exists())
        check("T5 delete 从索引移除", all(x.get("id") != sid for x in sessions._read_index()))
        st = history_ssd.status()
        check("T6 status 给出 root/sessions/bytes", str(ssd_dir) in st.get("root", "") and st.get("sessions") == 0, st)
    finally:
        sessions.DIR, sessions.INDEX = old_dir, old_index
        handoff_store.DIR = old_hdir
        handoff_store._rebuild = old_rebuild
        os.environ.pop("WB_HISTORY_SSD_DIR", None)
        os.environ.pop("WB_HANDOFF_DIR", None)
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    print("\n通过 %d 条 / 失败 %d 条" % (N, F))
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
