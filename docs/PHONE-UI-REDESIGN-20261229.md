# 手机端 UI 交互大改 · 设计稿与接口契约（vc91 / 0.0.10）

> 2026-12-29 · 触发：用户「你的审美向来不行，去借鉴吧，然后根据我们的实际情况了，运行大改ui交互」。
> 借鉴依据见 `docs/UI-REF-20261229.md`（design-ref 调研，带来源 URL）。
> 本文是 vc91 的唯一接口契约：各模块按此实现，改代码前先读 §2/§3。

## 0. 结论（先看这里）

- **做功能型信息架构大改，不换皮、不引整套 UI 框架**：保留现有 CSS 变量/暗亮主题、`pcshell.css` 的 sheet/toast/composer、Lucide 内联 sprite、手写 SVG sparkline、静态 WebView 无构建步骤。
- **底部 5 栏**：`对话 | 生图 | 任务 | 资料 | 电脑`。顶栏只留：会话切换（仅对话）/页面标题、连接状态（点击进电脑页）、新对话（仅对话）、设置。
- **资料** = 顶部 Segmented `简报 | 文件 | 分享`（原简报 + 文件并入，新增分享）。
- **电脑** = 一级独立页：在线状态/模式/模型、GPU/RAM、队列、链路（往返/源站/CF 缓存 + 趋势）、主备入口、VPS 探针（snap status.json）、断机只读快照入口。
- **分享闭环**：生图结果/文件卡片「分享」→ 原生 LocalServer 新增 `/api/pc/share/*` → PC `/api/share` 支持 `source=job|outbox` → 返回 `/f/<id>` 链接；分享页列出、复制、吊销。
- **断线**：握手失败时顶部下滑出/底部常驻离线条：`电脑离线 · 状态 · 快照 ↗`；快照直达 `https://snap.example.com/<slug>/`，不依赖 PC。
- 不破坏：`/api/pc/*` 既有路由、只读公网权限边界、`/f` no-store、CF WAF/Cache 规则、`_regress_all.py --offline`。

## 1. 信息架构

| 底部栏 | data-view | 说明 | 顶栏标题 |
|---|---|---|---|
| 对话 | `chat` | 原对话（历史会话入口、消息流、composer） | 会话选择器 |
| 生图 | `image` | 原生图（含 `localimg` 子页，底栏仍高亮生图） | 生图 / 本机生图 |
| 任务 | `tasks` | 原任务（资源条 `#taskRes` 仍可点开电脑状态 Sheet；未读 badge 上移到底栏） | 任务 |
| 资料 | `data`（子视图 `brief`/`files`/`share`） | Segmented 切换；文件卡新增「分享」；分享页 | 资料 |
| 电脑 | `computer` | 独立页：状态/链路/入口/VPS/快照 | 电脑 |

- 设置：顶栏齿轮（所有页可见），仍打开原 `#settingsSheet`。
- `localimg` 是 `image` 的子页：显示返回「生图」按钮；`window.__wbSetView` 保留。
- 原有逻辑视图名 `brief` / `files` **保留**为 `setView()` 的参数（子视图），方便旧模块/深链调用。

## 2. DOM 契约（index.html，vc91）

固定 ID（不得改名）：

- 顶栏：`#top`、`#sessMenuBtn`/`#sessNowTitle`、`#topTitle`（非对话页标题）、`#connPill`/`#connSub`、`#newChatBtn`、`#settingsBtn`。旧 `#modeSeg`、`#engineMeta` 移除。
- 主区：`#main`；`#chatView`、`#imageView`、`#tasksView`、`#briefView`/`#briefRoot`、`#filesView`/`#filesRoot` 原样保留；新增：
  - `#dataView`（`.view.view--data`）→ `#dataSeg`（`[data-subview="brief|files|share"]`）→ `#dataPanels` → `#briefView`、`#filesView`、`#shareView`（`#shareRoot`）。
  - `#computerView`（`.view.view--computer`）→ `#computerRoot`（可滚动）。
  - `#localimgView` 原样。
- 底部：`#offlineBar`（内 `#offlineBarStatus` 按钮、`#offlineBarSnap` 链接）位于 `#composer` 之后、`#bvNav` 之前；`#bvNav` 内 5 个 `button.bvnav__item[data-view="chat|image|tasks|data|computer"]`，每个包含 `.bvnav__ind > svg` 与 `.bvnav__lbl`；任务 badge `#navTasksBadge`（可选）。
- `#filesDot` 仍在文件子标签内（`pc-files.js` 直接 `$('filesDot')` 置 hidden）。
- 脚本顺序：`pc-core.js` → `pc-chat.js` → `pc-image.js` → `pc-tasks.js` → `pc-brief.js` → `pc-files.js` → `pc-monitor.js` → `pc-computer.js` → `pc-share.js`。
- 样式顺序：`pcshell.css`、`pc-image.css`、`pc-tasks.css`、`pc-brief.css`、`pc-files.css`、`pc-polish.css`、`pc-monitor.css`、`pc-nav.css`、`pc-computer.css`、`pc-share.css`。

