#!/usr/bin/env python3
"""选择桥梁隔离测试：临时文件往返，不触碰真实配置与进程。"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import selection_bridge as sb  # noqa: E402


class SelectionBridgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent / "_tmp_selection"
        self.tmp.mkdir(exist_ok=True)
        self.path = self.tmp / "cat-companion.json"
        if self.path.exists():
            self.path.unlink()
        backup = self.path.with_suffix(".json.bak")
        if backup.exists():
            backup.unlink()

    def tearDown(self) -> None:
        for item in self.tmp.glob("*"):
            if item.is_file():
                item.unlink()
        self.tmp.rmdir()

    def test_missing_file_returns_empty_selection(self) -> None:
        sel = sb.read_selection(self.path)
        self.assertEqual(sel.primary, "")
        self.assertEqual(sel.pool, [])
        self.assertEqual(sel.inference, {})

    def test_legacy_file_roundtrip_preserves_unknown_keys(self) -> None:
        payload = {"primary": "qwen3:8b", "pool": ["qwen3:8b"], "future_key": "keep-me"}
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        sel = sb.read_selection(self.path)
        self.assertEqual(sel.primary, "qwen3:8b")
        self.assertEqual(sel.pool, ["qwen3:8b"])
        self.assertEqual(sel.extra["future_key"], "keep-me")
        sel.pool.append("llama3.2:3b")
        sb.write_selection(sel, path=self.path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["future_key"], "keep-me")
        self.assertEqual(data["pool"], ["qwen3:8b", "llama3.2:3b"])
        self.assertTrue(self.path.with_suffix(".json.bak").exists())

    def test_inference_optional_and_preserved(self) -> None:
        payload = {
            "primary": "a", "pool": ["a"],
            "inference": {"last_models": ["a"], "max_workers": 2, "timeout_s": 30},
        }
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        sel = sb.read_selection(self.path)
        self.assertEqual(sel.inference["max_workers"], 2)
        sb.write_selection(sb.Selection(primary=sel.primary, pool=sel.pool), path=self.path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["inference"], payload["inference"])

    def test_merge_selected_dedupes_without_writing(self) -> None:
        sel = sb.Selection(primary="a", pool=["a", "b"], extra={"x": 1})
        merged = sb.merge_selected(sel, ["b", "c", "a"])
        self.assertEqual(merged.pool, ["a", "b", "c"])
        self.assertEqual(sel.pool, ["a", "b"])
        self.assertEqual(merged.extra, {"x": 1})
        self.assertFalse(self.path.exists())

    def test_watcher_notifies_on_change_without_modifying_config(self) -> None:
        self.path.write_text(json.dumps({"primary": "a", "pool": ["a"]}), encoding="utf-8")
        notified = threading.Event()
        seen: list[sb.Selection] = []

        def on_change(selection: sb.Selection) -> None:
            seen.append(selection)
            notified.set()

        watcher = sb.SelectionWatcher(on_change, interval=0.3, path=self.path)
        watcher._list_models = lambda: ["mock:new"]  # type: ignore[method-assign]
        try:
            watcher.start()
            time.sleep(0.2)
            self.path.write_text(
                json.dumps({"primary": "a", "pool": ["a", "b"]}), encoding="utf-8"
            )
            self.assertTrue(notified.wait(3.0))
            self.assertEqual(seen[0].pool, ["a", "b"])
            self.assertEqual(
                json.loads(self.path.read_text(encoding="utf-8"))["pool"], ["a", "b"]
            )
        finally:
            watcher.stop()


if __name__ == "__main__":
    unittest.main()
