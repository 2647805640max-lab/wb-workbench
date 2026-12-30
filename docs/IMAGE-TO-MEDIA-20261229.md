# 生图 → 影像：MOSS / Qwen-Image 2.1 / MiniMax H3 落地记录（2026-12-29）

状态：已落地、已安装到手机（vc95 / 0.0.14），三引擎均经工作台正式接口端到端出片通过。
本篇只记实测过的事实；未跑过的项目单列在「未验证 / 限制」。

## 1. 结果速览

| 引擎 | 入口/实例 | 加速方式 | 关键能力 | 实测（工作台 8210 正式接口） |
|---|---|---|---|---|
| MOSS-Image SFT | ComfyUI 8192（旧） | 4 步 v2.0 蒸馏 LoRA + 用户 LoRA | 文生图，中文提示词，1024² | 4 步完成 299.9s（冷加载含从 Qwen 切回），PNG 1,101,381 B |
| Qwen-Image 2.1 | ComfyUI 8192（与 MOSS 共用） | LightX2V Lightning **4 步** LoRA | 文生图 1024²；上传 1–4 张参照图（编辑/多图）；叠加 LoRA（最多3） | 参照图+LoRA 4步/CFG1 完成 28.2s，PNG 1,584,540 B |
| MiniMax H3 | 独立 ComfyUI 8191（<COMFYUI_DIR> 0.30.0） | Turbo LoRA：i2v 4步可切 8步；r2v 固定 4步 | 图生视频（首帧/文生/参考），带立体声，640² 约4s | i2v 4步完成 151.2s，MP4 739,193 B，107帧/640²/24fps |

用户要求「基础都走4步蒸馏」的落实：MOSS=4 步；Qwen=4 步 Lightning；H3 I2V 默认 4 步（可一键切 8 步）、R2V 固定 4 步。H3 I2V 4 步的取舍见 §5。

## 2. 权重与来源（全部走国内源，未走代理；SHA-256 全部核对）

下载源：ModelScope（`www.modelscope.cn`）。最初试 hf-mirror/aria2，Xet 限速且中途断流；改用 ModelScope + 按 aria2 `.aria2` 控制文件位图补齐缺失的 1MiB 分片，5 个文件全部通过 SHA-256（工具：`state/resume_aria2_ms.py`，日志 `state/resume_aria2_ms.out`）。失败的 `.hfpartial` 临时文件（12.28GB）已删除。

| 用途 | 路径 | 字节 | SHA-256 |
|---|---|---|---|
| Qwen2.1 DiT int8 | `E:\qwen_image_2_1\diffusion_models\qwen_image_2.1_int8_convrot.safetensors` | 7,256,783,064 | `cb74113cb03faecd79611b01fd7fd642f0aa60d6f0b95086abee214d75eaa57d` |
| Qwen2.1 文本编码器 | `E:\qwen_image_2_1\text_encoders\qwen3vl_8b_w4a8.safetensors` | 6,312,105,364 | `7754425e55e7bea2bfde4dde59a4cc236cb44e5ee9c215ea66ef8d47012824eb` |
| Qwen2.1 VAE | `E:\qwen_image_2_1\vae\qwen_image_2.1_vae_bf16.safetensors` | 675,509,688 | `bb21f7473051e1ac368515dd3f2e15cd44d7a11748ee8823e1ddca3e4876b7c9` |
| Qwen Lightning 4步 LoRA | `<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras\qwen21\qwen_image_2.1_lightning_4step.safetensors` | 67,144,280 | `53c69320d4163da51032f90275074028cb098556039c72b45f8dce9f0f9e34a3` |
| H3 fl2v 4步 Turbo | `<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras\h3\minimax_h3_fl2v_turbo_4step_v0.1.safetensors` | 314,878,200 | `3a069f26fbc33f377a60dc72dd9e15f2aa42aa1d1b44915fded835716672dd36` |
| H3 fl2v 8步 Turbo v1.0 | `...\loras\h3\minimax_h3_fl2v_turbo_8step_v1.0.safetensors` | 364,638,304 | `8e05b7b982c3aff7deb692a188c8a8d8acaeff8a12abfe1aeac822fb8ee3f0b7` |
| H3 ref2v 4步 Turbo | `...\loras\h3\minimax_h3_ref2v_turbo_4step_v0.1.safetensors` | 306,731,560 | `9ea3bd3a6aac22994153e294cf1ecab0a8766fc0f8d056ace645a01d1a6a4daf` |

