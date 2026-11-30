#!/usr/bin/env python3
"""WMPF (WeChat mini-program runtime) CDP injector.

Hooks AppletIndexContainer::OnLoadStart inside flue.dll of every WeChatAppEx.exe
process, rewrites scene -> 1101, devtools WS url -> ws://localhost:<port> and
RemoteDebugMode -> 1, so that the applet opens a CDP connection we can talk to.

usage:
  python tools/wmpf_hook.py --version 26134 --dump --debug
  python tools/wmpf_hook.py --version 26134 --js rev/thirdparty/artifacts/js-globaldata-patch.js
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import pathlib
import re
import subprocess
import sys
import threading
import time

import frida

from procutil import run_hidden

# 强制 stdout/stderr 用 UTF-8，避免 GBK 控制台对二进制文本报 UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXE = "WeChatAppEx.exe"

# hook.js 实际发出的三种 scene 日志（历史版本格式变过，用正则兜住）：
#   [hook] scene raw=1007        —— 每次 OnLoadStart 必发，原始 scene（关键）
#   [hook] scene: 1007           —— 过了门槛、已改写成 1101
#   [hook] scene-blocked: 1000   —— 旧模板才有；新模板被挡时只发 raw、然后静默 return
_SCENE_RAW_RE = re.compile(r"scene raw=\s*(-?\d+)")
_SCENE_ALLOW_RE = re.compile(r"scene:\s*(-?\d+)")
_SCENE_BLOCKED_RE = re.compile(r"scene-blocked:\s*(-?\d+)")
BLOCK_GRACE = 0.5   # raw 之后这么久还没等到「scene: N」→ 判定被门槛挡掉

# tools/proto.py 与本脚本同目录
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pathutil import artifacts_dir  # noqa: E402
import proto  # noqa: E402

HOOK_SRC = artifacts_dir() / "hook.js"

CONFIGS: dict[int, dict] = {
    26134: {
        "LoadStartHookOffset": 0x2DEDC70,
        "CDPFilterHookOffset": 0x39D4E80,
        "CastToJsonHookOffset": 0xBB418E0,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1616, 8],
            "RemoteDebugConfigOffsets": [1544, 16],
            "SceneOffset": 480,
            # 2026-11-20 回退：648 是上游 WMPFDebugger 的原值，今早 09:0x 实测用它 CONNECTED 成功。
            # 656 = cfg+0x290 = 门禁读的 Q+0x1C0，仅供只读对照，不用于写入。
            "WebSocketURLStringOffset": 648,
            "WebSocketURLInRemoteDebug": 448,   # 只读对照用
            "RemoteDebugModeOffset": 748,
        },
    },
    # 26308（flue.dll 2.6.0.26308，239,063,080 字节；2026-11-26 由别人发来的 26308.zip 适配）。
    # 三个 hook 偏移由三种方法独立算出并互相印证：
    #   ① 字符串锚：AppletIndexContainer 相关日志串在 0x2e86700 起的函数里被 lea 引用，
    #      指令地址 - 函数头 = 0x2E（与 26134/26513 完全同形），函数长度 0x2C8 = 712B；
    #   ② 参考签名：26134/26513 的 CDPFilter 96 字节签名在 26308 唯一命中 0x3a8fd70，
    #      .pdata 精确命中函数头，长度 0x367B = 13,947B（与 26134 同长）；
    #   ③ 窗口投票（32B 窗口滑动）：三个函数各自得票数压倒性领先（13 / 529 / 10 票）。
    # 三个序言与 26134 逐字节相同 → 与 26134 同一份源码重编译。
    # 结构体偏移：OnLoadStart 前 0x1200 字节里 1616 命中 1 次、1544 命中 3 次，
    #   而 26506 的 1608/1536 命中 0 次 → 用 26134/26513 布局 [64,1616,8]/[1544,16]，不是 26506 那套。
    # 未做：本机没有 26308 实机环境（本机装的是 26513），所以只有静态证据。
    26308: {
        "LoadStartHookOffset": 0x2E86700,
        "CDPFilterHookOffset": 0x3A8FD70,
        "CastToJsonHookOffset": 0xBBFEAA0,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1616, 8],
            "RemoteDebugConfigOffsets": [1544, 16],
            "SceneOffset": 480,
            "WebSocketURLStringOffset": 648,
            "WebSocketURLInRemoteDebug": 448,
            "RemoteDebugModeOffset": 748,
        },
    },
    # 26506（flue.dll 2.6.0.26506，大版本跃迁：238MB → 258MB）。2026-11-25 补入。
    # 数据来源：rev/thirdparty/artifacts/addresses.26506.json —— 由"字符串锚 + .pdata 反查"
    #   自动算出，当时做过函数尺寸交叉验证（0x2E91CF0 712B / 0x3A93740 13,511B / 0xCA4F240 738B），
    #   但**没有实机 attach 验证过**（那台机器上 26506 一直没被启用）。
    # ⚠ 关键：结构体偏移是 26xxx-B 布局 [64,1608,8] / [1536,16]，与 26134/26513 的
    #   [64,1616,8] / [1544,16] 差 8 字节。历史上就是"抄了 26506 的布局去填 26513"导致
    #   0xC00000FF 崩了三天，所以这两个版本必须各写各的，绝不能互相套。
    #   没有 WebSocketURLInRemoteDebug 字段 —— hook.js 里是 `|| 448` 兜底，只用于日志对照。
    26506: {
        "LoadStartHookOffset": 0x2E91CF0,
        "CDPFilterHookOffset": 0x3A93740,
        "CastToJsonHookOffset": 0xCA4F240,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1608, 8],
            "RemoteDebugConfigOffsets": [1536, 16],
            "SceneOffset": 480,
            "WebSocketURLStringOffset": 648,
            "RemoteDebugModeOffset": 748,
        },
    },
    # 26513（flue.dll 2.6.0.26513；2026-11-20 20:18 微信把 26134 整个删掉、只留 26513 后成为唯一可用版本）：
    # 三个 hook 偏移：load_start / cdp_filter / cast_to_json 三处首字节都实测是真函数头
    #   （0x2F4D760 = 41 57 41 56 56 57 53 48 81 ec 90 01 00 00  push r15/r14/rsi/rdi/rbx + sub rsp,0x190）
    # 结构体偏移：2026-11-21 取 evi0s/WMPFDebugger PR #311 的 26513 条目，
    #   与 26134 同布局 [64,1616,8] / [1544,16]，且与本机 dll 静态核对一致
    #   （OnLoadStart 前 0x1200 字节里 0x650 命中 1 次、0x608 命中 3 次、0x648/0x600 各 0 次）。
    # ⚠ 历史坑：这里曾抄 26506 的 [64,1608,8] / [1536,16]，整体错 8 字节，
    #   表现是"偏移能装上，但一进小程序就 0xC00000FF"（a1+64 → +1608 读到错位指针，frida trampoline 崩）。
    #   改回 1616/1544 后请先用 cdp_filter=False 只挂 OnLoadStart 验证，再开 CDPFilter。
    26513: {
        "LoadStartHookOffset": 0x2F4D760,
        "CDPFilterHookOffset": 0x3B6A9C0,
        "CastToJsonHookOffset": 0xCB331E0,
        "MiniAppConfigStructOffsets": {
            "LaunchConfigOffsets": [64, 1616, 8],
            "RemoteDebugConfigOffsets": [1544, 16],
            "SceneOffset": 480,
            "WebSocketURLStringOffset": 648,
            "WebSocketURLInRemoteDebug": 448,
            "RemoteDebugModeOffset": 748,
        },
    },
}

# 本机实测可用、其余版本算偏移时的参照版本。
# 2026-11-21 更新：微信在 11-20 20:18 把 26134 整个删了，现在唯一在用的是 26513
# （偏移按 PR #311 修正为 [64,1616,8]/[1544,16]，已实测握手 + 取 code 成功）。
KNOWN_GOOD = 26513


# ---------------------------------------------------------------------------
# 历史版本偏移表：core/wmpf_versions.py 是用 runtime/_gen_versions.py 从上游
# evi0s/WMPFDebugger 的 addresses.<ver>.json 生成的（53 个版本，11581..25715）。
# 这里把它并进 CONFIGS —— 上面手写的两个版本优先（它们带实测过的 ws url / debug mode
# 字段），wmpf_versions 只补我们没手写过的版本。
# 注意：旧版本的 CastToJsonHookOffset 上游没给（None），hook.js 会自动退回
# Interceptor.attach 的旧式 CDP 过滤；WebSocketURLStringOffset / RemoteDebugModeOffset
# 也没有，运行时由 hook.js 的 probeWsUrlField() 现场探。
# ---------------------------------------------------------------------------
try:
    import wmpf_versions as _wv
except Exception as _e:  # noqa: BLE001
    _wv = None
    print(f"[wmpf] !! 读不到 wmpf_versions（历史版本偏移表）：{_e!r}")

if _wv:
    _added = 0
    for _v, _cfg in _wv.VERSIONS.items():
        if _v not in CONFIGS:
            CONFIGS[_v] = _cfg
            _added += 1


RADIUM_DIR = pathlib.Path(os.path.expandvars(
    r"%APPDATA%\Tencent\xwechat\xplugin\plugins\RadiumWMPF"))


def flue_dll_path(version: int) -> pathlib.Path:
    """某插件版本对应的 flue.dll 路径。"""
    return RADIUM_DIR / str(version) / "extracted" / "runtime" / "flue.dll"


def file_sha256(path: pathlib.Path, chunk: int = 1 << 20) -> str:
    """文件 SHA256（大文件分块读，flue.dll 约 230~260 MB）。失败返回空串。"""
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                h.update(b)
    except Exception:  # noqa: BLE001
        return ""
    return h.hexdigest()


def flue_dll_hash(version: int) -> str:
    """某插件版本 flue.dll 的 SHA256（小写十六进制）。"""
    return file_sha256(flue_dll_path(version))


def installed_versions() -> list[int]:
    """本机已下载的 WMPF 插件版本号（目录名 + 必须真带 flue.dll），升序。

    微信自动升级失败会留下「空壳目录」（只有 extracted/、没有 runtime/flue.dll），
    这种版本不算已安装，否则 detect_version 可能选中一个根本没有 dll 的版本号。
    """
    try:
        dirs = sorted(int(p.name) for p in RADIUM_DIR.iterdir()
                      if p.is_dir() and p.name.isdigit())
    except Exception:  # noqa: BLE001
        return []
    full = [v for v in dirs if flue_dll_path(v).exists()]
    return full or dirs


def running_version(pid: int | None = None) -> int | None:
    """从运行中的 WeChatAppEx.exe 命令行读出它加载的插件版本号。"""
    pids = [pid] if pid else browser_pids()
    if not pids:
        return None
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='WeChatAppEx.exe'\" | "
          "ForEach-Object { $_.CommandLine }")
    try:
        out = run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                         capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    for version in installed_versions():
        if f"RadiumWMPF\\{version}" in out:
            return version
    return None


def detect_version() -> int:
    """优先用正在运行的进程版本，其次用最新已安装且 CONFIGS 里有布局的版本。"""
    live = running_version()
    if live in CONFIGS:
        return live
    for version in reversed(installed_versions()):
        if version in CONFIGS:
            return version
    if live:
        return live
    return KNOWN_GOOD


def resolve_version(value=None) -> int:
    """把配置里的 version 解析成 int。

    config.json 的默认值是字符串 "auto"（= 每次启动按运行中的进程探测），
    直接 int("auto") 会抛 ValueError —— 所有调用点都走这里，别再写 int(cfg["version"])。
    """
    try:
        v = int(value)
        if v > 0:
            return v
    except (TypeError, ValueError):
        pass
    try:
        v = int(detect_version())
        if v > 0:
            return v
    except Exception:  # noqa: BLE001
        pass
    return int(KNOWN_GOOD)


def check_env(verbose: bool = True) -> dict:
    """自检：报告本机 flue.dll 版本能否被当前偏移表支持。

    返回 {"ok": bool, "version": int|None, "reason": str, "hints": [str, ...]}
    换机器（室友电脑）时先跑这个，能立刻知道是「直接用」还是「要重新算偏移」。
    """
    inst = installed_versions()
    live = running_version()
    version = detect_version()
    hints: list[str] = []
    ok = True

    if not inst:
        ok = False
        return {"ok": False, "version": None, "installed": inst, "running": live,
                "reason": "没找到 WMPF 插件目录（微信没装 / 从没打开过小程序）",
                "hints": ["先打开微信并打开一次任意小程序，让插件下载下来",
                          f"插件目录: {RADIUM_DIR}"]}

    if live is None:
        hints.append("当前没有运行中的小程序进程（微信没开小程序）；版本按已安装目录推断")

    if version in CONFIGS:
        supported = f"受支持（偏移表共 {len(CONFIGS)} 个版本）"
    else:
        ok = False
        supported = "不在偏移表里"
        hints.append(f"flue.dll {version} 没有偏移表 —— 微信升级了 WMPF 插件。"
                     f"参照 {KNOWN_GOOD} 把三个函数地址算出来（在仓库根目录执行）：")
        _ref = CONFIGS.get(KNOWN_GOOD) or {}
        for _k, _label in (("LoadStartHookOffset", "OnLoadStart"),
                           ("CDPFilterHookOffset", "CDPFilter"),
                           ("CastToJsonHookOffset", "CastToJson")):
            _v = _ref.get(_k)
            if _v:
                hints.append(f"python tools\\locate_fn.py --ref {KNOWN_GOOD} --tgt {version} "
                             f"--rva {_v:#x} --name {_label}")
        hints.append("把算出的偏移用 `python admin.py offsets set --wmpf <版本> --file x.json` 存到服务端，"
                     "客户端启动会自动热更；本地也可以直接写进 core/wmpf_versions.py")
        hints.append("兜底：微信设置里不自动更新，或回退到受支持的插件版本再打开小程序")

    if version in CONFIGS and not CONFIGS[version].get("CastToJsonHookOffset"):
        # 2026-11-25 补：历史版本（11581..25558）偏移表来自上游，带上了结构体三级链，
        # 但上游没给 CastToJson 地址 —— hook.js 会退回旧式 Interceptor.attach 过滤，
        # 取 code 通常仍可用；万一 CDP 回连不通，先只开 LoadStart 验证能读到账号。
        hints.append("这个版本是历史版本：结构体偏移齐全，但没有 CastToJson 地址，"
                     "CDP 过滤走旧式 attach；若取不到 code，先只验证「能读到学号」")

    if ok and live is None:
        hints.append("建议先开一次小程序，再重跑本检查（确认进程实际加载的版本）")

    if verbose:
        log(f"flue.dll 已安装: {inst}")
        log(f"flue.dll 运行中: {live}")
        log(f"本次使用版本  : {version}（{supported}）")
        if version in CONFIGS:
            c = CONFIGS[version]
            _cast = (f"CastToJson=0x{c['CastToJsonHookOffset']:X}"
                     if c.get("CastToJsonHookOffset") else "CastToJson=(旧式 attach，无地址)")
            log(f"  偏移 LoadStart=0x{c['LoadStartHookOffset']:X} "
                f"CDPFilter=0x{c['CDPFilterHookOffset']:X} {_cast}")
        log(f"  dll: {flue_dll_path(version)}")
        for h in hints:
            log(f"  -> {h}")

    return {"ok": ok, "version": version, "installed": inst, "running": live,
            "reason": supported, "hints": hints}


def log(*a):
    print("[wmpf]", *a, flush=True)


_PID_CACHE = {"ts": 0.0, "pids": []}
_PID_TTL = 3.0


def browser_pids(use_cache: bool = True) -> list[int]:
    """Only the WMPF browser process (no --type= flag) hosts OnLoadStart.

    结果缓存 3s：Hooker.scan() 每秒都会问一次，每次都起 powershell 太贵，
    而且 GUI（pythonw）下会不停闪黑框。use_cache=False 可强制刷新。
    """
    if use_cache and time.time() - _PID_CACHE["ts"] < _PID_TTL:
        return list(_PID_CACHE["pids"])
    pids = _browser_pids_now()
    _PID_CACHE.update({"ts": time.time(), "pids": list(pids)})
    return pids


def _browser_pids_now() -> list[int]:
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='WeChatAppEx.exe'\" | "
          "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
    try:
        out = run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                         capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        log(f"browser_pids failed: {exc}")
        return []
    pids = []
    alt = []   # 4.x 里宿主可能被显式标成 --type=browser，留作兜底
    for line in out.splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        pid, _, cmd = line.partition("|")
        if "--type=" in cmd:
            if "--type=browser" in cmd:
                try:
                    alt.append(int(pid))
                except ValueError:
                    pass
            continue
        try:
            pids.append(int(pid))
        except ValueError:
            pass
    return pids or alt


def merge_remote(mapping) -> int:
    """把服务端 /api/version 下发的 offsets 合并进 CONFIGS。

    微信升级 WMPF 后，只要在服务端 `python admin.py offsets set` 补一条，
    客户端下次启动就自动用上，不用发新版程序。

    只接受带齐三个 Hook 偏移的条目；返回值 = 实际新增/变更的版本个数。
    结构体偏移（MiniAppConfigStructOffsets）若服务端也给了就一并覆盖，
    没给就保留本地那份。
    """
    if not isinstance(mapping, dict):
        return 0
    need = ("LoadStartHookOffset", "CDPFilterHookOffset", "CastToJsonHookOffset")
    n = 0
    for k, v in mapping.items():
        try:
            ver = int(k)
        except (TypeError, ValueError):
            continue
        if not isinstance(v, dict) or not all(x in v for x in need):
            continue
        old = CONFIGS.get(ver)
        merged = dict(old) if old else {}
        merged.update(v)
        if merged != old:
            CONFIGS[ver] = merged
            n += 1
    return n


def build_hook(version: int, force_scene: bool = True, cdp_filter: bool = True,
               dump: bool = False, scene_mode: str | None = None,
               scene_whitelist=None, scene_blacklist=None) -> str:
    if version in CONFIGS:
        cfg = dict(CONFIGS[version])
    else:
        # 版本不认识：退回 KNOWN_GOOD（现役 26513）的布局，并大声提示（偏移大概会错，进程可能崩）
        fallback = KNOWN_GOOD if KNOWN_GOOD in CONFIGS else max(CONFIGS)
        log(f"!! build_hook: CONFIGS 里没有 flue.dll {version}，暂用 {fallback} 的偏移")
        log(f"!! 若小程序打不开/崩溃，说明偏移不匹配：先跑 "
            f"`python tools\\locate_fn.py --ref {fallback} --tgt {version}` 算新偏移再写进 CONFIGS")
        cfg = dict(CONFIGS[fallback])
    # 门禁只读观察点：它用 Interceptor.attach 改写了 OnLoadStart 里的机器码，
    # 而这段代码正是决定要不要拨 9421 的地方 —— 默认关掉，需要时 WMPF_GATE_PROBE=1 打开。
    cfg["GateProbe"] = os.getenv("WMPF_GATE_PROBE") == "1"
    cfg["Version"] = version  # hook.js getMainModule 靠 Version 区分 flue.dll(新) 与 WeChatAppEx.exe(旧)

    # scene 门槛：hook.js 读 SceneMode / SceneWhitelist / SceneBlacklist 自行判断，
    # 这里只负责把策略写进 config（force_scene 是旧参数，等价于 SceneMode="any"）。
    try:
        import scene_catalog
    except Exception:  # noqa: BLE001
        scene_catalog = None

    mode = scene_mode or ("any" if force_scene else "whitelist")
    cfg["SceneMode"] = mode
    cfg["SceneWhitelist"] = list(scene_whitelist if scene_whitelist is not None
                                else (scene_catalog.SCENE_OK if scene_catalog else []))
    cfg["SceneBlacklist"] = list(scene_blacklist if scene_blacklist is not None
                                else (sorted(scene_catalog.SCENE_BAD) if scene_catalog else []))
    # 额外放行的 scene：WMPF_ALLOW_SCENE="1000,1101"（把入口号从黑名单挪进白名单）
    _extra_allow = os.getenv("WMPF_ALLOW_SCENE", "")
    if _extra_allow:
        _add = [int(x) for x in _extra_allow.replace(",", " ").split()
                if x.strip().lstrip("-").isdigit()]
        cfg["SceneWhitelist"] = sorted(set(list(cfg["SceneWhitelist"]) + _add))
        cfg["SceneBlacklist"] = [s0 for s0 in cfg["SceneBlacklist"] if s0 not in _add]
    src = HOOK_SRC.read_text(encoding="utf-8")
    # force_scene：老版 hook.js 里 scene 是写死的白名单数组（数组外直接 return，连日志都不打），
    # config.SceneMode 在这版里根本没被读 —— 等于 force_scene 静默失效。
    # 这里直接把门槛拆掉：先打一次原始 scene，再无条件写 1101。
    if force_scene:
        _gate = ("    if (!sceneNumberArray.includes(miniappScenePtr.readInt())) {\n"
                 "        return;\n"
                 "    }\n")
        if _gate in src:
            src = src.replace(_gate,
                '    send("[hook] scene raw=" + miniappScenePtr.readInt() + " (gate off)");\n')
        else:
            log("!! force_scene: hook.js 里 scene 门槛锚点没找到，可能模板已改")

    if mode == "readonly":
        # 只读探针：只保留 hook.js:138 那行「scene raw=N」，把门槛后面的 1101 写入 / ws url 改写 /
        # RemoteDebugMode=1 全部跳过。用途：在「结构体偏移不可信」的版本（如 26513）上先验证
        # hook 偏移和指针链到底成不成立 —— 读得对就得到一个像样的入口号；偏移错就是访问违例崩，
        # Windows 会在 %LOCALAPPDATA%\CrashDumps 留 WeChatAppEx.exe.<pid>.dmp。
        _gate = ("    if (!sceneNumberArray.includes(miniappScenePtr.readInt())) {\n"
                 "        return;\n"
                 "    }\n")
        if _gate in src:
            src = src.replace(_gate,
                '    send("[hook] readonly: 不写 1101 / 不改 ws url");\n'
                '    return;\n')
        else:
            log("!! readonly: hook.js 里 scene 门槛锚点没找到，可能模板已改")

    anchor = "    const remoteDebugModePtr = remoteDebugConfigPtr\n"
    if anchor not in src:
        raise SystemExit("hook.js layout changed: anchor not found")

    extra = ""
    extra += ('    try { send("[hook] wsfield raw=" + hexdump((remoteDebugConfigPtr.add(structOffsets.WebSocketURLInRemoteDebug || 448)), {length: 32})'
              ' + " str=" + JSON.stringify((remoteDebugConfigPtr.add(structOffsets.WebSocketURLInRemoteDebug || 448)).readUtf8String())); }'
              ' catch (e) { send("[hook] wsfield read fail: " + e); }\n')

    if dump:
        extra += (
            '    try {\n'
            '        const _buf = miniappLaunchConfigPtr.readByteArray(2048);\n'
            '        const _u8 = new Uint8Array(_buf);\n'
            '        let _s = "", _st = -1;\n'
            '        for (let _i = 0; _i < _u8.length; _i++) {\n'
            '            const _c = _u8[_i];\n'
            '            if (_c >= 32 && _c < 127) { if (_st < 0) { _st = _i; _s = ""; } _s += String.fromCharCode(_c); }\n'
            '            else { if (_st >= 0 && _i - _st >= 4) { send("[dump] +0x" + _st.toString(16) + " " + _s); } _st = -1; }\n'
            '        }\n'
            '        send("[dump] scene@480 = " + miniappLaunchConfigPtr.add(480).readInt());\n'
            '    } catch (_e) { send("[dump] fail " + _e); }\n')
    src = src.replace(anchor, extra + anchor)

    if not cdp_filter:
        src = src.replace("    patchCDPFilter(mainModule.base, config);",
                          '    send("[hook] CDP filter patch DISABLED");')
    return src.replace("@@CONFIG@@", json.dumps(cfg))


class Hooker:
    """Attach hook.js into every WeChatAppEx.exe, keep retrying new pids."""

    def __init__(self, version: int, force_scene=True, cdp_filter=True, dump=False,
                 scene_mode: str | None = None, scene_whitelist=None,
                 scene_blacklist=None):
        self.version = version
        self.force_scene = force_scene
        self.scene_mode = scene_mode or ("any" if force_scene else "whitelist")
        self.scene_whitelist = scene_whitelist
        self.scene_blacklist = scene_blacklist
        self.hook_src = build_hook(version, force_scene, cdp_filter, dump,
                                   scene_mode=scene_mode,
                                   scene_whitelist=scene_whitelist,
                                   scene_blacklist=scene_blacklist)
        self.device = frida.get_local_device()
        self.sessions: dict[int, frida.core.Session] = {}
        self.scripts: dict[int, frida.core.Script] = {}
        self.failed: dict[int, float] = {}
        self.lock = threading.Lock()
        self.hook_fired = 0
        self._msg_n: dict[str, int] = {}
        # scene 观测：每次 OnLoadStart 都记一条，供 scene_gate 判断入口是否可用
        self.scene_events: list[tuple[float, int, int]] = []    # (ts, pid, scene) 原始上报
        self.allowed_events: list[tuple[float, int, int]] = []  # (ts, pid, scene) 已放行并改写 1101
        self.blocked_events: list[tuple[float, int, int]] = []  # (ts, pid, scene) 被门槛挡掉
        self.last_scene: int | None = None
        self._pending_raw: list[tuple[float, int, int]] = []      # 等「scene: N」的 raw
        self.on_scene = None  # 可选回调: fn(scene:int, pid:int, blocked:bool)

    def _on_message(self, pid: int, message: dict, data):
        if message.get("type") == "send":
            txt = message.get("payload")
            # scene 事件会被反复上报（每次 OnLoadStart 一条），全打出来会把日志刷爆：
            # 同类消息前 3 条 + 每 50 条打一条，其余静默（事件本身照旧记录）
            if isinstance(txt, str) and txt.startswith("[hook] scene"):
                key = "scene raw" if _SCENE_RAW_RE.search(txt) else "scene"
                n = self._msg_n.get(key, 0) + 1
                self._msg_n[key] = n
                if n <= 3 or n % 50 == 0:
                    print(f"[{pid}] {txt}" + (f"（第 {n} 次）" if n > 3 else ""), flush=True)
            else:
                print(f"[{pid}] {txt}", flush=True)
            if isinstance(txt, str):
                self._note_scene(pid, txt)
        elif message.get("type") == "error":
            print(f"[{pid}] ERROR {message.get('stack')}", flush=True)

    def _note_scene(self, pid: int, txt: str) -> None:
        """解析 hook.js 的 scene 三连：raw → 放行（scene: N）/ 静默 return（被挡）。

        注意：2026-11-21 之前这里只认 "[hook] scene(raw):" 前缀，而 hook.js 实际发的是
        "[hook] scene raw=1007"，两边对不上 → scene_events 永远是空的，scene_gate 也就
        永远判「没捕获 scene」。这里同时兼容新旧两种写法。
        """
        m = _SCENE_RAW_RE.search(txt)
        if m:
            scene = int(m.group(1))
            self.last_scene = scene
            self.scene_events.append((time.time(), pid, scene))
            self._pending_raw.append((time.time(), pid, scene))
            self.hook_fired += 1
            return
        m = _SCENE_BLOCKED_RE.search(txt)
        if m:
            scene = int(m.group(1))
            self.last_scene = scene
            self._pending_raw = [p for p in self._pending_raw
                                 if not (p[1] == pid and p[2] == scene)]
            self.blocked_events.append((time.time(), pid, scene))
            self._fire(scene, pid, True)
            return
        m = _SCENE_ALLOW_RE.search(txt)
        if m:
            scene = int(m.group(1))
            ts = time.time()
            for i in range(len(self._pending_raw) - 1, -1, -1):
                pts, ppid, psc = self._pending_raw[i]
                if psc == scene and ppid == pid and ts - pts <= 1.5:
                    self._pending_raw.pop(i)
                    break
            self.allowed_events.append((ts, pid, scene))
            self._fire(scene, pid, False)

    def _expire_pending(self) -> None:
        """raw 之后 BLOCK_GRACE 内没等到「scene: N」→ 这个入口被门槛挡掉了。"""
        if not self._pending_raw:
            return
        now = time.time()
        keep: list[tuple[float, int, int]] = []
        for ts, pid, scene in self._pending_raw:
            if now - ts < BLOCK_GRACE:
                keep.append((ts, pid, scene))
                continue
            self.blocked_events.append((ts, pid, scene))
            self._fire(scene, pid, True)
        self._pending_raw = keep

    def _fire(self, scene: int, pid: int, blocked: bool):
        cb = self.on_scene
        if cb is None:
            return
        try:
            cb(scene, pid, blocked)
        except Exception as exc:  # noqa: BLE001
            print(f"[hook] on_scene 回调异常: {type(exc).__name__} {exc}", flush=True)

    def _attach(self, pid: int, tries: int = 6):
        last = None
        for attempt in range(tries):
            try:
                session = self.device.attach(pid)
                script = session.create_script(self.hook_src)
                script.on("message", lambda m, d: self._on_message(pid, m, d))
                script.load()
                with self.lock:
                    self.sessions[pid] = session
                    self.scripts[pid] = script
                log(f"attached pid {pid} (attempt {attempt})")
                return
            except frida.ProcessNotFoundError:
                return
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(0.5)
        self.failed[pid] = time.time() + 3
        log(f"attach pid {pid} failed: {type(last).__name__} {last}")

    def scan(self):
        self._expire_pending()
        found = browser_pids()
        if not found:
            found = [p.pid for p in self.device.enumerate_processes() if p.name == EXE]
        pids = found
        now = time.time()
        with self.lock:
            alive = set(pids)
            for pid in list(self.sessions):
                if pid not in alive:
                    self.sessions.pop(pid, None)
                    self.scripts.pop(pid, None)
                    self.failed.pop(pid, None)
        for pid in sorted(pids, reverse=True):
            with self.lock:
                if pid in self.sessions:
                    continue
                if self.failed.get(pid, 0) > now:
                    continue
            self._attach(pid)
        return pids

    def close(self) -> None:
        """卸载本 Hooker 注入的所有脚本并断开 session。

        为什么必须有：frida 的 Interceptor.replace 是进程级的，同一个 WeChatAppEx
        在被注入第二条 hook.js 之前如果不先卸载第一条，patchCDPFilter 会抛
        "already replaced this function"，整条脚本在 main() 就结束 —— 表现是
        小程序再也不拨号 9421，客户端只能干等到超时（2026-11-30 11:15 那次
        停表卡死就是这么来的）。重复注入前一律先 close()。
        """
        with self.lock:
            scripts = list(self.scripts.items())
            sessions = list(self.sessions.items())
            self.scripts.clear()
            self.sessions.clear()
            self.failed.clear()
        for pid, script in scripts:
            try:
                script.unload()
                log(f"unload pid {pid}")
            except Exception as exc:  # noqa: BLE001
                log(f"unload pid {pid} 失败 {type(exc).__name__}: {exc}")
        for pid, sess in sessions:
            try:
                sess.detach()
            except Exception:  # noqa: BLE001
                pass


def _parse_varint(b: bytes, i: int):
    result = 0
    shift = 0
    while True:
        byte = b[i]
        i += 1
        result |= (byte & 0x7f) << shift
        if not (byte & 0x80):
            break
        shift += 7
    return result, i


def _parse_pb_fields(b: bytes):
    i = 0
    fields = {}
    while i < len(b):
        try:
            tag, i = _parse_varint(b, i)
        except IndexError:
            break
        field_no = tag >> 3
        wire = tag & 7
        if wire == 0:
            val, i = _parse_varint(b, i)
        elif wire == 2:
            length, i = _parse_varint(b, i)
            val = b[i:i + length]
            i += length
        elif wire == 5:
            val = b[i:i + 4]
            i += 4
        else:
            break
        fields[field_no] = val
    return fields


def _dump_debug_frame(b: bytes):
    import os
    import time
    import zlib
    os.makedirs(ROOT / "rev" / "frames", exist_ok=True)
    ts = int(time.time() * 1000)
    print(f"[frame] len={len(b)}", flush=True)
    with open(ROOT / "rev" / "frames" / f"raw_{ts}.bin", "wb") as f:
        f.write(b)
    fields = _parse_pb_fields(b)
    for no, val in fields.items():
        if isinstance(val, int):
            print(f"[frame]   field {no} varint={val}", flush=True)
        else:
            print(f"[frame]   field {no} bytes len={len(val)}", flush=True)
            if no == 3:
                try:
                    print(f"[frame]     str={val.decode('utf-8')!r}", flush=True)
                except Exception:  # noqa: BLE001
                    print(f"[frame]     str hex={val.hex()}", flush=True)
            elif no == 4:
                try:
                    dec = zlib.decompress(val)
                    with open(ROOT / "rev" / "frames" / f"dec_{ts}.bin", "wb") as f:
                        f.write(dec)
                    print(f"[frame]     zlib->{len(dec)}B saved rev/frames/dec_{ts}.bin", flush=True)
                    print(f"[frame]     zlib hex={dec.hex()}", flush=True)
                    inner = _parse_pb_fields(dec)
                    if inner:
                        for k, v in inner.items():
                            if isinstance(v, int):
                                print(f"[frame]       inner field {k} varint={v}", flush=True)
                            else:
                                print(f"[frame]       inner field {k} bytes len={len(v)} hex={v.hex()}", flush=True)
                                try:
                                    print(f"[frame]       inner field {k} text={v.decode('utf-8')!r}", flush=True)
                                except Exception:  # noqa: BLE001
                                    pass
                except Exception as e:  # noqa: BLE001
                    print(f"[frame]     zlib fail {type(e).__name__} {e}", flush=True)


class CdpInjector:
    def __init__(self, port: int, payloads: list[tuple[str, str]], hexdump: bool = False):
        self.port = port
        self.payloads = payloads
        self.hexdump = hexdump
        self.mid = 0
        self.seq = 0
        self.queue: asyncio.Queue = asyncio.Queue()
        self.conns: list = []

    async def handler(self, ws):
        ua = None
        try:
            req = ws.request_headers
            ua = req.get("User-Agent")
        except Exception:  # noqa: BLE001
            pass
        log(f"CDP client connected  proto={ws.subprotocol}  ua={ua}")
        self.conns.append(ws)
        try:
            await asyncio.wait_for(self.run_session(ws), timeout=600)
        except asyncio.TimeoutError:
            log("CDP session timeout")
        except Exception as exc:  # noqa: BLE001
            log(f"CDP session error: {type(exc).__name__} {exc}")
        finally:
            if ws in self.conns:
                self.conns.remove(ws)
            log("CDP client closed")

    async def call(self, ws, method: str, params: dict | None = None, timeout=15):
        self.mid += 1
        mid = self.mid
        self.seq += 1
        cdp = json.dumps({"id": mid, "method": method, "params": params or {}})
        frame = proto.wrap_cdp(op_id=mid, cdp_json=cdp, seq=self.seq)
        log(f"[cdp-send] id={mid} method={method} frame={len(frame)}B")
        await ws.send(frame)
        while True:
            msg = await asyncio.wait_for(self.queue.get(), timeout=timeout)
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    async def run_session(self, ws):
        async def reader():
            async for raw in ws:
                if isinstance(raw, (bytes, bytearray)):
                    raw_b = bytes(raw)
                    print(f"[raw] bytes len={len(raw_b)} hex={raw_b.hex()}", flush=True)
                    dm = proto.decode_debug_message(raw_b)
                    print(f"[dm] seq={dm['seq']} cat={dm['category']!r} "
                          f"comp={dm['compress_algo']} orig={dm['original_size']} "
                          f"data_len={len(dm['data'])}", flush=True)
                    if dm["category"] == "chromeDevtoolsResult":
                        cdr = proto.decode_chrome_devtools(dm["data"])
                        print(f"[cdp-res] op_id={cdr['op_id']} payload={cdr['payload'][:800]}",
                              flush=True)
                        try:
                            self.queue.put_nowait(json.loads(cdr["payload"]))
                        except Exception as e:  # noqa: BLE001
                            print(f"[cdp-res] payload json parse fail: {e}", flush=True)
                    elif dm["category"] == "chromeDevtools":
                        cdr = proto.decode_chrome_devtools(dm["data"])
                        print(f"[cdp-fwd] op_id={cdr['op_id']} payload={cdr['payload'][:800]}",
                              flush=True)
                    else:
                        if dm["data"]:
                            print(f"[dm]   inner hex={bytes(dm['data']).hex()}", flush=True)
                else:
                    print(f"[raw] text {raw!r}", flush=True)
                    try:
                        self.queue.put_nowait(json.loads(raw))
                    except Exception:  # noqa: BLE001
                        pass

        task = asyncio.create_task(reader())
        if self.hexdump:
            # 只收原始帧、不主动发 CDP 命令，观察小程序发的 WMPF protobuf 结构
            await asyncio.sleep(60)
            task.cancel()
            return
        await self.call(ws, "Runtime.enable")
        log("Runtime.enable ok")
        for name, code in self.payloads:
            res = await self.call(ws, "Runtime.evaluate", {
                "expression": code, "returnByValue": True, "awaitPromise": True,
            })
            val = json.dumps(res.get("result", {}).get("value"), ensure_ascii=False)
            log(f"[{name}] => {val[:2000]}")
        task.cancel()

    async def serve(self):
        import websockets
        async with websockets.serve(self.handler, ["127.0.0.1", "::1"], self.port,
                                    select_subprotocol=lambda c, s: (s[0] if s else None),
                                    max_size=None, ping_interval=None):
            log(f"CDP server listening on ws://127.0.0.1:{self.port} (v4+v6)")
            await asyncio.Future()


def load_js(path: str, brand: str, model: str) -> str:
    src = pathlib.Path(path).read_text(encoding="utf-8")
    return (src.replace("__BRAND__", json.dumps(brand))
               .replace("__MODEL__", json.dumps(model)))


def main_async(args):
    payloads: list[tuple[str, str]] = []
    for f in args.js:
        payloads.append((pathlib.Path(f).name, load_js(f, args.brand, args.model)))
    for e in args.eval:
        payloads.append(("eval", e))
    if not payloads:
        default = ROOT / "rev" / "thirdparty" / "artifacts" / "js-globaldata-patch.js"
        if default.exists():
            payloads.append((default.name, load_js(str(default), args.brand, args.model)))

    injector = CdpInjector(args.port, payloads, hexdump=args.hexdump)
    # frida 的同步调用和 asyncio(Proactor) 事件循环放在同一线程会互相破坏
    # (attach 立刻 TransportError: connection is closed)，所以服务端单独起一个线程。
    threading.Thread(target=lambda: asyncio.run(injector.serve()), daemon=True).start()

    hooker = Hooker(args.version, force_scene=not args.strict_scene,
                    cdp_filter=not args.no_cdp_filter, dump=args.dump)
    log(f"cpp_filter={'OFF' if args.no_cdp_filter else 'ON'}  force_scene={not args.strict_scene}  dump={args.dump}")

    deadline = time.time() + args.wait
    last_sig = None
    while time.time() < deadline:
        if injector.conns:
            break
        pids = hooker.scan()
        sig = (tuple(sorted(pids)), tuple(sorted(hooker.sessions)))
        if sig != last_sig:
            log(f"appex={sorted(pids)}  hooked={sorted(hooker.sessions)}")
            last_sig = sig
        time.sleep(0.4)

    time.sleep(args.keep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", type=int, default=None,
                    help="WMPF 插件版本号；省略则自动探测（进程里加载的那个 / 最新已安装）")
    ap.add_argument("--js", action="append", default=[])
    ap.add_argument("--eval", action="append", default=[])
    ap.add_argument("--brand", default="vivo")
    ap.add_argument("--model", default="V2353A")
    ap.add_argument("--port", type=int, default=9421)
    ap.add_argument("--wait", type=float, default=240.0)
    ap.add_argument("--keep", type=float, default=0.0)
    ap.add_argument("--strict-scene", action="store_true")
    ap.add_argument("--no-cdp-filter", action="store_true")
    ap.add_argument("--dump", action="store_true", help="dump launch config struct strings")
    ap.add_argument("--hexdump", action="store_true", help="raw-frame hexdump on 9421, no CDP commands sent")
    ap.add_argument("--debug", action="store_true", help="websockets debug logging")
    args = ap.parse_args()

    if args.version is None:
        args.version = detect_version()
        log(f"自动探测版本 = {args.version}（已安装 {installed_versions()}，"
            f"运行中 {running_version()}，CONFIGS 有 {sorted(CONFIGS)}）")
    if args.version not in CONFIGS:
        log(f"!! CONFIGS 里没有 {args.version} 的偏移，尝试用 "
            f"{KNOWN_GOOD} 的布局（先用 tools/locate_fn.py 算新偏移）")

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="[ws] %(levelname)s %(message)s",
    )
    if not args.debug:
        logging.getLogger("websockets").setLevel(logging.INFO)

    main_async(args)


if __name__ == "__main__":
    sys.exit(main())