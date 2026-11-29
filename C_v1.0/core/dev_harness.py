#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev_harness.py — 本地联调环境（C↔B，不碰真实上游）

  python dev_harness.py up      # 起 mock 上游(8899) + 本地 B(8000)，并种一个测试账号
  python dev_harness.py down    # 全停
  python dev_harness.py status  # 看两个进程和 /healthz

它只做三件事：
  1. 生成/复用一把本地 OPENID_ENC_KEY（存在 v0.1/tools/.client_v2/dev.env）；
  2. 通过 server/db.py 的公开函数种一个 status=active 的账号（不改 server/ 任何代码）；
  3. 用 SPORTOA_API=http://127.0.0.1:8899 启动 uvicorn，让 B 的所有 relay 打到 mock。

真实跑步（第 5 步）不走这个脚本：那时 B 的 SPORTOA_API 保持默认的
https://run.sportoa.com，并且 SALT_COMMON/SALT_SCHOOL 必须是真实盐（由 B 侧保管）。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parent.parent.parent      # D:\...\Work1-Virtual positioning
SERVER = ROOT / "server"
TOOLS = ROOT / "v0.1" / "tools"
RUN = TOOLS / ".client_v2"
DEV_ENV = RUN / "dev.env"
PIDFILE = RUN / "dev_pids.json"

# 联调账号（真机同校同号，只在本机库里种一条，不联网校验）
OPENID = "o7R0Q5fCrC44N7Pzz9PS0Y4d7gUg"
USERID = "U000000001"
STUDENT_NO = "000000001"
SCHOOL_NAME = "上海杉达学院 崇明校区"
SEED_QUOTA = 5


def say(m: str) -> None:
    print(f"[harness] {m}", flush=True)


def load_dev_env() -> dict:
    RUN.mkdir(parents=True, exist_ok=True)
    env = {}
    if DEV_ENV.exists():
        for line in DEV_ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    if len(env.get("OPENID_ENC_KEY", "")) != 64:
        env["OPENID_ENC_KEY"] = secrets.token_hex(32)
        DEV_ENV.write_text("\n".join(f"{k}={v}" for k, v in env.items()) + "\n",
                           encoding="utf-8")
    return env


def base_env(extra: dict) -> dict:
    e = dict(os.environ)
    e.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    e.update(extra)
    return e


def seed_account(key: str) -> None:
    """直接调 server/db.py 的公开函数种账号（不做 openid 归属联网校验）。"""
    sys.path.insert(0, str(SERVER))
    os.environ["OPENID_ENC_KEY"] = key
    import db  # noqa: E402  server/db.py

    os.makedirs(os.path.dirname(db.DB_PATH), exist_ok=True)
    db.init()
    ohash = db.openid_hash(OPENID)
    with db.conn() as c:
        row = c.execute("SELECT id FROM accounts WHERE openid_hash=?", (ohash,)).fetchone()
        if row:
            aid = row["id"]
            c.execute("UPDATE accounts SET status='active', binding_confirmed=1,"
                      " trial_used=0, mileage_target=2.0 WHERE id=?", (aid,))
        else:
            c.execute(
                "INSERT INTO accounts(openid_hash, openid_enc, userid, student_no,"
                " school_name, area_name, mileage_target, status, binding_confirmed,"
                " created_at) VALUES(?,?,?,?,?,?,2.0,'active',1,?)",
                (ohash, db.seal(OPENID), USERID, STUDENT_NO, SCHOOL_NAME, "", int(time.time())),
            )
            aid = c.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        bal = db.quota_remaining(c, aid)
        if bal < 3:
            db.quota_add(c, aid, SEED_QUOTA, "card", note="dev harness 联调充值")
            bal = db.quota_remaining(c, aid)
    say(f"测试账号就绪 id={aid} 学号={STUDENT_NO} 余额={bal} hash={ohash}")


def wait_url(url: str, timeout: float = 25.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.6)
    return False


def read_pids() -> dict:
    try:
        return json.loads(PIDFILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def alive(pid: int) -> bool:
    """进程是否还活着。

    不能用 os.kill(pid, 0) —— Windows 上 os.kill 的非 CTRL_* 信号会直接走
    TerminateProcess，拿它当"探活"会误杀进程、或者对别人的进程抛 OSError
    让我们以为进程已经没了（结果 down 静默跳过，端口一直被旧进程占着）。
    """
    if not pid:
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                           capture_output=True, text=True, timeout=15)
        return str(pid) in (r.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def kill_pid(pid: int) -> None:
    if not pid:
        return
    try:  # 先上 powershell：本机实测 taskkill /F /T /PID 会静默失败
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Stop-Process -Id {pid} -Force -ErrorAction SilentlyContinue"],
                       capture_output=True, check=False)
    except Exception:  # noqa: BLE001
        pass
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, check=False)
    except Exception:  # noqa: BLE001
        pass
    for _ in range(50):
        if not alive(pid):
            return
        time.sleep(0.1)


