"""PyQt6 Lighting page (ported from msi-katana-rgb gui.py)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from concurrent.futures import Future
from typing import Any, Protocol

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from msi_center.core.errors import NotAuthorizedError, ValidationError

EFFECT_NAMES = ("steady", "breathing", "color_cycle", "wave", "off")
EFFECT_LABELS = ("Steady", "Breathing", "Color Cycle", "Wave", "Off")
DIRECTION_NAMES = ("left_to_right", "right_to_left")
DIRECTION_LABELS = ("Left → Right", "Right → Left")


class LightingController(Protocol):
    def apply(
        self,
        patch: Mapping[str, Any],
        save: bool,
    ) -> Future[dict[str, Any]]: ...


def _qcolor_from_rgb(rgb: Any) -> QColor:
    return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]))


class ColorButton(QPushButton):
    def __init__(self, initial_color: QColor | None = None) -> None:
        super().__init__()
        self._color = QColor(initial_color) if initial_color is not None else QColor(255, 0, 0)
        self.setFixedSize(80, 36)
        self.clicked.connect(self._pick_color)
        self._update_style()

    def _update_style(self) -> None:
        luminance = (
            0.299 * self._color.red()
            + 0.587 * self._color.green()
            + 0.114 * self._color.blue()
        ) / 255
        text_color = "#000000" if luminance > 0.5 else "#ffffff"
        self.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {self._color.name()};
                color: {text_color};
                border: 2px solid #555;
                border-radius: 5px;
                font-weight: bold;
                font-size: 10px;
            }}
            QPushButton:hover {{
                border: 2px solid #888;
            }}
            """
        )
        self.setText(self._color.name().upper())

    def _pick_color(self) -> None:
        color = QColorDialog.getColor(self._color, self, "Select Zone Color")
        if color.isValid():
            self._color = color
            self._update_style()

    def color(self) -> QColor:
        return QColor(self._color)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self._update_style()

    def rgb(self) -> tuple[int, int, int]:
        return (self._color.red(), self._color.green(), self._color.blue())


