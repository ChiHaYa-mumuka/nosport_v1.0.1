# -*- coding: utf-8 -*-
"""新号「缺少 schoolId、areaNo」兜底——回归测试。

为什么需要这条兜底：上游遇「存在未结束的跑步记录」时，getRunLine 直接回
000012，客户端就拿不到 schoolId；以前 probe_backend 只认 getRunLine，于是
新号识别完 schoolId/areaNo 是空的，UI 弹「还差账号信息」，注册出来的账号
连 getTimeStatus 都打不动。现在换成 queryStudentInfo（只看学生档案）补。

跑法（在 C_v1.0 目录）：
    python tests/test_school_fallback.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "core"), os.path.join(ROOT, "ui")):
    if p not in sys.path:
        sys.path.insert(0, p)

TMP = tempfile.mkdtemp(prefix="nosport-test-")
os.environ["C2_HOME"] = TMP
os.environ["C2_STATE"] = TMP
with open(os.path.join(TMP, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"openid": "oTestOpenid1234567890", "userid": "20260928141511502894"},
              f)

import autosetup  # noqa: E402
import status_bus  # noqa: E402

DANGLING = {"retcode": "000012",
            "retmsg": "存在未结束的跑步记录，请先结束该次跑步！",
            "detailId": "05152641020261129172336756"}


def _fake_fr(routes):
    """routes: {path: dict}；post 返回 json 字符串。"""
    m = types.SimpleNamespace()
    m.OPENID = "oTestOpenid1234567890"
    m.USERID = "20260928141511502894"
    m.calls = []

    def post(path, body=None, **kw):
        m.calls.append((path, body))
        d = routes.get(path)
        if d is None:
            raise RuntimeError("no route " + path)
        return json.dumps(d)

    m.post = post
    return m


def t1_dangling_still_gets_school():
    """getRunLine 被 000012 挡住 → 学校码/区域码仍从 queryStudentInfo 补上。"""
    routes = {
        "/f/api/getRunLine": DANGLING,
        "/f/api/queryStudentInfo": {"retcode": "000000", "schoolId": "SH001003",
                                    "studentNo": "051526410",
                                    "schoolName": "上海工程技术大学"},
        "/f/api/runtermRecord": {"retcode": "000000", "runList": [
            {"detailId": "05152641020261129172336756", "status": 0,
             "startTime": "2026-11-29 17:23:36", "actualMileage": "0.0"}]},
    }
    autosetup.fr = _fake_fr(routes)
    status_bus.clear_stage()
    out = autosetup.probe_backend(log=lambda *a, **k: None)
    assert out["schoolId"] == "SH001003", out
    assert out["areaNo"] == "SH00100301", out
    assert out["studentNo"] == "051526410", out
    assert out["dangling"]["detailId"] == "05152641020261129172336756", out
    txt, hint, _ts = status_bus.stage()
    assert "强制停止" in txt, txt
    print("  t1 ok", out["schoolId"], out["areaNo"], out["studentNo"])


def t2_normal_line_wins():
    """getRunLine 正常时以它为准（学校码不靠猜）。"""
    routes = {
        "/f/api/getRunLine": {"retcode": "000000", "schoolId": "SH009999"},
        "/f/api/queryStudentInfo": {"retcode": "000000", "schoolId": "SH001003",
                                    "studentNo": "051526410"},
        "/f/api/runtermRecord": {"retcode": "000000", "runList": [
            {"detailId": "x1", "status": 1, "endTime": "1796000000"}]},
    }
    autosetup.fr = _fake_fr(routes)
    out = autosetup.probe_backend(log=lambda *a, **k: None)
    assert out["schoolId"] == "SH009999", out
    assert out["areaNo"] == "SH00999901", out
    assert not out["dangling"], out
    print("  t2 ok", out["schoolId"], out["areaNo"])


def t3_line_fails_hard_but_student_ok():
    """getRunLine 抛异常也不该让学校码变空。"""
    m = _fake_fr({
        "/f/api/queryStudentInfo": {"retcode": "000000", "schoolId": "SH001003",
                                    "studentNo": "051526410",
                                    "schoolName": "上海工程技术大学"},
        "/f/api/runtermRecord": {"retcode": "000000", "runList": []},
    })
    orig = m.post

    def post(path, body=None, **kw):
        if path == "/f/api/getRunLine":
            raise OSError("network down")
        return orig(path, body, **kw)

    m.post = post
    autosetup.fr = m
    out = autosetup.probe_backend(log=lambda *a, **k: None)
    assert out["schoolId"] == "SH001003", out
    assert out["areaNo"] == "SH00100301", out
    assert out["school_name"] == "上海工程技术大学", out
    print("  t3 ok", out["schoolId"], out["areaNo"])


def t4_endtime_present_is_not_dangling():
    m = _fake_fr({
        "/f/api/getRunLine": {"retcode": "000000", "schoolId": "SH001003"},
        "/f/api/queryStudentInfo": {"retcode": "000000", "schoolId": "SH001003"},
        "/f/api/runtermRecord": {"retcode": "000000", "runList": [
            {"detailId": "a", "status": 0, "endTime": "1796000000"}]},
    })
    autosetup.fr = m
    status_bus.clear_stage()
    out = autosetup.probe_backend(log=lambda *a, **k: None)
    assert not out["dangling"], out
    txt, _hint, _ts = status_bus.stage()
    assert "强制停止" not in (txt or ""), txt
    print("  t4 ok（status=0 但有 endTime 不算未结束）")


def main():
    print("== test_school_fallback ==")
    for fn in (t1_dangling_still_gets_school, t2_normal_line_wins,
               t3_line_fails_hard_but_student_ok, t4_endtime_present_is_not_dangling):
        fn()
    print("ALL PASS")


if __name__ == "__main__":
    main()
