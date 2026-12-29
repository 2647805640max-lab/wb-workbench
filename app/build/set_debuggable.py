# -*- coding: utf-8 -*-
"""toggle android:debuggable="true" in wb_dec2/AndroidManifest.xml (for adb run-as provisioning only)."""
import io, sys
P = r"<WB_ROOT>\_phone_pull\wb_dec2\AndroidManifest.xml"
NORMAL = r"<WB_ROOT>\_phone_pull\asr_voice\AndroidManifest.normal.xml"
mode = sys.argv[1] if len(sys.argv) > 1 else "on"
s = io.open(P, encoding="utf-8").read()
if mode == "on":
    if "android:debuggable" in s:
        print("already debuggable"); raise SystemExit(0)
    s2 = s.replace("<application ", '<application android:debuggable="true" ', 1)
    assert s2 != s
    io.open(NORMAL, "w", encoding="utf-8", newline="\n").write(s)
    io.open(P, "w", encoding="utf-8", newline="\n").write(s2)
    print("debuggable=true set")
else:
    s2 = s.replace(' android:debuggable="true"', "", 1)
    if s2 == s and "android:debuggable" not in s:
        print("already normal"); raise SystemExit(0)
    assert s2 != s, "unexpected debuggable placement"
    io.open(P, "w", encoding="utf-8", newline="\n").write(s2)
    print("debuggable removed")
