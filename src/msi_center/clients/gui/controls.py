"""Setting controls that match the setting, bound to a ``ModuleModel``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from PyQt6.QtWidgets import QWidget

from msi_center.clients.gui.curve import CurveEditor
from msi_center.clients.gui.labels import (
    choice_help,
    choice_label,
    setting_help,
    setting_label,
)
from msi_center.clients.gui.model import Feedback, ModuleModel
from msi_center.clients.gui.widgets import (
    Choice,
    Page,
    Segmented,
    SettingRow,
    SliderField,
    Toggle,
)

_MAX_SEGMENTS = 5


@dataclass(frozen=True)
class Control:
    """A widget with one way to read, show and watch its value."""

    widget: QWidget
    get: Callable[[], Any]
    show: Callable[[Any], None]
    on_edit: Callable[[Callable[[], None]], None]


def _number(value: Any, fallback: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return int(value)


def make_control(spec: Mapping[str, Any]) -> Control | None:
    """Pick a control for a schema setting; ``None`` if the kind cannot be edited here."""
    key = str(spec.get("key"))
    kind = spec.get("kind")
    if kind == "bool":
        toggle = Toggle()
        return Control(
            toggle,
            toggle.isChecked,
            lambda value: toggle.setChecked(value is True),
            lambda run: _connect(toggle.clicked, run),
        )
    if kind == "enum":
        choices = [(choice, choice_label(key, choice)) for choice in spec.get("choices") or []]
        if len(choices) <= _MAX_SEGMENTS:
            return _segmented(choices)
        combo = Choice()
        for choice, label in choices:
            combo.addItem(label, choice)
        return Control(
            combo,
            combo.currentData,
            lambda value: combo.setCurrentIndex(combo.findData(value)),
            lambda run: _connect(combo.activated, run),
        )
    if kind in {"int", "range"}:
        minimum = _number(spec.get("min_value"), 0)
        maximum = _number(spec.get("max_value"), 100)
        if maximum - minimum < _MAX_SEGMENTS:
            return _segmented(
                [
                    (level, "Off" if level == 0 else str(level))
                    for level in range(minimum, maximum + 1)
                ]
            )
        slider = SliderField(minimum, maximum, str(spec.get("unit") or ""))
        slider.setMinimumWidth(290)
        return Control(
            slider,
            slider.value,
            slider.set_value,
            lambda run: _connect(slider.committed, run),
        )
    if kind == "curve":
        curve = CurveEditor(
            _number(spec.get("min_value"), 0),
            _number(spec.get("max_value"), 100),
            _number(spec.get("min_items"), 2),
            _number(spec.get("max_items"), 8),
        )
        return Control(
            curve, curve.value, curve.set_value, lambda run: _connect(curve.edited, run)
        )
    return None


def _segmented(choices: list[tuple[Any, str]]) -> Control:
    widget = Segmented(choices)
    return Control(
        widget, widget.value, widget.set_value, lambda run: _connect(widget.selected, run)
    )


def _connect(signal: Any, run: Callable[[], None]) -> None:
    signal.connect(lambda *_args: run())


class BoundRow(SettingRow):
    """A setting that applies as soon as it is changed and always shows the real value."""

    def __init__(
        self,
        model: ModuleModel,
        spec: Mapping[str, Any],
        control: Control,
        patch: Callable[[Any], dict[str, Any]] | None = None,
    ) -> None:
        self._base_help = setting_help(spec)
        super().__init__(setting_label(spec), self._base_help, control.widget)
        self.key = str(spec.get("key"))
        self._model = model
        self._access = control
        self._patch = patch or (lambda value: {self.key: value})
        control.on_edit(self._write)
        model.changed.connect(self.sync)
        self.sync()

    def set_base_help(self, text: str) -> None:
        self._base_help = text
        self.sync()

    def _write(self) -> None:
        self._model.request(self._patch(self._access.get()))
        self.sync()

    def sync(self) -> None:
        value = self._model.value(self.key)
        self._access.show(value)
        self.control.setEnabled(self._model.available)
        if value is None and self._model.available:
            self.set_help("The current value is unknown.")
        else:
            self.set_help(choice_help(self.key, value) or self._base_help)


def setting_row(model: ModuleModel, spec: Mapping[str, Any]) -> BoundRow | None:
    control = make_control(spec)
    return BoundRow(model, spec, control) if control is not None else None


_KEY_SIDES = (("left", "Fn on the left"), ("right", "Fn on the right"))


def key_sides_row(model: ModuleModel) -> BoundRow:
    """Fn and Windows swap places in firmware, so they are one choice.

    Both keys are written together: the daemon rejects a patch that puts them on the
    same side.
    """
    row = BoundRow(
        model,
        {"key": "fn_key", "label": "Fn and Windows keys"},
        _segmented(list(_KEY_SIDES)),
        lambda side: {"fn_key": side, "win_key": "left" if side == "right" else "right"},
    )
    row.label.setText("Fn and Windows keys")
    row.set_base_help("The Windows key takes the other side.")
    row.control.setAccessibleName("Fn and Windows keys")
    return row


def bind_feedback(page: Page, model: ModuleModel) -> None:
    """Show the model's results on a page: success quietly, problems as a notice."""

    def dismiss() -> None:
        model.feedback.emit(Feedback("", ""))

    def show(feedback: Feedback) -> None:
        if feedback.kind in {"success", "info"}:
            page.notice.clear()
            page.set_status(feedback.text)
        elif feedback.kind == "denied":
            page.set_status("")
            page.notice.show_message(
                "denied",
                feedback.text,
                [("Try again", model.retry), ("Cancel", model.cancel_denied)],
            )
        elif feedback.kind:
            page.set_status("")
            page.notice.show_message("error", feedback.text, [("Dismiss", dismiss)])
        else:
            page.notice.clear()

    def progress() -> None:
        if model.busy:
            page.notice.clear()
            page.set_status("Applying…", keep=True)
        elif page.status_label.text() == "Applying…":
            page.set_status("")

    model.feedback.connect(show)
    model.changed.connect(progress)
