#!/usr/bin/env python3
"""🐱 WorkBuddy 桌面悬浮助手 —— 本地模型池管理器。

一个始终置顶、可随时点击的猫咪悬浮窗。点击弹出菜单即可：
  * 查看当前主模型 / 运行中模型 / 备用池
  * 切换主模型（从备用池或已下载模型中选择）
  * 停止当前运行中的模型（ollama stop）
  * 加载其他模型（ollama pull，后台执行，进度可见）
  * 把模型加入/移出备用池（联合多模型待命、随时切换）
  * 打开 workmummy（桌面应用：硬件匹配推荐、版本查询、下载、进度、布置、配置）
  * 打开多模型推理面板

设计约束:
  * 纯标准库 tkinter + ollama CLI，无第三方依赖。
  * 配置存 ~/.workbuddy/workmummy/cat-companion.json，结构:
        {"primary": "qwen3:0.6b", "pool": ["qwen3:0.6b", "my-codex:latest"]}
  * 不改动 WorkBuddy 自身配置；只管理 Ollama 模型与本地配置。
  * 与 WorkBuddy 紧密绑定：猫固定停靠主窗口右上角，随窗口移动/缩放；
    WorkBuddy 最小化/关闭/找不到窗口时自动隐藏，不出现在桌面；位置不再变化。
  * 单击/右键猫咪图标弹出模型池对话框；菜单内可退出。
  * 弹窗必须给得出结果：每次操作都在菜单顶部留下状态行，下载时显示实时百分比。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

# Windows API：定位 WorkBuddy 窗口 + 点击外部关闭（仅标准库 ctypes）。
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _USER32 = ctypes.WinDLL("user32", use_last_error=True)

    class _RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    _ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _workbuddy_window_rect() -> tuple[int, int, int, int] | None:
        """返回 WorkBuddy 主窗口 (left, top, width, height)，未找到/最小化返回 None。

        事实边界：Tkinter 无法读取 Electron 输入框的屏幕坐标；此处仅取窗口矩形，
        猫固定停靠在该窗口右上角（见 _default_topright）。
        最小化窗口（IsIconic）视为不可见：悬浮猫随之隐藏，不出现在桌面上。
        """
        found: list[tuple[int, int, int, int]] = []

        def callback(hwnd: Any, _lparam: Any) -> bool:
            if not _USER32.IsWindowVisible(hwnd):
                return True
            if _USER32.IsIconic(hwnd):  # 最小化：不算「WorkBuddy 页面可见」
                return True
            length = _USER32.GetWindowTextLengthW(hwnd)
            if not length:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            _USER32.GetWindowTextW(hwnd, buf, length + 1)
            if "workbuddy" in buf.value.lower():
                rect = _RECT()
                if _USER32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    width = rect.right - rect.left
                    height = rect.bottom - rect.top
                    # 排除自身 Tk 窗口与过小窗口（弹出层/通知），只认主窗口。
                    if width < 400 or height < 300:
                        return True
                    found.append((rect.left, rect.top, width, height))
            return True

        try:
            _USER32.EnumWindows(_ENUM_PROC(callback), 0)
        except Exception:
            return None
        # 多个匹配时取面积最大的（通常是主窗口）。
        return max(found, key=lambda r: r[2] * r[3]) if found else None

    def _pointer_and_button() -> tuple[int, int, bool]:
        """返回 (屏幕x, 屏幕y, 左键是否按下)。"""
        pt = wintypes.POINT()
        _USER32.GetCursorPos(ctypes.byref(pt))
        pressed = bool(_USER32.GetAsyncKeyState(0x01) & 0x8000)  # VK_LBUTTON
        return pt.x, pt.y, pressed
else:
    _USER32 = None

    def _workbuddy_window_rect() -> tuple[int, int, int, int] | None:
        return None

    def _pointer_and_button() -> tuple[int, int, bool]:
        return 0, 0, False

# 同目录 helper：集中路径 + 后台无窗口子进程。
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402
import bundle_lifecycle  # noqa: E402
from win_subprocess import run_hidden  # noqa: E402

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_CONTROL_RE = re.compile(r"[\r\x00-\x08\x0b\x0c\x0e-\x1f\u2580-\u259f\u2800-\u28ff]")
_PROGRESS_RE = re.compile(r"(\d{1,3})%")
_SPEED_RE = re.compile(r"([0-9.]+)\s*(B|KB|MB|GB)/s", re.IGNORECASE)


def _clean(text: str) -> str:
    """Strip Ollama's ANSI codes, spinners and progress-bar blocks from output."""
    text = _ANSI_RE.sub("", text)
    text = _CONTROL_RE.sub(" ", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())

CONFIG_PATH = paths.CAT_CONFIG

# 单实例互斥量：确保桌面上始终只有一个悬浮猫。句柄必须持有到进程结束，
# 否则互斥量被 GC 释放，锁就失效了。
_SINGLE_INSTANCE_MUTEX = None
_MUTEX_NAME = "Local\\WorkmummyCatCompanionSingleInstance"


def acquire_single_instance() -> bool:
    """获取桌面单实例锁。返回 True 表示本进程是唯一实例。

    已有实例在运行（ERROR_ALREADY_EXISTS）时返回 False，调用方应直接退出，
    避免出现多个猫头像。非 Windows 或无 ctypes 时降级为放行。
    """
    global _SINGLE_INSTANCE_MUTEX
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p
        ]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle(handle)
            return False
        _SINGLE_INSTANCE_MUTEX = handle  # 持有引用，进程存活期间不释放
        return True
    except Exception:
        return True