来源仓库：`Comfy-Org/Qwen-Image-2.1`（ComfyUI 官方格式）、`lightx2v/Qwen-Image-2.1-Lightning`、`Kijai/MiniMax-H3_comfy`。H3 基础权重（fl2va/ref2va/CLIP/VAE）为本机原有，未重下。

Qwen VAE/文本编码器/Voice 路径只在 ComfyUI 8192 的既有 `flux2_klein` 模型根下暴露；无需改 extra_model_paths.yaml，8192 直接识别到上述文件。

## 3. 后端改动

文件：
- 新增 `media_gen.py`（工作流构造、参照图解析、LoRA 白名单、H3 运行器）。
- `wb_api.py`：`/api/image` 新引擎入口、`/api/image/models`、`/api/job/{id}/video`、`/api/job/{id}/image?fmt=mp4`、`job_public`/`/api/images` 扩展、`/api/models` 追加 `image_models`、vram_check 对自管 8191 的修正。
- `jobstore.py`：扩展字段随 `meta` JSON 持久化（不改表结构；`_row_to_job` 回填；`recent()` 带 meta）。
- `config.json`：新增 `media` 段（qwen/h3/loras_roots），`media.h3.default_steps=4`。
- `start_h3.cmd`：启动 <COMFYUI_DIR> 到 `127.0.0.1:8191`（动态 VRAM；勿加 `--disable-dynamic-vram`）。

### 3.1 请求字段（POST /api/image）

```
engine: "moss"(缺省) | "qwen21" | "h3"（兼容 moss-image / qwen / qwen2.1 / minimax 等别名）
refs: ["data:image/jpeg;base64,...", ...]   # 最多4；MOSS忽略，Qwen全用，H3取第1张
loras: [{name, strength}]                  # 最多3，强度0..1.5；name 必须真实存在于白名单根
h3_mode: "i2v"(默认) | "t2v" | "r2v"       # 仅 h3
duration: 3..10 秒（默认4；按官方 17k+5 网格换算帧数：3→73、4→107、5→124）
steps: Qwen强制4；H3 4或8（r2v强制4）；MOSS沿用旧口径
```

- MOSS 不传 `loras` 时完全沿用旧行为（4步加速 + 默认 Malfoid 0.6 + 触发词）；显式传 `loras` 时仅挂加速+所列用户 LoRA（列表含 Malfoid 会保留 `M4lfoid` 触发词）。`loras: []` 表示不要用户 LoRA。
- Qwen 固定 `steps=4, cfg=1.0, euler/simple`，链：UNET → Lightning4 → 用户 LoRA… → QwenImage21Cache → KSampler；输出尺寸 `resolution`（默认1024，t2i 1024²；有参照图时跟随第1张比例，面积约 resolution²）。
- 参照图在服务端用 data URL 解码、PIL 校验、转 RGB、最长边≤1600、PNG 落盘 `state/refs/<sha16>.png`（按源字节 sha 去重）；FIFO 队列按需上传到 ComfyUI `/upload/image`。
- LoRA 白名单根：Qwen/MOSS = <COMFYUI_DIR>\...\models\loras + <COMFYUI_DIR>\...\models\loras + <COMFYUI_DIR>\...\models\loras；H3 = <COMFYUI_DIR>\...\models\loras。qwen21 根下实际可用的用户 LoRA 为 7 个（`qwen21_nsfw\*`）；加速 LoRA 与 MOSS 未拆分旧件 `MossM4lfoid.safetensors` 被拒。
- 返回：`job_public` 追加 `engine, kind, loras, ref_count, has_video, video_url, duration, fps, resolution, h3_mode`；视频 job 同时有封面 `image_url`。历史 `/api/images` 同样带 `engine,kind,has_video,video_url,h3_mode`。收藏视频返回 400 `E_VIDEO_FAV`。

