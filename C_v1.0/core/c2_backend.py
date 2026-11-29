# -*- coding: utf-8 -*-
"""app.py 的数据源适配层：GUI 只跟这里打交道，这里只跟 B 打交道。

分工（见 docs/API-CONTRACT-v2.md G1–G12）：
  * GUI 负责点按钮、显示文字；
  * 本模块负责把 GUI 的诉求翻译成 B 的 HTTP 调用（client_v2.B），
    跑跑步时用 client_v2.Runner 驱动 op 循环；
  * 本模块 **不含**任何盐、任何签名、任何对 run.sportoa.com 的直连。
    上游报文一律由 B 下发（op.request），这里只转发、只原样回报。

v1 的 fake_run / client.Client 里那套 md5 + 盐的直连实现，在本文件里零引用。
"""
from __future__ import annotations

import argparse
import threading

import client_v2 as c2

load_session = c2.load_session      # GUI 用来判断"有没有登录过"

# client_v2 需要的全部参数名（GUI 侧只填其中一部分，其余取默认）
_ARG_DEFAULTS = {
    "base": c2.DEFAULT_BASE,
    "token": "",
    "openid": "",
    "userid": "",
    "student_no": "",
    "school_id": "",
    "area_no": "",
    "brand": "",
    "model": "",
    "school_name": "",
    "area_name": "",
    "mileage_target": 0.0,
    "valid_count": 0,
    "wait": 25,
    "max_steps": 400,
    "until": "",
    "dry_run": False,
    "code_source": "cdp",
    "code_file": "",
    "code_cmd": "",
    "code_wait": 60.0,
    "cdp_port": 9421,
    "wmpf_ver": 0,
    "skip_preflight": False,
    "preflight_only": False,
    "no_hook": False,
    "serve_only": False,
    "no_prompt": True,          # GUI 里有弹窗，命令行不再问 y/N
    "report_user_stopped": False,
    "detail_id": "",
    "cdp_patch": True,
}


def make_args(cfg: dict | None = None, **over) -> argparse.Namespace:
    """把 app 的 config.json 映射成 client_v2 的参数命名空间。"""
    cfg = cfg or {}
    ns = dict(_ARG_DEFAULTS)
    ns.update({
        "openid": cfg.get("openid") or "",
        "userid": cfg.get("userid") or "",
        "student_no": cfg.get("studentNo") or "",
        "school_id": cfg.get("schoolId") or "",
        "area_no": cfg.get("areaNo") or "",
        "brand": cfg.get("brand") or "",
        "model": cfg.get("model") or "",
        "school_name": cfg.get("school_name") or "",
        "area_name": cfg.get("area_name") or "",
        "cdp_port": int(cfg.get("port") or 9421),
        "code_wait": float(cfg.get("wait") or 60),
        "code_source": cfg.get("code_source") or "cdp",
        "wmpf_ver": int(cfg["version"]) if str(cfg.get("version") or "").isdigit() else 0,
        "cdp_patch": not bool(cfg.get("no_patch")),
        "base": cfg.get("base") or c2.DEFAULT_BASE,
    })
    ns.update(over)
    return argparse.Namespace(**ns)


