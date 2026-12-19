#!/usr/bin/env python3
"""Workmummy model-download manager exposed as an MCP stdio server.

The server is started by WorkBuddy as a child process through mcp.json.  It
owns no window of its own: when WorkBuddy closes the process's stdin, the
server stops every active download and exits.  This keeps its lifecycle tied
to the host application.

Transport: newline-delimited JSON-RPC 2.0 over stdin/stdout (MCP stdio).
Only the Python standard library is used.

Tools
-----
models_list        list installed models (name, size, manifest status)
models_catalog     list model families available in the official library
models_tags        list published tags of one family
download_start     start a background Ollama pull; returns a task id
download_status    report progress, speed, state and error of a task
download_pause     pause a running task (terminates the pull process)
download_resume    resume a paused task (restarts the pull)
download_cancel    cancel a task and clear its state
storage_info       show the effective model storage directory
storage_set        set the model storage directory via OLLAMA_MODELS

All destructive operations are explicit and reversible; nothing touches the
WorkBuddy client binary or its configuration.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import manage_models  # noqa: E402
import storage_volume  # noqa: E402

STATE_FILE = Path(os.environ.get(
    "WORKMUMMY_MCP_STATE",
    str(Path.home() / ".workbuddy" / "workmummy" / "downloads.json"),
))

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "workmummy-model-manager", "version": "1.2.0"}


# ---------------------------------------------------------------------------
# Task state
# ---------------------------------------------------------------------------
class Task:
    """One download task.  State lives in memory and is mirrored to disk."""

    def __init__(self, model: str) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.model = model
        self.state = "queued"          # queued|running|paused|completed|failed|cancelled
        self.progress = 0.0            # 0..100
        self.speed = ""
        self.eta = ""
        self.detail = ""
        self.error = ""
        self.started_at = time.time()
        self.updated_at = self.started_at
        self.process: subprocess.Popen[str] | None = None
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "id": self.id,
                "model": self.model,
                "state": self.state,
                "progress": round(self.progress, 1),
                "speed": self.speed,
                "eta": self.eta,
                "detail": self.detail,
                "error": self.error,
                "started_at": self.started_at,
                "updated_at": self.updated_at,
            }

    def update(self, **fields: Any) -> None:
        with self.lock:
            for key, value in fields.items():
                setattr(self, key, value)
            self.updated_at = time.time()

    def update_progress(self, **fields: Any) -> None:
        """Update live download metrics without clobbering a terminal status.

        The background reader can still deliver buffered output right after the
        user pauses or cancels a task.  Overwriting "Paused by user" with a
        stale progress line would hide the real state, so terminal states
        (paused / cancelled / completed / failed) keep their detail text.
        """
        with self.lock:
            if self.state in ("paused", "cancelled", "completed", "failed"):
                self.updated_at = time.time()
                return
            for key, value in fields.items():
                setattr(self, key, value)
            self.updated_at = time.time()


TASKS: dict[str, Task] = {}
TASKS_LOCK = threading.RLock()
STOPPING = threading.Event()


def persist() -> None:
    """Write a snapshot of all tasks so external UIs can read it."""
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with TASKS_LOCK:
            data = {task_id: task.snapshot() for task_id, task in TASKS.items()}
        STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    except OSError:
        pass


_PROGRESS_RE = re.compile(r"(\d{1,3})%")
_SPEED_RE = re.compile(r"([0-9.]+)\s*(B|KB|MB|GB)/s", re.I)
_ETA_RE = re.compile(r"(\d+m\s*\d+s|\d+s|\d+m)", re.I)
# Ollama writes progress bars with ANSI control sequences and carriage returns.
# They must be removed before the text is shown in a UI widget.
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_CONTROL_RE = re.compile(r"[\r\x00-\x08\x0b\x0c\x0e-\x1f]")
# Braille spinner glyphs (⠹ ⠸ …) and block progress-bar glyphs (█ ░ …).
_BAR_RE = re.compile(r"[\u2580-\u259f\u2800-\u28ff]")
_WS_RE = re.compile(r"\s+")
# Ollama phase phrases, used to derive a readable one-line status.
_PHASE_RE = re.compile(
    r"(pulling manifest|pulling [0-9a-f]{4,}|verifying sha256 digest"
    r"|writing manifest|removing any unused layers|success)")


def _clean(line: str) -> str:
    text = _ANSI_RE.sub("", line)
    text = _CONTROL_RE.sub("", text)
    text = _BAR_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


def _parse_progress(line: str, task: Task) -> None:
    """Extract progress/speed/eta from Ollama's streaming pull output."""
    clean = _clean(line)
    updates: dict[str, Any] = {}
    match = _PROGRESS_RE.search(clean)
    if match:
        updates["progress"] = min(100.0, float(match.group(1)))
    speed = _SPEED_RE.search(clean)
    if speed:
        updates["speed"] = f"{speed.group(1)} {speed.group(2).upper()}/s"
    eta = _ETA_RE.search(clean)
    if eta:
        updates["eta"] = eta.group(1)
    if clean:
        # Prefer a clean phase phrase ("pulling manifest", "verifying sha256
        # digest", …) over the raw stream, which repeats spinner frames and
        # ends mid-word. Fall back to the tail of the cleaned text.
        phases = _PHASE_RE.findall(clean)
        if phases:
            updates["detail"] = phases[-1]
        else:
            updates["detail"] = clean[-160:]
    if updates:
        task.update_progress(**updates)
        persist()


