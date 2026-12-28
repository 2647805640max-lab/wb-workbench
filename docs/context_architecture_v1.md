# pi 动态上下文拼接 · 架构与落地 v1.0

> 2026-12-21 · 依据《pi 动态上下文拼接方案包 v1.0》与《pi 动态上下文拼接 · 架构与原理》(2026-12-21 实读+实测) 改造 wb_pcapi。
> 本文件是**落地版**：方案里的每一条都能指到代码/配置/测试；实测数字和未做项在 §12/§13 明说。
> **2026-12-21 23:00 启用审计更新**：truth gate 已 shadow→active；soft_fold/soft_compress 真收紧 L3 预算（×.75/×.5）；取消 `--tools` mcp 名单（它会过滤 MCP 注册表、弄瞎 tool_search）→ 只靠 per-run mcp.json exposure。详见 [CONTEXT-V1-ENABLEMENT-AUDIT-20261221.md](CONTEXT-V1-ENABLEMENT-AUDIT-20261221.md)。

## 0. 一句话与边界

**四大长期记忆区常驻索引与约束，聊天区只留工作记忆；每轮 RAG 召回 → 维特根斯坦式真值门控决定接入形式；工具目录进自我认知区，任务确定后动态加载 schema；统一 ContextManager 管预算、轮内护栏、压缩兜底；结构化 handoff 替代字符切片；truth gate 先 shadow 校准再硬门控。**

原有链路的 5 个病根（来自架构图，仍作基线）：
1. `_rule_handoff` 的 `text[:limit]` 字符切片会切掉关键数字/表格/括号；
2. `_prep_rotation` 的 48k 硬轮换与 pi 内置 compaction 是**两个互不知情的预算管家**；
3. 轮前检查看不到**轮内**工具风暴（单轮工具增量可冲顶）；
4. 28 个工具全量 schema 每轮常驻 ≈ 4.4k tokens；
5. 原始消息 + 规则摘要 + 模型摘要三重上下文并存。

v1.0 不改 pi 的 agent 循环（循环仍由 pi 负责），只在 **pi 外层的上下文装配 + MCP 工具返回** 两处动刀。

---

## 1. 模块地图（新增/改造）

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `config/context.yaml` | 所有阈值/预算/权重/开关（可改可回退，**不含不可变常量**） | — |
| `context_config.py` | mtime 缓存加载 + 内置默认兜底 + `WB_CTX_*` env 覆盖 + `_load_error` 留痕 | `load()` |
| `schema/memory_item.json` | 记忆条目（四区/类型/日期/来源/权限/9 态真值/分数/指针） | — |
| `schema/handoff.json` | 结构化 handoff 槽位账本 | — |
| `schema/tool_catalog_item.json` | 工具目录条目（能力/标签/风险/权限/schema 指针） | — |
| `context_regions.py` | 四区**常驻**索引/约束/快照 + 本轮候选召回（RAG/memory/handoff） | `build_resident()` `recall_candidates()` `prewarm()` |
| `truth_gate.py` | 多态真值核验（9 态）+ shadow 日志 + 候选接入判定 + 超时/缓存 | `evaluate_expression()` `check_claims()` `annotate_candidates()` `log_gate()` |
| `picture_logic.py`（改） | **配平括号 tokenizer**；原子/复合命题；多态 `gate_status` | `evaluate()` `atom_eval_gate()` |
| `truth_check.py`（改） | 值层断言：`resolve_gate()` → T/F/X/S/U_* | `check_all_gate()` |
| `context_manager.py` | **统一 ContextManager**：token 账本、阈值、打分、分桶、L3 预算拼装 | `ContextManager.build_turn()` `assemble_l3()` `ledger()` `classify()` |
| `tool_router.py` | 工具目录（28 → 只索引）、关键词预路由、`--tools` 白名单、per-run mcp.json patch | `route()` `build_catalog()` `patch_mcp_config()` `catalog_lines()` |
| `context_guard.py` | **轮内护栏**：单次/单轮 token 上限、外置文件、强制收束、跨 MCP 进程账本 | `new_run()` `apply_guard()` `current_run()` `run_stats()` |
| `context_metrics.py` | 指标埋点 JSONL + 聚合快照 | `record()` `summarize()` `refresh()` |
| `handoff_store.py`（改） | 结构化槽位 handoff：抽取/合并/结构边界截断/JSON+MD/旧文本兼容 | `build_from_messages()` `make_doc()` `save()` `latest()` `recall()` `prune()` |
| `wb_api.py`（改） | `_prep_rotation` → 新管线；`_rule_handoff` 保留为 legacy 回退 | `_prep_rotation()` `_make_agent_stream()` `_on_startup()` |
| `pi_engine.py`（改） | 每轮临时 agent-dir + `--tools` + `--session-dir` + `X-WB-Context-Run`；done 带 guard/allow | `_prepare_run_agent_dir()` `_build_argv()` `run_pi_stream()` |
| `wb_mcp_http.py`（改） | 中间件把 `X-WB-Context-Run` 头塞进 contextvar | `_AuthMiddleware` |
| `wb_mcp_server.py` / `<SANDBOX>/server\wb_coding_mcp.py`（改） | 工具返回前过 `context_guard.apply_guard` | `_guard_text` / `_call_tool` |
| `bench/context_v1_bench.py` | 复测：真值解析、延迟、护栏节省、账本 | 产出 `bench/context_v1_bench_result.json` |
| `_test_context_v1.py` | 离线验收套件（112 条断言） | `python _test_context_v1.py` |
| `_bench_truth_recall.py`（已有） | 93 原子真值召回 benchmark（独立 GT） | 产出 `_bench_truth_recall_result.json` |

