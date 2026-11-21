# -*- mode: python ; coding: utf-8 -*-
# PyInstaller specification for NMS Flora standalone application (Windows / Linux)

import os
import sys

block_cipher = None

a = Analysis(
    ['src/desktop_app.py'],
    pathex=['src'],
    binaries=[],
    datas=[
        ('src/web/static', 'web/static'),
    ],
    hiddenimports=[
        'sqlite3',
        'http.server',
        'socketserver',
        'json',
        'urllib.parse',
        'csv',
        'hashlib',
        'uuid',
        'decimal',
        'datetime',
        'storage.database',
        'storage.archive',
        'core.approvals',
        'core.calculation',
        'core.lot_allocation',
        'core.billing_cycle',
        'web.app'
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'scipy', 'pandas'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='nms-flora',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='src/web/static/favicon.ico'
)
