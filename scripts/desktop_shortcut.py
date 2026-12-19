#!/usr/bin/env python3
"""桌面应用图标与快捷方式（纯标准库，无第三方依赖）。

三件事：
  1. build_icon()      纯 Python 逐像素绘制多尺寸 .ico（32 位 BGRA + AND 掩码），
                       不依赖 Pillow，Windows 资源管理器与 Tk 均可直接使用。
  2. create_shortcut() 用 ctypes 调 COM（IShellLinkW + IPersistFile）写 .lnk；
                       COM 不可用时回退到 powershell WScript.Shell。
  3. install_desktop_entry() / uninstall_desktop_entry()
                       在桌面与开始菜单创建/删除带图标的快捷方式，支持双击启动。

设计约束：
  * 只写桌面/开始菜单目录内的 .lnk 与 .ico，不碰其它用户数据。
  * 任何失败都返回 (False, 原因)，由调用方决定是否阻断流程。
  * 生成的 .ico 为 32 位 BGRA，透明区域用 AND 掩码表达，兼容 Windows 10 资源管理器。
"""
from __future__ import annotations

import argparse
import ctypes
import os
import struct
import subprocess
import sys
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any

# 同目录 helper：解释器探测逻辑收敛在 paths，两处实现不得漂移。
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402

APP_NAME = "workmummy"
LINK_NAME = "workmummy.lnk"
ICON_NAME = "workmummy-deck.ico"

# 图标绘制参数（归一化坐标，0..1）。
_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

# ---------------------------------------------------------------------------
# 一、图标绘制
# ---------------------------------------------------------------------------


def _rounded_rect_inside(x: float, y: float, radius: float) -> bool:
    """归一化坐标下的圆角矩形判定（x/y 以左上为原点）。"""
    cx = min(max(x, radius), 1.0 - radius)
    cy = min(max(y, radius), 1.0 - radius)
    dx = x - cx
    dy = y - cy
    return dx * dx + dy * dy <= radius * radius


def _circle_inside(x: float, y: float, cx: float, cy: float, r: float) -> bool:
    dx = x - cx
    dy = y - cy
    return dx * dx + dy * dy <= r * r


def _triangle_inside(x: float, y: float, pts: tuple[tuple[float, float], ...]) -> bool:
    """同向叉积判定点是否在三角形内。"""

    def sign(p1: tuple[float, float], p2: tuple[float, float],
             p3: tuple[float, float]) -> float:
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1 = sign((x, y), pts[0], pts[1])
    d2 = sign((x, y), pts[1], pts[2])
    d3 = sign((x, y), pts[2], pts[0])
    has_neg = d1 < 0 or d2 < 0 or d3 < 0
    has_pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (has_neg and has_pos)


def _blend(dst: tuple[int, int, int, int], src: tuple[int, int, int, int],
           coverage: float) -> tuple[int, int, int, int]:
    """src 以 coverage 覆盖率叠加到 dst 上（premultiplied 近似足够）。"""
    if coverage <= 0:
        return dst
    a = src[3] / 255.0 * coverage
    if a <= 0:
        return dst
    out_r = int(round(src[0] * a + dst[0] * (1 - a)))
    out_g = int(round(src[1] * a + dst[1] * (1 - a)))
    out_b = int(round(src[2] * a + dst[2] * (1 - a)))
    out_a = int(round(255 * (a + dst[3] / 255.0 * (1 - a))))
    return (out_r, out_g, out_b, min(255, out_a))


