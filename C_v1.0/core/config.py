#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置 / 状态文件读写（自用客户端）。

config.json / run_state.json 放在 exe 同目录（打包态）或 tools/（开发态），
方便用户直接改，也方便「结束遗留记录」读回 detailId。
"""

import json
import os
import sys
from pathlib import Path

DEFAULTS = {
    # 账号相关：留空，首次运行点「一键识别」自动回填并保存
    "openid": "",
    "userid": "",
    "studentNo": "",
    "schoolId": "",
    "areaNo": "",
    "brand": "vivo",
    "model": "V2353A",
    # ---- B 端地址（C2_BASE 环境变量仍可覆盖，config.json 里写了就优先用写的）----
    "base": "https://b.nosport.run",
    # "auto" = 每次启动按运行中的 WeChatAppEx.exe 自动探测插件版本
    "version": "auto",
    "port": 9421,
    # None = 每次跑随机（2020~2250m / 486~720s，即 2km 左右 8~12 分钟）
    "total_m": None,
    "total_s": None,
    "traj": "auto",
    "wait": 180.0,
    "settle": 0.5,
    # ---- 一键识别结果缓存（下次启动直接复用，不用再认一次）----
    "auto_setup_at": "",          # 识别成功的时间戳；空 = 还没识别过
    "school_name": "",
    "area_name": "",
    "mileage_target": None,       # 本校达标里程（km），仅用于界面提示
    "device_source": "",          # 品牌/型号是怎么来的（storage / 系统信息 / 手填）
    # ---- 紧急停止（跑一半有事）结算的里程范围，单位：米 ----
    "abort_min": 100.0,
    "abort_max": 800.0,
}

# 「不用识别也能开跑」所需的字段；缺任意一个就得先点「一键识别」
REQUIRED = ("openid", "userid", "studentNo", "schoolId", "areaNo")


def missing_keys(cfg: dict) -> list:
    """返回还缺哪些必填字段。"""
    out = []
    for k in REQUIRED:
        v = cfg.get(k)
        if v is None or str(v).strip() == "":
            out.append(k)
    return out


def is_ready(cfg: dict) -> bool:
    """必填字段齐了没有（= 可以直接开始跑步）。"""
    return not missing_keys(cfg)


# 账号信息：退出登录时整片清掉（设备 / 端口 / 里程这些偏好设置保留）。
# 依据：这些东西全部属于"这个微信、这个学号"，换账号登录必须重新识别一次，
# 留着只会让下一个账号拿着别人的 openid 去登录。
ACCOUNT_KEYS = ("openid", "userid", "studentNo", "schoolId", "areaNo",
                "school_name", "area_name", "auto_setup_at")


def clear_account(cfg: dict | None = None) -> dict:
    """退出登录：清掉本机账号信息，返回清完后的配置（已落盘）。"""
    cfg = dict(cfg or load_config())
    for k in ACCOUNT_KEYS:
        cfg[k] = ""
    cfg["mileage_target"] = None
    save_config(cfg)
    return cfg


def app_dir() -> Path:
    """可写目录：打包后 = exe 所在目录；开发态 = 模块目录。

    C2_HOME 覆盖（C_v0.2 的 Qt 版用它把 config.json 提到程序根目录，
    业务代码留在 core/ 里，用户改配置还是只认根目录那一个文件）。
    """
    env = os.environ.get("C2_HOME")
    if env:
        p = Path(env).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def config_path() -> Path:
    return app_dir() / "config.json"


def state_path() -> Path:
    return app_dir() / "run_state.json"


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    p = config_path()
    if p.exists():
        try:
            # utf-8-sig：容忍记事本/PowerShell 写出的 UTF-8 BOM，
            # 否则 JSONDecodeError 会被下面吞掉 → 账号字段全空（真实踩过）
            cfg.update(json.loads(p.read_text(encoding="utf-8-sig")))
        except Exception as e:  # noqa: BLE001
            print(f"!! config.json 解析失败（用默认值）：{type(e).__name__} {e}")
    cfg["wait"] = 180.0      # 等小程序时间全端统一 180 s，不吃老配置里的 300
    return cfg


def save_config(cfg: dict) -> None:
    config_path().write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def write_state(d: dict) -> None:
    state_path().write_text(
        json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def read_state() -> dict:
    p = state_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception as e:  # noqa: BLE001
            print(f"!! run_state.json 解析失败：{type(e).__name__} {e}")
    return {}
