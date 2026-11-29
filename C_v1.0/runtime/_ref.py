# pycrefine: 1 place could not be reconstructed reliably; treat the source below as unverified there:
#   - stack_underflow: an operand is missing from the stack [in QtApp._after_version_soft at STORE_FAST_STORE_FAST (offset 1168); Python 3.13]
"""C 端跑步助手 · PySide6 + QFluentWidgets 外壳（v0.1 迁移第一步）。

分工跟 Tk 版完全一致，只是换了皮：
    本文件      只管「画界面 + 把按钮变成后台任务」
    c2_boot     启动四步（探活 / 版本 / 公告 / 登录态）
    c2_backend  跟 B 说话（Backend / C2Runner）
    autosetup   一键识别
    config      config.json / 运行状态

三条硬约束（跟 docs/使用说明-v2 一致，别在这儿破）：
    * 不出现盐 / sort_key / md5，不直连 run.sportoa.com；
    * 阻塞调用一律进 QThread，界面只在主线程改；
    * 结束跑步不是本地掐断，而是让 B 把计划缩到现在（C2Runner.finish_now）。

启动：双击 启动Qt.bat，或 python qtw_app.py
"""

from __future__ import annotations
import os
import sys
import json
import time
import traceback
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SERVICE_HOUR_FROM = int(os.environ.get('C2_HOUR_FROM', '8'))
SERVICE_HOUR_TO = int(os.environ.get('C2_HOUR_TO', '21'))
CORE = ROOT / 'core'

for _p in (str(HERE), str(CORE)):
    if not _p not in sys.path:
        continue
    sys.path.insert(0, _p)
os.environ.setdefault('C2_HOME', str(ROOT))
os.environ.setdefault('C2_STATE', str((ROOT / '.client_v2')))
from PySide6.QtCore import Qt, Signal, QThread, QTimer, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QIcon, QFont, QColor
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QSizePolicy, QDialog, QLabel, QListWidget, QListWidgetItem
from qfluentwidgets import FluentWindow, NavigationItemPosition, setTheme, Theme, FluentIcon, CardWidget, TitleLabel, SubtitleLabel, StrongBodyLabel, BodyLabel, CaptionLabel, PrimaryPushButton, PushButton, TransparentPushButton, TransparentToolButton, HyperlinkButton, LineEdit, PlainTextEdit, ComboBox, SwitchButton, InfoBar, InfoBarPosition, MessageBox, MessageBoxBase, IndeterminateProgressBar, SmoothScrollArea
import config
import accounts
import texts
import c2_boot
import c2_backend
import prompts
import autosetup
from qt_worker import StreamBridge, DialogBridge, install_stream_hook, restore_stream_hook, run_in_thread, busy_running
import qtw_theme as skin
APP_TITLE = 'C 端跑步助手 · Qt 版'
WIN_W, WIN_H = (900, 620)
STATE_DIR = (Path(config.app_dir()) / '.client_v2')

def make_card(flat=False):
    """圆角卡片（Nano 皮肤），自带 self.col 纵向布局。flat=True 则透明无底无边框。"""
    c = skin.NanoCard(flat=flat)
    return (c, c.col)

def hrow(*widgets, spacing=10):
    """一行横排；传 None 表示一个弹簧。"""
    h = QHBoxLayout()
    h.setSpacing(spacing)
    for w in widgets:
        if w is None:
            h.addStretch(1)
        else:
            h.addWidget(w)
    return h

def num_or_none(text):
    t = (text or '').strip()
    if (not t or t.lower() in ('auto', 'none', 'null')):
        return None
    try:
        return float(t)
    except ValueError:
        return None

def fmt_num(v):
    if v in (None, ''):
        return 'auto'
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    else:
        return '%g' % f

class ScrollPage(SmoothScrollArea):
    """每个导航页 = 一个可滚动容器（内容多了不会把窗口撑坏）。"""
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        self.body = QWidget()
        self.body.setObjectName((name + 'Body'))
        self.col = QVBoxLayout(self.body)
        self.col.setContentsMargins(28, 22, 28, 28)
        self.col.setSpacing(16)
        self.col.addStretch(1)
        self.setWidget(self.body)
        self.setWidgetResizable(True)
        if hasattr(self, 'enableTransparentBackground'):
            self.enableTransparentBackground()
            return None

    def add(self, w):
        self.col.insertWidget((self.col.count() - 1), w)

class TextDialog(MessageBoxBase):
    """要一行文本（邀请码这种）。取消返回空串。"""
    def __init__(self, title, body, default='', placeholder='', parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(title, self)
        self.viewLayout.addWidget(self.titleLabel)
        self.bodyLabel = BodyLabel(body, self)
        self.bodyLabel.setWordWrap(True)
        self.viewLayout.addWidget(self.bodyLabel)
        self.edit = LineEdit(self)
        self.edit.setText((default or ''))
        self.edit.setPlaceholderText((placeholder or ''))
        self.viewLayout.addWidget(self.edit)
        self.yesButton.setText('确定')
        self.cancelButton.setText('取消')
        self.widget.setMinimumWidth(440)

class BrandDialog(MessageBoxBase):
    """创建账号：选品牌（4 行可见 + 彩蛋）+ 入网型号（小问号 + 本地校验）+ 邀请码（选填）。"""
    def __init__(self, brand='', model='', parent=None, invite=''):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel('创建账号', self))
        tip1 = CaptionLabel('思博特小程序会检测手机型号，而且只看入网型号（品牌不校验）')
        tip2 = CaptionLabel('请填写你使用微信最常用的那台手机的入网型号')
        for t in (tip1, tip2):
            t.setWordWrap(True)
            self.viewLayout.addWidget(t)
        self.brandCombo = skin.BrandCombo()
        self.brandCombo.egg.connect(self._on_egg)
        self.brandCombo.setText((brand or ''))
        self.modelEdit = LineEdit(self)
        self.modelEdit.setText((model or ''))
        self.modelEdit.setPlaceholderText(skin.model_placeholder((brand or '')))
        self.helpDot = skin.HelpDot('型号规则')
        self.helpDot.clicked.connect(self._on_help)
        self.brandCombo.changed.connect(self._on_brand_changed)
        self.inviteEdit = LineEdit(self)
        self.inviteEdit.setText((invite or ''))
        self.inviteEdit.setPlaceholderText('选填：填别人的邀请码，对方能拿 1 次奖励')
        self.viewLayout.addSpacing(8)
        self.viewLayout.addWidget(CaptionLabel('手机品牌：'))
        self.viewLayout.addWidget(self.brandCombo)
        self.viewLayout.addSpacing(6)
        modelLab = QHBoxLayout()
        modelLab.setContentsMargins(0, 0, 0, 0)
        modelLab.setSpacing(6)
        modelLab.addWidget(CaptionLabel('入网型号：'))
        modelLab.addWidget(self.helpDot)
        modelLab.addStretch(1)
        self.viewLayout.addLayout(modelLab)
        self.viewLayout.addWidget(self.modelEdit)
        self.viewLayout.addSpacing(6)
        self.viewLayout.addWidget(CaptionLabel('邀请码（选填）：'))
        self.viewLayout.addWidget(self.inviteEdit)
        self.yesButton.setText('创建')
        self.cancelButton.setText('取消')
        self.widget.setMinimumWidth(480)

    def _on_brand_changed(self, brand):
        """换品牌后，入网型号的占位示例跟着换。"""
        try:
            self.modelEdit.setPlaceholderText(skin.model_placeholder(brand))
        except Exception:
            return None

    def _on_help(self):
        box = skin.check_model_dialog(self.window())
        box.exec()

    def validate(self):
        """点「创建」时本地先过一遍型号：不像入网型号就让人回去改（默认突出「回去改」）。"""
        brand = self.result_brand()
        model = self.result_model()
        if not model:
            if os.environ.get('QTW_SMOKE') == '1':
                print('[UI][smoke] validate: 入网型号为空 -> 拦住')
                return False
            box = MessageBox('还差一步', """入网型号还没填。

手机里查：设置 → 通用 → 关于本机 → 版本信息 → 型号，照抄那串（如 A3718 / V2353A）。""", self.window())
            box.cancelButton.hide()
            box.yesButton.setText('知道了')
            box.exec()
            return False
        if not skin.model_ok(brand, model):
            return (not _confirm_model_fix(self.window(), brand, model))
        v = _verify_model_remote(brand, model)
        if str(((v or {}).get('retcode') or '')) == '000017':
            _model_reject_dialog(self.window(), brand, model, str((v.get('retmsg') or '')))
            return False
        return True

    def _on_egg(self, text):
        box = MessageBox('提示', text, self.window())
        box.cancelButton.hide()
        box.yesButton.setText('好的')
        box.exec()

    def result_brand(self):
        return self.brandCombo.text().strip()

    def result_model(self):
        return self.modelEdit.text().strip()

    def result_invite(self):
        return self.inviteEdit.text().strip()

def _first_int(text):
    """从报错文本里抠第一个整数（限速提示里的剩余秒数）。"""
    import re
    m = re.search('(\\d{1,6})', str((text or '')))
    if m:
        return int(m.group(1))
    return 0

def _invite_hint(text):
    """把 B 的邀请码报错翻成人话。"""
    s = str((text or ''))
    if '自己的' in s:
        return '你填的是自己的邀请码，自己不能邀请自己。'
    if '停用' in s or 'disabled' in s:
        return '这个邀请码已被停用。'
    if '无效' in s or 'INVITE_INVALID' in s:
        return '库里没有这个邀请码（还没建号的人没有邀请码，码是注册成功后自动生成的）。'
    if s.strip():
        return s.splitlines()[-1][:120]
    return '未知原因'

def _confirm_model_fix(parent, brand, model):
    """型号不像入网型号时的确认框。True = 回去改（主按钮，黑底白字在右），False = 仍然提交。"""
    if os.environ.get('QTW_SMOKE') == '1':
        print(f"[UI][smoke] confirm_model_fix: {brand!s}/{model!s} -> 回去改")
        return True
    eg = skin.model_example(brand)
    box = MessageBox('这个不太像入网型号', f"「{model!s}」看起来不是 {(brand or '该品牌')!s} 的入网型号（示例：{eg!s}）。\n\n销售名（如 iPhone 18 Pro Max、X300s）填进去多半会被判成「非用户常用设备」，跑步会卡在小程序首页。\n\n要不先回去改一下？", parent)
    box.yesButton.setText('回去改')
    box.cancelButton.setText('仍然提交')
    lay = box.buttonLayout
    lay.removeWidget(box.yesButton)
    lay.removeWidget(box.cancelButton)
    lay.addWidget(box.cancelButton)
    lay.addWidget(box.yesButton)
    return bool(box.exec())

def _verify_model_remote(brand, model, timeout=6.0):
    """建号前先问一次上游：这个入网型号认不认（只读，不写库、不耗改绑次数）。

    返回 B 的 verify 字典；读不到 openid/userid、B 没这个接口、网络不通时返回 {}，
    调用方据此放行（校验不上不能把人挡在门外）。
    """
    if os.environ.get('QTW_SMOKE') == '1':
        print(f"[UI][smoke] verify_model_remote: {brand!s}/{model!s} -> 跳过")
        return {}
    try:
        cfg = config.load_config()
        openid = str((cfg.get('openid') or '')).strip()
        userid = str((cfg.get('userid') or '')).strip()
        if not openid or not userid:
            print('[型号] 本地还没读到 openid/userid，跳过上游校验')
            return {}
        be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            v = be.verify_model(brand, model, openid=openid, userid=userid, timeout=timeout)
        finally:
            QApplication.restoreOverrideCursor()
        return v or {}
    except Exception as e:
        print(f"[型号] 上游校验没做成（放行）：{type(e).__name__!s} {e!s}")
        return {}

def _model_reject_dialog(parent, brand, model, msg):
    """上游明确说「非用户常用设备」时的提示（与改机型那里同一套话术）。"""
    if os.environ.get('QTW_SMOKE') == '1':
        print(f"[UI][smoke] model_reject: {brand!s}/{model!s}")
        return None
    eg = skin.model_example(brand)
    box = MessageBox('机型没通过校验', f"填写的手机型号与常用手机型号不同，或没有正确填写入网型号，请求失败。\n\n（小程序 getHome 回的原文：{(msg or '非用户常用设备')!s}）\n\n去手机 设置 → 通用 → 关于本机 → 版本信息 → 型号 里照抄那串（{(brand or '该品牌')!s} 一般是 {eg!s}），填回来再点一次。", parent)
    box.cancelButton.hide()
    box.yesButton.setText('回去改')
    box.exec()

