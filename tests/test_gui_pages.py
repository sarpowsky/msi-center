"""Pages against fake controllers: what a click writes and what every state shows."""

from __future__ import annotations

import copy
import os
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import (
    FAN_SCHEMA,
    FAN_STATE,
    SCHEMAS,
    STATES,
    FakeModule,
    build_window,
)
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QMessageBox, QWidget

from msi_center.clients.gui.dashboard_page import DashboardPage
from msi_center.clients.gui.model import ModuleModel
from msi_center.clients.gui.module_page import (
    BatteryPage,
    ModulePage,
    PerformancePage,
    SystemControlsPage,
)
from msi_center.clients.gui.widgets import Segmented, SliderField, Toggle
from msi_center.clients.gui.window import MainWindow
from msi_center.core.errors import NotAuthorizedError


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _model(
    module: str,
    state: dict[str, Any] | None = None,
    schema: dict[str, Any] | None = None,
) -> tuple[ModuleModel, FakeModule]:
    fake = FakeModule(state or STATES[module])
    return ModuleModel(module, fake, fake.state, schema or SCHEMAS[module]), fake


def _texts(widget: QWidget) -> str:
    return "\n".join(
        label.text() for label in widget.findChildren(QLabel) if not label.isHidden()
    )


# -- instant settings ----------------------------------------------------------


def test_performance_controls_apply_on_click_and_show_plain_words(qapp: QApplication) -> None:
    model, fake = _model("performance")
    page = PerformancePage(model)
    shift = page.settings.rows["shift_mode"]
    assert isinstance(shift.control, Segmented)
    assert shift.control.value() == "comfort"
    assert "shift_mode" not in _texts(page)
    shift.control.button_for("turbo").click()
    assert fake.calls == [({"shift_mode": "turbo"}, False)]
    assert "Highest power" in shift.help.text()
    assert page.status_label.text() == "Applied and read back."
    boost = page.settings.rows["cooler_boost"]
    assert isinstance(boost.control, Toggle)
    boost.control.click()
    assert fake.calls[-1] == ({"cooler_boost": True}, False)


def test_failed_write_moves_the_control_back_and_explains(qapp: QApplication) -> None:
    model, fake = _model("performance")
    page = PerformancePage(model)
    fake.result_errors = ["cooler_boost: read-back mismatch: requested on, actual off"]
    boost = page.settings.rows["cooler_boost"].control
    assert isinstance(boost, Toggle)
    boost.click()
    assert not boost.isChecked()
    assert page.notice.kind == "error" and "read-back mismatch" in page.notice.text
    dismiss = page.notice.action("Dismiss")
    assert dismiss is not None
    dismiss.click()
    assert page.notice.isHidden()


def test_denied_write_offers_retry_and_cancel(qapp: QApplication) -> None:
    model, fake = _model("performance")
    page = PerformancePage(model)
    fake.error = NotAuthorizedError("polkit action denied")
    shift = page.settings.rows["shift_mode"].control
    assert isinstance(shift, Segmented)
    shift.button_for("turbo").click()
    assert shift.value() == "comfort"
    assert page.notice.kind == "denied"
    fake.error = None
    retry = page.notice.action("Try again")
    assert retry is not None
    retry.click()
    assert shift.value() == "turbo" and page.notice.isHidden()
    fake.error = NotAuthorizedError("polkit action denied")
    shift.button_for("eco").click()
    cancel = page.notice.action("Cancel")
    assert cancel is not None
    cancel.click()
    assert page.notice.isHidden() and "Nothing was changed" in page.status_label.text()


def test_unavailable_module_explains_itself_and_disables_controls(qapp: QApplication) -> None:
    model, fake = _model("performance")
    page = PerformancePage(model)
    fake.availability_callbacks[0](False, "msi_ec_not_loaded")
    shift = page.settings.rows["shift_mode"].control
    assert not shift.isEnabled()
    assert "msi-ec driver is not loaded" in _texts(page.settings)
    fake.availability_callbacks[0](True, None)
    assert shift.isEnabled()
    assert "not loaded" not in _texts(page.settings)