### 1.1 请求生命周期（代码路径）

```
用户输入 / 当前设备 / 当前日期
  │  wb_api._run_agent_job → _prep_rotation(sid, params, utext, public)
  ▼
context_manager.ContextManager.build_turn（在 asyncio.to_thread 里跑）
  1. context_regions.build_resident()   ← 四区常驻（自我认知在最前=稳定前缀）
  2. context_regions.recall_candidates() ← kb(+invest/qa) RAG + memory + handoff 目录（每源独立 try/超时）
  3. truth_gate.annotate_candidates()    ← 多态核验（shadow 只记录；写入 gate_shadow.jsonl）
  4. context_manager.score_candidate()   ← 六因子+冲突罚分 → 0..1；分桶
  5. ContextManager.assemble_l3()        ← 四区 caps + L3 硬预算；按分数淘汰
  6. tool_router.route()                 ← 基础常驻 + 0–6 个任务工具；active 写 per-run mcp.json exposure（direct/deferred）
  ▼
params["_handoff"] = L3 块 + （若硬线到）结构化 handoff + 前置任务接力
params["_tools_allow"] / ["_route"] / ["_run_id"]
  ▼
pi_engine.run_pi_stream(...)
  · 每轮临时 agent-dir（复制 auth/models/settings + 改写 mcp.json 头/exposure）
  · 不传 --tools（会过滤 MCP 注册表、弄瞎 tool_search）；只用 per-run mcp.json：基础+选中 direct、其余 deferred
  · --session-dir 指回共享 sessions（L4 不断）
  · 子进程 env WB_CONTEXT_RUN=<run_id>
  ▼
MCP HTTP 中间件读 X-WB-Context-Run → contextvar → 工具 handler
  · 每次工具返回：context_guard.apply_guard(run_id, tool, text)
  · 单次 > 6000 tok / 单轮累计 > 24000 tok → 外置 state/context/overflow/<run>/ + 摘要+路径+关键行；超满 → stub 强制收束
  ▼
收束：ctx ≥ hard_compress(94208) → 下一轮 _prep_rotation 结构化换段：
  handoff_store.build_from_messages(prev 合并重写) → JSON+MD → _pi_sid 换 -rN
  · pi 自带 compaction(111k) 仅作最后兜底
  ▼
done: run_id / guard / tools_allow → sessions meta；metrics turn_done
```

---

## 2. 四区 + 聊天区

