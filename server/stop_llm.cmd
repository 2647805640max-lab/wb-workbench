@echo off
REM Stop the text model (frees RAM, and VRAM if it was started with -ngl 99).
taskkill /IM llama-server.exe /F > <WB_ROOT>\logs\stop_llm.log 2>&1
REM 2026-12-30: 文本后端已迁到 Strata（18102）；旧脚本只杀 llama-server.exe，对 strata 无效。
taskkill /IM strata.exe /F >> <WB_ROOT>\logs\stop_llm.log 2>&1
taskkill /IM strata-vision.exe /F >> <WB_ROOT>\logs\stop_llm.log 2>&1
echo stop_llm done
