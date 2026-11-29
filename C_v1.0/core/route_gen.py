"""按手绘线路生成「像真跑步」的轨迹点（C 端 upload 用，纯标准库）。

线路来自 YG 2026-11-21 的手绘 11 条（含新增转弯点 A）：
  186->187->A->188->191->190 / 186->187->A->188->192 / 186->187->A->188->191 /
  187->A->188->192->188->191 / 187->A->188->192->188->191->190 /
  188->192->188->191->190 / 188->192->188->191->190->186 /
  192->188->191->190->186 / 192->188->191->190->186->187 /
  186->187->A->188->192->188->191->190 / 187->A->188->191->190

生成规则（为什么像真跑步）：
  1) 骨架 = 节点连线，拐角处用半径 7m 的圆弧倒角 -> 转弯有弧度，不走直角；
  2) 里程不够就原路折返来回跑（第 2 圈反向），不会有「瞬移回起点」的跳点；
  3) 按弧长等距采样（默认 spacing = total_m/(points-1)，约 4~6m），
     每一步再叠 1 次配速波动（±10%），不会出现固定步长的机械感；
  4) 侧向偏移 = 两个长周期正弦（140m/47m，幅 1.8m/0.9m）+ 每点微抖 0.35m，
     看起来是「人沿着路跑，略微左右摆」，又不至于跑出路面；
  5) 时间轴交给 traj_to_txt.build_lines（与现有上传格式完全一致）。

用法：
  python route_gen.py --route 1 --total-m 2150 --total-s 600 --out ../out/traj_r1.txt
  python route_gen.py --all --preview ../out/routes_preview.png
"""
import argparse
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

R_EARTH = 6371000.0

# ---- 节点（与 docs/ROUTES-AVENUE-2026-11-21.md 同一套坐标） ----
NODES = {
    "186": (31.053410, 121.201387),
    "187": (31.053343, 121.203779),
    "188": (31.055545, 121.203544),
    "190": (31.055032, 121.201438),
    "191": (31.054892, 121.202827),
    "192": (31.059100, 121.203421),
    "A":   (31.055424, 121.203915),   # 新增转弯点（YG 2026-11-21 给）
}

# ---- 11 条手绘线路（顺序即跑动顺序，A 为中途转弯点） ----
ROUTES = {
    1:  ["186", "187", "A", "188", "191", "190"],
    2:  ["186", "187", "A", "188", "192"],
    3:  ["186", "187", "A", "188", "191"],
    4:  ["187", "A", "188", "192", "188", "191"],
    5:  ["187", "A", "188", "192", "188", "191", "190"],
    6:  ["188", "192", "188", "191", "190"],
    7:  ["188", "192", "188", "191", "190", "186"],
    8:  ["192", "188", "191", "190", "186"],
    9:  ["192", "188", "191", "190", "186", "187"],
    10: ["186", "187", "A", "188", "192", "188", "191", "190"],
    11: ["187", "A", "188", "191", "190"],
}

CORNER_R = 7.0        # 拐角圆弧半径（米）
MAX_DEV = 2.5         # 切角离顶点最多偏移（米）——打卡点容差 15m，留足余量
WAVE = ((140.0, 1.8), (47.0, 0.9))   # (波长 m, 幅值 m)
MICRO = 0.35          # 每点微抖（米）
PACE_JIT = 0.10       # 配速波动 ±10%


def hav(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(h))


class Frame:
    """以某点为原点的米制平面（30km 内误差可忽略）。"""

    def __init__(self, lat0, lng0):
        self.lat0, self.lng0 = lat0, lng0
        self.kx = math.radians(1.0) * R_EARTH * math.cos(math.radians(lat0))
        self.ky = math.radians(1.0) * R_EARTH

    def to_xy(self, lat, lng):
        return ((lng - self.lng0) * self.kx, (lat - self.lat0) * self.ky)

    def to_ll(self, x, y):
        return (self.lat0 + y / self.ky, self.lng0 + x / self.kx)


