# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('assets', 'assets'), ('rev', 'rev'), ('texts.json', '.'), ('ui/_qtw_app_v02.pyc', 'ui')]
binaries = []
hiddenimports = ['account_backup', 'accounts', 'autosetup', 'c2_backend', 'c2_boot', 'cdp_getcode', 'client', 'client_v2', 'code_tools', 'ui_modal_drag', 'config', 'pathutil', 'procutil', 'prompts', 'proto', 'reset_miniapp', 'route_gen', 'scene_catalog', 'scene_gate', 'splice_route', 'texts', 'traj_to_txt', 'upload_traj', 'wmpf_hook', 'qtw_theme', 'qt_worker', 'ui_port', 'status_bus', 'selfupdate', 'update_dialog', 'status_pill', 'auth_probe']
tmp_ret = collect_all('frida')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['ui/qt_entry.py'],
    pathex=['core', 'ui'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Nosport',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app_icon.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Nosport',
)