def _terminate(task: Task) -> None:
    """Terminate the underlying pull process belonging to a task."""
    proc = task.process
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass


def _run_pull(task: Task) -> None:
    """Run `ollama pull` in the background, streaming progress into task state."""
    exe = manage_models.find_ollama_exe()
    if not exe:
        task.update(state="failed", error="Ollama executable not found")
        persist()
        return
    task.update(state="running", detail=f"$ ollama pull {task.model}")
    persist()
    try:
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        proc = subprocess.Popen(
            [exe, "pull", task.model],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
    except OSError as exc:
        task.update(state="failed", error=str(exc))
        persist()
        return
    task.update(process=proc)
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            if STOPPING.is_set():
                break
            _parse_progress(line, task)
    except (OSError, ValueError):
        pass
    code = proc.wait()
    with task.lock:
        current = task.state
        finished_process = task.process is proc
    if current == "paused":
        return
    if current == "cancelled":
        return
    if STOPPING.is_set():
        task.update(state="paused", detail="Stopped because WorkBuddy exited")
        persist()
        return
    if finished_process:
        if code == 0:
            task.update(state="completed", progress=100.0, detail="Download complete")
        else:
            task.update(state="failed", error=f"ollama pull exited with code {code}")
        persist()


def _start_task(model: str) -> Task:
    task = Task(model)
    with TASKS_LOCK:
        TASKS[task.id] = task
    task.thread = threading.Thread(target=_run_pull, args=(task,), daemon=True,
                                   name=f"pull-{task.id}")
    task.thread.start()
    persist()
    return task


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------
def tool_models_list(args: dict[str, Any]) -> dict[str, Any]:
    rows = manage_models.parse_ollama_list()
    return {"models": rows, "models_dir": str(manage_models.effective_models_dir())}


def tool_models_catalog(args: dict[str, Any]) -> dict[str, Any]:
    models = manage_models.fetch_library_models(timeout=args.get("timeout") or 30)
    return {"models": models, "count": len(models)}


def tool_models_tags(args: dict[str, Any]) -> dict[str, Any]:
    model = str(args.get("model", "")).strip()
    if not model:
        return {"error": "model is required"}
    tags = manage_models.fetch_model_tags(model.split(":")[0],
                                          timeout=args.get("timeout") or 30)
    return {"model": model, "tags": tags, "count": len(tags)}


def tool_download_start(args: dict[str, Any]) -> dict[str, Any]:
    model = str(args.get("model", "")).strip()
    if not model:
        return {"error": "model is required"}
    with TASKS_LOCK:
        for task in TASKS.values():
            if task.model == model and task.state in ("queued", "running", "paused"):
                return {"error": "a task for this model already exists",
                        "task": task.snapshot()}
    task = _start_task(model)
    return {"task": task.snapshot(), "message": "download started"}


def tool_download_status(args: dict[str, Any]) -> dict[str, Any]:
    task_id = args.get("task_id")
    with TASKS_LOCK:
        if task_id:
            task = TASKS.get(str(task_id))
            return {"task": task.snapshot()} if task else {"error": "task not found"}
        return {"tasks": [t.snapshot() for t in TASKS.values()]}


def tool_download_pause(args: dict[str, Any]) -> dict[str, Any]:
    task_id = str(args.get("task_id", ""))
    with TASKS_LOCK:
        task = TASKS.get(task_id)
    if not task:
        return {"error": "task not found"}
    _terminate(task)
    task.update(state="paused", detail="Paused by user")
    persist()
    return {"task": task.snapshot()}


def tool_download_resume(args: dict[str, Any]) -> dict[str, Any]:
    task_id = str(args.get("task_id", ""))
    with TASKS_LOCK:
        old = TASKS.get(task_id)
        if not old:
            return {"error": "task not found"}
        if old.state not in ("paused", "failed", "cancelled"):
            return {"error": "only paused/failed/cancelled tasks can be resumed",
                    "task": old.snapshot()}
        model = old.model
        TASKS.pop(task_id, None)
    task = _start_task(model)
    return {"task": task.snapshot(), "message": "download resumed"}


def tool_download_cancel(args: dict[str, Any]) -> dict[str, Any]:
    task_id = str(args.get("task_id", ""))
    with TASKS_LOCK:
        task = TASKS.get(task_id)
    if not task:
        return {"error": "task not found"}
    _terminate(task)
    task.update(state="cancelled", detail="Cancelled by user")
    persist()
    return {"task": task.snapshot()}


def tool_storage_info(args: dict[str, Any]) -> dict[str, Any]:
    # 按卷标识纠正盘符漂移（读 trip：仅当卷锚点可用时重定位/告警）。
    # 与桌面应用共用同一套配置源 deck-config.json，避免两个入口显示不同盘符。
    reconcile: dict[str, Any] = {}
    try:
        import deck_core

        cfg = deck_core.load_config()
        configured = str(cfg.get("storage_dir") or "")
        volume_id = str(cfg.get("storage_volume_id") or "")
        if configured:
            reconcile = storage_volume.resolve_storage(configured, volume_id)
    except (OSError, ValueError, ImportError):
        reconcile = {}
    effective = (
        reconcile.get("path") if reconcile.get("status") in ("ok", "remapped")
        else None
    )
    return {
        "models_dir": str(effective) if effective else str(manage_models.effective_models_dir()),
        "ollama_models_env": os.environ.get("OLLAMA_MODELS", ""),
        "reconcile": reconcile,
    }


def tool_storage_set(args: dict[str, Any]) -> dict[str, Any]:
    """Persist a storage directory choice in a local config file.

    OLLAMA_MODELS is read by Ollama at process start, so the caller is told to
    restart Ollama for the change to take effect.  The server never edits the
    Ollama database on the user's behalf.
    """
    path = str(args.get("path", "")).strip()
    if not path:
        return {"error": "path is required"}
    expanded = os.path.expanduser(os.path.expandvars(path))
    target = Path(expanded)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"error": f"cannot create directory: {exc}"}
    config = STATE_FILE.parent / "config.json"
    try:
        config.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {}
        if config.exists():
            payload = json.loads(config.read_text(encoding="utf-8"))
        payload["OLLAMA_MODELS"] = str(target)
        config.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    except (OSError, ValueError) as exc:
        return {"error": f"cannot save configuration: {exc}"}
    return {
        "path": str(target),
        "config": str(config),
        "message": "saved; restart Ollama for OLLAMA_MODELS to take effect",
        "applied_to_current_process": False,
    }


