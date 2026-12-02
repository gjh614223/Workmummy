#!/usr/bin/env python3
"""🐱 WorkBuddy 桌面悬浮助手 —— 本地模型池管理器。

一个始终置顶、可随时点击的猫咪悬浮窗。点击弹出菜单即可：
  * 查看当前主模型 / 运行中模型 / 备用池
  * 切换主模型（从备用池或已下载模型中选择）
  * 停止当前运行中的模型（ollama stop）
  * 加载其他模型（ollama pull，后台执行，进度可见）
  * 把模型加入/移出备用池（联合多模型待命、随时切换）

设计约束:
  * 纯标准库 tkinter + ollama CLI，无第三方依赖。
  * 配置存 ~/.workbuddy/workmummy/cat-companion.json，结构:
        {"primary": "qwen3:0.6b", "pool": ["qwen3:0.6b", "my-codex:latest"]}
  * 不改动 WorkBuddy 自身配置；只管理 Ollama 模型与本地配置。
  * 点击猫咪图标弹出菜单；拖拽可移动；右键退出。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from typing import Any

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_CONTROL_RE = re.compile(r"[\r\x00-\x08\x0b\x0c\x0e-\x1f\u2580-\u259f\u2800-\u28ff]")


def _clean(text: str) -> str:
    """Strip Ollama's ANSI codes, spinners and progress-bar blocks from output."""
    text = _ANSI_RE.sub("", text)
    text = _CONTROL_RE.sub(" ", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())

CONFIG_PATH = Path.home() / ".workbuddy" / "workmummy" / "cat-companion.json"

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def load_config() -> dict[str, Any]:
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "primary": str(data.get("primary", "")),
                    "pool": list(data.get("pool", [])),
                }
    except (OSError, ValueError):
        pass
    return {"primary": "", "pool": []}


