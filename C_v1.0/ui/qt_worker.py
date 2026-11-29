# -*- coding: utf-8 -*-
"""Qt 侧的「线程 + 日志 + 弹窗」三件套。

三件事，彼此独立：
    1) Worker       —— 把一个阻塞函数丢到 QThread 里，结果用信号回主线程；
    2) StreamBridge —— 把工作线程里的 print() 接进界面日志（同时仍写原 stdout）；
    3) DialogBridge —— 把 prompts.HOOK 变成界面弹窗（工作线程阻塞等用户点完）。

为什么不用 sys.stdout 全局替换成 Tk 那种 redirect：
    老外壳用 queue + 100ms 轮询，日志要延迟一拍才显示；
    Qt 这边直接 emit 信号 → 队列连接 → 主线程追加文本，逐行实时，
    也不用担心关闭窗口时还在写控件（_alive 标志兜底）。
"""
from __future__ import annotations

import sys
import threading
import time
import traceback

from PySide6.QtCore import QObject, QThread, Signal, Qt
from PySide6.QtWidgets import QApplication

from qfluentwidgets import MessageBox


# --------------------------------------------------------------------------- #
# 1) 后台任务
# --------------------------------------------------------------------------- #
def _pretty_error(exc: BaseException) -> str:
    """把异常翻成「给人看」的一行字。

    为什么不能直接 traceback.format_exc()：界面（pyc 里 _login_flow_fail）拿到错误
    文本后用正则抓「第一个数字」当剩余秒数，traceback 的第一行永远是
    'File "qt_worker.py", line 48, in run' —— 于是限速提示恒定显示「再等 48 秒」，
    等一分钟也没用（真实秒数在 BError.retry_after 里躺着，从没进过文本）。

    所以这里：限速类错误把真实秒数写在最前面，别的错误只给「代码: 消息」，
    完整 traceback 仍旧打日志，不影响排查。
    """
    code = str(getattr(exc, "code", "") or "")
    msg = str(getattr(exc, "message", "") or exc or "").strip()
    status = int(getattr(exc, "status", 0) or 0)
    sec = getattr(exc, "retry_after", 0) or 0
    try:
        sec = int(sec)
    except Exception:  # noqa: BLE001
        sec = 0
    if code == "RATE_LIMITED" or "频繁" in msg or sec:
        if sec > 0:
            return f"{sec} 秒后再试 RATE_LIMITED：{msg or '请求过于频繁'}"
        return f"RATE_LIMITED：{msg or '请求过于频繁，等一会儿再试'}"
    if code.startswith("HTTP_") and status >= 500:
        return (f"HTTP_{status}：B 端暂时连不上（网关/隧道问题），"
                f"过 1 分钟再点【登录 / 注册】。")
    if code:
        return f"{code}：{msg}"
    return msg or type(exc).__name__


class Worker(QThread):
    """跑一个阻塞函数：done(结果) / failed(异常文本)。"""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, /, *args, name: str = "", **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.result = None
        self.error = ""
        if name:
            self.setObjectName(name)

    def run(self) -> None:  # noqa: D401
        try:
            self.result = self._fn(*self._args, **self._kwargs)
        except Exception as exc:  # noqa: BLE001
            self.error = _pretty_error(exc)
            try:
                print(traceback.format_exc(), flush=True)   # 日志里留全栈，界面只给一行
            except Exception:  # noqa: BLE001
                pass
            self.failed.emit(self.error)
            return
        self.done.emit(self.result)


def run_in_thread(owner, fn, on_done=None, on_fail=None, name: str = "", *args,
                  **kwargs) -> Worker:
    """起一个 Worker，并把引用挂到 owner 上防止被 GC。

    owner 一般是窗口（QWidget），只用来保活 + 便于统一收尾。
    """
    w = Worker(fn, *args, name=name, **kwargs)
    keep = getattr(owner, "_jobs", None)
    if keep is None:
        keep = []
        owner._jobs = keep
    keep.append(w)

    def _cleanup(*_):
        try:
            keep.remove(w)
        except ValueError:
            pass

    if on_done:
        w.done.connect(on_done)
    if on_fail:
        w.failed.connect(on_fail)
    w.finished.connect(_cleanup)
    w.start()
    return w


def busy_running(owner) -> bool:
    """还有活没跑完？"""
    for w in list(getattr(owner, "_jobs", []) or []):
        if w.isRunning():
            return True
    return False


# --------------------------------------------------------------------------- #
# 2) print → 界面日志
# --------------------------------------------------------------------------- #
class StreamBridge(QObject):
    """线程安全的行缓冲：工作线程 write() → 主线程 line 信号。"""

    line = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._buf = ""
        self.alive = True

    def feed(self, text: str) -> None:
        if not self.alive or not text:
            return
        out = []
        with self._lock:
            self._buf += text
            while "\n" in self._buf:
                ln, self._buf = self._buf.split("\n", 1)
                out.append(ln)
        for ln in out:
            try:
                self.line.emit(ln)
            except RuntimeError:      # 窗口已经销毁
                self.alive = False
                return

    def flush_buf(self) -> None:
        with self._lock:
            left, self._buf = self._buf, ""
        if left:
            try:
                self.line.emit(left)
            except RuntimeError:
                self.alive = False