class Backend:
    """七个能力：版本检查 / 公告 / 登录 / 次数 / 卡密 / 邀请 / 兑换码。

    一律走 B，绝不直连上游。返回 dict 供 GUI 直接展示。
    """

    def __init__(self, args: argparse.Namespace | None = None, log=print):
        self.a = args or make_args()
        self.log = log
        s = c2.load_session()
        self.b = c2.B(self.a.base, token=self.a.token or s.get("token") or "",
                      account_id=str(s.get("account_id") or ""))
        self.b.expires_at = int(s.get("expires_at") or 0)
        self._logged = False

    # ---- 版本检查 ----
    def version_check(self, timeout: float = 15.0) -> dict:
        v = self.b.get("/api/version",
                       {"client": "win", "ver": c2.CLIENT_VER,
                        "wmpf": __import__("os").environ.get("C2_WMPF", ""),
                        "os_name": c2.CLIENT_OS}, timeout=timeout)
        self.log(f"[B] 版本 {v.get('latest')}（最低 {v.get('min_supported')}，"
                 f"策略 {v.get('policy')}）")
        return v

    # ---- 公告 ----
    def notice(self) -> dict:
        return self.b.notice()

    def notice_ack(self, ids: list[str]) -> dict:
        return self.b.notice_ack(ids)

    # ---- 登录 / 注册 ----
    def login(self, brand: str | None = None, model: str | None = None,
              invite_code: str = "", timeout: float = 40) -> dict:
        """老账号 = 登录（B 只更新 last_login_at），新账号 = 注册（带邀请码）。

        brand/model 只有「新账号」才写库，老账号改机型必须走 device_change（自然月 4 次）。
        invite_code 空串/123456 都表示没填，B 端同样按未填处理。
        """
        r = self.b.login_wx(
            self.a.openid, self.a.userid, self.a.student_no,
            school_id=self.a.school_id, area_no=self.a.area_no,
            brand=(brand or self.a.brand), model=(model or self.a.model),
            school_name=self.a.school_name, area_name=self.a.area_name,
            mileage_target=self.a.mileage_target or 2.0,
            valid_count=self.a.valid_count or 0,
            invite_code=invite_code or "",
        )
        if r.get("token"):
            self.b.token = r["token"]
            self.b.expires_at = int(r.get("expires_at") or 0)
            c2.write_json(c2.SESSION_FILE, {
                "token": self.b.token, "base": self.a.base,
                "expires_at": self.b.expires_at,
                "openid_hash": c2.u16(self.a.openid) if self.a.openid else "",
            })
        self._logged = True
        self.log(f"[B] {'注册' if r.get('state') == 'pending' else '登录'}成功"
                 f"（state={r.get('state')}，学号 {r.get('student_no')}）")
        return r

    # ---- 次数（唯一权威在 B）----
    def ensure_login(self) -> None:
        """token 失效（7 天过期 / 换库 / 首次）就静默重登一次。

        登录族限速是「同 IP 10 次/10 分钟、同学号 5 次/小时」，
        所以只在确实拿不到身份时才登，不做定时续登。
        """
        if self._logged:
            return
        try:
            self.b.me()
            self._logged = True
            return
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            if code not in ("AUTH_FAILED", "TOKEN_EXPIRED", None):
                raise
            if not (self.a.openid and self.a.userid and self.a.student_no):
                raise
            self.log("[B] token 不可用，重新登录一次")
        self.login()
        self._logged = True

    def me(self) -> dict:
        self.ensure_login()
        return self.b.me()

    def quota(self) -> dict:
        """次数以 B 的 account_view 为准（手机小程序上的数字是本地缓存，不看）。"""
        me = self.me()
        acc = me.get("account") or {}
        q = dict(acc.get("quota") or {})
        q.setdefault("state", acc.get("status"))
        q.setdefault("student_no", acc.get("student_no"))
        q.setdefault("school_name", acc.get("school_name"))
        q["today_done"] = q.get("today_done") or 0
        q["run"] = me.get("run")
        return q

    def run_state(self) -> dict:
        """这一单的运行状态（主页倒计时用）：planned_end_ts 是 B 算好的停表时刻。"""
        self.ensure_login()
        return self.b.get("/api/run/state", timeout=20)

    def history(self) -> dict:
        """本学期「已跑 / 要求」次数：数字来自上游（思博特），不是 B 自己记的单数。

        B 侧 /api/run/history 会直连 runtermRecord 取 validCount，30s 缓存。
        查不到就返回 ok=False，UI 显示 "--" 而不是瞎填 0。
        """
        self.ensure_login()
        try:
            r = self.b.get("/api/run/history", timeout=60)
        except Exception as e:  # noqa: BLE001
            self.log(f"[B] 上游次数查询失败（忽略）：{type(e).__name__} {e}")
            return {"ok": False, "done": None, "target": 40}
        if r.get("ok"):
            self.log(f"[B] 上游次数 {r.get('done')}/{r.get('target')}"
                     f"（总 {r.get('actual')} 次，累计 {r.get('mileage')} km）")
        else:
            self.log(f"[B] 上游次数查询失败：{r.get('retcode')} {r.get('retmsg')}")
        return r

    # ---- 卡密 / 兑换码（对用户是同一个东西，B 那边也合成一个入口）----
    def activate_card(self, code: str) -> dict:
        self.ensure_login()
        return self.b.post("/api/card/activate", {"code": (code or "").strip()})

    # ---- 邀请 ----
    def invite_mine(self) -> dict:
        """邀请码 + 名单；顺手把「已奖励 / 待转正 / 累计次数」打到日志。

        界面里的邀请卡片（pyc 里）只画了邀请码和名单，看不到奖励统计 ——
        用户在界面上以为「邀请了但没给次数」。B 端 /api/invite/mine 早就返回
        rewarded / pending_binding / earned 三个数，这里把它们写进日志，
        至少让「有没有给」可查（高级页日志窗口能看到）。
        """
        r = self.b.get("/api/invite/mine")
        try:
            self.log("[B] 邀请：已奖励 %s 次 / 待转正 %s 人 / 累计到账 %s 次（邀请码 %s）"
                     % (r.get("rewarded", "?"), r.get("pending_binding", "?"),
                        r.get("earned", "?"), r.get("code") or "-"))
        except Exception:  # noqa: BLE001
            pass
        return r

    # ---- 兑换码（老路径，保留给 script/console 用）----
    def redeem(self, code: str) -> dict:
        return self.b.post("/api/quota/redeem", {"code": (code or "").strip()})

    # ---- 礼包查询（兑换记录）----
    def gifts(self) -> dict:
        return self.b.get("/api/quota/gifts")

    # ---- 机型改绑（服务端信息库，自然月 4 次）----
    def device_status(self) -> dict:
        """服务端现在认的机型 + 本月还能改几次。"""
        self.ensure_login()
        return self.b.get("/api/account/device")

    def device_change(self, brand: str, model: str) -> dict:
        """把 GUI 里填的机型推给 B；B 落库后 startRun/停表就用新机型。

        只有这里会改服务端，保存本地 config 不算 —— 两者要分开看。
        """
        self.ensure_login()
        r = self.b.post("/api/account/device",
                        {"brand": (brand or "").strip(),
                         "model": (model or "").strip()})
        self.log(f"[B] 机型已改为 {r.get('brand')}/{r.get('model')}"
                 f"（本月已用 {r.get('used')}/{r.get('limit')}）")
        return r

    def verify_model(self, brand: str, model: str, openid: str = "",
                     userid: str = "", timeout: float = 6.0) -> dict:
        """注册前只读地问一次上游：这个入网型号认不认（不写库、不耗改绑次数）。

        B 回 {"verify": {ok, retcode, retmsg, brand, model}}；
        retcode 000000 = 认（常用设备），000017 = 非用户常用设备，NET = 没连上。
        返回 verify 本身，调用方只看 retcode。
        """
        body = {"openid": (openid or self.a.openid or "").strip(),
                "userid": (userid or self.a.userid or "").strip(),
                "brand": (brand or "").strip(),
                "model": (model or "").strip()}
        r = self.b.post("/api/model/verify", body, timeout=timeout)
        v = (r or {}).get("verify") or {}
        self.log(f"[B] 型号校验 {body['brand']}/{body['model']} → "
                 f"{v.get('retcode')} {v.get('retmsg') or ''}".rstrip())
        return v

    # ---- 遥测 ----
    def flush_telemetry(self) -> None:
        events = c2.TEL.take()
        if events:
            try:
                self.b.telemetry(events)
            except Exception as e:  # noqa: BLE001
                self.log(f"[telemetry] 上报失败（忽略）：{type(e).__name__} {e}")


