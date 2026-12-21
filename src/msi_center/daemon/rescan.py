"""Coalesced, tracked async rescan coordinator for the daemon."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from msi_center.core.errors import BackendError
from msi_center.core.service import DaemonService

logger = logging.getLogger("msi_center.daemon.rescan")


class RescanCoordinator:
    def __init__(self, service: DaemonService, min_interval: float = 0.25) -> None:
        self._service = service
        self._min_interval = min_interval
        self._task: asyncio.Task[dict[str, Any]] | None = None
        self._pending = False
        self._closed = False
        self._last_finished: float | None = None
        self._last_result: dict[str, Any] | None = None

    async def request(self) -> dict[str, Any]:
        """D-Bus Rescan: coalesce with any running/background cycle and await it."""
        if self._closed:
            raise BackendError("rescan coordinator is closed")
        if self._task is None or self._task.done():
            now = asyncio.get_running_loop().time()
            if (
                self._last_finished is not None
                and now - self._last_finished < self._min_interval
                and self._last_result is not None
            ):
                return self._last_result
            self._pending = True
            self._task = asyncio.create_task(self._run())
        else:
            self._pending = True
        return await asyncio.shield(self._task)

    def request_background(self) -> None:
        """Schedule a rescan from signal/udev/logind handlers (event-loop thread)."""
        if self._closed:
            return
        self._pending = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def _run(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        while self._pending and not self._closed:
            self._pending = False
            snapshot = await asyncio.to_thread(self._service.collect_snapshot_data)
            result = await asyncio.to_thread(self._service.apply_snapshot, snapshot)
            if result.get("changed"):
                post = getattr(self._service, "process_post_snapshot", None)
                if callable(post):
                    try:
                        await post()
                    except Exception:
                        logger.exception("post-snapshot processing failed")
        self._last_result = result
        self._last_finished = asyncio.get_running_loop().time()
        return result

    async def close(self) -> None:
        self._closed = True
        self._pending = False
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