## 3. JS 契约

### 3.1 视图切换（pc-chat.js `setView`，ui-shell 负责）

- 合法 view：`chat|image|tasks|brief|files|share|computer|localimg`，其它回落 `chat`。
- 映射主栏：`brief|files|share → data`，`localimg → image`，其余自身。底栏高亮主栏（`.is-on` + `aria-selected`）。
- 显隐：`chatView` 仅 chat；`imageView` 仅 image；`tasksView` 仅 tasks；`dataView` 为 data 三子视图时显示且对应 panel 显示（`briefView/filesView/shareView`）；`computerView` 仅 computer；`localimgView` 仅 localimg。`#composer` 仅 chat 可见。
- 顶栏：chat 显示 `#sessMenuBtn`、`#newChatBtn`、`#topTitle` 隐藏；其余隐藏会话器/新对话，`#topTitle` 显示对应标题。`#connPill`、`#settingsBtn` 常驻。
- body class：清掉旧 `view-*`，加 `view-<view>` 与 `tab-<主栏>`。
- 生命周期：对旧视图调用 `onHide()`；新视图调用 `onShow()`（`WBPCImage / WBPCTasks / WBBrief / WBPCFiles / WBComputer / WBShare`）；`localimg` 不进状态机。
- 数据子视图记忆：点底栏「资料」进入上次的子视图（默认 `brief`）。
- 历史会话深链 `shareDeepLinkPoll` 仍调 `setView('tasks')` + `WBPCTasks.openDetail`。
- `window.__wbBack()`（原生返回键会调）：① 若 `WBMonitor.isOpen()` → `WBMonitor.close()` 返回 true；② `view==='localimg'` → `setView('image')` true；③ 非 chat → `setView('chat')` true；④ 否则 false（交原生退出）。
- `#connPill` 点击：`conn==='fail'` → `C.handshake(true)`；`conn==='ok'` → `setView('computer')`（代替原来的 openSheet）。
- `dataSeg` 点击 → `setView(data-subview)`；键盘左右可切（tablist 规范，尽力）。

### 3.2 模块接口（各模块全局对象；缺一个不得抛错）

- 既有：`WBPCImage{init,onShow,onHide}`、`WBPCTasks{init,onShow,onHide,openDetail}`、`WBBrief{init,onShow,onHide}`、`WBPCFiles{init,onShow,onHide,refresh}`、`WBMonitor{open,close,refresh,isOpen,_st,_internals}`。
- 新增 `WBComputer{init,onShow,onHide,refresh}`（pc-computer.js）：`onShow` 开始轮询/恢复，`onHide` 暂停不丢缓存；`init` 幂等。
- 新增 `WBShare{init,onShow,onHide,refresh,createFromJob(jobId,opts),createFromOutbox(id,opts)}`（pc-share.js）：渲染 `#shareRoot`；`createFrom*` 返回 Promise，成功后 toast+复制链接；`pc-files.js` 可加分享按钮调用。
- `WBPC.on/off/emit` 保留；新增只读常量：`WBPC.CONFIG = { STATUS_URL:'https://example.com/status.json', STATUS_PAGE:'https://example.com/status', VPS_STATUS_URL:'https://snap.example.com/<slug>/status.json', SNAPSHOT_URL:'https://snap.example.com/<slug>/', BACKUP_URL:'https://backup.example.com', SNAP_SLUG:'38926ea39ccfe41bb848' }`。
- 版本：`WBPC.VERSION='0.0.10'`，`WB_UI_BUILD='2026-12-29.1'`（ui-shell 改）。

### 3.3 离线横幅（ui-shell）

- 监听 `WBPC.on('conn')`：`conn==='fail'` 且 `view!=='computer'` 时显示 `#offlineBar`；`conn==='ok'`/checking 隐藏；`view==='computer'` 隐藏（电脑页自带空/错态）。
- 文案：`电脑离线 · 查看断机快照`；`#offlineBarStatus` → `setView('computer')`；`#offlineBarSnap` → `SNAPSHOT_URL`（target=_blank rel=noopener）。
- 触控高度 ≥44px；不遮挡 composer / 底栏。

## 4. 电脑页（pc-computer.js + pc-computer.css，ui-computer 负责）

