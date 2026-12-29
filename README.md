# WB Workbench — 私人工作台（手机端 + PC 端）

> 一个「随身手机壳 + 本地算力」的个人 AI 工作台：
> **手机 App** 负责输入 / 展示 / 离线 ASR / 本地缓存与通知，**PC 端 `wb_api`** 负责会话、Agent 编排、工具执行、生图与任务队列。
> 本仓库是从作者自用环境整理出来的**脱敏发布版**：所有令牌、IP、域名、账号、本机路径都已替换为占位符，个人数据（会话/持仓/日志/模型/安装包）一律未包含。

```
手机 App (com.local.workbench 0.0.13 / vc94, WebView + Java 壳)
   │  底部 5 栏：对话 | 生图 | 任务 | 资料（简报/文件/分享） | 电脑
   │  内嵌 LocalServer 127.0.0.1:8790  →  代理 /api/pc/*，注入 X-WB-Token
   │  主入口 https://example.com（Cloudflare 边缘，443）  备用 https://backup.example.com
   │  E2E 闸门 https://gate.example.com（只放行 /e2e 与 /e2e/pub）
   ▼
Cloudflare 边缘  ── WAF / Always-HTTPS / 限流 / 缓存  ──  tunnel（cloudflared，出站长连）
   │
   ├─→ 本机 PC  wb_api.py  (aiohttp, 127.0.0.1:8210)      ← 本仓库 server/
   │      ├─ 会话 / SSE 流式对话 / 任务队列 / 生图 / 上传出件 / 分享 / 同步
   │      ├─ Agent 编排  pi_engine.py → Pi CLI（或回退 agent.py）
   │      ├─ 工具与闸门  wb_mcp_server.py / wb_mcp_http.py（MCP，18210 / 18211 / 18212）
   │      └─ 模型后端    文本: OpenAI 兼容服务 (llama.cpp / Strata, 默认 127.0.0.1:18102)
   │                     图像: ComfyUI (默认 127.0.0.1:8192)
   │   wb_pubproxy.py  127.0.0.1:8219  ← 公网落点：强制 X-WB-Origin: public（只读工具集）
   │
   └─→ 外部 VPS（洛杉矶）：存活探针 + 微信告警 / 备用隧道入口 backup.example.com /
         断机只读快照站 snap.example.com（PC 推送的 /status 静态页）+ 公网端口（仅 SSH 与代理）
```

**四端分工**（详见 `docs/FOUR-TIER-20261228.md`）：PC = 唯一数据源与算力；域名 / Cloudflare = 唯一公网入口与边缘防护；VPS = 存活真相源 + 备用通道 + 断机快照；手机 = 唯一随身客户端。铁律：同一事实只有一个源头（数据在 PC、入口在 DNS、存活由 VPS 判定）。

## 目录

| 路径 | 内容 |
|---|---|
| `server/` | PC 端 Python 服务与工具：`wb_api.py`（HTTP/SSE 主服务）、`agent.py`、`pi_engine.py`、`tools.py`、`tasks.py`、`jobstore.py`、`context_*.py`、`memory_*.py`、`rag_index.py`、`phone_outbox.py`、`device_auth.py`、`wb_pubproxy.py`（公网只读落点）、`wb_share.py`（`/f` 文件分享）、`wb_status_page.py`（`/status` 无 token 状态页）、`wb_e2e.py`（手机↔PC 应用层 E2E：`/e2e` 密文信封 + `/e2e/pub` 公钥）、`setup_cf_tunnel.py` … 以及 `_test_*.py` / `tests/` 回归套件 |
| `server/config.example.json` | 配置模板（复制为 `config.json` 后改 `auth.token`、模型地址等） |
| `server/config/context.yaml` | 上下文拼装（四区 + 护栏 + 真值门）的阈值配置 |
| `app/ui/` | 手机 WebView 前端的**真实源码**（vc94 五栏版，含「电脑」页的 VPS 外部探针）：`index.html` + `pc-core/pc-nav/pc-chat/pc-tasks/pc-image/pc-brief/pc-files/pc-share/pc-computer/pc-monitor` 的 js/css |
| `app/android-src/` | Android 壳 `com.local.workbench` 的 Java 参考实现（由已构建 APK 用 jadx 反编译得到，仅供阅读/移植，非原始工程） |
| `app/android-additions/` | 后期手写的原生模块源码：通知轮询、出件箱、语音 ASR、分享收件等 |
| `app/build/` | 用 apktool 打补丁重建 APK 的脚本（改 smali / 替换 assets/ui / 合并 dex / 签名） |
| `docs/` | 架构文档：`ARCHITECTURE-20261220.md`（总览）、`PI-ARCHITECTURE-20261222.md`（Agent 编排）、`context_architecture_v1.md`（上下文四区）、`FOUR-TIER-20261228.md`（四端分工与联动）、`SITE-FEATURES-20261228.md`（`/status` + `/f` 站点）、`PHONE-UI-REDESIGN-20261229.md`（手机 UI vc91 契约）、`SECURITY-APK-20261228.md`（APK 去 token + 禁明文）、`DOMAIN-EDGE-20261228.md`（域名驱动/边缘优化落地记录）、`E2E-LINK-20261229.md`（应用层 E2E 契约与落地）、`E2E-GATE-20261229.md`（gate 子域闸门 + CF 规则）、`E2E-NETSEC-20261229.md`（传输层加固与端口收口） |

