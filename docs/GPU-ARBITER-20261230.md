# 四模型切换与 GPU 资源仲裁（2026-12-30）

状态：已落地到 `<WB_ROOT>`（未 commit，回滚点见文末）；离线回归 33 套件 0 失败；live 串行矩阵见 `<TMP_DIR>\wb_backend_audit_20261230\report\FINAL-REPORT.md`。

## 1. 为什么改（已发生的事实）

8GB 单卡，四模型共用：文本 Strata（18102）、MOSS / Qwen-Image 2.1（ComfyUI 8192）、MiniMax H3（ComfyUI 8191）。
2026-11-30 整机崩溃（Kernel-Power 41）的根因就是两个吃显存的进程同时加载。2026-12-29 影像线落地后，旧实现出现两类 P0：

1. **显存闸门短路**：`vram_check()` 只要 8192 的 ComfyUI PID 在 `nvidia-smi` 持有者里且空闲≥300MB 就放行，不核算其它持有者；8191 被排除在「外来 ComfyUI」拦截之外；`run_h3` 完全不调用闸门。H3 残留 / `/free` 失败 / 其它 GPU 占用时，MOSS/Qwen 或 H3 直接加载 → 同卡 OOM。
2. **取消 ≠ 停 GPU**：停止/取消/超时只 `runner.cancel()`，不向 ComfyUI 发 `/queue delete` 或 `/interrupt`，不确认 GPU 释放；H3 超时后队列还会自动重试一次。下一任务可能在旧 prompt 仍在跑时进入。

