# 私人工作台 · 前后端功能与架构总览（2026-12-20）

> ⚠️ **历史快照，不是现状**（2026-12-28 注）：§9 的缺口清单已被后续多个版本部分修掉/变更。下结论前先查代码、`state/tasks.db`、`logs/` 与最新文档：`docs/FOUR-TIER-20261228.md`、`docs/PI-SELFCHECK-REVIEW-20261228.md`、`docs/PI-OPT-20261228.md`、`docs/COMFY-AUDIT-20261228.md`、`docs/UI-WHEELS-SURVEY-20261228.md`、`docs/PHONE-UI-20261228.md`；App 版本、通知轮询、离线队列、抽卡、收藏归档、存储授权等以 `docs/PI-SELFCHECK-REVIEW-20261228.md` 的逐条判定为准。
>
> **一句话**：手机 App 负责「随身输入 / 展示 / 本地数据」，PC 负责「算力 / 模型 / 工具 / 记忆」；手机用 App 内的 LocalServer 代理连到 PC 的 `wb_api`（Tailscale 优先、公网只读兜底）；文本对话走 **Pi Agent + 28 个工具**，图像走 **统一 FIFO 任务队列 + ComfyUI**。
>
> **基线（2026-12-20 21:45–21:50）**：`wb_files13_signed.apk`（`com.local.workbench`，versionCode 82，UI build `2026-12-19.1`，120,917,324 B，sha256 `E91F205D…132E921E`）；PC `wb_api.py` **v1.1.0 / protocol `agent-1.2`**；文本后端已切到 **Strata 引擎**（Qwen4-35B-A3B UD-IQ4_XS，128K，18102）。手机本轮未连接（`adb devices` 为空），手机侧为源码/APK 静态核对 + 历史真机记录；PC 侧为活体实测。

![私人工作台总体架构](architecture-20261220.png)

*矢量版：[architecture-20261220.svg](architecture-20261220.svg)（可缩放/可编辑）；渲染图：[architecture-20261220.png](architecture-20261220.png)。*

---

## 1. 一页总览

### 1.1 系统定位

| 端 | 定位 | 负责 | 不负责 |
|---|---|---|---|
| 手机 App | 随身入口 | 对话/生图/任务/简报/文件 五视图、离线语音转写、通知、本地缓存、保存文件/图片、拍照/选图上传 | 不跑大模型、不存 PC 令牌在 WebView、不做重工具 |
| PC `wb_api` | 大脑与工具执行 | 会话、SSE 对话、任务队列、生图、Agent 工具、模型切换、资源观测、增量同步 | 不面向公网裸奔（只绑 127.0.0.1，公网经只读代理） |
| PC 模型 | 算力 | Strata 文本（Qwen4-35B-A3B，128K）+ ComfyUI MOSS-Image 出图 | 8 GB 显存互斥：文本 / 图像二选一 |

### 1.2 分层职责

| 层 | 组件 | 职责 | 关键入口 |
|---|---|---|---|
| ① 手机前端 | WebView 单页（`assets/ui`，16 文件 500 KB） | 五视图 + 设置/自检；`pc-core` 公共层；SSE 流式、握手、缓存 | `index.html` · `pc-*.js` · `pc-*.css` |
| ① 手机原生壳 | MainActivity / PcVoiceAsr / WorkbenchService 等（Java + Smali） | 录音、进程内离线 ASR、`wb://` 协议、通知、前台保活、保存到相册/下载 | `com.local.workbench` vc82 |
| ① 手机网关 | `LocalServer` `127.0.0.1:8790` | 静态托管 `assets/ui`；44 条 `/api/pc/*` 代理；Cookie 会话；加 `X-WB-Token` | App 内 HTTP |
| ② 传输 | Tailscale `100.64.0.1:8210`；公网 `https://203.0.113.10.example.com:8443` | 内网点对点优先；公网经 VPS Caddy → SSH 反向隧道 → `wb_pubproxy:8219`（加 `X-WB-Origin: public` → 只读） | App 内 `base` 配置（vault `.pc-bridge.md`） |
| ③ PC API | `wb_api.py` `127.0.0.1:8210`（aiohttp，单进程 asyncio） | 会话/SSE、任务队列、生图、上传、出件、同步、资源、鉴权、限流 | `wb_api.py`（约 6400 行，73 条路由注册） |
| ④ Agent/工具 | `pi_engine.py` → Pi CLI；`wb_mcp_server.py` / `wb_coding_mcp.py` | 每请求起 Pi 进程；工具与闸门在 MCP 侧；回滚引擎 `agent.py` | Pi：`--mode json -p --no-builtin-tools` |
| ⑤ 模型 | Strata `127.0.0.1:18102`；ComfyUI `127.0.0.1:8192` | 文本/视觉理解；MOSS-Image 出图（按需） | `start_llm_gpu_strata.cmd` / `start_comfy.cmd` |
| ⑥ 数据 | `state/`、`<SANDBOX>`、知识库、投资数据、外网 | 会话/任务/作业/审批/上传/出件/图像/指标；工具读写的真值源 | `state/*` |

---

## 2. 运行拓扑与当前快照（2026-12-20 21:45 实测）

| 组件 | 监听 / 地址 | 现状 | 说明 |
|---|---|---|---|
| `wb_api.py` | `127.0.0.1:8210` | **up** | aiohttp；v1.1.0；protocol `agent-1.2` |
| `wb_pubproxy` | `127.0.0.1:8219` | **up** | 公网入口代理；加 `X-WB-Origin: public` |
| `tailscale serve` | `100.64.0.1:8210` | **up** | 转发到本机 8210；`/api/health.links.tailnet=true` |
| VPS Caddy + 反向隧道 | `https://203.0.113.10.example.com:8443` | **up** | `links.public=true` |
| Strata 文本后端 | `127.0.0.1:18102` | **up** | Qwen4-35B-A3B UD-IQ4_XS；`runtime.model_name=trunk40-UD-IQ4_XS`；`n_ctx=131072`；vision |
| ComfyUI（MOSS-Image） | `127.0.0.1:8192` | **down（按需）** | 当前 `mode=text`；出图时由 `/api/mode` 切过去 |
| MCP HTTP 侧车 | `127.0.0.1:18210 / 18211 / 18212` | **up** | 全量 wb-tools / 只读 wb-tools / wb-coding 沙箱 |
| 手机 `LocalServer` | 手机 `127.0.0.1:8790` | 随 App | WebView 经它访问 `/api/pc/*`；本轮无手机 |
| 手机旧 ASR HTTP | 手机 `127.0.0.1:8792` | 已不调用 | 旧壳链路保留；现为 App 进程内 sherpa-onnx |

**快照数字**：`mode=text`；`/api/mode.queue`：all 322 / waiting 0 / running 0 / done 302 / failed 12 / cancelled 8；GPU `7535 / 8188 MB`（空闲 653 MB）；RAM 总 32387 MB、空闲 1575 MB；`/api/health.links`：tailnet ✓、public ✓。`/api/models` 的文本清单：`strata-qwen4`（Qwen4-35B-A3B · Strata，UD-IQ4_XS，128K，MTP，当前 loaded/ready）。

> 说明：另一会话在 21:15 左右还在修改后端（`wb_api.py`、`tasks.py`、`resmon.py` 等）；本文以 21:45–21:50 读到的代码与接口为准，之后可能继续演进。

---

## 3. 手机 App（前端）

### 3.1 包、壳与 App 内网关

