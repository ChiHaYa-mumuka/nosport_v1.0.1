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


# 「品牌 / 入网型号 / 邀请码」那张表只在**真·新账号**时弹。
# 老账号（B 的 accounts 里已经有这个 openid）只差一个 token，弹表纯属多余：
# 以前配置一丢（换目录、重装、新解压一个包）就逼人重填一遍型号和邀请码。
_AUTO_OK = {"on": False}


def _known_account() -> dict:
    """问 B：当前读到的这个微信是不是已注册账号（失败返回 {}）。"""
    try:
        import auth_probe
        import config as _config
    except Exception as e:                             # noqa: BLE001
        print("[GUI] 探针模块不可用：%s: %s" % (type(e).__name__, e), flush=True)
        return {}
    try:
        cfg = _config.load_config()
    except Exception:                                  # noqa: BLE001
        return {}
    oid = str(cfg.get("openid") or "")
    if not oid:
        return {}
    return auth_probe.probe(oid, str(cfg.get("studentNo") or cfg.get("student_no") or ""),
                            str(cfg.get("base") or ""))


def _apply_dialog_defaults(dlg, info: dict) -> bool:
    """填 BrandDialog 的默认值；返回 True = 这是老账号，整张表可以跳过。

    老账号：品牌 / 型号取 B 里的值（没有就用传进来的预填），邀请码清空，
            并把品牌型号写回 config.json —— 开跑时的设备补丁读的就是它。
    新账号：型号框清空（不让上次的 V2353A 一路带过去写到别人号上）。
    """
    if not (info or {}).get("known"):
        try:
            dlg.modelEdit.setText("")
        except Exception:                              # noqa: BLE001
            pass
        return False
    brand = str(info.get("brand") or getattr(dlg, "_brand_prefill", "") or "")
    model = str(info.get("model") or getattr(dlg, "_model_prefill", "") or "")
    try:
        if brand:
            dlg.brandCombo.setText(brand)
        if model:
            dlg.modelEdit.setText(model)
        dlg.inviteEdit.setText("")                     # 老账号不需要邀请码
    except Exception:                                  # noqa: BLE001
        pass
    try:
        import config as _config
        cfg = _config.load_config()
        if brand:
            cfg["brand"] = brand
        if model:
            cfg["model"] = model
        if info.get("student_no") and not (cfg.get("studentNo") or cfg.get("student_no")):
            cfg["studentNo"] = info["student_no"]
        _config.save_config(cfg)
    except Exception as e:                             # noqa: BLE001
        print("[GUI] 回写品牌/型号失败：%s: %s" % (type(e).__name__, e), flush=True)
    print("[GUI] 这个微信已经注册过（学号 %s，品牌 %s / 型号 %s），跳过品牌和邀请码，直接登录"
          % (info.get("student_no") or "?", brand or "?", model or "?"), flush=True)
    return True