TOOLS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "models_list": tool_models_list,
    "models_catalog": tool_models_catalog,
    "models_tags": tool_models_tags,
    "download_start": tool_download_start,
    "download_status": tool_download_status,
    "download_pause": tool_download_pause,
    "download_resume": tool_download_resume,
    "download_cancel": tool_download_cancel,
    "storage_info": tool_storage_info,
    "storage_set": tool_storage_set,
}


TOOL_DEFINITIONS = [
    {"name": "models_list", "description":
     "List installed Ollama models with size and manifest status, plus the effective models directory.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "models_catalog", "description":
     "List model families available in the official Ollama library.",
     "inputSchema": {"type": "object", "properties": {
         "timeout": {"type": "integer", "description": "request timeout in seconds"}}}},
    {"name": "models_tags", "description":
     "List published tags of one model family with sizes and publication ages.",
     "inputSchema": {"type": "object", "required": ["model"], "properties": {
         "model": {"type": "string"},
         "timeout": {"type": "integer"}}}},
    {"name": "download_start", "description":
     "Start a background model download. Returns a task id; use download_status to poll progress.",
     "inputSchema": {"type": "object", "required": ["model"], "properties": {
         "model": {"type": "string", "description": "exact Ollama tag, e.g. qwen3:8b"}}}},
    {"name": "download_status", "description":
     "Report state, progress percentage, speed, ETA and errors for one or all download tasks.",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string", "description": "optional; omit to list all tasks"}}}},
    {"name": "download_pause", "description": "Pause a running download task.",
     "inputSchema": {"type": "object", "required": ["task_id"], "properties": {
         "task_id": {"type": "string"}}}},
    {"name": "download_resume", "description": "Resume a paused, failed or cancelled download.",
     "inputSchema": {"type": "object", "required": ["task_id"], "properties": {
         "task_id": {"type": "string"}}}},
    {"name": "download_cancel", "description": "Cancel a download task and clear its state.",
     "inputSchema": {"type": "object", "required": ["task_id"], "properties": {
         "task_id": {"type": "string"}}}},
    {"name": "storage_info", "description":
     "Show the effective model storage directory and OLLAMA_MODELS environment value.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "storage_set", "description":
     "Save a model storage directory to local config. Restart Ollama to apply.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": {"type": "string"}}}},
]


