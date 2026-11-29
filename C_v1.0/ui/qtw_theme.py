# -*- coding: utf-8 -*-
"""Nano 风格皮肤：单色（黑白）极简 Flutter 观感的 Qt 实现。

参考对象：D:/Tools/Nano（Flutter 桌面客户端，黑白单色 logo、深色底、大圆角卡片、
居中巨型圆形主按钮）。这里只搬「观感」，不带任何业务逻辑。

给 qtw_app.py 用的东西：
    NanoWindow      无边框圆角窗口 + 自绘标题栏 + 左侧导航栏 + QStackedWidget
    NanoCard        圆角卡片（自带 self.col / self.add）
    RingButton      巨型圆环按钮（首页主按钮）
    StatCard        小数据卡（值 + 标题 + 说明）
    Pill            胶囊标签（圆点 + 文字）
    apply_theme()   深/浅色皮肤切换
"""
from __future__ import annotations

import ctypes
import re
import sys

from PySide6.QtCore import (
    Qt, QSize, QPoint, QRectF, QTimer, Signal, QPropertyAnimation, QEasingCurve, QEvent,
)
from PySide6.QtGui import (
    QColor, QPainter, QPen, QBrush, QFont, QFontMetrics, QPainterPath, QLinearGradient,
    QConicalGradient, QIcon, QCursor,
)
from PySide6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy, QStackedWidget,
    QPushButton, QGraphicsDropShadowEffect, QApplication, QSpacerItem,
    QListWidget, QListWidgetItem, QAbstractItemView,
)

# 这个类本身是 qfw 的输入框，用一次即可（qfw 的 LineEdit 没有那个 1px 宽度问题）
from qfluentwidgets import LineEdit

# --------------------------------------------------------------------------- #
# 设计 token（黑白单色，跟 Nano 的 logo 一致）
# --------------------------------------------------------------------------- #
DARK = {
    "bg":        "#0A0B0D",
    "titlebar":  "#0E0F12",
    "ring_face": "#33383F",
    "ring_text": "#FFFFFF",
    "rail":      "#0E0F12",
    "card":      "#14161A",
    "card_hi":   "#1A1D22",
    "card_soft": "#101216",
    "border":    "#23262C",
    "border_hi": "#31353D",
    "text":      "#F4F5F7",
    "sub":       "#A2A8B3",
    "muted":     "#6B7280",
    "accent":    "#FFFFFF",
    "accent_fg": "#0A0B0D",
    "hero":      "#39434F",
    "ico_bg":    "#1F232A",
    "ico_blue":  "#5C9CFF",
    "ico_green": "#4CC38A",
    "ico_gray":  "#9AA2AE",
    "ok":        "#3DDC84",
    "warn":      "#F2C14E",
    "err":       "#FF6B6B",
}

LIGHT = {
    "bg":        "#EAF1FB",   # 右侧主区域：带点浅蓝（照搬 Nano）
    "titlebar":  "#FFFFFF",
    "ring_face": "#4C5B6B",
    "ring_text": "#FFFFFF",
    "rail":      "#FFFFFF",
    "card":      "#FFFFFF",
    "card_hi":   "#F2F3F6",
    "card_soft": "#FAFBFC",
    "border":    "#E3E6EB",
    "border_hi": "#CFD4DC",
    "text":      "#14161A",
    "sub":       "#5B616B",
    "muted":     "#8B919B",
    "accent":    "#14161A",
    "accent_fg": "#FFFFFF",
    "hero":      "#4C5B6B",
    "ico_bg":    "#F1F3F7",
    "ico_blue":  "#3C82F6",
    "ico_green": "#2FAE72",
    "ico_gray":  "#8B919B",
    "ok":        "#12A05C",
    "warn":      "#B4791A",
    "err":       "#D64545",
}

CUR = dict(DARK)


def C(key: str) -> str:
    return CUR.get(key, "#FF00FF")


def _palette():
    from PySide6.QtGui import QPalette
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(C("bg")))
    pal.setColor(QPalette.WindowText, QColor(C("text")))
    pal.setColor(QPalette.Base, QColor(C("card_soft")))
    pal.setColor(QPalette.AlternateBase, QColor(C("card")))
    pal.setColor(QPalette.Text, QColor(C("text")))
    pal.setColor(QPalette.Button, QColor(C("card")))
    pal.setColor(QPalette.ButtonText, QColor(C("text")))
    pal.setColor(QPalette.Highlight, QColor(C("accent")))
    pal.setColor(QPalette.HighlightedText, QColor(C("accent_fg")))
    pal.setColor(QPalette.PlaceholderText, QColor(C("muted")))
    pal.setColor(QPalette.ToolTipBase, QColor(C("card")))
    pal.setColor(QPalette.ToolTipText, QColor(C("text")))
    return pal


def apply_theme(name: str = "dark") -> None:
    """name: dark / light / system

    只切两样东西：本文件的黑白 token + qfluentwidgets 自己的亮暗主题。
    不往 QApplication 上怼全局 QSS —— 那会把 qfw 现成的控件皮肤打坏。
    """
    global CUR
    if name == "system":
        try:
            import darkdetect  # qfluentwidgets 的依赖
            name = "dark" if darkdetect.isDark() else "light"
        except Exception:  # noqa: BLE001
            name = "dark"
    CUR = dict(DARK if name != "light" else LIGHT)
    try:
        from qfluentwidgets import setTheme, Theme, setThemeColor
        setTheme(Theme.DARK if name == "dark" else Theme.LIGHT)
        # 主色跟着单色走：深色底用白，浅色底用近黑
        setThemeColor(QColor(C("accent")))
    except Exception:  # noqa: BLE001
        pass
    app = QApplication.instance()
    if app is not None:
        app.setPalette(_palette())
        f = QFont("Microsoft YaHei UI", 10)
        app.setFont(f)
    for w in app.allWidgets() if app is not None else []:
        if isinstance(w, StatCard):
            w.retint()
        if isinstance(w, ClickLabel):
            w.retint()
        if isinstance(w, (StatCol, StatRow, TintLabel)):
            w.retint()
        if isinstance(w, NavRail):
            w.retint()                    # 左栏资料是富文本，换主题要重刷一遍
        if isinstance(w, (NanoWindow, NanoCard, NavRail, NavItem, Pill, StatCard,
                          StatRow, StatCol, StatIcon, VDivider, TintLabel, RingButton, LoginCircle,
                          LogoMark, TitleBar, BrandCombo)):
            w.update()


def _qss() -> str:
    return f"""
QWidget {{ color: {C("text")}; }}
QToolTip {{
    background: {C("card")}; color: {C("text")};
    border: 1px solid {C("border_hi")}; border-radius: 8px; padding: 6px 8px;
}}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 6px 2px 6px 2px; }}
QScrollBar::handle:vertical {{ background: {C("border_hi")}; border-radius: 5px; min-height: 40px; }}
QScrollBar::handle:vertical:hover {{ background: {C("muted")}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {C("border_hi")}; border-radius: 5px; min-width: 40px; }}

QLineEdit, QPlainTextEdit, QTextEdit {{
    background: {C("card_soft")}; color: {C("text")};
    border: 1px solid {C("border")}; border-radius: 10px;
    padding: 7px 10px; selection-background-color: {C("accent")}; selection-color: {C("accent_fg")};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {C("border_hi")}; }}
QLineEdit:disabled, QPlainTextEdit:disabled {{ color: {C("muted")}; }}
QComboBox {{
    background: {C("card_soft")}; border: 1px solid {C("border")}; border-radius: 10px;
    padding: 6px 10px; color: {C("text")};
}}
QComboBox QAbstractItemView {{
    background: {C("card")}; border: 1px solid {C("border_hi")};
    selection-background-color: {C("card_hi")}; color: {C("text")}; outline: 0;
}}
QMenu {{ background: {C("card")}; border: 1px solid {C("border_hi")}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {C("card_hi")}; }}
QDialog, QMessageBox {{ background: {C("bg")}; }}
"""


