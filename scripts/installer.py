#!/usr/bin/env python3
"""Workmummy 安装器 / 卸载器：把技能装进 WorkBuddy 并提供可执行的命令行入口。

安装做的事:
    1. 复制技能文件到用户技能目录 ~/.workbuddy/skills/workmummy
    2. 生成命令行入口 workmummy（POSIX: ~/.local/bin/workmummy；Windows: %LOCALAPPDATA%\\workmummy\\workmummy.cmd）
    3. 写安装记录 ~/.workbuddy/workmummy/install-record.json
    4. Windows 额外：把 bin 目录加入用户 PATH，并注册「应用和功能」卸载项
    5. 注册 MCP 服务器 ~/.workbuddy/mcp.json，使 WorkBuddy 主进程自动加载
       内置的模型下载管理界面（注册失败不阻断安装）

卸载做的事:
    1. 删除技能目录
    2. 删除命令行入口与 PATH 条目
    3. 删除注册表卸载项、MCP 注册与安装记录
    4. 默认保留已下载的模型权重（--purge-models 才提示清理）

作用域规则（重要）:
    命令行入口 / PATH 条目 / 注册表卸载项 / 安装记录 这四项「全局副作用」只属于
    一份当前安装。判定:
      * 未指定 --target                -> 操作安装记录指向的那份安装（清理全局副作用）
      * --target == 记录中的 skill_dir -> 当前安装本体（清理全局副作用）
      * --target == 默认技能目录       -> 当前安装本体（清理全局副作用）
      * --target 为其它目录（侧载）    -> 只删除该目录，绝不触碰全局副作用
    这样对临时目录做安装/卸载往返测试时，不会误删真实安装的入口与卸载项。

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
# 正在运行时会被系统锁定的文件类型：可执行程序本体和它已加载的运行库。
LOCKED_TOLERATED_SUFFIXES = {".exe", ".dll", ".pyd"}
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Workmummy"


def skill_version() -> str:
    version_file = SKILL_ROOT / "VERSION"
    if version_file.exists():
        return version_file.read_text(encoding="utf-8").strip()
    return "0.0.0"


# --------------------------------------------------------------------------
# 作用域：全局副作用只属于「当前安装」这一份
# --------------------------------------------------------------------------
def canonical_skill_dir() -> Path:
    """默认技能目录 ~/.workbuddy/skills/workmummy。"""
    return SKILLS_BASE / DEFAULT_SKILL_NAME


def _norm_path(path: Path) -> str:
    """归一化路径用于比较（Windows 下大小写不敏感，且消除相对路径写法差异）。"""
    try:
        return os.path.normcase(os.path.abspath(str(path)))
    except OSError:
        return str(path)


def load_record() -> dict[str, Any]:
    """读取安装记录；不存在或损坏时返回空字典。"""
    if not RECORD_FILE.exists():
        return {}
    try:
        data = json.loads(RECORD_FILE.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def resolve_scope(target: str | None, record: dict[str, Any]) -> tuple[Path, bool]:
    """返回 (技能目录, 是否管理全局副作用)。

    判定规则见模块 docstring。核心约束：对非当前安装的目录执行安装/卸载时，
    绝不删除命令行入口、PATH 条目、注册表卸载项和安装记录。
    """
    record_dir = record.get("skill_dir")

    if target:
        skill_dir = Path(target).expanduser()
    elif record_dir:
        skill_dir = Path(record_dir)
    else:
        skill_dir = canonical_skill_dir()

    if not target:
        # 未指定目标：操作安装记录指向的那份安装
        return skill_dir, True
    if record_dir and _norm_path(Path(record_dir)) == _norm_path(skill_dir):
        return skill_dir, True
    if _norm_path(skill_dir) == _norm_path(canonical_skill_dir()):
        return skill_dir, True
    return skill_dir, False


def default_wrapper_path() -> Path:
    """当前平台的默认命令行入口路径（与 install() 生成的位置一致）。"""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / DEFAULT_SKILL_NAME / f"{DEFAULT_SKILL_NAME}.cmd"
    return Path.home() / ".local" / "bin" / DEFAULT_SKILL_NAME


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
        # 源与目标是同一个文件时直接跳过：从独立程序运行时，安装器读的就是
        # 已安装技能目录里的脚本，再把它复制回自己会因文件占用而失败。
        try:
            if src.resolve() == dest.resolve():
                skipped += 1
                continue
        except OSError:
            pass
        try:
            shutil.copy2(src, dest)
            copied += 1
        except OSError as exc:
            # Windows 会锁定正在运行的 exe 以及它已加载的 DLL/PYD，无法覆盖。
            # 这些文件属于独立程序自身，跳过即可：本次安装用新文件，其余保持
            # 旧版本，下次安装（程序未运行时）再补齐。
            if rel.suffix.lower() in LOCKED_TOLERATED_SUFFIXES:
                skipped += 1
                continue
            raise exc
    return {"copied": copied, "skipped": skipped, "target": str(target)}


STANDALONE_DIR_NAME = "workmummy-standalone"


def standalone_source_dir() -> Path | None:
    """定位独立程序的源目录。

    构建产物是 onedir 布局：dist/workmummy/workmummy.exe 与同级的
    _internal/ 运行库目录。onefile 布局则只有一个 exe 文件。
    """
    if getattr(sys, "frozen", False):
        # 冻结运行时 sys.executable 指向 exe 自身；onedir 下它与 _internal/ 同级，
        # 所以整个可分发单元就是 exe 所在的目录。
        return Path(sys.executable).parent
    dist = SKILL_ROOT / "dist"
    onedir = dist / DEFAULT_SKILL_NAME
    if (onedir / f"{DEFAULT_SKILL_NAME}.exe").exists():
        return onedir
    if (dist / f"{DEFAULT_SKILL_NAME}.exe").exists():
        return dist / f"{DEFAULT_SKILL_NAME}.exe"
    return None


def _copy_standalone(source: Path, dest: Path) -> tuple[bool, str]:
    """把独立程序复制到 dest，覆盖旧版本。

    dest 可能是"上一版遗留的同名单文件"（例如旧的单文件 workmummy.exe），
    这时必须先删掉同名文件才能建目录。
    """
    if dest.exists() and not dest.is_dir():
        try:
            dest.unlink()
        except OSError:
            pass
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(source, dest, dirs_exist_ok=True)
        return True, f"独立程序：{dest / (DEFAULT_SKILL_NAME + '.exe')}"
    except (OSError, shutil.Error) as exc:
        # 目标里可能有正在运行的独立程序，其 exe 与已加载的 DLL 会被系统锁定。
        # 逐文件覆盖：能覆盖的先覆盖，被占用的保留旧版本，下次安装再补齐。
        copied = 0
        failed = 0
        for item in source.rglob("*"):
            if item.is_dir():
                continue
            target_item = dest / item.relative_to(source)
            target_item.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(item, target_item)
                copied += 1
            except OSError:
                failed += 1
        if copied:
            note = f"独立程序：{dest / (DEFAULT_SKILL_NAME + '.exe')}"
            if failed:
                note += f"（{failed} 个运行中的文件未更新，下次安装补齐）"
            return True, note
        return False, f"独立程序分发失败（目标可能被占用，请关闭正在运行的 workmummy 后重试）：{exc}"


def distribute_standalone_exe(target: Path) -> tuple[bool, str]:
    """把独立程序分发到技能 bin 目录。

    dist/ 在复制技能文件时被跳过（构建产物不该污染源码树），但用户双击
    exe 时用的是技能目录里的那份。这里显式补齐，并保持与构建产物一致。

    onedir 布局必须整目录复制：exe 依赖同级的 _internal/ 运行库，单独
    复制 exe 会因为缺少 DLL 而无法启动。
    """
    source = standalone_source_dir()
    if source is None:
        return False, "未找到独立程序（dist/ 下无构建产物），跳过分发"
    dest = target / "bin" / STANDALONE_DIR_NAME
    if source.is_dir():
        # 清掉旧版单文件布局的残留，避免用户双击到无法启动的旧 exe。
        legacy = target / "bin" / f"{DEFAULT_SKILL_NAME}.exe"
        if legacy.exists():
            try:
                legacy.unlink()
            except OSError:
                pass
        return _copy_standalone(source, dest)
    dest_file = target / "bin" / f"{DEFAULT_SKILL_NAME}.exe"
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest_file)
    return True, f"独立程序：{dest_file}"


def distribute_standalone_exe_to(bin_dir: Path) -> tuple[bool, str]:
    """把独立程序复制到指定的 bin 目录（用于 PATH 入口目录）。"""
    source = standalone_source_dir()
    if source is None:
        return False, "未找到独立程序，跳过 PATH 目录分发"
    if source.is_dir():
        dest = bin_dir / STANDALONE_DIR_NAME
        legacy = bin_dir / f"{DEFAULT_SKILL_NAME}.exe"
        if legacy.exists():
            try:
                legacy.unlink()
            except OSError:
                pass
        return _copy_standalone(source, dest)
    dest_file = bin_dir / f"{DEFAULT_SKILL_NAME}.exe"
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest_file)
    return True, f"独立程序：{dest_file}"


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


def remove_uninstall_entry(expected_location: str | None = None) -> tuple[bool, str]:
    """移除「应用和功能」卸载项。

    expected_location 不为空时，先核对注册表里的 InstallLocation 是否与本次
    卸载目标一致；不一致说明卸载项属于另一份安装，一律保留。
    """
    try:
        import winreg
    except ImportError:
        return False, "非 Windows 平台"
    values = ("DisplayName", "DisplayVersion", "Publisher", "InstallLocation",
              "UninstallString", "DisplayIcon", "InstallDate", "NoModify", "NoRepair")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY,
                            0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            if expected_location:
                try:
                    actual, _ = winreg.QueryValueEx(key, "InstallLocation")
                except FileNotFoundError:
                    actual = ""
                if actual and str(actual) != str(expected_location):
                    return False, (f"卸载项指向 {actual}，与本次目标 "
                                   f"{expected_location} 不一致，已保留")
            for name in values:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
        except FileNotFoundError:
            pass
        return True, "已移除卸载项"
    except FileNotFoundError:
        return True, "卸载项不存在"
    except OSError as exc:
        return False, f"移除卸载项失败: {exc}"


# --------------------------------------------------------------------------
# MCP 服务器注册：让 WorkBuddy 主进程自动加载内置下载管理界面
# --------------------------------------------------------------------------
def mcp_config_path() -> Path:
    return Path.home() / ".workbuddy" / "mcp.json"


# --------------------------------------------------------------------------
# 🐱 悬浮助手自启：把 cat_companion.py 注册到 Windows 启动文件夹
# --------------------------------------------------------------------------
CAT_STARTUP_NAME = "WorkmummyCat.vbs"


def _tkinter_python() -> str | None:
    """找一个带 tkinter 的 Python 解释器来跑悬浮窗。

    WorkBuddy 内置 Python 通常不带 tkinter，因此按候选列表探测，选第一个
    能 `import tkinter` 的解释器。返回绝对路径或 None。
    """
    import subprocess

    candidates: list[str] = []
    current = Path(sys.executable)
    if current.suffix.lower() != ".exe" and current.exists():
        candidates.append(str(current))
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    # 常见用户级安装路径（具体解释器，优先于 py 启动器，避免版本漂移）。
    for ver in ("Python313", "Python312", "Python311", "Python310"):
        candidates.append(
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / ver / "python.exe")
        )
    # uv 管理的解释器
    uv_base = Path(os.environ.get("APPDATA", "")) / "uv" / "python"
    if uv_base.exists():
        candidates.extend(str(p / "python.exe") for p in uv_base.glob("cpython-3.1*") if (p / "python.exe").exists())
    # py 启动器放最后兜底。
    py_launcher = shutil.which("py")
    if py_launcher:
        candidates.append(py_launcher)
    seen: set[str] = set()
    for path in candidates:
        norm = os.path.normcase(path)
        if norm in seen or not Path(path).exists():
            continue
        seen.add(norm)
        try:
            probe = subprocess.run(
                [path, "-c", "import tkinter"],
                capture_output=True, timeout=8,
            )
            if probe.returncode == 0:
                return path
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _startup_dir() -> Path | None:
    """Windows 用户启动文件夹（当前用户，无需管理员权限）。"""
    if os.name != "nt":
        return None
    base = Path(os.environ.get("APPDATA", ""))
    if not base:
        return None
    path = base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return path if path.exists() else None


def _write_wsh_script(path: Path, content: str) -> tuple[bool, str]:
    """写 Windows Script Host 脚本，编码必须让 WSH 能正确解析。

    WSH 不认 UTF-8 with BOM（会报 800A0408 语法错误）。因此：
      * 纯 ASCII 内容 → 直接写 ASCII，无 BOM；
      * 含非 ASCII（中文用户名等）→ 写 UTF-16LE + BOM，WSH 能识别。
    """
    try:
        if content.isascii():
            path.write_bytes(content.encode("ascii"))
            return True, f"已写入 {path}（ASCII，无 BOM）"
        path.write_bytes(b"\xff\xfe" + content.encode("utf-16-le"))
        return True, f"已写入 {path}（UTF-16LE BOM）"
    except OSError as exc:
        return False, f"写入启动脚本失败：{exc}"


def register_cat_companion(skill_dir: Path) -> tuple[bool, str]:
    """注册 🐱 悬浮助手开机自启（Windows 启动文件夹，静默 VBS）。"""
    startup = _startup_dir()
    if startup is None:
        return False, "非 Windows 或启动文件夹不存在，跳过悬浮助手自启"
    script = skill_dir / "scripts" / "cat_companion.py"
    if not script.exists():
        return False, "未找到 cat_companion.py，跳过悬浮助手自启"
    py = _tkinter_python()
    if not py:
        return False, "未找到带 tkinter 的 Python，悬浮助手需手动启动（不影响技能安装）"
    vbs = startup / CAT_STARTUP_NAME
    # 用 WScript.Shell 静默启动，避免每次登录弹出黑窗。
    content = (
        'Set ws = CreateObject("Wscript.Shell")\n'
        f'ws.Run """{py}"" ""{script}""", 0, False\n'
    )
    ok, message = _write_wsh_script(vbs, content)
    if not ok:
        return False, f"悬浮助手自启注册失败（不影响安装）：{message}"
    return True, f"🐱 悬浮助手已设为开机自启：{vbs}"


def unregister_cat_companion() -> tuple[bool, str]:
    """移除 🐱 悬浮助手开机自启项。"""
    startup = _startup_dir()
    if startup is None:
        return True, "无需移除悬浮助手自启（非 Windows）"
    vbs = startup / CAT_STARTUP_NAME
    try:
        if vbs.exists():
            vbs.unlink()
            return True, f"已移除悬浮助手自启：{vbs}"
        return True, "悬浮助手自启项不存在，无需移除"
    except OSError as exc:
        return False, f"移除悬浮助手自启失败：{exc}"


def register_desktop_app(skill_dir: Path) -> tuple[bool, str]:
    """创建桌面与开始菜单快捷方式（带图标），供双击启动 workmummy。"""
    try:
        import desktop_shortcut
    except ImportError as exc:
        return False, f"未找到 desktop_shortcut.py，跳过桌面图标（{exc}）"
    try:
        result = desktop_shortcut.install_desktop_entry(skill_dir)
    except Exception as exc:  # 图标/快捷方式失败不阻断安装
        return False, f"桌面快捷方式创建失败（不影响安装）：{exc}"
    notes = result.get("notes", [])
    detail = "；".join(str(note) for note in notes[:3])
    return bool(result.get("ok")), f"{result.get('message', '')}。{detail}"


def unregister_desktop_app(skill_dir: Path) -> tuple[bool, str]:
    """移除桌面与开始菜单快捷方式。"""
    try:
        import desktop_shortcut
    except ImportError:
        return True, "未找到 desktop_shortcut.py，无需移除桌面图标"
    try:
        result = desktop_shortcut.uninstall_desktop_entry(skill_dir)
    except Exception as exc:
        return False, f"移除桌面快捷方式失败：{exc}"
    return True, result.get("message", "已移除桌面快捷方式")


def _python_executable() -> str:
    """选一个稳定的解释器路径写进 MCP 配置。

    优先用当前运行的解释器，它一定是可用的绝对路径。若是 PyInstaller 冻结的
    exe（sys.executable 指向 exe 自身），则退回系统里可找到的 python。
    """
    current = Path(sys.executable)
    if current.exists() and current.suffix.lower() != ".exe":
        return str(current)
    for candidate in ("python", "python3"):
        found = shutil.which(candidate)
        if found:
            return found
    return str(current)


def register_mcp_server(skill_dir: Path) -> tuple[bool, str]:
    """把 workmummy MCP 服务器写入 ~/.workbuddy/mcp.json。

    只增删 mcpServers.workmummy 这一个键，其余条目原样保留。写入前先备份。
    失败不阻断安装：MCP 只是增强能力，缺失时技能仍可正常工作。
    """
    config = mcp_config_path()
    script = skill_dir / "scripts" / "model_manager_mcp.py"
    if not script.exists():
        return False, f"未找到 MCP 脚本，跳过注册: {script}"

    data: dict[str, Any] = {}
    if config.exists():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return False, f"读取 {config} 失败，跳过 MCP 注册: {exc}"
        if not isinstance(data, dict):
            return False, f"{config} 格式异常，跳过 MCP 注册"
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        return False, f"{config} 的 mcpServers 字段异常，跳过 MCP 注册"

    servers[DEFAULT_SKILL_NAME] = {
        "command": _python_executable(),
        "args": [str(script)],
        "env": {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    }

    try:
        config.parent.mkdir(parents=True, exist_ok=True)
        backup = None
        if config.exists():
            backup = config.with_suffix(config.suffix + ".bak")
            try:
                shutil.copy2(config, backup)
            except OSError:
                backup = None
        config.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    except OSError as exc:
        return False, f"写入 {config} 失败: {exc}"

    message = f"已注册 MCP 服务器（{config}）"
    if backup:
        message += f"，原配置已备份到 {backup.name}"
    message += "；完全退出 WorkBuddy（含托盘进程）后重启生效"
    return True, message


def unregister_mcp_server() -> tuple[bool, str]:
    """从 ~/.workbuddy/mcp.json 移除 workmummy 条目，其余条目保持不变。"""
    config = mcp_config_path()
    if not config.exists():
        return True, "mcp.json 不存在，无需清理 MCP 注册"
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"读取 {config} 失败: {exc}"
    if not isinstance(data, dict):
        return False, f"{config} 格式异常，未做修改"
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or DEFAULT_SKILL_NAME not in servers:
        return True, "未找到 workmummy MCP 条目，无需清理"
    servers.pop(DEFAULT_SKILL_NAME, None)
    try:
        config.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    except OSError as exc:
        return False, f"写入 {config} 失败: {exc}"
    return True, "已移除 workmummy MCP 注册"


# --------------------------------------------------------------------------
# 安装 / 卸载
# --------------------------------------------------------------------------
def install(args: argparse.Namespace) -> dict[str, Any]:
    record = load_record()
    target, manage_global = resolve_scope(args.target, record)
    version = skill_version()
    notes: list[str] = []

    if target.exists() and not args.force:
        notes.append(f"目标目录已存在，将覆盖更新：{target}")
    stats = copy_skill(target)
    notes.append(f"已复制 {stats['copied']} 个文件到 {target}")

    ok, message = distribute_standalone_exe(target)
    notes.append(message)

    wrapper: Path | None = None
    new_record: dict[str, Any] = {}
    if manage_global:
        if os.name == "nt":
            wrapper = windows_wrapper(target)
            bin_dir = wrapper.parent
        else:
            wrapper = posix_wrapper(target)
            bin_dir = wrapper.parent
        notes.append(f"命令行入口：{wrapper}")

        if os.name == "nt":
            # PATH 入口目录里也放一份独立 exe，方便用户直接双击使用，
            # 并保证它与本次安装的技能内容一致。
            ok, message = distribute_standalone_exe_to(bin_dir)
            notes.append(message)

        if args.add_path and os.name == "nt":
            ok, message = add_to_path_windows(bin_dir)
            notes.append(message)

        ok, message = write_uninstall_entry(target, version)
        notes.append(message)

        # 注册 MCP 服务器，让 WorkBuddy 主进程自动加载内置下载管理界面。
        # 注册失败不阻断安装：技能本体仍可正常使用。
        ok, message = register_mcp_server(target)
        notes.append(message)

        # 注册 🐱 悬浮助手开机自启（失败不阻断安装）。
        ok, message = register_cat_companion(target)
        notes.append(message)

        # 创建桌面图标与开始菜单入口（失败不阻断安装）。
        ok, message = register_desktop_app(target)
        notes.append(message)
    else:
        entry = target / "bin" / (f"{DEFAULT_SKILL_NAME}.cmd" if os.name == "nt"
                                  else DEFAULT_SKILL_NAME)
        notes.append("侧载安装：未改动全局命令行入口 / PATH / 「应用和功能」卸载项")
        notes.append(f"本副本的命令行入口：{entry}")

    if manage_global:
        new_record = {
            "name": DEFAULT_SKILL_NAME,
            "version": version,
            "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "skill_dir": str(target),
            "wrapper": str(wrapper) if wrapper else None,
            "source": str(SKILL_ROOT),
            "platform": sys.platform,
        }
        RECORD_DIR.mkdir(parents=True, exist_ok=True)
        RECORD_FILE.write_text(json.dumps(new_record, ensure_ascii=False, indent=2),
                               encoding="utf-8")
        notes.append(f"安装记录：{RECORD_FILE}")
    notes.append("完成：强制退出 WorkBuddy 后重新启动即可，无需其他手动配置。")
    return {"ok": True, "version": version, "scope": "global" if manage_global else "side-load",
            "notes": notes, "record": new_record if manage_global else record}


def _remove_tree(path: Path) -> tuple[bool, str]:
    """删除目录树；失败时如实报告（不静默吞掉错误）。"""
    try:
        shutil.rmtree(path)
    except OSError as exc:
        return False, f"删除目录失败 {path}: {exc}"
    return True, f"已删除目录 {path}"


def uninstall(args: argparse.Namespace) -> dict[str, Any]:
    record = load_record()
    skill_dir, manage_global = resolve_scope(args.target, record)
    scope = "global" if manage_global else "target-only"

    wrapper: Path | None = None
    if manage_global:
        raw_wrapper = record.get("wrapper")
        wrapper = Path(raw_wrapper) if raw_wrapper else default_wrapper_path()

    notes: list[str] = []
    if skill_dir.exists():
        notes.append(f"将删除技能目录：{skill_dir}")
    if manage_global:
        if wrapper and wrapper.exists():
            notes.append(f"将删除命令行入口：{wrapper}")
        notes.append("将移除 PATH 条目与「应用和功能」卸载项")
    else:
        notes.append("仅删除该目录，不影响当前安装的命令行入口 / PATH / 卸载项")
    notes.append("已下载的模型权重默认保留（如需清理请另行执行 ollama rm）")

    if not args.yes:
        return {"ok": False, "confirm_required": True, "scope": scope, "notes": notes}

    removed: list[str] = []
    errors: list[str] = []

    if manage_global:
        # 先注销 MCP 注册，再删技能目录。顺序很重要：注销逻辑依赖本文件，
        # 目录一旦删除就无法再执行这一步。
        ok, message = unregister_mcp_server()
        notes.append(message)
        # 移除 🐱 悬浮助手自启项。
        ok, message = unregister_cat_companion()
        notes.append(message)
        # 移除桌面与开始菜单快捷方式（图标文件随技能目录一起删除）。
        ok, message = unregister_desktop_app(skill_dir)
        notes.append(message)

    if skill_dir.exists():
        ok, message = _remove_tree(skill_dir)
        if ok:
            removed.append(str(skill_dir))
        else:
            errors.append(message)

    if manage_global:
        if wrapper and wrapper.exists():
            try:
                wrapper.unlink()
                removed.append(str(wrapper))
            except OSError as exc:
                errors.append(f"删除命令行入口失败: {exc}")
        if os.name == "nt":
            if wrapper:
                ok, message = remove_from_path_windows(wrapper.parent)
                notes.append(message)
            ok, message = remove_uninstall_entry(expected_location=str(skill_dir))
            notes.append(message)
        if RECORD_FILE.exists():
            try:
                RECORD_FILE.unlink()
                removed.append(str(RECORD_FILE))
            except OSError as exc:
                errors.append(f"删除安装记录失败: {exc}")

    result: dict[str, Any] = {"ok": not errors, "removed": removed, "notes": notes,
                               "scope": scope}
    if errors:
        result["errors"] = errors
    return result


def status(args: argparse.Namespace) -> dict[str, Any]:
    record = load_record()
    skill_dir, manage_global = resolve_scope(None, record)
    wrapper_raw = record.get("wrapper")
    wrapper = Path(wrapper_raw) if wrapper_raw else default_wrapper_path()
    return {
        "installed": (skill_dir / "SKILL.md").exists(),
        "skill_dir": str(skill_dir),
        "version": record.get("version") or (skill_version() if skill_dir.exists() else None),
        "wrapper": str(wrapper),
        "wrapper_exists": wrapper.exists(),
        "record": str(RECORD_FILE),
        "record_exists": RECORD_FILE.exists(),
        "local_version": skill_version(),
        "scope": "global" if manage_global else "target-only",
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
