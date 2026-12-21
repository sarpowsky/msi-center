from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6 import sip
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox

from msi_center.clients.gui.window import MainWindow
from msi_center.core.errors import NotAuthorizedError
from msi_center.modules.lighting.ui import LightingPage


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


KNOWN_STATE: dict[str, Any] = {
    "known": True,
    "unverified": True,
    "settings": {
        "effect": "steady",
        "colors": [[255, 0, 0]],
        "speed": 3.0,
        "direction": "left_to_right",
        "zone_mask": 15,
    },
}


class FakeController:
    def __init__(
        self,
        next_state: dict[str, Any] | None = None,
        error: str | None = None,
        error_type: type[Exception] = RuntimeError,
    ) -> None:
        self.calls: list[tuple[dict[str, Any], bool]] = []
        self.error = error
        self.error_type = error_type
        self.next_state = next_state or KNOWN_STATE
        self.state_callbacks: list[Any] = []
        self.availability_callbacks: list[Any] = []

    def apply(self, patch: dict[str, Any], save: bool) -> Future[dict[str, Any]]:
        self.calls.append((dict(patch), save))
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


class DeferredController:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], bool]] = []
        self.futures: list[Future[dict[str, Any]]] = []
        self.state_callbacks: list[Any] = []
        self.availability_callbacks: list[Any] = []

    def apply(self, patch: dict[str, Any], save: bool) -> Future[dict[str, Any]]:
        self.calls.append((dict(patch), save))
        future: Future[dict[str, Any]] = Future()
        self.futures.append(future)
        return future

    def subscribe_state(self, callback: Any) -> None:
        self.state_callbacks.append(callback)

    def subscribe_availability(self, callback: Any) -> None:
        self.availability_callbacks.append(callback)


UNKNOWN_STATE = {"known": False, "unverified": True, "settings": None}


def _wait_until(qapp: QApplication, predicate: Any, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    while not predicate() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert predicate()


def test_lighting_page_initial_unknown_state_and_default_patch(qapp: QApplication) -> None:
    controller = FakeController()
    page = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    assert "unknown" in page.state_label.text().lower()
    assert page.effect_combo.currentText() == "Steady"
    assert page.build_patch() == {
        "effect": "steady",
        "colors": [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 0]],
        "speed": 3.0,
        "direction": "left_to_right",
        "zone_mask": 15,
    }


def test_presets_effect_controls_and_zone_mask(qapp: QApplication) -> None:
    page = LightingPage(FakeController(), UNKNOWN_STATE)  # type: ignore[arg-type]
    page.preset_buttons["Rainbow"].click()
    assert [zone.hex_color() for zone in page.zones] == [
        "#ff0000",
        "#ffa500",
        "#00ff00",
        "#0000ff",
    ]
    page.preset_buttons["All Red"].click()
    assert all(zone.hex_color() == "#ff0000" for zone in page.zones)

    page.effect_combo.setCurrentIndex(3)  # Wave
    assert page.speed_slider.isEnabled()
    assert page.wave_combo.isEnabled()
    page.effect_combo.setCurrentIndex(2)  # Color Cycle
    assert page.speed_slider.isEnabled()
    assert not page.wave_combo.isEnabled()
    page.effect_combo.setCurrentIndex(0)  # Steady
    assert not page.speed_slider.isEnabled()
    assert not page.wave_combo.isEnabled()
    page.effect_combo.setCurrentIndex(4)  # Off
    assert not page.speed_slider.isEnabled()
    assert not page.wave_combo.isEnabled()

    page.effect_combo.setCurrentIndex(3)
    page.zones[0].set_color(QColor("#102030"))
    page.zones[1].set_color(QColor("#405060"))
    page.zones[2].enabled_cb.setChecked(False)
    page.zones[3].enabled_cb.setChecked(False)
    page.speed_slider.setValue(50)
    page.wave_combo.setCurrentIndex(1)
    assert page.build_patch() == {
        "effect": "wave",
        "colors": [[16, 32, 48], [64, 80, 96]],
        "speed": 5.0,
        "direction": "right_to_left",
        "zone_mask": 0b0011,
    }


