#!/usr/bin/env python3
"""统一后台无窗口子进程 helper（workmummy 侧）。

所有 exe/dos/子进程调用都走这里，保证：
  * 同步短命令：CREATE_NO_WINDOW + STARTUPINFO(SW_HIDE) + capture_output，
    失败保留 returncode / stderr，绝不吞掉错误；
  * 长驻进程：DETACHED_PROCESS | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP，
    stdout/stderr 默认 DEVNULL；
  * 自启 VBS：由 silent_vbs() 统一生成，保持既有静默语义。

安全约束：本模块只负责启动子进程，不感知 WorkBuddy 进程控制；
WorkBuddy 的优雅退出由 workbuddy_control.py 负责，禁止强杀。
"""
from __future__ import annotations

import os
import subprocess
from typing import Any

# Windows 进程创建标志（数值固定，跨平台导入无副作用）。
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0


def hidden_startupinfo() -> Any:
    """返回隐藏窗口的 STARTUPINFO；非 Windows 返回 None。"""
    if os.name != "nt":
        return None
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= STARTF_USESHOWWINDOW
    startup.wShowWindow = SW_HIDE
    return startup


def build_creationflags(*, detached: bool, new_group: bool) -> int:
    """组合进程创建标志；非 Windows 返回 0。"""
    if os.name != "nt":
        return 0
    flags = CREATE_NO_WINDOW
    if detached:
        flags |= DETACHED_PROCESS
    if new_group:
        flags |= CREATE_NEW_PROCESS_GROUP
    return flags


def run_hidden(
    cmd: list[str],
    *,
    timeout: int | None = None,
    input: str | None = None,
    check: bool = False,
    env: dict[str, str] | None = None,
) -> "subprocess.CompletedProcess[str]":
    """同步执行短命令并捕获输出，全程不弹可见控制台窗口。

    Args:
        cmd: 可执行程序与参数列表。
        timeout: 超时秒数；None 表示不限制。
        input: 传给子进程 stdin 的文本。
        check: True 时由 subprocess 抛出 CalledProcessError（保留原始信息）。
        env: 可选环境变量字典；None 表示继承当前进程环境。

    Returns:
        CompletedProcess，returncode/stdout/stderr 原样保留。
    """
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = build_creationflags(detached=False, new_group=False)
        kwargs["startupinfo"] = hidden_startupinfo()
    if timeout is not None:
        kwargs["timeout"] = timeout
    if env is not None:
        kwargs["env"] = env
    if input is not None:
        kwargs["input"] = input
    if check:
        kwargs["check"] = True
    # 不包 try/except：超时与 OSError 由调用方如实处理，错误不能被吞。
    return subprocess.run(cmd, **kwargs)


def spawn_detached(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    log_path: str | None = None,
) -> "subprocess.Popen[str]":
    """启动脱离终端的后台长驻进程（悬浮猫/GUI/MCP 等）。"""
    log_handle = None
    kwargs: dict[str, Any] = {
        "close_fds": True,
        "env": env,
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
    }
    if log_path:
        log_handle = open(log_path, "a", encoding="utf-8")
        kwargs["stdout"] = log_handle
        kwargs["stderr"] = subprocess.STDOUT
    else:
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    if os.name == "nt":
        kwargs["creationflags"] = build_creationflags(detached=True, new_group=True)
        kwargs["startupinfo"] = hidden_startupinfo()
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kwargs)
    finally:
        # 子进程已持有句柄副本，父进程可以立即关闭。
        if log_handle is not None:
            log_handle.close()


def silent_vbs(python_exe: str, script: str, *args: str) -> str:
    '''生成静默启动脚本；无额外参数时保持既有两行 VBS 内容不变。

    既有内容（必须逐字保持）::

        Set ws = CreateObject("Wscript.Shell")
        ws.Run """{py}"" ""{script}""", 0, False
    '''
    tokens = [str(python_exe), str(script), *(str(a) for a in args)]
    # 命令行形如 "py" "script"；整串再按 VBScript 规则把每个引号写成两个。
    command = " ".join('"' + token.replace('"', '""') + '"' for token in tokens)
    quoted = '"' + command.replace('"', '""') + '"'
    return (
        'Set ws = CreateObject("Wscript.Shell")\n'
        f"ws.Run {quoted}, 0, False\n"
    )