数据源两张 JSON：
1. **PC 实时状态** `GET https://example.com/status.json`（复用 pc-monitor 的轮询→退避→缓存→黄红条→`performance.now()` 往返→响应头解析）。展示：健康 pill、模式/模型、GPU/RAM、队列、服务、链路行 + GPU/往返趋势（复用 `WBMonitor._internals` 纯函数与 `sparkline`，不要复制第二套解析逻辑；如字段不够用可扩展 `_internals` 的导出但不得破坏现有测试）。
2. **VPS 独立探针** `GET https://snap.example.com/38926ea39ccfe41bb848/status.json`（CORS 只读；字段：`generated_at,generated_ts,overall{state,text},summary,targets.main/backup{label,name,url,ok,last_ok,last_fail_ts,consecutive_fail,last_error,last_latency_ms},history[]`）。展示：overall 状态、main/backup 各自 ok/延迟/上次成功、生成时间；失败/缺字段 → `—`/N/A（绝不 undefined/NaN）。
3. **主/备入口**：`example.com`、`backup.example.com` 两个只读信息行（可用 `navigator.onLine` 仅作参考，不做断主域强制探测；点击打开 `/status` 或不做跳转）。
4. **断机快照**：卡片置顶（离线时视觉加重）：标题「断机只读快照」、说明「VPS 静态副本，不依赖电脑」、按钮 `打开快照 ↗`（`SNAPSHOT_URL`）、次要链接 `完整状态页`（`STATUS_PAGE`）。VPS 探针卡里也显示快照更新时间（若可取得）但不展示快照正文。

布局建议（功能优先、信息层级清晰）：状态摘要区（健康 pill + 更新时间 + 模式/模型）→ 快照卡 → 资源（GPU/RAM 两列 + 趋势）→ 链路/入口 → VPS 探针 → 队列/服务（可折叠）。全部卡片 `<section>`，标题用 `<h2>`，有 `aria-live` 仅给状态条。轮询：页面可见且 view==='computer' 时 5s；隐藏/离开暂停；失败退避 5/10/20/30/60s；PC 状态与 VPS 状态各自独立失败；缓存 localStorage 新 key（如 `wb_comp_1`），**不得写坏 `wb_mon_1`**（pc-monitor sheet 继续用）。PC 状态失败但 VPS 正常 → 明确显示「电脑不可达，VPS 探针正常」；VPS 失败但 PC 正常 → 「外部探针暂不可达」。

`#taskRes` 仍打开原 Sheet（pc-monitor.js 不改入口；保留旧测试）。电脑页的刷新按钮同时刷新两张 JSON；`onStop`/`onHide` 清理定时器。

## 5. 资料页（ui-data 负责：pc-share.js/css + 小改 pc-files.js）

- **分享页 `#shareRoot`**（pc-share.js 渲染）：
  - 顶部工具行：「分享记录」+ 刷新按钮；空态「还没有分享」+ 说明「在文件或生图结果里点分享」。
  - 列表卡：文件名（截断）、状态 chip（有效/已过期/已撤销/次数用完）、大小、剩余时间/下载次数 `used/max`、创建时间（相对）、操作：`复制链接`、`打开`（外链 `/f/<id>`）、`吊销`（二次确认，`window.confirm` 或页内确认条；吊销后刷新列表）。禁用态：过期/撤销/用完不可复制/打开。
  - `POST /api/pc/share/create` 支持 `{source:'job',id}` / `{source:'outbox',id}`，可选 `expires_hours`、`max_downloads`；默认沿用服务端 168h/50。
  - 复制失败（WebView 剪贴板权限）→ 降级显示链接文本供长按复制（`prompt` 或展开只读输入框）。
  - 轮询：仅 `onShow` 时拉一次 + 视需要 15s 刷新；`onHide` 停。
- **文件页**：在 `pc-files.js` 每张文件卡的操作区加「分享」按钮（`data-share-outbox="<id>"`，事件委托）；点击 → `WBShare.createFromOutbox(id)`（若 `WBShare` 不存在则 toast 失败，不崩）；成功后 toast 带「已创建分享」并可跳转分享页。保持 `#filesDot` 逻辑、分页、已读逻辑不变。
- **生图页**：ui-data 不改 pc-image.js（避免与 shell 冲突）；分享入口在生图结果/图库由 ui-computer? 不——见 §6 的可选：pc-image.js 加分享按钮（vd：新增小改）。如时间允许：在生图结果操作区加「分享」（调用 `WBShare.createFromJob(id)`）；否则分享页可从文件/任务结果创建。**明确：至少文件页 + 分享页可用；生图分享列为可选。**

## 6. 分享后端与原生代理（share-native / phone-vc90 负责）

