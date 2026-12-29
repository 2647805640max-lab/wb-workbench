# -*- coding: utf-8 -*-
"""2026-12-18：给 wb_dec2 的 LocalServer.smali 加 3 条 /api/pc/outbox* 路由。

配套：outbox_build/classes2.dex（PcOutbox：list/fetch/serveBinary/save）打进 APK。
锚点：:cond_4c（原 /api/pc/sessions 分支的开头），插在它前面，fall-through 保持。
"""
import io
import sys

P = r"<WB_ROOT>\_phone_pull\wb_dec2\smali\com\local\workbench\LocalServer.smali"
s = io.open(P, encoding="utf-8").read()
assert "PcOutbox" not in s, "already patched?"
anchor = '    :cond_4c\n    const-string v2, "/api/pc/sessions"'
assert s.count(anchor) == 1, "anchor count=%d" % s.count(anchor)

block = '''    const-string v2, "/api/pc/outbox"
    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_ob1
    invoke-virtual {v8, v7}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_ob1
    invoke-static {}, Lcom/local/workbench/PcOutbox;->list()Lorg/json/JSONObject;
    move-result-object v1
    invoke-virtual {v1}, Lorg/json/JSONObject;->toString()Ljava/lang/String;
    move-result-object v1
    const/16 v2, 0xc8
    invoke-direct {v10, v11, v2, v1}, Lcom/local/workbench/LocalServer;->apiJson(Ljava/net/Socket;ILjava/lang/String;)V
    return-void

    :cond_ob1
    const-string v2, "/api/pc/outbox/file"
    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_ob2
    invoke-virtual {v8, v7}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_ob2
    invoke-static {v9, v5}, Lcom/local/workbench/LocalServer;->queryParam(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;
    move-result-object v1
    invoke-static {v11, v1}, Lcom/local/workbench/PcOutbox;->serveBinary(Ljava/net/Socket;Ljava/lang/String;)V
    return-void

    :cond_ob2
    const-string v2, "/api/pc/outbox/save"
    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_4c
    invoke-virtual {v8, v15}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_4c
    new-instance v1, Ljava/lang/String;
    invoke-direct {v1, v12, v3}, Ljava/lang/String;-><init>([BLjava/lang/String;)V
    iget-object v2, v10, Lcom/local/workbench/LocalServer;->appContext:Landroid/content/Context;
    invoke-static {v2, v1}, Lcom/local/workbench/PcOutbox;->save(Landroid/content/Context;Ljava/lang/String;)Lorg/json/JSONObject;
    move-result-object v1
    invoke-virtual {v1}, Lorg/json/JSONObject;->toString()Ljava/lang/String;
    move-result-object v1
    const/16 v2, 0xc8
    invoke-direct {v10, v11, v2, v1}, Lcom/local/workbench/LocalServer;->apiJson(Ljava/net/Socket;ILjava/lang/String;)V
    return-void

'''
s = s.replace(anchor, block + anchor)
io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("LocalServer.smali patched, +%d bytes" % len(block))
