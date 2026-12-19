"""Main window: reference image in, direction sheet out."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QPixmap
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.actions import ACTION_BY_ID, ACTIONS, ActionResult
from direction_sprite.config import CLEANUP_STRENGTHS, IMAGE_MODELS, IMAGE_QUALITIES, IMAGE_SIZES, AppConfig
from direction_sprite.generator import GenerationResult, export_job_zip
from direction_sprite.history import list_recent_sheets, load_recent_sheet
from direction_sprite.layout import CAMERAS, walk_order
from direction_sprite.library import (
    character_exists,
    list_characters,
    load_character,
    save_character,
    stage_character_for_edit,
)
from direction_sprite.sheet import CLEAN_LABELS
from direction_sprite.tileset import TilesetResult, load_tileset
from direction_sprite.structure import FIT_CONTAIN, StructureResult, StructureSettings, load_structure
from direction_sprite.ui.structure_panel import StructurePanel
from direction_sprite.ui.npc_panel import NpcPanel
from direction_sprite.ui.field_view import FieldView
from direction_sprite.ui.map_editor import MapEditor
from direction_sprite.ui.settings_dialog import SettingsDialog
from direction_sprite.ui.tileset_panel import TilesetPanel
from direction_sprite.ui.world_panel import WorldPanel
from direction_sprite.npc_gen import NpcBaseResult, NpcIdleResult, NpcWalkResult
from direction_sprite.ui.workers import (
    ActionWorker,
    CleanupWorker,
    GenerateWorker,
    NpcBaseWorker,
    NpcIdleWorker,
    NpcWalkWorker,
    StructureWorker,
    TilesetWorker,
    WalkWorker,
)
from direction_sprite.walk import (
    CARDINAL_CODES,
    MIRROR_SOURCES,
    MOTIONS,
    WalkResult,
    generated_codes,
)

EXTRA_MOTIONS = ("run", "jump", "attack", "special")
ATTACK_NOTE_KINDS = ("attack", "special")
from direction_sprite.worldmap import GameMap, list_maps, load_map

IMAGE_FILTER = "이미지 (*.png *.jpg *.jpeg *.webp)"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MOVEMENT_KEYS = {
    Qt.Key.Key_W,
    Qt.Key.Key_D,
    Qt.Key.Key_Up,
    Qt.Key.Key_Down,
    Qt.Key.Key_Left,
    Qt.Key.Key_Right,
}
ATTACK_KEYS = {
    Qt.Key.Key_A: "attack",
    Qt.Key.Key_S: "special",
}
ACTION_KEYS = {
    Qt.Key.Key_1: "wave",
    Qt.Key.Key_2: "laugh",
    Qt.Key.Key_3: "sad",
    Qt.Key.Key_4: "dance",
}


class DropLabel(QLabel):
    def __init__(self, on_file) -> None:
        super().__init__("정면 이미지를 끌어다 놓거나\n아래 버튼으로 선택하세요")
        self._on_file = on_file
        self.setObjectName("drop")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 200)
        self.setAcceptDrops(True)
        self.setWordWrap(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if not urls:
            return
        path = urls[0].toLocalFile()
        if path:
            self._on_file(path)


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self._config = config
        self._reference: Path | None = None
        self._result: GenerationResult | None = None
        self._walk: WalkResult | None = None
        self._motions: dict[str, WalkResult] = {}
        self._actions: ActionResult | None = None
        self._worker: GenerateWorker | None = None
        self._walk_worker: WalkWorker | None = None
        self._action_worker: ActionWorker | None = None
        self._tileset_worker: TilesetWorker | None = None
        self._structure_worker: StructureWorker | None = None
        self._npc_base_worker: NpcBaseWorker | None = None
        self._npc_idle_worker: NpcIdleWorker | None = None
        self._npc_walk_worker: NpcWalkWorker | None = None
        self._cleanup_worker: CleanupWorker | None = None
        self._frame_labels: list[QLabel] = []

        self.setWindowTitle("스프라이트 · 맵 메이커")
        self.resize(1180, 780)
        self._build()
        self._sync_layout_hint()
        self._reload_character_list()
        self._reload_recent_list()
        self.tileset_panel.reload_recent(self._config.resolved_output_dir())
        self.structure_panel.reload_recent(self._config.resolved_output_dir())
        self.npc_panel.reload_recent(self._config.resolved_output_dir())
        self._reload_map_list()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _build(self) -> None:
        splitter = QSplitter()
        controls = QScrollArea()
        controls.setWidgetResizable(True)
        controls.setMinimumWidth(340)
        controls.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        controls.setWidget(self._build_controls())
        self.controls_scroll = controls
        splitter.addWidget(controls)
        splitter.addWidget(self._build_results())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 780])
        self._main_splitter = splitter
        self._controls_width = 400
        self.setCentralWidget(splitter)
        self.statusBar().showMessage("캐릭터 정면 이미지를 선택하세요.")

    def _build_controls(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        self.preview = DropLabel(self._set_reference)
        layout.addWidget(self.preview)

        pick_row = QHBoxLayout()
        pick_button = QPushButton("이미지 선택")
        pick_button.clicked.connect(self._pick_reference)
        self.api_button = QPushButton("API 설정")
        self.api_button.clicked.connect(self._open_settings)
        pick_row.addWidget(pick_button)
        pick_row.addWidget(self.api_button)
        layout.addLayout(pick_row)

        recent_row = QHBoxLayout()
        self.recent_combo = QComboBox()
        self.recent_button = QPushButton("최근 작업 불러오기")
        self.recent_button.clicked.connect(self._load_recent)
        recent_row.addWidget(self.recent_combo, 1)
        recent_row.addWidget(self.recent_button)
        layout.addLayout(recent_row)

        form_box = QGroupBox("생성 옵션")
        form = QFormLayout(form_box)

        self.direction_combo = QComboBox()
        self.direction_combo.addItem("8방향 (3×3, 가운데 비움)", 8)
        self.direction_combo.addItem("4방향 (2×2)", 4)
        self.direction_combo.currentIndexChanged.connect(self._sync_layout_hint)
        form.addRow("방향 수", self.direction_combo)

        self.camera_combo = QComboBox()
        for key, (label, _prompt) in CAMERAS.items():
            self.camera_combo.addItem(label, key)
        form.addRow("카메라 시점", self.camera_combo)

        self.model_combo = QComboBox()
        self.model_combo.addItems(list(IMAGE_MODELS))
        self.model_combo.setCurrentText(self._config.image_model)
        form.addRow("이미지 모델", self.model_combo)

        self.size_combo = QComboBox()
        self.size_combo.addItems(list(IMAGE_SIZES))
        self.size_combo.setCurrentText(self._config.image_size)
        form.addRow("시트 크기", self.size_combo)

        self.quality_combo = QComboBox()
        self.quality_combo.addItems(list(IMAGE_QUALITIES))
        self.quality_combo.setCurrentText(self._config.image_quality)
        form.addRow("품질", self.quality_combo)

        self.extra_edit = QPlainTextEdit()
        self.extra_edit.setPlaceholderText("유지할 포즈, 소품, 비대칭 디테일 (선택)")
        self.extra_edit.setFixedHeight(72)
        form.addRow("추가 안내", self.extra_edit)

        self.knockout_check = QCheckBox("배경 정리 (단색 배경, 남은 얼룩, 흰 테두리)")
        self.knockout_check.setChecked(True)
        form.addRow("", self.knockout_check)

        self.tolerance_spin = QSpinBox()
        self.tolerance_spin.setRange(8, 80)
        self.tolerance_spin.setValue(28)
        form.addRow("배경 허용 오차", self.tolerance_spin)

        self.cleanup_combo = QComboBox()
        for key in CLEANUP_STRENGTHS:
            self.cleanup_combo.addItem(CLEAN_LABELS[key], key)
        self.cleanup_combo.setCurrentIndex(max(0, self.cleanup_combo.findData(self._config.cleanup_strength)))
        self.cleanup_combo.setToolTip(
            "약하게: 거의 안 보이는 얼룩만 지웁니다.\n"
            "보통: 얼룩, 떨어진 작은 덩어리, 밝은 테두리 1px을 지웁니다.\n"
            "강하게: 더 진한 얼룩과 테두리 2px까지 지웁니다. 가장자리가 조금 거칠어질 수 있습니다."
        )
        form.addRow("정리 강도", self.cleanup_combo)
        layout.addWidget(form_box)

        self.layout_hint = QLabel()
        self.layout_hint.setObjectName("hint")
        self.layout_hint.setWordWrap(True)
        layout.addWidget(self.layout_hint)

        cost = QLabel(
            "서 있는 시트는 1회, 걷기·달리기·점프 시트는 각각 방향 수만큼(좌우 대칭이면 8방향 5회, "
            "4방향 3회), 행동 시트는 체크한 행동 수만큼 이미지 편집 요금이 청구됩니다. "
            "기본값은 1024·medium 입니다."
        )
        cost.setObjectName("hint")
        cost.setWordWrap(True)
        layout.addWidget(cost)

        self.generate_button = QPushButton("스프라이트 시트 생성")
        self.generate_button.setObjectName("primary")
        self.generate_button.clicked.connect(self._generate)
        layout.addWidget(self.generate_button)

        self.reclean_button = QPushButton("배경 다시 정리 (재생성 없이, 요금 없음)")
        self.reclean_button.setEnabled(False)
        self.reclean_button.setToolTip(
            "저장된 AI 원본 그림에서 배경을 다시 지우고 서 있는 시트, 걷기, 행동 시트를 새로 만듭니다.\n"
            "정리 강도를 바꿔 가며 여러 번 해도 됩니다."
        )
        self.reclean_button.clicked.connect(self._reclean)
        layout.addWidget(self.reclean_button)

        self.mirror_check = QCheckBox("동쪽 방향은 서쪽을 좌우 대칭으로 만들기 (비용 절약)")
        self.mirror_check.setChecked(True)
        self.mirror_check.setToolTip(
            "걷기·달리기·점프는 동·북동·남동을 서·북서·남서를 뒤집어 만듭니다.\n"
            "일반공격·필살기는 상하좌우만 만들며, 동쪽만 서쪽을 뒤집습니다.\n"
            "한쪽에만 있는 무기, 가르마, 글자처럼 좌우가 다른 캐릭터는 끄세요."
        )
        layout.addWidget(self.mirror_check)

        self.walk_button = QPushButton("걷기 시트 생성")
        self.walk_button.setEnabled(False)
        self.walk_button.clicked.connect(self._generate_walk)
        layout.addWidget(self.walk_button)

        motion_row = QHBoxLayout()
        self.motion_checks: dict[str, QCheckBox] = {}
        for kind in EXTRA_MOTIONS:
            box = QCheckBox(MOTIONS[kind].label)
            box.setChecked(kind in ("run", "jump"))
            self.motion_checks[kind] = box
            motion_row.addWidget(box)
        self.motion_button = QPushButton("추가 동작 시트 생성")
        self.motion_button.setEnabled(False)
        self.motion_button.clicked.connect(self._generate_motions)
        motion_row.addWidget(self.motion_button, 1)
        layout.addLayout(motion_row)

        self.motion_notes: dict[str, QLineEdit] = {}
        for kind in ATTACK_NOTE_KINDS:
            note_row = QHBoxLayout()
            note_row.addWidget(QLabel(f"{MOTIONS[kind].label} 설명"))
            edit = QLineEdit()
            edit.setPlaceholderText(
                "짧게 적어 주세요. 예: 주먹으로 짧게 찌르기"
                if kind == "attack"
                else "예: 검기 파동을 앞으로 발사"
            )
            self.motion_notes[kind] = edit
            note_row.addWidget(edit, 1)
            layout.addLayout(note_row)

        self.cancel_walk_button = QPushButton("생성 멈추기")
        self.cancel_walk_button.setEnabled(False)
        self.cancel_walk_button.clicked.connect(self._cancel_walk)
        layout.addWidget(self.cancel_walk_button)

        redo_row = QHBoxLayout()
        self.redo_motion_combo = QComboBox()
        for spec in MOTIONS.values():
            self.redo_motion_combo.addItem(spec.label, spec.kind)
        self.redo_motion_combo.currentIndexChanged.connect(self._on_redo_motion_changed)
        self.redo_combo = QComboBox()
        self.redo_button = QPushButton("이 방향만 다시")
        self.redo_button.setEnabled(False)
        self.redo_button.clicked.connect(self._redo_direction)
        redo_row.addWidget(self.redo_motion_combo)
        redo_row.addWidget(self.redo_combo, 1)
        redo_row.addWidget(self.redo_button)
        layout.addLayout(redo_row)

        walk_hint = QLabel(
            "걷기는 정면 4칸, 달리기·일반공격·필살기는 정면 6칸(3×2)을 먼저 만들고, 나머지 방향은 그 타이밍을 맞춥니다. "
            "일반공격·필살기는 상·하·좌·우 4방향만 만들며, 설명란을 채운 뒤 체크해서 만듭니다. "
            "실패한 방향만 다시 만들 수 있습니다. 좌우 대칭이 켜져 있으면 동쪽 방향을 다시 만들 때 "
            "짝이 되는 서쪽 방향을 다시 그리고 동쪽은 뒤집어 갱신합니다."
        )
        walk_hint.setObjectName("hint")
        walk_hint.setWordWrap(True)
        layout.addWidget(walk_hint)

        self.action_button = QPushButton("선택한 행동 시트 생성")
        self.action_button.setEnabled(False)
        self.action_button.clicked.connect(self._generate_actions)
        layout.addWidget(self.action_button)

        action_grid = QGridLayout()
        self.action_checks: dict[str, QCheckBox] = {}
        for index, spec in enumerate(ACTIONS):
            box = QCheckBox(f"{spec.key} {spec.label}")
            box.setChecked(True)
            self.action_checks[spec.action_id] = box
            action_grid.addWidget(box, index // 2, index % 2)
        layout.addLayout(action_grid)

        action_hint = QLabel(
            "체크한 정면 행동만 만듭니다. 최근 작업을 불러온 뒤에도 없는 행동을 추가할 수 있습니다. "
            "필드에서 1~4 키로 재생합니다."
        )
        action_hint.setObjectName("hint")
        action_hint.setWordWrap(True)
        layout.addWidget(action_hint)
        layout.addStretch(1)
        return panel

    def _build_results(self) -> QWidget:
        self.tabs = QTabWidget()
        self.sheet_page = self._build_sheet_page()
        self.tabs.addTab(self.sheet_page, "시트")
        self.npc_panel = NpcPanel()
        self.npc_panel.base_requested.connect(self._generate_npc_base)
        self.npc_panel.generate_requested.connect(self._generate_npc_idle)
        self.npc_panel.walk_requested.connect(self._generate_npc_walk)
        self.tabs.addTab(self.npc_panel, "NPC")
        self.tileset_panel = TilesetPanel()
        self.tileset_panel.generate_requested.connect(self._generate_tileset)
        self.tileset_panel.recent_button.clicked.connect(self._load_recent_tileset)
        self.tabs.addTab(self.tileset_panel, "타일셋")
        self.structure_panel = StructurePanel()
        self.structure_panel.generate_requested.connect(self._generate_structure)
        self.structure_panel.recent_button.clicked.connect(self._load_recent_structure)
        self.tabs.addTab(self.structure_panel, "구조물")
        self.map_editor = MapEditor()
        self.map_editor.test_requested.connect(self._test_map)
        self.map_editor.saved.connect(self._on_map_saved)
        self.map_editor.deleted.connect(self._on_map_deleted)
        self.tabs.addTab(self.map_editor, "맵")
        self.world_panel = WorldPanel()
        self.tabs.addTab(self.world_panel, "월드맵")
        self.field_page = self._build_field_page()
        self.tabs.addTab(self.field_page, "필드")
        self.tabs.currentChanged.connect(self._on_tab)
        return self.tabs

    def _build_sheet_page(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        self.sheet_label = QLabel("결과가 여기 표시됩니다")
        self.sheet_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sheet_label.setMinimumHeight(200)
        self.sheet_label.setObjectName("frame")
        layout.addWidget(self.sheet_label, 3)

        self.frame_host = QWidget()
        self.frame_grid = QGridLayout(self.frame_host)
        self.frame_grid.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.frame_host)
        scroll.setMinimumHeight(140)
        layout.addWidget(scroll, 2)

        actions = QHBoxLayout()
        self.open_button = QPushButton("폴더 열기")
        self.open_button.clicked.connect(self._open_folder)
        self.save_sheet_button = QPushButton("시트 다른 이름으로 저장")
        self.save_sheet_button.clicked.connect(self._save_sheet_as)
        self.save_zip_button = QPushButton("ZIP 다른 이름으로 저장")
        self.save_zip_button.clicked.connect(self._save_zip_as)
        for button in (self.open_button, self.save_sheet_button, self.save_zip_button):
            button.setEnabled(False)
            actions.addWidget(button)
        layout.addLayout(actions)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(80)
        self.log.setMaximumHeight(140)
        self.log.setPlaceholderText("진행 상황이 여기 표시됩니다.")
        layout.addWidget(self.log)
        return panel

    def _build_field_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.field_view = FieldView()
        self.field_view.setMinimumHeight(220)
        layout.addWidget(self.field_view, 3)

        controls = QWidget()
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 8, 0)
        controls_layout.setSpacing(8)

        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel("이동 속도"))
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(40, 220)
        self.speed_slider.setValue(110)
        self.speed_slider.valueChanged.connect(self.field_view.set_speed)
        speed_row.addWidget(self.speed_slider, 1)
        controls_layout.addLayout(speed_row)

        save_row = QHBoxLayout()
        self.character_name = QLineEdit()
        self.character_name.setPlaceholderText("캐릭터 이름")
        self.save_character_button = QPushButton("캐릭터 저장")
        self.save_character_button.setEnabled(False)
        self.save_character_button.clicked.connect(self._save_character)
        save_row.addWidget(self.character_name, 1)
        save_row.addWidget(self.save_character_button)
        controls_layout.addLayout(save_row)

        load_row = QHBoxLayout()
        self.character_combo = QComboBox()
        self.load_character_button = QPushButton("필드에 불러오기")
        self.load_character_button.clicked.connect(self._load_character)
        self.edit_character_button = QPushButton("시트로 불러오기")
        self.edit_character_button.setToolTip(
            "저장된 캐릭터를 시트 탭 편집 상태로 엽니다. 걷기·동작·행동을 이어서 만들거나 다시 그릴 수 있습니다."
        )
        self.edit_character_button.clicked.connect(self._edit_character_on_sheet)
        load_row.addWidget(self.character_combo, 1)
        load_row.addWidget(self.load_character_button)
        load_row.addWidget(self.edit_character_button)
        controls_layout.addLayout(load_row)

        map_row = QHBoxLayout()
        self.map_combo = QComboBox()
        self.load_map_button = QPushButton("맵 불러오기")
        self.load_map_button.clicked.connect(self._load_map_on_field)
        self.clear_map_button = QPushButton("맵 없이")
        self.clear_map_button.clicked.connect(self._clear_field_map)
        map_row.addWidget(self.map_combo, 1)
        map_row.addWidget(self.load_map_button)
        map_row.addWidget(self.clear_map_button)
        controls_layout.addLayout(map_row)

        emote_row = QHBoxLayout()
        self.emote_buttons: dict[str, QPushButton] = {}
        for spec in ACTIONS:
            button = QPushButton(f"{spec.key} {spec.label}")
            button.setEnabled(False)
            button.clicked.connect(lambda _checked=False, action_id=spec.action_id: self._play_action(action_id))
            self.emote_buttons[spec.action_id] = button
            emote_row.addWidget(button)
        controls_layout.addLayout(emote_row)

        hint = QLabel(
            "방향키 또는 W/D로 걷고, 같은 방향키를 빠르게 두 번 누르면 달립니다. 스페이스로 점프합니다. "
            "A는 일반공격, S는 필살기(상하좌우 시트; 대각선은 가까운 상·하로 재생). "
            "1~4 또는 위 버튼으로 정면 행동을 재생합니다. "
            "맵을 불러오면 막힌 칸은 점프해도 지나가지 못합니다."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        controls_layout.addWidget(hint)

        controls_scroll = QScrollArea()
        controls_scroll.setWidgetResizable(True)
        controls_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        controls_scroll.setFrameShape(QFrame.Shape.NoFrame)
        controls_scroll.setWidget(controls)
        controls_scroll.setMinimumHeight(150)
        layout.addWidget(controls_scroll, 2)
        return page

    def _on_tab(self, index: int) -> None:
        page = self.tabs.widget(index)
        # NPC·타일셋·구조물·맵은 각자 설정 UI가 있으므로 왼쪽 시트 생성 메뉴는 숨깁니다.
        want_controls = page not in (
            self.npc_panel,
            self.tileset_panel,
            self.structure_panel,
            self.map_editor,
            self.world_panel,
        )
        if want_controls:
            if self.controls_scroll.isHidden():
                self.controls_scroll.show()
                self._restore_controls_pane()
            self.controls_scroll.verticalScrollBar().setValue(0)
        elif not self.controls_scroll.isHidden():
            width = self.controls_scroll.width()
            if width <= 1:
                width = next((size for size in self._main_splitter.sizes() if size > 1), 0)
            self._controls_width = max(width, 340)
            self.controls_scroll.hide()
        if page is self.field_page:
            self.field_view.setFocus()

    def _restore_controls_pane(self) -> None:
        """Bring the left controls back after tab switches that hid them (avoid 0-width collapse)."""
        total = sum(self._main_splitter.sizes()) or max(self.width(), 1000)
        left = max(340, int(self._controls_width))
        right = max(420, total - left)
        self._main_splitter.setSizes([left, right])
        self.controls_scroll.setMinimumWidth(340)

    def _sync_layout_hint(self) -> None:
        count = self.direction_combo.currentData()
        if count == 4:
            text = "2×2 배치: 북 · 동 / 남 · 서. 남쪽이 정면입니다."
        else:
            text = "3×3 배치: 북서 북 북동 / 서 · 동 / 남서 남 남동. 가운데 칸은 비웁니다. 남쪽이 정면입니다."
        self.layout_hint.setText(text)

    def _pick_reference(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(self, "캐릭터 정면 이미지", "", IMAGE_FILTER)
        if path:
            self._set_reference(path)

    def _set_reference(self, path: str) -> None:
        file_path = Path(path)
        suffix = file_path.suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
            QMessageBox.warning(self, "이미지", "PNG, JPG, WEBP 파일만 사용할 수 있습니다.")
            return
        if not file_path.is_file():
            QMessageBox.warning(self, "이미지", "파일을 찾을 수 없습니다.")
            return
        if file_path.stat().st_size > MAX_UPLOAD_BYTES:
            QMessageBox.warning(self, "이미지", "15MB 이하 이미지를 선택하세요.")
            return
        pixmap = QPixmap(str(file_path))
        if pixmap.isNull():
            QMessageBox.warning(self, "이미지", "이미지를 열 수 없습니다.")
            return
        self._reference = file_path
        self.tileset_panel.set_reference_ready(True)
        self.preview.setPixmap(
            pixmap.scaled(
                self.preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.statusBar().showMessage(str(file_path))

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._config, self)
        if dialog.exec():
            self._config.api_key = dialog.api_key()
            self._config.save()

    def _generate(self) -> None:
        if self._reference is None:
            QMessageBox.information(self, "이미지", "캐릭터 정면 이미지를 먼저 선택하세요.")
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self._set_busy("idle")
        self._append_log("생성을 시작합니다.")
        self._worker = GenerateWorker(
            self._config,
            self._reference,
            int(self.direction_combo.currentData()),
            str(self.camera_combo.currentData()),
            self.extra_edit.toPlainText(),
            self.knockout_check.isChecked(),
            self.tolerance_spin.value(),
        )
        self._worker.logged.connect(self._append_log)
        self._worker.succeeded.connect(self._on_success)
        self._worker.failed.connect(self._on_failure)
        self._worker.finished.connect(lambda: self._set_busy(None))
        self._worker.start()

    def _apply_options(self) -> None:
        self._config.image_model = self.model_combo.currentText()
        self._config.image_size = self.size_combo.currentText()
        self._config.image_quality = self.quality_combo.currentText()
        self._config.cleanup_strength = str(self.cleanup_combo.currentData())
        self._config.save()

    def _reclean(self) -> None:
        if self._result is None:
            return
        self._apply_options()
        self._set_busy("cleanup")
        self._cleanup_worker = CleanupWorker(
            self._result.output_dir,
            self.knockout_check.isChecked(),
            self.tolerance_spin.value(),
            str(self.cleanup_combo.currentData()),
        )
        self._cleanup_worker.logged.connect(self._append_log)
        self._cleanup_worker.succeeded.connect(self._on_reclean_success)
        self._cleanup_worker.failed.connect(self._on_failure)
        self._cleanup_worker.finished.connect(lambda: self._set_busy(None))
        self._cleanup_worker.start()

    def _on_reclean_success(self, done: object) -> None:
        if self._result is None:
            return
        try:
            loaded = load_recent_sheet(self._result.output_dir)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "배경 다시 정리", str(exc))
            return
        self._apply_loaded(loaded)
        self.statusBar().showMessage(f"배경을 다시 정리했습니다: {', '.join(done)}")

    def _on_success(self, result: object) -> None:
        if not isinstance(result, GenerationResult):
            return
        self._result = result
        self._walk = None
        self._motions = {}
        self._actions = None
        self._show_pixmap(self.sheet_label, result.sheet_path, 640)
        self._show_frames(result)
        self._fill_directions(result.count)
        for button in (self.open_button, self.save_sheet_button, self.save_zip_button):
            button.setEnabled(True)
        self._refresh_field()
        self._sync_action_checks()
        self._reload_recent_list(result.output_dir)
        self.statusBar().showMessage(f"저장됨: {result.output_dir}")
        self._append_log("시트와 개별 프레임을 만들었습니다. 걷기 시트나 행동 시트를 이어서 만들 수 있습니다.")

    def _generate_walk(self) -> None:
        self._confirm_motions(("walk",))

    def _generate_motions(self) -> None:
        kinds = tuple(kind for kind, box in self.motion_checks.items() if box.isChecked())
        if not kinds:
            QMessageBox.information(self, "추가 동작", "만들 동작을 체크하세요.")
            return
        self._confirm_motions(kinds)

    def _motion_extras(self, kinds: tuple[str, ...]) -> dict[str, str]:
        notes = {
            kind: self.motion_notes[kind].text().strip()
            for kind in kinds
            if kind in self.motion_notes and self.motion_notes[kind].text().strip()
        }
        shared = self.extra_edit.toPlainText().strip()
        extras: dict[str, str] = {}
        for kind in kinds:
            parts = [part for part in (notes.get(kind, ""), shared) if part]
            extras[kind] = "\n".join(parts)
        return extras

    def _confirm_motions(self, kinds: tuple[str, ...]) -> None:
        if self._result is None:
            return
        count = self._result.count
        mirror = self.mirror_check.isChecked()
        edits = sum(len(generated_codes(count, mirror, kind=kind)) for kind in kinds)
        names = ", ".join(MOTIONS[kind].label for kind in kinds)
        combat = [kind for kind in kinds if MOTIONS[kind].cardinal_only]
        move = [kind for kind in kinds if not MOTIONS[kind].cardinal_only]
        lines = [f"{names} 시트를 만듭니다."]
        if move:
            move_dirs = count
            move_edits = len(generated_codes(count, mirror, kind=move[0]))
            lines.append(f"{', '.join(MOTIONS[k].label for k in move)}: 방향 {move_dirs}개.")
            if mirror and move_edits < move_dirs:
                lines.append(f"좌우 대칭으로 동쪽 {move_dirs - move_edits}개는 뒤집습니다.")
        if combat:
            lines.append(
                f"{', '.join(MOTIONS[k].label for k in combat)}: 상·하·좌·우 4방향만 만듭니다."
            )
            if mirror:
                lines.append("공격류는 동쪽만 서쪽을 뒤집습니다.")
        lines.append("동작마다 정면을 먼저 만들고, 나머지는 그 타이밍을 맞춥니다.")
        lines.append(f"이미지 편집이 최대 {edits}회 청구됩니다. 계속할까요?")
        answer = QMessageBox.question(self, f"{names} 시트", "\n".join(lines))
        if answer == QMessageBox.StandardButton.Yes:
            self._start_walk(None, kinds)

    def _redo_direction(self) -> None:
        code = self.redo_combo.currentData()
        kind = str(self.redo_motion_combo.currentData() or "walk")
        if self._result is None or not code:
            return
        motion = MOTIONS[kind].label
        source = MIRROR_SOURCES.get(str(code))
        if self.mirror_check.isChecked() and source:
            label = self.redo_combo.itemText(self.redo_combo.findData(source))
            message = (
                f"좌우 대칭이 켜져 있어 {label} {motion}를 다시 그리고,\n"
                f"{self.redo_combo.currentText()} 방향은 그것을 뒤집어 갱신합니다.\n"
            )
        else:
            message = f"{self.redo_combo.currentText()} {motion}만 다시 생성합니다.\n"
        answer = QMessageBox.question(
            self,
            f"{motion} 시트",
            f"{message}이미지 편집 1회가 청구됩니다. 계속할까요?",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._start_walk({str(code)}, (kind,))

    def _start_walk(self, only: set[str] | None, kinds: tuple[str, ...] = ("walk",)) -> None:
        if self._result is None:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self._set_busy("walk")
        self._append_log(f"{', '.join(MOTIONS[kind].label for kind in kinds)} 시트 생성을 시작합니다.")
        self._walk_worker = WalkWorker(
            self._config,
            list(self._result.frames),
            self._result.output_dir,
            self._result.count,
            self._result.camera,
            self.extra_edit.toPlainText(),
            self.knockout_check.isChecked(),
            self.tolerance_spin.value(),
            only,
            self.mirror_check.isChecked(),
            kinds,
            self._motion_extras(kinds),
        )
        self._walk_worker.logged.connect(self._append_log)
        self._walk_worker.succeeded.connect(self._on_walk_success)
        self._walk_worker.failed.connect(self._on_failure)
        self._walk_worker.finished.connect(lambda: self._set_busy(None))
        self._walk_worker.start()

    def _cancel_walk(self) -> None:
        if self._walk_worker and self._walk_worker.isRunning():
            self._walk_worker.cancel()
            self._append_log("현재 방향이 끝나면 생성을 멈춥니다.")
        if self._action_worker and self._action_worker.isRunning():
            self._action_worker.cancel()
            self._append_log("현재 행동이 끝나면 생성을 멈춥니다.")

    def _on_walk_success(self, results: object) -> None:
        if not isinstance(results, dict) or self._result is None or not results:
            return
        self._fill_directions(self._result.count)
        failed: list[str] = []
        cancelled = False
        shown: WalkResult | None = None
        for kind, result in results.items():
            if kind == "walk":
                self._walk = result
            else:
                self._motions[kind] = result
            label = MOTIONS[kind].label
            for code, message in result.errors.items():
                if code == "cancelled":
                    cancelled = True
                    continue
                failed.append(f"{label} {code}: {message}")
                if self.redo_combo.findData(code) >= 0:
                    self.redo_motion_combo.setCurrentIndex(self.redo_motion_combo.findData(kind))
                    self.redo_combo.setCurrentIndex(self.redo_combo.findData(code))
            if result.sheet_path:
                shown = result
        if shown is not None and shown.sheet_path:
            self._show_pixmap(self.sheet_label, shown.sheet_path, 640)
            self._show_walk_frames(shown)
            for button in (self.open_button, self.save_sheet_button, self.save_zip_button):
                button.setEnabled(True)
        self._refresh_field()
        if any(result.frames for result in results.values()):
            self.tabs.setCurrentWidget(self.field_page)
        names = ", ".join(MOTIONS[kind].label for kind in results)
        if failed:
            QMessageBox.warning(
                self,
                f"{names} 생성",
                "일부 방향을 만들지 못했습니다. 그 방향은 필드에서 걷기나 서 있는 그림으로 표시됩니다.\n\n"
                + "\n".join(failed),
            )
        elif cancelled:
            self._append_log("남은 방향은 만들지 않고 멈췄습니다.")
        else:
            self._append_log(f"{names} 시트를 필드에 올렸습니다.")

    def _selected_actions(self) -> list:
        return [spec for spec in ACTIONS if self.action_checks[spec.action_id].isChecked()]

    def _generate_actions(self) -> None:
        if self._result is None:
            return
        selected = self._selected_actions()
        if not selected:
            QMessageBox.information(self, "행동 시트", "만들 행동을 하나 이상 체크하세요.")
            return
        names = ", ".join(spec.label for spec in selected)
        answer = QMessageBox.question(
            self,
            "행동 시트",
            f"정면 모습으로 다음 행동을 만듭니다.\n{names}\n"
            f"이미지 편집이 {len(selected)}회 청구됩니다. 계속할까요?",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._start_actions({spec.action_id for spec in selected})

    def _start_actions(self, only: set[str] | None) -> None:
        if self._result is None:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self._set_busy("action")
        self._append_log("행동 시트 생성을 시작합니다.")
        self._action_worker = ActionWorker(
            self._config,
            list(self._result.frames),
            self._result.output_dir,
            self._result.camera,
            self.extra_edit.toPlainText(),
            self.knockout_check.isChecked(),
            self.tolerance_spin.value(),
            only,
        )
        self._action_worker.logged.connect(self._append_log)
        self._action_worker.succeeded.connect(self._on_action_success)
        self._action_worker.failed.connect(self._on_failure)
        self._action_worker.finished.connect(lambda: self._set_busy(None))
        self._action_worker.start()

    def _on_action_success(self, result: object) -> None:
        if not isinstance(result, ActionResult) or self._result is None:
            return
        self._actions = result
        failed = {key: message for key, message in result.errors.items() if key != "cancelled"}
        self._sync_action_checks()
        self._show_action_frames(result)
        self._refresh_field()
        self._reload_recent_list(self._result.output_dir)
        if result.clips:
            self.tabs.setCurrentWidget(self.field_page)
        if failed:
            lines = "\n".join(f"{key}: {message}" for key, message in failed.items())
            QMessageBox.warning(self, "행동 생성", "일부 행동을 만들지 못했습니다.\n\n" + lines)
        elif "cancelled" in result.errors:
            self._append_log(result.errors["cancelled"])
        else:
            self._append_log("행동 시트를 필드에 올렸습니다. 1~4 키로 재생할 수 있습니다.")

    def _load_recent(self) -> None:
        folder = str(self.recent_combo.currentData() or "")
        if not folder:
            return
        try:
            loaded = load_recent_sheet(Path(folder))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "최근 작업", str(exc))
            return
        self._apply_loaded(loaded)

    def _apply_loaded(self, loaded) -> None:
        self._result = loaded.result
        self._walk = loaded.walk
        self._motions = dict(loaded.motions)
        self._actions = ActionResult(
            output_dir=loaded.result.output_dir,
            clips=loaded.actions,
            labels=loaded.action_labels,
            errors={},
            sheets={},
        )
        direction_index = self.direction_combo.findData(loaded.result.count)
        if direction_index >= 0:
            self.direction_combo.setCurrentIndex(direction_index)
        camera_index = self.camera_combo.findData(loaded.result.camera)
        if camera_index >= 0:
            self.camera_combo.setCurrentIndex(camera_index)
        self._show_pixmap(self.sheet_label, loaded.result.sheet_path, 640)
        self._show_frames(loaded.result)
        self._fill_directions(loaded.result.count)
        for button in (self.open_button, self.save_sheet_button, self.save_zip_button):
            button.setEnabled(True)
        self._refresh_field()
        self._set_busy(None)
        self._sync_action_checks()
        parts = [f"{loaded.result.count}방향"]
        if loaded.walk is not None:
            parts.append("걷기")
        parts.extend(MOTIONS[kind].label for kind in loaded.motions)
        if loaded.actions:
            parts.append(f"행동 {len(loaded.actions)}개")
        self._append_log(f"최근 작업을 불러왔습니다: {loaded.result.output_dir.name} ({', '.join(parts)})")
        self.statusBar().showMessage(str(loaded.result.output_dir))
        reference = loaded.result.output_dir / "reference.png"
        if reference.is_file():
            self._reference = reference
            self.tileset_panel.set_reference_ready(True)

    def _reload_recent_list(self, select: Path | None = None) -> None:
        self.recent_combo.clear()
        sheets = list_recent_sheets(self._config.resolved_output_dir())
        if not sheets:
            self.recent_combo.addItem("최근 작업 없음", "")
            self.recent_button.setEnabled(False)
            return
        self.recent_button.setEnabled(True)
        for sheet in sheets:
            self.recent_combo.addItem(sheet.label(), str(sheet.folder))
        if select is not None:
            index = self.recent_combo.findData(str(select))
            if index >= 0:
                self.recent_combo.setCurrentIndex(index)

    def _set_busy(self, kind: str | None) -> None:
        busy = kind is not None
        has_sheet = self._result is not None
        self.generate_button.setEnabled(not busy)
        self.walk_button.setEnabled(has_sheet and not busy)
        self.motion_button.setEnabled(has_sheet and not busy)
        self.reclean_button.setEnabled(has_sheet and not busy)
        self.redo_button.setEnabled(has_sheet and not busy)
        self.action_button.setEnabled(has_sheet and not busy)
        for box in self.action_checks.values():
            box.setEnabled(not busy)
        self.save_character_button.setEnabled(has_sheet and not busy)
        has_saved = bool(self.character_combo.currentData())
        self.load_character_button.setEnabled(has_saved and not busy)
        self.edit_character_button.setEnabled(has_saved and not busy)
        self.cancel_walk_button.setEnabled(kind in {"walk", "action"})

    def _fill_directions(self, count: int) -> None:
        current = self.redo_combo.currentData()
        kind = str(self.redo_motion_combo.currentData() or "walk")
        self.redo_combo.clear()
        allowed = set(CARDINAL_CODES) if MOTIONS[kind].cardinal_only else None
        for direction in walk_order(count):
            if allowed is not None and direction.code not in allowed:
                continue
            self.redo_combo.addItem(f"{direction.label} ({direction.code})", direction.code)
        if current is not None:
            index = self.redo_combo.findData(current)
            if index >= 0:
                self.redo_combo.setCurrentIndex(index)

    def _on_redo_motion_changed(self) -> None:
        if self._result is not None:
            self._fill_directions(self._result.count)

    def _current_clips(
        self,
    ) -> tuple[dict[str, Image.Image], dict[str, list[Image.Image]], dict[str, str]] | None:
        if self._result is None:
            return None
        idle: dict[str, Image.Image] = {}
        labels: dict[str, str] = {}
        for frame in self._result.frames:
            idle[frame.code] = _load_rgba(frame.path)
            labels[frame.code] = frame.label
        walk = _motion_images(self._walk)
        return idle, walk, labels

    def _motion_clips(self) -> dict[str, dict[str, list[Image.Image]]]:
        clips = {kind: _motion_images(result) for kind, result in self._motions.items()}
        return {kind: frames for kind, frames in clips.items() if frames}

    def _refresh_field(self) -> None:
        clips = self._current_clips()
        if clips is None or self._result is None:
            return
        idle, walk, labels = clips
        self.field_view.set_clips(
            idle,
            walk,
            labels,
            self._result.count,
            self._action_images(),
            self._action_label_map(),
            self._motion_clips(),
        )
        self._sync_emote_buttons()

    def _sync_action_checks(self) -> None:
        ready = set(self._actions.clips) if self._actions else set()
        for spec in ACTIONS:
            box = self.action_checks[spec.action_id]
            made = spec.action_id in ready
            box.setText(f"{spec.key} {spec.label} (있음)" if made else f"{spec.key} {spec.label}")
            box.setChecked(not made)

    def _action_images(self) -> dict[str, list[Image.Image]]:
        if self._actions is None:
            return {}
        return {
            action_id: [_load_rgba(path) for path in paths]
            for action_id, paths in self._actions.clips.items()
        }

    def _action_label_map(self) -> dict[str, str]:
        if self._actions is None:
            return {}
        return dict(self._actions.labels)

    def _sync_emote_buttons(self) -> None:
        ready = self.field_view.available_actions()
        for action_id, button in self.emote_buttons.items():
            button.setEnabled(action_id in ready)

    def _play_action(self, action_id: str) -> None:
        self.tabs.setCurrentWidget(self.field_page)
        self.field_view.toggle_action(action_id)
        self.field_view.setFocus()

    def _save_character(self) -> None:
        clips = self._current_clips()
        if clips is None or self._result is None:
            QMessageBox.information(self, "캐릭터 저장", "먼저 방향 시트를 만드세요.")
            return
        name = self.character_name.text().strip()
        if not name:
            QMessageBox.information(self, "캐릭터 저장", "캐릭터 이름을 입력하세요.")
            return
        idle, walk, labels = clips
        if not walk:
            answer = QMessageBox.question(
                self,
                "캐릭터 저장",
                "걷기 시트가 없습니다. 서 있는 모습만 저장할까요?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if character_exists(name):
            answer = QMessageBox.question(
                self,
                "캐릭터 저장",
                f"'{name}' 캐릭터를 덮어쓸까요?\n서 있는 그림과 생성된 모든 동작·행동 프레임과 시트를 맞춰 저장합니다.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            folder = save_character(
                name,
                idle=idle,
                walk=walk,
                labels=labels,
                count=self._result.count,
                camera=self._result.camera,
                actions=self._action_images(),
                motions=self._motion_clips(),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "캐릭터 저장", str(exc))
            return
        self._reload_character_list(name)
        self._append_log(f"캐릭터 '{name}' 저장: {folder}")
        self.statusBar().showMessage(f"저장됨: {name}")

    def _load_character(self) -> None:
        name = str(self.character_combo.currentData() or "")
        if not name:
            return
        try:
            character = load_character(name)
        except ValueError as exc:
            QMessageBox.warning(self, "캐릭터 불러오기", str(exc))
            return
        self.character_name.setText(character.name)
        action_labels = {
            action_id: ACTION_BY_ID[action_id].label
            for action_id in character.actions
            if action_id in ACTION_BY_ID
        }
        self.field_view.set_clips(
            character.idle,
            character.walk,
            character.labels,
            character.count,
            character.actions,
            action_labels,
            character.motions,
        )
        self._sync_emote_buttons()
        self.tabs.setCurrentWidget(self.field_page)
        self._append_log(f"필드에 '{character.name}' 을 불러왔습니다.")
        self.statusBar().showMessage(f"필드: {character.name}")

    def _edit_character_on_sheet(self) -> None:
        name = str(self.character_combo.currentData() or "")
        if not name:
            return
        try:
            folder = stage_character_for_edit(name, self._config.resolved_output_dir())
            loaded = load_recent_sheet(folder)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "시트로 불러오기", str(exc))
            return
        self.character_name.setText(name)
        self._apply_loaded(loaded)
        self.tabs.setCurrentWidget(self.sheet_page)
        self._append_log(f"'{name}' 을 시트 편집용으로 불러왔습니다: {folder.name}")
        self.statusBar().showMessage(f"시트 편집: {name}")

    def _reload_character_list(self, select: str | None = None) -> None:
        self.character_combo.clear()
        names = list_characters()
        if not names:
            self.character_combo.addItem("저장된 캐릭터 없음", "")
            self.load_character_button.setEnabled(False)
            self.edit_character_button.setEnabled(False)
            return
        self.load_character_button.setEnabled(True)
        self.edit_character_button.setEnabled(True)
        for listed in names:
            self.character_combo.addItem(listed, listed)
        if select:
            index = self.character_combo.findData(select)
            if index >= 0:
                self.character_combo.setCurrentIndex(index)

    def _on_failure(self, message: str) -> None:
        self._append_log(message)
        QMessageBox.warning(self, "생성 실패", message)

    def _show_frames(self, result: GenerationResult) -> None:
        self._clear_frame_grid()
        columns = 4 if len(result.frames) > 4 else 2
        for index, frame in enumerate(result.frames):
            self._add_frame_cell(index, columns, frame.path, f"{frame.index:02d}  {frame.label} ({frame.code})")

    def _show_walk_frames(self, result: WalkResult) -> None:
        self._clear_frame_grid()
        for index, frame in enumerate(result.frames):
            caption = f"{frame.label} {frame.phase} {frame.phase_label}"
            self._add_frame_cell(index, 4, frame.path, caption)

    def _clear_frame_grid(self) -> None:
        while self.frame_grid.count():
            item = self.frame_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _add_frame_cell(self, index: int, columns: int, path: Path, caption_text: str) -> None:
        cell = QFrame()
        cell_layout = QVBoxLayout(cell)
        cell_layout.setContentsMargins(4, 4, 4, 4)
        image = QLabel()
        image.setObjectName("frame")
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setMinimumSize(120, 120)
        self._show_pixmap(image, path, 120)
        caption = QLabel(caption_text)
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cell_layout.addWidget(image)
        cell_layout.addWidget(caption)
        self.frame_grid.addWidget(cell, index // columns, index % columns)

    def _show_action_frames(self, result: ActionResult) -> None:
        self._clear_frame_grid()
        index = 0
        for spec in ACTIONS:
            paths = result.clips.get(spec.action_id) or []
            for phase, path in enumerate(paths, start=1):
                self._add_frame_cell(index, 4, path, f"{spec.label} {phase}")
                index += 1

    def _show_pixmap(self, label: QLabel, path: Path, edge: int) -> None:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            label.setText(path.name)
            return
        label.setPixmap(
            pixmap.scaled(
                edge,
                edge,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _open_folder(self) -> None:
        if self._result is None:
            return
        os.startfile(self._result.output_dir)  # noqa: S606 - local Windows folder

    def _save_sheet_as(self) -> None:
        sheet = self._visible_sheet()
        if sheet is None:
            return
        dest, _selected = QFileDialog.getSaveFileName(
            self, "스프라이트 시트 저장", sheet.name, "PNG (*.png)"
        )
        if dest:
            Path(dest).write_bytes(sheet.read_bytes())

    def _save_zip_as(self) -> None:
        if self._result is None:
            return
        dest, _selected = QFileDialog.getSaveFileName(
            self, "ZIP 저장", "sprites.zip", "ZIP (*.zip)"
        )
        if not dest:
            return
        try:
            names = export_job_zip(self._result.output_dir, Path(dest))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "ZIP 저장", str(exc))
            return
        action_count = sum(1 for name in names if name.startswith("actions/"))
        parts = ["방향 시트"]
        parts.extend(
            spec.label for spec in MOTIONS.values() if any(name.startswith(f"{spec.kind}/") for name in names)
        )
        if action_count:
            parts.append("행동")
        self._append_log(f"ZIP 저장: {dest} ({', '.join(parts)})")

    def _visible_sheet(self) -> Path | None:
        if self._walk and self._walk.sheet_path:
            return self._walk.sheet_path
        if self._result:
            return self._result.sheet_path
        return None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            typing = isinstance(QApplication.focusWidget(), (QLineEdit, QPlainTextEdit, QAbstractSpinBox))
            on_field = self.tabs.currentWidget() is self.field_page and not typing
            key = event.key()
            if on_field and key in ACTION_KEYS:
                if event.isAutoRepeat():
                    return True
                if event.type() == QEvent.Type.KeyPress:
                    self.field_view.toggle_action(ACTION_KEYS[key])
                return True
            if on_field and key == Qt.Key.Key_E:
                if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                    self.field_view.interact()
                return True
            if on_field and key == Qt.Key.Key_Space:
                if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                    if self.field_view.talking():
                        self.field_view.interact()
                    else:
                        self.field_view.jump()
                return True
            if on_field and key in ATTACK_KEYS:
                if event.isAutoRepeat():
                    return True
                if event.type() == QEvent.Type.KeyPress:
                    self.field_view.play_attack(ATTACK_KEYS[key])
                return True
            if on_field and key in MOVEMENT_KEYS:
                if event.isAutoRepeat():
                    return True
                if event.type() == QEvent.Type.KeyPress:
                    self.field_view.press_key(key)
                else:
                    self.field_view.release_key(key)
                return True
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:  # noqa: N802
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if self._walk_worker and self._walk_worker.isRunning():
            self._walk_worker.cancel()
            self._walk_worker.wait(2000)
        if self._action_worker and self._action_worker.isRunning():
            self._action_worker.cancel()
            self._action_worker.wait(2000)
        if self._tileset_worker and self._tileset_worker.isRunning():
            self._tileset_worker.wait(2000)
        if self._cleanup_worker and self._cleanup_worker.isRunning():
            self._cleanup_worker.wait(5000)
        if self._structure_worker and self._structure_worker.isRunning():
            self._structure_worker.wait(2000)
        if self._npc_base_worker and self._npc_base_worker.isRunning():
            self._npc_base_worker.wait(2000)
        if self._npc_idle_worker and self._npc_idle_worker.isRunning():
            self._npc_idle_worker.wait(2000)
        if self._npc_walk_worker and self._npc_walk_worker.isRunning():
            self._npc_walk_worker.wait(2000)
        super().closeEvent(event)

    def _generate_tileset(self) -> None:
        settings = self.tileset_panel.settings()
        if not settings.filled_material:
            QMessageBox.information(self, "타일셋", "채워진 바닥의 재질을 입력하세요.")
            return
        if settings.empty_mode == "material" and not settings.empty_material:
            QMessageBox.information(self, "타일셋", "빈 영역의 재질을 입력하세요.")
            return
        answer = QMessageBox.question(
            self,
            "타일셋",
            "탑다운 바닥 타일셋 1장을 만듭니다.\n이미지 편집 1회가 청구됩니다. 계속할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        reference = self.tileset_panel.theme_reference_path()
        if reference is None:
            settings.theme_reference = ""
            reference = self._reference if self.tileset_panel.wants_reference() else None
        self.tileset_panel.set_busy(True)
        self.tileset_panel.append_log("바닥 타일셋 생성을 시작합니다.")
        self._tileset_worker = TilesetWorker(self._config, settings, reference)
        self._tileset_worker.logged.connect(self.tileset_panel.append_log)
        self._tileset_worker.succeeded.connect(self._on_tileset_success)
        self._tileset_worker.failed.connect(self._on_tileset_failure)
        self._tileset_worker.finished.connect(lambda: self.tileset_panel.set_busy(False))
        self._tileset_worker.start()

    def _on_tileset_success(self, result: object) -> None:
        if not isinstance(result, TilesetResult):
            return
        try:
            tiles, atlas, _data = load_tileset(result.output_dir)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "타일셋", str(exc))
            return
        self.tileset_panel.show_result(atlas, tiles, f"생성됨: {result.output_dir.name}")
        self.tileset_panel.reload_recent(self._config.resolved_output_dir())
        self.tileset_panel.append_log("타일셋을 저장한 뒤 맵 탭에서 불러오세요.")

    def _on_tileset_failure(self, message: str) -> None:
        self.tileset_panel.append_log(message)
        QMessageBox.warning(self, "타일셋", message)

    def _load_recent_tileset(self) -> None:
        folder = self.tileset_panel.selected_recent()
        if not folder:
            return
        try:
            tiles, atlas, data = load_tileset(Path(folder))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "타일셋", str(exc))
            return
        material = str(data.get("filled_material") or Path(folder).name)
        self.tileset_panel.apply_manifest(data)
        self.tileset_panel.show_result(atlas, tiles, f"불러옴: {material}")
        self.tileset_panel.append_log(f"최근 타일셋을 열었습니다: {folder}")

    def _generate_structure(self) -> None:
        settings = self.structure_panel.settings()
        if not settings.subject:
            QMessageBox.information(self, "구조물", "구조물이 무엇인지 입력하세요.")
            return
        answer = QMessageBox.question(
            self,
            "구조물",
            "투명 배경 구조물을 1장으로 만듭니다.\n이미지 편집 1회가 청구됩니다. 계속할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self.structure_panel.set_busy(True)
        self.structure_panel.append_log("구조물 생성을 시작합니다.")
        self._structure_worker = StructureWorker(
            self._config,
            settings,
            self.structure_panel.reference_path(),
        )
        self._structure_worker.logged.connect(self.structure_panel.append_log)
        self._structure_worker.succeeded.connect(self._on_structure_success)
        self._structure_worker.failed.connect(self._on_structure_failure)
        self._structure_worker.finished.connect(lambda: self.structure_panel.set_busy(False))
        self._structure_worker.start()

    def _on_structure_success(self, result: object) -> None:
        if not isinstance(result, StructureResult):
            return
        try:
            frames, _data = load_structure(result.output_dir)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "구조물", str(exc))
            return
        self.structure_panel.show_result(frames, result.settings, f"생성됨: {result.output_dir.name}")
        self.structure_panel.reload_recent(self._config.resolved_output_dir())
        self.structure_panel.append_log("구조물을 저장한 뒤 맵 탭에서 불러오세요.")

    def _on_structure_failure(self, message: str) -> None:
        self.structure_panel.append_log(message)
        QMessageBox.warning(self, "구조물", message)

    def _generate_npc_base(self) -> None:
        settings = self.npc_panel.settings()
        if not settings.subject:
            QMessageBox.information(self, "NPC", "NPC가 무엇인지 설명을 입력하세요.")
            return
        answer = QMessageBox.question(
            self,
            "NPC 정면 생성",
            "정면 전신 이미지를 1장으로 만듭니다.\n이미지 편집 1회가 청구됩니다. 계속할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self.npc_panel.set_busy(True)
        self.npc_panel.append_log("NPC 정면 생성을 시작합니다.")
        self._npc_base_worker = NpcBaseWorker(self._config, settings)
        self._npc_base_worker.logged.connect(self.npc_panel.append_log)
        self._npc_base_worker.succeeded.connect(self._on_npc_base_success)
        self._npc_base_worker.failed.connect(self._on_npc_failure)
        self._npc_base_worker.finished.connect(lambda: self.npc_panel.set_busy(False))
        self._npc_base_worker.start()

    def _generate_npc_idle(self) -> None:
        base = self.npc_panel.base_image()
        if base is None:
            QMessageBox.information(self, "NPC", "먼저 정면 이미지를 만들거나 불러오세요.")
            return
        settings = self.npc_panel.settings()
        if not settings.subject:
            QMessageBox.information(self, "NPC", "NPC가 무엇인지 설명을 입력하세요.")
            return
        answer = QMessageBox.question(
            self,
            "NPC 정지 시트",
            "정면을 기준으로 상하좌우 정지 시트를 만듭니다.\n이미지 편집 1회가 청구됩니다. 계속할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self.npc_panel.set_busy(True)
        self.npc_panel.append_log("NPC 정지 시트 생성을 시작합니다.")
        self._npc_idle_worker = NpcIdleWorker(self._config, settings, base)
        self._npc_idle_worker.logged.connect(self.npc_panel.append_log)
        self._npc_idle_worker.succeeded.connect(self._on_npc_idle_success)
        self._npc_idle_worker.failed.connect(self._on_npc_failure)
        self._npc_idle_worker.finished.connect(lambda: self.npc_panel.set_busy(False))
        self._npc_idle_worker.start()

    def _generate_npc_walk(self) -> None:
        idle = self.npc_panel.idle_frames()
        if not idle:
            QMessageBox.information(self, "NPC", "먼저 정지 시트를 만드세요.")
            return
        settings = self.npc_panel.settings()
        answer = QMessageBox.question(
            self,
            "NPC 걷기 시트",
            "시트 탭과 같은 방식으로 방향별 걷기(2×2)를 만듭니다.\n"
            "남·서·북은 AI 생성, 동은 서 대칭입니다.\n"
            "이미지 편집 약 3회가 청구됩니다. 계속할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_options()
        if not self._config.api_key.strip():
            self._open_settings()
            if not self._config.api_key.strip():
                return
        self._apply_options()
        self.npc_panel.set_busy(True)
        self.npc_panel.append_log("NPC 걷기 시트 생성을 시작합니다.")
        self._npc_walk_worker = NpcWalkWorker(self._config, settings, idle)
        self._npc_walk_worker.logged.connect(self.npc_panel.append_log)
        self._npc_walk_worker.succeeded.connect(self._on_npc_walk_success)
        self._npc_walk_worker.failed.connect(self._on_npc_failure)
        self._npc_walk_worker.finished.connect(lambda: self.npc_panel.set_busy(False))
        self._npc_walk_worker.start()

    def _on_npc_base_success(self, result: object) -> None:
        if not isinstance(result, NpcBaseResult):
            return
        self.npc_panel.set_base(
            result.base,
            settings=result.settings,
            source=f"정면 생성됨: {result.output_dir.name}",
        )
        self.npc_panel.reload_recent(self._config.resolved_output_dir(), select=result.output_dir)

    def _on_npc_idle_success(self, result: object) -> None:
        if not isinstance(result, NpcIdleResult):
            return
        sheet = None
        sheet_path = result.sheet_path
        if sheet_path is not None and Path(sheet_path).is_file():
            try:
                with Image.open(sheet_path) as source:
                    sheet = source.convert("RGBA")
                    sheet.load()
            except OSError:
                sheet = None
        self.npc_panel.show_result(
            result.idle,
            self.npc_panel.walk_frames() or None,
            settings=result.settings,
            source=f"정지 시트 생성됨: {result.output_dir.name}",
            base=self.npc_panel.base_image(),
            idle_sheet=sheet,
        )
        if not self.npc_panel.name_edit.text().strip():
            self.npc_panel.name_edit.setText(result.settings.subject[:40])
        self.npc_panel.reload_recent(self._config.resolved_output_dir(), select=result.output_dir)

    def _on_npc_walk_success(self, result: object) -> None:
        if not isinstance(result, NpcWalkResult):
            return
        idle = result.idle or self.npc_panel.idle_frames()
        self.npc_panel.show_result(
            idle,
            result.walk,
            settings=result.settings,
            source=f"걷기 시트 생성됨: {result.output_dir.name}",
            base=self.npc_panel.base_image(),
        )
        self.npc_panel.set_walk_job(result.output_dir)
        self.npc_panel.reload_recent(self._config.resolved_output_dir(), select=result.output_dir)

    def _on_npc_failure(self, message: str) -> None:
        self.npc_panel.append_log(message)
        QMessageBox.warning(self, "NPC", message)

    def _load_recent_structure(self) -> None:
        folder = self.structure_panel.selected_recent()
        if not folder:
            return
        try:
            frames, data = load_structure(Path(folder))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "구조물", str(exc))
            return
        settings = StructureSettings(
            subject=str(data.get("subject") or ""),
            motion=str(data.get("motion") or ""),
            width_tiles=int(data.get("width_tiles") or 1),
            height_tiles=int(data.get("height_tiles") or 1),
            frames=int(data.get("frames") or len(frames)),
            fps=int(data.get("fps") or 4),
            block_mode=str(data.get("block_mode") or "base"),
            style=str(data.get("style") or ""),
            blocked=[bool(cell) for cell in data.get("blocked") or []],
            picture_width=float(data.get("target_width") or 1),
            picture_height=float(data.get("target_height") or 1),
            fit=str(data.get("fit") or FIT_CONTAIN),
            camera=str(data.get("camera") or "side"),
        )
        self.structure_panel.show_result(
            frames,
            settings,
            f"불러옴: {settings.subject}",
            legacy="target_width" not in data,
        )
        self.structure_panel.append_log(f"최근 구조물을 열었습니다: {folder}")

    def _test_map(self, game_map: object) -> None:
        if not isinstance(game_map, GameMap):
            return
        self.field_view.set_map(game_map)
        self.tabs.setCurrentWidget(self.field_page)
        self.field_view.setFocus()
        self.statusBar().showMessage("필드에서 맵을 시험합니다. 막힌 칸은 지나가지 못합니다.")

    def _on_map_deleted(self, name: str) -> None:
        self._reload_map_list()
        if hasattr(self, "world_panel"):
            self.world_panel.note_map_deleted(name)
        self.statusBar().showMessage(f"맵 삭제: {name}")

    def _on_map_saved(self, name: str) -> None:
        self._reload_map_list(name)
        if hasattr(self, "world_panel"):
            self.world_panel.note_map_saved(name)
        self.statusBar().showMessage(f"맵 저장: {name}")

    def _reload_map_list(self, select: str | None = None) -> None:
        self.map_combo.clear()
        names = list_maps()
        if not names:
            self.map_combo.addItem("저장된 맵 없음", "")
            self.load_map_button.setEnabled(False)
            return
        self.load_map_button.setEnabled(True)
        for name in names:
            self.map_combo.addItem(name, name)
        if select:
            index = self.map_combo.findData(select)
            if index >= 0:
                self.map_combo.setCurrentIndex(index)

    def _load_map_on_field(self) -> None:
        name = str(self.map_combo.currentData() or "")
        if not name:
            return
        try:
            game_map = load_map(name)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "맵", str(exc))
            return
        self.field_view.set_map(game_map)
        self.map_editor.set_game_map(game_map)
        self.field_view.setFocus()
        self.statusBar().showMessage(f"맵을 필드에 올렸습니다: {name}")

    def _clear_field_map(self) -> None:
        self.field_view.set_map(None)
        self.statusBar().showMessage("체크무늬 필드입니다.")

    def _append_log(self, message: str) -> None:
        self.log.appendPlainText(message)


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image


def _motion_images(result: WalkResult | None) -> dict[str, list[Image.Image]]:
    clips: dict[str, list[Image.Image]] = {}
    if result is None:
        return clips
    for frame in sorted(result.frames, key=lambda item: (item.code, item.phase)):
        clips.setdefault(frame.code, []).append(_load_rgba(frame.path))
    return clips
