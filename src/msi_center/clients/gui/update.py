"""The update button: one press looks for a new release and installs it."""

from __future__ import annotations

import sys
import threading
from typing import Any

from PyQt6.QtCore import QProcess, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget

from msi_center import __version__
from msi_center.clients import updater
from msi_center.clients.gui.widgets import button, text_label

_CHECK = "Check for updates"
_RESTART = "Restart MSI Center"


class UpdateControl(QWidget):
    _progress = pyqtSignal(str)  # type: ignore[call-arg]
    _finished = pyqtSignal(str, str)  # type: ignore[call-arg]

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.status = text_label(role="soft", wrap=True)
        self.status.setContentsMargins(12, 0, 0, 0)
        self.status.setVisible(False)
        self.button = button(_CHECK, "quiet")
        self.button.setToolTip("Looks for a new release on GitHub and installs it")
        layout.addWidget(self.status)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        self._installed = False
        self._closing = threading.Event()
        self.worker: threading.Thread | None = None
        self.button.clicked.connect(self._pressed)
        self._progress.connect(self._show)
        self._finished.connect(self._on_finished)
        app: Any = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._closing.set)

    def _show(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _pressed(self) -> None:
        if self._installed:
            self._restart()
            return
        self.button.setEnabled(False)
        self._show("Checking…")
        # Not a daemon thread: closing the window must not cut off a running installation.
        self.worker = threading.Thread(target=self._work)
        self.worker.start()

    def _work(self) -> None:
        try:
            version = updater.newer_release()
            if version is None:
                self._emit(self._finished, "current", "")
                return
            updater.install_release(
                version,
                lambda text: self._emit(self._progress, text),
                self._closing.is_set,
            )
        except updater.UpdateCancelled:
            self._emit(self._finished, "cancelled", "")
        except Exception as exc:
            self._emit(self._finished, "failed", str(exc) or type(exc).__name__)
        else:
            self._emit(self._finished, "installed", version)

    @staticmethod
    def _emit(signal: Any, *args: str) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:  # the window is already gone
            pass

    def _on_finished(self, result: str, detail: str) -> None:
        self.button.setEnabled(True)
        if result == "installed":
            self._installed = True
            self.button.setText(_RESTART)
            self.button.setToolTip("")
            self._show(f"{detail} is installed.")
        elif result == "current":
            self._show(f"{__version__} is the latest version.")
        elif result == "cancelled":
            self._show("Update cancelled.")
        else:
            self._show("Update failed.")
            box = QMessageBox(
                QMessageBox.Icon.Warning,
                "Update failed",
                detail,
                QMessageBox.StandardButton.Close,
                self.window(),
            )
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            box.open()

    def _restart(self) -> None:
        # -P keeps the current folder out of the import path.
        started = QProcess.startDetached(
            sys.executable, ["-P", "-m", "msi_center.clients.gui.app"]
        )
        if started[0] if isinstance(started, tuple) else started:
            QApplication.quit()
        else:
            self._show("Close and reopen MSI Center to finish.")