def _draw_icon(size: int) -> bytes:
    """渲染单个尺寸的图标，返回 BGRA 像素（自上而下，每像素 4 字节）。"""
    ss = 4  # 每个像素 4x4 超采样，得到平滑边缘
    pixels: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (size * size)

    # 形状定义（归一化）
    ear_left = ((0.16, 0.44), (0.21, 0.07), (0.50, 0.31))
    ear_right = ((0.84, 0.44), (0.79, 0.07), (0.50, 0.31))
    head_cx, head_cy, head_r = 0.5, 0.58, 0.30
    eye_l = (0.385, 0.545, 0.042)
    eye_r = (0.615, 0.545, 0.042)
    nose = ((0.5, 0.60), (0.455, 0.655), (0.545, 0.655))

    for py in range(size):
        for px in range(size):
            acc_bg = 0
            acc_cream = 0
            acc_eye = 0
            acc_nose = 0
            acc_tint = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    fx = (px + (sx + 0.5) / ss) / size
                    fy = (py + (sy + 0.5) / ss) / size
                    if not _rounded_rect_inside(fx, fy, 0.22):
                        continue
                    acc_bg += 1
                    # 背景渐变：上浅下深
                    acc_tint += fy
                    in_ear = (_triangle_inside(fx, fy, ear_left)
                              or _triangle_inside(fx, fy, ear_right))
                    in_head = _circle_inside(fx, fy, head_cx, head_cy, head_r)
                    if in_ear or in_head:
                        acc_cream += 1
                    if _circle_inside(fx, fy, eye_l[0], eye_l[1], eye_l[2]) or \
                            _circle_inside(fx, fy, eye_r[0], eye_r[1], eye_r[2]):
                        acc_eye += 1
                    if _triangle_inside(fx, fy, nose):
                        acc_nose += 1
            total = ss * ss
            if acc_bg == 0:
                continue
            tint = acc_tint / acc_bg
            # 上 #FFC46B → 下 #E65100 的竖向渐变
            top = (255, 196, 107)
            bottom = (230, 81, 0)
            bg = (int(round(top[0] + (bottom[0] - top[0]) * tint)),
                  int(round(top[1] + (bottom[1] - top[1]) * tint)),
                  int(round(top[2] + (bottom[2] - top[2]) * tint)),
                  255)
            cream = (255, 248, 225, 255)
            eye = (62, 39, 35, 255)
            nose_c = (233, 30, 99, 255)
            color = bg
            color = _blend(color, cream, acc_cream / total)
            color = _blend(color, eye, acc_eye / total)
            color = _blend(color, nose_c, acc_nose / total)
            # 背景外的部分（圆角矩形之外）保持透明
            alpha_scale = acc_bg / total
            color = (color[0], color[1], color[2], int(round(color[3] * alpha_scale)))
            pixels[py * size + px] = color
    return _to_bgra(pixels)


def _to_bgra(pixels: list[tuple[int, int, int, int]]) -> bytes:
    out = bytearray()
    for r, g, b, a in pixels:
        out += bytes((b & 0xFF, g & 0xFF, r & 0xFF, a & 0xFF))
    return bytes(out)


def _ico_image(size: int, pixels_bgra: bytes) -> bytes:
    """把一张 BGRA 图封装成 ICO 里的 BMP 条目（含 AND 掩码）。"""
    mask_stride = ((size + 31) // 32) * 4
    mask = bytearray()
    for row in range(size - 1, -1, -1):  # BMP 行序自下而上
        bits = bytearray(mask_stride)
        for col in range(size):
            alpha = pixels_bgra[(row * size + col) * 4 + 3]
            if alpha < 128:
                bits[col // 8] |= 0x80 >> (col % 8)
        mask += bits
    header = struct.pack(
        "<IiiHHIIiiII",
        40,          # biSize
        size,        # biWidth
        size * 2,    # biHeight（XOR + AND）
        1,           # biPlanes
        32,          # biBitCount
        0,           # biCompression = BI_RGB
        len(pixels_bgra) + len(mask),
        0, 0, 0, 0,
    )
    body = bytearray()
    for row in range(size - 1, -1, -1):  # 自下而上
        body += pixels_bgra[row * size * 4:(row + 1) * size * 4]
    return bytes(header + body + mask)


def build_icon(path: str | os.PathLike[str]) -> tuple[bool, str]:
    """生成多尺寸 .ico 文件；返回 (是否成功, 说明)。"""
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建目录 {target.parent}：{exc}"
    entries: list[bytes] = []
    count = len(_ICON_SIZES)
    offset = 6 + 16 * count
    directory = bytearray(struct.pack("<HHH", 0, 1, count))
    blobs: list[bytes] = []
    for size in _ICON_SIZES:
        try:
            pixels = _draw_icon(size)
        except Exception as exc:  # 绘制失败不能影响其他尺寸
            return False, f"绘制 {size}px 图标失败：{exc}"
        blob = _ico_image(size, pixels)
        blobs.append(blob)
        directory += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0, 0, 1, 32,
            len(blob), offset,
        )
        offset += len(blob)
    try:
        target.write_bytes(bytes(directory) + b"".join(blobs))
    except OSError as exc:
        return False, f"写入图标失败：{exc}"
    return True, f"已生成图标：{target}（{count} 个尺寸）"


# ---------------------------------------------------------------------------
# 二、快捷方式（.lnk）
# ---------------------------------------------------------------------------

_CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
_IID_SHELL_LINK_W = "{000214F9-0000-0000-C000-000000000046}"
_IID_PERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"


def _create_shortcut_com(link: Path, target: Path, args: str, icon: Path | None,
                         description: str, workdir: Path | None) -> tuple[bool, str]:
    """通过 COM（IShellLinkW）写 .lnk。失败返回 (False, 原因)。"""
    try:
        ole32 = ctypes.OleDLL("ole32")
    except OSError as exc:
        return False, f"无法加载 ole32：{exc}"

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def to_guid(text: str) -> GUID:
        """字符串 GUID → GUID 结构体（Data4 = clock_seq(2) + node(6)）。"""
        u = uuid.UUID(text)
        data4 = bytes((u.clock_seq_hi_variant, u.clock_seq_low)) + u.node.to_bytes(8, "big")[:6]
        return GUID(u.time_low, u.time_mid, u.time_hi_version,
                    (ctypes.c_ubyte * 8)(*data4))

    ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    link_ptr = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(to_guid(_CLSID_SHELL_LINK)), None, 1,
            ctypes.byref(to_guid(_IID_SHELL_LINK_W)),
            ctypes.byref(link_ptr),
        )
        if hr != 0 or not link_ptr:
            return False, f"CoCreateInstance 失败 hr=0x{hr & 0xFFFFFFFF:08X}"

        vtbl = ctypes.cast(link_ptr, ctypes.POINTER(ctypes.c_void_p)).contents
        # IShellLinkW 方法顺序（跳过 QueryInterface/AddRef/Release）
        set_path = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[20])
        set_description = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[7])
        set_workdir = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[9])
        set_args = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[11])
        set_icon = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int)(vtbl[17])
        query = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p))(vtbl[0])

        set_path(link_ptr, str(target))
        set_description(link_ptr, description)
        set_workdir(link_ptr, str(workdir or target.parent))
        set_args(link_ptr, args or "")
        if icon is not None:
            set_icon(link_ptr, str(icon), 0)

        persist_ptr = ctypes.c_void_p()
        query(link_ptr, ctypes.byref(to_guid(_IID_PERSIST_FILE)),
              ctypes.byref(persist_ptr))
        if not persist_ptr:
            return False, "未取得 IPersistFile 接口"
        pvtbl = ctypes.cast(persist_ptr, ctypes.POINTER(ctypes.c_void_p)).contents
        save = ctypes.WINFUNCTYPE(
            wintypes.HRESULT, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.BOOL)(pvtbl[6])
        hr = save(persist_ptr, str(link), True)
        ole32.CoUninitialize()
        if hr != 0:
            return False, f"保存快捷方式失败 hr=0x{hr & 0xFFFFFFFF:08X}"
        return True, "已通过 COM 创建快捷方式"
    except Exception as exc:  # COM 在非常规环境下可能抛出任意异常
        try:
            ole32.CoUninitialize()
        except Exception:
            pass
        return False, f"COM 创建快捷方式失败：{exc}"


