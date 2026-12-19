#!/usr/bin/env python3
"""workmummy 后端隔离测试：纯函数 + 临时目录，不触碰真实配置与网络。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import deck_core as dc  # noqa: E402


FAKE_PROFILE = {
    "os": "Windows",
    "os_release": "10",
    "arch": "AMD64",
    "cpu": "Test CPU",
    "ram_gb": 32.0,
    "gpus": [{"name": "Test GPU", "vram_gb": 12.0}],
    "vram_gb": 12.0,
    "max_reported_vram_gb": 12.0,
    "apple_silicon_unified_memory": False,
    "disk_free_gb": 500.0,
    "ollama_installed": True,
    "probes": {"ram": "ok", "cpu": "ok", "gpu": "ok"},
}

FAKE_TAGS = {
    "qwen3": [
        {"tag": "qwen3:8b", "size_gb": 5.2, "published": "1 year ago",
         "age_days": 365, "is_latest_badge": True},
        {"tag": "qwen3:4b", "size_gb": 2.5, "published": "1 year ago",
         "age_days": 365, "is_latest_badge": False},
        {"tag": "qwen3:30b", "size_gb": 18.0, "published": "1 year ago",
         "age_days": 365, "is_latest_badge": False},
    ],
    "llama3.2": [
        {"tag": "llama3.2:3b", "size_gb": 2.0, "published": "2 years ago",
         "age_days": 730, "is_latest_badge": False},
    ],
}


def fake_tag_lookup(family: str) -> list[dict]:
    return FAKE_TAGS.get(family, [])


class ProgressParseTest(unittest.TestCase):
    def test_parses_percent_speed_and_eta(self) -> None:
        updates = dc.parse_progress_line(
            "pulling a1b2c3d4  45%  ████████░░░░  12.5 MB/s  2m 30s")
        self.assertEqual(updates["progress"], 45.0)
        self.assertEqual(updates["speed"], "12.5 MB/s")
        self.assertEqual(updates["eta"], "2m 30s")

    def test_ignores_ansi_and_spinner_noise(self) -> None:
        updates = dc.parse_progress_line("\x1b[?25l⠹ pulling manifest  12%")
        self.assertEqual(updates["progress"], 12.0)
        self.assertNotIn("\x1b", updates.get("detail", ""))

    def test_progress_never_exceeds_100(self) -> None:
        self.assertEqual(dc.parse_progress_line("999%")["progress"], 100.0)

    def test_empty_line_yields_nothing(self) -> None:
        self.assertEqual(dc.parse_progress_line("   "), {})


class ChooseVersionTest(unittest.TestCase):
    def test_exact_tag_wins(self) -> None:
        tag, size, reason = dc.choose_version(
            "qwen3", "qwen3:4b", FAKE_TAGS["qwen3"], fit_gb=4.0)
        self.assertEqual(tag, "qwen3:4b")
        self.assertEqual(size, 2.5)
        self.assertIn("一致", reason)

    def test_falls_back_to_official_latest_within_budget(self) -> None:
        tag, _size, reason = dc.choose_version(
            "qwen3", "qwen3:14b", FAKE_TAGS["qwen3"], fit_gb=8.0)
        self.assertEqual(tag, "qwen3:8b")
        self.assertIn("latest", reason)

    def test_no_version_when_all_exceed_budget(self) -> None:
        tag, _size, reason = dc.choose_version(
            "qwen3", "qwen3:4b", FAKE_TAGS["qwen3"], fit_gb=1.0)
        self.assertIsNone(tag)
        self.assertTrue(reason)

    def test_empty_tag_list(self) -> None:
        tag, _size, reason = dc.choose_version("x", "x:1b", [], fit_gb=8.0)
        self.assertIsNone(tag)
        self.assertIn("暂无可用版本", reason)


class MatchModelsTest(unittest.TestCase):
    def test_returns_matches_with_level_and_reason(self) -> None:
        result = dc.match_models(profile=FAKE_PROFILE, use="general", top=3,
                                 installed=["qwen3:8b"], tag_lookup=fake_tag_lookup)
        self.assertTrue(result["ok"])
        self.assertTrue(result["matches"])
        for item in result["matches"]:
            self.assertIn(item["match_level"], ("推荐", "可用", "勉强"))
            self.assertTrue(item["reason"])
            self.assertIn("recommended_tag", item)

    def test_installed_model_is_flagged(self) -> None:
        result = dc.match_models(profile=FAKE_PROFILE, use="general", top=6,
                                 installed=["qwen3:8b"], tag_lookup=fake_tag_lookup)
        flagged = [m["tag"] for m in result["matches"] if m["installed"]]
        self.assertIn("qwen3:8b", flagged)

    def test_family_cache_avoids_duplicate_lookups(self) -> None:
        calls: list[str] = []

        def counting(family: str) -> list[dict]:
            calls.append(family)
            return fake_tag_lookup(family)

        dc.match_models(profile=FAKE_PROFILE, use="general", top=6,
                        installed=[], tag_lookup=counting)
        self.assertEqual(len(calls), len(set(calls)), "同一家族只应查询一次")

    def test_tag_lookup_failure_degrades_gracefully(self) -> None:
        def boom(family: str) -> list[dict]:
            raise RuntimeError("网络不可用")

        result = dc.match_models(profile=FAKE_PROFILE, use="general", top=3,
                                 installed=[], tag_lookup=boom)
        self.assertTrue(result["ok"])
        self.assertTrue(result["matches"])
        for item in result["matches"]:
            self.assertIn("查询失败", item["version_reason"])

    def test_memory_too_small_reports_error(self) -> None:
        tiny = dict(FAKE_PROFILE, ram_gb=1.0, gpus=[], max_reported_vram_gb=None)
        result = dc.match_models(profile=tiny, use="general", top=3,
                                 installed=[], tag_lookup=fake_tag_lookup)
        self.assertFalse(result["ok"])
        self.assertIn("内存不足", result["error"])


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent / "_tmp_deck"
        self.tmp.mkdir(exist_ok=True)
        self.original = dc.CONFIG_FILE
        dc.CONFIG_FILE = self.tmp / "deck-config.json"

    def tearDown(self) -> None:
        dc.CONFIG_FILE = self.original
        for item in self.tmp.glob("*"):
            if item.is_file():
                item.unlink()
        self.tmp.rmdir()

    def test_roundtrip_keeps_known_keys_only(self) -> None:
        config = dc.load_config()
        config["timeout_s"] = 90
        config["use_case"] = "code"
        config["unexpected"] = "x"
        ok, _ = dc.save_config(config)
        self.assertTrue(ok)
        again = dc.load_config()
        self.assertEqual(again["timeout_s"], 90)
        self.assertEqual(again["use_case"], "code")
        self.assertNotIn("unexpected", again)

    def test_defaults_when_file_missing(self) -> None:
        if dc.CONFIG_FILE.exists():
            dc.CONFIG_FILE.unlink()
        config = dc.load_config()
        self.assertEqual(config["timeout_s"], dc.DEFAULT_TIMEOUT_S)
        self.assertEqual(config["max_workers"], dc.DEFAULT_MAX_WORKERS)


class CompanionDeploymentTest(unittest.TestCase):
    """模型布置：主模型 / 备用池，必须写进 cat-companion.json。"""

    def setUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent / "_tmp_deck_pool"
        self.tmp.mkdir(exist_ok=True)
        self.original = dc.CONFIG_DIR
        dc.CONFIG_DIR = self.tmp
        self.path = self.tmp / "cat-companion.json"

    def tearDown(self) -> None:
        dc.CONFIG_DIR = self.original
        for item in self.tmp.glob("*"):
            if item.is_file():
                item.unlink()
        self.tmp.rmdir()

    def test_set_primary_adds_to_pool(self) -> None:
        ok, _ = dc.set_primary("qwen3:4b")
        self.assertTrue(ok)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["primary"], "qwen3:4b")
        self.assertIn("qwen3:4b", data["pool"])

    def test_remove_from_pool_resets_primary(self) -> None:
        dc.set_primary("qwen3:4b")
        ok, _ = dc.remove_from_pool("qwen3:4b")
        self.assertTrue(ok)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("qwen3:4b", data["pool"])
        self.assertNotEqual(data["primary"], "qwen3:4b")

    def test_unknown_fields_are_preserved(self) -> None:
        self.path.write_text(json.dumps(
            {"primary": "a:1b", "pool": ["a:1b"], "future_field": 42}),
            encoding="utf-8")
        dc.add_to_pool("b:2b")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data.get("future_field"), 42)


class HardwareSummaryTest(unittest.TestCase):
    def test_summary_rows(self) -> None:
        rows = dict(dc.hardware_summary(FAKE_PROFILE))
        self.assertIn("系统内存", rows)
        self.assertIn("32.0 GB", rows["系统内存"])
        self.assertIn("Test GPU", rows["显卡"])

    def test_error_profile_is_reported(self) -> None:
        rows = dict(dc.hardware_summary({"error": "探测失败"}))
        self.assertIn("探测状态", rows)


if __name__ == "__main__":
    unittest.main()
