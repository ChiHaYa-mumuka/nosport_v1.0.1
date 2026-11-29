#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""思博特校园跑 · Windows 客户端 V1（整合版，一个进程跑完）。

流程（六步一进程）：
  0) 注入 hook + 起 9421 服务（等小程序回连）
  1) 用户点开小程序（scene 1027）→ CDP attach → 定位 pages/index/index context
  2) [可选] 注入设备补丁，改 brand/model 过平台检查 + 抹错误弹窗
  3) 协议层 getTimeStatus → getRunLine → startRun → punchCard ×4
     （真实等待 ~8 分钟，CDP 连接全程保持，实测稳定 ≥9 分钟）
  4) 在「保持的连接」上 eval wx.login 取 code（无需手动返回再进入）
  5) 用 code 调 stopSchoolRun + runtermRecord 核对

用法：
  python tools/client.py                 # 真实完整跑步（~8 分钟）
  python tools/client.py --fast          # 跳过等待（验证结构，记录会判无效）
  python tools/client.py --dry-run       # 协议层不发请求，仅验证 CDP 取 code 链路
  python tools/client.py --no-patch      # 跳过设备补丁注入

依赖：frida / websockets / proto.py / wmpf_hook.py / cdp_getcode.py / fake_run.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pathutil import artifacts_dir  # noqa: E402
import config  # noqa: E402
from wmpf_hook import Hooker, log, load_js  # noqa: E402
import scene_catalog as SC  # noqa: E402
import prompts  # noqa: E402
from scene_gate import SceneGate, wait_for_connect  # noqa: E402
from cdp_getcode import Session, APPID, PROBE_EXPR, WX_LOGIN  # noqa: E402

# 「小程序环境异常」探针：拿 globalData.deviceError 和当前路由
ENV_STATE_EXPR = r"""JSON.stringify((() => {
  try {
    const a = (typeof getApp === 'function') ? getApp() : null;
    const g = (a && a.globalData) || {};
    let route = '';
    try { const ps = getCurrentPages(); route = (ps[ps.length-1] || {}).route || ''; } catch (e) {}
    return { deviceError: String(g.deviceError || ''), route: route,
             hasWx: typeof wx !== 'undefined' };
  } catch (e) { return { err: String(e) }; }
})())"""

# 重载首页：让 onLaunch 用「已被补丁接管」的 getSystemInfo 再判一次环境
RELOAD_EXPR = r"""(() => {
  try { wx.reLaunch({ url: '/pages/index/index' }); return 'ok'; }
  catch (e) { return 'err: ' + e; }
})()"""
import fake_run as fr  # noqa: E402  常量 + sort_key/md5/post/build_plan/jitter_coord
import traj_to_txt as trajlib  # noqa: E402  真实轨迹池 + build_lines/pick_random
import splice_route as splicer  # noqa: E402  按起跑点+打卡顺序拼接路径块轨迹
import upload_traj as trajupload  # noqa: E402  uploadFile 轨迹上传

ROOT = pathlib.Path(__file__).resolve().parent.parent
ART = artifacts_dir()
ACCOUNT_JS = (ART / "js-account.js").read_text(encoding="utf-8")

# 停止信号（GUI「停止」按钮设置）
STOP = threading.Event()
# 紧急停止信号（「紧急停止」按钮设置）：跑一半有事，立刻截断并按短里程结算
EMERGENCY = threading.Event()


class StopRequested(Exception):
    """用户请求中止跑步（不结算，记录留在服务端）。"""


class EmergencyStop(Exception):
    """用户在跑动过程中按了「紧急停止」：需要立刻结算掉这条记录。"""


class EmergencyAbort(Exception):
    """紧急停止的上下文：把已完成的进度打包，交给 run() 去做短里程结算。"""

    def __init__(self, detail_id: str, plan: dict, start_ts: float, cps, punched: int):
        super().__init__("emergency")
        self.detail_id = detail_id
        self.plan = plan
        self.start_ts = start_ts
        self.cps = cps
        self.punched = punched
        self.elapsed = max(0.0, time.time() - start_ts)


