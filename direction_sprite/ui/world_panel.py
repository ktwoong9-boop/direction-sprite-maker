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
from direction_sprite.world import (
    SPEAKER_HERO,
    SPEAKER_NPC,
    DialogueBeat,
    DialogueBranch,
    MapTransfer,
    WorldData,
    _clone_beats,
    opposite_facing,
    script_line_count,
)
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

    def __init__(self, *, empty_hint: str = "맵을 고르세요") -> None:
        super().__init__()
        self.setMinimumSize(280, 280)
        self.setObjectName("frame")
        self._empty_hint = empty_hint
        self._pixmap: QPixmap | None = None
        self._game_map: GameMap | None = None
        self._cell = 8
        self._markers: set[tuple[int, int]] = set()
        self._selected: tuple[int, int] | None = None
        self._marker_color = QColor(255, 180, 40, 130)
        self._select_color = QColor("#ffe08a")

    def set_colors(self, *, marker: QColor | None = None, select: QColor | None = None) -> None:
        if marker is not None:
            self._marker_color = marker
        if select is not None:
            self._select_color = select

    def set_map(
        self,
        game_map: GameMap | None,
        *,
        markers: set[tuple[int, int]] | None = None,
        selected: tuple[int, int] | None = None,
    ) -> None:
        self._game_map = game_map
        self._markers = set(markers or ())
        self._selected = selected
        if game_map is None:
            self._pixmap = None
            self.update()
            return
        side = max(280, min(self.width(), self.height()) or 360)
        self._pixmap = render_map_overview(game_map, max_side=side)
        self._cell = max(4, self._pixmap.width() // max(1, game_map.width))
        self.update()

    def select_cell(self, cell: tuple[int, int] | None) -> None:
        self._selected = cell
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
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._empty_hint)
            painter.end()
            return
        ox = (self.width() - self._pixmap.width()) // 2
        oy = (self.height() - self._pixmap.height()) // 2
        painter.drawPixmap(ox, oy, self._pixmap)
        for x, y in self._markers:
            painter.fillRect(
                ox + x * self._cell,
                oy + y * self._cell,
                self._cell,
                self._cell,
                self._marker_color,
            )
        if self._selected is not None:
            x, y = self._selected
            painter.setPen(self._select_color)
            painter.drawRect(ox + x * self._cell, oy + y * self._cell, self._cell - 1, self._cell - 1)
        painter.end()


class WorldPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._world = WorldData(name="")
        self._folder_name = ""
        self._maps: dict[str, GameMap] = {}
        self._from_map = ""
        self._to_map = ""
        self._from_cell: tuple[int, int] | None = None
        self._to_cell: tuple[int, int] | None = None
        self._game_window: GameWindow | None = None
        self._dialogue_beats: list[DialogueBeat] = []
        self._dialogue_index = -1
        self._branch_path: list[tuple[int, int]] = []
        self._branch_index = -1
        self._loading_dialogue = False
        self._build()
        self.reload_lists()

    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter()
        root.addWidget(splitter)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setMinimumWidth(340)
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
        self.main_map_combo.setToolTip("테스트 시작 맵입니다. 고르면 왼쪽(출발) 맵으로 열립니다.")
        self.main_map_combo.currentIndexChanged.connect(self._on_main_map_chosen)
        setup.addRow("메인 맵", self.main_map_combo)
        self.hero_combo = QComboBox()
        setup.addRow("주인공", self.hero_combo)
        left.addWidget(setup_box)

        music_box = QGroupBox("출발 맵 음악")
        music_layout = QVBoxLayout(music_box)
        self.music_label = QLabel("음악 없음")
        self.music_label.setWordWrap(True)
        music_layout.addWidget(self.music_label)
        music_row = QHBoxLayout()
        self.music_button = QPushButton("음악 지정")
        self.music_button.clicked.connect(self._pick_music)
        self.music_clear_button = QPushButton("지우기")
        self.music_clear_button.clicked.connect(self._clear_music)
        music_row.addWidget(self.music_button)
        music_row.addWidget(self.music_clear_button)
        music_layout.addLayout(music_row)
        left.addWidget(music_box)

        dialogue_box = QGroupBox("출발 맵 NPC 대화")
        dialogue_layout = QVBoxLayout(dialogue_box)
        self.npc_list = QListWidget()
        self.npc_list.setFixedHeight(72)
        self.npc_list.currentRowChanged.connect(self._on_npc_selected)
        dialogue_layout.addWidget(self.npc_list)
        self.dialogue_path_label = QLabel("대화 순서")
        dialogue_layout.addWidget(self.dialogue_path_label)
        self.script_list = QListWidget()
        self.script_list.setFixedHeight(88)
        self.script_list.currentRowChanged.connect(self._on_beat_selected)
        dialogue_layout.addWidget(self.script_list)
        speaker_row = QHBoxLayout()
        speaker_row.addWidget(QLabel("말하는 사람"))
        self.speaker_combo = QComboBox()
        self.speaker_combo.addItem("NPC", SPEAKER_NPC)
        self.speaker_combo.addItem("주인공", SPEAKER_HERO)
        self.speaker_combo.currentIndexChanged.connect(self._on_speaker_changed)
        speaker_row.addWidget(self.speaker_combo, 1)
        dialogue_layout.addLayout(speaker_row)
        self.beat_text = QPlainTextEdit()
        self.beat_text.setPlaceholderText("대사를 적으세요")
        self.beat_text.setFixedHeight(64)
        self.beat_text.textChanged.connect(self._commit_current_beat)
        dialogue_layout.addWidget(self.beat_text)
        add_row = QHBoxLayout()
        self.add_beat_button = QPushButton("다음 대사 추가")
        self.add_beat_button.clicked.connect(self._add_dialogue_beat)
        add_row.addWidget(self.add_beat_button)
        dialogue_layout.addLayout(add_row)
        move_row = QHBoxLayout()
        self.beat_up_button = QPushButton("위로")
        self.beat_up_button.clicked.connect(lambda: self._move_dialogue_beat(-1))
        self.beat_down_button = QPushButton("아래로")
        self.beat_down_button.clicked.connect(lambda: self._move_dialogue_beat(1))
        self.remove_beat_button = QPushButton("삭제")
        self.remove_beat_button.clicked.connect(self._remove_dialogue_beat)
        move_row.addWidget(self.beat_up_button)
        move_row.addWidget(self.beat_down_button)
        move_row.addWidget(self.remove_beat_button)
        dialogue_layout.addLayout(move_row)
        dialogue_layout.addWidget(QLabel("이 대사 다음 답변 (여러 개 가능)"))
        self.branch_list = QListWidget()
        self.branch_list.setFixedHeight(72)
        self.branch_list.currentRowChanged.connect(self._on_branch_selected)
        dialogue_layout.addWidget(self.branch_list)
        self.branch_text = QLineEdit()
        self.branch_text.setPlaceholderText("주인공 답변")
        self.branch_text.editingFinished.connect(self._commit_current_branch)
        dialogue_layout.addWidget(self.branch_text)
        branch_buttons = QHBoxLayout()
        self.add_branch_button = QPushButton("답변 추가")
        self.add_branch_button.clicked.connect(self._add_dialogue_branch)
        self.open_branch_button = QPushButton("이 답의 대화 열기")
        self.open_branch_button.clicked.connect(self._open_dialogue_branch)
        self.remove_branch_button = QPushButton("답변 삭제")
        self.remove_branch_button.clicked.connect(self._remove_dialogue_branch)
        branch_buttons.addWidget(self.add_branch_button)
        branch_buttons.addWidget(self.open_branch_button)
        branch_buttons.addWidget(self.remove_branch_button)
        dialogue_layout.addLayout(branch_buttons)
        self.back_branch_button = QPushButton("이전 대화로")
        self.back_branch_button.clicked.connect(self._close_dialogue_branch)
        dialogue_layout.addWidget(self.back_branch_button)
        self.save_dialogue_button = QPushButton("대사 저장")
        self.save_dialogue_button.clicked.connect(self._save_dialogue)
        dialogue_layout.addWidget(self.save_dialogue_button)
        left.addWidget(dialogue_box)

        self.test_button = QPushButton("게임 테스트")
        self.test_button.setObjectName("primary")
        self.test_button.clicked.connect(self._test_game)
        left.addWidget(self.test_button)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(90)
        self.log.setPlaceholderText("월드 진행이 여기 표시됩니다.")
        left.addWidget(self.log)
        left.addStretch(1)
        left_scroll.setWidget(left_host)
        splitter.addWidget(left_scroll)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(8, 8, 8, 8)
        hint = QLabel(
            "왼쪽·오른쪽 맵에서 칸을 하나씩 누르면 서로 오갈 수 있게 양방향으로 연결됩니다. "
            "다른 맵과도 이어서 연결하려면 「다른 맵 연결 추가」로 도착 맵을 바꾼 뒤 칸을 다시 찍으세요. "
            "주황=이 맵의 이동 칸, 초록=상대 맵의 이동 칸."
        )
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        center_layout.addWidget(hint)

        maps_row = QSplitter()
        from_box = QGroupBox("여기서 (출발)")
        from_layout = QVBoxLayout(from_box)
        self.from_map_combo = QComboBox()
        self.from_map_combo.currentIndexChanged.connect(self._on_from_map_chosen)
        from_layout.addWidget(self.from_map_combo)
        self.from_preview = MapGridPreview(empty_hint="출발 맵을 고르세요")
        self.from_preview.set_colors(marker=QColor(255, 180, 40, 130), select=QColor("#ffe08a"))
        self.from_preview.cell_clicked.connect(self._on_from_cell)
        from_layout.addWidget(self.from_preview, 1)
        self.from_cell_label = QLabel("출발 칸: (없음)")
        from_layout.addWidget(self.from_cell_label)
        maps_row.addWidget(from_box)

        to_box = QGroupBox("여기로 (도착)")
        to_layout = QVBoxLayout(to_box)
        self.to_map_combo = QComboBox()
        self.to_map_combo.currentIndexChanged.connect(self._on_to_map_chosen)
        to_layout.addWidget(self.to_map_combo)
        self.to_preview = MapGridPreview(empty_hint="도착 맵을 고르세요")
        self.to_preview.set_colors(marker=QColor(80, 200, 120, 130), select=QColor("#8cffb0"))
        self.to_preview.cell_clicked.connect(self._on_to_cell)
        to_layout.addWidget(self.to_preview, 1)
        self.to_cell_label = QLabel("도착 칸: (없음)")
        to_layout.addWidget(self.to_cell_label)
        maps_row.addWidget(to_box)
        maps_row.setStretchFactor(0, 1)
        maps_row.setStretchFactor(1, 1)
        center_layout.addWidget(maps_row, 1)

        link_row = QHBoxLayout()
        self.link_label = QLabel("연결: (아직 없음)")
        self.link_label.setWordWrap(True)
        link_row.addWidget(self.link_label, 1)
        self.facing_combo = QComboBox()
        for code in NPC_DIRECTIONS:
            self.facing_combo.addItem(f"이쪽→상대 방향 {NPC_DIRECTION_LABELS.get(code, code)}", code)
        self.facing_combo.currentIndexChanged.connect(self._on_facing_changed)
        link_row.addWidget(self.facing_combo)
        self.add_link_button = QPushButton("다른 맵 연결 추가")
        self.add_link_button.setToolTip(
            "지금 고른 칸은 두고, 오른쪽 도착 맵만 비운 뒤 새 맵을 고르게 합니다. "
            "새 맵에서 칸을 누르면 추가 양방향 연결이 생깁니다."
        )
        self.add_link_button.clicked.connect(self._start_another_link)
        link_row.addWidget(self.add_link_button)
        self.clear_transfer_button = QPushButton("이 칸 연결 지우기")
        self.clear_transfer_button.setToolTip("선택한 칸의 양방향 연결을 모두 지웁니다.")
        self.clear_transfer_button.clicked.connect(self._clear_transfer)
        link_row.addWidget(self.clear_transfer_button)
        center_layout.addLayout(link_row)

        linked_row = QHBoxLayout()
        linked_row.addWidget(QLabel("연결된 맵:"))
        self.linked_maps_label = QLabel("(없음)")
        self.linked_maps_label.setWordWrap(True)
        linked_row.addWidget(self.linked_maps_label, 1)
        center_layout.addLayout(linked_row)

        self.transfer_list = QListWidget()
        self.transfer_list.setMaximumHeight(120)
        self.transfer_list.itemClicked.connect(self._on_transfer_list_clicked)
        center_layout.addWidget(QLabel("양방향 연결 목록 (클릭하면 양쪽 칸으로 이동)"))
        center_layout.addWidget(self.transfer_list)
        splitter.addWidget(center)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 900])

    def append_log(self, message: str) -> None:
        self.log.appendPlainText(message)

    def reload_lists(self) -> None:
        maps = list_maps()
        heroes = list_characters()
        current_main = str(self.main_map_combo.currentData() or self._world.main_map)
        current_hero = str(self.hero_combo.currentData() or self._world.protagonist)
        current_from = self._from_map or current_main
        current_to = self._to_map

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

        for combo, current in ((self.from_map_combo, current_from), (self.to_map_combo, current_to)):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("맵 선택", "")
            for name in maps:
                combo.addItem(name, name)
            index = combo.findData(current)
            if index >= 0:
                combo.setCurrentIndex(index)
            combo.blockSignals(False)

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

        focus = current_from or str(self.main_map_combo.currentData() or "")
        if focus:
            self._load_from_map(focus)
        if current_to:
            self._load_to_map(current_to)
        elif focus and len(maps) > 1:
            other = next((name for name in maps if name != focus), "")
            if other:
                index = self.to_map_combo.findData(other)
                if index >= 0:
                    self.to_map_combo.setCurrentIndex(index)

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
        self._from_map = world.main_map
        self._to_map = ""
        self._from_cell = None
        self._to_cell = None
        self.reload_lists()
        index = self.main_map_combo.findData(world.main_map)
        if index >= 0:
            self.main_map_combo.setCurrentIndex(index)
        index = self.hero_combo.findData(world.protagonist)
        if index >= 0:
            self.hero_combo.setCurrentIndex(index)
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
            self._from_map = ""
            self._to_map = ""
            self._from_cell = None
            self._to_cell = None
        self.reload_lists()
        self.append_log(f"월드 삭제: {name}")

    def _on_main_map_chosen(self, *_args) -> None:
        name = str(self.main_map_combo.currentData() or "").strip()
        self._world.main_map = name
        if name:
            index = self.from_map_combo.findData(name)
            if index >= 0:
                self.from_map_combo.setCurrentIndex(index)
            else:
                self._load_from_map(name)

    def _on_from_map_chosen(self, *_args) -> None:
        name = str(self.from_map_combo.currentData() or "").strip()
        self._load_from_map(name)

    def _on_to_map_chosen(self, *_args) -> None:
        name = str(self.to_map_combo.currentData() or "").strip()
        self._load_to_map(name)

    def _ensure_map(self, name: str) -> GameMap | None:
        if not name:
            return None
        try:
            game_map = self._maps.get(name) or load_map(name)
            game_map.ensure_npc_uids()
            self._maps[name] = game_map
            return game_map
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "월드", str(exc))
            return None

    def _load_from_map(self, name: str) -> None:
        self._from_map = name
        self._from_cell = None
        self.from_cell_label.setText("출발 칸: (없음)")
        game_map = self._ensure_map(name)
        if game_map is None:
            self.from_preview.set_map(None)
            self.music_label.setText("음악 없음")
            self.npc_list.clear()
            self._clear_dialogue_editor()
            self.transfer_list.clear()
            self._update_link_label()
            return
        markers = {
            (item.from_x, item.from_y)
            for item in self._world.transfers
            if item.from_map == name
        }
        self.from_preview.set_map(game_map, markers=markers)
        self.music_label.setText(self._world.music_for(name) or "음악 없음")
        self._fill_npc_list(game_map)
        self._fill_transfer_list()
        self._refresh_to_markers()
        self._update_link_label()

    def _load_to_map(self, name: str) -> None:
        self._to_map = name
        self._to_cell = None
        self.to_cell_label.setText("도착 칸: (없음)")
        game_map = self._ensure_map(name)
        if game_map is None:
            self.to_preview.set_map(None)
            self._update_link_label()
            return
        self.to_preview.set_map(game_map, markers=self._arrival_markers(name))
        self._update_link_label()

    def _arrival_markers(self, to_map: str) -> set[tuple[int, int]]:
        if not self._from_map:
            return set()
        return {
            (item.to_x, item.to_y)
            for item in self._world.transfers
            if item.from_map == self._from_map and item.to_map == to_map
        }

    def _refresh_to_markers(self) -> None:
        game_map = self._maps.get(self._to_map)
        if game_map is None:
            return
        self.to_preview.set_map(
            game_map,
            markers=self._arrival_markers(self._to_map),
            selected=self._to_cell,
        )

    def _fill_npc_list(self, game_map: GameMap) -> None:
        self.npc_list.clear()
        self._clear_dialogue_editor()
        for placed in game_map.npc_placements:
            npc = game_map.npc_defs[placed.npc_id - 1] if 0 < placed.npc_id <= len(game_map.npc_defs) else None
            label = f"{npc.name if npc else 'NPC'} @ ({placed.x},{placed.y})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, placed.uid)
            self.npc_list.addItem(item)

    def _fill_transfer_list(self) -> None:
        self.transfer_list.clear()
        seen: set[tuple] = set()
        for item in self._world.transfers:
            if item.from_map != self._from_map:
                continue
            key = tuple(
                sorted(
                    [
                        (item.from_map, item.from_x, item.from_y),
                        (item.to_map, item.to_x, item.to_y),
                    ]
                )
            )
            if key in seen:
                continue
            seen.add(key)
            text = (
                f"{self._from_map} ({item.from_x},{item.from_y})  ↔  "
                f"{item.to_map} ({item.to_x},{item.to_y})  · "
                f"{NPC_DIRECTION_LABELS.get(item.facing, item.facing)}"
                f"/{NPC_DIRECTION_LABELS.get(opposite_facing(item.facing), opposite_facing(item.facing))}"
            )
            row = QListWidgetItem(text)
            row.setData(
                Qt.ItemDataRole.UserRole,
                (item.from_x, item.from_y, item.to_map, item.to_x, item.to_y, item.facing),
            )
            self.transfer_list.addItem(row)
        linked = self._world.linked_maps(self._from_map) if self._from_map else []
        self.linked_maps_label.setText(", ".join(linked) if linked else "(없음)")

    def _on_from_cell(self, x: int, y: int) -> None:
        self._from_cell = (x, y)
        self.from_cell_label.setText(f"출발 칸: ({x}, {y})")
        transfer = self._world.transfer_at(self._from_map, x, y)
        if transfer is not None:
            index = self.to_map_combo.findData(transfer.to_map)
            if index >= 0 and self.to_map_combo.currentIndex() != index:
                self.to_map_combo.setCurrentIndex(index)
            else:
                self._to_map = transfer.to_map
            self._to_cell = (transfer.to_x, transfer.to_y)
            self.to_cell_label.setText(f"도착 칸: ({transfer.to_x}, {transfer.to_y})")
            facing = self.facing_combo.findData(transfer.facing)
            if facing >= 0:
                self.facing_combo.blockSignals(True)
                self.facing_combo.setCurrentIndex(facing)
                self.facing_combo.blockSignals(False)
            game_map = self._ensure_map(self._to_map)
            if game_map is not None:
                self.to_preview.set_map(
                    game_map,
                    markers=self._arrival_markers(self._to_map),
                    selected=self._to_cell,
                )
        self._try_link()
        self._update_link_label()

    def _on_to_cell(self, x: int, y: int) -> None:
        self._to_cell = (x, y)
        self.to_cell_label.setText(f"도착 칸: ({x}, {y})")
        self._try_link()
        self._update_link_label()

    def _try_link(self) -> None:
        if not self._from_map or not self._to_map or self._from_cell is None or self._to_cell is None:
            return
        fx, fy = self._from_cell
        tx, ty = self._to_cell
        facing = str(self.facing_combo.currentData() or "S")
        self._world.set_transfer(
            MapTransfer(
                from_map=self._from_map,
                from_x=fx,
                from_y=fy,
                to_map=self._to_map,
                to_x=tx,
                to_y=ty,
                facing=facing,
            ),
            mutual=True,
        )
        from_map = self._maps.get(self._from_map)
        if from_map is not None:
            markers = {
                (item.from_x, item.from_y)
                for item in self._world.transfers
                if item.from_map == self._from_map
            }
            self.from_preview.set_map(from_map, markers=markers, selected=self._from_cell)
        self._refresh_to_markers()
        self._fill_transfer_list()
        back = opposite_facing(facing)
        self.append_log(
            f"양방향 연결: {self._from_map}({fx},{fy}) ↔ {self._to_map}({tx},{ty}) "
            f"({NPC_DIRECTION_LABELS.get(facing, facing)}/{NPC_DIRECTION_LABELS.get(back, back)})"
        )

    def _on_facing_changed(self, *_args) -> None:
        if self._from_cell is None or self._to_cell is None or not self._from_map or not self._to_map:
            return
        self._try_link()

    def _start_another_link(self) -> None:
        """Keep the from map, clear the destination so another map can be linked."""
        if not self._from_map:
            QMessageBox.information(self, "월드", "먼저 왼쪽에서 출발 맵을 고르세요.")
            return
        self._to_cell = None
        self.to_cell_label.setText("도착 칸: (없음)")
        self.to_map_combo.blockSignals(True)
        self.to_map_combo.setCurrentIndex(0)
        self.to_map_combo.blockSignals(False)
        self._to_map = ""
        self.to_preview.set_map(None)
        self._update_link_label()
        self.to_map_combo.showPopup()
        self.append_log("다른 맵 연결: 오른쪽에서 새 도착 맵을 고른 뒤 칸을 누르세요.")

    def _clear_transfer(self) -> None:
        if not self._from_map or self._from_cell is None:
            QMessageBox.information(self, "월드", "지울 칸을 왼쪽 맵에서 고르세요.")
            return
        x, y = self._from_cell
        self._world.remove_transfer(self._from_map, x, y, mutual=True)
        self._to_cell = None
        self.to_cell_label.setText("도착 칸: (없음)")
        from_map = self._maps.get(self._from_map)
        if from_map is not None:
            markers = {
                (item.from_x, item.from_y)
                for item in self._world.transfers
                if item.from_map == self._from_map
            }
            self.from_preview.set_map(from_map, markers=markers, selected=self._from_cell)
        self._refresh_to_markers()
        self._fill_transfer_list()
        self._update_link_label()
        self.append_log(f"양방향 연결 삭제: {self._from_map}({x},{y})")

    def _on_transfer_list_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) < 5:
            return
        from_x, from_y, to_map, to_x, to_y = data[:5]
        facing = data[5] if len(data) > 5 else "S"
        self._from_cell = (int(from_x), int(from_y))
        self.from_cell_label.setText(f"출발 칸: ({from_x}, {from_y})")
        self.from_preview.select_cell(self._from_cell)
        index = self.to_map_combo.findData(str(to_map))
        if index >= 0:
            self.to_map_combo.setCurrentIndex(index)
        self._to_cell = (int(to_x), int(to_y))
        self.to_cell_label.setText(f"도착 칸: ({to_x}, {to_y})")
        self.to_preview.select_cell(self._to_cell)
        facing_index = self.facing_combo.findData(str(facing))
        if facing_index >= 0:
            self.facing_combo.blockSignals(True)
            self.facing_combo.setCurrentIndex(facing_index)
            self.facing_combo.blockSignals(False)
        self._update_link_label()

    def _update_link_label(self) -> None:
        if self._from_map and self._from_cell and self._to_map and self._to_cell:
            fx, fy = self._from_cell
            tx, ty = self._to_cell
            facing = str(self.facing_combo.currentData() or "S")
            back = opposite_facing(facing)
            self.link_label.setText(
                f"양방향: {self._from_map} ({fx},{fy})  ↔  {self._to_map} ({tx},{ty})  · "
                f"{NPC_DIRECTION_LABELS.get(facing, facing)}/{NPC_DIRECTION_LABELS.get(back, back)}"
            )
        elif self._from_map and self._from_cell:
            fx, fy = self._from_cell
            self.link_label.setText(
                f"연결 중: {self._from_map} ({fx},{fy}) ↔ (오른쪽에서 맵·칸을 고르세요)"
            )
        else:
            self.link_label.setText("연결: (왼쪽·오른쪽 맵에서 칸을 누르면 서로 오가도록 연결됩니다)")

    def _pick_music(self) -> None:
        if not self._from_map:
            QMessageBox.information(self, "월드", "출발 맵을 먼저 고르세요.")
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
            self._world.set_music(self._from_map, relative)
            save_world(self._world)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "월드", str(exc))
            return
        self.music_label.setText(relative)
        self.append_log(f"{self._from_map} 음악: {relative}")

    def _clear_music(self) -> None:
        if not self._from_map:
            return
        self._world.set_music(self._from_map, "")
        self.music_label.setText("음악 없음")
        self.append_log(f"{self._from_map} 음악을 지웠습니다.")

    def _on_npc_selected(self, row: int) -> None:
        item = self.npc_list.item(row)
        if item is None or not self._from_map:
            self._clear_dialogue_editor()
            return
        uid = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        entry = self._world.dialogue_entry(self._from_map, uid)
        self._loading_dialogue = True
        if entry is None:
            self._dialogue_beats = []
        else:
            source = entry.script or [
                DialogueBeat(speaker=SPEAKER_NPC, text=line) for line in entry.spoken_lines()
            ]
            self._dialogue_beats = _clone_beats(source)
        if not self._dialogue_beats:
            self._dialogue_beats = [DialogueBeat(speaker=SPEAKER_NPC, text="")]
        self._branch_path = []
        self._branch_index = -1
        self._dialogue_index = 0
        self._refresh_script_list()
        self._loading_dialogue = False
        self._load_current_beat()

    def _clear_dialogue_editor(self) -> None:
        self._loading_dialogue = True
        self._dialogue_beats = []
        self._dialogue_index = -1
        self._branch_path = []
        self._branch_index = -1
        self.script_list.clear()
        self.branch_list.clear()
        self.beat_text.clear()
        self.branch_text.clear()
        self.speaker_combo.setCurrentIndex(0)
        self.dialogue_path_label.setText("대화 순서")
        self._loading_dialogue = False

    def _speaker_label(self, speaker: str) -> str:
        return "주인공" if speaker == SPEAKER_HERO else "NPC"

    def _active_beats(self) -> list[DialogueBeat]:
        beats = self._dialogue_beats
        for beat_index, branch_index in self._branch_path:
            if not (0 <= beat_index < len(beats)):
                return []
            branches = beats[beat_index].branches
            if not (0 <= branch_index < len(branches)):
                return []
            beats = branches[branch_index].beats
        return beats

    def _current_beat(self) -> DialogueBeat | None:
        beats = self._active_beats()
        if 0 <= self._dialogue_index < len(beats):
            return beats[self._dialogue_index]
        return None

    def _path_text(self) -> str:
        if not self._branch_path:
            return "대화 순서"
        labels = ["본편"]
        beats = self._dialogue_beats
        for beat_index, branch_index in self._branch_path:
            branch = beats[beat_index].branches[branch_index]
            labels.append(f"답: {branch.text or '답변'}")
            beats = branch.beats
        return " > ".join(labels)

    def _refresh_script_list(self) -> None:
        current = self._dialogue_index
        beats = self._active_beats()
        self.dialogue_path_label.setText(self._path_text())
        self.back_branch_button.setEnabled(bool(self._branch_path))
        self.script_list.blockSignals(True)
        self.script_list.clear()
        for index, beat in enumerate(beats):
            preview = beat.text.strip() or "(빈 대사)"
            mark = f" · 답 {len(beat.branches)}개" if beat.branches else ""
            self.script_list.addItem(f"{index + 1}. {self._speaker_label(beat.speaker)}  {preview[:18]}{mark}")
        if 0 <= current < len(beats):
            self.script_list.setCurrentRow(current)
        self.script_list.blockSignals(False)
        self._refresh_branch_list()

    def _refresh_branch_list(self) -> None:
        beat = self._current_beat()
        current = self._branch_index
        self.branch_list.blockSignals(True)
        self.branch_list.clear()
        if beat is not None:
            for index, branch in enumerate(beat.branches):
                preview = branch.text.strip() or "(빈 답변)"
                self.branch_list.addItem(f"{index + 1}. {preview[:24]}")
        if beat is not None and 0 <= current < len(beat.branches):
            self.branch_list.setCurrentRow(current)
        elif beat is not None and beat.branches:
            self._branch_index = 0
            self.branch_list.setCurrentRow(0)
        else:
            self._branch_index = -1
        self.branch_list.blockSignals(False)
        self._load_current_branch()

    def _load_current_beat(self) -> None:
        self._loading_dialogue = True
        beat = self._current_beat()
        if beat is not None:
            self.speaker_combo.setCurrentIndex(1 if beat.speaker == SPEAKER_HERO else 0)
            self.beat_text.setPlainText(beat.text)
        else:
            self.speaker_combo.setCurrentIndex(0)
            self.beat_text.clear()
        self._loading_dialogue = False
        self._refresh_branch_list()

    def _load_current_branch(self) -> None:
        beat = self._current_beat()
        self.branch_text.blockSignals(True)
        if beat is not None and 0 <= self._branch_index < len(beat.branches):
            self.branch_text.setText(beat.branches[self._branch_index].text)
        else:
            self.branch_text.clear()
        self.branch_text.blockSignals(False)

    def _on_beat_selected(self, row: int) -> None:
        if self._loading_dialogue:
            return
        self._commit_current_beat()
        self._commit_current_branch()
        self._dialogue_index = row
        self._branch_index = -1
        self._load_current_beat()

    def _on_speaker_changed(self, *_args) -> None:
        if self._loading_dialogue:
            return
        self._commit_current_beat()

    def _commit_current_beat(self, *_args) -> None:
        if self._loading_dialogue:
            return
        beats = self._active_beats()
        if not (0 <= self._dialogue_index < len(beats)):
            return
        beat = beats[self._dialogue_index]
        beat.speaker = str(self.speaker_combo.currentData() or SPEAKER_NPC)
        beat.text = self.beat_text.toPlainText().strip()
        beat.choice = False
        self._refresh_script_list()

    def _on_branch_selected(self, row: int) -> None:
        if self._loading_dialogue:
            return
        self._commit_current_branch()
        self._branch_index = row
        self._load_current_branch()

    def _commit_current_branch(self, *_args) -> None:
        if self._loading_dialogue:
            return
        beat = self._current_beat()
        if beat is None or not (0 <= self._branch_index < len(beat.branches)):
            return
        text = self.branch_text.text().strip()
        if text:
            beat.branches[self._branch_index].text = text
        self._refresh_branch_list()

    def _add_dialogue_beat(self) -> None:
        if self.npc_list.currentItem() is None:
            QMessageBox.information(self, "월드", "NPC를 먼저 고르세요.")
            return
        self._commit_current_beat()
        beats = self._active_beats()
        if beats and not beats[-1].text.strip() and self._dialogue_index == len(beats) - 1:
            self.beat_text.setFocus()
            return
        last_speaker = beats[-1].speaker if beats else SPEAKER_HERO
        next_speaker = SPEAKER_NPC if last_speaker == SPEAKER_HERO else SPEAKER_HERO
        if not beats:
            next_speaker = SPEAKER_NPC
        beats.append(DialogueBeat(speaker=next_speaker, text=""))
        self._dialogue_index = len(beats) - 1
        self._branch_index = -1
        self._refresh_script_list()
        self._load_current_beat()
        self.beat_text.setFocus()

    def _remove_dialogue_beat(self) -> None:
        beats = self._active_beats()
        if not (0 <= self._dialogue_index < len(beats)):
            return
        del beats[self._dialogue_index]
        if self._dialogue_index >= len(beats):
            self._dialogue_index = len(beats) - 1
        self._refresh_script_list()
        self._load_current_beat()

    def _move_dialogue_beat(self, delta: int) -> None:
        beats = self._active_beats()
        index = self._dialogue_index
        target = index + delta
        if not (0 <= index < len(beats) and 0 <= target < len(beats)):
            return
        self._commit_current_beat()
        beats[index], beats[target] = beats[target], beats[index]
        self._dialogue_index = target
        self._refresh_script_list()
        self._load_current_beat()

    def _add_dialogue_branch(self) -> None:
        self._commit_current_beat()
        beat = self._current_beat()
        if beat is None:
            QMessageBox.information(self, "월드", "답변을 붙일 대사를 먼저 고르세요.")
            return
        if not beat.text.strip():
            QMessageBox.information(self, "월드", "먼저 이 줄의 대사를 적으세요.")
            return
        beat.branches.append(DialogueBranch(text="새 답변", beats=[]))
        self._branch_index = len(beat.branches) - 1
        self._refresh_script_list()
        self.branch_text.setFocus()
        self.branch_text.selectAll()

    def _remove_dialogue_branch(self) -> None:
        beat = self._current_beat()
        if beat is None or not (0 <= self._branch_index < len(beat.branches)):
            return
        del beat.branches[self._branch_index]
        if self._branch_index >= len(beat.branches):
            self._branch_index = len(beat.branches) - 1
        self._refresh_script_list()

    def _open_dialogue_branch(self) -> None:
        self._commit_current_beat()
        self._commit_current_branch()
        beat = self._current_beat()
        if beat is None or not (0 <= self._branch_index < len(beat.branches)):
            QMessageBox.information(self, "월드", "열어 볼 답변을 먼저 고르세요.")
            return
        self._branch_path.append((self._dialogue_index, self._branch_index))
        branch_beats = self._active_beats()
        if not branch_beats:
            branch_beats.append(DialogueBeat(speaker=SPEAKER_NPC, text=""))
        self._dialogue_index = 0
        self._branch_index = -1
        self._refresh_script_list()
        self._load_current_beat()
        self.beat_text.setFocus()

    def _close_dialogue_branch(self) -> None:
        if not self._branch_path:
            return
        self._commit_current_beat()
        beat_index, branch_index = self._branch_path.pop()
        self._dialogue_index = beat_index
        self._branch_index = branch_index
        self._refresh_script_list()
        self._load_current_beat()

    def _script_has_empty(self, beats: list[DialogueBeat]) -> bool:
        for beat in beats:
            if not beat.text.strip():
                return True
            for branch in beat.branches:
                if not branch.text.strip() or self._script_has_empty(branch.beats):
                    return True
        return False

    def _save_dialogue(self) -> None:
        item = self.npc_list.currentItem()
        if item is None or not self._from_map:
            QMessageBox.information(self, "월드", "NPC를 먼저 고르세요.")
            return
        self._commit_current_beat()
        self._commit_current_branch()
        uid = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        if self._script_has_empty(self._dialogue_beats):
            QMessageBox.information(self, "월드", "대사가 비어 있는 줄이나 답변이 있습니다.")
            return
        self._world.set_dialogue_script(self._from_map, uid, self._dialogue_beats)
        saved = self._world.dialogue_entry(self._from_map, uid)
        saved_count = script_line_count(saved.script) if saved is not None else 0
        if self._world.name.strip():
            try:
                save_world(self._world)
                self._folder_name = self._world.name
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "월드", str(exc))
                return
        self.append_log(f"대사 저장: {self._from_map} uid {uid} ({saved_count}줄)")

    def _test_game(self) -> None:
        if self.npc_list.currentItem() is not None and self._dialogue_beats:
            self._save_dialogue()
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
