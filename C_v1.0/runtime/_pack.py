# -*- coding: utf-8 -*-
"""一次性打包脚本（代替 打包.bat 在命令行跑）。

用法（在 C_v1.0 目录）：python runtime\\_pack.py b3
产出：
  dist\\Nosport\\Nosport.exe
  C_v1.0\\AAA_official verion\\Nosport-0.2.3-win64-<tag>.zip
  ..\\B_v1.0\\downloads\\Nosport-0.2.2-win64-<tag>.zip
"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

TAG = sys.argv[1] if len(sys.argv) > 1 else "b3"
VER = "1.0.11"
ZIPNAME = "Nosport-%s-win64-%s.zip" % (VER, TAG)

HIDDEN = [
    "account_backup", "accounts", "autosetup",
    "c2_backend", "c2_boot", "cdp_getcode",
    "client", "client_v2", "code_tools",
    "ui_modal_drag",
    "config", "pathutil", "procutil",
    "prompts", "proto", "reset_miniapp",
    "route_gen", "scene_catalog", "scene_gate",
    "splice_route", "texts", "traj_to_txt",
    "upload_traj", "wmpf_hook",
    "qtw_theme", "qt_worker", "ui_port",
    # 2026-11-30 新增：状态条 / 软件内更新
    "status_bus", "selfupdate", "update_dialog", "status_pill",
    # 2026-12-01 新增：问 B「这个微信注册过没有」（老账号不再重填品牌/型号/邀请码）
    "auth_probe",
]

PYC = os.path.join(ROOT, "ui", "_qtw_app_v02.pyc")
if not os.path.exists(PYC):
    sys.exit("[错误] 缺少 ui\\_qtw_app_v02.pyc，没法打包")

args = [
    sys.executable, "-m", "PyInstaller",
    "--noconfirm", "--clean", "--windowed", "--noupx",
    "--name", "Nosport",
    "--icon", os.path.join("assets", "app_icon.ico"),
    "--paths", "core", "--paths", "ui",
    "--add-data", "assets;assets",
    "--add-data", "rev;rev",
    "--add-data", "texts.json;.",
    "--add-data", "ui/_qtw_app_v02.pyc;ui",
    "--collect-all", "frida",
]
for h in HIDDEN:
    args += ["--hidden-import", h]
args.append(os.path.join("ui", "qt_entry.py"))

print("[1/4] PyInstaller 打包 ...", flush=True)
rc = subprocess.call(args)
if rc != 0:
    sys.exit("[失败] PyInstaller 返回 %s" % rc)

# 瘦身
print("[2/4] 瘦身 ...", flush=True)
psi = os.path.join(ROOT, "dist", "Nosport", "_internal", "PySide6")
KILL_DIRS = ["translations"]
KILL_FILES = [
    "Qt6Pdf.dll", "Qt6Qml.dll", "Qt6QmlMeta.dll", "Qt6QmlModels.dll",
    "Qt6QmlWorkerScript.dll", "Qt6Quick.dll", "Qt6VirtualKeyboard.dll",
    "QtPdf.pyd", "QtQml.pyd", "QtQuick.pyd", "QtQuickWidgets.pyd",
    "QtVirtualKeyboard.pyd",
]
if os.path.isdir(psi):
    for d in KILL_DIRS:
        p = os.path.join(psi, d)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
    for f in KILL_FILES:
        p = os.path.join(psi, f)
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass

# 清残留 + 附说明
print("[3/4] 清残留、附使用说明 ...", flush=True)
dist = os.path.join(ROOT, "dist", "Nosport")
for junk in ["logs", "config.json", "run_state.json", ".client_v2", "faq_remote.json"]:
    p = os.path.join(dist, junk)
    if os.path.isdir(p):
        shutil.rmtree(p, ignore_errors=True)
    elif os.path.exists(p):
        os.remove(p)
# 逆向分析产物（含真实 detailId / 微信登录 code）不进包
_revd = os.path.join(dist, "_internal", "rev")
for _f in ("t2_report.json", "code_result.json"):
    _p = os.path.join(_revd, _f)
    if os.path.exists(_p):
        os.remove(_p)
        print("   已移除 rev/%s（含真实账号数据）" % _f, flush=True)

# 用不到的大图 / 许可证文本，瘦身
for _junk in ["_internal/assets/nosport_mark@1024.png", "_internal/numpy-2.5.4.dist-info/licenses"]:
    _p = os.path.join(dist, _junk)
    if os.path.isdir(_p):
        shutil.rmtree(_p, ignore_errors=True)
    elif os.path.exists(_p):
        os.remove(_p)

# 界面截图里有真实学号，绝不能进发布包
_scr = os.path.join(dist, "_internal", "assets", "screens")
if os.path.isdir(_scr):
    shutil.rmtree(_scr, ignore_errors=True)
    print("   已移除界面截图目录（含个人学号）", flush=True)

readme = os.path.join(ROOT, "使用说明.txt")
if os.path.exists(readme):
    shutil.copy2(readme, os.path.join(dist, "使用说明.txt"))

# 常见问题（用户自己写的那份，含"喵~"语气），单独放一份方便不用开程序就能看
_fq = os.path.join(ROOT, "先看这个喵~.txt")
if os.path.exists(_fq):
    shutil.copy2(_fq, os.path.join(dist, "先看这个喵~.txt"))
    print("   附上 先看这个喵~.txt", flush=True)

# 解除"网络来源"标记（MOTW）：解压出来的 exe 会被附件管理器打上 Zone.Identifier，
# 双击就弹 SmartScreen。这个 bat 用 PowerShell 把本目录所有文件的标记清掉。
# 注意：bat 本身不触发 SmartScreen，所以让用户先双击它，再运行 Nosport.exe。
_unblock = os.path.join(dist, "① 先双击我解除锁定.bat")
with io.open(_unblock, "w", encoding="gbk", newline="") as f:
    f.write("@echo off\r\n")
    f.write("chcp 936 >nul\r\n")
    f.write("echo.\r\n")
    f.write("echo  正在解除本文件夹的“网络来源”标记，请稍等……\r\n")
    f.write("echo.\r\n")
    f.write('cd /d "%~dp0"\r\n')
    f.write("powershell -NoProfile -ExecutionPolicy Bypass -Command \"Get-ChildItem -LiteralPath '.' -Recurse -File | Unblock-File\"\r\n")
    f.write("echo.\r\n")
    f.write("echo  完成。现在可以双击 Nosport.exe 了。\r\n")
    f.write("echo.\r\n")
    f.write("pause\r\n")

# 打 zip
print("[4/4] 打 zip ...", flush=True)
os.makedirs(os.path.join(ROOT, "AAA_official verion"), exist_ok=True)
os.makedirs(os.path.join(ROOT, "..", "B_v1.0", "downloads"), exist_ok=True)
out1 = os.path.join(ROOT, "AAA_official verion", ZIPNAME)
z = zipfile.ZipFile(out1, "w", zipfile.ZIP_DEFLATED, compresslevel=6)
for base, _dirs, files in os.walk(dist):
    for f in files:
        full = os.path.join(base, f)
        z.write(full, os.path.relpath(full, os.path.dirname(dist)))
z.close()

out2 = os.path.join(ROOT, "..", "B_v1.0", "downloads", ZIPNAME)
shutil.copy2(out1, out2)

size = os.path.getsize(out1)
sha = hashlib.sha256(open(out1, "rb").read()).hexdigest()
cnt = sum(len(fs) for _b, _d, fs in os.walk(dist))
print("")
print("== 完成 ==")
print("exe      %s" % os.path.join(dist, "Nosport.exe"))
print("zip1     %s" % out1)
print("zip2     %s" % out2)
print("文件数   %d" % cnt)
print("大小     %d B (%.1f MB)" % (size, size / 1048576.0))
print("sha256   %s" % sha)
print("")
print("登记命令：python admin.py version set --ver %s --url https://b.nosport.run/download/%s --sha256 %s --size %d --policy soft --min-supported 0.1.5" % (VER, ZIPNAME, sha, size))