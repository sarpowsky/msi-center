from __future__ import annotations

import asyncio
import os
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication, QCheckBox, QComboBox, QSpinBox

from msi_center.clients.dbus_client import DaemonClient
from msi_center.clients.gui.bridge import BridgeModuleController, DaemonGuiBridge
from msi_center.clients.gui.module_page import DashboardPage, SimpleSettingsPage
from msi_center.clients.gui.window import MainWindow
from msi_center.core.errors import NotAuthorizedError
from msi_center.modules.battery import BatteryModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_until(predicate: Any, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    app = QApplication.instance()
    while not predicate() and time.time() < deadline:
        if app is not None:
            app.processEvents()
        time.sleep(0.01)
    assert predicate()


PERFORMANCE_SCHEMA = {
    "settings": [
        {
            "key": "shift_mode",
            "kind": "enum",
            "label": "Shift mode",
            "choices": ["eco", "comfort", "sport", "turbo"],
            "persist": "daemon",
        },
        {
            "key": "cooler_boost",
            "kind": "bool",
            "label": "Cooler Boost",
            "persist": "daemon",
        },
    ]
}
BATTERY_SCHEMA = {
    "settings": [
        {
            "key": "charge_limit",
            "kind": "int",
            "label": "Charge limit",
            "min_value": 0,
            "max_value": 100,
            "unit": "%",
            "persist": "daemon",
        }
    ]
}
PERF_STATE = {
    "available": True,
    "reason": None,
    "settings": {"shift_mode": "comfort", "cooler_boost": False},
    "verification": "read_back",
}
DASHBOARD_STATE = {
    "available": True,
    "status": "available",
    "reason": None,
    "device": {
        "product_name": "Katana 15 B12VGK",
        "board_name": "MS-1585",
        "bios_version": "E1585IMS.10A",
        "msi_ec_fw_version": "15A",
    },
    "temperatures": [
        {"chip": "coretemp", "label": "Package id 0", "value_c": 55, "source": "hwmon7/temp1"}
    ],
    "fans": [
        {
            "chip": "msi_wmi_platform",
            "label": "fan1",
            "value": 3582,
            "unit": "RPM",
            "source": "hwmon4/fan1",
        }
    ],
    "battery": [
        {
            "name": "BAT1",
            "capacity_percent": 75,
            "status": "Discharging",
            "health_percent": 83,
            "charge_limit": 80,
            "charge_start": 70,
        }
    ],
    "performance": {
        "shift_mode": "comfort",
        "fan_mode": "auto",
        "cooler_boost": False,
        "super_battery": False,
    },
    "warnings": [
        {"code": "ec_sys_write_support", "severity": "high", "message": "raw EC writes enabled"}
    ],
}


class FakeModuleController:
    def __init__(
        self,
        next_state: dict[str, Any] | None = None,
        error: str | None = None,
        error_type: type[Exception] = RuntimeError,
        apply_payload: dict[str, Any] | None = None,
    ) -> None:
        self.next_state = next_state or PERF_STATE
        self.error = error
        self.error_type = error_type
        self.apply_payload = apply_payload
        self.calls: list[tuple[dict[str, Any], bool]] = []
        self.refresh_calls = 0
        self.state_callbacks: list[Any] = []
        self.availability_callbacks: list[Any] = []
        self.schema_callbacks: list[Any] = []

    def apply(self, patch: dict[str, Any], save: bool = False) -> Future[dict[str, Any]]:
        self.calls.append((dict(patch), save))
        future: Future[dict[str, Any]] = Future()
        if self.error is not None:
            future.set_exception(self.error_type(self.error))
        elif self.apply_payload is not None:
            future.set_result(self.apply_payload)
        else:
            self.next_state = {**self.next_state, "settings": dict(patch)}
            future.set_result(self.next_state)
        return future

    def refresh(self) -> Future[dict[str, Any]]:
        self.refresh_calls += 1
        future: Future[dict[str, Any]] = Future()
        if self.error is not None:
            future.set_exception(self.error_type(self.error))
        else:
            future.set_result(self.next_state)
        return future

    def subscribe_state(self, callback: Any) -> None:
        self.state_callbacks.append(callback)

    def subscribe_availability(self, callback: Any) -> None:
        self.availability_callbacks.append(callback)

    def subscribe_schema(self, callback: Any) -> None:
        self.schema_callbacks.append(callback)


class DeferredModuleController(FakeModuleController):
    def __init__(self) -> None:
        super().__init__()
        self.futures: list[Future[dict[str, Any]]] = []

    def apply(self, patch: dict[str, Any], save: bool = False) -> Future[dict[str, Any]]:
        self.calls.append((dict(patch), save))
        future: Future[dict[str, Any]] = Future()
        self.futures.append(future)
        return future

    def refresh(self) -> Future[dict[str, Any]]:
        self.refresh_calls += 1
        future: Future[dict[str, Any]] = Future()
        self.futures.append(future)
        return future


def test_simple_settings_page_builds_from_schema_and_applies(qapp: QApplication) -> None:
    controller = FakeModuleController()
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, controller, PERF_STATE)
    combo = page.inputs["shift_mode"]
    assert isinstance(combo, QComboBox)
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "eco",
        "comfort",
        "sport",
        "turbo",
    ]
    assert combo.currentText() == "comfort"
    checkbox = page.inputs["cooler_boost"]
    assert isinstance(checkbox, QCheckBox)
    assert checkbox.isChecked() is False
    assert "shift_mode=comfort" in page.state_label.text()
    assert "cooler_boost=off" in page.state_label.text()

    combo.setCurrentText("turbo")
    checkbox.setChecked(True)
    assert page.build_patch() == {"shift_mode": "turbo", "cooler_boost": True}
    page.apply_btn.click()
    assert controller.calls == [({"shift_mode": "turbo", "cooler_boost": True}, False)]
    assert "applied" in page.status_label.text().lower()
    assert "shift_mode=turbo" in page.state_label.text()
    assert page.apply_btn.isEnabled()

    battery_controller = FakeModuleController(
        next_state={
            "available": True,
            "settings": {"charge_limit": 80},
            "charge_start": 70,
            "charge_start_derived": True,
        }
    )
    battery_page = SimpleSettingsPage(
        "Battery",
        BATTERY_SCHEMA,
        battery_controller,
        {"available": True, "settings": {"charge_limit": 80}, "charge_start": 70},
    )
    spin = battery_page.inputs["charge_limit"]
    assert isinstance(spin, QSpinBox)
    assert spin.minimum() == 0 and spin.maximum() == 100
    assert spin.value() == 80
    assert "derived start threshold=70" in battery_page.state_label.text()
    spin.setValue(65)
    battery_page.apply_btn.click()
    assert battery_controller.calls == [({"charge_limit": 65}, False)]
    assert "charge_limit=65" in battery_page.state_label.text()


