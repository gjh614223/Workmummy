#!/usr/bin/env python3
"""桌面图标与快捷方式隔离测试：只写临时目录，不动真实桌面。

性能约定：build_icon() 单次约 10s（256px 逐像素 4x4 超采样），
因此模块内共享同一份图标文件，避免每个用例重复生成。
"""
from __future__ import annotations

import atexit
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import desktop_shortcut as ds  # noqa: E402

_SHARED_ICON: Path | None = None
_SHARED_ICON_DIR: Path | None = None


def _shared_icon() -> Path:
    """全模块共用一份图标（只生成一次）。"""
    global _SHARED_ICON, _SHARED_ICON_DIR
    if _SHARED_ICON is None:
        _SHARED_ICON_DIR = Path(tempfile.mkdtemp(prefix="deck_icon_shared_"))
        path = _SHARED_ICON_DIR / ds.ICON_NAME
        ok, message = ds.build_icon(path)
        if not ok:
            raise RuntimeError(f"共享图标生成失败：{message}")
        _SHARED_ICON = path
    return _SHARED_ICON


@atexit.register
def _cleanup_shared_icon() -> None:
    if _SHARED_ICON_DIR is not None:
        shutil.rmtree(_SHARED_ICON_DIR, ignore_errors=True)


def _clean_tmp(path: Path) -> None:
    """递归清理临时目录（install_desktop_entry 会生成 assets/ 子目录）。"""
    shutil.rmtree(path, ignore_errors=True)


class IconTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="deck_icon_"))

    def tearDown(self) -> None:
        _clean_tmp(self.tmp)

    def test_build_icon_creates_valid_ico(self) -> None:
        path = self.tmp / "icon.ico"
        ok, message = ds.build_icon(path)
        self.assertTrue(ok, message)
        self.assertTrue(path.exists())
        data = path.read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual(reserved, 0)
        self.assertEqual(kind, 1)
        self.assertEqual(count, len(ds._ICON_SIZES))
        # 每个条目都要有合法的尺寸与偏移
        offset = 6 + 16 * count
        for index in range(count):
            width, height, _c, _r, planes, bits, size, img_off = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * index)
            self.assertEqual(planes, 1)
            self.assertEqual(bits, 32)
            self.assertGreater(size, 0)
            self.assertGreaterEqual(img_off, offset)
            self.assertLessEqual(img_off + size, len(data))
            self.assertEqual(width, height)

    def test_shared_icon_matches_direct_build(self) -> None:
        """共享图标文件应存在且尺寸条目齐全。"""
        data = _shared_icon().read_bytes()
        _reserved, kind, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual(kind, 1)
        self.assertEqual(count, len(ds._ICON_SIZES))

    def test_draw_icon_pixel_bytes(self) -> None:
        pixels = ds._draw_icon(16)
        self.assertEqual(len(pixels), 16 * 16 * 4)

    def test_icon_is_transparent_in_corner(self) -> None:
        pixels = ds._draw_icon(32)
        alpha = pixels[3]  # 左上角像素的 alpha
        self.assertLess(alpha, 40, "圆角矩形之外的角应当透明")


