"""Run an in-process daemon D-Bus server in a background thread for tests."""

from __future__ import annotations

import asyncio
import threading

from msi_center.core.service import DaemonService
from msi_center.daemon.server import DaemonBusServer


class DaemonThreadHandle:
    def __init__(self, service: DaemonService, bus_address: str) -> None:
        self.service = service
        self._bus_address = bus_address
        self._loop = asyncio.new_event_loop()
        self._started = threading.Event()
        self._error: BaseException | None = None
        self._stop_event: asyncio.Event | None = None
        self._thread = threading.Thread(target=self._run, name="msi-center-test-daemon")

    def start(self) -> None:
        self._thread.start()
        if not self._started.wait(timeout=5.0):
            raise RuntimeError("daemon thread did not start")
        if self._error is not None:
            raise RuntimeError(f"daemon thread failed to start: {self._error}") from self._error

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except BaseException as exc:  # pragma: no cover - surfaced in start()
            self._error = exc
            self._started.set()
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    async def _main(self) -> None:
        self._stop_event = asyncio.Event()
        server = DaemonBusServer(self.service, bus_address=self._bus_address)
        try:
            await server.start()
        except BaseException as exc:
            self._error = exc
            self._started.set()
            return
        self._started.set()
        try:
            await self._stop_event.wait()
        finally:
            await server.stop()

    def stop(self) -> None:
        stop_event = self._stop_event
        if stop_event is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(stop_event.set)
        if self._thread.is_alive():
            self._thread.join(timeout=5.0)