def test_simple_settings_error_and_polkit_retry_cancel(qapp: QApplication) -> None:
    failing = FakeModuleController(error="sysfs write failed")
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, failing, PERF_STATE)
    page.inputs["shift_mode"].setCurrentText("turbo")
    page.apply_btn.click()
    assert "error" in page.status_label.text().lower()
    assert "sysfs write failed" in page.status_label.text()
    assert page.apply_btn.isEnabled()

    denied = FakeModuleController(
        error="polkit action denied: org.msicenter.apply",
        error_type=NotAuthorizedError,
    )
    page2 = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, denied, PERF_STATE)
    page2.inputs["shift_mode"].setCurrentText("turbo")
    page2.apply_btn.click()
    assert not page2.polkit_box.isHidden()
    assert "denied" in page2.status_label.text().lower()
    denied.error = None
    page2.retry_btn.click()
    assert len(denied.calls) == 2
    assert denied.calls[0] == denied.calls[1]
    assert page2.polkit_box.isHidden()
    assert "applied" in page2.status_label.text().lower()

    denied2 = FakeModuleController(
        error="polkit action denied: org.msicenter.apply",
        error_type=NotAuthorizedError,
    )
    page3 = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, denied2, PERF_STATE)
    page3.inputs["shift_mode"].setCurrentText("turbo")
    page3.apply_btn.click()
    page3.cancel_btn.click()
    assert page3.polkit_box.isHidden()
    assert "cancel" in page3.status_label.text().lower()
    assert len(denied2.calls) == 1


