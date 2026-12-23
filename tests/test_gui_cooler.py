"""The cooler drawing, the marked history and the motion rules."""

from __future__ import annotations

import copy
import os
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import SCHEMAS, STATES, FakeModule
from PyQt6.QtCore import QEvent, QSettings
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from msi_center.clients.gui import motion
from msi_center.clients.gui.cooler import CoolerView, fan_speed
from msi_center.clients.gui.dashboard_page import DashboardPage
from msi_center.clients.gui.labels import Sensor, change_text
from msi_center.clients.gui.model import ModuleModel
from msi_center.clients.gui.widgets import HistoryChart, Segmented, Toggle, place_names


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(autouse=True)
def _own_preferences(tmp_path: Path) -> Iterator[None]:
    motion.use_preferences(QSettings(str(tmp_path / "gui.ini"), QSettings.Format.IniFormat))
    yield
    motion.use_preferences(None)


def _fan(name: str, value: float | None, unit: str = "RPM") -> Sensor:
    return Sensor(name, value, unit, "")


# -- cooler --------------------------------------------------------------------


def test_cooler_describes_its_readings_in_words(qapp: QApplication) -> None:
    view = CoolerView()
    view.set_readings(62.4, None, [_fan("CPU fan", 2700), _fan("GPU fan", 0)])
    assert view.cpu_text == "62°" and view.gpu_text == "–"
    said = view.accessibleDescription()
    assert "CPU 62 °C" in said and "GPU not available" in said
    assert "CPU fan 2700 RPM" in said and "GPU fan 0 RPM" in said
    assert "schematic" in view.toolTip().lower()


def test_fan_speed_follows_the_reading_and_never_strobes(qapp: QApplication) -> None:
    assert fan_speed(None) == 0 and fan_speed(_fan("Fan 1", None)) == 0
    assert fan_speed(_fan("Fan 1", 0)) == 0
    slow, fast = fan_speed(_fan("Fan 1", 2000)), fan_speed(_fan("Fan 1", 5600))
    assert 0 < slow < fast
    assert fan_speed(_fan("CPU fan", 50, "%")) == fan_speed(_fan("CPU fan", 3000))
    # Under half a blade gap per frame, or the fan seems to turn backwards.
    limit = CoolerView.BLADE_GAP / 2 / (CoolerView.FRAME_MS / 1000)
    assert fan_speed(_fan("Fan 1", 99999)) < limit