class C2Runner:
    """给 GUI 用的跑步入口：签名和 v1 的 Client(args).run() 一致。"""

    def __init__(self, cfg: dict, log=print, **over):
        self.cfg = cfg or {}
        self.log = log
        self.args = make_args(self.cfg, **over)
        self.stop_event = threading.Event()
        self.detail_id = ""
        self.result: dict | None = None
        self._inner = None          # 跑起来之后的 c2.Runner（拿 detail_id / wake）

    def finish_now(self) -> dict:
        """「结束本次跑步（按已跑里程结算）」：让 B 把计划缩到"现在"，然后照常
        upload → get_code → stop 走完。不是本地掐断，也不是强行停表。

        B 侧会重算 total_m/total_s（按 start_ts 到现在的秒数等比缩），所以
        轨迹 end_ts 和停表 endTime 仍然对得上（这是 L10 那条雷）。
        """
        be = Backend(self.args, log=self.log)
        be.ensure_login()
        detail = self.detail_id or (getattr(self._inner, "detail_id", "") or "")
        body = {"type": "finish_now"}
        if detail:
            body["detail_id"] = detail
        r = be.b.post("/api/run/report", body)
        self.log(f"[finish_now] B 回：{r}")
        # 让本地循环立刻从 wait 里醒来去取 upload，而不是傻等到原计划结束
        inner = self._inner
        if inner is not None and getattr(inner, "wake", None) is not None:
            inner.wake.set()
        return r

    def stop(self) -> None:
        """GUI 的「强制中止」：只让本地循环停下来，不假装把表停了。"""
        self.stop_event.set()

    def report_user_stopped(self) -> dict:
        """用户在手机小程序点了「强制停止」之后，向 B 报一声（幂等）。"""
        be = Backend(self.args, log=self.log)
        detail = self.args.detail_id or self.detail_id
        body = {"type": "user_stopped"}
        if detail:
            body["detail_id"] = detail
        r = be.b.post("/api/run/report", body)
        self.log(f"[user_stopped] B 回：{r}")
        return r

    def run(self) -> int:
        args = self.args
        b = c2.bootstrap(args)
        if not args.skip_preflight and args.code_source == "cdp":
            if not c2.preflight(args):
                return c2.EXIT_PREFLIGHT
        r = c2.Runner(args, b)
        r.stop_event = self.stop_event
        self._inner = r
        rc = r.loop()
        self.detail_id = r.detail_id
        self.result = r.result
        return rc