def _create_shortcut_powershell(link: Path, target: Path, args: str,
                                 icon: Path | None, description: str,
                                 workdir: Path | None) -> tuple[bool, str]:
    """回退方案：PowerShell + WScript.Shell。"""
    def q(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut({q(link)}); "
        f"$s.TargetPath = {q(target)}; "
        f"$s.Arguments = {q(args or '')}; "
        f"$s.WorkingDirectory = {q(workdir or target.parent)}; "
        f"$s.Description = {q(description)}; "
        + (f"$s.IconLocation = {q(icon)}; " if icon else "")
        + "$s.Save()"
    )
    try:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            capture_output=True, text=True, timeout=30, creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"PowerShell 创建快捷方式失败：{exc}"
    if proc.returncode != 0:
        return False, (proc.stderr or "PowerShell 返回非 0").strip()[:200]
    return True, "已通过 PowerShell 创建快捷方式"


def create_shortcut(link: str | os.PathLike[str], target: str | os.PathLike[str],
                    args: str = "", icon: str | os.PathLike[str] | None = None,
                    description: str = "", workdir: str | os.PathLike[str] | None = None,
                    prefer_powershell: bool = True) -> tuple[bool, str]:
    """创建 .lnk 快捷方式。

    默认先用 PowerShell + WScript.Shell（Windows 自带、行为稳定）；
    失败再回退 ctypes COM（IShellLinkW）。两者都失败时返回错误原因。
    """
    link_path = Path(link)
    target_path = Path(target)
    icon_path = Path(icon) if icon else None
    work = Path(workdir) if workdir else target_path.parent
    if not target_path.exists():
        return False, f"目标不存在：{target_path}"
    try:
        link_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建快捷方式目录：{exc}"

    order = (["powershell", "com"] if prefer_powershell else ["com", "powershell"])
    errors: list[str] = []
    for method in order:
        if method == "com":
            ok, message = _create_shortcut_com(link_path, target_path, args,
                                                icon_path, description, work)
        else:
            ok, message = _create_shortcut_powershell(link_path, target_path, args,
                                                       icon_path, description, work)
        if ok and link_path.exists():
            return True, message
        errors.append(f"{method}: {message}")
    return False, "；".join(errors)


