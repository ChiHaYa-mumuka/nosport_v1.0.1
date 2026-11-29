"""界面文案与常见问题（集中一处，改完不用动代码）。

用法：
  - 文案：texts.ui("start_body")，默认值写在本文件 DEFAULT_UI 里；
  - 常见问题：texts.faq()，返回 [(问题, 答案)]。

覆盖方式：改 C_v0.2/texts.json（和 config.json 同级）。
只写想改的字段就行，没写的自动用 DEFAULT_UI / qtw_app.FAQ_ITEMS 兜底。
改完重新打开程序即生效，不需要重新打包，也不需要改 .py。
"""
from __future__ import annotations

import json
from pathlib import Path

import config

FILE_NAME = "texts.json"

# 默认文案：texts.json 里没有对应 key 时用这里的
DEFAULT_UI = {
    "app_name": "nosport",
    "start_title": "准备开始跑步",
    "start_body": (
        "请打开「思博特运动」小程序，保持在后台直至跑步完成。\n\n"
        "倒计时结束前请不要关闭「思博特运动」小程序，也不要关掉本程序。\n\n"
        "预计时间 8 至 14 分钟。"
    ),
    "start_ok": "开始跑步",
    "start_cancel": "取消跑步",
    "quota_zero_title": "剩余次数为 0",
    "quota_zero": "剩余次数为0，进程失败，请在手机咸鱼搜索nosport获取次数(认准账号ChiHaYa)。",
    "login_hint": "请在电脑微信里打开「思博特运动」小程序，用于读取学号和学校",
    "run_tip": "倒计时结束前请不要关闭思博特小程序和本程序",
    "wait_mini": "等待打开小程序",
}


def _path() -> Path:
    return config.app_dir() / FILE_NAME


def _load() -> dict:
    p = _path()
    if not p.exists():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj, dict) else {}
    except Exception as e:  # noqa: BLE001
        print(f"!! texts.json 解析失败（用默认文案）：{type(e).__name__} {e}")
        return {}


def ui(key: str) -> str:
    """取一条界面文案；texts.json 里没有 / 是空串，就退回 DEFAULT_UI。"""
    val = (_load().get("ui") or {}).get(key)
    if isinstance(val, str) and val.strip():
        return val
    return DEFAULT_UI.get(key, "")


REMOTE_NAME = "faq_remote.json"


def _parse_pairs(items) -> list:
    out = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            q = str(it.get("q") or "").strip()
            a = str(it.get("a") or "").strip()
            if q:
                out.append((q, a))
    return out


def faq_remote() -> list:
    """服务端下发的常见问题（启动时由 qt_entry 同步到 faq_remote.json）。"""
    p = config.app_dir() / REMOTE_NAME
    if not p.exists():
        return []
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        print(f"!! faq_remote.json 解析失败（用本地那份）：{type(e).__name__} {e}")
        return []
    if isinstance(obj, dict):
        obj = obj.get("items")
    return _parse_pairs(obj)


def faq() -> list:
    """[(问题, 答案)]：服务端下发 > texts.json > 空（调用方兜底）。"""
    out = faq_remote()
    if out:
        return out
    return _parse_pairs(_load().get("faq"))


def reload_hint() -> str:
    return str(_path())
