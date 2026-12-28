@echo off
REM Switch the Strata model behind 127.0.0.1:18102 between the two kept models.
REM   abl = Qwen4-35B-A3B abliterated (UD-IQ4_XS)  -> production default, vision on
REM   tc  = ThinkingCap-Qwen4-35B-A3B (IQ4_XS)     -> token-efficient, text only
REM Both presets live in %APPDATA%\Strata\launch-presets\ .
setlocal
set "STRATA_UPDATE_FEED=<PROJECTS>\ops\moe_route\strata_feed_local"
set "S=<STRATA_DIR>/terminal/current/bin/strata.cmd"

if /I "%~1"=="abl" goto abl
if /I "%~1"=="tc" goto tc
if /I "%~1"=="thinkingcap" goto tc
echo usage: switch_strata_model.cmd abl ^| tc
exit /b 1

:abl
call "%S%" launch --preset qwen4-abl-128k --vision cpu --restart --yes --no-tui
exit /b %errorlevel%

:tc
call "%S%" launch --preset qwen4-tc-128k --restart --yes --no-tui
exit /b %errorlevel%
