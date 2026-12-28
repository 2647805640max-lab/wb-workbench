#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""scripts/test_security_apk_20261228.py — vc91 安全收口可复跑校验（task-9）

做四类校验（token 值只从 config.json 读取到内存，**绝不打印**，只打印长度/sha256 前 12 位/命中次数）：
  A. 源码树 _phone_pull/wb_dec_vc87：token 字节出现 0 次；PcChat.smali 无 DEF_TOKEN，load() 的 vault 缺失回退改为 return null；
     AndroidManifest 源文件 usesCleartextTraffic=false + networkSecurityConfig；res/xml/network_security_config.xml 语义；apktool.yml 91/0.0.10；pc-core 版本。
  B. 产物 APK：zip 全条目（dex/assets/res/resources.arsc/…）token 出现 0 次；assets/ui 与源码逐文件 sha256 全一致；
     aapt2 badging versionCode=91/versionName=0.0.10；apksigner 证书 0ff975c7…；zipalign -c；编译后的 AndroidManifest（AXML）与
     res/xml/network_security_config.xml（AXML）结构（base=false / domain-config=true / 127.0.0.1,localhost,::1）；资源 id 对应；
     vc90 旧包基线命中 >0（证明扫描器有效）；可选 jadx 反编译 classes.dex 的 PcChat.load()。
  C. 真机（--no-device 可关）：adb 包版本 91/0.0.10、进程存活、App 本地 8790 可 GET（首页 + /api/pc/config 的 hasToken/hasConfig +
     /api/pc/handshake 的 ok）、logcat 无 CLEARTEXT 拦截/无 token empty/无 cfg is null/无 FATAL、wb-notify poll 持续、
     state/device_auth.json last_seen 推进（设备签名请求生效）。