| 区 | 常驻（v1.0 实现） | 数据来源 | region cap |
|---|---|---|---|
| 自我认知区 | 日期/时区、角色、设备/路径、本地模型/n_ctx、能力边界、**工具目录索引**、铁律 | `socket/platform`、`llama-server /props`(缓存60s)、`tool_router.catalog_lines()` | 2000 |
| 用户画像区 | 当前持仓快照（**同账户去重口径 = tools.t_read_holdings 的 answer_total**）+ 当前规则数值 + 风险提示 | `tools.t_read_holdings()`、`~/.dsh/finwatch/rules.json` | 2500 |
| 工作区 | 最新 handoff 槽位摘要 + 活跃任务 + 活跃失败教训 Top-N + 入口说明 | `handoff_store.latest()`、`tasks.listing()`、`state/context/lessons.jsonl` | 2500 |
| 知识库区 | kb/invest/qa 的 文件/块/构建时间、顶层主题域、检索入口、弱命题化策略 | `rag_index.info()`、KB 根目录顶层 | 1500 |
| 聊天区 | **不常驻**。L4 仍由 pi session 承载（最近历史）；handoff = 跨段账本 | pi session / sessions_store | L4 40000 |

- **敏感/公网**：`public=True`（readonly 公网入口）时 `workspace/user_profile` 整块不注入（sensitivity=private，`public_excludes_private`），知识库/自我认知照常；handoff 也不落盘。与旧行为（公网不召回私密 handoff）一致并强化。
- 用户画像的持仓快照**踩坑留档**：自己「每平台最新相加」=115,940 元；权威 `answer_total`=89,755 元（"支付宝"与"支付宝-基金黄金"是同账户新旧快照）。v1.0 直接复用 `tools.t_read_holdings()` 的分组口径并把 warning 写进常驻块。
- 每条常驻 item 带 `observed_at/source/version/truth_status/score/pointer/sensitivity/permissions`（schema/memory_item.json）。
- 活跃失败教训账本：`state/context/lessons.jsonl`（字段 text/trigger/fix/project/ts/pinned/pointer/status；**未建立时显示「暂无」**，不自动编造）。

## 3. 数据模型 / 日期 / 索引

- `schema/memory_item.json` 保留方案全部字段；`truth_status` 为 9 态枚举；`pointer` 带 file/line/entry_id/schema_ref。
- 日期：`observed_at`（召回 mtime/日期）、`valid_from/valid_to`、`ingested_at`、`version`、`source.hash`。
- 索引：复用现有 `rag_index`（向量/BM25 混合库 kb/invest/qa/handoff）、`memory_store`（memcore BM25）、`context_regions` 实体/主题由标签/路径体现；工具目录在 `state/context/tool_catalog.json`（schema 指针）。没有新建第二套向量库（避免造第二份真值）。
- 筛选：召回 → truth gate → 打分 → 分桶 → L3 预算。

## 4. 打分（§6）

`score = w_source·S + w_time·T + w_relevance·R + w_truth·V + w_user·P + w_usage·U − w_conflict·C`，clamp 0–1。

- S=source_weights[region]；T=0.5^(age_days/half_life[region])；R=log1p(raw)/log1p(120)（无 raw → 0.5）；V=truth_factors[truth_status]（T1 / U_UNCOVERED .8 / U_NOREF .6 / S .5 / U_STALE .4 / U_UNPARSED .9 / U_TIMEOUT .7 / F .15 / X .5）；P=pinned?1:.3；U=默认 .5（**使用反馈环未入库**，见 §13）；C=X 或 conflict→1。
- 分桶：≥.80 full_inject / ≥.55 summary_pointer / ≥.35 pointer_only / 否则 drop。`pinned` 直接 full_inject（不参与竞争）。
- 解释字段：`score_explain`（weights/factors/parts/bucket/age_days…）；注入行带 `区·真值态·分桶·s=…·日期·来源指针`，可 debug。
- shadow：`would_bucket` 单独记录，注入形式不强门控（全都以摘要+指针进）。

## 5. Truth Gate（§7）