### 3.2 H3 运行与显存

- 8191 独立 ComfyUI；`media_gen.run_h3` 在提交前向 8192/8193/8191 发 `/free`，拿命名互斥体，要求文本模型不在跑；用 WS 看进度并轮询 history 收尾；用 `/view` 取 MP4 落 `state/videos/<jid>.mp4`；用 cv2 抽首帧落 `state/images/<jid>.png` 作封面。
- MOSS/Qwen 跑前会 `/free` 8191；`comfy_free()` 切回文本时会先 `/free` 8192/8191/8193，再**停掉空闲的 8192/8193/8191/8188 ComfyUI 进程**。原因：实测这些进程即使 `/free` 仍各自保留 pinned staging 池，叠加后 Strata 加载报 `mapped staging allocation failed [pinned-memory-exhausted]` 起不来（23:35 实测文本切回失败；只停 8191/8192/8193 仍失败，再停旧 8188 后 68s 成功）。8192 再由 `switch_mode("image")` 启 `start_comfy.cmd`（实测 52.7s 就绪）；8191 由 `run_h3` 自动执行 `start_h3.cmd` 并等端口就绪（按需拉起）；8193/8188 不再自动拉起。完整 image→text 切换实测 **74.0s** 成功，最终 GPU 7.3GB 由 Strata 占用、端口仅 8210+18102。
- H3 8191 自动拉起：`media_gen.run_h3` 探测不到 8191 时调用 `_start_detached(start_h3.cmd)` 并轮询最多 90s。此路径已实现；端到端用例是在 8191 已运行状态下测的，自动拉起分支本身未单独跑整条视频（重启电脑后第一次用 H3 若 90s 内未就绪，会明确报错提示看 logs/h3.log）。
- **修正的 bug**：`vram_check` 原先只要 8191 在监听就拒绝 MOSS/Qwen；现在 8191 是自管 H3（提交前已 `/free`），不再按「外来 ComfyUI」拦，其它端口照旧拦。
- H3 实测三条（直接对 8191；详见 `docs/H3-TEST-20261229.md`）：

| 模式/步数 | 提交→完成 | 输出 | 音轨/解码 | 观感 |
|---|---|---|---|---|
| i2v 4步（冷加载） | 136.3s | 712,469 B；640²/107帧/24fps/4.458s | AAC-LC 32k 立体声 -13.9dB；cv2 107/107 | 可用；推镜猛，末段略蜡质（锐度 325→102） |
| i2v 8步 | 225.3s | 550,135 B；同规格 | -14.1dB；107/107 | 最稳；首帧 PSNR 28.86（4步 28.07），时间变异 CV 0.031（4步 0.145） |
| r2v 4步 | 127.2s | 301,745 B；同规格 | -14.1dB；107/107 | 可用；更软更暗，构图与参考差异大（参考条件而非首帧） |

SaveVideo 的平铺 `format=mp4,codec=h264,encoding=re-encode,crf=24` 在 0.30.0 被接受；`outputs` 形如 `{"12":{"images":[{"filename":"wb_h3_....mp4",...}],"animated":[true]}}`。

## 4. 手机端（vc95 / 0.0.14）

