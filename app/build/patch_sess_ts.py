# -*- coding: utf-8 -*-
"""2026-12-19 Sprint1：apiPcSessionLast 转发时保留消息 ts（历史消息时间戳）。
第一版直接注入 optDouble 用了新 locals v16+，apktool/smali 报 Invalid register（v0..v15）；
改成调用 classes3.dex 里的 PcVoiceAsr.copyTs(src,dst)（只用已有 v13/v7）。"""
import io
P = r"<WB_ROOT>\_phone_pull\wb_dec2\smali\com\local\workbench\LocalServer.smali"
s = io.open(P, encoding="utf-8").read()
# 还原第一版注入（若有）
s = s.replace(".method private apiPcSessionLast(Ljava/net/Socket;)V\n    .locals 20",
              ".method private apiPcSessionLast(Ljava/net/Socket;)V\n    .locals 16")
old_block = """    # Sprint1（2026-12-19）：保留 PC 会话消息的 ts（秒，double）；没有/NaN 则不写
    const-string v16, "ts"
    invoke-virtual {v13, v16}, Lorg/json/JSONObject;->optDouble(Ljava/lang/String;)D
    move-result-wide v17
    invoke-static {v17, v18}, Ljava/lang/Double;->isNaN(D)Z
    move-result v19
    if-eqz v19, :cond_ts_skip
    invoke-virtual {v7, v16, v17, v18}, Lorg/json/JSONObject;->put(Ljava/lang/String;D)Lorg/json/JSONObject;
    :cond_ts_skip

"""
s = s.replace(old_block, "")
if "copyTs" in s and "PcVoiceAsr;->copyTs" in s:
    print("already patched (copyTs)"); raise SystemExit(0)
anchor = """    .line 1994
    invoke-virtual {v7, v0, v14}, Lorg/json/JSONObject;->put(Ljava/lang/String;Ljava/lang/Object;)Lorg/json/JSONObject;

    .line 1995
    instance-of v14, v15, Lorg/json/JSONArray;"""
assert s.count(anchor) == 1, s.count(anchor)
inject = """    .line 1994
    invoke-virtual {v7, v0, v14}, Lorg/json/JSONObject;->put(Ljava/lang/String;Ljava/lang/Object;)Lorg/json/JSONObject;

    # Sprint1（2026-12-19）：保留 PC 会话消息的 ts（历史消息时间戳）
    invoke-static {v13, v7}, Lcom/local/workbench/PcVoiceAsr;->copyTs(Lorg/json/JSONObject;Lorg/json/JSONObject;)V

    .line 1995
    instance-of v14, v15, Lorg/json/JSONArray;"""
s = s.replace(anchor, inject)
io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("LocalServer.apiPcSessionLast patched (copyTs)")
