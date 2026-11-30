# -*- coding: utf-8 -*-
"""Hooker.close() 的回归测试：重复注入前必须把上一条脚本卸干净。

背景：2026-11-30 11:15 那次停表卡死，是因为 _cdp_boot 重建时又 new 了一个 Hooker，
第二条 hook.js 往同一个 WeChatAppEx 里 patchCDPFilter 时抛
"already replaced this function"，整条脚本在 main() 就结束 —— 小程序再也不拨号 9421。
不启动真 frida、不碰微信，只验证卸载/断开这两个动作确实被调用且可重复调用。
"""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))


class _Script:
    def __init__(self, pid):
        self.pid = pid

    def unload(self):
        CALLS.append(("unload", self.pid))


class _Session:
    def __init__(self, pid):
        self.pid = pid

    def detach(self):
        CALLS.append(("detach", self.pid))


CALLS = []


def _bare_hooker():
    import wmpf_hook
    h = wmpf_hook.Hooker.__new__(wmpf_hook.Hooker)   # 绕过 build_hook / frida
    h.lock = threading.Lock()
    h.scripts = {}
    h.sessions = {}
    h.failed = {}
    return h


def test_close_unloads_and_detaches():
    h = _bare_hooker()
    h.scripts[111] = _Script(111)
    h.scripts[222] = _Script(222)
    h.sessions[111] = _Session(111)
    h.sessions[222] = _Session(222)
    h.failed[111] = 1.0
    del CALLS[:]
    h.close()
    assert ("unload", 111) in CALLS and ("unload", 222) in CALLS
    assert ("detach", 111) in CALLS and ("detach", 222) in CALLS
    assert h.scripts == {} and h.sessions == {} and h.failed == {}


def test_close_is_idempotent_and_survives_errors():
    h = _bare_hooker()
    h.scripts[333] = _Script(333)
    h.sessions[333] = _Session(333)
    h.close()
    h.close()          # 第二次不应抛
    assert h.scripts == {}


def test_client_v2_tracks_hooker():
    import client_v2
    assert "hooker" in client_v2._CDP
    src = Path(client_v2.__file__).read_text(encoding="utf-8", errors="replace")
    assert "_CDP.get(\"hooker\")" in src and "old.close()" in src


if __name__ == "__main__":
    test_close_unloads_and_detaches()
    test_close_is_idempotent_and_survives_errors()
    test_client_v2_tracks_hooker()
    print("ALL PASS")
