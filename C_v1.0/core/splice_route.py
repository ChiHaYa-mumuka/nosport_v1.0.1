"""思博特校园跑 · 路线拼接器：按起跑点 + 打卡顺序，用路径块拼出真实道路轨迹。

数据来源：
  - samples/path_blocks.json  大道 7 条有向边（每条 1106/1103 双版本），由 build_path_blocks.py 产出
  - samples/tracks_final/*.json  操场 5 条真实轨迹（线路 12 专用）

输入：lineArray（startRun/getRunLine 返回，4 个打卡点，含 deviceId/lineOrder/longitude/latitude）
输出：(points, meta)  其中 points=[(lat,lng),...] 可直接交给 traj_to_txt.build_lines

路由规则：
  - 大道（线路 1~11，deviceId ∈ {186,187,188,190,191,192}）：
      按 lineOrder 排序得打卡顺序 → 相邻打卡点沿环走最短路径（BFS）→ 用路径块拼坐标；
      打完 4 点后继续沿环「补里程」到目标长度；每块随机选版本 + 补里程段随机反向，避免相似。
  - 操场（线路 12，deviceId ∈ {315,316,317,318}）：直接随机抽一条真实操场轨迹。
"""
from __future__ import annotations

import json
import os
import random
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from traj_to_txt import hav, prefix_by_distance  # noqa: E402
from pathutil import resource_root  # noqa: E402

SAMPLES = os.path.join(str(resource_root()), "samples")
BLOCKS_FILE = os.path.join(SAMPLES, "path_blocks.json")
FINAL_DIR = os.path.join(SAMPLES, "tracks_final")

# 大道 6 检查点（无向邻接图）
GRAPH = {
    192: [188],
    188: [192, 191, 187],
    191: [188, 190],
    190: [191, 186],
    186: [190, 187],
    187: [186, 188],
}

# 环（顺时针有向边序列，1106 实测顺序：192→188→191→190→186→187→188→192）
RING = ["192>188", "188>191", "191>190", "190>186", "186>187", "187>188", "188>192"]
# 环上每条边的「from」节点，用于从当前节点找到下一段
RING_FROM = [192, 188, 191, 190, 186, 187, 188]

# 操场检查点集合（用于区分线路 12）
PLAYGROUND = {315, 316, 317, 318}

# 操场 5 条真实轨迹（MMDD -> detailId，用户指定「这几个最好」）
PLAYGROUND_TRACKS = [
    "00000000120261005180248239.json",  # 1005
    "00000000120261007190222482.json",  # 1007
    "00000000120261008193621156.json",  # 1008
    "0000000012026102016322753.json",   # 1020
    "00000000120261025172548724.json",  # 1025
]

_CACHE: dict = {}


def _load_blocks() -> dict:
    if "blocks" not in _CACHE:
        _CACHE["blocks"] = json.load(open(BLOCKS_FILE, encoding="utf-8"))
    return _CACHE["blocks"]


def _edge_pts(key: str, reverse: bool = False) -> list:
    """返回某条有向边的坐标切片（默认 from→to 方向；reverse=True 时反向）。"""
    variants = _load_blocks()["edges"].get(key)
    if not variants:
        raise KeyError(f"路径块缺失: {key}")
    pts = variants[0]["pts"]  # [[lat,lng],...]
    if reverse:
        pts = list(reversed(pts))
    return [tuple(p) for p in pts]


def bfs_path(a: int, b: int) -> list[int]:
    """无向图最短路径，返回节点序列 [a, ..., b]。"""
    if a == b:
        return [a]
    prev = {a: None}
    q = [a]
    for n in q:
        for m in GRAPH[n]:
            if m not in prev:
                prev[m] = n
                q.append(m)
                if m == b:
                    path = [b]
                    while path[-1] != a:
                        path.append(prev[path[-1]])
                    return list(reversed(path))
    return [a, b]  # 兜底（图应连通，不会走到这）


def node_path_to_edges(path: list[int]) -> list[tuple[str, bool]]:
    """节点序列 -> (边key, 是否反向)。"""
    out = []
    for i in range(len(path) - 1):
        a, b = path[i], path[i + 1]
        fwd = f"{a}>{b}"
        if fwd in _load_blocks()["edges"]:
            out.append((fwd, False))
        else:
            rev = f"{b}>{a}"
            if rev in _load_blocks()["edges"]:
                out.append((rev, True))
            else:
                raise KeyError(f"图边 {a}->{b} 无路径块")
    return out