def _unit(dx, dy):
    n = math.hypot(dx, dy)
    return (0.0, 0.0) if n < 1e-12 else (dx / n, dy / n)


def cum_len(poly):
    c = [0.0]
    for i in range(1, len(poly)):
        c.append(c[-1] + math.dist(poly[i - 1], poly[i]))
    return c


def fillet(pts, r=CORNER_R):
    """把折线拐角换成圆弧：转弯有弧度，不出现直角尖点。"""
    if len(pts) < 3:
        return list(pts)
    out = [pts[0]]
    hairpin = 0
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        u = _unit(p1[0] - p0[0], p1[1] - p0[1])   # 进方向
        v = _unit(p2[0] - p1[0], p2[1] - p1[1])   # 出方向
        if u == (0.0, 0.0) or v == (0.0, 0.0):
            out.append(p1)
            continue
        dot = max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))
        turn = math.acos(dot)                     # 0=直行，pi=掉头
        if turn > math.radians(150):
            # 线路里写成 A→190→A 这种回折：按半圆掉头处理，别留下 180° 尖点
            out.extend(_uturn(p1, u, 2.5, 1 if hairpin % 2 == 0 else -1))
            hairpin += 1
            continue
        if turn < math.radians(6):
            out.append(p1)                        # 几乎直行，不倒角
            continue
        len_in, len_out = math.dist(p0, p1), math.dist(p1, p2)
        # 浅角时同样半径会离顶点很远（dev = r*(1/sin(φ/2)-1)），
        # 打卡点容差 15m，必须把「切角偏移」压到 MAX_DEV 以内
        r_max = MAX_DEV / (1.0 / math.sin(turn / 2.0) - 1.0)
        r_use = min(r, r_max)
        t = min(r_use / math.tan(turn / 2.0), 0.45 * len_in, 0.45 * len_out)
        if t < 0.5:
            out.append(p1)
            continue
        r_eff = t * math.tan(turn / 2.0)
        a1 = (p1[0] - u[0] * t, p1[1] - u[1] * t)
        a2 = (p1[0] + v[0] * t, p1[1] + v[1] * t)
        bis = _unit(v[0] - u[0], v[1] - u[1])     # 两射线夹角的平分线
        if bis == (0.0, 0.0):
            out.append(p1)
            continue
        d = r_eff / math.sin(turn / 2.0)
        c = (p1[0] + bis[0] * d, p1[1] + bis[1] * d)
        ang1 = math.atan2(a1[1] - c[1], a1[0] - c[0])
        ang2 = math.atan2(a2[1] - c[1], a2[0] - c[0])
        d_ang = (ang2 - ang1 + math.pi) % (2 * math.pi) - math.pi
        n = max(2, int(abs(d_ang) * r_eff / 0.8) + 1)
        out.append(a1)
        for k in range(1, n):
            aa = ang1 + d_ang * k / n
            out.append((c[0] + r_eff * math.cos(aa), c[1] + r_eff * math.sin(aa)))
        out.append(a2)
    out.append(pts[-1])
    return out


def prefix(poly, dist_m):
    """截取 poly 前 dist_m 米（末点按比例插值）。"""
    if not poly:
        return []
    c = cum_len(poly)
    if c[-1] <= dist_m:
        return list(poly)
    out = [poly[0]]
    for i in range(1, len(poly)):
        if c[i] >= dist_m:
            seg = c[i] - c[i - 1]
            f = 0.0 if seg <= 0 else (dist_m - c[i - 1]) / seg
            out.append((poly[i - 1][0] + (poly[i][0] - poly[i - 1][0]) * f,
                        poly[i - 1][1] + (poly[i][1] - poly[i - 1][1]) * f))
            break
        out.append(poly[i])
    return out