### 6.1 PC 侧（wb_share.py，必要时 wb_api.py register 调用）
- `POST /api/share` 新 body 形式：`{"source":"job","id":"<jid>","expires_hours"?:n,"max_downloads"?:n}` 或 `{"source":"outbox","id":"<oid>",...}`；旧 `{"inbox_name":...}` 完全保留。
- 解析：job → 复用 `wb_api._resolve_image(jid)`（wb_share 不得循环 import；由 `wb_api.make_app` 调用 `wb_share.register(app, log=log, resolve_job=_resolve_image, resolve_outbox=...)` 注入，或函数内延迟 import，二者取稳）；outbox → `phone_outbox.resolve(id)` → (path, meta)。id 必须严格校验（job 走 `_jid_ok`；outbox 走 phone_outbox 校验）；拒绝目录/不存在/过大（沿用 MAX_FILE_BYTES）。
- **不移动/不删除源文件**：复制源到 `files/<sid>.part` → sha256 → 索引（`name` 用安全显示名：job 用 `wb-<jid>.png` 或源文件名；outbox 用 meta.name 净化），只有 inbox_name 来源才 unlink 原件。其他逻辑（限额、过期、GC、no-store）不变。
- owner 守门不变：公网 only-token 仍 403 E_READONLY；本机/已配对签名 owner 可建。CF WAF 已要求 token 头（手机 PcShell 会带）。
- 新测试 `scripts/test_share_sources_20261229.py`：job/outbox 创建成功、源文件仍在、下载校验 sha256/大小、公网 only-token 403、坏 id/不存在/越界被拒、旧 inbox 路径仍通过、测后清理（`DELETE ?purge=1`，索引/files 归零）。重启 wb_api 后跑既有 `scripts/test_site_features_20261228.py`（125/0）与 `scripts/verify_four_tier.py`（30/30）、`edge`（21/21）。

### 6.2 原生（LocalServer.smali + PcShell.smali，同一 agent）
- LocalServer 路由（放在 `/api/pc/share-inbox` 附近，遵循既有分发结构）：
  - `GET /api/pc/share/list` → `PcShell.shareList()`
  - `POST /api/pc/share/create` → body → `PcShell.shareCreate(body)`
  - `POST /api/pc/share/revoke` → body → `PcShell.shareRevoke(body)`
- PcShell 新增 public static 方法，仿 `sessionsList`（GET `/api/share/list`）、`modePost`/`taskAbort`（POST body 解析）与 `sessionDelete`（DELETE `/api/share/<id>`）：
  - `shareList()` → `proxyJsonSoftError("GET","/api/share/list",cfg,null,null,timeout)`（或 proxyJson，按现有错误映射最稳的）
  - `shareCreate(body)` → `POST /api/share`（原样转发 JSON；先 parse 校验是 JSON，限定 `source`+`id`/允许字段，**不要**允许 phone 任传 `inbox_name` 访问 PC 文件？可选：只透传 source/id/expires_hours/max_downloads）
  - `shareRevoke(body)` → 取 `id` 校验（同 sessionDelete 的 validId 风格）→ `DELETE /api/share/<id>`。
- 超时：list 15s、create 60s（2GiB 上限但通常图片小）、revoke 15s。
- 完成后必须 py_compile/语法无误；smali 改动不能破坏既有路由（可后续在 build 后真机验证；如有条件可 `apktool b` 检查）。不卸载 App。
- 与 PC 侧呼应：本地接口返回结构保持 PC `{ok:true,...}` / `{ok:false,error,message}`，UI 直接判断 `ok`。

## 7. 基础设施（lead 负责）
- VPS Caddy `:8088` 仅对 `/*/status.json`（或 `/38926.../status.json`）加 `Access-Control-Allow-Origin: *` + `Access-Control-Expose-Headers`（只读；index.html 快照正文不加 CORS 也行）；备份 Caddyfile → validate → reload/restart → 带 Origin curl 验证；公网 `snap.example.com/.../status.json` 200 + ACAO。
- VPS monitor 的 backup 探针目标从旧 `example.com:8443` 改为 `https://backup.example.com/api/health?lite=1`（`/root/wb-monitor/monitor.py`，需备份并确认自检/告警不误报）。若风险大则只改 CORS 并记录。
- 不破坏 CF 规则（WAF/Cache 规则不再改）。

## 8. 验收门槛
1. `scripts/test_pc_monitor_20261228.mjs --live`：原有 278 项 + 新增导航/电脑页/资料页/分享 UI 测试（新文件 `scripts/test_phone_ui_20261229.mjs` 亦可）全 PASS；含 360/390 宽截图 artifact。
2. vc91 构建/签名/安装：versionCode 91 / versionName 0.0.10；`assets/ui` 18+N 文件与源码 sha256 MATCH；真机截图：对话页（带 composer+底栏）、电脑页、资料-文件夹、资料-分享页、离线横幅/快照入口（可用模拟离线：断网或 fetch 失败 fixture）。
3. 分享端到端：真机或 8219 代理模拟：从文件创建分享 → 出现在分享列表 → 公网打开 `/f/<id>` 200 → 吊销 → 410/404；索引清理后 items=0/files=0（测试完）。
4. 既有验收不回退：`verify_domain_edge` 21/21、`verify_four_tier` 30/30、`test_site_features` 125/0、pi-opt 61/0、comfy 8/0、`_regress_all.py --offline` exit 0、lint 4/4、py_compile 0。
5. 文档：本节补测试计数、APK sha256、真机证据；`docs/UI-REF-20261229.md` 引用；交接单 + 记忆。

