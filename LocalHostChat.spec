# -*- mode: python ; coding: utf-8 -*-

import sys


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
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
    name='LocalHostChat',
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
)

if sys.platform == 'darwin':
    app = BUNDLE(
        exe,
        name='LocalHostChat.app',
        bundle_identifier='com.alienaidream.localhostchat',
        info_plist={
            'CFBundleName': 'LocalHostChat',
            'CFBundleDisplayName': '局域网互传',
            'CFBundleShortVersionString': '1.2',
            'NSHighResolutionCapable': True,
        },
    )
