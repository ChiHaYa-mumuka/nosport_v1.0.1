# -*- coding: utf-8 -*-
"""子进程调用的小工具：GUI（pythonw）下绝不弹黑色控制台窗口。

为什么需要它：
    pythonw 启动时没有控制台，但每起一个 powershell / tasklist 子进程，
    Windows 都会给它分配一个新的控制台窗口 —— 表现就是屏幕上不停地闪黑框，
    点登录那段时间尤其明显（等小程序回连时每秒都在探测进程）。
    CREATE_NO_WINDOW 让子进程不建控制台，一行参数就能根治。
"""
from __future__ import annotations

import os
import subprocess

CREATE_NO_WINDOW = 0x08000000
IS_WIN = os.name == "nt"


def hidden_kwargs() -> dict:
    """给 subprocess.* 用的「不弹窗」参数。非 Windows 返回空 dict。"""
    return {"creationflags": CREATE_NO_WINDOW} if IS_WIN else {}


def run_hidden(args, **kw) -> subprocess.CompletedProcess:
    """subprocess.run 的不弹窗版本。调用方传的 creationflags 优先。"""
    flags = kw.pop("creationflags", 0)
    if IS_WIN:
        flags |= CREATE_NO_WINDOW
    return subprocess.run(args, creationflags=flags, **kw)


def popen_hidden(args, **kw) -> subprocess.Popen:
    """subprocess.Popen 的不弹窗版本。"""
    flags = kw.pop("creationflags", 0)
    if IS_WIN:
        flags |= CREATE_NO_WINDOW
    return subprocess.Popen(args, creationflags=flags, **kw)