def _uturn(v, u, r=1.8, side=1, nseg=10):
    """折返点做半径 1.8m 的半圆掉头，而不是原地 180° 折返（避免「零点几米一步」）。"""
    n = (-u[1] * side, u[0] * side)
    c = (v[0] + n[0] * r, v[1] + n[1] * r)
    a0 = math.atan2(v[1] - c[1], v[0] - c[0])
    sign = 1.0 if side > 0 else -1.0
    out = []
    for k in range(1, nseg + 1):
        a = a0 + sign * math.pi * k / nseg
        out.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return out


def extend(poly, total_m, r_ut=2.5):
    """里程不够就原路折返（第 2 圈反向、第 3 圈正向…），折返处半圆掉头。"""
    if len(poly) < 2:
        return list(poly)
    out = list(poly)
    forward = True          # 下一圈是否正向（第 1 圈正向 -> 第 2 圈反向 -> 第 3 圈正向…）
    folds = 0
    while cum_len(out)[-1] < total_m - 1.0:
        u = _unit(out[-1][0] - out[-2][0], out[-1][1] - out[-2][1])
        out.extend(_uturn(out[-1], u, r_ut, 1 if folds % 2 == 0 else -1))
        seq = list(reversed(poly)) if forward else list(poly)
        out.extend(seq[1:])          # 首点与折返圆弧末点重合，去掉避免零步
        forward = not forward
        folds += 1
    return prefix(out, total_m)


def point_at(poly, cs, s):
    """按弧长 s 取点（cs = cum_len(poly)）。"""
    if s <= 0:
        return poly[0]
    if s >= cs[-1]:
        return poly[-1]
    lo, hi = 0, len(cs) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if cs[mid] <= s:
            lo = mid
        else:
            hi = mid
    seg = cs[hi] - cs[lo]
    f = 0.0 if seg <= 0 else (s - cs[lo]) / seg
    a, b = poly[lo], poly[hi]
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def _tangent(poly, cs, s, eps=2.0):
    a = point_at(poly, cs, max(0.0, s - eps))
    b = point_at(poly, cs, min(cs[-1], s + eps))
    return _unit(b[0] - a[0], b[1] - a[1])


def build_xy(route, total_m, n_points, rng):
    """生成 total_m 米、n_points 个点的米制平面坐标序列（按手绘线路）。"""
    return build_xy_poly([NODES[k] for k in ROUTES[route]], total_m, n_points, rng)


def build_xy_poly(nodes_ll, total_m, n_points, rng):
    """按任意 (lat,lng) 节点折线生成轨迹（路网化：拐角圆弧 + 正弦侧摆 + 掉头补足）。

    用途：上游换线路后 cps 对不上 11 条手绘线路时，别退回"数学直线多边形"，
    而是把同一套加工（fillet / extend / 侧向偏移 / 配速抖动 / 微抖）套到这些点上。
    """
    nodes_ll = [(float(a), float(b)) for a, b in nodes_ll if a and b]
    dedup = [nodes_ll[0]] if nodes_ll else []
    for p in nodes_ll[1:]:
        if hav(dedup[-1], p) > 1.0:      # 相邻 1m 内去重，避免零长段
            dedup.append(p)
    if len(dedup) < 2:
        raise ValueError("节点少于 2 个，画不出折线")
    nodes = dedup
    frame = Frame(*nodes[0])
    raw = [frame.to_xy(la, ln) for la, ln in nodes]
    base = fillet(raw, CORNER_R)
    path = extend(base, total_m * 1.06)   # 留余量：侧向偏移会让弧长变化
    cs = cum_len(path)
    span = cs[-1]

    # 配速波动：单调递增的弧长序列，总和 = span
    w = [1.0 + rng.uniform(-PACE_JIT, PACE_JIT) for _ in range(max(1, n_points - 1))]
    tot = sum(w)
    ss, acc = [0.0], 0.0
    for wi in w:
        acc += span * wi / tot
        ss.append(min(span, acc))

    phase = [rng.uniform(0, 2 * math.pi) for _ in WAVE]
    micro = [rng.uniform(-MICRO, MICRO) for _ in ss]
    cps_xy = list(raw)          # 通用版：传入的每个节点都是打卡点

    def offsets(s):
        off = 0.0
        for k, (lam, amp) in enumerate(WAVE):
            off += amp * math.sin(2 * math.pi * s / lam + phase[k])
        return off

    def taper(p):
        """靠近打卡点时把侧向偏移收掉，保证 cp_hit 只有 1~3m。"""
        d = min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in cps_xy)
        if d >= 25.0:
            return 1.0
        return max(0.0, d / 25.0)

    # 侧向偏移会让总长略微变化 -> 按实测长度回缩 s 的跨度，迭代 3 次收敛
    k_scale = 1.0
    for _ in range(3):
        pts = []
        for i, s in enumerate(ss):
            s2 = s * k_scale
            p = point_at(path, cs, s2)
            tx, ty = _tangent(path, cs, s2)
            nx, ny = -ty, tx
            o = 0.0 if i == 0 else (offsets(s2) + micro[i]) * taper(p)
            pts.append((p[0] + nx * o, p[1] + ny * o))
        actual = cum_len(pts)[-1]
        if actual < 1.0:
            break
        ratio = total_m / actual
        if abs(ratio - 1.0) < 0.0015:
            break
        k_scale *= ratio
    return pts, frame