class AccountPickDialog(MessageBoxBase):
    """这台电脑认到多个账号时，让用户按学号选一个（室友电脑常见）。"""
    def __init__(self, items, current_key='', parent=None):
        super().__init__(parent)
        self._items = list((items or []))
        self.viewLayout.addWidget(SubtitleLabel('选择要登录的账号', self))
        tip = skin.TintLabel(("""这台电脑上认到 %d 个账号（小程序缓存里可能被不同人登录过）。
选哪个就用哪个跟 B 建会话；跑的时候小程序里必须是同一个号。""" % len(self._items)), 'sub', -0.5)
        tip.setWordWrap(True)
        self.viewLayout.addWidget(tip)
        self.viewLayout.addSpacing(6)
        self.list = QListWidget(self)
        self.list.setMinimumHeight(150)
        self.list.setStyleSheet(f"QListWidget {{ background: {skin.C('card_soft')!s}; border: 1px solid {skin.C('border')!s}; border-radius: 10px; padding: 4px; }}QListWidget::item {{ padding: 9px 8px; border-radius: 8px; }}QListWidget::item:selected {{ background: {skin.C('card_hi')!s}; color: {skin.C('text')!s}; }}")
        for it in self._items:
            key = accounts._key(it)
            label = f"{(key or '-')!s} · {(it.get('school_name') or it.get('schoolId') or '-')!s} · {(it.get('last_used') or '-')!s}"
            self.list.addItem(QListWidgetItem(label))
        idx = 0
        for i, it in enumerate(self._items):
            if not accounts._key(it) == current_key:
                continue
            idx = i
            break
        if self._items:
            self.list.setCurrentRow(idx)
        self.viewLayout.addWidget(self.list)
        self.yesButton.setText('用这个账号登录')
        self.cancelButton.setText('取消')
        self.widget.setMinimumWidth(470)

    def result_item(self):
        row = self.list.currentRow()
        if 0 <= row:
            if row < len(self._items):
                pass
        else:
            return {}
        return dict(self._items[row])
        return {}

