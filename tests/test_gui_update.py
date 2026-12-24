"""The update button, with the updater replaced: no network and no pacman."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QMessageBox

from msi_center import __version__
from msi_center.clients import updater
from msi_center.clients.gui.update import UpdateControl


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _press(control: UpdateControl) -> None:
    control.button.click()
    assert not control.button.isEnabled()
    deadline = time.time() + 5
    while not control.button.isEnabled() and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert control.button.isEnabled()


def _raise(error: Exception) -> Callable[..., Any]:
    def fail(*args: Any) -> None:
        raise error

    return fail


def test_latest_version_installs_nothing(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updater, "newer_release", lambda: None)
    monkeypatch.setattr(updater, "install_release", _raise(AssertionError("installed")))
    control = UpdateControl()
    _press(control)
    assert control.status.text() == f"{__version__} is the latest version."


def test_one_press_installs_and_then_offers_a_restart(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed: list[str] = []
    monkeypatch.setattr(updater, "newer_release", lambda: "9.0.0")
    monkeypatch.setattr(
        updater, "install_release", lambda version, *rest: installed.append(version)
    )
    control = UpdateControl()
    _press(control)
    assert installed == ["9.0.0"]
    assert control.status.text() == "9.0.0 is installed."
    assert control.button.text() == "Restart MSI Center"
    restarts: list[bool] = []
    monkeypatch.setattr(control, "_restart", lambda: restarts.append(True))
    control.button.click()
    assert restarts == [True]


def test_failure_and_cancel_allow_another_try(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updater, "newer_release", _raise(updater.UpdateError("No route")))
    control = UpdateControl()
    _press(control)
    assert control.status.text() == "Update failed."
    box = control.findChild(QMessageBox)
    assert box is not None and box.text() == "No route"
    box.close()

    monkeypatch.setattr(updater, "newer_release", lambda: "9.0.0")
    monkeypatch.setattr(updater, "install_release", _raise(updater.UpdateCancelled()))
    _press(control)
    assert control.status.text() == "Update cancelled."
    assert control.button.text() == "Check for updates"