- 构建脚本 `_phone_pull/e2e_build/build_vc95.py`；产物 `_phone_pull/wb_vc95_signed.apk`，**122,920,946 B**，SHA-256 `b5880086cedf6292bc284757d9797cf5170699cd33ad02ecfd0d5ac2331f8a99`，versionCode 95 / versionName 0.0.14，签名证书 SHA-256 `0ff975...c6f4`（与 vc94/历史一致）。已 `adb install -r` 到 7b557194（23127PN0CC）成功。
- UI（`_phone_pull/wb_dec_vc87/assets/ui`）：底栏/标题「生图」→「影像」；顶部三引擎卡片；Qwen 参照图按钮/缩略图、7 个用户 LoRA 勾选 + 强度滑块（最多3）；MOSS 默认步数/CFG 4/1，默认 Malfoid 0.6 且默认不显式传 loras（保留旧触发词），改强度/取消/加其它才显式传；H3 方式(I2V/T2V/R2V)、比例、时长、速度(4步默认/8步稳)、单张上传；视频结果 `<video controls playsinline poster=...>`；图库/详情按视频渲染并移除收藏/保存；历史回放透传 engine/kind/h3_mode 并清旧参照图。
- 原生（smali，vc87 解包树）：
  - `PcShell.imageBytes`：fmt 白名单新增 `mp4`；响应上限 32MiB→64MiB；Content-Type 接受 `video/`（同时保留 `image/`）。
  - `LocalServer.handle`：通用请求体上限 1MiB→8MiB（`/api/pc/image` 携带 base64 参照图所需；chat/save-image 仍 24MiB，upload 仍 8MiB）。
  - 手机播放仍走既有 `/api/pc/job/image?id=<id>&fmt=mp4` → PC `/api/job/<id>/image?fmt=mp4`；未新增原生路由。
- 测试：
  - `tests/test_media_gen_20261229.py`：`49 passed, 56 subtests passed`（exit 0）。
  - `node --check` pc-image.js / pc-chat.js / test_phone_ui_20261229.mjs：exit 0。
  - `scripts/test_phone_ui_20261229.mjs --only=static`：PASS 29 / FAIL 0。
  - Edge headless 影像 E2E（临时副本 `%TEMP%\wb_ui_image_smoke.mjs --only=image`）：PASS 58 / FAIL 0（MOSS 默认payload、Qwen 2 张参照图压缩/3 LoRA/无negative、H3 i2v/t2v payload、视频渲染、历史回放等）。截图断言未跑（需要额外 shot 文件），不计入失败。
- 真机证据（`state/media_evidence/`）：
  - `phone_02_top.png`：影像页、三引擎卡片、MOSS 默认 4步/CFG1、Malfoid@0.6、4步蒸馏标签。
  - `phone_03_gallery.png`：最近作品出现 H3 视频（▶ 角标）、Qwen 绿苹果、MOSS 茶壶、旧图。
  - `phone_04_video_stage.png` / `phone_05_video_loaded.png` / `phone_07_video_playing.png` / `phone_08_*png`：真机 WebView 通过原生代理加载 H3 MP4（原生 proxy 返回 video/mp4），播放器显示 `0:00 / 0:04`、画面随播放推进（苹果由小变大），无保存/收藏按钮。
  - `phone_09_qwen_form.png` / `phone_10_qwen_ref.png`：Qwen 页 7 个 LoRA、1–4 张、4步 Lightning 说明、参照图按钮；`phone_11_file_picker.png` 与 `dumpsys activity` 证据：点「上传参照图」打开系统 `com.android.photopicker/.hyper.HyperMainActivity`，返回键回到 App。

### 4.1 工作台正式接口 E2E（`state/media_e2e_20261229.py`，报告 `state/media_evidence/media_e2e_report.json`）

