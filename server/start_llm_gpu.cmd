@echo off
REM [DEPRECATED 2026-12-29] Qwen3.6 weights were deleted; this script cannot start. Production path: start_llm_gpu_strata.cmd (Strata preset qwen4-abl-128k).
REM ============================================================
REM Abliterated build: Qwen3.6-35B-A3B / Huihui abliterated (IQ4_XS)
REM Drop-in replacement for the normal start script: same alias, same port.
REM Source: mradermacher/Huihui-Qwen3.6-35B-A3B-abliterated-GGUF
REM   IQ4_XS 17.64GB, mmproj-f16 0.84GB (vision kept)
REM
REM n-cpu-moe 33 because the weights are ~1.2GB bigger than UD-IQ4_XS.
REM If CUDA OOM on load, raise to 35. If nvidia-smi used < 7300 MiB, drop to 32.
REM
REM IMPORTANT: ComfyUI must NOT run at the same time (8GB VRAM, pick one).
REM Use POST /api/mode {"mode":"image"} to switch; it stops this first.
REM
REM NOTE: this file MUST be CRLF and ASCII-only.
REM   LF-only breaks the caret line-continuation, and Chinese comments under the
REM   GBK console code page swallow the line break and get run as commands.
REM ============================================================
cd /d <KB_DIR>/scripts\llama_b12973
llama-server.exe ^
  -m "<LLM_MODELS>\Qwen3.6-35B-A3B-abliterated-GGUF\Huihui-Qwen3.6-35B-A3B-abliterated.IQ4_XS.gguf" ^
  --mmproj "<LLM_MODELS>\Qwen3.6-35B-A3B-abliterated-GGUF\Huihui-Qwen3.6-35B-A3B-abliterated.mmproj-f16.gguf" ^
  --alias qwen36 --host 127.0.0.1 --port 18102 ^
  -ngl 99 --n-cpu-moe 33 -c 16384 -np 1 -ctk q8_0 -ctv q8_0 ^
  --flash-attn on --reasoning off --jinja ^
  > <WB_ROOT>\logs\llm.log 2>&1
