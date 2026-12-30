@echo off
REM wb_api launcher for manual use. The watchdog (watch_wb_api.py) starts python directly.
REM 2026-12-30: ASCII-only + CRLF (UTF-8 Chinese comments in .cmd were mis-parsed by cmd).
cd /d <WB_ROOT>
REM server reasoning budget 2048 -> client reserve 2048
set WB_REASONING_RESERVE=2048
REM public token-only is read-only; keep the explicit double guard
set WB_PUBLIC_TOKEN_FULL=0
python wb_api.py >> <WB_ROOT>\logs\console.log 2>&1
