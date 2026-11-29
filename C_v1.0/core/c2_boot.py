#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""c2_boot.py — 启动时序的「非界面」实现：版本策略 / 公告 / 登录态 / 更新包。

GUI（gui_boot.py）只负责画灰屏、弹窗、转圈；判断逻辑全在这里，
所以这一层可以脱离 Tk 直接单元测试（tests/boot_smoke.py 就是这么用的）。

四段时序（对应使用说明 §9）：
  1) 连接服务器  → GET /api/version（8 秒硬超时，超时交给界面弹「服务器未响应」）
  2) 版本策略    → none / soft / silent / force（force 没有下载地址自动降级 soft）
  3) 公告        → GET /api/notice（未登录拉公共公告，带 token 再拉一次拿学校定向 + acked）
  4) 校验登录    → GET /api/auth/me（8 天滑动续期由 client_v2.B 的 X-Refresh-Token 负责）

刻意不做的：不在这里偷偷注册账号。注册必须由用户点「登录/注册」并同意读缓存。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import requests

import c2_backend
import client_v2 as c2
import config

CLIENT_VER = c2.CLIENT_VER
BOOT_TIMEOUT = 8.0                     # 连接服务器 / 公告 / 登录态的单步超时（秒）
UPDATE_DIR = c2.STATE_DIR / "update"
UPDATE_PENDING = UPDATE_DIR / "pending.json"
APP_ROOT = Path(os.environ.get("C2_APP_ROOT") or Path(__file__).resolve().parent.parent)

# 邀请码：用户「没填就先随便填 123456」——这几个值一律当成没填（B 端同样处理）
INVITE_PLACEHOLDERS = {"", "123456", "0", "000000", "none", "null", "-"}


def _quiet(*_a, **_k):
    pass


def normalize_invite(code) -> str:
    """把占位值（123456 / 空）收敛成空串，其它去空格转大写。"""
    v = str(code or "").strip()
    if v.lower() in INVITE_PLACEHOLDERS:
        return ""
    return v.upper()


# --------------------------------------------------------------------------- #
# 0) 先探端口：B 没开的时候别让灰屏干等 8 秒（用户会以为"程序打不开"）
# --------------------------------------------------------------------------- #
def boot_base(cfg: dict | None = None) -> str:
    cfg = cfg or {}
    return str(cfg.get("base") or c2.DEFAULT_BASE).rstrip("/")


def probe_server(cfg: dict | None = None, timeout: float = 1.5) -> tuple[bool, str, int, str]:
    """(通不通, host, port, 原因)。只做 TCP 连接判定，不发 HTTP。"""
    base = boot_base(cfg)
    try:
        u = urlparse(base if "//" in base else "http://" + base)
        host = u.hostname or "127.0.0.1"
        port = int(u.port or (443 if u.scheme == "https" else 80))
    except Exception as e:  # noqa: BLE001
        return False, "-", 0, f"base 地址解析不出来（{base}）：{e}"
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True, host, port, ""
    except OSError as e:
        return False, host, port, str(e)


