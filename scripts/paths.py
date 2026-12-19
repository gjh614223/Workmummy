#!/usr/bin/env python3
"""集中路径常量、环境变量名、错误码与事件键（跨文件单一事实源）。

安全约定：
  * 悬浮猫与推理面板只读/写 cat-companion.json，不改 WorkBuddy 自身配置；
  * 模型下载须用户确认；子进程一律走 win_subprocess；
  * 验证环境用 WORKMUMMY_NO_WB_CONTROL=1，绝不触碰真实 WorkBuddy 进程。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from win_subprocess import run_hidden  # noqa: E402

SCRIPT_DIR = Path(__file__).resolve().parent
# WORKMUMMY_SKILL_ROOT 为既有覆盖变量，安装到侧载目录时仍指向真正的技能根。
SKILL_ROOT = Path(
    os.environ.get("WORKMUMMY_SKILL_ROOT") or str(SCRIPT_DIR.parent)
).expanduser().resolve()
SKILLS_BASE = SKILL_ROOT.parent

# 配置文件路径（与 cat_companion.CONFIG_PATH / installer.RECORD_FILE 语义一致）。
CAT_CONFIG = Path.home() / ".workbuddy" / "workmummy" / "cat-companion.json"
CAT_CONFIG_BACKUP = CAT_CONFIG.with_suffix(".json.bak")
RECORD_FILE = Path.home() / ".workbuddy" / "workmummy" / "install-record.json"
MCP_CONFIG = Path.home() / ".workbuddy" / "mcp.json"
MODELS_CONFIG = Path.home() / ".workbuddy" / "workmummy" / "models.json"
STAGE_DIR = Path(
    os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
) / "Workmummy" / "stage"

# model-manager-gui 根目录；允许显式覆盖以适配侧载/隔离目录。
MMG_ROOT = Path(
    os.environ.get("MODEL_MANAGER_GUI_ROOT") or str(SKILLS_BASE / "model-manager-gui")
).expanduser()
MMG_MAIN = MMG_ROOT / "main.py"
CAT_SCRIPT = SCRIPT_DIR / "cat_companion.py"
WIZARD_SCRIPT = SCRIPT_DIR / "install_wizard.py"
DECK_SCRIPT = SCRIPT_DIR / "model_deck.py"

# 环境变量名（既有 + 新增）。
ENV_NO_WB_CONTROL = "WORKMUMMY_NO_WB_CONTROL"
ENV_SKILL_ROOT = "WORKMUMMY_SKILL_ROOT"
ENV_FORCE_APP = "MODEL_MANAGER_GUI_APP"
ENV_GUI_SMOKE = "MODEL_MANAGER_GUI_SMOKE"
ENV_INSTALLER_SMOKE = "MODEL_MANAGER_GUI_INSTALLER_SMOKE"
ENV_PYTHONUTF8 = "PYTHONUTF8"
ENV_PYTHONIOENCODING = "PYTHONIOENCODING"
ENV_INTERACTIVE = "WORKMUMMY_INTERACTIVE"

# 编排阶段（reporter(stage, ok, message) 的合法 stage）。
STAGE_CONFIRM = "confirm"
STAGE_CLOSE_WB = "close_wb"
STAGE_INSTALL = "install"
STAGE_RESTART_WB = "restart_wb"
STAGE_LAUNCH_CAT = "launch_cat"
STAGES = (
    STAGE_CONFIRM,
    STAGE_CLOSE_WB,
    STAGE_INSTALL,
    STAGE_RESTART_WB,
    STAGE_LAUNCH_CAT,
)

# 后台 → GUI 事件键；统一 queue.Queue[tuple[str, bool, Any]] 协议。
EVENT_DONE = "done"
EVENT_ERROR = "error"
EVENT_MODELS = "models"
EVENT_INFER = "infer"
EVENT_INFER_DONE = "infer_done"
EVENT_NOTICE = "notice"

# 退出码：沿用 installer 既有约定，helper 保留原始 returncode 不改写。
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_CONFIRM_REQUIRED = 10

# 单模型推理默认值。
DEFAULT_TIMEOUT_S = 120
DEFAULT_MAX_WORKERS = 4

# 为了让本模块被 runpy 直接执行时也能 import 同目录 helper。
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


_TKINTER_PYTHONW: str | None = None


def has_tkinter(python: Path) -> bool:
    """探测解释器是否带 tkinter。

    悬浮猫 / workmummy / 模型管理器都是 Tk 界面：选到无 tkinter 的解释器
    会表现为「点了没反应」（进程秒退，窗口根本不出现）。
    """
    if getattr(sys, "frozen", False) and python == Path(sys.executable):
        # PyInstaller 冻结场景：exe 内已打包 tkinter，直接可用。
        return True
    probe = python.with_name("python.exe")
    if not probe.exists():
        probe = python
    try:
        result = run_hidden([str(probe), "-c", "import tkinter"], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def pythonw_candidates() -> list[Path]:
    """列出可能的图形解释器（pythonw.exe）候选，按优先级排序。"""
    current = Path(sys.executable)
    candidates: list[Path] = []
    if current.is_file():
        candidates.append(current.with_name("pythonw.exe"))
        # 当前解释器本身若已带 tkinter（悬浮猫进程必然如此），优先复用。
        # 避免 PATH 上无 tkinter 的 pythonw 抢占候选导致误报。
        candidates.append(current)
    found = shutil.which("pythonw")
    if found:
        candidates.append(Path(found))
    local_base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python"
    for ver in ("Python313", "Python312", "Python311", "Python310"):
        candidates.append(local_base / ver / "pythonw.exe")
    uv_base = Path(os.environ.get("APPDATA", "")) / "uv" / "python"
    if uv_base.exists():
        candidates.extend(sorted(uv_base.glob("cpython-3.1*/pythonw.exe")))
    if current.is_file():
        # PyInstaller 冻结场景的兜底：sys.executable 指向 workmummy.exe，
        # 其 launcher 支持把 .py 路径当脚本执行。
        candidates.append(current)
    seen: set[str] = set()
    unique: list[Path] = []
    for candidate in candidates:
        key = os.path.normcase(str(candidate))
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def find_pythonw(require_tkinter: bool = True) -> str | None:
    """找图形解释器 pythonw.exe。

    require_tkinter=True（默认）时只接受能 import tkinter 的解释器——本项目
    的三个入口全是 Tk 界面，用错解释器就是「点了没反应」。
    探测结果进程内缓存，避免重复付出子进程开销。
    """
    global _TKINTER_PYTHONW
    if require_tkinter and _TKINTER_PYTHONW:
        return _TKINTER_PYTHONW

    fallback: str | None = None
    for candidate in pythonw_candidates():
        if not candidate.exists():
            continue
        if not require_tkinter:
            return str(candidate)
        if has_tkinter(candidate):
            _TKINTER_PYTHONW = str(candidate)
            return _TKINTER_PYTHONW
        if fallback is None:
            fallback = str(candidate)
    # 没有带 tkinter 的解释器：仍返回兜底，由调用方报告可读的失败原因。
    return fallback


def restore_existing_window() -> bool:
    """将已存在的 workmummy 窗口从最小化状态还原并置前。

    后台进程受 Windows 前台锁限制，跨进程 SetForegroundWindow 常无效；
    悬浮猫直接调用本函数可可靠还原已有窗口。未找到窗口返回 False。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = user32.FindWindowW(None, "workmummy")
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        flags = 0x0001 | 0x0002 | 0x0040  # NOMOVE | NOSIZE | SHOWWINDOW
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)   # HWND_TOPMOST
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0,
                            flags | 0x0010)                # HWND_NOTOPMOST
        return True
    except Exception:
        return False


