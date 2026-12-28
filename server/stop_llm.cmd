@echo off
REM Stop the text model (frees RAM, and VRAM if it was started with -ngl 99).
taskkill /IM llama-server.exe /F > <WB_ROOT>\logs\stop_llm.log 2>&1
echo stop_llm done
