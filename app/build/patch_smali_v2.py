# -*- coding: utf-8 -*-
"""给 apktool 解出的 0.0.1 壳打三个补丁：
1. PcChat：识别 agent/stream 的 "thinking" 帧 → 写成 "think" 事件（原生层原来直接丢弃）。
2. PcShell：新增 sessionsList() / sessionGet(id) / sessionDelete(id) 三个代理方法。
3. LocalServer：新增 /api/pc/sessions、/api/pc/session/get、/api/pc/session/delete 三条路由。
"""
import io
import os

BASE = r"<WB_ROOT>\_phone_pull\wb_dec2\smali\com\local\workbench"


def u(s):
    return "".join("\\u%04x" % ord(c) if ord(c) > 127 else c for c in s)


# ---------- 1) PcChat thinking ----------
p = os.path.join(BASE, "PcChat.smali")
s = io.open(p, encoding="utf-8").read()
anchor = '    :cond_7\n    :try_start_9\n    const-string v4, "status"'
assert s.count(anchor) == 1, "PcChat anchor count=%d" % s.count(anchor)
assert ":cond_tk" not in s
thinking = """    :cond_7
    const-string v4, "thinking"
    invoke-virtual {v4, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v4
    if-eqz v4, :cond_tk_nt
    invoke-virtual {v3, v8, v14}, Lorg/json/JSONObject;->optString(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;
    move-result-object v1
    invoke-virtual {v1}, Ljava/lang/String;->length()I
    move-result v2
    if-lez v2, :cond_6
    const-string v2, "think"
    invoke-static {v9, v2, v1}, Lcom/local/workbench/PcChat;->writeEvent(Ljava/io/OutputStream;Ljava/lang/String;Ljava/lang/String;)Z
    goto/16 :cond_6
    :cond_tk_nt
    :try_start_9
    const-string v4, "status\""""
s = s.replace(anchor, thinking.replace('\\"', '"'))
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("PcChat patched")

# ---------- 2) PcShell 新方法 ----------
p = os.path.join(BASE, "PcShell.smali")
s = io.open(p, encoding="utf-8").read()
assert "sessionsList" not in s

FAIL = ("invoke-static {%s, %s, %s}, Lcom/local/workbench/PcShell;->fail(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Lorg/json/JSONObject;")