## 快速开始（PC 端）

环境：Windows + Python 3.10+（Linux/macOS 也可，脚本里的 `.cmd` 需自行改写）。

```bash
cd server
python -m pip install -r requirements.txt
copy config.example.json config.json      # Linux/macOS: cp
# 编辑 config.json：auth.token 留空则首次启动自动生成并写回；llm.base / comfy.base 按你的服务地址改
python wb_api.py                           # 监听 127.0.0.1:8210
```

启动后：

- 健康检查：`GET http://127.0.0.1:8210/api/health?lite=1`
- 手机切换页：`http://127.0.0.1:8210/ui/mode?token=<你的令牌>`
- 默认对话后端走 `agent.engine = "pi"`（Pi CLI）；没有 Pi 时把 `agent.engine` 改成别的值会回退到仓库内的 `agent.py` 编排实现。

### 外部组件（都不在本仓库里，按需自备）

| 组件 | 作用 | 配置键 |
|---|---|---|
| 文本模型服务：OpenAI 兼容接口（llama-server / Strata 等） | 对话与工具调用 | `config.json → llm.base`（默认 `http://127.0.0.1:18102`） |
| ComfyUI 实例 | 生图（默认工作流 `workflows/moss_txt2img.json`，自备） | `config.json → comfy.base` |
| Pi CLI（coding agent） | Agent 执行层 | `config.json → agent.engine`，`pi_engine.py` 内的 CLI 路径占位符 `<PI_CLI_DIR>` |
| ONNX 嵌入模型 | 记忆/知识库向量检索 | `server/fetch_embed_onnx.py`、`fetch_embed_model.py` 可下载，放 `server/models/` |
| `tf_dca` 上下文包（可选） | `context_regions.py` / `truth_gate.py` 是它的 facade，用 `WB_TF_DCA_DIR` 指向你的副本；缺省时 fail-open 退回内置简洁块 | 环境变量 `WB_TF_DCA_DIR` |
| Tailscale（或任意隧道） | 手机跨网访问 PC | `config.json → links.tailnet / links.public` |
| Cloudflare Tunnel（`cloudflared`） | 公网入口：`example.com` → `127.0.0.1:8219`（只读落点） | `setup_cf_tunnel.py`、`config.json → links.public` |

## 公网上有什么（只读、无 token 可访问）

| 路径 | 作用 |
|---|---|
| `GET /api/health` | 存活（只含 `ok`/版本/links，不含内部状态） |
| `GET /status` + `/status.json` | 自包含中文状态页（GPU/显存/队列/链路/外部探针），10 秒轮询，`no-store` + CSP + `noindex` |
| `GET /f/<id>` | 一次性/限次文件分享链接（`wb_share.py`，可吊销、过期、限下载次数） |
| `snap.example.com/<slug>/` | VPS 上的断机只读快照（PC 定时推送，PC 关机也能看） |
| `GET /e2e/pub`（`gate.example.com`） | 服务端 E2E 公钥 + 指纹（TOFU 用）；闸门子域只放行这两个 E2E 路径 |
| `POST /e2e`（`gate.example.com`） | 手机→PC 应用层加密信封（P-256 ECDH → AES-256-GCM），服务端验签后才按设备身份放行写操作 |
| 其余 `/api/*` | 一律要 `X-WB-Token`，且经公网落点时被强制成只读身份（未签名的写入一律 `403 E_READONLY`） |

