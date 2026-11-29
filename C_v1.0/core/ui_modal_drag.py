# -*- coding: utf-8 -*-
"""让 qfluentwidgets 的弹窗不再「锁死」主窗口拖动。

问题
----
C 端所有提示框都是 qfluentwidgets 的 MessageBox（MaskDialogBase 子类）：
它把一层半透明 windowMask 铺满父窗口，QDialog.exec() 又是应用级模态。
结果是弹窗一出现，主窗口既点不动、也拖不动（连标题栏都被遮罩盖住），
用户只能干看着它挡在那儿。

做法
----
不碰 ui/_qtw_app_v02.pyc（源码已丢），也不改第三方库文件，只在 QApplication 上
装一个事件过滤器：在遮罩上按下左键 → 记全局坐标 → 拖动时同时移动「主窗口 + 弹窗」。
弹窗因此始终贴在主窗口上，等于「拖遮罩 = 拖整个窗口」，模态语义不变。

约束
----
* 只处理左键；按下点落在弹窗本体（self.widget）里时不接管，避免抢走按钮点击。
* 任何异常都吞掉并打印，绝不让补丁把界面弄崩。
"""
from __future__ import annotations

import traceback

try:  # Qt 没起来也要能 import，别把入口弄崩
    from PySide6.QtCore import QObject as _QObject
except Exception:  # noqa: BLE001
    _QObject = object

_INSTALLED = False
_DEBUG = False
_FILTER = None  # 必须留引用：Qt 不接管 event filter 的所有权，局部变量会被 GC 掉


def _log(msg: str) -> None:
    print("[ui-drag] " + msg)


def _dlg_of(obj):
    """obj 属于哪个 MaskDialogBase（自身 / 它的 windowMask / 它的子孙）。"""
    try:
        from qfluentwidgets.components.dialog_box.mask_dialog_base import MaskDialogBase
    except Exception:  # noqa: BLE001
        return None
    try:
        w = obj
        for _ in range(8):
            if w is None:
                return None
            if isinstance(w, MaskDialogBase):
                return w
            w = w.parentWidget()
    except Exception:  # noqa: BLE001
        return None
    return None


class _MaskDragFilter(_QObject):
    """在遮罩上按住左键 → 拖动主窗口 + 弹窗。"""

    def __init__(self):
        super().__init__()
        self._dlg = None
        self._start = None
        self._win0 = None
        self._dlg0 = None

    # ---- 内部 ---- #
    def _reset(self):
        self._dlg = None
        self._start = None
        self._win0 = None
        self._dlg0 = None

    def _begin(self, dlg, gpos) -> bool:
        parent = dlg.parentWidget()
        if parent is None or not parent.isVisible():
            return False
        try:
            from PySide6.QtCore import QPoint
            zero = QPoint(0, 0)
            self._dlg = dlg
            self._start = gpos
            self._win0 = parent.mapToGlobal(zero)
            self._dlg0 = dlg.mapToGlobal(zero)
            return True
        except Exception:  # noqa: BLE001
            self._reset()
            return False

    def _move_to(self, gpos) -> None:
        dlg = self._dlg
        if dlg is None:
            return
        delta = gpos - self._start
        parent = dlg.parentWidget()
        try:
            if parent is not None:
                parent.move(self._win0 + delta)
            dlg.move(self._dlg0 + delta)
        except Exception:  # noqa: BLE001
            self._reset()

    # ---- Qt 事件 ---- #
    def eventFilter(self, obj, e):  # noqa: N802
        try:
            from PySide6.QtCore import QEvent, Qt
        except Exception:  # noqa: BLE001
            return False
        try:
            et = e.type()
            if et == QEvent.MouseButtonPress:
                if e.button() != Qt.LeftButton:
                    return False
                dlg = _dlg_of(obj)
                if dlg is None:
                    return False
                # 点在弹窗本体（含按钮）上就交给它自己处理
                try:
                    if obj is getattr(dlg, "widget", None):
                        return False
                except Exception:  # noqa: BLE001
                    pass
                ok = self._begin(dlg, e.globalPosition().toPoint())
                if _DEBUG and ok:
                    _log("grab %r" % (dlg,))
                return False  # 不吞事件：遮罩本身还要处理「点空白关闭」
            if et == QEvent.MouseMove:
                if self._dlg is not None and (e.buttons() & Qt.LeftButton):
                    self._move_to(e.globalPosition().toPoint())
                    return True
                return False
            if et == QEvent.MouseButtonRelease:
                if self._dlg is not None:
                    self._reset()
                return False
        except Exception:  # noqa: BLE001
            self._reset()
            if _DEBUG:
                traceback.print_exc()
        return False


def install(debug: bool = False) -> bool:
    """装到当前 QApplication 上；重复调用无副作用。"""
    global _INSTALLED, _DEBUG, _FILTER
    if _INSTALLED:
        return True
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            _log("QApplication 还没起来，等 main() 里再装")
            return False
        _DEBUG = bool(debug)
        _FILTER = _MaskDragFilter()
        app.installEventFilter(_FILTER)
        _INSTALLED = True
        _log("已启用（弹窗出现时可直接拖遮罩移动窗口）")
        return True
    except Exception as e:  # noqa: BLE001
        _log("安装失败（忽略）：%r" % (e,))
        return False

_AUTO = False


def install_when_ready() -> bool:
    """QApplication 由 qtw_app.main() 创建，入口这边拿不到它 ——
    所以再包一层 MaskDialogBase.__init__：第一次弹窗时把过滤器装上。
    """
    global _AUTO
    if _AUTO:
        return True
    try:
        from qfluentwidgets.components.dialog_box.mask_dialog_base import MaskDialogBase
    except Exception as e:  # noqa: BLE001
        _log("找不到 MaskDialogBase（忽略）：%r" % (e,))
        return False
    _orig_init = MaskDialogBase.__init__

    def _init(self, *a, **kw):
        _orig_init(self, *a, **kw)
        try:
            install()
        except Exception:  # noqa: BLE001
            pass

    try:
        MaskDialogBase.__init__ = _init
        _AUTO = True
        return True
    except Exception as e:  # noqa: BLE001
        _log("挂钩失败（忽略）：%r" % (e,))
        return False
