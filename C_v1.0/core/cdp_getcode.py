#!/usr/bin/env python3
"""完整 WMPF CDP 取 code 流程（对齐同行 SportRun.WechatSport 实测时序）。

从同行 wechatsport-20261116.log 还原的确切流程：
  1. Target.getTargets（root）→ 找 type="page" 且 url 含 appId 的 target
  2. Target.attachToTarget(flatten:true) → sessionId
  3. Runtime.enable(sessionId) → 收集 Runtime.executionContextCreated
  4. Runtime.evaluate(sessionId, contextId, 探测) → 定位 route=pages/index/index 的 context
  5. Runtime.evaluate(sessionId, contextId, wx.login Promise) → code

关键：小程序必须走「返回再进入」热重入（非冷启动）才形成稳定连接。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import proto  # noqa: E402
from pathutil import artifacts_dir  # noqa: E402
from wmpf_hook import Hooker, detect_version, log  # noqa: E402  (复用注入器)

ROOT = pathlib.Path(__file__).resolve().parent.parent
APPID = "wx176f46c77bc19ed6"

PROBE_EXPR = (
    "JSON.stringify((() => { try {"
    "  let route = null;"
    "  if (typeof getCurrentPages === 'function') {"
    "    const p = getCurrentPages();"
    "    route = p.length ? p.map(x => x.route) : [];"
    "  }"
    "  return { wx: typeof wx, ga: typeof getApp, gcp: typeof getCurrentPages, route: route };"
    "} catch (e) { return { err: String(e) }; } })())"
)

WX_LOGIN = (artifacts_dir() / "js-wx-login.js").read_text(encoding="utf-8")


class Session:
    def __init__(self, ws, n: int):
        self.ws = ws
        self.n = n
        self.mid = 0
        self.seq = 0
        self.resp: asyncio.Queue = asyncio.Queue()
        self.ctxs: list[int] = []
        self.lock = asyncio.Lock()

    async def call(self, method: str, params: dict | None = None,
                   session_id: str | None = None, timeout: float = 6):
        async with self.lock:
            self.mid += 1
            mid = self.mid
            self.seq += 1
            cdp = {"id": mid, "method": method}
            if params:
                cdp["params"] = params
            if session_id:
                cdp["sessionId"] = session_id
            frame = proto.wrap_cdp(mid, json.dumps(cdp), self.seq)
            try:
                await self.ws.send(frame)
            except Exception as e:  # noqa: BLE001
                return {"id": mid, "_err": f"send fail {e}"}
            log(f"[s{self.n}] -> id={mid} {method} {json.dumps(params or {}, ensure_ascii=False)[:130]}")
        try:
            return await asyncio.wait_for(self.resp.get(), timeout)
        except asyncio.TimeoutError:
            return {"id": mid, "_timeout": True}

    async def reader(self):
        try:
            async for raw in self.ws:
                if not isinstance(raw, (bytes, bytearray)):
                    continue
                dm = proto.decode_debug_message(bytes(raw))
                if dm["category"] != "chromeDevtoolsResult":
                    continue
                cdr = proto.decode_chrome_devtools(dm["data"])
                try:
                    cdp = json.loads(cdr["payload"])
                except Exception:  # noqa: BLE001
                    continue
                method = cdp.get("method")
                if method == "Runtime.executionContextCreated":
                    cid = cdp.get("params", {}).get("context", {}).get("id")
                    if cid is not None:
                        self.ctxs.append(cid)
                        log(f"[s{self.n}] ctx created id={cid}")
                elif cdp.get("id") is not None:
                    await self.resp.put(cdp)
        except Exception as e:  # noqa: BLE001
            log(f"[s{self.n}] reader end: {type(e).__name__} {e}")


async def run_session(ws, n: int, settle: float):
    s = Session(ws, n)
    reader = asyncio.create_task(s.reader())
    try:
        # 1. settle —— 等小程序启动导航完成
        await asyncio.sleep(settle)

        # 2. getTargets
        r = await s.call("Target.getTargets", timeout=6)
        if r.get("_timeout"):
            log(f"[s{n}] getTargets TIMEOUT")
            return
        targets = (r.get("result") or {}).get("targetInfos") or []
        log(f"[s{n}] getTargets -> {len(targets)} targets")

        # 3. 找 page target
        page_tid = None
        for t in targets:
            if t.get("type") == "page" and APPID in (t.get("url") or ""):
                page_tid = t.get("targetId")
                log(f"[s{n}] page target {page_tid} url={t.get('url', '')[:80]}")
                break
        if not page_tid:
            log(f"[s{n}] NO page target with appId {APPID}")
            return

        # 4. attach
        r = await s.call("Target.attachToTarget",
                         {"targetId": page_tid, "flatten": True}, timeout=6)
        sess_id = (r.get("result") or {}).get("sessionId")
        if not sess_id:
            log(f"[s{n}] attach failed: {json.dumps(r, ensure_ascii=False)[:200]}")
            return
        log(f"[s{n}] attached session={sess_id}")

        # 5. Runtime.enable(session)
        r = await s.call("Runtime.enable", {}, session_id=sess_id, timeout=6)
        log(f"[s{n}] Runtime.enable(session) -> {json.dumps(r, ensure_ascii=False)[:120]}")
        await asyncio.sleep(1.0)
        log(f"[s{n}] contexts so far: {s.ctxs}")

        # 6. 探测每个 context 的 route
        target_ctx = None
        for cid in list(s.ctxs):
            r = await s.call("Runtime.evaluate", {
                "expression": PROBE_EXPR, "returnByValue": True,
                "contextId": cid,
            }, session_id=sess_id, timeout=6)
            val = (r.get("result") or {}).get("result", {}).get("value")
            log(f"[s{n}] ctx{cid} probe -> {val}")
            if val and "pages/index/index" in str(val):
                target_ctx = cid
        if target_ctx is None:
            log(f"[s{n}] route=pages/index/index NOT found in contexts {s.ctxs}")
            return

        # 7. wx.login
        log(f"[s{n}] wx.login in contextId={target_ctx} ...")
        r = await s.call("Runtime.evaluate", {
            "expression": WX_LOGIN, "returnByValue": True, "awaitPromise": True,
            "contextId": target_ctx,
        }, session_id=sess_id, timeout=15)
        val = (r.get("result") or {}).get("result", {}).get("value")
        log(f"[s{n}] wx.login -> {json.dumps(val, ensure_ascii=False)}")
        # 落盘 code
        (ROOT / "rev" / "code_result.json").write_text(
            json.dumps({"ts": time.time(), "value": val, "raw": r},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"[s{n}] saved rev/code_result.json")
    finally:
        reader.cancel()


class GetcodeServer:
    def __init__(self, port: int, settle: float):
        self.port = port
        self.settle = settle
        self.n = 0

    async def handler(self, ws):
        self.n += 1
        n = self.n
        ua = None
        try:
            ua = ws.request_headers.get("User-Agent")
        except Exception:  # noqa: BLE001
            pass
        log(f"[s{n}] CONNECTED ua={ua}")
        try:
            await asyncio.wait_for(run_session(ws, n, self.settle), timeout=120)
        except asyncio.TimeoutError:
            log(f"[s{n}] session 120s timeout")
        except Exception as e:  # noqa: BLE001
            log(f"[s{n}] session error: {type(e).__name__} {e}")
        finally:
            log(f"[s{n}] CLOSED")

    async def serve(self):
        import websockets
        async with websockets.serve(self.handler, ["127.0.0.1", "::1"], self.port,
                                    max_size=None, ping_interval=None):
            log(f"getcode server on ws://127.0.0.1:{self.port} (v4+v6)")
            await asyncio.Future()


def main():
    ap = argparse.ArgumentParser()
    # 0 = 自动探测正在运行的 flue.dll 版本（26134 已于 2026-11-20 被微信删除，别再写死）
    ap.add_argument("--version", type=int, default=0, help="0=自动探测（推荐）；可写死 26513")
    ap.add_argument("--port", type=int, default=9421)
    ap.add_argument("--settle", type=float, default=2.0,
                    help="连接后等待秒数再探测（冷启动导航需要时间稳定）")
    ap.add_argument("--wait", type=float, default=300.0)
    ap.add_argument("--dump", action="store_true")
    args = ap.parse_args()

    server = GetcodeServer(args.port, args.settle)
    threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True).start()

    ver = int(args.version) or int(detect_version())
    log(f"flue.dll 版本 = {ver}（{'指定' if args.version else '自动探测'}）")
    hooker = Hooker(ver, force_scene=False, cdp_filter=True, dump=args.dump)
    log(f"getcode ready: settle={args.settle}s wait={args.wait}s")

    deadline = time.time() + args.wait
    last_sig = None
    while time.time() < deadline:
        pids = hooker.scan()
        sig = (tuple(sorted(pids)), tuple(sorted(hooker.sessions)))
        if sig != last_sig:
            log(f"appex={sorted(pids)}  hooked={sorted(hooker.sessions)}")
            last_sig = sig
        time.sleep(0.4)


if __name__ == "__main__":
    main()