# ---------------------------------------------------------------------------
# 配置：完整 dict 往返，未知字段保留，写前备份（不破坏旧格式）
# ---------------------------------------------------------------------------
def load_config() -> dict[str, Any]:
    """返回完整配置 dict；仅规范 primary/pool 类型，其余字段原样保留。"""
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                result = dict(data)
                raw_primary = result.get("primary", "")
                result["primary"] = str(raw_primary) if isinstance(
                    raw_primary, (str, int, float)
                ) else ""
                raw_pool = result.get("pool", [])
                result["pool"] = [str(item) for item in raw_pool
                                  if isinstance(item, (str, int, float))] \
                    if isinstance(raw_pool, (list, tuple)) else []
                return result
    except (OSError, ValueError):
        pass
    return {"primary": "", "pool": []}


def save_config(data: dict[str, Any]) -> None:
    """写前备份 cat-companion.json.bak，原样写回完整 dict。"""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists():
        shutil.copy2(CONFIG_PATH, CONFIG_PATH.with_suffix(".json.bak"))
    CONFIG_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Ollama 交互
# ---------------------------------------------------------------------------
def find_ollama() -> str | None:
    from shutil import which
    exe = which("ollama")
    if exe:
        return exe
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
        Path("C:/Program Files/Ollama/ollama.exe"),
        Path.home() / ".ollama" / "bin" / "ollama",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def run_ollama(args: list[str], timeout: int = 30) -> tuple[int, str]:
    exe = find_ollama()
    if not exe:
        return 127, "未找到 Ollama，请先安装 Ollama。"
    try:
        proc = run_hidden([exe, *args], timeout=timeout)
        return proc.returncode, _clean(proc.stdout or proc.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "命令超时。"
    except OSError as exc:
        return 1, str(exc)


def start_pull(name: str, on_progress: Any = None) -> tuple[int, str]:
    """后台拉取模型；on_progress(percent, speed, line) 实时回传进度。"""
    exe = find_ollama()
    if not exe:
        return 127, "未找到 Ollama，请先安装 Ollama。"
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.Popen(
            [exe, "pull", name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=creationflags,
        )
    except OSError as exc:
        return 1, str(exc)
    percent = 0.0
    speed = ""
    tail: list[str] = []
    assert process.stdout is not None
    for raw in process.stdout:
        line = _clean(raw)
        if not line:
            continue
        tail.append(line)
        del tail[:-5]
        match = _PROGRESS_RE.search(line)
        if match:
            percent = min(100.0, float(match.group(1)))
        speed_match = _SPEED_RE.search(line)
        if speed_match:
            speed = f"{speed_match.group(1)} {speed_match.group(2).upper()}/s"
        if on_progress is not None:
            try:
                on_progress(percent, speed, line)
            except Exception:
                pass
    code = process.wait()
    return code, ("\n".join(tail) if tail else "")


def list_models() -> list[str]:
    rc, out = run_ollama(["list"])
    if rc != 0:
        return []
    names: list[str] = []
    for line in out.splitlines()[1:]:
        name = line.split()[0] if line.split() else ""
        if name:
            names.append(name)
    return names


def running_models() -> list[str]:
    rc, out = run_ollama(["ps"])
    if rc != 0:
        return []
    names: list[str] = []
    for line in out.splitlines()[1:]:
        name = line.split()[0] if line.split() else ""
        if name:
            names.append(name)
    return names


def stop_model(name: str) -> str:
    rc, out = run_ollama(["stop", name])
    return f"{'✅ 已停止' if rc == 0 else '❌ 停止失败'}: {name}" + (f"\n{out[:200]}" if out else "")


def load_model(name: str) -> str:
    """预加载模型到内存（ollama run 会先确认/拉取再保持驻留）。"""
    rc, out = run_ollama(["run", name], timeout=60)
    return f"{'✅ 已加载' if rc == 0 else '❌ 加载失败'}: {name}" + (f"\n{out[:300]}" if out else "")


def pull_model(name: str) -> str:
    rc, out = run_ollama(["pull", name], timeout=600)
    return f"{'✅ 下载完成' if rc == 0 else '❌ 下载失败'}: {name}" + (f"\n{out[-500:]}" if out else "")


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
# 加菲猫风格立体橘猫：原创自绘形象（不使用受版权保护的精确造型/标识）
CAT_SIZE = 96              # 悬浮窗边长（px），留足立体阴影与尾巴空间
POPUP_W, POPUP_H = 480, 320  # 弹出信息层固定尺寸：约屏幕 1/4（可配置校准）
POPUP_MARGIN = 24          # 右下角内边距
TOPRIGHT_MARGIN_X = 12     # 猫与 WorkBuddy 窗口右边缘的内边距（px）
TOPRIGHT_TOP_OFFSET = 44   # 距窗口上边缘：略过标题栏，避免遮挡最小化/关闭按钮

# 弹出层视觉：参考 WorkDaddy 设置窗口的浅色卡片 + 黑色胶囊 + 绿色点缀风格。
POPUP_BG = "#F7F7F8"
POPUP_CARD = "#FFFFFF"
POPUP_BORDER = "#E6E6EA"
POPUP_FG = "#1F1F1F"
POPUP_MUTED = "#7A7A82"
POPUP_ACCENT = "#1F1F1F"
POPUP_ACCENT_HOVER = "#3A3A3F"
POPUP_GREEN = "#35C759"
POPUP_BTN_BG = "#F2F2F4"
POPUP_BTN_HOVER = "#E9E9ED"


def _round_rect(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int,
                radius: int = 8, **kw: Any) -> None:
    """Canvas 圆角矩形（仅用于纯装饰胶囊，不承载任何业务数据）。"""
    r = max(1, min(radius, (x2 - x1) // 2, (y2 - y1) // 2))
    canvas.create_rectangle(x1 + r, y1, x2 - r, y2, **kw)
    canvas.create_rectangle(x1, y1 + r, x2, y2 - r, **kw)
    canvas.create_oval(x1, y1, x1 + 2 * r, y1 + 2 * r, **kw)
    canvas.create_oval(x2 - 2 * r, y1, x2, y1 + 2 * r, **kw)
    canvas.create_oval(x1, y2 - 2 * r, x1 + 2 * r, y2, **kw)
    canvas.create_oval(x2 - 2 * r, y2 - 2 * r, x2, y2, **kw)


class CatCompanion:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.menu: tk.Toplevel | None = None
        self.cfg = load_config()
        self.running = False
        self._outside_watch_id: str | None = None
        self._outside_pressed = False      # 外部点击状态机：左键是否已按下
        self._outside_press_inside = False  # 按下点是否位于弹出层内
        self._eye_dx = 0.0   # 眼珠水平偏移（-1..1）
        self._eye_dy = 0.0   # 眼珠垂直偏移
        self._breath = 0.0   # 呼吸相位
        self._tail = 0.0     # 尾巴摆动相位
        self._bounds_tick = 0  # 窗口边界校正计数（每 N 帧检查一次）
        self._wb_visible: bool | None = None  # WorkBuddy 可见性（None=未判定）
        self._build_icon()

    def _clamp_to_workbuddy(self, x: int, y: int) -> tuple[int, int]:
        """把猫窗口左上角坐标约束在 WorkBuddy 窗口内。

        以 WorkBuddy 窗口矩形为边界（四周留 TOPRIGHT_MARGIN_X 内边距）。
        窗口不可用时退化为屏幕范围约束，保证猫不会离开可视区域。
        """
        rect = _workbuddy_window_rect()
        if rect:
            wx, wy, ww, wh = rect
            min_x = wx + TOPRIGHT_MARGIN_X
            min_y = wy + TOPRIGHT_MARGIN_X
            max_x = wx + ww - CAT_SIZE - TOPRIGHT_MARGIN_X
            max_y = wy + wh - CAT_SIZE - TOPRIGHT_MARGIN_X
        else:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            min_x, min_y = 0, 0
            max_x = sw - CAT_SIZE
            max_y = sh - CAT_SIZE
        # 窗口比猫还小时收敛到左上角，避免 min>max 造成越界。
        if max_x < min_x:
            max_x = min_x
        if max_y < min_y:
            max_y = min_y
        return max(min_x, min(x, max_x)), max(min_y, min(y, max_y))

    def _default_topright(self) -> tuple[int, int]:
        """WorkBuddy 窗口右上角（标题栏下方）坐标；找不到窗口时用屏幕右上角。"""
        rect = _workbuddy_window_rect()
        if rect:
            wx, wy, ww, wh = rect
            x = wx + ww - CAT_SIZE - TOPRIGHT_MARGIN_X
            y = wy + TOPRIGHT_TOP_OFFSET
        else:
            sw = self.root.winfo_screenwidth()
            x = sw - CAT_SIZE - TOPRIGHT_MARGIN_X
            y = TOPRIGHT_TOP_OFFSET
        return self._clamp_to_workbuddy(x, y)

    def _resolve_cat_position(self) -> tuple[int, int]:
        """悬浮猫位置：始终固定停靠在 WorkBuddy 窗口右上角。

        不再支持拖拽/自定义偏移：位置不再变化，随窗口移动/缩放而更新。
        旧配置里的 cat_rel_x/cat_rel_y/cat_x/cat_y 一律忽略（字段保留但不生效）。
        """
        return self._default_topright()

    def _build_icon(self) -> None:
        self.root.withdraw()
        # 🐱 图标窗口：置顶、无边框、透明键色
        self.icon = tk.Toplevel(self.root)
        self.icon.overrideredirect(True)
        self.icon.attributes("-topmost", True)
        self.icon.attributes("-transparentcolor", "magenta")
        x, y = self._resolve_cat_position()
        self.icon.geometry(f"{CAT_SIZE}x{CAT_SIZE}+{x}+{y}")
        self.icon.configure(bg="magenta")
        self.icon.resizable(False, False)

        self.canvas = tk.Canvas(
            self.icon, width=CAT_SIZE, height=CAT_SIZE, highlightthickness=0,
            bg="magenta", cursor="hand2",
        )
        self.canvas.pack()
        self._hover = False
        self._draw_cat(blink=False)
        # 位置固定：不再绑定拖拽。左键/右键单击 = 弹出模型池对话框。
        # Ollama 查询一律放到后台线程，绝不阻塞点击响应。
        self.canvas.bind("<Button-1>", self.toggle_menu)
        self.canvas.bind("<Button-3>", self.toggle_menu)
        # 灵敏度增强：鼠标悬停即时给出高亮反馈，进入/离开只重绘一次。
        self.canvas.bind("<Enter>", self._on_hover_in)
        self.canvas.bind("<Leave>", self._on_hover_out)
        self._running_cache: list[str] = []
        self._menu_refresh_pending = False
        self._opening_deck = False
        # 灵动：低频眨眼，避免每 180ms 全量重绘拖慢响应。
        self._blink_idx = 0
        self._animate()


    def _on_hover_in(self, _event: tk.Event | None = None) -> None:
        """鼠标进入：立即高亮 + 眨眼一次，反应更灵敏。"""
        if self._hover:
            return
        self._hover = True
        self._draw_cat(blink=True)
        self.root.after(130, lambda: self._draw_cat(blink=False)
                        if getattr(self, "_hover", False) else None)

    def _on_hover_out(self, _event: tk.Event | None = None) -> None:
        """鼠标离开：恢复常态。"""
        if not self._hover:
            return
        self._hover = False
        self._draw_cat(blink=False)

    def _open_download_manager(self) -> None:
        """单击猫：直接弹出 workmummy 下载管理界面（下载任务页）。"""
        if self._opening_deck:
            return
        self._opening_deck = True
        # 防抖窗口从 400ms 缩到 150ms，减少点击后的迟滞感
        self.root.after(150, lambda: setattr(self, "_opening_deck", False))
        # 复用本进程解释器：悬浮猫已在运行 tkinter，无需再次探测，
        # 避免 PATH 上无 tkinter 的 pythonw 被误选后弹出「无法打开 workmummy」。
        ok, message = paths.launch_model_deck(tab="tasks", python=sys.executable)
        self._status(message)
        if ok:
            # 直接还原已有窗口，避免后台进程受 Windows 前台锁限制而只静默成功。
            paths.restore_existing_window()
        if not ok:
            messagebox.showwarning("下载管理界面", message)

    def _draw_cat(self, blink: bool) -> None:
        """Canvas 自绘加菲猫风格的立体橘猫（原创形象，非版权角色精确复制）。

        层次：尾巴 → 身体 → 耳朵 → 脸 → 脸颊/下颌 → 条纹 → 眼睛 → 鼻嘴 → 胡须。
        用多层椭圆高光/阴影营造立体感，眼睛随 eye_dx/eye_dy 偏移。
        """
        c = self.canvas
        c.delete("all")
        s = CAT_SIZE
        # 呼吸：身体轻微起伏（±1.2px）
        br = self._breath
        # 尾巴：正弦摆动（用平滑曲线）
        tail_sway = self._tail * 12
        c.create_line(
            int(s * 0.72), int(s * 0.68),
            int(s * 0.86), int(s * 0.66 - tail_sway * 0.4),
            int(s * 0.93), int(s * 0.48 - tail_sway),
            fill="#E65100", width=7, capstyle=tk.ROUND, smooth=True,
        )
        c.create_line(
            int(s * 0.72), int(s * 0.68),
            int(s * 0.86), int(s * 0.66 - tail_sway * 0.4),
            int(s * 0.93), int(s * 0.48 - tail_sway),
            fill="#FFB74D", width=4, capstyle=tk.ROUND, smooth=True,
        )
        # 身体（趴卧）：底层阴影 + 主体 + 腹部高光
        c.create_oval(int(s*0.14), int(s*0.52+br), int(s*0.86), int(s*0.94+br),
                      fill="#E65100", outline="")
        c.create_oval(int(s*0.16), int(s*0.50+br), int(s*0.84), int(s*0.90+br),
                      fill="#FFB74D", outline="")
        c.create_oval(int(s*0.30), int(s*0.64+br), int(s*0.70), int(s*0.90+br),
                      fill="#FFE0B2", outline="")
        # 耳朵：外三角 + 内耳粉 + 高光
        c.create_polygon(int(s*0.18), int(s*0.34), int(s*0.16), int(s*0.06),
                         int(s*0.42), int(s*0.22), fill="#E65100", outline="")
        c.create_polygon(int(s*0.82), int(s*0.34), int(s*0.84), int(s*0.06),
                         int(s*0.58), int(s*0.22), fill="#E65100", outline="")
        c.create_polygon(int(s*0.22), int(s*0.30), int(s*0.20), int(s*0.12),
                         int(s*0.38), int(s*0.23), fill="#FFAB91", outline="")
        c.create_polygon(int(s*0.78), int(s*0.30), int(s*0.80), int(s*0.12),
                         int(s*0.62), int(s*0.23), fill="#FFAB91", outline="")
        # 脸：底层阴影 + 主体 + 顶部高光 + 脸颊
        c.create_oval(int(s*0.08), int(s*0.18), int(s*0.92), int(s*0.72),
                      fill="#E65100", outline="")
        c.create_oval(int(s*0.10), int(s*0.16), int(s*0.90), int(s*0.68),
                      fill="#FFB74D", outline="")
        c.create_oval(int(s*0.16), int(s*0.20), int(s*0.84), int(s*0.44),
                      fill="#FFCC80", outline="")
        c.create_oval(int(s*0.12), int(s*0.44), int(s*0.38), int(s*0.66),
                      fill="#FFE0B2", outline="")
        c.create_oval(int(s*0.62), int(s*0.44), int(s*0.88), int(s*0.66),
                      fill="#FFE0B2", outline="")
        # 额头条纹（深橘）
        for frac in (0.42, 0.50, 0.58):
            x = int(s * frac)
            c.create_line(x, int(s*0.17), x + int(s*0.03), int(s*0.28),
                          fill="#E65100", width=3, capstyle=tk.ROUND)
        # 眼睛：眼白 + 巩膜高光 + 眼珠（可转动）+ 瞳孔 + 眼神光
        ex = self._eye_dx * 3
        ey = self._eye_dy * 2
        for cx_frac in (0.34, 0.66):
            cx = int(s * cx_frac)
            top, bottom = int(s*0.34), int(s*0.52)
            left, right = cx - int(s*0.10), cx + int(s*0.10)
            if blink:
                c.create_line(left, int(s*0.43), right, int(s*0.43),
                              fill="#3E2723", width=2, capstyle=tk.ROUND)
                continue
            c.create_oval(left, top, right, bottom, fill="#FFFFFF",
                          outline="#6D4C41", width=1)
            pupil_x = cx + int(ex)
            pupil_y = int(s*0.43) + int(ey)
            pr = int(s*0.045)
            c.create_oval(pupil_x-pr, pupil_y-pr, pupil_x+pr, pupil_y+pr,
                          fill="#4E342E", outline="")
            c.create_oval(pupil_x-pr+1, pupil_y-pr+1,
                          pupil_x-pr+3, pupil_y-pr+3, fill="#FFFFFF", outline="")
        # 鼻子 + 嘴（w 形）
        c.create_polygon(int(s*0.46), int(s*0.53), int(s*0.54), int(s*0.53),
                         int(s*0.50), int(s*0.58), fill="#E91E63", outline="")
        c.create_arc(int(s*0.40), int(s*0.54), int(s*0.50), int(s*0.64),
                     start=0, extent=180, style="arc", outline="#3E2723", width=1)
        c.create_arc(int(s*0.50), int(s*0.54), int(s*0.60), int(s*0.64),
                     start=0, extent=180, style="arc", outline="#3E2723", width=1)
        # 胡须
        for dy in (0, 4, 8):
            c.create_line(int(s*0.06), int(s*0.52+dy), int(s*0.34), int(s*0.54+dy),
                          fill="#6D4C41", width=1)
            c.create_line(int(s*0.94), int(s*0.52+dy), int(s*0.66), int(s*0.54+dy),
                          fill="#6D4C41", width=1)
        # 主模型小圆点提示（有主模型时显示绿色）
        if self.cfg.get("primary"):
            c.create_oval(int(s*0.78), int(s*0.78), int(s*0.94), int(s*0.94),
                          fill="#4CAF50", outline="white", width=1)
        # 悬停高亮
        if getattr(self, "_hover", False):
            c.create_oval(3, 3, s-3, s-3, outline="#FF7043", width=2)

    def _animate(self) -> None:
        """灵动动画：呼吸起伏 + 尾巴摆动 + 眨眼 + 眼球不定时转动。

        用 after 低频重绘（140ms），只在数值变化时重绘，避免占用主线程。
        眼珠每 3–8 秒随机换向；眨眼为两帧。
        """
        import math
        import random

        self._blink_idx = (self._blink_idx + 1) % 60
        self._breath = math.sin(self._blink_idx * 0.18) * 1.2
        self._tail = math.sin(self._blink_idx * 0.24) * 0.5
        # 眼球随机转动：约每 3–8 秒（60 帧 ≈ 8.4 秒）换一次方向
        if self._blink_idx == 0 or random.random() < 0.006:
            self._eye_dx = random.choice((-1.0, -0.5, 0.0, 0.5, 1.0))
            self._eye_dy = random.choice((-1.0, 0.0, 0.5))
        blink = self._blink_idx in (0, 1)
        self._draw_cat(blink=blink)
        # 与 WorkBuddy 窗口紧密绑定：可见性 + 位置每帧同步（窗口移动/缩放即时跟随）。
        self._sync_workbuddy()
        self.root.after(140, self._animate)

    def _sync_workbuddy(self) -> None:
        """把猫的可见性与位置绑定到 WorkBuddy 主窗口。

        * WorkBuddy 最小化 / 关闭 / 找不到 → withdraw 隐藏（不出现在桌面）；
        * 可见 → 固定在窗口右上角，随窗口移动/缩放即时更新位置。
        """
        rect = _workbuddy_window_rect()
        visible = rect is not None
        if visible != self._wb_visible:
            self._wb_visible = visible
            if visible:
                try:
                    self.icon.deiconify()
                    self.icon.attributes("-topmost", True)
                except tk.TclError:
                    pass
            else:
                # WorkBuddy 不在屏幕上：收起菜单并隐藏猫，绝不留在本机桌面。
                self._close_menu()
                try:
                    self.icon.withdraw()
                except tk.TclError:
                    pass
        if visible:
            self._enforce_bounds()

    def _enforce_bounds(self) -> None:
        """窗口位置/尺寸变化后，把猫重新吸附到 WorkBuddy 窗口右上角。"""
        rect = _workbuddy_window_rect()
        if not rect:
            return
        target_x, target_y = self._default_topright()
        cx, cy = self.icon.winfo_x(), self.icon.winfo_y()
        if abs(target_x - cx) + abs(target_y - cy) > 2:
            self.icon.geometry(f"{CAT_SIZE}x{CAT_SIZE}+{target_x}+{target_y}")

    def toggle_menu(self) -> None:
        if self.menu and self.menu.winfo_exists():
            self._close_menu()
            return
        # 弹出信息层：固定尺寸（约屏幕 1/4）、不可鼠标缩放、置顶、右下角
        self.menu = tk.Toplevel(self.root)
        self.menu.overrideredirect(True)
        self.menu.attributes("-topmost", True)
        self.menu.configure(bg=POPUP_BORDER, relief="flat", bd=0)
        self.menu.resizable(False, False)
        pw = int(self.cfg.get("popup_width", POPUP_W))
        ph = int(self.cfg.get("popup_height", POPUP_H))
        sw = self.menu.winfo_screenwidth()
        sh = self.menu.winfo_screenheight()
        x = max(0, sw - pw - POPUP_MARGIN)
        y = max(0, sh - ph - POPUP_MARGIN)
        self.menu.geometry(f"{pw}x{ph}+{x}+{y}")

        # 外壳：1px 浅灰描边 + 内边距，形成参考图那种柔和卡片边界。
        shell = tk.Frame(self.menu, bg=POPUP_BG,
                         highlightthickness=1, highlightbackground=POPUP_BORDER)
        shell.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        # 底部状态区先 pack，保证固定在最下方；绿色细线呼应参考图的进度条点缀。
        self.status_box = tk.Frame(shell, bg=POPUP_CARD)
        self.status_box.pack(fill="x", side=tk.BOTTOM)
        status_line = tk.Frame(shell, bg=POPUP_GREEN, height=2)
        status_line.pack(fill="x", side=tk.BOTTOM)
        self.status_label = tk.Label(
            self.status_box, text="就绪：点击上方菜单项开始操作。",
            font=("Microsoft YaHei UI", 9), bg=POPUP_CARD, fg=POPUP_MUTED,
            wraplength=pw - 48, justify="left", anchor="w")
        self.status_label.pack(padx=14, pady=(8, 8), fill="x")

        # 可滚动内容区：Canvas + 纵向滚动条，内容超出时滚动而非撑破窗口
        outer = tk.Frame(shell, bg=POPUP_BG)
        outer.pack(fill=tk.BOTH, expand=True)
        self.popup_canvas = tk.Canvas(outer, bg=POPUP_BG, highlightthickness=0,
                                      bd=0)
        style = ttk.Style()
        style.configure(
            "CatPopup.Vertical.TScrollbar",
            troughcolor=POPUP_BG, background="#C9C9CF",
            arrowcolor=POPUP_MUTED, borderwidth=0, relief="flat")
        scroll = ttk.Scrollbar(outer, orient=tk.VERTICAL,
                               command=self.popup_canvas.yview,
                               style="CatPopup.Vertical.TScrollbar")
        self.popup_canvas.configure(yscrollcommand=scroll.set)
        self.popup_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 2), pady=6)

        self.scroll_content = tk.Frame(self.popup_canvas, bg=POPUP_BG)
        self._content_win = self.popup_canvas.create_window(
            (0, 0), window=self.scroll_content, anchor="nw")
        self.scroll_content.bind(
            "<Configure>",
            lambda _e: self.popup_canvas.configure(
                scrollregion=self.popup_canvas.bbox("all")))
        self.popup_canvas.bind(
            "<Configure>",
            lambda e: self.popup_canvas.itemconfigure(
                self._content_win, width=e.width))
        # 鼠标滚轮
        self.popup_canvas.bind_all(
            "<MouseWheel>",
            lambda e: self.popup_canvas.yview_scroll(int(-1 * e.delta / 120),
                                                    "units"))

        # 固定三段结构：概要卡片 / 菜单卡片 / 状态区
        summary_card = tk.Frame(self.scroll_content, bg=POPUP_CARD,
                                highlightthickness=1,
                                highlightbackground=POPUP_BORDER)
        summary_card.pack(fill="x", padx=10, pady=(10, 6))
        self.summary = tk.Frame(summary_card, bg=POPUP_CARD)
        self.summary.pack(fill="x", padx=12, pady=10)

        items_card = tk.Frame(self.scroll_content, bg=POPUP_CARD,
                              highlightthickness=1,
                              highlightbackground=POPUP_BORDER)
        items_card.pack(fill="x", padx=10, pady=(0, 10))
        self.items = tk.Frame(items_card, bg=POPUP_CARD)
        self.items.pack(fill="x", padx=6, pady=6)
        self._render_menu()
        # 点击外部自动消失：延迟启动，避免把「打开对话框」这次点击误判为外部点击。
        self._outside_pressed = False
        self._outside_press_inside = False
        self._outside_watch_id = self.root.after(
            200, self._watch_outside_click)

    def _close_menu(self) -> None:
        """关闭弹出层并解绑滚轮、停止外部点击轮询。"""
        try:
            self.popup_canvas.unbind_all("<MouseWheel>")
        except (AttributeError, tk.TclError):
            pass
        if self._outside_watch_id:
            try:
                self.root.after_cancel(self._outside_watch_id)
            except tk.TclError:
                pass
            self._outside_watch_id = None
        if self.menu and self.menu.winfo_exists():
            self.menu.destroy()
        self.menu = None
        self._outside_pressed = False
        self._outside_press_inside = False

    def _watch_outside_click(self) -> None:
        """检测鼠标在弹出层外完成一次按下/松开后自动关闭。

        使用 30ms 轮询 + 状态机：即使快速点击（几十毫秒）也不会漏判。
        """
        if not self.menu or not self.menu.winfo_exists():
            return
        px, py, pressed = _pointer_and_button()
        mx, my = self.menu.winfo_x(), self.menu.winfo_y()
        mw, mh = self.menu.winfo_width(), self.menu.winfo_height()
        inside = mx <= px <= mx + mw and my <= py <= my + mh

        if _USER32 is not None:
            if pressed and not self._outside_pressed:
                # 记录按下瞬间的位置；松开时位置可能已移动。
                self._outside_pressed = True
                self._outside_press_inside = inside
            elif not pressed and self._outside_pressed:
                self._outside_pressed = False
                if not self._outside_press_inside and not inside:
                    self._close_menu()
                    return

        self._outside_watch_id = self.root.after(30, self._watch_outside_click)

    def _render_menu(self) -> None:
        """只重建菜单项区；概要区与状态区保持不变，操作结果不会消失。"""
        if not self.menu or not self.menu.winfo_exists():
            return
        for w in self.summary.winfo_children():
            w.destroy()
        for w in self.items.winfo_children():
            w.destroy()

        primary = self.cfg.get("primary") or "（未设置）"
        pool = self.cfg.get("pool", [])
        # 运行中模型用缓存 + 后台刷新，绝不在此同步调用 ollama ps（服务故障时会卡 30 秒）。
        running_text = ", ".join(self._running_cache) if self._running_cache else (
            "检测中…" if not self._menu_refresh_pending else "检测中…")
        # 深色胶囊标题，呼应参考图的当前选中项徽章；文字内容保持原样。
        title = tk.Canvas(self.summary, width=92, height=24, bg=POPUP_CARD,
                          highlightthickness=0, bd=0)
        _round_rect(title, 1, 1, 91, 23, radius=10, fill=POPUP_ACCENT)
        title.create_text(46, 12, text="🐱 模型池",
                          font=("Microsoft YaHei UI", 10, "bold"),
                          fill="#FFFFFF")
        title.pack(anchor="w", pady=(0, 8))
        tk.Label(self.summary, text=f"主模型: {primary}",
                 font=("Microsoft YaHei UI", 9),
                 bg=POPUP_CARD, fg=POPUP_FG, wraplength=250,
                 justify="left").pack(anchor="w")
        self.running_label = tk.Label(
            self.summary, text=f"运行中: {running_text or '无'}",
            font=("Microsoft YaHei UI", 9), bg=POPUP_CARD, fg=POPUP_MUTED,
            wraplength=250, justify="left")
        self.running_label.pack(anchor="w")
        tk.Label(self.summary, text=f"备用池({len(pool)}): {', '.join(pool) or '空'}",
                 font=("Microsoft YaHei UI", 9), bg=POPUP_CARD,
                 fg=POPUP_MUTED, wraplength=250,
                 justify="left").pack(anchor="w")
        self._refresh_running_async()

        m = self.items
        tk.Frame(m, height=1, bg=POPUP_BORDER).pack(fill="x", padx=8)
        # 首项 = 下载管理界面（单击猫也是打开它）；其余功能保持原顺序。
        self._btn(m, "📥 打开下载管理界面", self._open_download_manager,
                  fg="#FFFFFF", bg=POPUP_ACCENT)
        self._btn(m, "🔄 切换主模型…", self._choose_primary)
        self._btn(m, "■ 停止当前模型…", self._stop_current)
        self._btn(m, "▼ 加载 / 下载其他模型…", self._load_other)
        self._btn(m, "⭐ 备用池管理…", self._manage_pool)
        tk.Frame(m, height=1, bg=POPUP_BORDER).pack(fill="x", padx=8)
        self._btn(m, "🗂 打开 workmummy…", self._open_model_deck)
        self._btn(m, "🚀 多模型推理…", self._open_inference_panel)
        tk.Frame(m, height=1, bg=POPUP_BORDER).pack(fill="x", padx=8)
        self._btn(m, "退出系统（关闭悬浮猫与 workmummy）", self.quit_system,
                  fg="#C62828")

    def _btn(self, parent: tk.Misc, text: str, cmd: Any,
             fg: str | None = None, bg: str | None = None) -> None:
        normal_bg = bg or POPUP_BTN_BG
        normal_fg = fg or POPUP_FG
        active_bg = (POPUP_ACCENT_HOVER if normal_bg == POPUP_ACCENT
                     else POPUP_BTN_HOVER)
        tk.Button(parent, text=text, command=cmd,
                  font=("Microsoft YaHei UI", 9), bg=normal_bg, fg=normal_fg,
                  relief="flat", anchor="w", activebackground=active_bg,
                  activeforeground=normal_fg, bd=0, highlightthickness=0,
                  padx=12, pady=5).pack(fill="x", pady=1)

    def _refresh_running_async(self) -> None:
        """后台拉取运行中模型，完成后仅更新一行标签，不重建整个菜单。"""
        if self._menu_refresh_pending:
            return
        self._menu_refresh_pending = True

        def worker() -> None:
            names = running_models()
            self._running_cache = names

            def apply() -> None:
                self._menu_refresh_pending = False
                label = getattr(self, "running_label", None)
                if label is not None:
                    try:
                        label.config(text="运行中: " + (", ".join(names) or "无"))
                    except tk.TclError:
                        pass

            self.root.after(0, apply)

        threading.Thread(target=worker, daemon=True, name="cat-ps").start()

    def _status(self, text: str) -> None:
        """在菜单底部状态区显示一行操作结果（不会被菜单刷新冲掉）。"""
        if not self.menu or not self.menu.winfo_exists():
            return
        self.status_label.config(text=text)
        try:
            self.menu.update_idletasks()
        except tk.TclError:
            pass

    # --- 操作 ---
    def _choose_primary(self) -> None:
        models = self.cfg.get("pool", []) or list_models()
        if not models:
            self._status("没有可用模型，请先下载。")
            return
        win = tk.Toplevel(self.root)
        win.title("切换主模型")
        win.attributes("-topmost", True)
        tk.Label(win, text="选择新的主模型：", font=("Microsoft YaHei", 10)).pack(padx=12, pady=8)
        for name in models:
            tk.Button(win, text=name, width=30,
                      command=lambda n=name: self._set_primary(n, win)).pack(pady=2)

    def _set_primary(self, name: str, win: tk.Toplevel) -> None:
        self.cfg["primary"] = name
        if name not in self.cfg["pool"]:
            self.cfg["pool"].append(name)
        save_config(self.cfg)
        win.destroy()
        self._status(f"✅ 主模型已切换为 {name}")
        self._draw_cat(blink=False)

    def _stop_current(self) -> None:
        running = running_models()
        if not running:
            self._status("当前没有运行中的模型。")
            return
        win = tk.Toplevel(self.root)
        win.title("停止模型")
        win.attributes("-topmost", True)
        tk.Label(win, text="选择要停止的模型：", font=("Microsoft YaHei", 10)).pack(padx=12, pady=8)
        for name in running:
            tk.Button(win, text=name, width=30,
                      command=lambda n=name: self._do_stop(n, win)).pack(pady=2)

    def _do_stop(self, name: str, win: tk.Toplevel) -> None:
        win.destroy()
        result = stop_model(name)
        self._status(result)
        self._render_menu()

    def _load_other(self) -> None:
        # ttk 只在真正开窗时才需要：模块级不导入，保证无 tkinter 环境仍可加载。
        from tkinter import ttk

        win = tk.Toplevel(self.root)
        win.title("加载 / 下载模型")
        win.attributes("-topmost", True)
        tk.Label(win, text="输入模型名（如 qwen3:0.6b）：", font=("Microsoft YaHei", 10)).pack(padx=12, pady=8)
        entry = tk.Entry(win, width=32)
        entry.pack(padx=12)
        entry.focus_set()
        hint = tk.Label(win, text="", font=("Microsoft YaHei", 9), fg="#555",
                        wraplength=330, justify="left")
        hint.pack(padx=12, pady=4)
        progress = ttk.Progressbar(win, mode="determinate", maximum=100, length=330)
        progress.pack(padx=12, pady=(2, 0))
        installed = list_models()

        def do_pull() -> None:
            name = entry.get().strip()
            if not name:
                hint.config(text="请输入模型名。")
                return
            hint.config(text=f"⏳ 正在下载 {name} …")
            progress["value"] = 0
            win.update_idletasks()

            def on_progress(percent: float, speed: str, line: str) -> None:
                # 后台线程只算进度，界面更新交回主线程。
                self.root.after(0, lambda p=percent, s=speed, l=line: (
                    progress.config(value=p),
                    hint.config(text=f"⏳ {name} · {p:.0f}%"
                                 + (f" · {s}" if s else "") + f"\n{l[:120]}"),
                ))

            def worker() -> None:
                code, tail = start_pull(name, on_progress)
                ok = code == 0
                if ok:
                    if name not in self.cfg["pool"]:
                        self.cfg["pool"].append(name)
                        if not self.cfg.get("primary"):
                            self.cfg["primary"] = name
                        save_config(self.cfg)
                    message = f"✅ 下载完成：{name}"
                else:
                    message = f"❌ 下载失败：{name}（退出码 {code}）"
                self.root.after(0, lambda m=message, t=tail: (
                    hint.config(text=m + (f"\n{t[-160:]}" if t else "")),
                    progress.config(value=100 if ok else 0),
                    self._status(m),
                    self._render_menu(),
                ))

            threading.Thread(target=worker, daemon=True, name="cat-pull").start()

        tk.Button(win, text="下载并加入池", command=do_pull).pack(pady=8)
        if installed:
            tk.Label(win, text="已下载（点击设为主模型）：", font=("Microsoft YaHei", 9)).pack(padx=12, anchor="w")
            for name in installed:
                tk.Button(win, text=f"↳ {name}", width=30,
                          command=lambda n=name: (self._set_primary(n, win),
                                                  self._status(f"✅ 主模型 {n}"))).pack(pady=1)

    def _manage_pool(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("备用池管理")
        win.attributes("-topmost", True)
        tk.Label(win, text="备用池（联合多模型待命）：", font=("Microsoft YaHei", 10)).pack(padx=12, pady=8)
        pool = self.cfg.get("pool", [])
        for name in pool:
            row = tk.Frame(win)
            row.pack(fill="x", padx=12, pady=2)
            tk.Label(row, text=name, width=28, anchor="w").pack(side="left")
            tk.Button(row, text="设为主", command=lambda n=name: self._set_primary(n, win)).pack(side="left")
            tk.Button(row, text="移除", command=lambda n=name: self._remove_from_pool(n, win)).pack(side="left")
        entry = tk.Entry(win, width=28)
        entry.pack(padx=12, pady=4)
        tk.Button(win, text="+ 添加到池", command=lambda: self._add_to_pool(entry.get().strip(), win)).pack(pady=4)

    def _remove_from_pool(self, name: str, win: tk.Toplevel) -> None:
        self.cfg["pool"] = [m for m in self.cfg["pool"] if m != name]
        if self.cfg.get("primary") == name:
            self.cfg["primary"] = self.cfg["pool"][0] if self.cfg["pool"] else ""
        save_config(self.cfg)
        win.destroy()
        self._status(f"已从池移除 {name}")
        self._render_menu()

    def _add_to_pool(self, name: str, win: tk.Toplevel) -> None:
        if name and name not in self.cfg["pool"]:
            self.cfg["pool"].append(name)
            if not self.cfg.get("primary"):
                self.cfg["primary"] = name
            save_config(self.cfg)
        win.destroy()
        self._status(f"已添加 {name} 到备用池")
        self._render_menu()

    def _open_model_deck(self) -> None:
        """打开 workmummy 主窗口（桌面应用：硬件匹配、版本、下载、布置、配置）。"""
        ok, message = paths.launch_model_deck(python=sys.executable)
        self._status(message)
        if not ok:
            messagebox.showwarning("workmummy", message)

    def _open_inference_panel(self) -> None:
        """打开多模型推理面板；模型勾选来自 selection_bridge ∪ ollama list。"""
        try:
            from inference_panel import InferencePanel

            InferencePanel(self.root)
            self._status("🚀 多模型推理面板已打开")
        except Exception as exc:  # 面板异常必须可见，不静默吞掉
            message = f"多模型推理面板打开失败：{exc}"
            self._status(message)
            messagebox.showerror("多模型推理", message)

    def quit_system(self) -> None:
        """右击菜单「退出系统」：广播退出信号，两端立即同时退出。"""
        bundle_lifecycle.request_quit_all()
        self.quit()

    def quit(self) -> None:
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        # 先摘掉自己的生命体征，workmummy 看门狗会在 ~1s 内随之退出。
        bundle_lifecycle.stop("cat")
        try:
            self.icon.destroy()
        except tk.TclError:
            pass
        self._close_menu()
        self.root.destroy()


def main() -> int:
    # 单实例：已有悬浮猫在运行时直接退出，杜绝多个猫头像叠加。
    if not acquire_single_instance():
        return 0
    root = tk.Tk()
    root.withdraw()
    companion = CatCompanion(root)

    def spawn_deck() -> None:
        # 复用已运行的 Python（本进程必带 tkinter），避免二次探测误选解释器。
        paths.launch_model_deck(python=sys.executable)

    # 生命周期捆绑：悬浮猫与 workmummy 同时启动、同时退出。
    # 看门狗在后台线程触发，必须转投到 Tk 主线程执行关闭。
    bundle_lifecycle.start(
        "cat",
        spawn_peer=spawn_deck,
        on_peer_gone=lambda: root.after(0, companion.quit),
    )
    root.mainloop()
    # 兜底：任何非 quit 路径退出时也摘掉自己的生命体征。
    bundle_lifecycle.stop("cat")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
