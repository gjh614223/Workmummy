#!/usr/bin/env python3
"""卷标识存储跟随：纯函数隔离测试（不触碰真实配置/注册表/数据库）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import storage_volume as sv  # noqa: E402

VOL_N = "\\\\?\\Volume{e3500aee-b0f4-11f1-9b38-88665a313202}\\"
VOL_OFFLINE = "\\\\?\\Volume{11111111-1111-1111-1111-111111111111}\\"


class MountPointOfTest(unittest.TestCase):
    def test_drive_path(self) -> None:
        self.assertEqual(sv._mount_point_of(r"N:\models"), "N:\\")
        self.assertEqual(sv._mount_point_of("N:/models"), "N:\\")

    def test_unc_path(self) -> None:
        self.assertEqual(sv._mount_point_of(r"\\server\share\models"),
                         "\\\\server\\share\\")

    def test_relative_path(self) -> None:
        self.assertIsNone(sv._mount_point_of("models"))
        self.assertIsNone(sv._mount_point_of(""))


class RemapPathTest(unittest.TestCase):
    def test_remap_when_drive_changed(self) -> None:
        with mock.patch.object(sv, "mount_points_of_volume", return_value=["N:\\"]), \
             mock.patch.object(sv, "volume_id_of_path", return_value=VOL_N), \
             mock.patch.object(sv.Path, "exists", return_value=False):
            path, status = sv.remap_path(r"D:\models", VOL_N)
        self.assertEqual(status, "remapped")
        self.assertEqual(path, r"N:\models")

    def test_path_reassigned_to_foreign_volume_is_remapped(self) -> None:
        # 旧盘符被别的卷占用且恰有同名目录：必须按卷标识纠正，不能误判 ok。
        with mock.patch.object(sv, "mount_points_of_volume", return_value=["N:\\"]), \
             mock.patch.object(sv, "volume_id_of_path", return_value="OTHER_VOL"), \
             mock.patch.object(sv.Path, "exists", return_value=True):
            path, status = sv.remap_path(r"D:\models", VOL_N)
        self.assertEqual(status, "remapped")
        self.assertEqual(path, r"N:\models")

    def test_ok_when_same_volume(self) -> None:
        with mock.patch.object(sv, "mount_points_of_volume", return_value=["N:\\"]), \
             mock.patch.object(sv, "volume_id_of_path", return_value=VOL_N), \
             mock.patch.object(sv.Path, "exists", return_value=True):
            path, status = sv.remap_path(r"N:\models", VOL_N)
        self.assertEqual((path, status), (r"N:\models", "ok"))

    def test_offline_when_volume_not_mounted(self) -> None:
        with mock.patch.object(sv, "mount_points_of_volume", return_value=[]):
            path, status = sv.remap_path(r"D:\models", VOL_OFFLINE)
        self.assertEqual(status, "offline")
        self.assertEqual(path, r"D:\models")  # 保留原路径，不回退 C 盘

    def test_unc_mount_preferred_when_no_drive(self) -> None:
        with mock.patch.object(sv, "mount_points_of_volume",
                               return_value=["\\\\server\\share\\"]), \
             mock.patch.object(sv, "volume_id_of_path", return_value=VOL_N), \
             mock.patch.object(sv.Path, "exists", return_value=False):
            path, status = sv.remap_path(r"D:\models", VOL_N)
        self.assertEqual(status, "remapped")
        self.assertEqual(path, "\\\\server\\share\\models")

    def test_no_anchor_is_unknown(self) -> None:
        with mock.patch.object(sv.Path, "exists", return_value=False):
            self.assertEqual(sv.remap_path_without_anchor(r"D:\models"),
                             (r"D:\models", "unknown"))


class ResolveStorageTest(unittest.TestCase):
    def test_empty_path(self) -> None:
        res = sv.resolve_storage("", "")
        self.assertEqual(res["status"], "unknown")

    def test_remapped_message_contains_both_paths(self) -> None:
        with mock.patch.object(sv, "mount_points_of_volume", return_value=["N:\\"]), \
             mock.patch.object(sv, "volume_id_of_path", return_value=VOL_N), \
             mock.patch.object(sv.Path, "exists", return_value=False):
            res = sv.resolve_storage(r"D:\models", VOL_N)
        self.assertTrue(res["remapped"])
        self.assertIn("D:\\models", res["message"])
        self.assertIn("N:\\models", res["message"])
        self.assertIn("未回退到 C 盘", sv.resolve_storage(r"D:\models", VOL_OFFLINE)["message"])

    def test_offline_keeps_path(self) -> None:
        with mock.patch.object(sv, "mount_points_of_volume", return_value=[]):
            res = sv.resolve_storage(r"D:\models", VOL_OFFLINE)
        self.assertEqual(res["status"], "offline")
        self.assertEqual(res["path"], r"D:\models")


if __name__ == "__main__":
    unittest.main()
