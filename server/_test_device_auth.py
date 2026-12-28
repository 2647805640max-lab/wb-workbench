# -*- coding: utf-8 -*-
"""S1-X 设备身份握手契约（临时文件，不触碰生产 device_auth.json）。

覆盖：一次性配对、首个设备后拒绝公网再配对、HMAC 正验、路径/签名/时间窗/重放拒绝、
设备吊销、以及 wb_api.is_public_request 对已验签设备不再按公网降级。
"""
import os
import pathlib
import sys
import tempfile
import time
import types

ROOT = pathlib.Path(r"<WB_ROOT>")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
N = F = 0


def check(name, ok, detail=""):
    global N, F
    N += 1
    F += 0 if ok else 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:260] if detail != "" else ""), flush=True)
    return bool(ok)


def req(method, path, did, secret, ts=None, nonce=None, sig=None):
    now = int(time.time()) if ts is None else int(ts)
    nonce = nonce or os.urandom(16).hex()
    if sig is None:
        sig = device_auth.sign_for_tests(secret, method, path, now, nonce)
    h = {"X-WB-Device": did, "X-WB-Ts": str(now), "X-WB-Nonce": nonce, "X-WB-Sig": sig}
    return types.SimpleNamespace(method=method, raw_path=path, headers=h), nonce


def main():
    global device_auth
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="devauth_test_"))
    sp = tmp / "device_auth.json"
    os.environ["WB_DEVICE_AUTH_FILE"] = str(sp)
    import device_auth

    check("T1 初始无设备", device_auth.device_count() == 0)
    did = "dev-test-" + os.urandom(4).hex()
    rec, err = device_auth.pair_device(did, "unit-phone", allow_new_when_others=False)
    check("T2 首次配对成功且 secret 为 64 hex", err == "" and rec and len(rec["secret"]) == 64, err)
    secret = rec["secret"]
    check("T3 设备文件已落盘且列出不含 secret", sp.exists() and device_auth.device_count() == 1
          and "secret" not in str(device_auth.list_devices()), "")
    r2, e2 = device_auth.pair_device(did, "again", True)
    check("T4 同 id 不可重复取回 secret", e2 == "E_DEVICE_EXISTS" and r2 is None, e2)
    r3, e3 = device_auth.pair_device("dev-test-other", "other", allow_new_when_others=False)
    check("T5 已有一个设备后公网不允许新设备", e3 == "E_DEVICE_BOUND", e3)

    rq, nonce = req("GET", "/api/device/status?x=1", did, secret)
    got = device_auth.verify_request(rq)
    check("T6 正确 HMAC 验签通过并返回设备", got and got.get("device_id") == did, got)
    got2 = device_auth.verify_request(rq)
    check("T7 同 nonce 重放被拒", got2 is None)
    rq_bad, _ = req("GET", "/api/device/status?x=1", did, secret, sig="0" * 64)
    check("T8 错签名被拒", device_auth.verify_request(rq_bad) is None)
    rq_path, _ = req("GET", "/api/device/status?x=1", did, secret)
    rq_path.raw_path = "/api/device/status?x=2"
    check("T9 改路径被拒", device_auth.verify_request(rq_path) is None)
    rq_old, _ = req("GET", "/api/device/status", did, secret, ts=int(time.time()) - 1000)
    check("T10 过期时间窗被拒", device_auth.verify_request(rq_old) is None)
    rq_unk, _ = req("GET", "/api/device/status", "dev-unknown-000", secret)
    check("T11 未登记设备被拒", device_auth.verify_request(rq_unk) is None)

    import wb_api
    class R(dict):
        def __init__(self, headers):
            super().__init__()
            self.headers = headers
            self.method = "GET"
            self.raw_path = "/api/device/status"
    pub = R({"X-WB-Origin": "public"})
    check("T12 无设备证明的公网请求仍 public", wb_api.is_public_request(pub) is True)
    pub["wb_device_auth"] = {"device_id": did}
    check("T13 已验签设备不再按公网降级", wb_api.is_public_request(pub) is False)
    check("T14 非 public 头仍按原样", wb_api.is_public_request(R({"X-WB-Origin": "local"})) is False)

    check("T15 revoke 后旧签名立即失效", device_auth.revoke_device(did) and device_auth.device_count() == 0,
          "")
    rq_rev, _ = req("GET", "/api/device/status", did, secret)
    check("T16 revoke 后验签被拒", device_auth.verify_request(rq_rev) is None)

    try:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        os.environ.pop("WB_DEVICE_AUTH_FILE", None)
    except Exception:
        pass
    print("\n通过 %d 条 / 失败 %d 条" % (N, F))
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
