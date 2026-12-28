"""能力清单 /api/caps —— 手机端 UI 与 PC 端接口的「对齐契约」。

为什么要有这个文件（2026-12-06）：
    手机端在照《PC 算力工作台 移动端 UI 设计方案 v1.0》做界面，设计图里
    有些数据是真的（GPU 显存、ComfyUI 出图进度），有些后端根本不存在
    （LoRA 选择器、画质模式、剩余时间估算）。
    设计文档自己也写了「不要因为设计图出现某个参数，就默认后端支持」。
    与其让手机端猜，不如由一个接口吐出机器可读的清单：
        real    —— 有真数据源，字段名和路径写清楚
        absent  —— 没有数据源，UI 必须隐藏或显「不支持」，禁止编造
        params  —— 每个写接口真正接受的参数名（多一个都不收）

★ 2026-12-06 晚更新：CPU 占用、GPU 温度、内存总量/占用率、全局 FIFO 队列
    （位次 + 自动重试一次）、模型清单与切换都已经**真实实现**，从 absent 移到 real。
    现在还在 absent 里的：队列调序、等待任务编辑、LoRA 选择器、图生图、
    画质模式、文本百分比进度、剩余时间估算、手机装/删模型、切换图像模型。

维护约定：
    以后 wb_api 增删字段，必须同步改这里。改完跑 tools/check_caps.py 对照。
"""

import time


