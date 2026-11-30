"""scene 闸门：把 hook 上报的 scene 事件和 9421 回连事件对齐，给出「这个入口能不能用」
的结论；不能用时输出「请关掉小程序，从…打开」的修复提示。

用法（程序内）：
    from scene_gate import SceneGate, wait_for_connect
    ok, gate = wait_for_connect(state, hooker, args.wait, window=args.scene_window)

用法（看历史统计）：
    python scene_gate.py            # 打印 out/scene_results.json 的汇总表
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scene_catalog as SC  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RESULT = ROOT / "out" / "scene_results.json"

STALE_AFTER = 3.0  # 同一 scene 在这段时间内重复上报视为同一次进入
CONNECT_GRACE = 3.0  # 回连可能先于 scene 上报到达（socket 线程 vs 轮询），允许这段误差


class SceneGate:
    """观测 scene → 判定可用性 → 输出修复提示 → 落盘统计。"""

    def __init__(self, window: float = 30.0, log=print, results_path=None,
                 persist: bool = True):
        self.window = float(window)
        self.log = log
        self.results_path = Path(results_path) if results_path else DEFAULT_RESULT
        self.persist_enabled = persist
        self._s_cursor = 0
        self._b_cursor = 0
        self.pending: list[dict] = []
        self.last_scene: int | None = None
        self.last_pid: int | None = None
        self.connected = False
        self.connected_n = 0          # 已消费的回连次数（state.connected_n 是累计值）
        self.conn_ts: float | None = None
        self._connect_pending_since: float | None = None  # 先到、还没配到 scene 的回连
        self.started = time.time()
        self.stats: dict[str, dict] = {}
        self._advised: set[int] = set()
        self._blocked_ts: dict[int, float] = {}
        if self.persist_enabled:
            self._load()

    # ---------------- 事件消费 ----------------

    def feed(self, hooker, state=None) -> None:
        # 先消费 block 事件：hook.js 先发 scene(raw) 再发 scene-blocked，
        # 同一轮里被挡掉的 scene 不能当成「已改写」记进待确认表。
        blk = getattr(hooker, "blocked_events", []) or []
        blocked_pairs: set[tuple[int, int]] = set()
        while self._b_cursor < len(blk):
            ts, pid, scene = blk[self._b_cursor]
            self._b_cursor += 1
            blocked_pairs.add((pid, scene))
            self._on_scene(ts, pid, scene, blocked=True)

        evs = getattr(hooker, "scene_events", []) or []
        while self._s_cursor < len(evs):
            ts, pid, scene = evs[self._s_cursor]
            self._s_cursor += 1
            if (pid, scene) in blocked_pairs:
                continue
            self._on_scene(ts, pid, scene, blocked=False)

        if state is not None:
            n = int(getattr(state, "connected_n", 0) or 0)
            while self.connected_n < n:
                self.connected_n += 1
                self._on_connect()

        self._check_timeouts()

    def _on_scene(self, ts: float, pid: int, scene: int, blocked: bool) -> None:
        self.last_scene = scene
        self.last_pid = pid
        lab = SC.label(scene)

        if blocked:
            # 同一入口可能连发多条 blocked，3s 内只记一次
            prev = self._blocked_ts.get(scene)
            self.pending = [p for p in self.pending if p["scene"] != scene]
            reason = "crash" if SC.is_known_bad(scene) else "blocked"
            known_noise = SC.is_known_bad(scene)   # 1000 = 容器预热，每次进入必刷，不算用户失误
            if prev is not None and ts - prev < STALE_AFTER:
                self._blocked_ts[scene] = ts
                return
            self._blocked_ts[scene] = ts
            self._bump(scene, "fail", reason)
            if known_noise:
                # 静默：只在首次出现时提一行，不打扰用户，也不输出「请关掉小程序」
                if scene not in self._advised:
                    self._advised.add(scene)
                    self.log(f"[scene] · scene={scene}（{lab}）预热事件，已拦掉（正常现象）")
                return
            self.log(f"[scene] ✘ scene={scene}（{lab}）被门槛挡掉，不改写")
            if scene not in self._advised:
                self._advised.add(scene)
                for line in SC.advice(scene, reason).splitlines():
                    self.log(line)
            return

        # 回连先到、scene 后到（socket 线程比轮询快）：在 CONNECT_GRACE 内视为同一次进入
        cp = self._connect_pending_since
        if cp is not None and ts - cp <= CONNECT_GRACE:
            self._connect_pending_since = None
            took = max(0.0, cp - ts)
            self.log(f"[scene] ✔ scene={scene}（{lab}）可用：9421 已回连（回连先于 scene 上报，"
                     f"间隔 {took:.1f}s）")
            self._bump(scene, "ok", None, took=took)
            return

        # 同一次进入会被多个进程/多次上报刷屏：3s 内同 scene 只保留一条
        for item in self.pending:
            if item["scene"] == scene and ts - item["ts"] < STALE_AFTER:
                item["ts"] = max(item["ts"], ts)
                item["pid"] = pid
                return

        self.pending.append({"scene": scene, "pid": pid, "ts": ts})
        self._bump(scene, "rewrite", None)
        hint = (f"{self.window:.0f}s 内等 9421 回连" if self.window <= 3600
                else "等 9421 回连")
        self.log(f"[scene] ▶ scene={scene}（{lab}）已改写 1101，{hint}...")

    def _on_connect(self) -> None:
        self.connected = True
        self.conn_ts = time.time()
        if not self.pending:
            self._connect_pending_since = self.conn_ts
            self.log(f"[scene] ✔ 9421 回连成功（耗时 {self.conn_ts - self.started:.1f}s，未捕获 scene）")
            return
        latest = max(self.pending, key=lambda x: x["ts"])
        took = self.conn_ts - latest["ts"]
        self.log(f"[scene] ✔ scene={latest['scene']}（{SC.label(latest['scene'])}）可用："
                 f"9421 回连成功，耗时 {took:.1f}s")
        self._bump(latest["scene"], "ok", None, took=took)
        self._connect_pending_since = None
        self.pending.clear()

    def _check_timeouts(self) -> None:
        now = time.time()
        keep: list[dict] = []
        for item in self.pending:
            if now - item["ts"] <= self.window:
                keep.append(item)
                continue
            scene = item["scene"]
            self.log(f"[scene] ✘ scene={scene}（{SC.label(scene)}）{self.window:.0f}s 内没有回连 9421")
            self._bump(scene, "fail", "timeout")
            if scene not in self._advised:
                self._advised.add(scene)
                for line in SC.advice(scene, "timeout").splitlines():
                    self.log(line)
        self.pending = keep

    # ---------------- 统计 / 落盘 ----------------

    def _bump(self, scene: int, kind: str, reason: str | None, took: float | None = None) -> None:
        key = str(int(scene))
        rec = self.stats.setdefault(key, {"label": SC.label(scene), "ok": 0, "fail": 0,
                                          "rewrite": 0, "last_ok": None, "last_fail": None,
                                          "reasons": {}})
        rec["label"] = SC.label(scene)
        rec.setdefault(kind, 0)
        rec[kind] = int(rec.get(kind, 0)) + 1
        if kind == "ok":
            rec["last_ok"] = round(time.time(), 3)
            if took is not None:
                rec["last_ok_elapsed"] = round(took, 2)
        elif kind == "fail":
            rec["last_fail"] = round(time.time(), 3)
            if reason:
                rec["reasons"][reason] = rec["reasons"].get(reason, 0) + 1
        self.persist()

    def _load(self) -> None:
        try:
            data = json.loads(self.results_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        if isinstance(data, dict) and isinstance(data.get("scenes"), dict):
            self.stats = data["scenes"]

    def persist(self) -> None:
        if not self.persist_enabled:
            return
        try:
            self.results_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "window": self.window,
                "scenes": self.stats,
            }
            self.results_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            self.log(f"[scene] 结果落盘失败: {type(exc).__name__} {exc}")

    def verdict(self, scene: int) -> str | None:
        rec = self.stats.get(str(int(scene)))
        if not rec:
            return None
        if rec.get("ok"):
            return "ok"
        if rec.get("fail"):
            return "fail"
        return None

    def finish(self, connected: bool | None = None) -> bool:
        if connected is None:
            connected = self.connected
        if not connected:
            self._check_timeouts()
            if self.pending:
                # 窗口还没到但调用方已超时退出：按未回连记账
                for item in self.pending:
                    self._bump(item["scene"], "fail", "timeout")
                self.pending.clear()
            if self.last_scene is not None and self.last_scene not in self._advised \
                    and not self.stats.get(str(self.last_scene), {}).get("ok"):
                self._advised.add(self.last_scene)
                for line in SC.advice(self.last_scene, "timeout").splitlines():
                    self.log(line)
        self.persist()
        return connected

    def report(self) -> str:
        """人类可读的 scene 汇总表，按『可用优先 / 数字排序』。"""
        if not self.stats:
            return "[scene] 还没有任何 scene 记录"
        rows = []
        for key, rec in self.stats.items():
            try:
                scene = int(key)
            except ValueError:
                continue
            ok = int(rec.get("ok", 0))
            fail = int(rec.get("fail", 0))
            rew = int(rec.get("rewrite", 0))
            if ok:
                status = "OK"
            elif fail:
                status = "FAIL"
            elif rew:
                status = "WAIT"
            else:
                status = "?"
            elapsed = rec.get("last_ok_elapsed")
            extra = f"{elapsed:.1f}s" if isinstance(elapsed, (int, float)) else "-"
            reasons = ",".join(f"{k}×{v}" for k, v in (rec.get("reasons") or {}).items())
            rows.append((0 if ok else (1 if fail else 2), -ok, scene, status,
                         rec.get("label", ""), ok, fail, rew, extra, reasons))
        rows.sort()
        out = [f"{'scene':>6}  {'状态':4}  {'OK':>3} {'FAIL':>4} {'改写':>4}  {'耗时':>6}  入口 / 失败原因"]
        for _, _, scene, status, lab, ok, fail, rew, extra, reasons in rows:
            tail = lab + (f"  [{reasons}]" if reasons else "")
            out.append(f"{scene:>6}  {status:4}  {ok:>3} {fail:>4} {rew:>4}  {extra:>6}  {tail}")
        out.append("  说明：OK=9421 回连成功；WAIT=已改写但还没判定（监听模式）；"
                   "FAIL=被拦截或超时未回连；改写=命中并改写 1101 的次数")
        return "\n".join(out)


# ---------------- 与主流程集成 ----------------

def wait_for_connect(state, hooker, wait: float, window: float = 30.0, log=print,
                     gate: SceneGate | None = None, stop_flag=None, tick: float = 0.4,
                     status_every: float = 10.0, probe=None) -> tuple[bool, SceneGate]:
    """扫描--attach + 消费 scene 事件，直到 9421 回连或 wait 到期。

    probe：可选的「现在能读到账号了吗」探针，每 2 秒问一次；一旦读到就提前结束
    等待（不必再等满 wait——小程序回连判定有时会漏，账号其实早就能读了）。

    返回 (是否连上, gate)。
    """
    gate = gate or SceneGate(window=window, log=log)
    deadline = time.time() + float(wait)
    nxt_status = time.time() + status_every
    nxt_probe = time.time() + 2.0
    try:
        import status_bus
        status_bus.set_stage("正在等微信小程序回连",
                             "先在微信里打开「思博特运动」小程序，停在首页", code="识别")
    except Exception:  # noqa: BLE001
        pass

    while time.time() < deadline and not state.session_ready.is_set():
        if stop_flag is not None and stop_flag.is_set():
            break
        hooker.scan()
        gate.feed(hooker, state)
        if probe is not None and time.time() >= nxt_probe:
            nxt_probe = time.time() + 2.0
            try:
                if probe():
                    log("[scene] 已能读到账号 → 提前结束等待")
                    break
            except Exception:  # noqa: BLE001
                pass
        if time.time() >= nxt_status:
            nxt_status = time.time() + status_every
            left = max(0.0, deadline - time.time())
            seen = ", ".join(sorted({str(p["scene"]) for p in gate.pending})) or "-"
            log(f"[scene] 等待回连中... 剩余 {left:.0f}s | 待确认 scene: {seen}")
            try:
                import status_bus
                status_bus.set_stage("等待小程序回连…还剩 %.0f 秒" % left,
                                     "别关小程序；挂着代理/VPN 时先把代理关掉", code="识别")
            except Exception:  # noqa: BLE001
                pass
        time.sleep(tick)

    connected = state.session_ready.is_set()
    gate.finish(connected)
    try:
        import status_bus
        if connected:
            status_bus.set_stage("小程序已回连，正在读账号", "", code="识别")
        else:
            status_bus.set_stage("还没等到小程序回连", "关掉代理后重新打开小程序再试", code="识别")
    except Exception:  # noqa: BLE001
        pass
    return connected, gate


def summary_table(results_path=None) -> str:
    gate = SceneGate(results_path=results_path, persist=True, log=lambda *_: None)
    return gate.report()


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    print(summary_table())
    print()
    print("推荐入口：")
    print(SC.doors_text())
