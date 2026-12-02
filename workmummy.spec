# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for the standalone Workmummy executable.

Two decisions worth recording:

1. HIDDEN_IMPORTS — the launcher executes skill scripts through runpy, so
   PyInstaller's static analysis cannot see which standard-library submodules
   those scripts import.  They are listed explicitly below.

2. onedir instead of onefile — a onefile executable extracts its bundled
   DLLs into a temporary directory at every start.  On Windows machines with
   endpoint protection enabled (the common case for WorkBuddy users), that
   extraction is blocked ("Failed to extract VCRUNTIME140.dll: Permission
   denied") and the freshly downloaded copy refuses to start.  A onedir
   build keeps the DLLs on disk next to the executable, so a copied or
   downloaded copy starts the same way as the original.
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
    [str(ROOT / 'scripts' / 'workmummy_launcher.py')],
    pathex=[str(ROOT)],
    binaries=[],
    # 把完整的技能树打包进 _internal/workmummy/：独立程序从解压目录运行时，
    # 需要 SKILL.md / README.md / references/ 等完整内容才能完成安装。
    datas=[
        ('scripts', 'workmummy/scripts'),
        ('VERSION', 'workmummy'),
        ('SKILL.md', 'workmummy'),
        ('README.md', 'workmummy'),
        ('LICENSE', 'workmummy'),
        ('references', 'workmummy/references'),
        ('bin/workmummy', 'workmummy/bin'),
        ('bin/workmummy.cmd', 'workmummy/bin'),
        ('install.sh', 'workmummy'),
        ('install.ps1', 'workmummy'),
        ('uninstall.sh', 'workmummy'),
        ('uninstall.ps1', 'workmummy'),
    ],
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
    [],
    exclude_binaries=True,
    name='workmummy',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='workmummy',
)
