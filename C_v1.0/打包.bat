@echo off
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1

echo ============================================================
echo  打包 Nosport 客户端（PyInstaller / onedir）
echo.
echo  产物：
echo    dist\Nosport\Nosport.exe
echo    AAA_official verion\Nosport-<版本>-win64-<构建号>.zip   （留档）
echo    ..\B_v1.0\downloads\Nosport-<版本>-win64-<构建号>.zip  （对外下载）
echo.
echo  构建号一定要往上加（b3 -^> b4 -^> b5 ...）：
echo  Cloudflare 会缓存 .zip，同名文件别人可能下到旧版。
echo ============================================================
echo.

set TAG=
set /p TAG=构建号（直接回车用 b4）:
if "%TAG%"=="" set TAG=b4

python runtime\_pack.py %TAG%
if errorlevel 1 (
  echo.
  echo [失败] 看上面的日志。
  pause
  exit /b 1
)

echo.
echo 打完记得登记版本（复制上面的命令到 B_v1.0 目录执行）：
echo   cd ..\B_v1.0
echo   python admin.py version set --ver 0.2.0 --url https://b.nosport.run/download/文件名.zip --sha256 上面的值 --size 上面的字节数 --policy soft --min-supported 0.1.5
echo.
pause