- **APK**：`_phone_pull/wb_files13_signed.apk`，120,917,324 B，sha256 `E91F205D60E6073AF0C090C89339AC14B9D80FB1E6310A41FCD9D2C8132E921E`；`assets/ui/` 16 个文件共 500,402 B，与 `_phone_pull/ui_new_ui/` 逐字节一致；23 个 native 库共 118,278,624 B（其中 `libggml-vulkan.so` 50.95 MB、`libonnxruntime.so` 22.25 MB、sherpa 三库约 15 MB）。versionCode 82（未 bump），UI build `2026-12-19.1`。
- **壳**：`MainActivity` 承载 WebView（加载 `http://127.0.0.1:8790/index.html`）；`WebViewClient.shouldOverrideUrlLoading` 拦截 `wb://voice`、`wb://voice-stop`、`wb://grant-storage`；外部 URL 交给系统浏览器；主帧加载失败 800 ms 后重试一次。另有 `WorkbenchService`（前台保活，`dataSync`）、`BootReceiver`、`ShareActivity`、`NotifListenerService`。
- **配置**：App 私有 vault 的 `.pc-bridge.md`（`PcChat.CFG_FILE`）存 `base / token / model`；由 `PcShell.configGet/configPost` 读写，**不回显 token**；WebView 的 `localStorage` 只放缓存，不放 token。代理请求加 `X-WB-Token`。
- **`LocalServer`（127.0.0.1:8790）**：静态托管 `assets/ui`；Cookie 会话；对 WebView 暴露 **44 条 `/api/pc/*`** 路由（见附录 A），分发给 `PcShell` / `PcChat` / `PcOutbox` / `PcTasks` 等原生类；另有 `/api/notify`、`/api/keepalive`、`/api/pc/save-image`、`/api/pc/outbox/save` 等本地动作。
- **APK 里的 native 库**：sherpa-onnx 4 件（离线语音必需）+ `libonnxruntime.so`；旧壳的 llama.cpp 系列（`libllama*`、`libggml*`、`libmobiinfer` 等）仍在，启动时 `MainActivity` 仍会 `LocalMobi.startAsync`；Sprint 1 已删 `libsdjni.so`（47.2 MB）与 `libtorrent4j.so`（15.9 MB）。

### 3.2 五个视图 + 设置（功能清单）

#### 对话（`pc-chat.js`）

- **会话**：启动握手后 `GET /api/pc/session/last` 恢复上次会话；`新对话` 创建新会话（`POST /api/pc/session`）；设置里可打开/删除电脑端会话；恢复历史带 **时间戳**（`ts` 秒 → 本地 HH:MM）；DOM 线程最多保留 60 条消息；有新消息时「回到最新」FAB。
- **流式**：`POST /api/pc/chat`（SSE）→ 文本流式追加；正文结束后 Markdown 渲染（内置 `marked.min.js` + `DOMPurify`）；代码块右上「复制」；图片点击开大图（遮罩，点任意处 / Esc 关闭）；错误/停止状态 footer。
- **过程面板**：思考（think）+ 工具步骤（tool call/done，名称/耗时/状态/参数/结果）；可展开/收起；写工具标记「写操作」；失败/拒绝有不同状态；流式时实时刷新（140 ms 节流）。
- **提示/通知**：`notice`（含 recover 补发）、`gate`（需要确认）、`compact`（上下文压缩提示）以 notice 条展示；错误块显示「未完成」+ code。
- **审批条**：运行中每 2.5 s 轮询 `/api/pc/agent/pending`；`approveBar` 展示动作/详情，`允许`/`拒绝` → `POST /api/pc/agent/approve`；处理过的 id 记入 `handledPending` 防重复；非对话页只 toast 提醒。
- **断线续跑**：SSE 没有 `done` 就结束 → `GET /api/pc/agent/job?session_id=`；`running` 则挂上并每 2 s 轮询 `/api/pc/agent/job`；完成补回文本；切前台 / 重连 / 恢复会话时 `checkJobAfterRestore()` 同样挂回；`keepalive` 在生成期间 `POST /api/keepalive {on:true}`，结束时 `{on:false}`。
- **模式**：发送前 `GET /api/pc/mode`；若 PC 在 image 模式，`POST /api/pc/mode {mode:'text'}` 并轮询到文本（≤6 分钟，2 s 轮询），完成后 `refreshHandshake`；超时/停止会复位。
- **停止**：`停止` 按钮 → `finalize(stopped)` → `AbortController.abort()` + `POST /api/pc/cancel {session_id}`（只有真的发出流才调）；15 s 内不自动挂回旧 job。
- **附件**：
  - 图片：最多 9 张；canvas 缩到最长边 1568 px、JPEG 0.85，作为 `image_url` 放进消息；
  - 文本类文件（txt/md/json/csv/log/yaml/xml/html 等）：读取前 300 KB，截到 60,000 字符，拼进正文（标注 `【文件：name】`）；
  - 其他文件：`POST /api/pc/upload/init` → `PUT /api/pc/upload/chunk`（1 MB 一块）→ `POST /api/pc/upload/complete`，把 `a.path` 拼进正文 `【附件：name 已上传到 PC：path】`；上传失败可重试（`/api/pc/upload/status` 续传）。
  - 附件条：图片缩略图/文件大小/进度/重试/移除；上传中禁止发送；失败文件阻止发送并提示。
- **语音**：见 §3.4。
- **输入**：textarea 自动增高（≤132 px）；Enter 发送（Shift+Enter 换行；输入法 composing 不误发）；`发送` 在 busy 时变 `停止`；未握手时 disabled。

#### 生图（`pc-image.js`）

- **表单**：画面描述（≤2000）、负面提示词（≤1000）、比例 `1:1 / 2:3 / 3:2`（1024×1024 / 832×1216 / 1216×832）、张数 1–4、高级：步数 1–60（默认 28）、CFG 0–20（默认 4.5）、种子（留空随机）；「按收藏写」调用 `/api/pc/prompt/assist`。
- **生成流程**：确保握手 → 若对话流式中等它结束（不取消，≤15 分钟）→ `POST /api/pc/mode {mode:'image'}` 等图像引擎就绪（≤6 分钟）→ 提交 n 个 `/api/pc/image`（每个一张，900 s 超时）→ 轮询 `/api/pc/job?id=`（1.2 s；≤10 分钟；6 次失败）→ 批量清单（`#imBatch`）逐个出结果。
- **图库**：最近作品 12 张（`/api/pc/images?limit=12`）；「查看全部」100 张（`/api/pc/images?limit=100`）；收藏/金标准（`/api/pc/golden`、`/api/pc/favorites`，≤60）；星标切换（`/api/pc/job/like`）；作品详情；原图 lightbox（`/api/pc/job/image?id=`，失败退 `&fmt=webp`）；缩略图用 `&fmt=webp&w=…`。
- **复用**：复现（回填提示词/负面/尺寸/步数/CFG/种子）；按收藏写；保存到手机（取原图 → dataURL → `POST /api/pc/save-image`，120 s 超时）。
- **保活**：生成开始 `keepalive(true)`，结束/失败 `keepalive(false)`；`pagehide` 释放。

#### 任务（`pc-tasks.js`）

- **资源条**：显存（已用/总 GB）、内存空闲、队列（执行/等待）、模式（文本引擎/图像引擎/切换中）——优先 `GET /api/pc/sync/live`，回退 `/api/pc/resource`。
- **未读结果**：来自 `GET /api/pc/sync/unread?ver=`；默认收成一行 `N 条未读结果 · 来自电脑 · 点开查看`；展开显示最多 6 条（标题/状态/字数/秒数/摘要/正文/复制全文），超出提示「还有 N 条未读，请到 PC 会话查看」。
- **筛选**：类型（全部类型/对话/出图，按当前 100 条任务计数）+ 状态（全部/等待中/执行中/已完成/失败/已停止，用服务端 counts）；一条横滑栏；切换筛选重置分页到 20。
- **列表**：每页 20 张卡（`shown=20`，每次 +20）；卡：类型图标、标题、状态、排队位次/阶段/创建时间/耗时/来源（直连）、结果摘要/错误；点击打开详情。
- **详情**：标题、状态/类型/引擎、错误、字段表（阶段、ID、会话、job_id、工作区、创建/开始/结束、耗时、尝试次数、排队位次）、结果概览（字数/耗时/模型/轮次/工具次数/思考字数）、完整结果、参数 JSON、时间线；动作：**中止**（仅 running 的文本任务，`POST /api/pc/tasks/abort`）、**删除**（仅 waiting，`POST /api/pc/task/delete`）、**复制结果**。
- **数据**：列表 `GET /api/pc/sync/tasks?limit=100&ver=`；详情 `GET /api/pc/task?id=`；缓存 `wb_tasks_cache_v2` / `wb_unread_cache_v2`；轮询 3 s / 5 s / 8 s（见 §9 轮询问题）。
- **分页/折叠为 Sprint 1（2026-12-19）新增**；无头回归 23/0。

#### 简报（`pc-brief.js`）

- **内容**：
  - 每日新闻详读（`news.date`、`items[]`：标题 + 展开看「事实 / 读法」）；
  - GitHub 每日热榜（`trending.items[]`：owner/repo、中文描述、语言、今日星、总星）；
  - 「持仓 / 大盘收盘」卡（`news.quotes`，可展开）；
  - **QIS 因子打分**（`qis`）：三把尺子（近半年涨幅 50% / 近 20 日波动 20% / 离 60 日均线 30%），综合分前 5、最后 3、全部展开、陈旧提示、免责声明（只说相对强弱，不预测涨跌）。
