#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机账号历史：一台电脑可能被多个号用过（室友电脑 / 家里人共用），
识别到的账号都存下来，登录时按学号让用户选一个，而不是被最后一次覆盖。

存放：<STATE_DIR>/accounts.json  →  {"accounts": [ {...}, ... ]}
排序：最近用过的排前面。
"""
from __future__ import annotations

import json
import time

import client_v2 as c2

FIELDS = ("openid", "userid", "studentNo", "schoolId", "areaNo",
          "brand", "model", "school_name", "area_name", "mileage_target")

FILE_NAME = "accounts.json"


def _path():
    return c2.STATE_DIR / FILE_NAME


def _key(rec: dict) -> str:
    return str(rec.get("studentNo") or rec.get("openid") or "").strip()


def load() -> list:
    p = _path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    items = data.get("accounts") if isinstance(data, dict) else data
    return [dict(x) for x in items or [] if isinstance(x, dict)]


def save(items: list) -> None:
    try:
        c2.STATE_DIR.mkdir(parents=True, exist_ok=True)
        _path().write_text(json.dumps({"accounts": items}, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def pick(rec: dict) -> dict:
    """只留下我们关心的字段。"""
    out = {}
    for k in FIELDS:
        v = rec.get(k)
        if v not in (None, ""):
            out[k] = v
    return out


def upsert(rec: dict) -> list:
    """合并一条账号记录，返回最新列表（最近的在前）。"""
    rec = pick(rec)
    if not _key(rec):
        return load()
    rec["last_used"] = time.strftime("%Y-%m-%d %H:%M:%S")
    items = load()
    key = _key(rec)
    rest = [x for x in items if _key(x) != key]
    items = [rec] + rest
    save(items)
    return items


def from_config(cfg: dict) -> dict:
    return pick({k: cfg.get(k) for k in FIELDS})


def ensure_current(cfg: dict) -> list:
    """把 config.json 里的账号也并进历史（老用户第一次跑新版本时不会丢）。"""
    rec = from_config(cfg)
    if not _key(rec):
        return load()
    items = load()
    if any(_key(x) == _key(rec) for x in items):
        return items
    return upsert(rec)