用法：python scripts/test_security_apk_20261228.py [--apk PATH] [--no-device] [--no-jadx]
退出码：0=全过（允许 SKIP）；1=有 FAIL。
"""
import os
import sys
import re
import json
import time
import struct
import shutil
import zipfile
import hashlib
import argparse
import tempfile
import subprocess
import urllib.request
import urllib.error
import http.cookiejar
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PULL = os.path.join(ROOT, "_phone_pull")
DEC = os.path.join(PULL, "wb_dec_vc87")
DEFAULT_APK = os.path.join(PULL, "wb_vc91_signed.apk")
VC90_APK = os.path.join(PULL, "wb_vc90_signed.apk")
SNAP_MANIFEST = os.path.join(PULL, "wb_vc91_buildsnap_manifest.json")
BUILD_TOOLS = r"D:\android-sdk\build-tools\36.1.0"
JADX_BAT = r"<TOOLS_DIR>\jadx\bin\jadx.bat"
ADB_SERIAL = os.environ.get("WB_ADB_SERIAL", "7b557194")
EXPECTED_CERT_SHA256 = "0ff975c7980d31a0405b0569e53d5e3d2bbdc655b4781c396ea805654c9ec6f4"
EXPECTED_VC, EXPECTED_VN = "91", "0.0.10"
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"

PASS = 0
FAIL = 0
SKIP = 0
FAILED = []


def ok(cond, name, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS " + name + ((" | " + detail) if detail else ""))
    else:
        FAIL += 1
        FAILED.append(name)
        print("FAIL " + name + ((" | " + detail) if detail else ""))
    return bool(cond)


def skip(name, why=""):
    global SKIP
    SKIP += 1
    print("SKIP " + name + ((" | " + why) if why else ""))


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, timeout=180, cwd=None):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, cwd=cwd)
        out = p.stdout.decode("utf-8", "replace")
        return p.returncode, out
    except Exception as e:  # noqa: BLE001
        return -1, "EXC " + repr(e)


def tool(name, args, timeout=180):
    exe = os.path.join(BUILD_TOOLS, name)
    if name.lower().endswith((".bat", ".cmd")):
        return run(["cmd", "/c", exe] + args, timeout=timeout)
    return run([exe] + args, timeout=timeout)


def load_token():
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    tok = cfg["auth"]["token"]
    assert isinstance(tok, str) and len(tok) >= 16
    return tok


# ------------------------------------------------------------------ AXML (compiled binary XML) parser
def _len8(buf, pos):
    b = buf[pos]
    pos += 1
    if b & 0x80:
        b2 = buf[pos]
        pos += 1
        return ((b & 0x7f) << 8) | b2, pos
    return b, pos


def parse_axml(data):
    """Return list of events: ('start', tag, [(attr, value)...]) | ('end', tag, []) | ('text', text, [])."""
    magic, hdr_size, _total = struct.unpack_from("<HHI", data, 0)
    if magic != 0x0003:
        raise ValueError("not AXML: 0x%x" % magic)
    strings = []
    events = []
    pos = hdr_size
    while pos + 8 <= len(data):
        ctype, chdr, csize = struct.unpack_from("<HHI", data, pos)
        if csize == 0:
            break
        if ctype == 0x0001:  # string pool
            string_count, _style_count, flags, strings_start, _styles_start = struct.unpack_from("<IIIII", data, pos + 8)
            is_utf8 = bool(flags & 0x100)
            offsets = struct.unpack_from("<%dI" % string_count, data, pos + 28)
            base = pos + strings_start
            for off in offsets:
                p = base + off
                if is_utf8:
                    _, p = _len8(data, p)
                    blen, p = _len8(data, p)
                    strings.append(data[p:p + blen].decode("utf-8", "replace"))
                else:
                    l = struct.unpack_from("<H", data, p)[0]
                    p += 2
                    if l & 0x8000:
                        l = ((l & 0x7fff) << 16) | struct.unpack_from("<H", data, p)[0]
                        p += 2
                    strings.append(data[p:p + l * 2].decode("utf-16le", "replace"))
        elif ctype == 0x0102:  # start element
            _ns, name, attr_start, attr_size, attr_count, _a, _b, _c = struct.unpack_from("<IIHHHHHH", data, pos + 16)
            attrs = []
            ap = pos + 16 + attr_start
            for i in range(attr_count):
                _ans, aname, rawval, _tsize, _res0, dtype, dval = struct.unpack_from("<IIIHBBI", data, ap + i * attr_size)
                an = strings[aname] if aname < len(strings) else "#%d" % aname
                if dtype == 0x03:
                    val = strings[dval] if dval < len(strings) else (strings[rawval] if rawval != 0xFFFFFFFF else "")
                elif dtype == 0x12:
                    val = "true" if dval != 0 else "false"
                elif dtype == 0x01:
                    val = "@0x%08x" % dval
                elif dtype == 0x10:
                    val = str(struct.unpack("<i", struct.pack("<I", dval))[0])
                elif dtype == 0x11:
                    val = hex(dval)
                else:
                    val = "0x%x(type0x%x)" % (dval, dtype)
                attrs.append((an, val))
            events.append(("start", strings[name], attrs))
        elif ctype == 0x0103:  # end element
            _ns, name = struct.unpack_from("<II", data, pos + 16)
            events.append(("end", strings[name], []))
        elif ctype == 0x0104:  # CDATA
            data_idx = struct.unpack_from("<I", data, pos + 16)[0]
            if data_idx < len(strings):
                events.append(("text", strings[data_idx], []))
        pos += csize
    return events


def axml_attrs(events, tag):
    return [dict(attrs) for kind, name, attrs in events if kind == "start" and name == tag]


def axml_domains(events):
    domains = []
    cur = None
    for kind, name, attrs in events:
        if kind == "start" and name == "domain":
            cur = ""
        elif kind == "text" and cur is not None:
            cur += name
        elif kind == "end" and name == "domain" and cur is not None:
            domains.append(cur)
            cur = None
    return domains


# ------------------------------------------------------------------ A. source tree
def scan_source(token):
    print("\n== A. 源码树检查 _phone_pull/wb_dec_vc87 ==")
    variants = [token.encode("utf-8"), token.upper().encode("utf-8")]
    hits = 0
    hit_files = []
    files = 0
    for dp, _dn, fns in os.walk(DEC):
        for fn in fns:
            fp = os.path.join(dp, fn)
            files += 1
            try:
                data = open(fp, "rb").read()
            except Exception:  # noqa: BLE001
                continue
            c = sum(data.count(v) for v in variants)
            if c:
                hits += c
                hit_files.append(os.path.relpath(fp, PULL))
    ok(hits == 0, "源码树 token 字节出现 0 次", "files=%d hits=%d hit_files=%s" % (files, hits, hit_files[:5]))

    sm = open(os.path.join(DEC, "smali", "com", "local", "workbench", "PcChat.smali"), encoding="utf-8").read()
    ok("DEF_TOKEN" not in sm, "PcChat.smali 无 DEF_TOKEN 字段/引用")
    ok(token not in sm, "PcChat.smali 无 token 字面量")
    m = re.search(r"\.method public static load\(\)Lcom/local/workbench/PcChat\$Cfg;\n(.*?)\.end method\n", sm, re.S)
    ok(m is not None, "PcChat.smali 找到 load() 方法")
    if m:
        body = m.group(1)
        mm = re.search(r"^    :goto_3\n((?:    .*\n)+?)^    :try_end_0\n", body, re.M)
        ok(mm is not None, "load() vault 缺失回退块（:goto_3 .. :try_end_0）存在")
        if mm:
            instr = mm.group(1).strip()
            ok(instr == "const/4 v0, 0x0", "load() vault 缺失 → 回退只返回 null（不再 new Cfg / 写 token）", "instructions=%r" % instr)
        ok("new-instance v0, Lcom/local/workbench/PcChat$Cfg;" not in body.split(":goto_3")[-1], "load() 回退块不再构造 Cfg")
        ok("vc91 security" in body or "vc91 security" in sm[: sm.find(".method public static load()")], "PcChat.smali 留安全注释")

    man = open(os.path.join(DEC, "AndroidManifest.xml"), encoding="utf-8").read()
    ok(man.count('android:usesCleartextTraffic="false"') == 1, "Manifest 源：usesCleartextTraffic=false ×1")
    ok('android:usesCleartextTraffic="true"' not in man, "Manifest 源：无 usesCleartextTraffic=true")
    ok('android:networkSecurityConfig="@xml/network_security_config"' in man, "Manifest 源：networkSecurityConfig 指向 @xml/network_security_config")
    mapp = re.search(r"<application\b[^>]*>", man)
    ok(bool(mapp and 'android:usesCleartextTraffic="false"' in mapp.group(0) and "networkSecurityConfig" in mapp.group(0)), "两个属性都挂在 <application> 上")

    nsc_path = os.path.join(DEC, "res", "xml", "network_security_config.xml")
    ok(os.path.isfile(nsc_path), "res/xml/network_security_config.xml 存在")
    try:
        root = ET.parse(nsc_path).getroot()
        base = root.find("base-config")
        dc = root.find("domain-config")
        base_attr = base.attrib.get("cleartextTrafficPermitted") if base is not None else None
        dc_attr = dc.attrib.get("cleartextTrafficPermitted") if dc is not None else None
        doms = [d.text for d in dc.findall("domain")] if dc is not None else []
        ok(root.tag == "network-security-config" and base_attr == "false", "源 NSC：base-config cleartextTrafficPermitted=false", "attr=%r" % base_attr)
        ok(dc_attr == "true", "源 NSC：domain-config cleartextTrafficPermitted=true", "attr=%r" % dc_attr)
        ok(doms == ["127.0.0.1", "localhost", "::1"], "源 NSC：domain 恰为 127.0.0.1 / localhost / ::1", "domains=%r" % doms)
    except Exception as e:  # noqa: BLE001
        ok(False, "源 NSC 解析", repr(e))

    yml = open(os.path.join(DEC, "apktool.yml"), encoding="utf-8").read()
    ok(re.search(r"^  versionCode: 91$", yml, re.M) is not None, "apktool.yml versionCode=91")
    ok(re.search(r"^  versionName: 0\.0\.10$", yml, re.M) is not None, "apktool.yml versionName=0.0.10")
    core = open(os.path.join(DEC, "assets", "ui", "pc-core.js"), encoding="utf-8").read()
    mv = re.search(r"C\.VERSION = '([^']+)'", core)
    mb = re.search(r"WB_UI_BUILD = '([^']+)'", core)
    ok(bool(mv and mv.group(1) == EXPECTED_VN), "pc-core.js C.VERSION=0.0.10", "got=%s" % (mv.group(1) if mv else "?"))
    ok(bool(mb and mb.group(1).startswith("2026-12-29.2")), "pc-core.js WB_UI_BUILD=2026-12-29.2*", "got=%s" % (mb.group(1) if mb else "?"))


# ------------------------------------------------------------------ B. APK
def scan_zip_token(path, variants):
    z = zipfile.ZipFile(path)
    total = 0
    hit_entries = []
    for n in z.namelist():
        try:
            data = z.read(n)
        except Exception:  # noqa: BLE001
            continue
        c = sum(data.count(v) for v in variants)
        if c:
            total += c
            hit_entries.append((n, c))
    return z.namelist(), total, hit_entries


def check_apk(apk, token, do_jadx=True):
    print("\n== B. 产物 APK 检查 ==")
    if not os.path.isfile(apk):
        ok(False, "APK 存在", apk)
        return
    variants = [token.encode("utf-8"), token.upper().encode("utf-8")]
    names, total, hit_entries = scan_zip_token(apk, variants)
    dex = [n for n in names if n.endswith(".dex")]
    ok(total == 0, "APK 全条目 token 字节出现 0 次", "entries=%d dex=%s hits=%d hit_entries=%s" % (len(names), dex, total, hit_entries[:5]))
    ok(len(dex) >= 1, "APK 含 dex", ",".join(dex))

    # vc90 baseline proves the scanner detects the old leak
    if os.path.isfile(VC90_APK):
        _, t90, he90 = scan_zip_token(VC90_APK, variants)
        ok(t90 > 0, "基线对照：vc90 旧包命中 token（证明扫描器有效，只报计数）", "vc90 hits=%d entries=%s" % (t90, [(n, c) for n, c in he90]))
    else:
        skip("vc90 基线对照", "wb_vc90_signed.apk 不存在")

    # assets/ui vs BUILD SNAPSHOT manifest
    # 说明：另一会话（UI-REF/PHONE-UI-REDESIGN）在构建后仍并发改 assets/ui，故以构建快照清单为准；
    # 与 live 源码树的差异只作 INFO 打印，不计 FAIL（lead 2026-12-28 指示）。
    z = zipfile.ZipFile(apk)
    if os.path.isfile(SNAP_MANIFEST):
        man = json.load(open(SNAP_MANIFEST, encoding="utf-8"))
        snap_files = {x["name"]: x for x in man["ui_files"]}
        mismatch = []
        for f, meta in sorted(snap_files.items()):
            try:
                apk_data = z.read("assets/ui/" + f)
            except KeyError:
                mismatch.append((f, "missing_in_apk"))
                continue
            if sha256_bytes(apk_data) != meta["sha256"]:
                mismatch.append((f, "sha_diff"))
        apk_ui = sorted(n[len("assets/ui/"):] for n in names if n.startswith("assets/ui/") and not n.endswith("/"))
        extra = [f for f in apk_ui if f not in snap_files]
        ok(not mismatch, "APK assets/ui 与构建快照逐文件 sha256 一致",
           "snapshot=%s files=%d bytes=%d mismatch=%s" % (man.get("generated_at"), len(snap_files), man.get("ui_total_bytes", 0), mismatch))
        ok(not extra, "APK assets/ui 无快照外多余文件", "extra=%s" % extra)
        # 安全相关源文件（不属 UI 改版范围）必须与快照一致
        sec_diff = []
        for rel, meta in sorted(man.get("security_files", {}).items()):
            live_p = os.path.join(DEC, rel)
            if not os.path.isfile(live_p) or sha256_file(live_p) != meta["sha256"]:
                sec_diff.append(rel)
        ok(not sec_diff, "安全相关源文件（PcChat.smali/Manifest/NSC/apktool.yml）仍与构建快照一致", "diff=%s" % sec_diff)
        # live-tree divergence: informational only
        ui_live = os.path.join(DEC, "assets", "ui")
        live_diff = []
        for f, meta in sorted(snap_files.items()):
            lp = os.path.join(ui_live, f)
            if not os.path.isfile(lp):
                live_diff.append(f + ":missing")
            elif sha256_file(lp) != meta["sha256"]:
                live_diff.append(f + ":changed")
        print("INFO live assets/ui 与构建快照差异（并发 UI 会话，不计 FAIL）：%d 个文件 %s" % (len(live_diff), live_diff[:10]))
    else:
        skip("APK assets/ui 与构建快照一致", "缺少 %s（先用 sec_snapshot 生成构建快照）" % os.path.basename(SNAP_MANIFEST))

    # badging
    rc, out = tool("aapt2.exe", ["dump", "badging", apk])
    ok(rc == 0 and ("versionCode='%s'" % EXPECTED_VC) in out and ("versionName='%s'" % EXPECTED_VN) in out,
       "aapt2 badging versionCode=91 / versionName=0.0.10", " ".join(re.findall(r"versionCode='[^']*' versionName='[^']*'", out))[:80])

    # cert
    rc, out = tool("apksigner.bat", ["verify", "--print-certs", apk], timeout=120)
    mc = re.search(r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})", out)
    ok(rc == 0 and bool(mc) and mc.group(1).lower() == EXPECTED_CERT_SHA256, "apksigner verify OK + 证书 SHA-256 0ff975c7…9ec6f4", "digest=%s" % (mc.group(1)[:16] + "…" if mc else "none"))

    # zipalign
    rc, out = tool("zipalign.exe", ["-c", "4", apk])
    ok(rc == 0, "zipalign -c 4 通过", "rc=%d" % rc)

    # compiled manifest
    try:
        ev = parse_axml(z.read("AndroidManifest.xml"))
        apps = axml_attrs(ev, "application")
        ok(len(apps) == 1, "编译后 Manifest 解析出 <application>")
        if apps:
            a = apps[0]
            ok(a.get("usesCleartextTraffic") == "false", "编译后 Manifest：usesCleartextTraffic=false", "got=%r" % a.get("usesCleartextTraffic"))
            ref = a.get("networkSecurityConfig", "")
            ok(bool(re.match(r"@0x[0-9a-f]{8}$", ref)), "编译后 Manifest：networkSecurityConfig 为资源引用", "ref=%s" % ref)
            rc, res = tool("aapt2.exe", ["dump", "resources", apk])
            mres = re.search(r"resource (0x[0-9a-f]+) xml/network_security_config", res)
            ok(bool(mres) and ref == "@" + mres.group(1), "资源引用指向 xml/network_security_config", "resource=%s ref=%s" % (mres.group(1) if mres else None, ref))
    except Exception as e:  # noqa: BLE001
        ok(False, "编译后 Manifest AXML 解析", repr(e))

    # compiled NSC
    try:
        nsc_names = [n for n in names if n.endswith("network_security_config.xml")]
        ok(nsc_names == ["res/xml/network_security_config.xml"], "APK 内 NSC 文件路径", "names=%s" % nsc_names)
        ev = parse_axml(z.read("res/xml/network_security_config.xml"))
        base = axml_attrs(ev, "base-config")
        dc = axml_attrs(ev, "domain-config")
        doms = axml_domains(ev)
        ok(len(base) == 1 and base[0].get("cleartextTrafficPermitted") == "false", "编译后 NSC：base-config cleartextTrafficPermitted=false", "got=%r" % (base[0] if base else None))
        ok(len(dc) == 1 and dc[0].get("cleartextTrafficPermitted") == "true", "编译后 NSC：domain-config cleartextTrafficPermitted=true", "got=%r" % (dc[0] if dc else None))
        ok(doms == ["127.0.0.1", "localhost", "::1"], "编译后 NSC：domain 恰为 127.0.0.1 / localhost / ::1", "domains=%r" % doms)
        dom_attrs = axml_attrs(ev, "domain")
        ok(all(d.get("includeSubdomains") == "false" for d in dom_attrs), "编译后 NSC：三个 domain 均 includeSubdomains=false", "n=%d" % len(dom_attrs))
    except Exception as e:  # noqa: BLE001
        ok(False, "编译后 NSC AXML 解析", repr(e))

    # jadx decompile of classes.dex -> PcChat.load()
    if do_jadx and os.path.isfile(JADX_BAT):
        tmp = tempfile.mkdtemp(prefix="vc91_sec_jadx_")
        try:
            open(os.path.join(tmp, "classes.dex"), "wb").write(z.read("classes.dex"))
            outdir = os.path.join(tmp, "out")
            rc, out = run(["cmd", "/c", JADX_BAT, "-r", "-d", outdir, "--single-class", "com.local.workbench.PcChat", os.path.join(tmp, "classes.dex")], timeout=300)
            jp = os.path.join(outdir, "sources", "com", "local", "workbench", "PcChat.java")
            if os.path.isfile(jp):
                js = open(jp, encoding="utf-8", errors="replace").read()
                ok(token not in js and "DEF_TOKEN" not in js, "jadx 反编译 classes.dex：PcChat.java 无 token 字面量/DEF_TOKEN", "len=%d" % len(js))
                mi = js.find("public static Cfg load()")
                seg = js[mi: mi + 2600] if mi >= 0 else ""
                ok(mi >= 0 and "Cfg cfg2 = new Cfg()" not in seg and re.search(r"if \(configText != null[\s\S]*?return cfg;\s*\}\s*return null;", seg) is not None,
                   "jadx 反编译 load()：有配置→解析返回；vault 缺失→return null（无回退 token）")
            else:
                skip("jadx 反编译检查", "PcChat.java 未生成 rc=%d" % rc)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        skip("jadx 反编译检查", "--no-jadx 或 jadx 不存在")

    print("\n-- 产物哈希 --")
    print("APK %s | bytes=%d | sha256=%s" % (os.path.relpath(apk, ROOT), os.path.getsize(apk), sha256_file(apk)))
    for f in ["PcChat.smali", "AndroidManifest.xml"]:
        p = os.path.join(DEC, "smali", "com", "local", "workbench", f) if f.endswith(".smali") else os.path.join(DEC, f)
        print("SRC %s | bytes=%d | sha256=%s" % (f, os.path.getsize(p), sha256_file(p)))
    for f in ["res/xml/network_security_config.xml", "apktool.yml", "assets/ui/pc-core.js"]:
        p = os.path.join(DEC, f)
        print("SRC %s | bytes=%d | sha256=%s" % (f, os.path.getsize(p), sha256_file(p)))


# ------------------------------------------------------------------ C. device
def adb(args, timeout=60):
    return run(["adb", "-s", ADB_SERIAL] + args, timeout=timeout)


def read_auth_ts():
    p = os.path.join(ROOT, "state", "device_auth.json")
    try:
        j = json.load(open(p, encoding="utf-8"))
        vals = []
        devs = j.get("devices")
        if isinstance(devs, dict):
            for v in devs.values():
                if isinstance(v, dict) and isinstance(v.get("last_seen"), (int, float)):
                    vals.append(v["last_seen"])
        elif isinstance(devs, list):
            for v in devs:
                if isinstance(v, dict) and isinstance(v.get("last_seen"), (int, float)):
                    vals.append(v["last_seen"])
        if isinstance(j.get("updated"), (int, float)):
            vals.append(j["updated"])
        return max(vals) if vals else 0
    except Exception:  # noqa: BLE001
        return 0


def check_device(apk, port=18791):
    print("\n== C. 真机检查（adb -s %s） ==" % ADB_SERIAL)
    if not shutil.which("adb"):
        skip("真机检查", "adb 不在 PATH")
        return
    rc, out = adb(["get-state"])
    if rc != 0 or "device" not in out:
        ok(False, "adb 设备在线", out.strip()[:80])
        return

    rc, out = adb(["shell", "dumpsys", "package", "com.local.workbench"])
    m1 = re.search(r"versionCode=(\d+)", out)
    m2 = re.search(r"versionName=([\w.\-]+)", out)
    ok(bool(m1 and m1.group(1) == EXPECTED_VC), "真机 versionCode=91", "got=%s" % (m1.group(1) if m1 else "?"))
    ok(bool(m2 and m2.group(1) == EXPECTED_VN), "真机 versionName=0.0.10", "got=%s" % (m2.group(1) if m2 else "?"))
    rc, out = adb(["shell", "pidof", "com.local.workbench"])
    pid = out.strip().splitlines()[-1] if out.strip() else ""
    ok(pid.isdigit(), "App 进程存活（pidof）", "pid=%s" % pid)
    rc, act = adb(["shell", "dumpsys", "activity", "activities"])
    mact = re.search(r"topResumedActivity=.*?com\.local\.workbench/([.\w]+)", act)
    ok(bool(mact), "App 在前台（topResumedActivity=com.local.workbench/…）", "activity=%s" % (mact.group(1) if mact else "?"))

    auth_before = read_auth_ts()
    rc, fwd = adb(["forward", "tcp:%d" % port, "tcp:8790"])
    ok(rc == 0, "adb forward tcp:%d → device tcp:8790" % port, fwd.strip()[:60])
    try:
        # 本地服务 /api/* 需要会话凭据：先 GET / （HTML 响应带 Set-Cookie: wb_legacy=…，HttpOnly）
        # 用 CookieJar 自动带上；cookie 值绝不打印，也不写入任何文件。
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def get_json(path, timeout=40):
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path))
            try:
                with opener.open(req, timeout=timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()

        st, body = get_json("/", 15)
        txt = body.decode("utf-8", "replace")
        ok(st == 200 and len(body) > 5000 and "pc-core.js" in txt, "App 本地服务 GET / → 200（looptback 明文放行，WebView 本地页可加载）", "status=%d bytes=%d" % (st, len(body)))
        ok(len(list(jar)) >= 1, "GET / 下发本地会话 cookie（/api/* 需会话凭据；值不打印）", "cookies=%d" % len(list(jar)))

        try:
            st, body = get_json("/api/pc/config", 20)
            j = json.loads(body.decode("utf-8", "replace"))
            ok(st == 200 and j.get("ok") is True and j.get("hasToken") is True and j.get("hasConfig") is True,
               "GET /api/pc/config：hasToken=true & hasConfig=true（token 来自 vault 配置，非内嵌）",
               "status=%d ok=%r hasToken=%r hasConfig=%r model=%r base=%r err=%r" % (st, j.get("ok"), j.get("hasToken"), j.get("hasConfig"), j.get("model"), j.get("base"), str(j.get("error", ""))[:60]))
        except Exception as e:  # noqa: BLE001
            ok(False, "GET /api/pc/config", repr(e))

        try:
            st, body = get_json("/api/pc/handshake?refresh=1", 40)
            j = json.loads(body.decode("utf-8", "replace"))
            ok(st == 200 and j.get("ok") is True, "GET /api/pc/handshake?refresh=1：ok=true（vault token 握手 PC 成功）",
               "status=%d ok=%r kind=%r model=%r modelName=%r mode=%r rttMs=%r error=%r" % (st, j.get("ok"), j.get("kind"), str(j.get("model"))[:32], str(j.get("modelName"))[:32], j.get("mode"), j.get("rttMs"), str(j.get("error", ""))[:60]))
        except Exception as e:  # noqa: BLE001
            ok(False, "GET /api/pc/handshake?refresh=1", repr(e))
    finally:
        adb(["forward", "--remove", "tcp:%d" % port])

    # logcat window
    adb(["logcat", "-c"])
    time.sleep(10)
    rc, log = adb(["logcat", "-d", "-t", "4000"])
    polls = re.findall(r"wb-notify.*?poll items=(\d+)", log)
    ok(len(polls) >= 2, "logcat：wb-notify poll 持续（10s 内 ≥2 次）", "n=%d last_items=%s" % (len(polls), polls[-1] if polls else "-"))
    bad_ct = [l for l in log.splitlines() if re.search(r"CLEARTEXT|not permitted by network security policy|Cleartext HTTP traffic", l, re.I)]
    ok(len(bad_ct) == 0, "logcat：无 CLEARTEXT 明文拦截记录", "hits=%d %s" % (len(bad_ct), [l.strip()[:90] for l in bad_ct[:2]]))
    ok("token empty" not in log, "logcat：无 wb-notify 'token empty'")
    ok("cfg is null" not in log, "logcat：无 wb-notify 'cfg is null'（vault 配置读取正常）")
    ok("FATAL EXCEPTION" not in log, "logcat：无 FATAL EXCEPTION")
    ok("Unable to start activity" not in log and "Resources$NotFoundException" not in log and "XmlPullParserException" not in log,
       "logcat：无 NSC 解析/启动资源异常")

    auth_after = read_auth_ts()
    ok(auth_after > auth_before, "state/device_auth.json last_seen 推进（设备签名请求生效）",
       "before=%.0f after=%.0f delta=%.1fs" % (auth_before, auth_after, auth_after - auth_before))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk", default=DEFAULT_APK)
    ap.add_argument("--no-device", action="store_true")
    ap.add_argument("--no-jadx", action="store_true")
    ap.add_argument("--port", type=int, default=18791)
    args = ap.parse_args()
    token = load_token()
    print("token fingerprint: len=%d sha256[:12]=%s (value never printed)" % (len(token), hashlib.sha256(token.encode()).hexdigest()[:12]))
    scan_source(token)
    check_apk(os.path.abspath(args.apk), token, do_jadx=not args.no_jadx)
    if args.no_device:
        skip("真机检查", "--no-device")
    else:
        check_device(os.path.abspath(args.apk), port=args.port)
    print("\n==== 汇总：PASS %d / FAIL %d / SKIP %d ====" % (PASS, FAIL, SKIP))
    if FAILED:
        print("失败项：\n - " + "\n - ".join(FAILED))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
