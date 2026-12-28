@echo off
cd /d <WB_ROOT>
REM 2026-12-08: stdout moved from guard.log to guard.run.log
REM   old guard.log is held by a phantom handle (append -> 'file in use'),
REM   so this launcher could not start since 01:26. New filename, same logic.
REM   Reboot releases the old file.
python tunnel_guard.py >> <WB_ROOT>\guard.run.log 2>&1
