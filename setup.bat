@echo off
setlocal EnableExtensions
cd /d "%~dp0"
chcp 65001 >nul 2>&1

rem ---------------------------------------------------------------
rem  SessionForge one-click setup (uv). Everything stays in this folder.
rem  Usage:  setup.bat            (pauses at the end)
rem          setup.bat nopause    (used by the PowerShell installer)
rem ---------------------------------------------------------------
set "NOPAUSE=0"
if /I "%~1"=="nopause" set "NOPAUSE=1"
set "UV_CACHE_DIR=%~dp0.uv_cache"
set "UV_PYTHON_INSTALL_DIR=%~dp0.tools\python"
set "UV_LINK_MODE=copy"
set "PYTHONUTF8=1"

call :ts "SessionForge setup started in %cd%"

rem --- Step 1: find uv (local copy first, then PATH)
set "UV="
if exist "%~dp0.tools\uv\uv.exe" set "UV=%~dp0.tools\uv\uv.exe"
if not defined UV (
    where uv >nul 2>nul
    if not errorlevel 1 set "UV=uv"
)
if not defined UV (
    call :ts "ERROR: uv was not found."
    echo         Install it with:  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    echo         or use the one-line installer from README.md, which does it for you.
    goto :fail
)
call :ts "Step 1/4  uv found: %UV%"
"%UV%" --version
if errorlevel 1 goto :fail

rem --- Step 2: virtual environment
if exist ".venv\Scripts\python.exe" (
    call :ts "Step 2/4  virtual environment already exists - keeping it"
) else (
    call :ts "Step 2/4  creating virtual environment (.venv) with Python 3.12 ..."
    "%UV%" venv .venv --python 3.12
    if errorlevel 1 (
        call :ts "Python 3.12 not available - trying any installed Python 3.10 or newer ..."
        "%UV%" venv .venv
        if errorlevel 1 goto :fail
    )
)

rem --- Step 3: dependencies
call :ts "Step 3/4  installing packages from requirements.txt ..."
"%UV%" pip install -r requirements.txt --python .venv\Scripts\python.exe
if errorlevel 1 goto :fail

rem --- Step 4: optional .env + requirement check
if not exist ".env" if exist ".env.example" (
    copy /y ".env.example" ".env" >nul
    call :ts "Created .env from .env.example (no secrets are needed; it is never uploaded to GitHub)"
)
call :ts "Step 4/4  checking requirements ..."
".venv\Scripts\python.exe" -m app.utils.preflight
if errorlevel 1 goto :fail

call :ts "SETUP FINISHED SUCCESSFULLY."
echo.
echo   Start SessionForge with:   run.bat
echo   or:                        .venv\Scripts\python.exe app\main.py
echo.
if "%NOPAUSE%"=="0" pause
exit /b 0

:fail
echo.
call :ts "SETUP FAILED - read the messages above. Nothing was changed outside this folder."
if "%NOPAUSE%"=="0" pause
exit /b 1

:ts
echo [%time:~0,8%] %~1
exit /b 0