def test_fans_turn_only_while_seen_in_the_active_window(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = CoolerView()
    active = True
    monkeypatch.setattr(view, "isActiveWindow", lambda: active)
    view.set_readings(60, 50, [_fan("CPU fan", 2700), _fan("GPU fan", 2600)])
    assert not view.turning  # not shown yet
    view.show()
    assert view.turning
    view.hide()
    assert not view.turning
    view.show()
    active = False
    view.update_motion()
    assert not view.turning
    active = True
    view.update_motion()
    assert view.turning
    motion.set_reduced(True)
    assert not view.turning
    motion.set_reduced(False)
    assert view.turning
    view.set_readings(60, 50, [_fan("CPU fan", 0), _fan("GPU fan", 0)])
    for _ in range(400):
        view.advance(0.05)
    assert not view.turning  # coasted to a stop
    view.hide()


def test_fans_start_and_stop_with_the_window(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = QWidget()
    view = CoolerView()
    QVBoxLayout(window).addWidget(view)
    active = False
    monkeypatch.setattr(view, "isActiveWindow", lambda: active)
    view.set_readings(60, 50, [_fan("CPU fan", 2700)])
    window.show()
    assert not view.turning
    active = True
    QApplication.sendEvent(window, QEvent(QEvent.Type.WindowActivate))
    assert view.turning
    active = False
    QApplication.sendEvent(window, QEvent(QEvent.Type.WindowDeactivate))
    assert not view.turning
    window.hide()


def test_fans_without_a_reading_or_with_only_one_fan(qapp: QApplication) -> None:
    view = CoolerView()
    view.resize(700, 300)
    for fans in ([], [_fan("Fan 1", 1800)], [_fan("CPU fan", 45, "%")]):
        view.set_readings(None, None, fans)
        assert not view.grab().isNull()


# -- history marks -------------------------------------------------------------


def test_marks_stay_with_their_moment_and_leave_with_it(qapp: QApplication) -> None:
    chart = HistoryChart()
    chart.add_mark("shift_mode", "Turbo")  # nothing recorded yet
    assert chart.marks == []
    chart.add_sample(60, 50)
    chart.add_mark("shift_mode", "Turbo")
    chart.add_mark("cooler_boost", "Cooler Boost on")
    chart.add_mark("shift_mode", "Eco")  # same moment: the last choice counts
    assert chart.marks == [(0, "Eco, Cooler Boost on")]
    for _ in range(chart.CAPACITY - 1):
        chart.add_sample(60, 50)
    assert chart.marks == [(0, "Eco, Cooler Boost on")]
    chart.resize(500, 130)
    assert not chart.grab().isNull()
    assert "Cooler Boost on" in chart.accessibleDescription()
    chart.add_sample(60, 50)
    assert chart.marks == []


def test_the_newest_mark_always_shows_its_name() -> None:
    # Position, width and text, oldest first, on a chart 400 wide.
    marks = [(100.0, 60.0, "Eco"), (300.0, 60.0, "Comfort"), (380.0, 90.0, "Turbo")]
    assert place_names(marks, 400) == [(310.0, "Turbo"), (100.0, "Eco")]


def test_change_text_is_short_and_plain() -> None:
    assert change_text("shift_mode", "turbo") == "Turbo"
    assert change_text("fan_mode", "silent") == "Silent fans"
    assert change_text("cooler_boost", True) == "Cooler Boost on"
    assert change_text("cooler_boost", False) == "Cooler Boost off"


def test_dashboard_marks_reported_changes_only(qapp: QApplication) -> None:
    system = ModuleModel("system", FakeModule(STATES["system"]), STATES["system"], {})
    fake = FakeModule(STATES["performance"])
    performance = ModuleModel("performance", fake, fake.state, SCHEMAS["performance"])
    page = DashboardPage(system, performance)
    assert page.chart.marks == []
    fake.error = RuntimeError("write failed")
    performance.request({"shift_mode": "turbo"})
    assert page.chart.marks == []  # refused by the laptop: nothing changed
    state = copy.deepcopy(fake.state)
    state["settings"]["cooler_boost"] = True  # Fn key or an automation rule
    fake.state_callbacks[0](state)
    assert [text for _index, text in page.chart.marks] == ["Cooler Boost on"]


# -- motion --------------------------------------------------------------------


def test_reduced_motion_is_remembered_and_offered_on_the_dashboard(qapp: QApplication) -> None:
    system = ModuleModel("system", FakeModule(STATES["system"]), STATES["system"], {})
    page = DashboardPage(system)
    assert not motion.reduced() and not page.reduce_motion.isChecked()
    page.reduce_motion.click()
    assert motion.reduced()
    assert DashboardPage(system).reduce_motion.isChecked()


def test_controls_show_the_new_choice_at_once_and_can_be_interrupted(
    qapp: QApplication,
) -> None:
    choice = Segmented([("a", "First"), ("b", "Second choice")])
    choice.set_value("a")
    choice.show()
    qapp.processEvents()
    choice.button_for("b").click()
    assert choice.value() == "b" and choice.moving
    choice.button_for("a").click()
    assert choice.value() == "a"
    motion.set_reduced(True)
    choice.button_for("b").click()
    assert not choice.moving
    choice.hide()
    toggle = Toggle()
    toggle.setChecked(True)  # hidden: no movement to watch
    assert toggle.knob_position == 1