## 9. 写作用域与分工（避免打架）
| 角色 | 文件 |
|---|---|
| lead | index.html 初版骨架；VPS Caddy/monitor；测试编排；最终集成 |
| ui-shell | index.html（后续微调）、pcshell.css、pc-polish.css（如需）、pc-core.js、pc-chat.js（仅 setView/顶栏/绑定相关）、新增 pc-nav.css |
| ui-computer | 新增 pc-computer.js、pc-computer.css；pc-monitor.js 仅当需要导出更多纯函数时做**向后兼容**的小改（不改旧行为/旧测试） |
| ui-data | 新增 pc-share.js、pc-share.css；pc-files.js 小改（加分享按钮）；`pc-brief.js` 不改（除非 bug）；不碰 index.html / pc-chat.js |
| phone-vc90（share-native） | wb_share.py、wb_api.py（仅 register 调用处）、新测试脚本；LocalServer.smali、PcShell.smali（+ 新 PcShell 辅助 smali 若需要）；不改 assets/ui |
| design-ref | docs/UI-REF-20261229.md |
| build/verify | phone-vc90（打包安装）+ lead（测试/文档） |

每次改既有文件前先备份（`worktree_backup` 或 `.bak`）；不打印 token/secret；临时文件用 python 清理；不卸载 App。发现契约不够用时先在文档/消息里说明，不静默改接口。

---

## 10. 落地结果（2026-12-29 00:15，vc91 / 0.0.10）

> 团队：lead（契约/骨架/VPS CORS/验收/集成）、design-ref（借鉴调研）、ui-shell（壳层）、ui-computer（电脑页）、ui-data（分享 UI）、phone-vc90（分享后端 + 原生路由 + 最终构建/真机）。

### 10.1 借鉴依据（先看）
- `docs/UI-REF-20261229.md`（69,726 B，582 行，53 个唯一 URL；sha256 `AF86A11F…549486`）：Material 3 Navigation Bar（3–5 项、图标 24dp、激活指示器 64×32、标签 12sp/500、容器 80dp → 本项目压到 64px+safe）、Material 3 Top App Bar（small 64dp → 本项目 ~56px，不做 iOS 大标题）、HIG Tab Bars（常显、别溢出、badge 只给关键信息）、Vercel/Cloudflare/Linear 状态页（一句结论 + 每行一个状态词，≥1 条图表都不放）、WCAG 实测对比度（`--text-muted` 不达 4.5:1 → 小字改 `--text-secondary`；浅色下 `--accent` 小字不达标 → 激活标签用 `--text-strong`；触控目标 ≥48px）、Vaul 拖拽把手只借行为不引库。
- 调研纠正了三处简报误判：新版 Apple HIG 不再写「2–5 项」（5 项仍是上限）；M3 最新 baseline nav bar 标为不再推荐但官方 token 仍 64×32（本项目明确取 baseline 口径）；composer 其实原本就只在对话页显示（本轮是保住它并解决底栏/键盘/安全区）。
- 结论：**只借规范与交互，不引整套 UI 框架**；沿用现有 118 个 CSS 变量、暗亮主题、内联 Lucide sprite、手写 SVG sparkline、无 CDN。

