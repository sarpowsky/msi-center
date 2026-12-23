"""Small reusable Qt widgets for the MSI Center GUI."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from msi_center.clients.gui import motion
from msi_center.clients.gui.theme import HEAT_STEPS, heat_color, tokens

PAGE_WIDTH = 860


def text_label(text: str = "", role: str = "", *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


def button(text: str, role: str = "") -> QPushButton:
    result = QPushButton(text)
    result.setAutoDefault(False)
    # Reached with Tab, not by clicking, so the focus ring appears only for keyboard use.
    result.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    if role:
        result.setProperty("role", role)
    return result


class Panel(QFrame):
    """One group of content. It lies on the page: space shows the group, not a box."""

    GAP = 14  # below a group, on top of the page's own spacing

    def __init__(self, heading: str = "") -> None:
        super().__init__()
        self.setObjectName("panel")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, self.GAP)
        self.body.setSpacing(12)
        self._row_count = 0
        if heading:
            self.body.addWidget(text_label(heading, "heading"))

    def add_row(self, row: QWidget) -> None:
        if self._row_count:
            self.body.addWidget(divider())
        self.body.addWidget(row)
        self._row_count += 1


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


class Page(QScrollArea):
    """A titled, scrolling page with room for a quiet status and one notice."""

    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.setObjectName("page")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body = QWidget()
        body.setObjectName("pageBody")
        outer = QHBoxLayout(body)
        outer.setContentsMargins(24, 20, 24, 24)
        column = QWidget()
        column.setMaximumWidth(PAGE_WIDTH)
        self.content = QVBoxLayout(column)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(14)
        outer.addWidget(column, 1)

        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        self.title_label = text_label(title, "title")
        self.subtitle_label = text_label(subtitle, "soft")
        self.header.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignBaseline)
        self.header.addWidget(self.subtitle_label, 1, Qt.AlignmentFlag.AlignBaseline)
        self.status_label = text_label(role="soft")
        self.header.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignBaseline)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(4000)
        self._status_timer.timeout.connect(self.status_label.clear)
        self.content.addLayout(self.header)
        self.notice = Notice()
        self.content.addWidget(self.notice)
        self.setWidget(body)

    def set_status(self, text: str, *, keep: bool = False) -> None:
        """Quiet confirmation next to the title, so routine results never move the page."""
        self._status_timer.stop()
        self.status_label.setText(text)
        if text and not keep:
            self._status_timer.start()


class Notice(QFrame):
    """One inline message with optional actions."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("notice")
        self.kind = ""
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(14, 8, 8, 8)
        self._layout.setSpacing(6)
        self.label = text_label(wrap=True)
        self.label.setMinimumHeight(32)
        self._layout.addWidget(self.label, 1)
        self._buttons: list[QPushButton] = []
        self.setVisible(False)

    @property
    def text(self) -> str:
        return self.label.text()

    def show_message(
        self,
        kind: str,
        text: str,
        actions: Sequence[tuple[str, Any]] = (),
    ) -> None:
        for old in self._buttons:
            self._layout.removeWidget(old)
            old.setParent(None)  # type: ignore[call-overload]
            old.deleteLater()
        self._buttons = []
        for label, callback in actions:
            action = button(label)
            action.clicked.connect(lambda _checked=False, run=callback: run())
            self._layout.addWidget(action, 0, Qt.AlignmentFlag.AlignTop)
            self._buttons.append(action)
        self.kind = kind
        self.label.setText(text)
        self.setAccessibleName(text)
        self.setProperty("kind", kind)
        for widget in (self, self.label):
            style = widget.style()
            if style is not None:
                style.unpolish(widget)
                style.polish(widget)
        self.setVisible(True)

    def clear(self) -> None:
        self.kind = ""
        self.label.setText("")
        self.setVisible(False)

    def action(self, label: str) -> QPushButton | None:
        return next((item for item in self._buttons if item.text() == label), None)