## 安全模型（三道闸门 + 边缘）

1. **鉴权**：所有接口要求 `X-WB-Token`（`config.json → auth.token`）；公网入口额外带 `X-WB-Origin: public`，服务端据此**强制只读**（工具集裁剪、禁写、禁执行）。公网落点 `wb_pubproxy.py` 会先删掉客户端自带的 `X-WB-Origin` 再统一写入 `public`，外部无法伪造更高身份。手机上另有一套「已配对设备签名」的 owner 写通道（`device_auth.py`）。
2. **审批**：写操作与命令执行走「暂存 → 人工确认 → 生效」，`estop.py` 提供一键急停；`effect_ledger.py` 记录每个副作用。
3. **沙箱与真值门**：`tools.py` 的路径白名单/禁区校验（`sandbox_tools.py`）、`truth_check.py` / `truth_gate.py` 拦截无证据断言；`memory_contract.py`、`handoff_store.py` 负责记忆与交接的结构化落盘。
4. **边缘**：Cloudflare 侧 Always-Use-HTTPS + HSTS、WAF 拦截未授权 `/api/*`、限流、TLS 最低 1.2；APK 侧已移除内嵌 token、禁止明文流量（仅 `127.0.0.1` 例外）。
5. **应用层 E2E**（`wb_e2e.py`）：手机与 PC 之间另有一层与传输无关的加密 —— P-256 ECDH + HKDF-SHA256 + AES-256-GCM + ECDSA 设备签名，Cloudflare 只看到 `/e2e` 密文信封；首次连接 TOFU pin 服务端指纹，设备 enroll 需已配对设备的 secret 做 HMAC，未配对一律 `403`；按 IP 限流。

## 关于脱敏（读之前请知道）

- 本仓库**不含**：`state/`、`logs/`、`models/`、`_phone_pull/`（APK 与解包产物）、真实 `config.json`、各类令牌文件、会话记录、持仓/财务数据、个人截图。
- 文本里出现的 `<WB_ROOT>`、`<SANDBOX>`、`<LLM_MODELS>`、`<KB_DIR>`、`<PYTHON_DIR>`、`<TOOLS_DIR>`、`<ANDROID_SDK>`、`<PI_CLI_DIR>`、`<PLUGINS>`、`<STRATA_DIR>` 等是**本机路径占位符**，按你自己的目录替换。
- IP / 域名已换成占位值：`100.64.0.1`（tailnet）、`203.0.113.10`、`*.example.com`（含 `gate.` / `backup.` / `snap.`）、`198.51.100.7`、`<TUNNEL_ID>`、`<VPS_HOST>`、`<VPS_PROVIDER>`、`<CF_ACCOUNT_ID>`、`<CF_RULE_ID>`、`<E2E_FP>`、`dev-<DEVICE_ID>`。
- 手机端不再内嵌令牌（vc91 起）：令牌来自 vault 里的 `.pc-bridge.md`（或 `/sdcard/Documents/DSH-Notes/.pc-bridge.md`），缺失时 App 明确报「未配置」而不是回退默认值；发布版里的令牌一律写作 `<WB_TOKEN>`。
- `app/android-src` 是反编译产物，变量名/内联常量不代表原始代码风格；要改 App 建议以 `app/ui/` + `app/android-additions/` 为准，再按 `app/build/` 的脚本方式重打包（需要自备基座 APK 与签名）。

## 测试

```bash
cd server
python _regress_all.py            # 全量回归总闸（部分套件需要活服务/模型，会自动 SKIP）
python _test_orch_v2.py           # 单套离线自检
python -m pytest tests/ -q        # phase1 可靠性单测
```

## License

MIT — 见 `LICENSE`。
