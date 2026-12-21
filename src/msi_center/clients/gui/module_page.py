"""Schema-driven settings page and read-only Dashboard page (PyQt6)."""

from __future__ import annotations

import copy
from concurrent.futures import Future
from typing import Any

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from msi_center.core.errors import NotAuthorizedError, ValidationError


def _format_curve(value: Any) -> str:
    if not isinstance(value, (list, tuple)):
        return ""
    return ", ".join(
        f"{point[0]}:{point[1]}"
        for point in value
        if isinstance(point, (list, tuple)) and len(point) == 2
    )


def _parse_curve(value: str) -> list[list[int]]:
    points: list[list[int]] = []
    for token in value.split(","):
        piece = token.strip()
        if not piece:
            raise ValidationError("curve contains an empty point")
        if ":" not in piece:
            raise ValidationError(f"curve points must use TEMP:FAN format: {piece!r}")
        temp_text, fan_text = piece.split(":", 1)
        try:
            temperature = int(temp_text.strip())
            fan = int(fan_text.strip())
        except ValueError as exc:
            raise ValidationError("curve points must be integers TEMP:FAN") from exc
        points.append([temperature, fan])
    if not points:
        raise ValidationError("curve must contain at least one point")
    return points


def _format_setting(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    if value is None:
        return "unknown"
    if isinstance(value, list) and value and all(
        isinstance(point, (list, tuple)) and len(point) == 2 for point in value
    ):
        return _format_curve(value)
    return str(value)


def _format_percent(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value}%"
    return "n/a"


def _same_value(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


class SimpleSettingsPage(QWidget):
    apply_finished = pyqtSignal(object, object)  # type: ignore[call-arg]
    apply_failed = pyqtSignal(str)  # type: ignore[call-arg]
    apply_denied = pyqtSignal()  # type: ignore[call-arg]
    external_state = pyqtSignal(object)  # type: ignore[call-arg]
    external_schema = pyqtSignal(object)  # type: ignore[call-arg]
    availability_changed = pyqtSignal(bool, object)  # type: ignore[call-arg]

    def __init__(
        self,
        module_title: str,
        schema: dict[str, Any],
        controller: Any,
        state: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self._title = module_title
        self._schema = copy.deepcopy(schema)
        self._controller = controller
        self._state: dict[str, Any] = copy.deepcopy(state) if state is not None else {}
        self._specs: list[dict[str, Any]] = []
        self._busy = False
        self._alive = True
        self._available = True
        self._unavailable_reason: str | None = None
        self._pending_patch: dict[str, Any] | None = None
        self._apply_warnings: list[str] = []
        self._dirty: set[str] = set()
        self._settings_group: QGroupBox | None = None
        self.inputs: dict[str, QWidget] = {}

        self.destroyed.connect(self._on_destroyed)
        self.apply_finished.connect(self._on_apply_finished)
        self.apply_failed.connect(self._on_apply_failed)
        self.apply_denied.connect(self._on_apply_denied)
        self.external_state.connect(self._on_external_state)
        self.external_schema.connect(self._on_external_schema)
        self.availability_changed.connect(self._on_availability_changed)

        subscribe_state = getattr(controller, "subscribe_state", None)
        if callable(subscribe_state):
            subscribe_state(self._notify_external_state)
        subscribe_availability = getattr(controller, "subscribe_availability", None)
        if callable(subscribe_availability):
            subscribe_availability(self._notify_availability)
        subscribe_schema = getattr(controller, "subscribe_schema", None)
        if callable(subscribe_schema):
            subscribe_schema(self._notify_external_schema)

        self._layout = QVBoxLayout(self)
        self.risk_label = QLabel()
        self.risk_label.setWordWrap(True)
        self.risk_label.setStyleSheet("color: #b26a00; font-weight: bold;")
        self.risk_label.setVisible(False)
        self._layout.addWidget(self.risk_label)
        self._build_form(self._schema)

        buttons = QHBoxLayout()
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.clicked.connect(self._apply)
        buttons.addWidget(self.apply_btn)
        self._layout.addLayout(buttons)

        self.polkit_box = QFrame()
        polkit_layout = QHBoxLayout(self.polkit_box)
        polkit_layout.setContentsMargins(0, 0, 0, 0)
        polkit_layout.addWidget(QLabel("Administrator authorization was denied."), 1)
        self.retry_btn = QPushButton("Retry")
        self.cancel_btn = QPushButton("Cancel")
        self.retry_btn.clicked.connect(self._retry_apply)
        self.cancel_btn.clicked.connect(self._cancel_denied)
        polkit_layout.addWidget(self.retry_btn)
        polkit_layout.addWidget(self.cancel_btn)
        self.polkit_box.setVisible(False)
        self._layout.addWidget(self.polkit_box)

        self.state_label = QLabel()
        self.state_label.setWordWrap(True)
        self._layout.addWidget(self.state_label)

        self.info_label = QLabel()
        self.info_label.setWordWrap(True)
        self._layout.addWidget(self.info_label)

        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)
        self._layout.addWidget(self.status_label)
        self._layout.addStretch(1)

        self._load_state_into_controls()
        self._update_state_label()
        self._update_risk_notice()

    def _on_destroyed(self, *args: object) -> None:
        self._alive = False

    def _safe_emit(self, signal: Any, *args: Any) -> None:
        if not self._alive:
            return
        try:
            signal.emit(*args)
        except (RuntimeError, AttributeError):
            pass

    def _notify_external_state(self, state: dict[str, Any]) -> None:
        self._safe_emit(self.external_state, state)

    def _on_external_state(self, state: object) -> None:
        if not isinstance(state, dict):
            return
        self._state = copy.deepcopy(state)
        self._update_risk_notice()
        self._update_state_label()
        if not self._busy:
            self._load_state_into_controls()

    def _notify_external_schema(self, schema: dict[str, Any]) -> None:
        self._safe_emit(self.external_schema, schema)

    def _on_external_schema(self, schema: object) -> None:
        if not isinstance(schema, dict):
            return
        self._schema = copy.deepcopy(schema)
        self._build_form(self._schema)

    def _notify_availability(self, available: bool, reason: str | None) -> None:
        self._safe_emit(self.availability_changed, available, reason)

    def _on_availability_changed(self, available: bool, reason: object) -> None:
        self.set_available(available, None if reason is None else str(reason))

    def set_available(self, available: bool, reason: str | None = None) -> None:
        was_available = self._available
        self._available = available
        self._unavailable_reason = reason
        if not available:
            self.apply_btn.setEnabled(False)
            self.polkit_box.setVisible(False)
            self._set_status(
                f"{self._title} unavailable: {reason or 'hardware not available'}"
            )
        elif not self._busy:
            self.apply_btn.setEnabled(True)
            if not was_available:
                self._set_status("Ready")

    def _mark_dirty(self, key: str, *args: object) -> None:
        self._dirty.add(key)

    def _build_form(self, schema: dict[str, Any]) -> None:
        if self._settings_group is not None:
            self._layout.removeWidget(self._settings_group)
            self._settings_group.setParent(None)  # type: ignore[call-overload]
            self._settings_group.deleteLater()
        self._specs = [
            copy.deepcopy(item)
            for item in schema.get("settings", [])
            if isinstance(item, dict)
        ]
        self.inputs = {}
        self._dirty.clear()
        group = QGroupBox(f"{self._title} settings")
        form = QVBoxLayout(group)
        for spec in self._specs:
            key = str(spec.get("key"))
            kind = str(spec.get("kind"))
            label = str(spec.get("label") or key)
            if kind == "enum":
                row = QHBoxLayout()
                row.addWidget(QLabel(f"{label}:"))
                combo = QComboBox()
                combo.addItems([str(choice) for choice in spec.get("choices", [])])
                combo.currentIndexChanged.connect(
                    lambda _index=0, name=key: self._mark_dirty(name)
                )
                row.addWidget(combo, 1)
                form.addLayout(row)
                self.inputs[key] = combo
            elif kind == "bool":
                checkbox = QCheckBox(label)
                checkbox.stateChanged.connect(
                    lambda _state=0, name=key: self._mark_dirty(name)
                )
                form.addWidget(checkbox)
                self.inputs[key] = checkbox
            elif kind in {"int", "range"}:
                row = QHBoxLayout()
                row.addWidget(QLabel(f"{label}:"))
                spin = QSpinBox()
                minimum = spec.get("min_value")
                maximum = spec.get("max_value")
                spin.setRange(
                    int(minimum) if isinstance(minimum, (int, float)) else 0,
                    int(maximum) if isinstance(maximum, (int, float)) else 100,
                )
                unit = spec.get("unit")
                if isinstance(unit, str) and unit:
                    spin.setSuffix(f" {unit}")
                spin.valueChanged.connect(
                    lambda _value=0, name=key: self._mark_dirty(name)
                )
                row.addWidget(spin, 1)
                form.addLayout(row)
                self.inputs[key] = spin
            elif kind == "curve":
                row = QHBoxLayout()
                row.addWidget(QLabel(f"{label} (TEMP:FAN, ...):"))
                line = QLineEdit()
                line.setPlaceholderText("40:30, 60:70, 80:100")
                line.textChanged.connect(
                    lambda _text="", name=key: self._mark_dirty(name)
                )
                row.addWidget(line, 1)
                form.addLayout(row)
                self.inputs[key] = line
            description = spec.get("description")
            if isinstance(description, str) and description:
                note = QLabel(description)
                note.setWordWrap(True)
                form.addWidget(note)
        if not self.inputs:
            form.addWidget(QLabel("No configurable settings."))
        self._settings_group = group
        self._layout.insertWidget(0, group)
        if hasattr(self, "state_label"):
            if not self._busy:
                self._load_state_into_controls()
            self._update_state_label()
            self._update_risk_notice()

    def _load_state_into_controls(self) -> None:
        settings = self._state.get("settings")
        if isinstance(settings, dict):
            for key, widget in self.inputs.items():
                if key not in settings:
                    continue
                value = settings[key]
                if isinstance(widget, QComboBox):
                    index = widget.findText(str(value))
                    if index >= 0:
                        widget.setCurrentIndex(index)
                elif isinstance(widget, QCheckBox):
                    if isinstance(value, bool):
                        widget.setChecked(value)
                elif (
                    isinstance(widget, QSpinBox)
                    and isinstance(value, int)
                    and not isinstance(value, bool)
                ):
                    widget.setValue(value)
                elif isinstance(widget, QLineEdit) and isinstance(value, list):
                    widget.setText(_format_curve(value))
        self._dirty.clear()

    def build_patch(self) -> dict[str, Any]:
        settings = self._state.get("settings")
        current = settings if isinstance(settings, dict) else {}
        patch: dict[str, Any] = {}
        for spec in self._specs:
            key = str(spec.get("key"))
            if key not in self._dirty:
                continue
            widget = self.inputs.get(key)
            if widget is None:
                continue
            if isinstance(widget, QComboBox):
                value: Any = widget.currentText()
            elif isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif isinstance(widget, QSpinBox):
                value = widget.value()
            elif isinstance(widget, QLineEdit):
                value = _parse_curve(widget.text())
            else:
                continue
            if key in current and _same_value(current[key], value):
                continue
            patch[key] = value
        return patch

    def _update_risk_notice(self) -> None:
        notice = self._state.get("risk_notice")
        if isinstance(notice, str) and notice:
            self.risk_label.setText(f"Warning: {notice}")
            self.risk_label.setVisible(True)
            return
        if any(spec.get("risk") == "experimental" for spec in self._specs):
            self.risk_label.setText(
                "Warning: experimental settings require administrator authorization "
                "and may affect hardware safety."
            )
            self.risk_label.setVisible(True)
            return
        self.risk_label.clear()
        self.risk_label.setVisible(False)

    def _update_info_label(self) -> None:
        lines: list[str] = []
        warnings: list[str] = []
        state_warnings = self._state.get("warnings")
        if isinstance(state_warnings, list):
            warnings.extend(str(item) for item in state_warnings if item)
        for warning in self._apply_warnings:
            if warning not in warnings:
                warnings.append(warning)
        if warnings:
            lines.append("Warnings: " + "; ".join(warnings))
        battery = self._state.get("battery")
        if isinstance(battery, list) and battery:
            battery_lines: list[str] = []
            for item in battery:
                if not isinstance(item, dict):
                    continue
                capacity = _format_percent(item.get("capacity_percent"))
                status = item.get("status") or "unknown"
                health = item.get("health_percent")
                health_text = (
                    f", health: {health}%"
                    if isinstance(health, int) and not isinstance(health, bool)
                    else ""
                )
                battery_lines.append(
                    f"{item.get('name')}: {capacity} ({status}){health_text}"
                )
            if battery_lines:
                lines.append("Battery: " + " | ".join(battery_lines))
        self.info_label.setText("\n".join(lines))

    def _update_state_label(self) -> None:
        settings = self._state.get("settings")
        if not isinstance(settings, dict) or not settings:
            self.state_label.setText("State: unknown")
            self._update_info_label()
            return
        parts: list[str] = []
        order = [str(spec.get("key")) for spec in self._specs]
        for key in order:
            if key in settings:
                parts.append(f"{key}={_format_setting(settings[key])}")
        for key, value in settings.items():
            if key not in order:
                parts.append(f"{key}={_format_setting(value)}")
        text = "State (read-back): " + ", ".join(parts)
        charge_start = self._state.get("charge_start")
        if isinstance(charge_start, int) and not isinstance(charge_start, bool):
            text += f"; derived start threshold={charge_start}%"
        self.state_label.setText(text)
        self._update_info_label()

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.apply_btn.setEnabled((not busy) and self._available)

    def _submit(self, patch: dict[str, Any]) -> None:
        if self._busy:
            return
        if not self._available:
            self._set_status(
                f"{self._title} unavailable: "
                f"{self._unavailable_reason or 'hardware not available'}"
            )
            return
        self._pending_patch = copy.deepcopy(patch)
        self._apply_warnings = []
        self.polkit_box.setVisible(False)
        self._set_busy(True)
        self._set_status("Applying...")
        try:
            future = self._controller.apply(patch, False)
        except Exception as exc:
            self._set_busy(False)
            self._set_status(f"Error: {exc}")
            return

        def done(result_future: Future[dict[str, Any]]) -> None:
            if not self._alive:
                return
            try:
                result = result_future.result()
            except Exception as exc:
                if isinstance(exc, NotAuthorizedError):
                    self._safe_emit(self.apply_denied)
                else:
                    self._safe_emit(self.apply_failed, str(exc))
                return
            if (
                isinstance(result, dict)
                and isinstance(result.get("state"), dict)
                and "result" in result
            ):
                state = result["state"]
                payload = result.get("result")
                result_payload = payload if isinstance(payload, dict) else None
            else:
                state = result
                result_payload = None
            self._safe_emit(self.apply_finished, state, result_payload)

        future.add_done_callback(done)

    def _apply(self) -> None:
        if self._busy:
            return
        if not self._available:
            self._set_status(
                f"{self._title} unavailable: "
                f"{self._unavailable_reason or 'hardware not available'}"
            )
            return
        try:
            patch = self.build_patch()
        except ValidationError as exc:
            self._set_status(f"Error: {exc}")
            return
        if not patch:
            self._set_status("No changes to apply")
            return
        self._submit(patch)

    def _on_apply_finished(self, state: object, result_payload: object) -> None:
        if isinstance(state, dict):
            self._state = copy.deepcopy(state)
        result = result_payload if isinstance(result_payload, dict) else {}
        raw_warnings = result.get("warnings", [])
        self._apply_warnings = (
            [str(item) for item in raw_warnings]
            if isinstance(raw_warnings, list)
            else []
        )
        raw_errors = result.get("errors", [])
        errors = (
            [str(item) for item in raw_errors] if isinstance(raw_errors, list) else []
        )
        self.polkit_box.setVisible(False)
        self._set_busy(False)
        self._update_state_label()
        self._load_state_into_controls()
        if errors:
            self._set_status("Error: " + "; ".join(errors))
        else:
            self._set_status("Settings applied (read-back verified)")

    def _on_apply_failed(self, message: str) -> None:
        self.polkit_box.setVisible(False)
        self._set_busy(False)
        self._set_status(f"Error: {message}")

    def _on_apply_denied(self) -> None:
        self._set_busy(False)
        self.polkit_box.setVisible(self._available)
        self._set_status(
            "Authorization denied — retry with administrator authentication or cancel."
        )

    def _retry_apply(self) -> None:
        if self._busy or not self._available or self._pending_patch is None:
            return
        self.polkit_box.setVisible(False)
        self._submit(copy.deepcopy(self._pending_patch))

    def _cancel_denied(self) -> None:
        self.polkit_box.setVisible(False)
        self._set_status("Authorization cancelled; no changes applied.")


class DashboardPage(QWidget):
    refresh_finished = pyqtSignal(object)  # type: ignore[call-arg]
    refresh_failed = pyqtSignal(str)  # type: ignore[call-arg]
    external_state = pyqtSignal(object)  # type: ignore[call-arg]
    availability_changed = pyqtSignal(bool, object)  # type: ignore[call-arg]

    def __init__(self, controller: Any, state: dict[str, Any] | None = None) -> None:
        super().__init__()
        self._controller = controller
        self._state: dict[str, Any] | None = copy.deepcopy(state) if state is not None else None
        self._busy = False
        self._alive = True
        self._available = True
        self._unavailable_reason: str | None = None

        self.destroyed.connect(self._on_destroyed)
        self.refresh_finished.connect(self._on_refresh_finished)
        self.refresh_failed.connect(self._on_refresh_failed)
        self.external_state.connect(self._on_external_state)
        self.availability_changed.connect(self._on_availability_changed)

        subscribe_state = getattr(controller, "subscribe_state", None)
        if callable(subscribe_state):
            subscribe_state(self._notify_external_state)
        subscribe_availability = getattr(controller, "subscribe_availability", None)
        if callable(subscribe_availability):
            subscribe_availability(self._notify_availability)

        layout = QVBoxLayout(self)
        title = QLabel("Dashboard")
        title.setStyleSheet("font-weight: bold; font-size: 16px;")
        layout.addWidget(title)

        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        buttons = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self._refresh)
        buttons.addWidget(self.refresh_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        layout.addStretch(1)

        self._render_state()

    def _on_destroyed(self, *args: object) -> None:
        self._alive = False

    def _safe_emit(self, signal: Any, *args: Any) -> None:
        if not self._alive:
            return
        try:
            signal.emit(*args)
        except (RuntimeError, AttributeError):
            pass

    def _notify_external_state(self, state: dict[str, Any]) -> None:
        self._safe_emit(self.external_state, state)

    def _on_external_state(self, state: object) -> None:
        if not isinstance(state, dict):
            return
        self._state = copy.deepcopy(state)
        self._render_state()

    def _notify_availability(self, available: bool, reason: str | None) -> None:
        self._safe_emit(self.availability_changed, available, reason)

    def _on_availability_changed(self, available: bool, reason: object) -> None:
        self.set_available(available, None if reason is None else str(reason))

    def set_available(self, available: bool, reason: str | None = None) -> None:
        was_available = self._available
        self._available = available
        self._unavailable_reason = reason
        if not available:
            self.refresh_btn.setEnabled(False)
            self.status_label.setText(
                f"Dashboard unavailable: {reason or 'hardware not available'}"
            )
        elif not self._busy:
            self.refresh_btn.setEnabled(True)
            if not was_available:
                self.status_label.setText("Ready")

    def _render_state(self) -> None:
        state = self._state
        if not isinstance(state, dict):
            self.summary_label.setText("No telemetry loaded yet. Press Refresh.")
            return
        lines: list[str] = []
        reason = state.get("reason")
        if reason:
            lines.append(f"Status: {state.get('status', 'unavailable')} ({reason})")
        device = state.get("device")
        if isinstance(device, dict) and device:
            name = device.get("product_name") or "Unknown product"
            board = device.get("board_name") or "unknown board"
            lines.append(f"Device: {name} ({board})")
            details: list[str] = []
            for key, label in (
                ("bios_version", "BIOS"),
                ("kernel_release", "Kernel"),
                ("board_profile", "Profile"),
                ("msi_ec_fw_version", "msi-ec firmware"),
            ):
                value = device.get(key)
                if value:
                    details.append(f"{label}: {value}")
            if details:
                lines.append("  " + ", ".join(details))
        temperatures = state.get("temperatures")
        lines.append("Temperatures:")
        if isinstance(temperatures, list) and temperatures:
            for item in temperatures:
                if isinstance(item, dict):
                    lines.append(
                        f"  {item.get('chip')}/{item.get('label')}: {item.get('value_c')}°C"
                    )
        else:
            lines.append("  (none)")
        fans = state.get("fans")
        lines.append("Fans:")
        if isinstance(fans, list) and fans:
            for item in fans:
                if isinstance(item, dict):
                    lines.append(
                        f"  {item.get('chip')}/{item.get('label')}: "
                        f"{item.get('value')} {item.get('unit')}"
                    )
        else:
            lines.append("  (none)")
        battery = state.get("battery")
        lines.append("Battery:")
        if isinstance(battery, list) and battery:
            for item in battery:
                if isinstance(item, dict):
                    capacity = _format_percent(item.get("capacity_percent"))
                    status = item.get("status") or "unknown"
                    health = item.get("health_percent")
                    health_text = (
                        f", health: {health}%"
                        if isinstance(health, int) and not isinstance(health, bool)
                        else ""
                    )
                    lines.append(
                        f"  {item.get('name')}: {capacity} ({status}){health_text}, "
                        f"charge limit: {_format_percent(item.get('charge_limit'))}, "
                        f"start (derived): {_format_percent(item.get('charge_start'))}"
                    )
        else:
            lines.append("  (none)")
        performance = state.get("performance")
        if isinstance(performance, dict) and performance:
            lines.append(
                "Performance: "
                + ", ".join(
                    f"{key}={_format_setting(performance.get(key))}"
                    for key in ("shift_mode", "fan_mode", "cooler_boost", "super_battery")
                )
            )
        warnings = state.get("warnings")
        if isinstance(warnings, list) and warnings:
            lines.append("Warnings:")
            for warning in warnings:
                if isinstance(warning, dict):
                    lines.append(
                        f"  [{str(warning.get('severity', '')).upper()}] "
                        f"{warning.get('code')}: {warning.get('message')}"
                    )
        self.summary_label.setText("\n".join(lines))

    def _refresh(self) -> None:
        if self._busy:
            return
        if not self._available:
            self.status_label.setText(
                f"Dashboard unavailable: "
                f"{self._unavailable_reason or 'hardware not available'}"
            )
            return
        self._busy = True
        self.refresh_btn.setEnabled(False)
        self.status_label.setText("Refreshing...")
        try:
            future = self._controller.refresh()
        except Exception as exc:
            self._busy = False
            self.refresh_btn.setEnabled(True)
            self.status_label.setText(f"Error: {exc}")
            return

        def done(result_future: Future[dict[str, Any]]) -> None:
            if not self._alive:
                return
            try:
                state = result_future.result()
            except Exception as exc:
                self._safe_emit(self.refresh_failed, str(exc))
                return
            self._safe_emit(self.refresh_finished, state)

        future.add_done_callback(done)

    def _on_refresh_finished(self, state: object) -> None:
        if isinstance(state, dict):
            self._state = copy.deepcopy(state)
        self._busy = False
        self.refresh_btn.setEnabled(self._available)
        self._render_state()
        self.status_label.setText("Telemetry refreshed")

    def _on_refresh_failed(self, message: str) -> None:
        self._busy = False
        self.refresh_btn.setEnabled(self._available)
        self.status_label.setText(f"Error: {message}")