def _smart_brand_dialog() -> None:
    """BrandDialog 三件事：老账号直接跳过；新账号型号留空；型号从 B 回填。

    为什么在这里改而不是改界面：界面是 _qtw_app_v02.pyc，源码已丢。不过
    BrandDialog 是 exec 进本模块 globals 的正常类，调用点按名字去 globals 里查，
    所以包一层 __init__ / exec 就能改掉所有「创建账号 / 改服务端机型」入口的行为。

    · 老账号（_AUTO_OK 只在 _after_collect_login 期间为真）：exec 直接返回 1，
      相当于用户点了「确定」，并把 B 里的品牌 / 型号写回 config.json ——
      否则 cfg 里的型号是空的，开跑时设备补丁会缺参数。
    · 新账号：型号输入框清空（2026-11-29 要求：留空让人自己填，别把上次的
      V2353A 一路带过去写到别人号上），照常弹表。
    """
    cls = globals().get("BrandDialog")
    if cls is None or getattr(cls, "_smart", False):
        return
    _orig_init = cls.__init__
    _orig_exec = cls.exec

    def _init(self, brand="", model="", *a, **kw):     # noqa: ANN001
        self._brand_prefill = brand or ""
        self._model_prefill = model or ""
        rv = _orig_init(self, brand, model, *a, **kw)
        # 占位文字里原本带一个假型号（"入网型号：vivo手机示例 V2353A"），换成中性提示
        try:
            self.modelEdit.setPlaceholderText("入网型号：手机「设置 → 关于手机 → 型号」，如 A3718")
        except Exception:                              # noqa: BLE001
            pass
        return rv

    def _exec(self):                                   # noqa: ANN001
        # 只在「读账号 → 登录」这一段接管；_reask_invite（B 说邀请码不对）
        # 和高级页「改服务端机型」原样弹表，连型号框都不能去动。
        if not _AUTO_OK.get("on"):
            return _orig_exec(self)
        info = _known_account()
        if _apply_dialog_defaults(self, info):
            return 1
        return _orig_exec(self)

    try:
        cls.__init__ = _init
        cls.exec = _exec
        cls._smart = True
    except Exception:                                  # noqa: BLE001
        pass


_smart_brand_dialog()


def _auto_ok_scope() -> None:
    """只在「读账号 → 登录」这一段允许 BrandDialog 自动跳过。

    _reask_invite（B 说邀请码不对时重填）和「改服务端机型」不能自动跳过，
    所以用一个作用域标志把两边分开。
    """
    cls = globals().get("QtApp")
    if cls is None or getattr(cls, "_auto_ok_scoped", False):
        return
    _orig = cls._after_collect_login

    def _after(self, res):                             # noqa: ANN001
        _AUTO_OK["on"] = True
        try:
            return _orig(self, res)
        finally:
            _AUTO_OK["on"] = False

    try:
        cls._after_collect_login = _after
        cls._auto_ok_scoped = True
    except Exception:                                  # noqa: BLE001
        pass


_auto_ok_scope()


def _hard_force_update() -> None:
    """force 策略要真的挡人：不管点「打开下载页」还是「先继续」，都退出程序。

    为什么在这里补：界面里那段 force 分支（pyc 的 QtApp._boot_server）只弹一次
    「必须更新 / 打开下载页 / 先继续」，点「先继续」照样进主界面 —— 那跟 soft 没区别。
    这里把 _ask 包一层：标题是「必须更新」时先让原对话框照常弹（下载页会打开），
    返回后直接 os._exit，旧版本没有任何入口能继续跑单。

    注意：退出是硬退出（不跑 Qt 的 closeEvent），因为此时主界面还没建起来，
    也没有在途的单；如果已经起跑了，force 弹窗本来也不会出现（开机检查只跑一次）。
    """
    cls = globals().get("QtApp")
    if cls is None or getattr(cls, "_force_hard", False):
        return
    _orig = cls._ask

    def _ask(self, *a, **kw):                        # noqa: ANN001
        # 注意：pyc 里 _ask 还有 swap= 之类的关键字参数（例如「还差账号信息」那个
        # 左右按钮对调的对话框），所以这里必须 *a/**kw 全透传。以前写死
        # (self, title, body, yes, no)，一点「开始跑步」就 TypeError: unexpected
        # keyword argument 'swap' —— 主界面直接崩。
        rv = _orig(self, *a, **kw)
        title = a[0] if a else kw.get("title", "")
        if "必须更新" in str(title):
            try:
                print("[更新] 当前版本已停止支持，已打开下载页，程序退出", flush=True)
            except Exception:  # noqa: BLE001
                pass
            os._exit(0)
        return rv

    try:
        cls._ask = _ask
        cls._force_hard = True
    except Exception:  # noqa: BLE001
        pass


_hard_force_update()