# --------------------------------------------------------------------------- #
# 1) 版本策略
# --------------------------------------------------------------------------- #
def ver_tuple(v) -> tuple:
    out = []
    for p in re.split(r"[.\-+]", str(v or "0")):
        out.append(int(p) if p.isdigit() else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def policy_of(info: dict | None, local_ver: str = CLIENT_VER) -> dict:
    """把 B 的 /api/version 回包翻译成界面动作。

    action:
      ok      → 直接进主界面
      soft    → 弹「有新版本」，可跳过（记 ver_skipped，同一版本不再弹）
      silent  → 后台下载，退出时装
      force   → 模态拦截，只有「退出程序 / 更新」
      offline → 服务器没给回包（界面自己决定要不要让用户离线进入）

    两个兜底（B 里也有，但 C 不能只信 B）：
      * force 但 download.url 为空  → 降级 soft（否则用户只能退出，等于锁死）
      * soft/silent 但没有下载地址 → 降级 none（提示了也装不了）
    """
    if not info:
        return {"action": "offline", "latest": "", "notes": [], "download": {},
                "min_supported": "", "maintenance": ""}
    latest = str(info.get("latest") or "")
    raw = str(info.get("policy") or "none").strip().lower()
    dl = info.get("download") or {}
    has_url = bool(str(dl.get("url") or "").strip())
    if raw not in ("none", "soft", "silent", "force"):
        raw = "none"
    downgraded = False
    if raw == "force" and not has_url:
        # 锁定用户但没给下载地址 = 死锁，降级成「提示一下、可以跳过」
        raw, downgraded = "soft", True
    if raw in ("soft", "silent") and not has_url and not downgraded:
        raw = "none"
    plan = {
        "action": raw,
        "latest": latest,
        "min_supported": str(info.get("min_supported") or ""),
        "notes": [str(x) for x in (info.get("notes") or [])],
        "download": dl,
        "downloadable": has_url,
        "downgraded_from_force": downgraded,
        "maintenance": str(info.get("maintenance") or ""),
        "released_at": info.get("released_at") or 0,
        "offsets": info.get("offsets") or {},
        "local": str(local_ver),
        "up_to_date": ver_tuple(local_ver) >= ver_tuple(latest) if latest else True,
    }
    return plan


# --------------------------------------------------------------------------- #
# 2) 公告
# --------------------------------------------------------------------------- #
def notices_split(items, acked) -> tuple[list, list]:
    """拆成（必须同意才能进 / 普通可关闭）。已 ack 的一律不再出现。"""
    acked_set = {str(x) for x in (acked or [])}
    blocking, normal = [], []
    for n in items or []:
        nid = str(n.get("id") or "")
        if not nid or nid in acked_set:
            continue
        if n.get("type") == "agreement" and n.get("require_ack"):
            blocking.append(n)
        else:
            normal.append(n)
    return blocking, normal


# --------------------------------------------------------------------------- #
# 3) B 的 HTTP（薄封装；界面线程里调这些必须放子线程）
# --------------------------------------------------------------------------- #
def backend(cfg: dict | None):
    return c2_backend.Backend(c2_backend.make_args(cfg or {}), log=_quiet)


def session_token() -> str:
    return str((c2.load_session() or {}).get("token") or "")


def fetch_version(cfg: dict | None, timeout: float = BOOT_TIMEOUT) -> dict:
    be = backend(cfg)
    return be.b.get("/api/version",
                    {"client": "win", "ver": CLIENT_VER,
                     "wmpf": os.environ.get("C2_WMPF", ""), "os_name": c2.CLIENT_OS},
                    timeout=timeout)


def fetch_notice(cfg: dict | None, timeout: float = BOOT_TIMEOUT) -> dict:
    """先按有无 token 拉一次；带 token 失败（过期/被停用）就退回公共公告。"""
    be = backend(cfg)
    params = {"client": "win", "ver": CLIENT_VER}
    if be.b.token:
        try:
            return be.b.get("/api/notice", params, timeout=timeout)
        except Exception:  # noqa: BLE001
            be.b.token = ""
    return be.b.get("/api/notice", params, timeout=timeout)


def fetch_me(cfg: dict | None, timeout: float = BOOT_TIMEOUT) -> dict:
    """读登录态。返回：
    {"__no_token__": True}          → 没登录过
    {"__error__": "TOKEN_EXPIRED"}  → token 过期（客户端要清掉重新登）
    {... account ...}               → 正常
    """
    be = backend(cfg)
    if not be.b.token:
        return {"__no_token__": True}
    try:
        return be.b.get("/api/auth/me", timeout=timeout)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", "") or type(e).__name__
        return {"__error__": str(code), "message": getattr(e, "message", str(e))}


def login(cfg: dict | None, brand: str = "", model: str = "",
          invite_code: str = "", timeout: float = 40) -> dict:
    """注册兼登录。老账号 B 会忽略 brand/model/invite_code，只续登录。"""
    be = backend(cfg)
    return be.login(brand=brand or None, model=model or None,
                    invite_code=normalize_invite(invite_code), timeout=timeout)


def ack_notices(cfg: dict | None, ids) -> dict:
    if not ids:
        return {"still_required": []}
    be = backend(cfg)
    if not be.b.token:
        return {"still_required": [], "local_only": True}
    return be.notice_ack([str(x) for x in ids])


def logout() -> None:
    c2.write_json(c2.SESSION_FILE, {"token": "", "base": c2.DEFAULT_BASE,
                                    "expires_at": 0, "account_id": ""})


def account_state(me: dict) -> tuple[str, dict]:
    """(state, account) → state ∈ anon | expired | pending | active | error"""
    if not me or me.get("__no_token__"):
        return "anon", {}
    if me.get("__error__"):
        code = str(me.get("__error__"))
        return ("expired" if code in ("TOKEN_EXPIRED", "AUTH_FAILED", "HTTP_401") else "error"), {}
    acc = me.get("account") or {}
    if not acc:
        return "error", {}
    if acc.get("status") == "banned":
        return "banned", acc
    pending = (acc.get("status") == "pending") or not acc.get("binding_confirmed")
    return ("pending" if pending else "active"), acc


# --------------------------------------------------------------------------- #
# 4) 更新包：下载 → 校验 → 解包暂存 → 退出时替换
# --------------------------------------------------------------------------- #
def sha256_file(path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def download_update(download: dict, on_progress=None, cancel=None,
                    timeout: float = 30) -> dict:
    """下载到 .client_v2/update/<版本>/pkg。返回 {ok,path,err}。

    on_progress(done, total) 每 256KB 调一次（界面用来画进度条）。
    cancel 是一个 threading.Event；置位就中止并删掉半截文件。
    """
    url = str((download or {}).get("url") or "").strip()
    if not url:
        return {"ok": False, "path": "", "err": "没有下载地址"}
    ver = str(download.get("ver") or download.get("version") or "")
    name = str(download.get("name") or "").strip()
    if not name:
        name = url.split("?")[0].rstrip("/").split("/")[-1] or "pkg.zip"
    dest_dir = UPDATE_DIR / (ver or "latest")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / re.sub(r"[^\w.\-]+", "_", name)
    tmp = dest.with_suffix(dest.suffix + ".part")
    total = int(download.get("size") or 0)
    got = 0
    try:
        with requests.get(url, stream=True, timeout=timeout) as r:
            r.raise_for_status()
            if not total:
                total = int(r.headers.get("Content-Length") or 0)
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if cancel is not None and cancel.is_set():
                        raise RuntimeError("已取消")
                    if not chunk:
                        continue
                    f.write(chunk)
                    got += len(chunk)
                    if on_progress and (got % (1 << 18) < (1 << 16)):
                        on_progress(got, total)
        if total and got != total:
            raise RuntimeError("大小不符（%d/%d）" % (got, total))
        want = str(download.get("sha256") or "").strip().lower()
        if want:
            got_sha = sha256_file(tmp)
            if got_sha != want:
                raise RuntimeError("sha256 不符（%s）" % got_sha[:12])
        os.replace(tmp, dest)
        if on_progress:
            on_progress(got, total or got)
        return {"ok": True, "path": str(dest), "err": "", "bytes": got,
                "sha256": str(download.get("sha256") or ""), "ver": ver}
    except Exception as e:  # noqa: BLE001
        try:
            tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "path": "", "err": f"{type(e).__name__}: {e}"}


def stage_update(pkg_path, ver: str) -> dict:
    """把下载好的包解到 update/<ver>/files（zip 才解；其它类型按单文件放）。"""
    pkg = Path(pkg_path)
    out = UPDATE_DIR / (str(ver or "latest")) / "files"
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    try:
        if zipfile.is_zipfile(pkg):
            with zipfile.ZipFile(pkg) as z:
                names = z.namelist()
                top = {n.split("/")[0] for n in names if n.strip("/")}
                prefix = ""
                # 整包多套一层目录时（xxx/yyy.exe）把它剥掉，替换才不会多一层
                if len(top) == 1:
                    only = next(iter(top))
                    if all(n.startswith(only + "/") or n == only for n in names):
                        prefix = only + "/"
                for n in names:
                    if n.endswith("/"):
                        continue
                    rel = n[len(prefix):] if prefix and n.startswith(prefix) else n
                    target = out / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(n) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
            return {"ok": True, "dir": str(out), "files": len(list(out.rglob("*")))}
        dst = out / pkg.name
        shutil.copy2(pkg, dst)
        return {"ok": True, "dir": str(out), "files": 1}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "dir": "", "err": f"{type(e).__name__}: {e}"}


