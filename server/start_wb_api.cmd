@echo off
cd /d <WB_ROOT>
REM 2026-12-06: server --reasoning-budget raised 1024 -> 2048, so the client
REM reserve is raised to match. Otherwise max_tokens caps at 1536 first and
REM hard prompts burn all tokens on thinking, returning EMPTY content.
set WB_REASONING_RESERVE=2048
REM 2026-12-28: 公网 token-only 一律只读；只有已配对手机（设备 HMAC 签名）
REM 或本机请求算 owner。回退：改成 1 或删掉此行恢复旧行为。
set WB_PUBLIC_TOKEN_FULL=0
python wb_api.py >> <WB_ROOT>\logs\console.log 2>&1