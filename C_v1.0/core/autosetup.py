#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键识别（自用客户端）：点一下，把「开跑需要的东西」全认出来并存本地。

认什么（一次搞定，下次启动直接读 config.json，不用再认）：
  1. WMPF 插件版本号（运行中的 WeChatAppEx.exe）
  2. openid / userid / 学号 / 学校代码 / 区域码 —— 从小程序 storage + globalData 里捞
  3. 学校名 / 区域名 / 达标里程 —— 用 openid+userid 打一次 runtermRecord
  4. 手机品牌 + 型号 —— 小程序缓存的设备键优先；系统信息里是 PC 值（Windows/PC）就丢掉

调用前提：微信已开（能打开「思博特校园跑」小程序），9421 端口空闲。
识别过程本身不需要用户操作，只要按提示把小程序点开一次。
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from pathutil import artifacts_dir  # noqa: E402
import config  # noqa: E402
import fake_run as fr  # noqa: E402
import scene_catalog as SC  # noqa: E402
import prompts  # noqa: E402
from scene_gate import wait_for_connect  # noqa: E402
from wmpf_hook import Hooker  # noqa: E402

ART = artifacts_dir()
DEVICE_JS_PATH = ART / "js-device-info.js"

# Windows 微信返回的是电脑的值，这些一律不当作「手机品牌/型号」
_PC_HINTS = ("windows", "win32", "win64", "pc-", "-pc", "microsoft", "x64",
             "x86", "unknown", "other", "desktop", "macos", "linux")

# 键名 -> 我们想要的字段（用于从 storage/globalData 里挑设备信息）
_BRAND_KEYS = ("brand", "devicebrand", "manufacturer", "make", "phonebrand")
_MODEL_KEYS = ("model", "devicemodel", "phonemodel", "devicename", "phonename")


# --------------------------------------------------------------------------- #
# 设备品牌/型号：识别 + 过滤
# --------------------------------------------------------------------------- #
def looks_like_phone_brand(b: str) -> bool:
    b = (b or "").strip().lower()
    if not (2 <= len(b) <= 16):
        return False
    if any(h in b for h in _PC_HINTS):
        return False
    return bool(re.fullmatch(r"[a-z][a-z0-9._\-]*", b))


def looks_like_phone_model(m: str) -> bool:
    m = (m or "").strip()
    if not (2 <= len(m) <= 24):
        return False
    low = m.lower()
    if any(h in low for h in _PC_HINTS):
        return False
    if " " in m and len(m) > 14:          # "Windows 10 Pro 22H2" 这类长串
        return False
    if not re.search(r"\d", m):
        # 纯字母型号也接受，但得像个型号（如 PIXEL、NOVA）
        return bool(re.fullmatch(r"[A-Z][A-Z0-9]{2,}", m))
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 \-_()+.]{1,23}", m))


def _key_hit(key, keys) -> bool:
    """键名是否命中 keys：整串、最后一段、或带上常见前后缀的变体都算。"""
    lk = str(key).lower()
    if lk in keys:
        return True
    tail = lk.rsplit(".", 1)[-1]
    if tail in keys:
        return True
    return any(tail.startswith(k) or tail.endswith(k) for k in keys if len(k) >= 4)


def _norm_leaf(key) -> str:
    """取 hits 键的叶子名并抹掉非字母数字：openId / open_id / student_no 都能对上。"""
    leaf = str(key).rsplit(".", 1)[-1]
    return re.sub(r"[^a-z0-9]", "", leaf.lower())


def _scan_kv(root, keys, sink):
    """递归收集 root 里键名命中 keys 的字符串值，按出现顺序写入 sink。

    root 可能是「嵌套对象」，也可能是我们 js-account.js 风格的
    {"root.storage.xxx.yyy": "值"} 扁平字典——两种都要认，所以键名按
    「最后一段」匹配，同时也接受整串匹配。
    """
    seen = set()

    def hit(key) -> bool:
        return _key_hit(key, keys)

    def walk(o, depth=0):
        if o is None or depth > 5 or id(o) in seen:
            return
        if not isinstance(o, (dict, list)):
            return
        seen.add(id(o))
        it = o.items() if isinstance(o, dict) else enumerate(o)
        for k, v in it:
            if isinstance(v, (dict, list)):
                walk(v, depth + 1)
            elif isinstance(v, (str, int)) and str(v).strip():
                if hit(k):
                    sink.append(str(v).strip())

    walk(root)


