# -*- coding: utf-8 -*-
"""主窗口底部那条「当前在干什么」的状态条。

以前用户唯一能看到的反馈是日志文件，别人电脑慢一点（10 秒才回连）就以为卡死了。
这里常驻一个小胶囊：文字来自 core/status_bus.py，跨线程靠 Qt 信号排队，
不抢鼠标（WA_TransparentForMouseEvents），不会挡住下面的按钮。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel

import status_bus

QSS = """
QLabel {
    background: rgba(28, 30, 36, 210);
    color: #dfe4ec;
    border: 1px solid rgba(120, 130, 150, 90);
    border-radius: 12px;
    padding: 6px 14px;
    font-size: 12px;
}
"""


class _Bridge(QObject):
    sig = Signal(str, str)


class StatusPill(QLabel):
    def __init__(self, parent):
        super().__init__(parent)
        self.setStyleSheet(QSS)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAlignment(Qt.AlignCenter)
        self.hide()
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self.hide)

    def on_stage(self, text: str, hint: str) -> None:
        if not text:
            self.hide()
            return
        line = "● " + text + (("　　" + hint) if hint else "")
        self.setText(line)
        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()
        self._idle.start(120000)          # 两分钟没动静自动收起来，别一直挂着

    def _reposition(self) -> None:
        p = self.parentWidget()
        if p is None:
            return
        w = min(self.width(), max(200, p.width() - 40))
        self.setFixedWidth(w)
        x = max(10, (p.width() - w) // 2)
        y = max(10, p.height() - self.height() - 14)
        self.move(x, y)


def install(win) -> StatusPill | None:
    """在主窗口上装一个状态条，并把 status_bus 接进来。失败返回 None（不影响主流程）。"""
    try:
        pill = StatusPill(win)
        bridge = _Bridge()
        bridge.sig.connect(pill.on_stage)
        status_bus.subscribe(lambda t, h: bridge.sig.emit(t, h))
        win._status_pill = pill            # 防 GC
        win._status_bridge = bridge
        timer = QTimer(win)
        timer.setInterval(400)
        timer.timeout.connect(pill._reposition)
        timer.start()
        win._status_timer = timer
        t, h, _ = status_bus.stage()
        if t:
            pill.on_stage(t, h)
        return pill
    except Exception as e:  # noqa: BLE001
        print("[状态条] 安装失败：%s: %s" % (type(e).__name__, e), flush=True)
        return None
