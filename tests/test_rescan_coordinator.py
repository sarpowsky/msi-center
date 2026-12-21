from __future__ import annotations

import asyncio
from typing import Any

from msi_center.daemon.rescan import RescanCoordinator


class _FakeService:
    def __init__(self) -> None:
        self.collect_calls = 0
        self.applied: list[str] = []

    def collect_snapshot_data(self) -> str:
        self.collect_calls += 1
        return f"snap-{self.collect_calls}"

    def apply_snapshot(self, snapshot: str) -> dict[str, Any]:
        self.applied.append(snapshot)
        return {"changed": False, "modules": {}}


def test_rescan_coordinator_coalesces_background_requests_and_closes() -> None:
    async def scenario() -> None:
        service = _FakeService()
        coordinator = RescanCoordinator(service, min_interval=0.0)  # type: ignore[arg-type]
        coordinator.request_background()
        coordinator.request_background()
        coordinator.request_background()
        result = await coordinator.request()
        assert result == {"changed": False, "modules": {}}
        assert 1 <= service.collect_calls <= 2
        assert len(service.applied) == service.collect_calls
        await coordinator.close()
        assert coordinator._task is None

    asyncio.run(scenario())


def test_rescan_coordinator_serializes_background_runs() -> None:
    async def scenario() -> None:
        service = _FakeService()
        coordinator = RescanCoordinator(service, min_interval=0.0)  # type: ignore[arg-type]
        coordinator.request_background()
        await asyncio.sleep(0.05)
        assert service.collect_calls >= 1
        coordinator.request_background()
        await asyncio.sleep(0.05)
        assert service.collect_calls >= 2
        await coordinator.close()

    asyncio.run(scenario())