def _chevron(painter: QPainter, center: QPointF, color: str, *, right: bool = False) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(
        QPen(
            QColor(color),
            1.6,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    points = [(-2, -4), (2, 0), (-2, 4)] if right else [(-4, -2), (0, 2), (4, -2)]
    painter.drawPolyline(QPolygonF([center + QPointF(x, y) for x, y in points]))


class Choice(QComboBox):
    """A drop-down list. The wheel scrolls the page instead of changing the value."""

    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is not None:
            event.ignore()

    def paintEvent(self, event: QPaintEvent | None) -> None:
        super().paintEvent(event)
        t = tokens()
        center = QPointF(self.width() - 17, self.height() / 2)
        _chevron(QPainter(self), center, t.ink_soft if self.isEnabled() else t.ink_disabled)


class Disclosure(QPushButton):
    """Shows or hides a rarely needed part of the page."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setProperty("role", "disclosure")
        self.setAutoDefault(False)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCheckable(True)

    def paintEvent(self, event: QPaintEvent | None) -> None:
        super().paintEvent(event)
        _chevron(
            QPainter(self),
            QPointF(10, self.height() / 2),
            tokens().ink,
            right=not self.isChecked(),
        )


class Check(QCheckBox):
    """A checkbox drawn from the theme tokens, readable in both schemes."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMinimumHeight(28)

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(3, self.height() / 2 - 8, 16, 16)
        ink = t.ink if self.isEnabled() else t.ink_disabled
        painter.setPen(QPen(QColor(ink if self.isChecked() else t.control_line), 1.5))
        painter.setBrush(QColor(ink if self.isChecked() else t.surface))
        painter.drawRoundedRect(box, 4, 4)
        if self.isChecked():
            painter.setPen(QPen(QColor(t.on_ink), 2))
            c = box.center()
            tick = [c + QPointF(x, y) for x, y in ((-4, 0), (-1, 3), (4, -3))]
            painter.drawPolyline(QPolygonF(tick))
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(t.focus), 2))
            painter.drawRoundedRect(box.adjusted(-2, -2, 2, 2), 6, 6)
        painter.setPen(QColor(ink))
        painter.drawText(
            QRectF(28, 0, self.width() - 28, self.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self.text(),
        )

    def sizeHint(self) -> QSize:
        return QSize(32 + self.fontMetrics().horizontalAdvance(self.text()), 28)


class SettingRow(QWidget):
    """Label and help on the left, control on the right; stacked when they do not fit."""

    _WORDS_WIDTH = 170

    def __init__(self, label: str, help_text: str, control: QWidget) -> None:
        super().__init__()
        self.control = control
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.label = text_label(label, "label")
        self.help = text_label(help_text, "soft", wrap=True)
        self.help.setVisible(bool(help_text))
        words.addStretch(1)
        words.addWidget(self.label)
        words.addWidget(self.help)
        words.addStretch(1)
        self._layout.addLayout(words, 1)
        self._layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        control.setAccessibleName(label)
        if help_text:
            control.setAccessibleDescription(help_text)

    def minimumSizeHint(self) -> QSize:
        # The stacked width, so a wide control can never push the page sideways.
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self.control.minimumSizeHint().width()), hint.height())

    def set_help(self, text: str) -> None:
        self.help.setText(text)
        self.help.setVisible(bool(text))

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        needed = self._WORDS_WIDTH + 12 + self.control.sizeHint().width()
        narrow = self.width() < needed and not isinstance(self.control, Toggle)
        direction = (
            QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        )
        if self._layout.direction() != direction:
            self._layout.setDirection(direction)