def test_schema_change_rebuilds_the_controls(qapp: QApplication) -> None:
    model, fake = _model("performance", schema={"settings": []})
    page = PerformancePage(model)
    assert page.settings.rows == {}
    fake.schema_callbacks[0](SCHEMAS["performance"])
    assert set(page.settings.rows) == {"shift_mode", "fan_mode", "cooler_boost"}
    control = page.settings.rows["shift_mode"].control
    assert isinstance(control, Segmented) and control.value() == "comfort"


def test_unknown_value_is_shown_as_no_choice(qapp: QApplication) -> None:
    state = {"settings": {"shift_mode": None, "fan_mode": "auto", "cooler_boost": None}}
    model, _fake = _model("performance", state)
    page = PerformancePage(model)
    shift = page.settings.rows["shift_mode"].control
    assert isinstance(shift, Segmented) and shift.value() is None


# -- battery -------------------------------------------------------------------


def test_charge_limit_waits_until_the_slider_settles(qapp: QApplication) -> None:
    model, fake = _model("battery")
    page = BatteryPage(model)
    limit = page.settings.rows["charge_limit"].control
    assert isinstance(limit, SliderField)
    assert (limit.slider.minimum(), limit.slider.maximum()) == (0, 100)
    assert limit.value() == 80
    for value in (75, 70, 65):
        limit.slider.setValue(value)
    assert fake.calls == []
    fake.state_callbacks[0](copy.deepcopy(STATES["battery"]))
    assert limit.value() == 65  # telemetry must not undo an edit in progress
    QTest.qWait(700)
    assert fake.calls == [({"charge_limit": 65}, False)]


def test_scrolling_over_a_control_never_changes_it(qapp: QApplication) -> None:
    model, _fake = _model("battery")
    page = BatteryPage(model)
    page.show()
    limit = page.settings.rows["charge_limit"].control
    assert isinstance(limit, SliderField)
    for target in (limit.slider, limit.spin):
        event = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        target.wheelEvent(event)
        assert not event.isAccepted()
    assert limit.value() == 80 and not limit.editing
    page.close()


def test_battery_presets_and_warnings(qapp: QApplication) -> None:
    model, fake = _model("battery")
    page = BatteryPage(model)
    assert page.presets.value() == 80
    page.presets.button_for(60).click()
    assert fake.calls == [({"charge_limit": 60}, False)]
    texts = _texts(page)
    assert "power-profiles-daemon detected" in texts
    assert "83%" in texts and "70%" in texts


def test_battery_page_survives_missing_values(qapp: QApplication) -> None:
    state = {
        "settings": {"charge_limit": None},
        "battery": [{"name": "BAT1", "capacity_percent": None, "status": None}],
    }
    model, _fake = _model("battery", state)
    page = BatteryPage(model)
    assert "None" not in _texts(page)
    assert "No reading" in _texts(page)


# -- system controls -----------------------------------------------------------


def test_fn_and_windows_key_are_one_choice_and_written_together(qapp: QApplication) -> None:
    model, fake = _model("system_controls")
    page = SystemControlsPage(model)
    assert "win_key" not in page.settings.rows
    keys = page.settings.rows["fn_key"].control
    assert isinstance(keys, Segmented) and keys.value() == "left"
    keys.button_for("right").click()
    assert fake.calls == [({"fn_key": "right", "win_key": "left"}, False)]


def test_single_key_setting_stays_a_plain_choice(qapp: QApplication) -> None:
    schema = {
        "settings": [s for s in SCHEMAS["system_controls"]["settings"] if s["key"] == "fn_key"]
    }
    model, fake = _model("system_controls", schema=schema)
    page = SystemControlsPage(model)
    keys = page.settings.rows["fn_key"].control
    assert isinstance(keys, Segmented)
    keys.button_for("right").click()
    assert fake.calls == [({"fn_key": "right"}, False)]


def test_small_ranges_are_steps(qapp: QApplication) -> None:
    model, fake = _model("system_controls")
    page = SystemControlsPage(model)
    level = page.settings.rows["keyboard_backlight"].control
    assert isinstance(level, Segmented) and level.value() == 2
    level.button_for(0).click()
    assert fake.calls == [({"keyboard_backlight": 0}, False)]



# -- experimental fan curve ----------------------------------------------------


def _fan_page() -> tuple[ModulePage, FakeModule]:
    model, fake = _model("fan_thermal", FAN_STATE, FAN_SCHEMA)
    return ModulePage("Fan & Thermal", model), fake


