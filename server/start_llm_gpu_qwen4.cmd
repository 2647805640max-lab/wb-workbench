@echo off
REM ============================================================
REM Qwen4-35B-A3B (unsloth UD-IQ4_XS, 2 shards) on llama.cpp b12973.
REM Alias is qwen4 (2026-12-05): llama-server DOES NOT validate the "model" field
REM   (verified: bogus / empty / qwen36 all accepted), so old clients that still
REM   send "qwen36" keep working. Only /props + /v1/models report the alias, and
REM   get_runtime_info reads that -> the model no longer calls itself qwen36.
REM ASCII-only + CRLF on purpose: GBK console swallows LF and Chinese.
REM
REM Flags verified against `llama-server.exe --help` (b12973).
REM
REM --reasoning-budget 1024 + --reasoning-budget-message
REM   MEASURED 2026-12-04: with thinking on, reasoning_effort=low burned the whole
REM   600-token max_tokens on reasoning and returned EMPTY content
REM   (finish_reason=length). There is NO request-level thinking budget in this
REM   build (no thinking_budget/reasoning_budget key in llama.dll), so the cap
REM   must be a server flag. The message makes the model wrap up and answer.
REM   -1 = unrestricted, 0 = end thinking immediately, N>0 = token budget.
REM
REM --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU
REM   -> the 10.7GB n-gram embedding table (engram) stays on SSD.
REM
REM --reasoning left at default (auto): thinking is switched PER REQUEST via
REM   chat_template_kwargs (agent.py / model_profile.py).
REM ============================================================
REM SPEED OPT (2026-12-04, measured 4x repeats, median tok/s on this machine):
REM   baseline                             22.64
REM   -ctk q8_0 -ctv q4_0 -t 16 +MTP(n=1)  29.02   +28.2%   <- adopted
REM   -t 16 +MTP(n=1)                      27.77   +22.7%
REM   -ctk q8_0 -ctv q4_0 +MTP(n=1)        25.23   +11.4%
REM   --moe-cache-mib 512/1024              10.5/11.3  -54%  (VRAM full, thrashing)
REM   --no-kv-offload                        7.62  -66%
REM   MTP head is EMBEDDED in the GGUF (no extra file downloaded).
REM
REM ---- 2026-12-06: PCIe SPILL IS THE REAL BOTTLENECK -----------------
REM Measured: llama-server Shared Usage (host-memory spill over PCIe),
REM   400-token generation, median of 3 runs, 65536 ctx, K q8_0 / V q4_0, MTP on:
REM     n-cpu-moe 28   spill 3378 MB   ~22-24 tok/s   (13 expert layers on GPU)
REM     n-cpu-moe 32   spill 1350 MB     38.4 tok/s   (9 on GPU)
REM     n-cpu-moe 34   spill  336 MB     35.5 tok/s   (7 on GPU, single sample)
REM     n-cpu-moe 36   spill  472 MB     42.1 tok/s   (5 on GPU, only 161 MB VRAM free)
REM     n-cpu-moe 37   spill  158 MB     39.8 tok/s   (4 on GPU)
REM     n-cpu-moe 38   spill  158 MB  38.5-41.4       (3 on GPU, 1506 MB VRAM free)
REM 128k ctx + K q4_0 / V q4_0 at moe 38: 42.3 tok/s, 715 MB VRAM free  <- ADOPTED
REM MTP A/B at moe 38: OFF 33.3 vs ON 38.5 tok/s -> keep draft-mtp
REM
REM ---- 2026-12-06 LATER: K q8_0 ADOPTED (6-variant A/B, 3 reps each) ----
REM Quality finding: the "early constraint" probe (instruction at the very top of a
REM long prompt) is LOST by K q4_0 and KEPT by K q8_0.
REM    k4v4 (K q4_0):      0/4 pass  -> starts by complaining the text is repetitive
REM    k8v4 (K q8_0):      4/4 pass  -> starts with the required word
REM    8 runs, no overlap -> real K-cache precision effect, not noise.
REM Speed (128k ctx, median tok/s of 3 prompts x 3 reps):
REM    k4v4 moe38   42.02 / 45.19 / 44.14    VRAM free 746
REM    k8v4 moe38   42.95 / 45.89 / 47.79    VRAM free 509
REM    k8v4 moe40   41.99 / 44.71 / 46.28    VRAM free 1091   <- ADOPTED (headroom)
REM    k8v4 64k     42.79 / 45.44 / 47.80    VRAM free 1506
REM WHY k8v4 is not slower despite the "no FA kernel for q8_0-q4_0" warning:
REM    attention promotes K/V to f16 before the kernel, so precision comes back to
REM    near-f16 -- that is also WHY the early constraint survives.
REM MTP draft-n-max 2/3 are SLOWER (39.8 / 34.95 overall; n=3 long dropped to 25.65).
REM    Keep --spec-draft-n-max 1.
REM moe40 instead of moe38: ~580 MB more free VRAM for ~1.2 tok/s, worth it with
REM    vision (mmproj) + long context in the same process.
REM Model: 41 blocks, 256 experts (8 active), 2 kv heads x 256 dims.
REM KV bytes: 64k k8v4 = 2.24 GB | 128k k4v4 = 3.09 GB | 128k k8v4 = 4.47 GB
REM dwm "3.2 GB VRAM" was a WDDM counter artifact; real committed = 599 MB.
REM ---- 2026-12-11: NEW MTP HEAD (unsloth Dec-7 release) ADOPTED ----
REM Sidecar MTP Q4_K (1.58GB, sha256 7f8c0bb4...) + --spec-draft-n-max 2.
REM Same-protocol A/B, 3 reps, steady-state medians (tok/s):
REM   old built-in n=1 : chat 39.78 math 44.54 code 45.09  (median 44.54)
REM   new Q8  n=2      : chat 38.23 math 48.34 code 47.35  (median 46.99)
REM   new Q4_K n=2     : chat 38.60 math 48.30 code 49.47  (median 48.30) <- ADOPTED
REM   new Q4_K n=3     : slower than n=2 -> keep n-max 2
REM   DFlash2 sidecar : acceptance 0.18-0.52, median 31 -> REJECTED (needs SGLang
REM     block verification + target hidden states; llama.cpp gives it nothing)
REM Gain is entirely on draft tokens 2-3 (mean accepted len 2.51 -> 3.07),
REM so n-max 1 would have been a no-op. VRAM 7006 -> 7805 MiB of 8188.
REM If CUDA OOM under long context: raise --n-cpu-moe to 41/42.
cd /d <KB_DIR>/scripts\llama_b12973
llama-server.exe ^
  -m "<LLM_MODELS>\Qwen4-35B-A3B-GGUF\Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf" ^
  --mmproj "<LLM_MODELS>\Qwen4-35B-A3B-GGUF\mmproj-F16.gguf" ^
  --alias qwen4 --host 127.0.0.1 --port 18102 ^
  -ngl 99 --n-cpu-moe 40 -c 131072 -np 1 -ctk q8_0 -ctv q4_0 ^
  -t 16 --spec-type draft-mtp --spec-draft-n-max 2 ^
  -md "<LLM_MODELS>\Qwen4-35B-A3B-GGUF\MTP\mtp-Qwen4-35B-A3B-Q4_K.gguf" ^
  --flash-attn on --jinja ^
  --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU ^
  --ple "<LLM_MODELS>\Qwen4-35B-A3B-GGUF\engram\Qwen4-35B-A3B-engram-Q8_0.gguf_file" ^
  --reasoning-budget 2048 ^
  --reasoning-budget-message "Stop thinking now and give the final answer in Chinese." ^
  --slot-save-path "<WB_ROOT>\kv_slots" ^
  > <WB_ROOT>\logs\llm.log 2>&1
