# -*- coding: utf-8 -*-
"""2026-12-18 离线语音 App 内完成：MainActivity.smali 接入 PcVoiceAsr（sherpa-onnx）。
  - evalVoiceResult private -> public（让 PcVoiceAsr 调）
  - access$1500(MainActivity,[B)V：原 invoke-direct transcribeWav(HTTP 8792) → invoke-static PcVoiceAsr.transcribe
  - 原 transcribeWav(HTTP) 方法保留不动（留作对照/回退，不再被调用）
"""
import io, os
P = r"<WB_ROOT>\_phone_pull\wb_dec2\smali\com\local\workbench\MainActivity.smali"
s = io.open(P, encoding="utf-8").read()
if "PcVoiceAsr" in s:
    print("already patched"); raise SystemExit(0)
a = ".method private evalVoiceResult(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)V"
assert s.count(a) == 1, s.count(a)
s = s.replace(a, ".method public evalVoiceResult(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)V")
b = "    invoke-direct {p0, p1}, Lcom/local/workbench/MainActivity;->transcribeWav([B)V"
assert s.count(b) == 1, s.count(b)
s = s.replace(b, "    invoke-static {p0, p1}, Lcom/local/workbench/PcVoiceAsr;->transcribe(Lcom/local/workbench/MainActivity;[B)V")
io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("MainActivity.smali patched")
