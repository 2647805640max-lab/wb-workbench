@echo off
cd /d <WB_ROOT>
REM 2026-12-06: server --reasoning-budget raised 1024 -> 2048, so the client
REM reserve is raised to match. Otherwise max_tokens caps at 1536 first and
REM hard prompts burn all tokens on thinking, returning EMPTY content.
set WB_REASONING_RESERVE=2048
python wb_api.py >> <WB_ROOT>\logs\console.log 2>&1