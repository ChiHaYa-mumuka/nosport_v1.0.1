# -*- coding: utf-8 -*-
"""界面包装函数必须对关键字参数透明——回归测试。

事故现场（1.0.9，2026-11-30 14:14）：
    File "qtw_app.py", line 2152, in on_start
    TypeError: _hard_force_update.<locals>._ask() got an unexpected keyword argument 'swap'

pyc 里的 _ask 还有 swap= 这种关键字参数（「还差账号信息」那类左右按钮对调的对话框），
而 _hard_force_update 包的一层写死了 (self, title, body, yes, no) → 一点开始跑步就崩。
这条测试防止再犯：任何包 QtApp 方法的 wrapper 都必须 (*a, **kw) 透传。

跑法（在 C_v1.0 目录）：
    python tests/test_ask_kwargs.py
"""

from __future__ import annotations

import inspect
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "core"), os.path.join(ROOT, "ui")):
    if p not in sys.path:
        sys.path.insert(0, p)

import qtw_app  # noqa: E402  导入即执行 pyc，并把补丁装到 QtApp 上

QtApp = qtw_app.QtApp


def _accepts_var_kw(func) -> bool:
    sig = inspect.signature(func)
    return any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())


def t1_ask_accepts_kwargs():
    assert _accepts_var_kw(QtApp._ask), inspect.signature(QtApp._ask)
    assert _accepts_var_kw(QtApp._after_boot), inspect.signature(QtApp._after_boot)
    print("  t1 ok  _ask/_after_boot 都是 (*a, **kw)")


def t2_ask_swap_does_not_typeerror():
    """带 swap=True 调一次：只要不抛 TypeError(unexpected keyword) 就算过。"""
    inst = QtApp.__new__(QtApp)          # 不跑 __init__，也不建窗口
    try:
        QtApp._ask(inst, "标题", "正文", "是", "否", swap=True)
    except TypeError as e:
        assert "swap" not in str(e), "wrapper 又写死了签名：%s" % e
        # 其它 TypeError（比如 _orig 内部要 QWidget）不算失败
        print("  t2 ok  （原方法内部 TypeError，可接受）", e)
        return
    except Exception as e:               # noqa: BLE001
        print("  t2 ok  （原方法内部 %s，可接受）" % type(e).__name__)
        return
    print("  t2 ok  （原方法直接返回）")


def t3_force_exit_still_armed():
    """force 硬退出那根线还在：标志位 + 包装存在。"""
    assert getattr(QtApp, "_force_hard", False) is True
    assert getattr(QtApp, "_inapp_update", False) is True
    assert getattr(QtApp, "_status_pill_hooked", False) is True
    print("  t3 ok  三个 wrapper 都已安装")


def main():
    print("== test_ask_kwargs ==")
    for fn in (t1_ask_accepts_kwargs, t2_ask_swap_does_not_typeerror, t3_force_exit_still_armed):
        fn()
    print("ALL PASS")


if __name__ == "__main__":
    main()
