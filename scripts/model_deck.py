#!/usr/bin/env python3
"""workmummy（桌面应用主窗口）。

双击桌面图标即启动本程序。它把「本地模型」的查看、布置、配置、下载与
硬件匹配推荐集中到一个窗口里：

  1. 硬件与匹配 —— 探测本机 CPU/内存/显存/磁盘，按预算给出推荐模型与版本，
     并展示匹配依据、匹配度、推荐版本的体积与来源。
  2. 模型库与版本 —— 浏览官方库模型家族与各家族可用版本（tag）。
  3. 下载任务 —— 实时进度、速度、剩余时间，支持暂停/继续/取消/重试。
  4. 已安装与布置 —— 查看已安装模型，设为主模型、加入/移出备用池、删除。
  5. 设置 —— 模型存储目录、推理超时、并发数、悬浮猫开机自启、桌面图标重建。

线程约定：所有耗时操作在后台线程执行，只把结果放进事件队列；控件操作
一律在主线程的 _tick() 中完成，避免 Tk 跨线程崩溃。
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import deck_core  # noqa: E402
import catalog_core  # noqa: E402
import i18n_core as i18n  # noqa: E402
import verify_ollama  # noqa: E402
import bundle_lifecycle  # noqa: E402
from win_subprocess import spawn_detached  # noqa: E402


def spawn_cat_companion() -> None:
    """后台无窗口拉起悬浮猫；与生命周期捆绑共用同一启动路径。"""
    script = HERE / "cat_companion.py"
    if not script.exists():
        return
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        alt = exe[:-len("python.exe")] + "pythonw.exe"
        if Path(alt).exists():
            exe = alt
    spawn_detached([exe, str(script)], cwd=str(HERE))


def _i18n_dialog(fn: Callable[..., Any]) -> Callable[..., Any]:
    """把消息框的标题与正文文案翻译为当前语言；非字符串参数原样透传。"""

    def call(*args: Any, **kwargs: Any) -> Any:
        args = tuple(i18n.t(a) if isinstance(a, str) else a for a in args)
        return fn(*args, **kwargs)

    return call


_msg_info = _i18n_dialog(messagebox.showinfo)
_msg_warning = _i18n_dialog(messagebox.showwarning)
_msg_error = _i18n_dialog(messagebox.showerror)
_msg_yesno = _i18n_dialog(messagebox.askyesno)
_ask_string = _i18n_dialog(tk.simpledialog.askstring)

WINDOW_TITLE = "workmummy"

BG = "#F7F7F8"
PANEL = "#FFFFFF"
FG = "#26262B"
MUTED = "#7A7A82"
ACCENT = "#2E7D32"
ACCENT_DARK = "#1B5E20"
OK = "#2E7D32"
WARN = "#EF6C00"
ERR = "#C62828"
LINE = "#E6E6EA"

# 参考图（WorkDaddy 设置窗口）风格配色
CARD_BG = "#F2F2F4"          # 卡片浅灰底
CARD_BORDER = "#E6E6EA"      # 卡片描边
CHIP_BG = "#E9E9ED"          # 未选中胶囊
CHIP_FG = "#3A3A3A"          # 胶囊文字
CHIP_ON = "#1F1F1F"          # 选中胶囊（深色实心）
CHIP_ON_FG = "#FFFFFF"
SEG_DONE = "#35C759"         # 分段进度条已完成段
SEG_TODO = "#E3E3E8"         # 分段进度条未完成段
ICON_BG = "#EAEAEE"          # 圆角图标按钮底
ICON_FG = "#3A3A3A"

TITLE_FONT = ("Microsoft YaHei UI", 16, "bold")
SUB_FONT = ("Microsoft YaHei UI", 9)
CHIP_FONT = ("Microsoft YaHei UI", 10)
CHIP_FONT_BOLD = ("Microsoft YaHei UI", 10, "bold")

STATE_COLOURS = {
    "queued": MUTED,
    "running": "#1565C0",
    "paused": MUTED,
    "completed": OK,
    "failed": ERR,
    "cancelled": MUTED,
}

LEVEL_COLOURS = {"推荐": OK, "可用": "#1565C0", "勉强": WARN}
FIT_COLOURS = {"推荐": OK, "可用": "#1565C0", "不足": ERR,
               "无法估算": MUTED, "未计算": MUTED}

EVENT_SERVICE = "service"
EVENT_HARDWARE = "hardware"
EVENT_MATCH = "match"
EVENT_CATALOG = "catalog"
EVENT_TAGS = "tags"
EVENT_MODELS = "models"
EVENT_TASKS = "tasks"
EVENT_ACTION = "action"
EVENT_HOT_CATALOG = "hot_catalog"
EVENT_HOT_DETAILS = "hot_details"
EVENT_HOT_IMPORT = "hot_import"
EVENT_INSTALL = "install"
EVENT_WBIMPORT = "wbimport"
EVENT_HOT_FIT = "hot_fit"


# ---------------------------------------------------------------------------
# 单实例：重复启动时聚焦已有窗口
# ---------------------------------------------------------------------------

def _focus_existing_window() -> bool:
    """若已有同名窗口在运行，则把它前置并返回 True。"""
    if os.name != "nt":
        return False
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 三态勾选框：未选中 = 空白格；选中未完成 = 红色；选中且完成 = 绿色
# ---------------------------------------------------------------------------

class StatusCheckbutton(tk.Frame):
    """自绘勾选图标，避免 ttk.Checkbutton 在 Windows 原生主题下无法改色。"""

    def __init__(self, master: tk.Misc, text: str, variable: tk.BooleanVar,
                 command: Callable[[], None] | None = None) -> None:
        super().__init__(master, bg=BG)
        self.variable = variable
        self.command = command
        self.done = False
        self.canvas = tk.Canvas(self, width=18, height=18, bg=BG,
                                highlightthickness=0, bd=0)
        self.canvas.pack(side=tk.LEFT, padx=(0, 5))
        self.label = tk.Label(self, text=text, bg=BG, fg=FG,
                              font=("Microsoft YaHei UI", 10))
        self.label.pack(side=tk.LEFT)
        for widget in (self.canvas, self.label):
            widget.bind("<Button-1>", self._toggle)
        variable.trace_add("write", lambda *_args: self._draw())
        self._draw()

    def _toggle(self, _event: Any = None) -> None:
        self.variable.set(not self.variable.get())
        if self.command:
            self.command()

    def set_done(self, done: bool) -> None:
        """更新完成状态；仅影响已勾选时的图标颜色。"""
        done = bool(done)
        if done != self.done:
            self.done = done
            self._draw()

    def _draw(self) -> None:
        self.canvas.delete("all")
        if not self.variable.get():
            self.canvas.create_rectangle(2, 2, 15, 15, outline="#9E9E9E",
                                         fill=PANEL, width=1)
            return
        colour = OK if self.done else ERR
        self.canvas.create_rectangle(2, 2, 15, 15, outline=colour,
                                     fill=colour, width=1)
        if self.done:
            self.canvas.create_line(4.5, 9, 7, 12, 12.5, 5.5, fill="#FFFFFF",
                                    width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        else:
            self.canvas.create_line(5.5, 5.5, 11.5, 11.5, fill="#FFFFFF",
                                    width=2, capstyle=tk.ROUND)
            self.canvas.create_line(11.5, 5.5, 5.5, 11.5, fill="#FFFFFF",
                                    width=2, capstyle=tk.ROUND)


# ---------------------------------------------------------------------------
# 参考图风格组件：圆角矩形 / 胶囊标签栏 / 分段进度条 / 胶囊徽章 / 圆角图标按钮
# ---------------------------------------------------------------------------

def _round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
                radius: int = 8, **kw: Any) -> int:
    """在 Canvas 上绘制圆角矩形（smooth 多边形），返回图元 id。"""
    r = max(1, min(radius, int((x2 - x1) / 2), int((y2 - y1) / 2)))
    points = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kw)


class CardFrame(tk.Frame):
    """圆角浅灰卡片容器：Canvas 绘制圆角底，子控件照常 pack 到本 Frame。

    标题使用 tk.Label，因此既保留 i18n 遍历可翻译的 text 选项，也让卡片
    外观接近参考图中的圆角分区。
    """

    def __init__(self, master: tk.Misc, text: str = "", padding: int = 8,
                 bg: str = BG, fill: str = CARD_BG, **kw: Any) -> None:
        super().__init__(master, bg=bg, bd=0, **kw)
        self._fill = fill
        self._canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self._canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._canvas.bind("<Configure>", lambda _e: self._redraw())
        self._header = tk.Frame(self, bg=fill, height=28)
        self._header.pack(fill=tk.X, side=tk.TOP)
        self._header.pack_propagate(False)
        if text:
            tk.Label(self._header, text=text, bg=fill, fg=FG,
                     font=CHIP_FONT_BOLD).pack(side=tk.LEFT,
                                               padx=(padding + 4, 0), pady=4)

    def _redraw(self) -> None:
        width = self.winfo_width()
        height = self.winfo_height()
        self._canvas.delete("all")
        if width < 4 or height < 4:
            return
        _round_rect(self._canvas, 1, 1, width - 2, height - 2, 12,
                    fill=self._fill, outline=CARD_BORDER, width=1)


class CapsuleTabs(tk.Frame):
    """自绘胶囊标签栏：读取 ttk.Notebook 的页签文字，点击切换页签。

    原生 Notebook 的 Tab 通过布局置空隐藏；页签文字仍保留在 Notebook 中，
    因此 i18n 遍历翻译后，调用 refresh() 即可同步胶囊文字。
    """

    def __init__(self, master: tk.Misc, notebook: ttk.Notebook) -> None:
        super().__init__(master, bg=BG)
        self.notebook = notebook
        self._font = tkfont.Font(family="Microsoft YaHei UI", size=10)
        self._font_bold = tkfont.Font(family="Microsoft YaHei UI", size=10,
                                      weight="bold")
        self._canvases: list[tk.Canvas] = []
        self._labels: list[str] = []
        self._build()
        notebook.bind("<<NotebookTabChanged>>",
                      lambda _e: self.refresh(labels=False))

    def _build(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        self._canvases = []
        self._labels = []
        for index, tab_id in enumerate(self.notebook.tabs()):
            self._labels.append(str(self.notebook.tab(tab_id, "text")))
            canvas = tk.Canvas(self, height=34, bg=BG, highlightthickness=0, bd=0)
            canvas.pack(side=tk.LEFT, padx=(0, 8))
            canvas.bind("<Button-1>",
                        lambda _e, i=index: self.notebook.select(i))
            self._canvases.append(canvas)
        self.refresh(labels=False)

    def refresh(self, labels: bool = True) -> None:
        tabs = self.notebook.tabs()
        if not tabs or len(tabs) != len(self._canvases):
            self._build()
            return
        if labels:
            for i, tab_id in enumerate(tabs):
                self._labels[i] = str(self.notebook.tab(tab_id, "text"))
        try:
            current = self.notebook.index("current")
        except tk.TclError:
            current = 0
        for i, canvas in enumerate(self._canvases):
            text = self._labels[i]
            width = max(76, self._font.measure(text) + 34)
            canvas.configure(width=width, cursor="hand2")
            canvas.delete("all")
            selected = i == current
            _round_rect(canvas, 2, 3, width - 2, 32, 14,
                        fill=CHIP_ON if selected else CHIP_BG, outline="")
            canvas.create_text(
                width // 2, 17, text=text,
                fill=CHIP_ON_FG if selected else CHIP_FG,
                font=self._font_bold if selected else self._font)


class SegmentedProgress(tk.Canvas):
    """分段式进度条：以若干圆角小段表示百分比，兼容 ``["value"]`` 写法。"""

    def __init__(self, master: tk.Misc, segments: int = 18, height: int = 12,
                 bg: str = BG, **kw: Any) -> None:
        super().__init__(master, height=height, bg=bg,
                         highlightthickness=0, bd=0, **kw)
        self._segments = max(1, segments)
        self._value = 0.0
        self.bind("<Configure>", lambda _e: self._draw())

    def set(self, value: float) -> None:
        self._value = max(0.0, min(100.0, float(value)))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width() or 260
        height = int(self.cget("height"))
        if width <= 8:
            return
        gap = 3
        seg_width = max(2.0, (width - gap * (self._segments - 1)) / self._segments)
        filled = self._value / 100.0 * self._segments
        for i in range(self._segments):
            x1 = i * (seg_width + gap)
            _round_rect(self, x1, 2, x1 + seg_width, height - 2, 3,
                        fill=SEG_DONE if i < filled else SEG_TODO, outline="")

    def __setitem__(self, key: str, value: Any) -> None:
        if key == "value":
            self.set(value)
        else:
            super().__setitem__(key, value)

    def __getitem__(self, key: str) -> Any:
        if key == "value":
            return self._value
        return super().__getitem__(key)


class StatusBadge(tk.Canvas):
    """胶囊状态徽章：显示短文本，可动态改色。"""

    def __init__(self, master: tk.Misc, text: str = "", fill: str = CHIP_BG,
                 fg: str = CHIP_FG, bg: str = BG) -> None:
        super().__init__(master, height=26, bg=bg, highlightthickness=0, bd=0)
        self._text = text
        self._fill = fill
        self._fg = fg
        self._font = tkfont.Font(family="Microsoft YaHei UI", size=9)
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def set(self, text: str, fill: str | None = None,
            fg: str | None = None) -> None:
        self._text = text
        if fill is not None:
            self._fill = fill
        if fg is not None:
            self._fg = fg
        self._draw()

    def _draw(self) -> None:
        width = max(28, self._font.measure(self._text) + 18)
        self.configure(width=width)
        self.delete("all")
        _round_rect(self, 1, 2, width - 1, 24, 11, fill=self._fill, outline="")
        self.create_text(width // 2, 13, text=self._text,
                         fill=self._fg, font=self._font)


class IconButton(tk.Canvas):
    """圆角方形图标按钮：参考图右上角的工具按钮样式。"""

    def __init__(self, master: tk.Misc, glyph: str,
                 command: Callable[[], None] | None = None,
                 tooltip: str = "", bg: str = BG) -> None:
        super().__init__(master, width=34, height=34, bg=bg,
                         highlightthickness=0, bd=0)
        self._command = command
        self._glyph = glyph
        self._draw()
        self.bind("<Button-1>", self._on_click)
        if tooltip:
            self._tooltip = tooltip

    def _draw(self, active: bool = False) -> None:
        self.delete("all")
        _round_rect(self, 2, 2, 32, 32, 8,
                    fill="#DCDCE2" if active else ICON_BG, outline="")
        self.create_text(17, 17, text=self._glyph, fill=ICON_FG,
                         font=("Microsoft YaHei UI", 14))

    def _on_click(self, _event: Any) -> None:
        self._draw(active=True)
        self.after(120, lambda: self._draw())
        if self._command:
            self._command()


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class ModelDeck:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(WINDOW_TITLE)
        self.root.geometry("1220x790")
        self.root.minsize(1060, 680)
        self.root.configure(bg=BG)

        self.manager = deck_core.DeckDownloadManager()
        self.events: queue.Queue[tuple[str, bool, Any]] = queue.Queue()
        self.config = deck_core.load_config()

        self.selection: dict[str, Any] = {}
        self.match_result: dict[str, Any] = {}
        self.catalog: list[str] = []
        self.tags: list[dict[str, Any]] = []
        self.selected_task_id: str | None = None
        self.task_states: dict[str, str] = {}
        self.tasks_seen = False
        self.installed_task_ids: set[str] = set()
        self.verified_task_ids: set[str] = set()
        self.auto_install_var = tk.BooleanVar(value=False)
        self.selected_match_tag: str | None = None
        self.selected_family: str | None = None

        # 官方热门模型页签状态
        self.hot_items: list[dict[str, Any]] = []
        self.hot_details: dict[str, dict[str, Any]] = {}
        self.hot_rows: list[dict[str, Any]] = []
        self.hot_fit: dict[str, dict[str, Any]] = {}
        self.hot_selected: dict[str, Any] | None = None
        self.hot_page = 1
        self.hot_cap_vars: dict[str, tk.BooleanVar] = {}
        self.hot_keyword_var = tk.StringVar()
        self.hot_sort_var = tk.StringVar(value="pulls")
        self.hot_desc_var = tk.BooleanVar(value=True)
        self.hot_installed_var = tk.BooleanVar(value=False)
        self.hot_page_var = tk.StringVar(value="1 / 1")
        self.hot_detail_var = i18n.I18nStringVar(value="选择模型查看官方公开详情")
        self.hot_fit_var = i18n.I18nStringVar(
            value="最低配置为工程估算（非官方发布）；点击「全部匹配本机」计算全部模型。")
        self.hot_import_target_var = tk.StringVar(value="workbuddy")

        self.service_var = i18n.I18nStringVar(value="检测中…")
        self.selection_var = i18n.I18nStringVar(value="尚未选择模型")
        self.status_var = i18n.I18nStringVar(value="就绪")
        self.hint_var = i18n.I18nStringVar(value="")
        # use_var 保存中文 label 作为源值；显示值随语言变化。
        # on_use_changed 用 i18n.source_of() 把译文还原成中文再比对数据。
        self.use_var = i18n.I18nStringVar()
        self.use_var.set(
            dict(deck_core.USE_CASES).get(
                self.config.get("use_case", "general"), "通用对话"))
        self.storage_var = tk.StringVar(value=self.config.get("storage_dir", ""))
        self.storage_effective_var = i18n.I18nStringVar(value="读取中…")
        self.timeout_var = tk.StringVar(value=str(self.config.get("timeout_s", 120)))
        self.workers_var = tk.StringVar(value=str(self.config.get("max_workers", 4)))
        self.autostart_var = tk.BooleanVar(value=bool(self.config.get("autostart_companion", True)))
        self.search_var = tk.StringVar()
        self.lang_var = tk.StringVar()
        self._i18n_originals: dict[str, str] = {}
        self.extra_capsule_tabs: list[CapsuleTabs] = []

        self._configure_styles()
        self._build_ui()
        self._build_context_menus()
        self._bind_shortcuts()
        self._apply_window_icon()
        self._apply_language()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._async(EVENT_SERVICE, deck_core.ollama_service_status)
        self._async(EVENT_HARDWARE, deck_core.hardware_profile, True)
        self._async(EVENT_MODELS, deck_core.installed_models)
        # 官方热门模型目录有 24h 缓存；首次打开即后台加载，切页即可见。
        self._async(EVENT_HOT_CATALOG, catalog_core.load_catalog, False)
        self._async("storage", deck_core.storage_info)
        self._tick()

    # ------------------------------------------------------------------
    # 样式
    # ------------------------------------------------------------------
    def _configure_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=("Microsoft YaHei UI", 10), background=BG, foreground=FG)
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 16, "bold"),
                        background=BG, foreground=FG)
        style.configure("Sub.TLabel", font=("Microsoft YaHei UI", 9),
                        background=BG, foreground=MUTED)
        style.configure("Panel.TLabelframe", background=PANEL)
        style.configure("TLabelframe", background=PANEL, borderwidth=1,
                        relief="groove")
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 10, "bold"),
                        background=PANEL, foreground=FG)
        style.configure("Accent.TButton", background=CHIP_ON, foreground=CHIP_ON_FG,
                        borderwidth=0, focusthickness=0, padding=(10, 5))
        style.map("Accent.TButton",
                  background=[("active", "#3A3A40"), ("disabled", "#D6D6DC")],
                  foreground=[("disabled", "#F0F0F3")])
        style.configure("Soft.TButton", background=CHIP_BG, foreground=CHIP_FG,
                        borderwidth=0, padding=(10, 5))
        style.map("Soft.TButton", background=[("active", "#DEDEE4")])
        style.configure("Danger.TButton", background=PANEL, foreground=ERR,
                        borderwidth=1, padding=(10, 5))
        style.map("Danger.TButton", background=[("active", "#FDECEA")])
        style.configure("Treeview", rowheight=28, fieldbackground=PANEL,
                        background=PANEL, foreground=FG, borderwidth=0)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"),
                        background="#EFEFF2", foreground=FG, relief="flat")
        style.map("Treeview.Heading", background=[("active", "#E4E4E9")])
        style.configure("Horizontal.TProgressbar", troughcolor=SEG_TODO,
                        background=ACCENT, borderwidth=0)
        # 保留原生 Notebook 页签可见：胶囊标签栏仅作补充，不隐藏任何功能入口。

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        main = tk.Frame(self.root, bg=BG, padx=16, pady=12)
        main.pack(fill=tk.BOTH, expand=True)

        header = tk.Frame(main, bg=BG)
        header.pack(fill=tk.X)
        title_box = tk.Frame(header, bg=BG)
        title_box.pack(side=tk.LEFT)
        tk.Label(title_box, text="workmummy", font=TITLE_FONT,
                 bg=BG, fg=FG).pack(anchor="w")
        tk.Label(title_box, text="本地模型 · 查看 / 布置 / 配置 / 下载",
                 font=SUB_FONT, bg=BG, fg=MUTED).pack(anchor="w")
        # 右上角：保留原文字按钮（功能入口不隐藏）+ 胶囊状态徽章
        self.service_badge = StatusBadge(header, text="检测中…")
        self.service_badge.pack(side=tk.RIGHT, pady=(4, 0))
        ttk.Button(header, text="显示悬浮猫", style="Soft.TButton",
                   command=self.on_show_companion).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(header, text="刷新", style="Soft.TButton",
                   command=self.refresh_all).pack(side=tk.RIGHT, padx=(8, 0))

        # 当前选择状态条：圆角卡片，与参考图内容区风格一致
        select_bar = CardFrame(main, text="当前选择", padding=10)
        select_bar.pack(fill=tk.X, pady=(10, 10))
        tk.Label(select_bar, textvariable=self.selection_var, bg=CARD_BG, fg=FG,
                 font=("Microsoft YaHei UI", 10),
                 anchor="w").pack(side=tk.LEFT, padx=(12, 0), fill=tk.X, expand=True)
        self.btn_select_download = ttk.Button(
            select_bar, text="下载所选版本", style="Accent.TButton",
            command=self.on_download_selection, state=tk.DISABLED)
        self.btn_select_download.pack(side=tk.RIGHT)
        self.btn_select_primary = ttk.Button(
            select_bar, text="设为主模型", style="Soft.TButton",
            command=self.on_set_primary_selection, state=tk.DISABLED)
        self.btn_select_primary.pack(side=tk.RIGHT, padx=(0, 8))

        # 胶囊标签栏先 pack，使其位于 Notebook 上方（Tk pack 顺序决定上下位置）
        self.notebook = ttk.Notebook(main)
        self.tab_match = tk.Frame(self.notebook, bg=BG, padx=10, pady=10)
        self.tab_catalog = tk.Frame(self.notebook, bg=BG, padx=10, pady=10)
        self.tab_tasks = tk.Frame(self.notebook, bg=BG, padx=10, pady=10)
        self.tab_hot = tk.Frame(self.notebook, bg=BG, padx=10, pady=10)
        self.tab_installed = tk.Frame(self.notebook, bg=BG, padx=10, pady=10)
        self.tab_settings = tk.Frame(self.notebook, bg=BG, padx=10, pady=10)
        self.notebook.add(self.tab_match, text="硬件与匹配")
        self.notebook.add(self.tab_catalog, text="模型库与版本")
        self.notebook.add(self.tab_tasks, text="下载任务")
        self.notebook.add(self.tab_hot, text="官方热门模型")
        self.notebook.add(self.tab_installed, text="已安装与布置")
        self.notebook.add(self.tab_settings, text="设置")

        # 自绘胶囊标签栏（原生页签仍保留可见，二者均可切换）
        self.capsule_tabs = CapsuleTabs(main, self.notebook)
        self.capsule_tabs.pack(fill=tk.X, pady=(10, 8))
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self._build_match_tab(self.tab_match)
        self._build_catalog_tab(self.tab_catalog)
        self._build_tasks_tab(self.tab_tasks)
        self._build_hot_tab(self.tab_hot)
        self._build_installed_tab(self.tab_installed)
        self._build_settings_tab(self.tab_settings)

        status = tk.Frame(main, bg=BG)
        status.pack(fill=tk.X, pady=(10, 0))
        tk.Label(status, textvariable=self.status_var, bg=BG, fg=FG,
                 anchor="w", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0,
                                                                 sticky="w")
        self.total_progress = SegmentedProgress(status, segments=16, height=12)
        self.total_progress.grid(row=0, column=1, sticky="e", padx=12)
        tk.Label(status, textvariable=self.hint_var, font=SUB_FONT, fg=MUTED,
                 bg=BG).grid(row=0, column=2, sticky="e")
        status.columnconfigure(0, weight=1)

    # ------------------------------------------------------------------
    # 多语言：收集原始文案 + 应用译文
    # ------------------------------------------------------------------
    def _i18n_record(self, key: str, original: str) -> str:
        """记录控件原始中文文案（只记一次），返回当前语言应显示的文案。"""
        if key not in self._i18n_originals:
            self._i18n_originals[key] = original
        return i18n.t(self._i18n_originals[key])

    def _apply_language(self) -> None:
        """把当前语言应用到所有已建控件；可在运行中反复调用。

        仅翻译展示文案：控件 text、页签标题、树表头、菜单项、树中已知
        占位文案以及展示型 StringVar。模型名/版本号/路径等技术数据不翻译。
        """
        self._i18n_originals: dict[str, str] = getattr(self, "_i18n_originals", {})

        def walk(widget: tk.Misc) -> None:
            wid = str(widget)
            options = widget.keys() if hasattr(widget, "keys") else []
            # 普通 text 文案
            if "text" in options:
                try:
                    current = str(widget.cget("text"))
                except tk.TclError:
                    current = ""
                if current:
                    key = wid + ":text"
                    shown = self._i18n_record(key, current)
                    try:
                        widget.configure(text=shown)
                    except tk.TclError:
                        pass
            # Notebook 页签标题
            if isinstance(widget, ttk.Notebook):
                for index, tab_id in enumerate(widget.tabs()):
                    current = str(widget.tab(tab_id, "text"))
                    key = wid + f":tab:{index}"
                    shown = self._i18n_record(key, current)
                    widget.tab(tab_id, text=shown)
            # Treeview 表头 + 已知占位行值
            if isinstance(widget, ttk.Treeview):
                for col in widget["columns"]:
                    current = str(widget.heading(col, "text"))
                    key = wid + f":heading:{col}"
                    shown = self._i18n_record(key, current)
                    widget.heading(col, text=shown)
                for item in widget.get_children(""):
                    values = list(widget.item(item, "values"))
                    for i, value in enumerate(values):
                        text = str(value)
                        if text in i18n.TRANSLATIONS.get("en", {}):
                            key = wid + f":cell:{item}:{i}"
                            shown = self._i18n_record(key, text)
                            values[i] = shown
                    widget.item(item, values=values)
            # 菜单项标签
            if isinstance(widget, tk.Menu):
                try:
                    end = widget.index("end")
                except tk.TclError:
                    end = None
                if end is not None:
                    for i in range(end + 1):
                        try:
                            current = str(widget.entrycget(i, "label"))
                        except tk.TclError:
                            continue
                        key = wid + f":menu:{i}"
                        shown = self._i18n_record(key, current)
                        widget.entryconfigure(i, label=shown)
            # Combobox 的下拉值（用途、排序、导入目标）
            if isinstance(widget, ttk.Combobox):
                values = list(widget.cget("values"))
                key = wid + ":values"
                if values:
                    shown_values = [
                        self._i18n_record(f"{key}:{i}", v)
                        for i, v in enumerate(values)
                    ]
                    widget.configure(values=shown_values)
            for child in widget.winfo_children():
                walk(child)

        walk(self.root)

        # 刷新所有展示型 I18nStringVar（含 use_var 的显示值）
        for value in vars(self).values():
            if isinstance(value, i18n.I18nStringVar):
                if value is self.use_var:
                    continue  # use_var 由 on_language_changed 显式重置
                value.refresh()

        # 用途下拉当前值跟随翻译
        if getattr(self, "use_var", None) is not None:
            self.use_combo.configure(
                values=[i18n.t(label) for _key, label in deck_core.USE_CASES])

        # 自绘胶囊标签在服务状态与页签译文更新后重绘
        if getattr(self, "capsule_tabs", None) is not None:
            self.capsule_tabs.refresh()
            for tabs in getattr(self, "extra_capsule_tabs", []):
                tabs.refresh()
        status_text = self.service_var.get()
        if getattr(self, "service_badge", None) is not None and status_text:
            self.service_badge.set(i18n.t(str(status_text).lstrip("● ")))

    # -- 页签 1：硬件与匹配 ------------------------------------------------
    def _build_match_tab(self, parent: tk.Frame) -> None:
        top = tk.Frame(parent, bg=BG)
        top.pack(fill=tk.X)
        tk.Label(top, text="用途", bg=BG, fg=FG).pack(side=tk.LEFT)
        self.use_combo = ttk.Combobox(top, textvariable=self.use_var, width=16,
                                      state="readonly",
                                      values=[f"{label}" for _key, label in deck_core.USE_CASES])
        self.use_combo.pack(side=tk.LEFT, padx=(6, 10))
        self.use_combo.bind("<<ComboboxSelected>>", self.on_use_changed)
        ttk.Button(top, text="按硬件匹配推荐", style="Accent.TButton",
                   command=self.on_match).pack(side=tk.LEFT)
        ttk.Button(top, text="重新检测硬件", style="Soft.TButton",
                   command=self.on_refresh_hardware).pack(side=tk.LEFT, padx=(8, 0))

        body = tk.Frame(parent, bg=BG)
        body.pack(fill=tk.BOTH, expand=True, pady=(10, 0))

        hw_box = CardFrame(body, text="本机硬件", padding=8)
        hw_box.pack(side=tk.LEFT, fill=tk.Y)
        self.hw_tree = ttk.Treeview(hw_box, columns=("item", "value"), show="headings",
                                    height=8)
        self.hw_tree.heading("item", text="项目")
        self.hw_tree.heading("value", text="数值")
        self.hw_tree.column("item", width=80, anchor="w")
        self.hw_tree.column("value", width=255, anchor="w")
        self.hw_tree.pack(fill=tk.BOTH, expand=True)
        self.hw_tree.insert("", tk.END, values=("探测状态", "正在检测本机硬件…"))
        self.basis_var = i18n.I18nStringVar(value="尚未计算匹配预算。")
        tk.Label(hw_box, textvariable=self.basis_var, font=SUB_FONT, fg=MUTED, bg=BG,
                 wraplength=300, justify=tk.LEFT).pack(fill=tk.X, pady=(8, 0))

        match_box = CardFrame(body, text="匹配结果", padding=8)
        match_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0))
        columns = ("level", "model", "params", "need", "version", "size",
                   "tier", "reasoning", "video", "state")
        self.match_tree = ttk.Treeview(match_box, columns=columns, show="headings",
                                       height=9)
        for col, text, width in (
            ("level", "匹配度", 70),
            ("model", "推荐模型", 120),
            ("params", "参数", 70),
            ("need", "估算占用", 80),
            ("version", "推荐版本", 130),
            ("size", "版本体积", 90),
            ("tier", "速度档位", 150),
            ("reasoning", "推理能力", 80),
            ("video", "视频/视觉", 90),
            ("state", "本机状态", 80),
        ):
            self.match_tree.heading(col, text=text)
            self.match_tree.column(col, width=width, anchor="w")
        for level, colour in LEVEL_COLOURS.items():
            self.match_tree.tag_configure(level, foreground=colour)
        self.match_tree.insert("", tk.END, values=(
            "—", "正在按硬件匹配…", "", "", "", "", "", "", "", ""))
        scroll = ttk.Scrollbar(match_box, orient=tk.VERTICAL, command=self.match_tree.yview)
        hscroll = ttk.Scrollbar(match_box, orient=tk.HORIZONTAL,
                                command=self.match_tree.xview)
        self.match_tree.configure(yscrollcommand=scroll.set,
                                  xscrollcommand=hscroll.set)
        self.match_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        hscroll.pack(side=tk.BOTTOM, fill=tk.X)
        self.match_tree.bind("<<TreeviewSelect>>", self.on_match_selected)
        self.match_tree.bind("<Double-Button-1>", self.on_match_double_click)
        self.match_tree.bind("<Button-3>", lambda e: self._on_tree_right_click(
            e, self.match_tree, self.match_menu, self.on_match_selected))

        actions = tk.Frame(match_box, bg=BG)
        actions.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(actions, text="下载并选用推荐版本", style="Accent.TButton",
                   command=self.on_download_match).pack(side=tk.LEFT)
        ttk.Button(actions, text="加入备用池", style="Soft.TButton",
                   command=self.on_add_match_to_pool).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="查看官方版本", style="Soft.TButton",
                   command=self.on_match_official_tags).pack(side=tk.LEFT)

        self.match_note = i18n.I18nStringVar(value="")
        tk.Label(parent, textvariable=self.match_note, font=SUB_FONT, fg=MUTED, bg=BG,
                 wraplength=1120, justify=tk.LEFT).pack(fill=tk.X, pady=(8, 0))

    # -- 页签 2：模型库与版本 ----------------------------------------------
    def _build_catalog_tab(self, parent: tk.Frame) -> None:
        top = tk.Frame(parent, bg=BG)
        top.pack(fill=tk.X)
        tk.Label(top, text="搜索模型家族", bg=BG, fg=FG).pack(side=tk.LEFT)
        entry = ttk.Entry(top, textvariable=self.search_var, width=30)
        entry.pack(side=tk.LEFT, padx=(6, 8))
        entry.bind("<Return>", lambda _e: self.on_load_catalog())
        ttk.Button(top, text="查询", style="Soft.TButton",
                   command=self.on_load_catalog).pack(side=tk.LEFT)
        ttk.Button(top, text="加载官方库", style="Soft.TButton",
                   command=self.on_load_catalog).pack(side=tk.LEFT, padx=(8, 0))

        body = tk.Frame(parent, bg=BG)
        body.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        left = CardFrame(body, text="官方模型家族", padding=8)
        left.pack(side=tk.LEFT, fill=tk.Y)
        self.catalog_tree = ttk.Treeview(left, columns=("name",), show="headings",
                                         height=14)
        self.catalog_tree.heading("name", text="家族")
        self.catalog_tree.column("name", width=200, anchor="w")
        self.catalog_tree.pack(fill=tk.BOTH, expand=True)
        self.catalog_tree.insert("", tk.END, values=("正在加载官方模型库…",))
        self.catalog_tree.bind("<<TreeviewSelect>>", self.on_family_selected)

        right = CardFrame(body, text="可用版本（tag）", padding=8)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0))
        columns = ("tag", "size", "published", "badge")
        self.tags_tree = ttk.Treeview(right, columns=columns, show="headings", height=14)
        for col, text, width in (
            ("tag", "版本 Tag", 260),
            ("size", "体积", 110),
            ("published", "发布时间", 140),
            ("badge", "标记", 80),
        ):
            self.tags_tree.heading(col, text=text)
            self.tags_tree.column(col, width=width, anchor="w")
        scroll = ttk.Scrollbar(right, orient=tk.VERTICAL, command=self.tags_tree.yview)
        self.tags_tree.configure(yscrollcommand=scroll.set)
        self.tags_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tags_tree.insert("", tk.END,
                              values=("选择左侧模型家族以查看可用版本", "", "", ""))
        self.tags_tree.bind("<<TreeviewSelect>>", self.on_tag_selected)
        self.tags_tree.bind("<Double-Button-1>", self.on_tag_double_click)
        self.tags_tree.bind("<Button-3>", lambda e: self._on_tree_right_click(
            e, self.tags_tree, self.tags_menu, self.on_tag_selected))

        actions = tk.Frame(parent, bg=BG)
        actions.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(actions, text="选为当前版本", style="Soft.TButton",
                   command=self.on_choose_tag).pack(side=tk.LEFT)
        ttk.Button(actions, text="下载当前版本", style="Accent.TButton",
                   command=self.on_download_selection).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="加入备用池", style="Soft.TButton",
                   command=self.on_add_selection_to_pool).pack(side=tk.LEFT)

    # -- 页签 3：下载任务 --------------------------------------------------
    def _build_tasks_tab(self, parent: tk.Frame) -> None:
        box = CardFrame(parent, text="下载任务", padding=8)
        box.pack(fill=tk.BOTH, expand=True)

        # 子分区胶囊：进行中 / 已下载（先 pack 胶囊，位于子 Notebook 上方）
        self.task_sub_notebook = ttk.Notebook(box)
        self.tab_tasks_active = tk.Frame(self.task_sub_notebook, bg=PANEL)
        self.tab_tasks_done = tk.Frame(self.task_sub_notebook, bg=PANEL)
        self.task_sub_notebook.add(self.tab_tasks_active, text="进行中")
        self.task_sub_notebook.add(self.tab_tasks_done, text="已下载")
        self.task_sub_capsules = CapsuleTabs(box, self.task_sub_notebook)
        self.task_sub_capsules.pack(fill=tk.X, pady=(0, 6))
        self.task_sub_notebook.pack(fill=tk.BOTH, expand=True)
        self.extra_capsule_tabs.append(self.task_sub_capsules)

        columns = ("model", "state", "progress", "speed", "eta", "detail")
        widths = (
            ("model", 240), ("state", 90), ("progress", 80),
            ("speed", 110), ("eta", 90), ("detail", 300),
        )

        def build_tree(master: tk.Frame) -> tuple[ttk.Treeview, ttk.Scrollbar]:
            tree = ttk.Treeview(master, columns=columns, show="headings", height=9)
            for col, (text, width) in zip(columns, widths):
                tree.heading(col, text=text)
                tree.column(col, width=width, anchor="w")
            for state, colour in STATE_COLOURS.items():
                tree.tag_configure(state, foreground=colour)
            bar = ttk.Scrollbar(master, orient=tk.VERTICAL, command=tree.yview)
            tree.configure(yscrollcommand=bar.set)
            tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            bar.pack(side=tk.RIGHT, fill=tk.Y)
            tree.bind("<<TreeviewSelect>>", self.on_task_selected)
            tree.bind("<Button-3>", lambda e, t=tree: self._on_tree_right_click(
                e, t, self.task_menu, self.on_task_selected))
            return tree, bar

        self.task_tree, _active_scroll = build_tree(self.tab_tasks_active)
        self.done_tree, _done_scroll = build_tree(self.tab_tasks_done)

        detail = CardFrame(parent, text="任务详情", padding=10)
        detail.pack(fill=tk.X, pady=(10, 0))
        self.task_progress = SegmentedProgress(detail, segments=20, height=12,
                                               bg=CARD_BG)
        self.task_progress.pack(fill=tk.X, pady=(0, 8))
        self.task_detail_var = i18n.I18nStringVar(value="未选择任务")
        tk.Label(detail, textvariable=self.task_detail_var, font=SUB_FONT, fg=MUTED,
                 bg=BG).pack(fill=tk.X)
        self.auto_install_check = StatusCheckbutton(
            detail, text="下载完成后安装到 WorkBuddy 并验证调用",
            variable=self.auto_install_var)
        self.auto_install_check.pack(anchor="w", pady=(6, 0))
        actions = tk.Frame(detail, bg=BG)
        actions.pack(fill=tk.X, pady=(8, 0))
        self.btn_pause = ttk.Button(actions, text="暂停", style="Soft.TButton",
                                    command=self.on_pause, state=tk.DISABLED)
        self.btn_resume = ttk.Button(actions, text="继续", style="Soft.TButton",
                                     command=self.on_resume, state=tk.DISABLED)
        self.btn_cancel = ttk.Button(actions, text="取消", style="Soft.TButton",
                                     command=self.on_cancel, state=tk.DISABLED)
        self.btn_retry = ttk.Button(actions, text="重试", style="Soft.TButton",
                                    command=self.on_retry, state=tk.DISABLED)
        self.btn_install = ttk.Button(actions, text="安装所选到 WorkBuddy",
                                      style="Accent.TButton",
                                      command=self.on_install_selected,
                                      state=tk.DISABLED)
        for button in (self.btn_pause, self.btn_resume, self.btn_cancel,
                       self.btn_retry, self.btn_install):
            button.pack(side=tk.LEFT, padx=(0, 8))

    # -- 页签 4：官方热门模型 ----------------------------------------------
    def _build_hot_tab(self, parent: tk.Frame) -> None:
        # 顶部：筛选与排序
        filters = CardFrame(parent, text="筛选与排序（数据来自 Ollama 官方公开渠道）",
                                 padding=8)
        filters.pack(fill=tk.X)
        row1 = tk.Frame(filters, bg=BG)
        row1.pack(fill=tk.X)
        tk.Label(row1, text="关键词", bg=BG, fg=FG).pack(side=tk.LEFT)
        entry = ttk.Entry(row1, textvariable=self.hot_keyword_var, width=24)
        entry.pack(side=tk.LEFT, padx=(6, 12))
        entry.bind("<Return>", lambda _e: self.on_hot_search())
        ttk.Button(row1, text="搜索", style="Soft.TButton",
                   command=self.on_hot_search).pack(side=tk.LEFT)
        ttk.Button(row1, text="刷新官方数据", style="Soft.TButton",
                   command=self.on_hot_refresh).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(row1, text="全部匹配本机", style="Accent.TButton",
                   command=self.on_hot_match_all).pack(side=tk.LEFT, padx=(8, 0))
        tk.Label(row1, text="排序", bg=BG, fg=FG).pack(side=tk.LEFT, padx=(16, 6))
        sort_box = ttk.Combobox(row1, textvariable=self.hot_sort_var, state="readonly",
                                width=10, values=list(catalog_core.SORTS))
        sort_box.pack(side=tk.LEFT)
        sort_box.bind("<<ComboboxSelected>>", lambda _e: self.on_hot_search())
        ttk.Checkbutton(row1, text="降序", variable=self.hot_desc_var,
                        command=self.on_hot_search).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Checkbutton(row1, text="仅看已安装", variable=self.hot_installed_var,
                        command=self.on_hot_search).pack(side=tk.LEFT, padx=(8, 0))

        row2 = tk.Frame(filters, bg=BG)
        row2.pack(fill=tk.X, pady=(8, 0))
        tk.Label(row2, text="官方能力标签", bg=BG, fg=FG).pack(side=tk.LEFT)
        for cap in ("tools", "thinking", "vision", "embedding", "audio", "cloud"):
            var = tk.BooleanVar(value=False)
            self.hot_cap_vars[cap] = var
            ttk.Checkbutton(row2, text=cap, variable=var,
                            command=self.on_hot_search).pack(side=tk.LEFT, padx=(6, 0))
        tk.Label(row2, text="  （vision=视觉理解，非视频剪辑）", bg=BG, fg=MUTED,
                 font=SUB_FONT).pack(side=tk.LEFT)

        row3 = tk.Frame(filters, bg=BG)
        row3.pack(fill=tk.X, pady=(8, 0))
        tk.Label(row3, textvariable=self.hot_fit_var, font=SUB_FONT, fg=MUTED,
                 bg=BG, wraplength=1140, justify=tk.LEFT).pack(side=tk.LEFT)

        # 中部：列表 + 详情
        body = tk.Frame(parent, bg=BG)
        body.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        left = CardFrame(body, text="官方模型列表", padding=8)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        columns = ("name", "minhw", "fit", "pulls", "params", "caps",
                   "context", "size", "updated", "state")
        self.hot_tree = ttk.Treeview(left, columns=columns, show="headings", height=12)
        for col, text, width in (
            ("name", "模型家族", 130), ("minhw", "最低配置(估)", 140),
            ("fit", "本机匹配", 70), ("pulls", "官方 Pulls", 75),
            ("params", "参数规模", 80), ("caps", "官方能力标签", 110),
            ("context", "上下文", 70), ("size", "体积(GB)", 70),
            ("updated", "官方更新", 80), ("state", "本机状态", 70),
        ):
            self.hot_tree.heading(col, text=text)
            self.hot_tree.column(col, width=width, anchor="w")
        for level, colour in FIT_COLOURS.items():
            self.hot_tree.tag_configure(level, foreground=colour)
        scroll = ttk.Scrollbar(left, orient=tk.VERTICAL, command=self.hot_tree.yview)
        hscroll = ttk.Scrollbar(left, orient=tk.HORIZONTAL, command=self.hot_tree.xview)
        self.hot_tree.configure(yscrollcommand=scroll.set, xscrollcommand=hscroll.set)
        self.hot_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        hscroll.pack(side=tk.BOTTOM, fill=tk.X)
        self.hot_tree.bind("<<TreeviewSelect>>", self.on_hot_select)
        self.hot_tree.bind("<Double-Button-1>", self.on_hot_double_click)
        self.hot_tree.bind("<Button-3>", lambda e: self._on_tree_right_click(
            e, self.hot_tree, self.hot_menu, self.on_hot_select))
        self.hot_tree.insert("", tk.END,
                             values=("加载中…", "", "", "", "", "", "", "", "", ""))

        right = CardFrame(body, text="模型详情（官方公开字段 + 本机估算）", padding=10)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0))
        self.hot_detail_text = tk.Text(right, wrap="word", height=14,
                                       bg=PANEL, fg=FG, font=("Microsoft YaHei UI", 9),
                                       relief="flat")
        self.hot_detail_text.pack(fill=tk.BOTH, expand=True)
        self.hot_detail_text.insert("1.0", self.hot_detail_var.get())

        # 底部：分页 + 操作
        actions = tk.Frame(parent, bg=BG)
        actions.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(actions, text="上一页", style="Soft.TButton",
                   command=lambda: self.on_hot_page(-1)).pack(side=tk.LEFT)
        tk.Label(actions, textvariable=self.hot_page_var, bg=BG, fg=FG,
                 width=12).pack(side=tk.LEFT, padx=8)
        ttk.Button(actions, text="下一页", style="Soft.TButton",
                   command=lambda: self.on_hot_page(1)).pack(side=tk.LEFT)
        ttk.Button(actions, text="下载所选模型", style="Accent.TButton",
                   command=self.on_hot_download).pack(side=tk.LEFT, padx=(16, 0))
        tk.Label(actions, text="导入到", bg=BG, fg=FG).pack(side=tk.LEFT, padx=(16, 6))
        target_box = ttk.Combobox(
            actions, textvariable=self.hot_import_target_var, state="readonly", width=12,
            values=list(catalog_core.IMPORT_TARGETS))
        target_box.pack(side=tk.LEFT)
        ttk.Button(actions, text="导入到模型库", style="Soft.TButton",
                   command=self.on_hot_import).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="查看导入状态", style="Soft.TButton",
                   command=self.on_hot_import_status).pack(side=tk.LEFT, padx=(8, 0))

    # -- 页签 5：已安装与布置 ----------------------------------------------
    def _build_installed_tab(self, parent: tk.Frame) -> None:
        top = tk.Frame(parent, bg=BG)
        top.pack(fill=tk.X)
        self.deploy_var = i18n.I18nStringVar(value="主模型：—  备用池：—")
        tk.Label(top, textvariable=self.deploy_var, font=SUB_FONT, fg=MUTED,
                 bg=BG).pack(side=tk.LEFT)
        ttk.Button(top, text="刷新列表", style="Soft.TButton",
                   command=lambda: self._async(EVENT_MODELS, deck_core.installed_models)
                   ).pack(side=tk.RIGHT)
        ttk.Button(top, text="打开模型目录", style="Soft.TButton",
                   command=self.on_open_models_dir).pack(side=tk.RIGHT, padx=(0, 8))

        # 两栏按 WorkBuddy 模型清单划分：已安装=清单内，未安装=已下载但清单外。
        # 已下载未安装的模型留在右栏，不再混进「已安装模型」列表。
        lists = tk.Frame(parent, bg=BG)
        lists.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        columns = ("name", "size", "modified", "role")
        headers = (
            ("name", "模型名称", 260),
            ("size", "体积", 110),
            ("modified", "修改时间", 240),
            ("role", "布置角色", 120),
        )

        installed_box = CardFrame(lists, text="已安装模型（已加入 WorkBuddy 清单）",
                                  padding=8)
        installed_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.models_tree = ttk.Treeview(installed_box, columns=columns, show="headings")
        for col, text, width in headers:
            self.models_tree.heading(col, text=text)
            self.models_tree.column(col, width=width, anchor="w")
        self.models_tree.tag_configure("primary", foreground=ACCENT)
        self.models_tree.tag_configure("pool", foreground="#1565C0")
        self.models_tree.bind("<Button-3>", lambda e: self._on_tree_right_click(
            e, self.models_tree, self.installed_menu, None))
        scroll = ttk.Scrollbar(installed_box, orient=tk.VERTICAL,
                               command=self.models_tree.yview)
        self.models_tree.configure(yscrollcommand=scroll.set)
        self.models_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        pending_box = CardFrame(lists, text="未安装（已下载，未加入 WorkBuddy 清单）",
                                padding=8)
        pending_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0))
        self.not_installed_tree = ttk.Treeview(pending_box, columns=columns,
                                               show="headings")
        for col, text, width in headers:
            self.not_installed_tree.heading(col, text=text)
            self.not_installed_tree.column(col, width=width, anchor="w")
        self.not_installed_tree.tag_configure("pending", foreground=MUTED)
        self.not_installed_tree.bind("<Button-3>", lambda e: self._on_tree_right_click(
            e, self.not_installed_tree, self.not_installed_menu, None))
        pending_scroll = ttk.Scrollbar(pending_box, orient=tk.VERTICAL,
                                       command=self.not_installed_tree.yview)
        self.not_installed_tree.configure(yscrollcommand=pending_scroll.set)
        self.not_installed_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        pending_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        actions = tk.Frame(parent, bg=BG)
        actions.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(actions, text="设为主模型", style="Soft.TButton",
                   command=self.on_set_primary_installed).pack(side=tk.LEFT)
        ttk.Button(actions, text="加入备用池", style="Soft.TButton",
                   command=self.on_add_installed_to_pool).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="移出备用池", style="Soft.TButton",
                   command=self.on_remove_installed_from_pool).pack(side=tk.LEFT)
        ttk.Button(actions, text="删除模型", style="Danger.TButton",
                   command=self.on_delete_installed).pack(side=tk.LEFT, padx=(8, 0))

    # -- 页签 5：设置 ------------------------------------------------------
    def _build_settings_tab(self, parent: tk.Frame) -> None:
        storage = CardFrame(parent, text="模型存储位置", padding=12)
        storage.pack(fill=tk.X)
        storage_body = tk.Frame(storage, bg=CARD_BG)
        storage_body.pack(fill=tk.X, padx=12, pady=(0, 10))
        tk.Label(storage_body, text="当前生效目录：", bg=CARD_BG).grid(
            row=0, column=0, sticky="w")
        tk.Label(storage_body, textvariable=self.storage_effective_var, bg=CARD_BG,
                 fg=ACCENT, wraplength=880, justify=tk.LEFT).grid(
                     row=0, column=1, columnspan=3, sticky="w", padx=8, pady=(0, 8))
        tk.Label(storage_body, text="新目录：", bg=CARD_BG).grid(
            row=1, column=0, sticky="w")
        ttk.Entry(storage_body, textvariable=self.storage_var, width=70).grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Button(storage_body, text="选择文件夹", style="Soft.TButton",
                   command=self.on_browse_storage).grid(row=1, column=3)
        ttk.Button(storage_body, text="保存并生效", style="Accent.TButton",
                   command=self.on_save_storage).grid(row=2, column=1, sticky="w",
                                                     pady=(12, 0), padx=8)
        ttk.Button(storage_body, text="打开该目录", style="Soft.TButton",
                   command=self.on_open_storage).grid(row=2, column=2, sticky="w",
                                                     pady=(12, 0))
        storage_body.columnconfigure(1, weight=1)

        runtime = CardFrame(parent, text="推理与随行助手", padding=12)
        runtime.pack(fill=tk.X, pady=(12, 0))
        runtime_body = tk.Frame(runtime, bg=CARD_BG)
        runtime_body.pack(fill=tk.X, padx=12, pady=(0, 10))
        tk.Label(runtime_body, text="推理超时（秒）：", bg=CARD_BG).grid(
            row=0, column=0, sticky="w")
        ttk.Entry(runtime_body, textvariable=self.timeout_var, width=10).grid(
            row=0, column=1, sticky="w", padx=8)
        tk.Label(runtime_body, text="并发模型数：", bg=CARD_BG).grid(
            row=0, column=2, sticky="w", padx=(24, 0))
        ttk.Entry(runtime_body, textvariable=self.workers_var, width=10).grid(
            row=0, column=3, sticky="w", padx=8)
        ttk.Checkbutton(runtime_body, text="🐱 悬浮助手随系统启动",
                        variable=self.autostart_var).grid(row=1, column=0,
                                                          columnspan=2, sticky="w",
                                                          pady=(12, 0))
        ttk.Button(runtime_body, text="保存设置", style="Accent.TButton",
                   command=self.on_save_settings).grid(row=1, column=2, sticky="w",
                                                      pady=(12, 0), padx=(24, 0))
        ttk.Button(runtime_body, text="重建桌面图标", style="Soft.TButton",
                   command=self.on_rebuild_shortcut).grid(row=1, column=3, sticky="w",
                                                          pady=(12, 0))

        language = CardFrame(parent, text="界面语言 / Interface Language", padding=12)
        language.pack(fill=tk.X, pady=(12, 0))
        language_body = tk.Frame(language, bg=CARD_BG)
        language_body.pack(fill=tk.X, padx=12, pady=(0, 10))
        tk.Label(language_body, text="语言：", bg=CARD_BG).grid(
            row=0, column=0, sticky="w")
        self.lang_combo = ttk.Combobox(
            language_body, textvariable=self.lang_var, state="readonly", width=30,
            values=[f"{native}  ({en})" for _code, native, en in i18n.LANGUAGES])
        self.lang_combo.grid(row=0, column=1, sticky="w", padx=8)
        ttk.Button(language_body, text="应用语言", style="Accent.TButton",
                   command=self.on_language_changed).grid(row=0, column=2, sticky="w")
        self.lang_coverage_var = tk.StringVar(value="")
        tk.Label(language_body, textvariable=self.lang_coverage_var, font=SUB_FONT,
                 fg=MUTED, bg=CARD_BG, wraplength=1000, justify=tk.LEFT).grid(
                     row=1, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self._refresh_language_coverage()

        note = ("说明：存储目录写入用户环境变量 OLLAMA_MODELS 与 workmummy 配置；"
                "Ollama 需重启后才会读取新目录。桌面图标指向本 workmummy 主窗口，"
                "双击即可再次打开。")
        tk.Label(parent, text=note, font=SUB_FONT, fg=MUTED, bg=BG, wraplength=1120,
                 justify=tk.LEFT).pack(fill=tk.X, pady=(14, 0))

    # ------------------------------------------------------------------
    # 窗口图标
    # ------------------------------------------------------------------
    def _apply_window_icon(self) -> None:
        """给窗口套上桌面同款图标；图标缺失时静默跳过，不影响启动。"""
        icon = HERE.parent / "assets" / "workmummy-deck.ico"
        if not icon.exists():
            return
        try:
            self.root.iconbitmap(default=str(icon))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # 右键菜单与快捷键
    # ------------------------------------------------------------------
    def _build_context_menus(self) -> None:
        """Create one context menu per list; shortcuts are shown in labels."""
        self.match_menu = tk.Menu(self.root, tearoff=0)
        self.match_menu.add_command(label="下载推荐版本  Ctrl+D",
                                    command=self.on_download_match)
        self.match_menu.add_separator()
        self.match_menu.add_command(label="查看官方版本",
                                    command=self.on_match_official_tags)
        self.match_menu.add_command(label="加入备用池",
                                    command=self.on_add_match_to_pool)

        self.tags_menu = tk.Menu(self.root, tearoff=0)
        self.tags_menu.add_command(label="下载当前版本  Ctrl+D",
                                   command=self.on_download_selection)
        self.tags_menu.add_separator()
        self.tags_menu.add_command(label="设为主模型",
                                   command=self.on_set_primary_selection)
        self.tags_menu.add_command(label="加入备用池",
                                   command=self.on_add_selection_to_pool)

        self.task_menu = tk.Menu(self.root, tearoff=0)
        self.task_menu.add_command(label="暂停 / 继续  Ctrl+P",
                                   command=self.on_toggle_pause)
        self.task_menu.add_command(label="取消  Ctrl+K",
                                   command=self.on_cancel)
        self.task_menu.add_command(label="删除任务  Delete",
                                   command=self.on_delete_task)
        self.task_menu.add_separator()
        self.task_menu.add_command(label="重新下载",
                                   command=self.on_retry)
        self.task_menu.add_command(label="安装所选到 WorkBuddy",
                                   command=self.on_install_selected)

        self.hot_menu = tk.Menu(self.root, tearoff=0)
        self.hot_menu.add_command(label="下载所选模型  Ctrl+D",
                                  command=self.on_hot_download)
        self.hot_menu.add_separator()
        self.hot_menu.add_command(label="导入到模型库",
                                  command=self.on_hot_import)

        self.installed_menu = tk.Menu(self.root, tearoff=0)
        self.installed_menu.add_command(label="设为主模型",
                                        command=self.on_set_primary_installed)
        self.installed_menu.add_command(label="加入备用池",
                                        command=self.on_add_installed_to_pool)
        self.installed_menu.add_command(label="移出备用池",
                                        command=self.on_remove_installed_from_pool)
        self.installed_menu.add_separator()
        self.installed_menu.add_command(label="导入到 WorkBuddy 模型清单",
                                        command=self.on_import_installed_to_workbuddy)
        self.installed_menu.add_separator()
        self.installed_menu.add_command(label="删除模型  Delete",
                                        command=self.on_delete_installed)

        # 未安装栏（已下载但未加入 WorkBuddy 清单）：右键直接加入清单。
        self.not_installed_menu = tk.Menu(self.root, tearoff=0)
        self.not_installed_menu.add_command(
            label="加入 WorkBuddy 模型清单",
            command=self.on_import_not_installed_to_workbuddy)
        self.not_installed_menu.add_separator()
        self.not_installed_menu.add_command(label="删除模型  Delete",
                                            command=self.on_delete_not_installed)

    def _bind_shortcuts(self) -> None:
        """Bind global shortcuts; typing in an entry keeps native behaviour."""
        self.root.bind_all("<Control-d>", self.on_shortcut_download)
        self.root.bind_all("<Control-p>", self.on_shortcut_pause)
        self.root.bind_all("<Control-k>", self.on_shortcut_cancel)
        self.root.bind_all("<Delete>", self.on_shortcut_delete)

    @staticmethod
    def _is_text_focus(widget: Any) -> bool:
        """True when the keyboard focus is in an Entry/Spinbox/Text widget."""
        if widget is None:
            return False
        try:
            cls = widget.winfo_class()
        except tk.TclError:
            return False
        return cls in ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text")

    def _shortcut_allowed(self, event: tk.Event) -> bool:
        """Ignore shortcuts while the user is editing text in a widget."""
        return not self._is_text_focus(event.widget)

    def _on_tree_right_click(self, event: tk.Event, tree: ttk.Treeview,
                             menu: tk.Menu,
                             select_callback: Callable[..., Any] | None) -> None:
        """Select the row under the pointer, then post its context menu."""
        iid = tree.identify_row(event.y)
        if iid:
            tree.selection_set(iid)
            tree.focus(iid)
            if select_callback is not None:
                select_callback()
        else:
            tree.selection_remove(*tree.selection())
            if select_callback is not None:
                select_callback()
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def on_shortcut_download(self, event: tk.Event) -> None:
        """Ctrl+D: download from the currently visible tab."""
        if not self._shortcut_allowed(event):
            return
        tab = self.notebook.index(self.notebook.select())
        actions = {
            0: self.on_download_match,
            1: self.on_download_selection,
            2: self.on_retry,
            3: self.on_hot_download,
        }
        action = actions.get(tab)
        if action is None:
            self.status_var.set("当前页签没有可下载项")
        else:
            action()

    def on_shortcut_pause(self, event: tk.Event) -> None:
        """Ctrl+P: toggle pause/resume for the selected download task."""
        if self._shortcut_allowed(event):
            self.on_toggle_pause()

    def on_shortcut_cancel(self, event: tk.Event) -> None:
        """Ctrl+K: cancel the selected download task."""
        if self._shortcut_allowed(event):
            self.on_cancel()

    def on_shortcut_delete(self, event: tk.Event) -> None:
        """Delete: remove the selected task or installed model."""
        if not self._shortcut_allowed(event):
            return
        tab = self.notebook.index(self.notebook.select())
        if tab == 2:
            self.on_delete_task()
        elif tab == 4:
            if self.not_installed_tree.selection():
                self.on_delete_not_installed()
            else:
                self.on_delete_installed()
        else:
            self.status_var.set("请在「下载任务」或「已安装与布置」页签使用 Delete")

    # ------------------------------------------------------------------
    # 事件与轮询
    # ------------------------------------------------------------------
    def _async(self, key: str, func: Callable[..., Any], *args: Any) -> None:
        """后台执行 func，结果经事件队列回到主线程。"""

        def worker() -> None:
            try:
                result = func(*args)
            except Exception as exc:
                self.events.put((key, False, f"{type(exc).__name__}: {exc}"))
            else:
                self.events.put((key, True, result))

        threading.Thread(target=worker, daemon=True, name=f"deck-{key}").start()

    def _tick(self) -> None:
        self._drain_events()
        self._refresh_tasks()
        try:
            self.root.after(300, self._tick)
        except tk.TclError:
            return

    def _drain_events(self) -> None:
        while True:
            try:
                key, ok, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if not ok:
                self.status_var.set(f"{key} 失败：{payload}")
                continue
            if key == EVENT_SERVICE:
                online, message = payload
                self.service_var.set(f"● {message}" if online else f"● {message}")
                self.service_badge.set(i18n.t(message),
                                       fill="#E3F2E4" if online else "#FDECEA",
                                       fg=OK if online else ERR)
            elif key == EVENT_HARDWARE:
                self._fill_hardware(payload)
                # 打开应用即自动按硬件匹配一次，用户不用先点按钮。
                self.on_match(profile=payload)
            elif key == EVENT_MATCH:
                self._fill_match(payload)
            elif key == EVENT_CATALOG:
                self._fill_catalog(payload)
            elif key == EVENT_TAGS:
                self._fill_tags(payload)
            elif key == EVENT_MODELS:
                self._fill_models(payload)
            elif key == EVENT_HOT_CATALOG:
                self._fill_hot_catalog(payload)
            elif key == EVENT_HOT_DETAILS:
                self.hot_details[payload["family"]] = payload["detail"]
                self._refresh_hot_detail()
            elif key == EVENT_HOT_IMPORT:
                self.status_var.set(str(payload.get("message", "")))
                self._refresh_hot_detail()
            elif key == EVENT_HOT_FIT:
                self._fill_hot_fit(payload)
            elif key == EVENT_INSTALL:
                self._fill_install_result(payload)
            elif key == EVENT_WBIMPORT:
                self._fill_wbimport_result(payload)
            elif key == "storage":
                self._fill_storage(payload)
            elif key == EVENT_ACTION:
                self.status_var.set(str(payload))

    # ------------------------------------------------------------------
    # 数据填充
    # ------------------------------------------------------------------
    def _fill_hardware(self, profile: dict[str, Any]) -> None:
        for item in self.hw_tree.get_children():
            self.hw_tree.delete(item)
        for name, value in deck_core.hardware_summary(profile):
            self.hw_tree.insert("", tk.END, values=(name, value))
        budget = deck_core.recommend_model.budgets(profile)
        self.basis_var.set(
            f"可用预算：{budget.get('total_gb')} GB（{budget.get('mode', '')}）\n"
            f"{budget.get('total_basis', '')}\n全显存预算：{budget.get('fast_gb')} GB"
        )

    def _fill_match(self, result: dict[str, Any]) -> None:
        self.match_result = result
        for item in self.match_tree.get_children():
            self.match_tree.delete(item)
        if not result.get("ok"):
            self.match_note.set(f"无法给出推荐：{result.get('error', '')} "
                                f"{result.get('advice', '')}")
            self.status_var.set("硬件匹配失败")
            return
        for match in result.get("matches", []):
            self.match_tree.insert(
                "", tk.END, iid=match["tag"],
                values=(
                    match["match_level"],
                    match["tag"],
                    match["params"],
                    f"{match['min_gb']} GB",
                    match["recommended_tag"],
                    f"{match['version_size_gb']} GB" if match.get("version_size_gb")
                    else "未知",
                    match["speed_tier"],
                    match.get("reasoning", "未标注"),
                    match.get("video", "官方未公开"),
                    "已安装" if match["installed"] else "未安装",
                ),
                tags=(match["match_level"],),
            )
        notes = list(result.get("warnings", []))
        notes.append(f"预算依据：{result.get('basis', '')}")
        if result.get("fast_basis"):
            notes.append(f"全显存依据：{result['fast_basis']}")
        notes.append("推理/视频列为本机选型表定性标注，非官方评分；"
                     "Ollama 官方无视频剪辑字段，vision 仅表示图像理解。")
        self.match_note.set("；".join(notes))
        self.status_var.set(
            f"匹配完成：{len(result.get('matches', []))} 条推荐（{result.get('use_label', '')}）"
        )

    def _fill_catalog(self, names: list[str]) -> None:
        self.catalog = list(names)
        keyword = self.search_var.get().strip().lower()
        for item in self.catalog_tree.get_children():
            self.catalog_tree.delete(item)
        for name in self.catalog:
            if keyword and keyword not in name.lower():
                continue
            self.catalog_tree.insert("", tk.END, values=(name,))

    def _fill_tags(self, tags: list[dict[str, Any]]) -> None:
        self.tags = list(tags)
        for item in self.tags_tree.get_children():
            self.tags_tree.delete(item)
        for tag in self.tags:
            size = f"{tag['size_gb']} GB" if tag.get("size_gb") is not None else "未知"
            self.tags_tree.insert(
                "", tk.END,
                values=(tag["tag"], size, tag.get("published", "unknown"),
                        "latest" if tag.get("is_latest_badge") else ""),
            )

    def _fill_models(self, models: list[dict[str, Any]]) -> None:
        for tree in (self.models_tree, self.not_installed_tree):
            for item in tree.get_children():
                tree.delete(item)
        companion = deck_core.load_companion_config()
        primary = companion.get("primary", "")
        pool = list(companion.get("pool", []))
        installed_count = 0
        pending_count = 0
        for model in models:
            name = model["name"]
            values = (name, model.get("size", ""), model.get("modified", ""))
            if catalog_core.workbuddy_has_model(name):
                if name == primary:
                    role, tag = "主模型", "primary"
                elif name in pool:
                    role, tag = "备用池", "pool"
                else:
                    role, tag = "已安装", ""
                self.models_tree.insert(
                    "", tk.END, values=(*values, role),
                    tags=(tag,) if tag else (),
                )
                installed_count += 1
            else:
                self.not_installed_tree.insert(
                    "", tk.END, values=(*values, "未安装"), tags=("pending",),
                )
                pending_count += 1
        self.deploy_var.set(
            f"主模型：{primary or '—'}    备用池（{len(pool)}）："
            f"{'、'.join(pool) if pool else '—'}    "
            f"已安装 {installed_count} · 未安装 {pending_count}"
        )

    def _fill_storage(self, info: dict[str, Any]) -> None:
        effective = info.get("effective") or "未知"
        configured = info.get("configured") or ""
        suffix = "（待重启 Ollama 生效）" if info.get("pending") else ""
        text = effective + suffix
        sources = []
        if info.get("env"):
            sources.append(f"环境变量 {info['env']}")
        if info.get("db"):
            sources.append(f"Ollama 桌面设置 {info['db']}")
        if sources:
            text += "    来源：" + "；".join(sources)
        if info.get("conflict"):
            text += "    ⚠ 两个来源不一致，请确认以哪个为准"
        self.storage_effective_var.set(text)
        if configured and not self.storage_var.get():
            self.storage_var.set(configured)

    # ------------------------------------------------------------------
    # 下载任务
    # ------------------------------------------------------------------
    def _refresh_tasks(self) -> None:
        tasks = self.manager.status().get("tasks", [])
        previous = self.selected_task_id
        # 已完成进入「已下载」子分区，其余状态留在「进行中」。
        active_tasks = [t for t in tasks if t["state"] != "completed"]
        done_tasks = [t for t in tasks if t["state"] == "completed"]
        for tree, subset in ((self.task_tree, active_tasks),
                             (self.done_tree, done_tasks)):
            wanted = {task["id"] for task in subset}
            existing = set(tree.get_children())
            for task in subset:
                values = (
                    task["model"],
                    task.get("state_label", task["state"]),
                    f"{task['progress']:.0f}%",
                    task["speed"] or "—",
                    task["eta"] or "—",
                    task.get("detail") or task.get("error") or "—",
                )
                if task["id"] in existing:
                    tree.item(task["id"], values=values, tags=(task["state"],))
                else:
                    tree.insert("", tk.END, iid=task["id"], values=values,
                                tags=(task["state"],))
            for iid in existing - wanted:
                tree.delete(iid)
        if previous and previous not in {task["id"] for task in tasks}:
            self.selected_task_id = None
        current_states = {task["id"]: task["state"] for task in tasks}
        if not self.tasks_seen:
            # 首次刷新不把历史已完成任务当作刚刚完成，避免启动即自动安装。
            self.task_states = current_states
            self.tasks_seen = True
        else:
            for task in tasks:
                just_completed = (task["state"] == "completed"
                                  and self.task_states.get(task["id"]) != "completed")
                if (just_completed and task["id"] not in self.installed_task_ids
                        and bool(self.auto_install_var.get())):
                    self._install_task(task["id"], auto=True)
            self.task_states = current_states
        self._update_task_detail(tasks)

    def _update_task_detail(self, tasks: list[dict[str, Any]]) -> None:
        current = None
        for task in tasks:
            if task["id"] == self.selected_task_id:
                current = task
        # 勾选后的颜色由当前任务的「安装并验证」结果决定：完成=绿，未完成=红。
        self.auto_install_check.set_done(
            bool(current and current["id"] in self.verified_task_ids))
        active = [t for t in tasks if t["state"] in ("running", "queued")]
        if active:
            running = active[0]
            self.total_progress["value"] = running["progress"]
            self.total_progress.grid(row=0, column=1, sticky="e", padx=12)
            self.hint_var.set(
                f"正在下载 {running['model']} · {running['progress']:.0f}%"
                f"{(' · ' + running['speed']) if running.get('speed') else ''}"
            )
        else:
            self.total_progress["value"] = 0
            self.total_progress.grid_remove()
            self.hint_var.set("")

        buttons = (self.btn_pause, self.btn_resume, self.btn_cancel,
                   self.btn_retry, self.btn_install)
        if not current:
            self.task_detail_var.set("未选择任务")
            self.task_progress["value"] = 0
            for button in buttons:
                button.configure(state=tk.DISABLED)
            return
        state = current["state"]
        install_note = " · 已安装到 WorkBuddy" if current["id"] in self.installed_task_ids else ""
        self.task_detail_var.set(
            f"{current['model']} · {current.get('state_label', state)} · "
            f"{current.get('detail') or current.get('error') or ''}{install_note}"
        )
        self.task_progress["value"] = current["progress"]
        self.btn_pause.configure(
            state=tk.NORMAL if state in ("queued", "running") else tk.DISABLED)
        self.btn_resume.configure(
            state=tk.NORMAL if state in ("paused", "failed", "cancelled") else tk.DISABLED)
        self.btn_cancel.configure(
            state=tk.NORMAL if state in ("queued", "running", "paused") else tk.DISABLED)
        self.btn_retry.configure(
            state=tk.NORMAL if state in ("failed", "cancelled", "completed") else tk.DISABLED)
        self.btn_install.configure(
            state=tk.NORMAL if state == "completed" else tk.DISABLED)

    # ------------------------------------------------------------------
    # 选择状态
    # ------------------------------------------------------------------
    def _set_selection(self, model: str, source: str, size_gb: float | None = None,
                       note: str = "") -> None:
        self.selection = {"model": model, "source": source, "size_gb": size_gb,
                          "note": note}
        detail = f"（{source}）"
        if size_gb:
            detail += f" · 约 {size_gb} GB"
        if note:
            detail += f" · {note}"
        self.selection_var.set(f"{model}{detail}")
        self.btn_select_download.configure(state=tk.NORMAL)
        self.btn_select_primary.configure(state=tk.NORMAL)
        self.config["last_selection"] = model
        deck_core.save_config(self.config)

    def _clear_selection_buttons(self) -> None:
        self.btn_select_download.configure(state=tk.DISABLED)
        self.btn_select_primary.configure(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # 事件处理
    # ------------------------------------------------------------------
    def on_use_changed(self, _event: Any = None) -> None:
        selected = i18n.source_of(self.use_var.get())
        for key, label in deck_core.USE_CASES:
            if label == selected:
                self.config["use_case"] = key
                deck_core.save_config(self.config)
                break
        self.on_match()

    def on_match(self, profile: dict[str, Any] | None = None) -> None:
        use = self.config.get("use_case", "general")
        self.status_var.set("正在按硬件匹配模型…")
        self._async(EVENT_MATCH, self._run_match, use, profile)

    def _run_match(self, use: str, profile: dict[str, Any] | None = None) -> dict[str, Any]:
        profile = profile or deck_core.hardware_profile(refresh=True)
        return deck_core.match_models(profile=profile, use=use, top=6,
                                      tag_lookup=lambda fam: deck_core.official_tags(fam))

    def on_refresh_hardware(self) -> None:
        self.status_var.set("正在重新检测硬件…")
        self._async(EVENT_HARDWARE, deck_core.hardware_profile, True)

    # -- 官方热门模型：交互 ------------------------------------------------
    def on_hot_refresh(self, refresh: bool = True) -> None:
        """拉取官方公开目录（后台线程）。"""
        self.status_var.set("正在读取 Ollama 官方公开模型目录…")
        self._async(EVENT_HOT_CATALOG, catalog_core.load_catalog, refresh)

    def _fill_hot_catalog(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or payload.get("error"):
            self.status_var.set(f"官方目录读取失败：{payload.get('error', '未知错误')}")
            return
        self.hot_items = list(payload.get("items") or [])
        if payload.get("notice"):
            self.status_var.set(str(payload["notice"]))
        else:
            self.status_var.set(
                f"官方目录已加载：{len(self.hot_items)} 个模型"
                f"（来源：ollama.com/library）")
        installed = set()
        try:
            installed = {m.get("name", "").split(":", 1)[0]
                         for m in (deck_core.installed_models() or [])}
        except Exception:
            pass
        self._apply_hot_filters(installed)

    def _fill_hot_fit(self, payload: dict[str, Any]) -> None:
        self.hot_fit = dict(payload.get("fits") or {})
        counts: dict[str, int] = {}
        for item in self.hot_fit.values():
            level = (item.get("match") or {}).get("level", "未计算")
            counts[level] = counts.get(level, 0) + 1
        summary = "、".join(f"{level} {count} 个" for level, count in sorted(counts.items()))
        budget = payload.get("budget") or {}
        self.hot_fit_var.set(
            f"已匹配 {payload.get('count', 0)} 个模型：{summary or '无'}；"
            f"本机可用预算 {budget.get('total_gb')} GB（{budget.get('mode', '未知')}）。"
            f"{catalog_core.ESTIMATE_NOTE}"
        )
        self.status_var.set(f"全部模型匹配完成：{summary or '无结果'}")
        self._apply_hot_filters()
        self._refresh_hot_detail()

    def on_hot_match_all(self) -> None:
        if not self.hot_items:
            self.status_var.set("官方模型目录尚未加载完成，请稍后再点匹配")
            return
        self.status_var.set("正在将全部官方模型与本机硬件匹配…")
        self._async(EVENT_HOT_FIT, self._run_hot_match_all)

    def _run_hot_match_all(self) -> dict[str, Any]:
        return catalog_core.match_all_models(
            self.hot_items, deck_core.hardware_profile())

    def _apply_hot_filters(self, installed: set[str] | None = None) -> None:
        if installed is None:
            try:
                installed = {m.get("name", "").split(":", 1)[0]
                             for m in (deck_core.installed_models() or [])}
            except Exception:
                installed = set()
        caps = [cap for cap, var in self.hot_cap_vars.items() if var.get()]
        result = catalog_core.query_catalog(
            self.hot_items,
            keyword=self.hot_keyword_var.get().strip(),
            capabilities=caps,
            installed=installed,
            only_installed=self.hot_installed_var.get(),
            sort_by=self.hot_sort_var.get(),
            descending=self.hot_desc_var.get(),
            page=self.hot_page, page_size=20,
            details=self.hot_details,
        )
        self.hot_rows = result["rows"]
        self.hot_page = min(result["page"], result["pages"])
        self.hot_page_var.set(f"{self.hot_page} / {result['pages']}")
        for item in self.hot_tree.get_children():
            self.hot_tree.delete(item)
        if not self.hot_rows:
            self.hot_tree.insert("", tk.END,
                                 values=("无匹配模型（可放宽筛选条件）", "", "", "",
                                         "", "", "", "", "", ""))
            return
        for row in self.hot_rows:
            req = catalog_core.estimate_model_requirement(row)
            match = (self.hot_fit.get(row["family"]) or {}).get("match") or {}
            level = match.get("level", "未计算")
            self.hot_tree.insert("", tk.END, values=(
                row["name"], catalog_core.format_requirement(req), level,
                row["pulls_text"],
                ", ".join(row["parameter_tags"]) or catalog_core.UNPUBLISHED,
                ", ".join(row["capabilities"]) or catalog_core.UNPUBLISHED,
                str(row["context"]) if row["context"] else catalog_core.UNPUBLISHED,
                row["size_gb"] if row["size_gb"] is not None else catalog_core.UNPUBLISHED,
                row["updated_text"], "已安装" if row["installed"] else "未安装",
            ), tags=(level,))

    def on_hot_search(self) -> None:
        self.hot_page = 1
        self._apply_hot_filters()

    def on_hot_page(self, delta: int) -> None:
        self.hot_page = max(1, self.hot_page + delta)
        self._apply_hot_filters()

    def on_hot_select(self, _event: Any = None) -> None:
        chosen = self.hot_tree.selection()
        if not chosen or not self.hot_rows:
            return
        index = self.hot_tree.index(chosen[0])
        if index >= len(self.hot_rows):
            return
        self.hot_selected = self.hot_rows[index]
        self._refresh_hot_detail()
        family = self.hot_selected.get("family")
        if family and family not in self.hot_details:
            self._async(EVENT_HOT_DETAILS,
                        lambda f=family: {"family": f,
                                          "detail": catalog_core.load_details(f)})

    def _refresh_hot_detail(self) -> None:
        if not hasattr(self, "hot_detail_text"):
            return
        self.hot_detail_text.delete("1.0", tk.END)
        row = self.hot_selected
        if not row:
            self.hot_detail_text.insert("1.0", self.hot_detail_var.get())
            return
        detail = self.hot_details.get(row["family"], {})
        versions = detail.get("versions") or []
        version_lines = "\n".join(
            f"  • {v['tag']}：体积 {v['size_gb'] if v['size_gb'] is not None else catalog_core.UNPUBLISHED} GB；"
            f"context {v['context_text']}；输入 {v['input_modality']}"
            for v in versions[:12]) or "  （官方详情页暂不可用）"
        capability_lines = "\n".join(f"  • {c}" for c in row["capability_labels"]) \
            or f"  • {catalog_core.UNPUBLISHED}"
        statuses = catalog_core.import_status(row["family"])
        status_lines = "\n".join(
            f"  • {catalog_core.IMPORT_TARGETS.get(r.get('target'), {}).get('name', r.get('target'))}"
            f"：{catalog_core.STATE_LABELS.get(r.get('state'), r.get('state'))}"
            f" — {r.get('message', '')}" for r in statuses) \
            or "  • 尚未导入到任何目标"
        contexts = [v["context"] for v in versions if v.get("context")]
        req = catalog_core.estimate_model_requirement(row)
        match = (self.hot_fit.get(row["family"]) or {}).get("match") or {}
        fit_text = (f"{match.get('level', '未计算')}："
                    f"{match.get('reason', '尚未点击「全部匹配本机」')}")
        text = (
            f"模型家族：{row['name']}\n"
            f"官方描述：{row['description']}\n\n"
            f"推理 / 能力（官方标签原文）：\n{capability_lines}\n\n"
            f"上下文长度：{max(contexts) if contexts else catalog_core.UNPUBLISHED}"
            f"（来自官方详情页 tag 表，非推断）\n"
            f"视频剪辑能力：{row['video_editing']} —— Ollama 官方标签体系中无此字段，"
            f"vision 仅表示视觉理解，不代表视频剪辑\n"
            f"综合能力评分：{row['composite_score']} —— 官方不发布评分，本工具不合成评分\n\n"
            f"官方 Pulls：{row['pulls_text']}　　官方更新：{row['updated_text']}　　"
            f"精确时间：{row['updated_utc']}\n"
            f"参数规模：{', '.join(row['parameter_tags']) or catalog_core.UNPUBLISHED}\n"
            f"最低内存/显存（估算）：{catalog_core.format_requirement(req)}\n"
            f"CPU / 独显型号要求：{catalog_core.UNPUBLISHED}"
            f"（官方未逐模型发布；Ollama 可在无独显时用系统内存推理）\n"
            f"本机匹配：{fit_text}\n"
            f"估算口径：{catalog_core.ESTIMATE_NOTE}\n\n"
            f"官方公开版本（体积 / context / 输入模态）：\n{version_lines}\n\n"
            f"导入状态：\n{status_lines}\n\n"
            f"数据来源：{row['source_url']}\n"
            f"能力 / Pulls 来源：{catalog_core.LIBRARY}\n"
            f"本机状态：{'已安装' if row['installed'] else '未安装'}\n"
        )
        self.hot_detail_text.insert("1.0", text)

    def on_hot_double_click(self, event: tk.Event) -> None:
        """Double-click an official model row to download it."""
        iid = self.hot_tree.identify_row(event.y)
        if not iid:
            return
        self.hot_tree.selection_set(iid)
        self.on_hot_select()
        self.on_hot_download()

    def on_hot_download(self) -> None:
        row = self.hot_selected
        if not row:
            _msg_info("下载模型", "请先在左侧选择一个官方模型。")
            return
        detail = self.hot_details.get(row["family"], {})
        versions = detail.get("versions") or []
        if not versions:
            _msg_info(
                "下载模型", "该模型的官方版本信息尚未加载完成，请稍后再试。")
            return
        default = next((v["tag"] for v in versions if v["tag"] != "latest"),
                       versions[0]["tag"])
        answer = _ask_string(
            "下载官方模型",
            f"模型家族：{row['name']}\n输入要下载的官方 tag（版本号）：",
            initialvalue=default, parent=self.root)
        if not answer:
            return
        model = f"{row['family']}:{answer}"
        result = self.manager.start(model)
        if result.get("error"):
            _msg_warning("下载任务", result["error"])
            return
        self.status_var.set(f"已创建下载任务：{model}")
        self.notebook.select(self.tab_tasks)

    def on_hot_import(self) -> None:
        row = self.hot_selected
        if not row:
            _msg_info("导入模型库", "请先选择一个模型。")
            return
        target = self.hot_import_target_var.get()
        if not catalog_core.IMPORT_TARGETS.get(target, {}).get("supported", False):
            result = catalog_core.import_model(target, row["family"])
            self._async(EVENT_HOT_IMPORT, lambda r=result: r)
            return
        detail = self.hot_details.get(row["family"], {})
        versions = [v for v in (detail.get("versions") or []) if v.get("context")]
        installed = []
        try:
            installed = [m.get("name", "") for m in (deck_core.installed_models() or [])
                         if m.get("name", "").split(":", 1)[0] == row["family"]]
        except Exception:
            pass
        if not installed:
            _msg_warning(
                "导入模型库", f"本机尚未安装 {row['family']} 的任何版本，请先下载。")
            return
        model = installed[0]
        context = versions[0]["context"] if versions else None
        result = catalog_core.import_model(
            target, model, context=context,
            capabilities=row["capabilities"])
        self._async(EVENT_HOT_IMPORT, lambda r=result: r)

    def on_hot_import_status(self) -> None:
        records = catalog_core.import_status()
        self._refresh_hot_detail()
        if not records:
            _msg_info("导入状态", "尚无导入记录。")
            return
        lines = [
            f"{catalog_core.IMPORT_TARGETS.get(r.get('target'), {}).get('name', r.get('target'))}"
            f" · {r.get('model')}："
            f"{catalog_core.STATE_LABELS.get(r.get('state'), r.get('state'))}"
            f" — {r.get('message', '')}" for r in records
        ]
        _msg_info("导入状态", "\n\n".join(lines[:30]))

    def on_load_catalog(self) -> None:
        self.status_var.set("正在加载官方模型库…")
        self._async(EVENT_CATALOG, deck_core.official_catalog)

    def on_family_selected(self, _event: Any = None) -> None:
        selection = self.catalog_tree.selection()
        if not selection:
            return
        family = self.catalog_tree.item(selection[0], "values")[0]
        self.selected_family = family
        self.status_var.set(f"正在查询 {family} 的官方版本…")
        self._async(EVENT_TAGS, deck_core.official_tags, family)

    def on_tag_selected(self, _event: Any = None) -> None:
        selection = self.tags_tree.selection()
        if not selection:
            return
        values = self.tags_tree.item(selection[0], "values")
        if not values:
            return
        size = None
        for item in self.tags:
            if item["tag"] == values[0]:
                size = item.get("size_gb")
                break
        note = "官方 latest" if values[3] == "latest" else "官方版本"
        self._set_selection(values[0], "官方版本", size, note)

    def on_choose_tag(self) -> None:
        selection = self.tags_tree.selection()
        if not selection:
            self.status_var.set("请先在右侧选择要使用的版本")
            return
        self.on_tag_selected()

    def on_tag_double_click(self, event: tk.Event) -> None:
        """Double-click a version row to download it directly."""
        iid = self.tags_tree.identify_row(event.y)
        if not iid:
            return
        self.tags_tree.selection_set(iid)
        self.on_tag_selected()
        self.on_download_selection()

    def on_match_selected(self, _event: Any = None) -> None:
        selection = self.match_tree.selection()
        if not selection:
            return
        tag = selection[0]
        self.selected_match_tag = tag
        match = next((m for m in self.match_result.get("matches", [])
                      if m["tag"] == tag), None)
        if not match:
            return
        cap_note = (f"{match['match_level']} · {match['speed_tier']}"
                    f" · 推理{match.get('reasoning', '未标注')}"
                    f" · 视频{match.get('video', '官方未公开')}")
        self._set_selection(match["recommended_tag"], "硬件匹配",
                            match.get("version_size_gb"), cap_note)

    def on_match_double_click(self, event: tk.Event) -> None:
        """Double-click a recommendation row to download its version."""
        iid = self.match_tree.identify_row(event.y)
        if not iid:
            return
        self.match_tree.selection_set(iid)
        self.on_match_selected()
        self.on_download_match()

    def on_download_match(self) -> None:
        selection = self.match_tree.selection()
        if not selection:
            self.status_var.set("请先在匹配结果中选择一条推荐")
            return
        tag = selection[0]
        match = next((m for m in self.match_result.get("matches", [])
                      if m["tag"] == tag), None)
        if not match:
            return
        target = match["recommended_tag"]
        if not _msg_yesno(
            "确认下载",
            f"将下载 {target}"
            + (f"（约 {match['version_size_gb']} GB）" if match.get("version_size_gb") else "")
            + f"。\n匹配依据：{match['reason']}\n下载会占用磁盘与带宽，是否继续？",
        ):
            return
        self._start_download(target)

    def on_match_official_tags(self) -> None:
        selection = self.match_tree.selection()
        if not selection:
            self.status_var.set("请先选择一条匹配结果")
            return
        family = selection[0].split(":")[0]
        self.selected_family = family
        self.notebook.select(self.tab_catalog)
        self.status_var.set(f"正在查询 {family} 的官方版本…")
        self._async(EVENT_TAGS, deck_core.official_tags, family)

    def on_download_selection(self) -> None:
        model = self.selection.get("model")
        if not model:
            self.status_var.set("请先选择要下载的模型版本")
            return
        size = self.selection.get("size_gb")
        if not _msg_yesno(
            "确认下载",
            f"将下载模型 {model}"
            + (f"（约 {size} GB）" if size else "")
            + "。\n下载会占用磁盘空间与带宽，是否继续？",
        ):
            return
        self._start_download(model)

    def _start_download(self, model: str) -> None:
        result = self.manager.start(model)
        if result.get("error"):
            self.status_var.set(result["error"])
            _msg_error("无法开始下载", result["error"])
            return
        self.notebook.select(self.tab_tasks)
        self.task_sub_notebook.select(self.tab_tasks_active)
        self.status_var.set(f"已开始下载 {model}")
        self.selected_task_id = result["task"]["id"]

    def on_task_selected(self, _event: Any = None) -> None:
        # 两个子分区共用选中状态，取当前有选中项的那棵树。
        selection = self.task_tree.selection() or self.done_tree.selection()
        self.selected_task_id = selection[0] if selection else None
        self._update_task_detail(self.manager.status().get("tasks", []))

    def on_pause(self) -> None:
        if not self.selected_task_id:
            return
        result = self.manager.pause(self.selected_task_id)
        self.status_var.set(result.get("error") or "已暂停该任务")

    def on_toggle_pause(self) -> None:
        """Pause a running task, or resume a paused one (Ctrl+P)."""
        if not self.selected_task_id:
            self.status_var.set("请先选择一个下载任务")
            return
        task = self.manager.status(self.selected_task_id).get("task")
        if not task:
            self.status_var.set("任务不存在")
            return
        if task["state"] in ("paused", "failed", "cancelled"):
            self.on_resume()
        elif task["state"] in ("queued", "running"):
            self.on_pause()
        elif task["state"] == "completed":
            self.status_var.set("该任务已完成，无需暂停")
        else:
            self.status_var.set(f"当前状态 {task['state']} 无法暂停或继续")

    def on_resume(self) -> None:
        if not self.selected_task_id:
            return
        result = self.manager.retry(self.selected_task_id)
        if result.get("error"):
            self.status_var.set(result["error"])
            return
        self.selected_task_id = result["task"]["id"]
        self.status_var.set(f"已重新开始下载 {result['task']['model']}")

    def on_cancel(self) -> None:
        if not self.selected_task_id:
            return
        if not _msg_yesno("取消下载", "确认取消当前下载任务？"):
            return
        result = self.manager.cancel(self.selected_task_id)
        self.status_var.set(result.get("error") or "已取消该任务")

    def on_retry(self) -> None:
        if not self.selected_task_id:
            return
        result = self.manager.retry(self.selected_task_id)
        if result.get("error"):
            self.status_var.set(result["error"])
            return
        self.selected_task_id = result["task"]["id"]
        self.status_var.set(f"已重新开始下载 {result['task']['model']}")

    def on_delete_task(self) -> None:
        """Remove a task record; downloaded model files are not touched."""
        if not self.selected_task_id:
            self.status_var.set("请先选择要删除的下载任务")
            return
        task = self.manager.status(self.selected_task_id).get("task")
        if not task:
            self.status_var.set("任务不存在")
            return
        if not _msg_yesno(
            "删除任务",
            f"确认从列表删除任务 {task['model']}？\n"
            "只会移除任务记录，不会删除已下载的模型文件。",
        ):
            return
        old_id = self.selected_task_id
        result = self.manager.remove(old_id)
        if result.get("error"):
            self.status_var.set(result["error"])
            return
        self.selected_task_id = None
        self.task_states.pop(old_id, None)
        self.installed_task_ids.discard(old_id)
        self.status_var.set(f"已删除任务记录：{task['model']}")
        self._refresh_tasks()

    def on_install_selected(self) -> None:
        if not self.selected_task_id:
            self.status_var.set("请先选择一个已完成的下载任务")
            return
        self._install_task(self.selected_task_id)

    def _install_task(self, task_id: str, auto: bool = False) -> None:
        snap = self.manager.status(task_id).get("task")
        if not snap:
            return
        if snap["state"] != "completed":
            self.status_var.set("只有下载完成的任务才能安装到 WorkBuddy")
            return
        prefix = "自动安装" if auto else "安装"
        self.status_var.set(f"正在{prefix} {snap['model']} 到 WorkBuddy 并验证调用…")
        self._async(EVENT_INSTALL, self._run_install_task, task_id)

    def _run_install_task(self, task_id: str) -> dict[str, Any]:
        snap = self.manager.status(task_id).get("task") or {}
        model = str(snap.get("model") or "")
        result: dict[str, Any] = {"task_id": task_id, "model": model}
        try:
            capabilities, context = catalog_core.official_hints_for_model(model)
            imported = catalog_core.import_to_workbuddy(
                model, context=context, capabilities=capabilities)
            result["import_state"] = imported["state"]
            result["import_message"] = imported["message"]
            listed = catalog_core.workbuddy_has_model(model)
            result["workbuddy_listed"] = listed
            if (listed and imported["state"] in (
                    catalog_core.STATE_IMPORTED, catalog_core.STATE_DUPLICATE)):
                verified = verify_ollama.verify(
                    "http://127.0.0.1:11434", model, timeout=120)
                result["verify_ok"] = bool(verified.get("all_ok"))
                result["model_in_ollama"] = bool(verified.get("model_listed"))
                chat = next((c for c in verified.get("checks", [])
                             if c.get("name") == "chat completion"), {})
                result["verify_detail"] = str(chat.get("detail", ""))[:180]
            else:
                result["verify_ok"] = False
                result["verify_detail"] = imported["message"]
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    def _fill_install_result(self, payload: dict[str, Any]) -> None:
        task_id = str(payload.get("task_id") or "")
        model = str(payload.get("model") or "")
        if payload.get("error"):
            detail = f"安装失败：{payload['error']}"
            self.status_var.set(f"{model} 安装失败：{payload['error']}")
            self.verified_task_ids.discard(task_id)
        else:
            listed = bool(payload.get("workbuddy_listed"))
            verified = bool(payload.get("verify_ok"))
            detail = (f"WorkBuddy 模型库：{'已写入' if listed else '未写入'}；"
                      f"调用验证：{'通过' if verified else '未通过'}")
            if payload.get("verify_detail"):
                detail += f" · {payload['verify_detail']}"
            if listed:
                self.installed_task_ids.add(task_id)
            if listed and verified:
                self.verified_task_ids.add(task_id)
            else:
                self.verified_task_ids.discard(task_id)
            self.status_var.set(
                f"{model} 安装完成，模型库已更新；WorkBuddy 界面需重启后显示新模型。"
                f"调用验证{'通过' if verified else '未通过'}。"
            )
            if listed:
                self._async(EVENT_MODELS, deck_core.installed_models)
        task = self.manager.tasks.get(task_id)
        if task is not None:
            task.update(detail=detail[:400])
            self.manager.persist()
        self._update_task_detail(self.manager.status().get("tasks", []))

    # -- 已安装与布置 ------------------------------------------------------
    def _selected_installed(self) -> str | None:
        selection = self.models_tree.selection()
        if not selection:
            self.status_var.set("请先选择要操作的已安装模型")
            return None
        return self.models_tree.item(selection[0], "values")[0]

    def on_set_primary_installed(self) -> None:
        name = self._selected_installed()
        if not name:
            return
        ok, message = deck_core.set_primary(name)
        self.status_var.set(message)
        if ok:
            self._async(EVENT_MODELS, deck_core.installed_models)

    def on_add_installed_to_pool(self) -> None:
        name = self._selected_installed()
        if not name:
            return
        ok, message = deck_core.add_to_pool(name)
        self.status_var.set(message)
        if ok:
            self._async(EVENT_MODELS, deck_core.installed_models)

    def on_remove_installed_from_pool(self) -> None:
        name = self._selected_installed()
        if not name:
            return
        ok, message = deck_core.remove_from_pool(name)
        self.status_var.set(message)
        if ok:
            self._async(EVENT_MODELS, deck_core.installed_models)

    def on_import_installed_to_workbuddy(self) -> None:
        """右键已安装模型：直接加入 WorkBuddy 本地模型清单。"""
        name = self._selected_installed()
        if not name:
            return
        if ":" not in name:
            self.status_var.set(f"模型名缺少 tag，无法导入：{name}")
            return
        if not _msg_yesno(
            "导入 WorkBuddy 模型清单",
            f"将已安装模型 {name} 加入 WorkBuddy 本地模型清单。\n"
            "写入前会自动备份，已存在的模型不会重复添加。\n"
            "导入后需完全重启 WorkBuddy（含托盘）才能选用。是否继续？",
        ):
            return
        self.status_var.set(f"正在导入 {name} 到 WorkBuddy 模型清单…")
        self._async(EVENT_WBIMPORT, self._run_installed_import, name)

    def _run_installed_import(self, model: str) -> dict[str, Any]:
        """后台执行导入；能力标记与 context 只取本机官方缓存，不臆造。"""
        result: dict[str, Any] = {"model": model}
        try:
            capabilities, context = catalog_core.official_hints_for_model(model)
            imported = catalog_core.import_to_workbuddy(
                model, context=context, capabilities=capabilities)
            result["state"] = imported["state"]
            result["message"] = imported["message"]
            result["listed"] = bool(catalog_core.workbuddy_has_model(model))
            result["backup"] = str(imported.get("backup") or "")
            entry = imported.get("entry") or {}
            result["tools"] = bool(entry.get("supportsToolCall"))
            result["images"] = bool(entry.get("supportsImages"))
            result["context"] = entry.get("maxInputTokens")
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    def _fill_wbimport_result(self, payload: dict[str, Any]) -> None:
        model = str(payload.get("model") or "")
        if payload.get("error"):
            message = f"导入失败：{payload['error']}"
            self.status_var.set(f"{model} {message}")
            _msg_error("导入 WorkBuddy 失败", message)
            return
        message = str(payload.get("message") or "")
        self.status_var.set(f"{model}：{message}")
        state = payload.get("state")
        if state == catalog_core.STATE_IMPORTED:
            detail = (
                f"{message}\n\n"
                f"工具调用：{'开启' if payload.get('tools') else '关闭'} · "
                f"图片输入：{'开启' if payload.get('images') else '关闭'}\n"
                f"上下文：{payload.get('context') or '官方未公开（保守 4096）'}\n"
                f"备份：{payload.get('backup') or '无'}"
            )
            _msg_info("导入成功", detail)
        elif state == catalog_core.STATE_DUPLICATE:
            _msg_info("无需导入", message)
        else:
            _msg_error("导入 WorkBuddy 失败", message)
        if state in (catalog_core.STATE_IMPORTED, catalog_core.STATE_DUPLICATE):
            # 导入后重新按 WorkBuddy 清单分流，模型从「未安装」移到「已安装」。
            self._async(EVENT_MODELS, deck_core.installed_models)

    def on_delete_installed(self) -> None:
        name = self._selected_installed()
        if not name:
            return
        self._delete_model_named(name)

    def _delete_model_named(self, name: str) -> None:
        """删除本地权重（两栏共用）；清单内条目若被删，刷新后不再出现在已安装栏。"""
        if not _msg_yesno(
            "删除模型", f"确认删除 {name}？\n本地权重文件将被移除，操作不可撤销。"
        ):
            return
        self.status_var.set(f"正在删除 {name}…")

        def worker() -> None:
            ok, message = deck_core.remove_model(name)
            self.events.put((EVENT_ACTION, True, message))
            self.events.put((EVENT_MODELS, True, deck_core.installed_models()))

        threading.Thread(target=worker, daemon=True, name="deck-delete").start()

    def _selected_not_installed(self) -> str | None:
        selection = self.not_installed_tree.selection()
        if not selection:
            self.status_var.set("请先选择一个未安装模型")
            return None
        return self.not_installed_tree.item(selection[0], "values")[0]

    def on_import_not_installed_to_workbuddy(self) -> None:
        """右键未安装模型：加入 WorkBuddy 模型清单，成功后自动移入已安装栏。"""
        name = self._selected_not_installed()
        if not name:
            return
        if ":" not in name:
            self.status_var.set(f"模型名缺少 tag，无法导入：{name}")
            return
        if catalog_core.workbuddy_has_model(name):
            # 边界：清单已含但右栏仍显示，说明状态滞后，直接刷新纠正。
            self._async(EVENT_MODELS, deck_core.installed_models)
            self.status_var.set(f"{name} 已在 WorkBuddy 清单中，已刷新列表")
            return
        if not _msg_yesno(
            "加入 WorkBuddy 模型清单",
            f"将已下载模型 {name} 加入 WorkBuddy 本地模型清单。\n"
            "写入前会自动备份，已存在的模型不会重复添加。\n"
            "导入后需完全重启 WorkBuddy（含托盘）才能选用。是否继续？",
        ):
            return
        self.status_var.set(f"正在导入 {name} 到 WorkBuddy 模型清单…")
        self._async(EVENT_WBIMPORT, self._run_installed_import, name)

    def on_delete_not_installed(self) -> None:
        name = self._selected_not_installed()
        if name:
            self._delete_model_named(name)

    def on_open_models_dir(self) -> None:
        info = deck_core.storage_info()
        target = info.get("effective") or ""
        if not target:
            self.status_var.set("未找到模型目录")
            return
        try:
            if os.name == "nt":
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", target])
            self.status_var.set(f"已打开 {target}")
        except OSError as exc:
            self.status_var.set(f"打开失败：{exc}")

    def on_add_match_to_pool(self) -> None:
        selection = self.match_tree.selection()
        if not selection:
            self.status_var.set("请先选择一条匹配结果")
            return
        match = next((m for m in self.match_result.get("matches", [])
                      if m["tag"] == selection[0]), None)
        if not match:
            return
        ok, message = deck_core.add_to_pool(match["recommended_tag"])
        self.status_var.set(message)
        if ok:
            self._async(EVENT_MODELS, deck_core.installed_models)

    def on_add_selection_to_pool(self) -> None:
        model = self.selection.get("model")
        if not model:
            self.status_var.set("请先选择模型")
            return
        ok, message = deck_core.add_to_pool(model)
        self.status_var.set(message)
        if ok:
            self._async(EVENT_MODELS, deck_core.installed_models)

    def on_set_primary_selection(self) -> None:
        model = self.selection.get("model")
        if not model:
            self.status_var.set("请先选择模型")
            return
        ok, message = deck_core.set_primary(model)
        self.status_var.set(message)
        if ok:
            self._async(EVENT_MODELS, deck_core.installed_models)

    # -- 设置 --------------------------------------------------------------
    def _refresh_language_coverage(self) -> None:
        code = i18n.get_language()
        # 下拉框显示母语名 + 英文名，按当前语言代码定位。
        for index, (lang_code, native, english) in enumerate(i18n.LANGUAGES):
            if lang_code == code:
                self.lang_var.set(f"{native}  ({english})")
                break
        have, total = i18n.coverage(code)
        if code == "zh-CN":
            mark = i18n.t("（完整翻译）")
        elif have >= total:
            mark = i18n.t("（完整翻译）")
        else:
            mark = i18n.t("（核心词条，其余回退英文）")
        self.lang_coverage_var.set(
            f"{i18n.t('当前语言覆盖：')}{have}/{total}  {mark}")

    def on_language_changed(self) -> None:
        shown = self.lang_var.get()
        target = ""
        for code, native, english in i18n.LANGUAGES:
            if shown == f"{native}  ({english})":
                target = code
                break
        if not target:
            return
        # use_var 的显示值需先还原为中文源值，再按新语言重建。
        source_use = i18n.source_of(self.use_var.get())
        if not i18n.set_language(target):
            return
        self._apply_language()
        self.use_var.set(source_use)
        self.use_combo.set(i18n.t(source_use))
        self._refresh_language_coverage()
        self.status_var.set("语言偏好已保存，界面同步更新。")

    def on_browse_storage(self) -> None:
        chosen = filedialog.askdirectory(
            title=i18n.t("选择模型保存目录"),
            initialdir=self.storage_var.get() or None)
        if chosen:
            self.storage_var.set(chosen)

    def on_open_storage(self) -> None:
        target = self.storage_var.get().strip() or self.storage_effective_var.get()
        if not target:
            self.status_var.set("尚未设置存储目录")
            return
        try:
            if os.name == "nt":
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", target])
            self.status_var.set(f"已打开 {target}")
        except OSError as exc:
            self.status_var.set(f"打开失败：{exc}")

    def on_save_storage(self) -> None:
        path = self.storage_var.get().strip()
        if not path:
            self.status_var.set("请先选择或填写保存目录")
            return
        ok, message = deck_core.set_storage(path)
        self.status_var.set(message)
        self._async("storage", deck_core.storage_info)

    def on_save_settings(self) -> None:
        try:
            timeout = int(self.timeout_var.get())
            workers = int(self.workers_var.get())
        except ValueError:
            self.status_var.set("超时与并发数必须是整数")
            return
        if timeout < 10 or workers < 1 or workers > 16:
            self.status_var.set("超时需 ≥10 秒，并发数需在 1–16 之间")
            return
        self.config["timeout_s"] = timeout
        self.config["max_workers"] = workers
        self.config["autostart_companion"] = bool(self.autostart_var.get())
        ok, message = deck_core.save_config(self.config)
        self.status_var.set(message)

    def on_rebuild_shortcut(self) -> None:
        self.status_var.set("正在重建桌面图标…")

        def worker() -> None:
            import desktop_shortcut

            result = desktop_shortcut.install_desktop_entry(HERE.parent)
            self.events.put((EVENT_ACTION, True, result.get("message", "")))

        threading.Thread(target=worker, daemon=True, name="deck-shortcut").start()

    def on_show_companion(self) -> None:
        script = HERE / "cat_companion.py"
        if not script.exists():
            self.status_var.set("未找到悬浮助手脚本")
            return
        try:
            spawn_cat_companion()
            self.status_var.set("已启动悬浮助手")
        except OSError as exc:
            self.status_var.set(f"悬浮助手启动失败：{exc}")

    # ------------------------------------------------------------------
    def refresh_all(self) -> None:
        self.status_var.set("正在刷新…")
        self._async(EVENT_SERVICE, deck_core.ollama_service_status)
        self._async(EVENT_HARDWARE, deck_core.hardware_profile, True)
        self._async(EVENT_MODELS, deck_core.installed_models)
        self._async("storage", deck_core.storage_info)

    def _poll_focus_tab(self) -> None:
        """响应悬浮猫的「打开下载管理」请求（已有窗口时切换页签并置前）。"""
        try:
            from paths import CAT_CONFIG

            flag = CAT_CONFIG.parent / "deck-focus-tab"
            if flag.is_file():
                tab = flag.read_text(encoding="utf-8").strip()
                flag.unlink(missing_ok=True)
                index = {"tasks": 2, "hot": 3, "installed": 4,
                         "settings": 5}.get(tab)
                if index is not None:
                    self.notebook.select(index)
                # 后台进程受 Windows 前台限制，不能可靠地跨进程还原最小化窗口。
                # 由已有实例自行还原：这是最可靠的一条路径。
                self.root.deiconify()
                self.root.state("normal")
                self.root.lift()
                self.root.attributes("-topmost", True)
                self.root.after(600, lambda: self.root.attributes("-topmost", False))
        except (OSError, ValueError, tk.TclError):
            pass
        self.root.after(700, self._poll_focus_tab)

    def on_close(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._closing = True
        # 先摘掉自己的生命体征，悬浮猫看门狗会在 ~1s 内随之退出。
        bundle_lifecycle.stop("deck")
        self.manager.shutdown()
        self.root.destroy()


def main() -> int:
    # 允许悬浮猫单击时直接定位到指定页签（如 --tab tasks = 下载任务）。
    tab = ""
    for index, arg in enumerate(sys.argv[1:]):
        if arg == "--tab" and index + 2 <= len(sys.argv[1:]):
            tab = sys.argv[index + 2]
        elif arg.startswith("--tab="):
            tab = arg.split("=", 1)[1]
    if _focus_existing_window():
        # 已有窗口时通过轻量标记文件通知实例切换到目标页签。
        if tab:
            try:
                from paths import CAT_CONFIG
                (CAT_CONFIG.parent / "deck-focus-tab").write_text(
                    tab, encoding="utf-8")
            except OSError:
                pass
        return 0
    root = tk.Tk()
    deck = ModelDeck(root)
    tab_index = {"tasks": 2, "hot": 3, "installed": 4, "settings": 5}.get(tab)
    if tab_index is not None:
        deck.notebook.select(tab_index)
    deck._poll_focus_tab()
    # 生命周期捆绑：本窗口与悬浮猫同时启动、同时退出。
    # 看门狗在后台线程触发，必须转投到 Tk 主线程执行关闭。
    if os.environ.get("WORKMUMMY_DECK_SMOKE") != "1":
        bundle_lifecycle.start(
            "deck",
            spawn_peer=spawn_cat_companion,
            on_peer_gone=lambda: root.after(0, deck.on_close),
        )
    if os.environ.get("WORKMUMMY_DECK_SMOKE") == "1":
        root.after(4000, root.destroy)
    root.mainloop()
    # 兜底：任何非 on_close 路径退出时也摘掉自己的生命体征。
    bundle_lifecycle.stop("deck")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