def pick_device(probe: dict, fallback_brand: str, fallback_model: str) -> tuple:
    """从 probe（js-device-info.js 的返回）里挑出 (brand, model, 来源说明)。

    优先级：小程序 storage/globalData 里缓存的手机信息 > 系统信息（如果是手机值）
            > 现有配置 > 默认 vivo/V2353A
    """
    hits = (probe or {}).get("hits") or {}
    sysd = (probe or {}).get("sys") or {}

    brands, models = [], []
    _scan_kv(hits, set(_BRAND_KEYS), brands)
    _scan_kv(hits, set(_MODEL_KEYS), models)
    for k, v in (sysd or {}).items():
        if not str(v).strip():
            continue
        if _key_hit(k, set(_BRAND_KEYS)):
            brands.append(str(v).strip())
        elif _key_hit(k, set(_MODEL_KEYS)):
            models.append(str(v).strip())

    brand = next((b for b in brands if looks_like_phone_brand(b)), "")
    model = next((m for m in models if looks_like_phone_model(m)), "")
    src_parts = []
    if brand:
        src_parts.append("storage/系统信息")
    if model:
        src_parts.append("storage/系统信息")
    if not brand:
        brand = fallback_brand or "vivo"
    if not model:
        model = fallback_model or "V2353A"
    source = "识别" if src_parts else "沿用本地配置"
    # 型号统一大写首字母风格：v2353a -> V2353A（保留原有大小写规律）
    if model.islower() and re.search(r"\d", model):
        model = model.upper()
    return brand.strip().lower() or "vivo", model.strip(), source


# --------------------------------------------------------------------------- #
# 后端：用 openid+userid 拉一次记录，取学校名 / 达标里程
# --------------------------------------------------------------------------- #
def _deep_find(obj, names, depth=0):
    """在任意嵌套的响应里找第一个命中 names 的值（大小写不敏感）。"""
    if depth > 5 or obj is None:
        return None
    if isinstance(obj, dict):
        low = {str(k).lower(): k for k in obj}
        for n in names:
            if n.lower() in low:
                v = obj[low[n.lower()]]
                if v not in (None, "", []):
                    return v
        for v in obj.values():
            got = _deep_find(v, names, depth + 1)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = _deep_find(v, names, depth + 1)
            if got is not None:
                return got
    return None


def _probe_student(log=print) -> dict:
    """queryStudentInfo：只看学生档案，不看跑步状态。

    这是「学校码 / 学号」最稳的来源。getRunLine 在「上游存在未结束的跑步记录」
    时直接回 000012，新号第一次识别必然拿不到 schoolId，之前就卡在
    「缺少 schoolId、areaNo」——换这条接口补，不依赖跑步状态。
    """
    if not fr.OPENID:
        return {}
    try:
        d = json.loads(fr.post("/f/api/queryStudentInfo", {"openid": fr.OPENID},
                               timeout=15))
    except Exception as exc:  # noqa: BLE001
        log(f"[识别] 学生档案查询跳过（{type(exc).__name__}: {exc}）")
        return {}
    if str(d.get("retcode")) != "000000":
        return {}
    return {"schoolId": str(d.get("schoolId") or ""),
            "studentNo": str(d.get("studentNo") or ""),
            "schoolName": str(d.get("schoolName") or "")}


