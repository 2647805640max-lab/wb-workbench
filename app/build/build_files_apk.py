# -*- coding: utf-8 -*-
"""2026-12-18 build: wb_dec2 (patched smali+ui) + outbox classes2.dex -> aligned,signed apk."""
import os, subprocess, sys, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
TAG = sys.argv[1] if len(sys.argv) > 1 else "2"
DEC = os.path.join(ROOT, "wb_dec2")
APKTOOL = r"<TOOLS_DIR>\apktool\apktool.jar"
BT = r"<ANDROID_SDK>"
AJ = r"<ANDROID_SDK>"
DEX = os.path.join(ROOT, "outbox_build", "dexout2", "classes.dex")
KEYSTORE = r"~/.android/debug.keystore"

unsigned = os.path.join(ROOT, "wb_files%s_unsigned.apk" % TAG)
merged = os.path.join(ROOT, "wb_files%s_merged.apk" % TAG)
aligned = os.path.join(ROOT, "wb_files%s_aligned.apk" % TAG)
signed = os.path.join(ROOT, "wb_files%s_signed.apk" % TAG)
for p in (unsigned, merged, aligned, signed):
    if os.path.exists(p):
        raise SystemExit("target exists, pick new TAG: %s" % p)

r = subprocess.run(["java", "-jar", APKTOOL, "b", DEC, "-o", unsigned], capture_output=True, text=True, encoding="utf-8", errors="replace")
print("apktool rc", r.returncode, (r.stdout or "").strip().splitlines()[-1:] , (r.stderr or "")[-300:])
if r.returncode != 0:
    raise SystemExit(1)
zin = zipfile.ZipFile(unsigned)
zout = zipfile.ZipFile(merged, "w")
for i in zin.infolist():
    zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
    zi.compress_type = i.compress_type
    zi.external_attr = i.external_attr
    zi.internal_attr = i.internal_attr
    zi.create_system = i.create_system
    zout.writestr(zi, zin.read(i.filename))
zi = zipfile.ZipInfo("classes2.dex", date_time=(2026, 12, 18, 0, 0, 0))
zi.compress_type = zipfile.ZIP_DEFLATED
zi.external_attr = 0o644 << 16
zout.writestr(zi, open(DEX, "rb").read())
zi3 = zipfile.ZipInfo("classes3.dex", date_time=(2026, 12, 18, 0, 0, 0))
zi3.compress_type = zipfile.ZIP_DEFLATED
zi3.external_attr = 0o644 << 16
zout.writestr(zi3, open(os.path.join(ROOT, "asr_voice", "out3", "classes.dex"), "rb").read())
# S1-B：原生通知轮询器（若已编译就并入 classes4.dex；旧包构建不受影响）
_dex4 = os.path.join(ROOT, "notify_build", "dexout", "classes.dex")
if os.path.exists(_dex4):
    zi4 = zipfile.ZipInfo("classes4.dex", date_time=(2026, 12, 21, 0, 0, 0))
    zi4.compress_type = zipfile.ZIP_DEFLATED
    zi4.external_attr = 0o644 << 16
    zout.writestr(zi4, open(_dex4, "rb").read())
    print("classes4.dex (WorkbenchNotifications)", os.path.getsize(_dex4))
zout.close(); zin.close()
print("merged", os.path.getsize(merged))
r = subprocess.run([os.path.join(BT, "zipalign.exe"), "-f", "4", merged, aligned], capture_output=True, text=True)
print("zipalign rc", r.returncode); assert r.returncode == 0
r = subprocess.run([os.path.join(BT, "apksigner.bat"), "sign", "--ks", KEYSTORE, "--ks-pass", "pass:android",
                    "--key-pass", "pass:android", "--ks-key-alias", "androiddebugkey", "--out", signed, aligned],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
print("apksigner rc", r.returncode, (r.stdout or "")[-300:], (r.stderr or "")[-300:])
assert r.returncode == 0 and os.path.exists(signed)
print("SIGNED", signed, os.path.getsize(signed))
