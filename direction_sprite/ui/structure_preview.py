"""Shows a prop at its in-game size next to a tile grid and a character."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QWidget

from direction_sprite.npc import npc_content_dest, npc_shared_scale

CHARACTER_TILES = 2.0
CHARACTER_GAP = 0.6
MARGIN_TILES = 0.4


class StructurePreview(QWidget):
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
        foot_w, foot_h = self._footprint
        pic_w, pic_h = self._picture
        object_w = max(foot_w, pic_w)
        scene_w = object_w + CHARACTER_GAP + 1.0 + MARGIN_TILES * 2
        scene_h = max(foot_h, pic_h, CHARACTER_TILES) + MARGIN_TILES * 2 + 0.4
        tile = min(self.width() / scene_w, self.height() / scene_h)
        if tile <= 2:
            painter.end()
            return
        origin_x = (self.width() - scene_w * tile) / 2 + MARGIN_TILES * tile
        ground_y = (self.height() + scene_h * tile) / 2 - (MARGIN_TILES + 0.4) * tile
        center_x = origin_x + object_w / 2 * tile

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
                    ground_y - (foot_h - row) * tile,
                    tile,
                    tile,
                ))
        painter.setPen(QPen(QColor("#f2c14e"), 2))
        painter.drawLine(QPointF(foot_left, ground_y), QPointF(foot_left + foot_w * tile, ground_y))

        picture_rect = QRectF(center_x - pic_w / 2 * tile, ground_y - pic_h * tile, pic_w * tile, pic_h * tile)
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
        painter.drawText(
            QRectF(8, self.height() - 22, self.width() - 16, 18),
            Qt.AlignmentFlag.AlignLeft,
            f"그림 {pic_w:g}×{pic_h:g}칸 · 바닥 {foot_w}×{foot_h}칸 · 옆은 캐릭터(2칸 높이)",
        )
        painter.end()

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
