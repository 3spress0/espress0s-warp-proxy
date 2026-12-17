import asyncio
import math


class AutoRotateScheduler:
    def __init__(self, interval, is_connected, active_connections, connection_mode, rotate, report, log,
                 is_busy=lambda: False, tick_seconds=1, retry_seconds=15):
        self.interval = interval
        self.is_connected = is_connected
        self.active_connections = active_connections
        self.connection_mode = connection_mode
        self.rotate = rotate
        self.report = report
        self.log = log
        self.is_busy = is_busy
        self.tick_seconds = tick_seconds
        self.retry_seconds = retry_seconds
        self.enabled = False
        self.task = None
        self.wakeup = None
        self.reset_requested = False
        self.failed = False

    def start(self):
        if self.task is not None and not self.task.done():
            self.enabled = True
            self.reset()
            return
        self.enabled = True
        self.failed = False
        self.reset_requested = False
        self.wakeup = asyncio.Event()
        self.task = asyncio.create_task(self._run())

    def stop(self):
        self.enabled = False
        if self.task is None or self.task.done():
            self.report("Disabled", None)
        elif self.wakeup is not None:
            self.wakeup.set()

    def reset(self):
        if self.enabled and self.wakeup is not None:
            self.reset_requested = True
            self.wakeup.set()

    async def _wait(self, seconds):
        try:
            await asyncio.wait_for(self.wakeup.wait(), timeout=max(0.01, seconds))
        except asyncio.TimeoutError:
            return
        self.wakeup.clear()

    async def _run(self):
        deadline = asyncio.get_running_loop().time() + self.interval
        paused_remaining = None
        failures = 0
        self.report("Waiting", self.interval)
        try:
            while self.enabled:
                if self.reset_requested:
                    self.reset_requested = False
                    deadline = asyncio.get_running_loop().time() + self.interval
                    paused_remaining = None

                if not await self.is_connected():
                    if paused_remaining is None:
                        paused_remaining = max(0, deadline - asyncio.get_running_loop().time())
                    self.report("Paused - WARP disconnected", math.ceil(paused_remaining))
                    await self._wait(self.tick_seconds)
                    continue

                if paused_remaining is not None:
                    deadline = asyncio.get_running_loop().time() + paused_remaining
                    paused_remaining = None

                remaining = deadline - asyncio.get_running_loop().time()
                if remaining > 0:
                    self.report("Waiting", math.ceil(remaining))
                    await self._wait(min(self.tick_seconds, remaining))
                    continue

                if self.is_busy():
                    self.report("Waiting for WARP operation", None)
                    await self._wait(self.tick_seconds)
                    continue

                if self.connection_mode() == "wait":
                    active = self.active_connections()
                    if active is not None and active > 0:
                        self.report("Waiting for idle", active)
                        await self._wait(self.tick_seconds)
                        continue
                    if active is None:
                        self.log("Wait for idle cannot inspect device-wide Full WARP traffic; continuing because no local proxy listener is available.")

                self.report("Rotating", None)
                try:
                    succeeded = bool(await self.rotate())
                except Exception as error:
                    self.log("Automatic WARP rotation failed: " + str(error))
                    succeeded = False

                if not self.enabled:
                    break
                if succeeded:
                    failures = 0
                    deadline = asyncio.get_running_loop().time() + self.interval
                    self.report("Waiting", self.interval)
                    continue

                failures += 1
                if failures >= 2:
                    self.failed = True
                    self.enabled = False
                    self.report("Paused after two failed attempts", None)
                    self.log("Auto Rotate paused after two failed attempts.")
                    break

                self.report("Retrying", self.retry_seconds)
                await self._wait(self.retry_seconds)
        finally:
            if not self.failed and not self.enabled:
                self.report("Disabled", None)
            self.task = None
