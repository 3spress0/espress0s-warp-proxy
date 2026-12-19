import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, Mock

from managed_processes import stop_selected


class ManagedProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_children_individual_stop(self):
        children = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
                    for _ in range(2)]
        try:
            def alive():
                return [p for p in children if p.poll() is None]

            def kill(process):
                process.terminate()
                process.wait(timeout=5)
                return True

            cleanup = AsyncMock()
            self.assertEqual(await stop_selected(children[0], alive, kill, cleanup), "stopped")
            self.assertIsNotNone(children[0].poll())
            self.assertIsNone(children[1].poll())
            cleanup.assert_awaited_once()
            self.assertEqual(await stop_selected(children[0], alive, kill, cleanup), "missing")
        finally:
            for process in children:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)

    async def test_stale_handle_and_failed_kill_do_not_cleanup(self):
        selected, other = Mock(pid=42), Mock(pid=42)
        cleanup = AsyncMock()
        kill = Mock(return_value=False)
        self.assertEqual(await stop_selected(selected, lambda: [other], kill, cleanup), "missing")
        kill.assert_not_called()
        self.assertEqual(await stop_selected(selected, lambda: [selected], kill, cleanup), "failed")
        cleanup.assert_not_awaited()
