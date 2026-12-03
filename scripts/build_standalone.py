"""构建独立可执行程序（onedir 布局）并打包成 zip。

用法:
    python scripts/build_standalone.py

产物:
    dist/workmummy/workmummy.exe          可执行程序（依赖同级 _internal/）
    dist/workmummy-standalone-win64.zip    分发用压缩包

为什么用 onedir 而不是 onefile:
onefile 每次启动都要把内置 DLL 解压到系统临时目录。在装有终端防护的
Windows 机器上，这一步会被拦截，报 "Failed to extract VCRUNTIME140.dll:
Permission denied"，新下载的副本直接无法启动。onedir 把运行库放在磁盘上，
不依赖运行时解压。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
APP_NAME = "workmummy"
ZIP_NAME = "workmummy-standalone-win64.zip"


def build() -> Path:
    """调用 PyInstaller 构建 onedir 产物。"""
    for stale in (DIST, ROOT / "build"):
        shutil.rmtree(stale, ignore_errors=True)
    cmd = [
        sys.executable, "-m", "PyInstaller", "--clean",
        # -y/--noconfirm：即使上次构建的目录残留也能覆盖，不因目录非空中断。
        "-y",
        "--distpath", str(DIST),
        "--workpath", str(ROOT / "build"),
        str(ROOT / "workmummy.spec"),
    ]
    print("building:", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(ROOT))
    exe = DIST / APP_NAME / f"{APP_NAME}.exe"
    if not exe.exists():
        raise SystemExit(f"构建失败，未找到 {exe}")
    return DIST / APP_NAME


INSTALL_BAT = """@echo off
setlocal
cd /d "%~dp0"
if not exist "workmummy\\workmummy.exe" (
  echo.
  echo  [ERROR] workmummy\\workmummy.exe not found.
  echo  Please extract the ENTIRE zip, then double-click install.bat.
  echo  Do NOT copy workmummy.exe out of the folder - it needs _internal\\ beside it.
  echo.
  pause
  exit /b 1
)

set "LAUNCHER=workmummy\\_internal\\workmummy\\scripts\\wizard_launcher.py"

rem Prefer the graphical wizard. wizard_launcher.py reuses installer's
rem Python-with-tkinter detection (covers uv/venv installs that plain
rem "python"/"py -3" probes miss). Exit code 2 => fall back to CLI.
set "PYCMD="
where python >nul 2>&1
if not errorlevel 1 set "PYCMD=python"
if "%PYCMD%"=="" (
  where py >nul 2>&1
  if not errorlevel 1 set "PYCMD=py"
)
if "%PYCMD%"=="" goto :CLI
"%PYCMD%" "%LAUNCHER%"
if not errorlevel 2 goto :EOF

:CLI

rem Fallback: no tkinter available - command-line install with a clear result.
echo.
echo  [NOTE] GUI wizard unavailable; running command-line install.
"workmummy\\workmummy.exe" install
if errorlevel 1 (
  echo.
  echo  ============================================================
  echo    FAILED - installation did not complete. See output above.
  echo  ============================================================
) else (
  echo.
  echo  ============================================================
  echo    OK: true   -   Workmummy installed
  echo  ============================================================
  echo    Force-quit WorkBuddy and restart it. No other setup needed.
  echo    The cat companion starts automatically at next login.
)
echo.
pause
"""


def pack(source: Path) -> Path:
    """把 onedir 目录打成 zip，顶层附 install.bat 一键安装入口。"""
    out = DIST / ZIP_NAME
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        # 一键安装入口放在 zip 顶层，解压后双击即可，无需手动找 exe。
        zf.writestr("install.bat", INSTALL_BAT.replace("\n", "\r\n"))
        count += 1
        for item in sorted(source.rglob("*")):
            if item.is_file():
                zf.write(item, Path(APP_NAME) / item.relative_to(source))
                count += 1
    print(f"packed {count} files -> {out} ({out.stat().st_size} bytes)")
    return out


def main() -> int:
    try:
        source = build()
    except subprocess.CalledProcessError as exc:
        print(f"PyInstaller 失败，退出码 {exc.returncode}", file=sys.stderr)
        return exc.returncode or 1
    except ImportError:
        print("未安装 PyInstaller，请先执行: pip install pyinstaller", file=sys.stderr)
        return 1
    pack(source)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
