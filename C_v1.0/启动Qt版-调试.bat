@echo off
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
if not exist "logs" mkdir "logs"
echo [debug] console mode, close this window to stop.
python "ui\qt_entry.py"
echo.
echo [exit code] %ERRORLEVEL%
pause
