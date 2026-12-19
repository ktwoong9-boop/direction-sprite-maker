"""NPC dialogue editor: flowchart window with answer branches."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from direction_sprite.world import (
    SPEAKER_HERO,
    SPEAKER_NPC,
    DialogueBeat,
    DialogueBranch,
    _clone_beats,
)

NODE_W = 210.0
NODE_H = 68.0
ANSWER_H = 46.0
V_GAP = 30.0
H_GAP = 22.0
PAD = 28.0


def _is_choice(beat: DialogueBeat) -> bool:
    return bool(beat.branches) or (beat.speaker == SPEAKER_HERO and beat.choice)


def _speaker_label(speaker: str) -> str:
    return "주인공" if speaker == SPEAKER_HERO else "NPC"


def _clip(text: str, limit: int = 18) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


class _FlowNode(QGraphicsItem):
    def __init__(self, ref: tuple, title: str, body: str, fill: QColor, selected: bool, width: float, height: float) -> None:
        super().__init__()
        self.ref = ref
        self.title = title
        self.body = body
        self.fill = fill
        self.selected = selected
        self._width = width
        self._height = height
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setZValue(1)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._width, self._height)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        rect = self.boundingRect().adjusted(1, 1, -1, -1)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QBrush(self.fill))
        pen = QPen(QColor("#f2c14e") if self.selected else QColor("#1b2430"), 3 if self.selected else 1)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, 10, 10)
        title_font = QFont(painter.font())
        title_font.setBold(True)
        title_font.setPointSize(9)
        painter.setFont(title_font)
        painter.setPen(QColor("#f4f7fb"))
        painter.drawText(QRectF(10, 6, self._width - 20, 18), Qt.AlignmentFlag.AlignLeft, self.title)
        body_font = QFont(painter.font())
        body_font.setBold(False)
        body_font.setPointSize(10)
        painter.setFont(body_font)
        painter.drawText(
            QRectF(10, 26, self._width - 20, self._height - 34),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            self.body,
        )


class DialogueFlowView(QGraphicsView):
    node_clicked = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QBrush(QColor("#121820")))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self._beats: list[DialogueBeat] = []
        self._selected: tuple = ()

    def set_script(self, beats: list[DialogueBeat], selected: tuple) -> None:
        self._beats = beats
        self._selected = selected
        self._rebuild()

    def mousePressEvent(self, event) -> None:
        item = self.itemAt(event.pos())
        while item is not None and not isinstance(item, _FlowNode):
            item = item.parentItem()
        if isinstance(item, _FlowNode):
            self.node_clicked.emit(item.ref)
            event.accept()
            return
        super().mousePressEvent(event)

    def _rebuild(self) -> None:
        self._scene.clear()
        width, height = _measure_beats(self._beats)
        _place_beats(self._scene, self._beats, (), PAD, PAD, PAD + width / 2, self._selected)
        self._scene.setSceneRect(0, 0, width + PAD * 2, height + PAD * 2)


def _measure_beats(beats: list[DialogueBeat]) -> tuple[float, float]:
    if not beats:
        return NODE_W, 0.0
    width = NODE_W
    height = 0.0
    for index, beat in enumerate(beats):
        if index:
            height += V_GAP
        height += NODE_H
        if _is_choice(beat):
            branch_w, branch_h = _measure_branches(beat.branches)
            width = max(width, branch_w)
            height += V_GAP + branch_h
    return width, height


def _measure_branches(branches: list[DialogueBranch]) -> tuple[float, float]:
    if not branches:
        return NODE_W, ANSWER_H
    widths: list[float] = []
    height = 0.0
    for branch in branches:
        child_w, child_h = _measure_beats(branch.beats) if branch.beats else (NODE_W, 0.0)
        widths.append(max(NODE_W, child_w))
        extra = V_GAP + child_h if branch.beats else 0.0
        height = max(height, ANSWER_H + extra)
    return sum(widths) + H_GAP * (len(widths) - 1), height


def _line(scene: QGraphicsScene, x1: float, y1: float, x2: float, y2: float) -> None:
    pen = QPen(QColor("#8aa0b8"), 2)
    scene.addLine(x1, y1, x2, y2, pen)


def _place_beats(
    scene: QGraphicsScene,
    beats: list[DialogueBeat],
    prefix: tuple,
    left: float,
    top: float,
    center_x: float,
    selected: tuple,
) -> float:
    if not beats:
        return top
    y = top
    previous_bottom = None
    branch_ends: list[tuple[float, float]] = []
    for index, beat in enumerate(beats):
        if previous_bottom is not None:
            if branch_ends:
                join_y = previous_bottom + V_GAP / 2
                for end_x, end_y in branch_ends:
                    _line(scene, end_x, end_y, end_x, join_y)
                _line(scene, branch_ends[0][0], join_y, branch_ends[-1][0], join_y)
                _line(scene, center_x, join_y, center_x, y)
                branch_ends = []
            else:
                _line(scene, center_x, previous_bottom, center_x, y)
        ref = prefix + (("beat", index),)
        if _is_choice(beat):
            title = "주인공 · 답변 선택" if beat.speaker == SPEAKER_HERO else "답변 선택"
            body = _clip(beat.text) if beat.text.strip() else "답을 고르게 합니다"
            fill = QColor("#5b4b8a")
        elif beat.speaker == SPEAKER_HERO:
            title = "주인공 · 정해진 말"
            body = _clip(beat.text) or "(빈 대사)"
            fill = QColor("#7a4e32")
        else:
            title = "NPC"
            body = _clip(beat.text) or "(빈 대사)"
            fill = QColor("#2f5d8c")
        node = _FlowNode(ref, title, body, fill, selected == ref, NODE_W, NODE_H)
        node.setPos(center_x - NODE_W / 2, y)
        scene.addItem(node)
        y += NODE_H
        previous_bottom = y
        if _is_choice(beat):
            y, branch_ends = _place_branches(scene, beat.branches, ref, center_x, y, selected)
            previous_bottom = y
        if index < len(beats) - 1:
            y += V_GAP
    return y


def _place_branches(
    scene: QGraphicsScene,
    branches: list[DialogueBranch],
    beat_ref: tuple,
    center_x: float,
    top: float,
    selected: tuple,
) -> tuple[float, list[tuple[float, float]]]:
    if not branches:
        _line(scene, center_x, top, center_x, top + V_GAP)
        node = _FlowNode(beat_ref + ("empty-branch",), "답변 없음", "답변을 추가하세요", QColor("#3f4a3a"), selected == beat_ref + ("empty-branch",), NODE_W, ANSWER_H)
        node.setPos(center_x - NODE_W / 2, top + V_GAP)
        scene.addItem(node)
        bottom = top + V_GAP + ANSWER_H
        return bottom, [(center_x, bottom)]
    columns: list[tuple[float, float]] = []
    for branch in branches:
        child_w, child_h = _measure_beats(branch.beats) if branch.beats else (NODE_W, 0.0)
        extra = V_GAP + child_h if branch.beats else 0.0
        columns.append((max(NODE_W, child_w), ANSWER_H + extra))
    total = sum(width for width, _height in columns) + H_GAP * (len(columns) - 1)
    left = center_x - total / 2
    bar_y = top + V_GAP / 2
    _line(scene, center_x, top, center_x, bar_y)
    centers: list[float] = []
    cursor = left
    for width, _height in columns:
        centers.append(cursor + width / 2)
        cursor += width + H_GAP
    if centers:
        _line(scene, centers[0], bar_y, centers[-1], bar_y)
    bottom = top
    ends: list[tuple[float, float]] = []
    for index, branch in enumerate(branches):
        col_center = centers[index]
        _line(scene, col_center, bar_y, col_center, top + V_GAP)
        ref = beat_ref + (("answer", index),)
        answer = _FlowNode(
            ref,
            f"답변 {index + 1}",
            _clip(branch.text) or "(답변을 적으세요)",
            QColor("#2f6b52"),
            selected == ref,
            NODE_W,
            ANSWER_H,
        )
        answer.setPos(col_center - NODE_W / 2, top + V_GAP)
        scene.addItem(answer)
        answer_bottom = top + V_GAP + ANSWER_H
        child_bottom = answer_bottom
        if branch.beats:
            _line(scene, col_center, answer_bottom, col_center, answer_bottom + V_GAP)
            child_bottom = _place_beats(
                scene,
                branch.beats,
                ref,
                col_center - columns[index][0] / 2,
                answer_bottom + V_GAP,
                col_center,
                selected,
            )
        bottom = max(bottom, child_bottom)
        ends.append((col_center, child_bottom))
    return bottom, ends


def script_has_empty(beats: list[DialogueBeat]) -> bool:
    for beat in beats:
        choice_mode = _is_choice(beat)
        if not beat.text.strip() and not choice_mode:
            return True
        if choice_mode and len(beat.branches) < 2:
            return True
        for branch in beat.branches:
            if not branch.text.strip():
                return True
            if branch.beats and script_has_empty(branch.beats):
                return True
    return False


class DialogueEditorDialog(QDialog):
    saved = pyqtSignal(list)

    def __init__(self, npc_label: str, beats: list[DialogueBeat], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"대화 설정 · {npc_label}")
        self.resize(1040, 700)
        self._beats = _clone_beats(beats) if beats else [DialogueBeat(SPEAKER_NPC, "")]
        self._selected: tuple = (("beat", 0),)
        self._loading = False
        self._dirty = False

        root = QVBoxLayout(self)
        hint = QLabel("칸을 누르면 오른쪽에서 고칩니다. 선택한 대화나 답변 바로 아래에 NPC 또는 주인공 대화를 붙이고, 주인공 대화는 다시 분기할 수 있습니다.")
        hint.setWordWrap(True)
        root.addWidget(hint)

        split = QHBoxLayout()
        self.flow = DialogueFlowView()
        self.flow.node_clicked.connect(self._on_node_clicked)
        split.addWidget(self.flow, 1)

        side = QWidget()
        side.setFixedWidth(280)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        self.path_label = QLabel("대화")
        self.path_label.setWordWrap(True)
        side_layout.addWidget(self.path_label)
        self.speaker_combo = QComboBox()
        self.speaker_combo.addItem("NPC", SPEAKER_NPC)
        self.speaker_combo.addItem("주인공", SPEAKER_HERO)
        self.speaker_combo.currentIndexChanged.connect(self._on_speaker_changed)
        side_layout.addWidget(self.speaker_combo)
        self.hero_mode_combo = QComboBox()
        self.hero_mode_combo.addItem("정해진 말", "fixed")
        self.hero_mode_combo.addItem("답변 선택", "choice")
        self.hero_mode_combo.currentIndexChanged.connect(self._on_hero_mode_changed)
        side_layout.addWidget(self.hero_mode_combo)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("대사를 적으세요")
        self.text_edit.textChanged.connect(self._commit_text)
        side_layout.addWidget(self.text_edit, 1)
        self.add_npc_button = QPushButton("아래에 NPC 대화 추가")
        self.add_npc_button.clicked.connect(lambda: self._add_line(SPEAKER_NPC))
        self.add_hero_button = QPushButton("아래에 주인공 대화 추가")
        self.add_hero_button.clicked.connect(lambda: self._add_line(SPEAKER_HERO))
        self.add_choice_button = QPushButton("이 주인공 대화에서 분기")
        self.add_choice_button.clicked.connect(self._branch_selected_hero)
        self.add_answer_button = QPushButton("답변 추가")
        self.add_answer_button.clicked.connect(self._add_answer)
        self.add_shared_button = QPushButton("분기 뒤 공통 대화 추가")
        self.add_shared_button.clicked.connect(self._add_shared_line)
        self.move_up_button = QPushButton("위로")
        self.move_up_button.clicked.connect(lambda: self._move_beat(-1))
        self.move_down_button = QPushButton("아래로")
        self.move_down_button.clicked.connect(lambda: self._move_beat(1))
        self.delete_button = QPushButton("선택한 칸 삭제")
        self.delete_button.clicked.connect(self._delete_selected)
        for button in (
            self.add_npc_button,
            self.add_hero_button,
            self.add_choice_button,
            self.add_answer_button,
            self.add_shared_button,
            self.move_up_button,
            self.move_down_button,
            self.delete_button,
        ):
            side_layout.addWidget(button)
        save_button = QPushButton("대사 저장")
        save_button.setObjectName("primary")
        save_button.clicked.connect(self._save)
        close_button = QPushButton("닫기")
        close_button.clicked.connect(self.close)
        side_layout.addWidget(save_button)
        side_layout.addWidget(close_button)
        split.addWidget(side)
        root.addLayout(split, 1)
        self._refresh()

    def beats(self) -> list[DialogueBeat]:
        return _clone_beats(self._beats)

    def is_dirty(self) -> bool:
        return self._dirty

    def mark_clean(self) -> None:
        self._dirty = False

    def _refresh(self) -> None:
        self._loading = True
        self.flow.set_script(self._beats, self._selected)
        self._load_inspector()
        self._loading = False

    def _on_node_clicked(self, ref: object) -> None:
        if not isinstance(ref, tuple):
            return
        self._selected = ref
        self._refresh()

    def _load_inspector(self) -> None:
        beat = self._selected_beat()
        answer = self._selected_answer()
        self.path_label.setText(self._path_text())
        can_add = beat is not None or answer is not None
        self.add_npc_button.setEnabled(can_add)
        self.add_hero_button.setEnabled(can_add)
        if answer is not None:
            self.speaker_combo.setEnabled(False)
            self.hero_mode_combo.setEnabled(False)
            self.text_edit.setEnabled(True)
            self.text_edit.setPlaceholderText("주인공이 고를 답변")
            self.text_edit.setPlainText(answer.text)
            self.move_up_button.setEnabled(False)
            self.move_down_button.setEnabled(False)
            self.add_choice_button.setEnabled(False)
            self.add_answer_button.setEnabled(True)
            self.add_shared_button.setEnabled(False)
            return
        if beat is None:
            self.speaker_combo.setEnabled(False)
            self.hero_mode_combo.setEnabled(False)
            self.text_edit.setEnabled(False)
            self.text_edit.clear()
            self.move_up_button.setEnabled(False)
            self.move_down_button.setEnabled(False)
            self.add_choice_button.setEnabled(False)
            self.add_answer_button.setEnabled(False)
            self.add_shared_button.setEnabled(False)
            return
        self.speaker_combo.setEnabled(True)
        self.hero_mode_combo.setEnabled(beat.speaker == SPEAKER_HERO)
        self.text_edit.setEnabled(True)
        self.speaker_combo.setCurrentIndex(1 if beat.speaker == SPEAKER_HERO else 0)
        self.hero_mode_combo.setCurrentIndex(1 if _is_choice(beat) else 0)
        self.text_edit.setPlaceholderText(
            "선택 전에 보여 줄 말. 비워도 됩니다." if _is_choice(beat) else "대사를 적으세요"
        )
        self.text_edit.setPlainText(beat.text)
        self.move_up_button.setEnabled(True)
        self.move_down_button.setEnabled(True)
        self.add_choice_button.setEnabled(beat.speaker == SPEAKER_HERO and not _is_choice(beat))
        self.add_answer_button.setEnabled(_is_choice(beat))
        self.add_shared_button.setEnabled(_is_choice(beat))

    def _path_text(self) -> str:
        if not self._selected:
            return "대화"
        labels = ["본편"]
        beats = self._beats
        index = 0
        tokens = self._selected
        while index < len(tokens):
            kind = tokens[index][0] if isinstance(tokens[index], tuple) else ""
            if kind == "beat":
                labels.append(f"{tokens[index][1] + 1}번째 대사")
                beat_index = tokens[index][1]
                if 0 <= beat_index < len(beats):
                    beats = beats[beat_index].branches  # type: ignore[assignment]
            elif kind == "answer":
                branch_index = tokens[index][1]
                if isinstance(beats, list) and 0 <= branch_index < len(beats):
                    branch = beats[branch_index]
                    labels.append(f"답: {branch.text or '답변'}")
                    beats = branch.beats
            index += 1
        return " · ".join(labels)

    def _walk(self, ref: tuple) -> tuple[list[DialogueBeat] | None, DialogueBeat | None, DialogueBranch | None]:
        beats: list[DialogueBeat] = self._beats
        beat: DialogueBeat | None = None
        branch: DialogueBranch | None = None
        for token in ref:
            if not isinstance(token, tuple) or len(token) != 2:
                return None, None, None
            kind, index = token
            if kind == "beat":
                if not (0 <= index < len(beats)):
                    return beats, None, None
                beat = beats[index]
                branch = None
            elif kind == "answer":
                if beat is None or not (0 <= index < len(beat.branches)):
                    return None, beat, None
                branch = beat.branches[index]
                beats = branch.beats
                beat = None
            else:
                return beats, beat, branch
        return beats, beat, branch

    def _selected_beat(self) -> DialogueBeat | None:
        if not self._selected or self._selected[-1][0] != "beat":
            return None
        _beats, beat, _branch = self._walk(self._selected)
        return beat

    def _selected_answer(self) -> DialogueBranch | None:
        if not self._selected or self._selected[-1][0] != "answer":
            return None
        _beats, _beat, branch = self._walk(self._selected)
        return branch

    def _choice_for_answer_add(self) -> DialogueBeat | None:
        beat = self._selected_beat()
        if beat is not None and _is_choice(beat):
            return beat
        if self._selected and self._selected[-1][0] == "answer":
            parent = self._selected[:-1]
            _beats, parent_beat, _branch = self._walk(parent)
            if parent_beat is not None and _is_choice(parent_beat):
                return parent_beat
        return None

    def _commit_text(self) -> None:
        if self._loading:
            return
        text = self.text_edit.toPlainText().strip()
        answer = self._selected_answer()
        if answer is not None:
            answer.text = text
            self._dirty = True
            self.flow.set_script(self._beats, self._selected)
            return
        beat = self._selected_beat()
        if beat is None:
            return
        beat.text = text
        self._dirty = True
        self.flow.set_script(self._beats, self._selected)

    def _on_speaker_changed(self, *_args) -> None:
        if self._loading:
            return
        beat = self._selected_beat()
        if beat is None:
            return
        beat.speaker = str(self.speaker_combo.currentData() or SPEAKER_NPC)
        if beat.speaker != SPEAKER_HERO:
            beat.choice = False
            beat.branches = []
        self._dirty = True
        self._refresh()

    def _on_hero_mode_changed(self, *_args) -> None:
        if self._loading:
            return
        beat = self._selected_beat()
        if beat is None or beat.speaker != SPEAKER_HERO:
            return
        choice_mode = str(self.hero_mode_combo.currentData() or "") == "choice"
        beat.choice = choice_mode
        if choice_mode and len(beat.branches) < 2:
            while len(beat.branches) < 2:
                beat.branches.append(DialogueBranch(text=f"답변 {len(beat.branches) + 1}"))
        if not choice_mode:
            beat.choice = False
            beat.branches = []
        self._dirty = True
        self._refresh()

    def _insert_after_selection(self, beat: DialogueBeat) -> None:
        selected_beat = self._selected_beat()
        if selected_beat is not None and not _is_choice(selected_beat):
            owner = self._list_containing_beat(self._selected)
            index = self._selected[-1][1]
            owner.insert(index + 1, beat)
            self._selected = self._selected[:-1] + (("beat", index + 1),)
            return
        answer = self._selected_answer()
        if answer is not None:
            answer.beats.insert(0, beat)
            self._selected = self._selected + (("beat", 0),)
            return
        if selected_beat is not None and _is_choice(selected_beat):
            owner = self._list_containing_beat(self._selected)
            index = self._selected[-1][1]
            owner.insert(index + 1, beat)
            self._selected = self._selected[:-1] + (("beat", index + 1),)
            return
        self._beats.append(beat)
        self._selected = (("beat", len(self._beats) - 1),)

    def _list_containing_beat(self, ref: tuple) -> list[DialogueBeat]:
        parent = ref[:-1]
        if not parent:
            return self._beats
        _beats, _beat, branch = self._walk(parent)
        if branch is not None:
            return branch.beats
        return self._beats

    def _owner_list_for_empty(self, ref: tuple) -> list[DialogueBeat]:
        parent = ref[:-1]
        if not parent:
            return self._beats
        _beats, _beat, branch = self._walk(parent)
        if branch is not None:
            return branch.beats
        return self._beats

    def _add_line(self, speaker: str) -> None:
        if self._selected_beat() is None and self._selected_answer() is None:
            QMessageBox.information(self, "대화", "대화를 붙일 칸을 먼저 고르세요.")
            return
        if self._selected_beat() is not None and _is_choice(self._selected_beat()):
            QMessageBox.information(self, "대화", "답변 칸을 고른 뒤 그 답 바로 아래에 대화를 추가하세요.")
            return
        self._insert_after_selection(DialogueBeat(speaker=speaker, text=""))
        self._dirty = True
        self._refresh()
        self.text_edit.setFocus()

    def _add_shared_line(self) -> None:
        beat = self._selected_beat()
        if beat is None or not _is_choice(beat):
            QMessageBox.information(self, "대화", "공통 대화를 붙일 답변 선택 칸을 고르세요.")
            return
        owner = self._list_containing_beat(self._selected)
        index = self._selected[-1][1]
        owner.insert(index + 1, DialogueBeat(speaker=SPEAKER_NPC, text=""))
        self._selected = self._selected[:-1] + (("beat", index + 1),)
        self._dirty = True
        self._refresh()
        self.text_edit.setFocus()

    def _branch_selected_hero(self) -> None:
        beat = self._selected_beat()
        if beat is None or beat.speaker != SPEAKER_HERO:
            QMessageBox.information(self, "대화", "분기할 주인공 대화를 먼저 고르세요.")
            return
        beat.choice = True
        if len(beat.branches) < 2:
            while len(beat.branches) < 2:
                beat.branches.append(DialogueBranch(text=f"답변 {len(beat.branches) + 1}"))
        self._dirty = True
        self._refresh()

    def _add_answer(self) -> None:
        beat = self._choice_for_answer_add()
        if beat is None:
            QMessageBox.information(self, "대화", "답변을 붙일 「답변 선택」 칸을 고르세요.")
            return
        beat.speaker = SPEAKER_HERO
        beat.choice = True
        beat.branches.append(DialogueBranch(text=f"답변 {len(beat.branches) + 1}"))
        self._dirty = True
        self._refresh()

    def _move_beat(self, delta: int) -> None:
        if self._selected_beat() is None:
            return
        owner = self._list_containing_beat(self._selected)
        index = self._selected[-1][1]
        target = index + delta
        if not (0 <= target < len(owner)):
            return
        owner[index], owner[target] = owner[target], owner[index]
        self._selected = self._selected[:-1] + (("beat", target),)
        self._dirty = True
        self._refresh()

    def _delete_selected(self) -> None:
        if self._selected_answer() is not None:
            parent = self._selected[:-1]
            _beats, beat, _branch = self._walk(parent)
            if beat is None:
                return
            index = self._selected[-1][1]
            del beat.branches[index]
            self._selected = parent
            self._dirty = True
            self._refresh()
            return
        if self._selected_beat() is None:
            return
        owner = self._list_containing_beat(self._selected)
        index = self._selected[-1][1]
        del owner[index]
        if owner:
            self._selected = self._selected[:-1] + (("beat", min(index, len(owner) - 1)),)
        elif self._selected[:-1]:
            self._selected = self._selected[:-1]
        else:
            owner.append(DialogueBeat(SPEAKER_NPC, ""))
            self._selected = (("beat", 0),)
        self._dirty = True
        self._refresh()

    def save_now(self) -> bool:
        if not self._beats or script_has_empty(self._beats):
            QMessageBox.information(self, "대화", "대사가 비어 있거나, 답변 선택에 답이 두 개 미만입니다.")
            return False
        self.saved.emit(_clone_beats(self._beats))
        self._dirty = False
        return True

    def _save(self) -> None:
        self.save_now()

    def closeEvent(self, event) -> None:
        if self._dirty:
            answer = QMessageBox.question(self, "대화", "저장하지 않은 대화가 있습니다. 닫을까요?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        super().closeEvent(event)
