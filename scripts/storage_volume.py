#!/usr/bin/env python3
"""存储目录的「卷标识」解析：盘符变化时自动跟随，卷离线时保留原路径并告警。

背景（事实）：
  * Windows 给可移动盘 / 映射盘分配盘符，拔盘或重插后盘符可能改变
    （本机曾把模型放在 D:，D 盘被移除后变成 M:/N:）。
  * 因此配置里保存的绝对盘符路径（如 N:\\models）不可靠；应保存卷标识
    （\\?\\Volume{GUID}\\ 或 UNC 根），启动时按卷标识找回当前盘符。

设计约束：
  * 纯标准库；只做「读解析」，不写任何配置/环境变量/数据库。
  * 卷标识探测失败一律返回 None，由上层降级，绝不臆造盘符。
  * 非 Windows 平台无盘符概念，全部函数返回「无信息」，调用方按原路径处理。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_DRIVE_RE = re.compile(r"^([A-Za-z]:)[\\/]")
_UNC_RE = re.compile(r"^\\\\([^\\]+)\\([^\\]+)")

# Windows API 句柄按需初始化，导入本模块不需要 ctypes 平台特性。
_USER32 = None
_KERNEL32 = None
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL32.GetVolumeNameForVolumeMountPointW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD
    ]
    _KERNEL32.GetVolumeNameForVolumeMountPointW.restype = wintypes.BOOL
    _KERNEL32.GetVolumePathNamesForVolumeNameW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _KERNEL32.GetVolumePathNamesForVolumeNameW.restype = wintypes.BOOL


def _mount_point_of(path: str) -> str | None:
    """从路径提取可传给 GetVolumeNameForVolumeMountPointW 的挂载点。

    本地盘 → 'N:\\'；UNC → '\\\\server\\share\\'；其它 → None。
    """
    if not path:
        return None
    normalized = path.replace("/", "\\")
    drive = _DRIVE_RE.match(normalized)
    if drive:
        return drive.group(1) + "\\"
    unc = _UNC_RE.match(normalized)
    if unc:
        return f"\\\\{unc.group(1)}\\{unc.group(2)}\\"
    return None


def volume_id_of_path(path: str | os.PathLike[str]) -> str | None:
    """返回路径所在卷的稳定标识；识别失败返回 None。

    本地盘返回 \\\\?\\Volume{GUID}\\；网络共享返回 \\\\?\\UNC\\server\\share\\。
    """
    if os.name != "nt" or _KERNEL32 is None:
        return None
    import ctypes

    mount = _mount_point_of(os.fspath(path))
    if not mount:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        if _KERNEL32.GetVolumeNameForVolumeMountPointW(mount, buf, 1024):
            value = buf.value
            return value or None
        # UNC 挂载点部分系统不返回 GUID，改用规范 UNC 根作为稳定标识。
        if mount.startswith("\\\\"):
            return "\\\\?\\UNC" + mount[1:]
    except (OSError, ValueError):
        return None
    return None


def mount_points_of_volume(volume_id: str) -> list[str]:
    """返回该卷当前所有挂载点（盘符或 UNC 根）；未挂载/失效返回空列表。"""
    if os.name != "nt" or _KERNEL32 is None or not volume_id:
        return []
    import ctypes

    try:
        buf = ctypes.create_unicode_buffer(4096)
        needed = wintypes.DWORD(0)
        ok = _KERNEL32.GetVolumePathNamesForVolumeNameW(
            volume_id, buf, 4096, ctypes.byref(needed)
        )
        if not ok:
            return []
        # 返回值为多字符串（每个挂载点以 \0 结尾，末尾双 \0）。
        raw = buf.value
        return [part for part in raw.split("\x00") if part]
    except (OSError, ValueError):
        return []


def remap_path(stored_path: str, volume_id: str) -> tuple[str, str]:
    """按卷标识把旧路径重定位到当前挂载点。

    返回 (新路径, 状态)：
      status = 'ok'       原路径仍在且所在卷与锚点一致，无需改动
      status = 'remapped' 盘符已变（或盘符被别的卷占用），返回新路径
      status = 'offline'  卷未挂载，保留原路径
      status = 'unknown'  无卷标识 / 无法解析，保留原路径
    """
    if not stored_path:
        return stored_path, "unknown"
    if not volume_id:
        return stored_path, "unknown"

    mounts = mount_points_of_volume(volume_id)
    if not mounts:
        return stored_path, "offline"

    # 原路径存在还不够：必须确认它所在卷就是锚点卷。否则盘符被别的卷
    # 占用、且恰巧也有同名目录时，会被误判为「路径可用」。
    if Path(stored_path).exists():
        if volume_id_of_path(stored_path) == volume_id:
            return stored_path, "ok"

    # 优先选本地盘符挂载点，其次 UNC。
    mount = next((m for m in mounts if re.match(r"^[A-Za-z]:\\$", m)), mounts[0])
    new_root = mount.rstrip("\\")
    old_mount = _mount_point_of(stored_path)
    if not old_mount:
        return stored_path, "unknown"

    tail = stored_path.replace("/", "\\")[len(old_mount.rstrip("\\")):]
    new_path = new_root + tail
    return new_path, "remapped"


def remap_path_without_anchor(stored_path: str) -> tuple[str, str]:
    """无卷标识锚点时的降级判断（仅看路径是否存在，不臆造盘符）。"""
    if not stored_path:
        return stored_path, "unknown"
    if Path(stored_path).exists():
        return stored_path, "ok"
    return stored_path, "unknown"


def resolve_storage(stored_path: str, stored_volume_id: str) -> dict[str, Any]:
    """解析配置中的存储目录，返回统一结果（只读，不写盘）。

    返回字段：path / volume_id / status / message / remapped
    上层据此决定是否写回配置、环境变量与 Ollama 数据库。
    """
    result: dict[str, Any] = {
        "path": stored_path,
        "volume_id": stored_volume_id or "",
        "status": "unknown",
        "message": "",
        "remapped": False,
    }
    if not stored_path:
        result["message"] = "未配置存储目录"
        return result

    volume_id = stored_volume_id or volume_id_of_path(stored_path) or ""
    result["volume_id"] = volume_id

    if volume_id:
        new_path, status = remap_path(stored_path, volume_id)
    else:
        new_path, status = remap_path_without_anchor(stored_path)
    result["path"] = new_path
    result["status"] = status
    result["remapped"] = status == "remapped"

    if status == "ok":
        result["message"] = f"存储目录可用：{stored_path}"
    elif status == "remapped":
        result["message"] = (
            f"卷标识未变但盘符已改：{stored_path} → {new_path}"
        )
    elif status == "offline":
        result["message"] = (
            f"存储卷当前未挂载，保留上次路径 {stored_path}；"
            "磁盘接入后会自动恢复，未回退到 C 盘。"
        )
    else:
        result["message"] = (
            f"无法识别卷标识，保留上次路径 {stored_path}；未做自动改写。"
        )
    return result


__all__ = [
    "volume_id_of_path",
    "mount_points_of_volume",
    "remap_path",
    "remap_path_without_anchor",
    "resolve_storage",
]