class ZoneWidget(QFrame):
    def __init__(self, zone_name: str, color: QColor | None = None) -> None:
        super().__init__()
        self.setFrameStyle(QFrame.Shape.Box | QFrame.Shadow.Raised)
        self.setLineWidth(1)
        layout = QVBoxLayout(self)
        layout.setSpacing(5)

        label = QLabel(zone_name)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("font-weight: bold;")
        layout.addWidget(label)

        self.color_btn = ColorButton(color)
        layout.addWidget(self.color_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self.enabled_cb = QCheckBox("Apply")
        self.enabled_cb.setChecked(True)
        layout.addWidget(self.enabled_cb, alignment=Qt.AlignmentFlag.AlignCenter)

    def is_enabled(self) -> bool:
        return self.enabled_cb.isChecked()

    def hex_color(self) -> str:
        return self.color_btn.color().name()

    def set_color(self, color: QColor) -> None:
        self.color_btn.set_color(color)

    def rgb(self) -> tuple[int, int, int]:
        return self.color_btn.rgb()


class LightingPage(QWidget):
    apply_finished = pyqtSignal(object)  # type: ignore[call-arg]
    apply_failed = pyqtSignal(str)  # type: ignore[call-arg]
    apply_denied = pyqtSignal()  # type: ignore[call-arg]
    external_state = pyqtSignal(object)  # type: ignore[call-arg]
    availability_changed = pyqtSignal(bool, object)  # type: ignore[call-arg]

    def __init__(
        self,
        controller: LightingController,
        state: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self._controller = controller
        default_state: dict[str, Any] = {
            "known": False,
            "unverified": True,
            "settings": None,
        }
        self._state: dict[str, Any] = (
            copy.deepcopy(state) if state is not None else default_state
        )
        self._busy = False
        self._alive = True
        self._available = True
        self._unavailable_reason: str | None = None
        self._pending_patch: dict[str, Any] | None = None
        self._pending_save = False
        self._pending_success_message = "Settings applied (unverified cached state)"

        self.destroyed.connect(self._on_destroyed)
        self.apply_finished.connect(self._on_apply_finished)
        self.apply_failed.connect(self._on_apply_failed)
        self.apply_denied.connect(self._on_apply_denied)
        self.external_state.connect(self._on_external_state)
        self.availability_changed.connect(self._on_availability_changed)

        subscribe_state = getattr(controller, "subscribe_state", None)
        if callable(subscribe_state):
            subscribe_state(self._notify_external_state)
        subscribe_availability = getattr(controller, "subscribe_availability", None)
        if callable(subscribe_availability):
            subscribe_availability(self._notify_availability)

        main_layout = QVBoxLayout(self)

        zones_group = QGroupBox("Keyboard Zones (Left → Right)")
        zones_layout = QHBoxLayout(zones_group)
        default_colors = [
            QColor(255, 0, 0),
            QColor(0, 255, 0),
            QColor(0, 0, 255),
            QColor(255, 255, 0),
        ]
        self.zones: list[ZoneWidget] = []
        for index, default_color in enumerate(default_colors):
            zone = ZoneWidget(f"Zone {index + 1}", default_color)
            self.zones.append(zone)
            zones_layout.addWidget(zone)
        main_layout.addWidget(zones_group)

        quick_group = QGroupBox("Quick Presets")
        quick_layout = QHBoxLayout(quick_group)
        presets: list[tuple[str, tuple[int, int, int] | None]] = [
            ("All Red", (255, 0, 0)),
            ("All Green", (0, 255, 0)),
            ("All Blue", (0, 0, 255)),
            ("All White", (255, 255, 255)),
            ("Rainbow", None),
        ]
        self.preset_buttons: dict[str, QPushButton] = {}
        for label, preset_color in presets:
            button = QPushButton(label)
            if preset_color is not None:
                button.clicked.connect(
                    lambda checked=False, rgb=preset_color: self._set_all_zones(rgb)
                )
            else:
                button.clicked.connect(self._set_rainbow)
            self.preset_buttons[label] = button
            quick_layout.addWidget(button)
        main_layout.addWidget(quick_group)

        effect_group = QGroupBox("Effect Settings")
        effect_layout = QGridLayout(effect_group)

        effect_layout.addWidget(QLabel("Effect:"), 0, 0)
        self.effect_combo = QComboBox()
        self.effect_combo.addItems(list(EFFECT_LABELS))
        self.effect_combo.currentIndexChanged.connect(self._on_effect_changed)
        effect_layout.addWidget(self.effect_combo, 0, 1)

        effect_layout.addWidget(QLabel("Speed:"), 1, 0)
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(10, 120)
        self.speed_slider.setValue(30)
        self.speed_slider.valueChanged.connect(self._update_speed_label)
        effect_layout.addWidget(self.speed_slider, 1, 1)
        self.speed_label = QLabel("3.0s")
        self.speed_label.setFixedWidth(45)
        effect_layout.addWidget(self.speed_label, 1, 2)

        effect_layout.addWidget(QLabel("Wave Direction:"), 2, 0)
        self.wave_combo = QComboBox()
        self.wave_combo.addItems(list(DIRECTION_LABELS))
        effect_layout.addWidget(self.wave_combo, 2, 1)
        main_layout.addWidget(effect_group)

        buttons_layout = QHBoxLayout()
        self.apply_btn = QPushButton("Apply (Temporary)")
        self.apply_btn.setToolTip("Apply without saving - will reset on reboot")
        self.apply_btn.clicked.connect(lambda: self._apply(save=False))
        buttons_layout.addWidget(self.apply_btn)

        self.save_btn = QPushButton("Apply && Save")
        self.save_btn.setToolTip("Apply and save to flash - persists after reboot")
        self.save_btn.setStyleSheet("font-weight: bold;")
        self.save_btn.clicked.connect(lambda: self._apply(save=True))
        buttons_layout.addWidget(self.save_btn)

        self.off_btn = QPushButton("Turn Off")
        self.off_btn.clicked.connect(self._turn_off)
        buttons_layout.addWidget(self.off_btn)
        main_layout.addLayout(buttons_layout)

        self.polkit_box = QFrame()
        polkit_layout = QHBoxLayout(self.polkit_box)
        polkit_layout.setContentsMargins(0, 0, 0, 0)
        self.polkit_label = QLabel("Administrator authorization was denied.")
        self.retry_btn = QPushButton("Retry")
        self.cancel_btn = QPushButton("Cancel")
        self.retry_btn.clicked.connect(self._retry_apply)
        self.cancel_btn.clicked.connect(self._cancel_denied)
        polkit_layout.addWidget(self.polkit_label, 1)
        polkit_layout.addWidget(self.retry_btn)
        polkit_layout.addWidget(self.cancel_btn)
        self.polkit_box.setVisible(False)
        main_layout.addWidget(self.polkit_box)

        self.state_label = QLabel()
        self.state_label.setWordWrap(True)
        main_layout.addWidget(self.state_label)

        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)
        main_layout.addWidget(self.status_label)

        self._load_state_into_controls()
        self._on_effect_changed()
        self._update_state_label()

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
        self._update_state_label()
        if not self._busy:
            self._load_state_into_controls()

    def _notify_availability(self, available: bool, reason: str | None) -> None:
        self._safe_emit(self.availability_changed, available, reason)

    def _on_availability_changed(self, available: bool, reason: object) -> None:
        self.set_available(available, None if reason is None else str(reason))

    def set_available(self, available: bool, reason: str | None = None) -> None:
        self._available = available
        self._unavailable_reason = reason
        if not available:
            for button in (self.apply_btn, self.save_btn, self.off_btn):
                button.setEnabled(False)
            self._set_status(
                f"Lighting unavailable: {reason or 'hardware not available'}"
            )
        elif not self._busy:
            for button in (self.apply_btn, self.save_btn, self.off_btn):
                button.setEnabled(True)

    def _on_effect_changed(self, *args: object) -> None:
        index = self.effect_combo.currentIndex()
        animated = index in (1, 2, 3)
        self.speed_slider.setEnabled(animated)
        self.speed_label.setEnabled(animated)
        self.wave_combo.setEnabled(index == 3)

    def _update_speed_label(self, value: int) -> None:
        self.speed_label.setText(f"{value / 10:.1f}s")

    def _set_all_zones(self, rgb: tuple[int, int, int]) -> None:
        for zone in self.zones:
            zone.set_color(QColor(rgb[0], rgb[1], rgb[2]))

    def _set_rainbow(self) -> None:
        colors = [(255, 0, 0), (255, 165, 0), (0, 255, 0), (0, 0, 255)]
        for zone, color in zip(self.zones, colors, strict=True):
            zone.set_color(QColor(color[0], color[1], color[2]))

    def _load_state_into_controls(self) -> None:
        settings = self._state.get("settings")
        if not (self._state.get("known") and isinstance(settings, dict)):
            return
        effect = settings.get("effect")
        if effect in EFFECT_NAMES:
            self.effect_combo.setCurrentIndex(EFFECT_NAMES.index(effect))
        speed = settings.get("speed")
        if isinstance(speed, (int, float)) and not isinstance(speed, bool):
            self.speed_slider.setValue(max(10, min(120, int(round(float(speed) * 10)))))
            self._update_speed_label(self.speed_slider.value())
        direction = settings.get("direction")
        if direction in DIRECTION_NAMES:
            self.wave_combo.setCurrentIndex(DIRECTION_NAMES.index(direction))
        mask = settings.get("zone_mask")
        if isinstance(mask, int) and not isinstance(mask, bool):
            for index, zone in enumerate(self.zones):
                zone.enabled_cb.setChecked(bool(mask & (1 << index)))
        colors = settings.get("colors")
        if (
            isinstance(colors, list)
            and colors
            and all(
                isinstance(color, (list, tuple)) and len(color) == 3 for color in colors
            )
        ):
            if len(colors) == 1:
                single_color = _qcolor_from_rgb(colors[0])
                for zone in self.zones:
                    zone.set_color(single_color)
            else:
                selected_index = 0
                for zone in self.zones:
                    if zone.is_enabled():
                        color = (
                            colors[selected_index]
                            if selected_index < len(colors)
                            else colors[-1]
                        )
                        zone.set_color(_qcolor_from_rgb(color))
                        selected_index += 1
        self._on_effect_changed()

    def build_patch(self) -> dict[str, Any]:
        selected = [index for index, zone in enumerate(self.zones) if zone.is_enabled()]
        if not selected:
            raise ValidationError("no zones selected")
        zone_mask = sum(1 << index for index in selected)
        effect = EFFECT_NAMES[self.effect_combo.currentIndex()]
        colors = [list(self.zones[index].rgb()) for index in selected]
        return {
            "effect": effect,
            "colors": colors,
            "speed": self.speed_slider.value() / 10.0,
            "direction": DIRECTION_NAMES[self.wave_combo.currentIndex()],
            "zone_mask": zone_mask,
        }

    def _update_state_label(self) -> None:
        settings = self._state.get("settings")
        if self._state.get("known") and isinstance(settings, dict):
            effect = settings.get("effect", "unknown")
            self.state_label.setText(
                f"State: last applied '{effect}' — unverified "
                "(write-only HID protocol)"
            )
        else:
            self.state_label.setText(
                "State: unknown — apply a setting (write-only HID protocol is unverified)"
            )

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        enabled = (not busy) and self._available
        for button in (self.apply_btn, self.save_btn, self.off_btn):
            button.setEnabled(enabled)

    def _submit(
        self,
        patch: dict[str, Any],
        save: bool,
        success_message: str,
    ) -> None:
        if self._busy:
            return
        if not self._available:
            self._set_status(
                f"Lighting unavailable: {self._unavailable_reason or 'hardware not available'}"
            )
            return
        self._pending_patch = copy.deepcopy(patch)
        self._pending_save = save
        self._pending_success_message = success_message
        self.polkit_box.setVisible(False)
        self._set_busy(True)
        self._set_status("Applying...")
        try:
            future = self._controller.apply(patch, save)
        except Exception as exc:
            self._set_busy(False)
            self._set_status(f"Error: {exc}")
            return

        def done(result_future: Future[dict[str, Any]]) -> None:
            if not self._alive:
                return
            try:
                state = result_future.result()
            except Exception as exc:
                if isinstance(exc, NotAuthorizedError):
                    self._safe_emit(self.apply_denied)
                else:
                    self._safe_emit(self.apply_failed, str(exc))
                return
            self._safe_emit(self.apply_finished, state)

        future.add_done_callback(done)

    def _apply(self, save: bool) -> None:
        if self._busy or not self._available:
            if not self._available:
                self._set_status(
                    f"Lighting unavailable: "
                    f"{self._unavailable_reason or 'hardware not available'}"
                )
            return
        try:
            patch = self.build_patch()
        except ValidationError as exc:
            self._set_status(f"Error: {exc}")
            return
        message = (
            "Settings applied and saved to flash (unverified cached state)"
            if save
            else "Settings applied (not saved; unverified cached state)"
        )
        self._submit(patch, save, message)

    def _turn_off(self) -> None:
        if self._busy:
            return
        self._submit(
            {"effect": "off", "zone_mask": 0b1111},
            True,
            "Lighting turned off and saved to flash (unverified cached state)",
        )

    def _on_apply_finished(self, state: object) -> None:
        if isinstance(state, dict):
            self._state = copy.deepcopy(state)
        self.polkit_box.setVisible(False)
        self._set_busy(False)
        self._update_state_label()
        self._set_status(self._pending_success_message)

    def _on_apply_failed(self, message: str) -> None:
        self.polkit_box.setVisible(False)
        self._set_busy(False)
        self._set_status(f"Error: {message}")

    def _on_apply_denied(self) -> None:
        self._set_busy(False)
        self.polkit_box.setVisible(True)
        self._set_status(
            "Authorization denied — retry with administrator authentication or cancel."
        )

    def _retry_apply(self) -> None:
        if self._busy or self._pending_patch is None:
            return
        self.polkit_box.setVisible(False)
        self._submit(
            self._pending_patch,
            self._pending_save,
            self._pending_success_message,
        )

    def _cancel_denied(self) -> None:
        self.polkit_box.setVisible(False)
        self._set_status("Authorization cancelled; no changes applied.")