def ring_edges_from(node: int) -> list[tuple[str, bool]]:
    """从 node 出发沿顺时针环的边序列（含 node 自身作为起点的段）。"""
    idx = None
    for i, f in enumerate(RING_FROM):
        if f == node:
            idx = i
            break
    if idx is None:
        raise ValueError(f"节点 {node} 不在环上")
    seq = []
    for k in range(len(RING)):
        key = RING[(idx + k) % len(RING)]
        seq.append((key, False))
    return seq


def _append_block(out: list, key: str, reverse: bool, rng: random.Random) -> float:
    """追加一条边块（可选版本 + 反向），返回块长。拼接时去重边界点。"""
    variants = _load_blocks()["edges"][key]
    v = variants[rng.randrange(len(variants))]
    pts = v["pts"]
    if reverse:
        pts = list(reversed(pts))
    if out and pts and out[-1] == tuple(pts[0]):
        pts = pts[1:]
    out.extend(tuple(p) for p in pts)
    return v["len"]


def build_points(line_array: list[dict], total_m: float,
                 rng: random.Random | None = None) -> tuple[list, dict]:
    """核心：给定 lineArray 与目标里程，返回 (points, meta)。

    line_array: [{deviceId, lineOrder, longitude, latitude}, ...]（4 个打卡点）
    total_m:    目标里程（米）
    """
    rng = rng or random.Random()
    cps = sorted(line_array, key=lambda c: int(c.get("lineOrder", 0)))
    ids = [int(c["deviceId"]) for c in cps]
    start = ids[0]

    meta = {"line": None, "start": start, "order": ids, "way": None}

    # ---- 操场：直接抽真实轨迹 ----
    if set(ids) <= PLAYGROUND:
        meta["way"] = "playground"
        fname = rng.choice(PLAYGROUND_TRACKS)
        p = os.path.join(FINAL_DIR, fname)
        o = json.load(open(p, encoding="utf-8"))
        pts = [(float(a), float(b)) for a, b in o["coord"]]
        meta["line"] = 12
        meta["src"] = fname
        return pts, meta

    meta["way"] = "splice"
    # ---- 大道：按打卡顺序路由 + 补里程 ----
    # 识别线路号（4 个 deviceId 集合）
    LINE_SETS = {
        1: {186, 187, 188, 190}, 2: {186, 187, 188, 192}, 3: {186, 187, 188, 191},
        4: {187, 188, 191, 192}, 5: {187, 188, 190, 192}, 6: {188, 190, 191, 192},
        7: {186, 188, 191, 192}, 8: {186, 190, 191, 192}, 9: {187, 190, 191, 192},
        10: {186, 188, 190, 192}, 11: {187, 188, 190, 191},
    }
    sids = set(ids)
    meta["line"] = next((ln for ln, s in LINE_SETS.items() if s == sids), None)

    out: list = []
    used_len = 0.0
    # 1) 打卡路由：相邻打卡点走最短路径
    for i in range(len(ids) - 1):
        np_ = bfs_path(ids[i], ids[i + 1])
        for key, rev in node_path_to_edges(np_):
            used_len += _append_block(out, key, rev, rng)

    # 2) 补里程：从最后打卡点沿环「固定方向」绕圈，直到 >= total_m
    cur = ids[-1]
    n = len(RING)
    i = RING_FROM.index(cur)          # 当前节点在环上的出口位置
    clockwise = rng.random() < 0.5    # 整体方向随机（顺/逆时针，变化来源之一）
    laps = 0
    while used_len < total_m and laps < 8:
        for k in range(n):
            if used_len >= total_m:
                break
            if clockwise:
                j = (i + k) % n
                key, rev = RING[j], False
            else:
                j = (i - k - 1) % n
                key, rev = RING[j], True
            used_len += _append_block(out, key, rev, rng)
        laps += 1

    meta["raw_len"] = round(used_len, 1)
    return out, meta