class _AnyFlag:
    """把多个 Event 合成一个「任意一个置位就算置位」的对象（wait_for_connect 用）。"""

    def __init__(self, *flags):
        self.flags = flags

    def is_set(self) -> bool:
        return any(f.is_set() for f in self.flags)

    def wait(self, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.time() + timeout
        while True:
            if self.is_set():
                return True
            if end is not None and time.time() >= end:
                return False
            time.sleep(0.1)


ABORT = _AnyFlag(STOP, EMERGENCY)


def request_emergency() -> None:
    """GUI 的「紧急停止」按钮调用：立刻中断等待并按短里程结算。"""
    EMERGENCY.set()


def pick_end_ts(start_ts: float, plan: dict, now: float | None = None) -> int:
    """结算用的 endTime：对齐「起跑时刻 + 计划时长」，而不是「现在」。

    后端用 endTime - startTime 算配速和时长；如果这是一条遗留记录（startTime
    在昨天），传 now 会得到 14 小时 45 分这种时长，配速 432'/km，
    于是 validMileage=0.00 —— 无效。按计划时长收尾才自洽。
    只有「计划还没跑完就要结算」（比如中途急停）才会晚于现在，那就取现在。
    """
    now = time.time() if now is None else now
    try:
        end = float(start_ts) + float(plan.get("total_s") or 0)
    except (TypeError, ValueError):
        return int(now)
    return int(min(end, now))


# --------------------------------------------------------------------------- #
# 共享状态（asyncio 线程 <-> 主线程）
# --------------------------------------------------------------------------- #
class SharedState:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.reset()

    def reset(self):
        self.session: Session | None = None      # 保持的 CDP Session
        self.sess_id: str = ""                    # attach 后的 sessionId
        self.index_ctx: int = 0                   # pages/index/index 的 contextId
        self.device_error = ""          # 小程序自报的环境异常文案（空 = 正常）
        self.session_ready = threading.Event()
        self.connected_n = 0

    def wait_ready(self, timeout: float = 20.0, log=print) -> bool:
        """等一个「已 attach 且 ctx 就位」的连接。

        重载首页 / 重开小程序都会换连接，主线程这时候来问就只能是空的，
        所以凡是要 eval 的地方都先等这个信号，而不是直接报错。
        """
        if self.session_ready.is_set():
            return True
        log(f"[等待] 等小程序把连接交回来（最多 {timeout:.0f}s）...")
        ok = self.session_ready.wait(timeout)
        if not ok:
            log("!! 9421 上一直没有可用的小程序连接")
        return ok


# --------------------------------------------------------------------------- #
# CDP 服务端（asyncio 线程）：建立并「保持」连接
# --------------------------------------------------------------------------- #
class CdpServer:
    def __init__(self, state: SharedState, port: int, settle: float,
                 brand: str, model: str, do_patch: bool, heal: bool = False):
        self.state = state
        self.port = port
        self.settle = settle
        self.brand = brand
        self.model = model
        self.do_patch = do_patch
        # heal=True 时：首次连上后 reLaunch 首页一次，让设备补丁赶在环境判定之前生效
        #（只在「一键识别」里开；而且只做一次，否则重载→新连接→再重载会死循环）
        self.heal = heal
        self.healed = False
        self.device_patch = load_js(str(ART / "js-device-patch.js"), brand, model)
        self.global_patch = load_js(str(ART / "js-globaldata-patch.js"), brand, model)
        # 就绪/失败信号：绑定 9421 失败时不会有人来连，必须让主线程知道
        self.ready = threading.Event()
        self.error: Exception | None = None
        self.server = None

    async def handler(self, ws):
        n = self.state.connected_n + 1
        self.state.connected_n = n
        log(f"[cdp{n}] 小程序回连 9421")
        s = Session(ws, n)
        reader = asyncio.create_task(s.reader())
        try:
            # settle 等启动导航稳定
            await asyncio.sleep(self.settle)

            # getTargets 重试
            targets = []
            for _ in range(4):
                r = await s.call("Target.getTargets", timeout=5)
                if not r.get("_timeout"):
                    targets = (r.get("result") or {}).get("targetInfos") or []
                if targets:
                    break
                await asyncio.sleep(0.5)
            if not targets:
                log(f"[cdp{n}] getTargets 空"); return
            log(f"[cdp{n}] getTargets -> {len(targets)}")

            # 找 page target（url 含 appId）
            page_tid = None
            for t in targets:
                if t.get("type") == "page" and APPID in (t.get("url") or ""):
                    page_tid = t.get("targetId")
                    break
            if not page_tid:
                log(f"[cdp{n}] 无 page target"); return

            r = await s.call("Target.attachToTarget",
                             {"targetId": page_tid, "flatten": True}, timeout=5)
            sess_id = (r.get("result") or {}).get("sessionId")
            if not sess_id:
                log(f"[cdp{n}] attach 失败"); return
            await s.call("Runtime.enable", {}, session_id=sess_id, timeout=5)
            await asyncio.sleep(0.3)

            # contextId=4 优先（同行实测 + 本地实测主页面都是 4）
            ctxs = list(s.ctxs)
            if 4 in ctxs:
                ctxs.remove(4)
                ctxs.insert(0, 4)
            log(f"[cdp{n}] ctx 顺序: {ctxs}")

            # 定位 pages/index/index
            index_ctx = None
            for cid in ctxs:
                r = await s.call("Runtime.evaluate", {
                    "expression": PROBE_EXPR, "returnByValue": True, "contextId": cid,
                }, session_id=sess_id, timeout=6)
                val = (r.get("result") or {}).get("result", {}).get("value")
                if val and "pages/index/index" in str(val):
                    index_ctx = cid
                    break
            if index_ctx is None:
                # 兜底：不在首页（比如正停在「跑步」页）时，挑一个 wx 可用的上下文。
                # 读 storage 只需要 wx.getStorageSync，任何小程序上下文都行。
                for cid in ctxs:
                    r = await s.call("Runtime.evaluate", {
                        "expression": "typeof wx!=='undefined' && typeof wx.getStorageSync==='function'",
                        "returnByValue": True, "contextId": cid,
                    }, session_id=sess_id, timeout=6)
                    val = (r.get("result") or {}).get("result", {}).get("value")
                    if val:
                        index_ctx = cid
                        log(f"[cdp{n}] 没找到 pages/index/index，改用 wx 可用的 ctx{cid}")
                        break
            if index_ctx is None:
                log(f"[cdp{n}] 未找到 pages/index/index context"); return
            log(f"[cdp{n}] index context = {index_ctx}")

            # 先登记连接再打补丁：heal 会 reLaunch 一次、连接会断，
            # 这期间主线程来读账号时至少能看到「刚连上过」，而不是空的。
            self.state.session = s
            self.state.sess_id = sess_id
            self.state.index_ctx = index_ctx
            self.state.session_ready.set()
            log(f"[cdp{n}] 连接就绪，保持中（session={sess_id[:8]}... ctx={index_ctx}）")

            # 注入设备补丁（改 brand/model + 抹错误弹窗）
            if self.do_patch:
                r = await s.call("Runtime.evaluate", {
                    "expression": self.device_patch, "returnByValue": True,
                    "contextId": index_ctx,
                }, session_id=sess_id, timeout=6)
                val = (r.get("result") or {}).get("result", {}).get("value")
                log(f"[cdp{n}] 设备补丁 -> {json.dumps(val, ensure_ascii=False)[:180]}")
                # 补丁注入前先记一下环境判定结果（global_patch 会把 deviceError 清掉，
                # 之后就看不出「页面其实停在异常页」了）
                err0 = await self._device_error(s, sess_id, index_ctx)
                if err0:
                    log(f"[cdp{n}] 小程序自报环境异常：{err0}")
                self.state.device_error = err0
                r = await s.call("Runtime.evaluate", {
                    "expression": self.global_patch, "returnByValue": True,
                    "contextId": index_ctx,
                }, session_id=sess_id, timeout=6)
                val = (r.get("result") or {}).get("result", {}).get("value")
                log(f"[cdp{n}] globalData -> {json.dumps(val, ensure_ascii=False)[:180]}")
                # 小程序在 PC 上会先判一次环境、把「小程序环境异常」挂到 globalData，
                # 页面就停在异常页（storage 里除了 magic_number 什么都没有 → 认不出 openid）。
                # 补丁是页面起来之后才注入的，所以要重载一次首页，让 onLaunch 重判。
                if self.heal and not self.healed:
                    self.healed = True
                    await self._heal_env(s, sess_id, index_ctx, n)

            # 保持连接：等 reader 结束（连接断开）
            await reader
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"[cdp{n}] err: {type(e).__name__} {e}")
        finally:
            reader.cancel()
            if self.state.session is s:
                self.state.session = None
                self.state.session_ready.clear()
            log(f"[cdp{n}] 连接关闭")

    async def _device_error(self, s, sess_id, ctx) -> str:
        """读 globalData.deviceError（空串 = 环境正常）。"""
        r = await s.call("Runtime.evaluate", {
            "expression": ENV_STATE_EXPR, "returnByValue": True, "contextId": ctx,
        }, session_id=sess_id, timeout=6)
        raw = (r.get("result") or {}).get("result", {}).get("value")
        try:
            return str((json.loads(raw) if raw else {}).get("deviceError") or "")
        except Exception:  # noqa: BLE001
            return ""

    async def _heal_env(self, s, sess_id, index_ctx, n=1, tries=1) -> None:
        """wx.reLaunch 首页，让「已被补丁接管」的环境判定重新跑一次。

        为什么要无条件重载：小程序在 PC 上会先判一次环境、把「小程序环境异常」
        挂到 globalData，页面就停在异常页（storage 只有 magic_number）。
        补丁是页面起来之后才注入的，只有重载一次才轮到补丁生效。
        """
        async def state(ctx=index_ctx):
            r = await s.call("Runtime.evaluate", {
                "expression": ENV_STATE_EXPR, "returnByValue": True, "contextId": ctx,
            }, session_id=sess_id, timeout=6)
            raw = (r.get("result") or {}).get("result", {}).get("value")
            try:
                return json.loads(raw) if raw else {}
            except Exception:  # noqa: BLE001
                return {}

        st = await state()
        err = (st or {}).get("deviceError") or ""
        # 一律重载一次：环境判定的弹窗文案不一定挂在 globalData.deviceError 上
        #（实测「小程序运行环境异常！000001」这一版就读不到），只要 onLaunch 是在
        # 我们注入补丁之前跑的，判定结果就必然是 PC 值 → 必然被拦。重载一次最稳。
        if err:
            log(f"[cdp{n}] 小程序处于「{err}」页（补丁注入晚于环境判定）→ 重载首页再判一次")
        else:
            log(f"[cdp{n}] 补丁已在位 → 重载一次首页，让 onLaunch 在补丁下重跑（route={(st or {}).get('route')}）")
        # 重载会换掉连接：把就绪信号清掉，等新连接重新置位
        self.state.session = None
        self.state.sess_id = ""
        self.state.session_ready.clear()
        for i in range(tries):
            r = await s.call("Runtime.evaluate", {
                "expression": RELOAD_EXPR, "returnByValue": True, "contextId": index_ctx,
            }, session_id=sess_id, timeout=6)
            log(f"[cdp{n}] reLaunch -> {(r.get('result') or {}).get('result', {}).get('value')}")
            await asyncio.sleep(3.0)
            # 新页面可能换了 context，逐个 ctx 补一次（补丁自带 marker，重复执行无副作用）
            ok_ctx = None
            for cid in list(s.ctxs):
                rr = await s.call("Runtime.evaluate", {
                    "expression": "typeof wx!=='undefined' && typeof wx.getStorageSync==='function'",
                    "returnByValue": True, "contextId": cid,
                }, session_id=sess_id, timeout=5)
                if (rr.get("result") or {}).get("result", {}).get("value"):
                    ok_ctx = cid
                    break
            if ok_ctx is None:
                continue
            for expr, tag in ((self.device_patch, "设备补丁"), (self.global_patch, "globalData")):
                await s.call("Runtime.evaluate", {
                    "expression": expr, "returnByValue": True, "contextId": ok_ctx,
                }, session_id=sess_id, timeout=6)
            st = await state(ok_ctx)
            err = (st or {}).get("deviceError") or ""
            if not err:
                log(f"[cdp{n}] ✔ 重载后环境正常（route={(st or {}).get('route')}）")
                self.state.index_ctx = ok_ctx
                return
        if err:
            log(f"[cdp{n}] 重载后仍是「{err}」→ 小程序可能在这一版客户端上就是不让用，"
                "识别会照常返回已有的值")
        else:
            log(f"[cdp{n}] 重载完成（没能读到环境判定，按正常继续）")

    async def serve(self):
        import websockets

        # 补观测盲区：handler 只在 **WS 握手成功之后** 才会被调用，
        # 所以「容器根本没拨号」「拨了握手被拒」「握手成功立刻断」这三种情况
        # 在 handler 里完全区分不出来（日志一个字都不打，netstat 也都没 ESTABLISHED）。
        # process_request 在握手之前就触发，能直接看到容器发过来的原始 upgrade 请求。
        async def _peek(path, req_headers):
            attempt = self.state.connected_n + 1
            import time as _t
            ms = int(_t.time() * 1000)
            log(f"[cdp?{attempt}] 收到 WS 握手请求 @{ms} path={path}"
                f"  ->  容器确实拨号了")
            try:
                for k, v in dict(req_headers).items():
                    log(f"[cdp?{attempt}]     {k}: {v}")
            except Exception as e:  # noqa: BLE001
                log(f"[cdp?{attempt}] 读请求头失败: {e}")
            return None  # 返回 None = 继续正常握手

        # 先试 v4+v6，端口冲突时退到只绑 127.0.0.1；两次都失败就把错误抛给主线程
        for hosts in (["127.0.0.1", "::1"], ["127.0.0.1"]):
            try:
                self.server = await websockets.serve(
                    self.handler, hosts, self.port, max_size=None, ping_interval=None,
                    process_request=_peek)
            except OSError as e:  # noqa: PERF203
                self.error = e
                log(f"!! 绑定 {hosts} 端口 {self.port} 失败: {e}")
                continue
            self.error = None
            self.ready.set()
            tail = "" if len(hosts) > 1 else "（仅 IPv4）"
            log(f"CDP 服务端 ws://127.0.0.1:{self.port} 就绪{tail}")
            await asyncio.Future()
        self.ready.set()
        log(f"!! 9421 端口不可用：{self.error}；"
            f"通常是上一个 python（probe/getcode/上一次 client）还占着端口，先结束它再跑")


