#!/usr/bin/env python3
"""多模型并行推理核心：同一提示经本机 Ollama /api/chat 并发请求并汇总。

设计取舍：
  * 非流式 stream=false，简化分块汇总与失败隔离（流式留 P2）；
  * 选 1 个模型也走 run_parallel，仅并发度为 1，语义一致；
  * 每个 future 独立 try/except，单模型失败/超时不影响其他模型；
  * 停止用 threading.Event + future.cancel()，已发请求靠 timeout 兜底；
  * 不依赖 WorkBuddy 对话上下文，提示词由调用方显式传入；
  * 数据不出本机（仅 localhost:11434）。
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable

OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_TIMEOUT_S = 120
DEFAULT_MAX_WORKERS = 4

STATE_PENDING = "pending"
STATE_RUNNING = "running"
STATE_DONE = "done"
STATE_FAILED = "failed"
STATE_TIMEOUT = "timeout"
STATE_CANCELLED = "cancelled"


@dataclass
class InferenceResult:
    """单个模型的推理结果。"""

    model: str
    state: str  # pending|running|done|failed|timeout|cancelled
    text: str = ""
    elapsed_ms: int = 0
    error: str = ""


@dataclass
class InferenceRun:
    """一次多模型推理的完整快照。"""

    id: str
    prompt: str
    models: list[str]
    results: dict[str, InferenceResult]
    state: str  # running|done|cancelled


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def chat_once(
    model: str,
    prompt: str,
    *,
    timeout: int = DEFAULT_TIMEOUT_S,
    cancel_event: "threading.Event | None" = None,
    base_url: str = OLLAMA_CHAT_URL,
) -> InferenceResult:
    """对单个模型发起一次非流式 /api/chat 请求。"""
    started = time.monotonic()
    if cancel_event is not None and cancel_event.is_set():
        return InferenceResult(model, STATE_CANCELLED, error="推理已停止")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    request = urllib.request.Request(
        base_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        if cancel_event is not None and cancel_event.is_set():
            return InferenceResult(model, STATE_CANCELLED, elapsed_ms=_elapsed_ms(started),
                                   error="推理已停止")
        data = json.loads(raw)
        message = data.get("message", {}) if isinstance(data, dict) else {}
        content = message.get("content", "") if isinstance(message, dict) else ""
        return InferenceResult(
            model=model,
            state=STATE_DONE,
            text=str(content) if content is not None else "",
            elapsed_ms=_elapsed_ms(started),
        )
    except (TimeoutError, socket.timeout) as exc:
        return InferenceResult(model, STATE_TIMEOUT, elapsed_ms=_elapsed_ms(started),
                               error=f"请求超时：{exc}")
    except urllib.error.HTTPError as exc:
        return InferenceResult(model, STATE_FAILED, elapsed_ms=_elapsed_ms(started),
                               error=f"HTTP {exc.code}: {exc.reason}")
    except urllib.error.URLError as exc:
        return InferenceResult(model, STATE_FAILED, elapsed_ms=_elapsed_ms(started),
                               error=f"无法连接本机 Ollama：{exc.reason}")
    except (ValueError, TypeError, KeyError) as exc:
        return InferenceResult(model, STATE_FAILED, elapsed_ms=_elapsed_ms(started),
                               error=f"响应解析失败：{type(exc).__name__}: {exc}")
    except OSError as exc:
        return InferenceResult(model, STATE_FAILED, elapsed_ms=_elapsed_ms(started),
                               error=f"I/O 错误：{exc}")


def run_parallel(
    prompt: str,
    models: list[str],
    *,
    max_workers: int = DEFAULT_MAX_WORKERS,
    timeout: int = DEFAULT_TIMEOUT_S,
    on_event: "Callable[[str, InferenceResult], None] | None" = None,
    cancel_event: "threading.Event | None" = None,
) -> InferenceRun:
    """并发推理；通过 on_event(model, result) 回传每次状态变化。"""
    unique_models: list[str] = []
    for raw in models:
        name = str(raw).strip()
        if name and name not in unique_models:
            unique_models.append(name)
    run = InferenceRun(
        id=uuid.uuid4().hex,
        prompt=prompt,
        models=unique_models,
        results={name: InferenceResult(name, STATE_PENDING) for name in unique_models},
        state=STATE_RUNNING,
    )
    if not unique_models:
        run.state = STATE_DONE
        return run

    cancel = cancel_event if cancel_event is not None else threading.Event()

    def emit(model: str, result: InferenceResult) -> None:
        if on_event is None:
            return
        try:
            on_event(model, result)
        except Exception:
            # 回调异常不能中断其他模型的推理；打印到 stderr 保持可见。
            traceback.print_exc(file=sys.stderr)

    def work(model: str) -> tuple[str, InferenceResult]:
        if cancel.is_set():
            result = InferenceResult(model, STATE_CANCELLED, error="推理已停止")
            emit(model, result)
            return model, result
        emit(model, InferenceResult(model, STATE_RUNNING))
        try:
            result = chat_once(
                model, prompt, timeout=timeout, cancel_event=cancel
            )
        except Exception as exc:
            result = InferenceResult(
                model, STATE_FAILED,
                error=f"{type(exc).__name__}: {exc}",
            )
        emit(model, result)
        return model, result

    limit = max(1, min(int(max_workers or DEFAULT_MAX_WORKERS), len(unique_models)))
    executor = ThreadPoolExecutor(max_workers=limit, thread_name_prefix="workmummy-infer")
    futures = {executor.submit(work, name): name for name in unique_models}
    try:
        for future in as_completed(futures):
            name = futures[future]
            try:
                _, result = future.result()
                run.results[name] = result
            except Exception as exc:
                run.results[name] = InferenceResult(
                    name, STATE_FAILED, error=f"{type(exc).__name__}: {exc}"
                )
    finally:
        if cancel.is_set():
            for future in futures:
                future.cancel()
        executor.shutdown(wait=True, cancel_futures=True)
    run.state = STATE_CANCELLED if cancel.is_set() else STATE_DONE
    return run
