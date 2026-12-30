# ComfyUI 出图工作流节点方案 v1（2026-12-29）

> 依据：本机实测（15:55 那一轮的 4 组 A/B）＋ HF/GitHub 直连 API 调研（Tavily 401，走 curl）。
> 状态：**设计稿，未落地**。需要下载/改配置/重启的部分都标了「待批」。

## 0. 现状（实测）

- 实例：`<COMFYUI_DIR>`（ComfyUI **0.37.0**，port 8192），插件路径 `custom_nodes/moss-image`（MOSSImageUNETLoader/CLIPLoader）。
- 权重：`moss_image_sft_int8_rot`（5.4GB）+ `qwen3.5_9b_w4a8_gptq`（7.3GB）+ `flux2-vae_small`。
- 当前主链：MOSSImageUNETLoader → accel LoRA(8steps_dmd, 1.0) → 角色 LoRA(M4lfoid 0.6) → ModelSamplingSD3(shift 5) → KSampler(euler/**sgm_uniform**/8 步/CFG1.0) → VAEDecode → SaveImage；SLG 节点在挂 accel 时被摘掉。
- 实测：35 步 CFG3.5 = 99s/张；8 步（带 SLG）= 414s（首张含加载）；8 步不带 SLG = 370s（含加载），纯采样约 15s；本地 4 步 LoRA（rank72）= **12.1s**；8 步+4 步 LoRA = 21.1s。
- 遗留：`MossM4lfoid` 82 个 qkv 键插件认不了（拆分版 `MossM4lfoid.qkvsplit.safetensors` 已生成，config 还没换）。

## 1. 调研要点（原始来源）

| 来源 | 关键事实 | 对我方含义 |
|---|---|---|
| `OpenMOSS/MOSS-Image` comfyui/README | 原生 MOSS 支持 2026-10-16 合入，需 commit `e087d8f6`+（v0.41.3 还没有）；原生用 Load Diffusion Model + CLIPLoader type `moss_image` + **ModelSamplingAuraFlow(mult 1)**，不能再带插件版的 ModelSamplingSD3；带 `MOSS-Image Layout Prompt` 节点 | 我们 0.37.0 的 CLIPLoader 类型表里**没有** `moss_image` → 主实例先不迁原生；0.42.1 实例（`<COMFYUI_DIR>`）才走原生 |
| `lodestones/MOSS-Image-SFT-8-steps-dmd` | 8 步、CFG1；rank128 LoRA；`lora_latest` 建议 0.7 强度 | 我们现在用的 `8steps_dmd_dm` 就是这个系 |
| `akhaliq/MOSS-Image-SFT-4-steps` v2.0 | Euler 原生，单 LoRA（1.19GB）**stock sampler 4 步 CFG1**；3 步草案 4.2s、4 步 5.6s（A100）；**>1024² 要 6–8 步**；自测比 lodestones `lora_latest` 数字还原好（62%/38% 不糊）；采样器 **euler/simple** | 直接换 accel 即可，参数三改：步 8→4、scheduler sgm_uniform→simple（或 simple 与 sgm_uniform 做 A/B）、>1MP 回 6–8 步 |
| `thedeoxen/MOSS-Image-pose-control-lora` | OpenPose/DWPose Control LoRA（走 Text Encode MOSS-Image Edit 喂骨架图），step 4500 | 姿势控制可加，但要 0.42 + Ostris edit 节点（已装） |
| `7err4/MOSS-Image-CharRef` v2 | 角色参考 LoRA：Picture1 参考图 + `Same character and art style as Picture 1.` 前缀；50 步 cfg3 sgm_uniform SLG layer22；ComfyUI ≥0.42 + Ostris edit | 盘上已有 `moss_image_charref_v2.safetensors`（148MB），走 0.42 实例，不动主链 |
| `Xabsurd/MOSS-Image-Tile-Control` V1 | LLLite tile：550×366 → 2192×1456（4×），15 步 strength 1.0；需装 `ComfyUI-MOSS-LLLite`；**非商业研究许可** | 放大修细节的正解；要装节点包 + 权重；许可要记着 |
| `KBlueLeaf/MOSS-Image-heal` | 全量微调修残差流（最大通道 3083 vs base 58411，RMS 低 7.5×）；有 comfyui int8 convrot 单文件 | 以后训练 LoRA / 想要 fp16 稳时可换它当底，不是当前必须 |
| `Coffmeteor/MOSS-Image-Turbo` 16step-cfg1 | beta；作者自述「油光有改善，多人肢体/解剖**没**改善」 | 不当主线，最多做皮肤观感备选 |
| `data-archetype/moss_image_base_dmd2` v2 | 8 步 rank256，Base 训、SFT 也能用，可与别的 LoRA 并挂 | 备选（若 4 步版不合口味） |

## 2. 节点方案（三链）

### A. 主链（0.37 / 8192，改动最小）

```
MOSSImageUNETLoader  sft int8 convrot
  → LoraLoaderModelOnly   accel = moss_image_sft_4step_v2.0 @ 1.0     ← 换文件
  → LoraLoaderModelOnly   角色 = MossM4lfoid.qkvsplit @ 0.6           ← 换文件（修 82 键）
  → ModelSamplingSD3      shift = 5                                    ← 不动
  → KSampler              euler / simple / 4 步 / CFG 1.0 / denoise 1  ← 步数 8→4，sched 换
MOSSImageCLIPLoader(qwen3.5-9b w4a8) → CLIPTextEncode(正) / CLIPTextEncode(负=空)
EmptyFlux2LatentImage 832×1216 → KSampler → VAEDecode(flux2-vae) → SaveImage
（SkipLayerGuidanceDiTSimple：挂 accel 时继续摘掉，实测带 SLG 40s vs 不带 15s）
```