class Segmented(QFrame):
    """A row of mutually exclusive choices. ``selected`` fires only for user input."""

    selected = pyqtSignal(object)  # type: ignore[call-arg]

    def __init__(self, choices: Sequence[tuple[Any, str]]) -> None:
        super().__init__()
        self.setObjectName("segmented")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.idToggled.connect(self._on_toggled)
        self._values = [value for value, _label in choices]
        self._start = QRectF()  # where the highlight set off from
        self._glide = motion.Glide(self, motion.SWITCH_MS, self.update, 1.0)
        self.buttons: list[QPushButton] = []
        for index, (value, label) in enumerate(choices):
            item = button(label)
            item.setCheckable(True)
            item.clicked.connect(lambda _checked=False, v=value: self.selected.emit(v))
            self._group.addButton(item, index)
            layout.addWidget(item)
            self.buttons.append(item)

    def value(self) -> Any:
        index = self._group.checkedId()
        return self._values[index] if index >= 0 else None

    def set_value(self, value: Any) -> None:
        if value in self._values:
            self.buttons[self._values.index(value)].setChecked(True)
            return
        self._group.setExclusive(False)
        for item in self.buttons:
            item.setChecked(False)
        self._group.setExclusive(True)

    def button_for(self, value: Any) -> QPushButton:
        return self.buttons[self._values.index(value)]

    @property
    def moving(self) -> bool:
        return self._glide.moving

    def _highlight(self, index: int) -> QRectF:
        """The highlight on its way to a choice; it follows the choice when resized."""
        end = QRectF(self.buttons[index].geometry())
        if self._start.isEmpty():
            return end
        share = self._glide.value
        left = self._start.left() + (end.left() - self._start.left()) * share
        width = self._start.width() + (end.width() - self._start.width()) * share
        return QRectF(left, end.top(), width, end.height())

    def _on_toggled(self, index: int, checked: bool) -> None:
        if index >= len(self.buttons):
            return
        if not checked:
            self._start = self._highlight(index)  # also right in the middle of a move
            self.update()
        else:
            self._glide.go(1.0, start=0.0 if not self._start.isEmpty() else 1.0)

    def paintEvent(self, event: QPaintEvent | None) -> None:
        super().paintEvent(event)
        index = self._group.checkedId()
        if index < 0:
            return
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t.ink if self.buttons[index].isEnabled() else t.line))
        painter.drawRoundedRect(self._highlight(index), 5, 5)


class Toggle(QCheckBox):
    """An on/off switch. It stays a QCheckBox for keyboard and screen readers."""

    def __init__(self) -> None:
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self._glide = motion.Glide(self, motion.SWITCH_MS, self.update)

    @property
    def knob_position(self) -> float:
        return self._glide.value

    def checkStateSet(self) -> None:
        super().checkStateSet()
        self._glide.go(float(self.isChecked()))

    def nextCheckState(self) -> None:
        super().nextCheckState()
        self._glide.go(float(self.isChecked()))

    def sizeHint(self) -> QSize:
        return QSize(50, 32)

    def hitButton(self, pos: Any) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(4, self.height() / 2 - 11, 42, 22)
        on = self.isChecked()
        if on:
            fill = QColor(t.ink if self.isEnabled() else t.ink_disabled)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
        else:
            painter.setPen(QPen(QColor(t.control_line if self.isEnabled() else t.line), 1.5))
            painter.setBrush(QColor(t.surface))
        painter.drawRoundedRect(track, 11, 11)
        knob = QPointF(track.left() + 11 + 20 * self.knob_position, track.center().y())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(
            QColor(t.on_ink if on else (t.ink_soft if self.isEnabled() else t.ink_disabled))
        )
        painter.drawEllipse(knob, 7, 7)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(t.focus), 2))
            painter.drawRoundedRect(track.adjusted(-3, -3, 3, 3), 14, 14)


class _Slider(QSlider):
    """Ignores the wheel, so scrolling the page never writes to the hardware."""

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is not None:
            event.ignore()


class NumberBox(QSpinBox):
    """A plain number field, with the same wheel rule as the slider."""

    def __init__(self) -> None:
        super().__init__()
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is not None:
            event.ignore()


