#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""client_v2.py — C 客户端 v2（console 版）

职责（只做这些）：
  1. 只跟自家服务端 B 说话（默认 http://127.0.0.1:8000），绝不直连 run.sportoa.com；
  2. 要发往上游的报文，B 已经连 url / method / params / data / sign 一起算好了，
     C 只负责原样发出，再把上游响应**原样**回报（不解析、不改写、不重算签名）；
  3. 轨迹生成与上传、wx.login code 读取、用户兜底提示，全部由 op 驱动。

本文件里刻意不存在的东西（红线，见 docs/API-CONTRACT-v2.md §6 G11）：
  · 任何一把盐
  · 任何签名字段的重算（散列、参数排序、拼串加钥匙）
  · 「下一步该干什么」的自我推断（一律来自 GET /api/run/next）
  · code 缓存（一次性、5 分钟）

用法：
  python client_v2.py --dry-run                 # 只跑 op 循环，不下发任何上游请求
  python client_v2.py --until start             # 跑到 start 报告完就停（第 3 步联调用）
  python client_v2.py status                     # 打一次 GET /api/run/state
  python client_v2.py --token <TOKEN>            # 复用已有 token（免登录）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import threading
import traceback
import time
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path

import requests

try:  # Windows 控制台中文
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass


# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

STATE_DIR = Path(os.environ["C2_STATE"]) if os.environ.get("C2_STATE") else (HERE / ".client_v2")
SESSION_FILE = STATE_DIR / "session.json"
RESULT_FILE = STATE_DIR / "results.jsonl"          # op=done/error 只投递一次 → 落地
PENDING_FILE = STATE_DIR / "pending_report.json"   # 断网时补报队列（G9）

DEFAULT_BASE = os.environ.get("C2_BASE", "http://127.0.0.1:8000")
CLIENT_VER = os.environ.get("C2_VER", "1.0.11")
CLIENT_OS = "windows"

# 上游只认小程序请求头；这两个值不含任何秘密，只是伪装客户端标识
UPSTREAM_UA = (
    "Mozilla/5.0 (Linux; Android 14; V2353A) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Version/4.0 Chrome/116.0.0.0 Mobile Safari/537.36 "
    "MicroMessenger/8.0.80.2760(0x28005036) WeChat/arm64 Weixin NetType/WIFI "
    "Language/zh_CN ABI/arm64 MiniProgramEnv/android"
)
UPSTREAM_REFERER = "https://servicewechat.com/wx176f46c77bc19ed6/124/page-frame.html"

# relay 超时 / 重试（§7：NETWORK 本地退避 3 次 10s/30s/60s，绝不无限重试）
RELAY_TIMEOUT = 45
NET_BACKOFF = (10, 30, 60)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DRY_BLOCKED = 4
EXIT_OP_TODO = 10
EXIT_CODE = 14          # 取不到 wx.login code（停不了表）
EXIT_PREFLIGHT = 15     # 起跑前自检没过（G8）
EXIT_NETWORK = 12
EXIT_B = 13
EXIT_FATAL = 16         # 循环里出现没预料的异常（已尽力告知 B，记录不会自己结算）


class LocalStop(Exception):
    """GUI 点了「强制中止 / 紧急停止」：本地立刻停下，不假装把表停了。"""