def build_route(route, total_m=2150.0, total_s=600.0, points=None, seed=0):
    """返回 {'points': [(lat,lng)...], 'lines': [...], 'stats': {...}}。"""
    rng = random.Random(seed if seed else 20261121)
    n = int(points) if points else max(60, int(round(total_s * 0.7)))
    xy, frame = build_xy(route, float(total_m), n, rng)
    ll = [frame.to_ll(x, y) for x, y in xy]
    import traj_to_txt
    from datetime import datetime, timedelta
    start_dt = datetime(2026, 11, 21, 7, 30, 0) - timedelta(seconds=int(total_s))
    lines = traj_to_txt.build_lines(ll, total_m, total_s, start_dt)
    return {"route": route, "nodes": ROUTES[route], "points": ll, "lines": lines,
            "stats": stats_of(route, ll, total_m, total_s)}


def match_route(cps, tol=60.0):
    """B 下发的 cps（已按 order 排好）能对上哪几条手绘线路。

    判定：线路节点序列（去掉纯转弯点 A）里，存在一段子序列按顺序逐个落在
    cps 各点 tol 米内。返回候选线路号列表（可能多条，交给调用方随机挑）。
    """
    seq_all = {k: [NODES[n] for n in ROUTES[k] if n != "A"] for k in ROUTES}
    out = []
    for k in sorted(seq_all):
        seq = seq_all[k]
        i = 0
        ok = True
        for c in cps:
            while i < len(seq) and hav(c, seq[i]) > tol:
                i += 1
            if i >= len(seq):
                ok = False
                break
            i += 1
        if ok:
            out.append(k)
    return out


def points_for_poly(cps, total_m, total_s, n_points=None, rng=None):
    """不认线路，直接按 cps 折线走路网化生成。返回 [(lat,lng)...]。"""
    rng = rng or random.Random()
    if not cps or len(cps) < 2:
        return []
    n = int(n_points) if n_points else max(60, int(round(float(total_s) * 0.7)))
    xy, frame = build_xy_poly(cps, float(total_m), n, rng)
    return [frame.to_ll(x, y) for x, y in xy]


def match_route_set(cps, tol=25.0):
    """点集匹配：线路节点集合是否覆盖了全部 cps（不看顺序）。

    上游给的 cps 有时只有 4 个打卡点（少了中途转弯点），严格按顺序匹配会全军覆没，
    但「这四个点都在 R7 这条环线上」这个事实足够我们选对路——跑动顺序不影响
    cp_hit，B 只校验每个打卡点的最近距离。
    """
    out = []
    for k in sorted(ROUTES):
        nodes = [NODES[n] for n in ROUTES[k]]
        if all(min(hav(c, nd) for nd in nodes) <= tol for c in cps):
            out.append(k)
    return out


