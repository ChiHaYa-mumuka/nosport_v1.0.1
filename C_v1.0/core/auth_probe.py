# -*- coding: utf-8 -*-
"""注册状态探针：登录前先问 B「这个微信是不是老账号」。

为什么需要它：C 端判断「要不要弹品牌 / 入网型号 / 邀请码」只看本地 config.json，
配置一丢（换目录、重装、新解压一个包、手滑删了）就把老账号当新用户，
逼人再填一遍手机型号和邀请码 —— 明明 B 那边早就认识这个 openid。

这里走 B 的 /api/auth/probe（只读：不建号、不发 token、不占登录限速桶），
known=True 表示 B 里有这个 openid，界面据此直接跳过那张表。

任何失败都当「不知道」（返回 {}），绝不让它挡住登录 —— 探针只是锦上添花。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request

DEFAULT_BASE = "https://b.nosport.run"

_TTL = 90.0                     # 同一进程里同一个 openid 90 秒内只问一次
_LOCK = threading.Lock()
_CACHE: dict = {}


def _user_agent(ver: str = "") -> str:
    v = str(ver or "").strip()
    if not v:
        try:
            import client_v2 as _c2                       # core/ 在 sys.path 上时
            v = str(getattr(_c2, "C2_VER", "") or "")
        except Exception:                                  # noqa: BLE001
            try:
                from core import client_v2 as _c2          # 包一层 import 的情况
                v = str(getattr(_c2, "C2_VER", "") or "")
            except Exception:                              # noqa: BLE001
                v = ""
    return "Nosport/%s (Windows)" % (v or "1.0.7")


def probe(openid: str, student_no: str = "", base: str = "",
          ver: str = "", timeout: float = 6.0) -> dict:
    """问 B：这个 openid 注册过没有。

    返回 {"known": True, "state": "active"|"pending", "brand": ..., "model": ...,
          "student_no": ..., "school_name": ...}；
    查不到 / 网络不通 / 老版 B 没有这个接口 → 返回 {}（调用方按「新账号」走）。
    """
    oid = str(openid or "").strip()
    if not oid:
        return {}
    b = (str(base or "").strip() or DEFAULT_BASE).rstrip("/")
    key = (b, oid)
    t0 = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and t0 - hit[0] < _TTL:
            return dict(hit[1])

    body = json.dumps({"openid": oid, "student_no": str(student_no or "")},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        b + "/api/auth/probe", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/json",
                 "User-Agent": _user_agent(ver)},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except Exception as e:                                 # noqa: BLE001
        print("[探针] 查询注册状态失败（按新账号处理）：%s: %s"
              % (type(e).__name__, e), flush=True)
        return {}
    if not isinstance(out, dict) or not out.get("ok"):
        return {}
    with _LOCK:
        _CACHE[key] = (t0, out)
    return dict(out)


def forget(openid: str = "", base: str = "") -> None:
    """手动作废缓存（注册成功后调一次，避免下次还报新账号）。"""
    if not openid:
        _CACHE.clear()
        return
    b = (str(base or "").strip() or DEFAULT_BASE).rstrip("/")
    with _LOCK:
        _CACHE.pop((b, str(openid).strip()), None)
