"""Memory, storage and battery drawn as the parts they are.

They follow the cooler's rules: a part fills up as it is used, and its colour is its
temperature. The battery reports no temperature, so it stays neutral.
"""

from __future__ import annotations

from collections.abc import Sequence

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen, QResizeEvent
from PyQt6.QtWidgets import QBoxLayout, QVBoxLayout, QWidget

from msi_center.clients.gui.theme import heat_color, tokens
from msi_center.clients.gui.widgets import text_label


def cell_shares(percent: float | None, count: int) -> list[float]:
    """How full each of ``count`` cells is when they fill one after another."""
    level = min(max(percent or 0.0, 0.0), 100.0) / 100 * count
    return [min(max(level - index, 0.0), 1.0) for index in range(count)]


class PartDrawing(QWidget):
    HEIGHT = 58

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(100)
        self.percent: float | None = None
        self.celsius: float | None = None

    def fill_color(self) -> QColor:
        # Without a temperature the level is still worth seeing.
        t = tokens()
        return QColor(t.control_line) if self.celsius is None else heat_color(self.celsius)

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.draw(painter, QRectF(self.rect()).adjusted(1, 1, -1, -1))

    def draw(self, painter: QPainter, area: QRectF) -> None:
        raise NotImplementedError

    def board(self, painter: QPainter, shape: QRectF, radius: float = 4) -> None:
        painter.setPen(QPen(QColor(tokens().metal_line), 1.2))
        painter.setBrush(QColor(tokens().surface))
        painter.drawRoundedRect(shape, radius, radius)

    def contacts(self, painter: QPainter, start: QPointF, count: int, *, down: bool) -> None:
        """The connector fingers of a plug-in board, with its key notch left out."""
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens().blade))
        for index in range(count):
            if index == count * 2 // 5:
                continue
            step = index * 5.0
            finger = QRectF(start.x(), start.y() + step, 6, 2.6)
            if down:
                finger = QRectF(start.x() + step, start.y(), 2.6, 6)
            painter.drawRect(finger)

    def cells(self, painter: QPainter, cells: Sequence[QRectF], radius: float = 2.5) -> None:
        t = tokens()
        for cell, share in zip(cells, cell_shares(self.percent, len(cells)), strict=True):
            shape = QPainterPath()
            shape.addRoundedRect(cell, radius, radius)
            painter.fillPath(shape, QColor(t.raised))
            if share:
                painter.save()
                painter.setClipRect(
                    QRectF(cell.left(), cell.top(), cell.width() * share, cell.height())
                )
                painter.fillPath(shape, self.fill_color())
                painter.restore()


class MemoryDrawing(PartDrawing):
    """The memory modules, with eight chips between them."""

    modules = 2

    def draw(self, painter: QPainter, area: QRectF) -> None:
        chips: list[QRectF] = []
        count = 8 // self.modules
        width = (area.width() + 10) / self.modules - 10
        for side in range(self.modules):
            stick = QRectF(area.left() + side * (width + 10), area.top(), width, area.height())
            self.board(painter, stick)
            fingers = int((width - 14) // 5)
            left = stick.center().x() - fingers * 2.5 + 1.2
            self.contacts(painter, QPointF(left, stick.bottom() - 7), fingers, down=True)
            step = (width - 12) / count
            chips += [
                QRectF(stick.left() + 6 + index * step + 2, stick.top() + 9, step - 4, 31)
                for index in range(count)
            ]
        self.cells(painter, chips)


class StorageDrawing(PartDrawing):
    """An M.2 drive: connector, controller, flash chips and the screw notch."""

    def draw(self, painter: QPainter, area: QRectF) -> None:
        t = tokens()
        stick = area.adjusted(0, 4, 0, -4)
        self.board(painter, stick)
        self.contacts(
            painter, QPointF(stick.left() + 1, stick.top() + 4), 9, down=False
        )
        painter.setPen(QPen(QColor(t.metal_line), 1.2))
        painter.setBrush(QColor(t.background))
        painter.drawPie(
            QRectF(stick.right() - 7, stick.center().y() - 7, 14, 14), 90 * 16, 180 * 16
        )
        top, height = stick.top() + 8, stick.height() - 16
        size = min(height - 6, 24)
        painter.setBrush(QColor(t.well))
        painter.drawRoundedRect(
            QRectF(stick.left() + 15, stick.center().y() - size / 2, size, size), 2.5, 2.5
        )
        left = stick.left() + 15 + size + 8
        step = (stick.right() - 14 - left + 5) / 3
        self.cells(
            painter, [QRectF(left + index * step, top, step - 5, height) for index in range(3)]
        )


class BatteryDrawing(PartDrawing):
    """A three-cell pack with a line where charging stops."""

    limit: float | None = None

    def fill_color(self) -> QColor:
        t = tokens()
        low = self.percent is not None and self.percent <= 15
        return QColor(t.error if low else t.ink)

    def draw(self, painter: QPainter, area: QRectF) -> None:
        t = tokens()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t.metal_line))
        painter.drawRect(QRectF(area.center().x() - 16, area.top(), 32, 5))
        pack = area.adjusted(0, 4, 0, 0)
        self.board(painter, pack, 6)
        inner = pack.adjusted(7, 7, -7, -7)
        step = (inner.width() + 5) / 3
        cells = [
            QRectF(inner.left() + index * step, inner.top(), step - 5, inner.height())
            for index in range(3)
        ]
        self.cells(painter, cells, 3)
        if self.limit is not None and 0 < self.limit < 100:
            position = self.limit / 100 * 3
            cell = cells[min(int(position), 2)]
            x = cell.left() + (position - int(position)) * cell.width()
            painter.fillRect(QRectF(x - 2.5, pack.top() + 3, 5, pack.height() - 6),
                             QColor(t.surface))
            painter.fillRect(QRectF(x - 1, pack.top() + 3, 2, pack.height() - 6),
                             QColor(t.ink))


class PartView(QWidget):
    """A drawn part with its name, how full it is and one line of detail."""

    def __init__(self, name: str, drawing: PartDrawing) -> None:
        super().__init__()
        self._name = name
        self.drawing = drawing
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(drawing)
        layout.addSpacing(6)
        self._head = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._head.setSpacing(8)
        self._title = text_label(name, "label")
        self.value = text_label(role="figure")
        self._head.addWidget(self._title, 1)
        self._head.addWidget(self.value)
        layout.addLayout(self._head)
        self.detail = text_label(role="soft", wrap=True)
        layout.addWidget(self.detail)
        layout.addStretch(1)

    def minimumSizeHint(self) -> QSize:
        # The figure moves below the name when they do not fit side by side.
        return QSize(self.drawing.minimumWidth(), super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        # Room for the widest figure, so the layout does not change with the reading.
        figure = self.value.fontMetrics().horizontalAdvance("100%")
        narrow = self.width() < self._title.sizeHint().width() + 8 + figure
        self._head.setDirection(
            QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        )
        self._head.setSpacing(0 if narrow else 8)

    def show_level(
        self, percent: float | None, detail: str, celsius: float | None = None
    ) -> None:
        self.value.setText("–" if percent is None else f"{percent:.0f}%")
        self.detail.setText(detail)
        self.drawing.percent = percent
        self.drawing.celsius = celsius
        level = "not available" if percent is None else f"{percent:.0f}%"
        self.drawing.setAccessibleName(f"{self._name} {level}")
        self.drawing.update()