def test_apply_and_save_buttons_update_state_and_status(qapp: QApplication) -> None:
    controller = FakeController()
    page = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]

    page.apply_btn.click()
    assert len(controller.calls) == 1
    patch, save = controller.calls[0]
    assert patch["effect"] == "steady"
    assert save is False
    assert "unverified" in page.state_label.text().lower()
    assert "applied" in page.status_label.text().lower()
    assert page.apply_btn.isEnabled()

    page.save_btn.click()
    assert len(controller.calls) == 2
    assert controller.calls[1][1] is True


def test_apply_error_and_no_zones_selected(qapp: QApplication) -> None:
    failing = FakeController(error="hid write failed")
    page = LightingPage(failing, UNKNOWN_STATE)  # type: ignore[arg-type]
    page.apply_btn.click()
    assert "error" in page.status_label.text().lower()
    assert "hid write failed" in page.status_label.text()
    assert "unknown" in page.state_label.text().lower()
    assert page.apply_btn.isEnabled()

    controller = FakeController()
    page2 = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    for zone in page2.zones:
        zone.enabled_cb.setChecked(False)
    page2.apply_btn.click()
    assert controller.calls == []
    assert "no zones selected" in page2.status_label.text().lower()
    assert page2.apply_btn.isEnabled()


def test_turn_off_saves_all_zones(qapp: QApplication) -> None:
    controller = FakeController()
    page = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    page.off_btn.click()
    assert controller.calls == [({"effect": "off", "zone_mask": 15}, True)]


def test_known_state_loads_into_controls(qapp: QApplication) -> None:
    state = {
        "known": True,
        "unverified": True,
        "settings": {
            "effect": "breathing",
            "colors": [[10, 20, 30]],
            "speed": 5.0,
            "direction": "right_to_left",
            "zone_mask": 0b0101,
        },
    }
    page = LightingPage(FakeController(), state)  # type: ignore[arg-type]
    assert page.effect_combo.currentText() == "Breathing"
    assert page.speed_slider.value() == 50
    assert page.wave_combo.currentIndex() == 1
    assert [zone.enabled_cb.isChecked() for zone in page.zones] == [
        True,
        False,
        True,
        False,
    ]
    assert all(zone.hex_color() == "#0a141e" for zone in page.zones)
    state_text = page.state_label.text().lower()
    assert "unverified" in state_text
    assert "breathing" in state_text


