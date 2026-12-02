@echo off
setlocal EnableExtensions
cd /d "%~dp0"
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem First start on a fresh copy: run the setup automatically.
if not exist ".venv\Scripts\python.exe" (
    echo [%time:~0,8%] First start - running setup.bat ...
    call "%~dp0setup.bat" nopause
    if errorlevel 1 (
        echo [%time:~0,8%] Setup failed. See the messages above.
        pause
        exit /b 1
    )
)

echo [%time:~0,8%] Starting SessionForge ...
echo ------------------------------------------------------------
".venv\Scripts\python.exe" app\main.py
set "EXITCODE=%errorlevel%"
echo ------------------------------------------------------------
echo [%time:~0,8%] SessionForge ended with exit code %EXITCODE%.
if not "%EXITCODE%"=="0" echo Something went wrong. Please look at the files in the "logs" folder.
pause
exit /b %EXITCODE%
