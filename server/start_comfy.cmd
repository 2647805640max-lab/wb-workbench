@echo off
REM Start ComfyUI on port 8192 (MOSS-Image) alone.
REM Do not run the text model with -ngl 99 at the same time (8GB VRAM).
REM
REM 2026-12-02: bound to loopback only. (An experiment briefly added
REM   --listen 127.0.0.1,100.64.0.1 so the phone could open the CueForge
REM   mobile UI. That feature is shelved, so the extra listener is removed:
REM   ComfyUI has no auth, no reason to expose it on Tailscale.)
REM
REM Disable CueForge anonymous telemetry (privacy: personal data stays local).
set COMFYUI_MOBILE_TELEMETRY=0
REM
REM NOTE: MUST be CRLF + ASCII-only (LF breaks caret lines; Chinese comments
REM   get executed as commands under the GBK console code page).
cd /d <COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI
<COMFYUI_DIR>\ComfyUI_windows_portable\python_embeded\python.exe -s main.py ^
  --windows-standalone-build ^
  --port 8192 ^
  --reserve-vram 0.5 ^
  --enable-compress-response-body ^
  > <WB_ROOT>\logs\comfy.log 2>&1