def test_simple_settings_deferred_deleted_and_external_callbacks(qapp: QApplication) -> None:
    deferred = DeferredModuleController()
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, deferred, PERF_STATE)
    page.inputs["shift_mode"].currentText()
    page.inputs["shift_mode"].setCurrentText("turbo")
    page.apply_btn.click()
    assert not page.apply_btn.isEnabled()
    page.apply_btn.click()
    assert len(deferred.calls) == 1
    updated = {
        "available": True,
        "settings": {"shift_mode": "eco", "cooler_boost": True},
        "verification": "read_back",
    }
    worker = threading.Thread(target=deferred.futures[0].set_result, args=(updated,))
    worker.start()
    worker.join(timeout=2)
    _wait_until(
        lambda: page.apply_btn.isEnabled() and "shift_mode=eco" in page.state_label.text()
    )

    deleted = DeferredModuleController()
    doomed = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, deleted, PERF_STATE)
    doomed.inputs["shift_mode"].setCurrentText("eco")
    doomed.apply_btn.click()
    sip.delete(doomed)
    worker = threading.Thread(
        target=deleted.futures[0].set_exception, args=(RuntimeError("late failure"),)
    )
    worker.start()
    worker.join(timeout=2)
    qapp.processEvents()

    controller = FakeModuleController()
    external_page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, controller, PERF_STATE)
    assert controller.state_callbacks and controller.availability_callbacks
    controller.state_callbacks[0](updated)
    qapp.processEvents()
    assert "shift_mode=eco" in external_page.state_label.text()
    controller.availability_callbacks[0](False, "msi_ec_unsupported_firmware")
    qapp.processEvents()
    assert not external_page.apply_btn.isEnabled()
    status = external_page.status_label.text().lower()
    assert "unavailable" in status and "msi_ec_unsupported_firmware" in status
    controller.availability_callbacks[0](True, None)
    qapp.processEvents()
    assert external_page.apply_btn.isEnabled()


def test_simple_settings_unavailable_blocks_apply(qapp: QApplication) -> None:
    controller = FakeModuleController()
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, controller, PERF_STATE)
    page.set_available(False, "msi_ec_unsupported_firmware")
    assert not page.apply_btn.isEnabled()
    assert "unavailable" in page.status_label.text().lower()
    assert "msi_ec_unsupported_firmware" in page.status_label.text()
    page.inputs["shift_mode"].setCurrentText("turbo")
    page._apply()
    assert controller.calls == []


def test_simple_settings_submits_only_changed_settings_and_guards_none(
    qapp: QApplication,
) -> None:
    controller = FakeModuleController()
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, controller, PERF_STATE)
    assert page.build_patch() == {}
    page.apply_btn.click()
    assert controller.calls == []
    assert "no changes" in page.status_label.text().lower()

    page.inputs["shift_mode"].setCurrentText("turbo")
    assert page.build_patch() == {"shift_mode": "turbo"}
    page.apply_btn.click()
    assert controller.calls == [({"shift_mode": "turbo"}, False)]

    battery_controller = FakeModuleController(
        next_state={"available": True, "settings": {"charge_limit": 80}}
    )
    battery_page = SimpleSettingsPage(
        "Battery",
        BATTERY_SCHEMA,
        battery_controller,
        {"available": True, "settings": {"charge_limit": None}},
    )
    assert battery_page.build_patch() == {}
    battery_page.inputs["charge_limit"].setValue(1)
    assert battery_page.build_patch() == {"charge_limit": 1}


def test_simple_settings_shows_apply_errors_warnings_and_battery(
    qapp: QApplication,
) -> None:
    payload = {
        "result": {
            "module": "performance",
            "errors": ["cooler_boost: read-back mismatch: requested on, actual off"],
            "warnings": ["super_battery is enabled; shift mode may be overridden"],
            "verification": "read_back",
        },
        "state": {
            "available": True,
            "settings": {"shift_mode": "turbo", "cooler_boost": False},
            "warnings": ["tlp detected; it may manage charge limits"],
            "battery": [
                {
                    "name": "BAT1",
                    "capacity_percent": 75,
                    "status": "Discharging",
                    "health_percent": 83,
                }
            ],
            "verification": "read_back",
        },
    }
    controller = FakeModuleController(PERF_STATE, apply_payload=payload)
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, controller, PERF_STATE)
    page.inputs["shift_mode"].setCurrentText("turbo")
    page.apply_btn.click()
    status = page.status_label.text().lower()
    assert "error" in status
    assert "read-back mismatch" in status
    assert "read-back verified" not in status
    info = page.info_label.text()
    assert "super_battery is enabled" in info
    assert "tlp detected" in info
    assert "BAT1: 75% (Discharging), health: 83%" in info
    assert page.apply_btn.isEnabled()

    success_payload = {
        "result": {
            "module": "performance",
            "errors": [],
            "warnings": ["Super Battery overrides performance shift mode"],
            "verification": "read_back",
        },
        "state": {
            "available": True,
            "settings": {"shift_mode": "turbo", "cooler_boost": False},
            "warnings": [],
            "verification": "read_back",
        },
    }
    ok_controller = FakeModuleController(PERF_STATE, apply_payload=success_payload)
    ok_page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, ok_controller, PERF_STATE)
    ok_page.inputs["shift_mode"].setCurrentText("turbo")
    ok_page.apply_btn.click()
    assert "applied" in ok_page.status_label.text().lower()
    assert "Super Battery overrides" in ok_page.info_label.text()


