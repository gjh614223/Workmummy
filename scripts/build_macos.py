#!/usr/bin/env python3
"""构建 Workmummy 的 macOS 源码分发包（tar.gz）。

用法:
    python scripts/build_macos.py

产物:
    dist/workmummy-macos-<VERSION>.tar.gz     macOS 分发包
    dist/workmummy-macos-<VERSION>.sha256     分发包校验和

为什么是源码分发包而不是原生二进制:
    PyInstaller 不支持跨平台编译，无法在 Windows 上产出 macOS 的
    .app / .dmg。macOS 的官方安装路径本就是源码 + install.sh，
    因此本包提供完整源码、统一 LF 换行、可执行权限与一键安装脚本，
    在 macOS 上解压后执行 `bash install.sh --local` 即可完成安装。

与 Windows 版本的关系:
    本包使用独立文件名（workmummy-macos-*），不覆盖、不修改
    dist/workmummy-standalone-win64.zip。
"""
from __future__ import annotations

import hashlib
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
PKG_NAME = f"workmummy-macos-{VERSION}"
ARCHIVE = DIST / f"{PKG_NAME}.tar.gz"
CHECKSUM = DIST / f"{PKG_NAME}.sha256"
TOP_DIR = "workmummy"

# 仅 Windows 需要的产物，不进入 macOS 包。
WIN_ONLY = {
    "install.ps1",
    "uninstall.ps1",
    "bin/workmummy.cmd",
    "workmummy.spec",
    "dist/workmummy-standalone-win64.zip",
}
# .github 为仓库协作配置，非运行时所需。
SKIP_PREFIXES = (".github/",)

# 需要保留可执行权限的文件。
EXECUTABLES = {
    "install.sh",
    "uninstall.sh",
    "bin/workmummy",
}
# 文本文件统一转换为 LF。
TEXT_SUFFIXES = {".py", ".sh", ".md", ".txt", ".json", ".gitattributes", ".gitignore"}
TEXT_NAMES = {"VERSION", "LICENSE", ".gitattributes", ".gitignore"}


def _tracked_files() -> list[str]:
    """从 git 索引读取受跟踪文件，避免把本机构建产物打进包里。"""
    out = subprocess.run(
        ["git", "ls-files"],
        cwd=str(ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    files = []
    for raw in out.stdout.splitlines():
        rel = raw.strip().replace("\\", "/")
        if not rel or rel in WIN_ONLY:
            continue
        if rel.startswith(SKIP_PREFIXES):
            continue
        if not (ROOT / rel).is_file():
            continue
        files.append(rel)
    # 加入新写的 macOS 安装说明（尚未入库时也要打包）。
    guide = "INSTALL-macOS.md"
    if (ROOT / guide).is_file() and guide not in files:
        files.append(guide)
    return sorted(files)


def _normalize(data: bytes, rel: str) -> bytes:
    """把文本文件的 CRLF / CR 统一为 LF；二进制原样返回。"""
    name = Path(rel).name
    suffix = Path(rel).suffix
    is_text = suffix in TEXT_SUFFIXES or name in TEXT_NAMES
    if not is_text:
        return data
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _tarinfo(name: str, size: int, mode: int) -> tarfile.TarInfo:
    ti = tarfile.TarInfo(f"{TOP_DIR}/{name}")
    ti.size = size
    ti.mode = mode
    ti.mtime = 0  # 可复现构建
    ti.uid = 0
    ti.gid = 0
    ti.uname = "workmummy"
    ti.gname = "workmummy"
    return ti


def build() -> tuple[Path, str]:
    DIST.mkdir(parents=True, exist_ok=True)
    files = _tracked_files()
    manifest: list[str] = []
    buf = io.BytesIO()

    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=9) as tf:
        root_info = tarfile.TarInfo(TOP_DIR)
        root_info.type = tarfile.DIRTYPE
        root_info.mode = 0o755
        root_info.mtime = 0
        root_info.uid = root_info.gid = 0
        root_info.uname = root_info.gname = "workmummy"
        tf.addfile(root_info)
        manifest.append(f"{TOP_DIR}/  DIR")

        for rel in files:
            raw = (ROOT / rel).read_bytes()
            data = _normalize(raw, rel)
            mode = 0o755 if rel in EXECUTABLES else 0o644
            tf.addfile(_tarinfo(rel, len(data), mode), io.BytesIO(data))
            digest = hashlib.sha256(data).hexdigest()
            manifest.append(f"{digest}  {TOP_DIR}/{rel}")

        # 包内清单，便于接收方逐文件校验。
        manifest_bytes = ("\n".join(manifest) + "\n").encode("utf-8")
        tf.addfile(_tarinfo("SHA256SUMS", len(manifest_bytes), 0o644),
                   io.BytesIO(manifest_bytes))

    payload = buf.getvalue()
    ARCHIVE.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()
    CHECKSUM.write_text(f"{sha}  {ARCHIVE.name}\n", encoding="utf-8")
    return ARCHIVE, sha


def main() -> int:
    archive, sha = build()
    print(f"built: {archive}")
    print(f"sha256: {sha}")
    print(f"checksum: {CHECKSUM}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