class BootOverlay(QWidget):
    """启动四步的灰屏（盖住整个窗口，转圈 + 一行状态）。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet('background-color: rgba(0, 0, 0, 130);')
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        card, cl = make_card()
        card.setFixedWidth(520)
        t = SubtitleLabel('正在启动')
        self.statusLabel = BodyLabel('正在连接服务端…')
        self.statusLabel.setWordWrap(True)
        self.bar = IndeterminateProgressBar()
        cl.addWidget(t)
        cl.addWidget(self.statusLabel)
        cl.addWidget(self.bar)
        lay.addWidget(card)

    def begin(self, text='正在连接服务端…'):
        self.statusLabel.setText(text)
        self.bar.start()
        self.show()
        self.raise_()

    def step(self, text):
        self.statusLabel.setText(text)

    def end(self):
        self.bar.stop()
        self.hide()

class HomePage(ScrollPage):
    sigOneclick = Signal()
    sigLogin = Signal()
    sigStart = Signal()
    sigFinish = Signal()
    sigRefresh = Signal()
    def __init__(self, parent=None):
        super().__init__('homePage', parent)
        hero = QWidget()
        hcl = QVBoxLayout(hero)
        hcl.setContentsMargins(0, 0, 0, 0)
        hcl.setSpacing(0)
        self.idleBox = QWidget()
        il = QVBoxLayout(self.idleBox)
        il.setContentsMargins(0, 22, 0, 10)
        il.setSpacing(0)
        self.circle = skin.LoginCircle(188)
        self.circle.clicked.connect(self.sigLogin)
        rowc = QHBoxLayout()
        rowc.addStretch(1)
        rowc.addWidget(self.circle)
        rowc.addStretch(1)
        il.addLayout(rowc)
        il.addSpacing(16)
        self.loginTip = skin.ClickLabel('请先登录～，戳我！', size_delta=2.0, tone='sub')
        self.loginTip.clicked.connect(self.sigLogin)
        il.addWidget(self.loginTip)
        il.addSpacing(12)
        self.pillServerIdle = skin.Pill('服务器 未连', 'sub')
        rows = QHBoxLayout()
        rows.addStretch(1)
        rows.addWidget(self.pillServerIdle)
        rows.addStretch(1)
        il.addLayout(rows)
        il.addStretch(1)
        hcl.addWidget(self.idleBox)
        self.runBox = QWidget()
        rl = QVBoxLayout(self.runBox)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        self.ring = skin.RingButton(232)
        self.ring.setTexts('开始跑步', '点我开始本次')
        self.ring.setAltTexts('立即结束', '点我结束本次')
        self.ring.clicked.connect(self._on_ring)
        wrap = QHBoxLayout()
        wrap.addStretch(1)
        wrap.addWidget(self.ring)
        wrap.addStretch(1)
        rl.addLayout(wrap)
        self.statusLabel = SubtitleLabel('未登录')
        self.statusLabel.setAlignment(Qt.AlignCenter)
        rl.addWidget(self.statusLabel)
        self.runLabel = BodyLabel('未开始')
        self.runLabel.setAlignment(Qt.AlignCenter)
        self.runLabel.setWordWrap(True)
        rl.addWidget(self.runLabel)
        pills = QHBoxLayout()
        pills.setSpacing(8)
        pills.addStretch(1)
        self.pillServer = skin.Pill('服务端 未连', 'sub')
        self.pillQuota = skin.Pill('次数 --', 'sub')
        self.pillVerify = skin.Pill('待验证账号', 'warn')
        self.pillVerify.hide()
        for w in (self.pillServer, self.pillQuota, self.pillVerify):
            pills.addWidget(w)
        pills.addStretch(1)
        rl.addLayout(pills)
        self.loginBadge = CaptionLabel('')
        self.loginBadge.hide()
        self.quotaLabel = CaptionLabel('')
        self.quotaLabel.hide()
        rl.addWidget(self.loginBadge)
        rl.addWidget(self.quotaLabel)
        hcl.addWidget(self.runBox)
        self.statRow = skin.StatRow()
        self.statRow.set_values(None, None, None)
        while self.col.count():
            self.col.takeAt(0)
        self.col.setContentsMargins(18, 10, 18, 12)
        self.col.setSpacing(0)
        self.col.addStretch(1)
        self.col.addWidget(hero)
        self.col.addStretch(1)
        self.col.addSpacing(18)
        self.col.addWidget(self.statRow)

    def _on_ring(self):
        owner = self.window()
        if getattr(owner, 'running', False):
            self.sigFinish.emit()
            return None
        self.sigStart.emit()

    def set_ring_state(self, running):
        """空闲=「开始跑步」；跑起来=大圆里走倒计时（悬停换成「立即结束」）。"""
        self.ring.setState('active' if running else 'idle')
        if not running:
            self.ring.setTexts('开始跑步', '点我开始本次')
            self.ring.setProgress(1.0)
        if running:
            self.runLabel.setText(texts.ui('run_tip'))
            return None
        self.runLabel.setText('未开始')

    def set_countdown(self, text, sub='剩余'):
        """跑起来时由 QtApp 的 1s 定时器喂进来（时长来自 B 下发的 total_s）。"""
        self.ring.setTexts(text, sub)

    def set_logged_in(self, logged):
        """未登录只留大圆 + 两行小字；登录后才露出圆环和数据卡。"""
        self.idleBox.setVisible((not logged))
        self.runBox.setVisible(logged)
        self.statRow.set_logged_in(logged)
        if not logged:
            self.pillVerify.hide()
            return None

    def set_verify_state(self, state=''):
        """state=pending → 黄点待验证；active → 绿点已验证；其他 → 不显示。"""
        st = (state or '').strip()
        if st == 'pending':
            self.pillVerify.setText('待验证账号')
            self.pillVerify.setTone('warn')
            self.pillVerify.show()
            return None
        if st == 'active':
            self.pillVerify.setText('已验证账号')
            self.pillVerify.setTone('ok')
            self.pillVerify.show()
            return None
        self.pillVerify.hide()

    def sync_pills(self, server='', login='', quota=None, device='', qdict=None, hist=None, state=''):
        if server:
            tone = 'ok' if server in ('在线', '已连') else 'err'
            self.pillServer.setText(('服务端 ' + server))
            self.pillServer.setTone(tone)
            self.pillServerIdle.setText(('服务器 ' + server))
            self.pillServerIdle.setTone(tone)
        if login and getattr(self, 'pillLogin', None) is not None:
            self.pillLogin.setText(('登录 ' + login))
            self.pillLogin.setTone('ok' if login in ('active', 'pending') else 'sub')
        if quota is not None:
            self.pillQuota.setText(('次数 %s' % quota))
            self.pillQuota.setTone('ok' if quota else 'warn')
        self.set_verify_state(state)
        q = qdict or {}
        h = hist or {}
        valid = h.get('done')
        target = h.get('target')
        if valid is not None:
            self._last_done = valid
            self._last_target = target or self._last_target or 40
        else:
            valid = getattr(self, '_last_done', None)
        if target in (None, ''):
            target = (getattr(self, '_last_target', None) or 40)
        done = '--' if valid is None else f"{valid!s}/{target!s}"
        td = q.get('today_done')
        if td is None:
            pass
        else:
            pass
        today = '已跑' if td else '未跑'
        self.statRow.set_values(quota, done, today)

class AccountPage(ScrollPage):
    sigPushDevice = Signal()
    sigQueryDevice = Signal()
    sigLoginIn = Signal()
    sigLogout = Signal()
    sigModelHelp = Signal()
    FIELDS = [('openid', 'openid'), ('userid', 'userid'), ('studentNo', '学号'), ('school_name', '学校'), ('schoolId', '学校代码'), ('area_name', '区域'), ('areaNo', '区域码'), ('auto_setup_at', '上次识别'), ('device_source', '设备来源')]
    def __init__(self, parent=None):
        super().__init__('accountPage', parent)
        self.loginBox = QWidget()
        ol = QVBoxLayout(self.loginBox)
        ol.setContentsMargins(0, 30, 0, 10)
        ol.setSpacing(0)
        lcard, lcl = make_card()
        lcard.setMaximumWidth(470)
        lcard.setMinimumWidth(360)
        lcl.setContentsMargins(36, 34, 36, 30)
        lcl.setSpacing(0)
        lg = skin.LogoMark(78)
        lgr = QHBoxLayout()
        lgr.addStretch(1)
        lgr.addWidget(lg)
        lgr.addStretch(1)
        lcl.addLayout(lgr)
        lcl.addSpacing(18)
        self.loginTitle = skin.TintLabel('欢迎回来', 'text', 14.0, bold=True)
        self.loginTitle.setAlignment(Qt.AlignCenter)
        lcl.addWidget(self.loginTitle)
        lcl.addSpacing(10)
        self.loginHint = skin.TintLabel(texts.ui('login_hint'), 'sub', -0.5)
        self.loginHint.setAlignment(Qt.AlignCenter)
        self.loginHint.setWordWrap(True)
        lcl.addWidget(self.loginHint)
        lcl.addSpacing(26)
        self.btnLoginIn = skin.blue_button('登录 / 注册')
        self.btnLoginIn.clicked.connect(self.sigLoginIn)
        lcl.addWidget(self.btnLoginIn)
        orow = QHBoxLayout()
        orow.addStretch(1)
        orow.addWidget(lcard)
        orow.addStretch(1)
        ol.addLayout(orow)
        ol.addStretch(1)
        self.add(self.loginBox)
        self.infoBox = QWidget()
        iv = QVBoxLayout(self.infoBox)
        iv.setContentsMargins(0, 0, 0, 0)
        iv.setSpacing(14)
        card, cl = make_card()
        cl.addWidget(SubtitleLabel('账号信息（只读，来自 config.json）'))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        self.values = {}
        for i, (key, cn) in enumerate(self.FIELDS):
            lab = CaptionLabel(cn)
            val = BodyLabel('-')
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(lab, i, 0)
            grid.addWidget(val, i, 1)
            self.values[key] = val
        grid.setColumnStretch(1, 1)
        cl.addLayout(grid)
        iv.addWidget(card)
        card2, cl2 = make_card()
        cl2.addWidget(SubtitleLabel('机型（换手机了就在这改）'))
        self.brandCombo = skin.BrandCombo(skin.BRANDS)
        self.brandCombo.egg.connect(self._on_egg)
        self.brandEdit = self.brandCombo
        self.brandEdit.setToolTip('品牌从这里选，跟创建账号时的下拉一致')
        self.modelEdit = LineEdit()
        self.modelEdit.setPlaceholderText(skin.model_placeholder(''))
        self.helpDot = skin.HelpDot('型号规则')
        self.helpDot.clicked.connect(self.sigModelHelp)
        self.brandCombo.changed.connect(self._on_brand_changed)
        modelLab = QHBoxLayout()
        modelLab.setContentsMargins(0, 0, 0, 0)
        modelLab.setSpacing(6)
        modelLab.addWidget(CaptionLabel('入网型号'))
        modelLab.addWidget(self.helpDot)
        modelLab.addStretch(1)
        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.addWidget(CaptionLabel('品牌'), 0, 0)
        form.addWidget(self.brandEdit, 0, 1)
        form.addLayout(modelLab, 1, 0)
        form.addWidget(self.modelEdit, 1, 1)
        form.setColumnStretch(1, 1)
        cl2.addLayout(form)
        self.btnPush = PrimaryPushButton(FluentIcon.SAVE, '改服务端机型')
        self.btnQuery = PushButton(FluentIcon.SYNC, '查服务端机型')
        self.btnPush.clicked.connect(self.sigPushDevice)
        self.btnQuery.clicked.connect(self.sigQueryDevice)
        cl2.addLayout(hrow(self.btnPush, self.btnQuery, None))
        self.deviceLabel = CaptionLabel('')
        self.deviceLabel.setWordWrap(True)
        cl2.addWidget(self.deviceLabel)
        iv.addWidget(card2)
        card3, cl3 = make_card()
        cl3.addWidget(SubtitleLabel('登录态'))
        self.btnLogout = PushButton(FluentIcon.CANCEL, '退出登录')
        self.btnLogout.clicked.connect(self.sigLogout)
        cl3.addLayout(hrow(self.btnLogout, None))
        iv.addWidget(card3)
        self.add(self.infoBox)

    def set_logged_in(self, logged):
        self.loginBox.setVisible((not logged))
        self.infoBox.setVisible(logged)

    def _on_egg(self, text):
        box = MessageBox('选不了', text, self.window())
        box.cancelButton.hide()
        box.yesButton.setText('知道了')
        box.exec()

    def _on_brand_changed(self, brand):
        """选完品牌，下面的入网型号占位文案跟着换（带该品牌的示例）。"""
        try:
            self.modelEdit.setPlaceholderText(skin.model_placeholder(brand))
        except Exception:
            return None

class QuotaPage(ScrollPage):
    sigRefresh = Signal()
    sigActivate = Signal(str)
    sigGift = Signal()
    def __init__(self, parent=None):
        super().__init__('quotaPage', parent)
        card, cl = make_card()
        head = QHBoxLayout()
        self.bigLabel = TitleLabel('--')
        head.addWidget(self.bigLabel)
        head.addStretch(1)
        self.btnRefresh = PushButton(FluentIcon.SYNC, '刷新')
        self.btnRefresh.clicked.connect(self.sigRefresh)
        head.addWidget(self.btnRefresh)
        cl.addLayout(head)
        self.subLabel = BodyLabel('次数以 B 为准（手机小程序上的数字是本地缓存）')
        self.subLabel.setWordWrap(True)
        cl.addWidget(self.subLabel)
        self.add(card)
        card2, cl2 = make_card()
        cl2.addWidget(SubtitleLabel('兑换码'))
        self.codeHint = skin.TintLabel('可前往手机咸鱼搜索 nosport 获取兑换码（<b>ChiHaYa</b>）', 'muted', -0.5)
        self.codeHint.setTextFormat(Qt.RichText)
        cl2.addWidget(self.codeHint)
        self.codeEdit = LineEdit()
        self.codeEdit.setPlaceholderText('粘贴兑换码，例如 SPORT-XXXX-XXXX-XXXX')
        self.codeEdit.returnPressed.connect(self._on_activate)
        self.btnActivate = PushButton('激活')
        self.btnGift = PrimaryPushButton('赠送')
        self.btnActivate.clicked.connect(self._on_activate)
        self.btnGift.clicked.connect(self.sigGift)
        cl2.addLayout(hrow(self.codeEdit, self.btnActivate, self.btnGift))
        cl2.addSpacing(6)
        cl2.addWidget(CaptionLabel('兑换记录'))
        self.recordList = QListWidget()
        self.recordList.setFrameShape(QFrame.NoFrame)
        self.recordList.setStyleSheet('QListWidget{background:transparent;border:none;}')
        self.recordList.setMinimumHeight(196)
        cl2.addWidget(self.recordList)
        self.add(card2)
        card3, cl3 = make_card()
        cl3.addWidget(SubtitleLabel('邀请'))
        self.inviteCode = TitleLabel('-')
        self.inviteCode.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cl3.addWidget(self.inviteCode)
        cl3.addWidget(CaptionLabel('邀请码 = 你的学校代码 + 学号，让同学注册时填这个码。'))
        cl3.addWidget(CaptionLabel('账号创建时可填写邀请码，被邀请人成功在本程序上跑完一次后，邀请人可获得一个次数。'))
        cl3.addSpacing(6)
        cl3.addWidget(CaptionLabel('邀请记录'))
        self.inviteList = QListWidget()
        self.inviteList.setFrameShape(QFrame.NoFrame)
        self.inviteList.setStyleSheet('QListWidget{background:transparent;border:none;}')
        self.inviteList.setMinimumHeight(160)
        cl3.addWidget(self.inviteList)
        self.add(card3)
        self.verifyHint = CaptionLabel('')
        self.verifyHint.setWordWrap(True)
        self.verifyHint.hide()
        self.add(self.verifyHint)

    def set_invite(self, code, invited=None):
        self.inviteCode.setText(str((code or '-')))
        self.inviteList.clear()
        rows = list((invited or []))
        if not rows:
            it = QListWidgetItem('还没有人用你的邀请码注册')
            it.setForeground(QColor(skin.C('muted')))
            self.inviteList.addItem(it)
            return None
        for r in rows:
            sn = str((r.get('student_no') or '-'))
            tag = '已转正' if r.get('bound') else '待转正'
            it = QListWidgetItem(f"{sn!s}   ·   {tag!s}   ·   {(r.get('at') or '')!s}")
            it.setForeground(QColor(skin.C('sub')))
            self.inviteList.addItem(it)

    def set_records(self, items=None):
        self.recordList.clear()
        rows = list((items or []))
        if not rows:
            it = QListWidgetItem('还没有兑换 / 赠送记录')
            it.setForeground(QColor(skin.C('muted')))
            self.recordList.addItem(it)
            return None
        for it in rows:
            when = time.strftime('%Y-%m-%d %H:%M', time.localtime((it.get('at') or 0)))
            if it.get('kind') == 'in':
                head = '收到'
                tail = '已兑换'
            elif it.get('kind') == 'card':
                head = '激活'
                tail = '已到账'
            else:
                head = '送出'
                tail = {'unused': '待使用', 'redeemed': '已被兑换', 'expired': '已过期', 'revoked': '已作废'}.get(str((it.get('status') or '')), str((it.get('status') or '')))
            row = QListWidgetItem(f"{head!s}   {(it.get('code') or '-')!s}   {tail!s}   {when!s}")
            row.setForeground(QColor(skin.C('sub')))
            self.recordList.addItem(row)

    def set_pending(self, pending):
        if pending:
            self.verifyHint.setText('待验证账号：先用「开始跑步」完成一次真实跑步转正，转正后才能兑换 / 赠送。')
            self.verifyHint.show()
            return None
        self.verifyHint.hide()

    def _on_activate(self):
        code = self.codeEdit.text().strip()
        if code:
            self.sigActivate.emit(code)
            return None

class AdvPage(ScrollPage):
    sigGetcode = Signal()
    sigReadAccount = Signal()
    sigBackup = Signal()
    sigRestore = Signal()
    sigColdstart = Signal()
    sigOpenLog = Signal()
    def __init__(self, parent=None):
        super().__init__('advPage', parent)
        card, cl = make_card()
        cl.addWidget(SubtitleLabel('运行参数（自动识别，不用改）'))
        self.labWait = BodyLabel('180 s')
        self.labVersion = BodyLabel('-')
        self.labBase = BodyLabel('-')
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        grid.addWidget(CaptionLabel('等小程序时间'), 0, 0)
        grid.addWidget(self.labWait, 0, 1)
        grid.addWidget(CaptionLabel('等它回连的最长时间，全端统一 180 s'), 0, 2)
        grid.addWidget(CaptionLabel('WMPF 版本'), 1, 0)
        grid.addWidget(self.labVersion, 1, 1)
        grid.addWidget(CaptionLabel('启动时自动探测，探不到才用上次记住的'), 1, 2)
        grid.addWidget(CaptionLabel('服务端地址'), 2, 0)
        grid.addWidget(self.labBase, 2, 1)
        grid.addWidget(CaptionLabel('改 config.json 的 base，或设环境变量 C2_BASE（内网穿透改这里）'), 2, 2)
        grid.setColumnStretch(1, 1)
        cl.addLayout(grid)
        cl.addWidget(CaptionLabel('CDP 端口、总里程、总时长、轨迹、结算兜底这些都由程序自己决定，不再开放手改。'))
        self.add(card)
        card3, cl3 = make_card()
        cl3.addWidget(SubtitleLabel('工具'))
        self.btnGetcode = PushButton(FluentIcon.SEARCH, '取一次 code')
        self.btnRead = PushButton(FluentIcon.DOCUMENT, '读取账号缓存')
        self.btnBackup = TransparentPushButton('备份账号')
        self.btnRestore = TransparentPushButton('恢复账号')
        self.btnCold = TransparentPushButton('修复小程序')
        self.btnGetcode.clicked.connect(self.sigGetcode)
        self.btnRead.clicked.connect(self.sigReadAccount)
        self.btnBackup.clicked.connect(self.sigBackup)
        self.btnRestore.clicked.connect(self.sigRestore)
        self.btnCold.clicked.connect(self.sigColdstart)
        cl3.addLayout(hrow(self.btnGetcode, self.btnRead, None))
        cl3.addLayout(hrow(self.btnBackup, self.btnRestore, self.btnCold, None))
        cl3.addWidget(CaptionLabel('小程序点了没反应、或者报「无开发者权限」时，点「修复小程序」，再回微信重新打开小程序。'))
        self.add(card3)
        card4, cl4 = make_card()
        cl4.addWidget(SubtitleLabel('运行日志'))
        cl4.addWidget(CaptionLabel('启动、登录、跑步每一步的输出都写在这里，也可以直接看 logs/qt.log。'))
        self.btnOpenLog = PushButton(FluentIcon.DOCUMENT, '打开运行日志')
        self.btnOpenLog.clicked.connect(self.sigOpenLog)
        cl4.addLayout(hrow(self.btnOpenLog, None))
        self.add(card4)

    def set_params(self, wait=None, version='', base=''):
        try:
            w = float(wait) if wait not in (None, '') else 180.0
        except (TypeError, ValueError):
            w = 180.0
        self.labWait.setText(('%d s' % int(w)))
        self.labVersion.setText(str((version or '-')))
        self.labBase.setText(str((base or '-')))

class LogPage(ScrollPage):
    def __init__(self, parent=None):
        super().__init__('logPage', parent)
        card, cl = make_card()
        head = QHBoxLayout()
        head.addWidget(SubtitleLabel('运行日志'))
        head.addStretch(1)
        self.btnClear = TransparentPushButton('清空')
        self.btnOpenDir = TransparentPushButton('打开日志目录')
        head.addWidget(self.btnClear)
        head.addWidget(self.btnOpenDir)
        cl.addLayout(head)
        self.text = PlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        self.text.setMinimumHeight(480)
        self.text.setPlaceholderText('程序运行时的输出会实时出现在这里')
        cl.addWidget(self.text)
        self.add(card)
        self.card = card

    def append(self, line):
        self.text.appendPlainText(line)

    def clear(self):
        self.text.clear()

FAQ_ITEMS = [('点「开始跑步」弹出「剩余次数为 0」怎么办？', '剩余次数是 B 端记录的，为 0 时服务端直接不接单。\n在「次数」页点「刷新」确认一下；确实为 0 就粘贴兑换码点「激活」，或者找同学赠送。\n（兑换码可前往手机咸鱼搜索 nosport 获取，作者 ChiHaYa。）'), ('登录时提示「请先在电脑微信里打开一次小程序」', '登录不是读本地缓存，而是通过 9421 端口去读「正在运行的小程序」里的 storage，所以小程序必须开着。\n① 电脑微信左侧点「小程序」→ 点开「思博特运动」并停在首页；\n② 回到本程序点「登录 / 注册」，读不到会再提示一次。'), ('小程序点了没反应，或者报「无开发者权限」', '通常是上一次注入把远程调试开关写上了，但 9421 没接住。\n去「高级 → 工具 → 修复小程序」，再回微信重新打开「思博特运动」即可。'), ('起跑后大圆一直显示「等待打开小程序」', '说明客户端在等小程序回连 9421：确认小程序是打开状态、没有被切到别的页面或关掉。\n等超过 180 秒会自己放弃；这段时间可以点大圆（悬停显示「立即结束」）取消本次，不扣次数。'), ('跑步中点「立即结束」，弹「没能正常结束」', '结算要用一次 wx.login 的 code，取不到就会卡住（常见于小程序在跑步途中被关掉或换了号）。\n按弹窗提示到手机里：微信 → 思博特运动 → 跑步记录 → 最上面那条「进行中」→ 强制停止。\n本机这一单已经停下，不用在原界面上再点。'), ('改服务器机型后被弹「机型没通过校验」', '小程序拉首页（getHome）时会核对 model 是否属于你的常用设备，只认**入网型号**，brand 不校验。\n照抄手机上 设置 → 通用 → 关于本机 → 版本信息 → 型号 那串（如 A3718 / V2353A），再点「改服务端机型」。'), ('入网型号和销售型号有什么区别？', '销售型号是卖场名字（iPhone 18 Pro Max、vivo X300s），入网型号是备案代号（A3718、V2548A）。\n型号输入框右边的问号有各品牌规则和示例；改完点「改服务端机型」才会影响起跑与停表。'), ('改机型为什么提示「刚改过机型」？', '同一账号两次改绑之间至少隔 5 分钟，避免来回刷。等冷却结束再点就行，不影响跑步。'), ('「已跑次数」显示 -- 或者数字不对', '这个数字来自上游思博特（有效次数 / 本学期要求，如 20/40），需要登录后在「次数」页刷新才会拉到。\n拉不到时会保留上一次的值并显示 --，不会拿本机的跑单数冒充。'), ('兑换码激活了，次数没变？', '激活成功后页面会自动刷新一次；还是不对就在「次数」页点「刷新」。\n同一个兑换码只能用一次，重复粘会提示「不存在或已失效」，兑换记录里能看到历史。'), ('邀请码怎么用？为什么邀请奖励没到账？', '邀请码 = 你的学校代码 + 学号（例：1003000000001），账号创建时填在注册框里。\n被邀请人用本程序**成功跑完一次**有效跑后，邀请人自动 +1 次；没跑完不会有奖励。'), ('左下角「服务端 未连」是什么意思？', '本程序每 15 秒探一次 B 端（默认 127.0.0.1:8000）。未连时只有纯本地功能可用（改机型等），跑步和次数都用不了。\n先双击「启动B端.bat」，等它起好再回来看，这个胶囊会自己变绿。'), ('关窗口时提示「跑步还在进行中」', '跑步过程中直接关程序，手机小程序里这一单会留成「进行中」。\n建议先点大圆上的「立即结束」等结算完再关；确实要关，选「仍要关闭」也行，之后到手机里手动停一次。'), ('想看运行日志 / 出错该给谁看？', '「高级 → 运行日志 → 打开运行日志」，文件在 C_v0.2/logs/qt.log。\n反馈问题时把最后 50 行贴出来最快。')]

class FaqItem(skin.NanoCard):
    """一条可折叠的常见问题：点整张卡展开 / 收起。"""
    def __init__(self, question, answer, parent=None):
        super().__init__(parent=parent)
        self._open = False
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        self.labQ = skin.TintLabel(question, 'text', 1.6, bold=True)
        self.labQ.setWordWrap(True)
        self.labArrow = skin.TintLabel('▾', 'muted', 1.2)
        self.labArrow.setFixedWidth(18)
        self.labArrow.setAlignment((Qt.AlignRight | Qt.AlignVCenter))
        head.addWidget(self.labQ, 1)
        head.addWidget(self.labArrow, 0)
        self.col.addLayout(head)
        self.labA = skin.TintLabel(answer, 'sub', -0.3)
        self.labA.setWordWrap(True)
        self.labA.hide()
        self.col.addWidget(self.labA)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.toggle()
            return None

    def toggle(self):
        self._open = not self._open
        self.labA.setVisible(self._open)
        if self._open:
            self.labArrow.setText('▴')
            return None
        self.labArrow.setText('▾')

    def set_open(self, on):
        if bool(on) != self._open:
            self.toggle()
            return None

class FaqPage(ScrollPage):
    sigBack = Signal()
    def __init__(self, parent=None):
        super().__init__('faqPage', parent)
        self.col.setContentsMargins(24, 14, 24, 28)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        self.btnBack = TransparentToolButton(FluentIcon.RETURN)
        self.btnBack.setFixedSize(36, 36)
        self.btnBack.setToolTip('返回')
        self.btnBack.clicked.connect(self.sigBack.emit)
        bar.addWidget(self.btnBack)
        bar.addSpacing(6)
        bar.addWidget(TitleLabel('常见问题'))
        bar.addStretch(1)
        self.col.insertLayout(0, bar)
        tip = skin.TintLabel('没登录也能看。点一行展开答案，再点收起。', 'muted', -0.4)
        self.col.insertWidget(1, tip)
        self.items = []
        for q, a in (texts.faq() or FAQ_ITEMS):
            it = FaqItem(q, a)
            self.items.append(it)
            self.add(it)

class QtApp(skin.NanoWindow):
    sigStage = Signal(str, str)
    def __init__(self):
        super().__init__('')
        self._server_ok = False
        self.cfg = config.load_config()
        self.login_state = 'anon'
        self.running = False
        self._c2 = None
        self._quota = {}
        self._hist = {}
        self._deadline = None
        self._run_total = None
        self._run_live = False
        self._suppress_run = False
        self._run_gen = 0
        self._be = None
        self._invite_tries = 0
        self._invite_code = ''
        self._logf = None
        self._cd_timer = QTimer(self)
        self._cd_timer.setInterval(500)
        self._cd_timer.timeout.connect(self._tick_countdown)
        self._srv_timer = QTimer(self)
        self._srv_timer.setInterval(15000)
        self._srv_timer.timeout.connect(self._srv_tick)
        self.resize(WIN_W, WIN_H)
        self.setWindowTitle(APP_TITLE)
        try:
            import client_v2 as _c2mod
            _parts = str((getattr(_c2mod, 'CLIENT_VER', '0.2') or '0.2')).split('.')
            self.navRail.set_version(('v' + '.'.join(_parts[:2])))
        except Exception:
            self.navRail.set_version('v0.2')
        try:
            accounts.ensure_current(self.cfg)
        except Exception:
            pass
        self._install_bridges()
        self._build_ui()
        self._load_cfg_to_ui()
        self._apply_locks()
        self._refresh_status()
        QTimer.singleShot(400, self._time_gate)

    def _install_bridges(self):
        self.stream = StreamBridge(self)
        self._old_stream = install_stream_hook(self.stream)
        self.dialog = DialogBridge(self, self)
        prompts.HOOK = self.dialog.hook
        prompts.CLOSE_HOOK = self.dialog.close_all
        self.logPage = None
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            self._logf = open((STATE_DIR / 'qt.log'), 'a', encoding='utf-8')
        except Exception:
            self._logf = None

    def _on_log_line(self, line):
        if self.logPage is not None:
            self.logPage.append(line)
        if self._logf is not None:
            try:
                self._logf.write((line + """
