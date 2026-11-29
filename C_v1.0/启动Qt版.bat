@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist "logs" mkdir "logs"

where pythonw >nul 2>nul
if errorlevel 1 goto nopython

start "" /b pythonw "ui\qt_entry.py" 1>>"logs\stdout.log" 2>>"logs\stderr.log"

ping -n 4 127.0.0.1 >nul
tasklist /fi "imagename eq pythonw.exe" 2>nul | find /i "pythonw.exe" >nul
if errorlevel 1 goto died
exit /b 0

:died
echo.
echo [启动失败] 界面进程没起来。下面是 logs 里的最后几条：
echo ------------------------------------------------------------
powershell -NoProfile -Command "Get-Content 'logs\stdout.log','logs\stderr.log' -Tail 15 -Encoding UTF8 -ErrorAction SilentlyContinue"
echo ------------------------------------------------------------
echo 完整日志：%~dp0logs\stdout.log
echo 崩溃详情：%~dp0logs\crash.log
echo.
pause
exit /b 1

:nopython
echo [启动失败] 没找到 pythonw，请先装 Python 3.10+ 并勾选 Add python.exe to PATH
pause
exit /b 1
