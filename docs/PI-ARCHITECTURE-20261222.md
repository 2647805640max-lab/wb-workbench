# Pi 工作架构 · 全局梳理（2026-12-22 21:40 实测）

> **一句话**：Pi 是一台「前台只管接话、后台四层分工」的机器——wb_api 当调度台，pi_engine 当司机，Pi CLI + MCP 当手脚，四区记忆 + 真值门当账本；本轮把账本从「只有读、没人写」补成了「有契约的写入口」，并第一次量出了「答案到底来自哪个区」。
>
> 全文数字均来自今日活体读数（`/api/health`、`state/context/snapshot.json`、`metrics.jsonl`、`attribution_report.json`、`rag_index.info()`、`tool_catalog.json`、回归 manifest），未估算。

---

## 0. 全局拓扑（实读，2026-12-22 21:40）

```
 入口层         微信 DM(Hermes)      手机 App(com.local.workbench)      定时任务(9 cron)     公网只读(8443)
                      │                        │  Tailscale 100.64.0.1:8210   │                    │
                      │                        │  公网→VPS Caddy→隧道→8219      │                    │
                      ▼                        ▼                                ▼                    ▼
 调度层    ┌───────────────────────────  wb_api.py  127.0.0.1:8210  (v1.1.0 / agent-1.2)  ─────────────┐
           │  会话 · SSE 流 · 任务队列 · 模式切换(text/image) · 审批闸门 · 出件 · 监控指标             │
           └───────────────┬───────────────────────────────────────────────────────────┬───────────────┘
                           │ 每请求一次 turn 装配                                     │ 工具调用
                           ▼                                                           ▼
 上下文层   ContextManager.build_turn()                            MCP HTTP 侧车  18210 全量 / 18211 只读 / 18212 沙箱
           ├ 四区常驻 build_resident()  (自我/画像/工作区/知识库)        │ 读 X-WB-Context-Run → context_guard
           ├ 召回 recall_candidates()   (kb+invest+qa / memcore / handoff)│ 单次>6000tok / 单轮>24000tok → 外置
           ├ 真值门 truth_gate (9 态)                                   ▼
           ├ 打分六因子 → 分桶 (L3 硬预算 8000×stage)            28 个工具 (wb-tools / wb-coding)
           └ 工具路由 tool_router (6 基础 + 0–6 任务)            低19 / 中7 / 高2
                           │                                                           │
                           ▼                                                           ▼
 执行层     pi_engine.run_pi_stream()  →  Pi CLI (每轮临时 agent-dir + per-run mcp.json exposure)
                           │                                                           │
                           ├───────────────────────────────────────────────────────────┘
                           ▼
 模型层     Strata 127.0.0.1:18102 (Qwen4-35B-A3B UD-IQ4_XS, n_ctx 131072)  ←当前文本
            ComfyUI 127.0.0.1:8192 (MOSS-Image, 按需切换)      代理 sing-box 127.0.0.1:7890     外部: MiMo omni
                           │
                           ▼
 数据层     state/ 1.4G  →  rag 1.1G (kb/invest/qa/handoff/prompts) · tasks.db 8.4M · metrics.db 5.5M
            sessions 92 个会话 · manifest 90 份回归报告 · context 1.8M (metrics/gate/guard/eval)
            外部只读：~/.dsh/memcore/memcore.jsonl 1798 条 · <KB_DIR> · investment-os
                           │
                           ▼
 验收层     _regress_all 45 套(30 OK / 15 活体未跑) · _test_context_v1 119/0 · _test_memory_contract 33/0
            attribution 10 题(8 留出) · memory_contract health 四区全绿
```

**进程现状**：`wb_api` PID 151828（8210）｜`wb_pubproxy` 162368（8219）｜Strata 182004（18102）｜MCP 171124/81796/122584（18210/18211/18212）｜代理 87380（7890）｜ComfyUI 8192 **未监听（按需）**。`/api/health`：tailnet ✓ public ✓。

---

## 1. 一次请求的完整生命周期（代码路径 + 实测）