### 10.2 上线内容
- **底部 5 栏**：`对话 | 生图 | 任务 | 资料 | 电脑`（`<nav aria-label="主导航">` + `aria-current="page"`，不套 tablist）。图标 24px、标签 12px 常显、激活 64×32 胶囊（`--accent-soft` + `--accent` 图标 + `--text-strong` 标签）、未激活 `--text-secondary`；容器 64px + `env(safe-area-inset-bottom)`；任务未读 badge（实测真机显示 20）、资料新文件圆点（`filesDot` 同步）。
- **顶栏**：小顶栏（会话选择器/页面标题 + 连接状态第二行 + 新对话（仅对话）+ 设置）；移除旧 `#modeSeg/#engineMeta/#topClock`；`#connPill` 点击：已连接→电脑页，离线→重试握手。
- **资料**：`简报 | 文件 | 分享` 子标签为完整 APG Tabs（`role=tablist/tab/tabpanel` + `aria-controls/aria-labelledby` + roving tabindex + ←/→/Home/End）；记住上次子视图（`lastDataView`）。
- **电脑**（新一级页）：Hero 一句结论 + 更新时间；实时状态（模式/模型、GPU、RAM、队列、服务、QIS）；链路（往返/源站/CF 缓存/来源 + 唯一一条 44px 往返 sparkline）；主/备入口（`example.com`、`backup.example.com`）；VPS 外部探针（双通道正常/异常、每路延迟/上次成功/连续失败、生成时间与历史变化）；断机只读快照卡（`snap.example.com/<slug>/` 主按钮 + `/status` 次按钮）。PC 状态与 VPS 状态各自失败互不拖垮；缓存 `wb_comp_1`（不碰 `wb_mon_1`）；5s 轮询/8s 超时/5–60s 退避；离开/隐藏停轮询。旧 `#taskRes` Sheet 保留（`pc-monitor.js` 行为不变，仅追加 6 个纯函数导出）。
- **离线横幅**：握手失败且不在电脑页时出现（`电脑离线 · 电脑状态 · 断机快照 ↗`），按钮 44px；快照直达 `https://snap.example.com/38926ea39ccfe41bb848/`（VPS 静态，不依赖电脑）；连接恢复自动隐藏。
- **分享闭环**：
  - PC：`POST /api/share` 新增 `{source:"job"|"outbox", id, expires_hours?, max_downloads?}`；源文件**只读不移动**，复制到 `state/share/files/<sid>` 并 sha256；job 显示名 `wb-<jid>.png`、outbox 用 `meta.name` 净化；旧 `inbox_name` 路径保留；owner 守门与 `/f` no-store 不变。
  - 原生：`LocalServer.smali` 新增 `/api/pc/share/list`、`/api/pc/share/create`、`/api/pc/share/revoke`；`PcShell.smali` 新增 `shareList/shareCreate/shareRevoke`（`X-WB-Token` + `DeviceAuth` 签名；create 只透传 `source/id/expires_hours/max_downloads`，不透传 `inbox_name`）。
  - UI：文件卡「分享」、生图详情「分享」、分享页（4 状态 chip、文件大小/下载次数/剩余时间、复制链接（Clipboard→execCommand→只读输入框降级）、打开、二次确认吊销/取消、空态与错误态+重试）；创建后自动复制链接并 toast；创建失败返回 `{ok:false,error,message}` 并 toast 人话原因。
- **错误映射修正**：`pc-core.js` 新增 `httpErrInfo()`，`request()`/`sse()` 非 2xx 时 `message = j.message || j.error`、`code = j.code || (E_* 形态的 j.error) || HTTP<n>` → 后端 `{error:"E_SHARE",message:"人话"}` 不再把 `E_SHARE` 当 toast。
- **VPS**：Caddy `:8088` 仅对 `*/status.json` 加 `Access-Control-Allow-Origin: *`、`Access-Control-Expose-Headers`、`Cache-Control: no-cache`（快照 index/正文未加 CORS）；外部探针 backup 目标指向 `backup.example.com`（与并行会话新增的 `snapshot`/`restic_backup` deadman 目标共存，共 4 目标）。

### 10.3 改动文件（`_phone_pull/wb_dec_vc87/assets/ui`，共 23 个文件随 APK）
| 文件 | 字节 | 说明 |
|---|---|---|
| index.html | 17,696 | 新结构（5 栏/资料/电脑/离线横幅/新图标 folder,monitor,share,link,trash） |
| pc-nav.css（新） | 12,304 | 壳层：顶栏/底栏/资料 tabs/离线横幅/toast 避让/键盘让位/浅色/360 窄屏/reduced-motion |
| pc-chat.js | 183,055 | setView/主栏映射、资料 APG tabs、离线横幅、__wbBack、composer 高度变量、未读 badge hook |
| pc-core.js | 14,311 | VERSION 0.0.10 / WB_UI_BUILD 2026-12-29.2；CONFIG 6 常量；httpErrInfo；移除 topClock 定时器 |
| pc-tasks.js | 48,570 | 仅加未读数 → `#navTasksBadge` 同步 |
| pc-computer.js（新） | 55,803 | 电脑页双源状态机/渲染/缓存/趋势/刷新 |
| pc-computer.css（新） | 12,508 | 电脑页样式 |
| pc-share.js（新） | 28,080 | 分享页 + createFromJob/createFromOutbox/revoke；659 行 |
| pc-share.css（新） | 12,018 | 分享页样式 + 文件卡分享按钮样式；233 行 |
| pc-files.js | 16,272 | +40/-1：文件卡「分享」按钮、防连点、委托 |
| pc-image.js | 83,079 | +39：生图详情「分享」按钮、防连点 |
| pc-monitor.js | 36,770（+198） | 仅 `_internals` 追加 6 个纯函数导出（fmtPct/fmtNum/fmtInt/fmtGB/fmtCtx/hms）；行为/入口/缓存键不变 |
| 未改 | — | pc-brief.js、pc-brief.css、pcshell.css、pc-polish.css、pc-image.css、pc-tasks.css、pc-files.css、pc-monitor.css |

后端/原生：`wb_share.py`（+新来源逻辑）、`wb_api.py`（仅 `wb_share.register(..., resolve_job=_resolve_image, resolve_outbox=phone_outbox.resolve)`）、`LocalServer.smali`（3 路由）、`PcShell.smali`（3 方法）；新增测试 `scripts/test_share_sources_20261229.py`、`scripts/test_phone_ui_20261229.mjs`。

