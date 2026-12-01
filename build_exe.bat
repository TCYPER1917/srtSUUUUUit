@echo off
REM ===================================================================
REM  Builds dist\SRT-Suite\SRT-Suite.exe  (folder build, fast start)
REM ===================================================================
setlocal

set "HERE=%~dp0"
cd /d "%HERE%"

set "PY=%HERE%venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -m pip show pyinstaller >nul 2>&1
if not %errorlevel%==0 (
    echo Installing PyInstaller...
    "%PY%" -m pip install pyinstaller || goto :failed
)

echo Building %HERE%dist\SRT-Suite\SRT-Suite.exe ...
"%PY%" -m PyInstaller --noconfirm --clean SRT-Suite.spec || goto :failed

echo.
echo Done: %HERE%dist\SRT-Suite\SRT-Suite.exe
exit /b 0

:failed
echo.
echo [!] Build failed - see the messages above.
pause
exit /b 1
