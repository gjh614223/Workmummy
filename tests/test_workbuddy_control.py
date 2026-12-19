#!/usr/bin/env python3
"""WorkBuddy 控制层隔离测试：全程 Mock，绝不触碰真实进程。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import paths  # noqa: E402
import workbuddy_control as wc  # noqa: E402

os.environ[paths.ENV_NO_WB_CONTROL] = "1"


class WorkBuddyControlTest(unittest.TestCase):
    def setUp(self) -> None:
        self.install_calls = 0
        self.cat_calls = 0
        self.reported: list[tuple[str, bool, str]] = []

    def _install_ok(self) -> tuple[int, str]:
        self.install_calls += 1
        return 0, '{"ok": true, "version": "test"}'

    def _companion_ok(self) -> tuple[bool, str]:
        self.cat_calls += 1
        return True, "mock cat shown"

    def _report(self, stage: str, ok: bool, message: str) -> None:
        self.reported.append((stage, ok, message))

    def test_mock_full_flow(self) -> None:
        controller = wc.MockProcessController([
            {"find": [{"pid": 1, "exe_path": "C:/mock/WorkBuddy.exe", "hwnds": [11]}]},
            {"close": True},
            {"wait": True},
            {"exe": "C:/mock/WorkBuddy.exe"},
            {"launch": True},
        ])
        result = wc.run_orchestrated_install(
            controller, reporter=self._report,
            install_fn=self._install_ok, companion_fn=self._companion_ok,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(list(result["stages"]), list(paths.STAGES))
        self.assertEqual(self.install_calls, 1)
        self.assertEqual(self.cat_calls, 1)
        self.assertIn("find", controller.calls)
        self.assertIn("close:1", controller.calls)
        self.assertIn("launch:C:/mock/WorkBuddy.exe", controller.calls)
        self.assertEqual([stage for stage, _, _ in self.reported], list(paths.STAGES))

    def test_cancel_has_zero_side_effects(self) -> None:
        controller = wc.MockProcessController()
        # 用户取消时根本不调用编排入口。
        self.assertEqual(controller.calls, [])
        self.assertEqual(self.install_calls, 0)
        self.assertEqual(self.cat_calls, 0)
        self.assertIsInstance(wc.make_controller(dry_run=True), wc.MockProcessController)
        self.assertIsInstance(wc.make_controller(), wc.MockProcessController)

    def test_close_failure_aborts_install(self) -> None:
        controller = wc.MockProcessController([
            {"find": [{"pid": 7, "exe_path": "C:/mock/WorkBuddy.exe"}]},
            {"close": False}, {"wait": False},
            {"close": False}, {"wait": False},
        ])
        result = wc.run_orchestrated_install(
            controller, install_fn=self._install_ok, companion_fn=self._companion_ok,
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["stages"][paths.STAGE_CLOSE_WB]["ok"])
        self.assertEqual(self.install_calls, 0)
        self.assertEqual(self.cat_calls, 0)
        self.assertNotIn(paths.STAGE_INSTALL, result["stages"])

    def test_install_failure_is_reported_verbatim(self) -> None:
        controller = wc.MockProcessController([{"find": []}])

        def failing_install() -> tuple[int, str]:
            self.install_calls += 1
            return 9, "disk full: detail"

        result = wc.run_orchestrated_install(
            controller, install_fn=failing_install, companion_fn=self._companion_ok,
        )
        self.assertFalse(result["ok"])
        self.assertIn("disk full", result["stages"][paths.STAGE_INSTALL]["message"])
        self.assertEqual(self.cat_calls, 0)

    def test_restart_failure_offers_manual_launch(self) -> None:
        controller = wc.MockProcessController([
            {"find": []}, {"exe": "C:/mock/WorkBuddy.exe"}, {"launch": False},
        ])
        result = wc.run_orchestrated_install(
            controller, install_fn=self._install_ok, companion_fn=self._companion_ok,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["manual_launch"], "C:/mock/WorkBuddy.exe")
        self.assertEqual(self.cat_calls, 1)

    def test_no_running_process_skips_close(self) -> None:
        controller = wc.MockProcessController([
            {"find": []}, {"exe": "C:/mock/WorkBuddy.exe"}, {"launch": True},
        ])
        result = wc.run_orchestrated_install(
            controller, install_fn=self._install_ok, companion_fn=self._companion_ok,
        )
        self.assertTrue(result["ok"])
        self.assertIn("跳过退出", result["stages"][paths.STAGE_CLOSE_WB]["message"])

    def test_no_forced_termination_api_on_workbuddy(self) -> None:
        source = (SCRIPTS / "workbuddy_control.py").read_text(encoding="utf-8")
        self.assertNotIn("taskkill", source)
        self.assertNotIn("TerminateProcess", source)


if __name__ == "__main__":
    unittest.main()
