#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
思博特校园跑 · 全链路协议客户端
============================================================
真实身份伪造一次有效跑步：getTimeStatus → getRunLine → startRun
→ runPunchCard ×4 → 上传真实轨迹 → （真实等待）→ stopSchoolRun → runtermRecord 核对。

用法：
  python tools/fake_run.py --dry-run          # 只打印全部报文，不发请求
  python tools/fake_run.py                    # 真实执行（含真实等待 ~12 分钟）
  python tools/fake_run.py --fast             # 跳过等待（仅用于报文结构验证，勿用于真实记录）
  python tools/fake_run.py --resume           # 从中断处继续（读 run_state.json）
  python tools/fake_run.py --code-file code.txt   # stop 用 wx.login code（文件内容），默认用真 openid
  python tools/fake_run.py --traj off         # 不上传轨迹
  python tools/fake_run.py --traj samples/tracks_good/xxx.json   # 指定轨迹

风控自洽规则（已在生成器中保证）：
  - 里程 2.05km、总时长 720s → 配速 5.85 min/km ∈ [3,10]
  - metersArray 每 30s 一条 delta，总和=里程，speed 与里程/时长自洽
  - shakeCount ≈ 65/条（2.05km 合计 ~1560，参考真人 600-900/km）
  - seqNo 累计与 positionCount 一致；runBitmap=1111；punchDistanceNum=4
  - 打卡坐标 = 服务端线路打卡点坐标，必在 30m 内
  - 轨迹随机抽一条本人真实优质轨迹，按本次里程/时长重排时间轴后上传
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traj_to_txt as trajlib  # noqa: E402
import upload_traj as trajupload  # noqa: E402

API = os.environ.get("SPORTOA_API", "https://run.sportoa.com")

# 上游签名盐：只在 B 端（服务端）保管与使用，客户端不内置。
# 需要直连上游的开发脚本（dev_harness.py 等）自己 export 这两个环境变量。
# 2026-11-24：原来这里是明文硬编码，打包后会把盐带进发布包，已改成读环境变量。
SALT_COMMON = os.environ.get("SALT_COMMON", "")
SALT_SCHOOL = os.environ.get("SALT_SCHOOL", "")

# 示例身份：同样不内置，需要时由环境变量提供（真实身份在 config.json / 服务端）
OPENID = os.environ.get("SPORTOA_OPENID", "")
USERID = os.environ.get("SPORTOA_USERID", "")
BRAND = os.environ.get("SPORTOA_BRAND", "vivo")
MODEL = os.environ.get("SPORTOA_MODEL", "V2353A")
AREA_NO = os.environ.get("SPORTOA_AREA_NO", "")
SCHOOL_ID = os.environ.get("SPORTOA_SCHOOL_ID", "")

STATE_FILE = os.path.join(os.path.dirname(__file__), "run_state.json")
# openid 形态：o 开头 28 位（用来挡住"把 openid 当 code 填"这种错误）
CODE_RE_OPENID = re.compile(r"^o[A-Za-z0-9_\-]{27}$")

HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "User-Agent": ("Mozilla/5.0 (Linux; Android 14; V2353A) AppleWebKit/537.36 "
                   "MicroMessenger/8.0.80 MiniProgramEnv/android"),
    "Referer": "https://servicewechat.com/wx176f46c77bc19ed6/124/page-frame.html",
}


def sort_key(params: dict, salt: str) -> str:
    if not salt:
        raise RuntimeError(
            "缺少签名盐：SALT_COMMON / SALT_SCHOOL 只由 B 端保管，客户端不内置。"
            "直连上游的开发脚本请先 export 这两个环境变量。")
    items = [f"{k}={v}" for k in sorted(params)
             for v in [params[k]] if v not in ("", "0", 0, None, False)]
    return "&".join(items) + "&key=" + salt


def md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def post(path: str, data: dict, dry: bool = False, timeout: float = 15) -> str:
    if dry:
        print(f"[dry-skip] POST {path} {json.dumps(data, ensure_ascii=False)[:400]}")
        return "{}"
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(API + path, data=body, method="POST", headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}"


