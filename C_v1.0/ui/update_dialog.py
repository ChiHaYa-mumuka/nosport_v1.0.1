# -*- coding: utf-8 -*-
"""软件内更新：下载进度条 + 覆盖安装 + 自动重启。

pyc 里的原逻辑是 force 时弹「必须更新 / 打开下载页」，点下去走 QDesktopServices.openUrl，
而 pol["download"] 是 B 给的 dict，QUrl(dict) 直接 TypeError（真实崩溃点）。
这里整段接管：自己画窗、自己下载（复用 c2_boot.download_update 的断点与 sha256 校验）、
自己解包、自己写 .cmd 覆盖重启，不再依赖浏览器。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QVBoxLayout)

import c2_boot
import selfupdate

QSS = """
QDialog { background: #1f2126; }
QLabel#t { color: #ffffff; font-size: 18px; font-weight: 600; }
QLabel#b { color: #cfd3da; font-size: 12px; }
QLabel#s { color: #8b93a1; font-size: 11px; }
QProgressBar { border: none; background: #2c2f36; border-radius: 4px; height: 8px; }
QProgressBar::chunk { background: #4c8dff; border-radius: 4px; }
QPushButton { background: #2c2f36; color: #e6e9ef; border: none; border-radius: 6px;
              padding: 8px 18px; font-size: 12px; }
QPushButton:hover { background: #363a43; }
QPushButton#p { background: #2f6bdd; color: #ffffff; }
QPushButton#p:hover { background: #3b79ee; }
QPushButton:disabled { color: #6b7280; }
"""


SITE = "https://nosport.run"


def _mb(n: int) -> str:
    return "%.1f MB" % (n / 1024 / 1024) if n else "?"


class _Worker(QThread):
    progress = Signal(int, int)          # done, total
    ok = Signal(str)                     # staged_dir
    fail = Signal(str)

    def __init__(self, dl: dict, ver: str):
        super().__init__()
        self.dl = dict(dl or {})
        self.ver = ver

    def run(self) -> None:
        try:
            r = c2_boot.download_update(self.dl, on_progress=self._p)
            if not r.get("ok"):
                self.fail.emit(str(r.get("err") or "下载失败"))
                return
            st = c2_boot.stage_update(r["path"], self.ver or "latest")
            if not st.get("ok"):
                self.fail.emit(str(st.get("err") or "解包失败"))
                return
            self.ok.emit(str(st["dir"]))
        except Exception as e:  # noqa: BLE001
            self.fail.emit("%s: %s" % (type(e).__name__, e))

    def _p(self, done: int, total: int) -> None:
        self.progress.emit(int(done), int(total or 0))


class UpdateDialog(QDialog):
    """返回后看 .action：skip（先继续）/ restart（已交给 .cmd，需要退出）/ quit。"""

    def __init__(self, parent, info: dict):
        super().__init__(parent)
        self.info = dict(info or {})
        self.action = "skip"
        self._worker: _Worker | None = None
        self.setWindowTitle("软件更新")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.setStyleSheet(QSS)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        latest = self.info.get("latest") or "?"
        local = self.info.get("local") or ""
        force = bool(self.info.get("force"))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)

        t = QLabel("必须更新" if force else "发现新版本 %s" % latest)
        t.setObjectName("t")
        lay.addWidget(t)

        notes = [str(x) for x in (self.info.get("notes") or []) if str(x).strip()]
        body = ("当前版本 %s → 最新 %s\n\n" % (local or "?", latest)) + (
            "\n".join("· " + n for n in notes) if notes else "· 修复与优化")
        b = QLabel(body)
        b.setObjectName("b")
        b.setWordWrap(True)
        lay.addWidget(b)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)

        self.stat = QLabel("更新包约 %s，下载完成后会自动替换并重启软件" % _mb(int(self.info.get("size") or 0)))
        self.stat.setObjectName("s")
        self.stat.setWordWrap(True)
        lay.addWidget(self.stat)

        # 自动更新彻底失败时的兜底：把直链摆出来，用户能自己点/自己复制
        url = str((self.info.get("download") or {}).get("url") or "")
        if url:
            self.link = QLabel(url)
            self.link.setObjectName("s")
            self.link.setWordWrap(True)
            self.link.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.link.hide()
            lay.addWidget(self.link)
        else:
            self.link = None

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_later = QPushButton("先继续" if not force else "退出程序")
        self.btn_later.clicked.connect(self._later)
        row.addWidget(self.btn_later)
        self.btn_manual = QPushButton("手动下载")
        self.btn_manual.setToolTip("用浏览器打开官网下载最新包，解压覆盖本目录即可")
        self.btn_manual.clicked.connect(self._manual)
        row.addWidget(self.btn_manual)
        self.btn_go = QPushButton("立即更新")
        self.btn_go.setObjectName("p")
        self.btn_go.clicked.connect(self._start)
        row.addWidget(self.btn_go)
        lay.addLayout(row)

    # ---- 交互 ----
    def _later(self) -> None:
        self.action = "skip" if not self.info.get("force") else "quit"
        self.reject()

    def _manual(self) -> None:
        """纯字符串给 QUrl —— 千万别把 B 端返回的 dict 直接塞进去（1.0.6 崩溃点）。"""
        try:
            QDesktopServices.openUrl(QUrl(SITE))
        except Exception:                        # noqa: BLE001
            pass
        if self.link is not None:
            self.link.show()
            self.stat.setText("已打开官网。若浏览器没反应，复制下面这行到浏览器：")

    def _start(self) -> None:
        self.btn_go.setEnabled(False)
        self.btn_later.setEnabled(False)
        self.bar.show()
        self.stat.setText("正在下载…")
        self._worker = _Worker(self.info.get("download") or {}, str(self.info.get("latest") or ""))
        self._worker.progress.connect(self._on_progress)
        self._worker.ok.connect(self._on_ok)
        self._worker.fail.connect(self._on_fail)
        self._worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        if total:
            self.bar.setValue(min(1000, int(done * 1000 / total)))
            self.stat.setText("正在下载… %s / %s（%d%%）" % (_mb(done), _mb(total), int(done * 100 / total)))
        else:
            self.stat.setText("正在下载… %s" % _mb(done))

    def _on_ok(self, staged: str) -> None:
        self.bar.setValue(1000)
        self.stat.setText("下载完成，正在替换文件…")
        try:
            selfupdate.wait_for_staged_stable(staged)
            bat = selfupdate.build_installer(staged, str(c2_boot.APP_ROOT), os.getpid())
            selfupdate.launch_installer(bat)
            self.action = "restart"
            self.accept()
        except Exception as e:  # noqa: BLE001
            self._on_fail("%s: %s" % (type(e).__name__, e))

    def _on_fail(self, err: str) -> None:
        tail = "\n（也可以手动到 https://nosport.run 下载最新包，解压覆盖本目录）" \
            if self.info.get("force") else ""
        self.stat.setText("更新失败：" + err + tail)
        if self.link is not None:
            self.link.show()
        self.btn_go.setEnabled(True)
        self.btn_go.setText("重试")
        self.btn_later.setEnabled(True)
        self.bar.hide()

    def closeEvent(self, ev) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.terminate()
        super().closeEvent(ev)


def info_from(policy: dict, local_ver: str = "") -> dict:
    """把 c2_boot.policy_of 的结果整理成对话框要的样子（download 保留原始 dict）。"""
    pol = dict(policy or {})
    dl = pol.get("download") or {}
    if isinstance(dl, str):                      # 兜底：老接口给的是纯 URL
        dl = {"url": dl}
    return {
        "latest": pol.get("latest") or "",
        "local": pol.get("local") or local_ver,
        "notes": pol.get("notes") or [],
        "download": dl,
        "size": int(dl.get("size") or 0),
        "force": str(pol.get("action") or "") == "force",
    }


def ask_update(parent, policy: dict, local_ver: str = "") -> str:
    """弹窗；返回 skip / quit / restart。restart 表示 .cmd 已拉起，调用方应立刻退出。"""
    info = info_from(policy, local_ver)
    if not str((info.get("download") or {}).get("url") or "").strip():
        return "skip"
    dlg = UpdateDialog(parent, info)
    dlg.exec()
    return dlg.action