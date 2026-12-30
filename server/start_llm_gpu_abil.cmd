@echo off
REM [DEPRECATED 2026-12-29] Qwen3.6 weights were deleted; this script cannot start. Production path: start_llm_gpu_strata.cmd (Strata preset qwen4-abl-128k).
REM ============================================================
REM 破限版（abliterated）—— Qwen3.6-35B-A3B / Huihui abliterated
REM 与 start_llm_gpu.cmd 同为 drop-in 替换：alias 与端口不变，
REM 客户端（手机工作台 / CherryStudio）无需改配置。
REM
REM 来源：mradermacher/Huihui-Qwen3.6-35B-A3B-abliterated-GGUF
REM   IQ4_XS 18.94GB  sha256 eaf7e52f7298d7f7...  (已校验)
REM   mmproj-f16 0.90GB  (视觉输入保留)
REM
REM 与旧版差异：权重比 UD-IQ4_XS 大 1.2GB，故 --n-cpu-moe 31 -> 33
REM   若加载时报 CUDA OOM，把 33 提到 35 再试；若显存还有余量
REM   （nvidia-smi < 7300MiB）可回落到 32。
REM
REM IMPORTANT: ComfyUI 不能同时跑（8GB 显存二选一）。
REM ============================================================
cd /d <KB_DIR>/scripts\llama_b12973
llama-server.exe ^
  -m "<LLM_MODELS>\Qwen3.6-35B-A3B-abliterated-GGUF\Huihui-Qwen3.6-35B-A3B-abliterated.IQ4_XS.gguf" ^
  --mmproj "<LLM_MODELS>\Qwen3.6-35B-A3B-abliterated-GGUF\Huihui-Qwen3.6-35B-A3B-abliterated.mmproj-f16.gguf" ^
  --alias qwen36 --host 127.0.0.1 --port 18102 ^
  -ngl 99 --n-cpu-moe 33 -c 16384 -np 1 -ctk q8_0 -ctv q8_0 ^
  --flash-attn on --reasoning off --jinja ^
  > <WB_ROOT>\logs\llm_abil.log 2>&1
