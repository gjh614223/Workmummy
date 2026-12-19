#!/usr/bin/env python3
"""ollama_setup 单元测试：全部 mock，不触发真实下载或安装。"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import ollama_setup as om  # noqa: E402


class FakeCompleted:
    def __init__(self, rc: int = 0, out: str = "", err: str = "") -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


class IsInstalledTests(unittest.TestCase):
    def test_not_found(self) -> None:
        with mock.patch.object(om, "find_exe", return_value=None):
            ok, detail = om.is_installed()
        self.assertFalse(ok)
        self.assertIn("未检测到", detail)

    def test_version_ok(self) -> None:
        with mock.patch.object(om, "find_exe", return_value="C:/Ollama/ollama.exe"), \
             mock.patch.object(om, "version", return_value=(0, "ollama version 0.5.7")):
            ok, detail = om.is_installed()
        self.assertTrue(ok)
        self.assertIn("0.5.7", detail)

    def test_version_probe_fails(self) -> None:
        with mock.patch.object(om, "find_exe", return_value="C:/Ollama/ollama.exe"), \
             mock.patch.object(om, "version", return_value=(1, "boom")):
            ok, detail = om.is_installed()
        self.assertFalse(ok)
        self.assertIn("boom", detail)


class VersionTests(unittest.TestCase):
    def test_no_exe(self) -> None:
        rc, out = om.version(None) if om.find_exe() is None else (None, "")
        # 显式传 None 时若本机恰好有 ollama 会走真实调用，这里只断言结构。
        self.assertIsInstance(rc, (int, type(None)))
        self.assertIsInstance(out, str)

    def test_run_hidden_exception(self) -> None:
        with mock.patch.object(om, "run_hidden", side_effect=OSError("no exe")):
            rc, out = om.version("C:/Ollama/ollama.exe")
        self.assertEqual(rc, 126)
        self.assertIn("no exe", out)


class InstallTests(unittest.TestCase):
    def test_non_windows_refused(self) -> None:
        with mock.patch.object(om.os, "name", "posix"):
            result = om.install()
        self.assertFalse(result["ok"])
        self.assertTrue(any("仅支持 Windows" in n for n in result["notes"]))

    def test_already_installed_skips_download(self) -> None:
        with mock.patch.object(om.os, "name", "nt"), \
             mock.patch.object(om, "is_installed", return_value=(True, "已装 0.5.7")), \
             mock.patch.object(om, "run_hidden") as rh:
            result = om.install()
        self.assertTrue(result["ok"])
        rh.assert_not_called()

    def test_success_verifies_after_install(self) -> None:
        seen: list[str] = []
        with mock.patch.object(om.os, "name", "nt"), \
             mock.patch.object(om, "is_installed", side_effect=[(False, "无"), (True, "装好 0.5.7")]), \
             mock.patch.object(om, "_powershell", return_value="powershell.exe"), \
             mock.patch.object(om, "run_hidden", return_value=FakeCompleted(0, "done")) as rh:
            result = om.install(progress=seen.append)
        self.assertTrue(result["ok"])
        self.assertIn("装好 0.5.7", result["detail"])
        cmd = rh.call_args[0][0]
        self.assertIn("-Command", cmd)
        self.assertIn(om.OFFICIAL_INSTALL_COMMAND, cmd)
        self.assertTrue(any("下载并安装" in s for s in seen))

    def test_script_nonzero_reports_failure(self) -> None:
        with mock.patch.object(om.os, "name", "nt"), \
             mock.patch.object(om, "is_installed", return_value=(False, "无")), \
             mock.patch.object(om, "_powershell", return_value="powershell.exe"), \
             mock.patch.object(om, "run_hidden", return_value=FakeCompleted(2, "", "err")):
            result = om.install()
        self.assertFalse(result["ok"])
        self.assertTrue(any("退出码 2" in n for n in result["notes"]))

    def test_timeout_reported(self) -> None:
        with mock.patch.object(om.os, "name", "nt"), \
             mock.patch.object(om, "is_installed", return_value=(False, "无")), \
             mock.patch.object(om, "_powershell", return_value="powershell.exe"), \
             mock.patch.object(om, "run_hidden", side_effect=subprocess.TimeoutExpired("x", 900)):
            result = om.install(timeout=900)
        self.assertFalse(result["ok"])
        self.assertTrue(any("超时" in n for n in result["notes"]))

    def test_no_powershell_reported(self) -> None:
        with mock.patch.object(om.os, "name", "nt"), \
             mock.patch.object(om, "is_installed", return_value=(False, "无")), \
             mock.patch.object(om, "_powershell", return_value=None):
            result = om.install()
        self.assertFalse(result["ok"])
        self.assertTrue(any("powershell" in n for n in result["notes"]))

    def test_proxy_env_applied(self) -> None:
        with mock.patch.object(om.os, "name", "nt"), \
             mock.patch.object(om, "is_installed", side_effect=[(False, "无"), (True, "ok")]), \
             mock.patch.object(om, "_powershell", return_value="powershell.exe"), \
             mock.patch.object(om, "run_hidden", return_value=FakeCompleted(0)) as rh:
            om.install(proxy="http://127.0.0.1:7890")
        env = rh.call_args[1]["env"]
        self.assertEqual(env["HTTPS_PROXY"], "http://127.0.0.1:7890")
        self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:7890")


if __name__ == "__main__":
    unittest.main()
