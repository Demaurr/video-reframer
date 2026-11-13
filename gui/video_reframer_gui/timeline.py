"""Scrubbable timeline with crop-job lanes, keyframe ticks and the playhead."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from video_reframer_gui import theme
from video_reframer_gui.model import EditorModel, format_time

_PAD = 12
_RULER = 26
_LANE = 16


class Timeline(QWidget):
    seek_requested = Signal(float)

    def __init__(self, model: EditorModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = model
        self._scrubbing = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        for signal in (
            model.settings_changed,
            model.keyframes_changed,
            model.jobs_changed,
            model.video_changed,
        ):
            signal.connect(self._refresh)
        model.playhead_changed.connect(lambda _value: self.update())
        self._refresh()

    def _lanes(self) -> int:
        return len(self.model.timeline_requests()) + (1 if self.model.keyframes else 0)

    def _refresh(self) -> None:
        height = _RULER + self._lanes() * _LANE + 10
        if self.height() != height:
            self.setFixedHeight(height)
        self.update()

    # --------------------------------------------------------------- mapping
    def _duration(self) -> float:
        info = self.model.info
        return info.duration if info is not None and info.duration > 0 else 0.0

    def _track(self) -> tuple[float, float]:
        return _PAD, max(1.0, self.width() - 2 * _PAD)

    def _x(self, seconds: float) -> float:
        left, width = self._track()
        duration = self._duration()
        if duration <= 0:
            return left
        return left + width * min(max(seconds, 0.0), duration) / duration

    def _time_at(self, x: float) -> float:
        left, width = self._track()
        return min(max((x - left) / width, 0.0), 1.0) * self._duration()

    # ----------------------------------------------------------------- paint
    def paintEvent(self, _event: object) -> None:
        colors = theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        duration = self._duration()
        left, width = self._track()
        track = QRectF(left, 8, width, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors["field"]))
        painter.drawRoundedRect(track, 4, 4)
        if duration <= 0:
            return

        start, end = self._interval(duration)
        if start is not None:
            span = QRectF(self._x(start), 8, max(2.0, self._x(end) - self._x(start)), 8)
            fill = QColor(colors["accent"])
            fill.setAlpha(90)
            painter.setBrush(fill)
            painter.drawRoundedRect(span, 4, 4)
        played = QRectF(left, 8, self._x(self.model.playhead) - left, 8)
        painter.setBrush(QColor(colors["accent"]))
        painter.drawRoundedRect(played, 4, 4)

        font = QFont(self.font())
        font.setPointSizeF(7.5)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(colors["muted"]))
        for tick in self._ticks(duration, width):
            x = self._x(tick)
            painter.drawLine(QPointF(x, 18), QPointF(x, 22))

        requests = self.model.timeline_requests()
        for index, request in enumerate(requests):
            y = _RULER + index * _LANE
            color = QColor(theme.JOB_COLORS[index % len(theme.JOB_COLORS)])
            try:
                a = float(request.start_time) if request.start_time is not None else 0.0
                b = float(request.end_time) if request.end_time is not None else duration
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(a) and math.isfinite(b)):
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["field"]))
            painter.drawRoundedRect(QRectF(left, y + 4, width, 6), 3, 3)
            painter.setBrush(color)
            x1, x2 = self._x(a), self._x(b)
            painter.drawRoundedRect(QRectF(x1, y + 3, max(3.0, x2 - x1), 8), 4, 4)
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(QPointF(1, y + 11), str(index + 1))

        if self.model.keyframes:
            y = _RULER + len(requests) * _LANE
            color = QColor(colors["keyframe"])
            painter.setPen(
                QPen(
                    QColor(colors["field"]),
                    6,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
            )
            painter.drawLine(QPointF(left, y + 7), QPointF(left + width, y + 7))
            for keyframe in self.model.keyframes:
                x = self._x(keyframe.time)
                diamond = QPainterPath()
                diamond.moveTo(x, y + 1)
                diamond.lineTo(x + 5, y + 7)
                diamond.lineTo(x, y + 13)
                diamond.lineTo(x - 5, y + 7)
                diamond.closeSubpath()
                painter.setPen(QPen(QColor(colors["panel"]), 1.2))
                painter.setBrush(color)
                painter.drawPath(diamond)

        x = self._x(self.model.playhead)
        painter.setPen(QPen(QColor(colors["text"]), 1.5))
        painter.drawLine(QPointF(x, 3), QPointF(x, self.height() - 3))
        painter.setPen(QPen(QColor(colors["panel"]), 2))
        painter.setBrush(QColor(colors["text"]))
        painter.drawEllipse(QPointF(x, 12), 6, 6)

    def _interval(self, duration: float) -> tuple[float | None, float]:
        model = self.model
        start_text, end_text = model.start.strip(), model.end.strip()
        if model.duration.strip() and ":" in model.duration:
            start_text, end_text = model.duration.strip().split(":", 1)
        if not start_text and not end_text:
            return None, duration
        try:
            start = float(start_text) if start_text else 0.0
            end = float(end_text) if end_text else duration
        except ValueError:
            return None, duration
        return min(max(start, 0.0), duration), min(max(end, 0.0), duration)

    @staticmethod
    def _ticks(duration: float, width: float) -> list[float]:
        step = 1.0
        for candidate in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600):
            step = candidate
            if width / (duration / candidate) >= 48:
                break
        count = int(duration // step)
        return [step * i for i in range(count + 1)]

    # ----------------------------------------------------------------- input
    def mousePressEvent(self, event: object) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration() > 0:
            self._scrubbing = True
            self.setFocus()
            self.seek_requested.emit(self._time_at(event.position().x()))

    def mouseMoveEvent(self, event: object) -> None:
        if self._scrubbing:
            self.seek_requested.emit(self._time_at(event.position().x()))

    def mouseReleaseEvent(self, _event: object) -> None:
        self._scrubbing = False

    def keyPressEvent(self, event: object) -> None:
        info = self.model.info
        if info is None:
            return super().keyPressEvent(event)
        frame = 1 / max(float(info.frame_rate), 1)
        step = 1.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else frame
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.seek_requested.emit(self.model.playhead - step)
        elif key == Qt.Key.Key_Right:
            self.seek_requested.emit(self.model.playhead + step)
        elif key == Qt.Key.Key_Home:
            self.seek_requested.emit(0.0)
        elif key == Qt.Key.Key_End:
            self.seek_requested.emit(self.model.last_frame_time)
        else:
            super().keyPressEvent(event)

    @staticmethod
    def label(model: EditorModel) -> str:
        info = model.info
        total = info.duration if info else 0.0
        return f"{format_time(model.playhead)} / {format_time(total)}"
