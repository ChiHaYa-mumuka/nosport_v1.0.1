# -*- coding: utf-8 -*-
"""弹窗拖动自测（offscreen，不需要真人点）。

跑：python tests/test_modal_drag.py
覆盖：MessageBox（遮罩弹窗）、MessageBoxBase 子类（TextDialog）、
      按钮上按下不拖、卡片文字上按下可拖、松开后不再跟手。
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "core"), os.path.join(ROOT, "ui")]

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt          # noqa: E402
from PySide6.QtGui import QMouseEvent                            # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget       # noqa: E402

import ui_modal_drag                                              # noqa: E402
from qfluentwidgets import MessageBox, MessageBoxBase, SubtitleLabel  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("  PASS  " if ok else "  FAIL  ") + name + (("   " + detail) if detail else ""))
    if not ok:
        FAILS.append(name)


def app():
    a = QApplication.instance() or QApplication(sys.argv)
    ui_modal_drag.install()
    return a


def _send(w, etype, gpos, buttons):
    lp = QPointF(w.mapFromGlobal(gpos))
    gp = QPointF(gpos)
    btn = Qt.LeftButton if etype != QEvent.MouseMove else Qt.NoButton
    ev = QMouseEvent(etype, lp, gp, btn, buttons, Qt.NoModifier)
    QApplication.sendEvent(w, ev)


def drag(w, start, delta, win, dlg):
    """在 w 上按下 → 移动 delta → 松开，返回（窗口位移, 弹窗相对窗口的位移差）。"""
    p0 = win.pos()
    g0 = dlg.mapToGlobal(QPoint(0, 0))
    _send(w, QEvent.MouseButtonPress, start, Qt.LeftButton)
    _send(w, QEvent.MouseMove, start + delta, Qt.LeftButton)
    g1 = dlg.mapToGlobal(QPoint(0, 0))
    _send(w, QEvent.MouseButtonRelease, start + delta, Qt.NoButton)
    p1 = win.pos()
    return (p1 - p0), (g1 - g0)


def make_win():
    win = QWidget()
    win.resize(900, 640)
    win.show()
    QApplication.processEvents()
    return win


def case_messagebox(a):
    print("[1] MessageBox（遮罩弹窗）")
    win = make_win()
    dlg = MessageBox("标题", "正文内容", win)
    dlg.show()
    QApplication.processEvents()
    mask = dlg.windowMask
    delta = QPoint(60, 40)
    start = win.mapToGlobal(QPoint(200, 300))
    wd, dd = drag(mask, start, delta, win, dlg)
    check("主窗口位移 = 拖拽量", wd == delta, "%s" % (wd,))
    check("弹窗只跟一次（不是 2 倍）", dd == delta, "%s" % (dd,))
    check("弹窗仍铺满父窗口", dlg.geometry().getRect() == (0, 0, win.width(), win.height()),
          "%s" % (dlg.geometry().getRect(),))
    dlg.close()
    win.close()
    QApplication.processEvents()


def case_button(a):
    print("[2] 在弹窗按钮上按下 → 不许拖窗口")
    win = make_win()
    dlg = MessageBox("标题", "正文", win)
    dlg.show()
    QApplication.processEvents()
    btn = dlg.yesButton
    delta = QPoint(50, 30)
    wd, dd = drag(btn, btn.mapToGlobal(QPoint(10, 10)), delta, win, dlg)
    check("主窗口没动", wd == QPoint(0, 0), "%s" % (wd,))
    dlg.close()
    win.close()
    QApplication.processEvents()


def case_label(a):
    print("[3] 在弹窗卡片文字上按下 → 可以拖窗口")
    win = make_win()
    dlg = MessageBox("标题目录", "正文", win)
    dlg.show()
    QApplication.processEvents()
    lbl = dlg.widget.findChild(QLabel)
    if lbl is None:
        check("找到标签", False)
    else:
        delta = QPoint(40, 25)
        wd, dd = drag(lbl, lbl.mapToGlobal(QPoint(2, 2)), delta, win, dlg)
        check("主窗口跟着走", wd == delta, "%s" % (wd,))
        check("弹窗只跟一次", dd == delta, "%s" % (dd,))
    dlg.close()
    win.close()
    QApplication.processEvents()


class _TextDialog(MessageBoxBase):
    """仿 UI 里的 TextDialog（同样是 MaskDialogBase 家族）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.title = SubtitleLabel("请输入", self)
        self.viewLayout.addWidget(self.title)


def case_msgboxbase(a):
    print("[4] MessageBoxBase 子类（TextDialog / BrandDialog / AccountPickDialog）")
    win = make_win()
    dlg = _TextDialog(win)
    dlg.show()
    QApplication.processEvents()
    delta = QPoint(70, 20)
    wd, dd = drag(dlg.windowMask, win.mapToGlobal(QPoint(150, 250)), delta, win, dlg)
    check("主窗口位移 = 拖拽量", wd == delta, "%s" % (wd,))
    check("弹窗只跟一次", dd == delta, "%s" % (dd,))
    dlg.close()
    win.close()
    QApplication.processEvents()


def case_release(a):
    print("[5] 松开鼠标后再移动 → 不再跟手")
    win = make_win()
    dlg = MessageBox("标题", "正文", win)
    dlg.show()
    QApplication.processEvents()
    start = win.mapToGlobal(QPoint(200, 300))
    _send(dlg.windowMask, QEvent.MouseButtonPress, start, Qt.LeftButton)
    _send(dlg.windowMask, QEvent.MouseButtonRelease, start, Qt.NoButton)
    p0 = win.pos()
    _send(dlg.windowMask, QEvent.MouseMove, start + QPoint(80, 80), Qt.LeftButton)
    check("窗口没动", win.pos() == p0, "%s" % ((win.pos() - p0),))
    dlg.close()
    win.close()
    QApplication.processEvents()


def main():
    a = app()
    for fn in (case_messagebox, case_button, case_label, case_msgboxbase, case_release):
        try:
            fn(a)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            FAILS.append(fn.__name__ + ": " + repr(e))
    print()
    if FAILS:
        print("失败 %d 项：" % len(FAILS))
        for f in FAILS:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
