"""PyQt6 Lighting page: paint the four keyboard zones, pick an effect, then apply.

The keyboard protocol is write-only. The page therefore never claims to show what the
keyboard is doing: it shows a draft, and says what was last sent.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from concurrent.futures import Future
from typing import Any, Protocol

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen, QResizeEvent
from PyQt6.QtWidgets import (
    QBoxLayout,
    QColorDialog,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from msi_center.clients.gui.controls import bind_feedback, setting_row
from msi_center.clients.gui.labels import reason_sentence
from msi_center.clients.gui.model import ModuleModel
from msi_center.clients.gui.theme import tokens
from msi_center.clients.gui.widgets import (
    Check,
    Page,
    Panel,
    Segmented,
    SettingRow,
    SliderField,
    button,
    text_label,
)
from msi_center.core.errors import ValidationError

Rgb = tuple[int, int, int]

ZONE_COUNT = 4
EFFECTS = (
    ("steady", "Steady"),
    ("breathing", "Breathing"),
    ("color_cycle", "Cycle"),
    ("wave", "Wave"),
    ("off", "Off"),
)
DIRECTIONS = (("left_to_right", "Left to right"), ("right_to_left", "Right to left"))
ANIMATED = {"breathing", "color_cycle", "wave"}
DEFAULT_COLORS: tuple[Rgb, ...] = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
RAINBOW: tuple[Rgb, ...] = ((255, 0, 0), (255, 165, 0), (0, 255, 0), (0, 0, 255))
SWATCHES: tuple[tuple[str, Rgb], ...] = (
    ("White", (255, 255, 255)),
    ("Red", (255, 0, 0)),
    ("Orange", (255, 100, 0)),
    ("Yellow", (255, 255, 0)),
    ("Green", (0, 255, 0)),
    ("Cyan", (0, 255, 255)),
    ("Blue", (0, 0, 255)),
    ("Purple", (150, 0, 255)),
)


def _scale_color(color: Rgb, level: int) -> Rgb:
    """Dim one RGB colour for brightness level 0..3.

    The Katana HID protocol has no brightness command, so brightness is the colour
    intensity sent to the keyboard.
    """
    if level >= 3:
        return color
    if level <= 0:
        return (0, 0, 0)
    red, green, blue = color
    return (
        round(red * level / 3),
        round(green * level / 3),
        round(blue * level / 3),
    )


class LightingController(Protocol):
    def apply(self, patch: Mapping[str, Any], save: bool) -> Future[dict[str, Any]]: ...


class KeyboardPreview(QWidget):
    """The draft, drawn on a keyboard. Clicking a zone selects it."""

    zone_clicked = pyqtSignal(int)  # type: ignore[call-arg]

    # Key widths per row; every row is 15 units wide.
    _ROWS: tuple[tuple[float, ...], ...] = (
        (1,) * 15,
        (1,) * 13 + (2,),
        (1.5,) + (1,) * 12 + (1.5,),
        (1.75,) + (1,) * 11 + (2.25,),
        (2.25,) + (1,) * 10 + (2.75,),
        (1.25, 1, 1.25, 5.5, 1.25, 1, 1.25, 1.25, 1.25),
    )

    def __init__(self) -> None:
        super().__init__()
        self.colors: list[Rgb] = list(DEFAULT_COLORS)
        self.included = [True] * ZONE_COUNT
        self.selected: int | None = None
        self.effect = "steady"
        self.brightness = 3
        self.setFixedHeight(172)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _deck(self) -> QRectF:
        width = min(self.width(), 620)
        return QRectF((self.width() - width) / 2, 0, width, self.height())

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        deck = self._deck()
        if event is None or not deck.contains(event.position()):
            return
        share = (event.position().x() - deck.left()) / deck.width()
        self.zone_clicked.emit(min(ZONE_COUNT - 1, int(share * ZONE_COUNT)))

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        deck = self._deck()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0c0d0f"))
        painter.drawRoundedRect(deck, 10, 10)
        area = deck.adjusted(12, 12, -12, -12)
        unit = area.width() / 15
        height = area.height() / len(self._ROWS)
        for row, widths in enumerate(self._ROWS):
            x = area.left()
            for width in widths:
                key = QRectF(x, area.top() + row * height, width * unit, height)
                x += width * unit
                center = (key.center().x() - area.left()) / area.width()
                self._paint_key(
                    painter,
                    key.adjusted(1.5, 1.5, -1.5, -1.5),
                    min(ZONE_COUNT - 1, int(center * ZONE_COUNT)),
                )

    def _paint_key(self, painter: QPainter, key: QRectF, zone: int) -> None:
        lit = self.effect != "off" and self.included[zone] and self.brightness > 0
        painter.setPen(QPen(QColor("#33363b"), 1))
        painter.setBrush(QColor("#1b1d20"))
        if lit:
            color = QColor(*_scale_color(self.colors[zone], self.brightness))
            glow = QColor(color)
            glow.setAlpha(110)
            painter.setPen(QPen(color, 1.4))
            painter.setBrush(glow)
        elif not self.included[zone]:
            painter.setPen(QPen(QColor("#5a5f66"), 1, Qt.PenStyle.DotLine))
        if zone == self.selected:
            painter.setPen(QPen(QColor("#ffffff"), 1.6))
        painter.drawRoundedRect(key, 3, 3)


class ColorSwatch(QPushButton):
    def __init__(self, name: str, rgb: Rgb) -> None:
        super().__init__()
        self.rgb = rgb
        self.current = False
        self.setProperty("role", "quiet")
        self.setFixedSize(32, 32)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip(name)
        self.setAccessibleName(name)

    def set_current(self, current: bool) -> None:
        self.current = current
        self.update()

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(t.control_line), 1))
        painter.setBrush(QColor(*self.rgb))
        painter.setOpacity(1.0 if self.isEnabled() else 0.4)
        painter.drawEllipse(QRectF(6.5, 6.5, 19, 19))
        ring = t.focus if self.hasFocus() else t.ink if self.current else None
        if ring:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(ring), 2))
            painter.drawEllipse(QRectF(2, 2, 28, 28))


class LightingPage(Page):
    def __init__(
        self, model: ModuleModel, brightness_model: ModuleModel | None = None
    ) -> None:
        super().__init__("Lighting")
        self.model = model

        keyboard = Panel()
        self.preview = KeyboardPreview()
        self.preview.zone_clicked.connect(self.select_zone)
        keyboard.body.addWidget(self.preview)

        self.zone_choice = Segmented(
            [(None, "All zones"), *((i, str(i + 1)) for i in range(ZONE_COUNT))]
        )
        for index in range(ZONE_COUNT):
            self.zone_choice.button_for(index).setAccessibleName(f"Zone {index + 1}")
        self.zone_choice.selected.connect(self.select_zone)
        self.keep_check = Check("Leave this zone as it is")
        self.keep_check.clicked.connect(self._keep_clicked)
        zones = QWidget()
        zone_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, zones)
        zone_layout.setContentsMargins(0, 0, 0, 0)
        zone_layout.setSpacing(16)
        zone_layout.addWidget(self.zone_choice)
        zone_layout.addWidget(self.keep_check)
        zone_layout.addStretch(1)
        keyboard.body.addWidget(zones)

        colors = QWidget()
        color_row = QBoxLayout(QBoxLayout.Direction.LeftToRight, colors)
        color_row.setContentsMargins(0, 0, 0, 0)
        color_row.setSpacing(10)
        color_layout = QHBoxLayout()
        color_layout.setSpacing(2)
        self.swatches: dict[str, ColorSwatch] = {}
        for name, rgb in SWATCHES:
            swatch = ColorSwatch(name, rgb)
            swatch.clicked.connect(lambda _checked=False, color=rgb: self.paint_zones(color))
            self.swatches[name] = swatch
            color_layout.addWidget(swatch)
        color_layout.addStretch(0)
        more_colors = QHBoxLayout()
        more_colors.setSpacing(8)
        self.custom_btn = button("Custom…")
        self.custom_btn.clicked.connect(self._pick_color)
        self.rainbow_btn = button("Rainbow")
        self.rainbow_btn.clicked.connect(self.set_rainbow)
        more_colors.addWidget(self.custom_btn)
        more_colors.addWidget(self.rainbow_btn)
        more_colors.addStretch(1)
        color_row.addLayout(color_layout)
        color_row.addLayout(more_colors, 1)
        self._folding: tuple[QBoxLayout, ...] = (zone_layout, color_row)
        keyboard.body.addWidget(colors)
        self.content.addWidget(keyboard)

        effect = Panel()
        self.effect_choice = Segmented(EFFECTS)
        self.effect_choice.selected.connect(lambda _value: self._sync_draft())
        self.effect_row = SettingRow("Effect", "", self.effect_choice)
        self.speed = SliderField(10, 120)
        self.speed.spin.setVisible(False)
        self.speed.slider.valueChanged.connect(lambda _value: self._sync_draft())
        self.speed_row = SettingRow("Cycle time", "", self.speed)
        self.direction_choice = Segmented(DIRECTIONS)
        self.direction_row = SettingRow("Direction", "", self.direction_choice)
        for row in (self.effect_row, self.speed_row, self.direction_row):
            effect.body.addWidget(row)
        actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        actions.setSpacing(8)
        self.state_label = text_label(role="soft", wrap=True)
        self.apply_btn = button("Apply", "primary")
        self.apply_btn.setToolTip("Lasts until the keyboard loses power")
        self.apply_btn.clicked.connect(lambda: self._apply(save=False))
        self.save_btn = button("Apply and save")
        self.save_btn.setToolTip("Also stores it in the keyboard, so it survives a restart")
        self.save_btn.clicked.connect(lambda: self._apply(save=True))
        actions.addWidget(self.state_label, 1)
        actions.addWidget(self.save_btn)
        actions.addWidget(self.apply_btn)
        effect.body.addLayout(actions)
        self._folding = (*self._folding, actions)
        self.content.addWidget(effect)

        self.brightness = 3
        self._lighting_brightness = False
        self._own_sent: dict[str, Any] | None = None
        self.brightness_control: Segmented | None = None
        self.brightness_row: SettingRow | None = None
        if model.available:
            # The RGB keyboard has no brightness command; dim the colours themselves.
            self._lighting_brightness = True
            self.brightness_control = Segmented(
                [(level, "Off" if level == 0 else str(level)) for level in range(4)]
            )
            self.brightness_control.set_value(self.brightness)
            self.brightness_control.selected.connect(self._set_brightness)
            self.brightness_row = SettingRow(
                "Keyboard brightness",
                "Dims the colours sent to the keyboard, right away.",
                self.brightness_control,
            )
            self.brightness_control.setAccessibleName("Keyboard brightness")
            panel = Panel()
            panel.add_row(self.brightness_row)
            self.content.addWidget(panel)
        elif brightness_model is not None:
            # Single-colour backlights use the EC LED registered by msi-ec.
            spec = brightness_model.spec("keyboard_backlight")
            self.brightness_row = setting_row(brightness_model, spec) if spec else None
            if self.brightness_row is not None:
                panel = Panel()
                panel.add_row(self.brightness_row)
                self.brightness_row.set_help("Applies right away.")
                self.content.addWidget(panel)
                bind_feedback(self, brightness_model)
        self.content.addStretch(1)

        self.effect_choice.set_value("steady")
        self.direction_choice.set_value("left_to_right")
        self.speed.set_value(30)
        self.zone_choice.set_value(None)
        bind_feedback(self, model)
        self._shown_settings: object = None
        model.changed.connect(self.sync)
        self.sync()
        self._sync_draft()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        for layout in self._folding:
            layout.setDirection(
                QBoxLayout.Direction.TopToBottom
                if self.width() < 600
                else QBoxLayout.Direction.LeftToRight
            )

    # -- editing the draft -----------------------------------------------------

    @property
    def effect(self) -> str:
        return str(self.effect_choice.value() or "steady")

    def select_zone(self, zone: int | None) -> None:
        self.preview.selected = zone
        self.zone_choice.set_value(zone)
        if zone is None:
            self.zone_choice.buttons[0].setChecked(True)
        self._sync_draft()

    def _targets(self) -> list[int]:
        zone = self.preview.selected
        return list(range(ZONE_COUNT)) if zone is None else [zone]

    def paint_zones(self, rgb: Rgb) -> None:
        for zone in self._targets():
            self.preview.colors[zone] = rgb
            self.preview.included[zone] = True
        self._sync_draft()

    def set_rainbow(self) -> None:
        self.preview.colors = list(RAINBOW)
        self.preview.included = [True] * ZONE_COUNT
        self.select_zone(None)

    def _pick_color(self) -> None:
        start = QColor(*self.preview.colors[self._targets()[0]])
        color = QColorDialog.getColor(start, self, "Choose a color")
        if color.isValid():
            self.paint_zones((color.red(), color.green(), color.blue()))

    def _keep_clicked(self, keep: bool) -> None:
        if self.preview.selected is not None:
            self.preview.included[self.preview.selected] = not keep
        self._sync_draft()

    def _set_brightness(self, value: Any) -> None:
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= 3
        ):
            return
        self.brightness = value
        if self.brightness_control is not None:
            self.brightness_control.set_value(value)
        self._sync_draft()
        if not self._lighting_brightness or not self.model.available:
            return
        try:
            patch = self.build_patch()
        except ValidationError as exc:
            self.notice.show_message("error", str(exc))
            return
        self._own_sent = copy.deepcopy(patch)
        self.model.submit(patch, False, "Keyboard brightness sent")

    def _sync_draft(self) -> None:
        effect = self.effect
        zone = self.preview.selected
        self.preview.effect = effect
        self.preview.brightness = self.brightness
        self.preview.update()
        self.keep_check.setVisible(zone is not None)
        self.keep_check.setChecked(zone is not None and not self.preview.included[zone])
        painted = {self.preview.colors[target] for target in self._targets()}
        for swatch in self.swatches.values():
            swatch.set_current(painted == {swatch.rgb})
        self.speed_row.setVisible(effect in ANIMATED)
        self.speed_row.set_help(f"{self.speed.value() / 10:.1f} seconds")
        self.direction_row.setVisible(effect == "wave")
        self.effect_row.set_help(
            "Runs through the zone colors in order, on all zones together."
            if effect in ANIMATED
            else ""
        )

    def build_patch(self) -> dict[str, Any]:
        zones = [zone for zone in range(ZONE_COUNT) if self.preview.included[zone]]
        if not zones:
            raise ValidationError("Every zone is set to stay as it is. Include at least one.")
        return {
            "effect": self.effect,
            "colors": [
                list(_scale_color(self.preview.colors[zone], self.brightness))
                for zone in zones
            ],
            "speed": self.speed.value() / 10.0,
            "direction": self.direction_choice.value() or "left_to_right",
            "zone_mask": sum(1 << zone for zone in zones),
        }

    def _apply(self, save: bool) -> None:
        if self.model.busy:
            return
        try:
            patch = self.build_patch()
        except ValidationError as exc:
            self.notice.show_message("error", str(exc))
            return
        self._own_sent = copy.deepcopy(patch)
        self.model.submit(
            patch, save, "Sent and saved to the keyboard" if save else "Sent to the keyboard"
        )

    # -- daemon state ----------------------------------------------------------

    def sync(self) -> None:
        model = self.model
        ready = model.available and not model.busy
        self.apply_btn.setEnabled(ready)
        self.save_btn.setEnabled(ready)
        if self.brightness_control is not None:
            self.brightness_control.setEnabled(model.available)
        known = bool(model.state.get("known")) and bool(model.settings)
        if not model.available:
            self.state_label.setText(reason_sentence(model.reason))
        elif known:
            effect = dict(EFFECTS).get(str(model.settings.get("effect")), "Unknown")
            self.state_label.setText(
                f"Last sent: {effect}. The keyboard cannot confirm what it shows."
            )
        else:
            self.state_label.setText(
                "Current colors are unknown because the keyboard cannot report them. "
                "This is a draft until you apply it."
            )
        if known and not model.busy and model.settings != self._shown_settings:
            if self._own_sent is not None and model.settings == self._own_sent:
                # Our own brightness send returns the dimmed colours; keep the full draft.
                self._shown_settings = dict(model.settings)
                self._own_sent = None
            else:
                self._shown_settings = dict(model.settings)
                self._load(model.settings)

    def _load(self, settings: Mapping[str, Any]) -> None:
        if self.brightness_control is not None and self.brightness != 3:
            self.brightness = 3
            self.brightness_control.set_value(3)
        effect = settings.get("effect")
        if effect in dict(EFFECTS):
            self.effect_choice.set_value(effect)
        speed = settings.get("speed")
        if isinstance(speed, (int, float)) and not isinstance(speed, bool):
            self.speed.set_value(max(10, min(120, round(float(speed) * 10))))
        if settings.get("direction") in dict(DIRECTIONS):
            self.direction_choice.set_value(settings.get("direction"))
        mask = settings.get("zone_mask")
        if isinstance(mask, int) and not isinstance(mask, bool):
            self.preview.included = [bool(mask & (1 << zone)) for zone in range(ZONE_COUNT)]
        colors = settings.get("colors")
        if isinstance(colors, list) and colors and all(
            isinstance(color, (list, tuple)) and len(color) == 3 for color in colors
        ):
            rgb = [(int(c[0]), int(c[1]), int(c[2])) for c in colors]
            if len(rgb) == 1:
                self.preview.colors = rgb * ZONE_COUNT
            else:
                included = [z for z in range(ZONE_COUNT) if self.preview.included[z]]
                for index, zone in enumerate(included):
                    self.preview.colors[zone] = rgb[min(index, len(rgb) - 1)]
        self._sync_draft()