# --------------------------------------------------------------------------- #
# CDP 服务端单例（进程内复用，避免重复 bind 9421 端口）
# --------------------------------------------------------------------------- #
_CDP_SINGLETON: tuple | None = None


def ensure_cdp_server(state: SharedState, port: int, settle: float,
                      brand: str, model: str, do_patch: bool, heal: bool = False):
    """启动（首次）或复用（后续）9421 CDP 服务端，返回 (loop, server)。"""
    global _CDP_SINGLETON
    if _CDP_SINGLETON is None:
        server = CdpServer(state, port, settle, brand, model, do_patch, heal=heal)
        loop = asyncio.new_event_loop()
        state.loop = loop

        def _serve():
            asyncio.set_event_loop(loop)
            loop.run_until_complete(server.serve())

        threading.Thread(target=_serve, daemon=True).start()
        _CDP_SINGLETON = (loop, server)
    else:
        loop, server = _CDP_SINGLETON
        server.state = state
        server.port = port
        server.settle = settle
        server.brand = brand
        server.model = model
        server.do_patch = do_patch
        server.heal = heal
        server.device_patch = load_js(str(ART / "js-device-patch.js"), brand, model)
        server.global_patch = load_js(str(ART / "js-globaldata-patch.js"), brand, model)
        state.loop = loop
    # 等一次绑定结果：端口被占用时必须立刻报错，不能让主线程傻等回连
    server.ready.wait(6.0)
    if server.error is not None:
        raise RuntimeError(f"9421 端口不可用（{server.error}）：先结束仍在跑的 "
                           f"probe/getcode/上一次 client 进程")
    return loop, server