def launch_model_manager() -> tuple[bool, str]:
    """复用既有 model-manager-gui（独立窗口，零改动 gui.py/main.py）。

    main.py 已存在 MODEL_MANAGER_GUI_APP=1 钩子，直接设置该环境变量即可
    跳过其自安装器，进入三 Tab 主界面。cwd 指向 GUI 根目录保证
    ``from app import ...`` 可解析。
    """
    if not MMG_MAIN.is_file():
        return False, f"未找到 model-manager-gui/main.py：{MMG_MAIN}"
    python = find_pythonw()
    if not python:
        return False, "未找到图形 Python 解释器，无法打开模型管理器。"
    if not has_tkinter(Path(python)):
        return False, ("未找到带 tkinter 的 Python 解释器，无法打开模型管理器"
                       "（请安装官方 Python 或让安装器补装）。")
    env = {**os.environ, ENV_FORCE_APP: "1"}
    try:
        from win_subprocess import spawn_detached

        spawn_detached([python, str(MMG_MAIN)], env=env, cwd=str(MMG_ROOT))
    except OSError as exc:
        return False, f"模型管理器启动失败：{exc}"
    return True, "🗂 模型管理器已打开。"


def launch_model_deck(tab: str = "",
                      python: str | None = None) -> tuple[bool, str]:
    """打开 workmummy 主窗口（桌面应用，桌面图标指向的也是它）。

    重复启动不会开出第二个窗口：workmummy 会自行聚焦已有实例。
    tab 可指定打开后定位的页签（如 "tasks" = 下载管理界面）。
    python 可由调用方显式传入：悬浮猫进程本身已运行 tkinter，直接复用
    sys.executable 可避免二次探测被错误候选抢占。
    """
    if not DECK_SCRIPT.is_file():
        return False, f"未找到 workmummy 脚本：{DECK_SCRIPT}"
    if python:
        py = python
        if not Path(py).exists():
            return False, f"指定的 Python 解释器不存在：{py}"
    else:
        found = find_pythonw()
        if not found:
            return False, "未找到图形 Python 解释器，无法打开 workmummy。"
        if not has_tkinter(Path(found)):
            return False, ("未找到带 tkinter 的 Python 解释器，无法打开 workmummy"
                           "（请安装官方 Python 或让安装器补装）。")
        py = found
    try:
        from win_subprocess import spawn_detached

        args = [py, str(DECK_SCRIPT)]
        if tab:
            args.append(f"--tab={tab}")
        spawn_detached(args, cwd=str(SCRIPT_DIR))
    except OSError as exc:
        return False, f"workmummy 启动失败：{exc}"
    return True, "🗂 workmummy 已打开。"