# --------------------------------------------------------------------------- #
# 基础控件
# --------------------------------------------------------------------------- #
class NanoCard(QFrame):
    """圆角卡片。c.col 是纵向布局，c.add(w) 直接追加。"""

    def __init__(self, padding: tuple = (22, 18, 22, 20), spacing: int = 12,
                 radius: int = 18, parent=None, soft: bool = False,
                 flat: bool = False):
        super().__init__(parent)
        self.setObjectName("nanoCard")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._radius = radius
        self._soft = soft
        self._flat = flat      # True=透明卡（不画底、不画边，照 Nano 主页观感）
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(*padding)
        self.col.setSpacing(spacing)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    def radius(self) -> int:
        return self._radius

    def add(self, w):
        self.col.addWidget(w)
        return w

    def paintEvent(self, e):  # noqa: N802
        if self._flat:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, self._radius, self._radius)
        p.fillPath(path, QColor(C("card_soft" if self._soft else "card")))
        p.setPen(QPen(QColor(C("border")), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)


class Pill(QWidget):
    """圆点 + 文字的胶囊标签。"""

    def __init__(self, text: str = "", tone: str = "sub", parent=None):
        super().__init__(parent)
        self._text = text
        self._tone = tone
        self.setMinimumHeight(26)
        f = QFont(self.font())
        f.setPointSizeF(max(7.5, f.pointSizeF() - 0.5))
        self.setFont(f)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = text or ""
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def setTone(self, tone: str) -> None:  # noqa: N802
        self._tone = tone
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(fm.horizontalAdvance(self._text) + 34, 26)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(0.5, 0.5, w - 1, h - 1)
        path = QPainterPath()
        path.addRoundedRect(r, h / 2, h / 2)
        p.fillPath(path, QColor(C("card_hi")))
        dot = QColor(C(self._tone if self._tone in ("ok", "warn", "err", "sub", "accent") else "sub"))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(dot))
        p.drawEllipse(QRectF(11, h / 2 - 3, 6, 6))
        p.setPen(QPen(QColor(C("text"))))
        p.drawText(QRectF(23, 0, w - 30, h), Qt.AlignVCenter | Qt.AlignLeft, self._text)


class StatCard(NanoCard):
    """数据小卡：大数字 + 标签 + 说明。"""

    def __init__(self, title: str = "", value: str = "--", hint: str = "", parent=None):
        super().__init__(padding=(18, 15, 18, 16), spacing=4, radius=16, parent=parent)
        self.labValue = QLabel(value)
        f = QFont(self.font())
        f.setPointSizeF(f.pointSizeF() + 8)
        f.setWeight(QFont.DemiBold)
        self.labValue.setFont(f)
        self.setMinimumHeight(112)
        self.labTitle = QLabel(title)
        self.labHint = QLabel(hint)
        for lab in (self.labHint,):
            f2 = QFont(self.font())
            f2.setPointSizeF(max(7.5, f2.pointSizeF() - 1))
            lab.setFont(f2)
            lab.setWordWrap(True)
        self.col.addWidget(self.labValue)
        self.col.addWidget(self.labTitle)
        self.col.addWidget(self.labHint)

    def setValue(self, v: str) -> None:  # noqa: N802
        self.labValue.setText(str(v))

    def setTitle(self, v: str) -> None:  # noqa: N802
        self.labTitle.setText(str(v))

    def setHint(self, v: str) -> None:  # noqa: N802
        self.labHint.setText(str(v))

    def retint(self) -> None:
        """标题/数字用主文字色、说明用次级色（浅色底下就是纯黑，不是灰）。"""
        self.labValue.setStyleSheet("color: %s; background: transparent;" % C("text"))
        self.labTitle.setStyleSheet("color: %s; background: transparent;" % C("text"))
        self.labHint.setStyleSheet("color: %s; background: transparent;" % C("sub"))