### 5.1 9 态 ↔ 门控动作 ↔ 因子

| 状态 | 含义 | action | 因子 |
|---|---|---|---|
| T | 真 / 结构化核验通过 | full_ok | 1.0 |
| F | 否定 | demote_negated | .15 |
| X | 交叉冲突 | conflict_current_plus_flag | .5 |
| S | 源过期但一致 | mark_date_demote | .5 |
| U_NOREF | 无指称 / 指针不存在 | pointer_only | .6 |
| U_UNPARSED | 表达式解析失败 | original_with_flag | .9 |
| U_UNCOVERED | rules/claims 未覆盖（叙事默认） | summary_with_flag | .8 |
| U_STALE | 源过老但可追溯 | mark_date_demote | .4 |
| U_TIMEOUT | 判定超时 | original_with_flag（降级原文+未核验标记） | .7 |

- **解析修复**（P0）：`picture_logic._tokenize` 重写为配对括号扫描（`_find_match`），支持嵌套/半角/全角/引号/Unicode 名；`resolve()` 归一全半角括号/空白/间隔号；`atom_eval_gate()` 先判式子残缺（缺 `=`/括号不配对/多余记号）→ `U_UNPARSED`，不再漏 token 后返回 T；同名多卡才 X；空壳→U_UNCOVERED。
- **质量证据**：`_bench_truth_recall.py` 93 原子：改造前 **78.5%（73/93）** → 改造后 **92.5%（86/93）**；余 7 个失败全是 benchmark 的 GT 标题本身少一个右括号（`… (George Ritzer)`），正确行为就是 `U_UNPARSED`；对格式正确的 86 条为 86/86。
- 值层：`truth_check.resolve_gate` 细分；`truth_gate.check_claims` 返回 counts/verdict/actions。
- 候选：`assess_candidate` — 自带 truth_status 优先；`gate_expr` 走图像判定；叙事类弱命题化（不强制 T/F，只要指针可追溯 → U_UNCOVERED）；无指针/文件不存在 → U_NOREF；过老 → U_STALE。
- 缓存：`truth_gate` LRU+TTL(60s)，同一命题不重复核验；超时 `ThreadPoolExecutor.future.result(timeout)` → U_TIMEOUT，绝不抛。
- **shadow → active（2026-12-21 23:00 已切）**：shadow 期间 43 个候选全 U_UNCOVERED、summary_pointer 67 / pointer_only 2、parse fail 0 / timeout 0 → 切 `truth_gate.mode: active`。`log_gate` 写 `state/context/gate_shadow.jsonl`（mode 字段区分）；回退 `WB_CTX_GATE_MODE=shadow`/改 yaml。先看 snapshot 的 u_rate / parse_fail_rate / timeout_rate。

## 6. 工具动态路由（§8）

- **目录在自我认知区**：`tool_router.build_catalog()` 用 `tools.TOOLS`（28）生成 28 条（tool_id/name/pi_name/server/capability/keywords/tags/risk_level/needs_confirm/available/available_readonly/schema_ref/schema_tokens…），完整 schema 写到 `state/context/tool_catalog.json`；常驻块**只列** `名字(一句话能力)` + 风险图例（△/⚠）。常驻约 400–500 tok，替代 4.4k 的全量 schema。
- **两级**：基础 6 个（`search_notes / search_memory / get_runtime_info / truth_check / picture_check / read_file`）+ pi 内置 `tool_search`；其余 22 个任务工具按查询关键词打分选 0–6 个（零 LLM、毫秒级）。
- **schema 注入（2026-12-21 修）**：**不传 `--tools`**。每轮临时 mcp.json 里把**基础 + 选中**设 `toolExposure: direct`（直接声明进 L2），其余 `deferred`（原 mcp.json 的 hidden 重复副本仍 hidden）。实测：`--tools` 的 mcp__ 名单会把 pi 的 MCP 注册表过滤掉 → `tool_search` 永远回 `No matching tools found.`（缺工具回退 = 假功能）；去掉 `--tools` 后 `tool_search` 能 `Loaded 1 tool` 并真调到 `search_prompts`。
- **缺工具**：pi 内建 `tool_search` 搜索 deferred 工具并加载 schema 到下一轮（等价 `search_tools`+`load_tools` 合体）；deferred 存在时自动启用。实测：路由没选 search_prompts（allow 7）→ pi 调 tool_search → 再调 search_prompts 成功。
- **高风险**：`write_holdings(SKIP commit_patch/send_to_phone)` 标 high/needs_confirm；关键词不命中只给 0.3 权重不会选；命中仍需底层 `approval_id+confirm` 闸门。目录的 ⚠ 图例提示模型。
- **不同步风险**：`WB_TOOLS_VISIBLE` / `WB_CODING_VISIBLE` / `RO_ALLOW` 是 mcp.json 与 `wb_mcp_server._PI_READONLY_ALLOW` 的镜像常量（2026-12-20 状态）。改了 mcp.json 的 exposure 需同步 `_META` 名单；测试 `tool: 目录 28 个工具` 会先报。`routing_mode: off` → 不传 `--tools`、不改 exposure，回旧行为。
- **效率说明**：路由是规则关键词预路由（不是 embedding）；无历史成功率数据 → 先跑实测再调 meta。

