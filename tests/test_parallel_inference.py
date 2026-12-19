#!/usr/bin/env python3
"""并行推理隔离测试：Mock HTTP / Mock chat_once，无真实网络与模型。"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import parallel_inference as pi  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._raw


class ParallelInferenceTest(unittest.TestCase):
    def test_chat_once_parses_response_and_builds_payload(self) -> None:
        captured: dict[str, object] = {}

        def fake_urlopen(request: object, timeout: int | None = None) -> FakeResponse:
            captured["payload"] = json.loads(request.data.decode("utf-8"))  # type: ignore[attr-defined]
            captured["timeout"] = timeout
            return FakeResponse({"message": {"content": "你好"}, "done": True})

        with mock.patch.object(pi.urllib.request, "urlopen", fake_urlopen):
            result = pi.chat_once("qwen3:8b", "你好吗", timeout=9)
        self.assertEqual(result.state, pi.STATE_DONE)
        self.assertEqual(result.text, "你好")
        self.assertEqual(captured["payload"], {
            "model": "qwen3:8b",
            "messages": [{"role": "user", "content": "你好吗"}],
            "stream": False,
        })
        self.assertEqual(captured["timeout"], 9)

    def test_chat_once_reports_timeout_and_http_error(self) -> None:
        with mock.patch.object(pi.urllib.request, "urlopen", side_effect=TimeoutError("slow")):
            timed_out = pi.chat_once("m", "p", timeout=1)
        self.assertEqual(timed_out.state, pi.STATE_TIMEOUT)
        self.assertIn("slow", timed_out.error)

        error = urllib.error.HTTPError("url", 503, "unavailable", {}, None)
        with mock.patch.object(pi.urllib.request, "urlopen", side_effect=error):
            failed = pi.chat_once("m", "p")
        self.assertEqual(failed.state, pi.STATE_FAILED)
        self.assertIn("503", failed.error)

    def test_single_model_uses_one_request(self) -> None:
        calls: list[str] = []

        def fake_chat(model: str, prompt: str, **_kwargs: object) -> pi.InferenceResult:
            calls.append(model)
            return pi.InferenceResult(model, pi.STATE_DONE, text="single")

        with mock.patch.object(pi, "chat_once", fake_chat):
            run = pi.run_parallel("p", ["m1"], max_workers=4)
        self.assertEqual(calls, ["m1"])
        self.assertEqual(run.models, ["m1"])
        self.assertEqual(run.results["m1"].text, "single")
        self.assertEqual(run.state, pi.STATE_DONE)

    def test_concurrency_is_bounded_and_events_emitted(self) -> None:
        lock = threading.Lock()
        active = 0
        peak = 0
        events: list[tuple[str, str]] = []

        def fake_chat(model: str, prompt: str, **_kwargs: object) -> pi.InferenceResult:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.05)
                return pi.InferenceResult(model, pi.STATE_DONE, text=model)
            finally:
                with lock:
                    active -= 1

        with mock.patch.object(pi, "chat_once", fake_chat):
            run = pi.run_parallel(
                "p", [f"m{i}" for i in range(6)], max_workers=4,
                on_event=lambda model, result: events.append((model, result.state)),
            )
        self.assertLessEqual(peak, 4)
        self.assertGreaterEqual(peak, 2)
        self.assertEqual(len(run.results), 6)
        self.assertTrue(all(r.state == pi.STATE_DONE for r in run.results.values()))
        self.assertEqual(len(events), 12)  # 每模型 running + done

    def test_single_failure_does_not_break_other_models(self) -> None:
        def fake_chat(model: str, prompt: str, **_kwargs: object) -> pi.InferenceResult:
            if model == "bad":
                return pi.InferenceResult(model, pi.STATE_FAILED, error="boom")
            return pi.InferenceResult(model, pi.STATE_DONE, text="ok")

        with mock.patch.object(pi, "chat_once", fake_chat):
            run = pi.run_parallel("p", ["good1", "bad", "good2"], max_workers=3)
        self.assertEqual(run.results["bad"].state, pi.STATE_FAILED)
        self.assertEqual(run.results["good1"].text, "ok")
        self.assertEqual(run.results["good2"].text, "ok")
        self.assertEqual(run.state, pi.STATE_DONE)

    def test_cancel_event_stops_before_dispatch(self) -> None:
        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(pi, "chat_once", side_effect= AssertionError("不可调用")):
            run = pi.run_parallel("p", ["m1", "m2"], cancel_event=cancel)
        self.assertEqual(run.state, pi.STATE_CANCELLED)
        self.assertTrue(all(r.state == pi.STATE_CANCELLED for r in run.results.values()))


if __name__ == "__main__":
    unittest.main()
