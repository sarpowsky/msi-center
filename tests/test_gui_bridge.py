from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from msi_center.clients.dbus_client import DaemonClient
from msi_center.clients.gui.bridge import BridgeLightingController, DaemonGuiBridge
from msi_center.modules.lighting import LightingModule


class FakeTransport:
    def __init__(self) -> None:
        self.packets: list[bytes] = []
        self.closed = False

    def send_feature_report(self, data: bytes) -> int:
        self.packets.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


def _wait_for(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.time() + timeout
    while not predicate() and time.time() < deadline:
        time.sleep(0.02)
    assert predicate()


def test_gui_bridge_lists_modules_gets_state_and_applies(
    private_bus: str,
    reference_root: Path,
    daemon_thread_factory,
) -> None:
    transport = FakeTransport()
    module = LightingModule(transport_factory=lambda vid, pid: transport)
    daemon_thread_factory(reference_root, modules=[module])

    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        modules = bridge.list_modules().result(timeout=5)
        assert any(item["id"] == "lighting" for item in modules)
        state = bridge.get_state("lighting").result(timeout=5)
        assert state == {"known": False, "unverified": True, "settings": None}

        controller = BridgeLightingController(bridge)
        updated = controller.apply({"effect": "off", "zone_mask": 15}, True).result(
            timeout=5
        )
        assert updated["known"] is True
        assert updated["settings"]["effect"] == "off"
        assert len(transport.packets) == 3
    finally:
        bridge.close()


def test_gui_bridge_close_cancels_pending_tasks(
    private_bus: str,
    reference_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(reference_root, modules=[])
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    pending = bridge.submit(lambda client: asyncio.sleep(30))
    time.sleep(0.05)
    started = time.monotonic()
    bridge.close()
    assert time.monotonic() - started < 3.0
    assert pending.done()


def test_bridge_controller_receives_external_signals_and_device_changes(
    private_bus: str,
    reference_root: Path,
    daemon_thread_factory,
) -> None:
    transport = FakeTransport()
    module = LightingModule(transport_factory=lambda vid, pid: transport)
    daemon_thread_factory(reference_root, modules=[module])
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        controller = BridgeLightingController(bridge)
        state_events: list[dict[str, Any]] = []
        availability: list[tuple[bool, str | None]] = []
        controller.subscribe_state(state_events.append)
        controller.subscribe_availability(
            lambda available, reason: availability.append((available, reason))
        )

        async def external_apply() -> None:
            client = await DaemonClient.connect(private_bus)
            try:
                await client.apply("lighting", {"effect": "off"}, {})
            finally:
                await client.close()

        asyncio.run(external_apply())
        _wait_for(
            lambda: bool(state_events)
            and state_events[-1].get("known") is True
            and state_events[-1].get("settings", {}).get("effect") == "off"
        )

        (reference_root / "sys/class/hidraw/hidraw0/device/uevent").unlink()
        (reference_root / "dev/hidraw0").unlink()

        async def external_rescan() -> None:
            client = await DaemonClient.connect(private_bus)
            try:
                await client.rescan()
            finally:
                await client.close()

        asyncio.run(external_rescan())
        _wait_for(
            lambda: bool(availability)
            and availability[-1] == (False, "hid_controller_missing")
        )
        _wait_for(lambda: state_events[-1].get("known") is False)
    finally:
        bridge.close()
