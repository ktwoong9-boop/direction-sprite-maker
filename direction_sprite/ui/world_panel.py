"""World tab: main map, transfers, music, protagonist, NPC dialogue, game test."""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.library import list_characters
from direction_sprite.npc import NPC_DIRECTION_LABELS, NPC_DIRECTIONS
from direction_sprite.ui.game_view import GameWindow, render_map_overview
from direction_sprite.world import MapTransfer, WorldData
from direction_sprite.world_library import (
    copy_music_into_world,
    delete_world,
    list_worlds,
    load_world,
    save_world,
    world_exists,
)
from direction_sprite.worldmap import GameMap, list_maps, load_map

MUSIC_FILTER = "Audio (*.mp3 *.wav *.ogg *.m4a *.flac)"


class MapGridPreview(QWidget):
    """Clickable overview of one map for placing transfers."""

    cell_clicked = pyqtSignal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(360, 360)
        self.setObjectName("frame")
        self._pixmap: QPixmap | None = None
        self._game_map: GameMap | None = None
        self._cell = 8
        self._transfers: set[tuple[int, int]] = set()
        self._selected: tuple[int, int] | None = None

    def set_map(
        self,
        game_map: GameMap | None,
        *,
        transfers: set[tuple[int, int]] | None = None,
        selected: tuple[int, int] | None = None,
    ) -> None:
        self._game_map = game_map
        self._transfers = set(transfers or ())
        self._selected = selected
        if game_map is None:
            self._pixmap = None
            self.update()
            return
        self._pixmap = render_map_overview(game_map, max_side=max(360, min(self.width(), self.height()) or 480))
        self._cell = max(4, self._pixmap.width() // max(1, game_map.width))
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._game_map is None or self._pixmap is None or event.button() != Qt.MouseButton.LeftButton:
            return
        ox = (self.width() - self._pixmap.width()) // 2
        oy = (self.height() - self._pixmap.height()) // 2
        x = int((event.position().x() - ox) // self._cell)
        y = int((event.position().y() - oy) // self._cell)
        if 0 <= x < self._game_map.width and 0 <= y < self._game_map.height:
            self._selected = (x, y)
            self.cell_clicked.emit(x, y)
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1b1b1e"))
        if self._pixmap is None:
            painter.setPen(QColor("#aaa"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "맵을 고르면 여기에 칸이 보입니다")
            painter.end()
            return
        ox = (self.width() - self._pixmap.width()) // 2
        oy = (self.height() - self._pixmap.height()) // 2
        painter.drawPixmap(ox, oy, self._pixmap)
        for x, y in self._transfers:
            painter.fillRect(
                ox + x * self._cell,
                oy + y * self._cell,
                self._cell,
                self._cell,
                QColor(255, 180, 40, 120),
            )
        if self._selected is not None:
            x, y = self._selected
            painter.setPen(QColor("#ffe08a"))
            painter.drawRect(ox + x * self._cell, oy + y * self._cell, self._cell - 1, self._cell - 1)
        painter.end()


class WorldPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._world = WorldData(name="")
        self._folder_name = ""
        self._maps: dict[str, GameMap] = {}
        self._current_map = ""
        self._selected_cell: tuple[int, int] | None = None
        self._game_window: GameWindow | None = None
        self._build()
        self.reload_lists()

    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter()
        root.addWidget(splitter)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setMinimumWidth(320)
        left_host = QWidget()
        left = QVBoxLayout(left_host)
        left.setContentsMargins(8, 8, 8, 8)

        file_box = QGroupBox("월드")
        file_form = QFormLayout(file_box)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("월드 이름")
        file_form.addRow("이름", self.name_edit)
        self.library_combo = QComboBox()
        file_form.addRow("보관함", self.library_combo)
        file_buttons = QHBoxLayout()
        self.save_button = QPushButton("저장")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self._save)
        self.load_button = QPushButton("불러오기")
        self.load_button.clicked.connect(self._load_selected)
        self.delete_button = QPushButton("삭제")
        self.delete_button.clicked.connect(self._delete_selected)
        file_buttons.addWidget(self.save_button)
        file_buttons.addWidget(self.load_button)
        file_buttons.addWidget(self.delete_button)
        file_form.addRow(file_buttons)
        left.addWidget(file_box)

        setup_box = QGroupBox("기본 설정")
        setup = QFormLayout(setup_box)
        self.main_map_combo = QComboBox()
        self.main_map_combo.setToolTip("테스트 시작 맵입니다. 고르면 가운데 미리보기에 바로 열리고 이동 칸을 찍을 수 있습니다.")
        self.main_map_combo.currentIndexChanged.connect(self._on_main_map_chosen)
        setup.addRow("메인 맵", self.main_map_combo)
        self.hero_combo = QComboBox()
        setup.addRow("주인공", self.hero_combo)
        left.addWidget(setup_box)

        map_box = QGroupBox("맵 · 음악")
        map_layout = QVBoxLayout(map_box)
        self.map_list = QListWidget()
        self.map_list.currentTextChanged.connect(self._on_map_selected)
        map_layout.addWidget(self.map_list)
        music_row = QHBoxLayout()
        self.music_label = QLabel("음악 없음")
        self.music_label.setWordWrap(True)
        music_row.addWidget(self.music_label, 1)
        self.music_button = QPushButton("음악 지정")
        self.music_button.clicked.connect(self._pick_music)
        self.music_clear_button = QPushButton("음악 지우기")
        self.music_clear_button.clicked.connect(self._clear_music)
        music_row.addWidget(self.music_button)
        music_row.addWidget(self.music_clear_button)
        map_layout.addLayout(music_row)
        refresh_maps = QPushButton("맵 목록 새로고침")
        refresh_maps.clicked.connect(self.reload_lists)
        map_layout.addWidget(refresh_maps)
        left.addWidget(map_box)

        self.test_button = QPushButton("게임 테스트")
        self.test_button.setObjectName("primary")
        self.test_button.setToolTip("별도 창에서 월드를 실행합니다. 칸을 밟으면 맵이 바뀌고, E로 대화합니다.")
        self.test_button.clicked.connect(self._test_game)
        left.addWidget(self.test_button)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(100)
        self.log.setPlaceholderText("월드 진행이 여기 표시됩니다.")
        left.addWidget(self.log)
        left.addStretch(1)
        left_scroll.setWidget(left_host)
        splitter.addWidget(left_scroll)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(8, 8, 8, 8)
        center_layout.addWidget(QLabel("맵 칸을 클릭해 이동 지점을 고르세요. 주황 칸은 이미 지정된 이동 지점입니다."))
        self.preview = MapGridPreview()
        self.preview.cell_clicked.connect(self._on_cell_clicked)
        center_layout.addWidget(self.preview, 1)
        splitter.addWidget(center)

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setMinimumWidth(300)
        right_host = QWidget()
        right = QVBoxLayout(right_host)
        right.setContentsMargins(8, 8, 8, 8)

        transfer_box = QGroupBox("이동 지점")
        transfer = QFormLayout(transfer_box)
        self.cell_label = QLabel("칸을 선택하세요")
        transfer.addRow("출발 칸", self.cell_label)
        self.to_map_combo = QComboBox()
        transfer.addRow("도착 맵", self.to_map_combo)
        self.to_x_edit = QLineEdit("0")
        self.to_y_edit = QLineEdit("0")
        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("X"))
        dest_row.addWidget(self.to_x_edit)
        dest_row.addWidget(QLabel("Y"))
        dest_row.addWidget(self.to_y_edit)
        transfer.addRow("도착 칸", dest_row)
        self.facing_combo = QComboBox()
        for code in NPC_DIRECTIONS:
            self.facing_combo.addItem(NPC_DIRECTION_LABELS.get(code, code), code)
        transfer.addRow("도착 방향", self.facing_combo)
        transfer_buttons = QHBoxLayout()
        self.set_transfer_button = QPushButton("이동 지정")
        self.set_transfer_button.clicked.connect(self._set_transfer)
        self.clear_transfer_button = QPushButton("이동 지우기")
        self.clear_transfer_button.clicked.connect(self._clear_transfer)
        transfer_buttons.addWidget(self.set_transfer_button)
        transfer_buttons.addWidget(self.clear_transfer_button)
        transfer.addRow(transfer_buttons)
        right.addWidget(transfer_box)

        dialogue_box = QGroupBox("NPC 대화")
        dialogue_layout = QVBoxLayout(dialogue_box)
        self.npc_list = QListWidget()
        self.npc_list.currentRowChanged.connect(self._on_npc_selected)
        dialogue_layout.addWidget(self.npc_list)
        self.dialogue_edit = QPlainTextEdit()
        self.dialogue_edit.setPlaceholderText("한 줄에 대사 한 줄. 비우면 필드처럼 기본 대사를 씁니다.")
        dialogue_layout.addWidget(self.dialogue_edit)
        self.save_dialogue_button = QPushButton("대사 저장")
        self.save_dialogue_button.clicked.connect(self._save_dialogue)
        dialogue_layout.addWidget(self.save_dialogue_button)
        right.addWidget(dialogue_box)
        right.addStretch(1)
        right_scroll.setWidget(right_host)
        splitter.addWidget(right_scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([340, 520, 320])

    def append_log(self, message: str) -> None:
        self.log.appendPlainText(message)

    def reload_lists(self) -> None:
        maps = list_maps()
        heroes = list_characters()
        current_main = str(self.main_map_combo.currentData() or self._world.main_map)
        current_hero = str(self.hero_combo.currentData() or self._world.protagonist)
        current_to = str(self.to_map_combo.currentData() or "")
        current_map = self._current_map

        self.main_map_combo.blockSignals(True)
        self.main_map_combo.clear()
        self.main_map_combo.addItem("선택", "")
        for name in maps:
            self.main_map_combo.addItem(name, name)
        index = self.main_map_combo.findData(current_main)
        if index >= 0:
            self.main_map_combo.setCurrentIndex(index)
        self.main_map_combo.blockSignals(False)

        self.hero_combo.clear()
        self.hero_combo.addItem("선택", "")
        for name in heroes:
            self.hero_combo.addItem(name, name)
        index = self.hero_combo.findData(current_hero)
        if index >= 0:
            self.hero_combo.setCurrentIndex(index)

        self.to_map_combo.clear()
        self.to_map_combo.addItem("선택", "")
        for name in maps:
            self.to_map_combo.addItem(name, name)
        index = self.to_map_combo.findData(current_to)
        if index >= 0:
            self.to_map_combo.setCurrentIndex(index)

        self.map_list.clear()
        for name in maps:
            self.map_list.addItem(name)
        focus = current_map or str(self.main_map_combo.currentData() or self._world.main_map or "")
        if focus:
            matches = self.map_list.findItems(focus, Qt.MatchFlag.MatchExactly)
            if matches:
                self.map_list.setCurrentItem(matches[0])
            else:
                self._show_map(focus)

        self.library_combo.clear()
        worlds = list_worlds()
        if not worlds:
            self.library_combo.addItem("저장한 월드 없음", "")
            self.load_button.setEnabled(False)
            self.delete_button.setEnabled(False)
        else:
            self.load_button.setEnabled(True)
            self.delete_button.setEnabled(True)
            for name in worlds:
                self.library_combo.addItem(name, name)
            if self._world.name:
                index = self.library_combo.findData(self._world.name)
                if index >= 0:
                    self.library_combo.setCurrentIndex(index)

    def _sync_world_from_form(self) -> None:
        self._world.name = self.name_edit.text().strip() or self._world.name
        self._world.main_map = str(self.main_map_combo.currentData() or "")
        self._world.protagonist = str(self.hero_combo.currentData() or "")

    def _save(self) -> None:
        self._sync_world_from_form()
        if not self._world.name.strip():
            QMessageBox.information(self, "월드", "월드 이름을 입력하세요.")
            return
        if world_exists(self._world.name) and self._world.name != self._folder_name:
            answer = QMessageBox.question(self, "월드 저장", f"'{self._world.name}' 월드를 덮어쓸까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            folder = save_world(self._world)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "월드 저장", str(exc))
            return
        self._folder_name = self._world.name
        self.reload_lists()
        self.append_log(f"월드 저장: {folder}")

    def _load_selected(self) -> None:
        name = str(self.library_combo.currentData() or "")
        if not name:
            return
        try:
            world = load_world(name)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "월드", str(exc))
            return
        self._world = world
        self._folder_name = world.name
        self.name_edit.setText(world.name)
        self.reload_lists()
        index = self.main_map_combo.findData(world.main_map)
        if index >= 0:
            self.main_map_combo.setCurrentIndex(index)
        index = self.hero_combo.findData(world.protagonist)
        if index >= 0:
            self.hero_combo.setCurrentIndex(index)
        if world.main_map:
            matches = self.map_list.findItems(world.main_map, Qt.MatchFlag.MatchExactly)
            if matches:
                self.map_list.setCurrentItem(matches[0])
        self.append_log(f"월드를 불러왔습니다: {world.name}")

    def _delete_selected(self) -> None:
        name = str(self.library_combo.currentData() or "")
        if not name:
            return
        answer = QMessageBox.question(self, "월드 삭제", f"'{name}' 월드를 삭제할까요?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_world(name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "월드 삭제", str(exc))
            return
        if self._world.name == name:
            self._world = WorldData(name="")
            self._folder_name = ""
            self.name_edit.clear()
        self.reload_lists()
        self.append_log(f"월드 삭제: {name}")

    def _on_main_map_chosen(self, *_args) -> None:
        name = str(self.main_map_combo.currentData() or "").strip()
        self._world.main_map = name
        if not name:
            return
        matches = self.map_list.findItems(name, Qt.MatchFlag.MatchExactly)
        if matches:
            if self.map_list.currentItem() is matches[0]:
                self._show_map(name)
            else:
                self.map_list.setCurrentItem(matches[0])
        else:
            self._show_map(name)

    def _on_map_selected(self, name: str) -> None:
        self._show_map(name.strip())

    def _show_map(self, name: str) -> None:
        self._current_map = name
        self._selected_cell = None
        self.cell_label.setText("칸을 선택하세요")
        if not name:
            self.preview.set_map(None)
            self.music_label.setText("음악 없음")
            self.npc_list.clear()
            return
        try:
            game_map = self._maps.get(name) or load_map(name)
            game_map.ensure_npc_uids()
            self._maps[name] = game_map
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "월드", str(exc))
            return
        transfers = {
            (item.from_x, item.from_y)
            for item in self._world.transfers
            if item.from_map == name
        }
        self.preview.set_map(game_map, transfers=transfers)
        music = self._world.music_for(name)
        self.music_label.setText(music or "음악 없음")
        self._fill_npc_list(game_map)

    def _fill_npc_list(self, game_map: GameMap) -> None:
        self.npc_list.clear()
        self.dialogue_edit.clear()
        for placed in game_map.npc_placements:
            npc = game_map.npc_defs[placed.npc_id - 1] if 0 < placed.npc_id <= len(game_map.npc_defs) else None
            label = f"{npc.name if npc else 'NPC'} @ ({placed.x},{placed.y}) · uid {placed.uid}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, placed.uid)
            self.npc_list.addItem(item)

    def _on_cell_clicked(self, x: int, y: int) -> None:
        self._selected_cell = (x, y)
        self.cell_label.setText(f"{self._current_map} · ({x}, {y})")
        transfer = self._world.transfer_at(self._current_map, x, y)
        if transfer is None:
            self.to_x_edit.setText(str(x))
            self.to_y_edit.setText(str(y))
            return
        index = self.to_map_combo.findData(transfer.to_map)
        if index >= 0:
            self.to_map_combo.setCurrentIndex(index)
        self.to_x_edit.setText(str(transfer.to_x))
        self.to_y_edit.setText(str(transfer.to_y))
        facing = self.facing_combo.findData(transfer.facing)
        if facing >= 0:
            self.facing_combo.setCurrentIndex(facing)

    def _set_transfer(self) -> None:
        if not self._current_map or self._selected_cell is None:
            QMessageBox.information(self, "월드", "출발 맵의 칸을 먼저 고르세요.")
            return
        to_map = str(self.to_map_combo.currentData() or "")
        if not to_map:
            QMessageBox.information(self, "월드", "도착 맵을 고르세요.")
            return
        try:
            to_x = int(self.to_x_edit.text().strip())
            to_y = int(self.to_y_edit.text().strip())
        except ValueError:
            QMessageBox.information(self, "월드", "도착 칸 좌표는 숫자여야 합니다.")
            return
        x, y = self._selected_cell
        self._world.set_transfer(
            MapTransfer(
                from_map=self._current_map,
                from_x=x,
                from_y=y,
                to_map=to_map,
                to_x=to_x,
                to_y=to_y,
                facing=str(self.facing_combo.currentData() or "S"),
            )
        )
        self._refresh_preview_transfers()
        self.append_log(f"이동: {self._current_map}({x},{y}) → {to_map}({to_x},{to_y})")

    def _clear_transfer(self) -> None:
        if not self._current_map or self._selected_cell is None:
            return
        x, y = self._selected_cell
        self._world.remove_transfer(self._current_map, x, y)
        self._refresh_preview_transfers()
        self.append_log(f"이동 지점 삭제: {self._current_map}({x},{y})")

    def _refresh_preview_transfers(self) -> None:
        game_map = self._maps.get(self._current_map)
        if game_map is None:
            return
        transfers = {
            (item.from_x, item.from_y)
            for item in self._world.transfers
            if item.from_map == self._current_map
        }
        self.preview.set_map(game_map, transfers=transfers, selected=self._selected_cell)

    def _pick_music(self) -> None:
        if not self._current_map:
            QMessageBox.information(self, "월드", "맵을 먼저 고르세요.")
            return
        self._sync_world_from_form()
        if not self._world.name.strip():
            QMessageBox.information(self, "월드", "음악을 넣으려면 먼저 월드 이름을 정하고 저장하세요.")
            return
        if not world_exists(self._world.name):
            try:
                save_world(self._world)
                self._folder_name = self._world.name
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "월드", str(exc))
                return
        path, _selected = QFileDialog.getOpenFileName(self, "맵 배경음악", "", MUSIC_FILTER)
        if not path:
            return
        try:
            relative = copy_music_into_world(self._world.name, Path(path))
            self._world.set_music(self._current_map, relative)
            save_world(self._world)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "월드", str(exc))
            return
        self.music_label.setText(relative)
        self.append_log(f"{self._current_map} 음악: {relative}")

    def _clear_music(self) -> None:
        if not self._current_map:
            return
        self._world.set_music(self._current_map, "")
        self.music_label.setText("음악 없음")
        self.append_log(f"{self._current_map} 음악을 지웠습니다.")

    def _on_npc_selected(self, row: int) -> None:
        item = self.npc_list.item(row)
        if item is None or not self._current_map:
            self.dialogue_edit.clear()
            return
        uid = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        lines = self._world.dialogue_for(self._current_map, uid)
        self.dialogue_edit.setPlainText("\n".join(lines))

    def _save_dialogue(self) -> None:
        item = self.npc_list.currentItem()
        if item is None or not self._current_map:
            QMessageBox.information(self, "월드", "NPC를 먼저 고르세요.")
            return
        uid = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        lines = self.dialogue_edit.toPlainText().splitlines()
        self._world.set_dialogue(self._current_map, uid, lines)
        self.append_log(f"대사 저장: {self._current_map} uid {uid} ({len([line for line in lines if line.strip()])}줄)")

    def _test_game(self) -> None:
        self._sync_world_from_form()
        if not self._world.main_map.strip():
            QMessageBox.information(self, "게임 테스트", "메인 맵을 지정하세요.")
            return
        if not self._world.protagonist.strip():
            QMessageBox.information(self, "게임 테스트", "주인공 캐릭터를 지정하세요.")
            return
        if not self._world.name.strip():
            self._world.name = "테스트"
        try:
            # Persist so music paths resolve under the world folder.
            if not world_exists(self._world.name):
                save_world(self._world)
                self._folder_name = self._world.name
                self.reload_lists()
            else:
                save_world(self._world)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "게임 테스트", str(exc))
            return
        if self._game_window is not None:
            self._game_window.close()
        self._game_window = GameWindow(self._world, world_name=self._world.name, parent=self)
        self._game_window.show()
        self.append_log(f"게임 테스트 창을 열었습니다: {self._world.name}")