- **数据**：`GET /api/pc/sync/brief?ver=`（ver 命中 → notModified，约 60 B；否则全量 ~28 KB）；旧壳回退 `GET /api/pc/resource`；手机缓存 `wb_brief_cache_v1`；进页刷新 + 可见时 20 s 轮询；刷新按钮。
- **已知文案问题**：`更新于 HH:MM` 用的是当前时间而不是数据生成时间；失败后 `S.stale` 未展示——见 §9。

#### 文件（`pc-files.js`）

- **列表**：PC `send_to_phone` 发来的图片/文件（`GET /api/pc/outbox?since=<latest>`，增量；合并去重、按 ts 倒序、截 100）；卡片：图片缩略图（`/api/pc/outbox/file?id=`）或扩展名块、名称、大小、时间、附言、保存按钮。
- **交互**：点图片开大图（`flLight` 遮罩）；「保存到手机」→ `POST /api/pc/outbox/save {id,name}`（≤300 s）→ 手机 `Download/私人工作台/<name>`（MediaStore.Downloads，API 29+）；按钮变「已保存 ✓」。
- **通知**：页面不可见时若有新文件（ts > seen）→ 红点 `#filesDot` + `POST /api/notify {title,body,high:true}` → 原生通知；首次打开跳过历史；进入页面清红点；缓存 `wb_outbox_cache_v2`、`wb_outbox_seen`。
- **轮询**：8 s（当前在非文件页也跑——见 §9）。

#### 设置 / 系统自检（`pc-chat.js renderSheet`）

- **电脑连接**：电脑地址（url）、访问令牌（password，不回显）、模型（text）；`保存并重新握手` → `POST /api/pc/config` → `C.handshake(true)`；当前状态：连接/地址/模型/延迟/握手时间。
- **外观**：深色/浅色切换（`wb_theme`，首帧前恢复防闪）。
- **文本模型（电脑端）**：`GET /api/pc/models` 列出可选文本模型（当前/备注/缺失文件），`切换` 两次确认 → `POST /api/pc/models/switch`（30 s 超时）；有 `switching` 进度显示。
- **会话（电脑端）**：`GET /api/pc/sessions` 最近 40 条：打开（`/api/pc/session/get?id=`）、删除（两次确认，`/api/pc/session/delete`）。
- **系统自检**：11 行只读状态：连接（状态/模型/RTT）、地址、在线探测（`/api/pc/sync/live` 实测 ms）、简报缓存、任务缓存、未读缓存、文件缓存、离线队列、离线语音、运行环境（UI build/网络/视口）、最近错误；按钮 `重新检测`、`复制诊断`（诊断文本不含 token）。
- **关于**：版本号 `0.0.1` / UI build、说明（旧壳首页/模块/本机对话/知识库/插件市场退役；生图并入壳）。

### 3.3 对话 SSE 协议与状态机

**入口**：`pc-chat.js` 的 `runStream()` → `C.sse('/api/pc/chat', body)`；LocalServer 根据是否有图片选择上游：文本 → PC `/api/agent/stream`（Agent）；带图 → `/api/chat/stream`（视觉直答）。

**事件**（`handleEvent`）：

| 事件字段 | 含义 / 手机行为 |
|---|---|
| `stage` | 阶段行（label 或默认「正在调用工具…/正在问 PC 上的模型…」） |
| `t` | 追加正文 delta（只改 `.msg__streamtext`，不整块重绘） |
| `replace` | 用完整文本替换（用于校正） |
| `think` | 追加思考文本（过程面板） |
| `tool` | 工具步骤（name / round / phase call|done / state / ms / args / preview）→ onTool 合并 |
| `notice` | 追加提示条 |
| `gate` | 需要确认（提示条 + announce） |
| `compact` | 上下文压缩提示（after token） |
| `error` | 记录 error/code，finalize(error) |
| `done` | 记录 doneSeen，finalize(done)；带 model |
| `recover` | PC 补发上一轮结果（独立成条/去重，不覆盖本轮流式正文）；若同带 done 则收尾 |

**状态**：`C.state.conn`: `checking → ok | fail`；握手失败按 8 s/15 s/30 s 退避重试（页面隐藏停）；切回前台未连接立即再握，已连接且 >20 s 静默刷新。`C.state.busy` 控制停止/发送按钮；`S.sendSeq` 令牌防旧回调；`S.epoch` 防旧恢复。`finalize()` 清 `_rt`、清 busy、keepalive(false)、停 pending 轮询、更新 UI 并 announce。

### 3.4 离线语音（App 进程内）

1. 点「语音输入」→ `location.href = 'wb://voice'` → `MainActivity.startVoiceInput()`：检查/申请 `RECORD_AUDIO`，`AudioRecord` 16 kHz 单声道 PCM16 录音（≤60 s）；
2. 再点一下 → `wb://voice-stop` → `stopVoiceInput()` → `PcVoiceAsr.transcribe(MainActivity, wav)`；
3. **进程内** sherpa-onnx v2.0.4 + SenseVoiceSmall int8（`files/asr-voice/asr-model.int8.onnx` 239,233,841 B + tokens 315,894 B）；解析 44 B WAV 头 → float32 → OfflineRecognizer → `getResult()`；通过反射回调 `MainActivity.evalVoiceResult(status,text,msg)`；
4. JS `WBVoiceResult`：`transcribing` 保持「正在识别…」；`ok` → `insertInputText(text)`（插入光标处）；`denied` / `unavailable` / `error` 给 toast；`cancel` 复原；watchdog 45 s（识别）/90 s（录音）。
5. 旧 HTTP 版 `transcribeWav`（POST `127.0.0.1:8792/transcribe`）仍保留在 smali 里但**不再调用**；`PcVoiceAsr` 自己处理 `voiceTranscribing` 复位（修复「一直识别」）。

**限制**：识别结果只进输入框；未连接时 `send` 被禁用；**没有离线队列**（`wb_offline_queue_v1` 只有自检读）。

### 3.5 本地缓存与增量同步（手机侧）

| localStorage key | 内容 | 用途 |
|---|---|---|
| `wb_brief_cache_v1` | `{ver,data,savedAt}` | 简报先画缓存；`/api/pc/sync/brief?ver=` |
| `wb_tasks_cache_v2` | `{ver,counts,items,savedAt}` | 任务列表先画缓存；`/api/pc/sync/tasks?limit=100&ver=` |
| `wb_unread_cache_v2` | `{ver,count,unread,savedAt}` | 未读先画缓存；`/api/pc/sync/unread?ver=` |
| `wb_outbox_cache_v2` | `{items,latest,saved,savedAt}` | 文件列表缓存；`/api/pc/outbox?since=` |
| `wb_outbox_seen` | 上次已读最大 ts | 文件红点/通知 |
| `wb_theme` | `dark` / `light` | 主题（与旧壳共用） |
| `wb_offline_queue_v1` | （规划中）离线队列 | 当前仅自检读取，无写入方 |

**增量协议**：`brief` 用内容 `ver=sha1(news,trending,qis)[:16]`；`tasks` 的 ver 剔除 `eta_sec`/`queue_eta`（避免每轮变化）；`unread` 对 items 算 ver；`outbox` 用 `since=latest`（ts 秒）→ `{items,count,total,latest,delta}`。未变时实测响应：brief 60 B、tasks 155 B、unread 73 B、live 409 B、outbox 123 B（2026-12-18 实测，协议未变）。

### 3.6 原生组件 / 权限

| 组件 / 权限 | 作用 | 现状 |
|---|---|---|
| `MainActivity` | WebView 宿主、`wb://` 拦截、录音/ASR 回调、通知权限 | 主入口 |
| `WorkbenchService` | 前台服务 `dataSync`，生成/后台期间保活 | 使用中 |
| `PcVoiceAsr` | sherpa-onnx + SenseVoiceSmall 进程内 ASR | 使用中 |
| `ShareActivity` | `ACTION_SEND text/plain` / `PROCESS_TEXT` → `ShareStore.save` 写 `/sdcard/Documents/DSH-Notes/收件箱` | **旧壳残留**：新 UI 无入口（见 §9） |
| `NotifListenerService` | 旧壳「通知收录」：读所有通知写 `Inbox.addNotification` | **旧壳残留**：新 UI 不读；若曾授权仍在收（见 §9） |
| `BootReceiver` | BOOT_COMPLETED / MY_PACKAGE_REPLACED | 旧壳保活 |
| `RECORD_AUDIO` | 离线语音录音 | 运行时申请 |
| `POST_NOTIFICATIONS` | `/api/notify` 系统通知 | Android 13+ 申请 |
| `FOREGROUND_SERVICE` / `FOREGROUND_SERVICE_DATA_SYNC` | 前台保活 | 使用中 |
| `MANAGE_EXTERNAL_STORAGE` | 旧壳文件能力 | 仍声明（权限面偏大） |
| `RECEIVE_BOOT_COMPLETED` / `WAKE_LOCK` / `INTERNET` | 旧壳/网络 | 声明 |