class SliderField(QWidget):
    """A slider with a number box. ``committed`` fires once the user has settled."""

    committed = pyqtSignal(int)  # type: ignore[call-arg]
    _SETTLE_MS = 500

    def __init__(self, minimum: int, maximum: int, unit: str = "") -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.slider = _Slider(Qt.Orientation.Horizontal)
        self.slider.setMinimumWidth(180)
        self.spin = NumberBox()
        self.spin.setFixedWidth(76)
        self.spin.setKeyboardTracking(False)
        for control in (self.slider, self.spin):
            control.setRange(minimum, maximum)
        if unit:
            self.spin.setSuffix(f" {unit}" if unit != "%" else "%")
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.spin)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._SETTLE_MS)
        self._timer.timeout.connect(self._commit)
        self.slider.valueChanged.connect(self._on_change)
        self.spin.valueChanged.connect(self._on_change)
        self.slider.sliderReleased.connect(self._timer.start)

    @property
    def editing(self) -> bool:
        return self._timer.isActive() or self.slider.isSliderDown()

    def value(self) -> int:
        return self.slider.value()

    def set_value(self, value: Any) -> None:
        if self.editing or isinstance(value, bool) or not isinstance(value, int):
            return
        self._show(value)

    def setAccessibleName(self, name: str | None) -> None:
        super().setAccessibleName(name)
        self.slider.setAccessibleName(name)
        self.spin.setAccessibleName(name)

    def _show(self, value: int) -> None:
        for control in (self.slider, self.spin):
            control.blockSignals(True)
            control.setValue(value)
            control.blockSignals(False)

    def _on_change(self, value: int) -> None:
        self._show(value)
        self._timer.start()

    def _commit(self) -> None:
        if self.slider.isSliderDown():
            self._timer.start()
            return
        self.committed.emit(self.value())


def place_names(
    marks: Sequence[tuple[float, float, str]], limit: float
) -> list[tuple[float, str]]:
    """Where to write the names of marks given as position, width and text.

    Newest first, so an older name that would run into a newer one is left out.
    """
    result: list[tuple[float, str]] = []
    free = limit
    for x, width, text in reversed(marks):
        start = min(x, limit - width)
        if start + width <= free:
            result.append((start, text))
            free = start - 8
    return result


