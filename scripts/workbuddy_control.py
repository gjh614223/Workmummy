#!/usr/bin/env python3
"""WorkBuddy 优雅退出 / 重启控制层（可注入、可 Mock、禁止强杀）。

安全红线：
  * 先请用户保存工作并确认，再进入本模块；
  * 只向目标进程顶层窗口发送 WM_CLOSE（等价用户点 X），等待其自行退出；
  * 允许二次 WM_CLOSE 处理托盘残留；仍失败则提示用户手动退出；
  * 绝不对 WorkBuddy 使用任何强制结束进程的方式；
  * 验证环境可用 WORKMUMMY_NO_WB_CONTROL=1 强制切换为 Mock，绝不触碰真实进程。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import paths
from win_subprocess import run_hidden, spawn_detached

WM_CLOSE = 0x0010
DEFAULT_WAIT_TIMEOUT = 15
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ENV_WB_EXE = "WORKMUMMY_WORKBUDDY_EXE"
ENABLED_FLAG = "1"


@dataclass
class ProcessInfo:
    """一个 WorkBuddy 进程的定位信息。"""

    pid: int
    exe_path: str
    hwnds: list[int] = field(default_factory=list)


@dataclass
class CloseOutcome:
    """一次优雅关闭请求的结果。"""

    ok: bool
    sent_hwnds: list[int] = field(default_factory=list)
    message: str = ""


@dataclass
class LaunchOutcome:
    """一次启动请求的结果。"""

    ok: bool
    pid: int = 0
    message: str = ""


class ProcessController(Protocol):
    """进程控制协议；向导与端到端测试都面向此协议编程。"""

    def find_processes(self) -> list[ProcessInfo]:
        """定位运行中的 WorkBuddy 进程（只读）。"""
        raise NotImplementedError

    def request_close(self, proc: ProcessInfo) -> CloseOutcome:
        """向进程窗口投递 WM_CLOSE，等待应用自行退出。"""
        raise NotImplementedError

    def wait_exit(self, procs: list[ProcessInfo], timeout: int = DEFAULT_WAIT_TIMEOUT) -> bool:
        """等待给定进程全部自然退出。"""
        raise NotImplementedError

    def launch(self, exe_path: str) -> LaunchOutcome:
        """启动 WorkBuddy（脱离终端、无窗口）。"""
        raise NotImplementedError


class WindowsProcessController:
    """真实控制器：winreg 定位 + ctypes 窗口枚举 + WM_CLOSE。

    仅在 make_controller() 判定非 Mock 且非 dry_run 时构造；本类不会执行
    强制结束操作，超时一律回报失败交由界面提示用户。
    """

    def __init__(self, *, timeout: int = DEFAULT_WAIT_TIMEOUT) -> None:
        self.timeout = timeout
        self._user32: Any = None
        self._kernel32: Any = None
        self._psapi: Any = None
        self._enum_proc_type: Any = None

    def _load_api(self) -> bool:
        """惰性加载 Windows API；非 Windows / 加载失败时安全降级。"""
        if os.name != "nt":
            return False
        if self._user32 is not None:
            return True
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            enum_proc_type = ctypes.WINFUNCTYPE(
                wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
            )
            user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
            user32.EnumWindows.restype = wintypes.BOOL
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.IsWindowVisible.restype = wintypes.BOOL
            user32.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
            ]
            user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            user32.PostMessageW.argtypes = [
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
            ]
            user32.PostMessageW.restype = wintypes.BOOL
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
            ]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)
            ]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            psapi.EnumProcesses.argtypes = [
                ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD),
            ]
            psapi.EnumProcesses.restype = wintypes.BOOL
            self._ctypes = ctypes
            self._wintypes = wintypes
            self._user32 = user32
            self._kernel32 = kernel32
            self._psapi = psapi
            self._enum_proc_type = enum_proc_type
        except (OSError, AttributeError, ImportError):
            return False
        return True

    def find_workbuddy_exe(self) -> str | None:
        """按 安装记录 → 环境变量 → 注册表 → 常见路径 → 运行中进程 定位。"""
        candidates: list[str] = []
        override = os.environ.get(ENV_WB_EXE, "").strip()
        if override:
            candidates.append(override)
        try:
            if paths.RECORD_FILE.is_file():
                record = json.loads(paths.RECORD_FILE.read_text(encoding="utf-8"))
                if isinstance(record, dict):
                    recorded = record.get("workbuddy_exe")
                    if isinstance(recorded, str) and recorded:
                        candidates.append(recorded)
        except (OSError, ValueError):
            pass
        candidates.extend(self._registry_candidates())
        for base in (
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
            Path(os.environ.get("ProgramFiles", "")),
            Path(os.environ.get("ProgramFiles(x86)", "")),
        ):
            if not str(base):
                continue
            candidates.extend(
                str(base / rel)
                for rel in (
                    "WorkBuddy/WorkBuddy.exe",
                    "WorkBuddy/workbuddy.exe",
                )
            )
        candidates.extend(self._running_workbuddy_paths())
        seen: set[str] = set()
        for candidate in candidates:
            if not candidate:
                continue
            norm = os.path.normcase(str(candidate))
            if norm in seen or not Path(candidate).is_file():
                continue
            seen.add(norm)
            return str(candidate)
        return None

    def _registry_candidates(self) -> list[str]:
        """从卸载项读取安装位置 / 图标路径（只读注册表）。"""
        found: list[str] = []
        if os.name != "nt":
            return found
        try:
            import winreg
        except ImportError:
            return found
        root = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, root) as parent:
                    index = 0
                    while True:
                        try:
                            sub_name = winreg.EnumKey(parent, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg.OpenKey(parent, sub_name) as key:
                                display = winreg.QueryValueEx(key, "DisplayName")[0]
                                if "workbuddy" not in str(display).lower():
                                    continue
                                for name in ("InstallLocation", "DisplayIcon"):
                                    try:
                                        raw = str(winreg.QueryValueEx(key, name)[0])
                                    except OSError:
                                        continue
                                    if raw.lower().endswith(".exe"):
                                        found.append(raw.strip('"'))
                                    else:
                                        found.append(str(Path(raw) / "WorkBuddy.exe"))
                        except OSError:
                            continue
            except OSError:
                continue
        return found

    def _image_path(self, pid: int) -> str:
        """读取进程可执行文件绝对路径（只读）。"""
        if not self._load_api():
            return ""
        ctypes = self._ctypes
        wintypes = self._wintypes
        handle = self._kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return ""
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(32768)
            ok = self._kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            )
            return buffer.value if ok else ""
        finally:
            self._kernel32.CloseHandle(handle)

    def _running_workbuddy_paths(self) -> list[str]:
        """运行中进程的路径候选，避免注册表缺失时找不到入口。"""
        if not self._load_api():
            return []
        ctypes = self._ctypes
        wintypes = self._wintypes
        pids = (wintypes.DWORD * 4096)()
        needed = wintypes.DWORD()
        if not self._psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
            return []
        count = min(needed.value // ctypes.sizeof(wintypes.DWORD()), 4096)
        found: list[str] = []
        for pid in list(pids)[:count]:
            if not pid:
                continue
            path = self._image_path(int(pid))
            if path and "workbuddy" in Path(path).name.lower():
                found.append(path)
        return found

    def _enum_top_windows(self, pids: list[int]) -> list[int]:
        """收集属于目标 PID 的顶层可见窗口句柄。"""
        if not self._load_api() or not pids:
            return []
        ctypes = self._ctypes
        wintypes = self._wintypes
        wanted = {int(pid) for pid in pids}
        hwnds: list[int] = []

        def callback(hwnd: Any, _param: Any) -> bool:
            if not self._user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) in wanted:
                hwnds.append(int(hwnd))
            return True

        callback_type = self._enum_proc_type(callback)
        self._user32.EnumWindows(callback_type, 0)
        return hwnds

    def find_processes(self) -> list[ProcessInfo]:
        """定位运行中的 WorkBuddy 进程，附带各自窗口句柄。"""
        if not self._load_api():
            return []
        ctypes = self._ctypes
        wintypes = self._wintypes
        pids = (wintypes.DWORD * 4096)()
        needed = wintypes.DWORD()
        if not self._psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
            return []
        count = min(needed.value // ctypes.sizeof(wintypes.DWORD()), 4096)
        processes: list[ProcessInfo] = []
        for pid in list(pids)[:count]:
            if not pid:
                continue
            path = self._image_path(int(pid))
            if not path or "workbuddy" not in Path(path).name.lower():
                continue
            processes.append(
                ProcessInfo(
                    pid=int(pid),
                    exe_path=path,
                    hwnds=self._enum_top_windows([int(pid)]),
                )
            )
        return processes

    def _pid_alive(self, pid: int) -> bool:
        if not self._load_api():
            return False
        ctypes = self._ctypes
        wintypes = self._wintypes
        handle = self._kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            ok = self._kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            # STILL_ACTIVE(259) 以外的退出码表示进程已结束。
            return bool(ok and code.value == 259)
        finally:
            self._kernel32.CloseHandle(handle)

    def request_close(self, proc: ProcessInfo) -> CloseOutcome:
        """仅投递 WM_CLOSE，让应用走自己的正常退出流程。"""
        if not self._load_api():
            return CloseOutcome(False, [], "当前平台不支持窗口关闭请求")
        hwnds = list(proc.hwnds) or self._enum_top_windows([proc.pid])
        if not hwnds:
            if self._pid_alive(proc.pid):
                return CloseOutcome(False, [], "未找到可关闭的窗口，请手动退出 WorkBuddy")
            return CloseOutcome(True, [], "进程已退出，无需关闭")
        sent: list[int] = []
        for hwnd in hwnds:
            self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            sent.append(hwnd)
        return CloseOutcome(True, sent, f"已请求正常退出（{len(sent)} 个窗口）")

    def wait_exit(
        self, procs: list[ProcessInfo], timeout: int = DEFAULT_WAIT_TIMEOUT
    ) -> bool:
        """轮询等待进程自然退出；超时返回 False，绝不强制结束。"""
        if not procs:
            return True
        if not self._load_api():
            return False
        deadline = time.monotonic() + max(0, timeout)
        while True:
            if all(not self._pid_alive(proc.pid) for proc in procs):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.25)

    def launch(self, exe_path: str) -> LaunchOutcome:
        """按同一安装路径启动 WorkBuddy（脱离终端、无窗口）。"""
        path = Path(exe_path)
        if not path.is_file():
            return LaunchOutcome(False, 0, f"未找到 WorkBuddy.exe：{exe_path}，请手动启动")
        try:
            popen = spawn_detached([str(path)])
        except OSError as exc:
            return LaunchOutcome(False, 0, f"启动 WorkBuddy 失败：{exc}，请手动启动")
        return LaunchOutcome(True, int(getattr(popen, "pid", 0) or 0), "WorkBuddy 已重新启动")


class MockProcessController:
    """脚本化假控制器：记录全部调用，绝不触碰真实进程。

    script 示例::

        [{"find": [{"pid": 4242, "exe_path": "C:/mock/WorkBuddy.exe"}]},
         {"close": True}, {"wait": True}, {"launch": True}]
    """

    def __init__(self, script: list[dict[str, Any]] | None = None) -> None:
        self.script: list[dict[str, Any]] = list(script or [])
        self._calls: list[str] = []
        self._index = 0

    @property
    def calls(self) -> list[str]:
        """返回调用记录的副本，避免外部修改内部状态。"""
        return list(self._calls)

    def _step(self, key: str, default: Any) -> Any:
        if self._index >= len(self.script):
            return default
        step = self.script[self._index]
        self._index += 1
        return step.get(key, default)

    def find_workbuddy_exe(self) -> str | None:
        """返回脚本中的 exe 路径或安全假路径。"""
        self._calls.append("find_exe")
        raw = self._step("exe", "C:/mock/WorkBuddy.exe")
        return str(raw) if raw else None

    def find_processes(self) -> list[ProcessInfo]:
        """按脚本返回进程列表；默认一个假进程以覆盖完整流程。"""
        self._calls.append("find")
        raw = self._step(
            "find", [{"pid": 4242, "exe_path": "C:/mock/WorkBuddy.exe"}]
        )
        result: list[ProcessInfo] = []
        for item in raw or []:
            if isinstance(item, ProcessInfo):
                result.append(item)
            elif isinstance(item, dict):
                result.append(
                    ProcessInfo(
                        pid=int(item.get("pid", 4242)),
                        exe_path=str(item.get("exe_path", "C:/mock/WorkBuddy.exe")),
                        hwnds=list(item.get("hwnds", [])),
                    )
                )
        return result

    def request_close(self, proc: ProcessInfo) -> CloseOutcome:
        """按脚本返回关闭结果，并记录目标 PID。"""
        self._calls.append(f"close:{proc.pid}")
        raw = self._step("close", True)
        if isinstance(raw, CloseOutcome):
            return raw
        ok = bool(raw)
        return CloseOutcome(
            ok=ok,
            sent_hwnds=[12345] if ok else [],
            message="Mock 已请求正常退出" if ok else "Mock 关闭失败，请手动退出",
        )

    def wait_exit(self, procs: list[ProcessInfo], timeout: int = DEFAULT_WAIT_TIMEOUT) -> bool:
        """按脚本返回等待结果。"""
        self._calls.append(f"wait:{timeout}")
        return bool(self._step("wait", True))

    def launch(self, exe_path: str) -> LaunchOutcome:
        """按脚本返回启动结果，不启动任何真实进程。"""
        self._calls.append(f"launch:{exe_path}")
        raw = self._step("launch", True)
        if isinstance(raw, LaunchOutcome):
            return raw
        ok = bool(raw)
        return LaunchOutcome(ok, 4242 if ok else 0, "Mock 已启动" if ok else "Mock 启动失败")


def make_controller(dry_run: bool | None = None) -> ProcessController:
    """工厂：Mock 标志或 dry_run 为真时返回假控制器，否则真实控制器。"""
    if dry_run is None:
        dry_run = os.environ.get(paths.ENV_NO_WB_CONTROL) == ENABLED_FLAG
    if dry_run:
        return MockProcessController()
    return WindowsProcessController()


def _default_install_fn() -> tuple[int, str]:
    """默认安装动作：后台无窗口执行 installer.py install。"""
    installer_script = paths.SCRIPT_DIR / "installer.py"
    try:
        proc = run_hidden(
            [sys.executable, str(installer_script), "install"], timeout=300
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return paths.EXIT_FAIL, str(exc)
    out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, out.strip()


def _install_succeeded(rc: int, out: str) -> bool:
    """与 install_wizard.install_succeeded 一致的稳健判定。"""
    if rc != paths.EXIT_OK:
        return False
    try:
        data = json.loads(out)
        return bool(data.get("ok"))
    except (ValueError, TypeError):
        return '"ok":true' in out.replace(" ", "")


def _default_companion_fn() -> tuple[bool, str]:
    """默认悬浮猫启动动作：pythonw + spawn_detached。"""
    if not paths.CAT_SCRIPT.is_file():
        return False, "未找到 cat_companion.py，悬浮猫不可用。"
    python = paths.find_pythonw()
    if not python:
        return False, "未找到图形 Python 解释器，悬浮猫需手动启动。"
    try:
        spawn_detached([python, str(paths.CAT_SCRIPT)])
    except OSError as exc:
        return False, f"悬浮猫启动失败：{exc}"
    return True, "🐱 悬浮助手已自动浮现。"


def run_orchestrated_install(
    controller: ProcessController | None = None,
    *,
    reporter: Callable[[str, bool, str], None] | None = None,
    install_fn: Callable[[], tuple[int, str]] | None = None,
    companion_fn: Callable[[], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """编排 确认 → 优雅退出 → 安装 → 重启 → 悬浮猫。

    调用方必须已经完成「保存工作」确认；本函数不再弹出确认框。
    reporter 的 stage 只会取 paths.STAGES 中的值；所有错误如实回报。
    """
    ctrl = controller if controller is not None else make_controller()
    report = reporter if reporter is not None else (lambda _s, _ok, _m: None)
    do_install = install_fn if install_fn is not None else _default_install_fn
    do_companion = companion_fn if companion_fn is not None else _default_companion_fn

    stages: dict[str, dict[str, Any]] = {}

    def emit(stage: str, ok: bool, message: str, **extra: Any) -> None:
        stages[stage] = {"ok": bool(ok), "message": str(message), **extra}
        report(stage, bool(ok), str(message))

    emit(paths.STAGE_CONFIRM, True, "用户已确认保存工作并继续安装。")

    # 退出：只请求正常关闭；失败则停止编排，绝不强制结束进程。
    processes = ctrl.find_processes()
    if processes:
        close_ok = True
        close_messages: list[str] = []
        for proc in processes:
            outcome = ctrl.request_close(proc)
            close_ok = close_ok and outcome.ok
            close_messages.append(outcome.message or f"PID {proc.pid}")
        waited = ctrl.wait_exit(processes, timeout=DEFAULT_WAIT_TIMEOUT)
        if not waited:
            # 托盘残留：再发一次 WM_CLOSE 并等待，仍然不强杀。
            for proc in processes:
                outcome = ctrl.request_close(proc)
                close_ok = close_ok and outcome.ok
                close_messages.append(outcome.message or "二次关闭请求")
            waited = ctrl.wait_exit(processes, timeout=DEFAULT_WAIT_TIMEOUT)
        if not (close_ok and waited):
            message = "WorkBuddy 未能正常退出：" + "；".join(close_messages)
            message += "。请手动保存并退出 WorkBuddy 后重试（未安装、未强杀）。"
            emit(paths.STAGE_CLOSE_WB, False, message)
            return {
                "ok": False,
                "stages": stages,
                "message": message,
                "manual_launch": None,
            }
        emit(paths.STAGE_CLOSE_WB, True, "WorkBuddy 已正常退出（含托盘）。")
    else:
        emit(paths.STAGE_CLOSE_WB, True, "未发现运行中的 WorkBuddy，跳过退出步骤。")

    # 安装：失败则如实回报，不做隐式回滚或静默重试。
    rc, out = do_install()
    install_ok = _install_succeeded(rc, out)
    emit(
        paths.STAGE_INSTALL,
        install_ok,
        "安装完成。" if install_ok else f"安装失败（exit code {rc}）：{out[-1200:]}",
        returncode=rc,
        output=out,
    )
    if not install_ok:
        return {
            "ok": False,
            "stages": stages,
            "message": f"安装失败（exit code {rc}）。",
            "manual_launch": None,
        }

    # 重启：定位失败时给出手动入口，绝不猜测路径。
    find_exe = getattr(ctrl, "find_workbuddy_exe", None)
    exe_path = str(find_exe()) if callable(find_exe) else ""
    if exe_path:
        launch = ctrl.launch(exe_path)
        restart_ok = launch.ok
        emit(paths.STAGE_RESTART_WB, restart_ok, launch.message, exe_path=exe_path)
    else:
        restart_ok = False
        emit(
            paths.STAGE_RESTART_WB,
            False,
            "未能定位 WorkBuddy.exe，请手动启动 WorkBuddy 以加载技能与 MCP。",
            exe_path="",
        )

    # 悬浮猫：即使 WB 重启失败也尽力呈现，便于用户看到入口。
    cat_ok, cat_message = do_companion()
    emit(paths.STAGE_LAUNCH_CAT, cat_ok, cat_message)

    ok = bool(install_ok and cat_ok and restart_ok)
    message = "安装、重启与悬浮助手流程已完成。" if ok else (
        "安装已完成，但部分后续步骤需要手动处理；请查看步骤明细。"
    )
    return {
        "ok": ok,
        "stages": stages,
        "message": message,
        "manual_launch": None if restart_ok else (exe_path or None),
    }
