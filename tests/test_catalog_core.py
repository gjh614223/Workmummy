#!/usr/bin/env python3
"""官方热门模型目录 / 筛选 / 导入状态隔离测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import catalog_core as cc  # noqa: E402


SAMPLE_HTML = """
<li  class="flex items-baseline border-b border-neutral-200 py-6">
  <a href="/library/qwen3" class="group w-full space-y-5">
    <div  title="qwen3" class="flex flex-col">
      <h2 class="truncate text-xl font-medium underline-offset-2 md:text-2xl">
        <div class="flex space-x-2 items-center">
          <span class="group-hover:underline truncate">qwen3</span>
        </div>
      </h2>
      <p class="max-w-lg break-words text-neutral-800 text-md">Qwen3 is a model.</p>
    </div>
    <div class="flex flex-col space-y-2">
      <div class="flex flex-wrap space-x-2">
        <span class="inline-flex items-center rounded-md bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-600 sm:text-[13px]">tools</span>
        <span class="inline-flex items-center rounded-md bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-600 sm:text-[13px]">thinking</span>
        <span class="inline-flex items-center rounded-md bg-[#ddf4ff] px-2 py-0.5 text-xs font-medium text-blue-600 sm:text-[13px]">8b</span>
      </div>
      <p class="flex space-x-5 text-[13px] font-medium text-neutral-500">
        <span class="flex items-center"><span >46.4M</span><span class="hidden sm:flex">&nbsp;Pulls</span></span>
        <span class="flex items-center"><span >58</span><span class="hidden sm:flex">&nbsp;Tags</span></span>
        <span class="flex items-center" title="Oct 10, 2025 8:18 PM UTC">
          <span class="hidden sm:flex">Updated&nbsp;</span><span >1 year ago</span>
        </span>
      </p>
    </div>
  </a>