m_sessions = """
.method public static sessionsList()Lorg/json/JSONObject;
    .locals 7

    const/4 v0, 0x0

    :try_start_0
    invoke-static {}, Lcom/local/workbench/PcChat;->load()Lcom/local/workbench/PcChat$Cfg;

    move-result-object v3

    if-nez v3, :cond_0

    const-string v1, "{NOCFG}"
    const-string v2, "noconfig"
{FAIL_nocfg}
    move-result-object v0
    return-object v0

    :cond_0
    invoke-static {v3}, Lcom/local/workbench/PcShell;->baseOf(Lcom/local/workbench/PcChat$Cfg;)Ljava/lang/String;

    move-result-object v2

    if-nez v2, :cond_1

    const-string v1, "{OFFLINE}"
    const-string v2, "offline"
{FAIL_of}
    move-result-object v0
    return-object v0

    :cond_1
    const-string v1, "GET"
    const-string v4, "/api/sessions"
    const/4 v5, 0x0
    const/16 v6, 0x3a98
    invoke-static/range {{v1 .. v6}}, Lcom/local/workbench/PcShell;->proxyJsonSoftError(Ljava/lang/String;Ljava/lang/String;Lcom/local/workbench/PcChat$Cfg;Ljava/lang/String;Ljava/lang/String;I)Lorg/json/JSONObject;

    move-result-object v0
    :try_end_0
    .catchall {{:try_start_0 .. :try_end_0}} :catchall_0

    return-object v0

    :catchall_0
    move-exception v1

    const-string v1, "{ERR_L}"
    const-string v2, "other"
{FAIL_err}
    move-result-object v0
    return-object v0
.end method

.method public static sessionGet(Ljava/lang/String;)Lorg/json/JSONObject;
    .locals 7

    const/4 v0, 0x0

    :try_start_0
    invoke-static {{p0}}, Lcom/local/workbench/PcShell;->validId(Ljava/lang/String;)Z

    move-result v1

    if-nez v1, :cond_0

    const-string p0, "{ERR_ID}"
    const-string v1, "bad_request"
{FAIL_id}
    move-result-object p0
    return-object p0

    :cond_0
    invoke-static {{}}, Lcom/local/workbench/PcChat;->load()Lcom/local/workbench/PcChat$Cfg;

    move-result-object v3

    if-nez v3, :cond_1

    const-string p0, "{NOCFG}"
    const-string v1, "noconfig"
{FAIL_nocfg2}
    move-result-object p0
    return-object p0

    :cond_1
    invoke-static {{v3}}, Lcom/local/workbench/PcShell;->baseOf(Lcom/local/workbench/PcChat$Cfg;)Ljava/lang/String;

    move-result-object v2

    if-nez v2, :cond_2

    const-string p0, "{OFFLINE}"
    const-string v1, "offline"
{FAIL_of2}
    move-result-object p0
    return-object p0

    :cond_2
    const-string v1, "GET"
    new-instance v4, Ljava/lang/StringBuilder;

    invoke-direct {{v4}}, Ljava/lang/StringBuilder;-><init>()V

    const-string v5, "/api/sessions/"
    invoke-virtual {{v4, v5}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4
    invoke-virtual {{v4, p0}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p0
    invoke-virtual {{p0}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v4
    const/4 v5, 0x0
    const/16 v6, 0x3a98
    invoke-static/range {{v1 .. v6}}, Lcom/local/workbench/PcShell;->proxyJsonSoftError(Ljava/lang/String;Ljava/lang/String;Lcom/local/workbench/PcChat$Cfg;Ljava/lang/String;Ljava/lang/String;I)Lorg/json/JSONObject;

    move-result-object p0
    :try_end_0
    .catchall {{:try_start_0 .. :try_end_0}} :catchall_0

    return-object p0

    :catchall_0
    move-exception p0

    const-string p0, "{ERR_G}"
    const-string v1, "other"
{FAIL_g}
    move-result-object p0
    return-object p0
.end method

.method public static sessionDelete(Ljava/lang/String;)Lorg/json/JSONObject;
    .locals 7

    const/4 v0, 0x0

    :try_start_0
    invoke-static {{p0}}, Lcom/local/workbench/PcShell;->validId(Ljava/lang/String;)Z

    move-result v1

    if-nez v1, :cond_0

    const-string p0, "{ERR_ID}"
    const-string v1, "bad_request"
{FAIL_id2}
    move-result-object p0
    return-object p0

    :cond_0
    invoke-static {{}}, Lcom/local/workbench/PcChat;->load()Lcom/local/workbench/PcChat$Cfg;

    move-result-object v3

    if-nez v3, :cond_1

    const-string p0, "{NOCFG}"
    const-string v1, "noconfig"
{FAIL_nocfg3}
    move-result-object p0
    return-object p0

    :cond_1
    invoke-static {{v3}}, Lcom/local/workbench/PcShell;->baseOf(Lcom/local/workbench/PcChat$Cfg;)Ljava/lang/String;

    move-result-object v2

    if-nez v2, :cond_2

    const-string p0, "{OFFLINE}"
    const-string v1, "offline"
{FAIL_of3}
    move-result-object p0
    return-object p0

    :cond_2
    const-string v1, "DELETE"
    new-instance v4, Ljava/lang/StringBuilder;

    invoke-direct {{v4}}, Ljava/lang/StringBuilder;-><init>()V

    const-string v5, "/api/sessions/"
    invoke-virtual {{v4, v5}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4
    invoke-virtual {{v4, p0}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p0
    invoke-virtual {{p0}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v4
    const/4 v5, 0x0
    const/16 v6, 0x3a98
    invoke-static/range {{v1 .. v6}}, Lcom/local/workbench/PcShell;->proxyJsonSoftError(Ljava/lang/String;Ljava/lang/String;Lcom/local/workbench/PcChat$Cfg;Ljava/lang/String;Ljava/lang/String;I)Lorg/json/JSONObject;

    move-result-object p0
    :try_end_0
    .catchall {{:try_start_0 .. :try_end_0}} :catchall_0

    return-object p0

    :catchall_0
    move-exception p0

    const-string p0, "{ERR_D}"
    const-string v1, "other"
{FAIL_d}
    move-result-object p0
    return-object p0
.end method
"""


def fail(stmt, out, r1, r2):
    return stmt % (out, r1, r2)