## 7. 统一 ContextManager / 预算 / 压缩（§9 §10）

- **单一管家**：`_prep_rotation` 不再有 `if ctx >= 48000` 硬线（旧函数改名 `_prep_rotation_legacy` 仅在 `enabled=false` 时回退）；阈值全部来自 `context.yaml.thresholds`：
  - `soft_fold=65536` → **L3 硬预算 ×0.75**（8000→6000；stage 收紧真实动作，不是提示）
  - `soft_compress=81920` → **L3 硬预算 ×0.5**（→4000；仍不换段）
  - `hard_compress=94208` → **结构化轮换**（换 `--pi-session-id` 后缀 `-rN`，写 handoff）
  - `pi_fallback=111000` → pi 自带 compaction 兜底（reserveTokens 20000 / keepRecentTokens 40000 in `settings.json` → 111072 触发）
- **账本**（`ContextManager.ledger`）：`l1_static / l2_tools / l3_injected(l3_resident+l3_recall) / l4_working_memory(实测上轮 totalTokens) / output_reserve(16384) / window(131072) / hard_cap / projected_upper / headroom / stage / budget_ok`。**l3 ≤ budgets.l3_injected × stage 因子**（none×1 / soft_fold×.75 / soft_compress×.5；ledger 记 l3_budget_effective），四区 caps 超了先裁知识库，再 workspace/user_profile，self_awareness 最后；L4 安全边界与输出预留不被挤占。
- **L1**：原 `SYSTEM_PROMPT` 保留（含动态装配/truth 指令）；静态稳定便于缓存。**L2**：基础+选中 schema；**L3**：四区常驻 + 本轮召回；**L4**：pi session（最近对话），`WB_PI_REPLAY` 仍默认 0（旧对话回放默认关）。
- **结构化 handoff**（替代字符切片）：`handoff_store.build_from_messages()` 抽取 7 槽位（hard_constraints/goal_acceptance/done_artifacts/open_issues/key_numbers/tool_conclusions/user_requests），`merge_slots()` **合并重写**（new 优先、去重、槽位 cap）；`make_doc()` 超 `summary_max_chars=3500` 时按低优先级槽位整体淘汰（**绝不切字符串**），带 `dropped_by_slot`；`structure_aware_trim()` 段落/整行/句末优先，闭合代码围栏，括号/引号不配平时退到顶层边界，**表格保留表头+行摘要**；口令/密码按**子句**剔除（不误杀同句约束）；数字独立成槽不参与切片。
- **落盘**：`state/handoff/<sid>-r<n>.json`（schema v1）+ `.md`（人读/RAG 目录）；旧 `.md` 仍可读。轮换后 `_pi_sid=new_sid`，`_pi_state round+1 ctx=0`。
- **三重上下文**：pi compaction 的 summary 由 pi 自己管理——我们在它之前 94.2k 轮换，换新 pi session 后旧 summary 不继承；新 ledger 是唯一跨段摘要，不再叠加旧 `_rule_handoff` 文本（默认 `include_legacy_rule_handoff:false`）。**limitation**：pi 内部 compaction 摘要长度/合并重写不在 pi 配置面上（只有 reserveTokens/keepRecentTokens），v1.0 以「在它之前轮换 + guard 限制单轮」把 fallback 概率压低；未改 pi 源码。
- **阈值不写死**：`rotation_line` / thresholds 可改；`WB_PI_ROTATE_TOKENS` 旧 env 仍映射到 hard_compress（0 → 关轮换）；`WB_CTX_*` 可临时覆盖。

