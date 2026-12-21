from __future__ import annotations

import os
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLineEdit

from msi_center.clients.gui.bridge import BridgeModuleController, DaemonGuiBridge
from msi_center.clients.gui.module_page import SimpleSettingsPage
from msi_center.clients.gui.window import MainWindow
from msi_center.core.config import DaemonConfig
from msi_center.modules.fan_thermal import FanThermalModule
from msi_center.modules.system_controls import SystemControlsModule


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


class FakeModuleController:
    def __init__(
        self,
        state: dict[str, Any],
        error: str | None = None,
    ) -> None:
        self.state = state
        self.error = error
        self.calls: list[tuple[dict[str, Any], bool]] = []
        self.state_callbacks: list[Any] = []
        self.availability_callbacks: list[Any] = []
        self.schema_callbacks: list[Any] = []

    def apply(self, patch: dict[str, Any], save: bool = False) -> Future[dict[str, Any]]:
        self.calls.append((dict(patch), save))
        future: Future[dict[str, Any]] = Future()
        if self.error is not None:
            future.set_exception(RuntimeError(self.error))
        else:
            self.state = {
                **self.state,
                "settings": {**self.state.get("settings", {}), **patch},
            }
            future.set_result(
                {
                    "result": {
                        "module": "test",
                        "applied": dict(patch),
                        "warnings": [],
                        "errors": [],
                        "verification": "read_back",
                    },
                    "state": self.state,
                }
            )
        return future

    def refresh(self) -> Future[dict[str, Any]]:
        future: Future[dict[str, Any]] = Future()
        future.set_result(self.state)
        return future

    def subscribe_state(self, callback: Any) -> None:
        self.state_callbacks.append(callback)

    def subscribe_availability(self, callback: Any) -> None:
        self.availability_callbacks.append(callback)

    def subscribe_schema(self, callback: Any) -> None:
        self.schema_callbacks.append(callback)


SYSTEM_CONTROLS_SCHEMA = {
    "settings": [
        {"key": "webcam", "kind": "bool", "label": "Webcam", "persist": "daemon"},
        {
            "key": "fn_key",
            "kind": "enum",
            "label": "Fn key side",
            "choices": ["left", "right"],
            "persist": "daemon",
        },
        {
            "key": "keyboard_backlight",
            "kind": "int",
            "label": "Keyboard backlight",
            "min_value": 0,
            "max_value": 3,
            "persist": "daemon",
        },
    ]
}

FAN_SCHEMA = {
    "settings": [
        {
            "key": "mode",
            "kind": "enum",
            "label": "Fan curve mode",
            "choices": ["auto", "custom"],
            "risk": "experimental",
            "persist": "session_only",
        },
        {
            "key": "curve",
            "kind": "curve",
            "label": "Fan curve",
            "min_items": 2,
            "max_items": 5,
            "min_value": 30,
            "max_value": 100,
            "risk": "experimental",
            "persist": "session_only",
        },
    ]
}


def test_simple_settings_page_renders_and_applies_system_controls(
    qapp: QApplication,
) -> None:
    state = {
        "available": True,
        "settings": {"webcam": True, "fn_key": "left", "keyboard_backlight": 2},
        "verification": "read_back",
    }
    controller = FakeModuleController(state)
    page = SimpleSettingsPage(
        "System Controls", SYSTEM_CONTROLS_SCHEMA, controller, state
    )
    page.inputs["webcam"].setChecked(False)
    page.inputs["fn_key"].setCurrentText("right")
    page.inputs["keyboard_backlight"].setValue(3)
    assert page.build_patch() == {
        "webcam": False,
        "fn_key": "right",
        "keyboard_backlight": 3,
    }
    page.apply_btn.click()
    assert controller.calls == [
        ({"webcam": False, "fn_key": "right", "keyboard_backlight": 3}, False)
    ]
    assert page.risk_label.isHidden()


