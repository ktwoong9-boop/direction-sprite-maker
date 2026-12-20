"""Shows a prop at its in-game size next to a tile grid and a character."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QWidget

from direction_sprite.npc import npc_content_dest, npc_shared_scale

CHARACTER_TILES = 2.0
CHARACTER_GAP = 0.6
MARGIN_TILES = 0.4
LINE_HIT = 10.0
OFFSET_LIMIT = 16.0


class StructurePreview(QWidget):
    offset_changed = pyqtSignal(float, float)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(320, 320)
        self._frame: QPixmap | None = None
        self._footprint = (1, 1)
        self._mask: list[bool] = [True]
        self._picture = (1.0, 1.0)
        self._contain_content = False
        self._content_sizes: list[tuple[float, float]] = []
        self._message = "구조물을 만들면 여기 재생됩니다"
        self._interactive = False
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._drag: str | None = None
        self._drag_origin = QPointF()
        self._drag_offset = (0.0, 0.0)
        self._line_drag = 0.0
        self._frozen: dict[str, float] | None = None

    def set_interactive(self, enabled: bool) -> None:
        """Structure tab only. NPC size compare stays a still preview."""
        self._interactive = bool(enabled)
        self.setMouseTracking(self._interactive)
        if not self._interactive:
            self._drag = None
            self._line_drag = 0.0
            self._frozen = None
            self.unsetCursor()

    def set_offset(self, offset_x: float, offset_y: float) -> None:
        self._offset_x = _clamp_offset(offset_x)
        self._offset_y = _clamp_offset(offset_y)
        self.update()

    def offset(self) -> tuple[float, float]:
        return self._offset_x, self._offset_y

    def set_scene(
        self,
        footprint: tuple[int, int],
        mask: list[bool],
        picture: tuple[float, float],
    ) -> None:
        self._footprint = (max(1, footprint[0]), max(1, footprint[1]))
        self._mask = list(mask)
        self._picture = (max(0.05, picture[0]), max(0.05, picture[1]))
        self.update()

    def set_frame(self, frame: QPixmap | None) -> None:
        self._frame = frame
        self.update()

    def set_contain_content(self, enabled: bool) -> None:
        """When True, fit opaque pixels inside the picture box (no side clipping)."""
        self._contain_content = bool(enabled)
        self.update()

    def set_content_sizes(self, sizes: list[tuple[float, float]] | None) -> None:
        """Opaque sizes of all idle/walk frames for a shared uniform draw scale."""
        self._content_sizes = [(float(w), float(h)) for w, h in (sizes or []) if w > 0 and h > 0]
        self.update()

    def set_message(self, message: str) -> None:
        self._message = message
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#1b1b1e"))
        metrics = self._metrics()
        if metrics is None:
            painter.end()
            return
        tile = metrics["tile"]
        ground_y = metrics["ground_y"]
        origin_x = metrics["origin_x"]
        center_x = metrics["center_x"]
        object_w = metrics["object_w"]
        foot_w, foot_h = self._footprint
        pic_w, pic_h = self._picture
        line_shift = self._line_drag if self._drag == "line" else 0.0
        foot_ground = ground_y + line_shift
        foot_left = center_x - foot_w / 2 * tile

        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        x = foot_left - math.ceil(foot_left / tile) * tile
        while x <= self.width():
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            x += tile
        y = ground_y + math.ceil((self.height() - ground_y) / tile) * tile
        while y >= 0:
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
            y -= tile

        painter.setPen(Qt.PenStyle.NoPen)
        for row in range(foot_h):
            for col in range(foot_w):
                index = row * foot_w + col
                blocked = index < len(self._mask) and self._mask[index]
                painter.setBrush(QColor(200, 70, 70, 90) if blocked else QColor(80, 170, 110, 70))
                painter.drawRect(QRectF(
                    foot_left + col * tile,
                    foot_ground - (foot_h - row) * tile,
                    tile,
                    tile,
                ))
        painter.setPen(QPen(QColor("#f2c14e"), 2))
        painter.drawLine(QPointF(foot_left, foot_ground), QPointF(foot_left + foot_w * tile, foot_ground))

        picture_rect = self._picture_rect(metrics)
        if self._frame is not None and not self._frame.isNull():
            dest, source = self._frame_dest(picture_rect)
            painter.drawPixmap(dest, self._frame, source)
        else:
            painter.setPen(QColor("#9a9a9a"))
            painter.drawText(self.rect().adjusted(8, 8, -8, -8), Qt.AlignmentFlag.AlignTop, self._message)
        painter.setPen(QPen(QColor(242, 193, 78, 150), 1, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(picture_rect)

        self._paint_character(painter, origin_x + (object_w + CHARACTER_GAP) * tile, ground_y, tile)
        painter.setPen(QColor("#d4d4d4"))
        caption = f"그림 {pic_w:g}×{pic_h:g}칸 · 바닥 {foot_w}×{foot_h}칸 · 옆은 캐릭터(2칸 높이)"
        if self._interactive and self._frame is not None and not self._frame.isNull():
            caption += " · 노란 선이나 그림을 끌어 위치를 맞춥니다"
        painter.drawText(
            QRectF(8, self.height() - 22, self.width() - 16, 18),
            Qt.AlignmentFlag.AlignLeft,
            caption,
        )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if not self._can_drag() or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        metrics = self._metrics()
        if metrics is None:
            super().mousePressEvent(event)
            return
        pos = event.position()
        hit = self._hit(pos, metrics)
        if hit is None:
            super().mousePressEvent(event)
            return
        self._drag = hit
        self._drag_origin = QPointF(pos)
        self._drag_offset = (self._offset_x, self._offset_y)
        self._line_drag = 0.0
        self._frozen = metrics
        self.setCursor(
            Qt.CursorShape.SizeVerCursor if hit == "line" else Qt.CursorShape.ClosedHandCursor
        )
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        metrics = self._frozen or self._metrics()
        if self._drag and metrics is not None:
            tile = metrics["tile"]
            delta = event.position() - self._drag_origin
            if self._drag == "line":
                self._line_drag = float(delta.y())
                self.update()
            else:
                self._offset_x = _clamp_offset(self._drag_offset[0] + float(delta.x()) / tile)
                self._offset_y = _clamp_offset(self._drag_offset[1] + float(delta.y()) / tile)
                self.update()
                self.offset_changed.emit(self._offset_x, self._offset_y)
            event.accept()
            return
        if self._interactive and metrics is not None:
            hit = self._hit(event.position(), metrics)
            if hit == "line":
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif hit == "picture":
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag and event.button() == Qt.MouseButton.LeftButton:
            if self._drag == "line":
                metrics = self._frozen or self._metrics()
                if metrics is not None and metrics["tile"] > 0:
                    self._offset_y = _clamp_offset(self._drag_offset[1] - self._line_drag / metrics["tile"])
                    self.offset_changed.emit(self._offset_x, self._offset_y)
            self._drag = None
            self._line_drag = 0.0
            self._frozen = None
            self.unsetCursor()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._drag is None:
            self.unsetCursor()
        super().leaveEvent(event)

    def _can_drag(self) -> bool:
        return (
            self._interactive
            and self._frame is not None
            and not self._frame.isNull()
        )

    def _metrics(self) -> dict[str, float] | None:
        if self._frozen is not None:
            return self._frozen
        foot_w, foot_h = self._footprint
        pic_w, pic_h = self._picture
        object_w = max(foot_w, pic_w)
        scene_w = object_w + CHARACTER_GAP + 1.0 + MARGIN_TILES * 2
        scene_h = max(foot_h, pic_h, CHARACTER_TILES) + MARGIN_TILES * 2 + 0.4
        tile = min(self.width() / scene_w, self.height() / scene_h)
        if tile <= 2:
            return None
        origin_x = (self.width() - scene_w * tile) / 2 + MARGIN_TILES * tile
        ground_y = (self.height() + scene_h * tile) / 2 - (MARGIN_TILES + 0.4) * tile
        center_x = origin_x + object_w / 2 * tile
        return {
            "tile": tile,
            "origin_x": origin_x,
            "ground_y": ground_y,
            "center_x": center_x,
            "object_w": object_w,
            "pic_w": pic_w,
            "pic_h": pic_h,
            "foot_w": float(foot_w),
        }

    def _picture_rect(self, metrics: dict[str, float]) -> QRectF:
        tile = metrics["tile"]
        pic_w = metrics["pic_w"]
        pic_h = metrics["pic_h"]
        return QRectF(
            metrics["center_x"] - pic_w / 2 * tile + self._offset_x * tile,
            metrics["ground_y"] - pic_h * tile + self._offset_y * tile,
            pic_w * tile,
            pic_h * tile,
        )

    def _hit(self, pos: QPointF, metrics: dict[str, float]) -> str | None:
        tile = metrics["tile"]
        foot_w = metrics["foot_w"]
        foot_left = metrics["center_x"] - foot_w / 2 * tile
        foot_right = foot_left + foot_w * tile
        line_y = metrics["ground_y"] + (self._line_drag if self._drag == "line" else 0.0)
        if foot_left - 12 <= pos.x() <= foot_right + 12 and abs(pos.y() - line_y) <= LINE_HIT:
            return "line"
        picture = self._picture_rect(metrics)
        if picture.adjusted(-2, -2, 2, 2).contains(pos):
            return "picture"
        return None

    def _frame_dest(self, picture_rect: QRectF) -> tuple[QRectF, QRectF]:
        frame = self._frame
        if frame is None or frame.isNull():
            return picture_rect, QRectF()
        full = QRectF(frame.rect())
        if not self._contain_content:
            return picture_rect, full
        content = _opaque_bounds(frame)
        if content is None or content.width() <= 0 or content.height() <= 0:
            return picture_rect, full
        shared = (
            npc_shared_scale(picture_rect.width(), picture_rect.height(), self._content_sizes)
            if self._content_sizes
            else None
        )
        left, top, out_w, out_h = npc_content_dest(
            picture_rect.center().x(),
            picture_rect.bottom(),
            picture_rect.width(),
            picture_rect.height(),
            float(content.width()),
            float(content.height()),
            feet_ratio=1.0,
            scale=shared,
        )
        return QRectF(left, top, out_w, out_h), content

    def _paint_character(self, painter: QPainter, left: float, ground_y: float, tile: float) -> None:
        height = CHARACTER_TILES * tile
        width = 0.7 * tile
        head = 0.5 * tile
        color = QColor(160, 190, 255, 150)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 70))
        painter.drawEllipse(QPointF(left + width / 2, ground_y), width * 0.55, tile * 0.08)
        painter.setBrush(color)
        painter.drawEllipse(QRectF(left + (width - head) / 2, ground_y - height, head, head))
        painter.drawRoundedRect(
            QRectF(left, ground_y - height + head * 1.05, width, height - head * 1.05),
            width * 0.3,
            width * 0.3,
        )


def _clamp_offset(value: float) -> float:
    return max(-OFFSET_LIMIT, min(OFFSET_LIMIT, float(value)))


def _opaque_bounds(pixmap: QPixmap, *, alpha: int = 16) -> QRectF | None:
    if pixmap.isNull() or pixmap.width() <= 0 or pixmap.height() <= 0:
        return None
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    width = image.width()
    height = image.height()
    min_x, min_y = width, height
    max_x, max_y = -1, -1
    for y in range(height):
        row_hit = False
        for x in range(width):
            if image.pixelColor(x, y).alpha() < alpha:
                continue
            row_hit = True
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
        if not row_hit:
            continue
        if y < min_y:
            min_y = y
        max_y = y
    if max_x < min_x or max_y < min_y:
        return None
    return QRectF(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)
