"""The busiest apps on the Dashboard, read on a worker thread while the page shows."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QSizePolicy, QVBoxLayout, QWidget

from msi_center.clients.gui.activity import Activity, ActivityReader, App, Gpu, close_app
from msi_center.clients.gui.widgets import Panel, Segmented, button, text_label

_ROWS = 5
_SAMPLE_MS = 2000
_FEEDBACK_MS = 6000


class ActivityMonitor(QObject):
    """One reader for all pages. It runs while at least one of them shows."""

    sampled = pyqtSignal(object)  # type: ignore[call-arg]

    def __init__(self, reader: Any | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self.reader = reader or ActivityReader()
        self.latest: Activity | None = None
        self._pages: set[QObject] = set()
        self._thread: threading.Thread | None = None
        self.sampled.connect(self._keep)
        self._timer = QTimer(self)
        self._timer.setInterval(_SAMPLE_MS)
        self._timer.timeout.connect(self.sample)

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def set_running(self, page: QObject, running: bool) -> None:
        if running:
            self._pages.add(page)
        else:
            self._pages.discard(page)
        if not self._pages:
            self._timer.stop()
        elif not self.running:
            self._timer.start()
            self.sample()

    def _keep(self, activity: Activity) -> None:
        self.latest = activity

    def sample(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        activity = self.reader.read()
        try:
            self.sampled.emit(activity)
        except RuntimeError:  # the page is already gone
            pass


class _NameLabel(QLabel):
    """Shortens a long name instead of widening the page."""

    def __init__(self) -> None:
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ""

    def set_name(self, name: str) -> None:
        self._full = name
        self._fit()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        self.setText(
            self.fontMetrics().elidedText(
                self._full, Qt.TextElideMode.ElideRight, self.width()
            )
        )


class AppRow(QWidget):
    close_requested = pyqtSignal(object)  # type: ignore[call-arg]

    def __init__(self) -> None:
        super().__init__()
        self.app: App | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.name = _NameLabel()
        self.value = text_label()
        self.close_btn = button("Close", "quiet")
        # A row without the button keeps its height and the values stay in one column.
        policy = self.close_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.close_btn.setSizePolicy(policy)
        self.close_btn.clicked.connect(self._close)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.value)
        layout.addWidget(self.close_btn)

    def _close(self) -> None:
        if self.app is not None:
            self.close_requested.emit(self.app)

    def show_app(self, app: App, value: str) -> None:
        self.app = app
        self.name.set_name(app.name)
        self.name.setToolTip(f"{app.name}, process {app.pid}")
        self.value.setText(value)
        self.close_btn.setVisible(app.closable)
        self.close_btn.setAccessibleName(f"Close {app.name}")


def size_text_short(value: int) -> str:
    return f"{value / 2**30:.1f} GiB" if value >= 2**30 else f"{value / 2**20:.0f} MiB"


def percent_text(value: float) -> str:
    return "under 1%" if 0 < value < 1 else f"{value:.0f}%"


def gpu_measured(gpu: Gpu | None) -> bool:
    return gpu is not None and gpu.memory_total is not None


def confirm_close(parent: QWidget, app: App, say: Callable[[str], None]) -> QMessageBox:
    """Ask first. The list may reorder meanwhile; the question keeps the chosen app."""

    def close_now() -> None:
        try:
            asked = close_app(app)
        except OSError as exc:
            say(f"{app.name} could not be closed: {exc.strerror}")
            return
        say(f"Asked {app.name} to close" if asked else f"{app.name} was already closed")

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(f"Close {app.name}?")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(f"Close {app.name}?")
    box.setInformativeText("Work you have not saved in it may be lost.")
    close = box.addButton(f"Close {app.name}", QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    if close is not None:
        close.clicked.connect(close_now)
    box.open()
    return box


_ORDER: dict[str, Callable[[App], tuple[float, float]]] = {
    "cpu": lambda app: (app.cpu_percent or 0.0, 0),
    "memory": lambda app: (app.memory, 0),
    "gpu": lambda app: (app.gpu_percent, app.gpu_memory),
}


class AppsPanel(Panel):
    all_requested = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self) -> None:
        super().__init__()
        self._activity: Activity | None = None
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(text_label("Busiest apps", "label"))
        self.feedback = _NameLabel()  # here, because the page title may be scrolled away
        self.feedback.setProperty("role", "soft")
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.setInterval(_FEEDBACK_MS)
        self._feedback_timer.timeout.connect(lambda: self.feedback.set_name(""))
        head.addWidget(self.feedback, 1)
        self.order = Segmented((("cpu", "CPU"), ("memory", "Memory"), ("gpu", "GPU")))
        self.order.setAccessibleName("Sort apps by")
        self.order.set_value("cpu")
        self.order.selected.connect(lambda _value: self._sync())
        head.addWidget(self.order)
        self.body.addLayout(head)
        self.status = text_label("Measuring…", "soft", wrap=True)
        self.body.addWidget(self.status)
        rows = QVBoxLayout()
        rows.setSpacing(0)
        self.body.addLayout(rows)
        self.rows = [AppRow() for _ in range(_ROWS)]
        for row in self.rows:
            row.setVisible(False)
            row.close_requested.connect(self._confirm)
            rows.addWidget(row)
        self.all_btn = button("Show all apps", "quiet")
        self.all_btn.clicked.connect(self.all_requested)
        self.body.addWidget(self.all_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.order.button_for("gpu").setVisible(False)
        self.box: QMessageBox | None = None

    def show_activity(self, activity: Activity) -> None:
        self._activity = activity
        measured = gpu_measured(activity.gpu)
        self.order.button_for("gpu").setVisible(measured)
        if not measured and self.order.value() == "gpu":
            self.order.set_value("cpu")
        self._sync()

    def _sync(self) -> None:
        if self._activity is None:
            return
        order = str(self.order.value())
        apps = [app for app in self._activity.apps if any(_ORDER[order](app))]
        apps.sort(key=_ORDER[order], reverse=True)
        measuring = order == "cpu" and all(
            app.cpu_percent is None for app in self._activity.apps
        )
        self.status.setText("Measuring…" if measuring else "No app is using it right now.")
        self.status.setVisible(not apps)
        for index, row in enumerate(self.rows):
            row.setVisible(index < len(apps))
            if index < len(apps):
                row.show_app(apps[index], self._value(order, apps[index]))

    @staticmethod
    def _value(order: str, app: App) -> str:
        if order == "memory":
            return size_text_short(app.memory)
        if order == "gpu":
            return f"{percent_text(app.gpu_percent)}, {size_text_short(app.gpu_memory)}"
        return percent_text(app.cpu_percent or 0.0)

    def _confirm(self, app: App) -> None:
        self.box = confirm_close(self, app, self._say)

    def _say(self, text: str) -> None:
        self.feedback.set_name(text)
        self.feedback.setToolTip(text)
        self._feedback_timer.start()