def test_main_window_sidebar_and_placeholder_pages(qapp: QApplication) -> None:
    modules = [
        {
            "id": "lighting",
            "title": "Lighting",
            "status": "available",
            "reason": None,
            "provides_ui": True,
        },
        {
            "id": "performance",
            "title": "Performance",
            "status": "unavailable",
            "reason": "msi_ec_missing",
            "provides_ui": False,
        },
    ]
    controller = FakeController()
    window = MainWindow(modules, controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    assert window.module_list.count() == 2
    assert isinstance(window.stack.currentWidget(), LightingPage)
    assert window.module_list.currentRow() == 0

    window.module_list.setCurrentRow(1)
    placeholder = window.stack.currentWidget()
    assert isinstance(placeholder, QLabel)
    assert "Performance" in placeholder.text()
    assert "unavailable" in placeholder.text()
    assert "UI not implemented" in placeholder.text()


def test_main_window_disables_lighting_when_module_unavailable(qapp: QApplication) -> None:
    modules = [
        {
            "id": "lighting",
            "title": "Lighting",
            "status": "unavailable",
            "reason": "hid_controller_missing",
            "provides_ui": True,
        }
    ]
    controller = FakeController()
    window = MainWindow(modules, controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    page = window.stack.currentWidget()
    assert isinstance(page, LightingPage)
    assert not page.apply_btn.isEnabled()
    assert not page.save_btn.isEnabled()
    assert not page.off_btn.isEnabled()
    status = page.status_label.text().lower()
    assert "unavailable" in status
    assert "hid_controller_missing" in status
    page._apply(save=False)
    page._turn_off()
    assert controller.calls == []


def test_polkit_denied_shows_retry_and_cancel_flow(qapp: QApplication) -> None:
    denied = FakeController(
        error="polkit action denied: org.msicenter.experimental",
        error_type=NotAuthorizedError,
    )
    page = LightingPage(denied, UNKNOWN_STATE)  # type: ignore[arg-type]
    page.apply_btn.click()
    assert len(denied.calls) == 1
    assert not page.polkit_box.isHidden()
    assert "denied" in page.status_label.text().lower()
    assert "unknown" in page.state_label.text().lower()

    denied.error = None
    page.retry_btn.click()
    assert len(denied.calls) == 2
    assert denied.calls[0] == denied.calls[1]
    assert page.polkit_box.isHidden()
    assert "unverified" in page.state_label.text().lower()
    assert "applied" in page.status_label.text().lower()

    denied2 = FakeController(
        error="polkit action denied: org.msicenter.experimental",
        error_type=NotAuthorizedError,
    )
    page2 = LightingPage(denied2, UNKNOWN_STATE)  # type: ignore[arg-type]
    page2.apply_btn.click()
    assert not page2.polkit_box.isHidden()
    page2.cancel_btn.click()
    assert page2.polkit_box.isHidden()
    assert "cancel" in page2.status_label.text().lower()
    assert len(denied2.calls) == 1
    assert "unknown" in page2.state_label.text().lower()


def test_deferred_future_blocks_double_click_and_delivers_from_worker_thread(
    qapp: QApplication,
) -> None:
    controller = DeferredController()
    page = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    page.apply_btn.click()
    assert len(controller.calls) == 1
    assert not page.apply_btn.isEnabled()
    assert not page.save_btn.isEnabled()
    page._apply(save=False)
    assert len(controller.calls) == 1

    future = controller.futures[0]
    worker = threading.Thread(target=future.set_result, args=(KNOWN_STATE,))
    worker.start()
    worker.join(timeout=2)
    _wait_until(
        qapp,
        lambda: "unverified" in page.state_label.text().lower()
        and page.apply_btn.isEnabled(),
    )
    assert "applied" in page.status_label.text().lower()


def test_deleted_page_with_inflight_future_does_not_crash(qapp: QApplication) -> None:
    controller = DeferredController()
    page = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    page.apply_btn.click()
    future = controller.futures[0]
    sip.delete(page)
    worker = threading.Thread(
        target=future.set_exception, args=(RuntimeError("late failure"),)
    )
    worker.start()
    worker.join(timeout=2)
    qapp.processEvents()


def test_external_state_and_availability_callbacks_refresh_page(qapp: QApplication) -> None:
    controller = FakeController()
    page = LightingPage(controller, UNKNOWN_STATE)  # type: ignore[arg-type]
    assert controller.state_callbacks and controller.availability_callbacks

    external = {
        "known": True,
        "unverified": True,
        "settings": {
            "effect": "breathing",
            "colors": [[1, 2, 3]],
            "speed": 4.0,
            "direction": "left_to_right",
            "zone_mask": 15,
        },
    }
    controller.state_callbacks[0](external)
    qapp.processEvents()
    assert "unverified" in page.state_label.text().lower()
    assert page.effect_combo.currentText() == "Breathing"

    controller.availability_callbacks[0](False, "hid_controller_missing")
    qapp.processEvents()
    assert not page.apply_btn.isEnabled()
    assert "unavailable" in page.status_label.text().lower()
    assert "hid_controller_missing" in page.status_label.text()

    controller.availability_callbacks[0](True, None)
    qapp.processEvents()
    assert page.apply_btn.isEnabled()


def test_about_dialog_includes_protocol_credits(qapp: QApplication, monkeypatch) -> None:
    captured: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "about",
        lambda parent, title, text: captured.append(text),
    )
    window = MainWindow([], FakeController(), UNKNOWN_STATE)  # type: ignore[arg-type]
    window._show_about()
    assert captured
    assert "natanalt" in captured[0]
    assert "MIT" in captured[0]
