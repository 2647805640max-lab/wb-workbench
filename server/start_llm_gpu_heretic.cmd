@echo off
REM ============================================================
REM Qwen4-35B-A3B Heretic (abliterated/uncensored), LOCAL files only.
REM Source: <LLM_MODELS>\Qwen4-35B-A3B-Heretic-GGUF  (already downloaded, sha256 verified)
REM   Qwen4-35B-A3B-Heretic-IQ4_XS.gguf      33,578,446,560  single file
REM   mmproj-Qwen4-35B-A3B-Heretic-BF16.gguf    902,822,464
REM   mtp-Qwen4-35B-A3B-Heretic-Q4_K_M.gguf   1,271,279,424
REM NOTE: no engram/--ple table for Heretic -> --ple omitted on purpose.
REM n-cpu-moe 42 (memory note: heretic measured 36.7 tok/s at mo42).
REM If CUDA OOM on load, raise to 44. If VRAM free > 1200MB, drop to 40.
REM ASCII-only + CRLF on purpose: GBK console swallows LF and Chinese.
REM ============================================================
cd /d <KB_DIR>/scripts\llama_b12973
llama-server.exe ^
  -m "<LLM_MODELS>\Qwen4-35B-A3B-Heretic-GGUF\Qwen4-35B-A3B-Heretic-IQ4_XS.gguf" ^
  --mmproj "<LLM_MODELS>\Qwen4-35B-A3B-Heretic-GGUF\mmproj-Qwen4-35B-A3B-Heretic-BF16.gguf" ^
  --alias qwen4 --host 127.0.0.1 --port 18102 ^
  -ngl 99 --n-cpu-moe 42 -c 131072 -np 1 -ctk q8_0 -ctv q4_0 ^
  -t 16 --spec-type draft-mtp --spec-draft-n-max 2 ^
  -md "<LLM_MODELS>\Qwen4-35B-A3B-Heretic-GGUF\mtp-Qwen4-35B-A3B-Heretic-Q4_K_M.gguf" ^
  --flash-attn on --jinja ^
--slot-save-path "<WB_ROOT>\kv_slots" ^
  --reasoning-budget 2048 ^
  --reasoning-budget-message "Stop thinking now and give the final answer in Chinese." ^
  > <WB_ROOT>\logs\llm.log 2>&1
