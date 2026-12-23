"""Memory, storage and battery as parts of the laptop, and where the numbers come from."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import STATES, FakeModule, FakeUsage, build_window
from PyQt6.QtWidgets import QApplication

from msi_center.backends.host import HostSystem
from msi_center.clients.gui.dashboard_page import DashboardPage
from msi_center.clients.gui.labels import memory_modules, size_text, usage_line
from msi_center.clients.gui.model import ModuleModel
from msi_center.clients.gui.parts import cell_shares
from msi_center.clients.gui.theme import LIGHT, stylesheet
from msi_center.clients.gui.usage import Usage, UsageReader


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _proc(root: Path, stat: str, meminfo: str) -> UsageReader:
    (root / "proc").mkdir(exist_ok=True)
    (root / "proc/stat").write_text(stat)
    (root / "proc/meminfo").write_text(meminfo)
    disk = SimpleNamespace(f_frsize=1000, f_blocks=1000, f_bfree=300, f_bavail=200)
    return UsageReader(HostSystem(root), disk=lambda: disk)


def test_usage_is_read_from_proc_and_the_home_file_system(tmp_path: Path) -> None:
    memory = "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 400 kB\n"
    # user nice system idle iowait irq softirq steal guest guest_nice
    reader = _proc(tmp_path, "cpu  100 0 100 700 100 0 0 0 50 0\ncpu0 1 1 1 1\n", memory)
    first = reader.read()
    assert first.cpu_percent is None  # a load needs two readings
    assert (first.memory_used, first.memory_total) == (600 * 1024, 1000 * 1024)
    assert first.memory_percent == 60
    # Like df: space reserved for root does not count as free.
    assert (first.disk_used, first.disk_total) == (700_000, 900_000)
    (tmp_path / "proc/stat").write_text("cpu  130 0 120 720 130 0 0 0 80 0\n")
    assert reader.read().cpu_percent == 50  # guest time is already part of user time
    assert reader.read().cpu_percent is None  # no time passed


def test_missing_or_broken_sources_are_no_reading(tmp_path: Path) -> None:
    def fail() -> object:
        raise OSError

    assert UsageReader(HostSystem(tmp_path), disk=fail).read() == Usage()
    broken = _proc(tmp_path, "cpu x y\n", "MemTotal: many kB\nMemAvailable\n").read()
    assert broken.cpu_percent is None and broken.memory_percent is None


def test_sizes_are_short() -> None:
    assert size_text(8.13 * 2**30, 15.4 * 2**30, memory=True) == "8.1 of 15.4 GiB"
    assert size_text(312e9, 860e9) == "312 of 860 GB"
    assert size_text(1.25e12, 2e12) == "1.2 of 2 TB"
    assert usage_line("8.1 of 16 GB", 44, 51) == "8.1 of 16 GB, 44\u00a0°C"
    assert usage_line("15 of 16 GB", None, 95) == "Almost full, 15 of 16 GB"


def test_as_many_memory_modules_as_report() -> None:
    chip = {"chip": "spd5118", "value_c": 40}
    assert memory_modules({"temperatures": [chip]}) == 1
    assert memory_modules({"temperatures": [chip] * 4}) == 2
    assert memory_modules({}) == 2


def test_cells_fill_one_after_another() -> None:
    assert cell_shares(50, 4) == [1, 1, 0, 0]
    assert cell_shares(37.5, 4) == [1, 0.5, 0, 0]
    assert cell_shares(None, 2) == [0, 0]
    assert cell_shares(140, 2) == [1, 1]


def test_dashboard_shows_what_is_full_and_how_warm(qapp: QApplication) -> None:
    system = ModuleModel("system", FakeModule(STATES["system"]), STATES["system"], {})
    page = DashboardPage(system, usage=FakeUsage())
    assert page.memory.value.text() == "53%"
    assert page.memory.detail.text() == "8.2 of 15.4 GiB, 44\u00a0°C"  # the warmer module
    assert page.storage.value.text() == "36%"
    assert page.storage.detail.text() == "312 of 860 GB, 41\u00a0°C"
    assert page.battery.value.text() == "78%"
    assert page.battery.detail.text() == "Not charging, limit is 80%"
    assert "load 23%" in page.cooler.accessibleDescription()
    assert "Memory 53%" in page.memory.drawing.accessibleName()
    page.resize(700, 700)
    assert not page.grab().isNull()


def test_dashboard_fits_the_smallest_window_with_large_text(qapp: QApplication) -> None:
    window, _controllers, _profiles = build_window()
    window.setStyleSheet(stylesheet(LIGHT, 18))
    window.resize(window.minimumSize())
    window.show()
    for _ in range(4):
        qapp.processEvents()
    page = window.pages["system"]
    assert page.widget().width() <= page.viewport().width()
    window.close()


def test_dashboard_survives_without_usage_readings(qapp: QApplication) -> None:
    state = copy.deepcopy(STATES["system"])
    state["temperatures"] = []
    system = ModuleModel("system", FakeModule(state), state, {})
    page = DashboardPage(system, usage=FakeUsage(Usage()))
    assert page.memory.value.text() == "–"
    assert page.memory.detail.text() == "No reading"
    assert "load" not in page.cooler.accessibleDescription()