## 8. 轮内护栏（§9.3 / §11）

- **单次上限** `single_tool_result_limit=6000 tok`；**单轮累计** `turn_tool_delta_limit=24000 tok`（`context.yaml.in_round_guard`）。
- 每次 MCP 工具返回前：`estimate_tokens(text)`；超限 → 原文写 `state/context/overflow/<run_id>/<seq>_<tool>.txt`，回包 JSON = `{ok, truncated, externalized, guard:{raw_tokens,limit,turn_tool_tokens,run_id}, summary, saved_path, hint}`；`summary` 不是简单截头（JSON→关键字段+数组长度+首尾样本；文本→首尾+关键行）；`hint` 明确指引 `read_file(path=saved_path, offset..., limit...)` 二次精读。`summary_chars=700`。
- 单轮累计逼近/达到上限：带 `force_converge` 提示；已到上限后的下一次返回变 `turn_limit_stub`（**不再回摘要**，只回指针+「停止继续调用工具，立刻总结」）。
- **账本跨进程**：run_id 由 `context_guard.new_run()` 生成；`pi_engine` 写入每轮临时 mcp.json 的 `X-WB-Context-Run: <run_id>` 头 → `wb_mcp_http._AuthMiddleware` 设 contextvar → 两个 MCP 进程（wb-tools/wb-coding）共用 `state/context/runs/<run_id>.json`（O_EXCL 锁 + 原子写）。无 run_id（手工 MCP/stdio 旧路径）→ passthrough。
- 护栏自身异常 → 退回原文（绝不吞工具结果）。
- 账本指标：`calls/raw_tool_tokens/turn_tool_tokens/peak/single_exceeded/externalized/turn_limit_hit` → `done.guard`。

## 9. 配置（`config/context.yaml`）与开关

- 全量示例见文件；关键：`model_window 131072`、`output_reserve 16384`、`thresholds.*`、`budgets.*`、`region_caps.*`、`in_round_guard.*`、`scoring.*`、`truth_gate.mode`、`tools.routing_mode`、`regions.*`、`compression.*`、`observability.*`。
- 环境变量：`WB_CTX_DISABLED=1`（整层关 → 旧 `_prep_rotation_legacy`）、`WB_CTX_GATE_MODE=shadow|active`、`WB_CTX_TOOLS_MODE=active|shadow|off`、`WB_CTX_HARD_COMPRESS`、`WB_CTX_SOFT_FOLD/SOFT_COMPRESS/PI_FALLBACK`、`WB_CTX_OUTPUT_RESERVE/MODEL_WINDOW`、`WB_CTX_BUDGET_L1_STATIC/...`、`WB_CTX_SINGLE_TOOL_LIMIT/TURN_TOOL_LIMIT`、`WB_CTX_GUARD_DISABLED=1`、旧 `WB_PI_ROTATE_TOKENS`。
- 回退：`context.enabled=false` → 走旧 `_prep_rotation_legacy`（48k 旧线）；`truth_gate.mode=shadow` → 只记录；`tools.routing_mode=off` → 旧全量 schema + 不设 per-run exposure。
- 配置加载失败 → 内置 DEFAULTS + `cfg["_load_error"]`（测试检查无加载错误）。

## 10. 观测（§14）

