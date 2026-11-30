#!/usr/bin/env python3
"""Workmummy 安装器 / 卸载器：把技能装进 WorkBuddy 并提供可执行的命令行入口。

安装做的事:
    1. 复制技能文件到用户技能目录 ~/.workbuddy/skills/workmummy
    2. 生成命令行入口 workmummy（POSIX: ~/.local/bin/workmummy；Windows: %LOCALAPPDATA%\\Workmummy\\workmummy.cmd）
    3. 写安装记录 ~/.workbuddy/workmummy/install-record.json
    4. Windows 额外：把 bin 目录加入用户 PATH，并注册「应用和功能」卸载项

卸载做的事:
    1. 删除技能目录
    2. 删除命令行入口与 PATH 条目
    3. 删除注册表卸载项与安装记录
    4. 默认保留已下载的模型权重（--purge-models 才提示清理）

不做的事: 不下载模型，不改动 WorkBuddy 的模型配置，不碰用户数据。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SKILL_NAME = "workmummy"
SKILLS_BASE = Path.home() / ".workbuddy" / "skills"
RECORD_DIR = Path.home() / ".workbuddy" / DEFAULT_SKILL_NAME
RECORD_FILE = RECORD_DIR / "install-record.json"
SKIP_DIRS = {".git", ".backup", "__pycache__", "dist", ".venv"}
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Workmummy"


def skill_version() -> str:
    version_file = SKILL_ROOT / "VERSION"
    if version_file.exists():
        return version_file.read_text(encoding="utf-8").strip()
    return "0.0.0"


def copy_skill(target: Path) -> dict[str, Any]:
    """复制技能文件到 target。返回统计信息。"""
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    skipped = 0
    for src in SKILL_ROOT.rglob("*"):
        rel = src.relative_to(SKILL_ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            skipped += 1
            continue
        if src.is_dir():
            continue
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied += 1
    return {"copied": copied, "skipped": skipped, "target": str(target)}


# --------------------------------------------------------------------------
# 命令行入口
# --------------------------------------------------------------------------
def posix_wrapper(skill_dir: Path) -> Path:
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / DEFAULT_SKILL_NAME
    wrapper.write_text(
        "#!/usr/bin/env bash\n"
        "# Workmummy 命令行入口（由 workmummy 安装器生成）\n"
        f'exec "{skill_dir / "bin" / DEFAULT_SKILL_NAME}" "$@"\n',
        encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper


def windows_wrapper(skill_dir: Path) -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    bin_dir = base / DEFAULT_SKILL_NAME
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / f"{DEFAULT_SKILL_NAME}.cmd"
    wrapper.write_text(
        "@echo off\r\n"
        "rem Workmummy 命令行入口（由 workmummy 安装器生成）\r\n"
        f'call "{skill_dir / "bin" / (DEFAULT_SKILL_NAME + ".cmd")}" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n",
        encoding="utf-8")
    return wrapper


def add_to_path_windows(bin_dir: Path) -> tuple[bool, str]:
    try:
        import winreg
    except ImportError:
        return False, "当前平台不是 Windows，跳过 PATH 修改"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment",
                            0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            try:
                current, _ = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current = ""
            parts = [p for p in str(current).split(";") if p]
            if str(bin_dir) in parts:
                return True, "PATH 已包含该目录"
            parts.append(str(bin_dir))
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, ";".join(parts))
            return True, f"已把 {bin_dir} 加入用户 PATH（当前会话需重开终端）"
    except OSError as exc:
        return False, f"修改 PATH 失败: {exc}"


def remove_from_path_windows(bin_dir: Path) -> tuple[bool, str]:
    try:
        import winreg
    except ImportError:
        return False, "非 Windows 平台，跳过"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment",
                            0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            try:
                current, _ = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return True, "PATH 中无该目录"
            parts = [p for p in str(current).split(";") if p and p != str(bin_dir)]
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, ";".join(parts))
            return True, "已从用户 PATH 移除该目录"
    except OSError as exc:
        return False, f"修改 PATH 失败: {exc}"


def write_uninstall_entry(skill_dir: Path, version: str) -> tuple[bool, str]:
    try:
        import winreg
    except ImportError:
        return False, "非 Windows 平台，不注册卸载项"
    uninstaller = skill_dir / "uninstall.ps1"
    command = (f'powershell -NoProfile -ExecutionPolicy Bypass -File "{uninstaller}"')
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ,
                              "Workmummy (WorkBuddy 本地大模型插件)")
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "gjh614223")
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(skill_dir))
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, command)
            winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(skill_dir))
            winreg.SetValueEx(key, "InstallDate", 0, winreg.REG_SZ,
                              time.strftime("%Y%m%d"))
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        return True, "已注册「应用和功能」卸载项"
    except OSError as exc:
        return False, f"注册卸载项失败: {exc}"


def remove_uninstall_entry() -> tuple[bool, str]:
    try:
        import winreg
    except ImportError:
        return False, "非 Windows 平台"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY,
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, "DisplayName")
            winreg.DeleteValue(key, "DisplayVersion")
            winreg.DeleteValue(key, "Publisher")
            winreg.DeleteValue(key, "InstallLocation")
            winreg.DeleteValue(key, "UninstallString")
            winreg.DeleteValue(key, "DisplayIcon")
            winreg.DeleteValue(key, "InstallDate")
            winreg.DeleteValue(key, "NoModify")
            winreg.DeleteValue(key, "NoRepair")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
        return True, "已移除卸载项"
    except FileNotFoundError:
        return True, "卸载项不存在"
    except OSError as exc:
        return False, f"移除卸载项失败: {exc}"


# --------------------------------------------------------------------------
# 安装 / 卸载
# --------------------------------------------------------------------------
def install(args: argparse.Namespace) -> dict[str, Any]:
    target = Path(args.target).expanduser() if args.target else SKILLS_BASE / DEFAULT_SKILL_NAME
    version = skill_version()
    notes: list[str] = []

    if target.exists() and not args.force:
        notes.append(f"目标目录已存在，将覆盖更新：{target}")
    stats = copy_skill(target)
    notes.append(f"已复制 {stats['copied']} 个文件到 {target}")

    if os.name == "nt":
        wrapper = windows_wrapper(target)
        bin_dir = wrapper.parent
    else:
        wrapper = posix_wrapper(target)
        bin_dir = wrapper.parent
    notes.append(f"命令行入口：{wrapper}")

    if args.add_path and os.name == "nt":
        ok, message = add_to_path_windows(bin_dir)
        notes.append(message)

    if os.name == "nt":
        ok, message = write_uninstall_entry(target, version)
        notes.append(message)

    record = {
        "name": DEFAULT_SKILL_NAME,
        "version": version,
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "skill_dir": str(target),
        "wrapper": str(wrapper),
        "source": str(SKILL_ROOT),
        "platform": sys.platform,
    }
    RECORD_DIR.mkdir(parents=True, exist_ok=True)
    RECORD_FILE.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    notes.append(f"安装记录：{RECORD_FILE}")
    notes.append("提示：完全退出 WorkBuddy（含托盘进程）后重启，技能列表才会刷新。")
    return {"ok": True, "version": version, "notes": notes, "record": record}


def uninstall(args: argparse.Namespace) -> dict[str, Any]:
    record: dict[str, Any] = {}
    if RECORD_FILE.exists():
        try:
            record = json.loads(RECORD_FILE.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            record = {}

    skill_dir = Path(args.target).expanduser() if args.target else Path(
        record.get("skill_dir") or (SKILLS_BASE / DEFAULT_SKILL_NAME))
    wrapper = Path(record.get("wrapper")) if record.get("wrapper") else None

    notes: list[str] = []
    if skill_dir.exists():
        notes.append(f"将删除技能目录：{skill_dir}")
    if wrapper and wrapper.exists():
        notes.append(f"将删除命令行入口：{wrapper}")
    notes.append("将移除 PATH 条目与卸载项")
    notes.append("已下载的模型权重默认保留（如需清理请另行执行 ollama rm）")

    if not args.yes:
        return {"ok": False, "confirm_required": True, "notes": notes}

    removed: list[str] = []
    if skill_dir.exists():
        shutil.rmtree(skill_dir, ignore_errors=True)
        removed.append(str(skill_dir))
    if wrapper and wrapper.exists():
        try:
            wrapper.unlink()
            removed.append(str(wrapper))
        except OSError as exc:
            notes.append(f"删除入口失败: {exc}")
    if os.name == "nt":
        if wrapper:
            ok, message = remove_from_path_windows(wrapper.parent)
            notes.append(message)
        ok, message = remove_uninstall_entry()
        notes.append(message)
    if RECORD_FILE.exists():
        try:
            RECORD_FILE.unlink()
            removed.append(str(RECORD_FILE))
        except OSError:
            pass
    return {"ok": True, "removed": removed, "notes": notes}


def status(args: argparse.Namespace) -> dict[str, Any]:
    record: dict[str, Any] = {}
    if RECORD_FILE.exists():
        try:
            record = json.loads(RECORD_FILE.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            record = {}
    skill_dir = Path(record.get("skill_dir") or (SKILLS_BASE / DEFAULT_SKILL_NAME))
    return {
        "installed": (skill_dir / "SKILL.md").exists(),
        "skill_dir": str(skill_dir),
        "version": record.get("version") or (skill_version() if skill_dir.exists() else None),
        "wrapper": record.get("wrapper"),
        "record": str(RECORD_FILE),
        "local_version": skill_version(),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Workmummy 安装器 / 卸载器。")
    sub = parser.add_subparsers(dest="command", required=True)

    p_install = sub.add_parser("install", help="安装技能")
    p_install.add_argument("--target", default=None, help="技能安装目录")
    p_install.add_argument("--force", action="store_true", help="覆盖已存在的安装")
    p_install.add_argument("--add-path", action="store_true", default=True)
    p_install.add_argument("--no-path", dest="add_path", action="store_false")
    p_install.set_defaults(func=install)

    p_uninstall = sub.add_parser("uninstall", help="卸载技能")
    p_uninstall.add_argument("--target", default=None)
    p_uninstall.add_argument("--yes", action="store_true", help="确认执行")
    p_uninstall.set_defaults(func=uninstall)

    p_status = sub.add_parser("status", help="查看安装状态")
    p_status.set_defaults(func=status)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    result = args.func(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", True) else (10 if result.get("confirm_required") else 1)


if __name__ == "__main__":
    raise SystemExit(main())
