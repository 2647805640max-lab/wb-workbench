@echo off
cd /d <WB_ROOT>
cloudflared.exe tunnel --url http://127.0.0.1:8210 --no-autoupdate > <WB_ROOT>\cloudflared-tunnel.log 2>&1