def build(version, protocol, cfg, runtime, gpu, mode_snap, jobs_total, jobs_running, ctx=None,
          sys=None, queue=None, models=None):
    """组装清单。所有入参都是调用时现取的实时值，不做缓存。"""
    modes = [m for m in (cfg.get("modes") or {}).keys()
             if not m.startswith("_") and m != "default"]
    rt = runtime or {}
    g = gpu or {}
    ms = mode_snap or {}
    cx = ctx or {}
    sy = sys or {}
    qd = queue or {}

    return {
        "service": "wb_api",
        "version": version,
        "protocol": protocol,
        "generated": int(time.time()),
        "auth": {
            "header": "X-WB-Token",
            "alt_1": "Authorization 头，值前缀 Bearer 再加空格和令牌",
            "alt_2": "查询参数 token=…",
            "exempt": ["/api/health"],
        },

        # ── 一、现在就能拿到的真数据 ──────────────────────────────
        "real": {
            "conn": {
                "source": "GET /api/health",
                "auth": False,
                "fields": {"ok": "bool", "time": "unix 秒"},
                "note": "手机端自己测 RTT 才是真实延迟；PC 侧不提供 ping 字段",
            },
            "workspace_state": {
                "source": "GET /api/mode",
                # 设计文档 4.1 的 viewing_workspace / active_workspace 语义映射
                "fields": {
                    "mode": "text|image|switching|error —— PC 实际所处模式（= active_workspace）",
                    "target": "切换中的目标模式，空闲时为 null",
                    "phase": "人话阶段描述（切换时才有内容）",
                    "progress": "0-100，仅模式切换期间有意义",
                    "elapsed_sec": "本次切换已耗时秒数",
                    "switching": "bool",
                    "error": "上次失败原因，无则 null",
                    "error_code": "E_RAM|E_START|E_MODE|E_TIMEOUT，客户端按码处理",
                    "ram_free_mb": "空闲物理内存 MB（真实）",
                    "gpu": "{used_mb,total_mb,free_mb} 或 null",
                    "comfy_up": "bool", "llm_up": "bool",
                    "modes": "可用模式名列表，当前固定含 text/image",
                },
                "note": "viewing_workspace 只在手机本地，PC 不知道也无需知道",
            },
            "loaded_model": {
                "source": "GET /api/status → runtime",
                "fields": {
                    "alias": "str", "model_name": "str（如 Qwen4-35B-A3B-UD-IQ4_XS）",
                    "n_ctx": "int 上下文窗口", "n_ctx_train": "int 训练上限",
                    "quant": "str 量化描述", "gguf_bytes": "int",
                    "model_bytes_total": "int", "model_files": "list[str]",
                    "modalities": "list[str]，本机为 text/image/video",
                    "vision": "bool", "llm_up": "bool",
                },
            },
            "gpu": {
                "source": "GET /api/status → gpu（显存）/ GET /api/mode → sys（利用率、温度）",
                "fields": {"used_mb": "int", "total_mb": "int", "free_mb": "int",
                           "holders": "list[{pid,process,mem}]，mem 常为 [N/A]",
                           "util_pct": "int GPU 利用率 %（nvidia-smi utilization.gpu）",
                           "temp_c": "int GPU 温度 ℃（nvidia-smi temperature.gpu）"},
                "note": "来自 nvidia-smi；holders 里会混进 Windows 桌面进程，别当成模型占用",
            },
            "sys_metrics": {
                "source": "GET /api/mode → sys / GET /api/status → sys",
                "fields": {"cpu_pct": "float 整机 CPU 占用 %（GetSystemTimes 两次采样做差）",
                           "ram_total_mb": "int 物理内存总量",
                           "ram_free_mb": "int 空闲", "ram_used_mb": "int 已用",
                           "ram_pct": "float 内存占用率 %",
                           "gpu_util_pct": "int", "gpu_temp_c": "int"},
                "note": "全部真实采集，不依赖 psutil；某一项拿不到就是 null（界面显示「未上报」）",
            },
            "ram": {
                "source": "GET /api/mode → ram_free_mb（总量/占用率见 sys_metrics）",
                "fields": {"ram_free_mb": "int 仅空闲值"},
            },
            "context_usage": {
                "source": "GET /api/caps → now.ctx_used / ctx_window / ctx_pct"
                          "（后端读 llama-server /slots 单槽位 n_prompt_tokens）",
                "fields": {
                    "ctx_window": "int 上下文窗口（131072）",
                    "ctx_used": "int 最近一次请求实际吃进去的 prompt tokens"
                                "（system+历史+工具输出，含图片）",
                    "ctx_pct": "0-100，used/window；一轮结束后保留上一轮的值",
                    "ctx_processing": "bool 该槽位是否正在生成（true 时数字还在涨）",
                },
                "note": "这是真值，不是估算：-np 1 只有一个槽位。"
                        "空闲时等于「上一轮用量」；新会话从几百 tokens 起，"
                        "长任务（读整篇文件/多轮工具）会涨到几万",
            },
            "jobs_summary": {
                "source": "GET /api/status → jobs",
                "fields": {"total": "int 保留在内存里的任务数", "running": "int"},
            },
            "tasks": {
                "source": "POST /api/tasks（提交）/ GET /api/tasks（列表+计数）/ "
                          "GET /api/tasks/{id}（详情+时间线）/ DELETE /api/tasks/{id}（删等待任务）/ "
                          "GET /api/tasks/{id}/stream（SSE 事件）/ POST /api/tasks/{id}/abort（卡死自救）。"
                          "2026-12-14 起直连 /api/agent/stream 的 Pi 任务也入同一账本（source=direct）",
                "params": {
                    "text": ["messages", "system", "temperature", "max_tokens", "thinking",
                             "max_rounds", "session_id"],
                    "image": ["prompt", "negative", "width", "height", "steps", "cfg",
                              "seed", "n", "model", "lora"],
                    "common": ["kind", "engine", "idem_key"],
                },
                "states": ["waiting", "running", "done", "failed", "cancelled"],
                "fields": ["id", "kind", "engine", "workspace", "state", "phase", "title",
                           "attempts", "retry_max", "error", "session_id", "job_id",
                           "created", "started", "finished", "position", "result",
                           "params", "timeline", "source"],
                "source": {"queue": "统一 FIFO 队列（worker 串行执行，有 position）",
                           "direct": "直连 /api/agent/stream 的 Pi 任务（不进队列；同一账本持久化）"},
                "result_summary": ["chars", "preview", "thinking_chars", "tool_count",
                                   "interrupted", "seconds", "model", "rounds", "tokens"],
                "detail": "GET /api/tasks/{id} → result_full{text,thinking,tools,done,...}+params+timeline",
                "note": "文本与图像共用一个 FIFO 队列；单 worker 串行执行；"
                        "position 是等待队列里的位次（1 = 下一个执行）。"
                        "source=direct 的文本任务不在队列里（position=0），"
                        "重启后按快照纠正为 failed/interrupted 并保留已生成文字",
            },
            "queue_position": {
                "source": "GET /api/tasks → items[].position（真值：按 created 排序的等待位次）",
                "note": "2026-12-06 起有全局 FIFO 队列了；执行中的任务 position=0",
            },
            "retry_count": {
                "source": "GET /api/tasks/{id} → attempts / retry_max",
                "note": "失败自动重试 1 次（共最多执行 2 次），仍失败则记录原因并跳过",
            },
            "models": {
                "source": "GET /api/models（清单+状态）/ POST /api/models/switch {id}（换文本模型预设）",
                "fields": {"text": "list[{id,name,note,script,installed,switchable,bytes,files,loaded,state}]",
                           "image": "list[{id,name,engine,loaded,state}]",
                           "switching": "{active,target,phase,progress,error,log}"},
                "states": ["unloaded", "loading", "ready", "unloading", "error"],
                "note": "清单来自启动脚本里的 -m 路径 + 盘上文件大小 + 工作流 unet_name；"
                        "没有启动脚本的模型只列出、不可从手机切换",
            },
            "mode_switch": {
                "source": "POST /api/mode {mode:'text'|'image'}",
                "note": "秒回，真实进度靠轮询 GET /api/mode；整机切换 50-80 秒，期间模型不可用",
            },
            "text_chat": {
                "source": "POST /api/chat（一次性）/ POST /api/chat/stream（SSE 流式）",
                "params": ["messages", "system", "temperature", "max_tokens",
                           "thinking", "model", "session_id", "plain"],
                "plain": "true/?plain=1/X-Text-Format: plain → 后端把 markdown 降级成"
                         "纯文本再发（表格变 `· 标签：值` 行、去掉 ** 和 #）。"
                         "流式下会退化成「等全文再一次性发」，换来不乱码",
                "note": "2026-12-17 起纯聊天通道已删：这两个接口一律走 agent(pi) 工具编排，"
                        "不是裸 llama 对话；图片仍可放 messages.content 的 data URL（pi 落盘后 @路径 喂 mmproj）。"
                        "会话里永远存 markdown 原文，降级只在出站这一层",
            },
            "text_plain": {
                "source": "POST /api/text/plain {text} 或 {texts:[...]}",
                "note": "把已落库的 markdown 一次性转成纯文本（手机修渲染器前看历史用）",
            },
            "agent_run": {
                "source": "POST /api/agent/stream（SSE）",
                "params": ["messages", "session_id", "max_rounds", "yolo", "plain"],
                "job": "GET /api/agent/job?session_id=…",
                "cancel": "POST /api/agent/cancel {session_id}",
                "approve": "GET/POST /api/agent/pending、/api/agent/approve",
                "plain": "true → 不发逐字 delta，收尾只发一条 replace（纯文本全文）+ done",
                "note": "带工具的执行型任务（pi CLI）。断线不中断：服务端后台跑完写会话；"
                        "重发同一句会回放已完成结果，不重复执行；"
                        "2026-12-14 起每轮同时落统一任务账本（GET /api/tasks → source=direct，"
                        "id=task_id；/api/agent/job 也回 task_id/thinking）",
            },
            "sessions": {
                "source": "GET /api/sessions、POST /api/sessions、GET /api/sessions/last、"
                          "GET/POST/DELETE /api/sessions/{sid}、POST /api/sessions/{sid}/messages",
                "note": "会话历史与消息的权威存储，手机端不要自己另存一份真值",
            },
            "image_gen": {
                "source": "POST /api/image",
                "params": ["prompt", "negative", "width", "height", "steps", "cfg",
                           "seed", "n", "model", "lora"],
                "lora": {
                    "default": "moss\\MossM4lfoid.safetensors @ 0.6（服务端默认挂，"
                               "触发词 M4lfoid 自动加到提示词最前）",
                    "override": "请求里带 lora:false → 这张不挂；"
                                "lora:{strength:0.85} → 单张调强度",
                    "note": "客户端不需要传，传了也只是覆盖",
                },
                "limits": {"n": "1-4", "note": "串行=1，同时只跑一张"},
                "note": "只支持纯文生图。progress 是真值：来自 ComfyUI websocket 进度事件",
            },
            "job_detail": {
                "source": "GET /api/job/{jid}",
                "fields": ["id", "state", "progress", "message", "error", "prompt",
                           "width", "height", "steps", "seed", "cfg", "model",
                           "seconds", "image_url", "created"],
                "states": ["queued", "running", "done", "error"],
            },
            "gallery": {
                "source": "GET /api/images?limit=…",
                "fields": ["id", "prompt", "negative", "seed", "width", "height",
                           "steps", "cfg", "model", "note", "tags", "favorited",
                           "has_image", "has_webp", "image_url", "webp_url"],
                "note": "画廊与参数快照都在这里，可直接做「复现」",
            },
            "favorites": {
                "source": "GET /api/golden?limit=… / GET /api/favorites",
                "like": "POST /api/job/{jid}/like",
                "fewshot": "GET /api/favorites/fewshot?k=5",
                "note": "收藏库；fewshot 是给提示词助手当样本用的",
            },
            "prompt_assist": {
                "source": "POST /api/prompt/assist",
                "note": "用本机大模型写提示词（喂收藏库做 few-shot）",
            },
            "image_bytes": {
                "source": "GET /api/job/{jid}/image（?fmt=webp 取压缩版）",
            },
            "chat_image": {
                "source": "GET /api/img/chat/{hash}.{ext}",
                "note": "对话里贴的图，会话文件只存短引用，出站才还原 data URL",
            },
            "openai_compat": {
                "source": "GET /v1/models、POST /v1/images/generations、GET /v1/health",
                "note": "给 App 内置生图模块直连用（会原生存相册）；模型列表只有 "
                        "moss-image 与 qwen4 两个 id",
            },
        },

        # ── 二、没有数据源，UI 必须隐藏或不显示 ──────────────────
        "absent": {
            "queue_reorder": "不存在，也不打算做（设计：FIFO，不允许调序）",
            "task_edit": "等待中的任务不能编辑（设计：删除后重新提交）",
            "running_interrupt": "任务中心不提供中断/删除入口；只有文本工作区输入区的"
                                 "「停止本轮」能在卡死时自救（POST /api/tasks/{id}/abort）",
            "lora_picker": "没有 LoRA 选择器：服务端固定默认挂 MossM4lfoid@0.6（触发词自动加）。"
                           "客户端只在想关掉某张时传 lora:false，平时不用管",
            "image_to_image": "不支持；无参考图上传、无图生图、无重绘、无多图输入",
            "quality_mode": "无「画质模式」这种档位参数",
            "console_progress_for_text": "文本任务没有百分比进度，只有 token 流",
            # ★ 2026-12-10 删除 task_eta：/api/tasks 已经返回 eta_min 与 queue_eta.eta_min
            #   （按历史中位耗时估计），再把它列在 absent 里会让手机端把「预计」藏掉。
            "model_install": "不能从手机安装/删除模型文件（只能在 PC 上操作）",
            "image_model_switch": "图像模型只有一个（MOSS-Image），没有可切换的第二个",
        },

        # ── 三、状态机与策略（避免两端各写一套）─────────────────
        "policy": {
            "queue": {
                "submit": "自动入队，无需手动启动",
                "order": "FIFO，严格按提交顺序",
                "reorder": "不允许",
                "waiting_delete": "允许（DELETE /api/tasks/{id}）",
                "waiting_edit": "不允许；删除后重新提交",
                "running": "不允许抢占、中断、删除或修改",
                "retry": "失败自动重试 1 次；仍失败则记录原因、跳过并继续后续任务",
                "resource_switch": "当前任务完成并保存结果后，才允许卸载旧模型、加载目标模型；"
                                   "目标模型确认就绪后再执行下一个任务",
            },
            "cancel": {
                "text_agent": "任务中心不暴露中断；文本工作区的「停止本轮」= POST /api/tasks/{id}/abort"
                              "（或老接口 POST /api/agent/cancel），真的结束 PC 上的执行",
                "image_job": "执行中的图像任务不提供取消（ComfyUI 侧无法安全中断）",
                "note": "设计文档写「执行中不可中断」——任务中心照做；"
                        "卡死自救入口只留在文本输入区，避免误触",
            },
            "preempt": "禁止。新任务不会抢占正在跑的任务：队列单 worker 串行，"
                       "切引擎前还会等直连的 agent/图像任务结束",
            "resource_switch": "整机模式互斥：text 与 image 不能同时加载（8GB 显存）",
            "idempotency": {
                "tasks": "提交带 idem_key（幂等键）→ 15 分钟内重复提交返回同一个任务，不重复入队",
                "text_agent": "同 session_id + 同 prompt，30 分钟内重发 → 回放结果不重跑",
                "image": "老接口 /api/image 无幂等键，重复 POST 会产生多个任务（客户端自己去重）",
            },
            "disconnect": "服务端是权威源：断线不影响执行；重连后用 GET /api/tasks / "
                          "GET /api/tasks/{id}/stream（先 snapshot 再增量）重新对齐",
            "busy_response": "上一轮还在后台跑时发新问题 → 返回 busy，不会当新任务执行",
            "manual_switch": "手动切引擎/换模型也要让路：队列里有任务在执行时返回 E_BUSY",
        },

        "now": {
            "mode": ms.get("mode"),
            "switching": bool(ms.get("switching")),
            "phase": ms.get("phase") or "",
            "gpu_used_mb": g.get("used_mb"),
            "gpu_total_mb": g.get("total_mb"),
            "ram_free_mb": mode_snap.get("ram_free_mb") if mode_snap else None,
            "model_name": rt.get("model_name"),
            # 上下文占用：真值，来自 llama-server /slots（单槽位）
            "ctx_window": cx.get("window"),
            "ctx_used": cx.get("used"),
            "ctx_pct": cx.get("pct"),
            "ctx_processing": cx.get("processing"),
            "jobs_total": jobs_total,
            "jobs_running": jobs_running,
            # ★ 2026-12-06：设备指标 + 队列计数 + 模型清单摘要
            "cpu_pct": sy.get("cpu_pct"),
            "ram_total_mb": sy.get("ram_total_mb"),
            "ram_used_mb": sy.get("ram_used_mb"),
            "ram_pct": sy.get("ram_pct"),
            "gpu_util_pct": sy.get("gpu_util_pct"),
            "gpu_temp_c": sy.get("gpu_temp_c"),
            "queue_waiting": qd.get("waiting"),
            "queue_running": qd.get("running"),
            "queue_failed": qd.get("failed"),
            "model_switch_active": bool((models or {}).get("switching", {}).get("active")),
            # ★ 加固：有几个会话挂着"你没看的时候跑完了"的未读结果（手机画红点用）
            "missed": _missed(),
            "modes": modes,
        },
    }


def _missed():
    try:
        import sessions as _s
        return _s.unread_count()
    except Exception:
        return None