def test_simple_settings_retry_guard_and_recovery(qapp: QApplication) -> None:
    denied = FakeModuleController(
        error="polkit action denied",
        error_type=NotAuthorizedError,
    )
    page = SimpleSettingsPage("Performance", PERFORMANCE_SCHEMA, denied, PERF_STATE)
    page.inputs["shift_mode"].setCurrentText("sport")
    page.apply_btn.click()
    assert not page.polkit_box.isHidden()
    controller = denied
    controller.availability_callbacks[0](False, "msi_ec_attributes_missing")
    qapp.processEvents()
    assert page.polkit_box.isHidden()
    assert not page.apply_btn.isEnabled()
    page._retry_apply()
    assert len(denied.calls) == 1
    controller.availability_callbacks[0](True, None)
    qapp.processEvents()
    assert page.apply_btn.isEnabled()
    assert "unavailable" not in page.status_label.text().lower()
    assert controller.state_callbacks


def test_simple_settings_rebuilds_form_when_schema_arrives(qapp: QApplication) -> None:
    controller = FakeModuleController()
    page = SimpleSettingsPage("Performance", {"settings": []}, controller, PERF_STATE)
    assert page.inputs == {}
    assert controller.schema_callbacks
    controller.schema_callbacks[0](PERFORMANCE_SCHEMA)
    qapp.processEvents()
    assert "shift_mode" in page.inputs
    assert page.inputs["shift_mode"].currentText() == "comfort"
    page.inputs["shift_mode"].setCurrentText("eco")
    assert page.build_patch() == {"shift_mode": "eco"}
    assert controller.state_callbacks and controller.availability_callbacks
    controller.state_callbacks[0](
        {
            "available": True,
            "settings": {"shift_mode": "eco", "cooler_boost": False},
            "warnings": ["competing manager"],
            "battery": [],
        }
    )
    qapp.processEvents()
    assert "competing manager" in page.info_label.text()


def test_dashboard_page_renders_state_refreshes_and_handles_errors(qapp: QApplication) -> None:
    controller = FakeModuleController(next_state=DASHBOARD_STATE)
    page = DashboardPage(controller, None)
    status_text = page.status_label.text().lower()
    assert "unknown" in status_text or "ready" in status_text
    page.refresh_btn.click()
    assert controller.refresh_calls == 1
    text = page.summary_label.text()
    assert "Katana 15 B12VGK" in text
    assert "MS-1585" in text
    assert "E1585IMS.10A" in text
    assert "coretemp/Package id 0: 55°C" in text
    assert "msi_wmi_platform/fan1: 3582 RPM" in text
    assert "BAT1: 75% (Discharging), health: 83%" in text
    assert "shift_mode=comfort" in text
    assert "ec_sys_write_support" in text
    assert page.refresh_btn.isEnabled()

    failing = FakeModuleController(error="daemon unavailable")
    page2 = DashboardPage(failing, None)
    page2.refresh_btn.click()
    assert "error" in page2.status_label.text().lower()
    assert "daemon unavailable" in page2.status_label.text()

    unavailable = FakeModuleController()
    page3 = DashboardPage(unavailable, None)
    page3.set_available(False, "telemetry_unavailable")
    assert not page3.refresh_btn.isEnabled()
    assert "unavailable" in page3.status_label.text().lower()
    assert "telemetry_unavailable" in page3.status_label.text()
    page3._refresh()
    assert unavailable.refresh_calls == 0


