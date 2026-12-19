#!/usr/bin/env python3
"""悬浮猫与 WorkBuddy 绑定：纯逻辑隔离测试（不启动真实 Tk 窗口）。

用 __new__ 构造 CatCompanion，绕开 __init__ 的建窗逻辑；
用假 icon / 假 root 验证可见性同步与固定右上角停靠。
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

# 无 tkinter 的环境（WorkBuddy 自带 Python）用空壳模块替代，只为 import。
if "tkinter" not in sys.modules:
    try:
        import tkinter  # noqa: F401
    except ModuleNotFoundError:
        _stub = types.ModuleType("tkinter")
        _stub.messagebox = types.SimpleNamespace(
            showwarning=lambda *a, **k: None,
            showerror=lambda *a, **k: None,
        )
        _ttk = types.ModuleType("tkinter.ttk")
        _ttk.Style = object
        _stub.ttk = _ttk
        sys.modules["tkinter"] = _stub
        sys.modules["tkinter.messagebox"] = _stub.messagebox
        sys.modules["tkinter.ttk"] = _ttk

import cat_companion as cc  # noqa: E402

WB_RECT = (100, 50, 1000, 800)  # left, top, width, height


class FakeIcon:
    def __init__(self) -> None:
        self.x, self.y = 0, 0
        self.withdrawn = False
        self.topmost = None
        self.geometry_calls: list[str] = []

    def winfo_x(self) -> int:
        return self.x

    def winfo_y(self) -> int:
        return self.y

    def geometry(self, spec: str) -> None:
        self.geometry_calls.append(spec)
        # 解析 "+x+y"
        parts = spec.split("+")
        self.x, self.y = int(parts[-2]), int(parts[-1])

    def deiconify(self) -> None:
        self.withdrawn = False

    def withdraw(self) -> None:
        self.withdrawn = True

    def attributes(self, key: str, value: object) -> None:
        if key == "-topmost":
            self.topmost = value


def make_companion() -> cc.CatCompanion:
    obj = cc.CatCompanion.__new__(cc.CatCompanion)
    obj.icon = FakeIcon()  # type: ignore[assignment]
    obj.cfg = {}
    obj.menu = None
    obj._wb_visible = None
    obj._outside_watch_id = None
    return obj


class DefaultToprightTest(unittest.TestCase):
    def test_topright_position(self) -> None:
        obj = make_companion()
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=WB_RECT):
            x, y = obj._default_topright()
        # 右上角：left+width-size-margin, top+offset
        self.assertEqual(x, 100 + 1000 - cc.CAT_SIZE - cc.TOPRIGHT_MARGIN_X)
        self.assertEqual(y, 50 + cc.TOPRIGHT_TOP_OFFSET)

    def test_clamp_keeps_inside_window(self) -> None:
        obj = make_companion()
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=WB_RECT):
            x, y = obj._clamp_to_workbuddy(5000, 5000)
        self.assertLessEqual(x, 100 + 1000 - cc.CAT_SIZE - cc.TOPRIGHT_MARGIN_X)


class SyncWorkbuddyTest(unittest.TestCase):
    def test_hides_when_window_not_found(self) -> None:
        obj = make_companion()
        obj._wb_visible = True  # 之前可见
        obj.icon.withdrawn = False
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=None), \
             mock.patch.object(obj, "_close_menu"):
            obj._sync_workbuddy()
        self.assertTrue(obj.icon.withdrawn)
        self.assertFalse(obj._wb_visible)

    def test_shows_and_docks_when_window_visible(self) -> None:
        obj = make_companion()
        obj._wb_visible = False
        obj.icon.withdrawn = True
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=WB_RECT):
            obj._sync_workbuddy()
        self.assertFalse(obj.icon.withdrawn)
        self.assertTrue(obj.icon.topmost)
        self.assertTrue(obj._wb_visible)
        self.assertTrue(obj.icon.geometry_calls)  # 已吸附到右上角

    def test_position_follows_window_move(self) -> None:
        obj = make_companion()
        obj._wb_visible = True
        moved_rect = (300, 120, 1000, 800)
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=moved_rect):
            obj._sync_workbuddy()
        expected_x = 300 + 1000 - cc.CAT_SIZE - cc.TOPRIGHT_MARGIN_X
        self.assertEqual(obj.icon.x, expected_x)
        self.assertEqual(obj.icon.y, 120 + cc.TOPRIGHT_TOP_OFFSET)

    def test_no_geometry_change_when_already_docked(self) -> None:
        obj = make_companion()
        obj._wb_visible = True
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=WB_RECT):
            x, y = obj._default_topright()
            obj.icon.x, obj.icon.y = x, y
            obj._sync_workbuddy()
        self.assertEqual(obj.icon.geometry_calls, [])


class ResolvePositionTest(unittest.TestCase):
    def test_resolve_ignores_stale_offset_fields(self) -> None:
        obj = make_companion()
        obj.cfg = {"cat_rel_x": 123, "cat_rel_y": 456, "cat_x": 1, "cat_y": 2}
        with mock.patch.object(cc, "_workbuddy_window_rect", return_value=WB_RECT):
            x, y = obj._resolve_cat_position()
            expected = obj._default_topright()
        self.assertEqual((x, y), expected)  # 完全忽略旧偏移


if __name__ == "__main__":
    unittest.main()