def points_for(cps, total_m, total_s, n_points=None, rng=None, tol=60.0):
    """按 cps 认线路并生成轨迹点。返回 ([(lat,lng)...], 线路号)；认不出返回 (None, None)。

    三轮：① 严格顺序匹配 ② 点集覆盖匹配 ③ 都不中就让调用方走通用折线。
    """
    rng = rng or random.Random()
    cands = match_route(cps, tol) or match_route_set(cps)
    if not cands:
        return None, None
    route = rng.choice(cands)
    n = int(n_points) if n_points else max(60, int(round(float(total_s) * 0.7)))
    xy, frame = build_xy(route, float(total_m), n, rng)
    return [frame.to_ll(x, y) for x, y in xy], route


def stats_of(route, ll, total_m, total_s):
    steps = [hav(ll[i - 1], ll[i]) for i in range(1, len(ll))]
    real = sum(steps)
    hits = {k: min(hav(NODES[k], p) for p in ll) for k in ROUTES[route]}
    order = []
    cursor = 0
    for k in ROUTES[route]:
        idx = None
        for i in range(cursor, len(ll)):
            if hav(NODES[k], ll[i]) <= 20.0:
                idx = i
                break
        if idx is None:
            idx = min(range(len(ll)), key=lambda i: hav(NODES[k], ll[i]))
            order.append((k, idx, round(hav(NODES[k], ll[idx]), 2), False))
        else:
            order.append((k, idx, round(hav(NODES[k], ll[idx]), 2), True))
            cursor = idx
    mono = all(o[3] for o in order)
    return {
        "n_points": len(ll), "real_m": round(real, 1), "declared_m": total_m,
        "err_pct": round((real - total_m) / total_m * 100, 3),
        "pace_min_km": round(total_s / (total_m / 1000.0) / 60, 2),
        "step_min_m": round(min(steps), 2), "step_max_m": round(max(steps), 2),
        "cp_hit_m": {k: round(v, 2) for k, v in hits.items()},
        "cp_order_ok": mono, "cp_seq": order,
    }


def _fit(pts_xy, W, H, pad=44):
    xs = [p[0] for p in pts_xy]
    ys = [p[1] for p in pts_xy]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    s = min((W - 2 * pad) / max(1e-6, maxx - minx), (H - 2 * pad) / max(1e-6, maxy - miny))
    cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0

    def px(p):
        return (W / 2 + (p[0] - cx) * s, H / 2 - (p[1] - cy) * s)
    return px, s


