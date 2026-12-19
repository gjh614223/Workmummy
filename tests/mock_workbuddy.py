#!/usr/bin/env python3
"""独立测试桩：模拟 WorkBuddy 进程与安装/悬浮猫动作。

红线：本桩绝不启动、关闭、查询真实 WorkBuddy 进程；所有对外控制都通过
MockProcessController 完成，并强制 WORKMUMMY_NO_WB_CONTROL=1。
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import sys  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import paths  # noqa: E402
from workbuddy_control import MockProcessController, ProcessInfo  # noqa: E402

MOCK_EXE = "C:/mock/WorkBuddy.exe"
MOCK_PID = 4242


@contextmanager
def guarded_environment() -> Iterator[None]:
    """在测试期间强制 Mock 模式，退出后恢复原环境变量。"""
    old = os.environ.get(paths.ENV_NO_WB_CONTROL)
    os.environ[paths.ENV_NO_WB_CONTROL] = "1"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(paths.ENV_NO_WB_CONTROL, None)
        else:
            os.environ[paths.ENV_NO_WB_CONTROL] = old


class FakeWorkBuddy:
    """脚本化假 WorkBuddy：记录 install / companion 调用，不碰真实进程。"""

    def __init__(self, *, close_ok: bool = True, wait_ok: bool = True,
                 launch_ok: bool = True, install_ok: bool = True) -> None:
        self.close_ok = close_ok
        self.wait_ok = wait_ok
        self.launch_ok = launch_ok
        self.install_ok = install_ok
        self.install_calls = 0
        self.companion_calls = 0
        self.controller = MockProcessController([
            {"find": [{"pid": MOCK_PID, "exe_path": MOCK_EXE, "hwnds": [1001]}]},
            {"close": close_ok},
            {"wait": wait_ok},
            {"close": close_ok},
            {"wait": wait_ok},
            {"exe": MOCK_EXE},
            {"launch": launch_ok},
        ])

    def install(self) -> tuple[int, str]:
        self.install_calls += 1
        if self.install_ok:
            return 0, json.dumps({"ok": True, "version": "mock", "notes": []},
                                 ensure_ascii=False)
        return 1, "mock install failure"

    def companion(self) -> tuple[bool, str]:
        self.companion_calls += 1
        return True, "mock cat companion shown"

    def process(self) -> ProcessInfo:
        return ProcessInfo(pid=MOCK_PID, exe_path=MOCK_EXE, hwnds=[1001])


def assert_no_real_control(controller: Any) -> None:
    """断言当前控制对象为 Mock 且 Mock 标志已开启。"""
    assert os.environ.get(paths.ENV_NO_WB_CONTROL) == "1", "Mock 标志未开启"
    assert isinstance(controller, MockProcessController), "控制器不是 Mock"
