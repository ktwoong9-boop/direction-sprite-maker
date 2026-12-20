"""Paint a walkable RPG map with one or more 16-tile ground brushes."""

from __future__ import annotations

import json

from PIL import Image
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap, QWheelEvent
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.npc import npc_content_dest, npc_shared_scale
from direction_sprite.npc_library import list_saved_npcs, load_saved_npc
from direction_sprite.structure_library import (
    list_saved_structures,
    load_saved_structure,
    update_saved_mask,
)
from direction_sprite.ui.footprint_grid import FootprintGrid
from direction_sprite.tileset_library import list_saved_tilesets, load_saved_tileset
from direction_sprite.weather import DARK_RADIUS_TILES, EFFECT_CHOICES, normalize_effect, paint_weather
from direction_sprite.worldmap import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    GameMap,
    delete_map,
    list_maps,
    load_map,
    map_exists,
    save_map,
)
from direction_sprite.world_library import (
    detach_map_from_worlds,
    restore_world_snapshots,
    snapshot_worlds,
    worlds_using_map,
)

BRUSHES = (
    ("floor", "바닥 칠하기"),
    ("erase", "바닥 지우기"),
    ("prop", "구조물 놓기"),
    ("prop_move", "구조물 이동"),
    ("prop_erase", "구조물 지우기"),
    ("npc", "NPC 놓기"),
    ("npc_erase", "NPC 지우기"),
    ("walk", "걸을 수 있음"),
    ("block", "막힘"),
    ("start", "시작 위치"),
)
FLOOR_BRUSHES = {"floor", "erase"}
PROP_BRUSHES = {"prop", "prop_move", "prop_erase"}
NPC_BRUSHES = {"npc", "npc_erase"}
VIEW_ZOOM_MIN = 0.25
VIEW_ZOOM_MAX = 4.0
VIEW_ZOOM_DEFAULT = 1.0
SIDE_PANEL_WIDTH = 360
PALETTE_COLUMNS = 3