| # | 位置 | 动作 | 实测数字 |
|---|---|---|---|
| 1 | 手机/微信 | 进入 `POST /api/agent/stream`（带图走 `/api/chat/stream`） | — |
| 2 | `wb_api._run_agent_job` | 建 job → 加锁（同会话 409 E_BUSY）→ 调 `_prep_rotation` | — |
| 3 | `context_manager.build_turn`（线程池） | 四区常驻 → 召回 → 真值门 → 打分 → L3 拼装 → 工具路由 | **build p50 1077 ms / p95 7597 / max 29162** |
| 4 | 同上 | 阈值：65.5k soft_fold(L3×.75) · 81.9k soft_compress(×.5) · 94.2k 结构化轮换 · 111k pi 兜底 | 152 轮分布 none 138 / soft_fold 5 / soft_compress 5 / **hard 4** |
| 5 | `pi_engine._prepare_run_agent_dir` | 临时 agent-dir：改 mcp.json 的 exposure（基础+选中 direct，其余 deferred）+ `X-WB-Context-Run` 头 | — |
| 6 | Pi CLI 子进程 | `--mode json -p --no-builtin-tools`，`--session-dir` 指回共享 sessions | — |
| 7 | MCP HTTP 中间件 | contextvar 带 run_id → 每次工具返回过 `context_guard` | **675 次调用：单次超限 143、外置 171、单轮触顶 28** |
| 8 | 护栏 | raw 1,312,217 tok → 实际交付 687,299 tok（**省 47.7%**） | max 单轮工具 24,250 tok |
| 9 | 收束 | 达 94.2k → `handoff_store.build_from_messages`（7 槽位合并重写）→ 换 `-rN` 会话 | 4 次轮换，约束丢失 0，summary 均 744 字 |
| 10 | done | 写 `metrics.jsonl` / `snapshot.json`，落 sessions meta | 164 条 turn_done |
| 11 | 记忆写 | 全程唯一入口 `memory_contract.write(kind)` | 近 24h 写入 10 条、被拒见 fail 台账 |
| 12 | 归因 | `attribution.py` 判「这题答案哪来的」 | 常驻 5 / 召回 1 / 自取 4 |

**上下文水位**：peak 105,208 tok（160 轮已用完 window 的 80%），avg 11,626；L2 工具 schema 平均 **947 tok**（改造前全量 ≈ 4400），这是 128k 窗口还能撑住的主因。

---

## 2. 分层职责与模块账本

| 层 | 文件 | 行数 | 一句话职责 |
|---|---|---|---|
| 调度 | `wb_api.py` | 7574 | 56 条路由 / SSE / 任务队列 / 审批 / 出件 / 模式切换 |
| 调度·执行 | `pi_engine.py` | 978 | 起 Pi 子进程、per-run 配置、崩溃条件重试、done 回填 |
| 上下文·总管 | `context_manager.py` | 566 | token 账本、阈值、打分、分桶、L3 预算 |
| 上下文·四区 | `context_regions.py` | 740 | 常驻块 + 候选召回 + prewarm |
| 上下文·真值 | `truth_gate.py` | 363 | 9 态判定 / 缓存 / 超时降级 / gate 日志 |
| 上下文·路由 | `tool_router.py` | 397 | 28 工具目录 → 索引行 + 关键词预路由 + per-run exposure |
| 上下文·护栏 | `context_guard.py` | 386 | 单次/单轮 token 上限 + 外置文件 + 跨 MCP 账本 |
| 记忆·接力 | `handoff_store.py` | 652 | 7 槽位结构化 handoff（不切字符串） |
| 记忆·契约 | `memory_contract.py` | 690 | 写入口 + 校验 + 体检 + 存量修复（kind: lesson/fact） |
| 验收·归因 | `attribution.py` | 308 | 离线注入判定 + 活体归因（四分桶） |
| 检索 | `rag_index.py` / `memory_store.py` | — | 五库混合检索；memcore 只读复用 DSH 1798 条 |

根目录共 **137 个 .py**：核心模块约 20 个，其余是 `_test_*`（60+）、`_bench_*`、一次性脚本——见 §6 缺口。

---

## 3. 记忆四区：读写能力现状

| 区 | 写入通道 | 今测状态 | 证据 |
|---|---|---|---|
| 自我认知 | **只读（显式声明 writable=false）** | 标签修正：Windows 11（build 26300）、来源 `127.0.0.1:18102 /props` | `memory_contract.health()` |
| 用户画像 | holdings.json（`write_holdings` 工具 + 截图导入） | 92,655.28 元，0.1 天；`answer_total` 口径一致 | 同上 |
| 工作区 | `memory_contract.write("lesson"/"fact")` → lessons.jsonl | 3 条教训（探针自清），常驻段 690→590 字 | 同上 |
| 知识库 | 文档落盘 → `rag_index.build`（**手动**） | kb 1402/108738 · invest 583/10029 · qa 145/952；昨 20:31 重建 | `rag_index.info` |

**写入契约（主干三，昨落地）**：一个入口 `write()`，不合格**抛 `MemoryContractError` + 落 fail 台账**（不再静默）；`health()` 四区逐项判绿/红；`repair()` 把存量脏记录挪 `*.quarantine.jsonl`（不删留证）。handoff 已接闸门：脏槽位进 `handoff_rejected.jsonl`，最新一份拦下 6 条（崩溃文本/抓取碎片/裸数字）。

---

## 4. 归因评测（主干二，昨接上）

- 评测集 `state/context/eval_set.jsonl` **10 题，8 题留出**（飘渺录、知识库、ComfyUI 等非调试项目）；harness `attribution.py` 分 `offline`（不联网看注入）与 `live`（真跑 API 抓答案+工具清单）。
- 结果（21:13 定稿）：**常驻区 5 / 召回区 1 / 模型自取 4，未答出 0**；留出集 8 题 = 常驻 3 · 召回 1 · 自取 4。
- 离线口径：常驻命中 5/10、被注入 6/10、候选均 2.8 条、build 均 12.3s（冷缓存）。
- 成本对照：常驻命中题 18–79s（1–6 次工具）；**自取题 120–206s、6–21 次工具**——q1/q2/q3 三题同一病根：8443、18210、`/api/brief` 只活在代码里，四区没有。
- 修正两处测量错误：q5 证据串「35%」≠ 常驻渲染「黄金占比上限%=35」；q3 的 `/api/brief` 与工作台壳 `resource.brief` 两个都算对。