def log(msg: str, dry: bool) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 轨迹/数据生成
# --------------------------------------------------------------------------- #
# 正常跑步的参数窗口（亲测口径）：
#   里程 2.0km 起步（≥2000m 才有效），时长 8~12 分钟（12 分钟实测可正常提交）。
#   但服务端还卡配速 4'00"~10'00"/km，所以「8 分钟跑 2.05km」是不允许的
#   （2050m 要 4'00" 也得 492s），下面用 PACE_MIN/PACE_MAX 把窗口自动收窄。
NORMAL_M_MIN = 2020.0
NORMAL_M_MAX = 2250.0
NORMAL_S_MIN = 486        # 8'06"：2020m 在 4'00"/km 下的最短用时（8 分钟整只能跑 2000m）
NORMAL_S_MAX = 720        # 12'00"，实测可提交
PACE_MIN = 240.0          # 秒/公里 = 4'00"
PACE_MAX = 600.0          # 秒/公里 = 10'00"


def _fit_pair(m: float, s: int) -> tuple:
    """把 (米, 秒) 收进配速合法区间的边界内，避免四舍五入把配速挤出 [4'00", 10'00"]。

    pace = s*1000/m 秒每公里：
      pace >= PACE_MIN → m <= s*1000/PACE_MIN（上限，向下取 0.1）
      pace <= PACE_MAX → m >= s*1000/PACE_MAX（下限，向上取 0.1）
    """
    s = int(max(1, round(s)))
    # 先按「不快于 4'00"」把里程向下取整到 0.1m，再按「不慢于 10'00"」向上取整
    hi10 = math.floor(s * 1000.0 / PACE_MIN * 10.0) / 10.0
    lo10 = math.ceil(s * 1000.0 / PACE_MAX * 10.0) / 10.0
    m = min(float(m), hi10)
    m = max(m, lo10)
    return round(m, 1), s


def pick_normal_plan(total_m=None, total_s=None, rng=None) -> tuple:
    """挑一组「2km 左右 + 8~12 分钟 + 配速合法」的里程/时长。

    total_m / total_s 为 None 表示随机；给了就按给定值收窄到合法区间。
    返回 (里程米, 时长秒)。被收窄时调用方比对入参即可发现（client.run() 会打日志）。
    """
    rng = rng or random.Random()
    if total_s is not None:
        s = max(NORMAL_S_MIN, min(NORMAL_S_MAX, int(round(float(total_s)))))
        hi_m = min(NORMAL_M_MAX, s * 1000.0 / PACE_MIN)      # 不能快于 4'00"
        lo_m = max(NORMAL_M_MIN, s * 1000.0 / PACE_MAX)      # 不能慢于 10'00"
        if hi_m < lo_m:
            hi_m = lo_m
        m = float(total_m) if total_m is not None else rng.uniform(lo_m, hi_m)
        return _fit_pair(max(lo_m, min(hi_m, m)), s)

    if total_m is not None:
        m = max(NORMAL_M_MIN, min(NORMAL_M_MAX, float(total_m)))
        lo_s = max(NORMAL_S_MIN, int(math.ceil(m * PACE_MIN / 1000.0)))
        hi_s = min(NORMAL_S_MAX, int(math.floor(m * PACE_MAX / 1000.0)))
        if hi_s < lo_s:
            hi_s = lo_s
        s = rng.randint(lo_s, hi_s)
        return _fit_pair(m, s)

    s = rng.randint(NORMAL_S_MIN, NORMAL_S_MAX)
    hi_m = min(NORMAL_M_MAX, s * 1000.0 / PACE_MIN)
    lo_m = max(NORMAL_M_MIN, s * 1000.0 / PACE_MAX)
    if hi_m < lo_m:
        hi_m = lo_m
    return _fit_pair(rng.uniform(lo_m, hi_m), s)


