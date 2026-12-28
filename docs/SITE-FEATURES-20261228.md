# example.com 站点功能（2026-12-28）：`/status` 状态页 + `/f` 文件分享站

> 作用域：`wb_share.py`（新）、`wb_status_page.py`（新）、`wb_api.py`（4 处小改）、
> `scripts/share_file.py`（新）、`scripts/test_site_features_20261228.py`（新）、
> 本文档、`state/share/`（运行数据）。
> 未改 `start_wb_api.cmd`；未改 root 的 owner/写闸门语义；未动 `~/.dsh`、`~/.secrets`、`~/.openclaw`。
> 备份：改前 `wb_api.py` → `wb_api.py.bak-site-features-20261228-2120`（sha256 前缀 `12940B22…`，已含 root 的 `WB_PUBLIC_TOKEN_FULL=0` 改造）。

## 1. 路由表

| 方法与路径 | 鉴权 | 行为 |
|---|---|---|
| `GET/HEAD /status` | 无 token（公网/本机均可） | 自包含深色中文状态页（内联 CSS/JS，无 CDN），10 秒 JS 轮询 `/status.json` 原地刷新；无 JS 也能看首屏。`Cache-Control: no-store` + CSP + `noindex` |
| `GET/HEAD /status.json` | 无 token | 同一份数据的 JSON（2 秒进程内缓存） |
| `GET/HEAD /f/{sid}` | 无 token（sid 即能力凭据） | 分享页：文件名、大小、sha256 前 12、创建/到期时间、剩余有效期、剩余次数、下载按钮 → `/f/{sid}/download` |
| `GET /f/{sid}/download` | 无 token | 流式下载：`application/octet-stream`、`Content-Disposition: attachment; filename="…"; filename*=UTF-8''…`（RFC 5987 中文名）、`Content-Length`、`Cache-Control: no-store`；每次下载请求计数 +1 并原子写 `index.json` |
| `HEAD /f/{sid}/download` | 无 token | 只返回头（含 `Content-Length`），**不消耗次数** |
| `GET/HEAD /f/` | 无 token | 固定 404，不做任何 listing |
| `POST /api/share` | owner（`request["wb_public"] is False`） | body `{"inbox_name","expires_hours","max_downloads"}`；成功 200 返回 `{ok,id,url,...}`（详细见 §3） |
| `GET /api/share/list` | owner | `{ok,count,items:[…]}`，条目就是 `index.json` 元数据 + `url/remaining_downloads/state/expired/exhausted`，不含本机路径 |
| `DELETE /api/share/{sid}` | owner | 吊销：`revoked=true`、删除 `files/<sid>` 副本、条目保留（页面/下载之后 410）。`?purge=1` 同时删除元数据条目（测试清理用） |

不在上表里的请求一律走原有 guard：`/status/`（多斜杠）、`/f`、`POST /status`、`/api/status`、`/api/share*` 都没有被免 token 放行。
未知分享 id、已吊销、已过期、次数用尽 → 分享页/下载返回 410（HTML 或 `{"ok":false,"error":"E_GONE"}`），不存在的 id → 404。

## 2. `/status` 数据来源与脱敏

复用 wb_api 现有只读函数（不调用任何会切模式/生图/写的接口）：

| 字段 | 来源 |
|---|---|
| `version` / `uptime_sec` / `time` / `time_local` | `wb_api.VERSION`、状态模块启动时刻、`time.time()` |
| `health` | 由 `services` 推得：任一模型服务在线 → ok，都离线 → degraded，探测失败 → unknown |
| `mode`（模式/切换状态/进度） | `await _refresh_mode_idle()` + `_mode_snapshot()` |
| `model`（alias、权重文件名 basename、量化、上下文、视觉） | `runtime_summary()`（45 秒缓存）；**不输出 `model_path`/`start_script`/`text_mode_script`** |
| `services`（文本/出图是否在线） | `_refresh_mode_idle()` 返回值（端口/健康探测） |
| `gpu`（used/total/%/温度/利用率） | `gpu_state()` + `sys_info()`（均为 wb_api 现有的 2.5s/2s 缓存） |
| `ram` | `sys_info()`（`ram_total_mb/used_mb/free_mb/pct`） |
| `queue` / `jobs` | `tasks_mod.counts()`（waiting/running/all/done/failed/cancelled）+ `JOBS` 长度与 running 数 |
| `links` | `wb_api._LINKS`（每 60s 后台自检缓存：`tailnet`/`public` 布尔或 null、`checked_at`、`tailnet_peers`） |
| `qis` | `resmon.qis_payload()` 只取 `ok/asOf/stale/n`，**不带 error 原文** |
| `model_switch.active` | `MODEL_SWITCH` |

