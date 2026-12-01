@echo off
REM ===================================================================
REM  SRT Suite - terminal version (no GUI)
REM  Asks for the path, the model and the language, then writes SRT files.
REM  Run it by double-clicking, or from a terminal:
REM      SRT-Suite-cli.bat  [path] [--model base] [--language auto]
REM ===================================================================
setlocal

set "HERE=%~dp0"
cd /d "%HERE%"

set "PY=%HERE%venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%HERE%.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

REM UTF-8 so the Arabic prompts show correctly in cmd.
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"

"%PY%" "%HERE%tools\transcribe_cli.py" %*
set "RC=%errorlevel%"

REM Keep the window open only when started by a double-click.
echo %cmdcmdline% | "%SystemRoot%\System32\find.exe" /i "%~nx0" >nul
if not errorlevel 1 pause
exit /b %RC%
