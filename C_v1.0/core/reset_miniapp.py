#!/usr/bin/env python3
"""强制冷启动：只结束小程序容器 WeChatAppEx.exe，绝不动 WeChat.exe。

为什么需要它
------------
hook 挂在 flue.dll 的 `AppletIndexContainer::OnLoadStart`，**每次小程序容器 load 才发一次**。
所以有两种情况连不上 9421：

1. 容器还活着、只是窗口被最小化/挡住后还原 —— 没有重新 load，OnLoadStart 不重发；
2. hook 起来的那一瞬间刚好错过这次 OnLoadStart（attach 竞态），这个实例就永远不会再发。

这时把容器全部结束掉，让微信下次进入小程序时**重新起一个 container**（= 冷启动），
OnLoadStart 必然重新触发。微信主进程 WeChat.exe 不用动。

用法
----
    python tools\\reset_miniapp.py            # 列出并结束所有 WeChatAppEx.exe
    python tools\\reset_miniapp.py --list     # 只看有哪些，不动手
    python tools\\reset_miniapp.py --wait 2   # 结束后等 2 秒再返回（给 GUI 留点余量）
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from dev_harness import alive, kill_pid  # noqa: E402
from procutil import run_hidden  # noqa: E402

EXE = "WeChatAppEx.exe"
# 微信主进程：4.x 叫 Weixin.exe，3.x 叫 WeChat.exe。从不清 —— 清了要重新扫码登录。
HOSTS = ("Weixin.exe", "WeChat.exe")


def log(*a):
    print("[reset]", *a, flush=True)


def list_pids(exe: str = EXE) -> list[int]:
    """列出某进程名的所有 pid（含 --type= 子进程）。"""
    ps = (f"Get-CimInstance Win32_Process -Filter \"Name='{exe}'\" | "
          "ForEach-Object { $_.ProcessId }")
    try:
        out = run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                         capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        log(f"列举失败: {exc}")
        return []
    pids = []
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return sorted(set(pids))


def reset(wait: float = 0.0) -> int:
    """结束所有小程序容器，返回结束掉的数量。"""
    pids = list_pids()
    if not pids:
        log("没有运行中的小程序容器（当前就是冷启动状态，直接进小程序即可）")
        return 0
    log(f"结束 {len(pids)} 个 {EXE}: {pids}")
    for pid in pids:
        kill_pid(pid)
    left = [p for p in pids if alive(p)]
    if left:
        log(f"⚠️ 还有 {left} 没退掉（权限/被保护），手动用任务管理器结束也行")
    else:
        log("✔ 容器已全部退出。现在重新打开小程序，日志里应出现 [hook] scene raw=… 与 [cdp] 回连 9421")
    log("微信主进程未动（" + "、".join(HOSTS) + " 都没碰）。")
    if wait > 0:
        time.sleep(wait)
    return len(pids)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="只结束小程序容器 WeChatAppEx.exe（强制冷启动）")
    ap.add_argument("--list", action="store_true", help="只列出，不结束")
    ap.add_argument("--wait", type=float, default=0.0, help="结束后额外等几秒")
    a = ap.parse_args()

    if a.list:
        pids = list_pids()
        log(f"{EXE}: {pids or '无'}")
        for host in HOSTS:
            log(f"{host}: {list_pids(host) or '（未运行）'}")
        return 0
    reset(a.wait)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