---

## 4. PC 后端（wb_api）

### 4.1 模块分工

| 文件 | 职责 |
|---|---|
| `wb_api.py` | 主服务（aiohttp，8210）：鉴权、CORS、限流、会话、对话/Agent SSE、任务接口、生图、模式/模型、同步、上传、出件、资源、事件、指标 |
| `sessions.py` | 会话 JSON 存取：`/api/sessions*`（创建/列表/最后/未读/读写/删除），原子写 |
| `tasks.py` | 统一 FIFO 任务队列 + SQLite `state/tasks.db`：提交、状态机、重试、幂等、abort/删除、`/api/tasks*` |
| `resmon.py` | 资源观测与指标：`/api/resource`、`/api/resource/live`、`/api/metrics*`、`/api/tasks/{id}/usage`；`qis_payload`、`brief_payload`；`state/metrics.db` |
| `phone_outbox.py` | PC → 手机出件箱：`state/phone_outbox/<id>.json/.bin`；30 MB / 14 天 / 200 条；`listing(since)` |
| `imgstore.py` / `jobstore.py` / `imgmanage.py` | 出图记录、图像/缩略图/收藏存储、历史清单 |
| `pi_engine.py` | Pi 引擎适配：`run_pi_stream(history, session_id)`，Pi JSON 事件 → 手机 SSE |
| `agent.py` | 原手写编排（回滚引擎 `custom`）；也保留工具路由/证据门/意图路由等逻辑 |
| `tools.py` | 28 个工具实现 + 路径闸门 + 证据门 + 审批/沙箱衔接 |
| `wb_mcp_server.py` | MCP server（stdio 或 HTTP 侧车）：把 `tools.TOOLS` 暴露给 Pi，闸门/只读白名单在这一层 |
| `wb_mcp_http.py` / `watch_mcp_http.py` | 常驻 HTTP MCP 入口（18210/18211/18212）与守护 |
| `caps.py` | 能力清单（真/假能力、策略），`/api/caps` |
| `witness.py` | 自证/见证记录，`/api/witness` |
| `rag_index.py` / `vector_store.py` / `memory_store.py` / `truth_check.py` / `rule_candidates.py` / `ingest_quant_pipeline.py` / `build_quant_snapshot.py` | 检索/记忆/接地/规则/量化数据管道 |
| `model_profile.py` / `_switch_model.py` / `start_*.cmd` | 采样/思考参数、模型切换、各服务启动脚本 |
| `wb_pubproxy.py` | 公网入口代理（8219 → 8210，加 `X-WB-Origin: public`，剔除伪造同名头） |

### 4.2 接口地图（按域）

> 统计：`wb_api.py` + `tasks.py` + `resmon.py` + `sessions.py` 共 73 次路由注册（44 GET / 24 POST / 3 DELETE / 1 PUT / 1 catch-all）。下面列关键接口；完整清单以代码为准。

| 域 | 关键路由 | 说明 |
|---|---|---|
| 健康/能力 | `GET /api/health` `GET /api/status` `GET /api/caps` `GET /api/witness` `GET /api/models` `POST /api/models/switch` `POST /api/auth/rotate` | 服务状态、能力、自证、模型清单/切换、令牌轮换 |
| 会话 | `GET/POST /api/sessions` `GET /api/sessions/last` `GET /api/sessions/unread` `GET/POST/DELETE /api/sessions/{sid}` `POST /api/sessions/{sid}/messages` `POST /api/sessions/{sid}/read` | 会话 CRUD / 未读 |
| 对话 | `POST /api/agent/stream` `POST /api/agent/submit` `POST /api/chat/stream` `POST /api/chat` `POST /api/text/plain` | Agent SSE（文本主链路）/ 提交 / 带图直答 / 非流式 / 纯文本 |
| Agent 作业 | `GET /api/agent/job` `POST /api/agent/cancel` `GET /api/agent/pending` `POST /api/agent/approve` `GET /api/agent/unread` `GET /api/handoff` | 断线续跑、取消、审批、未读、交接 |
| 任务 | `POST/GET /api/tasks` `GET/DELETE /api/tasks/{tid}` `POST /api/tasks/{tid}/abort` `GET /api/tasks/{tid}/stream` `GET /api/tasks/{tid}/trace` `GET /api/tasks/{tid}/usage` | 统一 FIFO 队列：提交/列表/详情/删除/中止/SSE/轨迹/用量 |
| 生图 | `POST /api/image` `GET /api/job/{jid}` `DELETE /api/job/{jid}` `GET /api/job/{jid}/image` `POST /api/job/{jid}/like` `GET /api/images` `GET /api/golden` `GET /api/favorites` `GET /api/favorites/fewshot` `POST /api/prompt/assist` `POST /api/image/hold` `GET /api/image/hold` | 提交、查询、取图、收藏/金标准、提示词助手、保持出图模式 |
| 模式 | `GET/POST /api/mode` `GET /ui/mode` | text ⇄ image；进度/阶段；队列忙返回 409 `E_BUSY` |
| 资源/观测 | `GET /api/resource` `GET /api/resource/live` `GET /api/metrics` `GET /api/metrics/history` `GET /api/events` `GET /api/events/ping` `GET /api/brief` | 资源快照、实时精简、指标时序、SSE 事件、简报 |
| 上传 | `POST /api/upload/init` `PUT/POST /api/upload/chunk` `GET /api/upload/status` `POST /api/upload/complete` `GET /api/upload/list` | 分块上传（1 MB）、sha256、续传/复用 |
| 出件 | `GET /api/outbox` `GET /api/outbox/file/{id}` `GET /api/outbox/file` | 出件箱列表（since）、二进制下载 |
| 语音（旧） | `POST /api/asr` | 旧 CPU faster-whisper 入口；新 App 不走它 |
| OpenAI 兼容 | `GET /v1/models` `POST /v1/images/generations` `GET /v1/health` | 兼容接口（出图入队） |
| 其他 | `GET /fh/today.txt` `GET /fh/brief.txt` `GET /api/handoff` | 飞书/文本简报、交接 |

### 4.3 任务队列（`tasks.py`）

- **存储**：SQLite `state/tasks.db`；表 `tasks`（id、kind、engine、workspace、state、phase、title、params、result、error、created/started/finished、attempts、retry_max、source、session_id、idem_key、position…）。
- **规则**：严格 FIFO（`created ASC`）；单 worker；文本（chat / agent）与图像共用一个队列；执行中不可删/不可抢；等待可删；失败自动重试 **1 次**；资源不足（显存/内存/引擎起不来）回 `waiting` 等 **25 s** 再试（最多 **10 次**，不耗重试名额）；幂等键 `Idempotency-Key` 15 分钟内返回同一任务；终态保留最多 400 条；`source=queue` 为队列任务，`source=direct` 为直连任务（也写进同一账本）。
- **执行**：`Queue` 单 worker；`_task_execute` 按 kind 调 `_task_exec_image` / `_task_exec_chat` / `_task_exec_agent`；切引擎前 `_workspace_ready` 用端口 + 进程实测；有队列任务时 `_idle_watchdog` 不回切。
- **手机侧**：`/api/pc/sync/tasks` 带 ver；详情 `/api/pc/task?id=`；abort / delete 走 `/api/pc/tasks/abort`、`/api/pc/task/delete`。

### 4.4 生图链路（ComfyUI）

