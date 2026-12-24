"""MSI Center main window (requires PyQt6)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from msi_center import __version__
from msi_center.clients.gui.apps_page import AppsPage
from msi_center.clients.gui.apps_panel import ActivityMonitor
from msi_center.clients.gui.dashboard_page import DashboardPage
from msi_center.clients.gui.labels import reason_sentence
from msi_center.clients.gui.model import ModuleModel
from msi_center.clients.gui.module_page import (
    BatteryPage,
    ModulePage,
    PerformancePage,
    SystemControlsPage,
)
from msi_center.clients.gui.profiles_page import ProfilesPage
from msi_center.clients.gui.update import UpdateControl
from msi_center.clients.gui.widgets import Page, button, text_label
from msi_center.modules.lighting.ui import LightingController, LightingPage

START_COMMAND = "sudo systemctl enable --now msi-centered"
# Most used first; modules this GUI does not know follow in daemon order.
_ORDER = ("system", "performance", "fan_thermal", "battery", "lighting", "system_controls")


class ConnectionPage(QWidget):
    """Shown while there is no daemon to talk to."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 28)
        column = QWidget()
        column.setMaximumWidth(520)
        body = QVBoxLayout(column)
        body.setSpacing(12)
        self.title = text_label(role="title", wrap=True)
        self.message = text_label(role="soft", wrap=True)
        self.command = QLineEdit(START_COMMAND)
        self.command.setReadOnly(True)
        self.command.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.command.setAccessibleName("Command that starts the service")
        self.command.setCursorPosition(0)
        self.retry_btn = button("Try again", "primary")
        self.detail = text_label(role="soft", wrap=True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for widget in (self.title, self.message, self.command):
            body.addWidget(widget)
        body.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignLeft)
        body.addWidget(self.detail)
        layout.addStretch(2)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(column, 4)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(3)
        self.show_connecting()

    def show_connecting(self) -> None:
        self.title.setText("Connecting…")
        self.message.setText("Waiting for the msi-centered service.")
        for widget in (self.command, self.retry_btn, self.detail):
            widget.setVisible(False)

    def show_failure(self, detail: str) -> None:
        self.title.setText("The MSI Center service is not running")
        self.message.setText(
            "This window needs msi-centered to read and change hardware settings. "
            "Start it with this command. The window connects by itself once it runs."
        )
        self.detail.setText(detail)
        self.command.setVisible(True)
        self.retry_btn.setVisible(True)
        self.detail.setVisible(bool(detail))


