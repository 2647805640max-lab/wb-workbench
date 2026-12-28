@echo off
REM Stop ComfyUI 8192 (MOSS-Image). Only stops the 8192 instance.
for /f "tokens=5" %%p in ('netstat -ano ^| findstr :8192 ^| findstr LISTENING') do taskkill /PID %%p /F > <WB_ROOT>\logs\stop_comfy.log 2>&1
echo stop_comfy done
