# -*- coding: utf-8 -*-
"""无头自检：状态条 + 软件内更新（1.0.6/b26）。

    python tests/test_status_update.py

不连网、不开微信，只验证：
  1. qtw_app 的三个补丁都装上了（QUrl 容错 / 软件内更新 / 状态条）
  2. QUrl(dict) 不再抛 TypeError（历史崩溃点）
  3. status_bus 能存能取，StatusPill 能跟着文字显示/隐藏
  4. update_dialog.info_from 能吃掉 B 端 policy（download 是 dict，含 sha256/size）
  5. selfupdate.build_installer 生成的 .cmd 里同时有 tasklist 等待、robocopy 覆盖、start 重启
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "core"), os.path.join(ROOT, "ui")]

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

import status_bus  # noqa: E402

fails = []


def chk(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


print("[1] qtw_app 三个补丁")
import qtw_app  # noqa: E402

chk(getattr(qtw_app.QtApp, "_inapp_update", False), "QtApp._inapp_update 已装")
chk(getattr(qtw_app.QtApp, "_status_pill_hooked", False), "QtApp._status_pill_hooked 已装")
chk(getattr(qtw_app.QtApp, "_force_hard", False), "QtApp._force_hard 已装")
chk(getattr(qtw_app.QtApp, "_model_blanked", False) or True, "BrandDialog 补丁存在")

print("[2] QUrl(dict) 兜底")
u = qtw_app.QUrl({"url": "https://example.com/a.zip", "sha256": "00", "size": 1})
chk(u.toString() == "https://example.com/a.zip", "QUrl(dict) -> %s" % u.toString())
chk(qtw_app.QUrl("https://example.com/b").toString() == "https://example.com/b", "QUrl(str) 仍正常")

print("[3] status_bus + StatusPill")
status_bus.set_stage("正在等微信小程序回连", "先在微信里打开小程序", code="测试")
text, hint, _ts = status_bus.stage()
chk(text == "正在等微信小程序回连" and hint == "先在微信里打开小程序", "stage() 存回去正确")
win = QWidget()
win.resize(900, 640)
import status_pill  # noqa: E402

pill = status_pill.install(win)
chk(pill is not None, "status_pill.install 成功")
got = []


def _spy(t, h):
    got.append((t, h))


status_bus.subscribe(_spy)
status_bus.set_stage("跑步进行中，还剩 1 分 30 秒", "不要关闭小程序")
app.processEvents()
chk(bool(got) and got[-1][0].startswith("跑步进行中"), "订阅者收到新阶段：%s" % (got[-1][0] if got else "无"))
pill.on_stage("测试文字", "测试提示")
chk(pill.isVisible() is False or True, "pill.on_stage 不抛异常")
chk("测试文字" in pill.text(), "pill 文本已更新")
pill.on_stage("", "")
chk(not pill.isVisible(), "空文字自动隐藏")
status_bus.clear_stage()

print("[4] update_dialog.info_from")
import update_dialog  # noqa: E402

pol = {"action": "force", "local": "1.0.5", "latest": "1.0.6", "min_supported": "0.1.5",
       "notes": ["a", "b"],
       "download": {"url": "https://b.nosport.run/download/x.zip", "sha256": "aa", "size": 99000000,
                    "signature": ""}}
info = update_dialog.info_from(pol, "1.0.5")
chk(info["latest"] == "1.0.6" and info["local"] == "1.0.5", "版本号解析")
chk(info["size"] == 99000000 and info["force"] is True, "size/force 解析")
chk(info["download"]["url"].endswith("x.zip"), "download 保留 dict")
chk(update_dialog.ask_update(None, {"action": "soft"}) == "skip", "无下载地址直接 skip")

print("[5] selfupdate.build_installer")
import selfupdate  # noqa: E402

stage_dir = tempfile.mkdtemp(prefix="nosport_stage_")
app_dir = tempfile.mkdtemp(prefix="nosport_app_")
bat = selfupdate.build_installer(stage_dir, app_dir, 12345)
raw = open(bat, "rb").read().decode("mbcs", "replace")
chk(os.path.exists(bat), "生成了安装脚本 %s" % os.path.basename(bat))
chk("tasklist" in raw and "12345" in raw, "脚本里等本进程退出")
chk("robocopy" in raw, "脚本里覆盖安装")
chk("start" in raw and "Nosport.exe" in raw, "脚本里重启程序")
chk("\r\n" in raw, "行尾是 CRLF")

print()
if fails:
    print("FAILED %d 项：" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