def fail_block(err, out, r1, r2):
    return ("    invoke-static {" + out + ", " + r1 + ", " + r2 + "}, Lcom/local/workbench/PcShell;->fail(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Lorg/json/JSONObject;")


# 逐段替换占位（fail 调用在 .locals 7 时寄存器是 v0/v1/v2；有参数时是 p0/v1/v0）
subs = {
    "{{": "{", "}}": "}",
    "{NOCFG}": u("还没配置 PC 地址"), "{OFFLINE}": u("PC 离线：候选地址都探不通"),
    "{ERR_L}": u("读取会话列表失败"), "{ERR_ID}": u("会话 id 不合法"),
    "{ERR_G}": u("打开会话失败"), "{ERR_D}": u("删除会话失败"),
    "{FAIL_nocfg}": "    " + FAIL % ("v1", "v2", "v0"),
    "{FAIL_of}": "    " + FAIL % ("v1", "v2", "v0"),
    "{FAIL_err}": "    " + FAIL % ("v1", "v2", "v0"),
    "{FAIL_id}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_nocfg2}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_of2}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_g}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_id2}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_nocfg3}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_of3}": "    " + FAIL % ("p0", "v1", "v0"),
    "{FAIL_d}": "    " + FAIL % ("p0", "v1", "v0"),
}
for k, v in subs.items():
    m_sessions = m_sessions.replace(k, v)
s = s.rstrip() + "\n" + m_sessions
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("PcShell patched")

# ---------- 3) LocalServer 路由 ----------
p = os.path.join(BASE, "LocalServer.smali")
s = io.open(p, encoding="utf-8").read()
anchor = '    :cond_4c\n    const-string v2, "/api/pc/tasks"'
assert s.count(anchor) == 1, "LocalServer anchor count=%d" % s.count(anchor)
assert ":cond_tk" not in s

routes = """    :cond_4c
    const-string v2, "/api/pc/sessions"
    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_tk1
    invoke-virtual {v8, v7}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_tk1
    invoke-static {}, Lcom/local/workbench/PcShell;->sessionsList()Lorg/json/JSONObject;
    move-result-object v1
    invoke-virtual {v1}, Lorg/json/JSONObject;->toString()Ljava/lang/String;
    move-result-object v1
    const/16 v2, 0xc8
    invoke-direct {v10, v11, v2, v1}, Lcom/local/workbench/LocalServer;->apiJson(Ljava/net/Socket;ILjava/lang/String;)V
    return-void

    :cond_tk1
    const-string v2, "/api/pc/session/delete"
    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_tk2
    invoke-virtual {v8, v15}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_tk2
    new-instance v1, Ljava/lang/String;
    invoke-direct {v1, v12, v3}, Ljava/lang/String;-><init>([BLjava/lang/String;)V
    invoke-static {v1}, Lcom/local/workbench/PcShell;->sessionDelete(Ljava/lang/String;)Lorg/json/JSONObject;
    move-result-object v1
    invoke-virtual {v1}, Lorg/json/JSONObject;->toString()Ljava/lang/String;
    move-result-object v1
    const/16 v2, 0xc8
    invoke-direct {v10, v11, v2, v1}, Lcom/local/workbench/LocalServer;->apiJson(Ljava/net/Socket;ILjava/lang/String;)V
    return-void

    :cond_tk2
    const-string v2, "/api/pc/session/get"
    invoke-virtual {v4, v2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_tk3
    invoke-virtual {v8, v7}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v2
    if-eqz v2, :cond_tk3
    invoke-static {v9, v5}, Lcom/local/workbench/LocalServer;->queryParam(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;
    move-result-object v1
    invoke-static {v1}, Lcom/local/workbench/PcShell;->sessionGet(Ljava/lang/String;)Lorg/json/JSONObject;
    move-result-object v1
    invoke-virtual {v1}, Lorg/json/JSONObject;->toString()Ljava/lang/String;
    move-result-object v1
    const/16 v2, 0xc8
    invoke-direct {v10, v11, v2, v1}, Lcom/local/workbench/LocalServer;->apiJson(Ljava/net/Socket;ILjava/lang/String;)V
    return-void

    :cond_tk3
    const-string v2, "/api/pc/tasks\""""
s = s.replace(anchor, routes.replace('\\"', '"'))
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("LocalServer patched")