另有：切换/杀进程不持互斥体；`switch_mode` 早退只看端口，不看模型是否真卸载（12-29 `pinned-memory-exhausted` 可复现）；`_mode_snapshot` 卡死自愈只改状态不取消任务；无队列降级时手动切 text 可杀正在跑的视频；H3 被绑定到 8192 工作区；命名互斥体被同线程重入、`WAIT_ABANDONED` 被当作失败；`/api/tasks kind=image` 绕过全部影像校验；WS 断开后空转到 deadline 等。完整清单见 `<TMP_DIR>\wb_backend_audit_20261230\findings\`（switch-audit 16 条、media-audit 24 条、arch-docs 21+25 条、overall-audit 10 条、regress-runner 5 条）。

## 2. 第一原理：一个 GPU，一套租约

新模块 `gpu_arbiter.py`（`GpuArbiter`，wb_api 进程内单例 `api.ARBITER` via `api._arb()`）。
一切「让谁上卡 / 让谁下卡 / 杀谁 / 卸谁 / 切模式」先拿这里的租约；没有租约只能读探测。

不变量：
- **I1 单一独占**：任一时刻只有一种独占租约（`moss` / `qwen21` / `h3` / `switching`），或若干 `text` 共享租约；两者互斥。
- **I2 预算先于动作**：`vram_gate(engine)` 用新鲜 `nvidia-smi`：`可支配 = total - (used - 目标实例占用)`；要求 ≥ `peak_mb + margin_mb`（同引擎已驻留时只需 300MB 余量）。目标实例非本引擎且占用超过空载阈值（8192=1200MB，8191=1600MB）→ 拒绝（旧模型还在）。`nvidia-smi` 无响应 → 拒绝；文本进程在跑 → 拒绝媒体。
- **I3 动作经租约**：`run_image_job`（MOSS/Qwen/H3 共用）在 `ARBITER.media_lease(engine)` 内执行 `ensure_engine()` → 提交/等待/取图；`switch_mode` / 队列 `_task_ensure_workspace` / 手动 `/api/mode` / 空闲回切全部经 `ARBITER.switch()`；启动/停止/卸载进程只在 `_switching` 或独占租约内发生。文本推理在 `_run_agent_job`、`_task_exec_chat`、`h_prompt_assist`、`h_text_plain` 持有共享 `text_lease`，切走时等其自然结束，不腰斩。
- **I4 取消=停 GPU**：`run_image_job` 的 finally 在释放租约前调用 `_cancel_media_prompt` → `media_gen.cancel_prompt`（`/queue delete` → `/interrupt` → 轮询终态/队列，最多 20s）→ `/free`。H3 在 `media_gen.run_h3` 内自己同样处理。清理后 `note_job_result(..., ok=False)` 清空驻留标记，下一任务必须重新过预算。
- **I5 权威状态**：`MODE_STATE` 由仲裁器写（带 `generation`）；`_refresh_mode_idle` 只观测，写入 `observed`，不再覆盖 `error/switching` 或租约期间的状态；`_mode_snapshot` 的「卡死自愈」只在**没有真实切换任务**时才把状态收敛为 error，真实慢启动不再被误判。
- **I6 失败收敛**：切换失败/超时落 `error` + 真实错误码，`_switching` 必清（`finally`），不会卡在 switching；任务/租约失败释放互斥体与租约。切换失败不自动强拉旧引擎（避免连锁），由下一次请求按需求切换（这是当前取舍，见 §6 残余风险）。
- **I7 hold/空闲持久化**：`hold_until`、`last_image_at` 落 `state/gpu_arbiter.json`，重启恢复 hold。
- **I8 无第二路径**：队列路径、无队列降级直连路径都走同一租约；`_mutex_acquire` 仅由仲裁器在独占租约内调用（跨进程 OS 锁），已修 `WAIT_ABANDONED=成功` 与 Release 配对；`_h_image_legacy` 死代码删除。

## 3. 切换/引擎级准备（`ensure_engine` / `switch`）

引擎级（`ensure_engine`，持有独占媒体租约）：
- `moss`/`qwen21`：停文本进程（镜像名 + 18102 端口，停前校验镜像身份）→ `/free` + 停 8191/8193/8188（释放 pinned，**H3 不再只 /free 留进程**）→ 若 8192 驻留的是另一引擎（MOSS↔Qwen）先 `/free` 并等占用回落 → 预算 → 确认/启动 8192 → 就绪。
- `h3`：停文本 → `/free` 并停 8192/8193/8188（释放 pinned）→ 不是 H3 驻留先 `/free` 8191 → 预算 → 确认/拉起 8191（`media.h3.start_wait_sec` 默认 240s；无脚本立即失败；单次启动锁；检查 `_start_detached` 返回）→ 就绪。
- 预算失败 → `GpuError(E_VRAM)` → job error（不加载）。

工作区切换（`switch(target, engine=None)`）：
- `text`：`free_all_media`（/free 后按端口停 8192/8191/8193/8188）→ 等 compute 持有者清空（允许 35s）→ 文本显存预算（`modes.text.min_free_vram_mb` 默认 7400）→ RAM 校验 → 若 18102 不在则拉起（wait_sec 900）→ 强校验：llm 在 + 四个媒体端口全关 → 成功。**不再因为端口在就早退**：llama 在但媒体实例仍在时会先释放。
- `image`（通用 MOSS/Qwen 工作区）：停文本 → `/free` 并停 8191/8193/8188 → 确认/启动 8192 → 成功。
- `image` + `engine=h3`（视频工作区）：停文本 → `/free` 并停 8192/8193/8188 → 预算 → 拉起/确认 8191 → 成功（**不再要求 8192**）。

队列：`_workspace_ready(ws, task)` 引擎感知（H3 只要求 8191 就绪 + 文本/8192/8193/8188 停）；`_task_ensure_workspace` 调 `ARBITER.switch(ws, engine=...)`。`h_mode_post` 手动切换统一查 `arbiter.has_lease()` + 队列 running/waiting + 直连 JOBS；忙则 409 E_BUSY。

## 4. 统一影像请求入口与包络（不静默截断）

- `POST /api/image` 与 `POST /api/tasks kind=image` 都走 `media_gen.normalize_image_request(api, body)`（前者直接调，后者经 `_TaskHost.normalize_image`）。非法→`MediaError` 400（E_ENGINE/E_INPUT/E_REF/E_LORA/E_RANGE）；不再「只查 prompt」或原样入队。
- 客户端不能传 `ref_paths`；只能用 `refs` data URL（≤12MB/张、≤24MB/总，最长边缩到 1600）或 `ref_ids`（`^[0-9a-f]{16}$` 且必须是 `state/refs/<id>.png` 归档）。`_task_make_image_job` 再归一一次（纵深防御）。
- LoRA：扫描实际根得到规范相对路径；`normcase` 比较；大小写变体、尾随点/空格、`..`、绝对路径、ADS 均 E_LORA；内置加速/旧坏件（MOSS 旧 `MossM4lfoid.safetensors`、3 个加速名、H3 三个内置 Turbo）排除；`_lora_public` 只列实际存在的文件。
- 包络（config 覆盖，默认=已验证值）：MOSS `max_side=1280`（256..，8 的倍数）、steps 1..40、cfg 0..20；Qwen `max_resolution=1024`（512..，32 的倍数）、steps=4、cfg=1；H3 `max_side=640`、`min_duration=3`、`max_duration=5`、`length` 只能等于 `h3_frames(duration)`、steps 4/8（r2v 恒 4）。`image_models` 同源。**放宽方式**：改 `config.json` 的 `media.moss.max_side` / `media.qwen.max_resolution` / `media.h3.max_side|max_duration`，并在 live 验证显存/耗时后再放开（未验证值不要直接放）。
- WS：`_wait_h3` / `_await_ws` 对 CLOSED/CLOSING/ERROR 立即转 history 轮询（不再空转到 deadline）；`decode_refs` 先查尺寸再 load、uuid 临时名、并发容忍、像素预算、`optimize=False`、在 `to_thread` 执行。

## 5. 配置变更（`config.json`）

```jsonc
"modes": {
  "text":  { "min_free_vram_mb": 7400 },       // 新增：文本加载前可用显存预算
  "image": { ... }                              // 未改语义
},
"media": {
  "moss": { "max_side": 1280 },
  "qwen": { "max_resolution": 1024 },          // 放在 media.qwen 内（原 qwen 段 + 此键）
  "h3":   { "start_wait_sec": 240, "max_side": 640, "min_duration": 3, "max_duration": 5 },
  "vram_budget": {
    "moss": {"peak_mb": 6300, "margin_mb": 500},
    "qwen21": {"peak_mb": 6600, "margin_mb": 500},
    "h3": {"peak_mb": 7200, "margin_mb": 300},
    "text": {"peak_mb": 7400, "margin_mb": 0}
  }
}
```
新增文件 `gpu_arbiter.py`、`tests/test_gpu_arbiter_20261230.py`、`tests/test_tasks_image_guard_20261230.py`、`tests/test_media_validation_20261230.py`；持久状态 `state/gpu_arbiter.json`。

## 6. 仍存在的取舍 / 残余风险（未验证或未做）

1. **切换失败不自动回滚旧引擎（设计取舍；redteam RT-04 已知并接受）**：失败时 `MODE_STATE` 落 `error` + 真实错误码（E_VRAM/E_RAM/E_FREE/E_START/E_BUSY），`_switching`/互斥体必释放；不自动拉起上一个引擎——失败多半是资源不足，硬拉旧引擎会在 8GB 卡/内存上连锁再失败。下一次请求按需重新切换；`_rollback` 已改名 `_fail_result` 并在 docstring 说明。
2. **显存峰值预算**：MOSS 6300+500、H3 7200+300（2026-12-30 live 实测 H3 峰值 used=7782MiB/free=175MiB，含桌面 ~0.5GB；原来 6800+400 偏乐观）、Qwen 6600+500 为保守估计。`qwen21` 1536²、H3 768²/6–10s 等未验证包络已通过 API 拒绝（E_RANGE）而非静默截断；`image_models` 与文档同步。放宽前必须实测。
3. **H3 自动拉起 240s** 以 live 结果为准；若机器冷启更慢，调 `media.h3.start_wait_sec`。自动拉起失败会 `E_H3`（错误信息含日志路径），job 不自动重试重拉（legacy queue RETRY_MAX=1 仍可能重试一次，第二次会在已就绪时直接进入）。
4. **ComfyUI 的 `/queue delete`、`/interrupt` 真实行为**只在 live 中验证；`cancel_prompt` 最多等 20s，超时后仍会 `/free`；若仍无法释放，下一任务的预算/空载阈值会拒绝（fail-closed），不会 OOM。
5. **`_switch_model.py` / `POST /api/models/switch`** 对当前 Strata 是死路（仅 `strata-qwen4` 一个预设、早退；旧 official/heretic 权重已删）。本轮**未改**该功能（避免削减入口），但已在报告标为过期；建议下一步改为 Strata 预设切换或下线。`stop_llm.cmd` 已补杀 strata.exe/strata-vision.exe。`start_llm_gpu.cmd` 等 Qwen3.6 旧脚本保留但指向已删权重（仅手动回滚路径，不再被 config 调用）。
6. **`_test_outbox_idem.py` 等 6+1 个「伪离线」套件**已从 `_regress_all.py --offline` 移到 LIVE（否则离线回归会写生产 state / 触发模型）；`tests/reliability/test_phase1_context.py` 仍会写生产 `state/sessions/s3.json`（未改测试代码，已在报告列为测试卫生缺陷）。
7. `tools._read_start_script` 对 Strata 启动脚本解析只返回 script（model_files/bytes 缺失）——未改；`h_status`/`_events_watch` 同步探测造成的阻塞、`wb_e2e` chunked 读放大等 OA P2 未修（见 overall-audit）；sessions clear=1 重排与 jobstore 漏 `draft/length`、upsert 吞错已修。
8. 生产从 00:58 起 wb_api 实际未运行（127.0.0.1:8210 无监听；`tailscaled` 仍占 Tailscale IP:8210 导致误以为在跑）。`watch_wb_api` 01:16–01:40 多次重拉失败；01:41 手动执行 `watch_wb_api.py` 后 1s 恢复。**2026-12-30 03:0x 已加固并从根上移除主要嫌疑**：`watch_wb_api.py` 不再经 `cmd /c start_wb_api.cmd`，改为直接 `Popen([python, wb_api.py])`（env 显式带 `WB_REASONING_RESERVE=2048`/`WB_PUBLIC_TOKEN_FULL=0`，stdout/stderr append 到 console.log）；加 `logs/watch_wb_api.lock` 单实例锁；记录子进程 PID/提前退出 rc/console 尾 8 行；`start_wb_api.cmd` 洗成纯 ASCII+CRLF（原 UTF-8 中文注释在 cmd 下会出现 `'2026-12-29:' 不是内部或外部命令`）。**受控验证**：kill wb_api → `schtasks /Run /TN wb_api_guard` → 约 6–7s 恢复（新 PID 16092），文本模型 18102 未受影响；健康时再跑同一任务不重复拉起。**11:2x 复核补记（watcher v2）**：10:37–10:55 出现 6 次 `health timed out → 拉起 → 1s 后“已恢复（新 pid）”`，实际旧 wb_api（16092）一直存活并持 8210，10:55 新子进程因 `[Errno 10048] bind 127.0.0.1:8210` rc=1 退出。现恢复流程先查 8210 监听 PID：有监听但 health 无响应先观察 5×5s（恢复则不重启，如实记“监听进程已恢复”）；仍无响应才判定卡死、只杀该 PID 再拉起；子进程早退但旧实例恢复时如实记录（不再误报新 pid）。验证 `_listener_pids()={16092}`、健康态跑计划任务日志 0 增长/PID 不变；无需重启 wb_api。health 超时的瞬时原因未定位（当时实例空闲、代码未变；疑似整机短暂卡顿/睡眠恢复）。
9. 红队 2026-12-30 接受的残余（二期后更新）：RT-07 启动失败仍等满 wait_sec；RT-10 **部分闭环**（新增 `tests/test_arbiter_orchestration_20261230.py`：ensure_engine moss/h3 成功、预算拒绝、文本进程停不掉、文本已驻留切 text、H3 workspace；仍缺 `run_image_job`/`h_image`/`h_mode_post`/`h_openai_images` 的离线集成测试，由 live 矩阵+红队探针兜底）；RT-11b 旧契约静默钳制（qwen steps=8→4、h3 steps=99→4、n>4→4；prompt 非字符串与 LoRA 强度 NaN/Inf 已改 400）；RT-13 **已清**（删除 `comfy_free`、`_switch_mode_locked`、`_SWITCH_LOCK`/`_get_switch_lock`、`_MODE_TASK`、`media_gen.stop_h3_process`、`GpuArbiter.reconcile`）；RT-03c 驻留阈值为启发式（≥80% 峰值才只查 300MB，否则完整预算）；租约无 FIFO 公平性、`_release_exclusive` 不校验 owner（仅内部可调）。
10. `_transition` 失败分支统一由 `switch()` 清 `_active/_resident`（RT-04b）；`/api/mode` 含 `observed` 字段。
11. 二期其它收口：`tests/reliability/test_phase1_context.py` 已把 `sessions_store.DIR/INDEX`、`WB_HISTORY_SSD_DIR`、`WB_ROOT` 全部指向临时目录——复测 s3.json/index.json/witness_rt.json 哈希前后不变（R-03 关闭）；`tools._read_start_script` 支持 Strata preset（读 `%APPDATA%\Strata\launch-presets\<preset>.json`，恢复 model_file/n_ctx/alias，`t_runtime_info` 只统计本模型分片+mmproj → /api/status runtime 现有 model_bytes_total=32,939,362,848、n_ctx=131072、files=3）；`h_status` 与 SSE `_events_watch` 的同步探测全部改 `asyncio.to_thread`（OA-04）；`_switch_model.py` 在 config 为 Strata 时拒绝执行（exit 2，指向 `switch_strata_model.cmd abl|tc`），防止误把 config.start 写成失效 llama 脚本。`/api/models/switch` 仍只认 `strata-qwen4`（等于当前 → 幂等返回"已经是这个模型"），Strata 预设切换未接入 HTTP（用 `switch_strata_model.cmd` 手动切换）。

## 7. 回滚

- 整树备份：`<TMP_DIR>\wb_backend_audit_20261230\baseline\pre-fix\`（改前完整源码树，robocopy rc=1）；文件哈希 `baseline\pre-fix-sha256.txt`。
- 代码回滚：把 `baseline\pre-fix\` 下 `wb_api.py`、`media_gen.py`、`tasks.py`、`jobstore.py`、`sessions.py`、`_regress_all.py`、`config.json`、`stop_llm.cmd` 拷回 `<WB_ROOT>\`，删除 `gpu_arbiter.py`（或保留不用），重启 wb_api（`python watch_wb_api.py`）。
- 只回滚配置：恢复上述 `config.json`；`state/gpu_arbiter.json` 可删（只存 hold/last_activity）。
- 重启：`taskkill /PID <old> /F` → `python watch_wb_api.py`（约 1–5s 恢复）。不要用 `Start-Process`（本机 PowerShell 因重复 NO_PROXY 键会报错）。


## 8. 下午事故修复：WDDM 不报 per-process 显存（2026-12-30 13:0x–13:4x）

**现象**：12:43 第一张图成功（job 1eadfa45fc3e，35.5s，qwen21）；之后每张都报
`E_VRAM 显存预算不足：可支配 2.4GB（总 8188MB，非目标占用 5734MB，目标实例占用 0MB）/ 需要 6.9GB（qwen21）`，
连续 20+ 次（12:52–13:00），并连带把文本引擎停了又停。

**根因（实测）**：Windows WDDM 下 `nvidia-smi --query-compute-apps=pid,process_name,used_memory`
的 used_memory **全是 `[N/A]`**（整机 `memory.used=5734MB`，但 holders 每行都是 N/A）。`gpu_state()` 里
`int(float("N/A"))` 抛错 → 每个 holder 的 `um=0` → `own_used=0` →
1) `resident = _resident==engine and own_used >= 0.8*peak` 恒 False（其实是已驻留的 qwen21）；
2) `non_own = used - own_used = 5734` → 闸门把自己实例的 5734MB 算成「别人的占用」→ 可支配只剩 2.4GB；
3) 闸门判死 → `_fail_result` 又把 `_resident` 清成 None → 后面每轮更认不出驻留 → 死循环。
dsh 的 live 矩阵没抓到：L2/L3 每张图之间都经过 text 模式（`_release_all_media` 把 8192 杀干净），
从没测过「同一 8192 实例连出两张」。

**修法**（`wb_api.py` / `gpu_arbiter.py`，已部署并实测）：
1. `_gpu_mem_of_pid(pid)`：用 Windows PDH 计数器 `\\GPU Process Memory(*)\\Dedicated Usage`
   （pywin32 `win32pdh`，只取目标 PID 的 1~2 个实例，缓存 3s）补 per-process 显存。
   实测：8192 在加载 qwen21 时 = **5247MB**（同刻整机 used 5734MB，差 ~487MB 是桌面）；
   `/free` 后 = 2249MB（整机 2030MB）。dwm 那个 7.4GB 的数是 PDH 自身的怪值——只读目标 PID 不受影响。
2. `vram_gate`：`own_used==0` 时用 PDH 值；`non_own = used - own_used` 恢复正确；
   驻留阈值 0.8→**0.6×peak**（实测 qwen21 加载后 5247/6600=79.5%，80% 阈值把真驻留误判成没驻留）；
   `_idle_limit` 1200→**max(1200, 0.5×peak)**（/free 后 ComfyUI 缓存 ~2.2GB 不算「旧模型」，真驻留 >5GB 仍被拦）。
3. `_wait_own_freed(engine)`：`/free` 返回 200 后显存不是立刻降（+1s 还是 5247MB，几秒后才到 ~2GB），
   卸载后轮询 PDH 值等它降到峰值一半以内再查预算（最多 20s）。
4. `_fail_result`：不再无条件清 `_resident`——只有 8192/8191 端口真的不在了才清
   （E_VRAM 发生在卸载之前时实例仍在卡上，抹掉标记会让下一轮更认不出）。

**验证（本机真实出图）**：
- 修复前：第一张成功 35.5s，之后 20+ 次 E_VRAM（12:52–13:00 日志）。
- 修复后：冷启（13:26 提交）**312.4s** 成功（CPU 文本编码器冷加载慢）；连出第二张（13:33 提交）
  **149.5s** 成功（走驻留短路，预算 only 300MB）；`pytest tests/test_gpu_arbiter_20261230.py
  tests/test_arbiter_orchestration_20261230.py tests/test_tasks_image_guard_20261230.py
  tests/test_redteam_fixes_20261230.py` → **40 passed**。
- 另：`wb_api.py`/`media_gen.py`/`resmon.py`/`tools.py`/`watch_wb_api.py` 所有 netstat/tasklist/
  nvidia-smi/taskkill 调用补了 `creationflags=0x08000000`（CREATE_NO_WINDOW）——wd_api 现在是
  无控制台直起，控制台子进程会弹 Windows Terminal 窗口（标题 nvidia-smi.exe），修复前桌面每 10s 闪一次。
