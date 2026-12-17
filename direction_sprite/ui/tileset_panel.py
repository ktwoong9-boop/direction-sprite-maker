"""Controls for a top-down ground tileset."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.tileset import (
    MATERIAL_PRESETS,
    STYLE_PRESETS,
    TEXTURE_SCALES,
    THEMES,
    TilesetSettings,
    compose_tiles,
    list_tilesets,
    render_atlas,
    theme_by_key,
)
from direction_sprite.tileset_library import (
    delete_tileset,
    list_saved_tilesets,
    save_tileset,
    tileset_exists,
    tileset_swatch_path,
)


class TilesetPanel(QWidget):
    generate_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._tiles: list[Image.Image] = []
        self._atlas: Image.Image | None = None
        self._source = "도안"
        self._lock_preview = False
        self._build()
        self._refresh_preview()

    def settings(self) -> TilesetSettings:
        return TilesetSettings(
            filled_material=self.filled_edit.text().strip(),
            empty_mode=str(self.empty_combo.currentData()),
            empty_material=self.empty_edit.text().strip(),
            cliff=self.cliff_slider.value() / 100,
            roughness=self.rough_slider.value() / 100,
            connection=self.join_slider.value() / 100,
            atlas_size=int(self.size_combo.currentData()),
            style=self.style_edit.text().strip(),
            remove_background=self.knockout_check.isChecked(),
            tolerance=self.tolerance_spin.value(),
            theme=str(self.theme_combo.currentData() or ""),
            palette=self.palette_edit.text().strip(),
            texture_scale=str(self.scale_combo.currentData() or "medium"),
            theme_reference=str(self.theme_ref_combo.currentData() or ""),
        )

    def theme_reference_path(self) -> Path | None:
        name = str(self.theme_ref_combo.currentData() or "")
        return tileset_swatch_path(name) if name else None

    def apply_manifest(self, data: dict) -> None:
        """Restore the sliders and theme of a loaded tileset so re-composing uses its shapes."""
        self._lock_preview = True
        self.filled_edit.setText(str(data.get("filled_material") or self.filled_edit.text()))
        mode = self.empty_combo.findData(str(data.get("empty_mode") or "transparent"))
        if mode >= 0:
            self.empty_combo.setCurrentIndex(mode)
        self.empty_edit.setText(str(data.get("empty_material") or ""))
        self.cliff_slider.setValue(int(round(float(data.get("cliff", 0.12)) * 100)))
        self.rough_slider.setValue(int(round(float(data.get("roughness", 0.3)) * 100)))
        self.join_slider.setValue(int(round(float(data.get("connection", 0.5)) * 100)))
        self.style_edit.setText(str(data.get("style") or ""))
        self.palette_edit.setText(str(data.get("palette") or ""))
        scale = self.scale_combo.findData(str(data.get("texture_scale") or "medium"))
        if scale >= 0:
            self.scale_combo.setCurrentIndex(scale)

    def tiles(self) -> list[Image.Image]:
        return self._tiles

    def describe(self) -> tuple[str, str, str]:
        settings = self.settings()
        return settings.filled_material, settings.empty_mode, settings.empty_material

    def set_reference_ready(self, ready: bool) -> None:
        self.reference_check.setEnabled(ready)
        if not ready:
            self.reference_check.setChecked(False)

    def wants_reference(self) -> bool:
        return self.reference_check.isChecked()

    def set_busy(self, busy: bool) -> None:
        self.generate_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy and len(self._tiles) == 16)

    def show_result(self, atlas: Image.Image, tiles: list[Image.Image], source: str) -> None:
        self._lock_preview = True
        self._atlas = atlas
        self._tiles = tiles
        self._source = source
        self._show_image(atlas)
        self.save_button.setEnabled(len(tiles) == 16)
        self.seam_button.setEnabled(len(tiles) == 16)
        if not self.save_name.text().strip():
            self.save_name.setText(self.filled_edit.text().strip())
        self.status_label.setText(source)

    def append_log(self, message: str) -> None:
        self.log.appendPlainText(message)

    def reload_recent(self, output_dir: Path) -> None:
        current = self.recent_combo.currentData()
        self.recent_combo.clear()
        folders = list_tilesets(output_dir)
        if not folders:
            self.recent_combo.addItem("최근 타일셋 없음", "")
            self.recent_button.setEnabled(False)
            return
        self.recent_button.setEnabled(True)
        for folder in folders:
            self.recent_combo.addItem(folder.name, str(folder))
        if current:
            index = self.recent_combo.findData(current)
            if index >= 0:
                self.recent_combo.setCurrentIndex(index)

    def selected_recent(self) -> str:
        return str(self.recent_combo.currentData() or "")

    def _build(self) -> None:
        splitter = QSplitter()
        form_scroll = QScrollArea()
        form_scroll.setWidgetResizable(True)
        form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        form_scroll.setMinimumWidth(360)
        form_scroll.setWidget(self._build_form())
        splitter.addWidget(form_scroll)
        splitter.addWidget(self._build_preview())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 700])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    def _build_form(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 12, 8)
        form = QFormLayout()

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("직접 입력", "")
        for theme in THEMES:
            self.theme_combo.addItem(theme.label, theme.key)
        self.theme_combo.setToolTip(
            "컨셉을 고르면 재질·빈 영역·스타일·색감이 한 세트로 채워집니다.\n"
            "같은 컨셉으로 만든 타일셋끼리는 색감·조명·질감이 맞습니다."
        )
        self.theme_combo.currentIndexChanged.connect(self._apply_theme)
        form.addRow("컨셉", self.theme_combo)

        self.palette_edit = QLineEdit()
        self.palette_edit.setPlaceholderText("색감·조명 (예: 따뜻한 초록, 오후 햇살) — 컨셉이 채워 줍니다")
        form.addRow("색감·조명", self.palette_edit)

        self.theme_ref_combo = QComboBox()
        self.theme_ref_combo.setToolTip(
            "저장된 타일셋 하나를 골라 그 색감·질감·조명에 맞춰 새 타일셋을 만듭니다.\n"
            "풀밭 → 흙길 → 물가처럼 한 세계의 타일셋을 이어 만들 때 쓰세요."
        )
        form.addRow("테마 맞출 타일셋", self.theme_ref_combo)
        self.reload_theme_references()

        self.preset_combo = QComboBox()
        self.preset_combo.addItem("재질 예시", "")
        for name in MATERIAL_PRESETS:
            self.preset_combo.addItem(name, name)
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)
        form.addRow("예시", self.preset_combo)

        self.filled_edit = QLineEdit("풀")
        form.addRow("채워진 재질", self.filled_edit)

        self.empty_combo = QComboBox()
        self.empty_combo.addItem("투명 (갈 수 없는 밖)", "transparent")
        self.empty_combo.addItem("두 번째 재질", "material")
        self.empty_combo.currentIndexChanged.connect(self._sync_empty)
        form.addRow("빈 영역", self.empty_combo)

        self.empty_edit = QLineEdit()
        self.empty_edit.setPlaceholderText("예: 물")
        self.empty_edit.setEnabled(False)
        form.addRow("빈 영역 재질", self.empty_edit)

        self.cliff_slider = self._slider(12)
        form.addRow("절벽 높이", self.cliff_slider)
        self.rough_slider = self._slider(30)
        form.addRow("경계 거칠기", self.rough_slider)
        self.join_slider = self._slider(50)
        form.addRow("연결 강도", self.join_slider)

        self.size_combo = QComboBox()
        self.size_combo.addItem("1024 (칸 256)", 1024)
        self.size_combo.addItem("2048 (칸 512)", 2048)
        form.addRow("출력 크기", self.size_combo)

        self.scale_combo = QComboBox()
        for key, label in TEXTURE_SCALES:
            self.scale_combo.addItem(label, key)
        self.scale_combo.setCurrentIndex(self.scale_combo.findData("medium"))
        self.scale_combo.setToolTip("돌·풀잎 같은 무늬 하나의 크기입니다. 한 세계의 타일셋은 같은 값으로 맞추세요.")
        form.addRow("질감 크기", self.scale_combo)

        self.style_preset = QComboBox()
        self.style_preset.addItem("스타일 예시", "")
        for name in STYLE_PRESETS:
            self.style_preset.addItem(name, name)
        self.style_preset.currentIndexChanged.connect(self._apply_style)
        form.addRow("스타일 예시", self.style_preset)

        self.style_edit = QLineEdit()
        self.style_edit.setPlaceholderText("탑다운 픽셀 아트")
        form.addRow("스타일", self.style_edit)

        self.reference_check = QCheckBox("캐릭터 그림을 스타일 참고로 사용")
        self.reference_check.setEnabled(False)
        form.addRow("", self.reference_check)

        self.knockout_check = QCheckBox("가장자리의 단색 배경 지우기")
        self.knockout_check.setChecked(True)
        form.addRow("", self.knockout_check)
        self.tolerance_spin = QSpinBox()
        self.tolerance_spin.setRange(0, 80)
        self.tolerance_spin.setValue(28)
        form.addRow("배경 허용치", self.tolerance_spin)
        layout.addLayout(form)

        hint = QLabel(
            "도안은 이 프로그램이 만들고, AI는 재질만 입힙니다. 시점과 16칸 배치는 탑다운으로 고정됩니다. "
            "생성 후 오른쪽 아래 칸의 재질 한 장으로 16칸을 다시 합성해 이음새가 이어지게 합니다. "
            "생성은 이미지 편집 1회입니다. 만든 타일셋은 이름으로 저장한 뒤 맵 탭에서 불러 칠합니다."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.generate_button = QPushButton("바닥 타일셋 생성")
        self.generate_button.setObjectName("primary")
        self.generate_button.clicked.connect(self.generate_requested.emit)
        layout.addWidget(self.generate_button)

        save_row = QHBoxLayout()
        self.save_name = QLineEdit()
        self.save_name.setPlaceholderText("타일셋 이름")
        self.save_button = QPushButton("타일셋 저장")
        self.save_button.clicked.connect(self._save)
        save_row.addWidget(self.save_name, 1)
        save_row.addWidget(self.save_button)
        layout.addLayout(save_row)

        saved_row = QHBoxLayout()
        self.saved_combo = QComboBox()
        self.saved_combo.setToolTip("이름으로 저장한 타일셋입니다. 맵에 이미 칠한 복사본은 지워지지 않습니다.")
        self.delete_saved_button = QPushButton("삭제")
        self.delete_saved_button.clicked.connect(self._delete_saved)
        saved_row.addWidget(self.saved_combo, 1)
        saved_row.addWidget(self.delete_saved_button)
        layout.addLayout(saved_row)
        self.reload_saved()
        tool_row = QHBoxLayout()
        self.draft_button = QPushButton("도안 다시 보기")
        self.draft_button.clicked.connect(self._show_draft)
        tool_row.addWidget(self.draft_button)
        self.seam_button = QPushButton("이음새 다듬기")
        self.seam_button.setToolTip(
            "지금 보이는 타일셋을 오른쪽 아래(가득 찬) 칸 재질 한 장으로 16칸 다시 합성합니다. API를 쓰지 않습니다.\n"
            "예전에 만든 타일셋의 줄무늬·이음새도 이걸로 정리한 뒤 다시 저장하세요."
        )
        self.seam_button.setEnabled(False)
        self.seam_button.clicked.connect(self._recompose)
        tool_row.addWidget(self.seam_button)
        layout.addLayout(tool_row)

        recent_row = QHBoxLayout()
        self.recent_combo = QComboBox()
        self.recent_button = QPushButton("최근 타일셋 열기")
        recent_row.addWidget(self.recent_combo, 1)
        recent_row.addWidget(self.recent_button)
        layout.addLayout(recent_row)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(100)
        self.log.setPlaceholderText("타일셋 진행이 여기 표시됩니다.")
        layout.addWidget(self.log)
        return panel

    def _build_preview(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.preview = QLabel("도안")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(360, 360)
        self.preview.setObjectName("frame")
        layout.addWidget(self.preview, 1)
        self.status_label = QLabel("회색이 바닥, 빈 곳은 밖입니다. 슬라이더를 놓으면 도안이 갱신됩니다.")
        self.status_label.setObjectName("hint")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        return panel

    def _slider(self, value: int) -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(value)
        slider.valueChanged.connect(self._on_slider)
        slider.sliderReleased.connect(self._refresh_preview)
        return slider

    def _on_slider(self) -> None:
        sender = self.sender()
        if isinstance(sender, QSlider) and sender.isSliderDown():
            return
        self._refresh_preview()

    def _sync_empty(self) -> None:
        self.empty_edit.setEnabled(self.empty_combo.currentData() == "material")
        self._refresh_preview()

    def _apply_preset(self) -> None:
        name = str(self.preset_combo.currentData() or "")
        if name:
            self.filled_edit.setText(name)

    def _apply_style(self) -> None:
        name = str(self.style_preset.currentData() or "")
        if name:
            self.style_edit.setText(name)

    def _apply_theme(self) -> None:
        theme = theme_by_key(str(self.theme_combo.currentData() or ""))
        if theme is None:
            return
        self.filled_edit.setText(theme.filled)
        mode = self.empty_combo.findData(theme.empty_mode)
        if mode >= 0:
            self.empty_combo.setCurrentIndex(mode)
        self.empty_edit.setText(theme.empty)
        self.style_edit.setText(theme.style)
        self.palette_edit.setText(theme.palette)
        self.save_name.setText("")

    def reload_saved(self, select: str = "") -> None:
        current = select or str(self.saved_combo.currentData() or "")
        self.saved_combo.clear()
        try:
            saved = list_saved_tilesets()
        except OSError:
            saved = []
        if not saved:
            self.saved_combo.addItem("저장한 타일셋 없음", "")
            self.delete_saved_button.setEnabled(False)
            return
        self.delete_saved_button.setEnabled(True)
        for name, _preview in saved:
            self.saved_combo.addItem(name, name)
        index = self.saved_combo.findData(current)
        if index >= 0:
            self.saved_combo.setCurrentIndex(index)

    def _delete_saved(self) -> None:
        name = str(self.saved_combo.currentData() or "")
        if not name:
            return
        answer = QMessageBox.question(self, "타일셋 삭제", f"'{name}' 타일셋을 삭제할까요?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_tileset(name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "타일셋 삭제", str(exc))
            return
        self.reload_saved()
        self.reload_theme_references()
        self.append_log(f"타일셋 삭제: {name}")
        self.status_label.setText(f"'{name}' 을 삭제했습니다. 이미 맵에 칠한 복사본은 그대로입니다.")

    def reload_theme_references(self) -> None:
        current = self.theme_ref_combo.currentData()
        self.theme_ref_combo.clear()
        self.theme_ref_combo.addItem("없음", "")
        try:
            saved = list_saved_tilesets()
        except OSError:
            saved = []
        for name, _preview in saved:
            self.theme_ref_combo.addItem(name, name)
        if current:
            index = self.theme_ref_combo.findData(current)
            if index >= 0:
                self.theme_ref_combo.setCurrentIndex(index)

    def _recompose(self) -> None:
        if len(self._tiles) != 16 or self._source == "도안":
            QMessageBox.information(self, "타일셋", "먼저 타일셋을 생성하거나 최근 타일셋을 여세요.")
            return
        settings = self.settings()
        tiles = [tile.convert("RGBA") for tile in self._tiles]
        size = tiles[15].width
        tiles = [tile if tile.size == (size, size) else tile.resize((size, size)) for tile in tiles]
        composed = compose_tiles(
            tiles,
            cliff=settings.cliff,
            roughness=settings.roughness,
            connection=settings.connection,
            empty_transparent=settings.empty_mode != "material",
        )
        if composed is None:
            QMessageBox.information(
                self, "타일셋", "오른쪽 아래(가득 찬) 칸이 비어 있어 기준 재질로 쓸 수 없습니다."
            )
            return
        atlas = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
        for index, tile in enumerate(composed):
            atlas.alpha_composite(tile, ((index % 4) * size, (index // 4) * size))
        self.show_result(atlas, composed, f"이음새 다듬음: {self._source}")
        self.append_log("기준 재질 한 장으로 16칸을 다시 합성했습니다. 마음에 들면 저장하세요.")

    def _save(self) -> None:
        if len(self._tiles) != 16:
            QMessageBox.information(self, "타일셋 저장", "저장할 타일 16장이 없습니다.")
            return
        name = self.save_name.text().strip() or self.filled_edit.text().strip()
        if not name:
            QMessageBox.information(self, "타일셋 저장", "타일셋 이름을 입력하세요.")
            return
        if tileset_exists(name):
            answer = QMessageBox.question(self, "타일셋 저장", f"'{name}' 타일셋을 덮어쓸까요?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        settings = self.settings()
        try:
            folder = save_tileset(
                name,
                self._tiles,
                filled_material=settings.filled_material,
                empty_mode=settings.empty_mode,
                empty_material=settings.empty_material,
                cliff=settings.cliff,
                roughness=settings.roughness,
                connection=settings.connection,
                style=settings.style,
                extra={
                    "theme": settings.theme,
                    "palette": settings.palette,
                    "texture_scale": settings.texture_scale,
                },
            )
        except ValueError as exc:
            QMessageBox.warning(self, "타일셋 저장", str(exc))
            return
        self.reload_theme_references()
        self.reload_saved(select=name)
        self.save_name.setText(name)
        self.status_label.setText(f"저장됨: {name}. 맵 탭에서 이 아이콘을 불러 칠하세요.")
        self.append_log(f"타일셋 저장: {folder}")

    def _show_draft(self) -> None:
        self._lock_preview = False
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        if self._lock_preview:
            return
        settings = self.settings()
        atlas, tiles = render_atlas(
            128,
            cliff=settings.cliff,
            roughness=settings.roughness,
            connection=settings.connection,
            empty_transparent=settings.empty_mode != "material",
        )
        self._atlas = atlas
        self._tiles = tiles
        self._source = "도안"
        self._show_image(atlas)
        self.save_button.setEnabled(True)
        if hasattr(self, "seam_button"):
            self.seam_button.setEnabled(False)
        self.status_label.setText("지금 보이는 것은 무료 도안입니다. 생성하면 같은 모양 위에 재질이 입혀집니다.")

    def _show_image(self, image: Image.Image) -> None:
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