def test_fan_curve_is_staged_and_always_carries_the_risk_notice(qapp: QApplication) -> None:
    page, fake = _fan_page()
    staged = page.staged
    assert not staged.risk_notice.isHidden()
    assert "writes raw EC memory" in staged.risk_notice.text
    assert not staged.apply_btn.isEnabled()
    curve = staged.inputs["curve"]
    curve.set_value([[35, 20], [70, 90], [95, 100]])
    curve.edited.emit()
    assert fake.calls == []  # nothing is written before Apply
    assert staged.build_patch() == {"curve": [[35, 20], [70, 90], [95, 100]]}
    staged.apply_btn.click()
    assert fake.calls == [({"curve": [[35, 20], [70, 90], [95, 100]]}, False)]


def test_fan_curve_risk_notice_without_daemon_text(qapp: QApplication) -> None:
    state = {k: v for k, v in FAN_STATE.items() if k != "risk_notice"}
    model, _fake = _model("fan_thermal", state, FAN_SCHEMA)
    page = ModulePage("Fan & Thermal", model)
    assert "administrator" in page.staged.risk_notice.text.lower()


def test_invalid_curve_is_refused_before_it_is_sent(qapp: QApplication) -> None:
    page, fake = _fan_page()
    curve = page.staged.inputs["curve"]
    curve.set_value([[60, 50], [55, 60]])
    curve.edited.emit()
    page.staged.apply_btn.click()
    assert fake.calls == []
    assert page.notice.kind == "error" and "rise" in page.notice.text


def test_curve_points_can_be_edited_added_and_removed(qapp: QApplication) -> None:
    page, _fake = _fan_page()
    curve = page.staged.inputs["curve"]
    assert curve.value() == FAN_STATE["settings"]["curve"]
    curve.rows[0][1].setValue(30)
    assert curve.value()[0] == [40, 30]
    curve.add_btn.click()
    assert len(curve.value()) == 6
    assert not curve.add_btn.isEnabled()  # max_items
    temperatures = [point[0] for point in curve.value()]
    assert temperatures == sorted(set(temperatures))
    for _ in range(4):
        curve.remove_btn.click()
    assert len(curve.value()) == 2 and not curve.remove_btn.isEnabled()


def test_external_state_does_not_discard_a_staged_curve(qapp: QApplication) -> None:
    page, fake = _fan_page()
    curve = page.staged.inputs["curve"]
    curve.rows[0][1].setValue(30)
    fake.state_callbacks[0](copy.deepcopy(FAN_STATE))
    assert curve.value()[0] == [40, 30]
    page.staged.discard_btn.click()
    assert curve.value()[0] == [40, 25]
    assert page.staged.build_patch() == {}


def test_performance_page_hosts_the_fan_curve_and_its_off_state(qapp: QApplication) -> None:
    performance, _ = _model("performance")
    fan, fake = _model("fan_thermal")
    fan.set_available(False, "experimental_disabled")
    page = PerformancePage(performance, fan)
    assert page.fan_curve.inputs == {}
    assert "turned off" in _texts(page.fan_curve)
    assert "config.toml" in _texts(page.fan_curve)
    fake.schema_callbacks[0](FAN_SCHEMA)
    fake.state_callbacks[0](FAN_STATE)
    fake.availability_callbacks[0](True, None)
    assert set(page.fan_curve.inputs) == {"mode", "curve"}
    assert not page.fan_curve.risk_notice.isHidden()


# -- unknown modules -----------------------------------------------------------


def test_unknown_module_is_built_from_its_schema(qapp: QApplication) -> None:
    schema = {
        "settings": [
            {"key": "level", "kind": "int", "label": "Level", "min_value": 0, "max_value": 50},
            {
                "key": "style",
                "kind": "enum",
                "label": "Style",
                "choices": ["a", "b", "c", "d", "e", "f"],
            },
            {"key": "tint", "kind": "color", "label": "Tint"},
            {"key": "danger", "kind": "bool", "label": "Danger", "risk": "experimental"},
        ]
    }
    state = {"settings": {"level": 5, "style": "f", "tint": [1, 2, 3], "danger": False, "x": 7}}
    model, fake = _model("gizmo", state, schema)
    page = ModulePage("Gizmo", model)
    assert isinstance(page.settings.rows["level"].control, SliderField)
    style = page.settings.rows["style"].control
    assert isinstance(style, QComboBox) and style.currentData() == "f"
    texts = _texts(page)
    assert "Tint" in texts and "1, 2, 3" in texts  # read-only, but not hidden
    assert "7" in texts
    assert set(page.staged.inputs) == {"danger"}
    danger = page.staged.inputs["danger"]
    danger.click()
    assert fake.calls == []
    page.staged.apply_btn.click()
    assert fake.calls == [({"danger": True}, False)]