# --------------------------------------------------------------------------- #
# 三栏数据卡（Nano 的数据栏：图标 / 数字 / 说明 三层居中）
# --------------------------------------------------------------------------- #
def _draw_basket(p: QPainter, r: QRectF, color) -> None:
    """小篮子：上三角提手 + 梯形篮体 + 中间一个点。"""
    cx, cy = r.center().x(), r.center().y()
    w, h = r.width(), r.height()
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(color, max(1.5, w * 0.075), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    handle = QPainterPath()
    handle.moveTo(cx - w * 0.15, cy - h * 0.10)
    handle.lineTo(cx, cy - h * 0.33)
    handle.lineTo(cx + w * 0.15, cy - h * 0.10)
    p.drawPath(handle)
    body = QPainterPath()
    body.moveTo(cx - w * 0.34, cy - h * 0.08)
    body.lineTo(cx + w * 0.34, cy - h * 0.08)
    body.lineTo(cx + w * 0.25, cy + h * 0.28)
    body.lineTo(cx - w * 0.25, cy + h * 0.28)
    body.closeSubpath()
    p.drawPath(body)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawEllipse(QRectF(cx - w * 0.05, cy + h * 0.09, w * 0.10, w * 0.10))


def _draw_clock(p: QPainter, r: QRectF, color) -> None:
    """时钟：圆 + 两根指针。"""
    cx, cy = r.center().x(), r.center().y()
    w, h = r.width(), r.height()
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(color, max(1.5, w * 0.075), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    rad = min(w, h) * 0.34
    p.drawEllipse(QRectF(cx - rad, cy - rad, rad * 2, rad * 2))
    p.drawLine(QPoint(int(cx), int(cy)), QPoint(int(cx), int(cy - rad * 0.55)))
    p.drawLine(QPoint(int(cx), int(cy)), QPoint(int(cx + rad * 0.45), int(cy)))


def _draw_ring(p: QPainter, r: QRectF, color) -> None:
    """断口圆环（刷新/周期那种观感）。"""
    cx, cy = r.center().x(), r.center().y()
    w, h = r.width(), r.height()
    p.setBrush(Qt.NoBrush)
    pen = QPen(color, max(1.8, w * 0.135), Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    rad = min(w, h) * 0.33
    p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), 60 * 16, 300 * 16)


_GLYPHS = {"basket": _draw_basket, "clock": _draw_clock, "ring": _draw_ring}


class StatIcon(QWidget):
    """灰底圆角小方块 + 彩色线条图标。"""

    def __init__(self, kind: str = "basket", color_key: str = "ico_blue",
                 size: int = 44, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._color_key = color_key
        self.setFixedSize(size, size)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, QColor(C("ico_bg")))
        inner = QRectF(r).adjusted(r.width() * 0.17, r.height() * 0.17,
                                   -r.width() * 0.17, -r.height() * 0.17)
        _GLYPHS.get(self._kind, _draw_basket)(p, inner, QColor(C(self._color_key)))
        p.end()


class TintLabel(QLabel):
    """显式上色的文字（浅色底上「欢迎回来」发白就是没吃到 palette，这里直接写死颜色）。"""

    def __init__(self, text: str = "", key: str = "text", size_delta: float = 0.0,
                 bold: bool = False, parent=None):
        super().__init__(text, parent)
        self._key = key
        f = QFont(self.font())
        if size_delta:
            f.setPointSizeF(max(7.0, f.pointSizeF() + size_delta))
        if bold:
            f.setWeight(QFont.DemiBold)
        self.setFont(f)
        self.retint()

    def setKey(self, key: str) -> None:  # noqa: N802
        self._key = key
        self.retint()

    def retint(self) -> None:
        self.setStyleSheet("color: %s; background: transparent;" % C(self._key))


class VDivider(QWidget):
    """三栏之间那条竖细线。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(1)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C("border")))
        p.drawRect(QRectF(0, 8, 1, max(0, self.height() - 16)))
        p.end()


class StatCol(QWidget):
    """一层图标 / 一层数字（加粗）/ 一层说明，全部居中。"""

    def __init__(self, kind: str, color_key: str, caption: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.icon = StatIcon(kind, color_key)
        self.labValue = QLabel("--")
        f = QFont(self.font())
        f.setPointSizeF(f.pointSizeF() + 9)
        f.setWeight(QFont.Bold)
        self.labValue.setFont(f)
        self.labValue.setAlignment(Qt.AlignCenter)
        self.labCap = QLabel(caption)
        self.labCap.setAlignment(Qt.AlignCenter)
        f2 = QFont(self.font())
        f2.setPointSizeF(max(7.5, f2.pointSizeF() - 0.5))
        self.labCap.setFont(f2)
        lay.addWidget(self.icon, 0, Qt.AlignHCenter)
        lay.addWidget(self.labValue)
        lay.addWidget(self.labCap)
        self.setMinimumHeight(130)

    def setValue(self, v) -> None:  # noqa: N802
        self.labValue.setText(str(v))

    def retint(self) -> None:
        self.labValue.setStyleSheet("color: %s; background: transparent;" % C("text"))
        self.labCap.setStyleSheet("color: %s; background: transparent;" % C("sub"))
        self.icon.update()


class StatRow(NanoCard):
    """主页三栏数据卡：剩余次数 / 已跑次数 / 今日状态。"""

    def __init__(self, parent=None):
        super().__init__(padding=(8, 14, 8, 14), spacing=0, radius=18, parent=parent)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.colQuota = StatCol("basket", "ico_blue", "剩余次数")
        self.colDone = StatCol("clock", "ico_green", "已跑次数")
        self.colToday = StatCol("ring", "ico_gray", "今日状态")
        self._divs = [VDivider(), VDivider()]
        row.addWidget(self.colQuota, 1)
        row.addWidget(self._divs[0])
        row.addWidget(self.colDone, 1)
        row.addWidget(self._divs[1])
        row.addWidget(self.colToday, 1)
        self.col.addLayout(row)
        self.retint()

    def set_values(self, remaining=None, done=None, today=None) -> None:
        self.colQuota.setValue("--" if remaining in (None, "") else remaining)
        self.colDone.setValue("--" if done in (None, "") else done)
        self.colToday.setValue("--" if today in (None, "") else today)

    def set_logged_in(self, logged: bool) -> None:
        """未登录一律占位符 --。"""
        if not logged:
            self.set_values(None, None, None)

    def retint(self) -> None:
        for c in (self.colQuota, self.colDone, self.colToday):
            c.retint()
        for d in self._divs:
            d.update()


class RingButton(QWidget):
    """首页的巨型圆环按钮（Nano 的「一键连接」同款位置）。

    state: idle / busy / active
    """

    clicked = Signal()

    def __init__(self, diameter: int = 232, parent=None):
        super().__init__(parent)
        self._d = diameter
        self.setFixedSize(diameter, diameter)
        self._state = "idle"
        self._title = "开始跑步"
        self._sub = "点我开始本次"
        self._alt_title = ""
        self._alt_sub = ""
        self._hover = False
        self._press = False
        self._angle = 0
        self._progress = 1.0       # active 时圆弧占整圈的比例（= 剩余时间 / 总时间）
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)

    # ---- 外部接口 ----
    def setState(self, state: str) -> None:  # noqa: N802
        self._state = state if state in ("idle", "busy", "active") else "idle"
        if self._state == "busy":
            self._timer.start(16)
        else:
            self._timer.stop()
        self.update()

    def state(self) -> str:
        return self._state

    def setTexts(self, title: str, sub: str = "") -> None:  # noqa: N802
        self._title = title
        self._sub = sub
        self.update()

    def setAltTexts(self, title: str, sub: str = "") -> None:  # noqa: N802
        """鼠标悬停时替换的文案（跑起来后：倒计时 ↔「立即结束」）。"""
        self._alt_title = title
        self._alt_sub = sub
        self.update()

    def setProgress(self, frac) -> None:  # noqa: N802
        """active 状态那圈黑弧的长度：1.0=整圈，0.0=没了（随剩余时间收缩）。"""
        try:
            f = float(frac)
        except Exception:  # noqa: BLE001
            f = 1.0
        f = max(0.0, min(1.0, f))
        if abs(f - self._progress) < 0.0005:
            return
        self._progress = f
        self.update()

    # ---- 事件 ----
    def _tick(self):
        self._angle = (self._angle + 4) % 360
        self.update()

    def enterEvent(self, e):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        self._hover = False
        self.update()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._press = True
            self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self._press:
            self._press = False
            self.update()
            if self.rect().contains(e.position().toPoint()):
                self.clicked.emit()

    # ---- 绘制 ----
    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = min(self.width(), self.height())
        pad = 10
        outer = QRectF(pad, pad, d - 2 * pad, d - 2 * pad)
        cx, cy = outer.center().x(), outer.center().y()

        # 外发光（悬停时更亮）
        glow = QColor(C("accent"))
        glow.setAlpha(26 if self._hover else 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(outer.adjusted(-6, -6, 6, 6))

        # 轨道：还没跑起来时，悬停只把最外圈点亮（表示这里能点），不改字
        if self._hover and self._state != "active":
            track = QColor(C("accent"))
            track.setAlpha(135)          # 半透明：看得出「能点」，又不抢眼
            pen = QPen(track, 3)
        else:
            pen = QPen(QColor(C("border_hi")), 2)
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawEllipse(outer)

        # 进度/旋转弧
        arc_r = outer.adjusted(6, 6, -6, -6)
        pen2 = QPen(QColor(C("accent")), 3)
        pen2.setCapStyle(Qt.RoundCap)
        p.setPen(pen2)
        if self._state == "busy":
            p.drawArc(arc_r, int(-self._angle * 16), int(110 * 16))
        elif self._state == "active":
            frac = max(0.0, min(1.0, self._progress))
            if frac > 0.002:
                # 从 12 点开始顺时针走：剩余越少，弧越短
                p.drawArc(arc_r, int(90 * 16), int(-360.0 * frac * 16))

        # 内圆
        inner = outer.adjusted(20, 20, -20, -20)
        p.setPen(Qt.NoPen)
        base = QColor(C("ring_face"))
        if self._press:
            base = base.darker(112)
        elif self._hover:
            base = base.lighter(112)
        grad = QLinearGradient(inner.topLeft(), inner.bottomRight())
        grad.setColorAt(0.0, base)
        grad.setColorAt(1.0, QColor(C("ring_face")))
        p.setBrush(QBrush(grad))
        p.drawEllipse(inner)
        p.setPen(QPen(QColor(C("border_hi")), 1))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(inner)

        # 文字：只有真跑起来（active）且悬停时才换成「立即结束」；
        # idle/busy 阶段只亮外圈，文案保持不变
        title = self._title
        sub = self._sub
        if self._state == "active" and self._hover and self._alt_title:
            title, sub = self._alt_title, self._alt_sub
        title_col = QColor(C("err")) if (self._state == "active" and self._hover and self._alt_title) \
            else QColor(C("ring_text"))
        f = QFont(self.font())
        f.setPointSizeF(f.pointSizeF() + 7)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        tr = QRectF(inner.left(), cy - 30, inner.width(), 34)
        p.setPen(QPen(title_col))
        p.drawText(tr, Qt.AlignHCenter | Qt.AlignVCenter, title)

        f2 = QFont(self.font())
        f2.setPointSizeF(max(7.5, self.font().pointSizeF() - 1))
        p.setFont(f2)
        sub_col = QColor(C("ring_text"))
        sub_col.setAlpha(185)                     # 副标题：白字压暗一点
        p.setPen(QPen(sub_col))
        p.drawText(QRectF(inner.left(), cy + 4, inner.width(), 24),
                   Qt.AlignHCenter | Qt.AlignVCenter, sub)


# --------------------------------------------------------------------------- #
# 导航栏
# --------------------------------------------------------------------------- #
class NavItem(QPushButton):
    def __init__(self, text: str, icon=None, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._label = text
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        f = QFont(self.font())
        f.setPointSizeF(f.pointSizeF() + 2.2)     # 导航项字体放大
        f.setWeight(QFont.DemiBold)                # 加粗
        self.setFont(f)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(9, 3, -9, -3)
        path = QPainterPath()
        path.addRoundedRect(r, 11, 11)
        on = self.isChecked()
        en = self.isEnabled()
        if on and en:
            p.fillPath(path, QColor(C("card_hi")))
        elif self.underMouse() and en:
            p.fillPath(path, QColor(C("card")))
        if on and en:
            bar = QRectF(r.left() - 9 + 2, r.center().y() - 9, 3, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor(C("accent"))))
            p.drawRoundedRect(bar, 1.5, 1.5)

        # 图标（用 qfluentwidgets 的矢量图标，跟 Nano 的线性图标观感一致）
        tx = r.left() + 14
        if self._icon is not None:
            col = C("muted") if not en else (C("text") if on else C("sub"))
            try:
                pm = self._icon.icon(color=QColor(col)).pixmap(18, 18)
                p.drawPixmap(int(tx), int(r.center().y() - 9), pm)
                tx += 26
            except Exception:  # noqa: BLE001
                tx += 0
        if not en:
            col = C("muted")
        elif on:
            col = C("text")
        else:
            col = C("sub")
        p.setPen(QPen(QColor(col)))
        f = QFont(self.font())
        f.setWeight(QFont.DemiBold)                # 全部加粗（含未选中）
        p.setFont(f)
        p.drawText(QRectF(tx, r.top(), r.width() - tx, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._label)


class NavRail(QWidget):
    """左侧导航：logo + 5 个入口 + 底部主题切换。"""

    navigated = Signal(int)
    themeClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(212)
        self.items: list[NavItem] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 14, 10, 12)
        lay.setSpacing(4)

        # 顶部：只有站点域名（可点开浏览器），不再放 logo 和产品名
        head = QHBoxLayout()
        head.setContentsMargins(16, 8, 12, 12)
        head.setSpacing(0)
        self.brandLabel = QLabel(
            '<a href="https://nosport.run" style="color:%s;text-decoration:none;">'
            'nosport.run</a>' % C("sub"))
        self.brandLabel.setTextFormat(Qt.RichText)
        self.brandLabel.setOpenExternalLinks(True)
        self.brandLabel.setCursor(Qt.PointingHandCursor)
        self.brandLabel.setToolTip("打开 https://nosport.run")
        f0 = QFont(self.font())
        f0.setPointSizeF(f0.pointSizeF() + 1.2)
        f0.setWeight(QFont.DemiBold)
        self.brandLabel.setFont(f0)
        head.addWidget(self.brandLabel)
        head.addStretch(1)
        lay.addLayout(head)

        # 账号资料（学号 / 设备 / 学校）：logo 底下，三组居中上下排
        self._info_rows = None
        self.infoLabel = QLabel("")
        self.infoLabel.setTextFormat(Qt.RichText)
        self.infoLabel.setWordWrap(True)
        self.infoLabel.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        fInfo = QFont(self.font())
        fInfo.setPointSizeF(fInfo.pointSizeF() + 0.8)
        self.infoLabel.setFont(fInfo)
        self.infoLabel.setContentsMargins(8, 2, 8, 6)
        self.infoLabel.hide()
        lay.addWidget(self.infoLabel)
        lay.addSpacing(8)

        try:
            from qfluentwidgets import FluentIcon as FI
            icons = [FI.HOME, FI.PEOPLE, FI.SYNC, FI.SETTING]
        except Exception:  # noqa: BLE001
            icons = [None] * 4
        for i, text in enumerate(["主页", "账号", "次数", "高级"]):
            it = NavItem(text, icons[i])
            it.clicked.connect(lambda _=False, idx=i: self.select(idx))
            lay.addWidget(it)
            self.items.append(it)

        lay.addStretch(1)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background: %s;" % C("border"))
        lay.addWidget(sep)

        self.btnTheme = QPushButton("◐   切换主题")
        self.btnTheme.setCursor(Qt.PointingHandCursor)
        self.btnTheme.setFixedHeight(38)
        self.btnTheme.setStyleSheet(
            "QPushButton{background:transparent;border:none;color:%s;text-align:left;padding-left:22px;}"
            "QPushButton:hover{color:%s;}" % (C("sub"), C("text")))
        self.btnTheme.clicked.connect(self.themeClicked)
        lay.addWidget(self.btnTheme)

        self.verLabel = QLabel("v1.0.0")
        f3 = QFont(self.font())
        f3.setPointSizeF(max(7.5, f3.pointSizeF() - 1))
        self.verLabel.setFont(f3)
        self.verLabel.setContentsMargins(22, 0, 0, 4)
        lay.addWidget(self.verLabel)

        self.setAutoFillBackground(False)

    def set_info(self, rows=None) -> None:
        """logo 下面的账号资料。

        rows = [(标签, 值), ...] → 三组居中、上下排（学号 / 设备 / 学校）；
        传字符串则原样当纯文本显示；传空则整块藏起来。
        """
        self._info_rows = rows
        if not rows:
            self.infoLabel.setText("")
            self.infoLabel.hide()
            return
        if isinstance(rows, str):
            self.infoLabel.setTextFormat(Qt.PlainText)
            self.infoLabel.setText(rows)
            self.infoLabel.show()
            return
        self.infoLabel.setTextFormat(Qt.RichText)
        head = '<div align="center">'
        body = []
        for lab, val in rows:
            # 左栏只是辅助信息：标签和值都用灰阶（浅色下 #8B919B），不加黑不加粗过头
            body.append(
                '<p style="margin:0 0 1px 0;color:%s;font-size:8pt;">%s</p>'
                '<p style="margin:0 0 12px 0;color:%s;font-size:9.5pt;font-weight:500;">%s</p>'
                % (C("muted"), lab, C("muted"), val))
        self.infoLabel.setText(head + "".join(body) + "</div>")
        self.infoLabel.show()

    def set_version(self, text: str) -> None:
        self.verLabel.setText(text)

    def retint(self) -> None:
        """换主题时重刷左栏里写死颜色的几处（域名 / 主题按钮 / 资料富文本）。"""
        self.brandLabel.setText(
            '<a href="https://nosport.run" style="color:%s;text-decoration:none;">'
            'nosport.run</a>' % C("sub"))
        self.btnTheme.setStyleSheet(
            "QPushButton{background:transparent;border:none;color:%s;text-align:left;padding-left:22px;}"
            "QPushButton:hover{color:%s;}" % (C("sub"), C("text")))
        if self._info_rows:
            self.set_info(self._info_rows)

    def set_rail_width(self, width: int) -> None:
        self.setFixedWidth(max(196, min(380, int(width))))

    def select(self, idx: int) -> None:
        for i, it in enumerate(self.items):
            it.setChecked(i == idx)
        self.navigated.emit(idx)

    def set_allowed(self, allowed) -> None:
        """未登录时只放开 主页 / 账号，别的入口点不动（照 Nano 的未登录态）。"""
        allow = set(range(len(self.items))) if allowed is None else set(allowed)
        for i, it in enumerate(self.items):
            it.setEnabled(i in allow)
            it.setCursor(Qt.PointingHandCursor if i in allow else Qt.ArrowCursor)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C("rail")))
        p.setPen(QPen(QColor(C("border")), 1))
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())


_MARK_CACHE = {}          # path -> QPixmap（原图按原尺寸缓存，绘制时再缩放）


def _asset_roots():
    """按优先级列出可能存放 assets/ 的目录。

    开发态：<C>/ui/qtw_theme.py 的上两级 = <C>。
    打包态（PyInstaller onedir）：模块被打进 PYZ，__file__ 指向
    <_MEIPASS>/qtw_theme.pyc，只有一级 dirname 才是 _MEIPASS（_internal）。
    所以这里把两种形态都列出来，谁下面真有 assets/ 就用谁。
    """
    import os as _os
    import sys as _sys

    roots = []
    try:
        roots.append(_os.path.dirname(_os.path.abspath(__file__)))
    except NameError:
        pass
    mp = getattr(_sys, "_MEIPASS", "")
    if mp:
        roots.append(mp)
    if getattr(_sys, "frozen", False):
        exe_dir = _os.path.dirname(_os.path.abspath(_sys.executable))
        roots.append(exe_dir)
        roots.append(_os.path.join(exe_dir, "_internal"))
    try:
        roots.append(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    except NameError:
        pass
    out = []
    for r in roots:
        if r and r not in out:
            out.append(r)
    return out


def asset_path(name: str) -> str:
    """assets/<name> 的实际路径（先找存在的，找不到返回第一个候选）。"""
    import os as _os

    roots = _asset_roots()
    for r in roots:
        pth = _os.path.join(r, "assets", name)
        if _os.path.isfile(pth):
            return pth
    return _os.path.join(roots[0], "assets", name) if roots else name



def _mark_pixmap(path: str):
    """读 logo 位图并缓存；文件没了就返回 None（调用方退回旧画法）。"""
    from PySide6.QtGui import QPixmap
    if path in _MARK_CACHE:
        return _MARK_CACHE[path]
    pm = QPixmap(path)
    pm = pm if not pm.isNull() else None
    _MARK_CACHE[path] = pm
    return pm


def mark_path() -> str:
    """Nosport 徽标的实际路径（开发态 <C>/assets，打包态 _internal/assets）。"""
    return asset_path("nosport_mark.png")


class LogoMark(QWidget):
    """Nosport 徽标（蓝色做暂停手势的奔跑小人）。

    位图在 assets/nosport_mark.png；读不到时退回原来的 R 方块，界面不会崩。
    """

    def __init__(self, size: int = 30, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._size = size
        self._path = mark_path()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        r = QRectF(0, 0, self._size, self._size)
        pm = _mark_pixmap(self._path)
        if pm is not None:
            p.drawPixmap(r.toRect(), pm)
            return
        path = QPainterPath()
        path.addRoundedRect(r, self._size * 0.26, self._size * 0.26)
        p.fillPath(path, QColor(C("accent")))
        p.setPen(QPen(QColor(C("accent_fg")), max(2.0, self._size * 0.09)))
        f = QFont("Segoe UI", int(self._size * 0.46))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.drawText(r, Qt.AlignCenter, "R")


# --------------------------------------------------------------------------- #
# 标题栏
# --------------------------------------------------------------------------- #
class NumEdit(LineEdit):
    """数字输入框（替代 qfluentwidgets 的 SpinBox / DoubleSpinBox）。

    为什么不用 qfw 的 SpinBox：qfw 1.11.3 + Qt 6.12 下它内部那个 QLineEdit
    的宽度被算成 1px（lineEdit().geometry().width() == 1），数字看不见。
    本类只实现业务代码用到的那几个方法：setRange / setDecimals / setSuffix /
    setValue / value，签名与 SpinBox 对齐，替换时调用处不用改。
    """

    def __init__(self, kind: str = "int", parent=None):
        super().__init__(parent)
        self._kind = kind
        self._min = 0.0
        self._max = 1e12
        self._decimals = 0 if kind == "int" else 1
        self._suffix = ""
        self._value = 0.0
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.textEdited.connect(self._on_edit)
        self.editingFinished.connect(self._commit)
        self.setValue(0)

    # ---- 与 SpinBox 对齐的 API ----
    def setRange(self, lo, hi):  # noqa: N802
        self._min, self._max = float(lo), float(hi)

    def setDecimals(self, n):  # noqa: N802
        self._decimals = int(n)
        self._refresh()

    def setSuffix(self, s):  # noqa: N802
        self._suffix = str(s)
        self._refresh()

    def setValue(self, v):  # noqa: N802
        try:
            v = float(v)
        except Exception:  # noqa: BLE001
            v = self._min
        self._value = min(max(v, self._min), self._max)
        self._refresh()

    def value(self):
        if self._kind == "int":
            return int(round(self._value))
        return round(self._value, self._decimals)

    # ---- 内部 ----
    def _fmt(self, v: float) -> str:
        if self._kind == "int":
            core = str(int(round(v)))
        else:
            core = ("%.*f" % (self._decimals, v))
        return core + self._suffix

    def _refresh(self):
        self.setText(self._fmt(self._value))

    def _parse(self, text: str) -> float:
        if self._suffix:
            text = text.replace(self._suffix, "")
        text = text.strip().replace(",", "")
        try:
            return float(text)
        except Exception:  # noqa: BLE001
            return self._value

    def _on_edit(self, _t):
        # 正在打字（含只输入 "-" 这种中间态）时不要动文本，回车/失焦才归一
        pass

    def _commit(self):
        self.setValue(self._parse(self.text()))


def app_icon(size: int = 256, out: str | None = None):
    """程序图标：assets/app_icon.png（Nosport 徽标 + 深色圆角底）。

    文件不在时退回原来的"黑底白 R"画法，保证任何机器上都有图标。
    out 传路径时把 256px 的 png/ico 落盘（打包 exe 直接用）。
    """
    from PySide6.QtGui import QPixmap, QPainter, QPainterPath, QIcon
    import os as _os
    src = asset_path("app_icon.png")
    pm = None
    if _os.path.isfile(src):
        raw = QPixmap(src)
        if not raw.isNull():
            pm = raw.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if pm is None:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, size, size)
        path = QPainterPath()
        path.addRoundedRect(r, size * 0.22, size * 0.22)
        p.fillPath(path, QColor("#0A0B0D"))
        p.setPen(QPen(QColor("#FFFFFF"), max(2.0, size * 0.075)))
        fnt = QFont("Segoe UI", int(size * 0.46))
        fnt.setWeight(QFont.Bold)
        p.setFont(fnt)
        p.drawText(r, Qt.AlignCenter, "R")
        p.end()

    if out and _os.path.abspath(out) != _os.path.abspath(src):
        base = out[:-4] if out.lower().endswith(".png") else out
        try:
            pm.save(base + ".png", "PNG")
        except Exception:  # noqa: BLE001
            pass
        try:
            from PIL import Image  # 有 Pillow 就顺手出个多尺寸 ico
            img = Image.open(base + ".png").convert("RGBA")
            img.save(base + ".ico",
                     sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        except Exception:  # noqa: BLE001
            pass

    ico = QIcon()
    for s_ in (16, 24, 32, 48, 64, 128, 256):
        ico.addPixmap(pm.scaled(s_, s_, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    return ico


class TitleBar(QWidget):
    """自绘标题栏：可拖动 + 最小化/最大化/关闭。"""

    def __init__(self, win: "NanoWindow", title: str = ""):
        super().__init__(win)
        self._win = win
        self.setFixedHeight(46)
        self._drag = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 0, 10, 0)
        lay.setSpacing(8)
        self.lab = None
        if title:                      # 传空串就不画标题（Nano 的标题栏是空的）
            self.lab = QLabel(title)
            f = QFont(self.font())
            f.setPointSizeF(max(7.5, f.pointSizeF() - 1))
            self.lab.setFont(f)
            lay.addWidget(self.lab)
        lay.addStretch(1)

        self.btnMin = self._mk("—")
        self.btnMax = self._mk("▢")
        self.btnClose = self._mk("✕", danger=True)
        self.btnMin.clicked.connect(win.showMinimized)
        self.btnMax.clicked.connect(win.toggle_max)
        self.btnClose.clicked.connect(win.close)
        for b in (self.btnMin, self.btnMax, self.btnClose):
            lay.addWidget(b)
        self.setMouseTracking(True)

    def _mk(self, glyph: str, danger: bool = False) -> QPushButton:
        b = QPushButton(glyph)
        b.setFixedSize(34, 28)
        b.setCursor(Qt.PointingHandCursor)
        hov = "rgba(255,80,80,0.85)" if danger else C("card_hi")
        b.setStyleSheet(
            "QPushButton{background:transparent;border:none;color:%s;border-radius:8px;font-size:12px;}"
            "QPushButton:hover{background:%s;color:%s;}"
            % (C("sub"), hov, "#FFFFFF" if danger else C("text")))
        return b

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C("titlebar")))

    # 拖动
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self._win.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            pos = e.globalPosition().toPoint() - self._drag
            if self._win.isMaximized():
                self._win.showNormal()
            self._win.move(pos)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        self._win.toggle_max()


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
def _round_corners(hwnd: int) -> None:
    """Win11 圆角 + 深色边框（失败就算了，不影响功能）。"""
    try:
        v = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:  # noqa: BLE001
        pass


def _dark_titlebar(hwnd: int) -> None:
    try:
        v = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:  # noqa: BLE001
        pass


class RoundHelpButton(QWidget):
    """内容区右上角的小问号（常见问题入口），照 Nano 那个圆钮。"""

    clicked = Signal()

    def __init__(self, parent=None, size: int = 34, tip: str = "常见问题"):
        super().__init__(parent)
        self._d = size
        self._hover = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)

    def enterEvent(self, e):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        self._hover = False
        self.update()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        path = QPainterPath()
        path.addEllipse(r)
        p.fillPath(path, QColor(C("card_hi") if self._hover else C("card")))
        p.setPen(QPen(QColor(C("border_hi")), 1))
        p.drawPath(path)
        f = QFont(self.font())
        f.setPointSizeF(max(8.0, f.pointSizeF() + 1.6))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(QColor(C("text") if self._hover else C("sub"))))
        p.drawText(r, Qt.AlignCenter, "?")


class NanoWindow(QWidget):
    """无边框圆角窗口：左导航 + 标题栏 + 内容区。"""

    MIN_W, MIN_H = 900, 620
    DEFAULT_W, DEFAULT_H = 900, 620       # 用户指定的默认窗口尺寸
    RAIL_RATIO = 0.27                     # 左栏占宽比例，照 Nano（360/1338）

    def __init__(self, title: str = ""):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.Window)
        self.setMinimumSize(self.MIN_W, self.MIN_H)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._title = title

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.navRail = NavRail(self)
        row.addWidget(self.navRail)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.titleBar = TitleBar(self, title)
        right.addWidget(self.titleBar)

        self.stackedWidget = QStackedWidget(self)
        self.stackedWidget.setStyleSheet("background: transparent;")
        right.addWidget(self.stackedWidget, 1)

        row.addLayout(right, 1)
        outer.addLayout(row, 1)

        # 内容区右上角的「常见问题」小问号（浮在页面上，由业务层决定显隐）
        self.helpBtn = RoundHelpButton(self)
        self.helpBtn.hide()

        self.navRail.navigated.connect(self.stackedWidget.setCurrentIndex)
        self.navRail.themeClicked.connect(self._cycle_theme)
        self._theme_name = "dark"
        self._resize_edge = None
        self._cur_shape = None
        self.setMouseTracking(True)
        app = QApplication.instance()
        if app is not None:
            # 子控件会吃掉 mouseMoveEvent，边框变指针只能在 App 层拦
            app.installEventFilter(self)

    # ---- 兼容 FluentWindow 的一个 API，业务层不用改 ----
    def addSubInterface(self, page, icon=None, text: str = "", **kw):  # noqa: N802
        self.stackedWidget.addWidget(page)
        if not self.navRail.items or len(self.navRail.items) < self.stackedWidget.count():
            pass
        idx = self.stackedWidget.count() - 1
        if idx == 0:
            self.navRail.select(0)
        return page

    # ---- 主题 ----
    def _cycle_theme(self):
        self._theme_name = "light" if self._theme_name == "dark" else "dark"
        apply_theme(self._theme_name)
        self.update()
        if not self.isMaximized():
            self.resize(self.width() + 1, self.height())
            self.resize(self.width() - 1, self.height())

    # ---- 窗口行为 ----
    def toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        try:
            hwnd = int(self.winId())
            _round_corners(hwnd)
            if self._theme_name == "dark":
                _dark_titlebar(hwnd)
        except Exception:  # noqa: BLE001
            pass

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C("bg")))

    def _shape_for(self, edges):
        if not edges:
            return None
        lr = bool(edges & (Qt.LeftEdge | Qt.RightEdge))
        tb = bool(edges & (Qt.TopEdge | Qt.BottomEdge))
        if lr and tb:
            same = (bool(edges & Qt.LeftEdge) == bool(edges & Qt.TopEdge)) or                    (bool(edges & Qt.RightEdge) == bool(edges & Qt.BottomEdge))
            return Qt.SizeFDiagCursor if same else Qt.SizeBDiagCursor
        if lr:
            return Qt.SizeHorCursor
        if tb:
            return Qt.SizeVerCursor
        return None

    def _set_shape(self, shape):
        if shape == self._cur_shape:
            return
        if self._cur_shape is not None:
            QApplication.restoreOverrideCursor()
        if shape is not None:
            QApplication.setOverrideCursor(shape)
        else:
            self.unsetCursor()      # 顺手清掉残留的控件光标，免得指针卡成「伸缩」
        self._cur_shape = shape

    def eventFilter(self, obj, ev):  # noqa: N802
        t = ev.type()
        if t in (QEvent.MouseMove, QEvent.HoverMove, QEvent.MouseButtonPress):
            try:
                if (isinstance(obj, QWidget) and obj.window() is self and self.isVisible()
                        and not self.isMaximized()):
                    pos = self.mapFromGlobal(ev.globalPosition().toPoint())
                    if self.rect().contains(pos):
                        edges = self._edges_at(pos)
                        if t == QEvent.MouseButtonPress:
                            if edges and ev.button() == Qt.LeftButton:
                                self._set_shape(None)
                                wh = self.windowHandle()
                                if wh is not None:
                                    wh.startSystemResize(edges)
                                    return True
                        else:
                            self._set_shape(self._shape_for(edges))
                    else:
                        self._set_shape(None)
            except Exception:  # noqa: BLE001
                pass
        elif t == QEvent.Leave:
            try:
                if not isinstance(obj, QWidget) or obj.window() is self:
                    self._set_shape(None)
            except Exception:  # noqa: BLE001
                pass
        return super().eventFilter(obj, ev)

    def _edges_at(self, pos: QPoint):
        m = 6
        rect = self.rect()
        left = pos.x() <= m
        right = pos.x() >= rect.width() - m
        top = pos.y() <= m
        bottom = pos.y() >= rect.height() - m
        edges = Qt.Edges()
        if left:
            edges |= Qt.LeftEdge
        if right:
            edges |= Qt.RightEdge
        if top:
            edges |= Qt.TopEdge
        if bottom:
            edges |= Qt.BottomEdge
        return edges

    def mouseMoveEvent(self, e):  # noqa: N802
        # 光标全部交给 eventFilter 的 override 栈处理；这里再 setCursor 会和它打架，
        # 出现「鼠标指针偶尔卡成伸缩箭头」的毛病。
        self.unsetCursor()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and not self.isMaximized():
            edges = self._edges_at(e.position().toPoint())
            if edges:
                wh = self.windowHandle()
                if wh is not None:
                    wh.startSystemResize(edges)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        try:
            self.navRail.set_rail_width(int(self.width() * self.RAIL_RATIO))
        except Exception:  # noqa: BLE001
            pass
        ov = getattr(self, "overlay", None)
        if ov is not None:
            ov.setGeometry(self.rect())
        hb = getattr(self, "helpBtn", None)
        if hb is not None:
            hb.move(self.width() - hb.width() - 26, self.titleBar.height() + 14)
            hb.raise_()


def card(*args, **kwargs):
    return NanoCard(*args, **kwargs)


# --------------------------------------------------------------------------- #
# 未登录主页的大圆图标（照搬 Nano：灰蓝实心圆 + 白色「双人 + wifi」）
# --------------------------------------------------------------------------- #
BRANDS = [
    "苹果", "华为", "荣耀", "小米", "红米", "OPPO", "一加", "真我", "vivo", "iQOO",
    "红魔", "努比亚", "星芒", "三星", "中兴", "诺基亚", "黑鲨", "8848", "魅族", "360",
    "谷歌", "索尼", "摩托罗拉", "海信", "酷派", "蓝狐", "华硕", "飞利浦", "乐视", "锤子",
    "菠萝", "鸭梨", "小辣椒", "康佳", "TCL", "麦芒", "小天才", "想不到了", "真的有人看吗",
    "Ciallo～(∠・ω< )⌒☆",
]
BRAND_EGG_FROM = 15          # 诺基亚（中兴之后）起全是彩蛋
BRAND_EGG_TEXT = "不是，你真选啊？不支持该机型"


def _draw_person(p: QPainter, cx: float, cy: float, s: float) -> None:
    """白色小人：一个头 + 一个圆角肩。"""
    r = s * 0.30
    p.drawEllipse(QRectF(cx - r, cy - s * 0.62, 2 * r, 2 * r))
    path = QPainterPath()
    path.moveTo(cx - s * 0.54, cy + s * 0.60)
    path.lineTo(cx - s * 0.54, cy + s * 0.16)
    path.quadTo(cx - s * 0.54, cy - s * 0.06, cx - s * 0.24, cy - s * 0.06)
    path.lineTo(cx + s * 0.24, cy - s * 0.06)
    path.quadTo(cx + s * 0.54, cy - s * 0.06, cx + s * 0.54, cy + s * 0.16)
    path.lineTo(cx + s * 0.54, cy + s * 0.60)
    path.closeSubpath()
    p.drawPath(path)


class LoginCircle(QWidget):
    """未登录态的主图：灰蓝大圆 + 白色图标，点一下就走登录流程。"""

    clicked = Signal()

    def __init__(self, diameter: int = 180, parent=None):
        super().__init__(parent)
        self._d = int(diameter)
        self.setFixedSize(self._d, self._d)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = float(min(self.width(), self.height()))
        cx = cy = d / 2.0
        p.setPen(Qt.NoPen)

        halo = QColor(C("hero"))
        halo.setAlpha(38)
        p.setBrush(halo)
        p.drawEllipse(QRectF(0, 0, d, d))

        p.setBrush(QColor(C("hero")))
        p.drawEllipse(QRectF(d * 0.055, d * 0.055, d * 0.89, d * 0.89))

        p.setBrush(QColor("#FFFFFF"))
        _draw_person(p, cx - d * 0.195, cy + d * 0.150, d * 0.215)
        _draw_person(p, cx + d * 0.195, cy + d * 0.150, d * 0.215)
        # 信号弧：两人之间往上散的三道弧
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#FFFFFF"), max(1.8, d * 0.023), Qt.SolidLine, Qt.RoundCap))
        for k in (0.10, 0.155, 0.21):
            rad = d * k
            rect = QRectF(cx - rad, cy + d * 0.075 - rad, rad * 2, rad * 2)
            p.drawArc(rect, 32 * 16, 116 * 16)
        p.end()


# --------------------------------------------------------------------------- #
# 品牌下拉（一次只露 4 项，滚轮滚；后面那些是彩蛋）
# --------------------------------------------------------------------------- #
class _RowList(QListWidget):
    """一格滚轮只滚一行。

    QListWidget 默认按 ScrollPerPixel + 系统 step 走，一格能滑三行；
    这里直接按行高改滚动条数值，做到「鼠标动一格 = 列表滑一格」。
    """

    ROW_H = 34

    def wheelEvent(self, e):  # noqa: N802
        d = e.angleDelta().y()
        if not d:
            return super().wheelEvent(e)
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() - (self.ROW_H if d > 0 else -self.ROW_H))
        e.accept()


class BrandPopup(QFrame):
    picked = Signal(int)

    ROW_H = 34

    def __init__(self, items, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("BrandPopup")
        self.setFixedHeight(self.ROW_H * 4 + 8)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        self.list = _RowList(self)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            "QListWidget{background:%s;border:none;outline:0;color:%s;}"
            "QListWidget::item{height:%dpx;padding-left:12px;border-radius:8px;}"
            "QListWidget::item:hover{background:%s;}"
            "QListWidget::item:selected{background:%s;color:%s;}"
            "QScrollBar:vertical{background:transparent;width:8px;margin:2px;}"
            "QScrollBar::handle:vertical{background:%s;border-radius:4px;min-height:24px;}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
            "QScrollBar::add-page,QScrollBar::sub-page{background:transparent;}"
            % (C("card"), C("text"), self.ROW_H, C("card_hi"), C("card_hi"),
               C("text"), C("border_hi")))
        for i, t in enumerate(items):
            it = QListWidgetItem(t)
            it.setSizeHint(QSize(10, self.ROW_H))
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
        lay.addWidget(self.list)
        self.list.itemClicked.connect(self._on_click)

    def _on_click(self, item):
        self.picked.emit(int(item.data(Qt.UserRole)))
        self.close()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        p.fillPath(path, QColor(C("card")))
        p.setPen(QPen(QColor(C("border_hi")), 1))
        p.drawPath(path)
        p.end()


class BrandCombo(QWidget):
    """自绘下拉：只露 4 行、滚轮滚动；点中兴之后的都弹彩蛋。"""

    egg = Signal(str)          # 要弹的提示文字
    changed = Signal(str)      # 选中了某个品牌（含程序 setText）

    def __init__(self, items=None, parent=None):
        super().__init__(parent)
        self.items = list(items if items is not None else BRANDS)
        self._text = ""
        self.setFixedHeight(40)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._popup = None

    # ---- 与 LineEdit 对齐的小 API ----
    def text(self) -> str:
        return self._text

    def setText(self, t) -> None:  # noqa: N802
        self._text = "" if t is None else str(t)
        self.update()
        self.changed.emit(self._text)

    def clear(self) -> None:
        self.setText("")

    # ---- 交互 ----
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._open()

    def _open(self):
        pop = BrandPopup(self.items, self.window())
        pop.setFixedWidth(max(220, self.width()))
        pop.move(self.mapToGlobal(QPoint(0, self.height() + 6)))
        pop.picked.connect(self._on_pick)
        pop.show()
        self._popup = pop

    def _on_pick(self, idx: int):
        # 第一件事是收起下拉：BrandPopup 是 Qt.Popup 独立顶层窗口，层级比对话框还高，
        # 不先关掉的话后面的彩蛋提示框会被它压在下面。
        pop, self._popup = self._popup, None
        if pop is not None:
            pop.hide()
            pop.close()
        if idx < 0 or idx >= len(self.items):
            return
        last = len(self.items) - 1
        if idx == last:
            QTimer.singleShot(120, lambda t=self.items[last]: self.egg.emit(t))
            return
        if idx >= BRAND_EGG_FROM:
            QTimer.singleShot(120, lambda: self.egg.emit(BRAND_EGG_TEXT))
            return
        self.setText(self.items[idx])

    # ---- 绘制 ----
    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        p.fillPath(path, QColor(C("card_soft")))
        p.setPen(QPen(QColor(C("border")), 1))
        p.drawPath(path)

        p.setPen(QPen(QColor(C("text") if self._text else C("muted"))))
        p.setFont(QFont(self.font()))
        txt = self._text or "选择手机品牌"
        p.drawText(QRectF(r.left() + 12, r.top(), r.width() - 46, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, txt)

        p.setPen(QPen(QColor(C("sub")), 1.6, Qt.SolidLine, Qt.RoundCap))
        cx = r.right() - 20
        cy = r.center().y()
        p.drawLine(QPoint(int(cx - 4), int(cy - 2)), QPoint(int(cx), int(cy + 2)))
        p.drawLine(QPoint(int(cx), int(cy + 2)), QPoint(int(cx + 4), int(cy - 2)))
        p.end()


class ClickLabel(QLabel):
    """可以点的文字（空态里的「请先登录～，戳我！」）。"""

    clicked = Signal()

    def __init__(self, text: str = "", parent=None, size_delta: float = 0.0,
                 tone: str = "sub"):
        super().__init__(text, parent)
        self._delta = size_delta
        self._tone = tone
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        f = QFont(self.font())
        f.setPointSizeF(max(7.5, f.pointSizeF() + size_delta))
        self.setFont(f)
        self.retint()

    def retint(self) -> None:
        self.setStyleSheet("color:%s;background:transparent;" % C(self._tone))

    def setTone(self, tone: str) -> None:  # noqa: N802
        self._tone = tone
        self.retint()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


def blue_button(text: str = "登录 / 注册") -> QPushButton:
    """Nano 登录页那颗蓝底白字的大按钮。"""
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setMinimumHeight(50)
    b.setStyleSheet(
        "QPushButton{background:#2F5C8E;color:#FFFFFF;border:none;border-radius:10px;"
        "font-size:12pt;font-weight:600;}"
        "QPushButton:hover{background:#3A6DA6;}"
        "QPushButton:pressed{background:#27496F;}"
        "QPushButton:disabled{background:#9DAAB8;color:#F0F2F5;}"
    )
    return b



# --------------------------------------------------------------------------- #
# 入网型号：规则 / 示例 / 问号
# --------------------------------------------------------------------------- #
MODEL_HELP = (
    "型号需填写手机的<b>入网型号</b>，而非销售型号"
    "（如 iPhone 18 Pro Max 的入网型号为 A3718，再如 vivo X300s 的入网型号是 V2548A）。"
    "<br><br>该信息可在手机 <b>设置 → 通用 → 关于本机 → 版本信息 → 型号</b> 中查询"
    "（不同品牌略有差异，也可以直接询问 AI）。"
)

# 品牌 -> (校验正则, 示例)。规则来自
# https://github.com/KHwang9883/MobileModels/blob/master/misc/naming-rules.md
MODEL_RULES = {
    "苹果": (r"^A\d{4}$", "A3718"),
    "华为": (r"^[A-Z]{2,4}-[A-Z0-9]{4,5}$", "NOH-AN00"),
    "荣耀": (r"^[A-Z]{2,4}-[A-Z0-9]{4,5}$", "NTH-AN00"),
    "麦芒": (r"^[A-Z]{2,4}-[A-Z0-9]{4,5}$", "TYH-AN00"),
    "小米": (r"^(M\d{4}[A-Z0-9]{3,5}|M\d{3}[A-Z]{2}|\d{4,8}[A-Z]|\d{4,5}[A-Z]{2}\d{1,3}[A-Z])$", "M2102K1AC"),
    "红米": (r"^(M\d{4}[A-Z0-9]{3,5}|M\d{3}[A-Z]{2}|\d{4,8}[A-Z]|\d{4,5}[A-Z]{2}\d{1,3}[A-Z])$", "22127RK46C"),
    "OPPO": (r"^(P[A-Z]{2}[MT1]\d{2}|CPH\d{4})$", "PFDM00"),
    "一加": (r"^(P[A-Z]{2}[MT1]\d{2}|CPH\d{4})$", "PGKM10"),
    "真我": (r"^RM[XPW]\d{4,6}$", "RMX3820"),
    "vivo": (r"^[VIJ]\d{4}[A-Z]{0,3}$", "V2353A"),
    "iQOO": (r"^[VIJ]\d{4}[A-Z]{0,3}$", "I2301"),
    "努比亚": (r"^(NX\d{3}[A-Z]|NP\d{2}[A-Z])$", "NX669J"),
    "红魔": (r"^(NX\d{3}[A-Z]|NP\d{2}[A-Z])$", "NX729J"),
    "三星": (r"^SM-[A-Z]\d{3}[A-Z0-9]{0,2}$", "SM-S9280"),
    "魅族": (r"^[A-Z]\d{3}[A-Z]$", "M971Q"),
    "摩托罗拉": (r"^XT\d{4}-\d{1,2}$", "XT2201-2"),
    "诺基亚": (r"^TA-\d{4}$", "TA-1043"),
    "黑鲨": (r"^[A-Z]{3,6} [A-Z]{3}-[AH]0$", "SHARK PRS-A0"),
    "360": (r"^\d{4}-[A-Z]\d{2}$", "1503-A01"),
}

MODEL_FALLBACK_HINT = "入网型号：如 A3718 / V2353A，不是销售名"

# 通用形态：入网型号只可能是「字母/数字/空格/点/下划线/加号/减号」，
# 3~32 字符，且必须以字母或数字开头（挡掉中文、emoji、"！！" 这类乱填）。
MODEL_SHAPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+\-]{2,31}$")


def model_example(brand: str) -> str:
    """该品牌的入网型号示例（没有规则就返回通用示例）。"""
    return MODEL_RULES.get((brand or "").strip(), ("", "V2353A"))[1]


def model_placeholder(brand: str) -> str:
    """输入框占位文案：选完品牌后跟着变。"""
    b = (brand or "").strip()
    if b in MODEL_RULES:
        return "入网型号：%s手机示例 %s" % (b, MODEL_RULES[b][1])
    if b:
        return "入网型号：如 V2353A"
    return MODEL_FALLBACK_HINT


def model_ok(brand: str, model: str) -> bool:
    """先过通用形态，再按品牌规则；没收录的品牌要求字母数字混合（不再一律放行）。"""
    m = (model or "").strip()
    if not m:
        return False
    if not MODEL_SHAPE.match(m):
        return False
    rule = MODEL_RULES.get((brand or "").strip())
    if rule:
        try:
            return re.match(rule[0], m.upper()) is not None
        except Exception:  # noqa: BLE001
            return True
    # 没收录的品牌：至少字母 + 数字混着来，挡掉 111111 / abcd / 1234 这种乱填
    return bool(re.search(r"[A-Za-z]", m)) and bool(re.search(r"\d", m))


class HelpDot(QWidget):
    """型号旁边的小问号：悬停出提示，点一下弹规则。"""

    clicked = Signal()

    def __init__(self, tip: str = "型号规则", parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self._tip = tip

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(C("border_hi")), 1))
        p.setBrush(QBrush(QColor(C("card_soft"))))
        p.drawEllipse(r)
        f = QFont(self.font())
        f.setPointSizeF(max(6.5, f.pointSizeF() - 2.2))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(QColor(C("sub"))))
        p.drawText(r, Qt.AlignCenter, "?")


def check_model_dialog(parent, model: str = "", brand: str = ""):
    """规则弹窗（调用方给 parent，qfw 的 MessageBox 必须是它）。"""
    from qfluentwidgets import MessageBox
    box = MessageBox("型号规则", "", parent)
    box.contentLabel.setTextFormat(Qt.RichText)
    box.contentLabel.setText(MODEL_HELP)
    box.yesButton.setText("知道了")
    box.cancelButton.hide()
    box.yesButton.setMinimumWidth(200)
    return box


import re  # noqa: E402  （放在末尾，避免动文件头的 import 区）