class MainWindow(QMainWindow):
    retry_requested = pyqtSignal()  # type: ignore[call-arg]

    def __init__(
        self,
        modules: list[dict[str, Any]] | None = None,
        lighting_controller: LightingController | None = None,
        lighting_state: dict[str, Any] | None = None,
        *,
        module_controllers: Mapping[str, Any] | None = None,
        module_states: Mapping[str, dict[str, Any]] | None = None,
        module_schemas: Mapping[str, dict[str, Any]] | None = None,
        profiles_controller: Any | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("MSI Center")
        self.setMinimumSize(640, 480)
        self.resize(980, 780)
        self.models: dict[str, ModuleModel] = {}
        self.pages: dict[str, QWidget] = {}
        self.monitor = ActivityMonitor(parent=self)

        self.root = QStackedWidget()
        self.connection = ConnectionPage()
        self.connection.retry_btn.clicked.connect(self.retry_requested)
        self.root.addWidget(self.connection)
        self._main = QWidget()
        layout = QHBoxLayout(self._main)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(196)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(10, 20, 10, 12)
        self.module_list = QListWidget()
        self.module_list.setObjectName("navList")
        self.module_list.setAccessibleName("Pages")
        self.module_list.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.module_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.module_list, 1)
        self.update_control = UpdateControl()
        side.addWidget(self.update_control)
        self.about_btn = button("About MSI Center", "quiet")
        self.about_btn.clicked.connect(self._show_about)
        side.addWidget(self.about_btn, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(sidebar)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.root.addWidget(self._main)
        self.setCentralWidget(self.root)
        self.module_list.currentRowChanged.connect(self.stack.setCurrentIndex)

        if modules is not None:
            self.load(
                modules,
                lighting_controller,
                lighting_state,
                module_controllers=module_controllers,
                module_states=module_states,
                module_schemas=module_schemas,
                profiles_controller=profiles_controller,
            )

    # -- connection ------------------------------------------------------------

    def show_connecting(self) -> None:
        self.connection.show_connecting()
        self.root.setCurrentWidget(self.connection)

    def show_unavailable(self, detail: str) -> None:
        self.connection.show_failure(detail)
        self._rest_focus()
        self.root.setCurrentWidget(self.connection)

    # -- pages -----------------------------------------------------------------

    def load(
        self,
        modules: list[dict[str, Any]],
        lighting_controller: LightingController | None = None,
        lighting_state: dict[str, Any] | None = None,
        *,
        module_controllers: Mapping[str, Any] | None = None,
        module_states: Mapping[str, dict[str, Any]] | None = None,
        module_schemas: Mapping[str, dict[str, Any]] | None = None,
        profiles_controller: Any | None = None,
    ) -> None:
        """Build every page from what the daemon reported, keeping the open page."""
        open_page = next(
            (key for key, page in self.pages.items() if page is self.stack.currentWidget()),
            None,
        )
        self._clear_pages()
        controllers = dict(module_controllers or {})
        if lighting_controller is not None:
            controllers["lighting"] = lighting_controller
        states = dict(module_states or {})
        if lighting_state is not None:
            states["lighting"] = lighting_state
        schemas = module_schemas or {}

        def rank(module: dict[str, Any]) -> int:
            module_id = module.get("id")
            return _ORDER.index(module_id) if module_id in _ORDER else len(_ORDER)

        ordered = sorted(modules, key=rank)
        titles: dict[str, str] = {}
        for module in ordered:
            module_id = str(module.get("id") or "")
            titles[module_id] = str(module.get("title") or module_id or "Module")
            if module_id not in controllers:
                continue
            model = ModuleModel(
                titles[module_id],
                controllers[module_id],
                states.get(module_id),
                schemas.get(module_id),
                self,
            )
            if module.get("status") == "unavailable":
                model.set_available(False, module.get("reason"))
            self.models[module_id] = model

        for module in ordered:
            module_id = str(module.get("id") or "")
            title = titles[module_id]
            own_model = self.models.get(module_id)
            if own_model is None:
                self._add_page(module_id, title, self._placeholder(title, module))
                continue
            page = self._build_page(module_id, title, own_model)
            if page is not None:
                self._add_page(module_id, title, page, own_model)
        dashboard = self.pages.get("system")
        if isinstance(dashboard, DashboardPage):
            self._add_page("apps", "Apps", AppsPage(self.monitor))
            dashboard.apps.all_requested.connect(self._open_apps)
        if profiles_controller is not None:
            self._add_page(
                "profiles",
                "Profiles & Automation",
                ProfilesPage(profiles_controller, self.current_settings),
            )
        if not self.pages:
            empty = Page("MSI Center")
            empty.content.addWidget(
                text_label("The service is running but reported no modules.", "soft")
            )
            empty.content.addStretch(1)
            self._add_page("", "Modules", empty)
        row = list(self.pages).index(open_page) if open_page in self.pages else 0
        self.module_list.setCurrentRow(row)
        self.stack.setCurrentIndex(row)
        self.root.setCurrentWidget(self._main)
        self._rest_focus()

    def _open_apps(self) -> None:
        self.module_list.setCurrentRow(list(self.pages).index("apps"))

    def _rest_focus(self) -> None:
        """Start without a focus ring; the first Tab goes to the page list."""
        self.setFocus()

    def _build_page(self, module_id: str, title: str, model: ModuleModel) -> QWidget | None:
        if module_id == "system":
            return DashboardPage(model, self.models.get("performance"), monitor=self.monitor)
        if module_id == "performance":
            return PerformancePage(model, self.models.get("fan_thermal"))
        if module_id == "fan_thermal" and "performance" in self.models:
            return None  # part of the Performance page
        if module_id == "battery":
            return BatteryPage(model)
        if module_id == "lighting":
            return LightingPage(model, self.models.get("system_controls"))
        if module_id == "system_controls":
            skip = ("keyboard_backlight",) if "lighting" in self.models else ()
            return SystemControlsPage(model, title, skip=skip)
        return ModulePage(title, model)

    def _add_page(
        self, key: str, title: str, page: QWidget, model: ModuleModel | None = None
    ) -> None:
        self.pages[key] = page
        self.module_list.addItem(title)
        self.stack.addWidget(page)
        item = self.module_list.item(self.module_list.count() - 1)
        if model is None or item is None:
            return

        def mark() -> None:
            font = item.font()
            font.setItalic(not model.available)
            item.setFont(font)
            text = "" if model.available else reason_sentence(model.reason)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, text)

        model.changed.connect(mark)
        mark()

    def _placeholder(self, title: str, module: Mapping[str, Any]) -> Page:
        page = Page(title)
        reason = module.get("reason")
        text = (
            reason_sentence(str(reason))
            if reason
            else "This version of MSI Center has no page for this module yet."
        )
        page.content.addWidget(text_label(text, "soft", wrap=True))
        page.content.addStretch(1)
        return page

    def _clear_pages(self) -> None:
        for model in self.models.values():
            model.changed.disconnect()
            model.deleteLater()
        self.models = {}
        self.pages = {}
        self.module_list.blockSignals(True)
        self.module_list.clear()
        self.module_list.blockSignals(False)
        while self.stack.count():
            page = self.stack.widget(0)
            if page is None:
                break
            self.stack.removeWidget(page)
            page.deleteLater()

    def current_settings(self) -> dict[str, dict[str, Any]]:
        """What a new profile should hold: every known, non-experimental setting."""
        result: dict[str, dict[str, Any]] = {}
        for module_id, model in self.models.items():
            if not model.available:
                continue
            if module_id == "lighting":
                if model.state.get("known") and model.settings:
                    result[module_id] = dict(model.settings)
                continue
            values = {
                str(spec.get("key")): model.settings.get(str(spec.get("key")))
                for spec in model.specs
                if spec.get("risk") != "experimental"
            }
            known = {key: value for key, value in values.items() if value is not None}
            if known:
                result[module_id] = known
        return result

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "About MSI Center",
            f"MSI Center {__version__}\n"
            "Modular MSI laptop control center for Linux.\n\n"
            "Developer: sarpowsky\n"
            "Keyboard RGB protocol reverse engineering: natanalt\n"
            "License: MIT",
        )
