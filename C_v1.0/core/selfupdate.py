# -*- coding: utf-8 -*-
"""自己给自己换皮：下载好的新版本在程序退出后由一段 .cmd 覆盖 + 重启。

为什么要 .cmd 而不是 python：Nosport.exe 正在跑，windows 不允许覆盖自己；
只能先退出，再由外部进程拷文件。robocopy /E 是「覆盖同名、保留日志和配置」，
不用 /MIR（会把手动改过的配置一起删掉）。

2026-11-30 修的三个真 BUG（1.0.6～1.0.8 的软件内更新点了没反应 / 更新完还是旧版）：
1. `open(..., newline="\r\n")` 写、内容里又自带 "\r\n" → 落盘是 CR CR LF，
   cmd.exe 解析到括号块就崩，robocopy 一次都没跑。现在 newline="" 自己拼 CRLF。
2. 用了 `tasklist ... | findstr ...` 这种**管道**：DETACHED_PROCESS + CREATE_NO_WINDOW
   拉起时，管道那一步会让 cmd 静默退出（实测日志正好停在管道前一行）。改成「落盘再 findstr」。
3. `tasklist` 默认表格格式里没有逗号，`findstr /C:",PID,"` 永远匹配不到 → 直接开拷。
   改成 `/FO CSV` + 纯 PID 数字匹配。

另加：robocopy 失败（杀软占着 exe）重试最多 20 次；全过程写 %TEMP%\nosport-update.log。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time

LOG_NAME = "nosport-update.log"
PID_NAME = "nosport-update-pid.txt"


def _bat_quote(p: str) -> str:
    return '"%s"' % str(p).replace('"', "")


def _robo(staged: str, app: str) -> str:
    # /IS /IT：连「同名同大小同时间」的文件也覆盖 —— robocopy 默认会跳过它们，
    # 实测 3 字节对 3 字节（同一秒写入）时返回 0 且一个文件都不拷。
    return ("robocopy %s %s /E /IS /IT /R:2 /W:1 /NFL /NDL /NJH /NJS /NP"
            % (_bat_quote(staged), _bat_quote(app)))


def build_installer(staged_dir: str, app_dir: str, pid: int,
                    exe_name: str = "Nosport.exe", restart: bool = True) -> str:
    """写一个 .cmd：等 pid 退出 → robocopy 覆盖（失败重试）→ 重启 → 删自己。"""
    staged_dir = os.path.abspath(staged_dir)
    app_dir = os.path.abspath(app_dir)
    exe = os.path.join(app_dir, exe_name)
    tmp = tempfile.gettempdir()
    log = os.path.join(tmp, LOG_NAME)
    pidf = os.path.join(tmp, PID_NAME)
    fd, path = tempfile.mkstemp(prefix="nosport-update-", suffix=".cmd")
    os.close(fd)
    r = _robo(staged_dir, app_dir)
    lines = [
        "@echo off",
        "setlocal",
        f'set "LOG={log}"',
        f'set "PIDF={pidf}"',
        f'echo ==== %DATE% %TIME% start pid={pid} ==== >>"%LOG%"',
        f'echo [upd] staged={staged_dir} >>"%LOG%"',
        f'echo [upd] app={app_dir} >>"%LOG%"',
        "",
        "set /a N=0",
        ":wait",
        # 无管道：tasklist 落盘，findstr 再读（DETACHED 下管道会让 cmd 静默退出）
        'if exist "%PIDF%" del /q "%PIDF%" >nul 2>nul',
        f'tasklist /FI "PID eq {pid}" /FO CSV /NH >"%PIDF%" 2>nul',
        f'findstr /C:"{pid}" "%PIDF%" >nul',
        "if errorlevel 1 goto copy",
        "ping -n 2 127.0.0.1 >nul",
        "goto wait",
        "",
        ":copy",
        f'{r} >>"%LOG%" 2>&1',
        "set RC=%ERRORLEVEL%",
        "",
        ":chk",
        "if %RC% LSS 8 goto start",
        "set /a N=%N%+1",
        'echo [upd] robocopy rc=%RC% failed, retry %N% >>"%LOG%"',
        "if %N% GEQ 20 goto start",
        "ping -n 3 127.0.0.1 >nul",
        "goto copy",
        "",
        ":start",
        'echo [upd] robocopy rc=%RC% try=%N% >>"%LOG%"',
        f'if not exist {_bat_quote(exe)} echo [upd] !! exe missing >>"%LOG%"',
    ]
    if restart:
        lines.append(f'if exist {_bat_quote(exe)} (start "" /D {_bat_quote(app_dir)} {_bat_quote(exe)})')
    lines += [
        'echo ==== end ==== >>"%LOG%"',
        'if exist "%PIDF%" del /q "%PIDF%" >nul 2>nul',
        'del "%~f0"',
    ]
    # 关键：newline="" 不做任何换行转换，自己拼 CRLF
    with open(path, "w", encoding="mbcs", errors="replace", newline="") as f:
        f.write("\r\n".join(lines) + "\r\n")
    return path


def launch_installer(bat_path: str) -> None:
    """把 .cmd 拉起来（程序退出后它继续跑）。

    绝对不能用 DETACHED_PROCESS：实测在那个旗标下 cmd 里的 tasklist / findstr 之类
    控制台程序一个字节都写不出来（tasklist 重定向到文件是 0 字节 → findstr 判定
    「进程已退出」→ 立刻开拷 → 覆盖失败）。只用 CREATE_NO_WINDOW，
    cmd 自己带一个隐藏控制台，父进程退出后照跑。
    """
    flags = 0
    for name in ("CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= int(getattr(subprocess, name, 0))
    subprocess.Popen(["cmd", "/c", bat_path], close_fds=True,
                     creationflags=flags, cwd=os.path.dirname(bat_path) or None)


def wait_for_staged_stable(staged_dir: str, tries: int = 20) -> bool:
    """robocopy 前确认文件数不再变化（解包刚结束时有杀软在扫）。"""
    last = -1
    for _ in range(tries):
        n = sum(len(fs) for _, _, fs in os.walk(staged_dir))
        if n == last and n > 0:
            return True
        last = n
        time.sleep(0.25)
    return last > 0