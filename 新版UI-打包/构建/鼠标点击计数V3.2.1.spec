# -*- mode: python ; coding: utf-8 -*-
# 新版界面（WebView2 外壳）打包配置
# 入口是 web_shell.py；界面资源 web_ui/ 一并打进 exe。

from PyInstaller.utils.hooks import collect_data_files

import os
ROOT = os.path.dirname(SPECPATH)

a = Analysis(
    [ROOT + '/web_shell.py'],
    pathex=[],
    binaries=[],
    datas=[
        (ROOT + '/web_ui', 'web_ui'),
        (ROOT + '/icon.ico', '.'),
    ] + collect_data_files('pythonnet', subdir='runtime'),
    hiddenimports=[
        'clr_loader',
        'pythonnet',
        'webview.platforms.winforms',
        'webview.platforms.edgechromium',
    ],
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
    a.binaries,
    a.datas,
    [],
    name='鼠标点击计数V3.2.1',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=ROOT + '/version_info.txt',
    icon=[ROOT + '/icon.ico'],
)