def draw_preview(out_png, total_m=2150.0, total_s=600.0, seed=0):
    """11 条线路逐条放大 + 总览：直接和手绘图对照。"""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 19)
        big = ImageFont.truetype("arial.ttf", 24)
        tiny = ImageFont.truetype("arial.ttf", 16)
    except Exception:  # noqa: BLE001
        font = big = tiny = ImageFont.load_default()

    frame = Frame(sum(v[0] for v in NODES.values()) / len(NODES),
                  sum(v[1] for v in NODES.values()) / len(NODES))
    allp = {k: frame.to_xy(*v) for k, v in NODES.items()}
    W, H = 660, 560
    cols, rows = 4, 3
    sheet = Image.new("RGB", (W * cols, H * rows), (252, 252, 250))

    for i, route in enumerate(sorted(ROUTES)):
        gen = build_route(route, total_m, total_s, 0, seed)
        xy = [frame.to_xy(la, ln) for la, ln in gen["points"]]
        nodes_xy = [allp[k] for k in ROUTES[route]]
        px, s = _fit(xy + nodes_xy, W, H)
        cell = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(cell)
        # 骨架（倒角后的理想路线）灰细线
        d.line([px(q) for q in extend(fillet(nodes_xy, CORNER_R), total_m)], fill=(200, 200, 200), width=1)
        # 生成的点（含抖动/配速波动）
        d.line([px(q) for q in xy], fill=(40, 100, 190), width=1)
        for q in xy:
            a = px(q)
            d.point([a[0] - 1, a[1] - 1, a[0] + 1, a[1] + 1], fill=(40, 100, 190))
        for k in ROUTES[route]:
            q = px(allp[k])
            r = 6 if k == "A" else 5
            d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r],
                      fill=(255, 205, 60) if k == "A" else (255, 255, 255),
                      outline=(15, 15, 15), width=2)
            d.text((q[0] + 8, q[1] - 10), k, fill=(15, 15, 15), font=font)
        st = gen["stats"]
        d.text((12, 10), "R%d   %s" % (route, ">".join(ROUTES[route])), fill=(15, 15, 15), font=big)
        d.text((12, 44), "%.0fm  %d pts  cp<=%.1fm  %s" %
               (st["real_m"], st["n_points"], max(st["cp_hit_m"].values()), "order OK" if st["cp_order_ok"] else "order BAD"),
               fill=(90, 90, 90), font=tiny)
        sheet.paste(cell, ((i % cols) * W, (i // cols) * H))

    # 第 12 格：总览
    cell = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(cell)
    px, _ = _fit(list(allp.values()), W, H)
    palette = [(30, 90, 200), (200, 80, 40), (30, 150, 80), (150, 60, 170), (200, 150, 20),
               (60, 160, 180), (170, 60, 110), (90, 90, 90), (120, 150, 30), (40, 40, 140),
               (200, 100, 160)]
    for i, route in enumerate(sorted(ROUTES)):
        nodes_xy = [allp[k] for k in ROUTES[route]]
        path = extend(fillet(nodes_xy, CORNER_R), total_m)
        d.line([px(q) for q in path], fill=palette[i % len(palette)], width=2)
        d.text(px(path[1]), "R%d" % route, fill=palette[i % len(palette)], font=tiny)
    for k, q0 in allp.items():
        q = px(q0)
        r = 6 if k == "A" else 5
        d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r],
                  fill=(255, 205, 60) if k == "A" else (255, 255, 255), outline=(15, 15, 15), width=2)
        d.text((q[0] + 8, q[1] - 10), k, fill=(15, 15, 15), font=font)
    d.text((12, 10), "overview - all 11 routes", fill=(15, 15, 15), font=big)
    sheet.paste(cell, (3 * W, 2 * H))

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    sheet.save(out_png)
    return out_png


def draw_zoom(out_png, route=10, total_m=2150.0, total_s=600.0, seed=0,
              center="A", span=(210.0, 150.0)):
    """放大看细节：点间距、拐角弧度、侧向抖动。"""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 17)
        big = ImageFont.truetype("arial.ttf", 22)
    except Exception:  # noqa: BLE001
        font = big = ImageFont.load_default()

    frame = Frame(sum(v[0] for v in NODES.values()) / len(NODES),
                  sum(v[1] for v in NODES.values()) / len(NODES))
    allp = {k: frame.to_xy(*v) for k, v in NODES.items()}
    gen = build_route(route, total_m, total_s, 0, seed)
    xy = [frame.to_xy(la, ln) for la, ln in gen["points"]]
    c = allp[center]
    W, H = 1400, 900
    s = min((W - 120) / span[0], (H - 120) / span[1])

    def px(p):
        return (W / 2 + (p[0] - c[0]) * s, H / 2 - (p[1] - c[1]) * s)

    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    # 20m 网格
    gx = c[0] - (W / 2) / s
    gy = c[1] - (H / 2) / s
    x0 = math.floor(gx / 20) * 20
    while x0 < gx + W / s:
        a, b = px((x0, gy)), px((x0, gy + H / s))
        d.line([a, b], fill=(232, 232, 232), width=1)
        d.text((a[0] + 2, H - 20), "%d" % x0, fill=(160, 160, 160), font=font)
        x0 += 20
    y0 = math.floor(gy / 20) * 20
    while y0 < gy + H / s:
        a, b = px((gx, y0)), px((gx + W / s, y0))
        d.line([a, b], fill=(232, 232, 232), width=1)
        y0 += 20
    d.line([px(q) for q in xy], fill=(40, 100, 190), width=2)
    for i, q in enumerate(xy):
        a = px(q)
        d.ellipse([a[0] - 3, a[1] - 3, a[0] + 3, a[1] + 3], fill=(40, 100, 190))
    for k, q0 in allp.items():
        q = px(q0)
        r = 7 if k == "A" else 6
        d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r],
                  fill=(255, 205, 60) if k == "A" else (255, 255, 255), outline=(15, 15, 15), width=2)
        d.text((q[0] + 10, q[1] - 12), k, fill=(15, 15, 15), font=font)
    # 标几个步长
    for i in (30, 60, 90):
        if i + 1 < len(xy):
            a, b = px(xy[i]), px(xy[i + 1])
            d.line([a, b], fill=(220, 60, 60), width=2)
    title = "R%d zoom @%s   spacing avg %.1fm   (red = one step)" % (
        route, center, gen["stats"]["real_m"] / (gen["stats"]["n_points"] - 1))
    tw = d.textlength(title, font=big)
    d.rectangle([8, 8, 16 + tw, 44], fill=(255, 255, 255))
    d.text((14, 12), title, fill=(15, 15, 15), font=big)
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    img.save(out_png)
    return out_png