| 引擎 | job | 关键参数 | 耗时 | 文件 | 结论 |
|---|---|---|---|---|---|
| MOSS | `603da470f80f` | Malfoid@0.6，4步 CFG1 | 299.9s（冷加载） | PNG 1024² 1,101,381 B；sha `071dc5c4...` | PASS；视觉：青瓷茶壶/编织垫/静物正常 |
| Qwen21 | `81af3f0a49f9` | 1 参照图 + q21_fix@0.3，4步 CFG1 | 28.2s | PNG 1024² 1,584,540 B；sha `85de371e...` | PASS；红苹果→绿苹果，窗/桌/构图保留 |
| H3 | `8b81540953e3` | I2V 4步，640²，4s，107帧，1 首帧 | 151.2s | MP4 739,193 B；sha `b63f7b3a...`；107帧全部 cv2 可解 | PASS；封面/视频/`?fmt=mp4` 字节一致；历史列表 kind=video、has_video；点赞返回 400 E_VIDEO_FAV |

接口层卫生：无效引擎/非法 LoRA 名/坏参照图/H3 缺图均返回 400 对应错误码；未知视频 404；`/api/job/<id>/video` 与 `/api/images` 的 token/查询令牌路径符合既有鉴权边界。

## 5. 取舍与未验证 / 限制

1. **H3 I2V 默认步数**：h3-test 建议默认 8（更稳、时间变异小），但用户明确「最好基础都 4 步」且 4 步成品完整、观感可用（运动更明显），故保留 **默认 4 步**；页面可一键切「8 步稳」。8 步耗时约 225s vs 4 步 136s（冷加载首条），按需选。
2. **H3 4 步的末段质量**：i2v 4 步后段纹理变软/略蜡质；8 步更稳。R2V 4 步更软更暗，且是 ref 条件生成（不保证首帧构图）。不要把 R2V 当 I2V 用。
3. **H3 8191 是按需进程**：切回文本/离开影像时会被停掉（释放 pinned memory）；H3 任务到来时 `run_h3` 会自动执行 `start_h3.cmd`（代码已实现；该自动拉起分支未单独跑完一条视频）。未加开机自启/计划任务。若 90s 内没起来，任务明确报「H3 实例未启动…」并提示看 logs/h3.log。切回文本后 ComfyUI 8192 也会被停，下次出图 `switch_mode("image")` 会重新启动（实测 52.7s 就绪，之后模型冷加载约 30–300s 视引擎）。
4. **T2V 未 GPU 实测**：工作流已实现且离线测试通过，但本机只真跑过 I2V/R2V。首次使用 T2V 先以 4 步验证。
5. **真机参照图选择未走完**：系统照片选择器能打开，但未在真机选一张图走完压缩/提交（为避免触碰用户相册）；浏览器 mock UI 与后端 8210 接口已分别验证。真机选图后首次提交建议观察一次。
6. **视频能力**：只支持生成后在 App 播放/查看；不支持保存到相册/收藏/分享（按钮已隐藏；收藏 API 拒绝视频）。原生代理整包缓冲 MP4（上限 64MiB）不支持 Range；当前 4s 640² 约 0.7MB。
7. **Qwen 分辨率**：T2I 固定 1024²；想竖/横图要让第一张参照图决定比例（输出面积约 1024²）。Qwen CFG=1，negative prompt 无效（UI 已隐藏负提示词）。
8. **Qwen LoRA 叠加**：最多3个用户 LoRA + 自动 Lightning；实际GPU只验证了 Lightning + q21_fix@0.3 一条；两条及以上的工作流仅离线节点测试通过。
9. **工作台模式切换**：H3 任务运行期间队列会占住、空闲巡看不会回切；测试结束已清 hold；文本模型会按原策略自动回来。若在 H3 用外部脚本直连 8191 且不走 wb_api，空闲巡看可能误判并 `/free`（本次 h3-test 首条就遇到但成片完整）；正常从 App 提交不会。
10. **公开仓**：只改本机生产目录 `<WB_ROOT>` 与手机 APK；`wb-workbench` 脱敏公开仓未同步、未 commit、未 push。

## 6. 回滚