# -- dashboard -----------------------------------------------------------------


def test_dashboard_shows_readings_controls_and_every_sensor(qapp: QApplication) -> None:
    system, _ = _model("system", schema={"settings": []})
    performance, fake = _model("performance")
    page = DashboardPage(system, performance)
    assert page.cooler.cpu_text == "62°" and page.cooler.gpu_text == "47°"
    assert "CPU fan 2700 RPM" in page.cooler.accessibleDescription()
    assert page.more_fans.isHidden()  # the empty third and fourth channel
    assert page.battery.value.text() == "78%"
    assert page.health_notice.isHidden()
    assert page.advice_notice.isHidden()
    assert page.checks_button.text() == "System checks (1)"
    page.checks_button.click()
    assert page.advice_notice.text.startswith("Competing tool")
    assert page.details.isHidden()
    page.details_button.click()
    assert not page.details.isHidden()
    details = _texts(page.details)
    for expected in ("Core 31", "Fan 4", "MS-1585", "E1585IMS.10A", "7.0.9-1-cachyos"):
        assert expected in details
    assert page.modes is not None
    turbo = page.modes.rows["shift_mode"].control
    assert isinstance(turbo, Segmented)
    turbo.button_for("turbo").click()
    assert fake.calls == [({"shift_mode": "turbo"}, False)]


def test_dashboard_updates_live_and_puts_serious_findings_on_top(qapp: QApplication) -> None:
    system, fake = _model("system", schema={"settings": []})
    page = DashboardPage(system)
    labels = list(page.sensor_labels)
    state = copy.deepcopy(STATES["system"])
    state["temperatures"][7]["value_c"] = 91
    state["warnings"] = [{"code": "x", "severity": "high", "message": "raw EC writes enabled"}]
    fake.state_callbacks[0](state)
    assert page.cooler.cpu_text == "91°"
    assert page.sensor_labels == labels  # same sensors: updated in place
    assert "raw EC writes" in page.health_notice.text
    assert page.advice_notice.isHidden()


def test_dashboard_keeps_security_advice_in_collapsed_system_checks(
    qapp: QApplication,
) -> None:
    state = copy.deepcopy(STATES["system"])
    state["warnings"] = [
        {
            "code": "ec_sys_write_support",
            "severity": "high",
            "message": "raw EC writes are available",
        },
        {
            "code": "hidraw_world_writable",
            "severity": "high",
            "message": "/dev/hidraw0 is world-writable",
        },
        {
            "code": "legacy_udev_rule",
            "severity": "high",
            "message": "Legacy udev rule grants MODE=0666",
        },
    ]
    system, fake = _model("system", state, {"settings": []})
    page = DashboardPage(system)
    assert page.health_notice.isHidden()
    assert page.checks_button.text() == "System checks (3)"
    assert page.advice_notice.isHidden()
    page.checks_button.click()
    assert not page.advice_notice.isHidden()
    text = page.advice_notice.text
    assert "raw EC writes" in text and "world-writable" in text and "MODE=0666" in text
    assert page.health_notice.isHidden()

    # A real operational finding still goes to the top notice on its own, including
    # a medium-severity one such as a missing keyboard controller.
    state["warnings"].extend(
        [
            {
                "code": "competing_tool_running",
                "severity": "high",
                "message": "OpenRGB is running",
            },
            {
                "code": "hid_controller_missing",
                "severity": "medium",
                "message": "Keyboard controller was not found",
            },
        ]
    )
    fake.state_callbacks[0](state)
    assert "OpenRGB is running" in page.health_notice.text
    assert "Keyboard controller was not found" in page.health_notice.text
    assert "world-writable" not in page.health_notice.text
    assert page.checks_button.text() == "System checks (3)"