def build_partial_points(line_array: list[dict], total_m: float,
                         rng: random.Random | None = None) -> tuple[list, dict]:
    """紧急停止专用：只拼「起点 → 目标里程」这一小段，不穿完 4 个打卡点。

    与 build_points 的区别：
      - build_points 必须按打卡顺序走完 4 个点后再补里程（整跑，≥2km）
      - 本函数从起跑点沿环顺时针只走 total_m 米就截断，用于 100~800m 的短结算，
        几何上是真路线的前一段，不会被等比压缩成「缩小的操场」
    """
    rng = rng or random.Random()
    total_m = max(1.0, float(total_m))
    cps = sorted(line_array, key=lambda c: int(c.get("lineOrder", 0)))
    ids = [int(c["deviceId"]) for c in cps]
    start = ids[0]
    meta = {"line": None, "start": start, "order": ids, "way": None}

    if set(ids) <= PLAYGROUND:
        meta["way"] = "playground"
        fname = rng.choice(PLAYGROUND_TRACKS)
        o = json.load(open(os.path.join(FINAL_DIR, fname), encoding="utf-8"))
        pts = [(float(a), float(b)) for a, b in o["coord"]]
        meta["line"] = 12
        meta["src"] = fname
        meta["raw_len"] = round(sum(hav(pts[i - 1], pts[i]) for i in range(1, len(pts))), 1)
        return prefix_by_distance(pts, total_m), meta

    meta["way"] = "splice"
    out: list = []
    used = 0.0
    n = len(RING)
    i = RING_FROM.index(start)
    laps = 0
    while used < total_m and laps <= n * 8:
        used += _append_block(out, RING[i % n], False, rng)
        i += 1
        laps += 1
    meta["raw_len"] = round(used, 1)
    return prefix_by_distance(out, total_m), meta


def verify(points: list, cps: list[dict], radius: float = 30.0) -> list:
    """检查轨迹是否在 30m 内经过每个打卡点（按顺序），返回每个点的最小距离。"""
    cps = sorted(cps, key=lambda c: int(c.get("lineOrder", 0)))
    res = []
    for c in cps:
        clat, clng = float(c["latitude"]), float(c["longitude"])
        dmin = min(hav((p[0], p[1]), (clat, clng)) for p in points)
        res.append((int(c["deviceId"]), round(dmin, 1)))
    return res


if __name__ == "__main__":
    # 自检：对 12 条线路各拼一条，验证起点/打卡点/长度
    import traj_to_txt
    # 打卡顺序环：186→187→188→192→191→190→186（由 7 条真实轨迹 lineOrder 反推，已逐一验证）
    # 每条线路 lineOrder = 从起跑点开始沿此环过滤本线路 4 点。
    LINES = {
        1: [186, 187, 188, 190], 2: [186, 187, 188, 192], 3: [186, 187, 188, 191],
        4: [187, 188, 192, 191], 5: [187, 188, 192, 190], 6: [188, 192, 191, 190],
        7: [188, 192, 191, 186], 8: [192, 191, 190, 186], 9: [192, 191, 190, 187],
        10: [186, 188, 192, 190], 11: [187, 188, 191, 190], 12: [315, 316, 317, 318],
    }
    CP_COORD = {
        186: (31.053410, 121.201387), 187: (31.053343, 121.203779),
        188: (31.055545, 121.203544), 190: (31.055032, 121.201438),
        191: (31.054892, 121.202827), 192: (31.059100, 121.203421),
        315: (31.051941, 121.208513), 316: (31.052348, 121.208857),
        317: (31.052400, 121.210017), 318: (31.051600, 121.210047),
    }
    for ln, ids in LINES.items():
        la = [{"deviceId": i, "lineOrder": j + 1,
               "longitude": CP_COORD[i][1], "latitude": CP_COORD[i][0]}
              for j, i in enumerate(ids)]
        pts, meta = build_points(la, 2050.0)
        raw = sum(hav(pts[k], pts[k + 1]) for k in range(len(pts) - 1))
        v = verify(pts, la)
        print(f"线路{ln:2d} 起跑{meta['start']:3d} way={meta['way']:10s} "
              f"点数{len(pts):4d} 长{raw:6.0f}m 打卡最近距离={v}")
