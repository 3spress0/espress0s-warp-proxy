import asyncio
import unittest

from auto_rotate import AutoRotateScheduler


class AutoRotateTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_for_idle_before_rotation(self):
        connected = True
        active = 1
        rotated = asyncio.Event()

        async def is_connected():
            return connected

        async def rotate():
            rotated.set()
            return True

        scheduler = AutoRotateScheduler(0.02, is_connected, lambda: active, lambda: "wait",
                                       rotate, lambda *args: None, lambda msg: None, tick_seconds=0.005)
        scheduler.start()
        await asyncio.sleep(0.04)
        self.assertFalse(rotated.is_set())
        active = 0
        await asyncio.wait_for(rotated.wait(), 0.2)
        scheduler.stop()
        await asyncio.sleep(0.01)

    async def test_retry_once_then_pause(self):
        calls = 0
        reports = []

        async def is_connected():
            return True

        async def rotate():
            nonlocal calls
            calls += 1
            return False

        scheduler = AutoRotateScheduler(0.01, is_connected, lambda: 0, lambda: "immediate",
                                       rotate, lambda *args: reports.append(args), lambda msg: None,
                                       tick_seconds=0.002, retry_seconds=0.01)
        scheduler.start()
        for _ in range(100):
            if scheduler.task is None:
                break
            await asyncio.sleep(0.005)
        self.assertEqual(calls, 2)
        self.assertTrue(scheduler.failed)
        self.assertIn("Paused after two failed attempts", [item[0] for item in reports])

    async def test_reset_restarts_countdown(self):
        calls = 0

        async def is_connected():
            return True

        async def rotate():
            nonlocal calls
            calls += 1
            return True

        scheduler = AutoRotateScheduler(0.06, is_connected, lambda: 0, lambda: "immediate",
                                       rotate, lambda *args: None, lambda msg: None, tick_seconds=0.005)
        scheduler.start()
        await asyncio.sleep(0.03)
        scheduler.reset()
        await asyncio.sleep(0.04)
        self.assertEqual(calls, 0)
        await asyncio.sleep(0.04)
        self.assertEqual(calls, 1)
        scheduler.stop()
        await asyncio.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
