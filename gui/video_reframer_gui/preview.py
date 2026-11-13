"""Preview canvas: shows a frame and lets the user draw/move/resize the crop box."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from video_reframer_gui import theme
from video_reframer_gui.model import EditorModel
from video_reframer.models import CropRegion

_HANDLE_NAMES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
_HANDLE_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor,
    "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor,
    "sw": Qt.CursorShape.SizeBDiagCursor,
    "n": Qt.CursorShape.SizeVerCursor,
    "s": Qt.CursorShape.SizeVerCursor,
    "e": Qt.CursorShape.SizeHorCursor,
    "w": Qt.CursorShape.SizeHorCursor,
}
_HANDLE_RADIUS = 9


def _handle_points(rect: QRectF) -> list[QPointF]:
    cx, cy = rect.center().x(), rect.center().y()
    return [
        rect.topLeft(),
        QPointF(cx, rect.top()),
        rect.topRight(),
        QPointF(rect.right(), cy),
        rect.bottomRight(),
        QPointF(cx, rect.bottom()),
        rect.bottomLeft(),
        QPointF(rect.left(), cy),
    ]


class PreviewCanvas(QWidget):
    resized = Signal()

    def __init__(self, model: EditorModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = model
        self.image: QImage | None = None
        self.output_mode = False
        self.loading = False
        self._drag_action: str | None = None
        self._drag_start: tuple[int, int] | None = None
        self._drag_initial: CropRegion | None = None
        self._drag_now: CropRegion | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        model.settings_changed.connect(self.update)
        model.keyframes_changed.connect(self.update)
        model.jobs_changed.connect(self.update)

    # ------------------------------------------------------------------ state
    def set_image(self, image: QImage | None) -> None:
        self.image = image
        self.update()

    def set_output_mode(self, enabled: bool) -> None:
        self.output_mode = enabled
        self._cancel_drag()
        self.update()

    def set_loading(self, loading: bool) -> None:
        self.loading = loading
        self.update()

    def request_size(self) -> tuple[int, int]:
        """Pixel size to ask FFmpeg for: the widget size at device resolution."""
        ratio = self.devicePixelRatioF()
        width = max(64, min(2560, round(self.width() * ratio)))
        height = max(64, min(1440, round(self.height() * ratio)))
        return width, height

    def _interactive(self) -> bool:
        return (
            self.model.info is not None
            and self.image is not None
            and not self.output_mode
            and not self.loading
        )

    # --------------------------------------------------------------- geometry
    def image_rect(self) -> QRectF:
        if self.image is None or self.image.isNull():
            return QRectF()
        margin = 10
        avail = QRectF(self.rect()).adjusted(margin, margin, -margin, -margin)
        scale = min(
            avail.width() / self.image.width(), avail.height() / self.image.height()
        )
        width, height = self.image.width() * scale, self.image.height() * scale
        return QRectF(
            avail.center().x() - width / 2,
            avail.center().y() - height / 2,
            width,
            height,
        )

    def _to_widget(self, region: CropRegion) -> QRectF:
        info, rect = self.model.info, self.image_rect()
        assert info is not None
        sx, sy = rect.width() / info.width, rect.height() / info.height
        return QRectF(
            rect.left() + region.x * sx,
            rect.top() + region.y * sy,
            region.width * sx,
            region.height * sy,
        )

    def _to_video(
        self, point: QPointF, *, clamp: bool = False
    ) -> tuple[int, int] | None:
        info, rect = self.model.info, self.image_rect()
        if info is None or rect.isEmpty():
            return None
        x = (point.x() - rect.left()) / rect.width() * info.width
        y = (point.y() - rect.top()) / rect.height() * info.height
        if not clamp and not (0 <= x <= info.width and 0 <= y <= info.height):
            return None
        return (
            round(min(max(0, x), info.width)),
            round(min(max(0, y), info.height)),
        )

    # ------------------------------------------------------------------ paint
    def paintEvent(self, _event: object) -> None:
        colors = theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        outer = QPainterPath()
        outer.addRoundedRect(QRectF(self.rect()), 10, 10)
        painter.setClipPath(outer)
        painter.fillRect(self.rect(), QColor(colors["canvas"]))

        if self.image is None:
            painter.setPen(QColor(colors["muted"]))
            font = QFont(self.font())
            font.setPointSizeF(font.pointSizeF() + 1.5)
            painter.setFont(font)
            text = "Loading video..." if self.loading else "Open a video or drop one here"
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)
            return

        target = self.image_rect()
        painter.drawImage(target, self.image)
        if self.loading:
            painter.fillRect(target, QColor(0, 0, 0, 90))
        if self.model.info is None or self.output_mode:
            return
        self._paint_overlay(painter, target, colors)

    def _paint_overlay(
        self, painter: QPainter, target: QRectF, colors: dict[str, str]
    ) -> None:
        model = self.model
        info = model.info
        assert info is not None
        active = self._drag_now or model.active_crop_region()

        if active is not None:
            dim = QPainterPath()
            dim.addRect(target)
            hole = QPainterPath()
            hole.addRect(self._to_widget(active))
            painter.fillPath(dim.subtracted(hole), QColor(0, 0, 0, 120))

        for index, request in enumerate(model.saved_regions):
            try:
                region = model.request_region(request, info)
            except Exception:  # noqa: BLE001 - stale job must not break painting
                continue
            color = QColor(theme.JOB_COLORS[index % len(theme.JOB_COLORS)])
            pen = QPen(color, 1.6)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._to_widget(region))

        if active is None:
            return
        rect = self._to_widget(active)
        accent = QColor(colors["accent"])
        pen = QPen(accent, 2.2)
        if self._drag_now is not None:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)

        self._paint_thirds(painter, rect, accent)
        if model.keyframes:
            self._paint_keyframe_path(painter, rect, colors)
        for point in _handle_points(rect):
            painter.setPen(QPen(QColor("#ffffff"), 1.4))
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(point.x() - 4.5, point.y() - 4.5, 9, 9), 2, 2)
        self._paint_caption(painter, rect, model.region_caption(active), accent, colors)

    @staticmethod
    def _paint_thirds(painter: QPainter, rect: QRectF, accent: QColor) -> None:
        guide = QColor(accent)
        guide.setAlpha(70)
        painter.setPen(QPen(guide, 1))
        for step in (1 / 3, 2 / 3):
            x = rect.left() + rect.width() * step
            y = rect.top() + rect.height() * step
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

    def _paint_keyframe_path(
        self, painter: QPainter, window: QRectF, colors: dict[str, str]
    ) -> None:
        info, rect = self.model.info, self.image_rect()
        assert info is not None
        sx, sy = rect.width() / info.width, rect.height() / info.height
        color = QColor(colors["keyframe"])
        points = [
            QPointF(
                rect.left() + keyframe.x * sx + window.width() / 2,
                rect.top() + keyframe.y * sy + window.height() / 2,
            )
            for keyframe in self.model.keyframes
        ]
        if len(points) >= 2:
            pen = QPen(color, 2)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawPolyline(points)
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(8.5)
        painter.setFont(font)
        for index, point in enumerate(points, start=1):
            painter.setPen(QPen(QColor(colors["canvas"]), 2))
            painter.setBrush(color)
            painter.drawEllipse(point, 5, 5)
            painter.setPen(color)
            painter.drawText(
                QRectF(point.x() - 12, point.y() - 24, 24, 14),
                Qt.AlignmentFlag.AlignCenter,
                str(index),
            )

    def _paint_caption(
        self,
        painter: QPainter,
        rect: QRectF,
        text: str,
        accent: QColor,
        colors: dict[str, str],
    ) -> None:
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(9)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 16
        height = metrics.height() + 6
        x = max(self.image_rect().left(), rect.left())
        y = rect.top() - height - 5
        if y < self.image_rect().top():
            y = rect.top() + 6
            x += 6
        pill = QRectF(x, y, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(pill, height / 2, height / 2)
        painter.setPen(QColor(colors["accent_text"]))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------------ mouse
    def _hit_test(self, point: QPointF, region: CropRegion) -> str:
        rect = self._to_widget(region)
        distances = [
            math.hypot(point.x() - handle.x(), point.y() - handle.y())
            for handle in _handle_points(rect)
        ]
        nearest = min(range(len(distances)), key=distances.__getitem__)
        if distances[nearest] <= _HANDLE_RADIUS:
            return f"resize-{_HANDLE_NAMES[nearest]}"
        if rect.contains(point):
            return "move"
        return "draw"

    def mousePressEvent(self, event: object) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._interactive():
            return
        point = event.position()
        start = self._to_video(point)
        if start is None:
            return
        self._drag_start = start
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._drag_action, self._drag_initial = "draw", None
            return
        region = self.model.active_crop_region()
        self._drag_initial = region
        if region is None:
            self._drag_action = "draw"
            return
        self._drag_action = self._hit_test(point, region)
        if self._drag_action == "draw":
            self._drag_initial = None

    def mouseMoveEvent(self, event: object) -> None:
        if self._drag_action is None:
            self._update_cursor(event.position())
            return
        point = self._to_video(event.position(), clamp=True)
        if point is None or self._drag_start is None:
            return
        self._drag_now = self.model.region_from_gesture(
            self._drag_action, self._drag_start, point, self._drag_initial
        )
        self.update()

    def mouseReleaseEvent(self, event: object) -> None:
        if self._drag_action is None:
            return
        point = self._to_video(event.position(), clamp=True)
        region = None
        if point is not None and self._drag_start is not None:
            region = self.model.region_from_gesture(
                self._drag_action, self._drag_start, point, self._drag_initial
            )
        self._cancel_drag()
        if region is not None:
            self.model.commit_box_edit(region)
        self._update_cursor(event.position())

    def leaveEvent(self, _event: object) -> None:
        self.unsetCursor()

    def _cancel_drag(self) -> None:
        self._drag_action = self._drag_start = self._drag_initial = None
        self._drag_now = None
        self.update()

    def _update_cursor(self, point: QPointF) -> None:
        if not self._interactive():
            self.unsetCursor()
            return
        region = self.model.active_crop_region()
        if region is None:
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        action = self._hit_test(point, region)
        if action == "move":
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        elif action == "draw":
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(_HANDLE_CURSORS[action.removeprefix("resize-")])

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)
        self.resized.emit()
