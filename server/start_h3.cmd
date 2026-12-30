@echo off
REM Start MiniMax H3 ComfyUI on 127.0.0.1:8191 (dynamic VRAM; do not disable).
REM ASCII + CRLF only.
cd /d <COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI
<COMFYUI_DIR>\ComfyUI_windows_portable\python_embeded\python.exe -s main.py --port 8191 > <WB_ROOT>\logs\h3.log 2>&1