def _find_dangling(data: dict) -> dict:
    """上游最新一条还没结束的跑步记录（status=0 且没有 endTime）。

    上游按「最新一条记录」判定：它没结束，getRunLine / startRun 一律回
    000012「存在未结束的跑步记录，请先结束该次跑步！」，跟跑相关的功能全废。
    """
    lst = (data or {}).get("runList") or []
    if not lst:
        return {}
    first = lst[0]
    if str(first.get("status")) == "0" and not first.get("endTime"):
        return {"detailId": str(first.get("detailId") or ""),
                "startTime": str(first.get("startTime") or ""),
                "actualMileage": str(first.get("actualMileage") or "")}
    return {}


def probe_backend(log=print) -> dict:
    """拉 runtermRecord 补齐学校名/区域名/达标里程；失败只是少几条信息，不影响识别。"""
    out = {"school_name": "", "area_name": "", "mileage_target": None,
           "studentNo": "", "schoolId": "", "areaNo": "", "dangling": {}}
    stu = _probe_student(log=log)
    if not fr.OPENID or not fr.USERID:
        if stu.get("schoolId"):
            out["schoolId"] = stu["schoolId"]
            out["areaNo"] = stu["schoolId"] + "01"
        return out
    try:
        raw = fr.post("/f/api/runtermRecord",
                      {"openid": fr.OPENID, "userid": fr.USERID, "runType": "0"},
                      timeout=15)
        data = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        log(f"[识别] 后端查询跳过（{type(exc).__name__}: {exc}）")
        if stu.get("schoolId"):
            out["schoolId"] = stu["schoolId"]
            out["areaNo"] = stu["schoolId"] + "01"
        return out
    if str(data.get("retcode")) not in ("000000", "None"):
        log(f"[识别] 后端查询未成功: {str(raw)[:160]}")
        if stu.get("schoolId"):
            out["schoolId"] = stu["schoolId"]
            out["areaNo"] = stu["schoolId"] + "01"
        return out
    out["school_name"] = str(_deep_find(data, ["schoolName", "schoolname"]) or "")
    out["area_name"] = str(_deep_find(data, ["areaName", "areaname"]) or "")
    out["studentNo"] = str(_deep_find(data, ["studentNo", "studentno", "sno"]) or "")
    mt = _deep_find(data, ["mileageTarget", "mileagetarget", "targetMileage"])
    try:
        out["mileage_target"] = float(mt) if mt is not None else None
    except (TypeError, ValueError):
        out["mileage_target"] = None
    # getRunLine 的响应里带 schoolId（areaNo 允许留空，服务端会自己认）；
    # 拿到 schoolId 后用「schoolId+01」当 areaNo 试一次，成功才采用（单校区学校都是 01）。
    sid, ano = _probe_line(log=log)
    if not sid and stu.get("schoolId"):
        sid = stu["schoolId"]
    if sid:
        out["schoolId"] = sid
    if ano:
        out["areaNo"] = ano
    elif sid:
        # getRunLine 被挡住（典型：上游还有一单没结束 → 000012）时，区域码按
        # 「学校码+01」先填上（单校区学校都是这个规律，双校区回头可在高级里手改）。
        out["areaNo"] = sid + "01"
        log(f"[识别] 区域码按约定推成 {out['areaNo']}（学校码+01）")
    if not out["studentNo"] and stu.get("studentNo"):
        out["studentNo"] = stu["studentNo"]
    if not out["school_name"] and stu.get("schoolName"):
        out["school_name"] = stu["schoolName"]
    dang = _find_dangling(data)
    if dang:
        out["dangling"] = dang
        log("[识别] !! 上游还有一次跑步没结束：%s（%s，已跑 %s 公里）"
            % (dang.get("detailId"), dang.get("startTime"), dang.get("actualMileage")))
        log("[识别] !! 它会让「开始跑步」直接被上游拒（000012），"
            "请到手机小程序 跑步记录 → 最上面那条 → 点「强制停止」")
        try:
            import status_bus
            status_bus.set_stage("上游还有一次跑步没结束，先去手机小程序点「强制停止」",
                                 "不结束它，开跑会被上游拒绝（000012）", code="识别")
        except Exception:  # noqa: BLE001
            pass
    log(f"[识别] 后端: 学校={out['school_name'] or '-'} 区域={out['area_name'] or '-'} "
        f"达标里程={out['mileage_target'] or '-'} 学校码={out['schoolId'] or '-'} "
        f"区域码={out['areaNo'] or '-'} 学号={out['studentNo'] or '-'}")
    return out