def main(argv=None):
    ap = argparse.ArgumentParser(description="手绘线路 -> 仿真跑步轨迹")
    ap.add_argument("--route", type=int, choices=sorted(ROUTES), default=1)
    ap.add_argument("--total-m", type=float, default=2150.0)
    ap.add_argument("--total-s", type=float, default=600.0)
    ap.add_argument("--points", type=int, default=0, help="默认 = round(total_s*0.7)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--all", action="store_true", help="11 条线路都生成统计")
    ap.add_argument("--preview", default="", help="11 条线路预览图输出路径")
    ap.add_argument("--zoom", default="", help="细节放大图输出路径")
    ap.add_argument("--center", default="A", help="放大图中心节点")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)

    if a.preview:
        print("preview ->", draw_preview(a.preview, a.total_m, a.total_s, a.seed))
        return 0
    if a.zoom:
        print("zoom ->", draw_zoom(a.zoom, a.route, a.total_m, a.total_s, a.seed, a.center))
        return 0
    if a.list:
        for k in sorted(ROUTES):
            print("%2d  %s" % (k, ">".join(ROUTES[k])))
        return 0
    if a.all:
        for k in sorted(ROUTES):
            r = build_route(k, a.total_m, a.total_s, a.points or 0, a.seed)
            s = r["stats"]
            print("R%-2d %-46s pts=%d real=%.0fm err=%+.2f%% step=%.1f~%.1fm pace=%.2f' "
                  "cp=%s order=%s"
                  % (k, ">".join(ROUTES[k]), s["n_points"], s["real_m"], s["err_pct"],
                     s["step_min_m"], s["step_max_m"], s["pace_min_km"],
                     s["cp_hit_m"], s["cp_order_ok"]))
        return 0

    r = build_route(a.route, a.total_m, a.total_s, a.points or 0, a.seed)
    s = r["stats"]
    print("route %d  %s" % (a.route, ">".join(r["nodes"])))
    print("points=%d  real=%.1fm  声明=%.0fm  err=%+.3f%%" % (s["n_points"], s["real_m"], s["declared_m"], s["err_pct"]))
    print("steps %.2f~%.2f m   pace %.2f min/km" % (s["step_min_m"], s["step_max_m"], s["pace_min_km"]))
    print("cp_hit_m", s["cp_hit_m"], "order_ok", s["cp_order_ok"])
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write("\r\n".join(r["lines"]))
        print("saved", a.out)
        print("first:", r["lines"][0])
        print("last :", r["lines"][-1])
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in r.items() if k != "lines"}, f, ensure_ascii=False, indent=2)
        print("json ->", a.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
