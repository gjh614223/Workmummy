#!/usr/bin/env python3
"""模型选择数据桥梁：cat-companion.json 的 primary/pool 单一事实源。

兼容规则：
  * 旧文件（只有 primary/pool）可读；
  * 未知字段读时保留、写时原样回写；
  * 写入前备份 cat-companion.json.bak；
  * 只增量加可选 inference 键（last_models/max_workers/timeout_s）；
  * watcher 检测到新下载模型只通过回调提示用户，绝不静默改配置。
"""
from __future__ import annotations

import json
import shutil
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import paths


@dataclass
class Selection:
    """一次模型选择的完整快照（含未知字段）。"""

    primary: str = ""
    pool: list[str] = field(default_factory=list)
    inference: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


def _as_path(path: Path | None) -> Path:
    return Path(path) if path is not None else paths.CAT_CONFIG


def read_selection(path: Path | None = None) -> Selection:
    """读取选择；文件缺失或损坏时返回空选择，不抛异常。"""
    target = _as_path(path)
    try:
        if not target.is_file():
            return Selection()
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return Selection()
    except (OSError, ValueError):
        return Selection()
    raw_primary = data.get("primary", "")
    raw_pool = data.get("pool", [])
    raw_inference = data.get("inference", {})
    primary = str(raw_primary) if isinstance(raw_primary, (str, int, float)) else ""
    pool = [str(item) for item in raw_pool if isinstance(item, (str, int, float))] \
        if isinstance(raw_pool, (list, tuple)) else []
    inference = {str(k): v for k, v in raw_inference.items()} \
        if isinstance(raw_inference, dict) else {}
    extra = {k: v for k, v in data.items()
             if k not in ("primary", "pool", "inference")}
    return Selection(primary=primary, pool=pool, inference=inference, extra=extra)


def write_selection(
    sel: Selection,
    *,
    backup: bool = True,
    path: Path | None = None,
) -> None:
    """写回完整 dict（未知字段保留）；默认写前备份。"""
    target = _as_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if backup and target.is_file():
        backup_path = target.with_suffix(".json.bak")
        try:
            shutil.copy2(target, backup_path)
        except OSError:
            # 备份失败不静默吞掉：抛出由调用方决定如何展示。
            raise
    data: dict[str, Any] = dict(sel.extra)
    data["primary"] = str(sel.primary)
    data["pool"] = [str(item) for item in sel.pool]
    existing_inference = read_selection(target).inference
    if sel.inference or existing_inference:
        data["inference"] = dict(sel.inference) if sel.inference else existing_inference
    target.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def merge_selected(sel: Selection, models: list[str]) -> Selection:
    """把候选模型按原顺序去重合并到 pool；不写文件、不改原对象。"""
    merged: list[str] = []
    for name in list(sel.pool) + list(models):
        text = str(name)
        if text and text not in merged:
            merged.append(text)
    return Selection(
        primary=sel.primary,
        pool=merged,
        inference=dict(sel.inference),
        extra=dict(sel.extra),
    )


class SelectionWatcher:
    """后台轮询选择文件 mtime 与新下载模型；回调只提示，不改配置。

    on_change 在 watcher 线程调用；若回调要操作 Tk 控件，必须用
    ``widget.after(...)`` 把渲染切回主线程。
    """

    def __init__(
        self,
        on_change: Callable[[Selection], None],
        *,
        interval: float = 2.0,
        path: Path | None = None,
    ) -> None:
        self.on_change = on_change
        self.interval = max(0.2, float(interval))
        self.path = _as_path(path)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._mtime: float | None = None
        self._known_models: set[str] = set()
        self._poll_count = 0

    def start(self) -> None:
        """启动后台 daemon 线程；重复调用不会重复启动。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            self._mtime = self.path.stat().st_mtime
        except OSError:
            self._mtime = None
        self._known_models = set(self._list_models())
        self._thread = threading.Thread(target=self._loop, name="selection-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """请求停止并等待线程收尾。"""
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self._poll()

    def _list_models(self) -> list[str]:
        """惰性读取已安装模型；失败返回空列表，不影响 watcher。"""
        try:
            from cat_companion import list_models

            return [str(name) for name in list_models()]
        except Exception:
            return []

    def _poll(self) -> None:
        """检测配置变化 / 新模型，触发一次提示式回调。"""
        changed = False
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime != self._mtime:
            self._mtime = mtime
            changed = True
        self._poll_count += 1
        # 模型列表检查频率低于配置文件，避免每 2 秒拉起一次 ollama list。
        if self._poll_count % 10 == 0:
            current = set(self._list_models())
            if current - self._known_models:
                changed = True
            self._known_models = current
        if not changed:
            return
        selection = read_selection(self.path)
        try:
            self.on_change(selection)
        except Exception:
            # 回调异常打印到 stderr，不静默吞掉，也不影响下一轮轮询。
            traceback.print_exc()