容错：每块独立 `try/except`，异常块变成 `{"available": false, "text": "该项暂缺"}`；整次采集异常返回降级快照；页面渲染异常返回最小可用 HTML。任何情况下都 HTTP 200，不 500。
隐私：不读不写 token；不输出本机路径、用户名、邮箱、主机名；页面/JSON 测试逐项断言过（见 §5）。
实现：`wb_status_page.register(app, api=sys.modules[__name__])`，由 wb_api 显式传入模块对象（不反向 import，避免循环依赖）。

## 3. `/f` 文件分享站

### 存储

```
state/share/
  inbox/            待分享原件（owner 放入；POST 成功后原件被移除）
  files/<sid>       分享副本（磁盘名永远是随机 sid，不用用户文件名拼路径）
  index.json        {"version":1,"updated":<ts>,"items":{<sid>:{...}}}
```

条目字段（`index.json`）：`id, name, size, sha256, created, expires_at, expires_hours, max_downloads, downloads, revoked, revoked_at, last_download_at`。
- `id = secrets.token_urlsafe(18)` → 24 个 `[A-Za-z0-9_-]` 字符（不可猜，约 144 bit 熵）。
- 默认/上限：`expires_hours` 默认 **168**（7 天）、上限 **720**（30 天）；`max_downloads` 默认 **50**、上限 **1000**；超上限直接夹取并在响应里体现实际值，≤0 或非数字 → 400。
- 文件大小上限 **2 GiB**（超过 413 `E_TOO_LARGE`）；`inbox_name` 最长 160 字符；0 字节文件允许。
- 原子写：`index.json.tmp-<pid>-<rand>` 写完 `fsync` 后 `os.replace`；副本先写 `files/<sid>.part` 再 `os.replace` 为 `files/<sid>`。
- 过期/吊销清理：惰性 GC（创建分享、列列表时触发）。过期或吊销后再保留 **7 天** 供 410 与排障，之后删条目与文件；`files/` 里无主文件/`.part` 残片超过 1 小时清理。
- 下载计数在「发送文件之前」于进程内 `threading.RLock` 里校验并原子递增落盘（单实例 wb_api 假设，与现有任务队列一致）；HEAD 不计数；Range 请求按一次请求计数。

### Owner API

所有 owner API 的守门（`wb_share._owner_denied`）：
```python
if request.get("wb_public") is not False:
    return 403 {"ok": false, "error": "E_FORBIDDEN", ...}
```
即：本机（无 `X-WB-Origin`）与已配对设备签名（`wb_device_auth` → `is_public_request=False`）可用；
公网 token-only（`wb_public=True`）被拒。Post/Delete 在到达 handler 前还会先被 root 的写闸门拦成 `403 E_READONLY`（`/api/share*` 不在 `_PUBLIC_READONLY_POSTS`）。

`POST /api/share` 请求/响应示例：
```json
{"inbox_name": "报告 v2.pdf", "expires_hours": 24, "max_downloads": 5}
→ 200 {"ok": true, "id": "…24 字符…", "url": "https://example.com/f/<id>",
        "name": "报告 v2.pdf", "size": 12345, "sha256": "…64 hex…",
        "created": 1798464000.0, "expires_at": 1798550400.0, "expires_hours": 24.0,
        "max_downloads": 5, "downloads": 0, "remaining_downloads": 5,
        "revoked": false, "revoked_at": null, "expired": false, "exhausted": false, "state": "ok"}
```
`inbox_name` 校验：必须字符串、非空、≤160 字符、无控制字符、不含 `/ \ :`、不含 `..`、不等于 `.`/`..`、不以点或空格结尾、不是 Windows 保留设备名；解析后真实路径必须仍在 `inbox/` 内；必须是普通文件（拒绝符号链接/目录）。失败返回 400 `E_BAD_NAME`；inbox 里不存在 → 404 `E_NO_INBOX_FILE`。
`WB_PUBLIC_BASE` 可覆盖返回 URL 的基础域名（默认 `https://example.com`）；`WB_SHARE_DIR` 可覆盖存储根目录（默认 `<wb_pcapi>/state/share`）。

