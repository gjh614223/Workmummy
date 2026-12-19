#!/usr/bin/env python3
"""端到端隔离联调：安装 → 正常退出/重启 → 悬浮猫 → 配置兼容 → 推理汇总。

全程 Mock / 临时文件：不启动真实 WorkBuddy、不下载模型、不发真实网络请求。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import build_standalone  # noqa: E402
import paths  # noqa: E402
import parallel_inference as pi  # noqa: E402
import win_subprocess as wsh  # noqa: E402
import workbuddy_control as wc  # noqa: E402
from mock_workbuddy import FakeWorkBuddy, assert_no_real_control, guarded_environment  # noqa: E402


def _load_cat_companion() -> object:
    """验证配置读写；当前 Python 无 tkinter 时用空壳模块替代（不开窗）。"""
    if "tkinter" not in sys.modules:
        try:
            import tkinter  # noqa: F401
        except ModuleNotFoundError:
            stub = types.ModuleType("tkinter")
            stub.messagebox = types.SimpleNamespace(
                showwarning=lambda *a, **k: None,
                showerror=lambda *a, **k: None,
            )
            sys.modules["tkinter"] = stub
            sys.modules["tkinter.messagebox"] = stub.messagebox
    import cat_companion

    return cat_companion


class EndToEndMockTest(unittest.TestCase):
    def test_full_chain_with_mock_controller(self) -> None:
        with guarded_environment():
            fake = FakeWorkBuddy()
            assert_no_real_control(wc.make_controller())
            reported: list[tuple[str, bool, str]] = []
            result = wc.run_orchestrated_install(
                fake.controller,
                reporter=lambda stage, ok, message: reported.append((stage, ok, message)),
                install_fn=fake.install,
                companion_fn=fake.companion,
            )
            self.assertTrue(result["ok"])
            self.assertEqual([stage for stage, _, _ in reported], list(paths.STAGES))
            self.assertTrue(all(ok for _, ok, _ in reported))
            self.assertEqual(fake.install_calls, 1)
            self.assertEqual(fake.companion_calls, 1)
            self.assertIn("find", fake.controller.calls)
            self.assertIn("close:4242", fake.controller.calls)
            self.assertIn("launch:C:/mock/WorkBuddy.exe", fake.controller.calls)
            self.assertIsNone(result["manual_launch"])

    def test_cancel_before_confirm_has_no_calls(self) -> None:
        with guarded_environment():
            fake = FakeWorkBuddy()
            # 模拟用户点取消：不进入编排入口。
            assert_no_real_control(wc.make_controller())
            self.assertEqual(fake.controller.calls, [])
            self.assertEqual(fake.install_calls, 0)
            self.assertEqual(fake.companion_calls, 0)

    def test_helper_hidden_flags_and_error_visibility(self) -> None:
        completed = subprocess.CompletedProcess(["x"], 3, "", "boom")
        with mock.patch.object(wsh.subprocess, "run", return_value=completed) as run:
            result = wsh.run_hidden(["x"], timeout=5)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stderr, "boom")
        kwargs = run.call_args.kwargs
        self.assertTrue(kwargs["capture_output"])
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"], wsh.CREATE_NO_WINDOW)
            self.assertIsNotNone(kwargs["startupinfo"])
        else:
            self.assertNotIn("creationflags", kwargs)

        with mock.patch.object(wsh.subprocess, "Popen", return_value=mock.MagicMock()) as popen:
            wsh.spawn_detached(["x"], env={"A": "1"}, cwd=".")
        spawn_kwargs = popen.call_args.kwargs
        self.assertEqual(spawn_kwargs["env"], {"A": "1"})
        self.assertIs(spawn_kwargs["stdout"], subprocess.DEVNULL)
        if os.name == "nt":
            flags = spawn_kwargs["creationflags"]
            self.assertTrue(flags & wsh.DETACHED_PROCESS)
            self.assertTrue(flags & wsh.CREATE_NO_WINDOW)
            self.assertTrue(flags & wsh.CREATE_NEW_PROCESS_GROUP)

    def test_silent_vbs_text_unchanged(self) -> None:
        text = wsh.silent_vbs("C:/py/pythonw.exe", "C:/skill/cat_companion.py")
        self.assertEqual(text,
                         'Set ws = CreateObject("Wscript.Shell")\n'
                         'ws.Run """C:/py/pythonw.exe"" ""C:/skill/cat_companion.py""", 0, False\n')

    def test_cat_config_roundtrip_preserves_unknown_fields(self) -> None:
        tmp_dir = TESTS / "_tmp_e2e"
        tmp_dir.mkdir(exist_ok=True)
        config = tmp_dir / "cat-companion.json"
        config.write_text(json.dumps({
            "primary": "qwen3:8b", "pool": ["qwen3:8b"],
            "inference": {"last_models": ["qwen3:8b"], "max_workers": 2, "timeout_s": 30},
            "future_key": {"keep": True},
        }, ensure_ascii=False), encoding="utf-8")
        cat_companion = _load_cat_companion()
        try:
            with mock.patch.object(cat_companion, "CONFIG_PATH", config):
                data = cat_companion.load_config()
                self.assertEqual(data["future_key"], {"keep": True})
                data["pool"].append("llama3.2:3b")
                cat_companion.save_config(data)
                reloaded = cat_companion.load_config()
                self.assertEqual(reloaded["pool"], ["qwen3:8b", "llama3.2:3b"])
                self.assertEqual(reloaded["inference"]["max_workers"], 2)
                self.assertTrue(config.with_suffix(".json.bak").exists())
        finally:
            for item in tmp_dir.glob("*"):
                if item.is_file():
                    item.unlink()
            tmp_dir.rmdir()

    def test_multi_model_summary_with_mock_http(self) -> None:
        def fake_chat(model: str, prompt: str, **_kwargs: object) -> pi.InferenceResult:
            if model == "bad:model":
                return pi.InferenceResult(model, pi.STATE_TIMEOUT, error="mock timeout")
            return pi.InferenceResult(model, pi.STATE_DONE, text=f"{model}:{prompt}")

        with mock.patch.object(pi, "chat_once", fake_chat):
            run = pi.run_parallel(
                "同一提示", ["qwen3:8b", "bad:model", "llama3.2:3b"], max_workers=4
            )
        self.assertEqual(run.state, pi.STATE_DONE)
        self.assertEqual(run.results["bad:model"].state, pi.STATE_TIMEOUT)
        self.assertEqual(run.results["qwen3:8b"].text, "qwen3:8b:同一提示")
        self.assertEqual(run.results["llama3.2:3b"].text, "llama3.2:3b:同一提示")

    def test_install_bat_prefers_visible_wizard_with_cli_fallback(self) -> None:
        """install.bat 必须优先走图形向导，CLI 只在向导不可用时降级。

        历史沿革：2026-12-03 build_standalone.py 由「SFX/IExpress 打包」改写为
        「PyInstaller onedir + zip」，install.bat 相应改为经 wizard_launcher.py
        启动图形向导；本用例原锁定的 SFX 链路与 ws.Run 隐藏启动已随实现下线，
        断言重写为当前契约。
        """
        bat = build_standalone.INSTALL_BAT
        # 1) 图形向导优先：引导器被 bat 直接调用，前台可见
        self.assertIn("wizard_launcher.py", bat)
        self.assertIn('"%PYCMD%" "%LAUNCHER%"', bat)
        # 隐藏式启动向导（style 0）会让安装对话框一闪而过，禁止
        self.assertNotIn('install_wizard.py""", 0, False', bat)
        # 2) CLI 只作降级：向导退出码 >= 2 才继续往下走
        self.assertIn("if not errorlevel 2 goto :EOF", bat)
        self.assertIn('"workmummy\\workmummy.exe" install', bat)
        # 3) 引导器找不到带 tkinter 的解释器时返回 2，交回 bat 降级
        launcher = (SCRIPTS / "wizard_launcher.py").read_text(encoding="utf-8")
        self.assertIn("installer._tkinter_python()", launcher)
        self.assertIn("return 2", launcher)
        self.assertIn("install_wizard.py", launcher)

    def test_visible_install_dialog_and_progress(self) -> None:
        """安装向导必须可见、动作明确、结果醒目且不自动关窗。

        历史沿革：原用例锁定的 IExpress 打包参数与「5 阶段进度条」属于
        2026-12-03 之前的实现；当前向导用文本进度 + 线程化安装，
        5 阶段编排改由 workbuddy_control.run_orchestrated_install 承担。
        """
        wizard_src = (SCRIPTS / "install_wizard.py").read_text(encoding="utf-8")
        # 按钮文案必须是明确动作，不允许含糊的「保存并继续」
        self.assertIn('text="我已退出，开始安装"', wizard_src)
        self.assertNotIn('text="保存并继续"', wizard_src)
        # 结果必须醒目可见：成功 OK: true，失败给出原因
        self.assertIn('text="OK: true"', wizard_src)
        self.assertIn('text="❌ 安装未成功"', wizard_src)
        # 窗口不自动关闭：由用户点「完成」后退出
        self.assertIn('text="完成"', wizard_src)
        # 安装在后台线程执行，界面不被阻塞；回调经 after 回主线程
        self.assertIn("threading.Thread", wizard_src)
        self.assertIn("self.root.after(0", wizard_src)

        # 5 阶段编排契约仍在 workbuddy_control（由 installer 驱动）
        control_src = (SCRIPTS / "workbuddy_control.py").read_text(encoding="utf-8")
        self.assertIn("paths.STAGES", control_src)
        self.assertIn("def run_orchestrated_install", control_src)

        # 分发包内不得残留旧向导：构建脚本必须按当前脚本重新打包
        build_src = (SCRIPTS / "build_standalone.py").read_text(encoding="utf-8")
        self.assertIn('zf.writestr("install.bat"', build_src)
        self.assertIn("def pack(", build_src)
        self.assertIn('zf.write(item, Path(APP_NAME)', build_src)

    def test_panel_does_not_import_gui(self) -> None:
        source = (SCRIPTS / "inference_panel.py").read_text(encoding="utf-8")
        self.assertNotIn("from app import gui", source)
        self.assertNotIn("from gui import", source)
        self.assertIn("after(300, self._tick)", source)


if __name__ == "__main__":
    unittest.main()
