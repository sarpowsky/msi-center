"""Dashboard: how the laptop is doing now, and the switches used most."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from msi_center.clients.gui import motion
from msi_center.clients.gui.controls import bind_feedback
from msi_center.clients.gui.cooler import CoolerView
from msi_center.clients.gui.labels import (
    battery_line,
    change_text,
    cpu_temperature,
    gpu_temperature,
    main_fans,
    percent_text,
    reason_sentence,
    sensor_groups,
)
from msi_center.clients.gui.model import ModuleModel
from msi_center.clients.gui.module_page import SettingsPanel
from msi_center.clients.gui.widgets import (
    BatteryGauge,
    Check,
    Disclosure,
    HistoryChart,
    Notice,
    Page,
    Panel,
    button,
    text_label,
)

_SAMPLE_MS = 2000
# Settings whose effect shows up in the temperatures.
_MARKED = ("shift_mode", "fan_mode", "cooler_boost")
# Doctor findings that are optional security or setup cleanup, not a malfunction.
_ADVICE_CODES = frozenset(
    {
        "ec_sys_write_support",
        "ec_sys_write_support_configured",
        "hidraw_world_writable",
        "legacy_udev_rule",
        "legacy_udev_rule_present",
        "legacy_install",
        "competing_tool_installed",
        "battery_charge_threshold_missing",
    }
)
_DEVICE_FIELDS = (
    ("product_name", "Model"),
    ("board_name", "Board"),
    ("board_profile", "Board profile"),
    ("bios_version", "BIOS"),
    ("msi_ec_fw_version", "EC firmware"),
    ("kernel_release", "Kernel"),
)


class DashboardPage(Page):
    def __init__(self, system: ModuleModel, performance: ModuleModel | None = None) -> None:
        super().__init__("Dashboard")
        self.model = system
        self._sensor_keys: list[tuple[str, str]] = []
        self.sensor_labels: list[QLabel] = []

        self.health_notice = Notice()
        self.content.addWidget(self.health_notice)

        self.cooler = CoolerView()
        self.content.addWidget(self.cooler)
        self.more_fans = text_label(role="soft")
        self.content.addWidget(self.more_fans)
        self.chart = HistoryChart()
        self.content.addWidget(self.chart)

        self.modes: SettingsPanel | None = None
        if performance is not None:
            self.modes = SettingsPanel(performance)
            self.content.addWidget(self.modes)
            bind_feedback(self, performance)
            self._performance = performance
            self._marked = self._reported()
            performance.changed.connect(self._mark_changes)

        battery = Panel()
        head = QHBoxLayout()
        self.battery_label = text_label("Battery", "label")
        self.battery_state = text_label(role="soft")
        head.addWidget(self.battery_label, 1)
        head.addWidget(self.battery_state)
        battery.body.addLayout(head)
        self.battery_gauge = BatteryGauge()
        battery.body.addWidget(self.battery_gauge)
        self.battery_panel = battery
        self.content.addWidget(battery)
        self.checks_button = Disclosure("System checks")
        self.checks_button.setToolTip(
            "Optional setup and security notes from msi-center doctor. "
            "They do not stop the laptop or MSI Center from working."
        )
        self.checks_button.toggled.connect(self._toggle_checks)
        self.checks_button.setVisible(False)
        self.content.addWidget(self.checks_button)
        self.advice_notice = Notice()
        self.advice_notice.setVisible(False)
        self.content.addWidget(self.advice_notice)

        self.details_button = Disclosure("All sensors and system details")
        self.details_button.toggled.connect(self._toggle_details)
        self.refresh_btn = button("Refresh", "quiet")
        self.refresh_btn.setToolTip("Read the sensors again now")
        self.refresh_btn.clicked.connect(system.refresh)
        tools = QHBoxLayout()
        tools.addWidget(self.details_button)
        tools.addStretch(1)
        tools.addWidget(self.refresh_btn)
        self.content.addLayout(tools)
        self.details = Panel()
        self.sensor_grid = QGridLayout()
        self.sensor_grid.setHorizontalSpacing(36)
        self.sensor_grid.setVerticalSpacing(20)
        self.details.body.addLayout(self.sensor_grid)
        self.reduce_motion = Check("Reduce motion")
        self.reduce_motion.setToolTip("Keep the fans in the drawing and the switches still")
        self.reduce_motion.setChecked(motion.reduced())
        self.reduce_motion.toggled.connect(motion.set_reduced)
        self.details.body.addWidget(self.reduce_motion, 0, Qt.AlignmentFlag.AlignLeft)
        self.details.setVisible(False)
        self.content.addWidget(self.details)
        self.content.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(_SAMPLE_MS)
        self._timer.timeout.connect(self._sample)
        self._timer.start()
        bind_feedback(self, system)
        system.changed.connect(self.sync)
        self.sync()
        self._sample()

    def _toggle_details(self, shown: bool) -> None:
        self.details.setVisible(shown)

    def _toggle_checks(self, shown: bool) -> None:
        self.advice_notice.setVisible(shown and bool(self.advice_notice.text))

    def _reported(self) -> dict[str, Any]:
        settings = self._performance.settings
        return {key: settings[key] for key in _MARKED if settings.get(key) is not None}

    def _mark_changes(self) -> None:
        """Mark what the laptop reports as changed, whoever changed it."""
        now = self._reported()
        for key, value in now.items():
            if key in self._marked and self._marked[key] != value:
                self.chart.add_mark(key, change_text(key, value))
        self._marked.update(now)

    def _sample(self) -> None:
        if self.model.available:
            state = self.model.state
            self.chart.add_sample(cpu_temperature(state), gpu_temperature(state))

    def sync(self) -> None:
        state = self.model.state
        device = state.get("device")
        details: Mapping[str, Any] = device if isinstance(device, dict) else {}
        self.subtitle_label.setText(str(details.get("product_name") or ""))
        self.refresh_btn.setEnabled(self.model.available and not self.model.refreshing)
        fans = main_fans(state)
        self.cooler.set_readings(cpu_temperature(state), gpu_temperature(state), fans)
        extra = "    ".join(f"{fan.name}  {fan.text}" for fan in fans[2:])
        self.more_fans.setText(extra)
        self.more_fans.setVisible(bool(extra))
        self._sync_battery(state)
        self._sync_health(state)
        self._sync_details(state, details)

    def _sync_battery(self, state: Mapping[str, Any]) -> None:
        raw = state.get("battery")
        item = raw[0] if isinstance(raw, list) and raw and isinstance(raw[0], dict) else None
        self.battery_panel.setVisible(item is not None)
        if item is None:
            return
        self.battery_label.setText(f"Battery  {percent_text(item.get('capacity_percent'))}")
        self.battery_state.setText(battery_line(item))
        self.battery_gauge.set_values(item.get("capacity_percent"), item.get("charge_limit"))

    def _sync_health(self, state: Mapping[str, Any]) -> None:
        """Serious findings go on top; setup advice waits under System checks."""
        serious: list[str] = []
        advice: list[str] = []
        reason = self.model.reason or state.get("reason")
        if reason:
            serious.append(reason_sentence(str(reason)))
        raw = state.get("warnings")
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict) or not item.get("message"):
                continue
            code = str(item.get("code") or "")
            if code in _ADVICE_CODES or item.get("severity") in {"low", "info"}:
                advice.append(str(item["message"]))
            else:
                serious.append(str(item["message"]))
        for notice, kind, messages in (
            (self.health_notice, "warning", serious),
            (self.advice_notice, "advice", advice),
        ):
            text = "\n".join(messages)
            if not text:
                notice.clear()
            elif text != notice.text:
                notice.show_message(kind, text)
        count = len(advice)
        if count:
            self.checks_button.setText(
                "System checks (1)" if count == 1 else f"System checks ({count})"
            )
            self.checks_button.setVisible(True)
            self.advice_notice.setVisible(self.checks_button.isChecked())
        else:
            self.checks_button.setChecked(False)
            self.checks_button.setVisible(False)
            self.advice_notice.setVisible(False)

    def _sync_details(self, state: Mapping[str, Any], device: Mapping[str, Any]) -> None:
        groups = [
            (group.title, [(s.name, s.text, s.source) for s in group.sensors])
            for group in sensor_groups(state)
        ]
        system = [
            (label, str(device[key]), key) for key, label in _DEVICE_FIELDS if device.get(key)
        ]
        if system:
            groups.insert(0, ("System", system))
        keys = [(title, name) for title, rows in groups for name, _text, _source in rows]
        values = [row for _title, rows in groups for row in rows]
        if keys != self._sensor_keys:
            self._sensor_keys = keys
            self._rebuild_details(groups)
        for label, (_name, text, source) in zip(self.sensor_labels, values, strict=True):
            label.setText(text)
            label.setToolTip(source)

    def _rebuild_details(self, groups: list[tuple[str, list[tuple[str, str, str]]]]) -> None:
        while self.sensor_grid.count():
            item = self.sensor_grid.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self.sensor_labels = []
        columns: list[QVBoxLayout] = []
        for index in range(2):
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(20)
            columns.append(column)
            self.sensor_grid.addWidget(holder, 0, index)
            self.sensor_grid.setColumnStretch(index, 1)
        heights = [0, 0]
        for title, rows in groups:
            target = heights.index(min(heights))
            heights[target] += len(rows) + 2
            block = QGridLayout()
            block.setVerticalSpacing(4)
            block.setColumnStretch(1, 1)
            block.addWidget(text_label(title, "label"), 0, 0, 1, 2)
            for line, (name, _text, _source) in enumerate(rows, start=1):
                block.addWidget(text_label(name, "soft"), line, 0)
                value = text_label()
                value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                block.addWidget(value, line, 1)
                self.sensor_labels.append(value)
            columns[target].addLayout(block)
        for column in columns:
            column.addStretch(1)
