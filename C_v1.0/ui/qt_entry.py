# -*- coding: utf-8 -*-
"""C_v0.2 的启动入口（双击 启动Qt版.bat 走的就是这里）。

它干四件事，全是为了「双击没反应」这种问题不再发生：
    1) 把 core/ 和 ui/ 都放进 sys.path；
    2) pythonw 下 sys.stdout / sys.stderr 可能是 None —— 换成 logs/stdout.log，
       否则任何一次 print 都会 AttributeError 把界面直接干掉；
    3) 未捕获异常写 logs\\crash.log，并且弹一个系统级 MessageBox（Qt 还没起来也能弹）；
    4) 万一连 PySide6 都 import 失败，也照样弹窗说清楚缺什么。
"""
from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent          # .../C_v0.2/ui
ROOT = HERE.parent                              # .../C_v0.2
CORE = ROOT / "core"
# 打包态：代码与资源在 sys._MEIPASS（临时只读目录），
# config.json / logs / 状态文件必须写到 exe 旁边，否则一退出就没了。
HOME = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
LOGS = HOME / "logs"
LOGS.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("C2_HOME", str(HOME))
os.environ.setdefault("C2_STATE", str(HOME / ".client_v2"))
for _p in (str(HERE), str(CORE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _fix_streams():
    """pythonw 下没有控制台 → sys.stdout is None，一 print 就崩。"""
    if sys.stdout is not None and sys.stderr is not None:
        return None
    f = open(LOGS / "stdout.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f
    return f


def _popup(title: str, text: str):
    """不依赖 Qt 的兜底弹窗（Windows 原生）。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text[:1500], title, 0x10)
    except Exception:  # noqa: BLE001
        pass


CLIENT_VER = "1.0.11"


def _wmpf_precheck() -> str:
    """启动前问服务端一句：这台机器的 WMPF 版本有没有适配？

    返回空串 = 继续启动；返回文字 = 弹窗后退出。
    任何一环出问题（读不到版本 / 服务端没配 / 网络不通）一律放行 ——
    宁可让它自己跑起来报错，也不能因为预检把人拦在门外。
    """
    try:
        import wmpf_hook
        info = wmpf_hook.check_env()
    except Exception as e:  # noqa: BLE001
        print("[预检] 读不到 WMPF 版本，跳过：%r" % (e,))
        return ""
    ver = info.get("running") or info.get("version") or 0
    if not ver:
        print("[预检] 没有在跑的 WMPF 版本信息，跳过")
        return ""

    try:
        import json
        import urllib.request
        import config as c_cfg
        base = str(c_cfg.load_config().get("base") or "https://b.nosport.run").rstrip("/")
        url = "%s/api/version?ver=%s&wmpf=%s" % (base, CLIENT_VER, ver)
        # 带正常 UA：Cloudflare 会拦 python-urllib 的默认 UA（实测 403）
        ua = "Nosport/%s (Windows)" % CLIENT_VER
        data = None
        try:
            import requests as _rq
            resp = _rq.get(url, timeout=5, headers={"User-Agent": ua})
            if resp.ok:
                data = resp.json()
            else:
                print("[预检] requests 拿到 HTTP %s" % resp.status_code)
        except Exception as _e1:  # noqa: BLE001
            print("[预检] requests 失败，改试 urllib：%r" % (_e1,))
        if data is None:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.load(r)
        offs = data.get("offsets") or {}
        if not offs:
            print("[预检] 服务端没配 WMPF 支持列表，跳过")
            return ""
        try:
            _n = wmpf_hook.merge_remote(offs)
            if _n:
                print("[预检] 已从服务端热更 %d 个 WMPF 版本的偏移表" % _n)
        except Exception as _e:  # noqa: BLE001
            print("[预检] 偏移表合并失败（用本地那份）：%r" % (_e,))
        _v = wmpf_hook.resolve_version(ver)
        # 判定要同时看「服务端下发的」和「本地内置的」：客户端自带的 CONFIGS 已经是
        # 实测过的偏移表，服务端 offsets 表漏掉某个版本（例如 26134）不该把用户拦在门外。
        # 这里只认本次真正探测到的版本号，不能用 resolve_version 的兜底值，
        # 否则未知的新版本会被兜底成 KNOWN_GOOD 而直接放行（然后用错偏移把小程序打崩）。
        try:
            _vi = int(ver)
        except (TypeError, ValueError):
            _vi = None
        _local_ok = _vi is not None and _vi in wmpf_hook.CONFIGS
        if _local_ok or str(ver) in offs or _v in offs or str(_v) in offs:
            _src = "本地内置表" if _local_ok else "服务端偏移表"
            print("[预检] WMPF %s 已适配（%s）" % (ver, _src))
            return ""
        supported = "、".join(sorted((str(k) for k in offs.keys()),
                                     key=lambda x: (len(x), x)))
        print("[预检] WMPF %s 未适配（服务端支持：%s）" % (ver, supported))
        return (
            "你的微信小程序运行时（WMPF）版本是 %s，服务端还没有适配它。\n\n"
            "目前已适配：%s\n\n"
            "1) 先把微信更新到最新版再试；\n"
            "2) 若已是最新版，说明服务端还没做新版本适配，请稍后再试，"
            "或等作者更新后再来。"
            % (ver, supported)
        )
    except Exception as e:  # noqa: BLE001
        print("[预检] 问服务端失败（放行）：%r" % (e,))
        return ""


def _warm_faq():
    """把服务端的常见问题同步到本地缓存（FaqPage 打开时直接读文件，不联网）。"""
    try:
        import json
        import config as c_cfg
        base = str(c_cfg.load_config().get("base") or "https://b.nosport.run").rstrip("/")
        ua = "Nosport/%s (Windows)" % CLIENT_VER
        data = None
        try:
            import requests as _rq
            r = _rq.get(base + "/api/faq", timeout=4, headers={"User-Agent": ua})
            if r.ok:
                data = r.json()
        except Exception as e1:  # noqa: BLE001
            print("[FAQ] 拉取失败（用本地那份）：%r" % (e1,))
        if not isinstance(data, dict) or not data.get("items"):
            print("[FAQ] 服务端没有下发常见问题（用本地那份）")
            return
        p = Path(os.environ.get("C2_HOME") or str(HOME)) / "faq_remote.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print("[FAQ] 已同步 %d 条常见问题" % len(data["items"]))
    except Exception as e:  # noqa: BLE001
        print("[FAQ] 同步失败（忽略）：%r" % (e,))


def _excepthook(exc_type, exc, tb):
    body = "".join(traceback.format_exception(exc_type, exc, tb))
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOGS / "crash.log", "a", encoding="utf-8") as fp:
            fp.write("\n===== %s =====\n%s" % (stamp, body))
    except Exception:  # noqa: BLE001
        pass
    try:
        sys.stderr.write(body)
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    _popup("程序出错了（详情见 logs\\crash.log）", body)


MUTEX_NAME = "Global\\Nosport_SingleInstance_v1"


def _bring_window_to_front() -> bool:
    """把已经跑着的那个窗口拉到前台（EnumWindows 按标题找）。"""
    try:
        import ctypes
        u32 = ctypes.windll.user32
        hits = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lparam):
            if not u32.IsWindowVisible(hwnd):
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            t = buf.value.lower()
            if "nosport" in t or "思博特" in t:
                hits.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        for hwnd in hits:
            u32.ShowWindow(hwnd, 9)          # SW_RESTORE
            u32.SetForegroundWindow(hwnd)
            u32.BringWindowToTop(hwnd)
            return True
    except Exception as e:  # noqa: BLE001
        print("[单实例] 拉窗口失败：%r" % (e,))
    return False


def _single_instance() -> bool:
    """只允许开一个：已经有实例就把它拉到前台，自己退出。"""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.CreateMutexW(None, False, MUTEX_NAME)
        if not h:
            return True
        if k32.GetLastError() == 183:        # ERROR_ALREADY_EXISTS
            print("[单实例] 已经有一个在跑，拉它到前台")
            if not _bring_window_to_front():
                if os.environ.get("QTW_SMOKE") == "1":
                    print("[单实例] smoke：跳过提示框")
                else:
                    _popup("Nosport 已经在运行",
                       "程序已经开着了（可能在任务栏里，或者被别的窗口挡住了）。\n"
                       "请点任务栏上的 Nosport 图标把它调出来。")
            return False
    except Exception as e:  # noqa: BLE001
        print("[单实例] 检查失败（放行）：%r" % (e,))
    return True


def main() -> int:
    _fix_streams()
    sys.excepthook = _excepthook
    print("[入口] 启动 %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if not _single_instance():
        return 0
    bad = _wmpf_precheck()
    if bad:
        print("[预检] 拦下启动：%s" % bad.replace("\n", " "))
        _popup("微信版本暂未适配", bad)
        return 3
    try:
        import threading
        threading.Thread(target=_warm_faq, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
    # 弹窗锁死主窗口拖动的问题：包一层 MaskDialogBase，第一次弹窗时装事件过滤器
    try:
        import ui_modal_drag
        ui_modal_drag.install_when_ready()
    except Exception as _e:  # noqa: BLE001
        print("[入口] 弹窗拖动补丁没装上（不影响使用）：%r" % (_e,))
    try:
        import qtw_app
    except Exception:
        _excepthook(*sys.exc_info())
        return 2
    try:
        return qtw_app.main()
    except Exception:
        _excepthook(*sys.exc_info())
        return 1


if __name__ == "__main__":
    sys.exit(main())