- `POST /api/image` → 生成 job（`JOBS` + 持久化）→ 入队（队列 worker 执行）→ 确保图像工作区（停文本模型/起 ComfyUI/显存闸门）→ `workflows/moss_txt2img.json` 提交 → WebSocket/轮询取结果 → 存 PNG + WebP + 缩略图 → 结果可经 `/api/job/{jid}` 查、`/api/job/{jid}/image` 取。
- **模型/参数**：MOSS-Image SFT int8 split（`moss_image_sft_int8_split.safetensors`）+ `MossM4lfoid@0.6` LoRA（触发词 M4lfoid）；默认 `steps 50 / cfg 3.0 / euler / sgm_uniform / shift 5.0`（手机生图页表单默认 28 / 4.5，由手机传参）；`config.json` 默认 `max_images=6`；ComfyUI 超时 600 s。
- **闸门**：文本模型进程在跑 → 拒；8191 另一 ComfyUI → 拒；空闲显存 < 2000 MB → 拒；RAM 空闲 < 6000 MB → 拒；`max_concurrent=1`。
- **收藏/金标准**：`/api/job/{jid}/like`（like on/off）→ `state/golden_prompts.json` 等；`/api/golden`、`/api/favorites`、`/api/favorites/fewshot`；`/api/prompt/assist` 用收藏做 few-shot 生成提示词。
- **OpenAI 兼容**：`/v1/images/generations` 入队，与 `/api/image` 同源。

### 4.5 模式与模型切换

- **`GET /api/mode`**：`mode`、`comfy_up`、`llm_up`、`gpu`、`ram_free_mb`、`switching`、`phase/progress/detail`、`queue`、`hold_until` 等。
- **`POST /api/mode {mode}`**：text ⇄ image；有 running 队列任务时 409 `E_BUSY`；切换过程中 `switching=true`，手机每 1.8 s 轮询 `/api/mode` 直到目标就绪。
- **text**：`start_llm_gpu_strata.cmd`（Strata，18102，128K）；切回 text 时先 `POST /free` 让 ComfyUI 卸模型（不杀进程），再起 Strata；若 Strata 未起则起。
- **image**：`start_comfy.cmd`（ComfyUI 8192，MOSS-Image）；切到 image 前停 `strata.exe`/`strata-vision.exe`（`stop_images` 列表 + stop_ports 18102）；`reuse_if_up=true`（8192 已在就复用）。
- **模型清单**：`GET /api/models`（text/image、当前、切换中、policy）；`POST /api/models/switch {id}`：校验脚本路径/缺失文件（409 `E_FILES`），运行 `_switch_model.py`，失败自动回滚到上一预设；完成后重载 CFG。
- **`/api/status.runtime`** 字段：alias、model_name、model_path、n_ctx、modalities、vision、llm_up、start_script。

### 4.6 增量同步协议（PC 侧）

| 接口 | 行为 | 未变时响应（实测 12-18） |
|---|---|---|
| `GET /api/brief?ver=` | ver = sha1(news,trending,qis)[:16]（不含 generatedAt）；命中 → notModified | 60 B |
| `GET /api/tasks?limit&ver=` | ver 基于稳定内容（counts/policy/items，剔除 `eta_sec`/`queue_eta`） | 155 B |
| `GET /api/agent/unread?ver=` | 对 items 算 ver；命中 → notModified + count | 73 B |
| `GET /api/resource/live` | 精简实时指标（gpu/ram/queue/mode/services/sampler/loop，不含 brief） | 409 B（全量） |
| `GET /api/outbox?since=<ts>` | 只返回 ts > since 的条目；`delta:true`；带 `total/latest` | 123 B |

### 4.7 上传（手机 → PC）

- `POST /api/upload/init {name,size,sha256}` → `{upload_id, chunk_size, chunks_total, missing[], path, file_id, done/reused}`；`UPLOAD_MAX = 30 MB`；`upload_id` 目录在 `state/uploads/`；块文件按 index 存；元数据 JSON；sha256 校验；已完成/同 sha 复用。
- `PUT /api/upload/chunk?id=&index=`（也接受 POST）→ 写块；`GET /api/upload/status` → `chunks_total/chunk_size/missing[]`（续传）；`POST /api/upload/complete {id}` → 合并、校验 sha256、返回 `{path,file_id}`；`GET /api/upload/list`。
- 手机：`putUploadChunk` 逐块 PUT（1 MB），失败 `retryAttachment` 用 status 的 missing 续传；文本类文件上传失败回退为正文内嵌。

### 4.8 出件箱（PC → 手机，`send_to_phone`）

- `state/phone_outbox/<id>.json` + `<id>.bin`（独立副本；源文件改了/删了不影响）；`id` 12 位 hex；`MAX_MB=30`；图片（jpg/jpeg/png/webp/gif）≤10 MB → `kind=image` 可预览；`KEEP_DAYS=14`、`KEEP_MAX=200`；整批校验（任一缺失/超 30 MB → 整批拒）。
- 工具 `send_to_phone(paths/text)` → `phone_outbox.add_files`（默认）；旧飞书通道 `send_paths_feishu` 保留（`--feishu`）。
- 接口：`GET /api/outbox?since=`（`items,count,total,latest,delta`）、`GET /api/outbox/file/{id}`（或 `?id=`，`dl=1` 加 attachment）、`/api/outbox/file`。
- 手机：`/api/pc/outbox`（列表）、`/api/pc/outbox/file`（二进制 → 图片/保存）、`/api/pc/outbox/save`（原生 `MediaStore.Downloads` 存 `Download/私人工作台/<name>`）。

### 4.9 观测、自检、事件

- `/api/health`：`service=wb_api`、`version=1.1.0`、`protocol=agent-1.2`、`links{tailnet,public,tailnet_peers,checked_at}`、`time`；后台 `_links_loop` 每 60 s 探测。
- `/api/status`：PC host、comfy/llm 状态、jobs、runtime、gpu、ram、mode、queue、model_switch 等。
- `/api/resource` / `/api/resource/live`（resmon）：显存/内存/队列/模式/服务/采样器/循环；`state/metrics.db` 存 samples 与 llm_reqs；`/api/metrics*`。
- `/api/events`（SSE）：事件流（`/api/events/ping`）；`/api/witness` + `witness_rt.json`：见证/自检；`/api/caps`：能力清单；`/api/tasks/{id}/trace`：任务轨迹。
- 日志：`logs/wb_api.log`、`logs/tunnel.log`、`logs/strata_text.log`、`logs/mcp_http_*.log`。

### 4.10 安全模型