规则：≤1MP → 4 步；>1MP（如 1024×1536）→ 6–8 步（akhaliq 明说）。蒸馏 LoRA 在 denoise<1 没训过，**不要**拿它做局部重绘。

### B. 草案链（可选，同一主链只换 1 个文件 + 步数）

- `lora_2step.safetensors` + 2 步（约 2× 快，官方标注为失败实验，只当预览）
- `lora_3step.safetensors` + 3 步（官方说 clean：能读对文字、单个主体干净）
- 用途：批量抽卡时先 3 步出 12 张，选中再 4 步精出。

### C. 后处理 / 身份链（走 0.42 实例 `<COMFYUI_DIR>`，port 自定）

- 放大：LLLite Tile Control（15 步，strength 1.0），先 Lanczos 放大再喂控制器。
  备选（零新权重，风险高）：VAEDecode → ImageScale ×1.5 → VAEEncode → KSampler denoise 0.35，需先小样验证（蒸馏 LoRA 未训过低 denoise）。
- 身份：`MOSSImageOstrisEditModelPatch(kv_cache on)` → `LoraLoaderModelOnly(charref_v2 @1.0)` → `TextEncodeMOSSImageOstrisEdit(ref=image1, prompt 前缀)`，50 步 CFG3 sgm_uniform SLG layer22。
- 姿势：同一条 edit 链接 `pose_control_lora @1.0`，把 DWPose 骨架图当 image1。

## 3. 要动的东西（待批）

| # | 动作 | 量 | 影响面 |
|---|---|---|---|
| 1 | 下 `akhaliq/MOSS-Image-SFT-4-steps` 的 `lora.safetensors`（1.19GB） | 1.19GB | 主链 accel |
| 2 | 下 `lora_3step.safetensors`（1.19GB，可选） | 1.19GB | 草案 |
| 3 | config 换 accel 文件 + 步 4 + scheduler simple；换 `MossM4lfoid.qkvsplit` | 改 2 行 | 重启 wb_api |
| 4 | 装 `ComfyUI-MOSS-LLLite` + `MOSS-LLLite-Tile-V1.safetensors`（非商业研究许可） | 节点包 + 权重 | 只影响放大链 |
| 5 | 0.42 实例起服务（edit / CharRef / pose） | 新端口 | 独立进程，不动主链 |

## 4. 验收（每步都要数字）

1. 同 prompt 同 seed 各 4 张：4 步 v2.0 vs 现有 8 步 DMD vs 35 步基线。
   - 记录：耗时/张（含与不含模型加载）、落盘文件大小、你的主观判定。
2. 数字/文字牌测试（"62% / 38%" 这类）：4 步 v2.0 应比 lodestones 版更准（对方自测口径）。
3. 角色 LoRA 叠加顺序 accel→char 已定；换 4 步后 char 强度（0.6）要重测一档 0.4/0.6/0.8。
4. 放大链：832×1216 → 1664×2432 样例 1 张，验证是否糊/脸崩。

## 5. 不做 / 风险

- **不迁原生 MOSS 主链**：0.37→0.42 需升级整包（依赖 torch 2.13 等），收益只是少一个插件；真要迁，先影子双跑。
- Tile 控制权重是 non-commercial research 许可 —— 自用无碍，别商用。
- 蒸馏加速与角色 LoRA 共用 QC：CFG 1 下角色 LoRA 的影响和 CFG3 不同，别照搬 0.6 的旧手感。

## 6. 实施结果（2026-12-29 17:10–17:40 实测）

| 项 | 结果 |
|---|---|
| accel 换 4 步 v2.0（steps4/CFG1/euler+simple） | 已上线（PID 19396→15564→23404→4868 重启链） |
| 单变量 A/B：换 4 步后默认角色 LoRA 仍加载 82 键失败（旧文件） | 首张 330s（含加载），同参后续 11.9s |
| 角色 LoRA 换 `MossM4lfoid.qkvsplit`（拆分 q/k/v，492 keys） | **lora key not loaded 归零**（旧 82×2），采样 9.3s |
| 3 步草案（`"draft": true` → `lora_3step` + 3 步） | comfy 采样 7.6s（4 步对照 9.1s，−16%）；端到端 16.0s vs 13.7s（队列抖动）；画面可用作预览，无畸变 |
| 经验 | **换 LoRA 组合/切模式后首张要多等 ~2 分钟**（重贴 5.1GB int8 模型），连发同参 9–12s/张 |

代码改动（wb_api.py）：`_accel_for()`、`_effective_image_params(draft=)`、`build_workflow` 用 `_accel_for`、
h_image/`_task_make_image_job`/job_public/队列 payload 加 `draft` 字段。
config：`defaults.accel.draft = {name: moss\lora_3step.safetensors, steps: 3}`。
备份：`config.json.bak_*_pre_4step`、`config.json.bak_*_pre_qkvsplit`。
