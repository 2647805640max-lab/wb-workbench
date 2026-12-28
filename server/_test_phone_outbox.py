# -*- coding: utf-8 -*-
"""2026-12-18：PC → 私人工作台 App 出件箱 phone_outbox 单测（只碰临时目录）。"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import phone_outbox as po

from pathlib import Path
TMP = tempfile.mkdtemp(prefix="po_test_")
OLD_STORE = po.STORE
po.STORE = Path(TMP) / "store"
src = os.path.join(TMP, "src")
os.makedirs(src, exist_ok=True)
PASS = FAIL = 0


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("[PASS]", name, detail)
    else:
        FAIL += 1
        print("[FAIL]", name, detail)


def mk(name, data):
    p = os.path.join(src, name)
    with open(p, "wb") as f:
        f.write(data)
    return p


try:
    txt = mk("报告 2026.txt", "第一行\n第二行 hello\n".encode("utf-8"))
    img = mk("pic.png", b"\x89PNG\r\n\x1a\n" + b"A" * 500)
    r = po.add_files([txt, img], text="发你的资料")
    ok("add ok", r.get("ok") is True and len(r.get("sent", [])) == 2, r.get("message"))
    ok("channel app", r.get("channel") == "app")
    byname = {x["name"]: x for x in r["sent"]}
    ok("txt kind=file", byname["报告 2026.txt"]["kind"] == "file")
    ok("png kind=image", byname["pic.png"]["kind"] == "image")
    ok("sha matches", byname["报告 2026.txt"]["sha256"] == hashlib.sha256(open(txt, "rb").read()).hexdigest())
    ok("ids 12 hex", all(len(x["id"]) == 12 for x in r["sent"]))

    L = po.listing()
    ok("listing has 2", L.get("ok") and L.get("total") == 2, str(L.get("count")))
    it = [x for x in L["items"] if x["name"] == "报告 2026.txt"][0]
    ok("listing no disk path", "sha256" not in it and "path" not in it)
    ok("caption stored", it.get("text") == "发你的资料")
    path, meta = po.resolve(it["id"])
    ok("resolve bytes", open(path, "rb").read() == open(txt, "rb").read())
    ok("resolve wrong id None", po.resolve("000000000000") is None)
    ok("resolve traversal None", po.resolve("../x") is None and po.resolve(it["id"] + "/../x") is None)

    # 源文件删了不影响出件箱副本
    os.remove(txt)
    path, meta = po.resolve(it["id"])
    ok("copy decoupled from source", os.path.isfile(path) and open(path, "rb").read().startswith(b"\xe7\xac\xac"))

    # 超 30MB 拒
    big = mk("big.bin", b"")
    with open(big, "wb") as f:
        f.truncate(int(30 * 1048576) + 1)
    r2 = po.add_files([big])
    ok("31MB refused", r2.get("ok") is False and r2.get("refused") is True and not r2["sent"], r2.get("message"))
    # 缺一个 → 整批不发
    before = po.listing()["total"]
    r3 = po.add_files([os.path.join(src, "不存在.txt"), os.path.join(src, "pic.png")])
    ok("missing refuses whole batch", r3.get("refused") is True and len(r3["sent"]) == 0
       and po.listing()["total"] == before)

    # 图片 >10MB → file
    bigimg = mk("big.jpg", b"")
    with open(bigimg, "wb") as f:
        f.truncate(int(10 * 1048576) + 1)
    r4 = po.add_files([bigimg])
    ok(">10MB jpg kind=file", r4.get("ok") and r4["sent"][0]["kind"] == "file")

    # 清理：把一条改成 15 天前，下一次 add 应删掉它
    old_id = it["id"]
    mp = os.path.join(po.STORE, old_id + ".json")
    m = json.load(open(mp, encoding="utf-8"))
    m["ts"] = time.time() - 15 * 86400
    open(mp, "w", encoding="utf-8").write(json.dumps(m, ensure_ascii=False))
    r5 = po.add_files([img])
    ok("old entry pruned", po.resolve(old_id) is None and not os.path.exists(os.path.join(po.STORE, old_id + ".bin")))
    ok("cleanup didn't kill new", r5.get("ok") and len(po.listing()["items"]) >= 1)

    # delete
    did = r5["sent"][0]["id"]
    ok("delete", po.delete(did) and po.resolve(did) is None)
    ok("delete bad id", po.delete("../x") is False)
finally:
    po.STORE = OLD_STORE
    shutil.rmtree(TMP, ignore_errors=True)

print("SUMMARY:", "PASS" if FAIL == 0 else "FAIL", "pass=%d fail=%d" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
