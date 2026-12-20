"""Standalone game test window for a world: maps, transfers, dialogue, BGM.

Does not reuse FieldView. Only the current map is prepared at start. Linked maps
load in the background. Ground chunks are baked and drawn only when they enter
the view; sprites are pre-scaled; off-screen props/NPCs are culled; distant NPCs
skip AI until the camera nears.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QPointF, QRectF, QThread, QUrl, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QInputMethodEvent,
    QKeyEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QMainWindow, QMessageBox, QWidget

from direction_sprite.library import load_character
from direction_sprite.motion import facing_code, input_axes, move_vector
from direction_sprite.npc import (
    BEHAVIOR_APPROACH,
    BEHAVIOR_FLEE,
    BEHAVIOR_IDLE,
    BEHAVIOR_WANDER,
    npc_content_dest,
    npc_shared_scale,
)
from direction_sprite.npc_library import make_dialogue_face
from direction_sprite.walk import FOOT_PAD, combat_facing, match_motions, run_lifts
from direction_sprite.world import SPEAKER_HERO, DialogueNode, WorldData, nodes_from_lines
from direction_sprite.world_library import resolve_music_path
from direction_sprite.weather import DARK_RADIUS_TILES, paint_weather
from direction_sprite.worldmap import GameMap, MapNpcDef, load_map

try:
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:  # pragma: no cover - optional at runtime on some installs
    QAudioOutput = None  # type: ignore[misc, assignment]
    QMediaPlayer = None  # type: ignore[misc, assignment]

CHUNK = 8
NPC_AI_MARGIN = 3.0  # tiles beyond view before AI pauses
TRANSFER_COOLDOWN = 0.75  # seconds before another map hop is allowed
RUN_SPEED = 1.8
DOUBLE_TAP_SECONDS = 0.3
JUMP_SECONDS = 0.62
JUMP_CROUCH = 0.08
JUMP_LANDING = 0.08
JUMP_HEIGHT_RATIO = 0.45
ATTACK_SECONDS = 0.72
CYCLE_LENGTH_RATIO = 0.55
RUN_CYCLE_RATIO = 1.2
NPC_BASE_SPEED = 72.0
NPC_APPROACH_STOP = 1.15
NPC_FLEE_RADIUS = 4.5
NPC_TALK_RADIUS = 1.6
CHAT_LIMIT = 60
SAY_SECONDS = 5.0
TRAVEL_NAME_SECONDS = 3.0
NPC_CYCLE_RATIO = 0.55
PLAYER_RADIUS = 0.30
NPC_RADIUS = 0.34
DIRECTION_KEYS = {
    Qt.Key.Key_W: "up",
    Qt.Key.Key_Up: "up",
    Qt.Key.Key_Down: "down",
    Qt.Key.Key_Left: "left",
    Qt.Key.Key_D: "right",
    Qt.Key.Key_Right: "right",
}


@dataclass
class _NpcActor:
    def_index: int
    placement_uid: int
    x: float
    y: float
    facing: str
    travel: float = 0.0
    moving: bool = False
    wander_vx: float = 0.0
    wander_vy: float = 0.0
    retarget_in: float = 0.0
    active: bool = True


@dataclass
class _TalkState:
    def_index: int
    placement_uid: int
    name: str
    nodes: dict[str, DialogueNode]
    node_id: str
    face: QPixmap | None = None
    choice_index: int = 0
    hero_name: str = "주인공"
    hero_face: QPixmap | None = None

    def current(self) -> DialogueNode | None:
        return self.nodes.get(self.node_id)

    def line(self) -> str:
        node = self.current()
        return node.text if node is not None else ""

    def choices(self) -> list:
        node = self.current()
        return list(node.choices) if node is not None else []

    def speaker(self) -> str:
        node = self.current()
        return node.speaker if node is not None else "npc"

    def display_name(self) -> str:
        if self.speaker() == SPEAKER_HERO:
            return self.hero_name or "주인공"
        return self.name

    def display_face(self) -> QPixmap | None:
        if self.speaker() == SPEAKER_HERO:
            return self.hero_face
        return self.face


@dataclass
class _MapCache:
    game_map: GameMap
    tile_pixmaps: list[list[QPixmap]] = field(default_factory=list)
    chunks: dict[tuple[int, int], QPixmap] = field(default_factory=dict)
    prop_frames: list[list[QPixmap]] = field(default_factory=list)
    prop_rects: list[tuple[float, float, float, float]] = field(default_factory=list)  # tile units
    npc_idle: list[dict[str, QPixmap]] = field(default_factory=list)
    npc_walk: list[dict[str, list[QPixmap]]] = field(default_factory=list)
    npc_sizes: list[list[tuple[float, float]]] = field(default_factory=list)
    npc_faces: list[QPixmap | None] = field(default_factory=list)
    npc_content: dict[int, QRectF | None] = field(default_factory=dict)


class GameCanvas(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(720, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self._world: WorldData | None = None
        self._world_name = ""
        self._map_name = ""
        self._cache: _MapCache | None = None
        self._actors: list[_NpcActor] = []
        self._talk: _TalkState | None = None
        self._talk_hint = ""
        self._prop_time = 0.0
        self._idle: dict[str, QPixmap] = {}
        self._walk: dict[str, list[QPixmap]] = {}
        self._run: dict[str, list[QPixmap]] = {}
        self._run_lift: dict[str, list[float]] = {}
        self._jump: dict[str, list[QPixmap]] = {}
        self._attack: dict[str, list[QPixmap]] = {}
        self._special: dict[str, list[QPixmap]] = {}
        self._action_frames: dict[str, list[QPixmap]] = {}
        self._action_labels: dict[str, str] = {}
        self._labels: dict[str, str] = {}
        self._count = 8
        self._body_height = 1
        self._display_height = 128.0
        self._held: set[int] = set()
        self._position = QPointF(0, 0)
        self._travel = 0.0
        self._facing = "S"
        self._emote: str | None = None
        self._emote_time = 0.0
        self._moving = False
        self._running = False
        self._released_at: dict[str, float] = {}
        self._jump_time: float | None = None
        self._combat_kind: str | None = None
        self._combat_time: float | None = None
        self._speed = 110.0
        self._last = time.perf_counter()
        self._transfer_lock = False
        self._transfer_ready_at = 0.0
        self._pending_transfer: tuple[str, int, int, str] | None = None
        self._travel_name = ""
        self._travel_until = 0.0
        self._chat_open = False
        self._chat_text = ""
        self._chat_preedit = ""
        self._say_text = ""
        self._say_until = 0.0
        self._baked: dict[str, _MapCache] = {}
        self._loaded: dict[str, GameMap] = {}
        self._preload_queue: list[str] = []
        self._loader: _MapLoadThread | None = None
        self._load_token = 0
        self._on_map_changed = None
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_world(self, world: WorldData, *, world_name: str) -> None:
        self._world = world
        self._world_name = world_name
        self._load_token += 1
        self._stop_loader()
        self._travel_name = ""
        self._travel_until = 0.0
        self._baked.clear()
        self._loaded.clear()
        self._preload_queue.clear()
        if not world.main_map.strip():
            raise ValueError("메인 맵을 지정하세요.")
        self.enter_map(world.main_map.strip())

    def shutdown(self) -> None:
        self._load_token += 1
        self._stop_loader()
        self._preload_queue.clear()
        self._timer.stop()

    def set_protagonist(self, character_name: str) -> None:
        saved = load_character(character_name)
        self._labels = saved.labels
        self._action_labels = {}
        self._count = saved.count
        clips = {"walk": saved.walk, **{k: v for k, v in saved.motions.items() if k != "walk"}}
        self._idle, moving, self._action_frames, _cell, self._body_height, self._run_lift = _player_pixmaps(
            saved.idle, clips, saved.actions
        )
        self._walk = moving.get("walk", {})
        self._run = moving.get("run", {})
        self._jump = moving.get("jump", {})
        self._attack = moving.get("attack", {})
        self._special = moving.get("special", {})
        if self._facing not in self._idle and self._idle:
            self._facing = "S" if "S" in self._idle else next(iter(self._idle))
        if self._cache is not None:
            self._display_height = float(self._cache.game_map.tile_size) * 2.0
        self.update()

    def set_on_map_changed(self, callback) -> None:
        self._on_map_changed = callback

    def enter_map(
        self,
        map_name: str,
        *,
        cell_x: int | None = None,
        cell_y: int | None = None,
        facing: str | None = None,
    ) -> None:
        # Pause the game loop while baking so a long load cannot re-enter mid-hop.
        timer_was_active = self._timer.isActive()
        self._timer.stop()
        try:
            cache = self._baked.get(map_name)
            if cache is None:
                game_map = self._loaded.pop(map_name, None)
                if game_map is None:
                    game_map = load_map(map_name)
                cache = _prepare_map(game_map)
                self._baked[map_name] = cache
            game_map = cache.game_map
        except (OSError, ValueError, MemoryError, RuntimeError) as exc:
            QMessageBox.warning(self, "맵 이동", f"'{map_name}' 맵을 열지 못했습니다.\n{exc}")
            self._transfer_lock = True
            self._transfer_ready_at = time.perf_counter() + TRANSFER_COOLDOWN
            self._pending_transfer = None
            if timer_was_active:
                self._last = time.perf_counter()
                self._timer.start()
            return

        self._map_name = map_name
        self._cache = cache
        self._talk = None
        self._talk_hint = ""
        self._close_chat(keep_say=False)
        self._prop_time = 0.0
        self._display_height = float(game_map.tile_size) * 2.0
        self._actors = []
        for placed in game_map.npc_placements:
            def_index = placed.npc_id - 1
            if def_index < 0 or def_index >= len(game_map.npc_defs):
                continue
            self._actors.append(
                _NpcActor(
                    def_index=def_index,
                    placement_uid=placed.uid,
                    x=(placed.x + 0.5) * game_map.tile_size,
                    y=(placed.y + 0.5) * game_map.tile_size,
                    facing=placed.facing or "S",
                )
            )
        if cell_x is not None and cell_y is not None:
            px = (cell_x + 0.5) * game_map.tile_size
            py = (cell_y + 0.5) * game_map.tile_size
            if game_map.can_stand(px, py):
                self._position = QPointF(px, py)
            else:
                self._position = QPointF(*game_map.spawn_pixel())
        else:
            self._position = QPointF(*game_map.spawn_pixel())
        if facing and facing in {"N", "S", "E", "W", "NE", "NW", "SE", "SW"}:
            self._facing = facing
        self._travel = 0.0
        self._emote = None
        self._jump_time = None
        self._combat_kind = None
        self._combat_time = None
        self._pending_transfer = None
        # Stay locked on the arrival portal until the player walks off it,
        # and keep a short cooldown so mutual portals cannot ping-pong.
        self._transfer_lock = True
        self._transfer_ready_at = time.perf_counter() + TRANSFER_COOLDOWN
        self._separate_overlaps()
        if self._on_map_changed is not None:
            try:
                self._on_map_changed(map_name)
            except Exception:
                pass
        self.update()
        if timer_was_active:
            self._last = time.perf_counter()
            self._timer.start()
        # Read linked maps off the UI thread. Preparing pictures waits until entry.
        self._queue_linked_preloads()

    def _linked_map_names(self) -> list[str]:
        world = self._world
        if world is None or not self._map_name:
            return []
        names: list[str] = []
        for transfer in world.transfers:
            candidates = []
            if transfer.from_map == self._map_name and transfer.to_map.strip():
                candidates.append(transfer.to_map.strip())
            if transfer.to_map == self._map_name and transfer.from_map.strip():
                candidates.append(transfer.from_map.strip())
            for name in candidates:
                if name not in names:
                    names.append(name)
        return names

    def _queue_linked_preloads(self) -> None:
        loading = self._loader.map_name if self._loader is not None else ""
        for name in self._linked_map_names():
            if name in self._baked or name in self._loaded or name in self._preload_queue or name == loading:
                continue
            self._preload_queue.append(name)
        self._start_next_preload()

    def _start_next_preload(self) -> None:
        if self._loader is not None:
            return
        while self._preload_queue:
            name = self._preload_queue.pop(0)
            if name in self._baked or name in self._loaded:
                continue
            loader = _MapLoadThread(self._load_token, name, self)
            loader.loaded.connect(self._on_preload_loaded)
            loader.failed.connect(self._on_preload_failed)
            loader.finished.connect(self._finish_loader)
            loader.finished.connect(loader.deleteLater)
            self._loader = loader
            loader.start()
            return

    def _on_preload_loaded(self, token: int, name: str, game_map: object) -> None:
        if token != self._load_token or not isinstance(game_map, GameMap):
            return
        if name not in self._baked:
            self._loaded[name] = game_map

    def _on_preload_failed(self, token: int, name: str) -> None:
        del token, name

    def _stop_loader(self) -> None:
        loader = self._loader
        self._loader = None
        if loader is None:
            return
        loader.requestInterruption()
        loader.wait(8000)

    def _finish_loader(self) -> None:
        if self.sender() is not self._loader:
            return
        self._loader = None
        self._start_next_preload()

    def current_map_name(self) -> str:
        return self._map_name

    def showEvent(self, event) -> None:  # noqa: N802
        self._last = time.perf_counter()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._held.clear()
        super().hideEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.isAutoRepeat() and not self._chat_open:
            return
        key = event.key()
        if self._talk is not None:
            self._talk_key(key)
            return
        if self._chat_open:
            self._chat_key(event)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._open_chat()
            return
        if key == Qt.Key.Key_E:
            self._interact()
            return
        if key == Qt.Key.Key_Space:
            # Near an NPC that has saved dialogue, Space opens talk.
            # Otherwise Space stays the jump key.
            if self._dialogue_actor() is not None:
                self._interact()
                return
            self.jump()
            return
        if key == Qt.Key.Key_A:
            self._play_attack("attack")
            return
        if key == Qt.Key.Key_S:
            self._play_attack("special")
            return
        if key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4):
            actions = sorted(self._action_frames)
            index = key - Qt.Key.Key_1
            if 0 <= index < len(actions):
                self._toggle_action(actions[index])
            return
        if key in DIRECTION_KEYS:
            name = DIRECTION_KEYS[key]
            released = self._released_at.get(name)
            if released is not None and time.perf_counter() - released <= DOUBLE_TAP_SECONDS:
                self._running = True
            self._held.add(key)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.isAutoRepeat():
            return
        key = event.key()
        self._held.discard(key)
        name = DIRECTION_KEYS.get(key)
        if name is not None:
            self._released_at[name] = time.perf_counter()
        if not _held_names(self._held):
            self._running = False

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#121218"))
        cache = self._cache
        if cache is None:
            painter.setPen(QColor("#ddd"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "맵을 불러오는 중…")
            painter.end()
            return
        game_map = cache.game_map
        size = game_map.tile_size
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        self._paint_chunks(painter, cache, origin_x, origin_y)
        self._paint_sorted(painter, cache, origin_x, origin_y, size)
        self._paint_talk_mark(painter, cache, origin_x, origin_y, size)
        paint_weather(
            painter,
            game_map.effect,
            QRectF(self.rect()),
            self._prop_time,
            QPointF(self.width() / 2, self.height() / 2),
            float(size) * DARK_RADIUS_TILES,
        )
        self._paint_say(painter)
        controls = "방향키·W/D 이동 · 두 번: 달리기 · Space 점프/대화 · A 공격 · S 필살기 · 1~4 행동 · E 대화 · Enter 말하기"
        if self._talk is not None:
            if self._talk.choices():
                controls = "↑↓ 선택 · 1~4 또는 Space 확정"
            else:
                controls = "Space·E: 다음 / 닫기"
        elif self._chat_open:
            controls = "글자를 치면 말상자에 표시 · Enter 마치기 · Esc 취소"
        painter.setPen(QColor("#f2f2f2"))
        painter.drawText(
            12,
            self.height() - 16,
            f"{self._map_name} · {self._labels.get(self._facing, self._facing)}   {controls}"
            + (f"   {self._talk_hint}" if self._talk_hint else ""),
        )
        if self._talk is not None:
            self._paint_talk(painter)
        if self._travel_name and (not self._travel_until or time.perf_counter() < self._travel_until):
            self._paint_travel_name(painter)
        painter.end()

    def _paint_travel_name(self, painter: QPainter) -> None:
        font = QFont(painter.font())
        font.setBold(True)
        font.setPointSize(22)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text_w = metrics.horizontalAdvance(self._travel_name)
        text_h = metrics.height()
        box = QRectF(
            (self.width() - text_w) / 2 - 18,
            (self.height() - text_h) / 2 - 10,
            text_w + 36,
            text_h + 20,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(12, 14, 20, 190))
        painter.drawRoundedRect(box, 10, 10)
        painter.setPen(QColor("#fff6d8"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._travel_name)

    def _paint_chunks(self, painter: QPainter, cache: _MapCache, origin_x: float, origin_y: float) -> None:
        game_map = cache.game_map
        size = game_map.tile_size
        chunk_px = CHUNK * size
        max_cx = (game_map.width - 1) // CHUNK
        max_cy = (game_map.height - 1) // CHUNK
        first_cx = max(0, int((-origin_x) // chunk_px) - 1)
        first_cy = max(0, int((-origin_y) // chunk_px) - 1)
        last_cx = min(max_cx, int((self.width() - origin_x) // chunk_px) + 1)
        last_cy = min(max_cy, int((self.height() - origin_y) // chunk_px) + 1)
        for cy in range(first_cy, last_cy + 1):
            for cx in range(first_cx, last_cx + 1):
                pixmap = _chunk_pixmap(cache, cx, cy)
                if pixmap is None:
                    continue
                painter.drawPixmap(
                    QRectF(origin_x + cx * chunk_px, origin_y + cy * chunk_px, pixmap.width(), pixmap.height()),
                    pixmap,
                    QRectF(0, 0, pixmap.width(), pixmap.height()),
                )

    def _paint_sorted(
        self,
        painter: QPainter,
        cache: _MapCache,
        origin_x: float,
        origin_y: float,
        size: int,
    ) -> None:
        game_map = cache.game_map
        view = QRectF(-origin_x - size, -origin_y - size, self.width() + size * 2, self.height() + size * 2)
        actors: list[tuple[float, int, object]] = [(self._position.y(), 2, None)]
        for index, placed in enumerate(game_map.placements):
            prop_index = placed.prop_id - 1
            if prop_index < 0 or prop_index >= len(cache.prop_frames):
                continue
            left, top, width, height = cache.prop_rects[index] if index < len(cache.prop_rects) else (0, 0, 0, 0)
            rect = QRectF(left * size, top * size, width * size, height * size)
            if not rect.intersects(view):
                continue
            actors.append(((placed.y + 1) * size, 0, (index, placed)))
        for actor in self._actors:
            if not QRectF(actor.x - size * 2, actor.y - size * 3, size * 4, size * 4).intersects(view):
                continue
            actors.append((actor.y, 1, actor))
        actors.sort(key=lambda item: (item[0], item[1]))
        for _feet, kind, payload in actors:
            if kind == 2:
                self._paint_player(painter)
                continue
            if kind == 1:
                self._paint_npc(painter, cache, payload, origin_x, origin_y, size)
                continue
            index, placed = payload
            prop = game_map.props[placed.prop_id - 1]
            frames = cache.prop_frames[placed.prop_id - 1]
            if not frames:
                continue
            frame = frames[int(self._prop_time * prop.fps) % len(frames)]
            left, top, width, height = cache.prop_rects[index]
            painter.drawPixmap(
                QRectF(origin_x + left * size, origin_y + top * size, width * size, height * size),
                frame,
                QRectF(0, 0, frame.width(), frame.height()),
            )

    def _paint_player(self, painter: QPainter) -> None:
        sprite, phase = self._current_sprite()
        center = QPointF(self.width() / 2, self.height() / 2)
        if sprite is None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#f2c14e"))
            painter.drawEllipse(center, 8, 5)
            return
        scale = self._display_height / max(1, self._body_height)
        draw_w = sprite.width() * scale
        draw_h = sprite.height() * scale
        foot_pad = FOOT_PAD * scale
        lift = self._jump_lift()
        stride = self._stride_lift(phase)
        left = center.x() - draw_w / 2
        top = center.y() - (draw_h - foot_pad) - (lift + stride) * self._display_height
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 70))
        painter.drawEllipse(center, draw_w * 0.18, max(2.0, draw_h * 0.04))
        painter.drawPixmap(QRectF(left, top, draw_w, draw_h), sprite, QRectF(0, 0, sprite.width(), sprite.height()))

    def _paint_npc(
        self,
        painter: QPainter,
        cache: _MapCache,
        actor: _NpcActor,
        origin_x: float,
        origin_y: float,
        size: int,
    ) -> None:
        game_map = cache.game_map
        if actor.def_index < 0 or actor.def_index >= len(game_map.npc_defs):
            return
        npc = game_map.npc_defs[actor.def_index]
        sprite = self._npc_sprite(cache, actor)
        if sprite is None:
            return
        draw_w = max(1.0, float(npc.picture_width) * size)
        draw_h = max(1.0, float(npc.picture_height) * size)
        sizes = cache.npc_sizes[actor.def_index] if actor.def_index < len(cache.npc_sizes) else []
        shared = npc_shared_scale(draw_w, draw_h, sizes) if sizes else None
        content = cache.npc_content.get(int(sprite.cacheKey()))
        if content is None:
            content = _pixmap_opaque_bounds(sprite)
            cache.npc_content[int(sprite.cacheKey())] = content
        if content is None or content.width() <= 0 or content.height() <= 0:
            left, top, out_w, out_h = npc_content_dest(
                origin_x + actor.x, origin_y + actor.y, draw_w, draw_h, draw_w, draw_h, scale=shared
            )
            painter.drawPixmap(QRectF(left, top, out_w, out_h), sprite, QRectF(0, 0, sprite.width(), sprite.height()))
            return
        left, top, out_w, out_h = npc_content_dest(
            origin_x + actor.x,
            origin_y + actor.y,
            draw_w,
            draw_h,
            content.width(),
            content.height(),
            scale=shared,
        )
        painter.drawPixmap(
            QRectF(left, top, out_w, out_h),
            sprite,
            content,
        )

    def _paint_talk_mark(
        self,
        painter: QPainter,
        cache: _MapCache,
        origin_x: float,
        origin_y: float,
        size: int,
    ) -> None:
        if self._talk is not None:
            return
        actor = self._dialogue_actor()
        if actor is None:
            return
        npc = cache.game_map.npc_defs[actor.def_index] if actor.def_index < len(cache.game_map.npc_defs) else None
        head_lift = (float(npc.picture_height) * size if npc is not None else self._display_height) + 14
        cx = origin_x + actor.x
        head_y = origin_y + actor.y - head_lift
        bubble = QRectF(cx - 18, head_y - 28, 36, 24)
        painter.setPen(QColor(255, 255, 255, 210))
        painter.setBrush(QColor(20, 22, 30, 170))
        painter.drawRoundedRect(bubble, 10, 10)
        tail = bubble.center()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 22, 30, 170))
        painter.drawEllipse(QPointF(tail.x(), bubble.bottom() + 5), 3.0, 3.0)
        font = QFont(painter.font())
        font.setBold(True)
        font.setPointSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(bubble, Qt.AlignmentFlag.AlignCenter, "...")

    def _paint_talk(self, painter: QPainter) -> None:
        talk = self._talk
        if talk is None:
            return
        margin = 18
        choice_count = len(talk.choices())
        box_h = 128 + (choice_count * 22 if choice_count else 0)
        box = QRectF(margin, self.height() - box_h - 28, self.width() - margin * 2, box_h)
        painter.setPen(QColor(255, 255, 255, 70))
        painter.setBrush(QColor(16, 18, 26, 150))
        painter.drawRoundedRect(box, 12, 12)
        text_left = box.left() + 16
        face = talk.display_face()
        if face is not None and not face.isNull():
            face_size = 92.0
            face_rect = QRectF(
                box.left() + 14,
                box.top() + (box.height() - face_size) / 2,
                face_size,
                face_size,
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(8, 10, 16, 120))
            painter.drawRoundedRect(face_rect.adjusted(-4, -4, 4, 4), 8, 8)
            painter.drawPixmap(
                face_rect,
                face,
                QRectF(0, 0, face.width(), face.height()),
            )
            text_left = face_rect.right() + 16
        title = QFont(painter.font())
        title.setBold(True)
        title.setPointSize(12)
        painter.setFont(title)
        painter.setPen(QColor("#f4f6fb"))
        painter.drawText(
            QRectF(text_left, box.top() + 12, box.right() - text_left - 16, 24),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            talk.display_name(),
        )
        body = QFont(painter.font())
        body.setBold(False)
        body.setPointSize(11)
        painter.setFont(body)
        line = talk.line() or ("어떻게 답할까요?" if talk.choices() else "")
        text_bottom = box.bottom() - 12 - (choice_count * 22)
        painter.drawText(
            QRectF(text_left, box.top() + 40, box.right() - text_left - 16, max(24.0, text_bottom - (box.top() + 40))),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            line,
        )
        if choice_count:
            choice_font = QFont(painter.font())
            choice_font.setPointSize(11)
            painter.setFont(choice_font)
            for index, choice in enumerate(talk.choices()):
                row = QRectF(text_left, text_bottom + index * 22, box.right() - text_left - 16, 20)
                selected = index == talk.choice_index
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 40 if selected else 12))
                painter.drawRoundedRect(row, 4, 4)
                painter.setPen(QColor("#fff4c2" if selected else "#e8edf5"))
                painter.drawText(
                    row.adjusted(8, 0, -6, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    f"{index + 1}. {choice.text}",
                )

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        self._expire_say(now)
        self._expire_travel_name(now)
        if self._talk is not None:
            self._prop_time += dt
            self._update_talk_hint()
            self.update()
            return
        if self._chat_open:
            self._held.clear()
            self._moving = False
            self._prop_time += dt
            self.update()
            return
        if self._combat_time is not None:
            self._combat_time += dt
            if self._combat_time >= ATTACK_SECONDS:
                self._combat_kind = None
                self._combat_time = None
            self._prop_time += dt
            self._tick_npcs(dt)
            self._update_talk_hint()
            self.update()
            return
        dx, dy = input_axes(_held_names(self._held))
        vx, vy = move_vector(dx, dy)
        moving = vx != 0 or vy != 0
        self._moving = moving
        if self._jump_time is not None:
            self._jump_time += dt
            if self._jump_time >= JUMP_SECONDS:
                self._jump_time = None
        if self._pending_transfer is not None:
            self._prop_time += dt
            self.update()
            return
        if moving:
            self._emote = None
            facing = facing_code(vx, vy, self._count)
            if facing:
                self._facing = facing
            speed = self._speed * (RUN_SPEED if self._running else 1.0)
            self._move(vx * speed * dt, vy * speed * dt)
            self._travel += speed * dt
            self._maybe_release_transfer_lock()
            self._check_transfer()
        elif self._emote:
            self._emote_time += dt
            self._maybe_release_transfer_lock()
        else:
            self._maybe_release_transfer_lock()
        if self._pending_transfer is not None:
            # Finish this frame on the old map, then hop on the next tick.
            self._prop_time += dt
            self.update()
            QTimer.singleShot(0, self._apply_pending_transfer)
            return
        self._prop_time += dt
        self._tick_npcs(dt)
        self._update_talk_hint()
        self.update()

    def _check_transfer(self) -> None:
        world = self._world
        cache = self._cache
        if world is None or cache is None or self._transfer_lock:
            return
        if time.perf_counter() < self._transfer_ready_at:
            return
        size = cache.game_map.tile_size
        cell_x = int(self._position.x() // size)
        cell_y = int(self._position.y() // size)
        transfer = world.transfer_at(self._map_name, cell_x, cell_y)
        if transfer is None:
            return
        if not transfer.to_map.strip():
            return
        to_x, to_y = transfer.arrival_for(cell_x, cell_y)
        # Lock immediately so the same frame / held key cannot queue more hops.
        self._transfer_lock = True
        self._pending_transfer = (
            transfer.to_map,
            to_x,
            to_y,
            transfer.facing or "S",
        )

    def _apply_pending_transfer(self) -> None:
        pending = self._pending_transfer
        if pending is None:
            return
        to_map, to_x, to_y, facing = pending
        # Paint the destination name before the hop blocks the screen.
        self._travel_name = to_map
        self._travel_until = 0.0
        self.repaint()
        self._pending_transfer = None
        try:
            self.enter_map(to_map, cell_x=to_x, cell_y=to_y, facing=facing)
        finally:
            if self._map_name == to_map and self._cache is not None:
                # Keep the name for a full three seconds after the new map is up,
                # even if the player starts walking immediately.
                self._travel_until = time.perf_counter() + TRAVEL_NAME_SECONDS
            else:
                self._travel_name = ""
                self._travel_until = 0.0
            self.update()

    def _maybe_release_transfer_lock(self) -> None:
        if not self._transfer_lock or self._cache is None or self._world is None:
            return
        if time.perf_counter() < self._transfer_ready_at:
            return
        size = self._cache.game_map.tile_size
        cell_x = int(self._position.x() // size)
        cell_y = int(self._position.y() // size)
        if self._world.transfer_at(self._map_name, cell_x, cell_y) is None:
            self._transfer_lock = False

    def _move(self, dx: float, dy: float) -> None:
        cache = self._cache
        if cache is None:
            self._position += QPointF(dx, dy)
            return
        next_x = self._position.x() + dx
        next_y = self._position.y() + dy
        if self._can_player_occupy(next_x, next_y):
            self._position = QPointF(next_x, next_y)
        elif self._can_player_occupy(next_x, self._position.y()):
            self._position.setX(next_x)
        elif self._can_player_occupy(self._position.x(), next_y):
            self._position.setY(next_y)

    def _tick_npcs(self, dt: float) -> None:
        cache = self._cache
        if cache is None or not self._actors:
            return
        game_map = cache.game_map
        size = game_map.tile_size
        view = QRectF(
            self._position.x() - self.width() / 2 - NPC_AI_MARGIN * size,
            self._position.y() - self.height() / 2 - NPC_AI_MARGIN * size,
            self.width() + NPC_AI_MARGIN * size * 2,
            self.height() + NPC_AI_MARGIN * size * 2,
        )
        player = self._position
        for actor in self._actors:
            actor.active = view.contains(QPointF(actor.x, actor.y))
            if not actor.active:
                actor.moving = False
                continue
            if actor.def_index < 0 or actor.def_index >= len(game_map.npc_defs):
                continue
            npc = game_map.npc_defs[actor.def_index]
            vx, vy = self._npc_desired_velocity(actor, npc, player.x(), player.y(), size, dt=dt)
            if vx == 0 and vy == 0:
                actor.moving = False
                continue
            speed = NPC_BASE_SPEED * max(0.25, float(npc.speed or 1.0))
            moved = self._try_npc_move(actor, vx * speed * dt, vy * speed * dt)
            actor.moving = moved
            if moved:
                facing = facing_code(vx, vy, 4)
                if facing:
                    actor.facing = facing
                actor.travel += speed * dt
            elif (npc.behavior or "").strip() == BEHAVIOR_WANDER:
                actor.retarget_in = min(actor.retarget_in, 0.15)

    def _npc_desired_velocity(
        self,
        actor: _NpcActor,
        npc: MapNpcDef,
        player_x: float,
        player_y: float,
        tile: int,
        *,
        dt: float,
    ) -> tuple[float, float]:
        behavior = (npc.behavior or BEHAVIOR_WANDER).strip() or BEHAVIOR_WANDER
        dx = player_x - actor.x
        dy = player_y - actor.y
        dist = math.hypot(dx, dy)
        if behavior == BEHAVIOR_IDLE:
            return 0.0, 0.0
        if behavior == BEHAVIOR_APPROACH:
            stop = max(NPC_APPROACH_STOP * tile, (PLAYER_RADIUS + NPC_RADIUS) * tile + 2.0)
            if dist <= stop or dist < 1e-3:
                return 0.0, 0.0
            return dx / dist, dy / dist
        if behavior == BEHAVIOR_FLEE:
            radius = NPC_FLEE_RADIUS * tile
            if dist >= radius or dist < 1e-3:
                return 0.0, 0.0
            return -dx / dist, -dy / dist
        actor.retarget_in -= dt
        if actor.retarget_in <= 0:
            actor.retarget_in = random.uniform(0.8, 2.4)
            if random.random() < 0.35:
                actor.wander_vx = 0.0
                actor.wander_vy = 0.0
            else:
                angle = random.uniform(0, math.tau)
                actor.wander_vx = math.cos(angle)
                actor.wander_vy = math.sin(angle)
        return actor.wander_vx, actor.wander_vy

    def _try_npc_move(self, actor: _NpcActor, dx: float, dy: float) -> bool:
        next_x = actor.x + dx
        next_y = actor.y + dy
        if self._can_npc_occupy(actor, next_x, next_y):
            actor.x = next_x
            actor.y = next_y
            return True
        if abs(dx) > abs(dy):
            if self._can_npc_occupy(actor, next_x, actor.y):
                actor.x = next_x
                return True
            if self._can_npc_occupy(actor, actor.x, next_y):
                actor.y = next_y
                return True
        else:
            if self._can_npc_occupy(actor, actor.x, next_y):
                actor.y = next_y
                return True
            if self._can_npc_occupy(actor, next_x, actor.y):
                actor.x = next_x
                return True
        return False

    def _can_player_occupy(self, x: float, y: float) -> bool:
        cache = self._cache
        if cache is None or not cache.game_map.can_stand(x, y):
            return False
        return not self._hits_npc(x, y, self._player_radius())

    def _can_npc_occupy(self, actor: _NpcActor, x: float, y: float) -> bool:
        cache = self._cache
        if cache is None or not cache.game_map.can_stand(x, y):
            return False
        radius = self._npc_radius()
        if math.hypot(x - self._position.x(), y - self._position.y()) < radius + self._player_radius():
            return False
        for other in self._actors:
            if other is actor:
                continue
            if math.hypot(x - other.x, y - other.y) < radius * 2:
                return False
        return True

    def _hits_npc(self, x: float, y: float, radius: float) -> bool:
        gap = radius + self._npc_radius()
        for actor in self._actors:
            if math.hypot(x - actor.x, y - actor.y) < gap:
                return True
        return False

    def _player_radius(self) -> float:
        tile = self._cache.game_map.tile_size if self._cache else 48
        return tile * PLAYER_RADIUS

    def _npc_radius(self) -> float:
        tile = self._cache.game_map.tile_size if self._cache else 48
        return tile * NPC_RADIUS

    def _separate_overlaps(self) -> None:
        cache = self._cache
        if cache is None:
            return
        tile = float(cache.game_map.tile_size)
        min_gap = self._player_radius() + self._npc_radius()
        for actor in self._actors:
            dx = actor.x - self._position.x()
            dy = actor.y - self._position.y()
            dist = math.hypot(dx, dy)
            if dist >= min_gap:
                continue
            if dist < 1e-6:
                dx, dy, dist = tile, 0.0, tile
            push = (min_gap - dist) / dist
            nx = actor.x + dx * push
            ny = actor.y + dy * push
            if self._can_npc_occupy(actor, nx, ny):
                actor.x, actor.y = nx, ny

    def _npc_sprite(self, cache: _MapCache, actor: _NpcActor) -> QPixmap | None:
        idle = cache.npc_idle[actor.def_index] if actor.def_index < len(cache.npc_idle) else {}
        walk = cache.npc_walk[actor.def_index] if actor.def_index < len(cache.npc_walk) else {}
        if actor.moving and actor.facing in walk and walk[actor.facing]:
            frames = walk[actor.facing]
            cycle = max(24.0, self._display_height * NPC_CYCLE_RATIO)
            phase = int(actor.travel / cycle * len(frames)) % len(frames)
            return frames[phase]
        return idle.get(actor.facing) or idle.get("S") or (next(iter(idle.values())) if idle else None)

    def _nearest_npc(self, radius: float) -> _NpcActor | None:
        best: _NpcActor | None = None
        best_dist = radius
        px = self._position.x()
        py = self._position.y()
        for actor in self._actors:
            dist = math.hypot(actor.x - px, actor.y - py)
            if dist < best_dist:
                best = actor
                best_dist = dist
        return best

    def _saved_dialogue(self, actor: _NpcActor) -> list[str]:
        if self._world is None:
            return []
        return [line for line in self._world.dialogue_for(self._map_name, actor.placement_uid) if line.strip()]

    def _talk_graph(self, actor: _NpcActor, fallback_lines: list[str]) -> tuple[dict[str, DialogueNode], str]:
        entry = None if self._world is None else self._world.dialogue_entry(self._map_name, actor.placement_uid)
        if entry is not None and entry.nodes:
            start = entry.start_node()
            return entry.node_map(), start.id if start is not None else entry.nodes[0].id
        start_id, nodes = nodes_from_lines(fallback_lines)
        return {node.id: node for node in nodes}, start_id

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:  # noqa: N802
        if not self._chat_open:
            super().inputMethodEvent(event)
            return
        commit = event.commitString()
        if commit:
            self._append_chat(commit)
            self._chat_preedit = ""
        else:
            self._chat_preedit = event.preeditString()
        self.update()
        event.accept()

    def inputMethodQuery(self, query: Qt.InputMethodQuery):  # noqa: N802
        if query == Qt.InputMethodQuery.ImEnabled:
            return self._chat_open
        return super().inputMethodQuery(query)

    def _open_chat(self) -> None:
        self._chat_open = True
        self._chat_text = ""
        self._chat_preedit = ""
        self._say_text = ""
        self._say_until = 0.0
        self._held.clear()
        self._moving = False
        self._running = False
        input_method = QGuiApplication.inputMethod()
        if input_method is not None:
            input_method.update(Qt.InputMethodQuery.ImEnabled)
        self.update()

    def _close_chat(self, *, keep_say: bool) -> None:
        if not keep_say:
            self._say_text = ""
            self._say_until = 0.0
        self._chat_open = False
        self._chat_text = ""
        self._chat_preedit = ""

    def _chat_key(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self._close_chat(keep_say=True)
            self.update()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            text = (self._chat_text + self._chat_preedit).strip()
            self._say_text = text[:CHAT_LIMIT]
            self._say_until = time.perf_counter() + SAY_SECONDS if self._say_text else 0.0
            self._close_chat(keep_say=True)
            self.update()
            return
        if key == Qt.Key.Key_Backspace:
            if self._chat_preedit:
                return
            self._chat_text = self._chat_text[:-1]
            self.update()
            return
        text = event.text()
        if text and text.isprintable() and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # Hangul arrives through the input method. Plain key text is for Latin and digits.
            if not self._chat_preedit:
                self._append_chat(text)
            self.update()

    def _append_chat(self, text: str) -> None:
        room = CHAT_LIMIT - len(self._chat_text)
        if room <= 0:
            return
        self._chat_text += text[:room]

    def _expire_say(self, now: float) -> None:
        if self._say_text and now >= self._say_until:
            self._say_text = ""
            self._say_until = 0.0

    def _expire_travel_name(self, now: float) -> None:
        if self._travel_name and self._travel_until and now >= self._travel_until:
            self._travel_name = ""
            self._travel_until = 0.0

    def _say_display(self) -> str:
        if self._chat_open:
            shown = self._chat_text + self._chat_preedit
            return shown + "▌"
        if self._say_text and time.perf_counter() >= self._say_until:
            return ""
        return self._say_text

    def _paint_say(self, painter: QPainter) -> None:
        text = self._say_display()
        if not text:
            return
        font = QFont(painter.font())
        font.setPointSize(11)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        max_width = min(260, max(80, self.width() - 48))
        bounds = metrics.boundingRect(0, 0, max_width, 200, int(Qt.TextFlag.TextWordWrap), text)
        width = min(max_width, max(36, bounds.width() + 16))
        height = max(24, bounds.height() + 12)
        center_x = self.width() / 2
        head_y = self.height() / 2 - self._display_height - 8
        box = QRectF(center_x - width / 2, head_y - height, width, height)
        painter.setPen(QPen(QColor(255, 255, 255, 210), 1))
        painter.setBrush(QColor(20, 22, 30, 210))
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 22, 30, 210))
        painter.drawEllipse(QPointF(center_x, box.bottom() + 5), 3.0, 3.0)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(
            box.adjusted(8, 6, -8, -6),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
            text,
        )

    def _talk_key(self, key: int) -> None:
        talk = self._talk
        if talk is None:
            return
        choices = talk.choices()
        if choices:
            if key in (Qt.Key.Key_Up, Qt.Key.Key_W):
                talk.choice_index = (talk.choice_index - 1) % len(choices)
                self.update()
                return
            if key in (Qt.Key.Key_Down, Qt.Key.Key_S):
                talk.choice_index = (talk.choice_index + 1) % len(choices)
                self.update()
                return
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                index = key - Qt.Key.Key_1
                if 0 <= index < len(choices):
                    talk.choice_index = index
                    self._advance_talk()
                return
        if key in (Qt.Key.Key_Space, Qt.Key.Key_E, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._advance_talk()

    def _goto_talk_node(self, next_id: str) -> None:
        talk = self._talk
        if talk is None:
            return
        next_id = (next_id or "").strip()
        if not next_id or next_id not in talk.nodes:
            self._talk = None
        else:
            talk.node_id = next_id
            talk.choice_index = 0
        self.update()

    def _advance_talk(self) -> None:
        talk = self._talk
        if talk is None:
            return
        node = talk.current()
        if node is None:
            self._talk = None
            self.update()
            return
        if node.choices:
            index = max(0, min(talk.choice_index, len(node.choices) - 1))
            self._goto_talk_node(node.choices[index].next_id)
            return
        self._goto_talk_node(node.next_id)

    def _dialogue_actor(self) -> _NpcActor | None:
        cache = self._cache
        if cache is None:
            return None
        radius = NPC_TALK_RADIUS * cache.game_map.tile_size
        best: _NpcActor | None = None
        best_dist = radius
        for actor in self._actors:
            if not self._saved_dialogue(actor):
                continue
            dist = math.hypot(actor.x - self._position.x(), actor.y - self._position.y())
            if dist < best_dist:
                best = actor
                best_dist = dist
        return best

    def _interact(self) -> None:
        cache = self._cache
        if cache is None:
            return
        if self._talk is not None:
            self._advance_talk()
            return
        actor = self._dialogue_actor()
        if actor is None:
            actor = self._nearest_npc(NPC_TALK_RADIUS * cache.game_map.tile_size)
        if actor is None:
            return
        npc = cache.game_map.npc_defs[actor.def_index]
        lines = self._saved_dialogue(actor) or _default_talk_lines(npc)
        nodes, start_id = self._talk_graph(actor, lines)
        if not nodes or not start_id:
            return
        face = cache.npc_faces[actor.def_index] if actor.def_index < len(cache.npc_faces) else None
        hero_name = (self._world.protagonist if self._world is not None else "") or "주인공"
        hero_face = self._idle.get("S") or (next(iter(self._idle.values())) if self._idle else None)
        self._talk = _TalkState(
            def_index=actor.def_index,
            placement_uid=actor.placement_uid,
            name=npc.name or "NPC",
            nodes=nodes,
            node_id=start_id,
            face=face,
            hero_name=hero_name,
            hero_face=hero_face,
        )
        facing = facing_code(self._position.x() - actor.x, self._position.y() - actor.y, 4)
        if facing:
            actor.facing = facing
        actor.moving = False
        self.update()

    def _update_talk_hint(self) -> None:
        cache = self._cache
        if cache is None or self._talk is not None:
            self._talk_hint = ""
            return
        actor = self._dialogue_actor()
        if actor is not None and actor.def_index < len(cache.game_map.npc_defs):
            npc = cache.game_map.npc_defs[actor.def_index]
            self._talk_hint = f"[Space] {npc.name or 'NPC'}{_wa(npc.name or 'NPC')} 대화"
            return
        actor = self._nearest_npc(NPC_TALK_RADIUS * cache.game_map.tile_size)
        if actor is None or actor.def_index >= len(cache.game_map.npc_defs):
            self._talk_hint = ""
            return
        npc = cache.game_map.npc_defs[actor.def_index]
        self._talk_hint = f"[E] {npc.name or 'NPC'}{_wa(npc.name or 'NPC')} 대화"

    def _toggle_action(self, action_id: str) -> None:
        if action_id not in self._action_frames:
            return
        if self._emote == action_id:
            self._emote = None
            self._emote_time = 0.0
        else:
            self._emote = action_id
            self._emote_time = 0.0
            self._facing = "S"
        self.update()

    def jump(self) -> None:
        if self._jump_time is not None or self._combat_time is not None or not self._idle:
            return
        self._jump_time = 0.0
        self._emote = None
        self.update()

    def _play_attack(self, kind: str) -> None:
        clips = self._attack if kind == "attack" else self._special if kind == "special" else {}
        if self._combat_time is not None or self._jump_time is not None:
            return
        if self._combat_clip_facing(clips) is None:
            return
        self._combat_kind = kind
        self._combat_time = 0.0
        self._emote = None
        self._running = False
        self._held.clear()
        self._moving = False
        self.update()

    def _current_sprite(self) -> tuple[QPixmap | None, int]:
        combat_code = self._combat_clip_facing(self._combat_clips())
        if self._combat_time is not None and combat_code is not None:
            phase = self._combat_phase()
            return self._combat_clips()[combat_code][phase], phase
        if self._jump_time is not None and self._facing in self._jump:
            frames = self._jump[self._facing]
            if frames:
                phase = min(self._jump_phase(), len(frames) - 1)
                return frames[phase], phase
        if self._emote and self._emote in self._action_frames and not self._moving:
            frames = self._action_frames[self._emote]
            phase = int(self._emote_time * 8) % len(frames)
            return frames[phase], phase
        if self._moving and self._running and self._facing in self._run:
            frames = self._run[self._facing]
            cycle = max(36.0, self._display_height * RUN_CYCLE_RATIO)
            phase = int(self._travel / cycle * len(frames)) % len(frames)
            return frames[phase], phase
        if self._moving and self._facing in self._walk:
            frames = self._walk[self._facing]
            cycle = max(24.0, self._display_height * CYCLE_LENGTH_RATIO)
            phase = int(self._travel / cycle * len(frames)) % len(frames)
            return frames[phase], phase
        return self._idle.get(self._facing), 0

    def _combat_clips(self) -> dict[str, list[QPixmap]]:
        if self._combat_kind == "attack":
            return self._attack
        if self._combat_kind == "special":
            return self._special
        return {}

    def _combat_clip_facing(self, clips: dict[str, list[QPixmap]]) -> str | None:
        if self._facing in clips:
            return self._facing
        mapped = combat_facing(self._facing)
        return mapped if mapped in clips else None

    def _combat_phase(self) -> int:
        code = self._combat_clip_facing(self._combat_clips())
        frames = self._combat_clips().get(code or "") or []
        if not frames or self._combat_time is None:
            return 0
        return int(min(0.999, self._combat_time / ATTACK_SECONDS) * len(frames))

    def _jump_phase(self) -> int:
        if self._jump_time is None:
            return 0
        elapsed = self._jump_time
        if elapsed < JUMP_CROUCH:
            return 0
        if elapsed >= JUMP_SECONDS - JUMP_LANDING:
            return 3
        airborne = (elapsed - JUMP_CROUCH) / (JUMP_SECONDS - JUMP_CROUCH - JUMP_LANDING)
        return 1 if airborne < 0.4 else 2

    def _jump_lift(self) -> float:
        if self._jump_time is None:
            return 0.0
        air = JUMP_SECONDS - JUMP_CROUCH - JUMP_LANDING
        progress = (self._jump_time - JUMP_CROUCH) / air
        if progress <= 0 or progress >= 1:
            return 0.0
        return JUMP_HEIGHT_RATIO * 4 * progress * (1 - progress)

    def _stride_lift(self, phase: int) -> float:
        if self._combat_time is not None or self._jump_time is not None or not (self._moving and self._running):
            return 0.0
        lifts = self._run_lift.get(self._facing)
        if not lifts or self._facing not in self._run:
            return 0.0
        return lifts[phase % len(lifts)]


class GameWindow(QMainWindow):
    def __init__(self, world: WorldData, *, world_name: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"게임 테스트 · {world.name or world_name}")
        self.resize(960, 640)
        self._world = world
        self._world_name = world_name
        self._canvas = GameCanvas(self)
        self.setCentralWidget(self._canvas)
        self._player = None
        self._audio = None
        self._current_music = ""
        if QMediaPlayer is not None and QAudioOutput is not None:
            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._player.setAudioOutput(self._audio)
            self._audio.setVolume(0.55)
        try:
            if not world.protagonist.strip():
                raise ValueError("주인공 캐릭터를 지정하세요.")
            self._canvas.set_on_map_changed(self._on_map_changed)
            self._canvas.set_protagonist(world.protagonist.strip())
            self._canvas.set_world(world, world_name=world_name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "게임 테스트", str(exc))
            QTimer.singleShot(0, self.close)
            return
        self._canvas.setFocus()

    def _on_map_changed(self, map_name: str) -> None:
        relative = self._world.music_for(map_name)
        if relative == self._current_music:
            return
        self._current_music = relative
        if self._player is None:
            return
        try:
            if not relative:
                self._player.stop()
                return
            path = resolve_music_path(self._world_name, relative)
            if path is None:
                self._player.stop()
                return
            self._player.setSource(QUrl.fromLocalFile(str(path)))
            loops = getattr(QMediaPlayer, "Loops", None)
            if loops is not None:
                self._player.setLoops(loops.Infinite)
            self._player.play()
        except Exception:
            # BGM failure must never take down the game test window.
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._player is not None:
            self._player.stop()
        self._canvas.shutdown()
        super().closeEvent(event)


class _MapLoadThread(QThread):
    loaded = pyqtSignal(int, str, object)
    failed = pyqtSignal(int, str)

    def __init__(self, token: int, map_name: str, parent=None) -> None:
        super().__init__(parent)
        self._token = token
        self.map_name = map_name

    def run(self) -> None:
        if self.isInterruptionRequested():
            return
        try:
            game_map = load_map(self.map_name)
        except (OSError, ValueError, MemoryError, RuntimeError):
            if not self.isInterruptionRequested():
                self.failed.emit(self._token, self.map_name)
            return
        if not self.isInterruptionRequested():
            self.loaded.emit(self._token, self.map_name, game_map)


def _prepare_map(game_map: GameMap) -> _MapCache:
    """Prepare sprites for one map. Ground chunks are baked later, when first seen."""
    size = game_map.tile_size
    tile_pixmaps = [[_to_pixmap(tile) for tile in terrain.tiles] for terrain in game_map.terrains]

    prop_frames: list[list[QPixmap]] = []
    for prop in game_map.props:
        pw, ph = prop.picture_size()
        target_w = max(1, int(round(pw * size)))
        target_h = max(1, int(round(ph * size)))
        scaled = [_scaled_pixmap(_to_pixmap(frame), target_w, target_h) for frame in prop.frames]
        prop_frames.append(scaled)

    prop_rects: list[tuple[float, float, float, float]] = []
    for placed in game_map.placements:
        prop = game_map.props[placed.prop_id - 1] if 0 < placed.prop_id <= len(game_map.props) else None
        if prop is None:
            prop_rects.append((0.0, 0.0, 0.0, 0.0))
        else:
            prop_rects.append(game_map.picture_rect(placed.x, placed.y, prop))

    npc_idle: list[dict[str, QPixmap]] = []
    npc_walk: list[dict[str, list[QPixmap]]] = []
    npc_sizes: list[list[tuple[float, float]]] = []
    npc_faces: list[QPixmap | None] = []
    npc_content: dict[int, QRectF | None] = {}
    for npc in game_map.npc_defs:
        idle_pix: dict[str, QPixmap] = {}
        sizes: list[tuple[float, float]] = []
        for code, image in npc.idle.items():
            pix = _to_pixmap(image)
            bounds = _pil_opaque_bounds(image)
            if bounds is not None:
                sizes.append((bounds.width(), bounds.height()))
                npc_content[int(pix.cacheKey())] = bounds
            idle_pix[code] = pix
        walk_pix: dict[str, list[QPixmap]] = {}
        for code, frames in npc.walk.items():
            built: list[QPixmap] = []
            for image in frames:
                pix = _to_pixmap(image)
                bounds = _pil_opaque_bounds(image)
                if bounds is not None:
                    sizes.append((bounds.width(), bounds.height()))
                    npc_content[int(pix.cacheKey())] = bounds
                built.append(pix)
            walk_pix[code] = built
        npc_idle.append(idle_pix)
        npc_walk.append(walk_pix)
        npc_sizes.append(sizes)
        face = npc.dialogue_face
        if face is None and "S" in npc.idle:
            face = make_dialogue_face(npc.idle["S"], "upper_body")
        npc_faces.append(_to_pixmap(face) if face is not None else None)

    return _MapCache(
        game_map=game_map,
        tile_pixmaps=tile_pixmaps,
        chunks={},
        prop_frames=prop_frames,
        prop_rects=prop_rects,
        npc_idle=npc_idle,
        npc_walk=npc_walk,
        npc_sizes=npc_sizes,
        npc_faces=npc_faces,
        npc_content=npc_content,
    )


def _chunk_pixmap(cache: _MapCache, cx: int, cy: int) -> QPixmap | None:
    cached = cache.chunks.get((cx, cy))
    if cached is not None:
        return cached
    game_map = cache.game_map
    size = game_map.tile_size
    cols = min(CHUNK, game_map.width - cx * CHUNK)
    rows = min(CHUNK, game_map.height - cy * CHUNK)
    if cols <= 0 or rows <= 0:
        return None
    image = QImage(cols * size, rows * size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    for row in range(rows):
        for col in range(cols):
            mx = cx * CHUNK + col
            my = cy * CHUNK + row
            for terrain_index, tile in game_map.cell_layers(mx, my):
                if terrain_index < 0 or terrain_index >= len(cache.tile_pixmaps):
                    continue
                frames = cache.tile_pixmaps[terrain_index]
                if not 0 <= tile < len(frames):
                    continue
                painter.drawPixmap(col * size, row * size, size, size, frames[tile])
    painter.end()
    pixmap = QPixmap.fromImage(image)
    cache.chunks[(cx, cy)] = pixmap
    return pixmap


def render_map_overview(game_map: GameMap, *, max_side: int = 480) -> QPixmap:
    """Small top-down preview for the world editor (not used in the game loop)."""
    size = max(4, min(24, max_side // max(game_map.width, game_map.height)))
    width = game_map.width * size
    height = game_map.height * size
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#1b1b1e"))
    tile_pixmaps = [
        [tile.resize((size, size), Image.Resampling.BILINEAR) for tile in terrain.tiles]
        for terrain in game_map.terrains
    ]
    painter = QPainter(image)
    for y in range(game_map.height):
        for x in range(game_map.width):
            for terrain_index, tile in game_map.cell_layers(x, y):
                if terrain_index < 0 or terrain_index >= len(tile_pixmaps):
                    continue
                frames = tile_pixmaps[terrain_index]
                if not 0 <= tile < len(frames):
                    continue
                painter.drawPixmap(x * size, y * size, _to_pixmap(frames[tile]))
            if game_map.collision[y * game_map.width + x] == 1 and not game_map.cell_layers(x, y):
                painter.fillRect(x * size, y * size, size, size, QColor(40, 40, 48))
    # Structures (front-most last) so the overview matches the map layout.
    for placed in sorted(game_map.placements, key=lambda item: (item.y, item.x)):
        prop_index = placed.prop_id - 1
        if prop_index < 0 or prop_index >= len(game_map.props):
            continue
        prop = game_map.props[prop_index]
        if not prop.frames:
            continue
        left, top, picture_w, picture_h = game_map.picture_rect(placed.x, placed.y, prop)
        draw_w = max(1, int(round(picture_w * size)))
        draw_h = max(1, int(round(picture_h * size)))
        frame = prop.frames[0].convert("RGBA").resize((draw_w, draw_h), Image.Resampling.BILINEAR)
        painter.drawPixmap(int(round(left * size)), int(round(top * size)), _to_pixmap(frame))
    for placed in game_map.npc_placements:
        painter.fillRect(
            placed.x * size + 1,
            placed.y * size + 1,
            max(2, size - 2),
            max(2, size - 2),
            QColor("#6ec6ff"),
        )
    painter.end()
    return QPixmap.fromImage(image)


def _player_pixmaps(idle, motions, actions):
    matched_idle, matched_motions, matched_actions, cell, body_height = match_motions(idle, motions, actions)
    if not matched_idle and not matched_motions and not matched_actions:
        return {}, {}, {}, (1, 1), 1, {}
    run_lift = {
        code: run_lifts(frames, body_height)
        for code, frames in (matched_motions.get("run") or {}).items()
    }
    idle_pix = {code: _to_pixmap(image) for code, image in matched_idle.items()}
    moving = {
        kind: {code: [_to_pixmap(frame) for frame in frames] for code, frames in clips.items()}
        for kind, clips in matched_motions.items()
    }
    action_pix = {action: [_to_pixmap(frame) for frame in frames] for action, frames in matched_actions.items()}
    return idle_pix, moving, action_pix, cell, body_height, run_lift


def _default_talk_lines(npc: MapNpcDef) -> list[str]:
    name = npc.name or "NPC"
    behavior = (npc.behavior or BEHAVIOR_WANDER).strip() or BEHAVIOR_WANDER
    if behavior == BEHAVIOR_APPROACH:
        return [f"{name}: 어서 와요!", "무슨 일이 있으면 말해 주세요.", "(대화를 마칩니다.)"]
    if behavior == BEHAVIOR_FLEE:
        return [f"{name}: 잠깐… 너무 가깝지 않아요?", "조금만 떨어져 주세요.", "(대화를 마칩니다.)"]
    if behavior == BEHAVIOR_IDLE:
        return [f"{name}: 여기서 자리를 지키고 있어요.", "(대화를 마칩니다.)"]
    return [f"{name}: 안녕하세요!", "주변을 둘러보는 중이에요.", "(대화를 마칩니다.)"]


def _wa(name: str) -> str:
    text = (name or "").strip()
    if not text:
        return "와"
    code = ord(text[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return "과" if (code - 0xAC00) % 28 else "와"
    return "와"


def _held_names(held: set[int]) -> set[str]:
    return {DIRECTION_KEYS[key] for key in held if key in DIRECTION_KEYS}


def _to_pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())


def _scaled_pixmap(pixmap: QPixmap, width: int, height: int) -> QPixmap:
    if pixmap.width() == width and pixmap.height() == height:
        return pixmap
    return pixmap.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _pil_opaque_bounds(image: Image.Image, *, alpha: int = 16) -> QRectF | None:
    alpha_channel = image.convert("RGBA").getchannel("A")
    box = alpha_channel.point(lambda value: 255 if value >= alpha else 0).getbbox()
    if box is None:
        return None
    left, top, right, bottom = box
    return QRectF(left, top, right - left, bottom - top)


def _pixmap_opaque_bounds(pixmap: QPixmap, *, alpha: int = 16) -> QRectF | None:
    """Fallback when only a QPixmap is available (draw-time). Prefer PIL at bake time."""
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    if width <= 0 or height <= 0:
        return None
    ptr = image.bits()
    ptr.setsize(image.sizeInBytes())
    buffer = bytes(ptr)
    stride = image.bytesPerLine()
    left, top, right, bottom = width, height, -1, -1
    for y in range(height):
        row = y * stride
        for x in range(width):
            if buffer[row + x * 4 + 3] >= alpha:
                if x < left:
                    left = x
                if y < top:
                    top = y
                if x > right:
                    right = x
                if y > bottom:
                    bottom = y
                break
        for x in range(width - 1, left - 1, -1):
            if buffer[row + x * 4 + 3] >= alpha:
                if x > right:
                    right = x
                if y < top:
                    top = y
                if y > bottom:
                    bottom = y
                break
    if right < left or bottom < top:
        return None
    return QRectF(left, top, right - left + 1, bottom - top + 1)