# --------------------------------------------------------------------------- #
# 主客户端
# --------------------------------------------------------------------------- #
class Client:
    def __init__(self, args):
        self.args = args
        self.state = SharedState()

    # -- 通用：当前连接就绪后在 index 上下文里 eval（供取 code / 读账号）--
    async def _eval_async(self, expr: str, timeout: float = 15):
        s = self.state.session
        r = await s.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True,
            "contextId": self.state.index_ctx,
        }, session_id=self.state.sess_id, timeout=timeout)
        return (r.get("result") or {}).get("result", {}).get("value")

    def eval_in_index(self, expr: str, timeout: float = 25):
        if self.state.loop is None or self.state.session is None:
            log("!! 连接未就绪，无法 eval")
            return None
        fut = asyncio.run_coroutine_threadsafe(self._eval_async(expr), self.state.loop)
        try:
            return fut.result(timeout=timeout)
        except Exception as e:  # noqa: BLE001
            log(f"!! eval 失败: {type(e).__name__} {e}")
            return None

    def read_account(self, verbose: bool = True, wait: float = 0.0) -> dict | None:
        """从小程序 storage/globalData 里捞出 openid/userid/学号/学校/区域。

        返回 hits（路径 -> 值）。新版 js-account.js 还带回 storage 键名清单，
        没命中时把键名打印出来，方便判断是「没登录」还是「键名不认识」。
        """
        if wait > 0 and not self.state.session_ready.is_set():
            self.state.wait_ready(wait)
        raw = self.eval_in_index(ACCOUNT_JS)
        if not raw:
            if not self.state.session_ready.is_set():
                log("!! 小程序连接不在了（重载/关闭后没接回来）")
            else:
                log("!! 读取账号失败（小程序上下文未就绪，可能不在小程序页面里）")
            return None
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception as e:  # noqa: BLE001
            log(f"!! 账号 JSON 解析失败: {e}")
            return None
        hits = data
        keys = []
        if isinstance(data, dict) and "hits" in data:
            hits = data.get("hits") or {}
            keys = data.get("keys") or []
            if verbose:
                log(f"[账号] storage 共 {data.get('n', len(keys))} 个键，"
                    f"wx 可用={data.get('wxok')}")
        if not hits:
            if keys:
                log("[账号] 一个字段都没命中，storage 键名如下（排查用）：")
                log("    " + ", ".join(keys[:40]) + ("..." if len(keys) > 40 else ""))
            else:
                log("[账号] storage 是空的 → 本机没有登录态（小程序还未注册/未登录）")
            return None
        log(f"[账号] 命中 {len(hits)} 个字段")
        for k, v in sorted(hits.items()):
            log(f"    {k} = {v}")
        return hits

    # -- 取 code（主线程 -> asyncio 线程，在保持的连接上 eval）--
    async def _get_code_async(self):
        s = self.state.session
        r = await s.call("Runtime.evaluate", {
            "expression": WX_LOGIN, "returnByValue": True, "awaitPromise": True,
            "contextId": self.state.index_ctx,
        }, session_id=self.state.sess_id, timeout=15)
        val = (r.get("result") or {}).get("result", {}).get("value")
        return val

    def get_code(self, timeout: float = 20) -> dict | None:
        if self.state.loop is None or self.state.session is None:
            log("!! 连接未就绪，无法取 code")
            return None
        fut = asyncio.run_coroutine_threadsafe(self._get_code_async(), self.state.loop)
        try:
            return fut.result(timeout=timeout)
        except Exception as e:  # noqa: BLE001
            log(f"!! 取 code 失败: {type(e).__name__} {e}")
            return None

    # -- 协议层：getTimeStatus + getRunLine + startRun + punchCard×4 --
    def protocol_phase(self):
        a = self.args
        dry = a.dry_run
        r = fr.post(f"/f/api/getTimeStatus?mobileTime={int(time.time())}&userid={fr.USERID}"
                    f"&openid={fr.OPENID}&schoolId={fr.SCHOOL_ID}&runType=1", {}, dry)
        log(f"[协议] getTimeStatus -> {r[:160]}")

        r = fr.post("/f/api/getRunLine", {
            "openid": fr.OPENID, "longitude": "121.203421", "latitude": "31.059100",
            "extendType": "0", "applyCount": "2", "areaNo": fr.AREA_NO,
            "mileage": "0", "swipeStatus": "0",
        }, dry)
        log(f"[协议] getRunLine -> {r[:300]}")
        line = json.loads(r)
        if line.get("retcode") != "000000":
            log(f"!! getRunLine 失败: {r}")
            return None
        cps = line["lineArray"]
        line_id = line["lineId"]

        plan = fr.build_plan(a.total_m, a.total_s)
        log(f"[协议] 计划: 里程 {plan['total_m']}m / 时长 {plan['total_s']}s / "
            f"配速 {plan['avg_pace_min_km']} min/km / shakeSum {plan['shakeSum']}")

        # startRun
        lng0, lat0 = cps[0]["longitude"], cps[0]["latitude"]
        p = {"openid": fr.OPENID, "runType": "1", "longitude": lng0, "latitude": lat0}
        p["sign"] = fr.md5(fr.sort_key(p, fr.SALT_COMMON))
        p.update({"lineId": line_id, "userid": fr.USERID, "batchNo": "", "areaNo": fr.AREA_NO,
                  "brand": fr.BRAND, "model": fr.MODEL, "runEvidence": "", "runSimilarity": "0"})
        r = fr.post("/f/api/startRun", p, dry)
        log(f"[协议] startRun -> {r[:300]}")
        st = json.loads(r)
        if st.get("retcode") != "000000":
            log(f"!! startRun 失败: {r}")
            return None
        detail_id = st["detailId"]
        log(f"[协议] detailId = {detail_id}")
        try:
            config.write_state({"detail_id": detail_id, "ts": time.time()})
        except Exception:  # noqa: BLE001
            pass
        start_ts = time.time()

        # punchCard ×4（坐标取真实打卡点 + 12m 抖动）
        import random
        rng = random.Random()
        punched = 0
        try:
            for i in range(4):
                if EMERGENCY.is_set():
                    raise EmergencyStop()
                cp = cps[i]
                lng, lat = fr.jitter_coord(float(cp["longitude"]), float(cp["latitude"]), rng)
                p = {"openid": fr.OPENID, "detailId": detail_id, "deviceId": cp["deviceId"]}
                p["sign"] = fr.md5(fr.sort_key(p, fr.SALT_COMMON))
                p["longitude"] = lng
                p["latitude"] = lat
                wait = plan["punch_at"][i] - (plan["punch_at"][i - 1] if i else 0)
                if not a.fast and not dry:
                    self._sleep_countdown(wait, f"打卡点{i + 1}")
                r = fr.post("/f/api/runPunchCard", p, dry)
                log(f"[协议] punch{i + 1} deviceId={cp['deviceId']} -> {r[:200]}")
                if not dry and '"retcode":"000000"' not in r:
                    log(f"!! punch{i + 1} 疑似失败: {r[:200]}")
                punched = i + 1

            # 等待到总时长
            elapsed = time.time() - start_ts
            remain = plan["total_s"] - elapsed
            if not a.fast and not dry and remain > 0:
                self._sleep_countdown(remain, "跑步中")
        except EmergencyStop:
            # 跑一半要停：把进度交给 run() 做短里程结算（不能当成普通中止，否则记录挂服务端）
            raise EmergencyAbort(detail_id, plan, start_ts, cps, punched)
        return {"detail_id": detail_id, "plan": plan, "start_ts": start_ts, "cps": cps}

    # -- 上传轨迹（stop 之前）--
    def upload_trajectory(self, detail_id: str, plan: dict, start_ts: float, cps=None,
                          points=None, src_note: str = ""):
        """生成并上传轨迹（uploadFile fileType=2）。

        auto 模式：按本次 getRunLine 返回的 lineArray 拼路径块轨迹
        （起跑点 + 打卡顺序与本次线路一致）；off=不上传；<path>=指定轨迹文件。
        points 传了就直接用（紧急停止时是「起点→短里程」那一小段）。
        """
        a = self.args
        dry = a.dry_run
        if points:
            pts, src = points, (src_note or "紧急停止短里程段")
        elif a.traj == "off":
            log("[轨迹] 已关闭轨迹上传")
            return None
        else:
            pts, src = None, None
            if a.traj == "auto":
                if cps:
                    pts, meta = splicer.build_points(cps, plan["total_m"])
                    src = f"拼接 线路{meta['line']} 起{meta['start']} 序{meta['order']}"
                else:
                    pick = trajlib.pick_random()
                    if pick:
                        pts = pick["points"]
                        src = f"{pick['date']} {pick['file']}"
            else:
                pts = trajlib.load_points(a.traj)
                src = a.traj
        if not pts:
            log("[轨迹] 无可用轨迹，跳过上传")
            return None
        start_dt = datetime.fromtimestamp(start_ts)
        lines = trajlib.build_lines(pts, plan["total_m"], plan["total_s"], start_dt)
        log(f"[轨迹] 源 {src} / {len(lines)} 点 / {plan['total_m']:.0f}m -> 上传")
        tmp = os.path.join(tempfile.gettempdir(), detail_id + ".txt")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write("\r\n".join(lines))
        r = trajupload.upload(detail_id, tmp, dry=dry)
        if not dry and r:
            log(f"[轨迹] 上传响应 -> {r[:200]}")
        return r

    @staticmethod
    def _sleep_countdown(seconds: float, label: str):
        """阻塞等待 seconds 秒，期间用户可以「紧急停止」或「强制中止」。"""
        end = time.time() + seconds
        while time.time() < end:
            if EMERGENCY.is_set():
                raise EmergencyStop()
            if STOP.is_set():
                raise StopRequested()
            left = end - time.time()
            log(f"[等待] {label} 剩余 {left:.0f}s")
            # 分片睡，保证按钮 2 秒内生效
            time.sleep(max(0.2, min(2.5, left)))
        log(f"[等待] {label} 完成")

    # -- stop（用 code）--
    def stop_phase(self, code: str, detail_id: str, plan: dict, start_ts: float, cps=None,
                   points=None, note: str = ""):
        a = self.args
        dry = a.dry_run
        # 5.5) 上传轨迹：stop 之前（客户端原生 endRun 也是先 writeFile 上传再 stop）
        self.upload_trajectory(detail_id, plan, start_ts, cps, points=points, src_note=note)
        end_ts = pick_end_ts(start_ts, plan)
        log(f"[协议] endTime = {end_ts}（startTime+{plan['total_s']}s，"
            f"与轨迹时长对齐，避免时长离谱被吞）")
        p = {"openid": code, "detailId": detail_id, "longitude": "", "latitude": "",
             "runType": "4", "endTime": str(end_ts),
             "mileage": f"{plan['total_m'] / 1000:.2f}"}
        p["sign"] = fr.md5(fr.sort_key(p, fr.SALT_SCHOOL))
        p.update({
            "brand": fr.BRAND, "model": fr.MODEL, "extentStatus": "1",
            "continueCount": "0", "positionCount": str(plan["positionCount"]),
            "seqNo": str(plan["seqNo"]), "fenceSum": "0", "runBitmap": "1111",
            "remarks": "999999", "suspendTime": "0", "suspendCount": "0",
            "searchCard": "0", "punchBlueNum": "0", "punchDistanceNum": "4",
            "swipeStatus": "0", "shakeSum": str(plan["shakeSum"]),
            "metersArray": json.dumps(plan["metersArray"], ensure_ascii=False),
        })
        r = fr.post("/f/api/stopSchoolRun", p, dry)
        log(f"[协议] stopSchoolRun -> {r[:300]}")
        r2 = fr.post("/f/api/runtermRecord",
                     {"openid": fr.OPENID, "userid": fr.USERID, "runType": "0"}, dry)
        log(f"[协议] runtermRecord -> {r2[:300]}")
        try:
            d = json.loads(r2)
            log(f"[协议] 核对: validCount={d.get('validCount')} mileage={d.get('mileage')}")
        except Exception:  # noqa: BLE001
            pass
        self._clear_state_if_done(detail_id, r)
        # 结算完了，请他把小程序关掉（别让 9421 挂着连接影响下次）
        prompts.ask_close(why="跑步已结算" if not isinstance(r, str) or '"000000"' in r
                         else "结算请求已发出")
        return r, r2

    def _clear_state_if_done(self, detail_id: str, stop_resp: str) -> None:
        """stopSchoolRun 成功后删掉 run_state.json，免得「结束遗留记录」重复结算。"""
        try:
            if '"retcode":"000000"' not in (stop_resp or ""):
                return
            st = config.read_state()
            did = st.get("detail_id") or st.get("detailId") or ""
            if not did or str(did) == str(detail_id):
                config.state_path().unlink(missing_ok=True)
                log("[状态] run_state.json 已清理（本条记录已结束）")
        except Exception as exc:  # noqa: BLE001
            log(f"[状态] 清理 run_state.json 失败: {type(exc).__name__} {exc}")

    # -- 紧急停止：跑一半有事，按 100~800m 随机短里程立刻结算 --
    def pick_abort_mileage(self, elapsed: float) -> tuple:
        """挑一个「时长看着合理」的短里程，返回 (里程米, 时长秒)。

        里程落在 abort_min~abort_max（默认 100~800m），时速按 4'30"~9'00"/km 反推，
        这样 endTime-startTime 与里程不自相矛盾；真被范围夹住时以范围为准。
        """
        import random
        a = self.args
        lo = float(getattr(a, "abort_min", 100.0) or 100.0)
        hi = float(getattr(a, "abort_max", 800.0) or 800.0)
        if hi < lo:
            lo, hi = hi, lo
        total_s = int(max(30, min(600, round(float(elapsed) or 0.0))))
        pace = random.uniform(270.0, 540.0)          # 秒/公里
        m = total_s * 1000.0 / pace
        m = round(max(lo, min(hi, m)), 1)
        return m, total_s

    def emergency_finish(self, e: "EmergencyAbort") -> int:
        """按短里程把这条记录结算掉：上传短轨迹 → stopSchoolRun → runtermRecord。"""
        a = self.args
        log(f"[紧急] 收到紧急停止：已打卡 {e.punched}/4，已跑 {e.elapsed:.0f}s")
        mileage_m, total_s = self.pick_abort_mileage(e.elapsed)
        plan = fr.build_plan(mileage_m, total_s)
        log(f"[紧急] 结算里程 {mileage_m:.0f}m / 时长 {total_s}s "
            f"（配速 {plan['avg_pace_min_km']} min/km，低于达标线，记录会判无效）")

        points, note = None, ""
        if e.cps:
            try:
                points, meta = splicer.build_partial_points(e.cps, mileage_m)
                note = f"短程 线路{meta.get('line')} 起{meta.get('start')}"
                log(f"[紧急] 轨迹：{note} / {len(points)} 点 / 原始 {meta.get('raw_len')}m 截断")
            except Exception as exc:  # noqa: BLE001
                log(f"[紧急] 短程轨迹拼接失败（{type(exc).__name__} {exc}），跳过轨迹")

        code = self._resolve_code()
        if not code:
            log("[紧急] !! 取不到 code，改用本地 openid 结算（和 fake_run 的兜底一致）")
            code = fr.OPENID
        if not code:
            log("[紧急] !! 既没有 code 也没有 openid，无法结算；记录会留在服务端")
            return 6

        self.stop_phase(code, e.detail_id, plan, e.start_ts, e.cps, points=points, note=note)
        log(f"[紧急] 结束：detailId={e.detail_id} 里程={mileage_m / 1000:.2f}km")
        return 0

    def _resolve_code(self, timeout: float = 20) -> str:
        """取 wx.login code；连接断了就返回空（调用方决定兜底）。"""
        if self.state.session is None:
            return ""
        try:
            val = self.get_code(timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            log(f"[code] 取 code 异常: {type(exc).__name__} {exc}")
            return ""
        if isinstance(val, dict) and val.get("ok"):
            return str(val.get("code") or "")
        return ""

    # -- 主流程 --
    def run(self) -> int:
        STOP.clear()
        EMERGENCY.clear()
        a = self.args

        # 随机化里程/时长（缺省时）：2km 左右 + 8~12 分钟（12 分钟实测可提交），
        # 并自动收进配速 4'00"~10'00" 的合法区间
        if a.total_m is None or a.total_s is None:
            om, os_ = a.total_m, a.total_s
            a.total_m, a.total_s = fr.pick_normal_plan(om, os_)
            if om is not None or os_ is not None:
                log(f"[计划] 参数已按合法区间收窄：{om or '自动'}/{os_ or '自动'}"
                    f" -> {a.total_m}m/{a.total_s}s")

        # 起 asyncio 线程（CDP 服务端，进程内单例复用）
        try:
            ensure_cdp_server(self.state, a.port, a.settle, a.brand, a.model,
                              do_patch=not a.no_patch)
        except RuntimeError as e:
            log(f"!! {e}")
            return 5

        # 主线程：注入 hook，等小程序连接（scene 闸门会对齐「入口 scene ↔ 9421 回连」）
        scene_mode = getattr(a, "scene_mode", "any")
        if getattr(a, "strict_scene", False):
            scene_mode = "whitelist"
        hooker = Hooker(a.version, force_scene=False, cdp_filter=True, dump=False,
                        scene_mode=scene_mode)
        log(f"client V1 启动: brand={a.brand} model={a.model} "
            f"total={a.total_m}m/{a.total_s}s fast={a.fast} dry={a.dry_run} patch={not a.no_patch} "
            f"abort={getattr(a, 'abort_min', 100.0):.0f}~{getattr(a, 'abort_max', 800.0):.0f}m "
            f"scene_mode={scene_mode}")

        # hook 已挂上：请他开一次小程序（让它重新走 OnLoadStart，9421 才会被连）
        prompts.ask_open(log=log, wait=a.wait,
                         extra="已开着就先关掉再打开；里面点「开始跑步」前不用登录")
        conn_ok, gate = wait_for_connect(
            self.state, hooker, a.wait,
            window=getattr(a, "scene_window", 30.0), log=log, stop_flag=ABORT)
        if EMERGENCY.is_set():
            log("!! 紧急停止（跑步还没开始，服务端没有记录需要结算）")
            return 1
        if STOP.is_set():
            log("!! 已停止（未开始跑步）")
            return 1
        if not conn_ok:
            log(f"!! {a.wait}s 内小程序未回连，退出")
            log("---- scene 诊断 ----")
            for line in gate.report().splitlines():
                log(line)
            return 1
        log(f"== 连接就绪，session={self.state.sess_id[:8]}... ctx={self.state.index_ctx} ==")

        # 协议层（紧急停止在这里被 EmergencyAbort 抛出，走短里程结算）
        try:
            result = self.protocol_phase()
        except EmergencyAbort as e:
            return self.emergency_finish(e)
        if result is None:
            return 2
        if EMERGENCY.is_set():
            # 已经在跑、也打完全部卡了：同样按短里程立刻收尾
            return self.emergency_finish(
                EmergencyAbort(result["detail_id"], result["plan"], result["start_ts"],
                               result.get("cps"), 4))

        # 取 code（在保持的连接上，无需返回再进入）
        if self.state.session is None:
            log("!! 连接已断（小程序被关闭？），无法取 code。请保持小程序运行。")
            return 3
        log("取 code（保持的连接上 eval wx.login）...")
        val = self.get_code(timeout=20)
        log(f"wx.login -> {json.dumps(val, ensure_ascii=False)[:200]}")
        if not val or not val.get("ok"):
            log("!! 取 code 失败")
            return 4
        code = val["code"]
        log(f"== code = {code} ==")
        # stop
        self.stop_phase(code, result["detail_id"], result["plan"], result["start_ts"],
                        result.get("cps"))
        return 0


def main():
    ap = argparse.ArgumentParser(description="思博特校园跑 Windows 客户端 V1")
    ap.add_argument("--version", type=int, default=None,
                    help="WMPF 插件版本号；省略则自动探测运行中的版本")
    ap.add_argument("--port", type=int, default=9421)
    ap.add_argument("--settle", type=float, default=0.5)
    ap.add_argument("--wait", type=float, default=300.0)
    ap.add_argument("--scene-mode", choices=["any", "whitelist"], default="any",
                    help="scene 门槛：any=除已知崩溃入口外都改写（便于实测）；"
                         "whitelist=只改写已验证入口")
    ap.add_argument("--scene-window", type=float, default=30.0,
                    help="单个 scene 改写后等 9421 回连的秒数，超时即提示换入口")
    ap.add_argument("--strict-scene", action="store_true",
                    help="等价于 --scene-mode whitelist（旧参数）")
    ap.add_argument("--brand", default="vivo")
    ap.add_argument("--model", default="V2353A")
    ap.add_argument("--total-m", type=float, default=None,
                    help="跑步里程(米)，缺省随机 2020~2250（自动避开配速下限 4'00\"/km）")
    ap.add_argument("--total-s", type=int, default=None,
                    help="跑步时长(秒)，缺省随机 486~720（8~12 分钟，12 分钟实测可提交）")
    ap.add_argument("--fast", action="store_true", help="跳过真实等待（记录会判无效）")
    ap.add_argument("--dry-run", action="store_true", help="协议层不发请求")
    ap.add_argument("--no-patch", action="store_true", help="跳过设备补丁注入")
    ap.add_argument("--traj", default="auto",
                    help="auto=随机抽一条轨迹上传(默认) / off=不上传 / <path>=指定轨迹文件")
    ap.add_argument("--abort-min", type=float, default=100.0,
                    help="紧急停止时提交的里程下限(米)，默认 100")
    ap.add_argument("--abort-max", type=float, default=800.0,
                    help="紧急停止时提交的里程上限(米)，默认 800")
    args = ap.parse_args()
    if getattr(args, "version", None) is None:
        from wmpf_hook import detect_version
        args.version = detect_version()
        print(f"[wmpf] 自动探测 WMPF 版本 = {args.version}", flush=True)
    raise SystemExit(Client(args).run())


if __name__ == "__main__":
    main()
