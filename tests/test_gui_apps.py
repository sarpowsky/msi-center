"""The busiest apps and GPU readings on the Dashboard, with made-up apps."""

from __future__ import annotations

import copy
import os
import time
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import STATES, FakeActivity, FakeModule, FakeUsage, build_window
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from msi_center.clients.gui import apps_panel
from msi_center.clients.gui.activity import Activity, App, Gpu
from msi_center.clients.gui.apps_page import AppsPage
from msi_center.clients.gui.apps_panel import ActivityMonitor, AppsPanel
from msi_center.clients.gui.dashboard_page import DashboardPage
from msi_center.clients.gui.model import ModuleModel


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _pids(panel: AppsPanel) -> list[int]:
    return [row.app.pid for row in panel.rows if not row.isHidden() and row.app is not None]


def test_dashboard_reads_apps_only_while_it_shows(qapp: QApplication) -> None:
    state = copy.deepcopy(STATES["system"])
    page = DashboardPage(
        ModuleModel("system", FakeModule(state), state, {}),
        usage=FakeUsage(),  # type: ignore[arg-type]
        monitor=ActivityMonitor(FakeActivity()),
    )
    assert not page.monitor.running
    page.show()
    assert page.monitor.running
    deadline = time.time() + 5
    while not _pids(page.apps) and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert _pids(page.apps) == [101, 102, 103, 104, 105]
    assert page.gpu_text.text() == "RTX 4070: 5 of 8 GiB memory, 84 W"
    assert "GPU load 76%" in page.cooler.accessibleDescription()
    page.hide()
    assert not page.monitor.running


def test_order_and_values(qapp: QApplication) -> None:
    panel = AppsPanel()
    panel.show_activity(FakeActivity().read())
    assert panel.rows[0].value.text() == "14%"
    assert panel.rows[4].value.text() == "under 1%"
    panel.order.button_for("memory").click()
    assert _pids(panel) == [101, 102, 104, 103, 106]
    assert panel.rows[0].value.text() == "5.0 GiB"
    panel.order.button_for("gpu").click()
    assert _pids(panel) == [101, 102, 103]  # only what uses the GPU
    assert panel.rows[0].value.text() == "71%, 4.0 GiB"
    assert panel.rows[2].close_btn.isHidden()  # Xorg

    panel.show_activity(Activity(FakeActivity().read().apps, Gpu(awake=False)))
    assert panel.order.value() == "cpu" and panel.order.button_for("gpu").isHidden()


def test_first_reading_has_no_cpu_load_yet(qapp: QApplication) -> None:
    panel = AppsPanel()
    panel.show_activity(Activity((App(1, 1, "a", memory=5),)))
    assert panel.status.text() == "Measuring…" and not panel.status.isHidden()


def test_close_asks_first_and_keeps_the_clicked_app(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[str] = []
    monkeypatch.setattr(apps_panel, "close_app", lambda app: not closed.append(app.name))
    panel = AppsPanel()
    panel.show_activity(FakeActivity().read())

    panel.rows[1].close_btn.click()
    assert panel.box is not None and "firefox" in panel.box.text()
    panel.show_activity(Activity((App(7, 7, "other", 50, closable=True),)))
    assert closed == []
    for item in panel.box.buttons():
        if panel.box.buttonRole(item) == QMessageBox.ButtonRole.DestructiveRole:
            item.click()
            break
    assert closed == ["firefox"]
    assert panel.feedback.toolTip() == "Asked firefox to close"

    panel.rows[0].close_btn.click()
    cancel = panel.box.button(QMessageBox.StandardButton.Cancel)
    assert cancel is not None
    cancel.click()
    assert closed == ["firefox"]


def _names(page: AppsPage) -> list[str]:
    return [page.shown.index(row, 0).data() for row in range(page.shown.rowCount())]


def _apps_page() -> AppsPage:
    page = AppsPage(ActivityMonitor(FakeActivity()))
    page.show_activity(FakeActivity().read())
    return page


def test_apps_page_lists_filters_and_sorts(qapp: QApplication) -> None:
    page = _apps_page()
    assert _names(page) == ["game-with-a-rather-long-name", "firefox", "code", "msi-center-gui"]
    assert page.subtitle_label.text() == "4 running"
    page.scope.button_for(False).click()
    assert "kworker/u64:3" in _names(page) and len(_names(page)) == 6
    page.search.setText(" FIRE ")
    assert _names(page) == ["firefox"]
    page.search.clear()
    page.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    assert _names(page)[:3] == ["game-with-a-rather-long-name", "firefox", "code"]
    assert not page.table.isColumnHidden(3)
    page.show_activity(Activity(FakeActivity().read().apps, None))
    assert page.table.isColumnHidden(3)


def test_apps_page_keeps_the_selection_while_values_change(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[str] = []
    monkeypatch.setattr(apps_panel, "close_app", lambda app: not closed.append(app.name))
    page = _apps_page()
    assert not page.close_btn.isEnabled()
    page.table.setCurrentIndex(page.shown.index(1, 0))
    assert page.close_btn.isEnabled()
    apps = FakeActivity().read().apps
    busier = replace(apps[1], cpu_percent=90)
    page.show_activity(Activity((App(200, 1, "new", 50, own=True), busier, *apps[2:])))
    assert _names(page)[:2] == ["firefox", "new"]
    assert page.selected() == busier

    page.close_btn.click()
    for item in page.box.buttons():
        if page.box.buttonRole(item) == QMessageBox.ButtonRole.DestructiveRole:
            item.click()
            break
    assert closed == ["firefox"] and page.status_label.text() == "Asked firefox to close"
    page.show_activity(Activity(apps[2:]))
    assert page.selected() is None or page.selected() != busier


def test_system_apps_cannot_be_closed_from_the_page(qapp: QApplication) -> None:
    page = _apps_page()
    page.scope.button_for(False).click()
    page.table.setCurrentIndex(page.shown.index(_names(page).index("Xorg"), 0))
    assert not page.close_btn.isEnabled()
    assert "system" in page.close_btn.toolTip()


def test_pages_share_one_monitor(qapp: QApplication) -> None:
    window, _controllers, _profiles = build_window()
    window.show()
    qapp.processEvents()
    dashboard = window.pages["system"]
    assert window.monitor.running
    dashboard.apps.all_btn.click()
    qapp.processEvents()
    assert window.stack.currentWidget() is window.pages["apps"]
    assert window.monitor.running
    window.module_list.setCurrentRow(1)
    qapp.processEvents()
    assert not window.monitor.running
    window.module_list.setCurrentRow(0)
    window._clear_pages()  # the daemon restarted
    assert not window.monitor.running
    window.close()


def test_apps_page_fits_the_smallest_window(qapp: QApplication) -> None:
    window, _controllers, _profiles = build_window()
    window.show()
    window.resize(window.minimumSize())
    window.module_list.setCurrentRow(list(window.pages).index("apps"))
    qapp.processEvents()
    page = window.pages["apps"]
    assert page.widget().width() <= page.viewport().width()
    window.close()
