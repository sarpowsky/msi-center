"""Periodic telemetry polling task for the daemon."""

from __future__ import annotations

import asyncio
import logging

from msi_center.core.service import DaemonService

DEFAULT_TELEMETRY_INTERVAL = 1.0


class TelemetryPoller:
    def __init__(
        self,
        service: DaemonService,
        interval: float = DEFAULT_TELEMETRY_INTERVAL,
    ) -> None:
        if interval <= 0:
            raise ValueError("telemetry interval must be positive")
        self._service = service
        self._interval = float(interval)
        self._task: asyncio.Task[None] | None = None
        self._logger = logging.getLogger("msi_center.daemon.telemetry")

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _poll_once(self) -> None:
        snapshot, generation = await asyncio.to_thread(
            self._service.collect_telemetry_data
        )
        result = await asyncio.to_thread(
            self._service.apply_telemetry, snapshot, generation
        )
        if isinstance(result, dict) and result.get("changed"):
            post = getattr(self._service, "process_post_snapshot", None)
            if callable(post):
                try:
                    await post()
                except Exception:
                    self._logger.exception("post-snapshot processing failed")

    async def _run(self) -> None:
        while True:
            try:
                await self._poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._logger.exception("telemetry poll failed")
            await asyncio.sleep(self._interval)
