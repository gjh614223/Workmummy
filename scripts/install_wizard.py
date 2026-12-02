#!/usr/bin/env python3
"""🐱 Workmummy 图形安装向导。

流程（全程 GUI，结果醒目可见，不会一闪而过）：
  1. 弹窗明确提示：请先强制退出 WorkBuddy（含托盘图标）。
  2. 用户点「我已退出，开始安装」后，后台执行 installer.py install。
  3. 安装完成弹窗显示 OK: true（或失败原因），窗口不会自动关闭。
  4. 成功后立即拉起悬浮猫助手（不必等重启/开机自启）。

设计约束:
  * 纯标准库 tkinter + 子进程调用，无第三方依赖。
  * 必须由带 tkinter 的解释器运行；引导器 install.bat 会探测合适的 Python。
  * 不改动 WorkBuddy 自身配置，只调用项目自带的 installer.py。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
BG = "#FFF8E1"      # 暖米色
FG = "#3E2723"      # 深棕
ACCENT = "#E65100"  # 橙
OK_GREEN = "#2E7D32"


def _find_tkinter_python() -> str | None:
    """找带 tkinter 的解释器（与 installer._tkinter_python 同策略）。"""
    import shutil

    candidates: list[str] = []
    current = Path(sys.executable)
    if current.suffix.lower() != ".exe" and current.exists():
        candidates.append(str(current))
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for ver in ("Python313", "Python312", "Python311", "Python310"):
        candidates.append(
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / ver / "python.exe")
        )
    uv_base = Path(os.environ.get("APPDATA", "")) / "uv" / "python"
    if uv_base.exists():
        candidates.extend(
            str(p / "python.exe") for p in uv_base.glob("cpython-3.1*")
            if (p / "python.exe").exists()
        )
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
            probe = subprocess.run([path, "-c", "import tkinter"],
                                   capture_output=True, timeout=8)
            if probe.returncode == 0:
                return path
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def run_installer() -> tuple[int, str]:
    """在同一解释器下运行 installer.py install，返回 (退出码, 输出)。"""
    py = sys.executable
    installer = HERE / "installer.py"
    try:
        proc = subprocess.run(
            [py, str(installer), "install"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300,
        )
        out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return proc.returncode, out.strip()
    except subprocess.TimeoutExpired:
        return 124, "安装超时（超过 5 分钟）。"
    except OSError as exc:
        return 1, str(exc)


def install_succeeded(rc: int, out: str) -> bool:
    """稳健判定安装是否成功：先解析 JSON，失败再用字符串兜底。"""
    if rc != 0:
        return False
    try:
        data = json.loads(out)
        return bool(data.get("ok"))
    except (ValueError, TypeError):
        return '"ok":true' in out.replace(" ", "")


def launch_companion() -> tuple[bool, str]:
    """立即启动悬浮猫助手（不必等重启）。"""
    py = _find_tkinter_python()
    script = HERE / "cat_companion.py"
    if not py:
        return False, "未找到带 tkinter 的 Python，悬浮助手将在下次登录时自动启动。"
    if not script.exists():
        return False, "未找到 cat_companion.py，悬浮助手不可用。"
    try:
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
                            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([py, str(script)], creationflags=creationflags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, "🐱 悬浮助手已启动。"
    except OSError as exc:
        return False, f"悬浮助手启动失败：{exc}（下次登录会自动启动）"


class Wizard:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Workmummy 安装向导")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        w, h = 520, 360
        x = (root.winfo_screenwidth() - w) // 2
        y = (root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self._intro()

    def _clear(self) -> None:
        for widget in self.root.winfo_children():
            widget.destroy()

    def _intro(self) -> None:
        self._clear()
        tk.Label(self.root, text="🐱  Workmummy 安装向导",
                 font=("Microsoft YaHei", 16, "bold"), bg=BG, fg=ACCENT).pack(pady=(24, 6))
        tk.Frame(self.root, height=2, bg="#FFCC80").pack(fill="x", padx=28, pady=(0, 16))
        msg = (
            "安装前请先强制退出 WorkBuddy：\n\n"
            "  1. 关闭 WorkBuddy 窗口\n"
            "  2. 右键托盘图标选择「退出」\n"
            "  3. 确认任务管理器中无 WorkBuddy.exe 进程\n\n"
            "退出后点击下方按钮，程序会自动完成安装，\n"
            "并显示 OK: true，随后自动出现 🐱 悬浮助手。"
        )
        tk.Label(self.root, text=msg, font=("Microsoft YaHei", 11), bg=BG, fg=FG,
                 justify="left").pack(padx=30, anchor="w")
        btn_frame = tk.Frame(self.root, bg=BG)
        btn_frame.pack(pady=(18, 0))
        tk.Button(btn_frame, text="我已退出，开始安装", command=self._on_install,
                  font=("Microsoft YaHei", 12, "bold"), bg=ACCENT, fg="white",
                  activebackground="#BF360C", padx=20, pady=8, relief="flat").pack(side="left", padx=6)
        tk.Button(btn_frame, text="取消", command=self.root.destroy,
                  font=("Microsoft YaHei", 11), bg="#E0E0E0", fg=FG,
                  padx=16, pady=8, relief="flat").pack(side="left", padx=6)

    def _on_install(self) -> None:
        self._clear()
        tk.Label(self.root, text="⏳ 正在安装…",
                 font=("Microsoft YaHei", 14, "bold"), bg=BG, fg=ACCENT).pack(pady=(40, 10))
        self.progress = tk.Label(self.root, text="正在复制文件并配置 WorkBuddy，请稍候",
                                 font=("Microsoft YaHei", 10), bg=BG, fg=FG)
        self.progress.pack()
        self.root.update_idletasks()

        def worker() -> None:
            rc, out = run_installer()
            self.root.after(0, lambda: self._on_done(rc, out))

        threading.Thread(target=worker, daemon=True).start()

    def _on_done(self, rc: int, out: str) -> None:
        self._clear()
        ok = install_succeeded(rc, out)
        if ok:
            tk.Label(self.root, text="OK: true",
                     font=("Consolas", 30, "bold"), bg=BG, fg=OK_GREEN).pack(pady=(30, 4))
            tk.Label(self.root, text="✅ Workmummy 安装完成",
                     font=("Microsoft YaHei", 14, "bold"), bg=BG, fg=FG).pack()
            cat_ok, cat_msg = launch_companion()
            detail = (
                "已完成：技能文件、MCP 注册、PATH、卸载项、开机自启。\n\n"
                + ("🐱 悬浮助手已启动，现在就能在桌面看到它。\n" if cat_ok else f"{cat_msg}\n")
                + "\n现在请重新启动 WorkBuddy 以加载技能与 MCP。"
            )
            tk.Label(self.root, text=detail, font=("Microsoft YaHei", 10), bg=BG, fg=FG,
                     justify="left", wraplength=460).pack(padx=30, pady=(16, 0), anchor="w")
            tk.Button(self.root, text="完成", command=self.root.destroy,
                      font=("Microsoft YaHei", 11, "bold"), bg=ACCENT, fg="white",
                      padx=24, pady=6, relief="flat").pack(pady=(18, 0))
        else:
            tk.Label(self.root, text="❌ 安装未成功",
                     font=("Microsoft YaHei", 15, "bold"), bg=BG, fg="#C62828").pack(pady=(24, 8))
            # 输出可能很长，只展示末尾，避免撑破窗口。
            tail = out[-1200:] if len(out) > 1200 else out
            text = tk.Text(self.root, height=12, width=60, font=("Consolas", 9),
                           bg="#FFFDF7", fg=FG, wrap="word")
            text.pack(padx=24)
            text.insert("1.0", f"exit code: {rc}\n\n{tail}")
            text.config(state="disabled")
            frame = tk.Frame(self.root, bg=BG)
            frame.pack(pady=(12, 0))
            tk.Button(frame, text="重试", command=self._on_install,
                      font=("Microsoft YaHei", 11), bg=ACCENT, fg="white",
                      padx=18, pady=6, relief="flat").pack(side="left", padx=6)
            tk.Button(frame, text="关闭", command=self.root.destroy,
                      font=("Microsoft YaHei", 11), bg="#E0E0E0", fg=FG,
                      padx=18, pady=6, relief="flat").pack(side="left", padx=6)


def main() -> int:
    # 模块顶部已 import tkinter：若解释器缺少 tkinter，导入阶段就会失败，
    # 由 install.bat 的探测逻辑回退到命令行安装。
    root = tk.Tk()
    Wizard(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
