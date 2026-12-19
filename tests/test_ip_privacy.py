import ast
import asyncio
import queue
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from config import load, save


class TestIPPrivacy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "app.py"
        selected = {"permitted_ip_fetch", "refresh_ips", "reset_ip_history"}
        parsed = ast.parse(path.read_text(encoding="utf-8"))
        module = ast.Module(body=[node for node in parsed.body if getattr(node, "name", None) in selected],
                            type_ignores=[])
        self.state = dict(asyncio=asyncio, queue=queue, socket=socket, ip_lock=asyncio.Lock(),
                          events=queue.Queue(), ip_permission=None, log=Mock(), ip_pending=False,
                          check_warp=AsyncMock(return_value=True), refresh_mode=AsyncMock(),
                          current_health_key=Mock(return_value=("proxy",)),
                          proxy=SimpleNamespace(upstream=True, server=SimpleNamespace(
                              sockets=[SimpleNamespace(getsockname=lambda: ("127.0.0.1", 8080))])),
                          warp_mode="proxy", warp_status="connected", mode_is_local_proxy=lambda mode: mode == "proxy",
                          connection_epoch=0, fetch_ip_via_proxy=Mock())
        exec(compile(module, str(path), "exec"), self.state)

    async def test_disabled_does_not_even_begin_diagnostics(self):
        await self.state["refresh_ips"]()
        self.state["check_warp"].assert_not_called()
        self.assertTrue(self.state["events"].empty())

    async def test_result_is_discarded_after_opt_out_and_new_opt_in(self):
        self.state["ip_permission"] = object()
        task_loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()

        def fetch(*args):
            task_loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("test timed out waiting for opt-out")
            return "203.0.113.1"

        self.state["fetch_ip_via_proxy"].side_effect = fetch
        task = asyncio.create_task(self.state["refresh_ips"]())
        try:
            await asyncio.wait_for(started.wait(), 3)
            self.state["ip_permission"] = None
            self.state["reset_ip_history"]()
            self.state["ip_permission"] = object()
        finally:
            release.set()
        await task
        events = self.state["events"]
        kinds = []
        while not events.empty():
            kinds.append(events.get_nowait()[0])
        self.assertEqual(kinds, ["ip_busy", "ip_busy"])
        self.assertEqual(self.state["session_ips"], {"ipv4": None, "ipv6": None})

    async def test_stale_worker_cannot_begin_request(self):
        fetch = Mock()
        self.state["ip_permission"] = object()
        self.state["permitted_ip_fetch"](object(), fetch)
        fetch.assert_not_called()


class TestIPPrivacyConfig(unittest.TestCase):
    def test_explicit_setting_persists_but_legacy_config_defaults_off(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "config.json")
            path.write_text('{"port": 8888}')
            settings = load(path)
            self.assertIs(settings["external_ip_checks"], False)
            for value in (True, False):
                settings["external_ip_checks"] = value
                save(settings, path)
                self.assertIs(load(path)["external_ip_checks"], value)

    def test_non_boolean_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "config.json")
            path.write_text('{"external_ip_checks": "false"}')
            with self.assertRaises(ValueError):
                load(path)
