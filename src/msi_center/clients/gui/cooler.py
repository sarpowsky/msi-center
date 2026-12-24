"""The laptop's cooler, drawn from below: two fans and the heat pipes they share.

Colour is temperature and movement is fan speed, so the drawing says nothing the sensors
did not report. It is a schematic: the real pipe layout differs between models.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from PyQt6.QtCore import QElapsedTimer, QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QShowEvent,
)
from PyQt6.QtWidgets import QSizePolicy, QWidget

from msi_center.clients.gui import motion
from msi_center.clients.gui.labels import Sensor
from msi_center.clients.gui.theme import heat_color, is_dark, tokens

# The drawing's own coordinates; everything is scaled from here.
_WIDTH, _HEIGHT = 744.0, 244.0
_RADIUS = 82.0
_HUB = 34.0
_FAN_Y = _HEIGHT - _RADIUS - 2
_FAN_X = (_RADIUS + 2, _WIDTH - _RADIUS - 2)
_PLATE = (132.0, 108.0)
_PLATE_X = (_WIDTH / 2 - 88, _WIDTH / 2 + 88)
_PIPES = 4
_BLADES = 31

_FULL_RPM = 6000.0
_FULL_SPEED = 160.0  # degrees per second at full RPM: readable, and it never strobes
_INERTIA = 0.8  # seconds to get most of the way to a new speed


def fan_speed(fan: Sensor | None) -> float:
    """How fast to turn the drawing, in degrees per second."""
    if fan is None or not fan.value:
        return 0.0
    share = fan.value / (100.0 if fan.unit == "%" else _FULL_RPM)
    return _FULL_SPEED * min(max(share, 0.0), 1.0)


def _degrees(value: float | None) -> str:
    return "–" if value is None else f"{value:.0f}°"


class CoolerView(QWidget):
    FRAME_MS = 33
    BLADE_GAP = 360 / _BLADES

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(260)
        self.setAccessibleName("Cooling")
        self.setToolTip(
            "Schematic of the cooler. Pipes are coloured by temperature "
            "and the fans turn with their reported speed."
        )
        self._loads: tuple[float | None, float | None] = (None, None)
        self._temps: tuple[float | None, float | None] = (None, None)
        self._from: tuple[float | None, float | None] = (None, None)
        self._fans: tuple[Sensor | None, Sensor | None] = (None, None)
        self._speeds = [0.0, 0.0]
        self._angles = [0.0, 0.0]
        self._scale = 1.0
        self._base: QPixmap | None = None
        self._blades: tuple[QPixmap, QPixmap] | None = None
        self._heat = motion.Glide(self, motion.HEAT_MS, self._recolour, 1.0)
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._tick)
        motion.notifier.changed.connect(self.update_motion)
        self.setFixedHeight(round(_HEIGHT))

    # -- readings --------------------------------------------------------------

    @property
    def cpu_text(self) -> str:
        return _degrees(self._temps[0])

    @property
    def gpu_text(self) -> str:
        return _degrees(self._temps[1])

    @property
    def turning(self) -> bool:
        return self._timer.isActive()

    def set_readings(
        self, cpu: float | None, gpu: float | None, fans: Sequence[Sensor]
    ) -> None:
        temps = (cpu, gpu)
        if temps != self._temps:
            shown = self._shown_temps()
            self._temps = temps
            self._from = shown
            jump = max(
                (abs(new - old) for new, old in zip(temps, shown, strict=True)
                 if new is not None and old is not None),
                default=0.0,
            )
            # Small drifts are not worth a transition.
            self._heat.go(1.0, start=0.0 if jump >= 2 else 1.0)
        self._fans = (
            fans[0] if fans else None,
            fans[1] if len(fans) > 1 else None,
        )
        self._describe()
        self.update_motion()
        self.update()

    def set_loads(self, cpu: float | None, gpu: float | None) -> None:
        if (cpu, gpu) != self._loads:
            self._loads = (cpu, gpu)
            self._describe()
            self._recolour()

    def _describe(self) -> None:
        said = [
            f"{name} {'not available' if value is None else f'{value:.0f} °C'}"
            for name, value in zip(("CPU", "GPU"), self._temps, strict=True)
        ]
        said += [
            f"{name} load {load:.0f}%"
            for name, load in zip(("CPU", "GPU"), self._loads, strict=True)
            if load is not None
        ]
        said += [f"{fan.name} {fan.text}" for fan in self._fans if fan is not None]
        self.setAccessibleDescription(", ".join(said))

    def _shown_temps(self) -> tuple[float | None, float | None]:
        def between(old: float | None, new: float | None) -> float | None:
            if old is None or new is None:
                return new
            return old + (new - old) * self._heat.value

        return between(self._from[0], self._temps[0]), between(self._from[1], self._temps[1])

    # -- movement --------------------------------------------------------------

    def update_motion(self) -> None:
        """Turn only while someone can see it: a tool about heat must not make any."""
        wanted = any(fan_speed(fan) for fan in self._fans) or any(self._speeds)
        if wanted and self.isVisible() and self.isActiveWindow() and not motion.reduced():
            if not self._timer.isActive():
                self._clock.restart()
                self._timer.start()
        else:
            self._timer.stop()

    def _tick(self) -> None:
        self.advance(min(self._clock.restart() / 1000, self.FRAME_MS / 1000))
        for side in (0, 1):
            self.update(self._fan_rect(side))

    def advance(self, seconds: float) -> None:
        ease = 1 - math.exp(-seconds / _INERTIA)
        for side, fan in enumerate(self._fans):
            target = fan_speed(fan)
            speed = self._speeds[side] + (target - self._speeds[side]) * ease
            self._speeds[side] = 0.0 if target == 0 and speed < 0.5 else speed
            turn = self._speeds[side] * seconds * (1 if side == 0 else -1)
            self._angles[side] = (self._angles[side] + turn) % 360
        if not any(self._speeds):
            self.update_motion()

    def showEvent(self, event: QShowEvent | None) -> None:
        super().showEvent(event)
        self.update_motion()

    def hideEvent(self, event: QHideEvent | None) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def event(self, event: QEvent | None) -> bool:
        handled = super().event(event)
        kind = event.type() if event is not None else None
        if kind in (QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
            self.update_motion()
        elif kind in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._base = self._blades = None
            self.update()
        return handled

    def _recolour(self) -> None:
        self._base = None
        self.update()

    # -- drawing ---------------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        scale = min(self.width() / _WIDTH, 1.16)
        if scale != self._scale:
            self._scale = scale
            self.setFixedHeight(math.ceil(_HEIGHT * scale))
        self._base = self._blades = None

    def _origin(self) -> float:
        return (self.width() - _WIDTH * self._scale) / 2

    def _fan_rect(self, side: int) -> QRect:
        size = (_RADIUS + 1) * self._scale
        x = self._origin() + _FAN_X[side] * self._scale
        y = _FAN_Y * self._scale
        return QRectF(x - size, y - size, 2 * size, 2 * size).toAlignedRect()

    def _pixmap(self, width: float, height: float) -> QPixmap:
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        return pixmap

    def _text(
        self, painter: QPainter, center: QPointF, text: str, size: float, least: int, color: str
    ) -> None:
        """Text keeps a readable size when the drawing shrinks."""
        font = QFont(self.font())
        font.setPixelSize(max(least, round(size * self._scale)))
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(QColor(color))
        box = QRectF(center.x() - 80, center.y() - 40, 160, 80)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, _event: QPaintEvent | None) -> None:
        if self._base is None:
            self._base = self._draw_base()
        if self._blades is None:
            self._blades = (self._draw_blades(1), self._draw_blades(4))
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, self._base)
        size = _RADIUS * self._scale
        for side, fan in enumerate(self._fans):
            center = QPointF(
                self._origin() + _FAN_X[side] * self._scale, _FAN_Y * self._scale
            )
            blur = min(self._speeds[side] / _FULL_SPEED, 1.0)
            painter.save()
            painter.translate(center)
            if side:
                painter.scale(-1, 1)  # the second fan is the mirror image and turns back
            painter.rotate(self._angles[side] * (-1 if side else 1))
            for pixmap, share in zip(self._blades, (1 - blur, blur), strict=True):
                if share > 0.01:
                    painter.setOpacity(share)
                    painter.drawPixmap(QPointF(-size, -size), pixmap)
            painter.restore()
            if fan is None or fan.value is None:
                self._text(painter, center, "–", 17, 13, t.ink_soft)
                continue
            roomy = self._scale > 0.8
            up = 6 * self._scale if roomy else 0.0
            self._text(
                painter, center - QPointF(0, up), f"{fan.value:.0f}", 17, 12, t.ink
            )
            if roomy:
                below = center + QPointF(0, 11 * self._scale)
                self._text(painter, below, fan.unit, 11, 11, t.ink_soft)

    def _draw_blades(self, copies: int) -> QPixmap:
        size = _RADIUS * self._scale
        pixmap = self._pixmap(2 * size, 2 * size)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(size, size)
        painter.scale(self._scale, self._scale)
        blade = QPainterPath(QPointF(0, -_HUB - 2))
        blade.quadTo(4, -_RADIUS * 0.7, 18, -_RADIUS + 9)
        for copy in range(copies):
            color = QColor(tokens().blade)
            color.setAlphaF((1.0 if copies == 1 else 0.5) / (copy + 1))
            painter.setPen(
                QPen(color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            )
            for index in range(_BLADES):
                painter.save()
                painter.rotate(index * self.BLADE_GAP - copy * self.BLADE_GAP / copies)
                painter.drawPath(blade)
                painter.restore()
        painter.end()
        return pixmap

    @staticmethod
    def _pipe(index: int) -> QPainterPath:
        """One pipe: left fins, down to the CPU, across to the GPU, up to the right fins."""
        top = 9.0 + index * 7
        across = _FAN_Y - 39 + index * 26
        left = _PLATE_X[0] - 24 + index * 16
        right = _WIDTH - left
        path = QPainterPath(QPointF(8, top))
        path.lineTo(left - 26, top)
        path.cubicTo(left - 6, top, left, top + 6, left, top + 26)
        path.lineTo(left, across - 22)
        path.cubicTo(left, across - 4, left + 4, across, left + 22, across)
        path.lineTo(right - 22, across)
        path.cubicTo(right - 4, across, right, across - 4, right, across - 22)
        path.lineTo(right, top + 26)
        path.cubicTo(right, top + 6, right + 6, top, right + 26, top)
        path.lineTo(_WIDTH - 8, top)
        return path

    def _draw_base(self) -> QPixmap:
        t = tokens()
        cpu, gpu = self._shown_temps()
        pixmap = self._pixmap(self.width(), self.height())
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.save()
        painter.translate(self._origin(), 0)
        painter.scale(self._scale, self._scale)
        edge = QPen(QColor(t.metal_line), 1.2)

        def cooler_by(value: float | None, degrees: float) -> float | None:
            return None if value is None else value - degrees

        # Fins where the air leaves, one stack above each fan.
        for x, value in zip(_FAN_X, (cpu, gpu), strict=True):
            painter.setPen(QPen(heat_color(cooler_by(value, 18)), 1.6))
            for index in range(38):
                fin = x - _RADIUS + 1 + index * (2 * _RADIUS - 2) / 37
                painter.drawLine(QPointF(fin, 2), QPointF(fin, 37))

        gradient = QLinearGradient(0, 0, _WIDTH, 0)
        for stop, value in (
            (0.0, cooler_by(cpu, 20)),
            (0.22, cooler_by(cpu, 8)),
            (0.38, cpu),
            (0.62, gpu),
            (0.78, cooler_by(gpu, 8)),
            (1.0, cooler_by(gpu, 20)),
        ):
            gradient.setColorAt(stop, heat_color(value))
        line, cap = Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
        gap = QPen(QColor(t.background), 10, line, cap)
        copper = QPen(QBrush(gradient), 7, line, cap)
        shine = QPen(QColor(255, 255, 255, 60 if is_dark() else 90), 1.2, line, cap)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for index in range(_PIPES):
            path = self._pipe(index)
            painter.setPen(gap)
            painter.drawPath(path)
            painter.setPen(copper)
            painter.drawPath(path)
            painter.setPen(shine)
            painter.drawPath(path.translated(0, -1.6))

        width, height = _PLATE
        for x in _PLATE_X:
            painter.setPen(edge)
            painter.setBrush(QColor(t.surface))
            plate = QRectF(x - width / 2, _FAN_Y - height / 2, width, height)
            painter.drawRoundedRect(plate, 7, 7)
            painter.setBrush(QColor(t.metal_line))
            painter.setPen(Qt.PenStyle.NoPen)
            for corner_x in (plate.left() + 9, plate.right() - 9):
                for corner_y in (plate.top() + 9, plate.bottom() - 9):
                    painter.drawEllipse(QPointF(corner_x, corner_y), 2.6, 2.6)
        for x in _FAN_X:
            painter.setPen(edge)
            painter.setBrush(QColor(t.well))
            painter.drawEllipse(QPointF(x, _FAN_Y), _RADIUS, _RADIUS)
            painter.setBrush(QColor(t.surface))
            painter.drawEllipse(QPointF(x, _FAN_Y), _HUB, _HUB)
        painter.restore()

        for x, name, text, load in zip(
            _PLATE_X,
            ("CPU", "GPU"),
            (self.cpu_text, self.gpu_text),
            self._loads,
            strict=True,
        ):
            center = QPointF(self._origin() + x * self._scale, _FAN_Y * self._scale)
            down = QPointF(0, self._scale)
            loaded = load is not None and self._scale > 0.8
            up = down * (6 if loaded else 0)
            self._text(painter, center - down * 30 - up, name, 14, 12, t.ink_soft)
            self._text(painter, center + down * 9 - up, text, 42, 22, t.ink)
            if loaded:
                self._text(painter, center + down * 35, f"{load:.0f}% load", 13, 12, t.ink_soft)
        painter.end()
        return pixmap