def listening_pids(port: int) -> list[int]:
    """从 netstat 里抠出监听某端口的 pid（Windows 上 taskkill 偶尔不灵，靠它兜底）。"""
    out = []
    try:
        r = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=20)
        for line in (r.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP" and "LISTENING" in line:
                if parts[1].endswith(f":{port}") and parts[-1].isdigit():
                    out.append(int(parts[-1]))
    except Exception:  # noqa: BLE001
        pass
    return sorted(set(out))


def up(args) -> int:
    env = load_dev_env()
    key = env["OPENID_ENC_KEY"]
    pids = read_pids()

    for name in ("mock", "b"):
        if alive(int(pids.get(name) or 0)):
            say(f"{name} 已在跑 pid={pids[name]}，先 down 再 up")
            return 1

    # 端口必须干净：Windows 允许两个进程同时 LISTEN 同一端口，抢占失败时
    # healthz 依然会通（打到旧进程上），所以启动前先拦住。
    for port in (args.port, args.mock_port):
        left = listening_pids(port)
        if left:
            say(f"!! 端口 {port} 已被占用：{left}，先 python dev_harness.py down")
            return 1

    # 1) mock upstream
    mock_log = open(RUN / "mock.log", "ab")
    mock = subprocess.Popen(
        [sys.executable, str(TOOLS / "mock_upstream.py"), "--port", str(args.mock_port),
         "--detail-id", args.detail_id, "--result", args.result],
        cwd=str(TOOLS), env=base_env({}), stdout=mock_log, stderr=subprocess.STDOUT,
    )
    say(f"mock upstream pid={mock.pid} port={args.mock_port} result={args.result}")

    # 2) 种账号
    seed_account(key)

    # 3) B
    b_log = open(RUN / "b.log", "ab")
    benv = base_env({
        "OPENID_ENC_KEY": key,
        "SPORTOA_API": f"http://127.0.0.1:{args.mock_port}",
        "SALT_COMMON": "mock_common",
        "SALT_SCHOOL": "mock_school",
        "PAID_ONLY": "0",
        # 兜底链路测试要把"计划结束→转孤儿"的等待从 180s 压到几秒
        "ORPHAN_GRACE": os.getenv("DEV_ORPHAN_GRACE", "180"),
    })
    b = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1",
         "--port", str(args.port), "--log-level", "warning"],
        cwd=str(SERVER), env=benv, stdout=b_log, stderr=subprocess.STDOUT,
    )
    say(f"B pid={b.pid} port={args.port} SPORTOA_API=http://127.0.0.1:{args.mock_port}")

    ok = wait_url(f"http://127.0.0.1:{args.port}/healthz", 30)
    PIDFILE.write_text(json.dumps({"mock": mock.pid, "b": b.pid, "port": args.port,
                                   "mock_port": args.mock_port}), encoding="utf-8")
    if not ok:
        say("B 没起来，看 .client_v2/b.log")
        return 1
    # 自证：监听端口的必须就是我们刚起的这两个 pid，否则后面所有 relay 都可能打到旧进程上。
    for name, port, pid in (("mock", args.mock_port, mock.pid), ("b", args.port, b.pid)):
        got = listening_pids(port)
        if got != [pid]:
            say(f"!! {name} 端口 {port} 的监听者是 {got}，期望 [{pid}]"
                f"（旧进程没杀干净，先 down）")
            return 1
    with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/healthz", timeout=5) as r:
        say("healthz " + r.read().decode("utf-8", "replace"))
    return 0


def down(_args=None) -> int:
    """停掉 mock 与 B。

    Windows 上 dev_pids.json 记的 pid 会过期（进程被别的方式杀掉、端口被旧进程占着），
    所以这里把「记下来的 pid」和「实际监听 8000/8899 的 pid」合起来杀 —— 否则旧进程
    继续 LISTENING，新进程 bind 失败但 healthz 还能通，relay 会打到旧 mock 上，
    表现出来就是「改了 mock 却完全不生效」。
    """
    pids = read_pids()
    targets: dict[str, list[int]] = {
        "b": sorted({int(pids.get("b") or 0),
                     *listening_pids(int(pids.get("port") or 8000))}),
        "mock": sorted({int(pids.get("mock") or 0),
                        *listening_pids(int(pids.get("mock_port") or 8899))}),
    }
    for name, plist in targets.items():
        plist = [p for p in plist if p]
        if not plist:
            say(f"{name} 未在跑")
            continue
        for pid in plist:
            if alive(pid):
                kill_pid(pid)
                say(f"{name} pid={pid} 已停")
    # 兜底：端口真正释放前不要返回（否则紧接着 up 会撞在旧进程上）
    for port in (int(pids.get("port") or 8000), int(pids.get("mock_port") or 8899)):
        for _ in range(80):
            left = listening_pids(port)
            if not left:
                break
            time.sleep(0.1)
        left = listening_pids(port)
        if left:
            say(f"!! 端口 {port} 仍有监听：{left}")
        else:
            say(f"端口 {port} 已释放")
    PIDFILE.write_text("{}", encoding="utf-8")
    return 0


def status(args) -> int:
    pids = read_pids()
    for name in ("b", "mock"):
        pid = int(pids.get(name) or 0)
        say(f"{name}: {'running' if alive(pid) else 'down'} pid={pid or '-'}")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/healthz", timeout=4) as r:
            say("healthz " + r.read().decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        say(f"healthz 失败：{type(e).__name__}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", nargs="?", default="status", choices=["up", "down", "status"])
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--mock-port", type=int, default=8899)
    p.add_argument("--detail-id", default="",
                   help="mock 返回的 detailId（空=自动 26 位，与真机一致）")
    p.add_argument("--result", default="valid", choices=["valid", "short"])
    a = p.parse_args()
    return {"up": up, "down": down, "status": status}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