def test_dashboard_without_telemetry_or_battery(qapp: QApplication) -> None:
    empty = {
        "available": False,
        "status": "degraded",
        "reason": "telemetry_unavailable",
        "device": {},
        "temperatures": [],
        "fans": [],
        "battery": [],
    }
    system, _ = _model("system", empty, {"settings": []})
    page = DashboardPage(system)
    assert page.cooler.cpu_text == "–"
    assert "No sensor readings" in page.health_notice.text
    assert page.battery.isHidden()
    assert "None" not in _texts(page)


def test_dashboard_battery_fields_missing(qapp: QApplication) -> None:
    state = copy.deepcopy(STATES["system"])
    state["battery"] = [{"name": "BAT1", "capacity_percent": None, "status": None}]
    system, _ = _model("system", state, {"settings": []})
    page = DashboardPage(system)
    assert "None" not in _texts(page)
    assert page.battery.value.text() == "–"


def test_dashboard_refresh_reads_again(qapp: QApplication) -> None:
    system, fake = _model("system", schema={"settings": []})
    page = DashboardPage(system)
    page.refresh_btn.click()
    assert fake.refresh_calls == 1
    assert page.refresh_btn.isEnabled()
    system.set_available(False, "telemetry_unavailable")
    assert not page.refresh_btn.isEnabled()


# -- window --------------------------------------------------------------------


def _nav(window: MainWindow) -> list[str]:
    items = [window.module_list.item(row) for row in range(window.module_list.count())]
    return [item.text() for item in items if item is not None]


def test_window_orders_pages_by_use_and_folds_the_fan_curve(qapp: QApplication) -> None:
    window, controllers, _profiles = build_window()
    assert _nav(window) == [
        "Dashboard",
        "Performance",
        "Battery",
        "Lighting",
        "System Controls",
        "Apps",
        "Profiles & Automation",
    ]
    dashboard, performance = window.stack.widget(0), window.stack.widget(1)
    assert isinstance(dashboard, DashboardPage) and isinstance(performance, PerformancePage)
    assert dashboard.modes is not None
    control = dashboard.modes.rows["fan_mode"].control
    assert isinstance(control, Segmented)
    control.button_for("silent").click()
    other = performance.settings.rows["fan_mode"].control
    assert isinstance(other, Segmented) and other.value() == "silent"
    assert controllers["performance"].calls == [({"fan_mode": "silent"}, False)]


def test_keyboard_brightness_lives_with_lighting_only_when_that_page_exists(
    qapp: QApplication,
) -> None:
    window, _controllers, _profiles = build_window()
    controls = window.pages["system_controls"]
    assert isinstance(controls, SystemControlsPage)
    assert "keyboard_backlight" not in controls.settings.rows
    assert window.pages["lighting"].brightness_row is not None  # type: ignore[attr-defined]

    alone = FakeModule(STATES["system_controls"])
    window = MainWindow(
        [{"id": "system_controls", "title": "System Controls", "status": "available"}],
        module_controllers={"system_controls": alone},
        module_states={"system_controls": STATES["system_controls"]},
        module_schemas=SCHEMAS,
    )
    controls = window.pages["system_controls"]
    assert isinstance(controls, SystemControlsPage)
    assert "keyboard_backlight" in controls.settings.rows


def test_fan_curve_gets_its_own_page_without_the_performance_module(
    qapp: QApplication,
) -> None:
    window = MainWindow(
        [
            {
                "id": "fan_thermal",
                "title": "Fan & Thermal",
                "status": "unavailable",
                "reason": "experimental_disabled",
            }
        ],
        module_controllers={"fan_thermal": FakeModule({})},
        module_states={},
        module_schemas={},
    )
    assert _nav(window) == ["Fan & Thermal"]
    assert "turned off" in _texts(window.pages["fan_thermal"])


def test_module_without_controller_still_has_a_page(qapp: QApplication) -> None:
    window = MainWindow(
        [{"id": "gizmo", "title": "Gizmo", "status": "unavailable", "reason": "msi_ec_missing"}]
    )
    assert _nav(window) == ["Gizmo"]
    assert "msi-ec driver is not installed" in _texts(window.pages["gizmo"])


