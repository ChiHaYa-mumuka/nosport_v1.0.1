"""真实轨迹 -> 上传 txt（可被 fake_run.py 复用）。

支持两种输入：
  - samples/traj_<detailId>.json   服务端原始返回（含 trailList）
  - samples/tracks_good/<id>.json  精选轨迹（含 coord: [[lat,lon],...]）

txt 每行: numid,longitude,latitude,flag,runmeters,datetime
  flag: 4=起点 1=途中 3=终点
"""
import json
import math
import os
import random
import sys
from datetime import datetime, timedelta

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001  GUI 里 stdout 被重定向成队列 writer，没有 reconfigure
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pathutil import resource_root  # noqa: E402

# 打包态走 sys._MEIPASS，开发态走项目根；轨迹池统一放 <root>/samples 下
SAMPLES = os.path.join(str(resource_root()), "samples")
GOOD_DIR = os.path.join(SAMPLES, "tracks_good")


def hav(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def load_points(path):
    o = json.load(open(path, encoding="utf-8"))
    if "coord" in o:
        return [(float(a), float(b)) for a, b in o["coord"]]
    return [(float(p["latitude"]), float(p["longitude"])) for p in o["trailList"]]


def prefix_by_distance(points, max_m):
    """沿轨迹走 max_m 米，返回这一段点（含按比例插值的收尾点）。

    紧急停止只跑一小段（100~800m）时用：直接截真轨迹的前一段，
    比把整条 2.5km 轨迹等比压缩更像「跑了会儿就走人」。
    """
    if not points:
        return []
    max_m = max(1.0, float(max_m))
    out = [points[0]]
    acc = 0.0
    for i in range(1, len(points)):
        seg = hav(points[i - 1], points[i])
        if acc + seg >= max_m:
            need = (max_m - acc) / seg if seg > 0 else 0.0
            need = min(1.0, max(0.0, need))
            lat = points[i - 1][0] + (points[i][0] - points[i - 1][0]) * need
            lon = points[i - 1][1] + (points[i][1] - points[i - 1][1]) * need
            out.append((lat, lon))
            acc = max_m
            break
        out.append(points[i])
        acc += seg
    return out


def build_lines(points, total_m, total_s, start_dt=None):
    """按目标里程/总时长铺时间轴，返回 txt 行。"""
    points = list(points or [])
    if len(points) < 2:
        return []
    total_m = max(1.0, float(total_m))
    total_s = max(1.0, float(total_s))
    cum = [0.0]
    for i in range(1, len(points)):
        cum.append(cum[-1] + hav(points[i - 1], points[i]))
    raw_total = cum[-1]
    if raw_total <= 0.01:
        # 所有点重合（起点抖动了 0 米的极端情况）：按点序号均分里程，避免除零
        cum = [total_m * i / (len(points) - 1) for i in range(len(points))]
    else:
        k = total_m / raw_total
        cum = [c * k for c in cum]
    start_dt = start_dt or datetime.now().replace(microsecond=0) - timedelta(seconds=int(total_s))
    lines = []
    for i, (lat, lon) in enumerate(points):
        flag = 4 if i == 0 else (3 if i == len(points) - 1 else 1)
        t = start_dt + timedelta(seconds=total_s * (cum[i] / total_m))
        lines.append("%d,%.7f,%.7f,%d,%d,%s" % (
            i, lon, lat, flag, int(round(cum[i])), t.strftime("%Y/%m/%d %H:%M:%S")))
    return lines


def list_good(good_dir=GOOD_DIR):
    if not os.path.isdir(good_dir):
        return []
    return sorted(f for f in os.listdir(good_dir) if f.endswith(".json") and f != "manifest.json")


EXT_DIR = os.path.join(SAMPLES, "tracks_extended")
FINAL_DIR = os.path.join(SAMPLES, "tracks_final")


def build_pool(good_dir=GOOD_DIR, ext_dir=EXT_DIR, final_dir=FINAL_DIR):
    """12 条池。优先用 tracks_final（已把短轨迹换成续跑版）；没有则按 good+extended 合并。"""
    if os.path.isdir(final_dir) and list_good(final_dir):
        return [os.path.join(final_dir, f) for f in list_good(final_dir)]
    pool = []
    for f in list_good(good_dir):
        ext = os.path.join(ext_dir, f)
        pool.append(ext if os.path.exists(ext) else os.path.join(good_dir, f))
    return pool


def pick_random(rng=None, good_dir=GOOD_DIR, ext_dir=EXT_DIR, final_dir=FINAL_DIR):
    pool = build_pool(good_dir, ext_dir, final_dir)
    if not pool:
        return None
    p = (rng or random).choice(pool)
    o = json.load(open(p, encoding="utf-8"))
    return {"detailId": o["detailId"], "date": o.get("date"),
            "points": load_points(p), "file": p,
            "pathLen": o.get("pathLen"), "extended": bool(o.get("extended"))}


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(GOOD_DIR, list_good()[0])
    pace = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
    dist = float(sys.argv[3]) if len(sys.argv) > 3 else 2050.0
    pts = load_points(src)
    dur = dist / (1000.0 / (pace * 60.0))
    lines = build_lines(pts, dist, dur)
    out = os.path.join("samples", "upload_" + os.path.basename(src).replace(".json", ".txt"))
    open(out, "w", encoding="utf-8", newline="").write("\r\n".join(lines))
    print("points %d  dist %.0fm  dur %.0fs (%.2f min/km)" % (len(lines), dist, dur, pace))
    print("first:", lines[0])
    print("last :", lines[-1])
    print("saved", out)