def test_simple_settings_page_curve_editing_validation_and_risk_notice(
    qapp: QApplication,
) -> None:
    state = {
        "available": True,
        "experimental": True,
        "risk_notice": "Experimental EC fan curve control writes raw EC memory.",
        "settings": {"mode": "custom", "curve": [[40, 30], [60, 70]]},
        "warnings": ["Experimental EC fan curve control writes raw EC memory."],
        "verification": "read_back",
    }
    controller = FakeModuleController(state)
    page = SimpleSettingsPage("Fan & Thermal", FAN_SCHEMA, controller, state)
    assert not page.risk_label.isHidden()
    assert "Experimental EC fan curve control" in page.risk_label.text()
    curve_edit = page.inputs["curve"]
    assert isinstance(curve_edit, QLineEdit)
    assert curve_edit.text() == "40:30, 60:70"
    assert "curve=40:30, 60:70" in page.state_label.text()
    assert page.build_patch() == {}

    curve_edit.setText("35:20, 70:90, 95:100")
    assert page.build_patch() == {
        "curve": [[35, 20], [70, 90], [95, 100]]
    }
    page.apply_btn.click()
    assert controller.calls == [
        ({"curve": [[35, 20], [70, 90], [95, 100]]}, False)
    ]
    assert "applied" in page.status_label.text().lower()

    curve_edit.setText("not-a-curve")
    page._dirty.add("curve")
    calls_before = len(controller.calls)
    page.apply_btn.click()
    assert "error" in page.status_label.text().lower()
    assert len(controller.calls) == calls_before

    # External state without risk notice hides the warning.
    controller.state_callbacks[0](
        {"available": True, "settings": {"mode": "auto", "curve": []}}
    )
    qapp.processEvents()
    assert "Experimental" not in page.state_label.text()


def test_bridge_controller_supports_experimental_and_controls_modules(
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    from msi_test_helpers import write_text

    import msi_center.core.snapshot as snapshot_module
    from msi_center.core.models import FanCurveProfile

    real_load = snapshot_module.load_board_profile

    def with_fan_curve(identity: Any) -> Any:
        profile = real_load(identity)
        if profile is None:
            return None
        return replace(
            profile,
            fan_curve=FanCurveProfile(
                mode_register=0x2C,
                auto_value=0x0D,
                manual_value=0x0C,
                curve_register=0x30,
                max_points=5,
                bios_versions=("E1585IMS.10A",),
            ),
        )

    monkeypatch.setattr(snapshot_module, "load_board_profile", with_fan_curve)
    write_text(healthy_root, "/sys/module/ec_sys/parameters/write_support", "Y\n")
    image = bytearray(256)
    image[0x2C] = 0x0D
    io_path = healthy_root / "sys/kernel/debug/ec/ec0/io"
    io_path.parent.mkdir(parents=True, exist_ok=True)
    io_path.write_bytes(bytes(image))

    daemon_thread_factory(
        healthy_root,
        modules=[SystemControlsModule(), FanThermalModule()],
        config=DaemonConfig(fan_curves_enabled=True),
    )
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        controls = BridgeModuleController(bridge, "system_controls")
        result = controls.apply({"webcam": False}, False).result(timeout=5)
        assert result["result"]["applied"] == {"webcam": False}
        assert result["state"]["settings"]["webcam"] is False

        fan = BridgeModuleController(bridge, "fan_thermal")
        state = fan.refresh().result(timeout=5)
        assert state["experimental"] is True
        applied = fan.apply(
            {"mode": "custom", "curve": [[40, 30], [60, 70]]}, False
        ).result(timeout=5)
        assert applied["result"]["applied"] == {
            "mode": "custom",
            "curve": [[40, 30], [60, 70]],
        }
    finally:
        bridge.close()


def test_main_window_builds_system_controls_and_fan_thermal_pages(
    qapp: QApplication,
) -> None:
    modules = [
        {
            "id": "system_controls",
            "title": "System Controls",
            "status": "available",
            "reason": None,
            "provides_ui": True,
        },
        {
            "id": "fan_thermal",
            "title": "Fan & Thermal",
            "status": "unavailable",
            "reason": "experimental_disabled",
            "provides_ui": True,
        },
    ]
    controllers = {
        "system_controls": FakeModuleController(
            {"available": True, "settings": {"webcam": True, "fn_key": "left"}}
        ),
        "fan_thermal": FakeModuleController({"available": False}),
    }
    window = MainWindow(
        modules,
        module_controllers=controllers,
        module_states={
            "system_controls": {"available": True, "settings": {"webcam": True}},
            "fan_thermal": {"available": False, "reason": "experimental_disabled"},
        },
        module_schemas={
            "system_controls": SYSTEM_CONTROLS_SCHEMA,
            "fan_thermal": FAN_SCHEMA,
        },
    )
    first = window.stack.widget(0)
    second = window.stack.widget(1)
    assert isinstance(first, SimpleSettingsPage)
    assert isinstance(second, SimpleSettingsPage)
    assert first.apply_btn.isEnabled()
    assert not second.apply_btn.isEnabled()
    assert "experimental_disabled" in second.status_label.text()
    assert module_schema_keys(window) == ["System Controls", "Fan & Thermal"]


def module_schema_keys(window: MainWindow) -> list[str]:
    return [
        window.module_list.item(index).text()
        for index in range(window.module_list.count())
    ]