"""))
                self._logf.flush()
                return None
                return None
            except Exception:
                return None

    def _build_ui(self):
        self.homePage = HomePage(self)
        self.accountPage = AccountPage(self)
        self.quotaPage = QuotaPage(self)
        self.advPage = AdvPage(self)
        self.logPage = LogPage(self)
        self._prev_page = None
        self.addSubInterface(self.homePage, FluentIcon.HOME, '主页')
        self.addSubInterface(self.accountPage, FluentIcon.PEOPLE, '账号')
        self.addSubInterface(self.quotaPage, FluentIcon.SYNC, '次数')
        self.addSubInterface(self.advPage, FluentIcon.SETTING, '高级')
        self.addSubInterface(self.logPage, FluentIcon.DOCUMENT, '日志')
        self.faqPage = FaqPage(self)
        self.stackedWidget.addWidget(self.faqPage)
        self.faqPage.sigBack.connect(self.faq_back)
        self.helpBtn.clicked.connect(self.show_faq)
        self.helpBtn.show()
        self.navRail.navigated.connect(self._on_nav_clicked)
        self.sigStage.connect(self._on_stage)
        self.stream.line.connect(self._on_log_line)
        self.advPage.sigOpenLog.connect(self.on_open_log)
        self.logPage.btnClear.clicked.connect(self.logPage.clear)
        self.logPage.btnOpenDir.clicked.connect(self._open_log_dir)
        self.homePage.sigLogin.connect(self.on_login)
        self.homePage.sigStart.connect(self.on_start)
        self.homePage.sigFinish.connect(self.on_finish_now)
        self.accountPage.sigLoginIn.connect(self.on_login_flow)
        self.accountPage.sigLogout.connect(self.on_logout)
        self.homePage.loginTip.clicked.connect(self.on_login)
        self.homePage.circle.clicked.connect(self.on_login)
        self.accountPage.sigPushDevice.connect(self.on_push_device)
        self.accountPage.sigQueryDevice.connect(self.on_query_device)
        self.accountPage.sigModelHelp.connect(self.on_model_help)
        self.quotaPage.sigRefresh.connect(self.on_refresh_quota)
        self.quotaPage.sigActivate.connect(self.on_activate)
        self.quotaPage.sigGift.connect(self.on_gift)
        self.advPage.sigGetcode.connect(self.on_getcode)
        self.advPage.sigReadAccount.connect(self.on_read_account)
        self.advPage.sigBackup.connect(self.on_backup)
        self.advPage.sigRestore.connect(self.on_restore)
        self.advPage.sigColdstart.connect(self.on_coldstart)
        self.overlay = BootOverlay(self)
        self.overlay.setGeometry(self.rect())
        self.overlay.hide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if getattr(self, 'overlay', None) is not None:
            self.overlay.setGeometry(self.rect())
            return None

    def _load_cfg_to_ui(self):
        self.cfg = config.load_config()
        cfg = self.cfg
        self.accountPage.brandEdit.setText(str((cfg.get('brand') or '')))
        self.accountPage.modelEdit.setText(str((cfg.get('model') or '')))
        self.advPage.set_params(cfg.get('wait'), str((cfg.get('version') or '')), c2_boot.boot_base(cfg))
        self._fill_account_rows(cfg)

    def _fill_account_rows(self, cfg):
        for key, lab in self.accountPage.values.items():
            v = cfg.get(key)
            if key == 'mileage_target':
                lab.setText('-' if v in (None, '') else str(v))
            else:
                lab.setText('-' if v in (None, '') else str(v))

    def _read_adv_to_cfg(self):
        cfg = config.load_config()
        brand = self.accountPage.brandEdit.text().strip()
        model = self.accountPage.modelEdit.text().strip()
        if brand:
            cfg['brand'] = brand
        if model:
            cfg['model'] = model
        return cfg

    def _logged_in(self):
        return self.login_state in ('active', 'pending')

    def _refresh_status(self):
        cfg = config.load_config()
        self.cfg = cfg
        miss = config.missing_keys(cfg)
        hp = self.homePage
        if self._logged_in():
            hp.statusLabel.setText('')
            hp.statusLabel.hide()
            hp.loginBadge.setText(('登录态：%s' % self.login_state))
        elif self.login_state == 'expired':
            hp.statusLabel.show()
            hp.statusLabel.setText('登录已过期，点【登录 / 注册】续一次')
            hp.loginBadge.setText('')
        elif self.login_state == 'banned':
            hp.statusLabel.show()
            hp.statusLabel.setText('账号已被封停')
            hp.loginBadge.setText('')
        else:
            hp.statusLabel.show()
            hp.statusLabel.setText('未登录')
            hp.loginBadge.setText('')
        if not miss and self._logged_in():
            rows = [('学号', (cfg.get('studentNo') or '-')), ('设备', f"{(cfg.get('brand') or '-')!s}/{(cfg.get('model') or '-')!s}"), ('学校', (cfg.get('school_name') or cfg.get('schoolId') or '-'))]
            self.navRail.set_info(rows)
        elif not miss:
            self.navRail.set_info('本机还留着上次识别的账号信息，点【登录 / 注册】才真正连上 B')
        else:
            self.navRail.set_info((('缺少：' + '、'.join(miss)) + """