- APK 回滚：重装旧包 `_phone_pull/wb_vc94_signed.apk`（vc94 / 0.0.13）即可恢复旧 UI/旧原生逻辑。
- 代码回滚（本次改动文件）：
  - 删除/回退 `media_gen.py`、`wb_api.py`、`jobstore.py`、`config.json`、`start_h3.cmd`。
  - config 改动前备份：`~\.agents\file-guard\671eceab7c0a971e508cb060e7c643bd\external\C\Users\user\projects\wb_pcapi\config.json`（以及运行前自建 `config.json.bak_20261229_1732_pre_qkvsplit` 仅旧基线）。
  - UI 源文件改动前备份同目录 file-guard（pc-image.js/css、index.html、pc-chat.js）；smali 备份（LocalServer.smali、PcShell.smali）。
- 权重不删也能回滚：配置/代码回退后旧的 MOSS 路径不受影响；8192 仍可只跑 MOSS。
- 8191 H3 进程：切回文本会自动停止；如需手动停止，按端口 8191 查 PID（只杀 `<COMFYUI_DIR>\...\python.exe`），不影响 8210/18102。

## 7. 2026-12-30 修复与复核（重要，覆盖上文若干实现细节）

2026-12-30 01:0x– 对后端做了团队制全量审查（报告见 `<TMP_DIR>\wb_backend_audit_20261230\report\FINAL-REPORT.md`；设计与不变量见 `docs/GPU-ARBITER-20261230.md`）。与本文上文不一致的地方以新文档/新代码为准：

1. **四模型切换收口到 `gpu_arbiter.py`**：文本共享租约、MOSS/Qwen/H3 独占租约；切换/取消/空闲回切/队列 workspace 全部走同一仲裁器；取消/超时会先 `cancel_prompt`（/queue delete → /interrupt）再 `/free`，确认后才释放租约。
2. **显存闸门改为预算判定**：不再「8192 PID 在持有者里就放行」；H3 提交前也过闸门；`/free` 失败/旧模型驻留/其它 GPU 占用 → 拒绝（E_VRAM），不加载。
3. **H3 不再绑定 8192**：`engine=h3` 任务直接切到视频工作区（停文本、/free 并停 8192/8193/8188 释放 pinned、预算、拉起 8191），不需要先启动 8192。MOSS/Qwen 会停掉 8191/8193/8188 释放 pinned（修复 H3→Qwen/MOSS 只 /free 留进程的 pinned 风险）。
4. **自动拉起**：`media.h3.start_wait_sec` 默认 240s；无脚本立即失败；检查 `_start_detached` 返回值；单次启动锁；`run_h3` 不再自取互斥体（外层租约）。
5. **包络收紧（显式 400 E_RANGE，不静默截断）**：MOSS 边长 ≤1280；Qwen resolution 512..1024；H3 边长 ≤640、duration 3..5、length 必须等于 `h3_frames(duration)`、steps 4/8（r2v 4）。`/api/image` 与 `/api/tasks kind=image` 共用 `media_gen.normalize_image_request`；客户端不能传 `ref_paths`；LoRA 必须与磁盘规范名逐字一致（大小写/尾随点绕过被拒）。放宽需改 `config.json` 的 media 包络键并先 live 验证。
6. **WS**：`_wait_h3` / `_await_ws` 在 WS 关闭时立即转 history 轮询（不再空转到 deadline）；`decode_refs` 移出事件循环、先查尺寸再 load。
7. **`/api/models/switch` 仍是过期死路**（Strata 仅一个预设、旧 official/heretic 权重已删），未在本次改动；`stop_llm.cmd` 已补杀 `strata.exe`。
8. 上文 §3.2「run_h3 提交前向 8192/8193/8191 发 /free」以新代码为准（8191 的卸载由租约/ensure 处理）；§5 的未验证项中 T2V、H3 自动拉起、video→text 等已在 2026-12-30 live 矩阵中验证（结果见 FINAL-REPORT）。
