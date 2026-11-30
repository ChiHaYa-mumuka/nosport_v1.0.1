# -*- coding: utf-8 -*-
"""全局「当前在干什么」总线：core 里任何地方 set_stage()，界面上那个小状态条跟着变。

为什么要有它：一键识别 / 等回连 / 读账号 / 开跑 这些阶段都发生在工作线程里，
日志只有 stdout.log 里能看到，用户界面上是一片静默 —— 别人电脑慢一点就会以为卡死。
这里只存一行文本 + 一行提示，代价极小。
"""
from __future__ import annotations

import threading
import time

_LOCK = threading.Lock()
_STAGE: tuple[str, str, float] = ("", "", 0.0)
_SUBS: list = []


def subscribe(fn) -> None:
    with _LOCK:
        if fn not in _SUBS:
            _SUBS.append(fn)


def unsubscribe(fn) -> None:
    with _LOCK:
        if fn in _SUBS:
            _SUBS.remove(fn)


def stage() -> tuple[str, str, float]:
    with _LOCK:
        return _STAGE


def set_stage(text: str, hint: str = "", code: str = "") -> None:
    """更新当前阶段。text 一行（≤ 24 字最好），hint 是可操作的建议。"""
    global _STAGE
    text = str(text or "").strip()
    hint = str(hint or "").strip()
    now = time.time()
    with _LOCK:
        if _STAGE[0] == text and _STAGE[1] == hint:
            _STAGE = (text, hint, now)      # 只刷新时间
        else:
            _STAGE = (text, hint, now)
        subs = list(_SUBS)
    try:
        tag = ("[%s] " % code) if code else ""
        print(tag + "[阶段] " + text + (("　｜ " + hint) if hint else ""), flush=True)
    except Exception:  # noqa: BLE001
        pass
    for fn in subs:
        try:
            fn(text, hint)
        except Exception:  # noqa: BLE001
            pass


def clear_stage() -> None:
    set_stage("", "")