class HistoryChart(QWidget):
    """CPU and GPU temperature over the last few minutes, collected by this window.

    A changed setting leaves a mark at its moment, so its effect can be seen.
    """

    CAPACITY = 150  # samples; one every two seconds makes five minutes
    _LOW, _HIGH = 30.0, 100.0
    _MARGIN = 44

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(136)
        self.samples: deque[tuple[float | None, float | None]] = deque(maxlen=self.CAPACITY)
        self._count = 0  # samples ever added, so marks can move along with them
        self._marks: dict[int, dict[str, str]] = {}
        self.setAccessibleName("Temperature history, last five minutes")

    @property
    def marks(self) -> list[tuple[int, str]]:
        """Position in ``samples`` and text of each mark, oldest first."""
        oldest = self._count - len(self.samples)
        return [(at - oldest, ", ".join(texts.values())) for at, texts in self._marks.items()]

    def add_sample(self, cpu: float | None, gpu: float | None) -> None:
        self.samples.append((cpu, gpu))
        self._count += 1
        oldest = self._count - len(self.samples)
        self._marks = {at: texts for at, texts in self._marks.items() if at >= oldest}
        self._describe()
        self.update()

    def add_mark(self, key: str, text: str) -> None:
        """Mark the newest sample. One setting has one mark there: its last value."""
        if self.samples:
            self._marks.setdefault(self._count - 1, {})[key] = text
            self._describe()
            self.update()

    def _describe(self) -> None:
        changes = "; ".join(text for _index, text in self.marks)
        self.setAccessibleDescription(f"Changes, oldest first: {changes}" if changes else "")

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        plot = QRectF(0, 20, self.width() - self._MARGIN, self.height() - 42)

        def y_of(value: float) -> float:
            share = (min(max(value, self._LOW), self._HIGH) - self._LOW) / (
                self._HIGH - self._LOW
            )
            return plot.bottom() - share * plot.height()

        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for degrees in (40, 60, 80):
            y = round(y_of(degrees)) + 0.5
            painter.setPen(QPen(QColor(t.line), 1))
            painter.drawLine(QPointF(30, y), QPointF(plot.right(), y))
            painter.setPen(QColor(t.ink_soft))
            painter.drawText(QRectF(0, y - 8, 28, 16), left, f"{degrees}°")
        base = QRectF(30, plot.bottom() + 5, plot.width() - 30, 16)
        painter.drawText(base, Qt.AlignmentFlag.AlignLeft, "5 min ago")
        painter.drawText(base, Qt.AlignmentFlag.AlignRight, "Now")

        step = (plot.width() - 30) / (self.CAPACITY - 1)
        first = self.CAPACITY - len(self.samples)

        def x_of(index: int) -> float:
            return 30 + (first + index) * step

        self._paint_marks(painter, plot, x_of)
        ends: list[tuple[float, str]] = []
        heat = QLinearGradient(0, y_of(HEAT_STEPS[-1]), 0, y_of(HEAT_STEPS[0]))
        span = HEAT_STEPS[-1] - HEAT_STEPS[0]
        for celsius in HEAT_STEPS:
            heat.setColorAt((HEAT_STEPS[-1] - celsius) / span, heat_color(celsius))
        for series, name, brush, width in (
            (1, "GPU", QBrush(QColor(t.ink_soft)), 1.5),
            (0, "CPU", QBrush(heat), 2.5),
        ):
            path = QPainterPath()
            drawing = False
            last = QPointF()
            for index, sample in enumerate(self.samples):
                value = sample[series]
                if value is None:
                    drawing = False
                    continue
                last = QPointF(x_of(index), y_of(value))
                if drawing:
                    path.lineTo(last)
                else:
                    path.moveTo(last)
                    drawing = True
            painter.setBrush(Qt.BrushStyle.NoBrush)
            line, cap = Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
            painter.setPen(QPen(brush, width, line, cap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
            if drawing:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(brush)
                painter.drawEllipse(last, width + 1, width + 1)
                ends.append((last.y(), name))
        if len(ends) == 2 and abs(ends[0][0] - ends[1][0]) < 15:
            # Keep both names readable, the hotter one on top.
            middle = (ends[0][0] + ends[1][0]) / 2
            hot, cold = sorted(ends)
            ends = [(middle - 7.5, hot[1]), (middle + 7.5, cold[1])]
        for y, name in ends:
            painter.setPen(QColor(t.ink if name == "CPU" else t.ink_soft))
            painter.drawText(QRectF(plot.right() + 10, y - 8, 34, 16), left, name)

    def _paint_marks(
        self, painter: QPainter, plot: QRectF, x_of: Callable[[int], float]
    ) -> None:
        t = tokens()
        placed: list[tuple[float, float, str]] = []
        painter.setPen(QPen(QColor(t.control_line), 1))
        for index, text in self.marks:
            x = round(x_of(index)) + 0.5
            painter.drawLine(QPointF(x, 18), QPointF(x, plot.bottom()))
            placed.append((x, painter.fontMetrics().horizontalAdvance(text) + 2, text))
        painter.setPen(QColor(t.ink))
        for start, text in place_names(placed, self.width()):
            box = QRectF(start, 0, self.width(), 16)
            painter.drawText(box, Qt.AlignmentFlag.AlignLeft, text)


class BatteryGauge(QWidget):
    """Charge level with a mark where charging stops."""

    def __init__(self, height: int = 14) -> None:
        super().__init__()
        self._percent: float | None = None
        self._limit: float | None = None
        self._bar = height
        self.setFixedHeight(height + 8)
        self.setMinimumWidth(120)

    def set_values(self, percent: Any, limit: Any) -> None:
        self._percent = float(percent) if isinstance(percent, (int, float)) else None
        self._limit = float(limit) if isinstance(limit, (int, float)) else None
        self.setAccessibleName(
            "Battery level unknown" if self._percent is None else f"Battery {self._percent:.0f}%"
        )
        self.update()

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bar = QRectF(0, 4, self.width(), self._bar)
        clip = QPainterPath()
        clip.addRoundedRect(bar, 4, 4)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(bar, QColor(t.raised))
        if self._percent is not None:
            low = self._percent <= 15
            fill = QRectF(bar)
            fill.setWidth(bar.width() * min(self._percent, 100) / 100)
            painter.fillRect(fill, QColor(t.error if low else t.ink))
        painter.restore()
        if self._limit is not None and self._limit < 100:
            x = bar.width() * self._limit / 100
            painter.fillRect(QRectF(x - 2.5, 0, 5, self.height()), QColor(t.surface))
            painter.fillRect(QRectF(x - 1, 0, 2, self.height()), QColor(t.ink))