def build_plan(total_m: float = 2050.0, total_s: int = 720, seed: int | None = None):
    """生成整跑的 metersArray、打卡时刻、里程与计时方案。

    支持很小的里程/时长（紧急停止会传 100~800m、几十秒）：
    段数 n 至少 1 段、每段时长按 total_s/n 均分，不再出现 n=0 除零。
    """
    rng = random.Random(seed if seed is not None else int(time.time()))
    total_m = max(1.0, float(total_m))
    total_s = max(1, int(round(float(total_s))))
    # metersArray 条数：正常 720s → 24 段；短时长（<30s）也至少 1 段
    n = max(1, min(total_s, int(total_s // 30) or 1))
    seg_len = total_s / n
    # 每段的速度曲线：5.85 min/km ≈ 2.85 m/s，带 ±12% 扰动，前 2 段和后 2 段略慢（起停）
    speeds = []
    for i in range(n):
        base = 2.85
        if i < 2 or i >= n - 2:
            base = 2.35
        speeds.append(max(1.6, base * rng.uniform(0.90, 1.12)))
    seg_m = [s * seg_len for s in speeds]
    scale = total_m / (sum(seg_m) or 1.0)
    seg_m = [round(m * scale, 1) for m in seg_m]
    seg_m[-1] = round(total_m - sum(seg_m[:-1]), 1)  # 总和精确对齐
    if seg_m[-1] <= 0 and len(seg_m) > 1:
        seg_m[-1] = 0.1
    items = []
    cum_seq = 0
    t0 = time.localtime()
    step = max(1, int(round(seg_len)))
    for i, m in enumerate(seg_m):
        times = max(1, int(round(seg_len)))
        seq = rng.randint(22, 28)
        cum_seq += seq
        items.append({
            "meters": m,
            "seqNo": seq,
            "fencenum": 0,
            "times": times,
            "shakeCount": rng.randint(52, 78),
            "swingStrongCount": rng.randint(15, 28),
            "speed": f"{m / times:.2f}",
            "dateTime": time.strftime("%Y/%m/%d %H:%M:%S",
                                      time.localtime(time.mktime(t0) + i * step)),
        })
    # 打卡时刻：按总时长比例铺开（0.8%/28%/55%/79%），带 ±5% 抖动；
    # 时长很短时保证严格递增且不超过总时长
    jit = max(2, int(total_s * 0.05))
    cap = total_s - 1 if total_s > 1 else 1
    punch_at, last = [], 0
    for frac in (0.008, 0.28, 0.55, 0.79):
        t = int(round(total_s * frac)) + rng.randint(-jit, jit)
        t = max(1, min(t, cap))
        if t <= last:
            # 时长极短时无法保证 4 个点互不相同：夹到 cap，允许相等但绝不越过总时长
            t = min(last + 1, cap)
        punch_at.append(t)
        last = t
    return {
        "total_m": total_m,
        "total_s": total_s,
        "avg_pace_min_km": round(total_s / 60 / (total_m / 1000), 2),
        "metersArray": items,
        "positionCount": cum_seq,
        "seqNo": cum_seq,
        "shakeSum": sum(it["shakeCount"] for it in items),
        "punch_at": punch_at,
    }


def jitter_coord(lng: float, lat: float, rng, meters: float = 12.0):
    """在打卡点周围 12m 内随机抖动（仍在 30m 打卡半径内）。"""
    dx = rng.uniform(-1, 1) * meters
    dy = rng.uniform(-1, 1) * meters
    return f"{lng + dx / 85271.12:.6f}", f"{lat + dy / 111071.0:.6f}"


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description="思博特校园跑全链路客户端")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fast", action="store_true", help="跳过真实等待（验证结构用）")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--allow-openid-stop", action="store_true",
                    help="明知会 999999，仍用明文 openid 停表（回归对照用）")
    ap.add_argument("--start-only", action="store_true",
                    help="只跑到起跑拿到 detailId 就退出（供 _dev/run_t2.py 探针用）")
    ap.add_argument("--code-file", default="", help="stop 用 wx.login code 文件；缺省用真 openid")
    ap.add_argument("--total-m", type=float, default=2050.0)
    ap.add_argument("--total-s", type=int, default=720)
    ap.add_argument("--traj", default="auto",
                    help="auto=随机抽一条优质真实轨迹上传(默认) / off=不上传 / <path>=指定文件")
    args = ap.parse_args()

    state = {}
    if args.resume and os.path.exists(STATE_FILE):
        state = json.load(open(STATE_FILE, encoding="utf-8"))
        log(f"[resume] 恢复状态: {json.dumps(state, ensure_ascii=False)[:300]}", args.dry_run)

    rng = random.Random()

    # 0) 时间窗
    if "time" not in state:
        r = post(f"/f/api/getTimeStatus?mobileTime={int(time.time())}&userid={USERID}"
                 f"&openid={OPENID}&schoolId={SCHOOL_ID}&runType=1", {}, args.dry_run)
        log(f"[0] getTimeStatus -> {r[:200]}", args.dry_run)
        state["time"] = r

    # 1) 线路
    if "line" not in state:
        r = post("/f/api/getRunLine", {
            "openid": OPENID, "longitude": "121.203421", "latitude": "31.059100",
            "extendType": "0", "applyCount": "2", "areaNo": AREA_NO,
            "mileage": "0", "swipeStatus": "0",
        }, args.dry_run)
        log(f"[1] getRunLine -> {r[:800]}", args.dry_run)
        state["line"] = r
    line = json.loads(state["line"])
    if args.dry_run and not line.get("retcode"):
        print("[dry] getRunLine 未真发，用占位线路继续")
        cps = [{"longitude": "121.203421", "latitude": "31.059100", "deviceId": 192}
               for _ in range(4)]
        line_id = "DRY"
    elif line.get("retcode") != "000000":
        print("!! getRunLine 失败:", state["line"]); return 2
    else:
        cps = line["lineArray"]  # 已按 lineOrder 排序的 4 个打卡点
        line_id = line["lineId"]

    # 2) 数据计划
    plan = build_plan(args.total_m, args.total_s)
    log(f"[plan] 里程 {plan['total_m']}m / 时长 {plan['total_s']}s / "
        f"配速 {plan['avg_pace_min_km']} min/km / metersArray {len(plan['metersArray'])} 条 / "
        f"shakeSum {plan['shakeSum']}", args.dry_run)

    # 3) 起跑
    if "start" not in state:
        lng0, lat0 = cps[0]["longitude"], cps[0]["latitude"]
        p = {"openid": OPENID, "runType": "1", "longitude": lng0, "latitude": lat0}
        p["sign"] = md5(sort_key(p, SALT_COMMON))
        p.update({"lineId": line_id, "userid": USERID, "batchNo": "", "areaNo": AREA_NO,
                  "brand": BRAND, "model": MODEL, "runEvidence": "", "runSimilarity": "0"})
        r = post("/f/api/startRun", p, args.dry_run)
        log(f"[2] startRun -> {r[:800]}", args.dry_run)
        state["start"] = r
        state["start_ts"] = time.time()
        if not args.dry_run:
            json.dump(state, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    st = json.loads(state["start"])
    if args.dry_run and not st.get("retcode"):
        detail_id = "DRY_DETAIL"
    elif st.get("retcode") != "000000":
        print("!! startRun 失败:", state["start"]); return 3
    else:
        detail_id = st["detailId"]
    log(f"[2] detailId = {detail_id}", args.dry_run)

    if args.start_only:
        print(f"\n[START-ONLY] detailId = {detail_id}")
        print(f"[START-ONLY] start_ts = {int(state.get('start_ts') or time.time())}")
        print("[START-ONLY] 状态已存 run_state.json；继续跑用 --resume")
        print("[START-ONLY] ⚠ 这里退出后记录挂在服务端，记得停表或跑探针收尾")
        return 0

    # 4) 打卡 ×4（坐标取真实打卡点 + 12m 抖动）
    if "punches" not in state:
        state["punches"] = []
    while len(state["punches"]) < 4:
        i = len(state["punches"])
        cp = cps[i]
        lng, lat = jitter_coord(float(cp["longitude"]), float(cp["latitude"]), rng)
        p = {"openid": OPENID, "detailId": detail_id, "deviceId": cp["deviceId"]}
        p["sign"] = md5(sort_key(p, SALT_COMMON))
        p["longitude"] = lng
        p["latitude"] = lat
        wait = plan["punch_at"][i] - (plan["punch_at"][i - 1] if i else 0)
        if not args.fast and not args.dry_run:
            t0 = time.time()
            while time.time() - t0 < wait:
                time.sleep(min(5, wait))
        r = post("/f/api/runPunchCard", p, args.dry_run)
        log(f"[3.{i + 1}] punch deviceId={cp['deviceId']} -> {r[:300]}", args.dry_run)
        state["punches"].append({"cp": cp["deviceId"], "resp": r, "ts": time.time()})
        if not args.dry_run:
            json.dump(state, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False)

    # 5) 等待到总时长
    if not args.fast and not args.dry_run:
        elapsed = time.time() - state["start_ts"]
        remain = plan["total_s"] - elapsed
        if remain > 0:
            log(f"[4] 等待剩余 {remain:.0f}s ...", args.dry_run)
            time.sleep(remain)

    # 5.5) 上传轨迹：随机抽一条优质真实轨迹，按本次里程/时长重排时间轴后上传
    if args.traj != "off" and "traj" not in state:
        pts, src = None, None
        if args.traj == "auto":
            pick = trajlib.pick_random()
            if pick:
                pts = pick["points"]
                src = f"{pick['date']} {os.path.basename(pick['file'])}"
        else:
            pts = trajlib.load_points(args.traj)
            src = os.path.basename(args.traj)
        if pts:
            start_dt = datetime.fromtimestamp(state.get("start_ts") or time.time())
            lines = trajlib.build_lines(pts, args.total_m, args.total_s, start_dt)
            tmp = os.path.join(tempfile.gettempdir(), detail_id + ".txt")
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write("\r\n".join(lines))
            log(f"[5.5] 轨迹源 {src} / {len(lines)} 点 / {args.total_m:.0f}m -> 上传", args.dry_run)
            r = trajupload.upload(detail_id, tmp, dry=args.dry_run)
            state["traj"] = {"src": src, "points": len(lines), "resp": r}
            if not args.dry_run:
                json.dump(state, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False)
        else:
            log("[5.5] 无可用轨迹，跳过上传", args.dry_run)

    # 6) 结束 —— stopSchoolRun 只认 wx.login code（2026-11-19 实测）
    #    明文 openid 会被判 "该用户不存在，请重新注册！"（999999），
    #    同一时刻 getTimeStatus / runtermRecord / startRun 用同一个 openid 都是 000000。
    #    所以这里不再"缺省退回明文 openid"，缺 code 就直接报错，别白跑一趟。
    if "stop" not in state:
        code = ""
        if args.code_file:
            code = open(args.code_file, encoding="utf-8").read().strip()
            log(f"[5] 使用 code: {code[:12]}...", args.dry_run)
        elif args.allow_openid_stop:
            code = OPENID
            log("[5] ⚠ --allow-openid-stop：明知会被拒，仅用于回归对照", args.dry_run)
        if not args.dry_run and not args.allow_openid_stop:
            if not code:
                print("\n!! 缺少 wx.login code：stopSchoolRun 现在只认 code。")
                print("   明文 openid 会返回 999999 / 该用户不存在（2026-11-19 实测）。")
                print("   取 code：python tools\\cdp_getcode.py  然后")
                print("   python tools\\fake_run.py --resume --code-file rev\\code.txt")
                print("   （记录已起，别重开新单；--resume 会从第 4 步继续）")
                return 4
            if CODE_RE_OPENID.match(code):
                print(f"\n!! '{code[:10]}...' 看起来是 openid 不是 code（o 开头 28 位）")
                print("   拿去停表会被拒（999999）。请重新取 code。")
                return 4
        p = {
            "openid": code,
            "detailId": detail_id,
            "longitude": "",
            "latitude": "",
            "runType": "4",
            "endTime": int(time.time()),
            "mileage": f"{plan['total_m'] / 1000:.2f}",
        }
        p["sign"] = md5(sort_key(p, SALT_SCHOOL))
        p.update({
            "brand": BRAND,
            "model": MODEL,
            "extentStatus": "1",
            "continueCount": "0",
            "positionCount": str(plan["positionCount"]),
            "seqNo": str(plan["seqNo"]),
            "fenceSum": "0",
            "runBitmap": "1111",
            "remarks": "999999",
            "suspendTime": "0",
            "suspendCount": "0",
            "searchCard": "0",
            "punchBlueNum": "0",
            "punchDistanceNum": "4",
            "swipeStatus": "0",
            "shakeSum": str(plan["shakeSum"]),
            "metersArray": json.dumps(plan["metersArray"], ensure_ascii=False),
        })
        r = post("/f/api/stopSchoolRun", p, args.dry_run)
        log(f"[5] stopSchoolRun -> {r[:800]}", args.dry_run)
        state["stop"] = r
        if not args.dry_run:
            json.dump(state, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False)

    # 7) 核对记录
    r = post("/f/api/runtermRecord", {"openid": OPENID, "userid": USERID, "runType": "0"}, args.dry_run)
    log(f"[6] runtermRecord -> {r[:600]}", args.dry_run)
    try:
        d = json.loads(r)
        print(f"\n== 核对: validCount={d.get('validCount')} mileage={d.get('mileage')} "
              f"最新记录={d.get('runList', [{}])[0].get('runDate')} "
              f"{d.get('runList', [{}])[0].get('actualMileage')}km "
              f"{d.get('runList', [{}])[0].get('runTime')}")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