def test_dashboard_page_deferred_threading_and_external_state(qapp: QApplication) -> None:
    deferred = DeferredModuleController()
    page = DashboardPage(deferred, None)
    page.refresh_btn.click()
    assert not page.refresh_btn.isEnabled()
    page.refresh_btn.click()
    assert deferred.refresh_calls == 1
    worker = threading.Thread(
        target=deferred.futures[0].set_result, args=(DASHBOARD_STATE,)
    )
    worker.start()
    worker.join(timeout=2)
    _wait_until(
        lambda: page.refresh_btn.isEnabled() and "Katana 15 B12VGK" in page.summary_label.text()
    )

    deleted_deferred = DeferredModuleController()
    doomed = DashboardPage(deleted_deferred, None)
    doomed.refresh_btn.click()
    sip.delete(doomed)
    worker = threading.Thread(
        target=deleted_deferred.futures[0].set_exception, args=(RuntimeError("late"),)
    )
    worker.start()
    worker.join(timeout=2)
    qapp.processEvents()

    controller = FakeModuleController()
    external = DashboardPage(controller, DASHBOARD_STATE)
    assert "Katana 15 B12VGK" in external.summary_label.text()
    assert controller.state_callbacks and controller.availability_callbacks
    changed = {
        **DASHBOARD_STATE,
        "warnings": [{"code": "msi_ec_unsupported_firmware", "severity": "high", "message": "no"}],
    }
    controller.state_callbacks[0](changed)
    qapp.processEvents()
    assert "msi_ec_unsupported_firmware" in external.summary_label.text()
    controller.availability_callbacks[0](False, "telemetry_unavailable")
    qapp.processEvents()
    assert not external.refresh_btn.isEnabled()
    assert "telemetry_unavailable" in external.status_label.text()


def test_dashboard_page_formats_missing_battery_fields_and_recovers(
    qapp: QApplication,
) -> None:
    state = {
        **DASHBOARD_STATE,
        "battery": [
            {
                "name": "BAT1",
                "capacity_percent": None,
                "status": None,
                "health_percent": None,
                "charge_limit": None,
                "charge_start": None,
            }
        ],
    }
    controller = FakeModuleController(next_state=state)
    page = DashboardPage(controller, state)
    text = page.summary_label.text()
    assert "None%" not in text
    assert "charge limit: None" not in text
    assert "start (derived): None" not in text
    assert "BAT1: n/a (unknown)" in text
    assert "charge limit: n/a" in text
    assert "start (derived): n/a" in text

    controller.availability_callbacks[0](False, "daemon offline")
    qapp.processEvents()
    assert not page.refresh_btn.isEnabled()
    assert "daemon offline" in page.status_label.text()
    controller.availability_callbacks[0](True, None)
    qapp.processEvents()
    assert page.refresh_btn.isEnabled()
    assert "unavailable" not in page.status_label.text().lower()


def test_main_window_keeps_degraded_dashboard_refreshable(qapp: QApplication) -> None:
    degraded = {
        "available": False,
        "status": "degraded",
        "reason": "telemetry_unavailable",
        "device": {},
        "temperatures": [],
        "fans": [],
        "battery": [],
        "performance": {},
        "warnings": [],
    }
    controllers = {"system": FakeModuleController(next_state=degraded)}
    window = MainWindow(
        [
            {
                "id": "system",
                "title": "Dashboard",
                "status": "degraded",
                "reason": "telemetry_unavailable",
                "provides_ui": True,
            }
        ],
        module_controllers=controllers,
        module_states={"system": degraded},
    )
    page = window.stack.widget(0)
    assert isinstance(page, DashboardPage)
    assert page.refresh_btn.isEnabled()
    assert "degraded" in page.summary_label.text()
    assert "telemetry_unavailable" in page.summary_label.text()


def test_main_window_builds_performance_battery_dashboard_pages(qapp: QApplication) -> None:
    modules = [
        {
            "id": "performance",
            "title": "Performance",
            "status": "available",
            "reason": None,
            "provides_ui": True,
        },
        {
            "id": "battery",
            "title": "Battery",
            "status": "unavailable",
            "reason": "msi_ec_unsupported_firmware",
            "provides_ui": True,
        },
        {
            "id": "system",
            "title": "Dashboard",
            "status": "available",
            "reason": None,
            "provides_ui": True,
        },
    ]
    controllers = {
        "performance": FakeModuleController(),
        "battery": FakeModuleController(),
        "system": FakeModuleController(next_state=DASHBOARD_STATE),
    }
    window = MainWindow(
        modules,
        module_controllers=controllers,
        module_states={
            "performance": PERF_STATE,
            "battery": {"available": False, "reason": "msi_ec_unsupported_firmware"},
            "system": DASHBOARD_STATE,
        },
        module_schemas={"performance": PERFORMANCE_SCHEMA, "battery": BATTERY_SCHEMA},
    )
    first = window.stack.widget(0)
    assert isinstance(first, SimpleSettingsPage)
    assert isinstance(window.stack.widget(1), SimpleSettingsPage)
    assert not window.stack.widget(1).apply_btn.isEnabled()  # type: ignore[attr-defined]
    third = window.stack.widget(2)
    assert isinstance(third, DashboardPage)
    assert "Katana 15 B12VGK" in third.summary_label.text()
    window.module_list.setCurrentRow(1)
    assert isinstance(window.stack.currentWidget(), SimpleSettingsPage)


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
