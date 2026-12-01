@echo off
REM ===================================================================
REM  SRT Suite launcher  (no console window)
REM  Runs the app from the project virtual environment.
REM ===================================================================
setlocal

set "HERE=%~dp0"
cd /d "%HERE%"

if exist "%HERE%venv\Scripts\pythonw.exe" (
    start "" "%HERE%venv\Scripts\pythonw.exe" -m srt_suite.main %*
    exit /b 0
)

if exist "%HERE%.venv\Scripts\pythonw.exe" (
    start "" "%HERE%.venv\Scripts\pythonw.exe" -m srt_suite.main %*
    exit /b 0
)

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw -m srt_suite.main %*
    exit /b 0
)

echo.
echo [!] Could not find the virtual environment (venv\Scripts\pythonw.exe).
echo     Create it once with:
echo         python -m venv venv
echo         venv\Scripts\python.exe -m pip install -e ".[offline]"
echo.
pause
exit /b 1
