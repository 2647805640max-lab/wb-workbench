@echo off
REM wb_pcapi production text backend (2026-12-25): Strata - Qwen4-35B-A3B ABLITERATED (UD-IQ4_XS), 128K, int8 KV, MTP on.
REM Same engine (strata q4_lite 0.1.93), same port 18102; only the weights differ from the official preset.
REM Config: launch preset qwen4-abl-128k -> custom model qwen4-35b-a3b-custom-qwen4-35b-a3b-abliterated-ud-iq4-xs
REM         (files in <LLM_MODELS>\Qwen4-35B-A3B-abliterated-GGUF, sha256 verified against SHA256SUMS.txt).
REM Rollback: start_llm_gpu_strata_official.cmd (preset qwen4-prod-128k, official UD-IQ4_XS).
REM No STRATA_QWEN4_MTP_SIDECAR here: the custom run config already points --mtp at its prepared mtp-rt, the launch re-fetched nothing.
REM RAM env matters: with STRATA_RESIDENT_HEADROOM_GIB=2 the expert cache gets 1365 slots (measured 63-70 tok/s decode).
setlocal
set "STRATA_RAM_KEEP_GIB=2"
set "STRATA_RESIDENT_HEADROOM_GIB=2"
set "STRATA_UPDATE_FEED=<PROJECTS>\ops\moe_route\strata_feed_local"
REM 2026-12-27: --vision cpu must stay here. Without it the text-mode relaunch starts the engine with images off,
REM and any phone message that carries a picture gets HTTP 400 (server started without the vision encoder).
"<STRATA_DIR>/terminal/current/bin/strata.cmd" launch --preset qwen4-abl-128k --vision cpu --restart --yes --no-tui >> "<WB_ROOT>\logs\strata_text.log" 2>&1
endlocal