**并行会话改动（不是本团队做的，但进了同一 APK，请知悉）**：安全收口改了 `AndroidManifest.xml`、`res/xml/network_security_config.xml`、`PcChat.smali`（去内嵌 token / 明文仅限回环 / load 默认 base 移除）、`pc-core.js` 的 WB_UI_BUILD 注释（`.2`）；新增 `scripts/test_security_apk_20261228.py`、`_phone_pull/wb_vc91_buildsnap/`。另 VPS `monitor.py` 被该会话扩展为 4 目标；本团队只把其中 backup 目标从旧 plain-ip 改回 `backup.example.com`。

### 10.4 验收（可复跑，均 exit 0）
| 项 | 命令 | 结果 |
|---|---|---|
| 新 UI 专项（CDP 真 390/360 视口 + 真实 index/全部脚本 + mock） | `D:\nodejs\node.exe scripts\test_phone_ui_20261229.mjs` | **PASS 132 / FAIL 0**；静态 + 壳层/资料/分享/电脑/离线；0 未捕获 JS 错误；截图 2x 于 `_phone_pull/wb_vc91_shot_*.png` |
| 旧 UI/监控专项（版本断言升到 vc91；PcChat 主 base 2 处因安全收口） | `node scripts\test_pc_monitor_20261228.mjs --live` | **278 / 0** |
| 分享来源专项 | `python scripts\test_share_sources_20261229.py` | **68 / 0** |
| 站点功能专项 | `... scripts\test_site_features_20261228.py` | **125 / 0** |
| 域名边缘验收 | `... scripts\verify_domain_edge_20261228.py` | **21 / 21** |
| 四端分工验收 | `... scripts\verify_four_tier.py` | **30 / 30** |
| pi-opt / comfy | `... tests\reliability\test_pi_opt_20261228.py`；`... scripts\verify_comfy_20261228.py` | 61/0；8/0 |
| 离线回归 | `python _regress_all.py --offline` | **54 套件：正常 34 / 失败 0 / 活体 15 / 离线省略 5**；`state/manifest/REGRESSION-20261229-000945.json` |
| lint / py_compile | `... \.hermes\lint\run_all.py`；`-m py_compile wb_share.py wb_api.py ...` | 4/4；0 |
| ui-computer 自测 | `node _phone_pull\wb_vc91_computer_selftest.mjs --live` | 255/0（live 15/15：真实两张 JSON 均 CORS 可用并渲染非 N/A） |
| 壳层 CDP | ui-shell 自测 | 390×844 / 360×800 × 6 场景 12/12；无横向溢出；离线按钮 44px |

**APK**：`_phone_pull/wb_vc91_signed.apk`，122,843,064 B，sha256 `665bb27b94061121baaeb745838e0670332d82e11b68bb43313c54324f21abc8`，build 2026-12-29 00:12:54；zip 内 `assets/ui` 23 个文件与源码逐文件 sha256 **23/23 MATCH**（0 missing）；versionCode 91 / versionName 0.0.10；同 debug 证书 `0ff975c7…`；`adb -r` 安装到 7b557194（不卸载），安装后 versionCode=91 / 0.0.10、进程存活、MainActivity 前台。

**真机截图**（`_phone_pull/wb_vc91_real_*.png`，1200×2670，2026-12-29 00:13–00:14）：
- `wb_vc91_real_chat.png`：5 栏底栏 + 任务未读 badge 20 + composer + 历史消息。
- `wb_vc91_real_computer.png`：真机真实数据（GPU 7.3/8.0 GB 90.7%、RAM 26.8/31.6 GB、链路往返 4926ms/源站 185.4ms/CF EXPIRED、VPS 探针 00:14:02、QIS 过期警告）。
- `wb_vc91_real_data_files.png`：资料-文件页（含分享按钮）。
- `wb_vc91_real_share.png`：真机创建的分享 `wb-5785a45f9236.png`（38.0 KB，下载 1/50，剩 7 天，有效）——证明 Phone→LocalServer→PcShell 签名→PC `/api/share` 全链路与公网下载可用。

### 10.5 未验证 / 诚实边界
- 生图详情「分享」按钮只做了代码级检查 + `WBShare.createFromJob` 的 UI 自动化；真机未点该按钮（真机分享截图来自 job 分享创建链路）。
- WebView 真机剪贴板权限/降级输入框、toast 新底距、键盘弹起底栏让位（`visualViewport` → `kb-open`）未在真机触发；仅 headless 验证。
- 真机离线横幅未通过断网实测（headless/mock 握手失败已验证）；真机 env(safe-area-inset) 表现从截图看正常但未做多机型验证。
- 412/430 宽未截图（仅 360/390）；模块内 fixed 浮层（任务详情/文件灯箱/生图查看）压过底栏的层叠关系未逐项截图。
- 并行安全收口会话仍在同一 `wb_dec_vc87` 上活动（其 `test_security_apk_20261228.py` 于 00:00 更新）；本 APK 已是包含其当前改动的构建，若其后续再改源码需重打。
- VPS 探针在 00:05:27 出现一次 `main=FAIL(502)`（与并行会话 00:05:22 重启 wb_api 时间吻合），已触发 1 次 main:down 告警；00:09:02 恢复 `overall=ok`（main 335ms / backup 324ms）。