# ---------------------------------------------------------------------------
# JSON-RPC loop
# ---------------------------------------------------------------------------
def send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }}
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        params = req.get("params") or {}
        name = params.get("name")
        arguments = params.get("arguments") or {}
        handler = TOOLS.get(str(name))
        if handler is None:
            return {"jsonrpc": "2.0", "id": req_id, "error": {
                "code": -32601, "message": f"unknown tool: {name}"}}
        try:
            result = handler(arguments)
            # MCP 规定文本内容项的字段名为 "text"（不是 "content"），
            # 写错会导致宿主把工具结果渲染成空白。
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text",
                             "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                "isError": bool(result.get("error")),
            }}
        except Exception as exc:  # surface errors to the UI instead of crashing
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text",
                             "text": json.dumps(
                                 {"error": f"{type(exc).__name__}: {exc}"},
                                 ensure_ascii=False)}],
                "isError": True,
            }}
    return {"jsonrpc": "2.0", "id": req_id, "error": {
        "code": -32601, "message": f"method not found: {method}"}}


def shutdown() -> None:
    """Stop every active download when the host closes stdin."""
    STOPPING.set()
    with TASKS_LOCK:
        tasks = list(TASKS.values())
    for task in tasks:
        if task.state in ("queued", "running", "paused"):
            _terminate(task)
            task.update(state="paused", detail="Stopped because WorkBuddy exited")
    persist()


def main() -> int:
    try:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(req, dict):
                continue
            response = handle(req)
            if response is not None:
                send(response)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
