# -*- coding: utf-8 -*-
"""账号信息的备份 / 恢复 / 清空。

用途：想从头测一次「一键识别」时，先把账号信息存到 out/account_backup.json，
再把 config.json 里的账号字段清空，让识别从零开始跑；测完一条命令就能恢复。

    python tools\\account_backup.py --save       # 备份当前 config.json 的账号字段
    python tools\\account_backup.py --clear      # 备份 + 清空 config.json 的账号字段
    python tools\\account_backup.py --restore    # 从备份写回 config.json
    python tools\\account_backup.py --show       # 只打印备份内容和路径

备份文件：v0.1/out/account_backup.json（UTF-8 无 BOM，可直接用记事本打开/手改）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as cfgmod  # noqa: E402

# 这些字段属于「账号信息」，清空后一键识别会重新去小程序里捞
ACCOUNT_KEYS = ("openid", "userid", "studentNo", "schoolId", "areaNo",
                "school_name", "area_name", "mileage_target")
# 这些属于「环境/机器相关」，不参与清空
KEEP_KEYS = ("brand", "model", "version", "port", "settle", "wait",
             "total_m", "total_s", "traj", "abort_min", "abort_max",
             "device_source", "scene_mode", "scene_window")


def backup_path() -> str:
    """v0.1/out/account_backup.json（tools 的上一级就是版本目录）"""
    base = os.path.dirname(os.path.abspath(cfgmod.app_dir()))
    return os.path.join(base, "out", "account_backup.json")


def _read_cfg() -> dict:
    return cfgmod.load_config()


def _write_cfg(cfg: dict) -> None:
    cfgmod.save_config(cfg)


def do_save(cfg: dict | None = None, log=print) -> dict:
    cfg = cfg if cfg is not None else _read_cfg()
    data = {k: cfg.get(k) for k in ACCOUNT_KEYS if k in cfg}
    data["saved_at"] = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    path = backup_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log(f"[备份] 已写入 {path}")
    for k in ACCOUNT_KEYS:
        if data.get(k) not in (None, ""):
            log(f"    {k} = {data[k]}")
    return data


def do_clear(log=print) -> dict:
    cfg = _read_cfg()
    do_save(cfg, log=log)          # 先备份，再清
    for k in ACCOUNT_KEYS:
        if k in cfg:
            cfg[k] = "" if isinstance(cfg[k], str) else None
    _write_cfg(cfg)
    log("[清空] config.json 里的账号字段已清空（其余设置保留）")
    log("       现在重开程序点【一键识别】就是从零开始；想恢复跑 --restore")
    return cfg


def do_restore(log=print) -> dict:
    path = backup_path()
    if not os.path.exists(path):
        log(f"[恢复] 没有备份文件：{path}")
        return {}
    with io.open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    cfg = _read_cfg()
    for k in ACCOUNT_KEYS:
        if k in data and data[k] not in (None, ""):
            cfg[k] = data[k]
    _write_cfg(cfg)
    log(f"[恢复] 已从 {path} 写回：")
    for k in ACCOUNT_KEYS:
        if data.get(k) not in (None, ""):
            log(f"    {k} = {data[k]}")
    return cfg


def do_show(log=print) -> dict:
    path = backup_path()
    log(f"[备份文件] {path}")
    if not os.path.exists(path):
        log("（还没有备份，先跑 --save）")
        return {}
    with io.open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    for k, v in data.items():
        log(f"    {k} = {v!r}")
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="账号信息备份 / 恢复 / 清空")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--save", action="store_true", help="备份当前账号字段")
    g.add_argument("--clear", action="store_true", help="备份后清空账号字段（从头测识别）")
    g.add_argument("--restore", action="store_true", help="从备份写回")
    g.add_argument("--show", action="store_true", help="打印备份内容与路径")
    a = ap.parse_args(argv)
    if a.save:
        do_save()
    elif a.clear:
        do_clear()
    elif a.restore:
        do_restore()
    else:
        do_show()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