def write_pending(ver: str, staged_dir: str, mode: str = "exit") -> dict:
    """记一笔「退出时安装」。mode=exit（silent/soft 走这个）或 now。"""
    data = {"ver": str(ver or ""), "dir": str(staged_dir or ""),
            "mode": mode, "at": int(time.time())}
    c2.write_json(UPDATE_PENDING, data)
    return data


def read_pending() -> dict | None:
    try:
        return json.loads(UPDATE_PENDING.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def clear_pending() -> None:
    try:
        UPDATE_PENDING.unlink()
    except OSError:
        pass


def apply_pending(on_log=_quiet) -> dict:
    """退出时调用：把暂存文件覆盖到程序目录，旧文件进 update/backup-<ts>/。

    python 脚本不是独占打开，覆盖安全；正在运行的 exe 覆盖会 PermissionError，
    这种情况保留 pending 并记日志（下次启动前那段窗口期还能装）。
    """
    pend = read_pending()
    if not pend:
        return {"ok": False, "err": "没有待安装的更新"}
    src = Path(str(pend.get("dir") or ""))
    if not src.is_dir():
        clear_pending()
        return {"ok": False, "err": "暂存目录不在了，重新下载"}
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(pend.get("at") or time.time()))
    backup = UPDATE_DIR / ("backup-" + stamp)
    moved, failed, replaced = 0, 0, 0
    for f in src.rglob("*"):
        if not f.is_file():
            continue
        rel = f.relative_to(src)
        dst = APP_ROOT / rel
        try:
            if dst.exists():
                bdst = backup / rel
                bdst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, bdst)
                moved += 1
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
            replaced += 1
        except Exception as e:  # noqa: BLE001
            failed += 1
            on_log(f"[更新] 覆盖失败 {rel}：{type(e).__name__} {e}")
    if failed == 0:
        clear_pending()
    on_log(f"[更新] 已替换 {replaced} 个文件（备份 {moved} 个 → {backup}，失败 {failed}）")
    return {"ok": failed == 0, "replaced": replaced, "backup": str(backup),
            "failed": failed, "pending_kept": failed > 0}


