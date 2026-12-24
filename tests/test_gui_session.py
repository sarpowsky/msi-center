"""Connecting, losing and finding the daemon again, on a private bus only."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from msi_center.clients.gui.session import Session
from msi_center.clients.gui.window import MainWindow
from msi_center.modules.battery import BatteryModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _wait(predicate: Callable[[], bool], timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    while not predicate() and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert predicate()


def _connected(window: MainWindow) -> bool:
    return window.root.currentWidget() is not window.connection


def test_window_follows_the_daemon_through_stop_and_start(
    qapp: QApplication,
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory: Any,
) -> None:
    window = MainWindow()
    session = Session(window, private_bus)
    session.retry_timer.setInterval(100)
    try:
        session.connect_now()
        _wait(lambda: not window.connection.retry_btn.isHidden())
        assert not _connected(window)

        def modules() -> list[Any]:
            return [PerformanceModule(), BatteryModule(), SystemModule()]

        handle = daemon_thread_factory(healthy_root, modules=modules())
        _wait(lambda: _connected(window))
        assert list(window.pages) == ["system", "performance", "battery", "apps", "profiles"]
        model = window.models["performance"]
        assert model.value("shift_mode") == "comfort"
        model.request({"shift_mode": "sport"})
        _wait(lambda: not model.busy and model.settings["shift_mode"] == "sport")

        handle.stop()
        _wait(lambda: not _connected(window))
        assert "stopped" in window.connection.detail.text()

        daemon_thread_factory(healthy_root, modules=modules())
        _wait(lambda: _connected(window))
        assert window.models["performance"].value("shift_mode") == "sport"
    finally:
        session.close()


class _BrokenBridge:
    started = 0
    closed = 0

    def __init__(self, bus_address: str | None = None) -> None:
        pass

    def start(self) -> None:
        type(self).started += 1

    def add_listener(self, listener: Any) -> None:
        pass

    def list_modules(self) -> Future[Any]:
        future: Future[Any] = Future()
        future.set_exception(RuntimeError("daemon exploded"))
        return future

    def close(self) -> None:
        type(self).closed += 1


def test_failure_keeps_the_window_and_retry_tries_again(qapp: QApplication) -> None:
    window = MainWindow()
    session = Session(window, bridge_factory=_BrokenBridge)
    session.connect_now()
    _wait(lambda: "daemon exploded" in window.connection.detail.text())
    window.connection.retry_btn.click()
    assert "Connecting" in window.connection.title.text()
    _wait(lambda: _BrokenBridge.closed == 2)
    _wait(lambda: not window.connection.retry_btn.isHidden())
    session.close()
    session.connect_now()
    assert _BrokenBridge.started == 2