- `state/context/metrics.jsonl` 每轮事件：`turn_prepare`（stage/gate_mode/build_ms/ctx/L1-L3/L2/selected/allow/gate_counts/rotation/run_id/handoff_chars）、`rotation`（constraints_in/out/summary_chars/inflated）、`turn_done`（context_tokens/rounds/tools/guard stats）、`guard_tool`（apply_guard 每次）。
- `state/context/snapshot.json`：`context_metrics.refresh()` 聚合 —— peak/avg context、build p50/p95、gate U 率/parse fail/timeout、guard 超限/外置/峰值、rotation 数量+约束丢失率、工具选中分布+tool_search 回退、高风险选中数。命令：`python context_metrics.py snapshot` / `python context_metrics.py`。
- `state/context/gate_shadow.jsonl`：每轮候选 gate 记录（id/region/status/why/score/bucket/action）。`state/context/tool_route.jsonl`：路由选择+ranked 前 10。
- `state/context/tool_catalog.json`：工具目录+完整 schema。`state/context/lessons.jsonl`：失败教训账本（可选，人工/收束写入）。
- `context_guard` 每次调用写 `state/context/guard_events.jsonl`。
- 验收口径（§14.2）：解析失败率<1%、超时率<1%、硬约束不丢失、单轮工具风暴不冲顶、schema 固定开销下降、shadow 对比后切 active —— 目前 **truth gate 还是 shadow**，未切 active（按要求先校准）。

## 11. 落地路线对照（P0/P1/P2）

| 项 | 状态 | 位置 |
|---|---|---|
| P0-1 半/嵌套括号解析、U_UNPARSED | ✅ | picture_logic / truth_gate；bench 78.5→92.5 |
| P0-2 U 细分多态 | ✅ | 9 态 + truth_check.resolve_gate |
| P0-3 索引常驻/持久化/增量 + 超时熔断 | ◐ 复用 rag_index 持久化；truth 缓存+TTL+timeout；预暖 | `_on_startup` prewarm；每轮 30s recall cache |
| P0-4 轮内工具结果护栏 + 大输出外置 | ✅ | context_guard + 两个 MCP server；实测 bench 省 97.5% |
| P0-5 结构化 handoff 替代字符切片 | ✅ | handoff_store；结构边界截断单测 |
| P0-6 truth gate 接入与埋点 | ✅ shadow→active（23:00） | gate_shadow.jsonl + snapshot；active 实测见审计 |
| P0-7 四区常驻 + 硬预算 | ✅ | context_regions + region_caps + L3 cap |
| P1-8 统一 ContextManager | ✅ | context_manager |
| P1-9 48k 线可配置软/硬阈值 | ✅ | thresholds.*、rotation_line 94208 |
| P1-10 工具目录入自我认知区，动态加载 schema | ✅ | tool_router + per-run mcp.json exposure + tool_search（不传 --tools） |
| P1-11 打分系统 + 解释 + 缓存 | ◐ 打分/解释/truth 缓存 ✅；per-item 使用反馈环未持久化 | score_explain |
| P1-12 消除三重上下文冗余 | ◐ 轮换换新 pi session；pi 自家 compaction 行为见 §12 limitation | `_prep_rotation` |
| P1-13 pi compaction 摘要上限 + 合并重写 | ✖ pi 不暴露配置；用 94.2k 前置轮换规避（见 §12） | — |
| P2-14 高价值 claims/rules 覆盖 | ◐ 当前 rules 只覆盖 6/22 keys（bench 既有事实）；未扩 | truth_check |
| P2-15 清空壳卡/同名多卡/悬空边 | ◐ 判定能报 X/U_NOREF；清理未做 | — |
| P2-16 旧工具结果折叠 / Prompt Caching | ◐ 未做折叠（pi 自有 compaction）；prompt 稳定前缀已排布 | — |
| P2-17 全量指标 + 自动回归 | ◐ 指标/回归已接；自动化 cron 未接 | metrics |
| P2-18 知识库叙事弱命题化/历史 RAG 注水 | ◐ 叙事默认 U_UNCOVERED + 每轮 RAG 注水 ✅；更深命题化未做 | — |

