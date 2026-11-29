# -*- coding: utf-8 -*-
"""注入 hook → 等小程序回连 → 取 code / 读账号。

这三段原来躺在 Tk 外壳 C_v0.1/tools/app.py 里，跟控件代码混在一个文件；
Qt 版只需要它们，所以原样搬出来，逻辑一个字没改（依赖也全是无界面的模块：
client / scene_gate / scene_catalog / wmpf_hook）。
"""
from __future__ import annotations

import json

import scene_catalog as SC
from client import Client, STOP
from scene_gate import wait_for_connect
from wmpf_hook import Hooker


def _wait_miniapp(cfg, state, tag=""):
    """注入 hook + 等 9421 回连（带 scene 闸门）。返回 (是否连上, gate)。"""
    mode = cfg.get("scene_mode") or "any"
    window = float(cfg.get("scene_window") or 30.0)
    from wmpf_hook import resolve_version
    hooker = Hooker(int(resolve_version(cfg.get("version"))), force_scene=False, cdp_filter=True, dump=False,
                    scene_mode=mode)
    print(f"[GUI] 请从以下入口之一重新打开「思博特校园跑」小程序（scene_mode={mode}）：")
    for line in SC.doors_text().splitlines():
        print(line)
    ok, gate = wait_for_connect(state, hooker, float(cfg["wait"]),
                                window=window, log=print, stop_flag=STOP)
    if STOP.is_set():
        return False, gate
    if not ok:
        print("[GUI] 超时：小程序未回连")
        print("---- scene 诊断 ----")
        for line in gate.report().splitlines():
            print(line)
    return ok, gate


def inject_and_get_code(cfg):
    """注入 hook + 等小程序回连 + 取 wx.login code（不做跑步）。返回 code 或 None。"""
    from client import ensure_cdp_server, SharedState

    STOP.clear()
    state = SharedState()
    try:
        ensure_cdp_server(state, int(cfg["port"]), float(cfg.get("settle", 0.5)),
                          cfg["brand"], cfg["model"], do_patch=False)
    except RuntimeError as e:
        print(f"[GUI] !! {e}")
        print(f"[GUI] !! 请先关掉仍在占用 {cfg['port']} 端口的调试进程（probe/getcode/上一次运行）")
        return None

    ok, _gate = _wait_miniapp(cfg, state)
    if not ok:
        return None

    print("[GUI] 连接就绪，取 code ...")
    c = Client(None)
    c.state = state
    val = c.get_code(timeout=20)
    if val and val.get("ok"):
        return val["code"]
    print(f"[GUI] 取 code 失败: {json.dumps(val, ensure_ascii=False)[:200]}")
    return None


def inject_and_read_account(cfg):
    """注入 hook + 等小程序回连 + 从 storage/globalData 里读账号参数。"""
    from client import ensure_cdp_server, SharedState, Client

    STOP.clear()
    state = SharedState()
    try:
        ensure_cdp_server(state, int(cfg["port"]), float(cfg.get("settle", 0.5)),
                          cfg["brand"], cfg["model"], do_patch=False)
    except RuntimeError as e:
        print(f"[GUI] !! {e}")
        print(f"[GUI] !! 请先关掉仍在占用 {cfg['port']} 端口的调试进程（probe/getcode/上一次运行）")
        return None

    ok, _gate = _wait_miniapp(cfg, state)
    if not ok:
        return None

    print("[GUI] 连接就绪，读取账号参数 ...")
    c = Client(None)
    c.state = state
    return c.read_account()
