@echo off
REM ===================================================================
REM  SRT Suite launcher  (console visible - use this when something fails)
REM  Any error / traceback stays on screen.
REM ===================================================================
setlocal

set "HERE=%~dp0"
cd /d "%HERE%"

set "PY=%HERE%venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%HERE%.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

echo Using interpreter: %PY%
echo ---------------------------------------------
"%PY%" -m srt_suite.main %*
set "RC=%errorlevel%"
echo ---------------------------------------------
echo Exit code: %RC%
pause
exit /b %RC%