去「账号」页点【登录 / 注册】自动补齐"""))
        q = self._quota or {}
        left = q.get('remaining')
        if left is None:
            left = (q.get('quota') or {}).get('remaining')
        if left is None:
            hp.quotaLabel.setText('次数：未取到（点【刷新次数】）')
        else:
            today = q.get('today_done')
            if today is not None:
                if today:
                    pass
                else:
                    pass
            else:
                pass
            tail = ''
            hp.quotaLabel.setText(f"剩余 {left!s} 次{tail!s}")
            self.quotaPage.bigLabel.setText(('%s 次' % left))
            self.quotaPage.subLabel.setText(f"状态 {(q.get('state') or '-')!s} · 学号 {(q.get('student_no') or '-')!s} · 学校 {(q.get('school_name') or '-')!s}{tail!s}")
        logged = self._logged_in()
        if self._server_ok:
            pass
        else:
            pass
        sync_pills('在线', server='未连', login=self.login_state, quota=left, device=f"{(cfg.get('brand') or '-')!s}/{(cfg.get('model') or '-')!s}", qdict=q, hist=self._hist, state=str((q.get('state') or (self.login_state if logged else ''))))
        hp.set_logged_in(logged)
        self.accountPage.set_logged_in(logged)
        if logged:
            self.navRail.set_allowed(None)
            return None
        self.navRail.set_allowed([0, 1])

    def _apply_locks(self):
        logged = self._logged_in()
        hp = self.homePage
        self.accountPage.btnPush.setEnabled((logged and (not self.running)))
        if hasattr(self.accountPage, 'btnLogout'):
            self.accountPage.btnLogout.setEnabled((logged and (not self.running)))
        self.accountPage.btnQuery.setEnabled((logged and (not self.running)))
        pending = (str(((self._quota or {}).get('state') or '')) == 'pending' or self.login_state == 'pending')
        allow_pay = (logged and (not pending))
        self.quotaPage.btnActivate.setEnabled(allow_pay)
        self.quotaPage.btnGift.setEnabled(allow_pay)
        self.quotaPage.btnRefresh.setEnabled(logged)
        self.quotaPage.codeEdit.setEnabled(allow_pay)
        self.quotaPage.set_pending((pending and logged))
        for w in (self.advPage.btnGetcode, self.advPage.btnRead, self.advPage.btnBackup, self.advPage.btnRestore, self.advPage.btnCold):
            w.setEnabled((not self.running))
        hp.set_ring_state(self.running)
        if hasattr(self.accountPage, 'btnLoginIn'):
            self.accountPage.btnLoginIn.setEnabled((not self.running))
        if logged:
            self.navRail.set_allowed(None)
            return None
        self.navRail.set_allowed([0, 1])

    def _notify(self, title, body, level='info'):
        fn = {'info': InfoBar.info, 'success': InfoBar.success, 'warning': InfoBar.warning, 'error': InfoBar.error}.get(level, InfoBar.info)
        try:
            fn(title, body, duration=4000, position=InfoBarPosition.TOP_RIGHT, parent=self)
        except Exception:
            print(f"[UI] {title!s}: {body!s}")

    def _ask(self, title, body, ok='继续', cancel='取消', swap=False, hide_cancel=False):
        """swap=True 时把两个按钮的位置对调（主按钮仍在右边）；
    hide_cancel=True 时只留一个按钮（纯告知用）。"""
        if os.environ.get('QTW_SMOKE') == '1':
            print(f'''[UI][smoke] ask: {title!s} | {str(body).replace("""
""", ' ')[:120]!s}''')
            return os.environ.get('QTW_SMOKE_ASK') == 'yes'
        box = MessageBox(title, body, self)
        box.yesButton.setText(ok)
        box.cancelButton.setText(cancel)
        if hide_cancel:
            box.cancelButton.hide()
            box.yesButton.setMinimumWidth(220)
        if swap:
            lay = box.buttonLayout
            lay.removeWidget(box.yesButton)
            lay.removeWidget(box.cancelButton)
            lay.addWidget(box.cancelButton)
            lay.addWidget(box.yesButton)
        return bool(box.exec())

    def _ask_text(self, title, body, default='', placeholder=''):
        if os.environ.get('QTW_SMOKE') == '1':
            print('[UI][smoke] ask_text: %s' % title)
            return ''
        dlg = TextDialog(title, body, default, placeholder, self)
        if dlg.exec():
            return dlg.edit.text().strip()
        return ''

    def _fail(self, title, text):
        print(f"[UI] {title!s}\n{text!s}")
        last = [ln for ln in str(text).strip().splitlines() if ln.strip()]
        self._notify(title, last[-1][:200] if last else '未知错误', 'error')

    def _in_service_window(self):
        import datetime
        h = datetime.datetime.now().hour
        return SERVICE_HOUR_FROM <= h < SERVICE_HOUR_TO

    def _time_gate(self):
        """先看本地时间：不在 8:00–21:00 就直接拦下，一个包都不发给服务端。"""
        import datetime
        now = datetime.datetime.now()
        if SERVICE_HOUR_FROM <= now.hour < SERVICE_HOUR_TO:
            self._boot_start()
            return None
        print('[启动] 本地时间 %s 不在服务时段（%02d:00–%02d:00）' % (now.strftime('%Y-%m-%d %H:%M'), SERVICE_HOUR_FROM, SERVICE_HOUR_TO))
        self._ask_window()

    def _ask_window(self):
        import datetime
        while not self._in_service_window():
            now = datetime.datetime.now()
            self._ask('还没到服务时段', ("""本程序只在 %02d:00–%02d:00 提供服务。

现在本地时间是 %s。

到点后再点【重试】。""" % (SERVICE_HOUR_FROM, SERVICE_HOUR_TO, now.strftime('%H:%M:%S'))), '重试', '', hide_cancel=True)
            if os.environ.get('QTW_SMOKE') == '1':
                print('[启动][smoke] 未到服务时段，弹窗已模拟')
                return None
        print('[启动] 已进入服务时段，开始连接服务端')
        self._boot_start()

    def _boot_start(self):
        self.overlay.begin('正在连接服务端…')
        run_in_thread(self, self._boot_work, self._after_boot, self._boot_fail, name='boot')

    def _boot_work(self):
        cfg = config.load_config()
        ok, host, port, why = c2_boot.probe_server(cfg)
        if not ok:
            return {'offline': True, 'host': host, 'port': port, 'why': why}
        self.sigStage.emit('version', '正在检查版本…')
        try:
            info = c2_boot.fetch_version(cfg)
        except Exception as e:
            info = {'__error__': f"{type(e).__name__!s}: {e!s}"}
        pol = c2_boot.policy_of(info)
        self.sigStage.emit('notice', '正在读取公告…')
        try:
            nt = c2_boot.fetch_notice(cfg)
        except Exception as e:
            nt = {'__error__': f"{type(e).__name__!s}: {e!s}"}
        self.sigStage.emit('auth', '正在确认登录态…')
        me = c2_boot.fetch_me(cfg)
        state, acc = c2_boot.account_state(me)
        return {'offline': False, 'info': info, 'policy': pol, 'notice': nt, 'me': me, 'state': state, 'account': acc, 'host': host, 'port': port}

    def _boot_fail(self, text):
        self.overlay.end()
        self._fail('启动失败', text)

    def _after_boot(self, res):
        if res.get('offline'):
            self.overlay.end()
            why = (res.get('why') or '')
            msg = f"连不上 B 端（{res.get('host')!s}:{res.get('port')!s}）。\n\n原因：{why!s}\n\n先启动 B：在 B_0.1v 目录执行\n    python -m uvicorn app:app --port 8000\n或者点「重试」。"
            print('[启动] B 端不可达：%s' % why)
            self._srv_timer.start()
            if self._ask('服务端不可达', msg, '重试', '先离线用'):
                self._boot_start()
                return None
            self._refresh_status()
            self._apply_locks()
            self._notify('离线模式', '界面可用，但登录 / 开跑都要等 B 起来', 'warning')
            return None
        self._server_ok = True
        self._srv_timer.start()
        pol = (res.get('policy') or {})
        action = pol.get('action')
        info = (res.get('info') or {})
        print(f"[启动] 版本检查：{action!s}（本地 {pol.get('local')!s} / 最新 {pol.get('latest')!s}，最低 {pol.get('min_supported')!s}）")
        if action == 'force':
            self.overlay.end()
            url = (pol.get('download') or '')
            body = f"当前版本 {pol.get('local')!s} 已不被支持（最低 {pol.get('min_supported')!s} / 最新 {pol.get('latest')!s}）。\n\n{(pol.get('notes') or '')!s}"
            if url:
                body += ("""

下载地址：%s""" % url)
            if self._ask('必须更新', body, '打开下载页', '先继续') and url:
                QDesktopServices.openUrl(QUrl(url))
            self._after_version_soft(res)
            return None
        if action in ('soft', 'silent'):
            note = (pol.get('notes') or '')
            print(f"[启动] 有新版本 {pol.get('latest')!s}（{action!s}）{note!s}")
            self._notify(('有新版本 %s' % (pol.get('latest') or '')), (note or '可以继续用当前版本'), 'info')
        self._after_version_soft(res)

    def _after_version_soft(self, res):
        nt = (res.get('notice') or {})
        try:
            items = (nt.get('items') or nt.get('notices') or [])
            acked = (nt.get('acked') or [])
            blocking, normal = c2_boot.notices_split(items, acked)
        except Exception:
            normal = []
            blocking = []
            print('[启动] 公告解析失败：%s' % json.dumps(nt, ensure_ascii=False)[:200])
        for it in normal:
            self._notify((it.get('title') or '公告'), (it.get('body') or it.get('content') or ''), 'info')
        if blocking:
            text = """

""".join((f"{(i.get('title') or '')!s}\n{(i.get('body') or i.get('content') or '')!s}" for i in blocking))
            if self._ask('重要公告', text, '我已知悉', '稍后'):
                ids = [i.get('id') for i in blocking if i.get('id')]
                if ids:
                    run_in_thread(self, (lambda: c2_boot.ack_notices(None, ids)), name='ack')
        self.login_state = (res.get('state') or 'anon')
        acc = (res.get('account') or {})
        print(f"[启动] 登录态：{self.login_state!s}（账号 {(acc.get('student_no') or '-')!s}）")
        self.overlay.end()
        self._refresh_status()
        self._apply_locks()
        if self._logged_in():
            self.on_refresh_quota()
            return None
        normal, blocking = ?

    def _on_stage(self, key, text):
        self.overlay.step(text)

    def on_oneclick(self):
        if self.running:
            self._notify('提示', '已有任务在运行', 'warning')
            return None
        cfg = config.load_config()
        self.running = True
        self.homePage.statusLabel.setText('识别中…（看到提示后打开小程序）')
        self._apply_locks()
        print('[GUI] == 一键识别开始 ==')
        run_in_thread(self, (lambda: autosetup.collect(cfg, log=print)), self._after_oneclick, self._oneclick_fail, name='oneclick')

    def _oneclick_fail(self, text):
        self.running = False
        self._apply_locks()
        self._refresh_status()
        self._fail('一键识别异常', text)

    def _after_oneclick(self, res):
        self.running = False
        cfg = autosetup.apply_result(res, log=print)
        if cfg.get('openid') and (cfg.get('studentNo') or cfg.get('student_no')):
            accounts.upsert(accounts.from_config(cfg))
        self._load_cfg_to_ui()
        self._refresh_status()
        self._apply_locks()
        warn = (res.get('warnings') or [])
        if res.get('ok'):
            msg = f"学号 {(cfg.get('studentNo') or '-')!s}\n学校 {(cfg.get('school_name') or '-')!s}（{(cfg.get('schoolId') or '-')!s}）\n设备 {cfg.get('brand')!s}/{cfg.get('model')!s}\nWMPF {cfg.get('version')!s}"
            if warn:
                msg += ("""