class BError(Exception):
    """B 返回了 ok=false（错误信封）。"""

    def __init__(self, code: str, message: str, status: int = 0,
                 retry_after: int | None = None, detail=None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status = status
        self.retry_after = retry_after
        self.detail = detail


class DryRunBlocked(Exception):
    """--dry-run：到达真正要打上游的调用点，主动掐断。"""


class UpstreamNetworkError(Exception):
    """上游网络失败且退避用尽 —— 唯一出口是让用户去手机小程序收尾（§7）。"""


class OpTodo(Exception):
    """未实现的 op：显式报未实现，绝不假装成功。"""


class CodeUnavailable(Exception):
    """取不到 wx.login code。停表唯一凭据拿不到 → 只能走手机强制停止。"""


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
_LOOP = threading.local()


def now() -> int:
    return int(time.time())


def u16(openid: str) -> str:
    """契约 G11 允许的**唯一**「加密」：本机身份标记用 sha256(openid)[:16]。

    仅用于本地会话文件里标记「这条记录属于哪个登录态」，不参与任何签名。
    """
    return hashlib.sha256((openid or "").encode("utf-8")).hexdigest()[:16]


def _stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Telemetry:
    """本地环形缓冲 200 条 + 批量上报 POST /api/telemetry。"""

    def __init__(self, cap: int = 200):
        self.cap = cap
        self.items: list[dict] = []
        self._lock = threading.Lock()

    def add(self, level: str, code: str, msg: str, **kw) -> None:
        ev = {"ts": now(), "level": level, "code": code, "msg": msg}
        for k in ("step", "detail_id", "retcode"):
            v = kw.get(k)
            if v:
                ev[k] = str(v)[:20]
        if kw.get("trace"):
            ev["trace"] = kw["trace"]
        with self._lock:
            self.items.append(ev)
            if len(self.items) > self.cap:
                del self.items[: len(self.items) - self.cap]

    def take(self, n: int = 200) -> list[dict]:
        with self._lock:
            out = self.items[:n]
            del self.items[: len(out)]
            return out


TEL = Telemetry()


def log(msg: str, level: str = "info", code: str = "", **kw) -> None:
    """控制台输出 + 进遥测缓冲。"""
    tag = {"info": "  ", "warn": "!!", "error": "xx", "ok": "ok"}.get(level, "  ")
    line = f"[{_stamp()}] {tag} {msg}"
    print(line, flush=True)
    if code:
        TEL.add(level, code, msg, **kw)


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def append_jsonl(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- #
# B 侧 HTTP
# --------------------------------------------------------------------------- #
class B:
    """只跟 B 说话。所有 POST 带 Idempotency-Key，token 7 天滑动续期。"""

    def __init__(self, base: str, token: str = "", account_id: str = ""):
        self.base = base.rstrip("/")
        self.token = token
        self.account_id = account_id
        self.sess = requests.Session()
        self.skew = 0          # server_time - local
        self.last_server_time = 0
        self.expires_at = 0    # 由 X-Refresh-Expires 写回；0 = 未知

    # -- 头 --
    def _headers(self, post: bool = False, idem: str | None = None) -> dict:
        h = {
            "X-Client-Ver": CLIENT_VER,
            "X-Client-OS": CLIENT_OS,
            "X-Wmpf-Ver": os.environ.get("C2_WMPF", ""),
            "X-Request-Id": uuid.uuid4().hex,
            "Accept": "application/json",
        }
        if self.token:
            h["Authorization"] = "Bearer " + self.token
        if self.account_id:
            h["X-Account-Id"] = str(self.account_id)
        if post:
            h["Idempotency-Key"] = idem or uuid.uuid4().hex
            h["Content-Type"] = "application/json"
        return h

    def _absorb(self, r: requests.Response) -> None:
        # 顺序要紧：先把新的 expires_at 收进来，再落盘，否则 session.json 里存的是旧过期时间
        st = r.headers.get("X-Refresh-Expires")
        if st:
            try:
                self.expires_at = int(st)
            except ValueError:
                pass
        nt = r.headers.get("X-Refresh-Token")
        if nt and nt != self.token:
            self.token = nt
            log("token 已滑动续期（8 天，写回 session.json）", code="TOKEN_REFRESHED")
            self.save_session()
        elif st:
            self.save_session()

    def save_session(self) -> None:
        cur = read_json(SESSION_FILE, {}) or {}
        cur.update({"token": self.token, "base": self.base,
                    "account_id": self.account_id,
                    "expires_at": getattr(self, "expires_at", cur.get("expires_at", 0))})
        write_json(SESSION_FILE, cur)

    # -- 请求 --
    # 网关/隧道抖动会返回这些码（Cloudflare 502/504 + 它的 52x 家族）。
    # 这类响应说明请求没被源站处理，重试是安全的；B 端 /api/run/report 用 seq
    # 校验、waited 一类天生幂等，重复提交不会把单子搞坏。
    RETRY_STATUS = (500, 502, 503, 504, 520, 521, 522, 523, 524)

    def call(self, method: str, path: str, json_body: dict | None = None,
             params: dict | None = None, timeout: float = 40,
             retries: int = 3) -> dict:
        url = self.base + path
        is_post = method.upper() == "POST"
        headers = self._headers(post=is_post)
        r = None
        for attempt in range(retries + 1):
            try:
                r = self.sess.request(method.upper(), url, params=params,
                                      json=json_body, headers=headers, timeout=timeout)
            except requests.RequestException as e:
                if attempt >= retries:
                    raise BError("NETWORK", f"{type(e).__name__}: {e}", 0) from e
                wait = min(2.0 * (attempt + 1), 8.0)
                log(f"[retry] {path} 网络异常（{type(e).__name__}），{wait:.0f}s 后第 {attempt + 1} 次重试",
                    level="warn", code="NET_RETRY")
                time.sleep(wait)
                continue
            if r.status_code in self.RETRY_STATUS and attempt < retries:
                wait = min(2.0 * (attempt + 1), 8.0)
                log(f"[retry] {path} HTTP {r.status_code}（网关/隧道抖动），{wait:.0f}s 后第 {attempt + 1} 次重试",
                    level="warn", code="GW_RETRY")
                time.sleep(wait)
                continue
            break
        self._absorb(r)
        try:
            obj = r.json()
        except Exception:  # noqa: BLE001
            obj = None
        if isinstance(obj, dict) and obj.get("server_time"):
            self.last_server_time = int(obj["server_time"])
            self.skew = self.last_server_time - now()
        if isinstance(obj, dict) and obj.get("ok") is False:
            e = obj.get("error") or {}
            raise BError(str(e.get("code") or "INTERNAL"), str(e.get("message") or ""),
                         r.status_code, e.get("retry_after"), e.get("detail"))
        if r.status_code >= 400:
            raise BError("HTTP_%d" % r.status_code, (r.text or "")[:200], r.status_code)
        if obj is None:
            raise BError("BAD_JSON", (r.text or "")[:200], r.status_code)
        return obj

    def get(self, path: str, params: dict | None = None, timeout: float = 40) -> dict:
        return self.call("GET", path, params=params, timeout=timeout)

    def post(self, path: str, body: dict | None = None, timeout: float = 40,
             retries: int = 3) -> dict:
        return self.call("POST", path, json_body=body or {}, timeout=timeout, retries=retries)

    # -- 具体接口 --
    def version(self) -> dict:
        return self.get("/api/version", {"client": "win", "ver": CLIENT_VER,
                                         "wmpf": os.environ.get("C2_WMPF", ""),
                                         "os_name": CLIENT_OS}, timeout=15)

    def notice(self) -> dict:
        return self.get("/api/notice", {"client": "win", "ver": CLIENT_VER}, timeout=15)

    def notice_ack(self, ids: list[str]) -> dict:
        return self.post("/api/notice/ack", {"ids": ids, "client_acked_at": now()})

    def login_wx(self, openid: str, userid: str, student_no: str, **extra) -> dict:
        # 不重试：登录/注册是「一次点击一次请求」的写操作，B 端对它有 IP/学号双限速。
        # 以前 502 也会重试 3 次 → 点一下打 4 发，把限速桶吃满，随后所有人都被 429 挡住。
        body = {"openid": openid, "userid": userid, "student_no": student_no,
                "client_ver": CLIENT_VER}
        body.update({k: v for k, v in extra.items() if v not in (None, "")})
        return self.post("/api/auth/wx", body, timeout=45, retries=0)

    def me(self) -> dict:
        return self.get("/api/auth/me", timeout=20)

    def run_state(self) -> dict:
        return self.get("/api/run/state", timeout=20)

    def next_op(self, wait: int = 25) -> dict:
        # 限速 1 次/秒；wait=25 是长轮询，B 端阻塞到有 op 为止
        return self.get("/api/run/next", {"wait": wait}, timeout=wait + 20)

    def report(self, **fields) -> dict:
        # 重试给足：报告丢失会直接让本地循环崩掉、整单作废（真实事故：隧道抖 9 分钟）。
        # 5 次 × 2/4/6/8/8s ≈ 28s，能扛过大多数隧道重连。
        return self.post("/api/run/report", fields, timeout=25, retries=5)

    def telemetry(self, events: list[dict]) -> dict:
        return self.post("/api/telemetry",
                         {"events": events, "env": {"client_ver": CLIENT_VER,
                                                    "wmpf": os.environ.get("C2_WMPF", ""),
                                                    "os": CLIENT_OS}}, timeout=20)


# --------------------------------------------------------------------------- #
# 上游（只转发 B 算好的报文）
# --------------------------------------------------------------------------- #
class Upstream:
    def __init__(self, dry_run: bool = False):
        self.dry = dry_run
        self.sess = requests.Session()

    def send(self, request: dict) -> tuple[int, str, int]:
        """按 B 下发的 request 原样发出，返回 (status, 响应原文, elapsed_ms)。

        request = {url, method, params, data}；data 用
        application/x-www-form-urlencoded 发（契约 §5.2 明写，不要发 JSON）。
        """
        url = str(request.get("url") or "")
        method = str(request.get("method") or "GET").upper()
        params = request.get("params") or {}
        data = request.get("data") or {}
        if not url:
            raise ValueError("relay request 缺 url")
        if self.dry:
            log(f"[dry-run] 拦截上游 {method} {url.split('?')[0]} "
                f"params={len(params or {})} keys data={list(data)[:6]}", level="warn",
                code="DRY_BLOCK")
            raise DryRunBlocked(url)

        headers = {"User-Agent": UPSTREAM_UA, "Referer": UPSTREAM_REFERER,
                   "Accept": "application/json, text/plain, */*"}
        headers.update(request.get("headers") or {})
        t0 = time.time()
        if method == "GET":
            r = self.sess.get(url, params=params or None, headers=headers,
                              timeout=RELAY_TIMEOUT)
        else:
            body = urllib.parse.urlencode(data, quote_via=urllib.parse.quote).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            r = self.sess.post(url, params=params or None, data=body, headers=headers,
                               timeout=RELAY_TIMEOUT)
        txt = r.content.decode("utf-8", "replace")
        return r.status_code, txt, int((time.time() - t0) * 1000)

    def send_retry(self, request: dict) -> tuple[int, str, int]:
        """只有网络层失败才重试（10/30/60）；业务失败不重试，原样回报给 B。"""
        last = None
        for i, back in enumerate((0,) + NET_BACKOFF):
            if i:
                log(f"上游网络失败（{last}），{back}s 后第 {i} 次重试", level="warn",
                    code="NETWORK")
                time.sleep(back)
            try:
                return self.send(request)
            except DryRunBlocked:
                raise
            except (requests.ConnectionError, requests.Timeout) as e:
                last = f"{type(e).__name__}"
            except requests.RequestException as e:
                last = f"{type(e).__name__}: {e}"
        raise UpstreamNetworkError(str(last))


# --------------------------------------------------------------------------- #
# 轨迹：只按 op.traj 给的权威值铺（total_m / total_s / cps / points / start_ts）
# --------------------------------------------------------------------------- #
TRAJ_DIR = STATE_DIR / "traj"


def _hav(a, b) -> float:
    """两点球面距离（米）。"""
    import math
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def build_traj_points(traj: dict, rng: random.Random) -> list[tuple[float, float]]:
    """按 cps 认线路，走真实街道路网生成轨迹点（认不出退回多边形打圈）。

    2026-11-21 换法：旧实现把 4 个 cps 连成多边形，顶点间是数学直线，
    两条直边往往直接穿楼、穿河；新实现按手绘的 11 条大道线路走骨架
    （拐角 7m 圆弧、跑到头半圆掉头、正弦侧向偏移 ±1.8m），点间距 4~6m。
    线路由 cps 顺序反查，B 换了 lineArray 会自然换线路。
    """
    cps = sorted(traj.get("cps") or [], key=lambda c: int(c.get("order") or 0))
    if len(cps) >= 2:
        try:
            import route_gen
            pts, route = route_gen.points_for(
                [(float(c["lat"]), float(c["lng"])) for c in cps],
                float(traj.get("total_m") or 2000.0),
                float(traj.get("total_s") or 600.0),
                traj.get("points"), rng)
            if pts:
                hit = min(route_gen.hav(pts[i - 1], pts[i]) for i in range(1, len(pts)))
                log(f"轨迹走线路 R{route}（{route_gen.ROUTES[route]}），{len(pts)} 点，"
                    f"最小点距 {hit:.1f}m", code="TRAJ_ROUTE")
                return pts
            # 上游换了线路 / 打卡点顺序，11 条手绘线路认不出。
            # 别退回数学直线多边形：把同一套路网化加工（圆角、侧摆、掉头）套到 cps 折线上。
            try:
                pts = route_gen.points_for_poly(
                    [(float(c["lat"]), float(c["lng"])) for c in cps],
                    float(traj.get("total_m") or 2000.0),
                    float(traj.get("total_s") or 600.0),
                    traj.get("points"), rng)
            except Exception as e2:      # noqa: BLE001
                log(f"通用路网化也失败，最后退回多边形：{type(e2).__name__}: {e2}",
                    level="warn", code="TRAJ_POLY_FAIL")
                pts = []
            if pts:
                hit = min(route_gen.hav(pts[i - 1], pts[i]) for i in range(1, len(pts)))
                log(f"cps 对不上手绘线路，改按打卡点折线做路网化（{len(pts)} 点，"
                    f"最小点距 {hit:.1f}m，含拐角圆角与侧向摆动）",
                    code="TRAJ_POLY_ROUTE")
                return pts
            log("cps 对不上任何手绘线路，退回多边形打圈", level="warn", code="TRAJ_ROUTE_MISS")
        except Exception as e:      # 轨迹是硬需求，生成器出任何岔子都得有兜底
            log(f"路网生成异常，退回多边形打圈：{type(e).__name__}: {e}",
                level="warn", code="TRAJ_ROUTE_FAIL")
    return _build_traj_points_polygon(traj, rng)


def _build_traj_points_polygon(traj: dict, rng: random.Random) -> list[tuple[float, float]]:
    """【回退实现】绕 cps 打圈，逐段按 spacing 均分。

    关键：每个 cps 顶点都是生成点本身，所以 cp_hits 必然是 ~0m
    （B 的容差是 15m，但没必要靠容差过日子）。圈数按 total_m 决定，
    让几何长度本来就接近目标里程，不做那种把 200m 拉伸成 2km 的变形。
    """
    lat0 = float(traj.get("start_lat") or 0.0)
    lng0 = float(traj.get("start_lng") or 0.0)
    cps = sorted(traj.get("cps") or [], key=lambda c: int(c.get("order") or 0))
    ring = [(float(c["lat"]), float(c["lng"])) for c in cps] or [(lat0, lng0)]

    verts = [(lat0, lng0)]
    for p in ring + [(lat0, lng0)]:
        if _hav(verts[-1], p) > 0.5:      # 起点常常就是第一打卡点，去重
            verts.append(p)
    if len(verts) < 2:
        verts.append((lat0 + 2e-4, lng0 + 2e-4))

    lap_len = sum(_hav(verts[i - 1], verts[i]) for i in range(1, len(verts))) or 1.0
    total_m = float(traj.get("total_m") or 2000.0)
    laps = max(1, int(round(total_m / lap_len)))
    n_want = max(8, int(traj.get("points") or 400))
    spacing = max(1.0, total_m / n_want)          # 目标点间距（米）

    closed = verts + [verts[0]]
    pts: list[tuple[float, float]] = [closed[0]]
    for _lap in range(laps):
        for i in range(1, len(closed)):
            a, b = closed[i - 1], closed[i]
            seg = _hav(a, b)
            m = max(1, int(round(seg / spacing)))
            for j in range(1, m + 1):
                t = j / m
                lat = a[0] + (b[0] - a[0]) * t
                lng = a[1] + (b[1] - a[1]) * t
                if j < m:      # 途中点轻微横抖 ±2m，别让轨迹是数学直线
                    lat += rng.uniform(-1.8e-5, 1.8e-5)
                    lng += rng.uniform(-1.8e-5, 1.8e-5)
                if _hav(pts[-1], (lat, lng)) > 0.05:
                    pts.append((lat, lng))
    return pts


def build_traj(traj: dict) -> tuple[Path, dict]:
    """生成 txt 并算出 traj_digest。返回 (文件, 摘要)。

    endTime 只认 start_ts + total_s：11/16 那次用 now() 结算，14 小时 45 分、
    配速 432'09"、validMileage=0.00 作废，就是这么来的。
    """
    import traj_to_txt

    total_m = float(traj.get("total_m") or 0.0)
    total_s = float(traj.get("total_s") or 0.0)
    start_ts = int(traj.get("start_ts") or now())
    end_ts = int(traj.get("end_ts") or (start_ts + total_s))
    if abs((end_ts - start_ts) - total_s) > 1:
        log(f"op.traj 的 end_ts−start_ts={end_ts - start_ts}s 与 total_s={total_s:.0f}s 不一致："
            f"时间轴按 start_ts+total_s 铺（endTime 只认这个），已记日志", level="warn",
            code="TRAJ_TS_MISMATCH")
        end_ts = start_ts + int(round(total_s))

    rng = random.Random(traj.get("seed") or None)
    pts = build_traj_points(traj, rng)
    lines = traj_to_txt.build_lines(pts, total_m, total_s, datetime.fromtimestamp(start_ts))
    if not lines:
        raise ValueError("轨迹生成失败：点太少")

    detail = str(traj.get("detail_id") or "")
    TRAJ_DIR.mkdir(parents=True, exist_ok=True)
    path = TRAJ_DIR / f"{detail or 'traj'}_{start_ts}.txt"
    path.write_bytes("\r\n".join(lines).encode("utf-8"))   # UTF-8 无 BOM，行尾 \r\n

    cps = sorted(traj.get("cps") or [], key=lambda c: int(c.get("order") or 0))
    hits = [min(_hav(p, (float(c["lat"]), float(c["lng"]))) for p in pts) for c in cps]
    digest = {
        "total_m": round(total_m, 1), "total_s": int(round(total_s)),
        "points": len(lines), "cp_hits": [round(h, 2) for h in hits],
        "first_ts": start_ts, "last_ts": end_ts,
        # 以下只给本地日志用，上报前会滤掉
        "file": str(path), "size": path.stat().st_size, "pts": len(pts),
    }
    return path, digest


DIGEST_KEYS = ("total_m", "total_s", "points", "cp_hits", "first_ts", "last_ts")


def _multipart(fields: dict, file_field: str, filename: str,
               data: bytes) -> tuple[bytes, str]:
    """按 multipart 组包。

    fields 全部来自 op.fields（含 B 算好的 sign/batchNo），这里一个字节都不重算。
    """
    bnd = "----WebKitFormBoundary" + uuid.uuid4().hex[:16]
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
        )
    parts.append(
        (f'--{bnd}\r\nContent-Disposition: form-data; name="{file_field}";'
         f' filename="{filename}"\r\nContent-Type: text/plain\r\n\r\n').encode("utf-8")
    )
    parts.append(data)
    parts.append(f"\r\n--{bnd}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={bnd}"


# --------------------------------------------------------------------------- #
# wx.login code（一次性、5 分钟——用完即弃，绝不缓存）
# --------------------------------------------------------------------------- #
def fetch_code_from(args) -> str:
    """取一个全新的 wx.login code。每次调用都是新 code，没有任何缓存层。"""
    src = (getattr(args, "code_source", "") or "cdp").strip().lower()

    if src == "stub":
        # 只给本地 mock 用：形态合法（^\d[0-9A-Za-z_-]{20,}$），真机/真 B 会判 CODE_INVALID
        return "1" + uuid.uuid4().hex[:24]
    if src == "file":
        p = Path(getattr(args, "code_file", "") or "")
        if not p.exists():
            raise CodeUnavailable(f"--code-source file 但文件不存在：{p}")
        return p.read_text(encoding="utf-8").strip()
    if src == "cmd":
        cmd = getattr(args, "code_cmd", "") or ""
        if not cmd:
            raise CodeUnavailable("--code-source cmd 但没给 --code-cmd")
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120,
                           creationflags=(0x08000000 if os.name == "nt" else 0))
        out = (r.stdout or "").strip().splitlines()
        if not out:
            raise CodeUnavailable(f"取 code 命令无输出（rc={r.returncode}）：{(r.stderr or '')[:200]}")
        return out[-1].strip()

    return _code_via_cdp(args)


def _code_via_cdp(args) -> str:
    """走 9421 CDP，复用 client.py 已经跑通的注入与取值逻辑。

    为什么要重试：停表前小程序常常刚被切到后台/重载过一次，第一发 evaluate 会拿到
    null（context 还在切换）。实测 10:36 那次就是首发 null → 本地判定 CodeUnavailable
    → 用户被要求去手机强制停止。这里连打 3 发，间隔 2.5s；如果连会话都掉了
    （小程序重载/关掉），重建一次 CDP 会话（会重新等它回连，最多 code_wait 秒）。
    """
    last = ""
    for i in range(3):
        c = _cdp_boot(args)
        val = c.get_code(timeout=20)
        if val and val.get("ok"):
            code = str(val.get("code") or "")
            if code:
                return code
            last = "get_code 返回了空字符串"
        else:
            last = f"取 code 失败：{json.dumps(val, ensure_ascii=False)[:200]}"
        log(f"[code] 第 {i + 1}/3 次没取到（{last}）", "warn", code="GET_CODE_RETRY")
        if i == 2:
            break
        # 会话掉了就重建，还在就等一下再打
        if getattr(c.state, "session", None) is None:
            _CDP["session"] = None
            log("[code] CDP 会话已掉，重建一次并等小程序回连", "warn", code="GET_CODE_REBOOT")
        time.sleep(2.5)
    raise CodeUnavailable(last or "取 code 失败")


# CDP 会话在进程内只起一次：起跑前自检拿它读账号，停表时还要用同一个会话取 code。
# 重新起 server/hook 会让小程序重新走一次 OnLoadStart，反而更容易断。
# hooker 也必须留着：重建时要先 close() 把上一条 hook.js 从 WeChatAppEx 里卸掉，
# 否则第二条脚本 patchCDPFilter 会报 "already replaced this function" 而整体不生效。
_CDP: dict = {"session": None, "hooker": None}


def _cdp_boot(args):
    """起 9421 CDP + 挂 hook + 等小程序回连；进程内复用。"""
    if _CDP["session"] is not None:
        return _CDP["session"]
    try:
        from client import Client, SharedState, ensure_cdp_server
        from scene_gate import wait_for_connect
        from wmpf_hook import Hooker
    except Exception as e:  # noqa: BLE001
        raise CodeUnavailable(f"CDP 依赖不可用（{type(e).__name__}: {e}）") from e

    port = int(getattr(args, "cdp_port", 0) or 9421)
    ver = int(getattr(args, "wmpf_ver", 0) or 0)
    if not ver:
        # 用户没指定版本时自己去读：读不到就按最新已安装且 CONFIGS 里有布局的那个。
        # 以前这里直接传 0，build_hook 会退回 26134 的偏移 —— 26513 的 flue.dll 上必错，
        # 表现就是 hook 不触发、小程序连不上 9421。
        try:
            import wmpf_hook
            ver = int(wmpf_hook.detect_version() or 0)
        except Exception as e:  # noqa: BLE001
            log(f"!! 探测 WMPF 版本失败（{type(e).__name__}: {e}），退回 0", "warn", code="WMPF_VER")
        log(f"微信 WMPF 版本 {ver or '未知'}", code="WMPF_VER")
    wait_s = float(getattr(args, "code_wait", 60) or 60)
    do_patch = bool(getattr(args, "cdp_patch", True))
    state = SharedState()
    try:
        ensure_cdp_server(state, port, 0.5, getattr(args, "brand", "") or "",
                          getattr(args, "model", "") or "", do_patch=do_patch)
    except RuntimeError as e:
        raise CodeUnavailable(f"{e}") from e

    # 重复注入前必须先卸载上一条脚本（frida 的 Interceptor 是进程级的）。
    old = _CDP.get("hooker")
    if old is not None:
        try:
            old.close()
        except Exception as e:  # noqa: BLE001
            log(f"!! 卸载上一条 hook 失败（{type(e).__name__}: {e}）", "warn", code="HOOK_CLOSE")
        _CDP["hooker"] = None
        time.sleep(0.3)          # 给 frida 一点时间把 Interceptor 还原干净
    hooker = Hooker(ver, force_scene=False, cdp_filter=True, dump=False, scene_mode="any")
    _CDP["hooker"] = hooker
    if getattr(args, "no_hook", False):
        # 对照实验：只起 9421 监听，完全不注入 hook（不写 scene/url/mode、不 patch）。
        log(f"no-hook 对照：只监听 9421，不注入任何 hook，等 {wait_s:.0f}s", code="NO_HOOK")
        time.sleep(wait_s)
        raise CodeUnavailable("no-hook 对照跑完（本来就不期望回连）")
    log(f"等小程序回连 9421（最多 {wait_s:.0f}s）｜patch={do_patch}"
        f"｜现在请在电脑版微信里打开「思博特校园跑」小程序", code="CDP_WAIT")
    ok, gate = wait_for_connect(state, hooker, wait_s, window=30.0, log=log)
    if not ok:
        raise CodeUnavailable(
            "小程序没回连 9421：请确认电脑版微信里小程序是打开状态；"
            "若小程序点了没反应或报「无开发者权限」，去「高级 → 工具 → 修复小程序」结束容器后重开小程序")

    c = Client(None)
    c.state = state
    _CDP["session"] = c
    return c


def _proc_running(exe: str) -> bool:
    """Windows 上有没有这个进程。

    tasklist 的输出是本地代码页（中文机是 GBK），还夹着无法解码的字节，
    所以按 bytes 收、再用 replace 解 —— 不能让它因为一个乱码字符就抛异常，
    否则"微信没开"这种误判比真正的失败更难查。
    """
    try:
        r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"],
                           capture_output=True, timeout=20,
                           creationflags=(0x08000000 if os.name == "nt" else 0))
    except Exception:  # noqa: BLE001
        return False
    out = (r.stdout or b"").decode("utf-8", "replace").lower()
    if exe.lower() in out:
        return True
    out2 = (r.stdout or b"").decode("mbcs", "replace").lower()
    return exe.lower() in out2


