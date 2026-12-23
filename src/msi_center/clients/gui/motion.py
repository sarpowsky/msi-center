"""When and how the GUI moves.

Movement only explains a change or shows something live. People can turn it off, and the
choice is kept in the user's own configuration (``~/.config/msi-center/gui.conf``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QEasingCurve, QObject, QSettings, QVariantAnimation, pyqtSignal
from PyQt6.QtWidgets import QApplication, QStyle, QWidget

SWITCH_MS = 160
HEAT_MS = 600

_KEY = "reduce_motion"
_preferences: QSettings | None = None


class _Notifier(QObject):
    changed = pyqtSignal()  # type: ignore[call-arg]


notifier = _Notifier()


def use_preferences(settings: QSettings | None) -> None:
    """Replace where the choice is stored (tests); ``None`` returns to the default."""
    global _preferences
    _preferences = settings


def _store() -> QSettings:
    global _preferences
    if _preferences is None:
        _preferences = QSettings("msi-center", "gui")
    return _preferences


def reduced() -> bool:
    """The user's choice here, else whether the desktop style has animations turned off."""
    stored = _store().value(_KEY)
    if stored is not None:
        return str(stored).lower() == "true"
    style = QApplication.style()
    hint = QStyle.StyleHint.SH_Widget_Animation_Duration
    return style is not None and style.styleHint(hint) == 0


def set_reduced(value: bool) -> None:
    _store().setValue(_KEY, "true" if value else "false")
    notifier.changed.emit()


class Glide(QVariantAnimation):
    """One number that moves to its target, from wherever it is now."""

    def __init__(
        self, owner: QWidget, duration: int, on_step: Callable[[], None], value: float = 0.0
    ) -> None:
        super().__init__(owner)
        self._owner = owner
        self._on_step = on_step
        self.value = value
        self.setDuration(duration)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(self._step)

    def _step(self, value: Any) -> None:
        if value is not None:
            self.value = float(value)
            self._on_step()

    @property
    def moving(self) -> bool:
        return self.state() == QVariantAnimation.State.Running

    def go(self, target: float, start: float | None = None) -> None:
        self.stop()
        begin = self.value if start is None else start
        if begin == target or not self._owner.isVisible() or reduced():
            self.value = target
            self._on_step()
            return
        self.value = begin
        self.setStartValue(begin)
        self.setEndValue(target)
        self.start()
