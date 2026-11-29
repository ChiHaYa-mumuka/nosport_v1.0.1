#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包 / 开发两用的资源路径解析。

开发态：项目根目录 = tools/ 的上一级。
打包态（PyInstaller）：sys._MEIPASS = 解包临时目录（--add-data 都解到这里）。
"""

import sys
from pathlib import Path


def resource_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def artifacts_dir() -> Path:
    """rev/thirdparty/artifacts 目录（hook.js / js-*.js 等逆向产物）。"""
    return resource_root() / "rev" / "thirdparty" / "artifacts"