def _pick_field(hits: dict, field: str) -> str:
    """从 read_account 的 hits（形如 "root.globalData.userStatus.openid" -> 值）里取某个字段。

    坑：read_account 返回的是「路径 -> 值」的扁平字典，不是规整 schema，
    所以不能直接 hits.get("openid")；按路径最后一段匹配，取路径最短的那条（最靠根）。
    """
    best: tuple[int, str] | None = None
    for k, v in (hits or {}).items():
        if not isinstance(v, (str, int)):
            continue
        s = str(v).strip()
        if not s:
            continue
        last = str(k).replace("/", ".").rsplit(".", 1)[-1].strip()
        if last != field:
            continue
        cand = (len(str(k)), s)
        if best is None or cand[0] < best[0]:
            best = cand
    return best[1] if best else ""


def _stage(text, hint="", code="阶段") -> None:
    """给界面底部状态条喂一句话（没有界面时安静跳过）。"""
    try:
        import status_bus
        status_bus.set_stage(text, hint, code=code)
    except Exception:  # noqa: BLE001
        pass


def preflight(args) -> bool:
    """G8：起跑前四步自检。任何一步不过都不许起跑。"""
    log("起跑前自检（G8）…", code="PREFLIGHT")
    _stage("正在检查微信和小程序", "第 1 步：看电脑版微信开着没")
    # 1) 微信进程在
    if not (_proc_running("Weixin.exe") or _proc_running("WeChat.exe")):
        log("!! 自检失败：没看到电脑版微信进程", "err", code="PREFLIGHT_FAIL")
        return False
    log("  1/4 微信进程在", code="PREFLIGHT_OK")

    # 2) 小程序连着 9421（起 CDP 会话，等回连）
    _stage("正在注入微信小程序，等它回连", "第 2 步：这一步最慢，等 3-15 秒都正常")
    try:
        c = _cdp_boot(args)
    except CodeUnavailable as e:
        log(f"!! 自检失败：{e}", "err", code="PREFLIGHT_FAIL")
        return False
    log("  2/4 小程序已回连 9421", code="PREFLIGHT_OK")

    # 3) 小程序 storage 里的 openid 与本次要跑的一致
    _stage("正在读小程序的账号信息", "第 3 步")
    want = getattr(args, "openid", "") or ""
    try:
        acc = c.read_account(verbose=False, wait=5.0) or {}
    except Exception as e:  # noqa: BLE001
        log(f"!! 自检失败：读 storage 出错（{type(e).__name__}: {e}）", "err",
            code="PREFLIGHT_FAIL")
        return False
    got = _pick_field(acc, "openid")
    if not got:
        log("!! 自检失败：小程序 storage 里没读到 openid（小程序未还没登录？）", "err",
            code="PREFLIGHT_FAIL")
        return False
    if want and got != want:
        log(f"!! 自检失败：小程序登录的 openid（{u16(got)}…）与本次要跑的不一致"
            f"（{u16(want)}…）", "err", code="PREFLIGHT_FAIL")
        return False
    log(f"  3/4 openid 对得上（{u16(got)}…）", code="PREFLIGHT_OK")

    # 4) 能取到 code（取到即弃；真正停表时会重新取一个）
    _stage("正在取登录凭证", "第 4 步：确认停表时能取到 code")
    try:
        code = _code_via_cdp(args)
    except CodeUnavailable as e:
        log(f"!! 自检失败：{e}", "err", code="PREFLIGHT_FAIL")
        return False
    log(f"  4/4 能取到 code（{len(code)} 位，自检用，已弃）", code="PREFLIGHT_OK")
    _stage("自检通过，正在起跑")
    return True