- **绑定**：8210 / 8219 只绑 `127.0.0.1`；对外只有 Tailscale（`tailscale serve` → 本机 8210）与 VPS Caddy 8443 → SSH 反向隧道 → 8219。
- **鉴权**：`X-WB-Token` 或 `Authorization: Bearer`；`?token=` 只对图片 GET 白名单（`/api/image`、`/api/img/`、`/api/images/`、`/img/`、`/fh/`）；其余 401。`POST /api/auth/rotate` 轮换。
- **公网只读**：`wb_pubproxy` 先按大小写不敏感剔除所有同名 `X-WB-Origin` 变体，再置 `public`；`wb_api.is_public_request` 命中 → 只读工具集（19 个，无写/无执行）；`X-WB-Origin` 不是密码，但伪造只会降低权限。
- **写审批**：`write_holdings` 默认只暂存 → `approval_id`（一次性）→ 用户确认 `confirm=true` 才写；`approvals/`、`pending_writes.json`；手机审批条 → `/api/agent/approve`。
- **沙箱**：`tools.py` 路径白名单 `D:\ E:\ ~/Documents ~/Downloads ~/Desktop`；禁区 `~/.ssh ~/.dsh ~/.pi/agent ~/.aws ~/.gnupg ~/.hermes ~/.openclaw C:\Windows Program Files* ProgramData $RECYCLE.BIN System Volume Information`；敏感文件名；`resolve()` 后按路径分量比较；拒 UNC/`\\?\`/`\\.\`。Pi 自带 bash/edit/write 被 `--no-builtin-tools` 关闭；沙箱执行走 `wb-coding` MCP。
- **限流**：读 600/min、写 120/min（令牌分桶）；错误响应通用化 + `ref`（原文只进日志）；CORS 允许 `X-WB-Token`、`Idempotency-Key` 等。
- **隐私**：WebView localStorage 不存 token；自检复制不含 token；App 私有 vault 存连接配置；离线 ASR 全程不出手机。

---

## 5. Agent 与工具

### 5.1 Pi 引擎（默认）

- `config.json.agent.engine = "pi"`（环境变量 `WB_ENGINE` 可覆盖）；回滚引擎 `custom` → `agent.py`。
- `pi_engine.run_pi_stream(history, session_id)`：每个请求起一个 `node <pi>/dist/bundle/cli.js --mode json -p ...` 进程（不是常驻），`--session-id` 前缀 `wb-`，Pi 自己维护会话历史；`provider=qwen4-local`，`model=qwen4`，`thinking=low|high`；`--no-builtin-tools`。
- 事件：Pi 的 JSON 事件流 → `delta`（`t`）/`think`/`tool`/`stage`/`done`/`error` → 手机 SSE。
- 超时：`PI_TIMEOUT=1800s`、`PI_IDLE_TIMEOUT=900s`、硬上限 4 h（可用环境变量覆盖）。

### 5.2 MCP 常驻 HTTP 侧车（2026-12-20 起）

| 端口 | 名称 | 模式 | 给谁 |
|---|---|---|---|
| `18210` | wb-tools 全量 | 读写/执行全工具 | 本地 Pi（`pi-agent-dir`） |
| `18211` | wb-tools 只读 | `WB_TOOLS_READONLY=1` → 白名单 19 个 | 公网 Pi（`pi-agent-dir-ro`） |
| `18212` | wb-coding | 沙箱执行器（workspace 可写/可执行，外部只读） | 本地 Pi |

- `wb_mcp_http.py` 以 Streamable HTTP（stateless + json_response）常驻，各端口独立 Bearer token（`.mcp_http_token*`）；`/healthz` 免鉴权供 `watch_mcp_http.py` 守护；`watch_mcp_http.py` 每 5 s 探活，两次失败拉起。
- 为什么 HTTP：每轮 Pi 会话若起 stdio MCP，`wb_mcp_server.py` 冷启动 15–19 s（mcp stdio 7.5 s + agent 5.0 s + onnxruntime 1.9 s + numpy 1.7 s + jieba 2.1 s）；常驻 HTTP 后连接 0.1–0.2 s，工具逻辑/闸门/白名单全部复用原模块。
- `pi-agent-dir/mcp.json`：`wb-tools`（18210，`toolExposure` 里 14 个工具 `hidden`，其余 `direct`）与 `wb-coding`（18212，全部 `direct`）；`pi-agent-dir-ro/mcp.json` 只挂 `wb-tools` 18211 只读。

### 5.3 28 个工具（`tools.TOOLS`，当前实测）

| 类别 | 数量 | 工具 |
|---|---:|---|
| 只读 / 查询 | 14 | `search_notes` · `web_search` · `fetch_url` · `read_file` · `list_dir` · `search_prompts` · `read_holdings` · `fetch_news` · `search_timeline` · `read_rules` · `truth_check` · `picture_check` · `search_memory` · `get_runtime_info` |
| 写 / 审批 | 6 | `write_holdings` · `apply_patch` · `list_pending` · `show_patch` · `commit_patch` · `discard_patch` |
| 沙箱 | 6 | `sandbox_status` · `run_sandboxed` · `read_output` · `edit_file` · `github_pull` · `search_files` |
| 手机 / 简报 | 2 | `send_to_phone` · `brief_refresh` |

### 5.4 闸门（必须在）

- **写审批**：`write_holdings` 默认暂存 → `approval_id`（一次性，`doc_sha` 内容指纹）→ 确认才写；手机审批条/`/api/agent/approve`；`apply_patch`/`commit_patch` 也走 pending 审批。
- **证据门**：`search_notes` 弱相关（`abstain_required`）不得当事实；外部事实问题转联网核验一次，否则明确说「没有依据」。
- **接地校验**：答案里的数字若在工具返回 + system 的统一数据出口找不到出处，回复附「这些数字没找到出处」（`truth_check`）。
- **只读**：公网（`X-WB-Origin: public`）→ `WB_TOOLS_READONLY=1` → 只读白名单 19 个；调用层再挡一次（`E_READONLY`）。
- **沙箱**：见 §4.10；`wb-coding` 的 `run_sandboxed`/`edit_file` 仅本地 Pi；公网目录不挂 wb-coding。
- **权限**：Pi `--no-builtin-tools`；`mcp.json` 的 `toolExposure` 只 `direct`，避免默认 codemode 暴露。

---

## 6. 模型与算力

### 6.1 文本模型：Strata（当前生产）

- 地址 `127.0.0.1:18102`；模型 `Qwen4-35B-A3B`，`UD-IQ4_XS`（`runtime.model_name=trunk40-UD-IQ4_XS`，`alias=qwen4-35b-a3b-ud-iq4_xs`），`n_ctx=131072`，`vision=true`（modalities text,image），MTP，int8 KV。
- 启动：`start_llm_gpu_strata.cmd` → `strata launch --preset qwen4-abl-128k`（2026-12-25 起生产=**破限版** Qwen4-35B-A3B abliterated `UD-IQ4_XS` GGUF，模型文件 `<LLM_MODELS>\Qwen4-35B-A3B-abliterated-GGUF`，sha256 已核对）；回滚脚本 `start_llm_gpu_strata_official.cmd` → `--preset qwen4-prod-128k`（官方 UD-IQ4_XS）。`config.json.modes.text.start` 指向生产脚本；旧 llama.cpp 启动脚本（official/heretic）保留作手动回滚。
- 速度：`/api/models` 的说明写「实测约 60–80 tok/s」；GPU 占用 7535/8188 MB（与之前 llama 时代 21–29 tok/s 的差异来自 Strata 的优化；以模型清单为准）。
- 模型文件：`<STRATA_DIR>\Strata-data\models\qwen4-35b-a3b\prepared\UD-IQ4_XS\trunk40-UD-IQ4_XS.gguf`（运行时路径）；`/api/models` 另列 `<LLM_MODELS>\...` 的 Qwen4 GGUF 分片（切换脚本清单）。

### 6.2 图像模型：ComfyUI MOSS-Image

- 地址 `127.0.0.1:8192`（按需起，当前 down）；工作流 `workflows/moss_txt2img.json`；`MOSS-Image SFT int8 split` + `MossM4lfoid@0.6` LoRA；默认参数 `width/height 1024`、`steps 50`、`cfg 3.0`、`euler`、`sgm_uniform`、`shift 5.0`。
- 仅 `mode=image` 时加载；出图完成可手动/空闲回切 text（`_idle_watchdog` 在有 waiting/running 时不回切）。

### 6.3 8 GB 显存互斥与模式切换

- 文本/图像不能同时驻留模型；`/api/mode` 切换：image → 停 Strata → 起/复用 ComfyUI；text → ComfyUI `/free` 卸模型 → 起 Strata。
- 闸门：显存（空闲 ≥2000 MB）、RAM（≥6000 MB）、端口/进程实测（`_workspace_ready`）、队列忙拒绝（409）；资源不足的任务回 waiting 不耗失败重试。
- 模型切换：`/api/models/switch` 只允许文本模型、队列空闲；缺失文件 409 `E_FILES`；失败自动回滚；切换后重载 CFG。

### 6.4 当前模型清单（`/api/models` 21:45）

- text：`strata-qwen4` — “Qwen4-35B-A3B · Strata（UD-IQ4_XS，128K，MTP）”，installed/switchable/loaded/ready；另带 `<LLM_MODELS>\Qwen4-35B-A3B-GGUF` 文件清单。
- image：`moss-image` — “MOSS v2 (SFT) + MossM4lfoid@0.6”，installed/unloaded/not switchable。

---

## 7. 关键数据流（端到端）

### 7.1 启动握手与会话恢复

1. App 启动 → `MainActivity` 起 `LocalServer:8790` → WebView 加载 `index.html`；`pc-core.js` 启动 `C.handshake()`。
2. WebView `GET /api/pc/handshake` → LocalServer → `PcShell.handshake`：并行/依次探测候选 `base`（Tailscale / 公网 / 配置），调用 PC `GET /api/caps?lite=1` + `GET /api/status`（8 s 连接超时、8 s 读超时），选可用地址并缓存 `lastBase`，回 `{ok, base, model, modelName, mode, rttMs,…}`。
3. `C.state.conn=ok` → `updateConnUI` → `restoreLast()`：`GET /api/pc/session/last` → 消息（带 ts）→ 渲染历史；`afterRestore()` 挂 job / 拉 pending。
4. 失败：`conn=fail`，空态显示原因（noconfig/auth/offline/timeout）；自动退避重试（8/15/30 s）。

### 7.2 文本对话（主链路）

1. 用户输入 → `send()`：`S.busy=true`，`keepalive(true)`，`ensureConnected()`；
2. `beginTurn()`：把文本/图片/文件拼成 `content`；渲染用户气泡；清输入区；创建 assistant 占位；`startPendingPoll()`；
3. `runTurn()` → `checkAndSwitchMode()`（必要时切 text）→ `ensureSession()`（`POST /api/pc/session`）→ `runStream()`；
4. `POST /api/pc/chat {messages, session_id, max_tokens}` → LocalServer → PC `POST /api/agent/stream`（文本）→ `wb_api` 建 job/写 direct task → `pi_engine.run_pi_stream` → Pi 进程 → MCP 18210 → `tools.py` → 本地模型/工具；
5. PC 回 SSE：`stage` / `t` / `think` / `tool` / `notice` / `gate` / `compact` / `done` → LocalServer 转发 → 手机 `handleEvent` 实时渲染；工具步骤进过程面板；审批走 pending/approve；
6. 结束：`done` → `finalize(done)`：`keepalive(false)`、停 pending 轮询、显示 footer（时间/耗时/模型/复制）；
7. 断线：SSE 无 done 结束 → `resumeAfterDrop()` → `GET /api/pc/agent/job?session_id=` → running → `pollJobLoop` 每 2 s，直到 done/error；切前台/重连再次 `checkJobAfterRestore`；
8. 停止：`stop()` → `finalize(stopped)` → `POST /api/pc/cancel` → 后端取消 Pi 子进程/作业。

### 7.3 带图消息

- 手机 `content` 含 `image_url` → LocalServer 选 `POST /api/chat/stream`（`PcShell.chatWithImages`）→ `wb_api` 调视觉模型流式直答（不走 Pi 工具循环）；SSE 同样 `t`/`done`；结果进同一会话。

### 7.4 生图

1. 手机 `POST /api/pc/image`（prompt、negative、width、height、steps、cfg、seed）→ PC `POST /api/image` → 创建 image job → `tasks` 入队（kind=image）；
2. 手机轮询 `GET /api/pc/job?id=` → PC `GET /api/job/{jid}`（状态/进度/结果）；
3. 队列 worker：`_task_ensure_workspace('image')` → 停文本/起 ComfyUI → `run_image_job` → 提交 workflow → 取图 → 存 `state/images/`；
4. 手机 `GET /api/pc/job/image?id=`（缩略图/原图）→ 显示；`POST /api/pc/save-image` → 原生保存到相册；
5. 收藏：`POST /api/pc/job/like {id,on}` → PC `/api/job/{jid}/like`；`/api/pc/golden` 拉收藏。

### 7.5 同步轮询

- 任务页：每 3 s `GET /api/pc/sync/tasks?limit=100&ver=`；每 5 s `/api/pc/sync/live`；每 8 s `/api/pc/sync/unread?ver=`；进页/切回前台 `refreshAll(true)`；未变 notModified 小包。
- 简报：进页 `GET /api/pc/sync/brief?ver=`；每 20 s 轮询；notModified 只更新 ver。
- 文件：每 8 s `GET /api/pc/outbox?since=latest`（**当前跨页在跑**，见 §9）。

### 7.6 上传附件

1. 选文件 → `addFile`：图片压缩；文本读前 300 KB；其他 `uploadAttachment`；
2. `POST /api/pc/upload/init {name,size,sha256}` → `{upload_id,chunk_size,chunks_total,missing[],path,file_id,done/reused}`；
3. 缺块逐个 `PUT /api/pc/upload/chunk?id=&index=`（1 MB）；
4. `POST /api/pc/upload/complete {id}` → 合并 + sha256 校验 → `{path,file_id}`；
5. 发送时正文拼 `【附件：name 已上传到 PC：path】`；失败可重试（status → missing → 续传）。

### 7.7 出件箱（PC → 手机）

1. Agent 调 `send_to_phone` → `phone_outbox.add_files` 写 `state/phone_outbox/<id>.json/.bin`（≤30 MB/个；图片 ≤10 MB `kind=image`）；
2. 手机文件页 `GET /api/pc/outbox?since=latest` → PC `GET /api/outbox?since=`（delta）→ 合并缓存；新条目 → 红点/通知（页面不可见时 `/api/notify`）；
3. 点图：`GET /api/pc/outbox/file?id=` → 二进制；保存：`POST /api/pc/outbox/save {id,name}` → 原生写 `Download/私人工作台/<name>`。

### 7.8 离线语音

`wb://voice` → AudioRecord 16k → `wb://voice-stop` → `PcVoiceAsr.transcribe` → sherpa-onnx + SenseVoiceSmall int8（进程内）→ `WBVoiceResult` → `insertInputText`。全程无网络请求。