# ---------------------------------------------------------------------------
# 三、桌面与开始菜单入口
# ---------------------------------------------------------------------------


def desktop_dir() -> Path:
    return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def icon_dir(skill_root: str | os.PathLike[str]) -> Path:
    return Path(skill_root) / "assets"


def link_targets(skill_root: str | os.PathLike[str]) -> list[Path]:
    base = Path(skill_root)
    return [
        desktop_dir() / LINK_NAME,
        start_menu_dir() / LINK_NAME,
    ]


def install_desktop_entry(skill_root: str | os.PathLike[str],
                          pythonw: str | None = None,
                          script: str | os.PathLike[str] | None = None,
                          prefer_powershell: bool = False) -> dict[str, Any]:
    """创建桌面与开始菜单快捷方式（带图标），供双击启动。"""
    base = Path(skill_root)
    script_path = Path(script) if script else base / "scripts" / "model_deck.py"
    icon_path = icon_dir(base) / ICON_NAME
    notes: list[str] = []

    ok, message = build_icon(icon_path)
    notes.append(message)
    if not ok:
        icon_path = None  # type: ignore[assignment]
    else:
        icon_path = Path(icon_path)

    exe = pythonw or _find_pythonw()
    if not exe:
        return {"ok": False, "message": "未找到 pythonw.exe，无法创建桌面快捷方式",
                "notes": notes}
    if not Path(exe).exists():
        return {"ok": False, "message": f"pythonw 不存在：{exe}", "notes": notes}

    created: list[str] = []
    for link in link_targets(base):
        ok, message = create_shortcut(
            link, exe, args=f'"{script_path}"', icon=icon_path,
            description=f"{APP_NAME} · 本地模型查看、布置、配置与下载",
            workdir=str(base), prefer_powershell=prefer_powershell,
        )
        notes.append(f"{link.name}: {message}")
        if ok:
            created.append(str(link))
    return {
        "ok": bool(created),
        "message": f"已创建桌面快捷方式 {len(created)} 个" if created
                   else "桌面快捷方式创建失败",
        "links": created,
        "icon": str(icon_path) if icon_path else "",
        "notes": notes,
    }


def uninstall_desktop_entry(skill_root: str | os.PathLike[str]) -> dict[str, Any]:
    """删除桌面与开始菜单快捷方式。"""
    notes: list[str] = []
    removed: list[str] = []
    for link in link_targets(skill_root):
        try:
            if link.exists():
                link.unlink()
                removed.append(str(link))
                notes.append(f"已删除 {link}")
            else:
                notes.append(f"{link} 不存在，跳过")
        except OSError as exc:
            notes.append(f"删除 {link} 失败：{exc}")
    return {"ok": True, "message": f"已移除 {len(removed)} 个快捷方式",
            "removed": removed, "notes": notes}


def _pythonw_candidates() -> list[Path]:
    """列出可能的图形解释器（pythonw.exe）候选。"""
    return paths.pythonw_candidates()


def _has_tkinter(pythonw: Path) -> bool:
    """探测解释器是否带 tkinter。"""
    return paths.has_tkinter(pythonw)


def _find_pythonw(require_tkinter: bool = True) -> str | None:
    """找一个可用的 pythonw.exe（图形解释器，无黑窗）。

    require_tkinter=True 时只接受能 import tkinter 的解释器——桌面应用是
    Tk 界面，用错解释器会直接启动失败。实现收敛在 paths，避免两套逻辑漂移。
    """
    return paths.find_pythonw(require_tkinter=require_tkinter)


def main() -> int:
    parser = argparse.ArgumentParser(description="桌面应用图标与快捷方式工具")
    parser.add_argument("--skill-root", default=str(Path(__file__).resolve().parent.parent),
                        help="workmummy 技能根目录")
    parser.add_argument("--install", action="store_true", help="创建桌面/开始菜单快捷方式")
    parser.add_argument("--uninstall", action="store_true", help="删除桌面/开始菜单快捷方式")
    parser.add_argument("--icon-only", action="store_true", help="只生成图标")
    parser.add_argument("--powershell", action="store_true",
                        help="优先使用 PowerShell 创建快捷方式")
    args = parser.parse_args()

    root = Path(args.skill_root)
    if args.icon_only:
        ok, message = build_icon(icon_dir(root) / ICON_NAME)
        print(message)
        return 0 if ok else 1
    if args.uninstall:
        result = uninstall_desktop_entry(root)
        print(result["message"])
        for note in result["notes"]:
            print("  -", note)
        return 0
    if args.install:
        result = install_desktop_entry(root, prefer_powershell=args.powershell)
        print(result["message"])
        for note in result["notes"]:
            print("  -", note)
        return 0 if result["ok"] else 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
