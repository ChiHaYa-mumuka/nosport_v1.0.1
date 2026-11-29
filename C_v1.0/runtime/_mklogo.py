# -*- coding: utf-8 -*-
"""重新抠 Nosport 徽标：颜色与 alpha 分开做，边缘干净不糊。

原图 1254×1254：黑底 + 白描边圆（r≈352..369）+ 蓝圆内部(0,92,188)。
旧版用「圆心(617,475)+硬圆 r358」切，正好切在白描边里 → 边缘一圈脏白。

现在：
  * 颜色：只取半径 ≤340 的圆盘（纯蓝 + 白色线条，不含白描边），圆外填主蓝，
    缩放到目标尺寸 —— 不会有黑白被混进来，也没有 LANCZOS 振铃亮边。
  * alpha：在目标尺寸上按比例解析生成圆（羽化 1.2px），绝对平滑。
"""
import math
import os

import numpy as np
from PIL import Image

SRC = (r"C:\Users\user\.dsh\attachments\v1\objects\66"
       r"\66d965387bf3620b91506dc193099910bd7de5c83c0c76afdc8121a7ceb7942e")
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")
CX, CY = 617.5, 475.0
BASE_BLUE = (0, 92, 188)
R_COLOR = 345.0      # 取色半径：白描边从 r≈352 起，这里留足余量
R_EDGE = 342.0       # 最终圆半径：落在纯蓝区（白描边内侧）
FEATHER = 1.2        # 目标尺寸上的羽化像素

_SRC = Image.open(SRC).convert("RGB")


def color_disc():
    """以圆心为中心、边长 2*R_COLOR 的方图，圆外一律填主蓝。"""
    r = int(math.ceil(R_COLOR))
    box = (int(round(CX - r)), int(round(CY - r)),
           int(round(CX + r)), int(round(CY + r)))
    sq = _SRC.crop(box)
    a = np.asarray(sq).astype(np.float32)
    h, w, _ = a.shape
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.hypot(xx + box[0] - CX, yy + box[1] - CY)
    fill = np.array(BASE_BLUE, dtype=np.float32)
    a[d > R_COLOR - 1.0] = fill
    return Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGB"), sq.size[0]


def build(size: int) -> Image.Image:
    disc, side = color_disc()
    rgb = disc.resize((size, size), Image.LANCZOS)
    scale = size / float(side)
    r_px = R_EDGE * scale * 0.955   # 留 4.5% 透明边距，圆不顶到画布边
    yy, xx = np.mgrid[0:size, 0:size]
    c = (size - 1) / 2.0
    d = np.hypot(xx - c, yy - c)
    alpha = np.clip((r_px - d) / FEATHER + 0.5, 0.0, 1.0) * 255.0
    arr = np.asarray(rgb).astype(np.uint8)
    out = np.dstack([arr, alpha.astype(np.uint8)])
    return Image.fromarray(out, "RGBA")


def rounded_bg(size: int, color=(10, 11, 13), radius_ratio=0.22) -> Image.Image:
    bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = bg.load()
    r = size * radius_ratio
    for y in range(size):
        for x in range(size):
            ex = min(x, size - 1 - x)
            ey = min(y, size - 1 - y)
            if ex < r and ey < r:
                if math.hypot(r - ex, r - ey) > r:
                    continue
            px[x, y] = (color[0], color[1], color[2], 255)
    return bg


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    mark = build(512)
    mark.save(os.path.join(OUT_DIR, "nosport_mark.png"), optimize=True)
    build(1024).save(os.path.join(OUT_DIR, "nosport_mark@1024.png"), optimize=True)

    # 图标：透明底 + 圆徽标（不加深色圆角底 —— 深色底在浅色任务栏/资源管理器里像"黑框"）
    ico_png = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    logo = build(int(256 * 0.94))
    off = (256 - logo.size[0]) // 2
    ico_png.alpha_composite(logo, (off, off))
    ico_png.save(os.path.join(OUT_DIR, "app_icon.png"))
    ico_png.save(os.path.join(OUT_DIR, "app_icon.ico"),
                 sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                        (64, 64), (128, 128), (256, 256)])

    for name in ("nosport_mark.png", "nosport_mark@1024.png",
                 "app_icon.png", "app_icon.ico"):
        print("%-24s %8d B" % (name, os.path.getsize(os.path.join(OUT_DIR, name))))

    # 边缘抽样：alpha 应从 255 平滑降到 0，颜色始终是蓝（不出现白/黑）
    size = 512
    scale = size / float(int(math.ceil(R_COLOR)) * 2)
    c = (size - 1) / 2.0
    for dsrc in (330, 340, 344, 346, 348, 350, 352):
        x = int(round(c + dsrc * scale))
        if 0 <= x < size:
            print("r=%3d -> %s" % (dsrc, mark.getpixel((x, int(c)))))


if __name__ == "__main__":
    main()