def _tolerant_qurl() -> None:
    """pyc 里 force 分支是 QUrl(pol["download"])，而 download 是 dict → TypeError 崩溃。

    这里把模块全局的 QUrl 换成一个认 dict 的子类（取 dict["url"]），
    这样即使某条路径还是走老代码，也只是打开链接，不会整个程序报错。
    """
    base = globals().get("QUrl")
    if base is None or getattr(base, "_nosport_safe", False):
        return
    try:
        class _SafeQUrl(base):                     # noqa: N801
            _nosport_safe = True

            def __init__(self, *a, **kw):          # noqa: ANN001
                if a and isinstance(a[0], dict):
                    a = (str(a[0].get("url") or ""),) + tuple(a[1:])
                super().__init__(*a, **kw)

        globals()["QUrl"] = _SafeQUrl
    except Exception as e:  # noqa: BLE001
        print("[更新] QUrl 兜底补丁失败：%s: %s" % (type(e).__name__, e), flush=True)


_tolerant_qurl()


def _in_app_update() -> None:
    """把 force / soft 的更新改成「软件内下载 + 自动替换重启」，不再跳浏览器。

    pyc 的 QtApp._after_boot 里，force 分支只弹一个「必须更新 / 打开下载页 / 先继续」，
    点「打开下载页」走 QDesktopServices.openUrl，就是上面那个崩溃点；点「先继续」等于放行。
    现在整段接管：有下载地址就弹自己的更新窗（进度条、sha256 校验、解包、写 .cmd 覆盖重启），
    用户选「先继续」时 force 直接退出、soft 交回原逻辑。
    """
    cls = globals().get("QtApp")
    if cls is None or getattr(cls, "_inapp_update", False):
        return
    _orig = cls._after_boot

    def _after_boot(self, *a, **kw):               # noqa: ANN001
        res = a[0] if a else kw.get("res")
        try:
            pol = (res or {}).get("policy") or {}
            action = str(pol.get("action") or "")
            dl = pol.get("download") or {}
            has_dl = bool(str((dl or {}).get("url") if isinstance(dl, dict) else dl or "").strip())
            if action in ("force", "soft") and has_dl:
                try:
                    self.overlay.end()
                except Exception:                  # noqa: BLE001
                    pass
                import update_dialog
                act = update_dialog.ask_update(self, pol, str(pol.get("local") or ""))
                if act == "restart":
                    print("[更新] 已交给安装脚本，程序退出以完成替换", flush=True)
                    os._exit(0)
                if act == "quit":
                    os._exit(0)
                if action == "force":
                    print("[更新] 强制更新：用户未更新，退出", flush=True)
                    os._exit(0)
                pol2 = dict(pol)
                pol2["action"] = "none"
                res2 = dict(res or {})
                res2["policy"] = pol2
                if a:
                    return _orig(self, res2, *a[1:], **kw)
                return _orig(self, res2, **kw)
        except Exception as e:                     # noqa: BLE001
            print("[更新] 软件内更新失败，回退原流程：%s: %s" % (type(e).__name__, e), flush=True)
        if a:
            return _orig(self, *a, **kw)
        return _orig(self, res, **kw)

    try:
        cls._after_boot = _after_boot
        cls._inapp_update = True
    except Exception:                              # noqa: BLE001
        pass


_in_app_update()


def _install_status_pill() -> None:
    """主窗口建好后挂一条「当前阶段」状态条（等回连 / 读账号 / 开跑 …）。"""
    cls = globals().get("QtApp")
    if cls is None or getattr(cls, "_status_pill_hooked", False):
        return
    _orig_init = cls.__init__

    def _init(self, *a, **kw):                     # noqa: ANN001
        rv = _orig_init(self, *a, **kw)
        try:
            import status_pill
            status_pill.install(self)
        except Exception as e:                     # noqa: BLE001
            print("[状态条] 安装失败：%s: %s" % (type(e).__name__, e), flush=True)
        return rv

    try:
        cls.__init__ = _init
        cls._status_pill_hooked = True
    except Exception:                              # noqa: BLE001
        pass


_install_status_pill()

if __name__ == "__main__":
    sys.exit(main())