class MapCanvas(QWidget):
    changed = pyqtSignal()
    zoom_requested = pyqtSignal(QPoint, int)
    pan_requested = pyqtSignal(QPoint)

    def __init__(self) -> None:
        super().__init__()
        self._map: GameMap | None = None
        self._zoom = VIEW_ZOOM_DEFAULT
        self._pan_from: QPoint | None = None
        self._pixmaps: list[list[QPixmap]] = []
        self._prop_pixmaps: list[list[QPixmap]] = []
        self._npc_pixmaps: list[QPixmap | None] = []
        self._npc_content_bounds: list[QRectF | None] = []
        self._npc_content_sizes: list[list[tuple[float, float]]] = []
        self._brush = "floor"
        self._terrain_id = 1
        self._prop_id = 0
        self._npc_id = 0
        self._show_collision = True
        self._last: QPoint | None = None
        self._hover: tuple[int, int] | None = None
        self._carry: int | None = None
        self._carry_anchor: tuple[int, int] | None = None
        self._carry_valid = False
        self._clock = 0.0
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._anim = QTimer(self)
        self._anim.setInterval(50)
        self._anim.timeout.connect(self._advance)

    def set_map(self, game_map: GameMap) -> None:
        self._map = game_map
        self._pixmaps = [[_pixmap(tile) for tile in terrain.tiles] for terrain in game_map.terrains]
        self._prop_pixmaps = [[_pixmap(frame) for frame in prop.frames] for prop in game_map.props]
        if self._terrain_id > len(game_map.terrains):
            self._terrain_id = max(1, len(game_map.terrains))
        if self._prop_id > len(game_map.props):
            self._prop_id = len(game_map.props)
        self._npc_pixmaps = []
        self._npc_content_bounds = []
        self._npc_content_sizes = []
        for npc in game_map.npc_defs:
            pixmap, content, sizes = _npc_pixmap_with_bounds(npc)
            self._npc_pixmaps.append(pixmap)
            self._npc_content_bounds.append(content)
            self._npc_content_sizes.append(sizes)
        if self._npc_id > len(game_map.npc_defs):
            self._npc_id = len(game_map.npc_defs)
        self._resize()
        self.update()

    def set_terrain(self, terrain_id: int) -> None:
        self._terrain_id = terrain_id

    def set_prop(self, prop_id: int) -> None:
        self._prop_id = prop_id

    def set_npc(self, npc_id: int) -> None:
        self._npc_id = npc_id

    def set_brush(self, brush: str) -> None:
        self._brush = brush
        self.update()

    def set_show_collision(self, visible: bool) -> None:
        self._show_collision = visible
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        self._anim.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()
        super().hideEvent(event)

    def _advance(self) -> None:
        self._clock += 0.05
        game_map = self._map
        if game_map is None:
            return
        if normalize_effect(game_map.effect) or any(len(prop.frames) > 1 for prop in game_map.props):
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1b1b1e"))
        game_map = self._map
        if game_map is None:
            painter.setPen(QColor("#d4d4d4"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "저장된 타일셋이나 구조물을 불러온 뒤 배치하세요")
            painter.end()
            return
        size = self.view_size()
        exposed = event.rect()
        first_x = max(0, exposed.left() // size)
        first_y = max(0, exposed.top() // size)
        last_x = min(game_map.width - 1, exposed.right() // size)
        last_y = min(game_map.height - 1, exposed.bottom() // size)
        for y in range(first_y, last_y + 1):
            for x in range(first_x, last_x + 1):
                for terrain_index, tile in game_map.cell_layers(x, y):
                    if terrain_index < 0 or terrain_index >= len(self._pixmaps):
                        continue
                    frames = self._pixmaps[terrain_index]
                    if not 0 <= tile < len(frames):
                        continue
                    painter.drawPixmap(QRect(x * size, y * size, size, size), frames[tile])
                if self._show_collision and game_map.collision[y * game_map.width + x]:
                    painter.fillRect(x * size, y * size, size, size, QColor(180, 40, 40, 70))
        self._paint_props(painter, game_map, size)
        self._paint_prop_target(painter, game_map, size)
        self._paint_npcs(painter, game_map, size)
        painter.setPen(QColor(255, 255, 255, 40))
        for x in range(first_x, last_x + 2):
            painter.drawLine(x * size, first_y * size, x * size, (last_y + 1) * size)
        for y in range(first_y, last_y + 2):
            painter.drawLine(first_x * size, y * size, (last_x + 1) * size, y * size)
        visible = self.visibleRegion().boundingRect()
        if visible.isEmpty():
            visible = self.rect()
        paint_weather(
            painter,
            game_map.effect,
            QRectF(event.rect()),
            self._clock,
            QPointF(visible.center()),
            float(size) * DARK_RADIUS_TILES,
        )
        painter.setBrush(QColor("#f2c14e"))
        painter.setPen(Qt.PenStyle.NoPen)
        marker = max(6, size // 5)
        painter.drawEllipse(
            game_map.start_x * size + size // 2 - marker // 2,
            game_map.start_y * size + size // 2 - marker // 2,
            marker,
            marker,
        )
        painter.end()

    def _paint_props(self, painter: QPainter, game_map: GameMap, size: int) -> None:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        ordered = sorted(game_map.placements, key=lambda placed: (placed.y, placed.x))
        for placed in ordered:
            prop_index = placed.prop_id - 1
            if prop_index < 0 or prop_index >= len(game_map.props):
                continue
            prop = game_map.props[prop_index]
            frames = self._prop_pixmaps[prop_index] if prop_index < len(self._prop_pixmaps) else []
            if not frames:
                continue
            anchor_x, anchor_y = placed.x, placed.y
            carried = (
                self._carry is not None
                and self._carry < len(game_map.placements)
                and placed is game_map.placements[self._carry]
            )
            if carried and self._carry_anchor is not None:
                anchor_x, anchor_y = self._carry_anchor
            frame_index = int(self._clock * prop.fps) % len(frames)
            cells = game_map.footprint_cells(anchor_x, anchor_y, prop.width_tiles, prop.height_tiles)
            if not cells:
                continue
            left, top = cells[0]
            if carried and not self._carry_valid:
                painter.setOpacity(0.45)
            frame = frames[frame_index]
            painter.drawPixmap(_picture_target(game_map, anchor_x, anchor_y, prop, size), frame, QRectF(frame.rect()))
            painter.setOpacity(1)
            if carried:
                color = QColor("#8fd18f") if self._carry_valid else QColor("#e06a6a")
                painter.setPen(QPen(color, 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(left * size, top * size, prop.width_tiles * size, prop.height_tiles * size)
            if self._show_collision:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(70, 130, 255, 80))
                mask = prop.mask()
                for index, (cell_x, cell_y) in enumerate(cells):
                    if index < len(mask) and mask[index]:
                        painter.drawRect(cell_x * size, cell_y * size, size, size)

    def _paint_prop_target(self, painter: QPainter, game_map: GameMap, size: int) -> None:
        if self._carry is not None or self._hover is None or self._brush not in {"prop_move", "prop_erase"}:
            return
        instance = game_map.prop_instance_at(*self._hover)
        if instance < 0:
            return
        placed = game_map.placements[instance]
        prop = game_map._prop(placed.prop_id)
        if prop is None:
            return
        cells = game_map.footprint_cells(placed.x, placed.y, prop.width_tiles, prop.height_tiles)
        if not cells:
            return
        left, top = cells[0]
        color = QColor("#e06a6a") if self._brush == "prop_erase" else QColor("#8fd18f")
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1, Qt.PenStyle.DashLine))
        painter.drawRect(_picture_target(game_map, placed.x, placed.y, prop, size))
        painter.setPen(QPen(color, 2))
        painter.drawRect(left * size, top * size, prop.width_tiles * size, prop.height_tiles * size)

    def _npc_rect(self, game_map: GameMap, npc, x: int, y: int, size: int) -> QRectF:
        width = max(0.25, float(npc.picture_width)) * size
        height = max(0.25, float(npc.picture_height)) * size
        return QRectF(x * size + (size - width) / 2, (y + 1) * size - height, width, height)

    def _npc_draw_rect(
        self,
        game_map: GameMap,
        npc,
        x: int,
        y: int,
        size: int,
        pixmap: QPixmap,
        content: QRectF | None,
        *,
        scale: float | None = None,
    ) -> tuple[QRectF, QRectF]:
        """Destination and source rects: uniform scale inside the picture box."""
        target = self._npc_rect(game_map, npc, x, y, size)
        feet_x = target.center().x()
        feet_y = target.bottom()
        if content is None or content.width() <= 0 or content.height() <= 0:
            left, top, out_w, out_h = npc_content_dest(
                feet_x,
                feet_y,
                target.width(),
                target.height(),
                target.width(),
                target.height(),
                feet_ratio=1.0,
                scale=scale,
            )
            return QRectF(left, top, out_w, out_h), QRectF(pixmap.rect())
        left, top, out_w, out_h = npc_content_dest(
            feet_x,
            feet_y,
            target.width(),
            target.height(),
            float(content.width()),
            float(content.height()),
            feet_ratio=1.0,
            scale=scale,
        )
        return QRectF(left, top, out_w, out_h), content

    def _paint_npcs(self, painter: QPainter, game_map: GameMap, size: int) -> None:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        ordered = sorted(game_map.npc_placements, key=lambda placed: (placed.y, placed.x))
        for placed in ordered:
            npc = game_map._npc(placed.npc_id)
            index = placed.npc_id - 1
            if npc is None or index >= len(self._npc_pixmaps):
                continue
            pixmap = self._npc_pixmaps[index]
            if pixmap is None:
                continue
            content = self._npc_content_bounds[index] if index < len(self._npc_content_bounds) else None
            sizes = self._npc_content_sizes[index] if index < len(self._npc_content_sizes) else []
            target = self._npc_rect(game_map, npc, placed.x, placed.y, size)
            shared = npc_shared_scale(target.width(), target.height(), sizes) if sizes else None
            dest, source = self._npc_draw_rect(
                game_map, npc, placed.x, placed.y, size, pixmap, content, scale=shared
            )
            painter.drawPixmap(dest, pixmap, source)
        if self._brush == "npc_erase" and self._hover is not None:
            hover_x, hover_y = self._hover
            instance = game_map.npc_instance_at(hover_x, hover_y)
            if instance >= 0:
                placed = game_map.npc_placements[instance]
                npc = game_map._npc(placed.npc_id)
                if npc is not None:
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(QColor("#e06a6a"), 1, Qt.PenStyle.DashLine))
                    painter.drawRect(self._npc_rect(game_map, npc, placed.x, placed.y, size))
                    painter.setPen(QPen(QColor("#e06a6a"), 2))
                    painter.drawRect(placed.x * size, placed.y * size, size, size)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.setFocus()
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = event.globalPosition().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.RightButton and self._brush in NPC_BRUSHES:
            self._delete_npc_at(point)
        elif event.button() == Qt.MouseButton.RightButton and self._brush in PROP_BRUSHES:
            self._delete_at(point)
        elif event.button() == Qt.MouseButton.LeftButton and self._brush == "prop_move":
            self._begin_carry(point)
        elif event.button() == Qt.MouseButton.LeftButton:
            self._last = None
            self._apply(point)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pan_from is not None:
            now = event.globalPosition().toPoint()
            self.pan_requested.emit(now - self._pan_from)
            self._pan_from = now
            return
        self._hover = self._cell_at(event.position().toPoint())
        if self._carry is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._preview_carry(self._hover)
        elif event.buttons() & Qt.MouseButton.LeftButton and self._brush not in PROP_BRUSHES | NPC_BRUSHES:
            self._apply(event.position().toPoint())
        else:
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = None
            self.unsetCursor()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._carry is not None:
            self._finish_carry()
        self._last = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace}:
            if self._brush in PROP_BRUSHES and self._hover is not None:
                self._delete_at(QPoint(self._hover[0] * self._tile_size(), self._hover[1] * self._tile_size()))
                return
            if self._brush in NPC_BRUSHES and self._hover is not None:
                self._delete_npc_at(QPoint(self._hover[0] * self._tile_size(), self._hover[1] * self._tile_size()))
                return
        super().keyPressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0 or self._map is None:
            super().wheelEvent(event)
            return
        self.zoom_requested.emit(event.position().toPoint(), delta)
        event.accept()

    def view_size(self) -> int:
        base = self._map.tile_size if self._map is not None else 48
        return max(8, int(round(base * self._zoom)))

    def zoom_percent(self) -> int:
        return int(round(self._zoom * 100))

    def step_zoom(self, delta_y: int) -> tuple[int, int]:
        old = self.view_size()
        if delta_y == 0:
            return old, old
        return self.set_zoom(self._zoom * (1.25 ** (delta_y / 120.0)))

    def set_zoom(self, zoom: float) -> tuple[int, int]:
        old = self.view_size()
        self._zoom = min(VIEW_ZOOM_MAX, max(VIEW_ZOOM_MIN, zoom))
        new = self.view_size()
        if new != old:
            self._resize()
            self.update()
        return old, new

    def _tile_size(self) -> int:
        return self.view_size()

    def _cell_at(self, point: QPoint) -> tuple[int, int] | None:
        game_map = self._map
        if game_map is None:
            return None
        size = self.view_size()
        x = point.x() // size
        y = point.y() // size
        if not (0 <= x < game_map.width and 0 <= y < game_map.height):
            return None
        return x, y

    def _begin_carry(self, point: QPoint) -> None:
        game_map = self._map
        cell = self._cell_at(point)
        self._carry = None
        self._carry_anchor = None
        if game_map is None or cell is None:
            self.update()
            return
        instance = game_map.prop_instance_at(*cell)
        if instance < 0:
            self.update()
            return
        placed = game_map.placements[instance]
        self._carry = instance
        self._carry_anchor = (placed.x, placed.y)
        self._carry_valid = True
        self.update()

    def _preview_carry(self, cell: tuple[int, int] | None) -> None:
        game_map = self._map
        if game_map is None or self._carry is None or cell is None:
            self._carry_valid = False
            self.update()
            return
        self._carry_anchor = cell
        self._carry_valid = game_map.can_move_prop(self._carry, cell[0], cell[1])
        self.update()

    def _finish_carry(self) -> None:
        game_map = self._map
        if (
            game_map is not None
            and self._carry is not None
            and self._carry_anchor is not None
            and self._carry_valid
        ):
            game_map.move_prop(self._carry, self._carry_anchor[0], self._carry_anchor[1])
        self._carry = None
        self._carry_anchor = None
        self._carry_valid = False
        self.update()
        self.changed.emit()

    def _delete_at(self, point: QPoint) -> None:
        game_map = self._map
        cell = self._cell_at(point)
        if game_map is None or cell is None:
            return
        if self._carry is not None:
            self._carry = None
            self._carry_anchor = None
        game_map.erase_prop(cell[0], cell[1])
        self.update()
        self.changed.emit()

    def _delete_npc_at(self, point: QPoint) -> None:
        game_map = self._map
        cell = self._cell_at(point)
        if game_map is None or cell is None:
            return
        game_map.erase_npc(cell[0], cell[1])
        self.update()
        self.changed.emit()

    def _apply(self, point: QPoint) -> None:
        game_map = self._map
        if game_map is None:
            return
        size = self.view_size()
        x = point.x() // size
        y = point.y() // size
        for cell_x, cell_y in _line(self._last, QPoint(x, y)):
            if self._brush == "floor":
                if self._terrain_id <= 0:
                    return
                game_map.paint_terrain(cell_x, cell_y, self._terrain_id)
            elif self._brush == "erase":
                game_map.paint_terrain(cell_x, cell_y, 0)
            elif self._brush == "prop":
                if self._prop_id <= 0:
                    return
                game_map.place_prop(cell_x, cell_y, self._prop_id)
            elif self._brush == "prop_erase":
                game_map.erase_prop(cell_x, cell_y)
            elif self._brush == "npc":
                if self._npc_id <= 0:
                    return
                if game_map.npc_instance_at(cell_x, cell_y) < 0:
                    game_map.place_npc(cell_x, cell_y, self._npc_id)
            elif self._brush == "npc_erase":
                game_map.erase_npc(cell_x, cell_y)
            elif self._brush == "walk":
                game_map.set_blocked(cell_x, cell_y, False)
            elif self._brush == "block":
                game_map.set_blocked(cell_x, cell_y, True)
            elif self._brush == "start":
                game_map.set_start(cell_x, cell_y)
        self._last = QPoint(x, y)
        self.update()
        self.changed.emit()

    def _resize(self) -> None:
        game_map = self._map
        if game_map is None:
            return
        size = self.view_size()
        self.setFixedSize(game_map.width * size, game_map.height * size)


class MapEditor(QWidget):
    test_requested = pyqtSignal(object)
    saved = pyqtSignal(str)
    deleted = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._map: GameMap | None = None
        self._syncing_brush = False
        self._build()

    def set_game_map(self, game_map: GameMap) -> None:
        self._map = game_map
        self.canvas.set_map(game_map)
        self._fill_icons(len(game_map.terrains))
        self._fill_prop_icons(len(game_map.props))
        self._fill_npc_icons(len(game_map.npc_defs))
        if game_map.terrains:
            self._enter_terrain(len(game_map.terrains))
        elif game_map.props:
            self._enter_prop(len(game_map.props))
        elif game_map.npc_defs:
            self._enter_npc(len(game_map.npc_defs))
        self.width_spin.setValue(game_map.width)
        self.height_spin.setValue(game_map.height)
        if game_map.name:
            self.name_edit.setText(game_map.name)
        self._sync_effect_combo(game_map.effect)
        self._reload_maps(game_map.name)
        self._sync_label()

    def _sync_effect_combo(self, effect: str) -> None:
        index = self.effect_combo.findData(normalize_effect(effect))
        self.effect_combo.blockSignals(True)
        self.effect_combo.setCurrentIndex(index if index >= 0 else 0)
        self.effect_combo.blockSignals(False)

    def _effect_chosen(self) -> None:
        game_map = self._map
        if game_map is None:
            return
        game_map.effect = normalize_effect(self.effect_combo.currentData())
        self.canvas.update()

    def select_terrain(self, terrain_id: int) -> None:
        button = self.palette_group.button(terrain_id)
        if button is not None:
            button.setChecked(True)
        self.canvas.set_terrain(terrain_id if button is not None else 0)

    def map_size(self) -> tuple[int, int]:
        return self.width_spin.value(), self.height_spin.value()

    def game_map(self) -> GameMap | None:
        return self._map

    def _build(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.canvas = MapCanvas()
        self.canvas.zoom_requested.connect(self._zoom_about)
        self.canvas.pan_requested.connect(self._pan_by)

        map_column = QVBoxLayout()
        map_column.setSpacing(4)
        tools = QHBoxLayout()
        tools.addWidget(QLabel("붓"))
        self.brush_combo = QComboBox()
        for brush, label in BRUSHES:
            self.brush_combo.addItem(label, brush)
        self.brush_combo.currentIndexChanged.connect(self._on_brush)
        self.brush_combo.setToolTip(
            "구조물 이동은 놓은 구조물을 끌어 다른 칸에 둡니다. "
            "오른쪽 클릭이나 Delete로 구조물을 지웁니다."
        )
        tools.addWidget(self.brush_combo)
        self.collision_check = QCheckBox("충돌 표시")
        self.collision_check.setChecked(True)
        self.collision_check.toggled.connect(self.canvas.set_show_collision)
        tools.addWidget(self.collision_check)
        tools.addStretch(1)
        self.zoom_out_button = QPushButton("−")
        self.zoom_out_button.setFixedWidth(30)
        self.zoom_out_button.setToolTip("맵 축소. 맵 위에서 마우스 휠로도 조절합니다.")
        self.zoom_out_button.clicked.connect(lambda: self._zoom_center(-120))
        tools.addWidget(self.zoom_out_button)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setMinimumWidth(52)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setToolTip("칸을 화면에 그리는 배율입니다. 맵 데이터 크기는 바뀌지 않습니다.")
        tools.addWidget(self.zoom_label)
        self.zoom_in_button = QPushButton("+")
        self.zoom_in_button.setFixedWidth(30)
        self.zoom_in_button.setToolTip("맵 확대. 맵 위에서 마우스 휠로도 조절합니다.")
        self.zoom_in_button.clicked.connect(lambda: self._zoom_center(120))
        tools.addWidget(self.zoom_in_button)
        self.zoom_fit_button = QPushButton("전체 보기")
        self.zoom_fit_button.setToolTip("맵 전체가 화면에 들어오도록 맞춥니다.")
        self.zoom_fit_button.clicked.connect(self._zoom_fit)
        tools.addWidget(self.zoom_fit_button)
        self.zoom_reset_button = QPushButton("100%")
        self.zoom_reset_button.clicked.connect(lambda: self._set_zoom(1.0))
        tools.addWidget(self.zoom_reset_button)
        map_column.addLayout(tools)

        self.map_scroll = QScrollArea()
        self.map_scroll.setWidgetResizable(False)
        self.map_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.map_scroll.setWidget(self.canvas)
        self.map_scroll.viewport().installEventFilter(self)
        map_column.addWidget(self.map_scroll, 1)

        self.summary = QLabel(
            "휠: 확대·축소   가운데 버튼 끌기: 화면 이동   "
            "오른쪽 클릭/Delete: 구조물 지우기"
        )
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        map_column.addWidget(self.summary)
        layout.addLayout(map_column, 1)

        side = QWidget()
        panel = QVBoxLayout(side)
        panel.setContentsMargins(0, 0, 4, 0)
        panel.setSpacing(8)

        tileset_box = QGroupBox("바닥 타일셋")
        tileset_layout = QVBoxLayout(tileset_box)
        tileset_buttons = QHBoxLayout()
        self.load_tileset_button = QPushButton("불러오기")
        self.load_tileset_button.clicked.connect(self._load_tileset)
        tileset_buttons.addWidget(self.load_tileset_button)
        self.remove_tileset_button = QPushButton("빼기")
        self.remove_tileset_button.setToolTip("맵에 불러 둔 타일셋을 뺍니다. 그 타일셋으로 칠한 바닥도 지워집니다.")
        self.remove_tileset_button.clicked.connect(self._remove_tileset)
        tileset_buttons.addWidget(self.remove_tileset_button)
        tileset_layout.addLayout(tileset_buttons)
        self.palette_group = QButtonGroup(self)
        self.palette_group.setExclusive(True)
        self.palette_group.idClicked.connect(self._select_terrain)
        self.palette_host = QWidget()
        self.palette_layout = QGridLayout(self.palette_host)
        self.palette_layout.setContentsMargins(0, 0, 0, 0)
        self.palette_layout.setSpacing(4)
        self.palette_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.palette_host.setStyleSheet(
            "QToolButton { border: 2px solid #3a3a3a; border-radius: 4px; background: #1b1b1e; }"
            "QToolButton:checked { border: 2px solid #f2c14e; }"
        )
        tileset_layout.addWidget(self.palette_host)
        panel.addWidget(tileset_box)
        self._fill_icons(0)

        prop_box = QGroupBox("구조물")
        prop_layout = QVBoxLayout(prop_box)
        prop_buttons = QHBoxLayout()
        self.load_structure_button = QPushButton("불러오기")
        self.load_structure_button.clicked.connect(self._load_structure)
        prop_buttons.addWidget(self.load_structure_button)
        self.remove_structure_button = QPushButton("빼기")
        self.remove_structure_button.setToolTip("맵에 불러 둔 구조물을 뺍니다. 맵에 놓은 복사본도 지워집니다.")
        self.remove_structure_button.clicked.connect(self._remove_structure)
        prop_buttons.addWidget(self.remove_structure_button)
        prop_layout.addLayout(prop_buttons)
        self.prop_group = QButtonGroup(self)
        self.prop_group.setExclusive(True)
        self.prop_group.idClicked.connect(self._select_prop)
        self.prop_host = QWidget()
        self.prop_layout = QGridLayout(self.prop_host)
        self.prop_layout.setContentsMargins(0, 0, 0, 0)
        self.prop_layout.setSpacing(4)
        self.prop_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.prop_host.setStyleSheet(
            "QToolButton { border: 2px solid #3a3a3a; border-radius: 4px; background: #1b1b1e; }"
            "QToolButton:checked { border: 2px solid #8fd18f; }"
        )
        prop_layout.addWidget(self.prop_host)
        prop_layout.addWidget(QLabel("선택 구조물 통과 칸"))
        self.block_grid = FootprintGrid()
        self.block_grid.changed.connect(self._apply_prop_mask)
        prop_layout.addWidget(self.block_grid, 0, Qt.AlignmentFlag.AlignLeft)
        self.mask_save_button = QPushButton("막힘을 보관함에 저장")
        self.mask_save_button.clicked.connect(self._save_prop_mask)
        self.mask_save_button.setEnabled(False)
        prop_layout.addWidget(self.mask_save_button)
        panel.addWidget(prop_box)
        self._fill_prop_icons(0)

        npc_box = QGroupBox("NPC")
        npc_layout = QVBoxLayout(npc_box)
        npc_buttons = QHBoxLayout()
        self.load_npc_button = QPushButton("불러오기")
        self.load_npc_button.clicked.connect(self._load_npc)
        npc_buttons.addWidget(self.load_npc_button)
        self.remove_npc_button = QPushButton("빼기")
        self.remove_npc_button.setToolTip("맵에 불러 둔 NPC를 뺍니다. 맵에 놓은 NPC도 지워집니다.")
        self.remove_npc_button.clicked.connect(self._remove_npc)
        npc_buttons.addWidget(self.remove_npc_button)
        npc_layout.addLayout(npc_buttons)
        self.npc_group = QButtonGroup(self)
        self.npc_group.setExclusive(True)
        self.npc_group.idClicked.connect(self._select_npc)
        self.npc_host = QWidget()
        self.npc_layout = QGridLayout(self.npc_host)
        self.npc_layout.setContentsMargins(0, 0, 0, 0)
        self.npc_layout.setSpacing(4)
        self.npc_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.npc_host.setStyleSheet(
            "QToolButton { border: 2px solid #3a3a3a; border-radius: 4px; background: #1b1b1e; }"
            "QToolButton:checked { border: 2px solid #6ab0e0; }"
        )
        npc_layout.addWidget(self.npc_host)
        panel.addWidget(npc_box)
        self._fill_npc_icons(0)

        file_box = QGroupBox("맵 파일")
        file_layout = QGridLayout(file_box)
        self.map_combo = QComboBox()
        self.open_button = QPushButton("맵 열기")
        self.open_button.clicked.connect(self._open_saved)
        self.delete_map_button = QPushButton("삭제")
        self.delete_map_button.clicked.connect(self._delete_saved)
        self.new_map_button = QPushButton("새 맵")
        self.new_map_button.clicked.connect(self._new_map)
        self.reset_loaded_button = QPushButton("불러온 것 비우기")
        self.reset_loaded_button.setToolTip("이 맵에 불러 둔 타일셋과 구조물, 칠한 바닥, 놓은 구조물을 비웁니다. 맵 크기는 유지됩니다.")
        self.reset_loaded_button.clicked.connect(self._reset_loaded)
        self.width_spin = QSpinBox()
        self.height_spin = QSpinBox()
        for spin, value in ((self.width_spin, DEFAULT_WIDTH), (self.height_spin, DEFAULT_HEIGHT)):
            spin.setRange(8, 128)
            spin.setValue(value)
        self.resize_button = QPushButton("크기 적용")
        self.resize_button.clicked.connect(self._resize_map)
        size_row = QHBoxLayout()
        size_row.addWidget(QLabel("가로"))
        size_row.addWidget(self.width_spin)
        size_row.addWidget(QLabel("세로"))
        size_row.addWidget(self.height_spin)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("맵 이름")
        self.effect_combo = QComboBox()
        for value, label in EFFECT_CHOICES:
            self.effect_combo.addItem(label, value)
        self.effect_combo.setToolTip("이 맵에 눈, 비, 햇살, 어둠 효과를 넣습니다. 없음이면 예전과 같습니다.")
        self.effect_combo.currentIndexChanged.connect(self._effect_chosen)
        self.save_button = QPushButton("맵 저장")
        self.save_button.clicked.connect(self._save)
        self.test_button = QPushButton("필드에서 시험")
        self.test_button.clicked.connect(self._test)
        file_layout.addWidget(self.map_combo, 0, 0)
        open_row = QHBoxLayout()
        open_row.addWidget(self.open_button)
        open_row.addWidget(self.delete_map_button)
        file_layout.addLayout(open_row, 0, 1)
        file_layout.addWidget(self.new_map_button, 1, 0)
        file_layout.addWidget(self.reset_loaded_button, 1, 1)
        file_layout.addLayout(size_row, 2, 0, 1, 2)
        file_layout.addWidget(self.resize_button, 3, 0, 1, 2)
        file_layout.addWidget(self.name_edit, 4, 0, 1, 2)
        file_layout.addWidget(QLabel("효과"), 5, 0)
        file_layout.addWidget(self.effect_combo, 5, 1)
        file_layout.addWidget(self.save_button, 6, 0)
        file_layout.addWidget(self.test_button, 6, 1)
        panel.addWidget(file_box)
        self._reload_maps()

        panel.addStretch(1)

        side_scroll = QScrollArea()
        side_scroll.setWidgetResizable(True)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_scroll.setFixedWidth(SIDE_PANEL_WIDTH)
        side_scroll.setWidget(side)
        layout.addWidget(side_scroll)

        self.canvas.changed.connect(self._sync_label)
        self._sync_zoom_label()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.map_scroll.viewport() and event.type() == QEvent.Type.Wheel and isinstance(event, QWheelEvent):
            delta = event.angleDelta().y()
            if delta and self._map is not None:
                anchor = self.canvas.mapFrom(self.map_scroll.viewport(), event.position().toPoint())
                self._zoom_about(anchor, delta)
                return True
        return super().eventFilter(watched, event)

    def _pan_by(self, delta: QPoint) -> None:
        horizontal = self.map_scroll.horizontalScrollBar()
        vertical = self.map_scroll.verticalScrollBar()
        horizontal.setValue(horizontal.value() - delta.x())
        vertical.setValue(vertical.value() - delta.y())

    def _set_zoom(self, zoom: float) -> None:
        viewport = self.map_scroll.viewport()
        center = self.canvas.mapFrom(viewport, QPoint(viewport.width() // 2, viewport.height() // 2))
        horizontal = self.map_scroll.horizontalScrollBar()
        vertical = self.map_scroll.verticalScrollBar()
        scroll_x = horizontal.value()
        scroll_y = vertical.value()
        old, new = self.canvas.set_zoom(zoom)
        self._sync_zoom_label()
        if old == new or old <= 0:
            return
        ratio = new / old
        horizontal.setValue(int(round(center.x() * ratio - (center.x() - scroll_x))))
        vertical.setValue(int(round(center.y() * ratio - (center.y() - scroll_y))))

    def _zoom_fit(self) -> None:
        game_map = self._map
        if game_map is None:
            return
        viewport = self.map_scroll.viewport()
        fit_x = viewport.width() / (game_map.width * game_map.tile_size)
        fit_y = viewport.height() / (game_map.height * game_map.tile_size)
        self._set_zoom(min(fit_x, fit_y))

    def _sync_zoom_label(self) -> None:
        percent = self.canvas.zoom_percent()
        self.zoom_label.setText(f"{percent}%")
        at_min = percent <= int(VIEW_ZOOM_MIN * 100)
        at_max = percent >= int(VIEW_ZOOM_MAX * 100)
        self.zoom_out_button.setEnabled(not at_min)
        self.zoom_in_button.setEnabled(not at_max)

    def _zoom_center(self, delta_y: int) -> None:
        viewport = self.map_scroll.viewport()
        center = QPoint(viewport.width() // 2, viewport.height() // 2)
        self._zoom_about(self.canvas.mapFrom(viewport, center), delta_y)

    def _zoom_about(self, anchor: QPoint, delta_y: int) -> None:
        horizontal = self.map_scroll.horizontalScrollBar()
        vertical = self.map_scroll.verticalScrollBar()
        scroll_x = horizontal.value()
        scroll_y = vertical.value()
        old, new = self.canvas.step_zoom(delta_y)
        self._sync_zoom_label()
        if old == new or old <= 0:
            return
        ratio = new / old
        horizontal.setValue(int(round(anchor.x() * ratio - (anchor.x() - scroll_x))))
        vertical.setValue(int(round(anchor.y() * ratio - (anchor.y() - scroll_y))))

    def _save(self) -> None:
        game_map = self._map
        if game_map is None:
            QMessageBox.information(self, "맵 저장", "먼저 타일셋을 불러오세요.")
            return
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.information(self, "맵 저장", "맵 이름을 입력하세요.")
            return
        if map_exists(name):
            answer = QMessageBox.question(self, "맵 저장", f"'{name}' 맵을 덮어쓸까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        game_map.name = name
        try:
            folder = save_map(game_map)
        except ValueError as exc:
            QMessageBox.warning(self, "맵 저장", str(exc))
            return
        self.saved.emit(name)
        self._reload_maps(name)
        self.summary.setText(f"저장했습니다: {folder}")

    def _resize_map(self) -> None:
        game_map = self._map
        if game_map is None:
            QMessageBox.information(self, "맵", "먼저 타일셋을 불러오세요.")
            return
        width, height = self.map_size()
        if width < game_map.width or height < game_map.height:
            answer = QMessageBox.question(
                self,
                "맵 크기",
                "줄어드는 부분의 지형은 잘립니다. 크기를 적용할까요?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        game_map.resize(width, height)
        self.canvas.set_map(game_map)
        self._sync_label()

    def _new_map(self) -> None:
        if self._has_work():
            answer = QMessageBox.question(self, "새 맵", "편집 중인 맵을 닫고 빈 맵을 만들까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        width, height = self.map_size()
        game_map = GameMap(
            name="",
            width=width,
            height=height,
            start_x=width // 2,
            start_y=height // 2,
        )
        self.name_edit.clear()
        self.set_game_map(game_map)
        self.summary.setText("새 맵입니다. 타일셋이나 구조물을 불러 배치하세요.")

    def _remove_tileset(self) -> None:
        game_map = self._map
        terrain_id = self.palette_group.checkedId()
        if game_map is None or terrain_id < 1 or terrain_id > len(game_map.terrains):
            QMessageBox.information(self, "타일셋 빼기", "뺄 타일셋 아이콘을 고르세요.")
            return
        name = game_map.terrains[terrain_id - 1].name
        answer = QMessageBox.question(
            self,
            "타일셋 빼기",
            f"'{name}' 타일셋을 이 맵에서 뺄까요? 그 타일셋으로 칠한 바닥도 지워집니다.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        game_map.remove_terrain(terrain_id)
        next_id = min(terrain_id, len(game_map.terrains))
        self._refresh_palettes(next_id, self.prop_group.checkedId(), prefer="terrain")
        self.summary.setText(f"'{name}' 타일셋을 맵에서 뺐습니다. 저장본은 보관함에 남아 있습니다.")

    def _remove_structure(self) -> None:
        game_map = self._map
        prop_id = self.prop_group.checkedId()
        if game_map is None or prop_id < 1 or prop_id > len(game_map.props):
            QMessageBox.information(self, "구조물 빼기", "뺄 구조물 아이콘을 고르세요.")
            return
        name = game_map.props[prop_id - 1].name
        answer = QMessageBox.question(
            self,
            "구조물 빼기",
            f"'{name}' 구조물을 이 맵에서 뺄까요? 맵에 놓은 복사본도 지워집니다.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        game_map.remove_prop(prop_id)
        next_id = min(prop_id, len(game_map.props))
        self._refresh_palettes(self.palette_group.checkedId(), next_id, prefer="prop")
        self.summary.setText(f"'{name}' 구조물을 맵에서 뺐습니다. 저장본은 보관함에 남아 있습니다.")

    def _remove_npc(self) -> None:
        game_map = self._map
        npc_id = self.npc_group.checkedId()
        if game_map is None or npc_id < 1 or npc_id > len(game_map.npc_defs):
            QMessageBox.information(self, "NPC 빼기", "뺄 NPC 아이콘을 고르세요.")
            return
        name = game_map.npc_defs[npc_id - 1].name
        answer = QMessageBox.question(
            self,
            "NPC 빼기",
            f"'{name}' NPC를 이 맵에서 뺄까요? 맵에 놓은 NPC도 지워집니다.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        game_map.remove_npc_def(npc_id)
        self.canvas.set_map(game_map)
        self._fill_npc_icons(min(npc_id, len(game_map.npc_defs)))
        self.summary.setText(f"'{name}' NPC를 맵에서 뺐습니다. 저장본은 보관함에 남아 있습니다.")

    def _reset_loaded(self) -> None:
        game_map = self._map
        if game_map is None or not self._has_work():
            QMessageBox.information(self, "맵 비우기", "비울 타일셋이나 구조물이 없습니다.")
            return
        answer = QMessageBox.question(
            self,
            "불러온 것 비우기",
            "이 맵에 불러 둔 타일셋과 구조물, 칠한 바닥, 놓은 구조물을 모두 지울까요? 맵 크기는 유지됩니다.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        game_map.clear_loaded()
        self.canvas.set_map(game_map)
        self._fill_icons(0)
        self._fill_prop_icons(0)
        self._fill_npc_icons(0)
        self._set_brush("floor")
        self.summary.setText("불러온 타일셋과 구조물을 비웠습니다. 맵 크기는 그대로입니다.")

    def _refresh_palettes(self, terrain_id: int, prop_id: int, *, prefer: str) -> None:
        game_map = self._map
        if game_map is None:
            return
        self.canvas.set_map(game_map)
        self._fill_icons(terrain_id)
        self._fill_prop_icons(prop_id)
        if prefer == "prop" and game_map.props:
            self._enter_prop(min(prop_id, len(game_map.props)) or len(game_map.props))
        elif game_map.terrains:
            self._enter_terrain(min(terrain_id, len(game_map.terrains)) or len(game_map.terrains))
        elif game_map.props:
            self._enter_prop(min(prop_id, len(game_map.props)) or len(game_map.props))
        else:
            self.canvas.set_terrain(0)
            self.canvas.set_prop(0)
            self._sync_mask_grid(0)

    def _has_work(self) -> bool:
        game_map = self._map
        if game_map is None:
            return False
        return bool(game_map.terrains or game_map.props or game_map.npc_defs or any(game_map.corners))

    def _delete_saved(self) -> None:
        name = str(self.map_combo.currentData() or "")
        if not name:
            return
        worlds = worlds_using_map(name)
        message = f"'{name}' 맵을 삭제할까요?"
        if worlds:
            linked = ", ".join(worlds)
            message += (
                f"\n\n이 맵은 월드 {linked}에 쓰입니다. "
                "삭제하면 그 월드의 이동 연결, NPC 대화, 맵 음악, 메인 맵 지정이 함께 빠집니다."
            )
        answer = QMessageBox.question(self, "맵 삭제", message)
        if answer != QMessageBox.StandardButton.Yes:
            return
        snapshots = snapshot_worlds(worlds)
        try:
            detach_map_from_worlds(name)
            delete_map(name)
        except (OSError, ValueError) as exc:
            try:
                restore_world_snapshots(snapshots)
            except OSError:
                pass
            QMessageBox.warning(self, "맵 삭제", str(exc))
            return
        if self._map is not None and self._map.name.strip() == name:
            width, height = self.map_size()
            self.set_game_map(
                GameMap(
                    name="",
                    width=width,
                    height=height,
                    start_x=width // 2,
                    start_y=height // 2,
                )
            )
            self.name_edit.clear()
            self.summary.setText(f"'{name}' 맵을 삭제했습니다.")
        self._reload_maps()
        self.deleted.emit(name)

    def _open_saved(self) -> None:
        name = str(self.map_combo.currentData() or "")
        if not name:
            return
        try:
            game_map = load_map(name)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "맵 열기", str(exc))
            return
        self.set_game_map(game_map)
        self.summary.setText(f"'{name}' 맵을 열었습니다. 이어서 고친 뒤 저장하세요.")

    def _load_tileset(self) -> None:
        dialog = TilesetPicker(self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.chosen:
            return
        try:
            saved = load_saved_tileset(dialog.chosen)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "타일셋", str(exc))
            return
        self._ensure_map()
        game_map = self._map
        if game_map is None:
            return
        terrain_id = game_map.add_terrain(saved.tiles, saved.name, source=saved.name, reuse=True)
        self.canvas.set_map(game_map)
        self._fill_icons(terrain_id)
        self._enter_terrain(terrain_id)

    def _load_structure(self) -> None:
        dialog = StructurePicker(self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.chosen:
            return
        try:
            saved = load_saved_structure(dialog.chosen)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "구조물", str(exc))
            return
        self._ensure_map()
        game_map = self._map
        if game_map is None:
            return
        prop_id = game_map.add_prop(
            saved.frames,
            saved.name,
            width_tiles=saved.width_tiles,
            height_tiles=saved.height_tiles,
            fps=saved.fps,
            block_mode=saved.block_mode,
            source=saved.name,
            reuse=True,
            blocked=list(saved.blocked or []),
            picture_width=saved.picture_width,
            picture_height=saved.picture_height,
            picture_offset_x=saved.picture_offset_x,
            picture_offset_y=saved.picture_offset_y,
        )
        self.canvas.set_map(game_map)
        self._fill_prop_icons(prop_id)
        self._enter_prop(prop_id)

    def _load_npc(self) -> None:
        dialog = NpcPicker(self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.chosen:
            return
        try:
            saved = load_saved_npc(dialog.chosen)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self._ensure_map()
        game_map = self._map
        if game_map is None:
            return
        settings = saved.settings
        npc_id = game_map.add_npc(
            name=saved.name,
            source=saved.name,
            behavior=settings.behavior,
            speed=settings.speed,
            facing=settings.facing,
            width_tiles=settings.width_tiles,
            height_tiles=settings.height_tiles,
            picture_width=settings.picture_width,
            picture_height=settings.picture_height,
            idle=saved.idle,
            walk=saved.walk,
            dialogue_face=saved.dialogue_face_image,
            reuse=True,
        )
        self.canvas.set_map(game_map)
        self._fill_npc_icons(npc_id)
        self._enter_npc(npc_id)

    def _fill_npc_icons(self, selected: int) -> None:
        while self.npc_layout.count():
            item = self.npc_layout.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            if isinstance(widget, QToolButton):
                self.npc_group.removeButton(widget)
            widget.deleteLater()
        game_map = self._map
        if game_map is None or not game_map.npc_defs:
            self.npc_layout.addWidget(QLabel("불러온 NPC가 없습니다"), 0, 0, 1, PALETTE_COLUMNS)
            self.canvas.set_npc(0)
            return
        chosen = selected if 1 <= selected <= len(game_map.npc_defs) else len(game_map.npc_defs)
        for index, npc in enumerate(game_map.npc_defs, start=1):
            button = QToolButton()
            button.setCheckable(True)
            image = npc.idle.get("S") or next(iter(npc.idle.values()), None)
            if image is not None:
                button.setIcon(_tile_icon(image))
            else:
                button.setText(npc.name)
            button.setIconSize(QSize(64, 64))
            button.setToolTip(npc.name)
            button.setFixedSize(72, 72)
            self.npc_group.addButton(button, index)
            self.npc_layout.addWidget(button, (index - 1) // PALETTE_COLUMNS, (index - 1) % PALETTE_COLUMNS)
        self._check_group(self.npc_group, chosen)
        self.canvas.set_npc(chosen)

    def _select_npc(self, npc_id: int) -> None:
        self._enter_npc(npc_id)

    def _enter_npc(self, npc_id: int) -> None:
        self._clear_group(self.palette_group)
        self._clear_group(self.prop_group)
        self.canvas.set_terrain(0)
        self.canvas.set_prop(0)
        self._sync_mask_grid(0)
        self._check_group(self.npc_group, npc_id)
        self.canvas.set_npc(npc_id)
        self._set_brush("npc")
        game_map = self._map
        name = "NPC"
        if game_map is not None and 1 <= npc_id <= len(game_map.npc_defs):
            name = game_map.npc_defs[npc_id - 1].name
        self.summary.setText(f"'{name}' NPC를 놓습니다. 오른쪽 클릭/Delete로 지웁니다.")

    def _fill_prop_icons(self, selected: int) -> None:
        while self.prop_layout.count():
            item = self.prop_layout.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            if isinstance(widget, QToolButton):
                self.prop_group.removeButton(widget)
            widget.deleteLater()
        game_map = self._map
        if game_map is None or not game_map.props:
            self.prop_layout.addWidget(QLabel("불러온 구조물이 없습니다"), 0, 0, 1, PALETTE_COLUMNS)
            self.canvas.set_prop(0)
            self._sync_mask_grid(0)
            return
        chosen = selected if 1 <= selected <= len(game_map.props) else len(game_map.props)
        for index, prop in enumerate(game_map.props, start=1):
            button = QToolButton()
            button.setCheckable(True)
            button.setIcon(_tile_icon(prop.frames[0]))
            button.setIconSize(QSize(64, 64))
            button.setToolTip(f"{prop.name} · {prop.width_tiles}×{prop.height_tiles}")
            button.setFixedSize(72, 72)
            self.prop_group.addButton(button, index)
            self.prop_layout.addWidget(button, (index - 1) // PALETTE_COLUMNS, (index - 1) % PALETTE_COLUMNS)
        chosen_button = self.prop_group.button(chosen)
        self.prop_group.blockSignals(True)
        if chosen_button is not None:
            chosen_button.setChecked(True)
        self.prop_group.blockSignals(False)
        self.canvas.set_prop(chosen)
        self._sync_mask_grid(chosen)

    def _sync_mask_grid(self, prop_id: int) -> None:
        game_map = self._map
        prop = game_map._prop(prop_id) if game_map is not None else None
        if prop is None:
            self.block_grid.set_mask(1, 1, [False])
            self.mask_save_button.setEnabled(False)
            return
        self.block_grid.blockSignals(True)
        self.block_grid.set_mask(prop.width_tiles, prop.height_tiles, prop.mask())
        self.block_grid.blockSignals(False)
        self.mask_save_button.setEnabled(bool(prop.source))

    def _apply_prop_mask(self) -> None:
        game_map = self._map
        if game_map is None:
            return
        prop_id = self.prop_group.checkedId()
        if prop_id < 1:
            return
        game_map.set_prop_mask(prop_id, self.block_grid.mask())
        self.canvas.update()

    def _save_prop_mask(self) -> None:
        game_map = self._map
        if game_map is None:
            return
        prop = game_map._prop(self.prop_group.checkedId())
        if prop is None or not prop.source:
            QMessageBox.information(self, "구조물", "보관함에 있는 구조물을 고른 뒤 저장할 수 있습니다.")
            return
        try:
            update_saved_mask(prop.source, prop.mask(), prop.block_mode)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "구조물", str(exc))
            return
        self.summary.setText(f"'{prop.source}' 보관함의 통과 칸을 고쳤습니다. 맵도 저장하면 이 맵에 남습니다.")

    def _select_prop(self, prop_id: int) -> None:
        self._enter_prop(prop_id)

    def _ensure_map(self) -> None:
        if self._map is not None:
            return
        width, height = self.map_size()
        self._map = GameMap(
            name="",
            width=width,
            height=height,
            start_x=width // 2,
            start_y=height // 2,
        )

    def _fill_icons(self, selected: int) -> None:
        while self.palette_layout.count():
            item = self.palette_layout.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            button = widget if isinstance(widget, QToolButton) else None
            if button is not None:
                self.palette_group.removeButton(button)
            widget.deleteLater()
        game_map = self._map
        if game_map is None or not game_map.terrains:
            self.palette_layout.addWidget(QLabel("불러온 타일셋이 없습니다"), 0, 0, 1, PALETTE_COLUMNS)
            self.canvas.set_terrain(0)
            return
        chosen = selected if any(index == selected for index in range(1, len(game_map.terrains) + 1)) else len(game_map.terrains)
        for index, terrain in enumerate(game_map.terrains, start=1):
            button = QToolButton()
            button.setCheckable(True)
            button.setIcon(_tile_icon(terrain.tiles[15]))
            button.setIconSize(QSize(64, 64))
            button.setToolTip(terrain.name)
            button.setFixedSize(72, 72)
            self.palette_group.addButton(button, index)
            self.palette_layout.addWidget(button, (index - 1) // PALETTE_COLUMNS, (index - 1) % PALETTE_COLUMNS)
        self._check_group(self.palette_group, chosen)
        self.canvas.set_terrain(chosen)

    def _select_terrain(self, terrain_id: int) -> None:
        self._enter_terrain(terrain_id)

    def _enter_terrain(self, terrain_id: int) -> None:
        self._clear_group(self.prop_group)
        self._clear_group(self.npc_group)
        self.canvas.set_prop(0)
        self.canvas.set_npc(0)
        self._sync_mask_grid(0)
        self._check_group(self.palette_group, terrain_id)
        self.canvas.set_terrain(terrain_id)
        self._set_brush("floor")
        game_map = self._map
        name = "타일셋"
        if game_map is not None and 1 <= terrain_id <= len(game_map.terrains):
            name = game_map.terrains[terrain_id - 1].name
        self.summary.setText(f"'{name}' 타일셋으로 바닥을 칠합니다.")

    def _enter_prop(self, prop_id: int) -> None:
        self._clear_group(self.palette_group)
        self._clear_group(self.npc_group)
        self.canvas.set_terrain(0)
        self.canvas.set_npc(0)
        self._check_group(self.prop_group, prop_id)
        self.canvas.set_prop(prop_id)
        self._sync_mask_grid(prop_id)
        self._set_brush("prop")
        game_map = self._map
        name = "구조물"
        if game_map is not None and 1 <= prop_id <= len(game_map.props):
            name = game_map.props[prop_id - 1].name
        self.summary.setText(f"'{name}' 구조물을 놓습니다.")

    def _clear_group(self, group: QButtonGroup) -> None:
        group.blockSignals(True)
        group.setExclusive(False)
        for button in group.buttons():
            button.setChecked(False)
        group.setExclusive(True)
        group.blockSignals(False)

    def _check_group(self, group: QButtonGroup, button_id: int) -> None:
        button = group.button(button_id)
        if button is None:
            return
        group.blockSignals(True)
        button.setChecked(True)
        group.blockSignals(False)

    def _set_brush(self, brush: str) -> None:
        self.canvas.set_brush(brush)
        index = self.brush_combo.findData(brush)
        if index < 0 or self.brush_combo.currentIndex() == index:
            return
        self._syncing_brush = True
        self.brush_combo.setCurrentIndex(index)
        self._syncing_brush = False

    def _on_brush(self) -> None:
        brush = str(self.brush_combo.currentData() or "floor")
        self.canvas.set_brush(brush)
        if self._syncing_brush:
            return
        game_map = self._map
        if brush in FLOOR_BRUSHES:
            self._clear_group(self.prop_group)
            self._clear_group(self.npc_group)
            self.canvas.set_prop(0)
            self.canvas.set_npc(0)
            self._sync_mask_grid(0)
            if self.palette_group.checkedId() < 1 and game_map is not None and game_map.terrains:
                terrain_id = len(game_map.terrains)
                self._check_group(self.palette_group, terrain_id)
                self.canvas.set_terrain(terrain_id)
        elif brush in PROP_BRUSHES:
            self._clear_group(self.palette_group)
            self._clear_group(self.npc_group)
            self.canvas.set_terrain(0)
            self.canvas.set_npc(0)
            if self.prop_group.checkedId() < 1 and game_map is not None and game_map.props:
                prop_id = len(game_map.props)
                self._check_group(self.prop_group, prop_id)
                self.canvas.set_prop(prop_id)
                self._sync_mask_grid(prop_id)
        elif brush in NPC_BRUSHES:
            self._clear_group(self.palette_group)
            self._clear_group(self.prop_group)
            self.canvas.set_terrain(0)
            self.canvas.set_prop(0)
            self._sync_mask_grid(0)
            if self.npc_group.checkedId() < 1 and game_map is not None and game_map.npc_defs:
                npc_id = len(game_map.npc_defs)
                self._check_group(self.npc_group, npc_id)
                self.canvas.set_npc(npc_id)

    def _reload_maps(self, select: str | None = None) -> None:
        current = select or str(self.map_combo.currentData() or "")
        self.map_combo.blockSignals(True)
        self.map_combo.clear()
        names = list_maps()
        if not names:
            self.map_combo.addItem("저장된 맵 없음", "")
            self.open_button.setEnabled(False)
            self.delete_map_button.setEnabled(False)
        else:
            self.open_button.setEnabled(True)
            self.delete_map_button.setEnabled(True)
            for name in names:
                self.map_combo.addItem(name, name)
            index = self.map_combo.findData(current)
            if index >= 0:
                self.map_combo.setCurrentIndex(index)
        self.map_combo.blockSignals(False)

    def _test(self) -> None:
        if self._map is None:
            QMessageBox.information(self, "필드", "먼저 타일셋을 불러오세요.")
            return
        self.test_requested.emit(self._map)

    def _sync_label(self) -> None:
        game_map = self._map
        if game_map is None:
            return
        walkable = 0
        for y in range(game_map.height):
            for x in range(game_map.width):
                blocked = game_map.collision[y * game_map.width + x] == 1 or game_map.prop_blocks(x, y)
                if not blocked:
                    walkable += 1
        if self.canvas._brush in PROP_BRUSHES:
            chosen = self.prop_group.checkedButton()
            tool = f"구조물 {chosen.toolTip()}" if chosen is not None else "구조물"
        elif self.canvas._brush in NPC_BRUSHES:
            chosen = self.npc_group.checkedButton()
            tool = f"NPC {chosen.toolTip()}" if chosen is not None else "NPC"
        elif self.canvas._brush in FLOOR_BRUSHES:
            chosen = self.palette_group.checkedButton()
            tool = f"바닥 {chosen.toolTip()}" if chosen is not None else "바닥"
        else:
            tool = str(self.brush_combo.currentText())
        self.summary.setText(
            f"{game_map.width}×{game_map.height} 칸 · 걸을 수 있는 칸 {walkable}개 · "
            f"{tool} · 노란 점이 시작 위치입니다."
        )


def _line(start: QPoint | None, end: QPoint) -> list[tuple[int, int]]:
    if start is None:
        return [(end.x(), end.y())]
    x0, y0 = start.x(), start.y()
    x1, y1 = end.x(), end.y()
    points: list[tuple[int, int]] = []
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    error = dx + dy
    while True:
        points.append((x0, y0))
        if x0 == x1 and y0 == y1:
            break
        doubled = 2 * error
        if doubled >= dy:
            error += dy
            x0 += sx
        if doubled <= dx:
            error += dx
            y0 += sy
    return points


def _tile_icon(image) -> QIcon:
    rgba = image.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (64, 64), (42, 36, 32, 255))
    canvas.alpha_composite(rgba)
    return QIcon(_pixmap(canvas))


def _picture_target(game_map: GameMap, anchor_x: int, anchor_y: int, prop, size: int) -> QRectF:
    left, top, width, height = game_map.picture_rect(anchor_x, anchor_y, prop)
    return QRectF(left * size, top * size, width * size, height * size)


def _pixmap(image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())


def _npc_pixmap(npc) -> QPixmap | None:
    pixmap, _content, _sizes = _npc_pixmap_with_bounds(npc)
    return pixmap


def _npc_frame_sizes(npc) -> list[tuple[float, float]]:
    sizes: list[tuple[float, float]] = []
    images: list = list(npc.idle.values())
    for frames in (npc.walk or {}).values():
        images.extend(frames)
    for image in images:
        rgba = image.convert("RGBA")
        box = rgba.getchannel("A").point(lambda value: 255 if value >= 16 else 0).getbbox()
        if box is not None:
            sizes.append((float(box[2] - box[0]), float(box[3] - box[1])))
    return sizes


def _npc_pixmap_with_bounds(npc) -> tuple[QPixmap | None, QRectF | None, list[tuple[float, float]]]:
    image = npc.idle.get("S") or next(iter(npc.idle.values()), None)
    sizes = _npc_frame_sizes(npc)
    if image is None:
        return None, None, sizes
    rgba = image.convert("RGBA")
    box = rgba.getchannel("A").point(lambda value: 255 if value >= 16 else 0).getbbox()
    content = None if box is None else QRectF(box[0], box[1], box[2] - box[0], box[3] - box[1])
    return _pixmap(rgba), content, sizes


class TilesetPicker(QDialog):
    """Square previews of saved tilesets. Choosing one does not paint the map."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("타일셋 불러오기")
        self.chosen = ""
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        entries = list_saved_tilesets()
        if not entries:
            layout.addWidget(QLabel("저장된 타일셋이 없습니다. 타일셋 탭에서 만든 뒤 저장하세요."))
            close = QPushButton("닫기")
            close.clicked.connect(self.reject)
            layout.addWidget(close)
            return
        host = QWidget()
        grid = QGridLayout(host)
        for index, (name, preview) in enumerate(entries):
            button = QToolButton()
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIcon(QIcon(_pixmap(preview)))
            button.setIconSize(QSize(72, 72))
            button.setText(name)
            button.setToolTip(name)
            button.setFixedSize(108, 112)
            button.clicked.connect(lambda _checked=False, picked=name: self._choose(picked))
            grid.addWidget(button, index // 5, index % 5)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        layout.addWidget(scroll)

    def _choose(self, name: str) -> None:
        self.chosen = name
        self.accept()


class StructurePicker(QDialog):
    """Square previews of saved props. Choosing one does not place it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("구조물 불러오기")
        self.chosen = ""
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        entries = list_saved_structures()
        if not entries:
            layout.addWidget(QLabel("저장된 구조물이 없습니다. 구조물 탭에서 만든 뒤 저장하세요."))
            close = QPushButton("닫기")
            close.clicked.connect(self.reject)
            layout.addWidget(close)
            return
        host = QWidget()
        grid = QGridLayout(host)
        for index, (name, preview) in enumerate(entries):
            button = QToolButton()
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIcon(QIcon(_pixmap(preview)))
            button.setIconSize(QSize(72, 72))
            button.setText(name)
            button.setToolTip(name)
            button.setFixedSize(108, 112)
            button.clicked.connect(lambda _checked=False, picked=name: self._choose(picked))
            grid.addWidget(button, index // 5, index % 5)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        layout.addWidget(scroll)

    def _choose(self, name: str) -> None:
        self.chosen = name
        self.accept()


class NpcPicker(QDialog):
    """Square previews of saved NPCs. Choosing one does not place it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("NPC 불러오기")
        self.chosen = ""
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        entries = list_saved_npcs()
        if not entries:
            layout.addWidget(QLabel("저장된 NPC가 없습니다. NPC 탭에서 만든 뒤 저장하세요."))
            close = QPushButton("닫기")
            close.clicked.connect(self.reject)
            layout.addWidget(close)
            return
        host = QWidget()
        grid = QGridLayout(host)
        for index, (name, preview) in enumerate(entries):
            button = QToolButton()
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIcon(QIcon(_pixmap(preview)))
            button.setIconSize(QSize(72, 72))
            button.setText(name)
            button.setToolTip(name)
            button.setFixedSize(108, 112)
            button.clicked.connect(lambda _checked=False, picked=name: self._choose(picked))
            grid.addWidget(button, index // 5, index % 5)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        layout.addWidget(scroll)

    def _choose(self, name: str) -> None:
        self.chosen = name
        self.accept()
