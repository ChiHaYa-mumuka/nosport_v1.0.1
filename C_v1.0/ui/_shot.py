# -*- coding: utf-8 -*-
"""开发用截图：真窗口（系统字体），可选假登录态用来拍数据卡。

环境变量：SHOT_OUT / SHOT_MS / SHOT_NAV(0..4) / SHOT_W / SHOT_H / QTW_THEME / SHOT_FAKE=1
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import qtw_theme as skin
import qtw_app

app = QApplication(sys.argv)
skin.apply_theme(os.environ.get("QTW_THEME", "dark"))
win = qtw_app.QtApp()
win.resize(int(os.environ.get("SHOT_W", "1180")), int(os.environ.get("SHOT_H", "820")))
win.show()
win.raise_()
win.activateWindow()

out = Path(os.environ.get("SHOT_OUT", "_shot.png"))
ms = int(os.environ.get("SHOT_MS", "5000"))
nav = int(os.environ.get("SHOT_NAV", "0"))
fake = os.environ.get("SHOT_FAKE") == "1"


def grab():
    try:
        if fake:
            st = os.environ.get("SHOT_STATE", "active")   # active / pending
            win.login_state = st
            win._server_ok = True
            win._quota = {"remaining": 2 if st == "active" else 1,
                          "valid_count": 20 if st == "active" else 0,
                          "today_done": 0,
                          "target_count": 40, "state": st,
                          "student_no": "000000001",
                          "school_name": "上海工程技术大学"}
            win._hist = {"ok": True, "done": 20, "actual": 29, "target": 40,
                         "mileage": 42.9}
            win._refresh_status()
            win._apply_locks()
            if os.environ.get("SHOT_RUN") == "1":
                # 拍「跑起来」的样子：大圆里走倒计时
                win.running = True
                win._apply_locks()
                win.homePage.set_ring_state(True)
                win.homePage.set_countdown(os.environ.get("SHOT_CD", "24:36"))
                if os.environ.get("SHOT_PROG"):
                    win.homePage.ring.setProgress(float(os.environ["SHOT_PROG"]))
                if os.environ.get("SHOT_HOVER") == "1":
                    win.homePage.ring._hover = True
                    win.homePage.ring.update()
            elif os.environ.get("SHOT_HOVER") == "1":
                # 拍「还没起跑」的悬停：只亮外圈，文案不该变
                win.homePage.ring._hover = True
                win.homePage.ring.update()
        pages = [win.homePage, win.accountPage, win.quotaPage, win.advPage, win.logPage]
        if os.environ.get("SHOT_FAQ") == "1":
            # 拍常见问题页：直接走业务入口，顺带验证小问号 → 页面 → 返回
            win.show_faq()
            for it in win.faqPage.items[: int(os.environ.get("SHOT_FAQ_OPEN", "0"))]:
                it.set_open(True)
        else:
            win.navRail.select(nav)
            win.stackedWidget.setCurrentWidget(pages[nav])
        if os.environ.get("SHOT_CHK") == "1":
            print("helpBtn visible:", win.helpBtn.isVisible())
            print("current is faq:", win.stackedWidget.currentWidget() is win.faqPage)
            win.faq_back()
            print("back to:", type(win.stackedWidget.currentWidget()).__name__,
                  "helpBtn visible:", win.helpBtn.isVisible())
        app.processEvents()
        win.grab().save(str(out))
        print("saved", out, win.size())
    except Exception:
        import traceback
        traceback.print_exc()
    app.quit()


QTimer.singleShot(ms, grab)
sys.exit(app.exec())
