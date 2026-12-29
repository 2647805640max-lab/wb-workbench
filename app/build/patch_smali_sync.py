# -*- coding: utf-8 -*-
"""2026-12-18: LocalServer.smali 加 4 条增量同步路由 + outbox 列表改传 query。

  /api/pc/sync/brief?ver=…   → PcOutbox.brief(v9)   → PC /api/brief?ver=…
  /api/pc/sync/live          → PcOutbox.live(v9)    → PC /api/resource/live
  /api/pc/sync/tasks?…       → PcOutbox.tasks(v9)   → PC /api/tasks?…
  /api/pc/sync/unread?ver=…  → PcOutbox.unread(v9)  → PC /api/agent/unread?ver=…
  /api/pc/outbox?since=…     → PcOutbox.list(v9)    → PC /api/outbox?since=…   (原来 list() 不带 query)
"""
import io

P = r"<WB_ROOT>\_phone_pull\wb_dec2\smali\com\local\workbench\LocalServer.smali"
s = io.open(P, encoding="utf-8").read()
assert "PcOutbox;->brief(" not in s, "already patched"
old_list = "invoke-static {}, Lcom/local/workbench/PcOutbox;->list()Lorg/json/JSONObject;"
assert s.count(old_list) == 1
s = s.replace(old_list, "invoke-static {v9}, Lcom/local/workbench/PcOutbox;->list(Ljava/lang/String;)Lorg/json/JSONObject;")

anchor = '    :cond_4c\n    const-string v2, "/api/pc/outbox"\n'
assert s.count(anchor) == 1


def block(path, method, label_next):
    return (
        '    const-string v2, "%s"\n'
        '    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n'
        '    move-result v2\n'
        '    if-eqz v2, :%s\n'
        '    invoke-virtual {v8, v7}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n'
        '    move-result v2\n'
        '    if-eqz v2, :%s\n'
        '    invoke-static {v9}, Lcom/local/workbench/PcOutbox;->%s(Ljava/lang/String;)Lorg/json/JSONObject;\n'
        '    move-result-object v1\n'
        '    invoke-virtual {v1}, Lorg/json/JSONObject;->toString()Ljava/lang/String;\n'
        '    move-result-object v1\n'
        '    const/16 v2, 0xc8\n'
        '    invoke-direct {v10, v11, v2, v1}, Lcom/local/workbench/LocalServer;->apiJson(Ljava/net/Socket;ILjava/lang/String;)V\n'
        '    return-void\n\n'
        '    :%s\n'
    ) % (path, label_next, label_next, method, label_next)


routes = (
    block("/api/pc/sync/brief", "brief", "cond_sb1") +
    block("/api/pc/sync/live", "live", "cond_sb2") +
    block("/api/pc/sync/tasks", "tasks", "cond_sb3") +
    block("/api/pc/sync/unread", "unread", "cond_sb4")
)
new = '    :cond_4c\n' + routes + '    const-string v2, "/api/pc/outbox"\n'
s = s.replace(anchor, new)
io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("sync routes patched +%d" % (len(new) - len(anchor)))