## 4. CLI：`scripts/share_file.py`

只用标准库（urllib/json/shutil/argparse…）。token 从 `config.json` 读入内存仅放请求头，绝不打印/落盘；复制到 inbox 用临时 `.stage-*.tmp` 再 `os.replace`。

```powershell
# 分享（默认 168h / 50 次；上限 720h / 1000 次）
python <WB_ROOT>\scripts\share_file.py "D:\path\报告 v2.pdf"
python <WB_ROOT>\scripts\share_file.py "D:\path\a.zip" --expires-hours 24 --max-downloads 5

# 查看 / 吊销（--purge 连元数据一起删，测试清理用）
python <WB_ROOT>\scripts\share_file.py --list
python <WB_ROOT>\scripts\share_file.py --revoke <id>
python <WB_ROOT>\scripts\share_file.py --revoke <id> --purge
```

实测输出（2026-12-28 21:22，经 CF 抓取）：
```
已创建分享
  文件   : CLI 中文示例-1798464147.txt
  大小   : 4.5 KB
  ID     : 4MeYKkMUr7Ix8BdsQAFQ6dGC
  链接   : https://example.com/f/4MeYKkMUr7Ix8BdsQAFQ6dGC
  到期   : 2026-12-28 23:22:27（剩余 1 小时 59 分）
  次数   : 最多 3 次
  SHA-256: da68782764f94125ecfe9d526b234968cf48e774a5a7bfb0078389d99eb1338b
CF page: 200 | contains name: True | contains sha12: True
CF download: 200 | sha match: True | len: 4600
--list: 1 条，下载 1/3，状态 有效
--revoke <id> --purge: 已彻底删除；之后 CF /f/<id> → 404
```
CLI 环境变量：`WB_LOCAL_BASE`（默认 `http://127.0.0.1:8210`）、`WB_PUBLIC_BASE`（仅展示，实际 URL 以服务端返回为准）。

## 5. 测试（`scripts/test_site_features_20261228.py`，stdlib，打真实服务）

运行（2026-12-28，wb_api PID 16648，重启后 links 自检已就绪）：
```
python scripts\test_site_features_20261228.py
→ PASS=107 FAIL=0 TOTAL=107，退出码 0
```
完整输出：`state/share/test_site_features_20261228.log`（UTF-8，109 行；含 `PASS=107 FAIL=0 TOTAL=107`；日志中无 token，测试脚本每次运行都断言不打印 token）。
`--skip-public` 会跳过 4 项 `https://example.com` CF 检查（用于 CF 不可达时单独定位本机/8219 问题）。