注意：
- """ + """
- """.join(warn))
            self._ask('一键识别完成', msg, '好', '关闭')
            return None
        print('[GUI] ✘ 识别未完成：' + ('；'.join(warn) or '未知原因'))
        not_login = any(('还未注册' in str(w) for w in warn))
        no_link = any(('没连上小程序' in str(w) for w in warn))
        if not_login:
            head = '还差一步：手动点一次登录'
            tip = """小程序里还没有你的账号缓存。按顺序做：
① 手机微信打开小程序 → 微信登录 → 绑定学号（没注册过的话）
② 回到电脑版微信，打开同一个小程序
③ 在电脑上自己点一次它里面的「微信登录」
④ 能进到成绩页/里程页后，回来点【一键识别】"""
        else:
            if no_link:
                head = '没连上小程序'
                tip = """电脑这边没等到小程序连上来：
微信左侧边栏点「小程序」→ 点开它 → 停在首页，再点【一键识别】。
（别按回车，回车只会打开搜一搜网页）"""
            else:
                head = ('没认出：' + '、'.join(warn))
                tip = '看日志页里的诊断，或到「高级」里手填原始字段。'
        self._ask('一键识别未完成', ((head + """

""") + tip), '知道了', '关闭')

    def show_faq(self):
        cur = self.stackedWidget.currentWidget()
        if cur is not self.faqPage:
            self._prev_page = cur
        self.stackedWidget.setCurrentWidget(self.faqPage)
        self.helpBtn.hide()

    def faq_back(self):
        prev = (getattr(self, '_prev_page', None) or self.homePage)
        self.stackedWidget.setCurrentWidget(prev)
        self._prev_page = None
        self.helpBtn.show()

    def _on_nav_clicked(self, idx):
        self._prev_page = None
        self.helpBtn.show()

    def on_login(self):
        if self.running:
            self._notify('提示', '已有任务在运行', 'warning')
            return None
        self.navRail.select(1)
        self.stackedWidget.setCurrentWidget(self.accountPage)

    def on_logout(self):
        if self.running:
            self._notify('提示', '已有任务在运行，等它结束再退出', 'warning')
            return None
        if not self._logged_in():
            return None
        if not self._ask('退出登录', '要清掉本机 token 吗？（不影响 B 端账号，也不影响小程序）', '退出', '算了'):
            return None
        c2_boot.logout()
        self.login_state = 'anon'
        self._quota = {}
        self._hist = {}
        self._be = None
        self._refresh_status()
        self._apply_locks()
        self._notify('已退出', '本机 token 已清空', 'success')
        self._refresh_status()
        self._apply_locks()
        self.on_refresh_quota()

    def _login_btn_text(self, text, enabled=True):
        btn = getattr(self.accountPage, 'btnLoginIn', None)
        if btn is not None:
            btn.setText(text)
            btn.setEnabled(enabled)
            return None

    def _missing_assets(self):
        """rev/thirdparty/artifacts 是逆向产物，缺了 frida 那几步会直接抛 FileNotFoundError。"""
        try:
            from pathutil import artifacts_dir
            base = artifacts_dir()
        except Exception:
            return []
        else:
            need = ('js-wx-login.js', 'js-account.js', 'js-device-info.js', 'hook.js')
            return [n for n in need if not ((base / n).exists())]

    def on_login_flow(self):
        if self.running:
            self._notify('提示', '已有任务在运行', 'warning')
            return None
        miss = self._missing_assets()
        if miss:
            self._ask('缺逆向脚本', (("""程序目录里少了 rev\thirdparty\artifacts 下的文件：
""" + '、'.join(miss)) + """

把 C_v0.1 的 rev 目录整个拷到 C_v0.2 下（和 core 平级）再试。"""), '知道了', '关闭')
            return None
        self.running = True
        self._login_btn_text('正在检查小程序…', False)
        self._apply_locks()
        print('[GUI] == 登录 / 注册：先确认小程序在跑，再读缓存 ==')
        run_in_thread(self, self._probe_miniapp, self._after_probe_miniapp, self._login_flow_fail, name='probe_miniapp')

    def _probe_miniapp(self):
        try:
            from wmpf_hook import running_version
            live = running_version()
        except Exception as exc:
            print(f"[GUI] 探测小程序进程失败：{type(exc).__name__!s} {exc!s}")
            live = None
        print('[GUI] 小程序进程：%s' % ('在跑' if live is not None else '没找到'))
        return {'live': live}

    def _after_probe_miniapp(self, r):
        if not (r or {}).get('live'):
            print('[GUI] 小程序没在跑 → 直接开始等回连（提示框不挡流程）')
        self._start_collect()

    def _start_collect(self):
        cfg = config.load_config()
        self._prev_openid = str((cfg.get('openid') or ''))
        self.running = True
        self._apply_locks()
        have = (bool(cfg.get('openid')) and bool((cfg.get('studentNo') or cfg.get('student_no'))))
        if have:
            print('[GUI] 本地已有账号缓存（学号 %s）→ 直接登录 B，不再读小程序' % cfg.get('studentNo'))
            self._login_btn_text('正在登录…', False)
            run_in_thread(self, (lambda: {'ok': True, 'cached': True}), self._after_collect_login, self._login_flow_fail, name='login_cached')
            return None
        self._login_btn_text('正在读取小程序缓存…', False)
        run_in_thread(self, (lambda: autosetup.collect(config.load_config(), log=print)), self._after_collect_login, self._login_flow_fail, name='login_read')

    def _after_collect_login(self, res):
        cfg = config.load_config() if (res or {}).get('cached') else autosetup.apply_result(res, log=print)
        self._load_cfg_to_ui()
        if (not cfg.get('openid') or not cfg.get('studentNo') and not cfg.get('student_no')):
            self.running = False
            self._login_btn_text('登录 / 注册', True)
            self._apply_locks()
            self._refresh_status()
            warn = (res.get('warnings') or [])
            if warn:
                pass
            else:
                pass
            tail = ''
            self._ask('没读到账号信息', ("""请先在电脑微信里打开一次「思博特运动」小程序。

① 电脑版微信左侧点「小程序」，打开「思博特运动」并停在首页
② 回来再点一次「登录 / 注册」""" + tail), '知道了', '关闭')
            return None
        print(f"[GUI] 读到账号：学号 {cfg.get('studentNo')!s} 学校 {cfg.get('school_name')!s}")
        mine = accounts.from_config(cfg)
        history = accounts.upsert(mine)
        if len(history) > 1:
            dlg = AccountPickDialog(history, accounts._key(mine), self)
            if not dlg.exec():
                self.running = False
                self._login_btn_text('登录 / 注册', True)
                self._apply_locks()
                return None
            chosen = dlg.result_item()
            if chosen and accounts._key(chosen)(accounts._key, mine):
                for k in accounts.FIELDS:
                    if not chosen.get(k) not in (None, ''):
                        continue
                    cfg[k] = chosen[k]
                    continue
                ("""

诊断：""" + '；'.join((str(w) for w in warn[:3])))
                cfg['auto_setup_at'] = (chosen.get('last_used') or cfg.get('auto_setup_at'))
                config.save_config(cfg)
                self._load_cfg_to_ui()
                accounts.upsert(accounts.from_config(cfg))
                print('[GUI] 选了另一个账号：学号 %s' % cfg.get('studentNo'))
        brand = str((cfg.get('brand') or ''))
        model = str((cfg.get('model') or ''))
        first_time = str((cfg.get('openid') or '')) != str(getattr(self, '_prev_openid', ''))
        if first_time:
            dlg = BrandDialog(brand, model, self, str((getattr(self, '_invite_code', '') or '')))
            if not dlg.exec():
                self.running = False
                self._login_btn_text('登录 / 注册', True)
                self._apply_locks()
                return None
            brand = (dlg.result_brand() or brand)
            model = (dlg.result_model() or model)
            self._invite_code = dlg.result_invite()
            cfg['brand'] = brand
            cfg['model'] = model
            config.save_config(cfg)
            self._load_cfg_to_ui()
        self._do_login_flow(cfg, brand, model, str((getattr(self, '_invite_code', '') or '')))

    def _reask_invite(self):
        """邀请码被拒后重填一次（复用选机型弹窗，只取里面的邀请码）。"""
        cfg = config.load_config()
        brand = str((cfg.get('brand') or ''))
        model = str((cfg.get('model') or ''))
        dlg = BrandDialog(brand, model, self, '')
        if not dlg.exec():
            return None
        self._invite_code = dlg.result_invite()
        self._do_login_flow(cfg, brand, model, self._invite_code)

    def _do_login_flow(self, cfg, brand, model, invite=''):
        self._login_btn_text('正在核验账号…', False)
        self._invite_code = invite or ''
        print(f"[GUI] 登录 B：brand={brand!s} model={model!s} 邀请码={(invite[:4] + '****') if invite else '（空）'!s}")
        run_in_thread(self, (lambda: c2_boot.login(cfg, brand, model, invite)), self._after_login_flow, self._login_flow_fail, name='login')

    def _after_login_flow(self, r):
        self.running = False
        self._login_btn_text('登录 / 注册', True)
        self._invite_tries = 0
        r = r or {}
        st = (r.get('state') or 'active')
        if st == 'pending':
            pass
        else:
            pass
        self.login_state = 'active'
        print(f"[GUI] 登录成功：state={st!s} 学号={r.get('student_no')!s}")
        if st == 'pending' and r.get('message'):
            self._ask('创建账号', str(r.get('message')), '知道了', '关闭')
        else:
            self._notify('登录成功', ('学号 %s' % (r.get('student_no') or '-')), 'success')
        self._refresh_status()
        self._apply_locks()
        self.on_refresh_quota()
        if self._logged_in():
            self.navRail.select(0)
            self.stackedWidget.setCurrentWidget(self.homePage)
            return None

    def _login_flow_fail(self, text):
        self.running = False
        self._login_btn_text('登录 / 注册', True)
        self._apply_locks()
        self._refresh_status()
        s = str((text or ''))
        up = s.upper()
        if 'RATE_LIMITED' in up or '频繁' in s:
            wait = _first_int(s)
            mins = ((wait + 59) // 60) if wait else 0
            if wait:
                tail = ('再等 %d 秒（约 %d 分钟）再点【登录 / 注册】。' % (wait, mins))
            else:
                tail = '等一会儿再点【登录 / 注册】。'
            self._ask('登录请求太频繁了', ("""B 端限速：同 IP 10 次 / 10 分钟、同学号 5 次 / 小时。

""" + tail), '我知道了', hide_cancel=True)
            return None
        if not 'INVITE' in up:
            if '邀请' in s:
                self._invite_code = ''
                cfg2 = config.load_config()
                if cfg2.pop('invite_code', None) is not None:
                    config.save_config(cfg2)
                if os.environ.get('QTW_SMOKE') == '1':
                    print('[UI][smoke] invite_fail: 已清空邀请码，准备重填')
                    return None
                box = MessageBox('邀请码不行', (('选机型那个弹窗里的邀请码没通过：' + _invite_hint(s)) + """

邀请码 = 对方的学校代码 + 学号，例如 1003000000001；填自己的、或者库里没有的码都会报这个。