---

## 8. 数据与存储

| 路径 | 内容 |
|---|---|
| `state/sessions/` | 会话 JSON（`sessions.py`，原子写） |
| `state/tasks.db` | 任务账本（`tasks.py`，SQLite；322 条当前） |
| `state/agent_jobs/` | Agent job 快照（24 h 保留；与 tasks.db 互补） |
| `state/approvals/`、`state/pending_writes.json` | 写审批暂存/凭证（一次性） |
| `state/uploads/` | 上传目录（按 upload_id 分块 + meta） |
| `state/phone_outbox/` | 出件箱（`<id>.json` + `<id>.bin`） |
| `state/images/`、`state/thumbs/`、`state/golden_prompts.json` | 出图/缩略图/收藏 |
| `state/rag/`、`state/manifest/`、`state/metrics.db`、`state/witness_rt.json` | RAG 索引、清单、指标时序、见证 |
| `state/handoff/` | 交接（handoff） |
| `logs/` | `wb_api.log`、`tunnel.log`、`strata_text.log`、`mcp_http_*.log` 等 |
| `<SANDBOX>/workspace`、`.jobs`、`.snapshots`、`.logs`、`.approvals` | Pi 沙箱工作区与运行态 |
| `<SANDBOX>/pi-agent-dir` / `-ro` | Pi 会话、`mcp.json`、模型配置（`models.json`） |
| 手机 `/data/user/0/com.local.workbench/files/asr-voice/` | 离线 ASR 模型（239 MB） |
| 手机 `Download/私人工作台/` | 保存的文件（MediaStore.Downloads） |
| 手机 `/sdcard/Documents/DSH-Notes/收件箱` | 旧 ShareActivity 写入的 `.md`（新 UI 无入口） |

---

## 9. 已知缺口与风险（2026-12-20 审查结论）

> 详见 [APP-AUDIT-20261220.md](APP-AUDIT-20261220.md)。这里只列与整体功能相关的要点，按优先级：

1. **离线语音速记队列未做**：ASR 离线可用，但结果只进输入框；未连接时发送按钮 disabled；`wb_offline_queue_v1` 只有自检读取，无写入方 → 「飞行模式能记、连上自动发」还不存在。
2. **分享到工作台是死入口**：`ShareActivity` 只接 `text/plain`，写 `/sdcard/Documents/DSH-Notes/收件箱` 的 `.md` 并 toast「已存进工作台收件箱」，但新 UI 零引用、`LocalServer` 无 inbox 路由 → 假成功；图片/PDF/多选不支持。
3. **完成/审批系统通知缺位**：`/api/notify` 只在文件到达用了一次；对话完成/失败、任务失败、待审批都只做 aria-live `announce()`，锁屏/后台没有带外信号。
4. **文件页 8 s 轮询跨页跑**：`pc-files.js tick()` 只判 `document.hidden` 不判 `S.visible`；实测停对话页 17 s 收到 2 次 `/api/pc/outbox`，简报页 22 s 收到 3 次 → 约 450 次/小时无用请求。任务页 3/5/8 s 三个 timer 也各自为政（C1 未做）。
5. **简报假新鲜**：`render()` 的「更新于」用当前时间；数据日期 2026-12-18 时页面显示「更新于 21:26」；断网一轮后仍显示当前时间、`S.stale` 未渲染，无「缓存/可能过期」提示。
6. **对话重试/长按菜单没做**：错误块无重试按钮；用户消息无长按复制/引用/重发/删本地（Sprint 1 遗留 A3）。
7. **文件选择器 accept 不含 PDF/zip/doc**（`index.html:140`）；`addFile` 本身能处理任意文件。
8. **分块上传无超时**：`putUploadChunk` 的 fetch 无 AbortController/超时，一块挂住 → 永远「上传中」；`uploadChunks` 串行无块级重试。
9. **大文件慢**：8 MB 经公网隧道实测 174 s（≈48 KB/s）；30 MB 理论 ~10 分钟，前端保存超时 300 s；出件箱/上传都有 30 MB 上限，慢隧道下体验差（后台/断点续传未做）。
10. **旧壳残留**：`NotifListenerService`（若曾授权，仍在收所有通知写 Inbox，新 UI 不读）、`MANAGE_EXTERNAL_STORAGE`、旧 llama.cpp 库（`libggml-vulkan` 50.95 MB 等仍在，启动时 `LocalMobi.startAsync` 仍会加载）；versionCode 仍 82（UI build 已是 12-19.1）。
11. **其他小项**：主题仅 light/dark（无跟随系统/字号）；任务未读只显示前 6 条、会话列表只取 40 条且无搜索；`pc-brief.js` 的 `S.stale` 未使用；`pc-files.js` 保存状态未即时 `saveCache()`；A5 懒加载未做（8 script + 6 css 一次加载）。
12. **本文与 README 的差异**：`README.md` 第 2/3 节仍写 llama.cpp 18102、27 工具等（历史）；当前以本文为准：Strata、28 工具、MCP HTTP 侧车、新 App 壳。

