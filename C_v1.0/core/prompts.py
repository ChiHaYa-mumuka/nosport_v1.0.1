# -*- coding: utf-8 -*-
"""给使用者看的「请打开 / 请关闭小程序」提示。

为什么不再自动开关小程序：
    之前用 ctypes 模拟键盘/发 WM_CLOSE 自动开关小程序，能跑通但太脆
    （微信版本一改交互就失效，还可能在别人的机器上乱动键盘鼠标）。
    现在改成两句提示，把动作交给使用者：先请你打开小程序，取完数据再请你关掉。
    程序照样自动等回连、自动读数据，你的操作只有「开一下 / 关一下」。

用法：
    from prompts import ask_open, ask_close
    ask_open(log=print, wait=300)
    ...
    ask_close(log=print, why="账号信息已取到")
"""

MINIAPP_NAME = "思博特运动"
BAR = "=" * 60

# GUI 可以挂一个回调，把提示同时弹成对话框：HOOK(title, body, blocking=True)
#   blocking=True ：弹出后**等用户点掉**才继续（适合"你点完再回来"这类）
#   blocking=False：弹出后**立刻返回**，读取/等待在后台同时进行（适合"请打开小程序"）
# 老外壳只接受 (title, body) 两个参数也能跑（见 _emit 里的 TypeError 兜底）。
HOOK = None

# GUI 可以挂一个"关掉所有不阻塞提示"的回调：读到了就自动收走，不用用户点
CLOSE_HOOK = None


def _emit(title, body, log, blocking=True):
    if callable(HOOK):
        try:
            HOOK(title, body, blocking)
        except TypeError:
            try:                     # 老的两个参数版本
                HOOK(title, body)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
    return


def hide():
    """收走所有"不阻塞"的提示框（读到数据 / 流程结束时调用）。"""
    if callable(CLOSE_HOOK):
        try:
            CLOSE_HOOK()
        except Exception:  # noqa: BLE001
            pass


def ask_open(log=print, wait=None, name=MINIAPP_NAME, extra=None, blocking=False):
    """请他打开小程序：登录要读里面的学号和学校，所以它得先开着。

    blocking 默认 False：提示框弹出来的**同时**就开始等回连 / 读缓存，
    不用等他点掉弹窗 —— 之前"弹窗挡住读取、要点掉才开始读"就是这里卡的。
    """
    log("")
    log(BAR)
    log(f"  请先在电脑微信里打开一次「{name}」小程序")
    log("  · 已经开着的就不用动它，程序直接读；刚开过又重新点开的，等它加载完")
    log("  · 打开后停在首页就行，不用点登录，程序会自动接上")
    if wait:
        log(f"  · 程序在等它连上来，最多 {int(wait)}s，连上会自动继续")
    if extra:
        log(f"  · {extra}")
    log(BAR)
    log("")
    _emit("请打开思博特小程序（读取学号和学校）",
          f"登录要读小程序里存的学号和学校，所以「{name}」小程序得开着。\n\n"
          "如果该页面没反应，请重启思博特小程序\n"
          "如果小程序出现环境异常+学号就是对的\n"
          + (f"最多等 {int(wait)}s。" if wait else ""), log, blocking=blocking)


def ask_login(log=print, name=MINIAPP_NAME, extra=None):
    """请他**自己**在小程序里点一次「微信登录」。

    为什么不再代点：
        代点是往小程序首页实例上直接调 authLogin()，等于替用户按了那个按钮。
        那属于「自动操作」，不做。现在改成一个提示框，把这一步交还给用户，
        程序只负责等他点完、然后自己去读 storage。
    """
    body = (
        f"请打开小程序\n\n"
        "点完之后小程序里能看到你的成绩/里程页，就说明好了。\n"
        "然后回到这里点【已点好，继续】。"
    )
    if extra:
        body += f"\n\n{extra}"
    log("")
    log(BAR)
    log(f"  打开或重新打开「{name}」")
    if extra:
        log(f"  · {extra}")
    log(BAR)
    log("")
    _emit("开小程序", body, log, blocking=True)


def ask_close(log=print, why="数据已取到", name=MINIAPP_NAME, blocking=False):
    """请他关掉小程序（别占着调试连接）。默认不阻塞，不影响后面继续。"""
    log("")
    log(BAR)
    log(f"  {why} → 请关闭「{name}」小程序")
    log("  · 请关闭小程序")
    log(BAR)
    log("")
    _emit("可以关掉小程序了",
          f"{why}。\n\n请关闭「{name}」小程序（点右上角 ×），别让它占着调试连接。", log)
