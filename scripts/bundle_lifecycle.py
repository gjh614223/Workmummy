#!/usr/bin/env python3
"""workmummy 主窗口与 🐱 悬浮助手的生命周期捆绑。

目标：两者「同时启动、同时退出」，且崩溃时也能互相兜底退出。

机制（只用标准库，不碰 WorkBuddy 自身配置）：
  * 每个进程在 ~/.workbuddy/workmummy/ 下写自己的状态文件
    bundle-<role>.json = {"pid": int, "hb": <time.time()>}。
    role 只有两种：deck（主窗口）/ cat（悬浮助手）。
  * 启动时若对方状态文件缺失或不新鲜，则调用 spawn_peer 拉起对方。
  * 后台心跳线程每 interval*2 秒刷新自己的 hb。
  * 后台看门狗线程每 interval 秒检查对方：文件被删除（对方优雅退出）
    或 hb 过期（对方崩溃）→ 调用 on_peer_gone，由调用方在自己的
    Tk 主线程里执行真正的关闭。
  * 优雅退出调用 stop(role)：先置停止事件，再删除自己的状态文件。
  * 显式「退出系统」：request_quit_all() 写一个 bundle-quit.flag，
    两端看门狗下一次轮询（无需等心跳过期）即触发关闭，实现确定性同时退出。
    新进程 start() 时清理上次残留的 flag。

排障/测试：设置环境变量 WORKMUMMY_NO_BUNDLE=1 可整体关闭捆绑。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import paths  # noqa: E402

_ROOT: Path = paths.CAT_CONFIG.parent
_PEER = {"deck": "cat", "cat": "deck"}
_FRESH_MAX_AGE = 6.0   # hb 超过该秒数视为对方已崩溃
_GRACE = 6.0           # 启动后给对方足够的拉起时间，避免误判
_INTERVAL = 1.0        # 看门狗轮询间隔

_state: dict[str, Any] = {
    "stop": None,
    "threads": [],
}


def _path(role: str) -> Path:
    return _ROOT / f"bundle-{role}.json"


def _quit_flag() -> Path:
    return _ROOT / "bundle-quit.flag"


def _write(role: str, pid: int, hb: float) -> None:
    """原子写入自己的状态文件；目录缺失时创建。"""
    _ROOT.mkdir(parents=True, exist_ok=True)
    target = _path(role)
    tmp = target.with_suffix(".json.tmp")
    payload = json.dumps({"pid": int(pid), "hb": float(hb)})
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)


def _read(role: str) -> dict[str, Any] | None:
    try:
        data = json.loads(_path(role).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _pid_alive(pid: Any) -> bool:
    """判断 PID 是否仍存活；异常一律按「不存活」处理，避免误判为捆绑对象。"""
    try:
        pid = int(pid)
        if pid <= 0:
            return False
    except (TypeError, ValueError):
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel32.CloseHandle(handle)
            return code.value == 259  # STILL_ACTIVE
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def is_fresh(role: str, max_age: float = _FRESH_MAX_AGE) -> bool:
    """对方状态文件存在、心跳未过期且 PID 存活时为 True。"""
    data = _read(role)
    if not data:
        return False
    try:
        hb = float(data.get("hb", 0))
    except (TypeError, ValueError):
        return False
    if time.time() - hb > max_age:
        return False
    return _pid_alive(data.get("pid"))


def _heartbeat(role: str, pid: int, stop: threading.Event, interval: float) -> None:
    while not stop.wait(max(interval * 2, 0.4)):
        try:
            _write(role, pid, time.time())
        except OSError:
            pass


def request_quit_all() -> bool:
    """广播「退出系统」信号：两端看门狗下一次轮询即各自退出。

    文件写入带写入者 PID 与时间戳，便于排障；看门狗只关心文件是否存在。
    再次启动（start）时会自动清除残留 flag，避免刚启动就被误关。
    """
    if not enabled():
        return False
    try:
        _ROOT.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "ts": time.time()})
        tmp = _quit_flag().with_suffix(".flag.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, _quit_flag())
        return True
    except OSError:
        return False


def clear_quit_all() -> None:
    """清除退出信号（新会话启动时调用）。"""
    try:
        _quit_flag().unlink(missing_ok=True)
    except OSError:
        pass


def _quit_requested() -> bool:
    return _quit_flag().exists()


def _watchdog(peer: str, stop: threading.Event, on_peer_gone: Callable[[], None] | None,
              grace: float, interval: float) -> None:
    deadline = time.monotonic() + max(grace, 0.0)
    misses = 0
    while not stop.wait(max(interval, 0.05)):
        # 显式退出信号优先于心跳检测：无需等连续两次 miss，立即收尾。
        if _quit_requested():
            if on_peer_gone is not None:
                try:
                    on_peer_gone()
                except Exception:
                    pass
            return
        if time.monotonic() < deadline:
            continue
        if is_fresh(peer):
            misses = 0
            continue
        misses += 1
        if misses >= 2:  # 连续两次失败才判定，避免启动瞬间误杀
            if on_peer_gone is not None:
                try:
                    on_peer_gone()
                except Exception:
                    pass
            return


def enabled() -> bool:
    return os.environ.get("WORKMUMMY_NO_BUNDLE", "") not in ("1", "true", "yes")


def start(role: str, spawn_peer: Callable[[], None] | None = None,
          on_peer_gone: Callable[[], None] | None = None,
          *, grace: float = _GRACE, interval: float = _INTERVAL) -> bool:
    """注册自己、必要时拉起对方，并启动心跳/看门狗线程。

    spawn_peer / on_peer_gone 均由调用方提供：启动子进程、关闭各自 Tk 窗口。
    on_peer_gone 会在后台线程被调用，调用方必须转投到自己的主线程执行。
    """
    if role not in _PEER or not enabled():
        return False
    stop_current = _state.get("stop")
    if stop_current is not None and not stop_current.is_set():
        return True  # 本进程已启动过捆绑，避免重复注册

    # 新会话启动：清掉上一轮可能残留的退出信号，避免刚启动就被误关。
    clear_quit_all()

    peer = _PEER[role]
    pid = os.getpid()
    _write(role, pid, time.time())

    if not is_fresh(peer) and spawn_peer is not None:
        try:
            spawn_peer()
        except Exception:
            pass

    stop = threading.Event()
    _state["stop"] = stop
    _state["threads"] = [
        threading.Thread(target=_heartbeat, args=(role, pid, stop, interval),
                         daemon=True, name=f"bundle-hb-{role}"),
        threading.Thread(target=_watchdog,
                         args=(peer, stop, on_peer_gone, grace, interval),
                         daemon=True, name=f"bundle-wd-{role}"),
    ]
    for thread in _state["threads"]:
        thread.start()
    return True


def stop(role: str) -> None:
    """停止本进程的捆绑线程并删除自己的状态文件（对方看门狗会随之退出）。"""
    stop_event = _state.get("stop")
    if stop_event is not None:
        stop_event.set()
    for thread in _state.get("threads", []):
        if thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
    _state["stop"] = None
    _state["threads"] = []
    try:
        _path(role).unlink(missing_ok=True)
    except OSError:
        pass


def peer_status(role: str) -> dict[str, Any]:
    """供 UI/排障读取的对方状态快照。"""
    data = _read(_PEER.get(role, "")) or {}
    return {
        "peer": _PEER.get(role, ""),
        "pid": data.get("pid"),
        "fresh": is_fresh(_PEER.get(role, "")),
    }


if __name__ == "__main__":
    print("bundle_lifecycle: role=" + (sys.argv[1] if len(sys.argv) > 1 else "?")
          + " peer_status=" + str(peer_status(sys.argv[1] if len(sys.argv) > 1 else "deck")))
