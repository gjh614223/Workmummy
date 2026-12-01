# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for the standalone Workmummy executable.

The launcher executes skill scripts through runpy, so PyInstaller's static
analysis cannot see which standard-library submodules those scripts import.
They are listed explicitly in HIDDEN_IMPORTS below.
"""
from pathlib import Path

ROOT = Path(SPECPATH)  # noqa: F821

HIDDEN_IMPORTS = [
    "urllib", "urllib.error", "urllib.parse", "urllib.request", "urllib.response",
    "http", "http.client", "http.server", "http.cookies",
    "sqlite3", "sqlite3.dbapi2",
    "hashlib", "argparse", "json", "logging", "csv", "platform",
    "re", "shutil", "subprocess", "tarfile", "tempfile", "threading",
    "time", "webbrowser", "zipfile", "difflib", "email", "email.parser",
    "email.message", "email.utils", "mimetypes", "ssl", "socket",
    "base64", "binascii", "encodings.idna", "collections.abc",
]

a = Analysis(
    ['scripts/workmummy_launcher.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[('scripts', 'workmummy/scripts'), ('VERSION', 'workmummy')],
    hiddenimports=HIDDEN_IMPORTS,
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
    name='workmummy',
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
)
