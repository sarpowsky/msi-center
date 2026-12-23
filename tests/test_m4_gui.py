from __future__ import annotations

import asyncio
import os
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from msi_center.clients.dbus_client import DaemonClient
from msi_center.clients.gui.bridge import BridgeModuleController, DaemonGuiBridge
from msi_center.modules.battery import BatteryModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule


def _wait_until(predicate: Any, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    app = QApplication.instance()
    while not predicate() and time.time() < deadline:
        if app is not None:
            app.processEvents()
        time.sleep(0.01)
    assert predicate()


def test_bridge_module_controller_roundtrip_and_external_signal(
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(
        healthy_root,
        modules=[PerformanceModule(), BatteryModule(), SystemModule()],
    )
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        controller = BridgeModuleController(bridge, "performance")
        states: list[dict[str, Any]] = []
        availability: list[tuple[bool, str | None]] = []
        controller.subscribe_state(states.append)
        controller.subscribe_availability(
            lambda available, reason: availability.append((available, reason))
        )
        initial = controller.refresh().result(timeout=5)
        assert initial["settings"]["shift_mode"] == "comfort"

        updated = controller.apply({"shift_mode": "sport"}, False).result(timeout=5)
        assert updated["result"]["applied"] == {"shift_mode": "sport"}
        assert updated["result"]["verification"] == "read_back"
        assert updated["state"]["settings"]["shift_mode"] == "sport"

        async def external_apply() -> None:
            client = await DaemonClient.connect(private_bus)
            try:
                await client.apply("performance", {"shift_mode": "eco"}, {})
            finally:
                await client.close()

        asyncio.run(external_apply())
        _wait_until(
            lambda: bool(states) and states[-1].get("settings", {}).get("shift_mode") == "eco"
        )

        base = healthy_root / "sys/devices/platform/msi-ec"
        for name in (
            "available_shift_modes",
            "shift_mode",
            "available_fan_modes",
            "fan_mode",
            "cooler_boost",
        ):
            (base / name).unlink()

        async def external_rescan() -> None:
            client = await DaemonClient.connect(private_bus)
            try:
                await client.rescan()
            finally:
                await client.close()

        asyncio.run(external_rescan())
        _wait_until(
            lambda: bool(availability)
            and availability[-1] == (False, "msi_ec_attributes_missing")
        )
    finally:
        bridge.close()


def test_bridge_controller_refreshes_schema_on_device_change(
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(
        healthy_root,
        modules=[PerformanceModule(), SystemModule()],
    )
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        controller = BridgeModuleController(bridge, "performance")
        schema_events: list[dict[str, Any]] = []
        availability: list[tuple[bool, str | None]] = []
        controller.subscribe_schema(schema_events.append)
        controller.subscribe_availability(
            lambda available, reason: availability.append((available, reason))
        )
        path = healthy_root / "sys/devices/platform/msi-ec/available_fan_modes"
        path.write_text("auto\nsilent\n", encoding="utf-8")

        async def external_rescan() -> None:
            client = await DaemonClient.connect(private_bus)
            try:
                await client.rescan()
            finally:
                await client.close()

        asyncio.run(external_rescan())
        _wait_until(
            lambda: bool(schema_events)
            and any(
                item.get("key") == "fan_mode" and item.get("choices") == ["auto", "silent"]
                for item in schema_events[-1].get("settings", [])
            )
        )
        _wait_until(lambda: bool(availability) and availability[-1] == (True, None))
    finally:
        bridge.close()


class _StaticFutureBridge:
    def __init__(self, modules: list[dict[str, Any]], schema: dict[str, Any]) -> None:
        self._modules = modules
        self._schema = schema
        self.listeners: list[Any] = []

    def add_listener(self, callback: Any) -> None:
        self.listeners.append(callback)

    @staticmethod
    def _future(value: Any) -> Future[Any]:
        future: Future[Any] = Future()
        future.set_result(value)
        return future

    def get_state(self, module: str) -> Future[Any]:
        return self._future({"status": "degraded"})

    def get_schema(self, module: str) -> Future[Any]:
        return self._future(self._schema)

    def list_modules(self) -> Future[Any]:
        return self._future(self._modules)


def test_bridge_controller_treats_degraded_module_as_available() -> None:
    bridge = _StaticFutureBridge(
        [{"id": "system", "status": "degraded", "reason": "telemetry_unavailable"}],
        {"settings": []},
    )
    controller = BridgeModuleController(bridge, "system")  # type: ignore[arg-type]
    availability: list[tuple[bool, str | None]] = []
    controller.subscribe_availability(
        lambda available, reason: availability.append((available, reason))
    )
    controller._refresh_from_daemon()
    assert availability == [(True, None)]