# --------------------------------------------------------------------------- #
# 常见问题（界面上右上角那个「?」弹的就是这段）
# --------------------------------------------------------------------------- #
FAQ = """常见问题

1. 一直卡在「正在连接服务器」
   · 服务端 B 要先起来（run_b.bat），默认地址 http://127.0.0.1:8000
   · 公司/校园网经常拦本机 8000 端口，换个网络或关掉代理再试
   · 点「重试」；本地有登录记录时可以点「离线进入（只读）」

2. 提示「服务器未响应，稍后再试」
   · 只是这一秒没连上，数据没丢；点重试就行
   · 连续多次失败，去看 B 的窗口还在不在

3. 401 / 登入已过期
   · 点左上角「登录/注册」重新登录一次，不需要打开小程序
   · 只有「注册新账号」才需要打开小程序读缓存

4. 一直提示「待验证」
   · 新注册账号必须用这台电脑完整跑完一次真实的校园跑（≥ 达标里程）才会转正
   · 待验证时不能兑换卡密、也不能把次数转成兑换码
   · 转正后邀请码那一栏就不会再出现了

5. 注册时要不要填邀请码
   · 有就填（别人给你的 8 位码），没有就留空或填 123456，效果一样

6. 更新下载很慢 / 失败
   · 失败会保留重试按钮，可以反复试；空间不够先清一下 .client_v2\\update

7. 小程序连不上（9421 没回连）
   · 微信左侧栏「小程序」里点开「思博特校园跑」，停在首页
   · 还不行就用「强制冷启动」（关掉小程序容器）再打开一次
   · 注意别按回车去搜，那会打开搜一搜网页
"""
