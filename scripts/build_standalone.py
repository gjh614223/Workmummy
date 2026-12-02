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


def pack(source: Path) -> Path:
    """把 onedir 目录打成 zip，压缩包内保留 workmummy/ 顶层目录。"""
    out = DIST / ZIP_NAME
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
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