</li>
"""


class ParseLibraryTest(unittest.TestCase):
    def test_parses_official_fields(self) -> None:
        items = cc.parse_library_html(SAMPLE_HTML)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["family"], "qwen3")
        self.assertEqual(item["pulls"], 46_400_000)
        self.assertEqual(item["pulls_text"], "46.4M")
        self.assertEqual(item["tags_count"], 58)
        self.assertEqual(item["capabilities"], ["tools", "thinking"])
        self.assertEqual(item["parameter_tags"], ["8b"])
        self.assertEqual(item["updated_utc"], "Oct 10, 2025 8:18 PM UTC")
        self.assertEqual(item["source_url"], "https://ollama.com/library/qwen3")

    def test_unpublished_fields_never_fabricated(self) -> None:
        item = cc.parse_library_html(SAMPLE_HTML)[0]
        self.assertEqual(item["video_editing"], cc.UNPUBLISHED)
        self.assertEqual(item["composite_score"], cc.UNPUBLISHED)
        self.assertNotIn("vision", item["capabilities"])

    def test_empty_html(self) -> None:
        self.assertEqual(cc.parse_library_html(""), [])


class ContextParseTest(unittest.TestCase):
    def test_context_units(self) -> None:
        self.assertEqual(cc._parse_context("40K"), 40_000)
        self.assertEqual(cc._parse_context("256k"), 256_000)
        self.assertEqual(cc._parse_context("1M"), 1_000_000)
        self.assertIsNone(cc._parse_context("unknown"))

    def test_pulls_units(self) -> None:
        self.assertEqual(cc._parse_pulls("121.8M"), 121_800_000)
        self.assertEqual(cc._parse_pulls("128K"), 128_000)
        self.assertEqual(cc._parse_pulls("93"), 93)


class QueryCatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.items = [
            {"family": "a", "name": "alpha", "description": "chat", "pulls": 100,
             "pulls_text": "100", "updated_text": "1 day ago", "updated_utc": "u1",
             "capabilities": ["tools", "thinking"], "capability_labels": [],
             "parameter_tags": ["8b"], "video_editing": cc.UNPUBLISHED,
             "composite_score": cc.UNPUBLISHED, "source_url": "u1", "tags_count": 2},
            {"family": "b", "name": "beta", "description": "embed", "pulls": 500,
             "pulls_text": "500", "updated_text": "2 days ago", "updated_utc": "u2",
             "capabilities": ["embedding"], "capability_labels": [],
             "parameter_tags": [], "video_editing": cc.UNPUBLISHED,
             "composite_score": cc.UNPUBLISHED, "source_url": "u2", "tags_count": 1},
            {"family": "c", "name": "gamma", "description": "vision chat", "pulls": 300,
             "pulls_text": "300", "updated_text": "3 days ago", "updated_utc": "u3",
             "capabilities": ["vision"], "capability_labels": [],
             "parameter_tags": ["4b"], "video_editing": cc.UNPUBLISHED,
             "composite_score": cc.UNPUBLISHED, "source_url": "u3", "tags_count": 3},
        ]
        self.details = {"a": {"versions": [{"context": 40000, "size_gb": 5.2}]}}

    def test_sort_by_pulls_descending(self) -> None:
        result = cc.query_catalog(self.items, sort_by="pulls", descending=True)
        self.assertEqual([r["name"] for r in result["rows"]], ["beta", "gamma", "alpha"])

    def test_sort_by_context_uses_official_detail(self) -> None:
        result = cc.query_catalog(self.items, sort_by="context", descending=True,
                                  details=self.details)
        self.assertEqual(result["rows"][0]["name"], "alpha")
        self.assertEqual(result["rows"][0]["context"], 40000)
        self.assertIsNone(result["rows"][1]["context"])

    def test_pagination(self) -> None:
        result = cc.query_catalog(self.items, page_size=2, page=2)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["rows"][0]["name"], "alpha")

    def test_capability_filter(self) -> None:
        result = cc.query_catalog(self.items, capabilities=["tools"])
        self.assertEqual([r["name"] for r in result["rows"]], ["alpha"])

    def test_keyword_and_installed_filter(self) -> None:
        result = cc.query_catalog(self.items, keyword="chat", installed={"a"})
        self.assertEqual([r["name"] for r in result["rows"]], ["gamma", "alpha"])
        by_name = {r["name"]: r for r in result["rows"]}
        self.assertTrue(by_name["alpha"]["installed"])
        self.assertFalse(by_name["gamma"]["installed"])
        only = cc.query_catalog(self.items, installed={"a"}, only_installed=True)
        self.assertEqual([r["name"] for r in only["rows"]], ["alpha"])

    def test_unpublished_fields_survive_query(self) -> None:
        result = cc.query_catalog(self.items)
        for row in result["rows"]:
            self.assertEqual(row["video_editing"], cc.UNPUBLISHED)
            self.assertEqual(row["composite_score"], cc.UNPUBLISHED)


class ImportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="catalog_import_"))
        self.models = self.tmp / "models.json"
        self.records = self.tmp / "imports.json"
        self.models.write_text(json.dumps([
            {"id": "existing:8b", "name": "existing:8b", "vendor": "Ollama",
             "future_field": "keep-me"}
        ], ensure_ascii=False), encoding="utf-8")

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_workbuddy_import_appends_and_preserves_unknown(self) -> None:
        with mock.patch.object(cc, "WORKBUDDY_MODELS", self.models), \
             mock.patch.object(cc, "IMPORT_FILE", self.records), \
             mock.patch.object(cc, "WORKBUDDY_MODELS.with_suffix",
                               lambda _self, s: self.tmp / "models.bak",
                               create=True):
            result = cc.import_to_workbuddy("qwen3:8b", context=40000,
                                            capabilities=["tools", "thinking"])
        self.assertEqual(result["state"], cc.STATE_IMPORTED)
        data = json.loads(self.models.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["future_field"], "keep-me")
        added = data[1]
        self.assertEqual(added["id"], "qwen3:8b")
        self.assertEqual(added["vendor"], "Ollama")
        self.assertTrue(added["supportsToolCall"])
        self.assertTrue(added["supportsReasoning"])
        self.assertFalse(added["supportsImages"])
        self.assertEqual(added["maxInputTokens"], 40000)

    def test_duplicate_returns_duplicate_without_change(self) -> None:
        with mock.patch.object(cc, "WORKBUDDY_MODELS", self.models):
            result = cc.import_to_workbuddy("existing:8b")
        self.assertEqual(result["state"], cc.STATE_DUPLICATE)
        self.assertEqual(len(json.loads(self.models.read_text(encoding="utf-8"))), 1)

    def test_missing_context_uses_conservative_default(self) -> None:
        with mock.patch.object(cc, "WORKBUDDY_MODELS", self.models):
            result = cc.import_to_workbuddy("qwen3:4b")
        entry = json.loads(self.models.read_text(encoding="utf-8"))[-1]
        self.assertEqual(entry["maxInputTokens"], 4096)
        self.assertEqual(result["state"], cc.STATE_IMPORTED)

    def test_invalid_model_rejected(self) -> None:
        result = cc.import_to_workbuddy("notag")
        self.assertEqual(result["state"], cc.STATE_FAILED)

    def test_doubao_is_honestly_unsupported(self) -> None:
        with mock.patch.object(cc, "IMPORT_FILE", self.records):
            result = cc.import_model("doubao", "qwen3:8b")
        self.assertEqual(result["state"], cc.STATE_UNSUPPORTED)
        self.assertIn("官方公开渠道未提供", result["message"])
        data = json.loads(self.models.read_text(encoding="utf-8"))
        self.assertEqual([e["id"] for e in data], ["existing:8b"])  # 豆包不得写入

    def test_unknown_target_fails(self) -> None:
        result = cc.import_model("unknown-app", "qwen3:8b")
        self.assertEqual(result["state"], cc.STATE_FAILED)

    def test_import_status_roundtrip(self) -> None:
        with mock.patch.object(cc, "IMPORT_FILE", self.records):
            cc.import_model("doubao", "qwen3:8b")
            records = cc.import_status("qwen3:8b")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["target"], "doubao")
        self.assertEqual(records[0]["state"], cc.STATE_UNSUPPORTED)


class InstallHelpersTest(unittest.TestCase):
    def setUp(self) -> None:
        import shutil
        self.tmp = Path(tempfile.mkdtemp(prefix="catalog_install_helpers_"))

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_official_hints_use_local_cache_only(self) -> None:
        catalog_file = self.tmp / "catalog-models.json"
        detail_file = self.tmp / "catalog-details.json"
        catalog_file.write_text(json.dumps({"items": [
            {"family": "qwen3", "capabilities": ["tools", "thinking"]}]}),
            encoding="utf-8")
        detail_file.write_text(json.dumps({"qwen3": {"versions": [
            {"context": 40000}, {"context": 256000}]}}), encoding="utf-8")
        with mock.patch.object(cc, "MODEL_FILE", catalog_file), \
             mock.patch.object(cc, "DETAIL_CACHE", detail_file):
            caps, context = cc.official_hints_for_model("qwen3:8b")
        self.assertEqual(caps, ["tools", "thinking"])
        self.assertEqual(context, 256000)

    def test_workbuddy_has_model_checks_generated_library(self) -> None:
        models = self.tmp / "models.json"
        models.write_text(json.dumps([
            {"id": "qwen3:8b", "name": "qwen3:8b"}]), encoding="utf-8")
        with mock.patch.object(cc, "WORKBUDDY_MODELS", models):
            self.assertTrue(cc.workbuddy_has_model("qwen3:8b"))
            self.assertFalse(cc.workbuddy_has_model("qwen3:4b"))


class HardwareFitTest(unittest.TestCase):
    def test_known_q4_table_is_used_first(self) -> None:
        req = cc.estimate_model_requirement(
            {"family": "qwen3", "parameter_tags": ["8b"]})
        self.assertTrue(req["ok"])
        self.assertEqual(req["min_gb"], 7.0)
        self.assertEqual(req["smallest"]["source"], "项目 Q4 估算表")
        self.assertEqual(cc.format_requirement(req), "≈7 GB（8b）")

    def test_unknown_family_uses_parameter_estimate(self) -> None:
        req = cc.estimate_model_requirement(
            {"family": "unlisted", "parameter_tags": ["7b"]})
        self.assertEqual(req["min_gb"], 6.0)
        self.assertEqual(req["smallest"]["source"], "按参数规模推算")
        self.assertIn("非官方发布", req["basis"])

    def test_range_and_largest_fit(self) -> None:
        req = cc.estimate_model_requirement(
            {"family": "qwen3", "parameter_tags": ["0.6b", "8b", "32b"]})
        self.assertEqual(req["min_gb"], 1.0)
        self.assertEqual(req["max_gb"], 22.0)
        budget = {"total_gb": 30, "fast_gb": 8}
        fit = cc.match_requirement(req, budget)
        self.assertEqual(fit["level"], "可用")
        self.assertEqual(fit["fit_tag"], "32b")
        self.assertIn("部分卸载", fit["reason"])

    def test_insufficient_and_unknown(self) -> None:
        req = cc.estimate_model_requirement(
            {"family": "qwen3", "parameter_tags": ["8b"]})
        self.assertEqual(cc.match_requirement(req, {"total_gb": 5})["level"], "不足")
        self.assertEqual(cc.match_requirement(req, {})["level"], "无法估算")
        unknown = cc.estimate_model_requirement({"family": "mystery"})
        self.assertFalse(unknown["ok"])
        self.assertEqual(cc.format_requirement(unknown), cc.UNPUBLISHED)

    def test_match_all_models_covers_every_family(self) -> None:
        items = [
            {"family": "a", "parameter_tags": ["4b"]},
            {"family": "b", "parameter_tags": ["70b"]},
        ]
        result = cc.match_all_models(
            items, {"ram_gb": 32, "max_reported_vram_gb": 8})
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["fits"]["a"]["match"]["level"], "推荐")
        self.assertEqual(result["fits"]["b"]["match"]["level"], "不足")


if __name__ == "__main__":
    unittest.main()