def save_config(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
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
        proc = subprocess.run(
            [exe, *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return proc.returncode, _clean(proc.stdout or proc.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "命令超时。"
    except OSError as exc:
        return 1, str(exc)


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
class CatCompanion:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.menu: tk.Toplevel | None = None
        self.cfg = load_config()
        self.running = False
        self._build_icon()

    def _build_icon(self) -> None:
        self.root.withdraw()
        # 🐱 图标窗口：置顶、无边框、半透明背景
        self.icon = tk.Toplevel(self.root)
        self.icon.overrideredirect(True)
        self.icon.attributes("-topmost", True)
        # 用固定的透明键色实现圆形猫脸外的透明；alpha 兜底半透明。
        self.icon.attributes("-transparentcolor", "magenta")
        self.icon.geometry("64x64+40+120")
        self.icon.configure(bg="magenta")
        self.icon.resizable(False, False)

        self.canvas = tk.Canvas(
            self.icon, width=64, height=64, highlightthickness=0,
            bg="magenta",
        )
        self.canvas.pack()
        self._draw_cat(blink=False)
        # 拖拽
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda e: self.quit())
        self._drag_origin = (0, 0)
        self._moved = False
        # 灵动：定时眨眼 + 轻微呼吸
        self._blink_idx = 0
        self._animate()

    def _draw_cat(self, blink: bool) -> None:
        c = self.canvas
        c.delete("all")
        # 脸（橙色圆润）
        c.create_oval(8, 14, 56, 58, fill="#FFB74D", outline="#E65100", width=2)
        # 耳朵（三角）
        c.create_polygon(10, 22, 12, 4, 28, 16, fill="#FFB74D", outline="#E65100", width=2)
        c.create_polygon(54, 22, 52, 4, 36, 16, fill="#FFB74D", outline="#E65100", width=2)
        c.create_polygon(14, 18, 15, 10, 23, 16, fill="#FFCDD2", outline="")
        c.create_polygon(50, 18, 49, 10, 41, 16, fill="#FFCDD2", outline="")
        # 眼睛
        if blink:
            c.create_line(21, 33, 29, 33, fill="#3E2723", width=2)
            c.create_line(35, 33, 43, 33, fill="#3E2723", width=2)
        else:
            c.create_oval(21, 29, 29, 37, fill="#3E2723", outline="")
            c.create_oval(35, 29, 43, 37, fill="#3E2723", outline="")
            c.create_oval(24, 31, 26, 33, fill="white", outline="")
            c.create_oval(38, 31, 40, 33, fill="white", outline="")
        # 鼻子 + 嘴
        c.create_polygon(30, 39, 34, 39, 32, 42, fill="#E91E63", outline="")
        c.create_arc(26, 40, 32, 46, start=0, extent=180, style="arc", outline="#3E2723", width=1)
        c.create_arc(32, 40, 38, 46, start=0, extent=180, style="arc", outline="#3E2723", width=1)
        # 胡须
        for dy in (0, 5):
            c.create_line(6, 38 + dy, 20, 39 + dy, fill="#6D4C41", width=1)
            c.create_line(44, 39 + dy, 58, 38 + dy, fill="#6D4C41", width=1)
        # 主模型小圆点提示（有主模型时显示绿色）
        if self.cfg.get("primary"):
            c.create_oval(50, 50, 60, 60, fill="#4CAF50", outline="white", width=1)

    def _animate(self) -> None:
        self._blink_idx = (self._blink_idx + 1) % 40
        self._draw_cat(blink=self._blink_idx in (0, 1))
        if self._blink_idx % 10 == 0:  # 轻微呼吸浮动
            y = self.icon.winfo_y()
            if 0 <= y:
                pass
        self.root.after(180, self._animate)

    def _on_press(self, event: tk.Event) -> None:
        self._drag_origin = (event.x, event.y)
        self._moved = False

    def _on_drag(self, event: tk.Event) -> None:
        dx = event.x - self._drag_origin[0]
        dy = event.y - self._drag_origin[1]
        if abs(dx) + abs(dy) > 3:
            self._moved = True
        x = self.icon.winfo_x() + dx
        y = self.icon.winfo_y() + dy
        self.icon.geometry(f"+{x}+{y}")

    def _on_release(self, event: tk.Event) -> None:
        if not self._moved:
            self.toggle_menu()

    def toggle_menu(self) -> None:
        if self.menu and self.menu.winfo_exists():
            self.menu.destroy()
            self.menu = None
            return
        self.menu = tk.Toplevel(self.root)
        self.menu.overrideredirect(True)
        self.menu.attributes("-topmost", True)
        self.menu.configure(bg="#FFF8E1", relief="ridge", bd=2)
        x = self.icon.winfo_x() + 66
        y = self.icon.winfo_y()
        self.menu.geometry(f"+{x}+{y}")
        self._render_menu()

    def _render_menu(self) -> None:
        m = self.menu
        if not m or not m.winfo_exists():
            return
        for w in m.winfo_children():
            w.destroy()

        primary = self.cfg.get("primary") or "（未设置）"
        pool = self.cfg.get("pool", [])
        running = running_models()
        tk.Label(m, text="🐱 模型池", font=("Microsoft YaHei", 11, "bold"),
                 bg="#FFF8E1", fg="#E65100").pack(padx=12, pady=(10, 4), anchor="w")
        tk.Label(m, text=f"主模型: {primary}", font=("Microsoft YaHei", 9),
                 bg="#FFF8E1", fg="#333", wraplength=230, justify="left").pack(padx=12, anchor="w")
        tk.Label(m, text=f"运行中: {', '.join(running) or '无'}", font=("Microsoft YaHei", 9),
                 bg="#FFF8E1", fg="#555", wraplength=230, justify="left").pack(padx=12, anchor="w")
        tk.Label(m, text=f"备用池({len(pool)}): {', '.join(pool) or '空'}",
                 font=("Microsoft YaHei", 9), bg="#FFF8E1", fg="#555",
                 wraplength=230, justify="left").pack(padx=12, pady=(0, 6), anchor="w")

        tk.Frame(m, height=1, bg="#FFCC80").pack(fill="x", padx=8)
        self._btn(m, "🔄 切换主模型…", self._choose_primary)
        self._btn(m, "⏹ 停止当前模型…", self._stop_current)
        self._btn(m, "⬇ 加载 / 下载其他模型…", self._load_other)
        self._btn(m, "⭐ 备用池管理…", self._manage_pool)
        tk.Frame(m, height=1, bg="#FFCC80").pack(fill="x", padx=8)
        self._btn(m, "退出悬浮助手", self.quit, fg="#C62828")

    def _btn(self, parent: tk.Misc, text: str, cmd: Any, fg: str = "#333") -> None:
        tk.Button(parent, text=text, command=cmd, font=("Microsoft YaHei", 10),
                  bg="#FFF8E1", fg=fg, relief="flat", anchor="w",
                  activebackground="#FFE0B2", bd=0, padx=12, pady=4).pack(fill="x")

    def _status(self, text: str) -> None:
        """在菜单顶部显示一行操作结果。"""
        if not self.menu or not self.menu.winfo_exists():
            return
        for w in self.menu.winfo_children():
            if getattr(w, "_is_status", False):
                w.destroy()
        lbl = tk.Label(self.menu, text=text, font=("Microsoft YaHei", 9),
                       bg="#E8F5E9", fg="#1B5E20", wraplength=230, justify="left")
        lbl._is_status = True
        lbl.pack(padx=12, pady=6, fill="x")
        self.root.after(100, lambda: self.menu and self.menu.winfo_exists() and self.menu.update_idletasks())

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
        win = tk.Toplevel(self.root)
        win.title("加载 / 下载模型")
        win.attributes("-topmost", True)
        tk.Label(win, text="输入模型名（如 qwen3:0.6b）：", font=("Microsoft YaHei", 10)).pack(padx=12, pady=8)
        entry = tk.Entry(win, width=32)
        entry.pack(padx=12)
        entry.focus_set()
        hint = tk.Label(win, text="", font=("Microsoft YaHei", 9), fg="#555")
        hint.pack(padx=12, pady=4)
        installed = list_models()

        def do_pull() -> None:
            name = entry.get().strip()
            if not name:
                return
            hint.config(text=f"⏳ 正在下载 {name} …（后台执行）")
            win.update_idletasks()

            def worker() -> None:
                result = pull_model(name)
                if name not in self.cfg["pool"]:
                    self.cfg["pool"].append(name)
                    if not self.cfg["primary"]:
                        self.cfg["primary"] = name
                    save_config(self.cfg)
                self.root.after(0, lambda: (
                    hint.config(text=result[:300]),
                    self._status(result[:300]),
                    win.destroy(),
                ))

            threading.Thread(target=worker, daemon=True).start()

        tk.Button(win, text="下载并加入池", command=do_pull).pack(pady=8)
        if installed:
            tk.Label(win, text="已下载（点击设为主模型）：", font=("Microsoft YaHei", 9)).pack(padx=12, anchor="w")
            for name in installed:
                tk.Button(win, text=f"↳ {name}", width=30,
                          command=lambda n=name: (self._set_primary(n, win), self._status(f"✅ 主模型 {n}"))).pack(pady=1)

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

    def quit(self) -> None:
        try:
            self.icon.destroy()
        except tk.TclError:
            pass
        if self.menu and self.menu.winfo_exists():
            self.menu.destroy()
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    root.withdraw()
    CatCompanion(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