class _Tee:
    """把 write() 复制到 bridge，原流向照写。"""

    def __init__(self, bridge: StreamBridge, orig):
        self._b = bridge
        self._o = orig

    def write(self, s):
        try:
            if self._o is not None:
                self._o.write(s)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._b.feed(s)
        except Exception:  # noqa: BLE001
            pass
        return len(s)

    def flush(self):
        try:
            if self._o is not None:
                self._o.flush()
        except Exception:  # noqa: BLE001
            pass

    def isatty(self):
        return False


def install_stream_hook(bridge: StreamBridge) -> tuple:
    """接管 sys.stdout / sys.stderr，返回旧的 (out, err) 以便还原。"""
    old = (sys.stdout, sys.stderr)
    sys.stdout = _Tee(bridge, old[0])
    sys.stderr = _Tee(bridge, old[1])
    return old


def restore_stream_hook(old: tuple) -> None:
    if old and len(old) == 2:
        sys.stdout, sys.stderr = old


# --------------------------------------------------------------------------- #
# 3) prompts.HOOK → 弹窗（工作线程阻塞等待）
# --------------------------------------------------------------------------- #
class DialogBridge(QObject):
    """prompts.HOOK 需要 (title, body[, blocking])，且在工作线程里被调用。

    blocking=True  ：弹出后阻塞工作线程，等用户点掉（modal）
    blocking=False ：弹一个**不阻塞**的框就返回，后台继续读；读到后由
                     prompts.hide() → close_all() 把它收走。
    这样"请打开小程序"的提示和"等回连/读缓存"是同时进行的。
    """

    request = Signal(str, str, object)
    request_nb = Signal(str, str)
    close_req = Signal()

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._win = window
        self.alive = True
        self._nb = []          # 当前挂着的不阻塞提示框
        self.request.connect(self._on_request, Qt.QueuedConnection)
        self.request_nb.connect(self._on_request_nb, Qt.QueuedConnection)
        self.close_req.connect(self._close_all, Qt.QueuedConnection)

    def _on_request_nb(self, title: str, body: str) -> None:
        try:
            self._win.raise_()
            self._win.activateWindow()
            box = MessageBox(str(title), str(body), self._win)
            box.cancelButton.hide()
            box.yesButton.setText("知道了")
            box.setWindowModality(Qt.NonModal)
            box.show()
            box.finished.connect(lambda *_: self._forget(box))
            self._nb.append(box)
        except Exception:  # noqa: BLE001
            pass

    def _forget(self, box) -> None:
        try:
            self._nb.remove(box)
        except ValueError:
            pass

    def _close_all(self) -> None:
        for box in list(self._nb):
            try:
                box.done(0)
            except Exception:  # noqa: BLE001
                pass
            try:
                box.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self._nb.clear()

    def close_all(self) -> None:
        """给 prompts.CLOSE_HOOK 用（任意线程可调）。"""
        if not self.alive:
            return
        if QThread.currentThread() is QApplication.instance().thread():
            self._close_all()
            return
        try:
            self.close_req.emit()
        except RuntimeError:
            self.alive = False

    def _on_request(self, title: str, body: str, holder: dict) -> None:
        ok = True
        try:
            self._win.raise_()
            self._win.activateWindow()
            box = MessageBox(str(title), str(body), self._win)
            box.cancelButton.hide()
            box.yesButton.setText("知道了")
            box.exec()
        except Exception:  # noqa: BLE001
            ok = True
        holder["ok"] = ok
        ev = holder.get("ev")
        if ev is not None:
            ev.set()

    def hook(self, title: str, body: str, blocking: bool = True) -> None:
        """给 prompts.HOOK 用的函数（任意线程调用）。"""
        if not self.alive:
            return
        main = QThread.currentThread() is QApplication.instance().thread()
        if not blocking:
            if main:
                self._on_request_nb(str(title), str(body))
            else:
                try:
                    self.request_nb.emit(str(title), str(body))
                except RuntimeError:
                    self.alive = False
            return
        # 主线程直接弹，不等待
        if main:
            self._on_request(title, body, {})
            return
        ev = threading.Event()
        holder = {"ev": ev}
        try:
            self.request.emit(str(title), str(body), holder)
        except RuntimeError:
            self.alive = False
            return
        ev.wait(timeout=900)      # 用户一直不点也不会把线程永久挂住

    def shutdown(self) -> None:
        self.alive = False


def now_str() -> str:
    return time.strftime("%H:%M:%S")
