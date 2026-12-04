"""Controls for a transparent, optionally animated prop."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.structure import (
    BLOCK_LABELS,
    DEFAULT_SIZE_PERCENT,
    DEFAULT_STYLE,
    FRAME_CHOICES,
    MAX_FOOTPRINT,
    StructureSettings,
    default_blocked,
    list_structures,
    content_scale_limit,
    mode_for_mask,
    remap_blocked,
    resolve_blocked,
    scale_structure_frames,
)
from direction_sprite.structure_library import (
    delete_structure,
    list_saved_structures,
    load_saved_structure,
    save_structure,
    structure_exists,
)
from direction_sprite.ui.footprint_grid import FootprintGrid
from direction_sprite.tileset_library import list_saved_tilesets, tileset_preview_path


class StructurePanel(QWidget):
    generate_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._frames: list[Image.Image] = []
        self._source_frames: list[Image.Image] = []
        self._picture_scale = 1.0
        self._frame_index = 0
        self._settings = StructureSettings("", "", 1, 2, 1, 4, "base", DEFAULT_STYLE)
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._advance)
        self.reload_references()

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
            size_percent=self.size_spin.value(),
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

    def show_result(
        self,
        frames: list[Image.Image],
        settings: StructureSettings,
        source: str,
        *,
        source_frames: list[Image.Image] | None = None,
        picture_scale: float = 1.0,
    ) -> None:
        self._source_frames = [image.copy() for image in (source_frames or frames)]
        self._picture_scale = picture_scale
        self._frames = scale_structure_frames(self._source_frames, picture_scale)
        self._settings = settings
        self._frame_index = 0
        self.save_button.setEnabled(bool(frames))
        if not self.save_name.text().strip():
            self.save_name.setText(settings.subject[:40])
        self.width_spin.blockSignals(True)
        self.height_spin.blockSignals(True)
        self.block_combo.blockSignals(True)
        self.width_spin.setValue(settings.width_tiles)
        self.height_spin.setValue(settings.height_tiles)
        self.fps_spin.setValue(settings.fps)
        self.size_spin.setValue(settings.size_percent)
        index = self.frame_combo.findData(settings.frames)
        if index >= 0:
            self.frame_combo.setCurrentIndex(index)
        block = self.block_combo.findData(settings.block_mode)
        if block >= 0:
            self.block_combo.setCurrentIndex(block)
        self.width_spin.blockSignals(False)
        self.height_spin.blockSignals(False)
        self.block_combo.blockSignals(False)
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
        self._configure_scale_slider()
        self.status_label.setText(source)
        interval = int(1000 / max(2, settings.fps))
        self._timer.setInterval(interval)
        if len(frames) > 1:
            self._timer.start()
        else:
            self._timer.stop()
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
        splitter.addWidget(self._build_form())
        splitter.addWidget(self._build_preview())
        splitter.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    def _build_form(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        form = QFormLayout()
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
        form.addRow("가로×세로 칸", size_row)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(30, 100)
        self.size_spin.setSingleStep(5)
        self.size_spin.setValue(DEFAULT_SIZE_PERCENT)
        self.size_spin.setSuffix("%")
        form.addRow("칸 대비 크기", self.size_spin)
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
        form.addRow("칸별 통과", self.block_grid)
        self.style_edit = QLineEdit(DEFAULT_STYLE)
        form.addRow("스타일", self.style_edit)
        self.reference_combo = QComboBox()
        form.addRow("타일셋 참고", self.reference_combo)
        layout.addLayout(form)
        hint = QLabel(
            "칸 대비 크기는 지정한 칸 중 그림을 얼마나 채울지입니다. 70%면 칸의 약 70% 크기로 만들고, "
            "만든 뒤에는 그림 크기로 더 맞출 수 있습니다. 생성은 이미지 편집 1회입니다."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        scale_row = QHBoxLayout()
        self.scale_label = QLabel("그림 크기 100%")
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(30, 100)
        self.scale_slider.setValue(100)
        self.scale_slider.setEnabled(False)
        self.scale_slider.valueChanged.connect(self._apply_picture_scale)
        scale_row.addWidget(self.scale_label)
        scale_row.addWidget(self.scale_slider, 1)
        layout.addLayout(scale_row)
        self.generate_button = QPushButton("구조물 생성")
        self.generate_button.setObjectName("primary")
        self.generate_button.clicked.connect(self.generate_requested.emit)
        layout.addWidget(self.generate_button)
        save_row = QHBoxLayout()
        self.save_name = QLineEdit()
        self.save_name.setPlaceholderText("구조물 이름")
        self.save_button = QPushButton("구조물 저장")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save)
        save_row.addWidget(self.save_name, 1)
        save_row.addWidget(self.save_button)
        layout.addLayout(save_row)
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
        layout.addStretch(1)
        return panel

    def _build_preview(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.preview = QLabel("구조물을 만들면 여기 재생됩니다")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(320, 320)
        self.preview.setObjectName("frame")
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
                saved.size_percent,
            ),
            f"보관함 '{saved.name}' 을 열었습니다. 그림 크기와 통과 칸을 고친 뒤 다시 저장할 수 있습니다.",
            source_frames=saved.source_frames,
            picture_scale=saved.picture_scale,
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
                blocked=settings.blocked,
                picture_scale=self._picture_scale,
                source_frames=self._source_frames,
                size_percent=settings.size_percent,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "구조물 저장", str(exc))
            return
        self._settings = settings
        self.save_name.setText(name)
        self.status_label.setText(f"저장됨: {name}. 맵 탭에서 이 아이콘을 불러 놓으세요.")
        self.append_log(f"구조물 저장: {folder}")
        self.reload_library()

    def _configure_scale_slider(self) -> None:
        if not self._source_frames:
            self.scale_slider.setEnabled(False)
            return
        limit = max(1.0, content_scale_limit(self._source_frames))
        maximum = max(100, int(round(limit * 100)))
        value = int(round(self._picture_scale * 100))
        value = min(maximum, max(30, value))
        self.scale_slider.blockSignals(True)
        self.scale_slider.setRange(30, maximum)
        self.scale_slider.setValue(value)
        self.scale_slider.blockSignals(False)
        self.scale_slider.setEnabled(True)
        self._picture_scale = value / 100
        self.scale_label.setText(f"그림 크기 {value}%")

    def _apply_picture_scale(self) -> None:
        if not self._source_frames:
            return
        self._picture_scale = self.scale_slider.value() / 100
        self.scale_label.setText(f"그림 크기 {self.scale_slider.value()}%")
        self._frames = scale_structure_frames(self._source_frames, self._picture_scale)
        self._show_frame()

    def _advance(self) -> None:
        if len(self._frames) < 2:
            return
        self._frame_index = (self._frame_index + 1) % len(self._frames)
        self._show_frame()

    def _show_frame(self) -> None:
        if not self._frames:
            self.preview.setText("구조물을 만들면 여기 재생됩니다")
            self.preview.setPixmap(QPixmap())
            return
        image = self._frames[self._frame_index]
        pixmap = _pixmap(image)
        target = self.preview.size()
        if target.width() > 20 and target.height() > 20:
            pixmap = pixmap.scaled(
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self.preview.setPixmap(pixmap)


def _pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())
