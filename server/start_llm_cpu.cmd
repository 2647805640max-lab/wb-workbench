@echo off
REM [DEPRECATED 2026-12-29] Qwen3.6 weights were deleted; this script cannot start. Production path: start_llm_gpu_strata.cmd (Strata preset qwen4-abl-128k).
REM ============================================================
REM CPU-only mode: no VRAM used, can coexist with ComfyUI (but slow).
REM
REM DO NOT use -ngl 99 here: on an 8GB card it grabs 4-5GB VRAM
REM and an image job at the same time will freeze the whole machine
REM (2026-11-30 incident).
REM
REM Qwen3.6-35B-A3B UD-IQ4_XS weights are 17.7GB -> CPU-only needs all
REM of them resident. Machine has 31.6GB total and ComfyUI needs ~6GB,
REM so this path is for temporary use only.
REM Daily use: start_llm_gpu.cmd (-ngl 99 --n-cpu-moe 31, 35.7 tok/s).
REM ============================================================
cd /d <KB_DIR>/scripts\llama_b12973
llama-server.exe ^
  -m "<LLM_MODELS>\Qwen3.6-35B-A3B-GGUF\Qwen3.6-35B-A3B-UD-IQ4_XS.gguf" ^
  --mmproj "<LLM_MODELS>\Qwen3.6-35B-A3B-GGUF\mmproj-F16.gguf" ^
  --alias qwen36 --host 127.0.0.1 --port 18102 ^
  -ngl 0 -c 8192 -np 1 -ctk q8_0 -ctv q8_0 ^
  --flash-attn on --reasoning off --jinja ^
  > <WB_ROOT>\logs\llm.log 2>&1
