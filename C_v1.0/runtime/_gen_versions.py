# -*- coding: utf-8 -*-
"""从上游 WMPFDebugger 的偏移表生成 core/wmpf_versions.py（53 个版本的 WMPF 偏移表）。

用法：
  python runtime/_gen_versions.py [WMPFDebugger目录]

来源：
  evi0s/WMPFDebugger 的 frida/config/win32/addresses.<ver>.json
  - 51 个旧版本是 legacy 六项数组 SceneOffsets = [s0,s1,s2,s3,s4,s5]
  - 2 个新版本（25710/25715）是 Keyed 结构 MiniAppConfigStructOffsets

换算规则（2026-11-25 从 53 个版本静态归纳，全部满足）：
  LaunchConfigOffsets = [s0, s1, s2]
  RemoteDebugConfigOffsets = [s3, s4]
  SceneOffset = s5
  s1 - s3 ∈ {48, 56, 64}（随版本单调变大），s5 ∈ {456, 488}
  WebSocketURLStringOffset / RemoteDebugModeOffset 上游绝大多数版本没给，
  不在这里猜；运行时由 hook.js 的 probeWsUrlField() 在 launch config 里自动找。
"""
from __future__ import annotations

import glob
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "core" / "wmpf_versions.py"
DEFAULT_SRC = os.path.expandvars(r"%LOCALAPPDATA%\Temp\wmpfd\frida\config\win32")

HEADER = '''# -*- coding: utf-8 -*-
"""WMPF（微信小程序框架 flue.dll）各版本偏移表 —— 由 runtime/_gen_versions.py 生成，别手改。

数据来源：evi0s/WMPFDebugger 的 frida/config/win32/addresses.<ver>.json（__N__ 个版本），
换算是纯静态的，见生成脚本头部说明。

结构：
  VERSIONS[ver] = {
      "LoadStartHookOffset": int, "CDPFilterHookOffset": int, "CastToJsonHookOffset": int|None,
      "MiniAppConfigStructOffsets": {...},
  }

CastToJsonHookOffset 只有 __NCAST__ 个版本知道（上游只在最新两个版本给了），
其余版本为 None —— hook.js 会自动退回 Interceptor.attach 的旧式 CDP 过滤。
WebSocketURLStringOffset / RemoteDebugModeOffset 上游几乎都没给，
运行时由 hook.js 的 probeWsUrlField() 在现场内存里自己找（见该函数注释）。
"""

VERSIONS: dict[int, dict] = {
'''

FOOTER = '''}


def get(version: int) -> dict | None:
    """取某版本的偏移配置（深拷贝，调用方可随意改）。"""
    import copy
    cfg = VERSIONS.get(int(version))
    return copy.deepcopy(cfg) if cfg else None


def versions() -> list[int]:
    """所有已知版本号（升序）。"""
    return sorted(VERSIONS)
'''


def hexof(v) -> str:
    """int 或 "0x..." 字符串 -> "0x2F4D760"；None -> "None"。"""
    if not v:
        return "None"
    if isinstance(v, str):
        return "0x%X" % int(v, 16) if v.lower().startswith("0x") else "0x%X" % int(v)
    return "0x%X" % int(v)


def main() -> int:
    src = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SRC
    paths = sorted(glob.glob(os.path.join(src, "addresses.*.json")))
    if not paths:
        print(f"!! 找不到偏移表：{src}")
        return 1

    rows: list[tuple[int, dict]] = []
    n_keyed = 0
    for p in paths:
        ver = int(os.path.basename(p).split(".")[1])
        d = json.load(open(p, encoding="utf-8"))
        so = d.get("SceneOffsets")
        kd = d.get("MiniAppConfigStructOffsets")
        cdp = d.get("CDPFilterHookOffset")
        cast = d.get("CastToJsonHookOffset")
        meta = {"LoadStartHookOffset": d["LoadStartHookOffset"],
                "CDPFilterHookOffset": cdp,
                "CastToJsonHookOffset": cast}
        if so:
            s0, s1, s2, s3, s4, s5 = [int(x) for x in so]
            meta["MiniAppConfigStructOffsets"] = {
                "LaunchConfigOffsets": [s0, s1, s2],
                "RemoteDebugConfigOffsets": [s3, s4],
                "SceneOffset": s5,
            }
        elif kd:
            n_keyed += 1
            meta["MiniAppConfigStructOffsets"] = {
                "LaunchConfigOffsets": [int(x) for x in kd["LaunchConfigOffsets"]],
                "RemoteDebugConfigOffsets": [int(x) for x in kd["RemoteDebugConfigOffsets"]],
                "SceneOffset": int(kd["SceneOffset"]),
            }
            # 上游 keyed 版有 ws url / debug mode，一并保留
            for k in ("WebSocketURLStringOffset", "RemoteDebugModeOffset"):
                if k in kd:
                    meta["MiniAppConfigStructOffsets"][k] = int(kd[k])
        else:
            print(f"!! {ver} 既没有 SceneOffsets 也没有 MiniAppConfigStructOffsets，跳过")
            continue
        rows.append((ver, meta))

    rows.sort()
    cast_known = sum(1 for _, m in rows if m.get("CastToJsonHookOffset"))
    out = [HEADER.replace("__N__", str(len(rows))).replace("__NCAST__", str(cast_known))]
    for ver, m in rows:
        out.append(f"    {ver}: {{\n")
        out.append('        "LoadStartHookOffset": %s,\n' % hexof(m["LoadStartHookOffset"]))
        out.append('        "CDPFilterHookOffset": %s,\n' % hexof(m["CDPFilterHookOffset"]))
        out.append('        "CastToJsonHookOffset": %s,\n' % hexof(m["CastToJsonHookOffset"]))
        out.append('        "MiniAppConfigStructOffsets": {\n')
        so = m["MiniAppConfigStructOffsets"]
        out.append(f'            "LaunchConfigOffsets": {so["LaunchConfigOffsets"]},\n')
        out.append(f'            "RemoteDebugConfigOffsets": {so["RemoteDebugConfigOffsets"]},\n')
        out.append(f'            "SceneOffset": {so["SceneOffset"]},\n')
        if "WebSocketURLStringOffset" in so:
            out.append(f'            "WebSocketURLStringOffset": {so["WebSocketURLStringOffset"]},\n')
        if "RemoteDebugModeOffset" in so:
            out.append(f'            "RemoteDebugModeOffset": {so["RemoteDebugModeOffset"]},\n')
        out.append("        },\n")
        out.append("    },\n")
    out.append(FOOTER)

    OUT.write_text("".join(out), encoding="utf-8", newline="\n")
    print(f"写入 {OUT}：{len(rows)} 个版本（keyed {n_keyed}、有 CastToJson {cast_known}）")
    print(f"版本范围 {rows[0][0]} .. {rows[-1][0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
