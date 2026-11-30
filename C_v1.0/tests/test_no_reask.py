# -*- coding: utf-8 -*-
"""老账号不再重填「品牌 / 入网型号 / 邀请码」——回归测试。

跑法（在 C_v1.0 目录）：
    python tests/test_no_reask.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "core"), os.path.join(ROOT, "ui")):
    if p not in sys.path:
        sys.path.insert(0, p)

# ---- 把 config.json 指到临时目录，别碰真实配置 ------------------------------
TMP = tempfile.mkdtemp(prefix="nosport-test-")
os.environ["C2_HOME"] = TMP
os.environ["C2_STATE"] = TMP
with open(os.path.join(TMP, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"openid": "oTestOpenid1234567890", "userid": "1",
               "studentNo": "000000001", "base": "https://b.nosport.run",
               "brand": "", "model": ""}, f)

# ---- 探针模块用假的：不发网络请求 ------------------------------------------
_KNOWN = {"brand": "vivo", "model": "V2353A", "student_no": "000000001"}
fake = types.ModuleType("auth_probe")
fake.probe = lambda openid, student_no="", base="", ver="", timeout=6.0: dict(known=True, **_KNOWN)
fake.forget = lambda *a, **kw: None
sys.modules["auth_probe"] = fake

import config  # noqa: E402
import qtw_app  # noqa: E402   ← 这里会 exec _qtw_app_v02.pyc 并打补丁


class _Stub:
    def __init__(self, text=""):
        self._t = text

    def text(self):
        return self._t

    def setText(self, t):        # noqa: N802
        self._t = t


class _Dlg:
    def __init__(self, brand="", model=""):
        self._brand_prefill = brand
        self._model_prefill = model
        self.brandCombo = _Stub(brand)
        self.modelEdit = _Stub(model)
        self.inviteEdit = _Stub("1003051526407")


def t1_known_skips_and_writes_cfg():
    dlg = _Dlg("", "V2353A")
    ok = qtw_app._apply_dialog_defaults(dlg, {"known": True, **_KNOWN})
    assert ok is True, "老账号应该返回 True（跳过整张表）"
    assert dlg.brandCombo.text() == "vivo"
    assert dlg.modelEdit.text() == "V2353A"
    assert dlg.inviteEdit.text() == "", "老账号不该带邀请码"
    cfg = config.load_config()
    assert cfg.get("brand") == "vivo" and cfg.get("model") == "V2353A", cfg


def t2_new_account_blanks_model():
    dlg = _Dlg("vivo", "V2353A")
    ok = qtw_app._apply_dialog_defaults(dlg, {"known": False})
    assert ok is False
    assert dlg.modelEdit.text() == "", "新账号型号要留空"


def t3_failure_is_not_known():
    dlg = _Dlg("vivo", "V2353A")
    assert qtw_app._apply_dialog_defaults(dlg, {}) is False


def t4_patches_installed():
    assert getattr(qtw_app.BrandDialog, "_smart", False), "BrandDialog.exec 没打上补丁"
    assert getattr(qtw_app.QtApp, "_auto_ok_scoped", False), "_after_collect_login 没打上补丁"
    assert qtw_app._AUTO_OK["on"] is False


def t6_probe_real_path():
    """auth_probe 真的会发 POST，并把响应缓存住。"""
    sys.modules.pop("auth_probe", None)          # 拿真模块，不是上面那个假的
    import auth_probe as _ap
    sys.modules["auth_probe"] = fake             # 立刻还给界面层的桩
    calls = {"n": 0}

    class _Resp:
        def __init__(self, payload):
            self._p = payload

        def read(self):
            return self._p

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _urlopen(req, timeout=0):
        calls["n"] += 1
        assert req.full_url.endswith("/api/auth/probe")
        assert req.get_method() == "POST"
        return _Resp(json.dumps({"ok": True, "known": True, "brand": "vivo",
                                 "model": "V2353A", "student_no": "000000001"}).encode())

    old = _ap.urllib.request.urlopen
    _ap.urllib.request.urlopen = _urlopen
    try:
        out = _ap.probe("oTestOpenid1234567890", "000000001", "https://b.nosport.run")
        assert out.get("known") is True, out
        out2 = _ap.probe("oTestOpenid1234567890", "000000001", "https://b.nosport.run")
        assert out2.get("known") is True
        assert calls["n"] == 1, "第二次应该命中缓存，实际发了 %d 次" % calls["n"]
    finally:
        _ap.urllib.request.urlopen = old


def main():
    tests = [t1_known_skips_and_writes_cfg, t2_new_account_blanks_model,
             t3_failure_is_not_known, t4_patches_installed, t6_probe_real_path]
    bad = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:                       # noqa: BLE001
            bad += 1
            print("FAIL", t.__name__, "->", type(e).__name__, e)
    print("ALL PASS" if not bad else "%d FAILED" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
