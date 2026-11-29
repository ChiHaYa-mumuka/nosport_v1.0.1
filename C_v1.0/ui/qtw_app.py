# -*- coding: utf-8 -*-
"""C 端界面入口（v0.2）。

⚠ 说明（2026-11-24）：这个文件的源码在一次自动化维护中被误清空，
现在用同一份代码的编译缓存 `ui/_qtw_app_v02.pyc` 运行 —— 字节码就是原来那份代码，
行为与之前完全一致；只是暂时不能直接改这里的文字。

用法不变：
    python ui/qtw_app.py          # 直接跑
    双击 启动Qt版.bat
    环境变量 QTW_SMOKE=1          # 冒烟自测
"""

from __future__ import annotations

import marshal
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_FROZEN = "_qtw_app_v02.pyc"


def _frozen_path() -> str:
    """找编译缓存：源码运行取 ui/ 下，PyInstaller 打包后取 sys._MEIPASS。"""
    base = getattr(sys, "_MEIPASS", None) or HERE
    for p in (os.path.join(base, _FROZEN),
              os.path.join(base, "ui", _FROZEN),
              os.path.join(HERE, _FROZEN)):
        if os.path.exists(p):
            return p
    raise SystemExit("找不到界面编译缓存 %s（应该和本文件放在同一个 ui 目录里）" % _FROZEN)


def _load() -> None:
    with open(_frozen_path(), "rb") as f:
        f.read(16)               # pyc 头：magic + 时间戳 + 源码长度
        code = marshal.load(f)
    me = __name__
    g = globals()
    g["__name__"] = "qtw_app_impl"          # 防止缓存里的 __main__ 分支抢先跑起来
    try:
        exec(code, g)                        # noqa: S102  执行同一份代码
    finally:
        g["__name__"] = me
        g.pop("qtw_app_impl", None)
    g["__file__"] = os.path.join(HERE, "qtw_app.py")   # ROOT/HERE 仍按真源码位置算


_load()

if __name__ == "__main__":
    sys.exit(main())
