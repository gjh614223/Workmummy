#!/usr/bin/env python3
"""Cross-platform hardware detector for local LLM sizing.

Uses only the Python standard library. Every probe degrades to an explicit
"unknown" marker instead of guessing. No data leaves the machine.

Usage:
    python detect_hardware.py                 # human readable summary
    python detect_hardware.py --json          # JSON to stdout
    python detect_hardware.py --json -o hw.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from typing import Any

UNKNOWN = "unknown"


def _run(cmd: list[str] | str, timeout: int = 12) -> str:
    """Run a command safely; return stdout or empty string on any failure.

    Windows 下的 PowerShell/CIM 探测一律隐藏窗口，避免点击「重新检测硬件」
    或打开应用时闪出 PowerShell 控制台。
    """
    shell = isinstance(cmd, str)
    kwargs: dict[str, Any] = {
        "shell": shell,
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = startup
    try:
        proc = subprocess.run(cmd, **kwargs)
        return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _first_int(text: str) -> int | None:
    match = re.search(r"\d+", text or "")
    return int(match.group()) if match else None


def _gb(字节数: int | None) -> float | None:
    if 字节数 is None or 字节数 <= 0:
        return None
    return round(字节数 / (1024 ** 3), 1)


def _windows_total_ram() -> int | None:
    out = _run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"]
    )
    value = _first_int(out)
    return value if value else None


def _windows_cpu() -> str:
    out = _run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"]
    )
    return out or UNKNOWN


def _windows_gpus() -> list[dict[str, Any]]:
    out = _run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_VideoController | "
         "ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)\" }"]
    )
    gpus: list[dict[str, Any]] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 1)
        name = parts[0].strip() or UNKNOWN
        raw = parts[1].strip() if len(parts) > 1 else ""
        vram = _gb(_first_int(raw))
        # AdapterRAM is a 32-bit field and often reports 4 GB for larger cards.
        # Mark such values as unreliable rather than presenting them as fact.
        if vram is not None and vram >= 4.0:
            vram_note = "AdapterRAM may be capped at 4 GiB; verify with vendor tools"
        else:
            vram_note = "from Win32_VideoController.AdapterRAM"
        gpus.append({"name": name, "vram_gb": vram, "note": vram_note})
    return gpus


def _linux_total_ram() -> int | None:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    kb = _first_int(line)
                    return kb * 1024 if kb else None
    except OSError:
        pass
    return None


def _linux_cpu() -> str:
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return UNKNOWN


def _linux_gpus() -> list[dict[str, Any]]:
    gpus: list[dict[str, Any]] = []
    out = _run("lspci 2>/dev/null | grep -i -E 'vga|3d|display' || true", 10)
    for line in out.splitlines():
        name = line.split(":", 1)[-1].strip() if ":" in line else line.strip()
        if name:
            gpus.append({"name": name, "vram_gb": None, "note": "from lspci; VRAM not reported"})
    return gpus


def _mac_total_ram() -> int | None:
    out = _run(["sysctl", "-n", "hw.memsize"])
    value = _first_int(out)
    return value if value else None


def _mac_cpu() -> str:
    out = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    return out or UNKNOWN


def _mac_gpus() -> list[dict[str, Any]]:
    out = _run(["system_profiler", "SPDisplaysDataType"], timeout=25)
    gpus: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("Chipset:") or stripped.startswith("Vendor:"):
            if current and current.get("name", UNKNOWN) != UNKNOWN:
                gpus.append(current)
            current = {"name": stripped.split(":", 1)[1].strip(),
                       "vram_gb": None,
                       "note": "Apple silicon unified memory; VRAM = shared system memory"}
        elif stripped.startswith("VRAM") and current is not None:
            number = re.search(r"[\d.]+\s*GB", stripped)
            if number:
                try:
                    current["vram_gb"] = float(number.group().split()[0])
                except ValueError:
                    pass
    if current and current.get("name", UNKNOWN) != UNKNOWN:
        gpus.append(current)
    return gpus


def _nvidia_vram() -> list[dict[str, Any]]:
    """Prefer nvidia-smi which reports VRAM reliably when available."""
    if not shutil.which("nvidia-smi"):
        return []
    out = _run(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
        timeout=10,
    )
    result: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            name = parts[0]
            mb = _first_int(parts[1])
            result.append({
                "name": name,
                "vram_gb": round(mb / 1024, 1) if mb else None,
                "note": "from nvidia-smi",
            })
    return result


def _disk_free_gb() -> float | None:
    try:
        usage = shutil.disk_usage(os.path.expanduser("~"))
        return _gb(usage.free)
    except OSError:
        return None


def _ollama_installed() -> bool:
    if shutil.which("ollama"):
        return True
    candidates = [
        os.path.expanduser("~/.ollama"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama"),
    ]
    return any(os.path.exists(path) for path in candidates if path)


def detect() -> dict[str, Any]:
    system = platform.system()
    total_bytes: int | None = None
    cpu = UNKNOWN
    gpus: list[dict[str, Any]] = []

    if system == "Windows":
        total_bytes = _windows_total_ram()
        cpu = _windows_cpu()
        gpus = _windows_gpus()
    elif system == "Darwin":
        total_bytes = _mac_total_ram()
        cpu = _mac_cpu()
        gpus = _mac_gpus()
    else:
        total_bytes = _linux_total_ram()
        cpu = _linux_cpu()
        gpus = _linux_gpus()

    nvidia = _nvidia_vram()
    if nvidia:
        # nvidia-smi is authoritative; merge by replacing generic entries.
        gpus = nvidia + [g for g in gpus if "nvidia" not in g.get("name", "").lower()]

    is_apple_silicon = system == "Darwin" and platform.machine() == "arm64"
    effective_vram = max(
        [g["vram_gb"] for g in gpus if g.get("vram_gb")], default=None
    )

    return {
        "os": system,
        "os_release": platform.release(),
        "arch": platform.machine(),
        "cpu": cpu,
        "ram_gb": _gb(total_bytes),
        "gpus": gpus,
        # vram_gb 是供下游脚本直接消费的稳定键；与 max_reported_vram_gb 同源。
        "vram_gb": effective_vram,
        "max_reported_vram_gb": effective_vram,
        "apple_silicon_unified_memory": is_apple_silicon,
        "disk_free_gb": _disk_free_gb(),
        "ollama_installed": _ollama_installed(),
        "probes": {
            "ram": "ok" if total_bytes else "unknown",
            "cpu": "ok" if cpu != UNKNOWN else "unknown",
            "gpu": "ok" if gpus else "unknown",
        },
    }


def summarize(data: dict[str, Any]) -> str:
    lines = ["=== 本地硬件检测摘要 ==="]
    lines.append(f"操作系统    : {data['os']} {data['os_release']} ({data['arch']})")
    lines.append(f"CPU         : {data['cpu']}")
    ram = data["ram_gb"]
    lines.append(f"内存        : {ram if ram is not None else UNKNOWN} GB"
                 + ("" if ram is not None else "  [探测失败，请手工确认]"))
    if data["apple_silicon_unified_memory"]:
        lines.append("GPU         : Apple Silicon 统一内存"
                     f"（显存可用量约等于系统内存的 60%–75%，见参考文档）")
    elif data["gpus"]:
        for gpu in data["gpus"]:
            vram = gpu.get("vram_gb")
            lines.append(f"GPU         : {gpu['name']} | 显存 "
                         f"{vram if vram is not None else UNKNOWN} GB"
                         + (f"  [{gpu.get('note')}]" if gpu.get("note") else ""))
    else:
        lines.append("GPU         : 未探测到独立显卡 [探测失败或确无独显，请确认]")
    disk = data["disk_free_gb"]
    lines.append(f"可用磁盘    : {disk if disk is not None else UNKNOWN} GB")
    lines.append(f"Ollama      : {'已安装' if data['ollama_installed'] else '未检测到'}")
    lines.append("提示        : 显存数值来自不同接口，可能不准确；"
                 "NVIDIA 以 nvidia-smi 为准，Windows 内置字段可能封顶 4 GiB。")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Detect hardware for local LLM sizing.")
    parser.add_argument("--json", action="store_true", help="emit JSON to stdout")
    parser.add_argument("-o", "--output", help="write JSON to this file")
    args = parser.parse_args()

    data = detect()
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        print(f"已写入 {args.output}", file=sys.stderr)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(summarize(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
