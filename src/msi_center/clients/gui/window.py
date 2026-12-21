"""MSI Center main window (requires PyQt6)."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QWidget,
)

from msi_center import __version__
from msi_center.clients.gui.module_page import DashboardPage, SimpleSettingsPage
from msi_center.clients.gui.profiles_page import ProfilesPage
from msi_center.modules.lighting.ui import LightingController, LightingPage


class MainWindow(QMainWindow):
    def __init__(
        self,
        modules: list[dict[str, Any]],
        lighting_controller: LightingController | None = None,
        lighting_state: dict[str, Any] | None = None,
        *,
        module_controllers: dict[str, Any] | None = None,
        module_states: dict[str, dict[str, Any]] | None = None,
        module_schemas: dict[str, dict[str, Any]] | None = None,
        profiles_controller: Any | None = None,
    ) -> None:
        controllers = module_controllers or {}
        states = module_states or {}
        schemas = module_schemas or {}
        super().__init__()
        self.setWindowTitle("MSI Center")
        self.setMinimumSize(640, 480)
        self.module_list = QListWidget()
        self.module_list.setFixedWidth(180)
        self.stack = QStackedWidget()

        for module in modules:
            title = str(module.get("title") or module.get("id") or "Module")
            self.module_list.addItem(title)
            module_id = str(module.get("id") or "")
            status = module.get("status", "available")
            reason = module.get("reason")
            if module_id == "lighting" and lighting_controller is not None:
                lighting_page = LightingPage(lighting_controller, lighting_state)
                if status == "unavailable":
                    lighting_page.set_available(
                        False,
                        str(reason) if reason is not None else None,
                    )
                self.stack.addWidget(lighting_page)
            elif (
                module_id
                in {"performance", "battery", "system_controls", "fan_thermal"}
                and module_id in controllers
            ):
                settings_page = SimpleSettingsPage(
                    title,
                    schemas.get(module_id, {"settings": []}),
                    controllers[module_id],
                    states.get(module_id),
                )
                if status == "unavailable":
                    settings_page.set_available(
                        False, str(reason) if reason is not None else None
                    )
                self.stack.addWidget(settings_page)
            elif module_id == "system" and module_id in controllers:
                dashboard = DashboardPage(controllers[module_id], states.get(module_id))
                if status == "unavailable":
                    dashboard.set_available(
                        False, str(reason) if reason is not None else None
                    )
                self.stack.addWidget(dashboard)
            else:
                text = f"{title}\nStatus: {module.get('status', 'unknown')}"
                if reason:
                    text += f" ({reason})"
                text += "\nUI not implemented yet"
                placeholder = QLabel(text)
                placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.stack.addWidget(placeholder)

        if profiles_controller is not None:
            self.module_list.addItem("Profiles & Automation")
            self.stack.addWidget(ProfilesPage(profiles_controller))

        if not modules and profiles_controller is None:
            empty = QLabel("No modules available. Is msi-centered running?")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.module_list.addItem("Modules")
            self.stack.addWidget(empty)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.addWidget(self.module_list)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.module_list.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.module_list.setCurrentRow(0)
        self.stack.setCurrentIndex(0)

        menu_bar = self.menuBar()
        if menu_bar is not None:
            help_menu = menu_bar.addMenu("&Help")
            if help_menu is not None:
                about_action = help_menu.addAction("&About")
                if about_action is not None:
                    about_action.triggered.connect(self._show_about)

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
