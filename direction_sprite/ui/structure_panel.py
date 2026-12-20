"""Controls for a transparent, optionally animated prop."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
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

from direction_sprite.structure import (
    BLOCK_LABELS,
    DEFAULT_CAMERA,
    DEFAULT_STYLE,
    FIT_CONTAIN,
    FIT_LABELS,
    FRAME_CHOICES,
    MAX_FOOTPRINT,
    MAX_PICTURE,
    MIN_PICTURE,
    STRUCTURE_CAMERAS,
    StructureSettings,
    default_blocked,
    list_structures,
    mode_for_mask,
    bottom_empty_pixels,
    crop_frames_bottom,
    drop_footprint_bottom,
    picture_tiles,
    remap_blocked,
    resolve_blocked,
    stabilize_structure_frames,
    tighten_frames,
    visible_tiles,
)
from direction_sprite.structure_library import (
    delete_structure,
    list_saved_structures,
    load_saved_structure,
    save_structure,
    structure_exists,
)
from direction_sprite.ui.footprint_grid import FootprintGrid
from direction_sprite.ui.structure_preview import StructurePreview
from direction_sprite.tileset_library import list_saved_tilesets, tileset_preview_path


class StructurePanel(QWidget):
    generate_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._frames: list[Image.Image] = []
        self._pixmaps: list[QPixmap] = []
        self._picture_linked = True
        self._frame_index = 0
        self._settings = StructureSettings("", "", 1, 2, 1, 4, "base", DEFAULT_STYLE)
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._advance)
        self.reload_references()
        self._refresh_size()

    def settings(self) -> StructureSettings:
        frames = int(self.frame_combo.currentData())
        return StructureSettings(
            subject=self.subject_edit.text().strip(),
            motion=self.motion_edit.text().strip(),
            width_tiles=self.width_spin.value(),
            height_tiles=self.height_spin.value(),
            frames=frames,
            fps=self.fps_spin.value(),
            block_mode=mode_for_mask(
                self.width_spin.value(), self.height_spin.value(), self.block_grid.mask()
            ),
            style=self.style_edit.text().strip(),
            blocked=self.block_grid.mask(),
            picture_width=self.picture_w_spin.value(),
            picture_height=self.picture_h_spin.value(),
            fit=str(self.fit_combo.currentData() or FIT_CONTAIN),
            camera=str(self.camera_combo.currentData() or DEFAULT_CAMERA),
        )

    def frames(self) -> list[Image.Image]:
        return self._frames

    def reference_path(self) -> Path | None:
        name = str(self.reference_combo.currentData() or "")
        if not name:
            return None
        return tileset_preview_path(name)

    def set_busy(self, busy: bool) -> None:
        self.generate_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy and bool(self._frames))
        self.reset_button.setEnabled(not busy)
        self.correct_button.setEnabled(not busy and len(self._frames) > 1)
        self._sync_crop_controls(not busy)

    def show_result(
        self,
        frames: list[Image.Image],
        settings: StructureSettings,
        source: str,
        *,
        legacy: bool = False,
    ) -> None:
        """Show frames. Legacy frames fill their whole footprint and keep their visible size."""
        if legacy:
            settings.picture_width, settings.picture_height = visible_tiles(
                frames, settings.width_tiles, settings.height_tiles
            )
            settings.fit = FIT_CONTAIN
        self._frames = tighten_frames(frames)
        self._pixmaps = [_pixmap(image) for image in self._frames]
        self._settings = settings
        self._frame_index = 0
        self.save_button.setEnabled(bool(frames))
        self.correct_button.setEnabled(len(self._frames) > 1)
        self._sync_crop_controls(True)
        if not self.save_name.text().strip():
            self.save_name.setText(settings.subject[:40])
        self._picture_linked = False
        for widget in (
            self.width_spin,
            self.height_spin,
            self.block_combo,
            self.picture_w_spin,
            self.picture_h_spin,
            self.fit_combo,
            self.camera_combo,
        ):
            widget.blockSignals(True)
        self.width_spin.setValue(settings.width_tiles)
        self.height_spin.setValue(settings.height_tiles)
        self.fps_spin.setValue(settings.fps)
        self.picture_w_spin.setValue(settings.picture_width)
        self.picture_h_spin.setValue(settings.picture_height)
        fit = self.fit_combo.findData(settings.fit)
        if fit >= 0:
            self.fit_combo.setCurrentIndex(fit)
        index = self.frame_combo.findData(settings.frames)
        if index >= 0:
            self.frame_combo.setCurrentIndex(index)
        block = self.block_combo.findData(settings.block_mode)
        if block >= 0:
            self.block_combo.setCurrentIndex(block)
        camera = self.camera_combo.findData(settings.camera or DEFAULT_CAMERA)
        if camera >= 0:
            self.camera_combo.setCurrentIndex(camera)
        for widget in (
            self.width_spin,
            self.height_spin,
            self.block_combo,
            self.picture_w_spin,
            self.picture_h_spin,
            self.fit_combo,
            self.camera_combo,
        ):
            widget.blockSignals(False)
        self.block_grid.set_mask(
            settings.width_tiles,
            settings.height_tiles,
            resolve_blocked(
                settings.width_tiles,
                settings.height_tiles,
                settings.block_mode,
                settings.blocked,
            ),
        )
        self.status_label.setText(source)
        interval = int(1000 / max(2, settings.fps))
        self._timer.setInterval(interval)
        if len(frames) > 1:
            self._timer.start()
        else:
            self._timer.stop()
        self._refresh_size()
        self._show_frame()

    def append_log(self, message: str) -> None:
        self.log.appendPlainText(message)

    def reload_recent(self, output_dir: Path) -> None:
        current = self.recent_combo.currentData()
        self.recent_combo.clear()
        folders = list_structures(output_dir)
        if not folders:
            self.recent_combo.addItem("최근 구조물 없음", "")
            self.recent_button.setEnabled(False)
            return
        self.recent_button.setEnabled(True)
        for folder in folders:
            self.recent_combo.addItem(folder.name, str(folder))
        if current:
            index = self.recent_combo.findData(current)
            if index >= 0:
                self.recent_combo.setCurrentIndex(index)

    def reload_references(self) -> None:
        current = str(self.reference_combo.currentData() or "")
        self.reference_combo.clear()
        self.reference_combo.addItem("스타일 참고 없음", "")
        for name, _preview in list_saved_tilesets():
            self.reference_combo.addItem(name, name)
        index = self.reference_combo.findData(current)
        if index >= 0:
            self.reference_combo.setCurrentIndex(index)

    def selected_recent(self) -> str:
        return str(self.recent_combo.currentData() or "")

    def _build(self) -> None:
        splitter = QSplitter()
        form_scroll = QScrollArea()
        form_scroll.setWidgetResizable(True)
        form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        form_scroll.setMinimumWidth(380)
        form_scroll.setWidget(self._build_form())
        splitter.addWidget(form_scroll)
        splitter.addWidget(self._build_preview())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 700])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    def _build_form(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 12, 8)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("예: 장식이 달린 크리스마스 트리")
        form.addRow("구조물", self.subject_edit)
        self.motion_edit = QLineEdit()
        self.motion_edit.setPlaceholderText("예: 장식 불이 번갈아 빛난다")
        form.addRow("움직임", self.motion_edit)
        self.width_spin = QSpinBox()
        self.height_spin = QSpinBox()
        for spin, value in ((self.width_spin, 1), (self.height_spin, 2)):
            spin.setRange(1, MAX_FOOTPRINT)
            spin.setValue(value)
        size_row = QHBoxLayout()
        size_row.addWidget(self.width_spin)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.height_spin)
        size_row.addStretch(1)
        form.addRow("바닥 칸", size_row)
        self.picture_w_spin = QDoubleSpinBox()
        self.picture_h_spin = QDoubleSpinBox()
        for spin, value in ((self.picture_w_spin, 1.0), (self.picture_h_spin, 2.0)):
            spin.setRange(MIN_PICTURE, MAX_PICTURE)
            spin.setDecimals(2)
            spin.setSingleStep(0.5)
            spin.setValue(value)
            spin.setSuffix("칸")
            spin.valueChanged.connect(self._on_picture_edited)
        picture_row = QHBoxLayout()
        picture_row.addWidget(self.picture_w_spin)
        picture_row.addWidget(QLabel("×"))
        picture_row.addWidget(self.picture_h_spin)
        picture_row.addStretch(1)
        form.addRow("그림 크기", picture_row)
        self.fit_combo = QComboBox()
        for fit, label in FIT_LABELS:
            self.fit_combo.addItem(label, fit)
        self.fit_combo.setToolTip(
            "높이에 맞춤: 그림 높이를 정확히 맞추고 가로는 그림 비율대로.\n"
            "가로에 맞춤: 그림 가로를 정확히 맞추고 높이는 그림 비율대로.\n"
            "가로·높이 안에 맞춤: 두 값을 넘지 않는 가장 큰 크기."
        )
        self.fit_combo.currentIndexChanged.connect(self._refresh_size)
        form.addRow("맞춤 기준", self.fit_combo)
        self.actual_label = QLabel("")
        self.actual_label.setObjectName("hint")
        form.addRow("맵에서 크기", self.actual_label)
        self.frame_combo = QComboBox()
        for count in FRAME_CHOICES:
            label = "멈춤" if count == 1 else f"{count}장 반복"
            self.frame_combo.addItem(label, count)
        form.addRow("장면", self.frame_combo)
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(2, 8)
        self.fps_spin.setValue(4)
        form.addRow("초당 장면", self.fps_spin)
        self.block_combo = QComboBox()
        for mode, label in BLOCK_LABELS:
            self.block_combo.addItem(label, mode)
        self.block_combo.currentIndexChanged.connect(self._apply_preset)
        form.addRow("막힘 모양", self.block_combo)
        self.block_grid = FootprintGrid()
        self.block_grid.set_mask(1, 2, default_blocked(1, 2, "base"))
        self.width_spin.valueChanged.connect(self._resize_mask)
        self.height_spin.valueChanged.connect(self._resize_mask)
        self.block_grid.changed.connect(self._refresh_size)
        form.addRow("칸별 통과", self.block_grid)
        block_hint = QLabel("초록=통과, 빨강=막힘. 칸을 눌러 바꿉니다.")
        block_hint.setObjectName("hint")
        form.addRow("", block_hint)
        self.camera_combo = QComboBox()
        for key, (label, _prompt) in STRUCTURE_CAMERAS.items():
            self.camera_combo.addItem(label, key)
        side = self.camera_combo.findData(DEFAULT_CAMERA)
        if side >= 0:
            self.camera_combo.setCurrentIndex(side)
        self.camera_combo.setToolTip(
            "캐릭터 시트와 같은 시점을 고르세요. 기본은 측면(눈높이)이라 "
            "구조물이 위에서만 본 지붕처럼 그려지지 않습니다."
        )
        form.addRow("시점", self.camera_combo)
        self.style_edit = QLineEdit(DEFAULT_STYLE)
        form.addRow("스타일", self.style_edit)
        self.reference_combo = QComboBox()
        form.addRow("타일셋 참고", self.reference_combo)
        layout.addLayout(form)
        hint = QLabel(
            "바닥 칸은 맵에서 차지하고 막히는 땅입니다. 그림 크기는 맵에 보이는 크기이고, 바닥보다 위로 솟을 수 있습니다. "
            "예: 눈더미 바닥 1×1·그림 1×0.6, 오두막 바닥 4×3·그림 4×5, 성 바닥 6×4·그림 6×9. "
            "시점은 캐릭터와 맞춰 주세요. 기본 측면(눈높이)은 앞모습이 보이게 그려, 탑다운보다 입체감이 맞습니다. "
            "만든 뒤에도 그림 크기와 맞춤 기준을 바꾸면 다시 생성하지 않고 바로 맞춰집니다. 생성은 이미지 편집 1회입니다."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        action_row = QHBoxLayout()
        self.generate_button = QPushButton("구조물 생성")
        self.generate_button.setObjectName("primary")
        self.generate_button.clicked.connect(self.generate_requested.emit)
        self.reset_button = QPushButton("새로 만들기")
        self.reset_button.setToolTip("입력칸과 미리보기를 비우고 새 구조물을 처음부터 만듭니다.")
        self.reset_button.clicked.connect(self.reset_workspace)
        action_row.addWidget(self.generate_button, 1)
        action_row.addWidget(self.reset_button)
        layout.addLayout(action_row)
        save_row = QHBoxLayout()
        self.save_name = QLineEdit()
        self.save_name.setPlaceholderText("구조물 이름")
        self.save_button = QPushButton("구조물 저장")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save)
        save_row.addWidget(self.save_name, 1)
        save_row.addWidget(self.save_button)
        layout.addLayout(save_row)
        self.correct_button = QPushButton("흔들림 보정")
        self.correct_button.setEnabled(False)
        self.correct_button.setToolTip(
            "장면마다 기둥·밑동처럼 고정된 몸이 밀린 그림을 첫 장면 기준으로 맞춥니다. "
            "저장하면 보관함에 남고, 맵에서 이 구조물을 다시 불러오면 놓인 복사본도 바뀝니다."
        )
        self.correct_button.clicked.connect(self._correct_shake)
        layout.addWidget(self.correct_button)
        crop_hint = QLabel("아래에 빈 공간이나 남는 바닥 칸이 있으면 아래부터 자를 수 있습니다. 생성 결과는 그대로 두고, 필요할 때만 자릅니다.")
        crop_hint.setObjectName("hint")
        crop_hint.setWordWrap(True)
        layout.addWidget(crop_hint)
        crop_row = QHBoxLayout()
        self.crop_spin = QSpinBox()
        self.crop_spin.setRange(0, 0)
        self.crop_spin.setSuffix(" px")
        self.crop_spin.setToolTip("아래에서 잘라 낼 픽셀 수입니다.")
        self.crop_empty_button = QPushButton("빈 공간 맞추기")
        self.crop_empty_button.setToolTip("모든 장면에서 아래쪽 투명한 줄 수를 칸에 넣습니다.")
        self.crop_empty_button.clicked.connect(self._fill_bottom_empty)
        self.crop_button = QPushButton("아래 자르기")
        self.crop_button.setToolTip("그림 아래를 지정한 만큼 자릅니다. 장면이 여러 장이면 같은 높이로 자릅니다.")
        self.crop_button.clicked.connect(self._crop_bottom)
        crop_row.addWidget(self.crop_spin)
        crop_row.addWidget(self.crop_empty_button)
        crop_row.addWidget(self.crop_button)
        layout.addLayout(crop_row)
        self.crop_foot_button = QPushButton("아래 바닥 칸 줄이기")
        self.crop_foot_button.setToolTip("바닥 칸의 맨 아래 줄을 지웁니다. 위에 남은 칸의 통과 설정은 그대로입니다.")
        self.crop_foot_button.clicked.connect(self._crop_footprint_bottom)
        layout.addWidget(self.crop_foot_button)
        self._sync_crop_controls(True)
        recent_row = QHBoxLayout()
        self.recent_combo = QComboBox()
        self.recent_button = QPushButton("최근 구조물 열기")
        self.recent_button.setEnabled(False)
        recent_row.addWidget(self.recent_combo, 1)
        recent_row.addWidget(self.recent_button)
        layout.addLayout(recent_row)
        library_row = QHBoxLayout()
        self.library_combo = QComboBox()
        self.open_saved_button = QPushButton("보관함 열기")
        self.delete_saved_button = QPushButton("보관함 삭제")
        self.open_saved_button.clicked.connect(self._open_saved)
        self.delete_saved_button.clicked.connect(self._delete_saved)
        library_row.addWidget(self.library_combo, 1)
        library_row.addWidget(self.open_saved_button)
        library_row.addWidget(self.delete_saved_button)
        layout.addLayout(library_row)
        self.reload_library()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(100)
        self.log.setPlaceholderText("구조물 진행이 여기 표시됩니다.")
        layout.addWidget(self.log)
        return panel

    def reset_workspace(self) -> None:
        """Clear the current prop so a new one can be authored from a blank form."""
        self._timer.stop()
        self._frames = []
        self._pixmaps = []
        self._frame_index = 0
        self._picture_linked = True
        self._settings = StructureSettings(
            "", "", 1, 2, 1, 4, "base", DEFAULT_STYLE, camera=DEFAULT_CAMERA
        )
        self.subject_edit.clear()
        self.motion_edit.clear()
        self.style_edit.setText(DEFAULT_STYLE)
        self.save_name.clear()
        self.log.clear()
        for widget in (
            self.width_spin,
            self.height_spin,
            self.block_combo,
            self.picture_w_spin,
            self.picture_h_spin,
            self.fit_combo,
            self.frame_combo,
            self.camera_combo,
        ):
            widget.blockSignals(True)
        self.width_spin.setValue(1)
        self.height_spin.setValue(2)
        self.fps_spin.setValue(4)
        self.picture_w_spin.setValue(1.0)
        self.picture_h_spin.setValue(2.0)
        fit = self.fit_combo.findData(FIT_CONTAIN)
        if fit >= 0:
            self.fit_combo.setCurrentIndex(fit)
        frame = self.frame_combo.findData(1)
        if frame >= 0:
            self.frame_combo.setCurrentIndex(frame)
        camera = self.camera_combo.findData(DEFAULT_CAMERA)
        if camera >= 0:
            self.camera_combo.setCurrentIndex(camera)
        block = self.block_combo.findData("base")
        if block >= 0:
            self.block_combo.setCurrentIndex(block)
        for widget in (
            self.width_spin,
            self.height_spin,
            self.block_combo,
            self.picture_w_spin,
            self.picture_h_spin,
            self.fit_combo,
            self.frame_combo,
            self.camera_combo,
        ):
            widget.blockSignals(False)
        self.block_grid.set_mask(1, 2, default_blocked(1, 2, "base"))
        self.save_button.setEnabled(False)
        self.correct_button.setEnabled(False)
        self._sync_crop_controls(True)
        self.preview.set_frame(None)
        self.status_label.setText("새 구조물을 만들 준비가 되었습니다. 이름과 칸 수를 정한 뒤 생성하세요.")
        self._refresh_size()

    def _build_preview(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.preview = StructurePreview()
        layout.addWidget(self.preview, 1)
        self.status_label = QLabel("투명 배경의 구조물을 칸 수와 장면 수로 만듭니다.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        return panel

    def _apply_preset(self) -> None:
        mode = str(self.block_combo.currentData() or "base")
        self.block_grid.set_mask(
            self.width_spin.value(),
            self.height_spin.value(),
            default_blocked(self.width_spin.value(), self.height_spin.value(), mode),
        )
        self._refresh_size()

    def _resize_mask(self) -> None:
        old_width, old_height = self.block_grid.size_tiles()
        self.block_grid.set_mask(
            self.width_spin.value(),
            self.height_spin.value(),
            remap_blocked(
                old_width,
                old_height,
                self.block_grid.mask(),
                self.width_spin.value(),
                self.height_spin.value(),
            ),
        )
        if self._picture_linked:
            for spin, value in (
                (self.picture_w_spin, self.width_spin.value()),
                (self.picture_h_spin, self.height_spin.value()),
            ):
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
        self._refresh_size()
        if hasattr(self, "crop_foot_button"):
            self._sync_crop_controls(self.generate_button.isEnabled())

    def _on_picture_edited(self) -> None:
        self._picture_linked = False
        self._refresh_size()

    def _picture_size(self) -> tuple[float, float]:
        return picture_tiles(
            self._frames,
            self.picture_w_spin.value(),
            self.picture_h_spin.value(),
            str(self.fit_combo.currentData() or FIT_CONTAIN),
        )

    def _refresh_size(self) -> None:
        width, height = self._picture_size()
        if self._frames:
            self.actual_label.setText(f"가로 {width:g}칸 × 높이 {height:g}칸")
        else:
            self.actual_label.setText("생성 뒤 그림 비율에 따라 정해집니다")
            width, height = self.picture_w_spin.value(), self.picture_h_spin.value()
        self.preview.set_scene(
            (self.width_spin.value(), self.height_spin.value()),
            self.block_grid.mask(),
            (width, height),
        )

    def reload_library(self) -> None:
        current = str(self.library_combo.currentData() or "")
        self.library_combo.clear()
        saved = list_saved_structures()
        if not saved:
            self.library_combo.addItem("저장한 구조물 없음", "")
            self.open_saved_button.setEnabled(False)
            self.delete_saved_button.setEnabled(False)
            return
        self.open_saved_button.setEnabled(True)
        self.delete_saved_button.setEnabled(True)
        for name, _preview in saved:
            self.library_combo.addItem(name, name)
        index = self.library_combo.findData(current)
        if index >= 0:
            self.library_combo.setCurrentIndex(index)

    def _open_saved(self) -> None:
        name = str(self.library_combo.currentData() or "")
        if not name:
            return
        try:
            saved = load_saved_structure(name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "구조물", str(exc))
            return
        self.subject_edit.setText(saved.subject or saved.name)
        self.motion_edit.setText(saved.motion)
        if saved.style:
            self.style_edit.setText(saved.style)
        self.save_name.setText(saved.name)
        self.show_result(
            saved.frames,
            StructureSettings(
                saved.subject or saved.name,
                saved.motion,
                saved.width_tiles,
                saved.height_tiles,
                len(saved.frames),
                saved.fps,
                saved.block_mode,
                saved.style,
                list(saved.blocked or []),
                saved.target_width,
                saved.target_height,
                saved.fit,
                camera=saved.camera or DEFAULT_CAMERA,
            ),
            f"보관함 '{saved.name}' 을 열었습니다. 그림 크기와 통과 칸을 고친 뒤 다시 저장할 수 있습니다.",
            legacy=not saved.trimmed,
        )

    def _delete_saved(self) -> None:
        name = str(self.library_combo.currentData() or "")
        if not name:
            return
        answer = QMessageBox.question(self, "구조물 삭제", f"'{name}' 구조물을 삭제할까요?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_structure(name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "구조물 삭제", str(exc))
            return
        self.reload_library()
        self.append_log(f"구조물 삭제: {name}")
        self.status_label.setText(f"'{name}' 을 삭제했습니다. 이미 맵에 놓인 복사본은 그대로입니다.")

    def _sync_crop_controls(self, enabled: bool) -> None:
        has_frames = bool(self._frames)
        max_cut = 0
        if has_frames:
            max_cut = max(0, min(frame.height for frame in self._frames) - 1)
        self.crop_spin.setRange(0, max_cut)
        if self.crop_spin.value() > max_cut:
            self.crop_spin.setValue(max_cut)
        can_crop = enabled and has_frames and max_cut > 0
        self.crop_spin.setEnabled(can_crop)
        self.crop_empty_button.setEnabled(can_crop)
        self.crop_button.setEnabled(can_crop)
        self.crop_foot_button.setEnabled(enabled and self.height_spin.value() > 1)

    def _fill_bottom_empty(self) -> None:
        if not self._frames:
            return
        empty = bottom_empty_pixels(self._frames)
        self.crop_spin.setValue(min(empty, self.crop_spin.maximum()))
        if empty <= 0:
            self.status_label.setText("아래쪽에 완전히 빈 줄은 없습니다. 필요하면 픽셀 수를 직접 넣고 자르세요.")
        else:
            self.status_label.setText(f"아래쪽 빈 공간 {empty}픽셀입니다. 「아래 자르기」를 누르면 잘립니다.")

    def _crop_bottom(self) -> None:
        if not self._frames:
            return
        pixels = self.crop_spin.value()
        if pixels <= 0:
            QMessageBox.information(self, "아래 자르기", "자를 픽셀 수를 넣거나 「빈 공간 맞추기」를 누르세요.")
            return
        self._frames = crop_frames_bottom(self._frames, pixels)
        self._pixmaps = [_pixmap(image) for image in self._frames]
        self._frame_index = 0
        self._picture_linked = False
        self._sync_crop_controls(True)
        self._refresh_size()
        self._show_frame()
        self.save_button.setEnabled(True)
        self.status_label.setText(f"아래 {pixels}픽셀을 잘랐습니다. 저장하면 보관함에 남습니다.")
        self.append_log(f"구조물 아래 자르기: {pixels}px")

    def _crop_footprint_bottom(self) -> None:
        width, height = self.block_grid.size_tiles()
        if height <= 1:
            QMessageBox.information(self, "아래 바닥 칸", "바닥 칸은 최소 1줄입니다.")
            return
        new_height, mask = drop_footprint_bottom(width, height, self.block_grid.mask())
        self.height_spin.blockSignals(True)
        self.height_spin.setValue(new_height)
        self.height_spin.blockSignals(False)
        self.block_grid.set_mask(width, new_height, mask)
        self._sync_crop_controls(True)
        self._refresh_size()
        self.status_label.setText(f"아래 바닥 칸을 줄였습니다. 지금 바닥 {width}×{new_height}칸입니다.")
        self.append_log(f"구조물 아래 바닥 칸 줄이기: {width}×{new_height}")

    def _correct_shake(self) -> None:
        if len(self._frames) < 2:
            QMessageBox.information(self, "흔들림 보정", "장면이 여러 장인 구조물만 보정할 수 있습니다.")
            return
        self._frames = stabilize_structure_frames(self._frames)
        self._pixmaps = [_pixmap(image) for image in self._frames]
        self._frame_index = 0
        self._refresh_size()
        self._show_frame()
        self.save_button.setEnabled(True)
        self.status_label.setText("흔들림을 보정했습니다. 저장하면 보관함에 남습니다.")
        self.append_log("구조물 흔들림 보정")

    def _save(self) -> None:
        if not self._frames:
            QMessageBox.information(self, "구조물 저장", "저장할 구조물 그림이 없습니다.")
            return
        name = self.save_name.text().strip() or self.subject_edit.text().strip()
        if not name:
            QMessageBox.information(self, "구조물 저장", "구조물 이름을 입력하세요.")
            return
        if structure_exists(name):
            answer = QMessageBox.question(self, "구조물 저장", f"'{name}' 구조물을 덮어쓸까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        settings = self.settings()
        try:
            folder = save_structure(
                name,
                self._frames,
                subject=settings.subject or self._settings.subject,
                motion=settings.motion or self._settings.motion,
                width_tiles=settings.width_tiles,
                height_tiles=settings.height_tiles,
                fps=settings.fps,
                block_mode=settings.block_mode,
                style=settings.style or self._settings.style,
                camera=settings.camera or DEFAULT_CAMERA,
                blocked=settings.blocked,
                target_width=settings.picture_width,
                target_height=settings.picture_height,
                fit=settings.fit,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "구조물 저장", str(exc))
            return
        self._settings = settings
        self.save_name.setText(name)
        self.status_label.setText(f"저장됨: {name}. 맵 탭에서 이 아이콘을 불러 놓으세요.")
        self.append_log(f"구조물 저장: {folder}")
        self.reload_library()

    def _advance(self) -> None:
        if len(self._frames) < 2:
            return
        self._frame_index = (self._frame_index + 1) % len(self._frames)
        self._show_frame()

    def _show_frame(self) -> None:
        if not self._pixmaps:
            self.preview.set_frame(None)
            return
        self.preview.set_frame(self._pixmaps[self._frame_index % len(self._pixmaps)])


def _pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())
