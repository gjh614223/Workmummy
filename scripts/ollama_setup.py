#!/usr/bin/env python3
"""Ollama 检测与自动安装（Windows 优先，纯标准库）。

设计约束:
  * 所有子进程走 win_subprocess.run_hidden，绝不弹可见控制台窗口。
  * 安装逻辑直接复用 Ollama 官方脚本 `irm https://ollama.com/install.ps1 | iex`：
    该脚本会下载 OllamaSetup.exe、校验数字签名，再以
    /VERYSILENT /NORESTART /SUPPRESSMSGBOXES 静默安装。不自造下载器。
    来源: https://ollama.com/download （2026-12-19 核实）。
  * 检测复用 manage_models.find_ollama_exe()，覆盖「已装但没加 PATH」的场景。
  * 失败如实回报，不吞错误；成功与否以安装后 `ollama --version` 复核为准，
    不把「脚本退出码为 0」当作已安装的结论。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from win_subprocess import run_hidden

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import manage_models  # noqa: E402

# 官方一键安装命令；脚本内部完成下载、验签与静默安装。
OFFICIAL_INSTALL_COMMAND = "irm https://ollama.com/install.ps1 | iex"
# 官方安装包约 200MB，留足下载 + 静默安装时间。
DEFAULT_TIMEOUT = 900

Progress = Callable[[str], None]


def _noop(_message: str) -> None:
    return None


def find_exe() -> str | None:
    """定位 ollama 可执行文件（复用多路径探测，含未加入 PATH 的常见位置）。"""
    return manage_models.find_ollama_exe()


def version(exe: str | None = None) -> tuple[int, str]:
    """返回 (返回码, 版本文本)；未安装返回 (127, 提示)。"""
    target = exe or find_exe()
    if not target:
        return 127, "未找到 ollama 可执行文件"
    try:
        proc = run_hidden([target, "--version"], timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return 126, f"调用 ollama --version 失败: {exc}"
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode, out


def is_installed() -> tuple[bool, str]:
    """检测 Ollama 是否可用。返回 (是否可用, 说明)。"""
    exe = find_exe()
    if not exe:
        return False, "未检测到 Ollama"
    rc, out = version(exe)
    if rc != 0:
        return False, f"找到 {exe}，但 --version 失败：{out}"
    return True, f"{exe}（{out}）"


def _powershell() -> str | None:
    """定位 PowerShell（Windows 系统自带）。"""
    found = shutil.which("powershell")
    if found:
        return found
    windir = os.environ.get("WINDIR", "C:/Windows")
    for candidate in (
        Path(windir) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe",
        Path(windir) / "System32" / "powershell.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def install(
    *,
    timeout: int = DEFAULT_TIMEOUT,
    proxy: str | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """通过 Ollama 官方脚本安装。返回结构化结果，不抛异常。

    proxy 显式覆盖 HTTPS_PROXY/HTTP_PROXY；不传则继承当前进程环境
    （PowerShell/.NET 亦会自动使用系统代理设置）。
    """
    report = progress or _noop
    result: dict[str, Any] = {
        "ok": False, "method": "official-install.ps1", "notes": [],
    }

    if os.name != "nt":
        result["notes"].append("自动安装脚本仅支持 Windows；其它平台请按官方文档手动安装")
        return result

    # 已安装则直接返回成功，不重复下载。
    installed, detail = is_installed()
    if installed:
        result["ok"] = True
        result["detail"] = detail
        result["notes"].append(f"Ollama 已安装：{detail}")
        report("Ollama 已安装。")
        return result

    ps = _powershell()
    if not ps:
        result["notes"].append("未找到 powershell.exe，无法执行官方安装脚本")
        return result

    report("正在下载并安装 Ollama（约 200MB，请耐心等待）…")
    cmd = [
        ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-Command", OFFICIAL_INSTALL_COMMAND,
    ]
    env = os.environ.copy()
    if proxy:
        env["HTTPS_PROXY"] = proxy
        env["HTTP_PROXY"] = proxy
    try:
        proc = run_hidden(cmd, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        result["notes"].append(f"安装超时（超过 {timeout} 秒）")
        return result
    except (OSError, subprocess.SubprocessError) as exc:
        result["notes"].append(f"执行官方安装脚本失败: {exc}")
        return result

    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    if out:
        result["notes"].append(out[-2000:])
    if proc.returncode != 0:
        result["notes"].append(f"官方安装脚本退出码 {proc.returncode}")
        return result

    # 安装后复核：以实际可调用为准，不假设成功。
    installed, detail = is_installed()
    result["ok"] = installed
    result["detail"] = detail
    result["notes"].append(f"安装后复核：{detail}")
    report("Ollama 安装完成。" if installed else "安装脚本已结束，但复核未通过。")
    return result


def ensure(
    *,
    timeout: int = DEFAULT_TIMEOUT,
    proxy: str | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """检测 Ollama，未安装则自动安装。install() 内部已含检测，此处为语义别名。"""
    return install(timeout=timeout, proxy=proxy, progress=progress)