### 10.6 回退
- App：`adb -s 7b557194 install -r _phone_pull\wb_vc90_signed.apk`（vc90，122,789,393 B，sha256 `50809a615…`；不卸载保配对）；源码备份在 `.agents\file-guard\6b2fe404e56e58595ea70e4b5a5e2698\external\...`（index.html、pc-chat.js、pc-core.js、pcshell.css、pc-monitor.js、pc-files.js、wb_share.py、wb_api.py、LocalServer.smali、PcShell.smali）。
- VPS：`/etc/caddy/Caddyfile.bak_vc91`（CORS 前）、`/root/wb-monitor/monitor.py.bak_ui_backup_target`（backup 目标前，仍保留并行会话的 deadman 目标）。
- 新增文件可删（pc-nav.css、pc-computer.*、pc-share.*、test_phone_ui_20261229.mjs、test_share_sources_20261229.py）。

### 10.7 真机端到端补充（phone-vc90 最终报告，2026-12-29 00:16）
- **安装**：`adb -s 7b557194 install -r`（未卸载）。安装前 91/0.0.10（23:59:26，并行会话所装）→ 安装后 91/0.0.10，`lastUpdateTime=2026-12-29 00:13:01`；pid 18694 存活、MainActivity 前台；真机 8790 `GET /` 200、17,696 B、sha256 `7d9e595f…` = 源码 index.html。
- **首包踩坑并修复**：首次最终包（sha `17852368…`，00:09:07 装）手机 create 报「PC 调用失败：timeout < 0」——`shareCreate` 超时写成 `const/16 v6, 0xea60`（16 位有符号解释成负），`setReadTimeout` 抛异常；改为 `const v6, 0xea60` 后清缓存重建/重签/`adb -r` 覆盖为最终 `665bb27b…`（00:13:01）。list/revoke 首次即正常。
- **真机签名链路**（`adb forward 18790→8790`，新 LocalServer 门禁要求 `wb_legacy` cookie，先 GET `/` 取会话，不打印 cookie）：
  - `GET /api/pc/share/list` → 200 `{ok:true,count:0,items:[]}`；
  - `POST /api/pc/share/create {"source":"job","id":"5785a45f9236"}` → 200 ok，`id=8pLVk3YwxbWXKaK0Zfw8tpcM`，`name=wb-5785a45f9236.png`，size 38,957，sha256 与源一致，`url=https://example.com/f/8pLVk…`；job 原图仍在；`/f/<id>` 200、download 200、sha256 一致；App 分享页真机显示该卡（有效 / 38.0 KB / 下载 1/50 / 剩 7 天）；
  - 手机路由只收 `source/id/expires_hours/max_downloads`：`{"inbox_name":...}` → ok=false「source 只能是 job 或 outbox」；
  - 手机 `POST /api/pc/share/revoke {"id":…}` → ok、revoked=true；坏 id → ok=false「分享 id 不合法」；`/f/<id>` → 410；PC `DELETE /api/share/<id>?purge=1` → purged；最终 **share index items=0、files/=0**，job 源文件仍在。
- **配对态说明（更正 10.4/10.6 对哈希的用法）**：`state/device_auth.json` 的 sha256 **不是常量**——同一设备 `dev-f3d29c2c9f892001718601d6`（created 2026-12-21 23:18，284 B）不变，但 `last_seen/updated` 随每次签名请求更新（观测 1f01381a→48828ea0→70732057→cc1abf08→a14c6dc0→60060913）。判定配对未丢应看设备 id/created 与 `/api/device/status`：本机 token 200/public_request=false、8219 token 200/public_request=true，全部设备签名请求成功。
- **清理**：unsigned/aligned、build 缓存、%TEMP%、设备 `/sdcard/wb_vc91_real_*`、adb forward 18790 均已清；备份在 `_phone_pull\wb_vc91_bak\`（LocalServer/PcShell/wb_share/wb_api 的 .bak-vc91-share）；完整构建校验日志 `_phone_pull\wb_vc91_final_verify.log`（4,935 B）。
- **仍未单独验证**：真机分享页「吊销」按钮点击（API 吊销 + 真机页面渲染已验证；UI 吊销流程由 `test_phone_ui_20261229.mjs` 覆盖）；生图详情「分享」按钮真机点击。