---

## 5. 质量闸门与定时

**回归**：`_regress_all.py` 45 套 → 30 OK / 0 fail / **15 套活体未跑**（需 `--live`）。昨新增 `_test_memory_contract.py` 33/0 已登记；`_test_context_v1.py` 119/0 仍绿。manifest 累计 90 份（`state/manifest/`）。

**Hermes cron（9 个，7 启用）**：<VPS_PROVIDER> 工单(20m) · VPS 解封探测(30m) · 外文翻译队列(20m) · 因子体检(工作日 18:45) · <VPS_PROVIDER> 带宽(2h) · 每日新闻详读(09:30) · GitHub 日榜(09:25)；暂停：福柯 OCR、本地日志审计。

**Windows 计划任务**：`wb_api_guard`、`wb_mcp_guard`、`hermes_guard`、`wb_tunnel`、`wb_night_batch_20261211`、`pipeline`（全部 Ready）。

---

## 6. 缺口清单（只列有证据的）

| # | 缺口 | 证据 | 归哪根主干 |
|---|---|---|---|
| 1 | 召回区几乎不工作：10 题只 1 题走召回；Q1/Q2/Q3 只能现场翻文件 | 自取 4 题，120–206s、6–21 次工具 | 一（证据名册 + 召回排序/区权重） |
| 2 | 真值门零区分度：650/650 全 U_UNCOVERED，u_rate=1.0 | `snapshot.gate`；claims 仅 7 条、rules 43 天未变 | 一（覆盖扩张 + 阈值自标定） |
| 3 | 知识库**没有写后重建路径**：wb_api 无 KB rebuild 路由，只有手动脚本；参数错一次索引涨到 3.16GB | grep 无命中；`rag_index.info` 的 exclude 靠旧 db meta | 三（写入契约要管「写→索引」闭环） |
| 4 | memcore 只读且拷贝旧：用户画像源停在 12-05（含 <PHOTOS>、主力 DSH 旧事实），1798 条无写入口 | `memory_store.py` 只读；memcore mtime | 三（事实账本 `fact` kind 已有校验器，未接数据源） |
| 5 | 轮内护栏压力大：675 次调用里 143 次（21%）单次超限、171 次外置 | `snapshot.guard` | 一（阈值应取运行时 p50/p95 自标定） |
| 6 | 构建时延尾部：p95 7.6s、max 29.2s（评测冷态均 12.3s） | `snapshot.prompt_build` | 一（预热 + 缓存，3s 超时线本身也要重标） |
| 7 | 15 套活体回归未跑；根目录 137 个 .py 混杂（60+ 测试/基准） | manifest 45 行；`ls *.py` | 三（先归档再打分，不动逻辑） |
| 8 | 自我认知只读是设计，但「设备/配置类事实」无写入口 → 只能改代码（本次 Win10→Win11 即是） | `context_regions._os_label` | 三（用 `fact` kind 分区分权，不新开通道） |

**不在本次范围**：投资总仓闸门仍红（券商快照 14 天、银行理财 18 天未更新）——数据侧待办。

---

## 7. 下一步（按三根主干排序，不做逐点补丁）

1. **主干一 · 证据名册**：把所有「四区答不了的硬事实」（端口 8443/18210、`/api/brief`、n_ctx 131072、QIS 必传 v2、降龙 2D…）注册成唯一事实表，召回打分加区权重，kb 降权；阈值一律取运行时 p50/p95（build 29.2s、单次 6000 tok 都重标）。
2. **主干二 · 归因扩样**：留出集 8 → 30 题，把「自取题耗时/工具数」当成本指标，召回命中率做成门（低于阈值显红），不再靠人手看报告。
3. **主干三 · 写入闭环**：`memory_contract` 补「写知识 → 触发索引重建」路径（现在缺）；把 memcore 旧事实按 `fact` kind 纳管；清理根目录脚本目录。

---

## 8. 复跑命令

```bash
cd ~/projects/wb_pcapi
<PYTHON_DIR>/python.exe memory_contract.py health     # 四区体检（rc=0 全绿）
<PYTHON_DIR>/python.exe context_metrics.py snapshot   # 水位/护栏/路由聚合
<PYTHON_DIR>/python.exe attribution.py live --ids q1,q2,q3,q4 --timeout 240
<PYTHON_DIR>/python.exe _regress_all.py --offline     # 45 套离线
<PYTHON_DIR>/python.exe _test_context_v1.py           # 119 断言
<PYTHON_DIR>/python.exe _test_memory_contract.py      # 33 断言
```
