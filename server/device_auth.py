# -*- coding: utf-8 -*-
"""S1-X follow-up: per-device proof-of-possession for the phone public-tunnel path.

The static X-WB-Token remains the legacy bootstrap credential.  On first
handshake from the phone app (no device registered yet), POST /api/device/pair
returns a random per-device HMAC key once.  The phone stores that key in its
private SharedPreferences and signs every native PC request with:

    X-WB-Device: <device id>
    X-WB-Ts:     <epoch seconds>
    X-WB-Nonce:  <random hex, single-use>
    X-WB-Sig:    HMAC-SHA256(device_key, METHOD + "\n" + raw_path + "\n" + ts + "\n" + nonce)

A validated signature both proves device possession and lets wb_api treat the
request as the paired phone even when it arrived through wb_pubproxy (which
still injects X-WB-Origin: public).  Unsigned token-only public requests keep
the old reduced public policy.  No secret is logged or sent to the web UI.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.-]{8,80}$")
_NONCE_RE = re.compile(r"^[0-9a-fA-F]{16,96}$")
CLOCK_SKEW_SEC = 300
NONCE_TTL_SEC = 600
_USED_NONCES = {}  # device_id + nonce -> expiry(time.time)


def state_path():
    p = os.environ.get("WB_DEVICE_AUTH_FILE")
    return Path(p) if p else ROOT / "state" / "device_auth.json"


def _load():
    p = state_path()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("devices"), dict):
            return d
    except Exception:
        pass
    return {"devices": {}, "updated": 0}


def _save(d):
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    d["updated"] = time.time()
    tmp = str(p) + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass
    os.replace(tmp, p)


def _clean_headers(headers):
    out = {}
    try:
        for k, v in headers.items():
            out[str(k).lower()] = str(v)
    except Exception:
        pass
    return out


def device_count():
    return len(_load().get("devices") or {})


def list_devices():
    """Safe projection: never expose the secret."""
    out = []
    for did, r in (_load().get("devices") or {}).items():
        if not isinstance(r, dict):
            continue
        out.append({"device_id": did, "name": r.get("name") or "",
                    "created": r.get("created") or 0, "last_seen": r.get("last_seen") or 0})
    return out


def pair_device(device_id, name="", allow_new_when_others=False):
    """Create a device once. Returns (record_with_secret, error_code).

    A public (tunnel) request may enroll only when this is the very first
    device.  Additional or replacement devices must come from a local request
    (not tagged public), then reuse the bootstrap token.  Existing device ids
    are never allowed to re-fetch their secret through the network.
    """
    device_id = str(device_id or "").strip()
    if not _DEVICE_RE.match(device_id):
        return None, "E_DEVICE_ID"
    d = _load()
    devices = d.setdefault("devices", {})
    if device_id in devices:
        return None, "E_DEVICE_EXISTS"
    if devices and not allow_new_when_others:
        return None, "E_DEVICE_BOUND"
    rec = {"name": str(name or "phone")[:80], "secret": secrets.token_hex(32),
           "created": time.time(), "last_seen": 0}
    devices[device_id] = rec
    _save(d)
    return {"device_id": device_id, "secret": rec["secret"], "algorithm": "HMAC-SHA256"}, ""


def revoke_device(device_id):
    d = _load()
    dev = d.get("devices") or {}
    if device_id in dev:
        dev.pop(device_id, None)
        _save(d)
        return True
    return False


def verify_request(request, now=None):
    """Return a safe device projection if this request carries a valid signature.

    Returns None for missing/invalid/expired/replayed signatures.  Never raises
    for malformed headers; callers fall back to normal token authentication.
    """
    try:
        h = _clean_headers(request.headers)
        did = (h.get("x-wb-device") or "").strip()
        ts_s = (h.get("x-wb-ts") or "").strip()
        nonce = (h.get("x-wb-nonce") or "").strip()
        sig = (h.get("x-wb-sig") or "").strip().lower()
        if not did or not ts_s or not nonce or not sig:
            return None
        if not _DEVICE_RE.match(did) or not _NONCE_RE.match(nonce) or len(sig) != 64:
            return None
        try:
            ts = int(float(ts_s))
        except Exception:
            return None
        now = time.time() if now is None else float(now)
        if abs(now - ts) > CLOCK_SKEW_SEC:
            return None
        rec = (_load().get("devices") or {}).get(did)
        if not isinstance(rec, dict) or not rec.get("secret"):
            return None
        path = getattr(request, "raw_path", "") or getattr(request, "path_qs", "") or ""
        msg = ("%s\n%s\n%s\n%s" % (str(request.method or "").upper(), path, ts_s, nonce)).encode("utf-8")
        try:
            key = bytes.fromhex(str(rec["secret"]))
        except Exception:
            return None
        expect = hmac.new(key, msg, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expect):
            return None
        ukey = did + ":" + nonce
        exp = _USED_NONCES.get(ukey)
        if exp and exp > now:
            return None
        # prune occasionally; bounded enough for a personal server
        if len(_USED_NONCES) > 4096:
            for k in list(_USED_NONCES.keys()):
                if _USED_NONCES[k] <= now:
                    _USED_NONCES.pop(k, None)
        _USED_NONCES[ukey] = now + NONCE_TTL_SEC
        # Low-frequency observability: proves the phone is using its device key.
        try:
            if now - float(rec.get("last_seen") or 0) > 30.0:
                d = _load()
                r = (d.get("devices") or {}).get(did)
                if isinstance(r, dict):
                    r["last_seen"] = now
                    _save(d)
        except Exception:
            pass
        return {"device_id": did, "name": rec.get("name") or ""}
    except Exception:
        return None


def sign_for_tests(secret_hex, method, path, ts, nonce):
    """Pure helper used by the contract test (and CLI diagnostics, not a route)."""
    msg = ("%s\n%s\n%s\n%s" % (str(method).upper(), path, str(ts), str(nonce))).encode("utf-8")
    return hmac.new(bytes.fromhex(secret_hex), msg, hashlib.sha256).hexdigest()
