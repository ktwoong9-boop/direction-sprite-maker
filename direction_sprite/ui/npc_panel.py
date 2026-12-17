"""NPC authoring: front image → 4-dir sheets → field motion."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.npc import (
    BEHAVIOR_LABELS,
    BEHAVIOR_WANDER,
    DEFAULT_HEIGHT,
    DEFAULT_PICTURE_H,
    DEFAULT_PICTURE_W,
    DEFAULT_SPEED,
    DEFAULT_STYLE,
    DEFAULT_WIDTH,
    FACE_LABELS,
    FACE_UPPER,
    FORM_AUTO,
    FORM_LABELS,
    MAX_FOOTPRINT,
    MAX_PICTURE,
    MAX_SPEED,
    MIN_FOOTPRINT,
    MIN_PICTURE,
    MIN_SPEED,
    NPC_CAMERAS,
    NPC_DIRECTION_LABELS,
    NPC_DIRECTIONS,
    DialogueFaceSettings,
    NpcSettings,
    behavior_label,
)
from direction_sprite.npc_gen import (
    DEFAULT_IDLE_GUTTER,
    list_recent_npc_jobs,
    load_recent_npc_job,
    reslice_walk_job,
    resolve_form,
    slice_idle_sheet,
)
from direction_sprite.npc_library import (
    delete_npc,
    list_saved_npcs,
    load_saved_npc,
    make_dialogue_face,
    make_placeholder_base,
    make_placeholder_sprites,
    npc_exists,
    save_npc,
)
from direction_sprite.structure import DEFAULT_CAMERA
from direction_sprite.ui.structure_preview import StructurePreview

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.bmp)"


class NpcPanel(QWidget):
    """Three-step NPC authoring: base → sheets → motion."""

    base_requested = pyqtSignal()
    generate_requested = pyqtSignal()
    walk_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._base: Image.Image | None = None
        self._idle: dict[str, Image.Image] = {}
        self._walk: dict[str, list[Image.Image]] = {}
        self._face: Image.Image | None = None
        self._idle_sheet: Image.Image | None = None
        self._walk_job: Path | None = None
        self._frame_index = 0
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._advance)
        self.reload_library()
        self._sync_step_buttons()
        self._refresh_preview()
        self._refresh_size_preview()

    def settings(self) -> NpcSettings:
        return NpcSettings(
            subject=self.subject_edit.text().strip(),
            motion=self.motion_edit.text().strip(),
            width_tiles=self.width_spin.value(),
            height_tiles=self.height_spin.value(),
            picture_width=self.picture_w_spin.value(),
            picture_height=self.picture_h_spin.value(),
            style=self.style_edit.text().strip(),
            camera=str(self.camera_combo.currentData() or DEFAULT_CAMERA),
            behavior=str(self.behavior_combo.currentData() or BEHAVIOR_WANDER),
            speed=self.speed_spin.value(),
            facing=str(self.facing_combo.currentData() or "S"),
            dialogue_face=DialogueFaceSettings(
                mode=str(self.face_mode_combo.currentData() or FACE_UPPER),
                scale=self.face_scale_spin.value(),
            ),
            form=str(self.form_combo.currentData() or FORM_AUTO),
        ).normalized()

    def base_image(self) -> Image.Image | None:
        return self._base

    def idle_frames(self) -> dict[str, Image.Image]:
        return self._idle

    def walk_frames(self) -> dict[str, list[Image.Image]]:
        return self._walk

    def dialogue_face(self) -> Image.Image | None:
        return self._face

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for button in (
            self.base_button,
            self.load_image_button,
            self.placeholder_base_button,
            self.idle_button,
            self.walk_button,
            self.placeholder_sheet_button,
            self.save_button,
            self.reset_button,
        ):
            button.setEnabled(not busy)
        if not busy:
            self._sync_step_buttons()

    def set_base(
        self,
        image: Image.Image,
        *,
        settings: NpcSettings | None = None,
        source: str = "",
    ) -> None:
        if settings is not None:
            self._apply_settings(settings)
        self._base = image.convert("RGBA")
        self._idle = {}
        self._walk = {}
        self._face = None
        self._idle_sheet = None
        self._walk_job = None
        self._timer.stop()
        if not self.name_edit.text().strip() and self.settings().subject:
            self.name_edit.setText(self.settings().subject[:40])
        self._sync_step_buttons()
        self._refresh_preview()
        if source:
            self.append_log(source)

    def show_result(
        self,
        idle: dict[str, Image.Image],
        walk: dict[str, list[Image.Image]] | None = None,
        *,
        settings: NpcSettings | None = None,
        source: str = "",
        base: Image.Image | None = None,
        idle_sheet: Image.Image | None = None,
    ) -> None:
        if base is not None:
            self._base = base.convert("RGBA")
        self._idle = dict(idle)
        self._walk = {code: list(frames) for code, frames in (walk or {}).items()}
        if idle_sheet is not None:
            self._idle_sheet = idle_sheet.convert("RGBA")
        if settings is not None:
            self._apply_settings(settings)
        if self._base is None and "S" in self._idle:
            self._base = self._idle["S"]
        south = self._idle.get("S") or (next(iter(self._idle.values())) if self._idle else None)
        if south is not None:
            self._face = make_dialogue_face(south, self.settings().dialogue_face.mode)
        self._frame_index = 0
        self._sync_step_buttons()
        self._refresh_preview()
        if source:
            self.append_log(source)
        if self._walk:
            self._timer.start()
        else:
            self._timer.stop()

    def append_log(self, message: str) -> None:
        self.log_view.appendPlainText(message)

    def _build(self) -> None:
        self._busy = False
        root = QHBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 4, 0)
        self.size_preview = StructurePreview()
        self.size_preview.set_contain_content(True)
        self.size_preview.set_message("정면·시트를 만들면 캐릭터(2칸)와 크기를 비교합니다")
        self.size_preview.setMinimumSize(300, 280)
        left_layout.addWidget(self.size_preview, 4)
        thumbs = QHBoxLayout()
        self.base_preview = QLabel("정면")
        self.base_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.base_preview.setMinimumSize(100, 120)
        self.base_preview.setObjectName("frame")
        thumbs.addWidget(self.base_preview, 1)
        self.sheet_preview = QLabel("시트")
        self.sheet_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sheet_preview.setMinimumSize(100, 120)
        self.sheet_preview.setObjectName("frame")
        thumbs.addWidget(self.sheet_preview, 1)
        self.face_preview = QLabel("대화")
        self.face_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.face_preview.setMinimumSize(80, 120)
        self.face_preview.setObjectName("frame")
        thumbs.addWidget(self.face_preview, 1)
        left_layout.addLayout(thumbs)
        self.facing_preview_combo = QComboBox()
        for code in NPC_DIRECTIONS:
            self.facing_preview_combo.addItem(NPC_DIRECTION_LABELS[code], code)
        self.facing_preview_combo.currentIndexChanged.connect(self._refresh_preview)
        left_layout.addWidget(self.facing_preview_combo)
        splitter.addWidget(left)

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right = QWidget()
        form_host = QVBoxLayout(right)
        form_host.setContentsMargins(4, 0, 4, 0)

        step1 = QGroupBox("1. 정면 이미지")
        form = QFormLayout(step1)
        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("예: 카페 바리스타, 경비원 / 고슴도치, 코끼리 / 보물상자")
        form.addRow("설명", self.subject_edit)
        self.form_combo = QComboBox()
        for key, label in FORM_LABELS:
            self.form_combo.addItem(label, key)
        self.form_combo.setCurrentIndex(self.form_combo.findData(FORM_AUTO))
        self.form_combo.setToolTip(
            "순수 동물·생물: 사람 몸·옷·소품 없이 실제 동물 모습으로 만듭니다.\n"
            "사물·물체: 얼굴·팔다리 없는 물건으로 만듭니다.\n"
            "캐릭터: 사람이나 의인화된 캐릭터로 만듭니다.\n"
            "자동 판별: 설명·추가 안내의 단어로 추측합니다."
        )
        self.form_hint = QLabel()
        self.form_hint.setStyleSheet("color: #888;")
        form_row = QHBoxLayout()
        form_row.addWidget(self.form_combo, 1)
        form_row.addWidget(self.form_hint)
        form.addRow("형태", form_row)
        self.motion_edit = QLineEdit()
        self.motion_edit.setPlaceholderText("옷차림·소품·분위기 (선택)")
        form.addRow("추가 안내", self.motion_edit)
        self.form_combo.currentIndexChanged.connect(self._refresh_form_hint)
        self.subject_edit.textChanged.connect(self._refresh_form_hint)
        self.motion_edit.textChanged.connect(self._refresh_form_hint)
        self.camera_combo = QComboBox()
        for key, (label, _prompt) in NPC_CAMERAS.items():
            self.camera_combo.addItem(label, key)
        side = self.camera_combo.findData(DEFAULT_CAMERA)
        if side >= 0:
            self.camera_combo.setCurrentIndex(side)
        form.addRow("시점", self.camera_combo)
        self.style_edit = QLineEdit(DEFAULT_STYLE)
        form.addRow("스타일", self.style_edit)
        base_actions = QHBoxLayout()
        self.base_button = QPushButton("정면 이미지 생성")
        self.base_button.setObjectName("primary")
        self.base_button.setToolTip("설명으로 NPC 정면 전신 1장을 AI로 만듭니다.")
        self.base_button.clicked.connect(self.base_requested.emit)
        base_actions.addWidget(self.base_button)
        self.load_image_button = QPushButton("이미지 불러오기")
        self.load_image_button.clicked.connect(self._load_image_file)
        base_actions.addWidget(self.load_image_button)
        self.placeholder_base_button = QPushButton("임시 도안(정면)")
        self.placeholder_base_button.setToolTip("API 없이 정면 실루엣만 만듭니다.")
        self.placeholder_base_button.clicked.connect(self._make_placeholder_base)
        base_actions.addWidget(self.placeholder_base_button)
        form.addRow(base_actions)
        form_host.addWidget(step1)

        size_box = QGroupBox("맵 크기 (캐릭터와 비교·수정)")
        size_form = QFormLayout(size_box)
        size_row = QHBoxLayout()
        self.width_spin = QSpinBox()
        self.height_spin = QSpinBox()
        for spin, value in ((self.width_spin, DEFAULT_WIDTH), (self.height_spin, DEFAULT_HEIGHT)):
            spin.setRange(MIN_FOOTPRINT, MAX_FOOTPRINT)
            spin.setValue(value)
            spin.valueChanged.connect(self._refresh_size_preview)
            size_row.addWidget(spin)
        size_form.addRow("바닥 칸(가로·세로)", size_row)
        picture_row = QHBoxLayout()
        self.picture_w_spin = QDoubleSpinBox()
        self.picture_h_spin = QDoubleSpinBox()
        for spin, value in ((self.picture_w_spin, DEFAULT_PICTURE_W), (self.picture_h_spin, DEFAULT_PICTURE_H)):
            spin.setRange(MIN_PICTURE, MAX_PICTURE)
            spin.setSingleStep(0.25)
            spin.setDecimals(2)
            spin.setValue(value)
            spin.valueChanged.connect(self._refresh_size_preview)
            picture_row.addWidget(spin)
        size_form.addRow("그림 크기(칸)", picture_row)
        self.actual_label = QLabel("")
        self.actual_label.setWordWrap(True)
        size_form.addRow("맵에서 크기", self.actual_label)
        size_hint = QLabel(
            "왼쪽 미리보기에서 캐릭터(높이 2칸)와 비교하세요. "
            "이미 만든 뒤에도 다시 생성하지 않고 그림 크기만 바꿀 수 있습니다."
        )
        size_hint.setWordWrap(True)
        size_form.addRow(size_hint)
        form_host.addWidget(size_box)

        step2 = QGroupBox("2. 상하좌우 스프라이트 시트")
        sheet_form = QFormLayout(step2)
        sheet_actions = QHBoxLayout()
        self.idle_button = QPushButton("정지 시트 생성")
        self.idle_button.setToolTip("정면 이미지를 기준으로 상하좌우 정지 시트를 만듭니다.")
        self.idle_button.clicked.connect(self.generate_requested.emit)
        sheet_actions.addWidget(self.idle_button)
        self.walk_button = QPushButton("걷기 시트 생성")
        self.walk_button.setToolTip(
            "시트 탭과 같이 방향별 2×2 걷기를 만듭니다. 동은 서 대칭. 이미지 편집 약 3회."
        )
        self.walk_button.clicked.connect(self.walk_requested.emit)
        sheet_actions.addWidget(self.walk_button)
        self.placeholder_sheet_button = QPushButton("임시 시트")
        self.placeholder_sheet_button.setToolTip("API 없이 정면에서 상하좌우 임시 시트를 만듭니다.")
        self.placeholder_sheet_button.clicked.connect(self._make_placeholder_sheets)
        sheet_actions.addWidget(self.placeholder_sheet_button)
        sheet_form.addRow(sheet_actions)
        repair_row = QHBoxLayout()
        self.gutter_spin = QSpinBox()
        self.gutter_spin.setRange(0, 120)
        self.gutter_spin.setValue(DEFAULT_IDLE_GUTTER)
        self.gutter_spin.setSuffix(" px")
        self.gutter_spin.setToolTip(
            "좌우 칸 사이 틈새(px). 이웃 방향이 겹치면 키운 뒤 「간섭 정리」. "
            "위아래는 작게만 정리해서 머리·귀가 잘리지 않습니다."
        )
        repair_row.addWidget(QLabel("칸 틈새"))
        repair_row.addWidget(self.gutter_spin)
        self.reslice_button = QPushButton("간섭 정리")
        self.reslice_button.setEnabled(False)
        self.reslice_button.setToolTip(
            "저장된 정지 시트(와 최근 걷기 스트립)를 그림 모양을 따라 다시 나눕니다. "
            "API 없이 방향 간섭·잘림만 고칩니다."
        )
        self.reslice_button.clicked.connect(self._reslice_idle)
        repair_row.addWidget(self.reslice_button)
        self.replace_facing_button = QPushButton("이 방향 PNG 교체")
        self.replace_facing_button.setEnabled(False)
        self.replace_facing_button.setToolTip("미리보기에서 고른 방향 정지 이미지만 PNG로 바꿉니다.")
        self.replace_facing_button.clicked.connect(self._replace_facing_image)
        repair_row.addWidget(self.replace_facing_button)
        self.load_sheet_button = QPushButton("시트 불러 나누기")
        self.load_sheet_button.setToolTip("2×2 정지 시트 PNG를 열어 틈새로 나눕니다.")
        self.load_sheet_button.clicked.connect(self._load_idle_sheet_file)
        repair_row.addWidget(self.load_sheet_button)
        sheet_form.addRow(repair_row)
        form_host.addWidget(step2)

        step3 = QGroupBox("3. 움직임 설정")
        behavior_form = QFormLayout(step3)
        self.behavior_combo = QComboBox()
        for key, label in BEHAVIOR_LABELS:
            self.behavior_combo.addItem(label, key)
        wander = self.behavior_combo.findData(BEHAVIOR_WANDER)
        if wander >= 0:
            self.behavior_combo.setCurrentIndex(wander)
        behavior_form.addRow("움직임", self.behavior_combo)
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(MIN_SPEED, MAX_SPEED)
        self.speed_spin.setSingleStep(0.25)
        self.speed_spin.setValue(DEFAULT_SPEED)
        behavior_form.addRow("속도", self.speed_spin)
        self.facing_combo = QComboBox()
        for code in NPC_DIRECTIONS:
            self.facing_combo.addItem(NPC_DIRECTION_LABELS[code], code)
        behavior_form.addRow("기본 방향", self.facing_combo)
        self.face_mode_combo = QComboBox()
        for key, label in FACE_LABELS:
            self.face_mode_combo.addItem(label, key)
        upper = self.face_mode_combo.findData(FACE_UPPER)
        if upper >= 0:
            self.face_mode_combo.setCurrentIndex(upper)
        self.face_mode_combo.currentIndexChanged.connect(self._rebuild_face)
        behavior_form.addRow("대화 얼굴", self.face_mode_combo)
        self.face_scale_spin = QDoubleSpinBox()
        self.face_scale_spin.setRange(1.0, 3.0)
        self.face_scale_spin.setSingleStep(0.1)
        self.face_scale_spin.setValue(1.5)
        behavior_form.addRow("얼굴 확대", self.face_scale_spin)
        save_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("NPC 이름")
        save_row.addWidget(self.name_edit, 1)
        self.save_button = QPushButton("NPC 저장")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save)
        save_row.addWidget(self.save_button)
        self.reset_button = QPushButton("새로 만들기")
        self.reset_button.clicked.connect(self._reset)
        save_row.addWidget(self.reset_button)
        behavior_form.addRow(save_row)
        form_host.addWidget(step3)

        recent_box = QGroupBox("최근 생성")
        recent_layout = QVBoxLayout(recent_box)
        recent_row = QHBoxLayout()
        self.recent_combo = QComboBox()
        self.recent_button = QPushButton("최근 생성 열기")
        self.recent_button.setEnabled(False)
        self.recent_button.setToolTip("정면·정지·걷기 생성 폴더를 열어 이어서 작업합니다.")
        self.recent_button.clicked.connect(self._load_recent)
        recent_row.addWidget(self.recent_combo, 1)
        recent_row.addWidget(self.recent_button)
        recent_layout.addLayout(recent_row)
        form_host.addWidget(recent_box)

        library_box = QGroupBox("보관함")
        library_layout = QVBoxLayout(library_box)
        self.library_combo = QComboBox()
        library_layout.addWidget(self.library_combo)
        library_buttons = QHBoxLayout()
        self.load_button = QPushButton("불러와 편집")
        self.load_button.setToolTip(
            "저장된 NPC를 열어 정면·시트 재생성, 크기·움직임 설정을 바꾼 뒤 다시 저장할 수 있습니다."
        )
        self.load_button.clicked.connect(self._load_selected)
        library_buttons.addWidget(self.load_button)
        self.delete_button = QPushButton("삭제")
        self.delete_button.clicked.connect(self._delete_selected)
        library_buttons.addWidget(self.delete_button)
        self.refresh_button = QPushButton("새로고침")
        self.refresh_button.clicked.connect(self.reload_library)
        library_buttons.addWidget(self.refresh_button)
        library_layout.addLayout(library_buttons)
        form_host.addWidget(library_box)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(120)
        self.log_view.setPlaceholderText(
            "1) 정면 이미지 → 2) 상하좌우 정지·걷기 시트 → 3) 필드 움직임·대화 얼굴 후 저장합니다."
        )
        form_host.addWidget(self.log_view)
        form_host.addStretch(1)
        right_scroll.setWidget(right)
        splitter.addWidget(right_scroll)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter)

    def reload_library(self) -> None:
        current = str(self.library_combo.currentData() or "")
        self.library_combo.blockSignals(True)
        self.library_combo.clear()
        names = list_saved_npcs()
        if not names:
            self.library_combo.addItem("저장된 NPC 없음", "")
            self.load_button.setEnabled(False)
            self.delete_button.setEnabled(False)
        else:
            self.load_button.setEnabled(True)
            self.delete_button.setEnabled(True)
            for name, _preview in names:
                self.library_combo.addItem(name, name)
            index = self.library_combo.findData(current)
            if index >= 0:
                self.library_combo.setCurrentIndex(index)
        self.library_combo.blockSignals(False)

    def reload_recent(self, output_dir: Path, select: Path | None = None) -> None:
        current = str(select) if select is not None else str(self.recent_combo.currentData() or "")
        self.recent_combo.clear()
        folders = list_recent_npc_jobs(output_dir)
        if not folders:
            self.recent_combo.addItem("최근 생성 없음", "")
            self.recent_button.setEnabled(False)
            return
        self.recent_button.setEnabled(True)
        for folder in folders:
            try:
                data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
                subject = str(data.get("subject") or "")
                kind = str(data.get("kind") or "")
                label = f"{folder.name}" + (f" · {subject}" if subject else f" · {kind}")
            except (OSError, json.JSONDecodeError, TypeError):
                label = folder.name
            self.recent_combo.addItem(label, str(folder))
        index = self.recent_combo.findData(current)
        if index >= 0:
            self.recent_combo.setCurrentIndex(index)

    def selected_recent(self) -> str:
        return str(self.recent_combo.currentData() or "")

    def _load_recent(self) -> None:
        folder = self.selected_recent()
        if not folder:
            return
        try:
            job = load_recent_npc_job(Path(folder))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        settings = job["settings"]
        assert isinstance(settings, NpcSettings)
        kind = str(job.get("kind") or "")
        base = job.get("base")
        idle = job.get("idle") if isinstance(job.get("idle"), dict) else {}
        walk = job.get("walk") if isinstance(job.get("walk"), dict) else {}
        if not self.name_edit.text().strip() and settings.subject:
            self.name_edit.setText(settings.subject[:40])
        if kind == "npc_base" and isinstance(base, Image.Image):
            self.set_base(base, settings=settings, source=f"최근 정면을 열었습니다: {Path(folder).name}")
        else:
            self._idle_sheet = None
            strips = Path(folder) / "walk" / "strips"
            self._walk_job = Path(folder) if strips.is_dir() else None
            sheet = job.get("sheet")
            gutter = job.get("seam_gutter")
            if isinstance(gutter, int) and gutter > 0:
                self.gutter_spin.setValue(gutter)
            self.show_result(
                idle if isinstance(idle, dict) else {},
                walk if isinstance(walk, dict) else None,
                settings=settings,
                source=(
                    f"최근 생성을 열었습니다: {Path(folder).name}\n"
                    "이어서 시트 생성·크기·움직임을 조정한 뒤 저장하세요."
                ),
                base=base if isinstance(base, Image.Image) else None,
                idle_sheet=sheet if isinstance(sheet, Image.Image) else None,
            )
        self._sync_step_buttons()
        if not self._busy:
            self.base_button.setEnabled(True)
            self.load_image_button.setEnabled(True)
            self.placeholder_base_button.setEnabled(True)

    def _sync_step_buttons(self) -> None:
        if getattr(self, "_busy", False):
            return
        has_base = self._base is not None
        has_idle = bool(self._idle)
        has_sheet = self._idle_sheet is not None
        self.idle_button.setEnabled(has_base)
        self.placeholder_sheet_button.setEnabled(has_base)
        self.walk_button.setEnabled(has_idle)
        self.save_button.setEnabled(has_idle)
        self.reslice_button.setEnabled(has_sheet or self._walk_job is not None)
        self.replace_facing_button.setEnabled(has_idle)

    def _make_placeholder_base(self) -> None:
        settings = self.settings()
        if not settings.subject:
            QMessageBox.information(self, "NPC", "NPC가 무엇인지 설명을 입력하세요.")
            return
        self.set_base(make_placeholder_base(settings), source="임시 정면 도안을 만들었습니다. 이어서 시트를 만드세요.")

    def _make_placeholder_sheets(self) -> None:
        if self._base is None:
            QMessageBox.information(self, "NPC", "먼저 정면 이미지를 만드세요.")
            return
        settings = self.settings()
        idle, walk = make_placeholder_sprites(settings, base=self._base)
        self.show_result(
            idle,
            walk,
            settings=settings,
            source="임시 상하좌우 시트를 만들었습니다. 움직임을 설정한 뒤 저장하세요.",
            base=self._base,
        )

    def _load_image_file(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(self, "NPC 정면 이미지", "", IMAGE_FILTER)
        if not path:
            return
        try:
            with Image.open(path) as source:
                image = source.convert("RGBA")
                image.load()
        except OSError as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        if not self.name_edit.text().strip():
            self.name_edit.setText(Path(path).stem[:40])
        self.set_base(image, source=f"정면 이미지를 불러왔습니다: {Path(path).name}")

    def _save(self) -> None:
        if not self._idle:
            QMessageBox.information(self, "NPC 저장", "먼저 상하좌우 정지 시트를 만드세요.")
            return
        name = self.name_edit.text().strip() or self.settings().subject
        if not name:
            QMessageBox.information(self, "NPC 저장", "NPC 이름을 입력하세요.")
            return
        if npc_exists(name):
            answer = QMessageBox.question(self, "NPC 저장", f"'{name}' NPC를 덮어쓸까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            folder = save_npc(
                name,
                settings=self.settings(),
                idle=self._idle,
                walk=self._walk,
                dialogue_face_image=self._face,
                base=self._base,
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "NPC 저장", str(exc))
            return
        self.name_edit.setText(name)
        self.reload_library()
        index = self.library_combo.findData(name)
        if index >= 0:
            self.library_combo.setCurrentIndex(index)
        self.append_log(f"저장했습니다: {folder}")

    def _load_selected(self) -> None:
        name = str(self.library_combo.currentData() or "")
        if not name:
            return
        try:
            saved = load_saved_npc(name)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self.name_edit.setText(saved.name)
        base = saved.base
        if base is None and saved.idle:
            base = saved.idle.get("S") or next(iter(saved.idle.values()))
        self._idle_sheet = None
        self._walk_job = None
        self.show_result(
            saved.idle,
            saved.walk,
            settings=saved.settings,
            source=(
                f"편집용으로 불러왔습니다: {saved.name} · {behavior_label(saved.behavior)} · 속도 {saved.speed}\n"
                "정면·정지·걷기를 다시 만들거나, 크기·움직임을 고친 뒤 「NPC 저장」하세요."
            ),
            base=base,
        )
        if saved.dialogue_face_image is not None:
            self._face = saved.dialogue_face_image
        self._sync_step_buttons()
        self._refresh_preview()
        # Keep generation entry points available for rework.
        if not self._busy:
            self.base_button.setEnabled(True)
            self.load_image_button.setEnabled(True)
            self.placeholder_base_button.setEnabled(True)

    def _delete_selected(self) -> None:
        name = str(self.library_combo.currentData() or "")
        if not name:
            return
        answer = QMessageBox.question(self, "NPC 삭제", f"'{name}' 보관함을 지울까요?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_npc(name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self.reload_library()
        self.append_log(f"삭제했습니다: {name}")

    def set_walk_job(self, folder: Path | None) -> None:
        self._walk_job = Path(folder) if folder else None
        self._sync_step_buttons()

    def _reslice_idle(self) -> None:
        if self._idle_sheet is None and self._walk_job is None:
            QMessageBox.information(self, "NPC", "먼저 정지 시트를 만들거나 「시트 불러 나누기」로 열어 주세요.")
            return
        gutter = self.gutter_spin.value()
        idle = dict(self._idle)
        walk = self._walk or None
        notes: list[str] = []
        try:
            if self._idle_sheet is not None:
                idle = slice_idle_sheet(self._idle_sheet, self._base, seam_gutter=gutter)
                notes.append("정지 시트")
            if self._walk_job is not None and idle:
                idle, walk = reslice_walk_job(self._walk_job, idle)
                notes.append(f"걷기 스트립({self._walk_job.name})")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self.show_result(
            idle,
            walk,
            settings=self.settings(),
            source=f"{' · '.join(notes)}을(를) 그림 모양을 따라 다시 나눴습니다.",
            base=self._base,
            idle_sheet=self._idle_sheet,
        )

    def _load_idle_sheet_file(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(self, "정지 시트(2×2) 불러오기", "", IMAGE_FILTER)
        if not path:
            return
        try:
            with Image.open(path) as source:
                sheet = source.convert("RGBA")
                sheet.load()
        except OSError as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self._idle_sheet = sheet
        gutter = self.gutter_spin.value()
        try:
            idle = slice_idle_sheet(sheet, self._base, seam_gutter=gutter)
        except ValueError as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self.show_result(
            idle,
            self._walk or None,
            settings=self.settings(),
            source=f"시트를 불러 틈새 {gutter}px로 나눴습니다: {Path(path).name}",
            base=self._base,
            idle_sheet=sheet,
        )

    def _replace_facing_image(self) -> None:
        if not self._idle:
            QMessageBox.information(self, "NPC", "먼저 정지 시트를 만드세요.")
            return
        code = str(self.facing_preview_combo.currentData() or "S")
        label = NPC_DIRECTION_LABELS.get(code, code)
        path, _selected = QFileDialog.getOpenFileName(
            self, f"{label} 방향 정지 이미지 교체", "", IMAGE_FILTER
        )
        if not path:
            return
        try:
            with Image.open(path) as source:
                image = source.convert("RGBA")
                image.load()
        except OSError as exc:
            QMessageBox.warning(self, "NPC", str(exc))
            return
        self._idle[code] = image
        if code == "S":
            self._face = make_dialogue_face(image, self.settings().dialogue_face.mode)
        self._sync_step_buttons()
        self._refresh_preview()
        self._refresh_size_preview()
        self.append_log(f"{label} 방향 이미지를 교체했습니다: {Path(path).name}")

    def _reset(self) -> None:
        self._base = None
        self._idle = {}
        self._walk = {}
        self._face = None
        self._idle_sheet = None
        self._walk_job = None
        self._timer.stop()
        self.subject_edit.clear()
        self.motion_edit.clear()
        self.form_combo.setCurrentIndex(self.form_combo.findData(FORM_AUTO))
        self.name_edit.clear()
        self.width_spin.setValue(DEFAULT_WIDTH)
        self.height_spin.setValue(DEFAULT_HEIGHT)
        self.picture_w_spin.setValue(DEFAULT_PICTURE_W)
        self.picture_h_spin.setValue(DEFAULT_PICTURE_H)
        self.style_edit.setText(DEFAULT_STYLE)
        self.speed_spin.setValue(DEFAULT_SPEED)
        self._sync_step_buttons()
        self._refresh_preview()
        self.append_log("입력을 비웠습니다. 1단계 정면 이미지부터 다시 만드세요.")

    def _refresh_form_hint(self, *_args) -> None:
        if not hasattr(self, "form_hint"):
            return
        if self.form_combo.currentData() != FORM_AUTO:
            self.form_hint.setText("")
            return
        settings = NpcSettings(
            subject=self.subject_edit.text(),
            motion=self.motion_edit.text() if hasattr(self, "motion_edit") else "",
        )
        label = dict(FORM_LABELS).get(resolve_form(settings), "")
        self.form_hint.setText(f"→ {label.split(' (')[0]}" if settings.subject.strip() else "")

    def _apply_settings(self, settings: NpcSettings) -> None:
        self.subject_edit.setText(settings.subject)
        form_index = self.form_combo.findData(settings.form)
        if form_index >= 0:
            self.form_combo.setCurrentIndex(form_index)
        self.motion_edit.setText(settings.motion)
        self.width_spin.setValue(settings.width_tiles)
        self.height_spin.setValue(settings.height_tiles)
        self.picture_w_spin.setValue(settings.picture_width)
        self.picture_h_spin.setValue(settings.picture_height)
        self.style_edit.setText(settings.style)
        camera = self.camera_combo.findData(settings.camera)
        if camera >= 0:
            self.camera_combo.setCurrentIndex(camera)
        behavior = self.behavior_combo.findData(settings.behavior)
        if behavior >= 0:
            self.behavior_combo.setCurrentIndex(behavior)
        self.speed_spin.setValue(settings.speed)
        facing = self.facing_combo.findData(settings.facing)
        if facing >= 0:
            self.facing_combo.setCurrentIndex(facing)
        face = self.face_mode_combo.findData(settings.dialogue_face.mode)
        if face >= 0:
            self.face_mode_combo.setCurrentIndex(face)
        self.face_scale_spin.setValue(settings.dialogue_face.scale)

    def _rebuild_face(self) -> None:
        south = self._idle.get("S")
        if south is None and self._base is not None:
            south = self._base
        if south is None:
            return
        self._face = make_dialogue_face(south, str(self.face_mode_combo.currentData() or FACE_UPPER))
        self._refresh_preview()

    def _advance(self) -> None:
        if not self._walk:
            return
        self._frame_index += 1
        self._refresh_preview()

    def _compare_image(self) -> Image.Image | None:
        """Image shown next to the character scale guide (prefer south idle, else base)."""
        code = str(self.facing_preview_combo.currentData() or "S")
        frames = self._walk.get(code) or []
        if frames:
            return frames[self._frame_index % len(frames)]
        if code in self._idle:
            return self._idle[code]
        if "S" in self._idle:
            return self._idle["S"]
        return self._base

    def _refresh_size_preview(self) -> None:
        foot_w = self.width_spin.value()
        foot_h = self.height_spin.value()
        pic_w = self.picture_w_spin.value()
        pic_h = self.picture_h_spin.value()
        self.actual_label.setText(f"가로 {pic_w:g}칸 × 높이 {pic_h:g}칸 (캐릭터 높이 2칸)")
        self.size_preview.set_scene(
            (foot_w, foot_h),
            [False] * (foot_w * foot_h),
            (pic_w, pic_h),
        )
        sizes: list[tuple[float, float]] = []
        for image in self._idle.values():
            box = image.convert("RGBA").getchannel("A").point(lambda v: 255 if v >= 16 else 0).getbbox()
            if box is not None:
                sizes.append((float(box[2] - box[0]), float(box[3] - box[1])))
        for frames in self._walk.values():
            for image in frames:
                box = image.convert("RGBA").getchannel("A").point(lambda v: 255 if v >= 16 else 0).getbbox()
                if box is not None:
                    sizes.append((float(box[2] - box[0]), float(box[3] - box[1])))
        self.size_preview.set_content_sizes(sizes)
        image = self._compare_image()
        if image is None:
            self.size_preview.set_frame(None)
        else:
            self.size_preview.set_frame(_pixmap(image))

    def _refresh_preview(self) -> None:
        if self._base is None:
            self.base_preview.setText("정면")
            self.base_preview.setPixmap(QPixmap())
        else:
            self.base_preview.setPixmap(
                _pixmap(self._base).scaled(
                    90,
                    110,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.base_preview.setText("")

        code = str(self.facing_preview_combo.currentData() or "S")
        frames = self._walk.get(code) or []
        if frames:
            image = frames[self._frame_index % len(frames)]
        else:
            image = self._idle.get(code) or self._idle.get("S")
        if image is None:
            self.sheet_preview.setText("시트")
            self.sheet_preview.setPixmap(QPixmap())
        else:
            self.sheet_preview.setPixmap(
                _pixmap(image).scaled(
                    90,
                    110,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.sheet_preview.setText("")

        if self._face is None:
            self.face_preview.setText("대화")
            self.face_preview.setPixmap(QPixmap())
        else:
            self.face_preview.setPixmap(
                _pixmap(self._face).scaled(
                    80,
                    80,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.face_preview.setText("")
        self._refresh_size_preview()


def _pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())