def test_unavailable_pages_are_marked_in_navigation(qapp: QApplication) -> None:
    window, _controllers, _profiles = build_window("no_ec")
    battery = window.module_list.item(2)
    assert battery is not None and "driver" in battery.toolTip()
    controllers = _controllers
    controllers["battery"].availability_callbacks[0](True, None)
    assert battery.toolTip() == ""


def test_window_shows_connection_states_and_retries(qapp: QApplication) -> None:
    window = MainWindow()
    assert "Connecting" in _texts(window.connection)
    assert window.connection.retry_btn.isHidden()
    retries: list[bool] = []
    window.retry_requested.connect(lambda: retries.append(True))
    window.show_unavailable("name not found")
    texts = _texts(window.connection)
    assert "sudo systemctl enable --now msi-centered" in window.connection.command.text()
    assert "not running" in texts and "name not found" in texts
    window.connection.retry_btn.click()
    assert retries == [True]


def test_reload_keeps_the_open_page(qapp: QApplication) -> None:
    window, controllers, profiles = build_window()
    window.module_list.setCurrentRow(2)
    window.show_unavailable("stopped")
    assert window.root.currentWidget() is window.connection
    window.load(
        [
            {"id": "system", "title": "Dashboard", "status": "available"},
            {"id": "battery", "title": "Battery", "status": "available"},
        ],
        module_controllers={k: controllers[k] for k in ("system", "battery")},
        module_states=STATES,
        module_schemas=SCHEMAS,
        profiles_controller=profiles,
    )
    assert window.root.currentWidget() is not window.connection
    assert _nav(window) == ["Dashboard", "Battery", "Apps", "Profiles & Automation"]
    assert window.module_list.currentRow() == 1


def test_empty_module_list_says_so(qapp: QApplication) -> None:
    window = MainWindow([])
    assert "no modules" in _texts(window).lower()


def test_about_dialog_includes_protocol_credits(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "about", lambda parent, title, text: captured.append(text)
    )
    window = MainWindow([])
    window.about_btn.click()
    assert "natanalt" in captured[0] and "MIT" in captured[0]


# -- keyboard ------------------------------------------------------------------


def test_every_control_is_reachable_with_tab(qapp: QApplication) -> None:
    window, _controllers, _profiles = build_window()
    window.show()
    window.module_list.setCurrentRow(1)
    page = window.stack.currentWidget()
    assert isinstance(page, PerformancePage)
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    window.module_list.setFocus()
    seen: set[QWidget] = set()
    for _ in range(12):
        QTest.keyClick(QApplication.focusWidget() or window, Qt.Key.Key_Tab)
        focused = QApplication.focusWidget()
        if focused is not None:
            seen.add(focused)
    boost = page.settings.rows["cooler_boost"].control
    shift = page.settings.rows["shift_mode"].control
    assert isinstance(shift, Segmented)
    assert boost in seen and any(item in seen for item in shift.buttons)
    window.close()


def test_switches_react_to_space_and_have_names(qapp: QApplication) -> None:
    model, fake = _model("performance")
    page = PerformancePage(model)
    boost = page.settings.rows["cooler_boost"].control
    assert boost.accessibleName() == "Cooler Boost"
    QTest.keyClick(boost, Qt.Key.Key_Space)
    assert fake.calls == [({"cooler_boost": True}, False)]


@pytest.mark.parametrize("scenario", ["default", "fan_curve", "no_ec", "lighting_known"])
def test_no_page_is_wider_than_the_smallest_window(qapp: QApplication, scenario: str) -> None:
    from msi_center.clients.gui.theme import LIGHT, stylesheet

    window, _controllers, _profiles = build_window(scenario)
    window.setStyleSheet(stylesheet(LIGHT))
    window.resize(window.minimumSize())
    window.show()
    lighting = window.pages["lighting"]
    lighting.effect_choice.button_for("wave").click()  # type: ignore[attr-defined]
    for row, (key, page) in enumerate(window.pages.items()):
        window.module_list.setCurrentRow(row)
        for _ in range(4):
            qapp.processEvents()
        body, viewport = page.widget(), page.viewport()  # type: ignore[attr-defined]
        assert body.width() <= viewport.width(), key
    window.close()
