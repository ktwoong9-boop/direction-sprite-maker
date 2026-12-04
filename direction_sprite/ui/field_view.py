"""Scroll the field under a character and play the walk cycle from the feet."""

from __future__ import annotations

import time

from PIL import Image
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

from direction_sprite.motion import WALK_PHASES, facing_code, input_axes, move_vector
from direction_sprite.walk import FOOT_PAD, match_all
from direction_sprite.worldmap import GameMap

DISPLAY_HEIGHT = 128
# One full 4-frame cycle covers about half a sprite height, so the feet stay near the ground speed.
CYCLE_LENGTH_RATIO = 0.55


class FieldView(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 360)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._idle: dict[str, QPixmap] = {}
        self._walk: dict[str, list[QPixmap]] = {}
        self._action_frames: dict[str, list[QPixmap]] = {}
        self._action_labels: dict[str, str] = {}
        self._labels: dict[str, str] = {}
        self._count = 8
        self._cell = (1, 1)
        self._body_height = 1
        self._map: GameMap | None = None
        self._map_pixmaps: list[list[QPixmap]] = []
        self._prop_pixmaps: list[list[QPixmap]] = []
        self._prop_time = 0.0
        self._display_height = float(DISPLAY_HEIGHT)
        self._held: set[str] = set()
        self._position = QPointF(0, 0)
        self._travel = 0.0
        self._facing = "S"
        self._emote: str | None = None
        self._emote_time = 0.0
        self._moving = False
        self._speed = 110.0
        self._last = time.perf_counter()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_speed(self, speed: int) -> None:
        self._speed = float(speed)

    def set_clips(
        self,
        idle: dict[str, Image.Image],
        walk: dict[str, list[Image.Image]],
        labels: dict[str, str],
        count: int,
        actions: dict[str, list[Image.Image]] | None = None,
        action_labels: dict[str, str] | None = None,
    ) -> None:
        self._labels = labels
        self._action_labels = action_labels or {}
        self._count = count
        self._emote = None
        self._emote_time = 0.0
        pixmaps = _pixmaps(idle, walk, actions or {})
        self._idle, self._walk, self._action_frames, self._cell, self._body_height = pixmaps
        if self._facing not in self._idle and self._idle:
            self._facing = "S" if "S" in self._idle else next(iter(self._idle))
        self.update()

    def set_map(self, game_map: GameMap | None) -> None:
        self._map = game_map
        if game_map is None:
            self._map_pixmaps = []
            self._prop_pixmaps = []
            self._display_height = float(DISPLAY_HEIGHT)
        else:
            self._map_pixmaps = [[_to_pixmap(tile) for tile in terrain.tiles] for terrain in game_map.terrains]
            self._prop_pixmaps = [[_to_pixmap(frame) for frame in prop.frames] for prop in game_map.props]
            self._display_height = float(game_map.tile_size * 2)
            spawn_x, spawn_y = game_map.spawn_pixel()
            self._position = QPointF(spawn_x, spawn_y)
            self._travel = 0.0
            self._emote = None
        self.update()

    def toggle_action(self, action_id: str) -> None:
        if action_id not in self._action_frames:
            return
        if self._emote == action_id:
            self._emote = None
            self._emote_time = 0.0
        else:
            self._emote = action_id
            self._emote_time = 0.0
            self._facing = "S"
        self.update()

    def available_actions(self) -> set[str]:
        return set(self._action_frames)

    def press_key(self, key: int) -> None:
        self._held.add(key)

    def release_key(self, key: int) -> None:
        self._held.discard(key)

    def showEvent(self, event) -> None:  # noqa: N802
        self._last = time.perf_counter()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._held.clear()
        self._moving = False
        self._emote = None
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.setFocus()
        super().mousePressEvent(event)

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        dx, dy = input_axes(_held_names(self._held))
        vx, vy = move_vector(dx, dy)
        moving = vx != 0 or vy != 0
        self._moving = moving
        if moving:
            self._emote = None
            facing = facing_code(vx, vy, self._count)
            if facing:
                self._facing = facing
            self._move(vx * self._speed * dt, vy * self._speed * dt)
            self._travel += self._speed * dt
        elif self._emote:
            self._emote_time += dt
        self._prop_time += dt
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._cell[1] > 160)
        self._paint_world(painter)
        if self._map is not None:
            self._paint_sorted(painter)
        else:
            self._paint_character(painter)
        sprite, phase = self._current_sprite()
        if sprite is None and self._map is None:
            painter.setPen(QColor("#d4d4d4"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "시트를 만들면 여기서 걸어 볼 수 있습니다")
            painter.end()
            return
        if self._emote and self._emote in self._action_frames:
            action = f"{self._action_labels.get(self._emote, self._emote)} {phase + 1}/{WALK_PHASES}"
            label = "정면"
        elif self._moving and self._facing in self._walk:
            action = f"걷기 {phase + 1}/{WALK_PHASES}"
            label = self._labels.get(self._facing, self._facing)
        elif self._moving:
            action = "이동"
            label = self._labels.get(self._facing, self._facing)
        else:
            action = "정지"
            label = self._labels.get(self._facing, self._facing)
        painter.setPen(QColor("#f2f2f2"))
        painter.drawText(12, self.height() - 16, f"{label} · {action}   WASD 이동 · 1~4 행동")
        painter.end()

    def _paint_character(self, painter: QPainter) -> None:
        sprite, _phase = self._current_sprite()
        center = QPointF(self.width() / 2, self.height() / 2)
        if sprite is None:
            if self._map is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#f2c14e"))
                painter.drawEllipse(center, 8, 5)
            return
        scale = self._display_height / max(1, self._body_height)
        draw_w = sprite.width() * scale
        draw_h = sprite.height() * scale
        foot_pad = FOOT_PAD * scale
        left = center.x() - draw_w / 2
        top = center.y() - (draw_h - foot_pad)
        body_span = self._body_height * scale
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 80))
        painter.drawEllipse(QPointF(center.x(), center.y()), body_span * 0.22, max(3.0, body_span * 0.045))
        painter.drawPixmap(
            QRectF(left, top, draw_w, draw_h),
            sprite,
            QRectF(0, 0, sprite.width(), sprite.height()),
        )

    def _paint_sorted(self, painter: QPainter) -> None:
        game_map = self._map
        if game_map is None:
            return
        size = game_map.tile_size
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        actors: list[tuple[float, int, object]] = [(self._position.y(), 1, None)]
        for placed in game_map.placements:
            actors.append(((placed.y + 1) * size, 0, placed))
        actors.sort(key=lambda item: (item[0], item[1]))
        for _feet, kind, placed in actors:
            if kind == 1 or placed is None:
                self._paint_character(painter)
                continue
            prop_index = placed.prop_id - 1
            if prop_index < 0 or prop_index >= len(game_map.props):
                continue
            prop = game_map.props[prop_index]
            frames = self._prop_pixmaps[prop_index] if prop_index < len(self._prop_pixmaps) else []
            if not frames:
                continue
            frame = frames[int(self._prop_time * prop.fps) % len(frames)]
            cells = game_map.footprint_cells(placed.x, placed.y, prop.width_tiles, prop.height_tiles)
            left, top = cells[0]
            painter.drawPixmap(
                QRectF(
                    origin_x + left * size,
                    origin_y + top * size,
                    prop.width_tiles * size,
                    prop.height_tiles * size,
                ),
                frame,
                QRectF(0, 0, frame.width(), frame.height()),
            )

    def _current_sprite(self) -> tuple[QPixmap | None, int]:
        if self._emote and self._emote in self._action_frames and not self._moving:
            frames = self._action_frames[self._emote]
            phase = int(self._emote_time * 8) % len(frames)
            return frames[phase], phase
        if self._moving and self._facing in self._walk:
            cycle = max(24.0, self._display_height * CYCLE_LENGTH_RATIO)
            phase = int(self._travel / cycle * WALK_PHASES) % WALK_PHASES
            return self._walk[self._facing][phase], phase
        idle = self._idle.get(self._facing)
        return idle, 0

    def _move(self, dx: float, dy: float) -> None:
        if self._map is None:
            self._position += QPointF(dx, dy)
            return
        next_x = self._position.x() + dx
        next_y = self._position.y() + dy
        if self._map.can_stand(next_x, next_y):
            self._position = QPointF(next_x, next_y)
        elif self._map.can_stand(next_x, self._position.y()):
            self._position.setX(next_x)
        elif self._map.can_stand(self._position.x(), next_y):
            self._position.setY(next_y)

    def _paint_world(self, painter: QPainter) -> None:
        if self._map is None or not self._map_pixmaps:
            self._paint_tiles(painter)
            return
        painter.fillRect(self.rect(), QColor("#1b1b1e"))
        game_map = self._map
        size = game_map.tile_size
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        first_col = max(0, int((0 - origin_x) // size) - 1)
        first_row = max(0, int((0 - origin_y) // size) - 1)
        last_col = min(game_map.width - 1, int((self.width() - origin_x) // size) + 1)
        last_row = min(game_map.height - 1, int((self.height() - origin_y) // size) + 1)
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                for terrain_index, tile in game_map.cell_layers(col, row):
                    if terrain_index < 0 or terrain_index >= len(self._map_pixmaps):
                        continue
                    frames = self._map_pixmaps[terrain_index]
                    if not 0 <= tile < len(frames):
                        continue
                    pixmap = frames[tile]
                    painter.drawPixmap(
                        QRectF(origin_x + col * size, origin_y + row * size, size, size),
                        pixmap,
                        QRectF(0, 0, pixmap.width(), pixmap.height()),
                    )

    def _paint_tiles(self, painter: QPainter) -> None:
        tile = 48
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        first_col = int((0 - origin_x) // tile) - 1
        first_row = int((0 - origin_y) // tile) - 1
        last_col = int((self.width() - origin_x) // tile) + 1
        last_row = int((self.height() - origin_y) // tile) + 1
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                color = QColor("#2d4a34") if (col + row) % 2 == 0 else QColor("#26412e")
                painter.fillRect(
                    int(origin_x + col * tile),
                    int(origin_y + row * tile),
                    tile,
                    tile,
                    color,
                )


def _held_names(held: set[int]) -> set[str]:
    names: set[str] = set()
    if Qt.Key.Key_W in held or Qt.Key.Key_Up in held:
        names.add("up")
    if Qt.Key.Key_S in held or Qt.Key.Key_Down in held:
        names.add("down")
    if Qt.Key.Key_A in held or Qt.Key.Key_Left in held:
        names.add("left")
    if Qt.Key.Key_D in held or Qt.Key.Key_Right in held:
        names.add("right")
    return names


def _pixmaps(
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
    actions: dict[str, list[Image.Image]],
) -> tuple[dict[str, QPixmap], dict[str, list[QPixmap]], dict[str, list[QPixmap]], tuple[int, int], int]:
    matched_idle, matched_walk, matched_actions, cell, body_height = match_all(idle, walk, actions)
    if not matched_idle and not matched_walk and not matched_actions:
        return {}, {}, {}, (1, 1), 1
    idle_out = {code: _to_pixmap(image) for code, image in matched_idle.items()}
    walk_out = {
        code: [_to_pixmap(frame) for frame in frames]
        for code, frames in matched_walk.items()
    }
    action_out = {
        action_id: [_to_pixmap(frame) for frame in frames]
        for action_id, frames in matched_actions.items()
    }
    return idle_out, walk_out, action_out, cell, body_height


def _to_pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())