## 12. 实测证据（2026-12-21）

见 `docs/CONTEXT-V1-IMPLEMENTATION-20261221.md`（含完整数字/哈希/测试命令）。摘要：
- 真值解析：`_bench_truth_recall.py` **78.5% → 92.5%（86/93）**；畸形标题导致的 7 条 U_UNPARSED。
- 工具 schema：同一「收到」查询，旧全量口径 `context_tokens=8046` → 路由后 `5338`（**−2708 tok，−33.7%**）。
- 工具路由：`read_holdings` 选入 direct 后一次 `tool_call read_holdings` 成功（无 tool_search 预调）；改造前先 `tool_search` 再调（17.0s → 11.5s）。
- 轮内护栏：30054 字 / 8349 tok 的假结果 → 210 tok 摘要+路径（**省 97.5%**）；实测 9 次 read_file 后到单轮上限触发 externalized / turn_limit_hit；stub 收束路径单测覆盖。
- 新增单测：**112 pass / 0 fail**；`_regress_all.py --offline`：**42 套件 → 正常 22 / 失败 0 / 环境跳过 0 / 活体未跑 15 / 离线省略 5，退出码 0**（manifest `state/manifest/REGRESSION-20261221-223735.json`）。
- `/api` 的 wb_api 需重启才加载新代码；MCP 三个 HTTP 服务已重启加载新代码（见落地报告）。

## 13. 未做 / 限制（必须明说）

1. **pi 内部 compaction**：pi 只暴露 `compaction.enabled/reserveTokens/keepRecentTokens`；没有摘要字符上限/合并重写钩子。v1.0 用「94,208 前置结构化轮换 + 轮内护栏」让它通常不触发；若触发，pi 自己的 summary 仍可能出现（fallback）。未改 pi 源码（第三方 bundle）。
2. **soft_fold 的「折叠旧工具结果」** 没有改 pi session 内部消息（不安全的会话 JSON 改写）；soft 线做的是**真收紧 L3 注水硬预算**（×.75 / ×.5，已线上实测），不是提示，但不是折叠历史 tool result。硬线用换段。
3. **使用反馈（U）**：打分公式有位；未持久化每条的命中后有用率，默认 0.5。属于 P1-11/P2 未闭环。
4. **自动真值覆盖扩展**：claims 很少（7 条，6 T/1 U；rules 22 keys 覆盖 6）；叙事类默认弱命题（U_UNCOVERED）。truth gate 已于 2026-12-21 23:00 切 active（见启用审计）；claims/rules 覆盖仍未扩。
5. **工具目录名单硬编码镜像**：mcp.json 改了需同步 tool_router 的 WB_TOOLS_VISIBLE/WB_CODING_VISIBLE/RO_ALLOW；测试会抓 28 数量变化。
6. **记忆记忆源冷启动**：memcore BM25 冷加载约 3–7s（已在 `_on_startup` 后台 prewarm）；`recall_candidates` 仅当 query 含记忆关键词时查 memory_store，并给 30s 同 query 缓存。
7. **公网 readonly**：workspace/user_profile 不注入（隐私）；工具路由仅 `mcp__wb_tools__*` 白名单 + tool_search。
8. **旧 `.md` handoff** 仍可被 latest() 回退读；新落在 `.json`（schema v1）并写 `.md` 供 RAG。
9. **`bench/`** 的延迟是 warm 本机数字，不是 SLA；首次冷启动 ~8s 由 prewarm 缓解，仍需上线后观察 snapshot 的 p95。

## 14. 复跑 / 自检命令

```powershell
cd <WB_ROOT>
python _test_context_v1.py                                  # 112 断言
python _bench_truth_recall.py                               # 93 原子，92.5%
python bench\context_v1_bench.py                            # 延迟/护栏/账本
python picture_logic.py --selftest                          # 37 cases（含括号回归）
python _regress_all.py --offline                            # 全量离线
python context_metrics.py snapshot                          # 聚合快照
python truth_gate.py eval "EXISTS(米尔顿·弗里德曼 (Milton Friedman))"
```