覆盖点（按组）：
- **/status（无 token，本机 8210 + 8219 公网落点）**：200 HTML/JSON、字段齐全、links 含 `tailnet/public/checked_at/checked_at_local`、GPU/RAM/queue 为真实值或明确「该项暂缺」、页面含全部卡片与「每 10 秒自动刷新」、自包含无外链/无 `http(s)://`/无 CDN、内联 `fetch('/status.json')` + `setInterval(refresh, 10000)`、no-store/CSP/noindex、不含 token/本机路径/用户名/邮箱/`model_path`/`start_script`、HEAD 200 空 body。
- **放行范围**：`/status/`→401、匿名 `POST /status`→401、带 token `POST /status`→403 E_READONLY、匿名 `/api/status`→401、匿名 `/api/share/list`→401。
- **与 root 权限分档兼容**：8219 + token 的 `/api/device/status` → 200 且 `public_request=true`；本机 8210 + token → 200 且 `public_request=false`；8219 匿名 → 401。
- **分享生命周期**：创建（id 24 字符、url 形状、inbox 原件移走、副本 sha256、index 字段/值/无路径字段）→ 页面 200（文件名、sha256 前 12、下载按钮、剩余 2/2 次）→ 下载 ×2 内容 sha256 一致 + 计数 1/2 → 第 3 次 410 E_GONE → 页面 410 → 计数停在 2；HEAD 下载 200 带 Content-Length 且不计数。
- **默认值/上限**：默认 168h+50 次；超限被夹到 720h+1000 次；0/负数/非数字 → 400；非 JSON → 400。
- **吊销**：DELETE → 200 `revoked=true`、副本删除、页面/下载 410、list 中 `state=gone, remaining_downloads=0`；DELETE 不存在 id → 404。
- **穿越/非法名**：`../config.json`、`..\config.json`、`sub/../../config.json`、`C:\Windows\win.ini`、`a/b.txt`、`..`、`.`、`con`、`CON.txt`、含 `\x00`、空串 → 全部 400 且索引无新增；inbox 不存在 → 404；URL 编码穿越（`/f/..%2F..%2Fconfig.json` 等 5 条）→ 非 200 且不泄露 `sha256/expires_at/token/comfy` 等字段。
- **过期**：`expires_hours=0.0007`（≈2.5s）→ 立即访问 200 → 到期后页面 410「已过期」、下载 410 E_GONE。
- **并发不超卖**：上限 3 的分享 10 个并发 GET 下载 → 恰好 3×200 + 7×410，`downloads=3`，随后页面 410。
- **经 8219 公网来源**：匿名 `/status`、`/status.json`、`/f/<id>` 200；`/f/<id>/download` 200 内容一致且计数=1；HEAD 不计数；`/f/`→404、无 listing；不存在 id→404；带 token `GET /api/share/list` → 403 E_FORBIDDEN；带 token 无签名 `POST /api/share` / `DELETE /api/share/<id>` → 403 E_READONLY；匿名 POST → 401；本机伪造 `X-WB-Origin: public` + token 的 POST → 403 E_READONLY、GET list → 403 E_FORBIDDEN；拒写后分享仍有效、副本仍在。
- **CF 公网**：`https://example.com/status` 200 HTML 中文状态页、`/status.json` 200 JSON ok、`/f/<id>` 200 HTML 含文件名、`/f/<id>/download` 200 内容 sha256 一致（计数=2）。
- **清理**：finally 里 `purge` 所有测试分享、删残留副本/inbox 文件/临时目录；断言 `index.json` 无测试条目、`files/` 无测试副本、`inbox/` 无测试文件。测试后 `state/share/index.json` 的 `items` 为空、`inbox/` 与 `files/` 均为空目录（只留日志与截图）。

线上验证（重启后，PID 16648，2026-12-28 21:21:12 启动）：
- `http://127.0.0.1:8210/api/health` → 200 `{"ok": true, "service": "wb_api", "version": "1.1.0", …}`
- `https://example.com/status` → 200 `text/html`（390px 手机截图 `state/share/status_mobile_20261228.png`；1000px 桌面截图 `state/share/status_desktop_20261228.png`）
- `https://example.com/status.json` → 200 JSON `ok:true`
- `https://example.com/f/<测试id>` → 200 HTML（专项测试中每次创建后经 CF 验证；另有 CLI 实测 `4MeYKkMUr7Ix8BdsQAFQ6dGC` 200 → 下载 sha 一致 → purge 后 404）
- 页面 10 秒自刷新实测：`status_refresh_check_20261228.png` 在加载 12.5 秒后截图，页头显示 `更新于 2026-12-28 21:23:45`（JS fetch 生效，非首屏时间）。

## 6. `wb_api.py` 改动清单（全部）

1. 顶部 `import wb_share`、`import wb_status_page`。
2. `is_public_request()` 之后新增 `_PUBLIC_GET_EXACT = ("/status", "/status.json")`、`_PUBLIC_GET_PREFIXES = ("/f/",)`、`_public_get_allowed(request)`（仅 `GET`/`HEAD`）。
3. `guard()` 的认证行：
   `if _dev is None and not auth_ok(request):` → `if _dev is None and not auth_ok(request) and not _public_get_allowed(request):`
   （设备验签、OPTIONS 放行、`request["wb_public"] = is_public_request(request)`、写闸门、限流均未动。）