---

## 10. 文件速查

| 内容 | 路径 |
|---|---|
| 手机前端源 | `<WB_ROOT>\_phone_pull\ui_new_ui\`（index.html / pc-core.js / pc-chat.js / pc-image.js / pc-tasks.js / pc-brief.js / pc-files.js / 6 CSS / marked / purify） |
| 当前 APK | `_phone_pull\wb_files13_signed.apk` |
| 解包/回编工作区 | `_phone_pull\wb_dec2\`（smali、AndroidManifest、assets） |
| 手机代理/原生 Java 源 | `_phone_pull\jadx_now\sources\com\local\workbench\`（PcShell/PcChat/PcTasks 等）、`_phone_pull\outbox_build\com\local\workbench\PcOutbox.java`、`_phone_pull\asr_voice\src\...\PcVoiceAsr.java` |
| 后端主服务 | `wb_api.py`；`tasks.py`、`resmon.py`、`sessions.py`、`phone_outbox.py`、`pi_engine.py`、`agent.py`、`tools.py`、`wb_mcp_server.py`、`wb_mcp_http.py`、`wb_pubproxy.py`、`caps.py`、`witness.py` |
| 配置 | `config.json`（服务/链接/模型/模式/agent） |
| 运行态 | `state\`、`logs\`、`<SANDBOX>\` |
| 架构图 | `docs\architecture-20261220.png` / `.svg` |
| 审查/优化文档 | `docs\APP-AUDIT-20261220.md`、`APP-OPTIMIZATION-PLAN-20261219.md`、`SPRINT1-APP-OPTIMIZATION-20261219.md`、`STAGE2-UI-SYNC-20261218.md` |
| 图生成脚本 | `<TMP_DIR>\gen_arch_svg.py`、`<TMP_DIR>\render_arch_png.mjs` |

---

## 附录 A：手机 `/api/pc/*` → PC 端点映射（44 条，按域）

> 手机侧由 `LocalServer.smali` 分发到 `PcShell`/`PcChat`/`PcOutbox`；下表是常用映射（据 `PcShell.java`/`PcChat.java`/`PcOutbox.java`）。

| 手机侧（LocalServer 8790） | PC 侧（wb_api 8210） | 说明 |
|---|---|---|
| `/api/pc/handshake` | `GET /api/caps?lite=1` + `GET /api/status` | 握手、候选 base 测速 |
| `/api/pc/config` | 手机本地 vault `.pc-bridge.md` | `configGet/configPost`，不经过 PC |
| `/api/pc/session` | `POST /api/sessions` | 新会话 |
| `/api/pc/session/last`、`/api/pc/session/get?id=`、`/api/pc/session/delete`、`/api/pc/sessions` | `GET /api/sessions/last`、`GET /api/sessions/{id}`、`DELETE /api/sessions/{id}`、`GET /api/sessions` | 会话恢复/打开/删除/列表 |
| `/api/pc/chat` | `POST /api/agent/stream`（文本）或 `POST /api/chat/stream`（带图） | 对话 SSE |
| `/api/pc/cancel` | `POST /api/agent/cancel` | 停止 |
| `/api/pc/agent/job`、`pending`、`approve`、`unread` | `GET /api/agent/job`、`GET /api/agent/pending`、`POST /api/agent/approve`、`GET /api/agent/unread` | 续跑/审批/未读 |
| `/api/pc/tasks`、`task?id=`、`tasks/abort`、`task/delete` | `GET /api/tasks`、`GET /api/tasks/{id}`、`POST /api/tasks/{id}/abort`、`DELETE /api/tasks/{id}` | 任务列表/详情/中止/删除 |
| `/api/pc/sync/tasks`、`sync/unread`、`sync/brief`、`sync/live` | `GET /api/tasks?ver=`、`GET /api/agent/unread?ver=`、`GET /api/brief?ver=`、`GET /api/resource/live` | 增量同步（`PcOutbox` 透传 query） |
| `/api/pc/resource`、`status` | `GET /api/resource`、`GET /api/status` | 兼容/状态 |
| `/api/pc/mode`、`models`、`models/switch` | `GET/POST /api/mode`、`GET /api/models`、`POST /api/models/switch` | 模式/模型 |
| `/api/pc/image`、`job?id=`、`job/image`、`images`、`golden`、`favorites`、`job/like`、`prompt/assist` | `POST /api/image`、`GET /api/job/{id}`、`GET /api/job/{id}/image`、`GET /api/images`、`GET /api/golden`、`GET /api/favorites`、`POST /api/job/{id}/like`、`POST /api/prompt/assist` | 生图/图库/收藏/提示词助手 |
| `/api/pc/upload/init`、`upload/chunk`、`upload/complete`、`upload/status`、`upload/list` | `/api/upload/*` 同名 | 分块上传 |
| `/api/pc/outbox`、`outbox/file`、`outbox/save` | `GET /api/outbox?since=`、`GET /api/outbox/file/{id}`；`save` 原生保存 | 出件箱 |
| `/api/pc/save-image` | 手机原生（无 PC） | dataURL → 相册 |
| 手机本地 `/api/notify`、`/api/keepalive` | —（不经 PC） | 由 LocalServer 本地处理：原生通知 / 保活 |

## 附录 B：证据与复现

- **活体实测**（2026-12-20 21:45）：`GET http://127.0.0.1:8210/api/health`（`service=wb_api`, `version=1.1.0`, `protocol=agent-1.2`, `links.tailnet/public`）、`/api/status`（`runtime.model_name=trunk40-UD-IQ4_XS`, `n_ctx=131072`, `vision=true`, `mode=text`）、`/api/models`（`strata-qwen4`、`moss-image`）、`/api/mode`（`comfy_up=false`, `llm_up=true`, queue 322/302/12/8, GPU 7535/8188 MB）、`/api/tasks?limit=1`（counts 同上）。
- **进程/端口**：`Get-NetTCPConnection -State Listen` → 127.0.0.1:8210/8219/18102/18210/18211/18212；100.64.0.1:8210（tailscaled）；`strata`、`strata-vision` 进程运行。
- **手机侧**：APK sha256 与 assets/ui 16 文件逐字节一致（本次核对）；Sprint 1 无头回归重跑 **23/0，exit 0**；旧真机记录见 `SPRINT1-APP-OPTIMIZATION-20261219.md`、`STAGE2-UI-SYNC-20261218.md`、`SEND-TO-PHONE-INAPP-20261218.md`。
- **代码证据**：`wb_api.py` 路由注册、`tasks.py` 队列常量（RETRY_MAX=1、RESOURCE_WAIT_SEC=25、RESOURCE_WAIT_MAX=10、IDEM_TTL=900、MAX_KEEP=400）、`phone_outbox.py`（MAX_MB=30、KEEP_DAYS=14、KEEP_MAX=200、IMG_INLINE_MB=10）、`tools.TOOLS` 运行时 `len=28`、`wb_mcp_server.py` 只读白名单 19、`pi_engine.py` 的 Pi 命令与超时、`wb_files13` 的 `AndroidManifest.xml`/`LocalServer.smali`。
- **未验证**：手机未连接（adb 无设备）→ 本轮没有新的真机 UI/语音/分享验证；所有手机侧行为结论来自源码/APK 与历史真机记录。手机若需复验，先插线/开无线调试。
