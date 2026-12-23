"""Editor for a temperature-to-fan curve: a plot and one row of numbers per point."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
)
from PyQt6.QtWidgets import QBoxLayout, QGridLayout, QHBoxLayout, QSpinBox, QVBoxLayout, QWidget

from msi_center.clients.gui.theme import heat_color, tokens
from msi_center.clients.gui.widgets import NumberBox, button, text_label
from msi_center.core.errors import ValidationError


class _CurvePlot(QWidget):
    def __init__(self, low: int, high: int) -> None:
        super().__init__()
        self._low, self._high = low, max(high, low + 1)
        self.points: list[list[int]] = []
        self.setMinimumSize(200, 190)

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        plot = QRectF(6, 8, self.width() - 52, self.height() - 34)
        for mark in (0, 50, 100):
            y = plot.bottom() - mark / 100 * plot.height()
            painter.setPen(QPen(QColor(t.line), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(t.ink_soft))
            painter.drawText(
                QRectF(plot.right() + 8, y - 8, 40, 16),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f"{mark}%",
            )
        base = QRectF(plot.left(), plot.bottom() + 8, plot.width(), 16)
        painter.drawText(base, Qt.AlignmentFlag.AlignLeft, f"{self._low} °C")
        painter.drawText(base, Qt.AlignmentFlag.AlignRight, f"{self._high} °C")
        line = [
            QPointF(
                plot.left() + (temp - self._low) / (self._high - self._low) * plot.width(),
                plot.bottom() - fan / 100 * plot.height(),
            )
            for temp, fan in self.points
        ]
        # The same colours as the pipes on the Dashboard: left to right is temperature here.
        ink = QBrush(QColor(t.ink_disabled))
        if self.isEnabled():
            heat = QLinearGradient(plot.left(), 0, plot.right(), 0)
            for step in range(11):
                celsius = self._low + (self._high - self._low) * step / 10
                heat.setColorAt(step / 10, heat_color(celsius))
            ink = QBrush(heat)
        painter.setPen(QPen(ink, 2.5))
        painter.drawPolyline(QPolygonF(line))
        painter.setBrush(ink)
        painter.setPen(Qt.PenStyle.NoPen)
        for point in line:
            painter.drawEllipse(point, 4, 4)


class CurveEditor(QWidget):
    edited = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, low: int, high: int, min_items: int, max_items: int) -> None:
        super().__init__()
        self._low, self._high = low, high
        self._min_items, self._max_items = max(1, min_items), max(min_items, max_items)
        self.rows: list[tuple[QSpinBox, QSpinBox]] = []
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(20)
        self.plot = _CurvePlot(low, high)
        self._layout.addWidget(self.plot, 1)
        side = QVBoxLayout()
        side.setSpacing(8)
        self._grid = QGridLayout()
        self._grid.setSpacing(6)
        self._grid.addWidget(text_label("Temperature", "soft"), 0, 0)
        self._grid.addWidget(text_label("Fan speed", "soft"), 0, 1)
        side.addLayout(self._grid)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.add_btn = button("Add point", "quiet")
        self.add_btn.clicked.connect(self._add)
        self.remove_btn = button("Remove last", "quiet")
        self.remove_btn.clicked.connect(self._remove)
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.remove_btn)
        side.addLayout(buttons)
        side.addStretch(1)
        self._layout.addLayout(side)
        self._sync()

    def value(self) -> list[list[int]]:
        return [[temp.value(), fan.value()] for temp, fan in self.rows]

    def set_value(self, value: Any) -> None:
        points = [
            [int(point[0]), int(point[1])]
            for point in (value if isinstance(value, (list, tuple)) else [])
            if isinstance(point, (list, tuple)) and len(point) == 2
        ]
        if points == self.value():
            return
        while len(self.rows) > len(points):
            for spin in self.rows.pop():
                self._grid.removeWidget(spin)
                spin.hide()
                spin.deleteLater()
        while len(self.rows) < len(points):
            self._append_row()
        for row, point in zip(self.rows, points, strict=True):
            for spin, number in zip(row, point, strict=True):
                spin.blockSignals(True)
                spin.setValue(number)
                spin.blockSignals(False)
        self._sync()

    def check(self) -> None:
        """Refuse curves that would slow the fans as the laptop gets hotter."""
        points = self.value()
        for (temp, fan), (next_temp, next_fan) in zip(points, points[1:], strict=False):
            if next_temp <= temp:
                raise ValidationError("Temperatures must rise from one point to the next.")
            if next_fan < fan:
                raise ValidationError("Fan speed must not drop as the temperature rises.")

    def _append_row(self) -> None:
        index = len(self.rows) + 1
        row = (NumberBox(), NumberBox())
        for column, (spin, low, high, unit, name) in enumerate(
            (
                (row[0], self._low, self._high, " °C", "temperature"),
                (row[1], 0, 100, " %", "fan speed"),
            )
        ):
            spin.setRange(low, high)
            spin.setSuffix(unit)
            spin.setAccessibleName(f"Point {index} {name}")
            spin.valueChanged.connect(self._edited)
            self._grid.addWidget(spin, index, column)
        self.rows.append(row)

    def _edited(self) -> None:
        self._sync()
        self.edited.emit()

    def _add(self) -> None:
        points = self.value()
        if not points:
            points = [[self._low, 0]]
        elif points[-1][0] + 5 <= self._high:
            points.append([points[-1][0] + 5, points[-1][1]])
        else:
            gaps = [
                (points[index + 1][0] - points[index][0], index)
                for index in range(len(points) - 1)
            ]
            size, index = max(gaps, default=(0, 0))
            if size < 2:
                return
            before, after = points[index], points[index + 1]
            points.insert(
                index + 1, [(before[0] + after[0]) // 2, (before[1] + after[1]) // 2]
            )
        self.set_value(points)
        self.edited.emit()

    def _remove(self) -> None:
        self.set_value(self.value()[:-1])
        self.edited.emit()

    def _sync(self) -> None:
        self.plot.points = self.value()
        self.plot.setAccessibleName(
            "Fan curve: " + ", ".join(f"{t} °C {f}%" for t, f in self.plot.points)
        )
        self.plot.update()
        self.add_btn.setEnabled(len(self.rows) < self._max_items)
        self.remove_btn.setEnabled(len(self.rows) > self._min_items)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self._layout.setDirection(
            QBoxLayout.Direction.TopToBottom
            if self.width() < 460
            else QBoxLayout.Direction.LeftToRight
        )