4. `make_app()` 中 `sessions_store.register(app)` 之前（兜底 `add_route("*", "/{tail:.*}")` 之前）加两段 `try: wb_status_page.register(app, api=sys.modules[__name__])` / `wb_share.register(app, log=log)`，失败只记日志。

## 7. 安全边界（不吹）

- **能力 URL**：`/f/<sid>` 的安全边界就是 24 字符随机 id（不可猜）+ 到期时间 + 次数上限；链接泄漏 = 对方可下载（在次数/期限内）。没有 `/f/` 列表；`index.json` 只在 owner API 可见且不含磁盘路径。页面 `noindex` + `Referrer-Policy: no-referrer`，但仍可能经聊天软件预览/浏览器历史泄漏，敏感文件请设小次数/短期限，事后 `--revoke`。
- **写权限**：只有本机/已配对设备签名能创建/吊销/列列表；公网 token-only 的写请求被 root 写闸门 `403 E_READONLY`，读列表/接口被 handler `403 E_FORBIDDEN`；公网匿名对 owner API 是 401。
- **存储**：不把用户文件名用于拼磁盘路径；`sid` 严格 `^[A-Za-z0-9_-]{16,64}$`；文件名展示/响应头前去掉控制字符（防 header 注入）；页面所有动态串 `html.escape`，JS 只用 `textContent`。
- **免 token 范围**：仅 `GET`/`HEAD` 精确匹配 `/status`、`/status.json` 或前缀 `/f/`；`/status/`、`/f`、POST 等不在此列。OPTIONS 仍由 guard 开头放行（CORS 预检，未变）。
- **限流**：新路由仍走原有读限流（600/min/IP 默认，`_RL_EXEMPT` 未改）；状态页 10s 轮询 = 6 次/分钟。分享下载同理（每个 IP 600/min 上限，默认 50 次/链接）。
- **大文件**：上限 2 GiB；`POST /api/share` 复制+哈希在后台线程（`asyncio.to_thread`），不阻塞事件循环；下载用 `aiohttp.web.FileResponse` 流式发送；`client_max_size=48MB` 只限请求体，不限本接口（本接口 body 很小）。
- **测试残留**：测试创建的分享全部 purge；`state/share/index.json` items 为空、inbox/files 为空目录。
- 已知边界：下载计数在开始发送前 +1（客户端中途断开也计一次）；Range 分段请求按一次计数（可用 Range 多次抓取，但每次请求都计数，耗尽仍 410）；单进程 `threading.RLock` 原子性，不面向多实例并发写同一 `state/share`；页面内 `fetch` 需要浏览器同源，页面无外部资源。

## 8. 回退方式

- **仅关掉新功能**：删除 `wb_api.py` 里 §6 的 4 处改动（或从 `wb_api.py.bak-site-features-20261228-2120` 只挑回这几行；若之后有别人改动，勿整文件覆盖）；删除/移走 `wb_share.py`、`wb_status_page.py`；重启 wb_api。新路由消失，其余接口不受影响。
- **保留模块但不想公网可见**：删掉 `_public_get_allowed` 在 guard 里的调用即可恢复「所有非 `/api/health` 都要 token」；owner API 仍只对本机可用。
- **完整回滚**：在 wb_pcapi 下用 python 删除 `wb_share.py`、`wb_status_page.py`、`scripts/share_file.py`、`scripts/test_site_features_20261228.py`、`docs/SITE-FEATURES-20261228.md`、`state/share/`（含分享数据与日志/截图），再把 `wb_api.py` 回到备份（注意覆盖别人后续改动）。
- `WB_PUBLIC_TOKEN_FULL=0`（`start_wb_api.cmd`）与 `_PUBLIC_READONLY_POSTS` 均未由本次修改；把 `WB_PUBLIC_TOKEN_FULL` 改回 `1` 或删除该行只影响「公网 token-only 是否算 full」，不影响 `/status`、`/f`、owner API 的守门（它们只认 `wb_public` 是否为 False / guard 的 GET/HEAD 放行）。
