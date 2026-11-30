# -*- coding: utf-8 -*-
"""装脚本回归测试（不弹窗、不需要界面）。

python tests/test_selfupdate.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "core"))

import selfupdate  # noqa: E402


def _setup():
    base = tempfile.mkdtemp(prefix="su-")
    stage = os.path.join(base, "files")
    app = os.path.join(base, "app")
    os.makedirs(os.path.join(stage, "_internal"))
    os.makedirs(os.path.join(app, "_internal"))
    open(os.path.join(stage, "Nosport.exe"), "wb").write(b"NEW-EXE")
    open(os.path.join(stage, "_internal", "x.dll"), "wb").write(b"NEW-DLL")
    open(os.path.join(app, "Nosport.exe"), "wb").write(b"OLD-EXE")
    open(os.path.join(app, "_internal", "x.dll"), "wb").write(b"OLD-DLL")
    return stage, app


def t1_only_crlf():
    stage, app = _setup()
    bat = selfupdate.build_installer(stage, app, pid=999999, restart=False)
    raw = open(bat, "rb").read()
    assert b"\r\r\n" not in raw, "CR CR LF 会让 cmd 解析崩溃"
    assert raw.count(b"\r\n") > 10
    txt = raw.decode("mbcs", "replace")
    assert "|" not in txt, "DETACHED 下管道会让 cmd 静默退出"
    assert "robocopy" in txt and "findstr" in txt and "ping -n" in txt
    assert 'start "" /D' not in txt, "restart=False 不该有重启行"


def t2_copies_and_self_deletes():
    stage, app = _setup()
    bat = selfupdate.build_installer(stage, app, pid=999999, restart=False)
    selfupdate.launch_installer(bat)
    for _ in range(40):
        if open(os.path.join(app, "Nosport.exe"), "rb").read() == b"NEW-EXE":
            break
        time.sleep(0.5)
    assert open(os.path.join(app, "Nosport.exe"), "rb").read() == b"NEW-EXE", "exe 没被替换"
    assert open(os.path.join(app, "_internal", "x.dll"), "rb").read() == b"NEW-DLL"
    for _ in range(20):
        if not os.path.exists(bat):
            break
        time.sleep(0.5)
    assert not os.path.exists(bat), "脚本没自删"
    log = os.path.join(tempfile.gettempdir(), selfupdate.LOG_NAME)
    body = open(log, encoding="mbcs", errors="replace").read() if os.path.exists(log) else ""
    assert "[upd] app=" in body and "==== end ====" in body, "日志没走完：" + body[-300:]


def t3_waits_for_pid():
    """进程还活着时不拷；它一退出就拷。"""
    stage, app = _setup()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"])
    bat = selfupdate.build_installer(stage, app, pid=child.pid, restart=False)
    selfupdate.launch_installer(bat)
    time.sleep(1.5)
    assert open(os.path.join(app, "Nosport.exe"), "rb").read() == b"OLD-EXE", "进程还在就开拷了"
    child.wait(timeout=20)
    for _ in range(40):
        if open(os.path.join(app, "Nosport.exe"), "rb").read() == b"NEW-EXE":
            break
        time.sleep(0.5)
    assert open(os.path.join(app, "Nosport.exe"), "rb").read() == b"NEW-EXE", "进程退出后没拷"


def main():
    tests = [t1_only_crlf, t2_copies_and_self_deletes, t3_waits_for_pid]
    bad = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:                       # noqa: BLE001
            bad += 1
            print("FAIL", t.__name__, "->", type(e).__name__, e)
    print("ALL PASS" if not bad else "%d FAILED" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())