def _stub_build_icon(path: Path) -> tuple[bool, str]:
    """桩：直接复制共享图标，跳过 10s 的逐像素渲染。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_shared_icon(), target)
    return True, f"stub:{target}"


class ShortcutTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="deck_lnk_"))
        self.target = self.tmp / "pythonw.exe"
        self.target.write_bytes(b"MZ")
        self.script = self.tmp / "model_deck.py"
        self.script.write_text("# test\n", encoding="utf-8")
        self.icon = self.tmp / "icon.ico"
        shutil.copyfile(_shared_icon(), self.icon)

    def tearDown(self) -> None:
        _clean_tmp(self.tmp)

    def test_missing_target_is_rejected(self) -> None:
        ok, message = ds.create_shortcut(
            self.tmp / "x.lnk", self.tmp / "nope.exe")
        self.assertFalse(ok)
        self.assertIn("目标不存在", message)

    def test_create_shortcut_writes_link(self) -> None:
        link = self.tmp / "test.lnk"
        ok, message = ds.create_shortcut(
            link, self.target, args=f'"{self.script}"', icon=self.icon,
            description="测试", workdir=str(self.tmp))
        self.assertTrue(ok, message)
        self.assertTrue(link.exists())
        raw = link.read_bytes()
        # .lnk 内部以 UTF-16LE 存放路径/参数/图标路径，按字节搜索更可靠
        self.assertIn(self.script.name.encode("utf-16le"), raw)
        self.assertIn(self.icon.name.encode("utf-16le"), raw)
        self.assertIn(self.target.name.encode("utf-16le"), raw)

    def test_install_entry_creates_links_in_target_dirs(self) -> None:
        desktop = self.tmp / "Desktop"
        start_menu = self.tmp / "Programs"
        desktop.mkdir()
        start_menu.mkdir()
        original_desktop = ds.desktop_dir
        original_start = ds.start_menu_dir
        original_finder = ds._find_pythonw
        original_build = ds.build_icon
        ds.desktop_dir = lambda: desktop
        ds.start_menu_dir = lambda: start_menu
        ds._find_pythonw = lambda *a, **k: str(self.target)
        # 图标已在共享文件里生成过，这里用桩函数加速
        ds.build_icon = _stub_build_icon
        try:
            result = ds.install_desktop_entry(self.tmp)
        finally:
            ds.desktop_dir = original_desktop
            ds.start_menu_dir = original_start
            ds._find_pythonw = original_finder
            ds.build_icon = original_build
        self.assertTrue(result["ok"], result.get("notes"))
        self.assertTrue((desktop / ds.LINK_NAME).exists())
        self.assertTrue((start_menu / ds.LINK_NAME).exists())
        self.assertTrue((self.tmp / "assets" / ds.ICON_NAME).exists())
        # 桌面与开始菜单两个入口指向同一个脚本
        for link in (desktop / ds.LINK_NAME, start_menu / ds.LINK_NAME):
            self.assertIn("model_deck.py".encode("utf-16le"), link.read_bytes())

    def test_uninstall_entry_removes_links(self) -> None:
        desktop = self.tmp / "Desktop"
        start_menu = self.tmp / "Programs"
        desktop.mkdir()
        start_menu.mkdir()
        original_desktop = ds.desktop_dir
        original_start = ds.start_menu_dir
        original_finder = ds._find_pythonw
        original_build = ds.build_icon
        ds.desktop_dir = lambda: desktop
        ds.start_menu_dir = lambda: start_menu
        ds._find_pythonw = lambda *a, **k: str(self.target)
        ds.build_icon = _stub_build_icon
        try:
            ds.install_desktop_entry(self.tmp)
            result = ds.uninstall_desktop_entry(self.tmp)
        finally:
            ds.desktop_dir = original_desktop
            ds.start_menu_dir = original_start
            ds._find_pythonw = original_finder
            ds.build_icon = original_build
        self.assertTrue(result["ok"])
        self.assertFalse((desktop / ds.LINK_NAME).exists())
        self.assertFalse((start_menu / ds.LINK_NAME).exists())


class PythonFinderTest(unittest.TestCase):
    def test_finder_returns_existing_pythonw_or_none(self) -> None:
        found = ds._find_pythonw(require_tkinter=False)
        if found:
            self.assertTrue(Path(found).exists())
            self.assertEqual(Path(found).name.lower(), "pythonw.exe")

    def test_tkinter_requirement_is_honoured(self) -> None:
        """回归：带 tkinter 要求的查找结果必须真的能 import tkinter。

        历史缺陷：解释器探测只按存在性挑候选，会选中无 tkinter 的解释器，
        结果是「点了没反应」——进程秒退，窗口根本不出现。
        """
        found = ds._find_pythonw(require_tkinter=True)
        if found:
            self.assertTrue(ds._has_tkinter(Path(found)),
                            "require_tkinter=True 的结果必须带 tkinter")

    def test_candidates_are_unique(self) -> None:
        candidates = ds._pythonw_candidates()
        normalized = [os.path.normcase(str(c)) for c in candidates]
        self.assertEqual(len(normalized), len(set(normalized)))


if __name__ == "__main__":
    unittest.main()