def _probe_line(log=print) -> tuple:
    """getRunLine（areaNo 留空）→ (schoolId, areaNo)。失败返回 ("", "")。"""
    body = {"openid": fr.OPENID, "longitude": "121.203421", "latitude": "31.059100",
            "extendType": "0", "applyCount": "2", "areaNo": "",
            "mileage": "0", "swipeStatus": "0"}
    try:
        d = json.loads(fr.post("/f/api/getRunLine", body, timeout=15))
    except Exception as exc:  # noqa: BLE001
        log(f"[识别] 线路查询跳过（{type(exc).__name__}: {exc}）")
        return "", ""
    if str(d.get("retcode")) != "000000":
        return "", ""
    sid = str(d.get("schoolId") or "")
    if not sid:
        return "", ""
    cand = sid + "01"
    body2 = dict(body, areaNo=cand)
    try:
        d2 = json.loads(fr.post("/f/api/getRunLine", body2, timeout=15))
        if str(d2.get("retcode")) == "000000":
            return sid, cand
    except Exception:  # noqa: BLE001
        pass
    return sid, ""


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
# 等小程序回连的上限（秒）。以前直接吃 cfg["wait"]=180，小程序没回连时用户就干等
# 3 分钟；正常重新打开小程序 10~30s 就能连上，读账号探针还会提前结束等待。
CONNECT_WAIT_CAP = float(os.environ.get("C2_CONNECT_WAIT", "75"))


def _wait_miniapp(cfg, state, log=print, probe=None, version=None):
    """注入 hook + 等 9421 回连（带 scene 闸门）。返回 (是否连上, gate)。"""
    from client import STOP

    mode = cfg.get("scene_mode") or "any"
    window = float(cfg.get("scene_window") or 30.0)
    # 等回连的时间封顶：cfg["wait"] 默认 180，小程序没回连时用户要干等 3 分钟。
    wait = min(float(cfg.get("wait") or 180), CONNECT_WAIT_CAP)
    from wmpf_hook import resolve_version
    ver = version or resolve_version(cfg.get("version"))
    hooker = Hooker(int(ver), force_scene=False, cdp_filter=True, dump=False,
                    scene_mode=mode)
    # hook 已挂上：请使用者自己开一次小程序，让它重新走 OnLoadStart
    prompts.ask_open(log=log, wait=wait,
                     extra="入口：微信左侧边栏「小程序」图标 → 思博特运动")
    ok, gate = wait_for_connect(state, hooker, wait,
                                window=window, log=log, stop_flag=STOP, probe=probe)
    if not ok and not STOP.is_set():
        log("[识别] 超时：小程序没连上来")
        log("[识别] 入口：微信左侧边栏点「小程序」图标 → 点开「思博特运动」；"
            "或聊天列表搜索框里输入名字、点结果里的小程序（不要按回车，回车只会开搜一搜网页）")
        prompts.hide()
        for line in gate.report().splitlines():
            log(line)
    return ok and not STOP.is_set(), gate


def _stage(text, hint="", code="识别") -> None:
    """给界面底部那条状态条喂一句话（没有任何界面时安静跳过）。"""
    try:
        import status_bus
        status_bus.set_stage(text, hint, code=code)
    except Exception:  # noqa: BLE001
        pass