要不要现在重填一个？"""), self)
                box.yesButton.setText('重填邀请码')
                box.cancelButton.setText('不填了，直接登录')
                if box.exec():
                    self._reask_invite()
                    return None
                cfg2 = config.load_config()
                self._do_login_flow(cfg2, str((cfg2.get('brand') or '')), str((cfg2.get('model') or '')), '')
                return None
        self._fail('登录失败', text)

    def on_refresh_quota(self):
        if not self._logged_in():
            self._notify('还没登录', '先去「账号」页点【登录 / 注册】', 'warning')
            return None
        cfg = config.load_config()
        def work():
            be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
            q = be.quota()
            try:
                h = be.history()
            except Exception as exc:
                print(f"[GUI] 上游次数取不到：{type(exc).__name__!s} {exc!s}")
                h = {}
            return {'quota': q, 'hist': h}

        run_in_thread(self, work, self._after_quota, self._quota_fail, name='quota')

    def _quota_fail(self, text):
        self._quota = {}
        self._refresh_status()
        self._fail('取次数失败', text)

    def _after_quota(self, r):
        r = r or {}
        self._quota = (r.get('quota') or {})
        self._hist = (r.get('hist') or {})
        print('[GUI] 次数：%s' % json.dumps(self._quota, ensure_ascii=False)[:200])
        print('[GUI] 上游次数：%s' % json.dumps(self._hist, ensure_ascii=False)[:200])
        self._refresh_status()
        self._apply_locks()
        if self._logged_in():
            self._load_extras()
            return None

    def on_model_help(self):
        """型号旁边的小问号：讲清楚「入网型号」怎么查。"""
        box = skin.check_model_dialog(self.window())
        box.exec()

    def on_push_device(self):
        if not self._logged_in():
            self._notify('还没登录', '先点【登录 / 注册】', 'warning')
            return None
        brand = self.accountPage.brandEdit.text().strip()
        model = self.accountPage.modelEdit.text().strip()
        if not brand or not model:
            self._notify('机型没填全', '品牌和入网型号都要填', 'warning')
            return None
        if not skin.model_ok(brand, model) and _confirm_model_fix(self.window(), brand, model):
            return None
        _v = _verify_model_remote(brand, model)
        if str(((_v or {}).get('retcode') or '')) == '000017':
            _model_reject_dialog(self.window(), brand, model, str((_v.get('retmsg') or '')))
            return None
        cfg = config.load_config()
        cfg['brand'] = brand
        cfg['model'] = model
        config.save_config(cfg)
        def work():
            be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
            return be.device_change(brand, model)

        print(f"[GUI] 改服务端机型 → {brand!s}/{model!s}")
        run_in_thread(self, work, self._after_push_device, self._device_fail, name='device')

    def _after_push_device(self, r):
        r = r or {}
        v = (r.get('verify') or {})
        code = str((v.get('retcode') or ''))
        who = f"{(r.get('brand') or '-')!s}/{(r.get('model') or '-')!s}"
        used = ('改绑记录共 %s 次' % (r.get('used') if r.get('used') is not None else '-'))
        if code == '000017':
            self.accountPage.deviceLabel.setText(f"服务端已存 {who!s} · {used!s} · 未通过小程序校验")
            self._ask('机型没通过校验', ("""填写的手机型号与常用手机型号不同，或没有正确填写入网型号，请求失败。

（小程序 getHome 回的原文：%s）

去手机 设置 → 通用 → 关于本机 → 版本信息 → 型号 里照抄那串（如 A3718 / V2353A），填回来再点一次「改服务端机型」。""" % (v.get('retmsg') or '非用户常用设备')), '知道了', hide_cancel=True)
            return None
        if code in ('', 'NET'):
            self.accountPage.deviceLabel.setText(f"服务端已存 {who!s} · {used!s} · 没连上上游校验")
            self._notify('机型已更新', f"{who!s} · {used!s} · 上游校验没连上（{(v.get('retmsg') or '网络错误')!s}）", 'warning')
            return None
        if code != '0' * 6:
            self.accountPage.deviceLabel.setText(f"服务端已存 {who!s} · {used!s}")
            self._notify('机型已更新', f"{who!s} · {used!s} · 小程序校验回 {code!s}（{(v.get('retmsg') or '')!s}）", 'warning')
            return None
        self.accountPage.deviceLabel.setText(f"服务端已认 {who!s} · {used!s} · 小程序校验通过")
        self._notify('机型已更新', f"{who!s} · {used!s} · 小程序侧校验通过", 'success')

    def on_query_device(self):
        if not self._logged_in():
            self._notify('还没登录', '先点【登录 / 注册】', 'warning')
            return None
        cfg = config.load_config()
        def work():
            be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
            return be.device_status()

        run_in_thread(self, work, (lambda r: (self.accountPage.deviceLabel.setText(f"服务端：{(r or {}).get('brand')!s}/{(r or {}).get('model')!s}（累计改绑 {(r or {}).get('used') if (r or {}).get('used') is not None else '-'!s} 次）"), self._notify('服务端机型', f"{(r or {}).get('brand')!s}/{(r or {}).get('model')!s}", 'info'))), self._device_fail, name='deviceq')

    def _device_fail(self, text):
        t = str((text or ''))
        if '秒后才能再改' in t or 'DEVICE_COOLDOWN' in t:
            self._notify('刚改过机型', t.replace("""
""", ' ')[:110], 'warning')
            return None
        self._fail('机型操作失败', t)

    def on_activate(self, code):
        cfg = config.load_config()
        def work():
            be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
            return be.activate_card(code)

        run_in_thread(self, work, self._after_activate, self._card_fail, name='card')

    def _after_activate(self, r):
        r = r or {}
        self.quotaPage.codeEdit.clear()
        added = int((r.get('added') or 0))
        left = r.get('remaining')
        kind = '卡密' if str((r.get('kind') or '')) == 'card' else '兑换码'
        if added > 0:
            if left is not None:
                pass
            else:
                pass
            _notify(('%s已激活' % kind), '本次 +%d 次，当前剩余 %s 次', (added % (left, '-')), 'success')
        else:
            self._notify(('%s已处理' % kind), ('当前剩余 %s 次' % (left if left is not None else '-')), 'info')
        print('[GUI] 激活结果：%s' % json.dumps(r, ensure_ascii=False)[:200])
        self.on_refresh_quota()
        self._load_extras()

    def _card_fail(self, text):
        self._fail('激活失败', text)

    def on_gift(self):
        """花一次剩余次数，生成一个只有别人能用的一次性兑换码。"""
        if not self._logged_in():
            self._notify('还没登录', '先点【登录 / 注册】', 'warning')
            return None
        if not self._ask('赠送兑换码', """将要消耗一次剩余记录生成一个兑换码，确定吗？

生成的码只能被兑换一次，自己不能用。""", '确定赠送', '算了'):
            return None
        cfg = config.load_config()
        def work():
            be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
            be.ensure_login()
            return be.b.post('/api/quota/gift', {'value': 1})

        print('[GUI] 生成赠送码…')
        run_in_thread(self, work, self._after_gift, self._card_fail, name='gift')

    def _after_gift(self, r):
        r = r or {}
        code = str((r.get('code') or (r.get('gift') or {}).get('code') or ''))
        print('[GUI] 赠送码：%s' % code)
        if code:
            self._ask('兑换码已生成', ("""把这个码发给对方：

%s

只能兑换一次。""" % code), '复制好了', '关闭')
        self.on_refresh_quota()

    def _load_extras(self):
        cfg = config.load_config()
        def work():
            be = c2_backend.Backend(c2_backend.make_args(cfg), log=print)
            inv = be.invite_mine()
            gifts = be.gifts()
            return {'invite': inv, 'gifts': gifts}

        run_in_thread(self, work, self._after_extras, self._extras_fail, name='extras')

    def _after_extras(self, r):
        r = r or {}
        inv = (r.get('invite') or {})
        self.quotaPage.set_invite(inv.get('code'), inv.get('invited'))
        self.quotaPage.set_records((r.get('gifts') or {}).get('items'))

    def _extras_fail(self, text):
        print('[GUI] 邀请 / 兑换记录取不到：%s' % str(text)[:300])

    def on_save_adv(self):
        cfg = self._read_adv_to_cfg()
        config.save_config(cfg)
        self._load_cfg_to_ui()
        self._refresh_status()
        self._notify('已保存', str(config.config_path()), 'success')

    def on_start(self):
        if not self._logged_in():
            self._notify('还没登录', '先点【登录 / 注册】', 'warning')
            return None
        if self.running:
            self._notify('提示', '已有任务在运行', 'warning')
            return None
        cfg = self._read_adv_to_cfg()
        miss = config.missing_keys(cfg)
        if miss:
            self._ask('还差账号信息', (('缺少：' + '、'.join(miss)) + """

