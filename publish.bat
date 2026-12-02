@echo off
:: One-click publish to GitHub.  Usage:  publish.bat   or   publish.bat "what you changed"
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\publish.ps1" %*
set "RC=%errorlevel%"
if not "%PUBLISH_NOPAUSE%"=="1" pause
exit /b %RC%
