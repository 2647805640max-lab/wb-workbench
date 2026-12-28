@echo off
REM wb_pcapi text backend: Strata - Qwen4-35B-A3B (OFFICIAL, UD-IQ4_XS), 128K context, int8 KV, MTP on.
REM Rollback preset kept after the 2026-12-25 production switch to the abliterated build.
REM Same config as the 2026-12-19 A/B: pool-workers 6, vram-reserve 384, RAM keep 2 GiB, headroom 2 GiB.
REM STRATA_QWEN4_MTP_SIDECAR is needed here: without it a preset launch re-fetches the MTP from the network.
setlocal
set "STRATA_RAM_KEEP_GIB=2"
set "STRATA_RESIDENT_HEADROOM_GIB=2"
set "STRATA_QWEN4_MTP_SIDECAR=<LLM_MODELS>\Qwen4-35B-A3B-GGUF\MTP\mtp-Qwen4-35B-A3B-Q8_0.gguf"
"<STRATA_DIR>/terminal/current/bin/strata.cmd" launch --preset qwen4-prod-128k --restart --yes --no-tui >> "<WB_ROOT>\logs\strata_text.log" 2>&1
endlocal