去「账号」页点【登录 / 注册】：登录时会自动从小程序读学号和学校。"""), '知道了', '关闭')
            self.navRail.select(1)
            self.stackedWidget.setCurrentWidget(self.accountPage)
            return None
        left = None
        if isinstance(self._quota, dict):
            left = self._quota.get('remaining')
        if left is not None and int(left) <= 0:
            self._ask(texts.ui('quota_zero_title'), texts.ui('quota_zero'), '知道了', hide_cancel=True)
            return None
        if not self._ask(texts.ui('start_title'), texts.ui('start_body'), texts.ui('start_ok'), texts.ui('start_cancel'), swap=True):
            print('[GUI] 用户在确认框里选了「取消跑步」，本次不起跑')
            return None
        config.save_config(cfg)
        self.running = True
        self._deadline = None
        self._run_total = None
        self._run_live = False
        self._suppress_run = False
        self._run_gen += 1
        gen = self._run_gen
        self.homePage.set_ring_state(True)
        self.homePage.set_countdown('--:--', '等待打开小程序')
        self._apply_locks()
        self._cd_timer.start()
        self._poll_run_state(gen)
        print('[GUI] == 开始跑步 ==')
        def work():
            if self._suppress_run or gen != self._run_gen:
                print('[GUI] 启动前已被取消，本次不再向 B 取单')
                return -1
            runner = c2_backend.C2Runner(cfg, log=print)
            if gen != self._run_gen:
                return -1
            self._c2 = runner
            try:
                pass
            finally:
                if self._c2 is runner:
                    self._c2 = None
            if self._c2 is runner:
                self._c2 = None
                return runner.run()
            return runner.run()

        run_in_thread(self, work, (lambda rc: self._after_run(rc, gen)), (lambda txt: self._run_fail(txt, gen)), name='run')

    def _srv_tick(self):
        """每 15s 探一次 B；状态变了就重刷胶囊（服务器 在线/未连）。"""
        if getattr(self, '_srv_busy', False):
            return None
        self._srv_busy = True
        def work():
            return c2_boot.probe_server(self.cfg, timeout=1.5)

        run_in_thread(self, work, self._after_srv, self._srv_fail, name='srv')

    def _after_srv(self, res):
        self._srv_busy = False
        try:
            ok = bool((res or [False])[0])
        except Exception:
            ok = False
        was = self._server_ok
        self._server_ok = ok
        if ok and not was:
            print('[GUI] 服务端回来了：在线')
            self._refresh_status()
            return None
        if was and not ok:
            print('[GUI] 服务端断了：未连')
            self._refresh_status()
            return None
        return None

    def _srv_fail(self, text):
        self._srv_busy = False
        print('[GUI] 探测服务端失败：%s' % text)

    def _get_backend(self):
        if self._be is None:
            self._be = c2_backend.Backend(c2_backend.make_args(config.load_config()), log=print)
        return self._be

    def _poll_run_state(self, gen=0):
        """每 5 秒问一次 B：planned_end_ts 才是这一单真正要停表的时刻。"""
        if not self.running or gen and gen != self._run_gen:
            return None
        def work():
            try:
                return self._get_backend().run_state()
            except Exception as exc:
                print(f"[GUI] 取运行状态失败：{type(exc).__name__!s} {exc!s}")
                return {}

        run_in_thread(self, work, (lambda st: self._after_run_state(st, gen)), name='run_state')

    def _after_run_state(self, st, gen=0):
        if not self.running or gen and gen != self._run_gen:
            return None
        st = st or {}
        status = str((st.get('status') or ''))
        if status in ('idle', 'orphan', ''):
            self._run_live = False
        else:
            self._run_live = True
        if st.get('planned_end_ts'):
            try:
                self._deadline = float(st['planned_end_ts'])
                if st.get('plan', {}).get('total_s') and not self._deadline:
                    try:
                        self._deadline = (time.time() + float(st['plan']['total_s']))
                    except Exception:
                        pass
                QTimer.singleShot(5000, (lambda: self._poll_run_state(gen)))
                return None
            except Exception:
                pass

    def _tick_countdown(self):
        if not self.running:
            self._cd_timer.stop()
            return None
        if not self._deadline:
            self.homePage.set_countdown('--:--', '等待打开小程序')
            return None
        left = int(round((self._deadline - time.time())))
        if left < 0:
            left = 0
        if not self._run_total or left > self._run_total:
            if left:
                pass
            else:
                pass
            self._run_total = None
        if self._run_total:
            self.homePage.ring.setProgress((left / self._run_total))
        h, rem = divmod(left, 3600)
        m, s = divmod(rem, 60)
        if h:
            self.homePage.set_countdown(('%d:%02d:%02d' % (h, m, s)))
            return None
        self.homePage.set_countdown(('%02d:%02d' % (m, s)))

    def _run_fail(self, text, gen=0):
        if gen and gen != self._run_gen:
            print('[GUI] 旧一单的线程报错（已忽略）：%s' % str(text).splitlines()[-1:])
            return None
        if self._suppress_run:
            self._suppress_run = False
            print('[GUI] 上一次已经被本地取消，忽略后台线程的失败：%s' % text)
            return None
        self.running = False
        self._cd_timer.stop()
        self._deadline = None
        self._run_live = False
        self._apply_locks()
        self._refresh_status()
        low = text or ''
        if 'QUOTA_EXHAUSTED' in low or '剩余次数' in low:
            self._ask(texts.ui('quota_zero_title'), texts.ui('quota_zero'), '知道了', hide_cancel=True)
            return None
        self._fail('跑步异常退出', text)

    def _after_run(self, rc, gen=0):
        if gen and gen != self._run_gen:
            print('[GUI] 旧一单的线程收尾 code=%s（已忽略）' % rc)
            return None
        if self._suppress_run:
            self._suppress_run = False
            print('[GUI] 上一次已经被本地取消，后台线程收尾 code=%s' % rc)
            return None
        self.running = False
        self._cd_timer.stop()
        self._deadline = None
        self._run_live = False
        print('[GUI] 结束 (code=%s)' % rc)
        self._apply_locks()
        self._refresh_status()
        self.homePage.runLabel.setText(('已结束（code=%s）' % rc))
        if rc == 0:
            self._notify('跑步结束', 'B 已经把这一单结完了', 'success')
            self.on_refresh_quota()
            return None
        log_path = STATE_DIR / 'qt.log'
        self._ask('本次跑步没走完', f"本地程序提前退出了，这条记录在手机上还是「进行中」。\n\n请打开手机小程序 → 跑步记录 → 最上面那条 → 点「强制停止」。\n这次不计有效次数。\n\n退出码 {rc!s}；完整日志：\n{log_path!s}", '知道了', '关闭')

    def _cancel_before_start(self):
        """还没真正起跑（B 那边没有进行中的单）：本地直接取消，不碰服务端。

    典型场景：点了「开始跑步」→ 大圆显示「等待打开小程序」→ 用户不想跑了。
    这时服务端连单子都没建，去调 abort 只会换回一个 no_run 的错误框。
    """
        print('[GUI] 还没起跑就点了结束：本地取消，不调服务端')
        c2r, self._c2 = self._c2, None
        self._suppress_run = True
        if c2r is not None:
            def work():
                try:
                    c2r.stop()
                except Exception:
                    return True
                return True

            run_in_thread(self, work, None, None, name='cancel')
        self.running = False
        self._run_live = False
        self._deadline = None
        self._cd_timer.stop()
        self.homePage.set_ring_state(False)
        self._apply_locks()
        self._refresh_status()
        self.homePage.runLabel.setText('已取消本次（还没起跑）')
        self._notify('已取消', '这次还没起跑，已经回到待机状态', 'info')

    def on_finish_now(self):
        if not self.running:
            self._notify('结束本次跑步', '当前没有在跑的记录', 'info')
            return None
        if self._c2 is None:
            self._cancel_before_start()
            return None
        self.homePage.ring.setState('busy')
        if self._run_live:
            self.homePage.set_countdown('结算中…', '请稍等')
        else:
            self.homePage.set_countdown('取消中…', '还没起跑')
        print('[GUI] 收到「结束本次跑步」：让 B 按已跑里程缩短计划…')
        run_in_thread(self, self._finish_work, self._after_finish, self._finish_fail, name='finish')

    def _finish_work(self):
        c2r = self._c2
        if c2r is not None:
            return c2r.finish_now()
        return {}

    def _after_finish(self, res):
        note = ((res or {}).get('note') or '')
        if note in ('finish_now', 'already_final'):
            el = (res or {}).get('elapsed_s')
            mm = (res or {}).get('total_m')
            msg = f"已按 {el!s} 秒 / {mm!s} 米结算，程序会自己上传轨迹并停表，等它跑完就行。"
            print('[GUI] 断里程结算已生效：%s' % msg)
            self._notify('结束本次跑步', msg, 'success')
            return None
        if note in ('no_run', ''):
            print('[GUI] B 回 note=%r：这一单还没起跑，按本地取消处理' % note)
            self._cancel_before_start()
            return None
        self._finish_fail(('服务端回了 %s' % note))

    def _finish_fail(self, text):
        print('[GUI] 断里程结算失败：%s' % text)
        low = str((text or '')).lower()
        code_issue = ('code' in low or 'codeunavailable' in low or '凭据' in str((text or '')))
        if code_issue and self._server_ok:
            self.homePage.set_ring_state(self.running)
            if self._ask('没取到停表凭据（code）', ("""服务端还在，但从小程序里没取到这一次的 code（%s）。

把电脑微信里的「思博特运动」小程序点回前台、停在首页，
然后点「再试一次」——程序会重新取 code 并停表。

（只有服务端连不上时，才需要去手机里强制停止。）""" % text), '再试一次', '先不管', swap=True):
                self.on_finish_now()
                return None
            return None
        try:
            if self._c2:
                self._c2.stop()
        except Exception:
            pass
        self.homePage.set_ring_state(self.running)
        self._ask('没能正常结束，请到手机里结束跑步结算', ("""没能让服务端按已跑里程结算（%s）。
常见原因是服务端在跑步中途断开了。

请在手机微信里打开「思博特运动」小程序：
① 进「跑步记录」
② 点最上面那条（还在进行中的）
③ 点「强制停止」

本地这一单已经停下，不用在原界面上再点。""" % text), '知道了', hide_cancel=True)

    def on_getcode(self):
        if self.running:
            self._notify('提示', '已有任务在运行', 'warning')
            return None
        cfg = config.load_config()
        self.running = True
        self._apply_locks()
        self._tool_start('取 code', '正在注入并等小程序回连（最长 180 s），进度看日志页')
        def work():
            import code_tools
            return code_tools.inject_and_get_code(cfg)

        run_in_thread(self, work, self._after_getcode, self._tool_fail, name='getcode')

    def _after_getcode(self, code):
        self.running = False
        self._apply_locks()
        if code:
            self._ask('拿到 code', str(code), '好', '关闭')
            return None
        self._notify('没拿到 code', '看日志页的诊断；确认小程序开着且端口没被占', 'warning')

    def on_read_account(self):
        if self.running:
            self._notify('提示', '已有任务在运行', 'warning')
            return None
        cfg = config.load_config()
        self.running = True
        self._apply_locks()
        self._tool_start('读取账号缓存', '正在注入并读小程序 storage，进度看日志页')
        def work():
            import code_tools
            return code_tools.inject_and_read_account(cfg)

        run_in_thread(self, work, self._after_read_account, self._tool_fail, name='readacct')

    def _after_read_account(self, hits):
        self.running = False
        self._apply_locks()
        if not hits:
            self._notify('没读到账号', '小程序没回连或 storage 里没有缓存', 'warning')
            return None
        print('[GUI] 读到账号字段：%s' % json.dumps(hits, ensure_ascii=False)[:600])
        self._ask('读到账号缓存', json.dumps(hits, ensure_ascii=False, indent=2)[:3000], '好', '关闭')

    def _tool_fail(self, text):
        self.running = False
        self._apply_locks()
        self._fail('工具执行失败', text)

    def _tool_start(self, name, msg):
        """工具类按钮点击后的即时反馈（否则跑几十秒没动静，看着像没反应）。"""
        print('[GUI] %s：开始' % name)
        self._notify(name, msg, 'info')

    def on_backup(self):
        cfg = config.load_config()
        self._tool_start('备份账号', '正在把账号信息写进备份文件')
        def work():
            from account_backup import do_save
            return do_save(cfg, log=print)

        run_in_thread(self, work, (lambda r: self._ask('已备份', ("""账号信息已备份到：

%s""" % ((r or {}).get('path') if isinstance(r, dict) else r)), '好', '关闭')), self._tool_fail, name='backup')

    def on_restore(self):
        self._tool_start('恢复账号', '正在从备份文件读回账号信息')
        def work():
            from account_backup import do_restore
            return do_restore(log=print)

        def done(cfg):
            if not cfg:
                self._notify('没有备份', '先点【备份账号】', 'warning')
                return None
            config.save_config(cfg)
            self._load_cfg_to_ui()
            self._refresh_status()
            self._notify('已恢复', '账号信息已写回 config.json', 'success')

        run_in_thread(self, work, done, self._tool_fail, name='restore')

    def on_coldstart(self):
        self._tool_start('修复小程序', '正在结束 WeChatAppEx.exe，之后回微信重新打开小程序')
        def work():
            import reset_miniapp
            reset_miniapp.reset()
            return '已结束 WeChatAppEx.exe；回微信重新打开小程序（不是还原窗口）'

        run_in_thread(self, work, (lambda r: self._notify('冷启动', r, 'success')), self._tool_fail, name='coldstart')

    def on_open_log(self):
        """高级页里的「打开运行日志」：切到日志页，左栏仍停在「高级」。"""
        self.navRail.select(3)
        self.stackedWidget.setCurrentWidget(self.logPage)

    def _open_log_dir(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(STATE_DIR)))

    def _really_running(self):
        """关窗前确认 B 那边是不是真有一单在进行。

    只信本地 self.running 是不够的：本地循环可能早就退出/被结算完了，
    标志位还挂着，就变成「没在跑也弹『跑步还在进行中』」。
    """
        if not self.running:
            return False
        if self._run_live:
            return True
        try:
            st = (self._get_backend().run_state() or {})
            status = str((st.get('status') or ''))
            print('[GUI] 关窗前查 B：status=%s' % (status or '-'))
            return status not in ('', 'idle', 'orphan')
        except Exception as ex:
            print('[GUI] 关窗前查 B 失败（%s），按未在跑处理' % type(ex).__name__)
            return False

    def closeEvent(self, e):
        if self._really_running():
            still = self._ask('跑步还在进行中', """现在关掉程序，手机小程序里这一单会留成「进行中」。

建议先点大圆上的「立即结束」，等结算完再关。

确定要现在关掉吗？""", '仍要关闭', '先去结束跑步', swap=True)
            if not still:
                e.ignore()
                return None
            try:
                if self._c2:
                    self._c2.stop()
            except Exception:
                pass
            self._suppress_run = True
        else:
            self.running = False
            self._run_live = False
            self._deadline = None
            try:
                self._cd_timer.stop()
                self._srv_timer.stop()
            except Exception:
                pass
        try:
            self.dialog.shutdown()
            prompts.HOOK = None
            self.stream.flush_buf()
            self.stream.alive = False
            restore_stream_hook(self._old_stream)
            if self._logf is not None:
                self._logf.close()
                self._logf = None
        except Exception:
            traceback.print_exc()
        super().closeEvent(e)

def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    skin.apply_theme(os.environ.get('QTW_THEME', 'dark'))
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('cs.runner.qt')
    except Exception:
        pass
    _ico = ((ROOT / 'assets') / 'app_icon.png')
    _ico.parent.mkdir(parents=True, exist_ok=True)
    app.setWindowIcon(skin.app_icon(256, str(_ico)))
    win = QtApp()
    win.show()
    if os.environ.get('QTW_SMOKE') == '1':
        QTimer.singleShot(int(os.environ.get('QTW_SMOKE_MS', '6000')), app.quit)
    return app.exec()

if __name__ == "__main__":
    sys.exit(main())
