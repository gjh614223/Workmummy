#!/usr/bin/env python3
"""🚀 多模型推理结果面板（Tk Toplevel，主线程渲染）。

范式复用 gui.py 的 _async / queue / _tick(300ms)，但不 import gui.py，
保证 model-manager-gui 零改动。模型勾选来自 selection_bridge.read_selection()
∪ ollama list；提示词在面板内输入，不依赖 WorkBuddy 对话上下文。

线程约定：后台线程只调用 on_event → events.put(...)，所有控件操作都在
主线程 _tick() 内完成。
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable

import paths
import selection_bridge
from parallel_inference import (
    STATE_CANCELLED,
    STATE_DONE,
    STATE_FAILED,
    STATE_PENDING,
    STATE_RUNNING,
    STATE_TIMEOUT,
    InferenceResult,
    InferenceRun,
    run_parallel,
)

STATE_ICONS = {
    STATE_PENDING: "⏳ 等待中",
    STATE_RUNNING: "⏳ 推理中",
    STATE_DONE: "✅ 完成",
    STATE_FAILED: "❌ 失败",
    STATE_TIMEOUT: "⏱ 超时",
    STATE_CANCELLED: "⏹ 已停止",
}


class InferencePanel(tk.Toplevel):
    """多模型推理面板；所有后台结果经事件队列回传主线程。"""

    def __init__(
        self,
        master: tk.Misc,
        *,
        list_models_fn: Callable[[], list[str]] | None = None,
        timeout: int = paths.DEFAULT_TIMEOUT_S,
        max_workers: int = paths.DEFAULT_MAX_WORKERS,
    ) -> None:
        super().__init__(master)
        self.title("🚀 多模型推理")
        self.configure(bg="#FFF8E1")
        self.geometry("860x680+180+100")
        self.attributes("-topmost", True)
        self.events: queue.Queue[tuple[str, bool, Any]] = queue.Queue()
        self.list_models_fn = list_models_fn
        self.timeout = timeout
        self.max_workers = max_workers
        self.model_vars: dict[str, tk.BooleanVar] = {}
        self.rows: dict[str, dict[str, Any]] = {}
        self.cancel_event: threading.Event | None = None
        self.last_run: InferenceRun | None = None
        self._busy = False
        self._build()
        self._refresh_models()
        self._tick()

    def _build(self) -> None:
        head = tk.Label(self, text="🚀 多模型推理（同一提示 · 并发请求 · 分块汇总）",
                        font=("Microsoft YaHei", 14, "bold"), bg="#FFF8E1", fg="#E65100")
        head.pack(fill="x", padx=16, pady=(12, 6))

        tk.Label(self, text="提示词（不依赖 WorkBuddy 对话上下文）：",
                 font=("Microsoft YaHei", 10), bg="#FFF8E1").pack(anchor="w", padx=16)
        self.prompt_text = tk.Text(self, height=4, font=("Microsoft YaHei", 11),
                                   bg="#FFFDF7", wrap="word")
        self.prompt_text.pack(fill="x", padx=16, pady=(2, 8))

        model_head = tk.Frame(self, bg="#FFF8E1")
        model_head.pack(fill="x", padx=16)
        tk.Label(model_head, text="参与模型：", font=("Microsoft YaHei", 10, "bold"),
                 bg="#FFF8E1").pack(side="left")
        tk.Button(model_head, text="从模型管理器选择…", command=self._from_manager,
                  font=("Microsoft YaHei", 9), bg="#FFE0B2", relief="flat").pack(side="right")
        tk.Button(model_head, text="刷新列表", command=self._refresh_models,
                  font=("Microsoft YaHei", 9), bg="#FFE0B2", relief="flat").pack(side="right", padx=6)

        self.model_frame = tk.Frame(self, bg="#FFF8E1")
        self.model_frame.pack(fill="x", padx=16, pady=(4, 8))

        actions = tk.Frame(self, bg="#FFF8E1")
        actions.pack(fill="x", padx=16)
        self.start_button = tk.Button(actions, text="开始推理", command=self.on_start,
                                      font=("Microsoft YaHei", 11, "bold"), bg="#E65100",
                                      fg="white", relief="flat", padx=18, pady=4)
        self.start_button.pack(side="left")
        self.stop_button = tk.Button(actions, text="停止", command=self.on_stop,
                                     font=("Microsoft YaHei", 11), bg="#E0E0E0",
                                     relief="flat", padx=18, pady=4, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.status = tk.Label(self, text="就绪", font=("Microsoft YaHei", 10),
                               bg="#FFF8E1", fg="#555", anchor="w")
        self.status.pack(fill="x", padx=16, pady=(6, 2))

        self.result_frame = tk.Frame(self, bg="#FFF8E1")
        self.result_frame.pack(fill="both", expand=True, padx=16, pady=(4, 6))

        footer = tk.Frame(self, bg="#FFF8E1")
        footer.pack(fill="x", padx=16, pady=(0, 12))
        tk.Button(footer, text="复制汇总", command=self._copy_summary,
                  font=("Microsoft YaHei", 10), bg="#FFE0B2", relief="flat").pack(side="left")
        tk.Button(footer, text="导出", command=self._export_summary,
                  font=("Microsoft YaHei", 10), bg="#FFE0B2", relief="flat").pack(side="left", padx=8)
        tk.Button(footer, text="关闭", command=self.destroy,
                  font=("Microsoft YaHei", 10), bg="#E0E0E0", relief="flat").pack(side="right")

    def _async(self, key: str, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """后台执行并回传 (key, ok, payload)；控件操作只在 _tick 主线程完成。"""

        def worker() -> None:
            try:
                self.events.put((key, True, func(*args, **kwargs)))
            except Exception:
                self.events.put((paths.EVENT_ERROR, False, traceback.format_exc()))

        threading.Thread(target=worker, daemon=True,
                         name=f"inference-{key}").start()

    def _load_models(self) -> tuple[list[str], set[str]]:
        selection = selection_bridge.read_selection()
        if self.list_models_fn is not None:
            installed = [str(name) for name in self.list_models_fn()]
        else:
            try:
                from cat_companion import list_models

                installed = [str(name) for name in list_models()]
            except Exception:
                installed = []
        candidates: list[str] = []
        for name in [*selection.pool, selection.primary, *installed]:
            if name and name not in candidates:
                candidates.append(name)
        checked = set(selection.pool)
        if selection.primary:
            checked.add(selection.primary)
        for name in selection.inference.get("last_models", []) or []:
            checked.add(str(name))
        return candidates, checked

    def _refresh_models(self) -> None:
        self.status.config(text="正在读取模型选择…")
        self._async(paths.EVENT_MODELS, self._load_models)

    def _render_models(self, payload: Any) -> None:
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        candidates, checked = payload
        for widget in self.model_frame.winfo_children():
            widget.destroy()
        self.model_vars.clear()
        column = 0
        for name in candidates:
            var = tk.BooleanVar(value=name in checked)
            self.model_vars[name] = var
            tk.Checkbutton(self.model_frame, text=name, variable=var,
                           font=("Microsoft YaHei", 10), bg="#FFF8E1",
                           anchor="w").grid(row=column // 3, column=column % 3,
                                            sticky="w", padx=8, pady=2)
            column += 1
        if not candidates:
            tk.Label(self.model_frame, text="尚未发现模型，请先从模型管理器下载。",
                     font=("Microsoft YaHei", 10), bg="#FFF8E1", fg="#C62828").pack(anchor="w")
        self.status.config(text=f"已发现 {len(candidates)} 个模型。")

    def _clear_rows(self, models: list[str]) -> None:
        for widget in self.result_frame.winfo_children():
            widget.destroy()
        self.rows.clear()
        for index, name in enumerate(models):
            row = tk.Frame(self.result_frame, bg="#FFFDF7", relief="groove", bd=1)
            row.pack(fill="x", pady=3)
            state = tk.Label(row, text=STATE_ICONS[STATE_PENDING], width=12, anchor="w",
                             font=("Microsoft YaHei", 9), bg="#FFFDF7", fg="#777")
            state.grid(row=0, column=0, sticky="w", padx=6, pady=3)
            tk.Label(row, text=name, width=26, anchor="w",
                     font=("Consolas", 9, "bold"), bg="#FFFDF7").grid(row=0, column=1, sticky="w")
            elapsed = tk.Label(row, text="—", width=8, anchor="w",
                               font=("Consolas", 9), bg="#FFFDF7", fg="#777")
            elapsed.grid(row=0, column=2, sticky="w")
            text = tk.Text(row, height=4, font=("Consolas", 9), bg="white", wrap="word")
            text.grid(row=1, column=0, columnspan=3, sticky="ew", padx=6, pady=(0, 6))
            text.config(state="disabled")
            self.rows[name] = {"state": state, "elapsed": elapsed, "text": text}

    def _render_result(self, result: InferenceResult) -> None:
        row = self.rows.get(result.model)
        if row is None:
            return
        state_label = row["state"]
        state_label.config(text=STATE_ICONS.get(result.state, result.state),
                           fg="#C62828" if result.state in (STATE_FAILED, STATE_TIMEOUT) else
                           ("#2E7D32" if result.state == STATE_DONE else "#777"))
        row["elapsed"].config(text=f"{result.elapsed_ms / 1000:.1f}s" if result.elapsed_ms else "—")
        text: tk.Text = row["text"]
        text.config(state="normal")
        text.delete("1.0", "end")
        body = result.text if result.text else (f"错误：{result.error}" if result.error else "")
        text.insert("1.0", body)
        text.config(state="disabled")

    def _tick(self) -> None:
        """主线程轮询队列并渲染；300ms 间隔与 gui.py 一致。"""
        try:
            while True:
                try:
                    key, ok, payload = self.events.get_nowait()
                except queue.Empty:
                    break
                if key == paths.EVENT_MODELS and ok:
                    self._render_models(payload)
                elif key == paths.EVENT_INFER:
                    self._render_result(payload)
                elif key == paths.EVENT_INFER_DONE:
                    self._on_run_done(ok, payload)
                elif key == paths.EVENT_ERROR or not ok:
                    self.status.config(text=f"后台错误：{str(payload)[:200]}")
                elif key == paths.EVENT_NOTICE:
                    self.status.config(text=str(payload))
        except tk.TclError:
            return  # 窗口已销毁
        try:
            self.after(300, self._tick)
        except tk.TclError:
            return

    def _on_run_done(self, ok: bool, payload: Any) -> None:
        self._busy = False
        self.start_button.config(state="normal")
        self.stop_button.config(state="disabled")
        if ok and isinstance(payload, InferenceRun):
            self.last_run = payload
            self.status.config(
                text=f"推理结束：{payload.state} · {len(payload.results)} 个模型（无自动裁决）"
            )
        else:
            self.status.config(text=f"推理未完成：{str(payload)[:200]}")

    def on_start(self) -> None:
        """按勾选模型启动推理；1 个模型也走同一函数。"""
        if self._busy:
            return
        prompt = self.prompt_text.get("1.0", "end").strip()
        if not prompt:
            messagebox.showwarning("提示词为空", "请先输入提示词。", parent=self)
            return
        models = [name for name, var in self.model_vars.items() if var.get()]
        if not models:
            messagebox.showwarning("未选择模型", "请至少勾选一个模型。", parent=self)
            return
        self.cancel_event = threading.Event()
        self._busy = True
        self.start_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.status.config(text=f"正在推理 {len(models)} 个模型…")
        self._clear_rows(models)

        def emit(model: str, result: InferenceResult) -> None:
            self.events.put((paths.EVENT_INFER, True, result))

        self._async(
            paths.EVENT_INFER_DONE,
            run_parallel,
            prompt,
            models,
            max_workers=self.max_workers,
            timeout=self.timeout,
            on_event=emit,
            cancel_event=self.cancel_event,
        )

    def on_stop(self) -> None:
        """停止推理：未启动任务取消，已发请求靠短 timeout 兜底。"""
        if self.cancel_event is not None:
            self.cancel_event.set()
            self.status.config(text="已发出停止请求，正在收尾…")

    def _from_manager(self) -> None:
        ok, message = paths.launch_model_manager()
        self.status.config(text=message)
        # GUI 是独立窗口；稍后刷新候选模型，不静默改配置。
        self.after(1500, self._refresh_models)
        if not ok:
            messagebox.showwarning("模型管理器", message, parent=self)

    def _summary_text(self) -> str:
        if self.last_run is None:
            return "尚无推理结果。"
        lines = [f"提示词：{self.last_run.prompt}", f"状态：{self.last_run.state}", ""]
        for name in self.last_run.models:
            result = self.last_run.results.get(name)
            if result is None:
                continue
            lines.append(f"===== {name} [{result.state}] {result.elapsed_ms / 1000:.1f}s =====")
            lines.append(result.text if result.text else (result.error or "（无输出）"))
            lines.append("")
        return "\n".join(lines)

    def _copy_summary(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self._summary_text())
        self.status.config(text="汇总已复制到剪贴板。")

    def _export_summary(self) -> None:
        target = filedialog.asksaveasfilename(
            parent=self, title="导出推理汇总", defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("全部文件", "*.*")],
        )
        if not target:
            return
        try:
            Path(target).write_text(self._summary_text(), encoding="utf-8")
            self.status.config(text=f"已导出：{target}")
        except OSError as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)


__all__ = ["InferencePanel"]