def collect(cfg: dict, log=print) -> dict:
    """执行一键识别，返回可直接写进 config 的字段字典（含 ok / warnings）。"""
    from client import Client, SharedState, STOP, ensure_cdp_server
    from wmpf_hook import detect_version

    STOP.clear()
    res = {"ok": False, "warnings": []}

    # 1) WMPF 版本
    from wmpf_hook import CONFIGS, KNOWN_GOOD
    try:
        version = int(detect_version())
    except Exception as exc:  # noqa: BLE001
        from wmpf_hook import resolve_version
        log(f"[识别] 版本探测失败（{exc}），用配置里的 {cfg.get('version')}")
        version = resolve_version(cfg.get("version"))
    res["version"] = version
    if version not in CONFIGS:
        res["warnings"].append(
            f"当前 WMPF 版本 {version} 没有校准过的偏移（现有 "
            + "、".join(str(k) for k in sorted(CONFIGS))
            + f"；实测可用的是 {KNOWN_GOOD}），注入可能让小程序崩溃")
    else:
        # 有偏移表才走得到这里；不写警告，只在日志里说明，避免弹窗里塞无意义的行
        log(f"[识别] WMPF {version} 已适配（偏移表里有这个版本，不需要额外处理）")
    log(f"[识别] WMPF 版本 = {version}")
    _stage("正在准备注入微信小程序", "WMPF %s" % version)

    # 2) 起 9421 + 等回连（不注入设备补丁，要读真实值）
    state = SharedState()
    try:
        # do_patch=True：小程序在 PC 环境下会弹「小程序环境异常，请使用正规的手机设备」
        # 并且拒绝进入首页 —— 那样 storage 里连登录态都不会写，永远认不出 openid。
        # 所以识别阶段也必须打设备补丁（PC 上也本来就捡不到手机型号，只能沿用配置）。
        ensure_cdp_server(state, int(cfg.get("port") or 9421),
                          float(cfg.get("settle", 0.5)),
                          cfg.get("brand") or "vivo", cfg.get("model") or "V2353A",
                          do_patch=True, heal=True)
    except RuntimeError as exc:
        log(f"[识别] !! {exc}")
        res["warnings"].append(str(exc))
        return res

    _stage("已注入，正在等小程序回连", "微信里把小程序停在首页，别关掉")
    c = Client(None)
    c.state = state

    ok, _gate = _wait_miniapp(
        cfg, state, log=log, version=version,
        probe=lambda: bool(state.session_ready.is_set()
                           and c.read_account(verbose=False)))
    if not ok:
        res["warnings"].append("小程序没连上，识别中断")
        return res

    # 2.5) 小程序自报环境异常时，heal 已经 reLaunch 过一次；这里再确认一下
    derr = getattr(state, "device_error", "") or ""
    if derr:
        log(f"[识别] 小程序环境检查没通过（{derr}）→ 已在窗口里重载过首页")
        _stage("小程序报环境异常，正在重载首页", "这一步会多等几秒，正常现象")


    # 3) 账号参数（键名大小写/下划线随便，统一抹掉非字母数字再比对）
    # heal 重载会换掉 CDP 连接，等一下新连接接手再读
    _stage("正在读小程序里的账号信息")
    hits = {}
    for attempt in range(3):
        c.state = state
        if not state.session_ready.is_set():
            state.wait_ready(15.0, log=log)
        if not state.session_ready.is_set():
            # heal 的 reLaunch 把连接断掉了、小程序也没自己接回来（有时会这样）。
            # 这时候再读必然是空的，请他重开一次小程序逼它重新回连。
            log("[识别] 连接没接回来")
            prompts.ask_open(log=log, wait=30.0,
                            extra="刚才那次连接断了，请把这个小程序关掉再打开一次")
            state.wait_ready(30.0, log=log)
        try:
            hits = c.read_account() or {}
        except Exception as exc:  # noqa: BLE001
            log(f"[识别] 读账号重试（{type(exc).__name__} {exc}）")
            hits = {}
        if hits:
            break
        time.sleep(1.0)
    if not hits and state.session_ready.is_set():
        # 连上了但没账号 = 这台电脑上的小程序没登录过。
        # 不代点：弹提示框，请用户自己在小程序里点一次「微信登录」。
        # 点完之后 openid/userid 才会写进 storage，程序再读。
        log("[识别] 缓存里没有账号 → 请用户手动点一次小程序里的「微信登录」")
        _stage("这台电脑上的小程序还没登录", "在微信小程序里点一次「微信登录」")
        try:
            from prompts import ask_login
            ask_login(log=log,
                      extra="点完再回来；程序会一直等，最多等 3 分钟")
        except Exception as exc:  # noqa: BLE001
            log(f"[识别] 提示框没弹出来（{type(exc).__name__} {exc}）")

        # 轮询等他点完（不再自动点，纯等）
        deadline = time.time() + 180
        while time.time() < deadline:
            try:
                hits = c.read_account(verbose=False) or {}
            except Exception:  # noqa: BLE001
                hits = {}
            if hits:
                log("[识别] 读到了：用户已经点过登录")
                break
            time.sleep(2.0)
        if not hits:
            log("[识别] 等了 3 分钟还没读到账号，先按未登录处理")
            _stage("没读到账号信息", "小程序里点「微信登录」后再点一次一键识别")
    prompts.hide()          # 读到（或放弃）就把"请打开小程序"那个框收走
    if not hits:
        if not state.session_ready.is_set():
            log("[识别] 没连上小程序（9421 上没有任何连接）")
            res["warnings"].append(
                "没连上小程序：在微信左侧边栏点「小程序」→ 点开「思博特校园跑」，"
                "停在首页，再点【一键识别】")
        else:
            # storage 只有 magic_number = 这台电脑上的小程序还没有登录态。
            # openid/userid 是「登录并注册之后」才写进缓存的，跟跑没跑过无关。
            log("[识别] 连上了，但小程序缓存里没有任何账号信息")
            res["warnings"].append("小程序还未注册过：请在手机端登录注册")
    mapping = {"openid": "openid", "userid": "userid", "studentNo": "studentno",
               "schoolId": "schoolid", "areaNo": "areano"}
    aliases = {"studentno": ("studentno", "sno", "stuno", "xh"),
               "schoolid": ("schoolid", "schoolcode", "xxdm", "xxid"),
               "areano": ("areano", "areacode", "qydm", "areaid"),
               "userid": ("userid", "uid", "user_id"),
               "openid": ("openid", "open_id")}
    got = {}
    for field, want in mapping.items():
        cand = []
        for key, val in hits.items():
            if not val:
                continue
            if _norm_leaf(key) not in aliases.get(want, (want,)):
                continue
            # 打分：层级越深越可信；来自 URL/query 串的（带 ?）降权
            score = str(key).count(".")
            if "?" in str(key):
                score -= 3
            if "globaldata" in str(key).lower() or "storage" in str(key).lower():
                score += 1
            cand.append((score, str(key), str(val)))
        if cand:
            cand.sort(key=lambda x: (-x[0], x[1]))
            got[field] = cand[0][2]
            if len(cand) > 1:
                log(f"[识别] {field} 多个候选，取 {cand[0][1]}（另有 "
                    + "、".join(c[1] for c in cand[1:3]) + "）")
    res.update(got)
    # 学号/学校码/区域码这三项后端（probe_backend）也能补，先不急着报缺，
    # 等第 5 步补完再统一判一次，免得明明补齐了还在弹窗里说「没识别到」。
    FROM_BACKEND = ("studentNo", "schoolId", "areaNo")
    for f in mapping:
        if f not in got and f not in FROM_BACKEND:
            res["warnings"].append(f"{f} 没识别到，请到「高级」里手填")
    # 学校名（storage 里常有）
    for key, val in hits.items():
        leaf = key.rsplit(".", 1)[-1].lower()
        if leaf.endswith("name") and "school" in leaf and val:
            res["school_name"] = str(val)
            break

    # 4) 设备品牌/型号
    #    打了补丁之后 wx.getSystemInfoSync 拿到的是我们自己伪造的值（vivo/V2353A），
    #    真值在 Windows 上本身就是 "microsoft / Windows 11 x64"，采不到手机型号。
    #    所以这里直接沿用本地配置，不再浪费一次 eval，也不产生误导性的 device_source。
    _stage("账号读到了，正在查学校/区域", "要连一次上游，可能等 1-3 秒")
    res["brand"] = cfg.get("brand") or "vivo"
    res["model"] = cfg.get("model") or "V2353A"
    res["device_source"] = "沿用本地配置（PC 上读不到手机型号）"
    log(f"[识别] 设备: 品牌={res['brand']} 型号={res['model']}（沿用本地配置）")

    # 5) 后端补学校名/达标里程（需要 openid+userid）
    fr.OPENID = res.get("openid") or cfg.get("openid") or ""
    fr.USERID = res.get("userid") or cfg.get("userid") or ""
    fr.BRAND = res["brand"]
    fr.MODEL = res["model"]
    fr.AREA_NO = res.get("areaNo") or cfg.get("areaNo") or fr.AREA_NO
    fr.SCHOOL_ID = res.get("schoolId") or cfg.get("schoolId") or fr.SCHOOL_ID
    extra = probe_backend(log=log)
    if extra.get("school_name"):
        res["school_name"] = extra["school_name"]
    if extra.get("area_name"):
        res["area_name"] = extra["area_name"]
    if extra.get("mileage_target") is not None:
        res["mileage_target"] = extra["mileage_target"]
    for k in ("studentNo", "schoolId", "areaNo"):
        if extra.get(k) and not res.get(k):
            res[k] = extra[k]

    res["auto_setup_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    res["ok"] = bool(res.get("openid") and res.get("userid"))
    # 最后统一判缺：本地缓存里已经有值、或者后端补上了，就不算「没识别到」
    _final = {}
    for f in ("openid", "userid", "studentNo", "schoolId", "areaNo"):
        _final[f] = res.get(f) or cfg.get(f) or ""
    res["warnings"] = [w for w in res["warnings"]
                       if not any(str(w).startswith(f"{f} 没识别到") and _final.get(f)
                                  for f in _final)]
    for f in ("studentNo", "schoolId", "areaNo"):
        if not _final.get(f):
            _w = f"{f} 没识别到，请到「高级」里手填"
            if _w not in res["warnings"]:
                res["warnings"].append(_w)
    # 数据都取到了，请他把小程序关掉（别占着 9421 的连接）
    prompts.ask_close(log=log, why="账号信息已取到")
    return res


def apply_result(res: dict, log=print) -> dict:
    """把识别结果并进 config.json 并保存，返回保存后的配置。"""
    cfg = config.load_config()
    for key in ("version", "openid", "userid", "studentNo", "schoolId", "areaNo",
                "brand", "model", "device_source", "school_name", "area_name",
                "mileage_target", "auto_setup_at"):
        if key in res and res[key] not in (None, ""):
            cfg[key] = res[key]
    config.save_config(cfg)
    log(f"[识别] 已保存到 {config.config_path()}")
    try:
        import status_bus
        status_bus.set_stage("识别完成，账号信息已保存", "", code="识别")
        status_bus.clear_stage()
    except Exception:  # noqa: BLE001
        pass
    return cfg


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(
        description="一键识别：把开跑要用的账号/设备/学校信息认出来并写进 config.json")
    ap.add_argument("--no-save", action="store_true",
                    help="只识别、不写 config.json（先看看能认出什么）")
    a = ap.parse_args()

    cfg = config.load_config()
    res = collect(cfg)
    print("")
    print("---- 识别结果 ----")
    for k in ("ok", "version", "openid", "userid", "studentNo", "schoolId", "areaNo",
              "brand", "model", "device_source", "school_name", "area_name",
              "mileage_target", "auto_setup_at"):
        print(f"  {k:16s} = {res.get(k)}")
    for w in res.get("warnings") or []:
        print(f"  ! {w}")
    if not res.get("ok"):
        print("\n[识别] 未完成，缺: " + ", ".join(config.missing_keys(res) or ["（未知）"]))
        return 1
    if a.no_save:
        print("\n[识别] 成功（--no-save：未写入 config.json）")
        return 0
    merged = apply_result(res)
    print(f"\n[识别] 已写入 config.json：学号={merged.get('studentNo')} "
          f"学校={merged.get('schoolId')} 设备={merged.get('brand')}/{merged.get('model')} "
          f"于 {merged.get('auto_setup_at')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