# --------------------------------------------------------------------------- #
# 主循环
# --------------------------------------------------------------------------- #
class Runner:
    # 第 4 步：op 循环全齐（服务端不会下发 idle）
    IMPLEMENTED = {"relay", "wait", "upload", "get_code", "done", "error"}

    def __init__(self, args, b: B):
        self.a = args
        self.b = b
        self.up = Upstream(dry_run=args.dry_run)
        self.seq_seen = 0
        self.steps = 0
        self.detail_id = ""
        self.punch_done = 0
        self.start_reported = False
        self.stop_reported = False
        self.term_reported = False
        self.upload_reported = False
        self.codes_used = 0
        self.result = None
        # GUI 用：置位后本地循环在下一次检查点退出（不假装把表停了）
        self.stop_event = None
        # GUI 用：置位后本地等待立刻结束，去 B 取下一步。
        # 「结束本次跑步（按已跑结算）」走的是 B 改计划，不该让用户干等完剩下的 wait。
        self.wake = threading.Event()

    # -- 上报（统一出口，带 §9 断网语义的占位）--
    def report(self, **fields) -> None:
        fields.setdefault("seq", self.seq_seen)
        try:
            self.b.report(**fields)
        except BError as e:
            # 400「没有进行中的跑步」= 单已结算，结果已经拿到过，不必惊动用户
            if e.status == 400 and "进行中" in (e.message or ""):
                log(f"B 侧已无进行中的单（{e.code}）：{e.message}", level="warn",
                    code="REPORT_NO_RUN")
                return
            raise

    # -- relay --
    def op_relay(self, op: dict) -> None:
        rid = op.get("request_id") or ""
        rq = op.get("request") or {}
        url = str(rq.get("url") or "")
        name = url.split("?")[0].rsplit("/", 1)[-1] or "?"
        try:
            status, body, ms = self.up.send_retry(rq)
        except DryRunBlocked:
            raise
        except UpstreamNetworkError as e:
            # 不上报空 body（那会被 B 当成 upstream 拒绝，语义错）；直接抛给上层走 §7 兜底
            raise UpstreamNetworkError(f"{name}: {e}") from e

        # 诊断一行：只打印 retcode 与长度，body 原文整段回报给 B
        hint = ""
        try:
            hint = str(json.loads(body).get("retcode") or "")
        except Exception:  # noqa: BLE001
            hint = ""
        log(f"[relay] {name} -> HTTP {status} retcode={hint or '-'} {len(body)}B {ms}ms",
            code="RELAY", retcode=hint, detail_id=self.detail_id)
        self.report(type="relay_response", request_id=rid, status=status,
                    body=body, elapsed_ms=ms)

        # 记录推进（仅用于本地展示 / --until）
        if name == "startRun":
            self.start_reported = True
            try:
                self.detail_id = str(json.loads(body).get("detailId") or "")
            except Exception:  # noqa: BLE001
                pass
            if self.detail_id:
                log(f"detailId = {self.detail_id}（以 B 结算为准）", level="ok")
            self._after_start_banner()
        elif name == "runPunchCard":
            self.punch_done += 1
        elif name == "uploadFile":
            pass
        elif name == "stopSchoolRun":
            self.stop_reported = True
        elif name == "runtermRecord":
            self.term_reported = True

        self._check_until(name)

    # -- wait --
    def op_wait(self, op: dict) -> None:
        rid = op.get("request_id") or ""
        secs = int(op.get("seconds") or 1)
        until = int(op.get("until") or (now() + secs))
        secs = max(1, min(secs, 3600))
        log(f"[wait] {secs}s（到 {time.strftime('%H:%M:%S', time.localtime(until))}）",
            code="WAIT")
        _stage("跑步进行中，还剩 %d 分 %d 秒" % (secs // 60, secs % 60),
               "不要关闭小程序和本程序")
        if self._sleep_until(until, secs):
            # 被 wake 叫醒 = 用户在 GUI 点了「结束本次跑步」，服务端已经把计划
            # 缩到"现在"。这时再报 waited 只会让 B 记一条 CLOCK_SKEW，跳过。
            log("[wait] 收到提前结算信号，立刻去取下一步", code="WAIT_WOKE")
            return
        self.report(type="waited", request_id=rid, waited_s=now() - (until - secs),
                    local_until=until)

    def _sleep_until(self, until: int, secs: int) -> bool:
        """睡到 until。按 1s 切片，好让「强制中止」立刻生效（不会卡到几分钟后的下一轮）。

        返回 True 表示被 self.wake 提前叫醒（GUI 断里程结算），False 表示正常睡满。
        """
        while True:
            left = until - now()
            if left <= 0:
                return False
            if secs > 60 and left % 60 == 0:
                log(f"  还剩 {left}s", level="info")
            if left % 15 == 0 and left != secs:
                _stage("跑步进行中，还剩 %d 分 %d 秒" % (left // 60, left % 60),
                       "不要关闭小程序和本程序")
            if self.stop_event is not None and self.stop_event.is_set():
                raise LocalStop("本地收到强制中止")
            # 有 wake 就等它（1s 上限），GUI 提前结算时立刻醒来去取新 op
            wake = getattr(self, "wake", None)
            if wake is not None:
                if wake.wait(min(1.0, left)):
                    wake.clear()
                    return True
            else:
                time.sleep(min(1.0, left))

    # -- upload：写文件 → 报 digest → multipart 上传 → 报 upload_result --
    def op_upload(self, op: dict) -> None:
        rid = op.get("request_id") or ""
        url = str(op.get("url") or "")
        fields = dict(op.get("fields") or {})
        traj = dict(op.get("traj") or {})
        if not url or not fields:
            raise ValueError("upload op 缺 url/fields")
        if not traj:
            raise ValueError("upload op 缺 traj")

        self.detail_id = str(fields.get("detailId") or self.detail_id)
        _stage("正在生成轨迹并上传", "还有最后几步就结束")
        path, digest = build_traj(traj)
        payload = {k: digest[k] for k in DIGEST_KEYS}
        log(f"[upload] 轨迹 {digest['points']} 点｜{digest['size']}B｜"
            f"{digest['total_m']}m/{digest['total_s']}s｜cp_hits {digest['cp_hits']}",
            code="TRAJ", detail_id=self.detail_id)
        log(f"[upload] 文件 {path}", code="TRAJ_FILE", detail_id=self.detail_id)
        self.report(type="traj_digest", request_id=rid, digest=payload)

        if self.up.dry:
            log("[dry-run] 到这里本来要上传轨迹，已掐断；B 侧这一步不会推进", level="warn",
                code="DRY_BLOCK", detail_id=self.detail_id)
            raise DryRunBlocked(url)

        data = path.read_bytes()
        body, ctype = _multipart(fields, "fileImg", f"{self.detail_id or 'traj'}.txt", data)
        headers = {"User-Agent": UPSTREAM_UA, "Referer": UPSTREAM_REFERER,
                   "Content-Type": ctype, "Accept": "application/json, text/plain, */*"}
        t0 = time.time()
        r = self.up.sess.post(url, data=body, headers=headers, timeout=RELAY_TIMEOUT)
        txt = r.content.decode("utf-8", "replace")
        ms = int((time.time() - t0) * 1000)
        retcode = ""
        try:
            retcode = str(json.loads(txt).get("retcode") or "")
        except Exception:  # noqa: BLE001
            retcode = ""
        log(f"[upload] uploadFile -> HTTP {r.status_code} retcode={retcode or '-'} "
            f"{len(txt)}B {ms}ms", code="UPLOAD", retcode=retcode, detail_id=self.detail_id)
        self.upload_reported = True
        # retcode 原样报给 B（000012 这种"看似失败实则成功"由 B 判，C 不解释）
        self.report(type="upload_result", request_id=rid, retcode=retcode,
                    batch_no=str(fields.get("batchNo") or ""), file_size=len(data))
        if retcode and retcode != "000000":
            log(f"上传返回 retcode={retcode}：按规矩不重试、不解释，原样交给 B 判",
                level="warn", code="UPLOAD_RETCODE", detail_id=self.detail_id)
        if (self.a.until or "").strip().lower() == "upload":
            raise StopIteration("已到 --until upload")

    # -- get_code：现取现用，绝不缓存；CODE_INVALID 最多重取 2 次 --
    def op_get_code(self, op: dict) -> None:
        rid = op.get("request_id") or ""
        _stage("正在取登录凭证去停表")
        last = ""
        for attempt in range(3):          # 1 次 + 重取 2 次
            code = fetch_code_from(self.a)
            if not code:
                raise CodeUnavailable("取到空 code")
            self.codes_used += 1
            try:
                self.report(type="code", request_id=rid, code=code)
            except BError as e:
                last = f"{e.code} {e.message}"
                if e.code == "CODE_INVALID" and attempt < 2:
                    log(f"B 判 code 无效（{e.message}），重取一次（第 {attempt + 1}/2 次重取）",
                        level="warn", code="CODE_RETRY", detail_id=self.detail_id)
                    time.sleep(1.0)
                    continue
                raise
            log(f"code 已上报（第 {attempt + 1} 次取，{len(code)} 位；不落盘、不缓存、不重用）",
                level="ok", code="CODE_OK", detail_id=self.detail_id)
            if (self.a.until or "").strip().lower() == "code":
                raise StopIteration("已到 --until code")
            return
        raise CodeUnavailable(f"重取 3 次仍被拒：{last}")

    # -- 终态 --
    def op_done(self, op: dict) -> None:
        res = op.get("result") or {}
        self.result = {"op": "done", **res, "recv_ts": now(),
                       "server_time": op.get("server_time")}
        append_jsonl(RESULT_FILE, self.result)
        _stage("本次跑步已结算", "")
        log("=" * 62, level="ok")
        log(f"本次结果：{'有效' if res.get('valid') else '未达标/无效'}"
            f"｜里程 {res.get('mileage')}｜有效次数 {res.get('valid_count')}"
            f"｜扣次 {res.get('charged')}｜剩余 {res.get('remaining')}", level="ok")
        log(f"detailId {res.get('detail_id')}", level="ok")
        log(f"（结果已落盘 {RESULT_FILE.name}，B 只投递一次）", level="ok")
        log("=" * 62, level="ok")

    def op_error(self, op: dict) -> None:
        self.result = {"op": "error", **{k: op.get(k) for k in
                                         ("reason", "message", "user_action",
                                          "charged", "detail_id")},
                       "recv_ts": now(), "server_time": op.get("server_time")}
        append_jsonl(RESULT_FILE, self.result)
        log("=" * 62, level="error")
        log(f"本次没成功：{op.get('reason')} — {op.get('message')}", level="error",
            code=str(op.get("reason") or "ERROR"))
        if op.get("user_action"):
            # §7 兜底：C 没有盐、B 没有 code，停不了表时的唯一出口是手机小程序。
            log(f"需要你在手机上收尾：{op.get('user_action')}", level="error",
                code="USER_ACTION")
            log("  → 手机点完「强制停止」回来，选 [我已点强制停止]；回头再说选 [稍后再说]",
                level="warn")
            self._ask_user_action(op)
        log(f"扣次 {op.get('charged')}｜detailId {op.get('detail_id')}", level="error")
        log("=" * 62, level="error")

    # -- §7.3：用户在手机上点了「强制停止」之后，告诉 B 去把结果结算掉 --
    def report_user_stopped(self, detail_id: str = "") -> dict:
        body = {"type": "user_stopped", "detail_id": detail_id or self.detail_id or ""}
        try:
            r = self.b.post("/api/run/report", body)
        except BError as e:
            # B 还没升级到支持 user_stopped 时这里会是 400；不把它变成用户的新麻烦
            log(f"上报 user_stopped 被拒（{e.code} {e.message}）：本地已记录，"
                f"B 侧结算以它自己的兜底线程为准", level="warn", code="USER_STOPPED_REPORT")
            append_jsonl(RESULT_FILE, {"op": "user_stopped", "detail_id": body["detail_id"],
                                       "report_failed": e.code, "recv_ts": now()})
            return {"ok": False, "error": e.code}
        append_jsonl(RESULT_FILE, {"op": "user_stopped", "detail_id": body["detail_id"],
                                   "resp": r, "recv_ts": now()})
        log(f"已告诉 B：我在手机上把 detailId {body['detail_id']} 强制停止了", level="ok",
            code="USER_STOPPED")
        return r

    def _ask_user_action(self, op: dict) -> None:
        if getattr(self.a, "no_prompt", False) or not sys.stdin or not sys.stdin.isatty():
            log("（非交互环境：不弹询问。真点完之后跑一次 "
                "`python client_v2.py --report-user-stopped` 即可）", level="warn")
            return
        try:
            ans = input("已经在手机上点过「强制停止」了吗？[y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if ans in ("y", "yes", "1", "是"):
            self.report_user_stopped(str(op.get("detail_id") or ""))

    def _after_start_banner(self) -> None:
        log("── 起跑成功。程序崩溃/断网时，请到手机「思博特校园跑」小程序里点「强制停止」 ──",
            level="warn", code="BANNER")

    # -- 循环崩了：尽力让 B 立刻知道，别让单子挂在 running --
    def _report_fatal(self, e: BaseException) -> None:
        body = {"type": "client_error",
                "reason": type(e).__name__,
                "message": (str(e) or "")[:300],
                "detail_id": self.detail_id or ""}
        try:
            r = self.b.post("/api/run/report", body, timeout=8)
            log(f"已把本地异常报给 B：{r.get('note') or 'ok'}", level="warn",
                code="CLIENT_ERROR_REPORT")
        except Exception as e2:  # noqa: BLE001
            log(f"本地异常没报出去（{type(e2).__name__}）：B 会在孤儿兜底时判死",
                level="warn", code="CLIENT_ERROR_REPORT_FAIL")

    # -- --until --
    def _check_until(self, name: str) -> None:
        want = (self.a.until or "").strip().lower()
        if not want:
            return
        table = {"time_status": "getTimeStatus", "get_line": "getRunLine",
                 "start": "startRun", "stop": "stopSchoolRun", "term": "runtermRecord"}
        if table.get(want) == name:
            raise StopIteration(f"已到 --until {want}")

    # -- 主循环 --
    def loop(self) -> int:
        limit = int(self.a.max_steps or 400)
        while self.steps < limit:
            if self.stop_event is not None and self.stop_event.is_set():
                log("本地循环收到「强制中止」：不再向 B 取下一步。"
                    "记录还在服务端，请到手机小程序点「强制停止」收尾。",
                    level="warn", code="LOCAL_STOP")
                return EXIT_OK
            self.steps += 1
            try:
                op = self.b.next_op(self.a.wait)
                kind = op.get("op") or ""
                self.seq_seen = int(op.get("seq") or self.seq_seen)
                if kind not in self.IMPLEMENTED:
                    log(f"收到 op={kind}（seq {self.seq_seen}, request_id "
                        f"{op.get('request_id')}）：第 4 步才实现，先停在这里", level="warn",
                        code="OP_TODO")
                    return EXIT_OP_TODO
                if kind == "relay":
                    self.op_relay(op)
                elif kind == "wait":
                    self.op_wait(op)
                elif kind == "upload":
                    self.op_upload(op)
                elif kind == "get_code":
                    self.op_get_code(op)
                elif kind == "done":
                    self.op_done(op)
                    return EXIT_OK
                else:
                    self.op_error(op)
                    return EXIT_OK
            except LocalStop:
                log("本地循环收到「强制中止」：不再向 B 取下一步。"
                    "记录还在服务端，请到手机小程序点「强制停止」收尾。",
                    level="warn", code="LOCAL_STOP")
                return EXIT_OK
            except StopIteration as e:  # --until 用
                log(str(e), level="ok", code="UNTIL")
                return EXIT_OK
            except Exception as e:  # noqa: BLE001
                # 以前这里直接冒泡 → 线程静默死掉 → B 永远停在 running，
                # 用户只看到「开始跑步被结束了」。现在：留全栈、告诉 B、给明确退出码。
                tb = traceback.format_exc()
                log(f"!! 本地循环异常退出：{type(e).__name__}: {e}", level="error",
                    code="LOOP_CRASH")
                for line in tb.strip().splitlines()[-6:]:
                    log("   " + line, level="error")
                self._report_fatal(e)
                log("记录不会自己结算：等一下 B 会按孤儿单兜底，或到手机小程序点"
                    "「强制停止」，再点【结束遗留记录】。", level="warn", code="LOOP_CRASH_HINT")
                return EXIT_FATAL
        log(f"步数上限 {limit} 到了，主动停（state 里还有进度，可重跑续上）", level="warn",
            code="STEP_LIMIT")
        return EXIT_OK


# --------------------------------------------------------------------------- #
# 启动
# --------------------------------------------------------------------------- #
def load_session() -> dict:
    return read_json(SESSION_FILE, {}) or {}


def bootstrap(args) -> B:
    """GET /api/version → /api/notice → (登录) → /api/auth/me → notice/ack。"""
    s = load_session()
    token = args.token or s.get("token") or ""
    b = B(args.base, token=token, account_id=str(s.get("account_id") or ""))
    b.expires_at = int(s.get("expires_at") or 0)

    try:
        v = b.version()
        log(f"B 版本 {v.get('latest')}（min {v.get('min_supported')}，policy {v.get('policy')}）"
            f"｜server_time {v.get('server_time')}｜skew {b.skew}s", code="VERSION")
        if v.get("policy") == "force":
            log(f"B 要求强制升级：{v.get('notes')}", level="error", code="VERSION_UNSUPPORTED")
            raise SystemExit(EXIT_B)
        if v.get("maintenance"):
            log(f"B 处于维护状态：{v.get('maintenance')}", level="warn", code="MAINTENANCE")
    except BError as e:
        raise SystemExit(f"B 连不上或版本接口异常：{e}" )

    n = b.notice()
    items = n.get("items") or []
    if items:
        log(f"公告 {len(items)} 条", code="NOTICE")
        need = [i["id"] for i in items if i.get("require_ack") and i["id"] not in (n.get("acked") or [])]
    else:
        need = []

    if not b.token:
        if not args.openid:
            raise SystemExit("没有 token：请 --token，或用 --openid/--userid/--student-no 登录一次")
        r = b.login_wx(args.openid, args.userid or "", args.student_no or "",
                       school_id=args.school_id or "", area_no=args.area_no or "",
                       brand=args.brand or "", model=args.model or "",
                       school_name=args.school_name or "", area_name=args.area_name or "",
                       mileage_target=args.mileage_target or 2.0,
                       valid_count=args.valid_count or 0)
        if not r.get("token"):
            log(f"登录未拿到 token：state={r.get('state')} {r.get('message')}", level="error",
                code=str(r.get("state") or "AUTH"))
            raise SystemExit(EXIT_B)
        b.token = r["token"]
        b.expires_at = int(r.get("expires_at") or 0)
        log(f"登录成功 state={r.get('state')} 学号 {r.get('student_no')} "
            f"{r.get('school_name')} 剩余 {r.get('quota')}", level="ok", code="AUTH_OK")
        write_json(SESSION_FILE, {"token": b.token, "base": args.base,
                                  "expires_at": b.expires_at,
                                  "openid_hash": u16(args.openid)})

    me = b.me()
    acct = me.get("account") or {}
    q = acct.get("quota") or {}
    # 契约里没有 account.id：X-Account-Id 用 openid_hash 顶上（B 不校验，只做日志关联）
    b.account_id = str(acct.get("openid_hash") or b.account_id or "")
    b.save_session()
    log(f"账号 {acct.get('student_no')}｜{acct.get('school_name')}｜状态 {acct.get('status')}"
        f"｜剩余次数 {q.get('remaining')}｜有效次数 {q.get('valid_count')}"
        f"｜今日已跑 {q.get('today_done')}", code="ME")
    run = me.get("run")
    if run:
        log(f"有一单在途：status={run.get('status')} detailId={run.get('detail_id')} "
            f"planned_end={run.get('planned_end_at')}", level="warn", code="RUN_IN_FLIGHT")
    if need:
        b.notice_ack(need)
        log(f"已确认公告 {need}", code="NOTICE_ACK")
    return b


def cmd_status(args) -> int:
    b = bootstrap(args)
    st = b.run_state()
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return EXIT_OK


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="C 客户端 v2（console）")
    p.add_argument("--base", default=DEFAULT_BASE, help="B 的地址")
    p.add_argument("cmd", nargs="?", default="run", choices=["run", "status"],
                   help="run=跑 op 循环（默认）；status=打一次 /api/run/state")
    p.add_argument("--token", default="", help="复用 token（免登录）")
    p.add_argument("--openid", default="", help="登录用：小程序 storage 里的 openid（明文）")
    p.add_argument("--userid", default="")
    p.add_argument("--student-no", dest="student_no", default="")
    p.add_argument("--school-id", dest="school_id", default="")
    p.add_argument("--area-no", dest="area_no", default="")
    p.add_argument("--brand", default="")
    p.add_argument("--model", default="")
    p.add_argument("--school-name", dest="school_name", default="")
    p.add_argument("--area-name", dest="area_name", default="")
    p.add_argument("--mileage-target", dest="mileage_target", type=float, default=0.0)
    p.add_argument("--valid-count", dest="valid_count", type=int, default=0)
    p.add_argument("--wait", type=int, default=25, help="/api/run/next 长轮询秒数")
    p.add_argument("--max-steps", dest="max_steps", type=int, default=400)
    p.add_argument("--until", default="",
                   help="跑到某个 relay 报完就停：time_status/get_line/start/stop/term")
    p.add_argument("--dry-run", dest="dry_run", action="store_true",
                   help="只跟 B 交互，不发任何请求到上游")
    p.add_argument("--code-source", dest="code_source",
                   default=os.environ.get("C2_CODE_SOURCE", "cdp"),
                   choices=["cdp", "file", "cmd", "stub"],
                   help="wx.login code 从哪来：cdp=电脑版微信小程序（真机唯一正解）；"
                        "file/cmd 给无人值守；stub 只给本地 mock")
    p.add_argument("--code-file", dest="code_file", default="",
                   help="--code-source file：每读一次算一次，读完即弃")
    p.add_argument("--code-cmd", dest="code_cmd", default="",
                   help="--code-source cmd：命令最后一行当 code")
    p.add_argument("--code-wait", dest="code_wait", type=float, default=60.0,
                   help="等小程序回连 9421 的秒数")
    p.add_argument("--cdp-port", dest="cdp_port", type=int, default=9421)
    p.add_argument("--wmpf-ver", dest="wmpf_ver", type=int, default=0,
                   help="WMPF 版本号（注入 hook 用，0=自动探测）")
    p.add_argument("--skip-preflight", dest="skip_preflight", action="store_true",
                   help="跳过起跑前自检（G8）——只有联调才用")
    p.add_argument("--preflight-only", dest="preflight_only", action="store_true",
                   help="只做 G8 自检（起 CDP、挂 hook、取一次 code 后丢弃）就退出，不发业务请求")
    p.add_argument("--no-hook", dest="no_hook", action="store_true",
                   help="对照实验：只起 9421 监听，不注入 hook")
    p.add_argument("--serve-only", dest="serve_only", action="store_true",
                   help="只起 CDP 服务端 + 挂 hook 等回连，不登录 B、不调 /api/run/next（只读探针配套）")
    p.add_argument("--no-prompt", dest="no_prompt", action="store_true",
                   help="出错时不问 y/N（无人值守）")
    p.add_argument("--report-user-stopped", dest="report_user_stopped",
                   action="store_true",
                   help="我已经在手机上点过「强制停止」：只上报这件事给 B，让它结算")
    p.add_argument("--detail-id", dest="detail_id", default="",
                   help="配合 --report-user-stopped：要结算哪一单（默认取 state 里的）")
    p.add_argument("--cdp-patch", dest="cdp_patch", action="store_true", default=True,
                   help="起 CDP 时注入设备/globalData 补丁（真机默认开）")
    p.add_argument("--no-cdp-patch", dest="cdp_patch", action="store_false",
                   help="不注入补丁，只取 code")
    args = p.parse_args(argv)

    if args.cmd == "status":
        return cmd_status(args)

    if getattr(args, "serve_only", False):
        # 只起 CDP 服务端 + 挂 hook，等小程序回连；不登录 B、不取 op、不发任何业务请求。
        _cdp_boot(args)
        log("serve-only：CDP 服务端就绪，不登录 B、不发任何业务请求", code="SERVE_ONLY")
        t0 = time.time()
        while time.time() - t0 < args.code_wait:
            time.sleep(2.0)
        log("serve-only 到时退出", code="SERVE_ONLY")
        return EXIT_OK

    b = bootstrap(args)
    runner = Runner(args, b)
    if getattr(args, "report_user_stopped", False):
        detail = args.detail_id or ""
        if not detail:
            st = b.run_state()
            detail = str(st.get("detail_id") or "")
        runner.detail_id = detail
        r = runner.report_user_stopped(detail)
        return EXIT_OK if r.get("ok") else EXIT_B
    # G8 自检：只有真的要走 CDP 取 code（且没被明确跳过）才做 —— 拿假 code 联调时没意义。
    need_cdp = (getattr(args, "code_source", "") or "cdp").lower() == "cdp"
    if need_cdp and not getattr(args, "skip_preflight", False):
        if not preflight(args):
            ev = TEL.take(200)
            if ev:
                try:
                    b.telemetry(ev)
                except Exception:  # noqa: BLE001
                    pass
            return EXIT_PREFLIGHT
    if getattr(args, "preflight_only", False):
        # 只做 G8 自检（含 CDP 起服务 + 挂 hook + 取一次 code 后丢弃），不进 op 循环：
        # 一次真实的 startRun / 停表都不会发出去，B 侧也不会出现新单。
        log("--preflight-only：自检完成即退出，不发任何上游业务请求", code="PREFLIGHT_ONLY")
        return EXIT_OK
    code = EXIT_OK
    try:
        code = runner.loop()
    except DryRunBlocked as e:
        log(f"[dry-run] 到这里本来要打上游（{e}），已掐断；B 侧这一步不会推进",
            level="warn", code="DRY_BLOCK")
        code = EXIT_DRY_BLOCKED
    except UpstreamNetworkError as e:
        log(f"上游网络失败且退避用尽：{e}", level="error", code="NETWORK")
        log("这次没法自动收尾。请到手机「思博特校园跑」小程序 → 跑步记录 → 最上面那条 → "
            "点「强制停止」（记录作废，不占今天有效次数）", level="error", code="USER_ACTION")
        code = EXIT_NETWORK
    except CodeUnavailable as e:
        log(f"取不到停表用的 code：{e}", level="error", code="CODE_UNAVAILABLE")
        log("没有 code 就停不了表（stopSchoolRun 只认 wx.login code）。"
            "请到手机「思博特校园跑」小程序 → 跑步记录 → 最上面那条 → 点「强制停止」，"
            "然后运行 `python client_v2.py --report-user-stopped` 让 B 把结果结算掉",
            level="error", code="USER_ACTION")
        code = EXIT_CODE
    except StopIteration as e:
        log(str(e), level="ok", code="UNTIL")
        st = b.run_state()
        log(f"state: status={st.get('status')} step={st.get('step')} "
            f"detailId={st.get('detail_id')} {st.get('resume_hint') or ''}", code="STATE")
        code = EXIT_OK
    except BError as e:
        log(f"B 拒绝：{e.code} {e.message}"
            + (f"（retry_after {e.retry_after}）" if e.retry_after else ""),
            level="error", code=e.code)
        code = EXIT_B
    except KeyboardInterrupt:
        log("手动中断（B 侧状态保留，重跑可续）", level="warn", code="INTERRUPT")
        code = 130
    finally:
        ev = TEL.take(200)
        if ev:
            try:
                b.telemetry(ev)
                log(f"遥测 {len(ev)} 条已上报", code="TELEMETRY")
            except Exception as e:  # noqa: BLE001
                log(f"遥测上报失败（不致命）：{type(e).__name__}", level="warn")
    return code


if __name__ == "__main__":
    sys.exit(main())
