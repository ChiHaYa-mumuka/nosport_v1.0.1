# -*- coding: utf-8 -*-
"""UI 端口：业务层与界面层之间唯一的接触面。

为什么要有这层：
    Tk 老外壳把界面调用写死在业务代码里（messagebox / self.log_text / root.after），
    所以只要换壳就得改业务。这里定义 5 个动作，Tk 版和 Qt 版各实现一份，
    业务代码（c2_boot / c2_backend / autosetup 的 log 参数）只认这 5 个方法。

约定：
    * 全部方法都允许从**工作线程**调用；具体实现负责自己转回界面线程。
    * ask() 同步返回 bool（工作线程会被阻塞到用户点完），跟 Tk 的 askyesno 语义一致。
    * 这一层不出现在任何「必须登录 / 必须小程序的」判断里，纯展示 + 询问。
"""
from __future__ import annotations


class UiPort:
    """界面端口。子类按需覆盖；不覆盖就是「命令行版」。"""

    # ---- 输出 ----
    def log(self, msg: str) -> None:
        """一行运行日志（业务层用 log=ui.log 传进来）。"""
        print(msg)

    def stage(self, key: str, text: str) -> None:
        """启动四步 / 长任务的阶段提示。key: probe|version|notice|auth|run|busy。"""
        pass

    def busy(self, on: bool, text: str = "") -> None:
        """忙碌态开关（按钮置灰 + 转圈）。"""
        pass

    # ---- 输出（要用户看见的）----
    def notify(self, title: str, body: str, level: str = "info") -> None:
        """非阻塞提示：info / success / warning / error。"""
        print(f"[{level}] {title}: {body}")

    # ---- 交互 ----
    def ask(self, title: str, body: str, ok_text: str = "继续",
            cancel_text: str = "取消") -> bool:
        """是/否。返回 True 表示用户点了 ok。"""
        return True

    def ask_text(self, title: str, body: str, default: str = "",
                 placeholder: str = "") -> str:
        """要一行文本（比如邀请码）。返回空串表示用户取消。"""
        return default


class ConsoleUi(UiPort):
    """纯命令行实现：所有提示都打到 stdout，ask 一律 True。"""

    def notify(self, title: str, body: str, level: str = "info") -> None:
        print("")
        print("=" * 60)
        print(f"  [{level}] {title}")
        for line in str(body).splitlines():
            print("  " + line)
        print("=" * 60)

    def ask(self, title: str, body: str, ok_text: str = "继续",
            cancel_text: str = "取消") -> bool:
        self.notify(title, body, "ask")
        try:
            return input(f"  {ok_text}? [Y/n] ").strip().lower() not in ("n", "no", "0")
        except EOFError:
            return True

    def ask_text(self, title: str, body: str, default: str = "",
                 placeholder: str = "") -> str:
        self.notify(title, body, "ask")
        try:
            return input(f"  {placeholder or '输入'}: ").strip() or default
        except EOFError:
            return default


class NullUi(UiPort):
    """测试用：什么都不显示，ask 一律 True。"""
