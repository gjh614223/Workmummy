#!/usr/bin/env python3
"""生命周期捆绑单元测试：启动拉起对方、看门狗触发、停止摘除心跳。

全程用临时目录隔离状态文件，不启动真实子进程/窗口。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import bundle_lifecycle as bl  # noqa: E402


class BundleLifecycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._orig_root = bl._ROOT
        self._orig_state = dict(bl._state)
        bl._ROOT = self.root
        bl._state = {"stop": None, "threads": []}
        os.environ.pop("WORKMUMMY_NO_BUNDLE", None)

    def tearDown(self) -> None:
        evt = bl._state.get("stop")
        if evt is not None:
            evt.set()
        for t in bl._state.get("threads", []):
            if t.is_alive() and t is not threading.current_thread():
                t.join(timeout=1.5)
        bl._ROOT = self._orig_root
        bl._state = self._orig_state
        os.environ.pop("WORKMUMMY_NO_BUNDLE", None)
        self._tmp.cleanup()

    def test_start_writes_own_pid_and_spawns_missing_peer(self) -> None:
        spawned = []
        bl.start("deck", spawn_peer=lambda: spawned.append("cat"),
                 on_peer_gone=None, grace=60.0, interval=0.05)
        try:
            own = bl._read("deck")
            self.assertIsNotNone(own)
            self.assertEqual(own["pid"], os.getpid())
            self.assertEqual(spawned, ["cat"])
        finally:
            bl.stop("deck")

    def test_start_does_not_spawn_live_peer(self) -> None:
        bl._write("cat", os.getpid(), time.time())
        spawned = []
        bl.start("deck", spawn_peer=lambda: spawned.append("cat"),
                 on_peer_gone=None, grace=60.0, interval=0.05)
        try:
            self.assertEqual(spawned, [])
        finally:
            bl.stop("deck")

    def test_watchdog_fires_when_peer_disappears(self) -> None:
        # 对方心跳存在时先启动，再删除，看门狗应在宽限期后触发。
        bl._write("cat", os.getpid(), time.time())
        fired = threading.Event()
        bl.start("deck", spawn_peer=None,
                 on_peer_gone=fired.set, grace=0.0, interval=0.05)
        bl._path("cat").unlink(missing_ok=True)
        self.assertTrue(fired.wait(timeout=2.0), "对方消失后看门狗未触发退出")
        bl.stop("deck")

    def test_watchdog_does_not_fire_for_live_peer(self) -> None:
        fired = threading.Event()
        keeper = threading.Event()

        def keep_alive() -> None:
            while not keeper.wait(0.05):
                bl._write("cat", os.getpid(), time.time())

        th = threading.Thread(target=keep_alive, daemon=True)
        th.start()
        bl.start("deck", spawn_peer=None,
                 on_peer_gone=fired.set, grace=0.0, interval=0.05)
        try:
            self.assertFalse(fired.wait(timeout=0.6), "对方存活时误触发退出")
        finally:
            keeper.set()
            bl.stop("deck")

    def test_stop_removes_own_state_file(self) -> None:
        bl.start("cat", spawn_peer=None, on_peer_gone=None,
                 grace=60.0, interval=0.05)
        self.assertTrue(bl._path("cat").exists())
        bl.stop("cat")
        self.assertFalse(bl._path("cat").exists())
        self.assertIsNone(bl._state.get("stop"))

    def test_disabled_by_env(self) -> None:
        os.environ["WORKMUMMY_NO_BUNDLE"] = "1"
        spawned = []
        ok = bl.start("deck", spawn_peer=lambda: spawned.append("cat"),
                      on_peer_gone=None)
        self.assertFalse(ok)
        self.assertEqual(spawned, [])
        self.assertFalse(bl._path("deck").exists())

    def test_is_fresh_rejects_stale_and_dead(self) -> None:
        bl._write("cat", 99999999, time.time())
        self.assertFalse(bl.is_fresh("cat"), "死 PID 不应判为存活")
        bl._write("cat", os.getpid(), time.time() - 120)
        self.assertFalse(bl.is_fresh("cat"), "过期心跳不应判为存活")
        bl._write("cat", os.getpid(), time.time())
        self.assertTrue(bl.is_fresh("cat"))

    def test_request_quit_all_fires_watchdog_immediately(self) -> None:
        # 即便在 grace 宽限期内，退出信号也应立即触发（不必等心跳过期）。
        bl._write("cat", os.getpid(), time.time())
        fired = threading.Event()
        bl.start("deck", spawn_peer=None,
                 on_peer_gone=fired.set, grace=60.0, interval=0.05)
        self.assertTrue(bl.request_quit_all())
        self.assertTrue(fired.wait(timeout=1.0),
                        "退出信号未在宽限期内立即触发看门狗")
        bl.stop("deck")

    def test_start_clears_stale_quit_flag(self) -> None:
        bl.request_quit_all()
        self.assertTrue(bl._quit_requested())
        # 对方心跳存活，排除「对方消失」触发的干扰，仅检验残留 flag 被清理。
        bl._write("cat", os.getpid(), time.time())
        fired = threading.Event()
        bl.start("deck", spawn_peer=None,
                 on_peer_gone=fired.set, grace=0.0, interval=0.05)
        self.assertFalse(bl._quit_requested(), "启动应清理残留退出信号")
        self.assertFalse(fired.wait(timeout=0.4),
                         "残留信号被清理后不应触发退出")
        bl.stop("deck")

    def test_disabled_blocks_quit_signal(self) -> None:
        os.environ["WORKMUMMY_NO_BUNDLE"] = "1"
        self.assertFalse(bl.request_quit_all())
        self.assertFalse(bl._quit_requested())

    def test_idempotent_start(self) -> None:
        bl.start("deck", spawn_peer=None, on_peer_gone=None,
                 grace=60.0, interval=0.05)
        spawned = []
        self.assertTrue(bl.start("deck", spawn_peer=lambda: spawned.append("x"),
                                 on_peer_gone=None))
        self.assertEqual(spawned, [], "重复 start 不应再次拉起对方")
        bl.stop("deck")


if __name__ == "__main__":
    unittest.main()
