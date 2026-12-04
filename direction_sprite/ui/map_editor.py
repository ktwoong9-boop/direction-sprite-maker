"""Paint a walkable RPG map with one or more 16-tile ground brushes."""

from __future__ import annotations

import json

from PIL import Image
from PyQt6.QtCore import QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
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

from direction_sprite.structure_library import (
    list_saved_structures,
    load_saved_structure,
    update_saved_mask,
)
from direction_sprite.ui.footprint_grid import FootprintGrid
from direction_sprite.tileset_library import list_saved_tilesets, load_saved_tileset
from direction_sprite.worldmap import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    GameMap,
    list_maps,
    load_map,
    map_exists,
    save_map,
)

BRUSHES = (
    ("floor", "바닥 칠하기"),
    ("erase", "바닥 지우기"),
    ("prop", "구조물 놓기"),
    ("prop_move", "구조물 이동"),
    ("prop_erase", "구조물 지우기"),
    ("walk", "걸을 수 있음"),
    ("block", "막힘"),
    ("start", "시작 위치"),
)
FLOOR_BRUSHES = {"floor", "erase"}
PROP_BRUSHES = {"prop", "prop_move", "prop_erase"}


class MapCanvas(QWidget):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._map: GameMap | None = None
        self._pixmaps: list[list[QPixmap]] = []
        self._prop_pixmaps: list[list[QPixmap]] = []
        self._brush = "floor"
        self._terrain_id = 1
        self._prop_id = 0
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
        self._resize()
        self.update()

    def set_terrain(self, terrain_id: int) -> None:
        self._terrain_id = terrain_id

    def set_prop(self, prop_id: int) -> None:
        self._prop_id = prop_id

    def set_brush(self, brush: str) -> None:
        self._brush = brush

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
        if game_map is not None and any(len(prop.frames) > 1 for prop in game_map.props):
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
        size = game_map.tile_size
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
        painter.setPen(QColor(255, 255, 255, 40))
        for x in range(first_x, last_x + 2):
            painter.drawLine(x * size, first_y * size, x * size, (last_y + 1) * size)
        for y in range(first_y, last_y + 2):
            painter.drawLine(first_x * size, y * size, (last_x + 1) * size, y * size)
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
            painter.drawPixmap(
                QRect(left * size, top * size, prop.width_tiles * size, prop.height_tiles * size),
                frames[frame_index],
            )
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
        painter.setPen(QPen(color, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(left * size, top * size, prop.width_tiles * size, prop.height_tiles * size)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.setFocus()
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton and self._brush in {"prop", "prop_move", "prop_erase"}:
            self._delete_at(point)
        elif event.button() == Qt.MouseButton.LeftButton and self._brush == "prop_move":
            self._begin_carry(point)
        elif event.button() == Qt.MouseButton.LeftButton:
            self._last = None
            self._apply(point)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover = self._cell_at(event.position().toPoint())
        if self._carry is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._preview_carry(self._hover)
        elif event.buttons() & Qt.MouseButton.LeftButton and self._brush != "prop_move":
            self._apply(event.position().toPoint())
        else:
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._carry is not None:
            self._finish_carry()
        self._last = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if (
            event.key() in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace}
            and self._brush in PROP_BRUSHES
            and self._hover is not None
        ):
            self._delete_at(QPoint(self._hover[0] * self._tile_size(), self._hover[1] * self._tile_size()))
            return
        super().keyPressEvent(event)

    def _tile_size(self) -> int:
        return self._map.tile_size if self._map is not None else 48

    def _cell_at(self, point: QPoint) -> tuple[int, int] | None:
        game_map = self._map
        if game_map is None:
            return None
        x = point.x() // game_map.tile_size
        y = point.y() // game_map.tile_size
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

    def _apply(self, point: QPoint) -> None:
        game_map = self._map
        if game_map is None:
            return
        x = point.x() // game_map.tile_size
        y = point.y() // game_map.tile_size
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
        self.setFixedSize(game_map.width * game_map.tile_size, game_map.height * game_map.tile_size)


class MapEditor(QWidget):
    test_requested = pyqtSignal(object)
    saved = pyqtSignal(str)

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
        if game_map.terrains:
            self._enter_terrain(len(game_map.terrains))
        elif game_map.props:
            self._enter_prop(len(game_map.props))
        self.width_spin.setValue(game_map.width)
        self.height_spin.setValue(game_map.height)
        if game_map.name:
            self.name_edit.setText(game_map.name)
        self._reload_maps(game_map.name)
        self._sync_label()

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
        layout = QVBoxLayout(self)
        self.canvas = MapCanvas()
        tools = QHBoxLayout()
        self.brush_combo = QComboBox()
        for brush, label in BRUSHES:
            self.brush_combo.addItem(label, brush)
        self.brush_combo.currentIndexChanged.connect(self._on_brush)
        self.brush_combo.setToolTip(
            "구조물 이동은 놓은 구조물을 끌어 다른 칸에 둡니다. "
            "구조물 지우기, 오른쪽 클릭, Delete 키로 맵에서 지웁니다."
        )
        tools.addWidget(self.brush_combo)
        self.load_tileset_button = QPushButton("타일셋 불러오기")
        self.load_tileset_button.clicked.connect(self._load_tileset)
        tools.addWidget(self.load_tileset_button)
        self.load_structure_button = QPushButton("구조물 불러오기")
        self.load_structure_button.clicked.connect(self._load_structure)
        tools.addWidget(self.load_structure_button)
        self.remove_tileset_button = QPushButton("타일셋 빼기")
        self.remove_tileset_button.setToolTip("맵에 불러 둔 타일셋을 뺍니다. 그 타일셋으로 칠한 바닥도 지워집니다.")
        self.remove_tileset_button.clicked.connect(self._remove_tileset)
        tools.addWidget(self.remove_tileset_button)
        self.remove_structure_button = QPushButton("구조물 빼기")
        self.remove_structure_button.setToolTip("맵에 불러 둔 구조물을 뺍니다. 맵에 놓은 복사본도 지워집니다.")
        self.remove_structure_button.clicked.connect(self._remove_structure)
        tools.addWidget(self.remove_structure_button)
        self.collision_check = QCheckBox("충돌 표시")
        self.collision_check.setChecked(True)
        self.collision_check.toggled.connect(self.canvas.set_show_collision)
        tools.addWidget(self.collision_check)
        tools.addStretch(1)
        layout.addLayout(tools)

        self.palette_group = QButtonGroup(self)
        self.palette_group.setExclusive(True)
        self.palette_group.idClicked.connect(self._select_terrain)
        self.palette_host = QWidget()
        self.palette_layout = QHBoxLayout(self.palette_host)
        self.palette_layout.setContentsMargins(4, 4, 4, 4)
        self.palette_host.setStyleSheet(
            "QToolButton { border: 2px solid #3a3a3a; border-radius: 4px; background: #1b1b1e; }"
            "QToolButton:checked { border: 2px solid #f2c14e; }"
        )
        self.palette_scroll = QScrollArea()
        self.palette_scroll.setWidgetResizable(True)
        self.palette_scroll.setFixedHeight(92)
        self.palette_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.palette_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.palette_scroll.setWidget(self.palette_host)
        layout.addWidget(self.palette_scroll)
        self._fill_icons(0)

        self.prop_group = QButtonGroup(self)
        self.prop_group.setExclusive(True)
        self.prop_group.idClicked.connect(self._select_prop)
        self.prop_host = QWidget()
        self.prop_layout = QHBoxLayout(self.prop_host)
        self.prop_layout.setContentsMargins(4, 4, 4, 4)
        self.prop_host.setStyleSheet(
            "QToolButton { border: 2px solid #3a3a3a; border-radius: 4px; background: #1b1b1e; }"
            "QToolButton:checked { border: 2px solid #8fd18f; }"
        )
        self.prop_scroll = QScrollArea()
        self.prop_scroll.setWidgetResizable(True)
        self.prop_scroll.setFixedHeight(92)
        self.prop_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.prop_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.prop_scroll.setWidget(self.prop_host)
        layout.addWidget(self.prop_scroll)
        mask_row = QHBoxLayout()
        mask_row.addWidget(QLabel("선택 구조물 통과"))
        self.block_grid = FootprintGrid()
        self.block_grid.changed.connect(self._apply_prop_mask)
        mask_row.addWidget(self.block_grid)
        self.mask_save_button = QPushButton("막힘을 보관함에 저장")
        self.mask_save_button.clicked.connect(self._save_prop_mask)
        self.mask_save_button.setEnabled(False)
        mask_row.addWidget(self.mask_save_button)
        mask_row.addStretch(1)
        layout.addLayout(mask_row)
        self._fill_prop_icons(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setWidget(self.canvas)
        layout.addWidget(scroll, 1)

        size_row = QHBoxLayout()
        self.width_spin = QSpinBox()
        self.height_spin = QSpinBox()
        for spin, value in ((self.width_spin, DEFAULT_WIDTH), (self.height_spin, DEFAULT_HEIGHT)):
            spin.setRange(8, 128)
            spin.setValue(value)
        self.resize_button = QPushButton("크기 적용")
        self.resize_button.clicked.connect(self._resize_map)
        size_row.addWidget(QLabel("가로"))
        size_row.addWidget(self.width_spin)
        size_row.addWidget(QLabel("세로"))
        size_row.addWidget(self.height_spin)
        size_row.addWidget(self.resize_button)
        size_row.addStretch(1)
        layout.addLayout(size_row)

        open_row = QHBoxLayout()
        self.map_combo = QComboBox()
        self.open_button = QPushButton("맵 열기")
        self.open_button.clicked.connect(self._open_saved)
        self.new_map_button = QPushButton("새 맵")
        self.new_map_button.clicked.connect(self._new_map)
        self.reset_loaded_button = QPushButton("불러온 것 비우기")
        self.reset_loaded_button.setToolTip("이 맵에 불러 둔 타일셋과 구조물, 칠한 바닥, 놓은 구조물을 비웁니다. 맵 크기는 유지됩니다.")
        self.reset_loaded_button.clicked.connect(self._reset_loaded)
        open_row.addWidget(self.map_combo, 1)
        open_row.addWidget(self.open_button)
        open_row.addWidget(self.new_map_button)
        open_row.addWidget(self.reset_loaded_button)
        layout.addLayout(open_row)
        self._reload_maps()

        save_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("맵 이름")
        self.save_button = QPushButton("맵 저장")
        self.save_button.clicked.connect(self._save)
        self.test_button = QPushButton("필드에서 시험")
        self.test_button.clicked.connect(self._test)
        save_row.addWidget(self.name_edit, 1)
        save_row.addWidget(self.save_button)
        save_row.addWidget(self.test_button)
        layout.addLayout(save_row)

        self.summary = QLabel(
            "「구조물 불러오기」의 아이콘을 고른 뒤 구조물 놓기로 칸 위에 올립니다. "
            "이미 놓인 구조물과 이미 칠한 바닥은 다른 것을 불러도 바뀌지 않습니다."
        )
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.canvas.changed.connect(self._sync_label)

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
        return bool(game_map.terrains or game_map.props or any(game_map.corners))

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
        )
        self.canvas.set_map(game_map)
        self._fill_prop_icons(prop_id)
        self._enter_prop(prop_id)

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
            self.prop_layout.addWidget(QLabel("불러온 구조물이 없습니다"))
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
            self.prop_layout.addWidget(button)
        self.prop_layout.addStretch(1)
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
            self.palette_layout.addWidget(QLabel("불러온 타일셋이 없습니다"))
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
            self.palette_layout.addWidget(button)
        self.palette_layout.addStretch(1)
        self._check_group(self.palette_group, chosen)
        self.canvas.set_terrain(chosen)

    def _select_terrain(self, terrain_id: int) -> None:
        self._enter_terrain(terrain_id)

    def _enter_terrain(self, terrain_id: int) -> None:
        self._clear_group(self.prop_group)
        self.canvas.set_prop(0)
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
        self.canvas.set_terrain(0)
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
            self.canvas.set_prop(0)
            self._sync_mask_grid(0)
            if self.palette_group.checkedId() < 1 and game_map is not None and game_map.terrains:
                terrain_id = len(game_map.terrains)
                self._check_group(self.palette_group, terrain_id)
                self.canvas.set_terrain(terrain_id)
        elif brush in PROP_BRUSHES:
            self._clear_group(self.palette_group)
            self.canvas.set_terrain(0)
            if self.prop_group.checkedId() < 1 and game_map is not None and game_map.props:
                prop_id = len(game_map.props)
                self._check_group(self.prop_group, prop_id)
                self.canvas.set_prop(prop_id)
                self._sync_mask_grid(prop_id)

    def _reload_maps(self, select: str | None = None) -> None:
        current = select or str(self.map_combo.currentData() or "")
        self.map_combo.blockSignals(True)
        self.map_combo.clear()
        names = list_maps()
        if not names:
            self.map_combo.addItem("저장된 맵 없음", "")
            self.open_button.setEnabled(False)
        else:
            self.open_button.setEnabled(True)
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


def _pixmap(image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())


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
