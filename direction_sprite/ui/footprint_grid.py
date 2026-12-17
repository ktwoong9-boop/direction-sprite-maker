"""A small grid where each footprint cell is blocked or passable."""

from __future__ import annotations

from PyQt6.QtCore import QSize, pyqtSignal
from PyQt6.QtWidgets import QGridLayout, QSizePolicy, QToolButton, QWidget

from direction_sprite.structure import default_blocked

CELL_WIDTH = 56
CELL_HEIGHT = 44


class FootprintGrid(QWidget):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._width = 1
        self._height = 1
        self._blocked = [True]
        self._layout = QGridLayout(self)
        self._layout.setSpacing(6)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        self.setStyleSheet(
            "QToolButton {"
            " border: 1px solid #3a3a3a; border-radius: 4px;"
            " background: #2f6b45; color: white; font-size: 12px;"
            "}"
            "QToolButton:checked { background: #8a3d3d; }"
        )

    def size_tiles(self) -> tuple[int, int]:
        return self._width, self._height

    def mask(self) -> list[bool]:
        return list(self._blocked)

    def set_mask(self, width: int, height: int, blocked: list[bool]) -> None:
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        expected = self._width * self._height
        if len(blocked) == expected:
            self._blocked = [bool(cell) for cell in blocked]
        else:
            self._blocked = default_blocked(self._width, self._height, "base")
        self._rebuild()

    def _rebuild(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for y in range(self._height):
            for x in range(self._width):
                index = y * self._width + x
                button = QToolButton()
                button.setCheckable(True)
                button.setChecked(self._blocked[index])
                button.setFixedSize(CELL_WIDTH, CELL_HEIGHT)
                button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                button.setText("막힘" if self._blocked[index] else "통과")
                button.toggled.connect(
                    lambda checked, cell=index, control=button: self._toggle(cell, control, checked)
                )
                self._layout.addWidget(button, y, x)
        gap = self._layout.spacing()
        self.setMinimumSize(
            self._width * CELL_WIDTH + max(0, self._width - 1) * gap,
            self._height * CELL_HEIGHT + max(0, self._height - 1) * gap,
        )
        self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def _toggle(self, index: int, button: QToolButton, checked: bool) -> None:
        if 0 <= index < len(self._blocked):
            self._blocked[index] = checked
        button.setText("막힘" if checked else "통과")
        self.changed.emit()
