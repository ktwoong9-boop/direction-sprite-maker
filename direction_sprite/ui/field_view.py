"""Scroll the field under a character and play the walk cycle from the feet."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from PIL import Image
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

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
from direction_sprite.weather import DARK_RADIUS_TILES, paint_weather
from direction_sprite.worldmap import GameMap, MapNpcDef

DISPLAY_HEIGHT = 128
# One full walk cycle covers about half a sprite height, so the feet stay near the ground speed.
CYCLE_LENGTH_RATIO = 0.55
# Six run frames need a slightly longer cycle so each pose is readable.
RUN_CYCLE_RATIO = 1.2
RUN_SPEED = 1.8
DOUBLE_TAP_SECONDS = 0.3
JUMP_SECONDS = 0.62
JUMP_CROUCH = 0.08
JUMP_LANDING = 0.08
JUMP_HEIGHT_RATIO = 0.45
ATTACK_SECONDS = 0.72
NPC_BASE_SPEED = 72.0
NPC_APPROACH_STOP = 1.15
NPC_FLEE_RADIUS = 4.5
NPC_TALK_RADIUS = 1.6
NPC_CYCLE_RATIO = 0.55
# Body radii as a fraction of tile size so the player and NPCs do not stack.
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
class _FieldNpc:
    def_index: int
    x: float
    y: float
    facing: str
    travel: float = 0.0
    moving: bool = False
    wander_vx: float = 0.0
    wander_vy: float = 0.0
    retarget_in: float = 0.0


@dataclass
class _TalkState:
    def_index: int
    name: str
    lines: list[str]
    line_index: int = 0
    face: QPixmap | None = None


class FieldView(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 360)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._idle: dict[str, QPixmap] = {}
        self._walk: dict[str, list[QPixmap]] = {}
        self._run: dict[str, list[QPixmap]] = {}
        self._run_lift: dict[str, list[float]] = {}
        self._jump: dict[str, list[QPixmap]] = {}
        self._attack: dict[str, list[QPixmap]] = {}
        self._special: dict[str, list[QPixmap]] = {}
        self._running = False
        self._released_at: dict[str, float] = {}
        self._jump_time: float | None = None
        self._combat_kind: str | None = None
        self._combat_time: float | None = None
        self._action_frames: dict[str, list[QPixmap]] = {}
        self._action_labels: dict[str, str] = {}
        self._labels: dict[str, str] = {}
        self._count = 8
        self._cell = (1, 1)
        self._body_height = 1
        self._map: GameMap | None = None
        self._map_pixmaps: list[list[QPixmap]] = []
        self._prop_pixmaps: list[list[QPixmap]] = []
        self._npc_idle_pixmaps: list[dict[str, QPixmap]] = []
        self._npc_walk_pixmaps: list[dict[str, list[QPixmap]]] = []
        self._npc_content_bounds: dict[int, QRectF | None] = {}
        self._npc_content_sizes: list[list[tuple[float, float]]] = []
        self._npc_face_pixmaps: list[QPixmap | None] = []
        self._npc_actors: list[_FieldNpc] = []
        self._talk: _TalkState | None = None
        self._talk_hint = ""
        self._prop_time = 0.0
        self._display_height = float(DISPLAY_HEIGHT)
        self._held: set[str] = set()
        self._position = QPointF(0, 0)
        self._travel = 0.0
        self._facing = "S"
        self._emote: str | None = None
        self._emote_time = 0.0
        self._moving = False
        self._speed = 110.0
        self._last = time.perf_counter()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_speed(self, speed: int) -> None:
        self._speed = float(speed)

    def set_clips(
        self,
        idle: dict[str, Image.Image],
        walk: dict[str, list[Image.Image]],
        labels: dict[str, str],
        count: int,
        actions: dict[str, list[Image.Image]] | None = None,
        action_labels: dict[str, str] | None = None,
        motions: dict[str, dict[str, list[Image.Image]]] | None = None,
    ) -> None:
        self._labels = labels
        self._action_labels = action_labels or {}
        self._count = count
        self._emote = None
        self._emote_time = 0.0
        self._jump_time = None
        self._combat_kind = None
        self._combat_time = None
        clips = {"walk": walk, **{kind: frames for kind, frames in (motions or {}).items() if kind != "walk"}}
        self._idle, moving, self._action_frames, self._cell, self._body_height, self._run_lift = _pixmaps(
            idle, clips, actions or {}
        )
        self._walk = moving.get("walk", {})
        self._run = moving.get("run", {})
        self._jump = moving.get("jump", {})
        self._attack = moving.get("attack", {})
        self._special = moving.get("special", {})
        if self._facing not in self._idle and self._idle:
            self._facing = "S" if "S" in self._idle else next(iter(self._idle))
        self.update()

    def set_map(self, game_map: GameMap | None) -> None:
        self._map = game_map
        self._talk = None
        self._talk_hint = ""
        self._npc_actors = []
        if game_map is None:
            self._map_pixmaps = []
            self._prop_pixmaps = []
            self._npc_idle_pixmaps = []
            self._npc_walk_pixmaps = []
            self._npc_face_pixmaps = []
            self._npc_content_bounds = {}
            self._npc_content_sizes = []
            self._display_height = float(DISPLAY_HEIGHT)
        else:
            self._map_pixmaps = [[_to_pixmap(tile) for tile in terrain.tiles] for terrain in game_map.terrains]
            self._prop_pixmaps = [[_to_pixmap(frame) for frame in prop.frames] for prop in game_map.props]
            self._npc_idle_pixmaps = []
            self._npc_walk_pixmaps = []
            self._npc_face_pixmaps = []
            self._npc_content_bounds = {}
            self._npc_content_sizes = []
            for npc in game_map.npc_defs:
                idle: dict[str, QPixmap] = {}
                sizes: list[tuple[float, float]] = []
                for code, image in npc.idle.items():
                    pix = _to_pixmap(image)
                    idle[code] = pix
                    bounds = _pil_opaque_bounds(image)
                    self._npc_content_bounds[int(pix.cacheKey())] = bounds
                    if bounds is not None:
                        sizes.append((float(bounds.width()), float(bounds.height())))
                walk: dict[str, list[QPixmap]] = {}
                for code, frames in (npc.walk or {}).items():
                    if not frames:
                        continue
                    walk[code] = []
                    for frame in frames:
                        pix = _to_pixmap(frame)
                        walk[code].append(pix)
                        bounds = _pil_opaque_bounds(frame)
                        self._npc_content_bounds[int(pix.cacheKey())] = bounds
                        if bounds is not None:
                            sizes.append((float(bounds.width()), float(bounds.height())))
                face_image = npc.dialogue_face
                if face_image is None and npc.idle:
                    south = npc.idle.get("S") or next(iter(npc.idle.values()))
                    face_image = make_dialogue_face(south, "upper_body")
                face = _to_pixmap(face_image) if face_image is not None else None
                self._npc_idle_pixmaps.append(idle)
                self._npc_walk_pixmaps.append(walk)
                self._npc_face_pixmaps.append(face)
                self._npc_content_sizes.append(sizes)
            size = float(game_map.tile_size)
            for placed in game_map.npc_placements:
                self._npc_actors.append(
                    _FieldNpc(
                        def_index=placed.npc_id - 1,
                        x=(placed.x + 0.5) * size,
                        y=(placed.y + 0.5) * size,
                        facing=placed.facing or "S",
                        retarget_in=random.uniform(0.2, 1.2),
                    )
                )
            self._display_height = float(game_map.tile_size * 2)
            spawn_x, spawn_y = game_map.spawn_pixel()
            self._position = QPointF(spawn_x, spawn_y)
            self._separate_overlaps()
            self._travel = 0.0
            self._emote = None
        self.update()

    def interact(self) -> None:
        """E: open / advance / close nearby NPC talk."""
        if self._map is None:
            return
        if self._talk is not None:
            self._talk.line_index += 1
            if self._talk.line_index >= len(self._talk.lines):
                self._talk = None
            self.update()
            return
        actor = self._nearest_npc(NPC_TALK_RADIUS * self._map.tile_size)
        if actor is None:
            return
        npc = self._map.npc_defs[actor.def_index]
        face = self._npc_face_pixmaps[actor.def_index] if 0 <= actor.def_index < len(self._npc_face_pixmaps) else None
        self._talk = _TalkState(
            def_index=actor.def_index,
            name=npc.name or "NPC",
            lines=_talk_lines(npc),
            face=face,
        )
        # Face the player while talking.
        dx = self._position.x() - actor.x
        dy = self._position.y() - actor.y
        facing = facing_code(dx, dy, 4)
        if facing:
            actor.facing = facing
        actor.moving = False
        self.update()

    def talking(self) -> bool:
        return self._talk is not None

    def toggle_action(self, action_id: str) -> None:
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

    def available_actions(self) -> set[str]:
        return set(self._action_frames)

    def available_motions(self) -> set[str]:
        return {
            kind
            for kind, clips in (
                ("run", self._run),
                ("jump", self._jump),
                ("attack", self._attack),
                ("special", self._special),
            )
            if clips
        }

    def press_key(self, key: int) -> None:
        if self._combat_time is not None:
            return
        name = DIRECTION_KEYS.get(key)
        if name is not None:
            released = self._released_at.get(name)
            if released is not None and time.perf_counter() - released <= DOUBLE_TAP_SECONDS:
                self._running = True
        self._held.add(key)

    def release_key(self, key: int) -> None:
        self._held.discard(key)
        name = DIRECTION_KEYS.get(key)
        if name is not None:
            self._released_at[name] = time.perf_counter()
        if not _held_names(self._held):
            self._running = False

    def jump(self) -> None:
        if self._jump_time is not None or self._combat_time is not None or not self._idle:
            return
        self._jump_time = 0.0
        self._emote = None
        self.update()

    def play_attack(self, kind: str) -> None:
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

    def showEvent(self, event) -> None:  # noqa: N802
        self._last = time.perf_counter()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._held.clear()
        self._moving = False
        self._running = False
        self._jump_time = None
        self._combat_kind = None
        self._combat_time = None
        self._emote = None
        self._talk = None
        self._talk_hint = ""
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.setFocus()
        super().mousePressEvent(event)

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        if self._talk is not None:
            self._prop_time += dt
            self._update_talk_hint()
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
        if moving:
            self._emote = None
            facing = facing_code(vx, vy, self._count)
            if facing:
                self._facing = facing
            speed = self._speed * (RUN_SPEED if self._running else 1.0)
            self._move(vx * speed * dt, vy * speed * dt)
            self._travel += speed * dt
        elif self._emote:
            self._emote_time += dt
        self._prop_time += dt
        self._tick_npcs(dt)
        self._update_talk_hint()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._cell[1] > 160)
        self._paint_world(painter)
        if self._map is not None:
            self._paint_sorted(painter)
            paint_weather(
                painter,
                self._map.effect,
                QRectF(self.rect()),
                self._prop_time,
                QPointF(self.width() / 2, self.height() / 2),
                float(self._map.tile_size) * DARK_RADIUS_TILES,
            )
        else:
            self._paint_character(painter)
        sprite, phase = self._current_sprite()
        if sprite is None and self._map is None:
            painter.setPen(QColor("#d4d4d4"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "시트를 만들면 여기서 걸어 볼 수 있습니다")
            painter.end()
            return
        label = self._labels.get(self._facing, self._facing)
        if self._combat_time is not None:
            code = self._combat_clip_facing(self._combat_clips())
            count = len(self._combat_clips().get(code or "") or ())
            name = "일반공격" if self._combat_kind == "attack" else "필살기"
            action = f"{name} {phase + 1}/{count}" if count else name
        elif self._jump_time is not None:
            count = len(self._jump.get(self._facing) or ())
            action = f"점프 {phase + 1}/{count}" if count else "점프"
        elif self._emote and self._emote in self._action_frames:
            count = len(self._action_frames[self._emote])
            action = f"{self._action_labels.get(self._emote, self._emote)} {phase + 1}/{count}"
            label = "정면"
        elif self._moving and self._running:
            count = len(self._run.get(self._facing) or ())
            action = f"달리기 {phase + 1}/{count}" if count else "달리기"
        elif self._moving and self._facing in self._walk:
            action = f"걷기 {phase + 1}/{len(self._walk[self._facing])}"
        elif self._moving:
            action = "이동"
        else:
            action = "정지"
        hint = self._talk_hint
        controls = "방향키·W/D 이동 · 두 번: 달리기 · Space 점프 · A 공격 · S 필살기 · 1~4 행동 · E 대화"
        if self._talk is not None:
            controls = "E: 다음 / 닫기"
        painter.setPen(QColor("#f2f2f2"))
        painter.drawText(
            12,
            self.height() - 16,
            f"{label} · {action}   {controls}" + (f"   {hint}" if hint else ""),
        )
        if self._talk is not None:
            self._paint_talk(painter)
        painter.end()

    def _paint_character(self, painter: QPainter) -> None:
        sprite, phase = self._current_sprite()
        center = QPointF(self.width() / 2, self.height() / 2)
        if sprite is None:
            if self._map is not None:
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
        body_span = self._body_height * scale
        shadow = 1.0 - 0.45 * lift / JUMP_HEIGHT_RATIO - stride
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, int(80 * shadow)))
        painter.drawEllipse(
            QPointF(center.x(), center.y()),
            body_span * 0.22 * shadow,
            max(2.0, body_span * 0.045 * shadow),
        )
        painter.drawPixmap(
            QRectF(left, top, draw_w, draw_h),
            sprite,
            QRectF(0, 0, sprite.width(), sprite.height()),
        )

    def _paint_sorted(self, painter: QPainter) -> None:
        game_map = self._map
        if game_map is None:
            return
        size = game_map.tile_size
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        actors: list[tuple[float, int, object]] = [(self._position.y(), 2, None)]
        for placed in game_map.placements:
            actors.append(((placed.y + 1) * size, 0, placed))
        for actor in self._npc_actors:
            actors.append((actor.y, 1, actor))
        actors.sort(key=lambda item: (item[0], item[1]))
        for _feet, kind, placed in actors:
            if kind == 2 or placed is None:
                self._paint_character(painter)
                continue
            if kind == 1:
                self._paint_npc(painter, game_map, placed, origin_x, origin_y, size)
                continue
            prop_index = placed.prop_id - 1
            if prop_index < 0 or prop_index >= len(game_map.props):
                continue
            prop = game_map.props[prop_index]
            frames = self._prop_pixmaps[prop_index] if prop_index < len(self._prop_pixmaps) else []
            if not frames:
                continue
            frame = frames[int(self._prop_time * prop.fps) % len(frames)]
            left, top, width, height = game_map.picture_rect(placed.x, placed.y, prop)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, frame.width() > width * size)
            painter.drawPixmap(
                QRectF(
                    origin_x + left * size,
                    origin_y + top * size,
                    width * size,
                    height * size,
                ),
                frame,
                QRectF(0, 0, frame.width(), frame.height()),
            )
            painter.restore()

    def _paint_npc(
        self,
        painter: QPainter,
        game_map: GameMap,
        actor: _FieldNpc,
        origin_x: float,
        origin_y: float,
        size: int,
    ) -> None:
        if actor.def_index < 0 or actor.def_index >= len(game_map.npc_defs):
            return
        npc = game_map.npc_defs[actor.def_index]
        sprite = self._npc_sprite(actor)
        if sprite is None:
            return
        draw_w = max(1.0, float(npc.picture_width) * size)
        draw_h = max(1.0, float(npc.picture_height) * size)
        feet_x = origin_x + actor.x
        feet_y = origin_y + actor.y
        # One uniform scale for every facing/phase: no clip, no size jump, no squash.
        content = self._npc_sprite_content(sprite)
        sizes = (
            self._npc_content_sizes[actor.def_index]
            if 0 <= actor.def_index < len(self._npc_content_sizes)
            else []
        )
        shared = npc_shared_scale(draw_w, draw_h, sizes) if sizes else None
        if content is None or content.width() <= 0 or content.height() <= 0:
            left, top, out_w, out_h = npc_content_dest(
                feet_x, feet_y, draw_w, draw_h, draw_w, draw_h, scale=shared
            )
            painter.drawPixmap(
                QRectF(left, top, out_w, out_h),
                sprite,
                QRectF(0, 0, sprite.width(), sprite.height()),
            )
            return
        left, top, out_w, out_h = npc_content_dest(
            feet_x,
            feet_y,
            draw_w,
            draw_h,
            float(content.width()),
            float(content.height()),
            scale=shared,
        )
        painter.drawPixmap(
            QRectF(left, top, out_w, out_h),
            sprite,
            QRectF(content),
        )

    def _jump_phase(self) -> int:
        """Crouch, take-off, top, landing. The middle two share the time in the air."""
        elapsed = self._jump_time or 0.0
        if elapsed < JUMP_CROUCH:
            return 0
        if elapsed >= JUMP_SECONDS - JUMP_LANDING:
            return 3
        airborne = (elapsed - JUMP_CROUCH) / (JUMP_SECONDS - JUMP_CROUCH - JUMP_LANDING)
        return 1 if airborne < 0.4 else 2

    def _jump_lift(self) -> float:
        """Height above the ground as a fraction of the character height."""
        if self._jump_time is None:
            return 0.0
        air = JUMP_SECONDS - JUMP_CROUCH - JUMP_LANDING
        progress = (self._jump_time - JUMP_CROUCH) / air
        if progress <= 0 or progress >= 1:
            return 0.0
        return JUMP_HEIGHT_RATIO * 4 * progress * (1 - progress)

    def _stride_lift(self, phase: int) -> float:
        """Run frames are drawn feet-down, so the airborne ones have to be put back in the air."""
        if self._combat_time is not None or self._jump_time is not None or not (self._moving and self._running):
            return 0.0
        lifts = self._run_lift.get(self._facing)
        if not lifts or self._facing not in self._run:
            return 0.0
        return lifts[phase % len(lifts)]

    def _combat_clips(self) -> dict[str, list[QPixmap]]:
        if self._combat_kind == "attack":
            return self._attack
        if self._combat_kind == "special":
            return self._special
        return {}

    def _combat_clip_facing(self, clips: dict[str, list[QPixmap]]) -> str | None:
        """Prefer the exact facing; otherwise use the cardinal attack clip."""
        if self._facing in clips:
            return self._facing
        mapped = combat_facing(self._facing)
        if mapped in clips:
            return mapped
        return None

    def _combat_phase(self) -> int:
        code = self._combat_clip_facing(self._combat_clips())
        frames = self._combat_clips().get(code or "") or []
        if not frames or self._combat_time is None:
            return 0
        progress = min(0.999, self._combat_time / ATTACK_SECONDS)
        return int(progress * len(frames))

    def _current_sprite(self) -> tuple[QPixmap | None, int]:
        combat_code = self._combat_clip_facing(self._combat_clips())
        if self._combat_time is not None and combat_code is not None:
            phase = self._combat_phase()
            return self._combat_clips()[combat_code][phase], phase
        if self._jump_time is not None and self._facing in self._jump:
            phase = self._jump_phase()
            return self._jump[self._facing][phase], phase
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
        idle = self._idle.get(self._facing)
        return idle, 0

    def _move(self, dx: float, dy: float) -> None:
        if self._map is None:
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
        game_map = self._map
        if game_map is None or not self._npc_actors:
            return
        player = self._position
        for actor in self._npc_actors:
            if actor.def_index < 0 or actor.def_index >= len(game_map.npc_defs):
                continue
            npc = game_map.npc_defs[actor.def_index]
            vx, vy = self._npc_desired_velocity(
                actor, npc, player.x(), player.y(), game_map.tile_size, dt=dt
            )
            if vx == 0 and vy == 0:
                actor.moving = False
                continue
            speed = NPC_BASE_SPEED * max(0.25, float(npc.speed or 1.0))
            step_x = vx * speed * dt
            step_y = vy * speed * dt
            moved = self._try_npc_move(actor, step_x, step_y)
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
        actor: _FieldNpc,
        npc: MapNpcDef,
        player_x: float,
        player_y: float,
        tile: int,
        *,
        dt: float = 0.016,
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
        # wander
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

    def _try_npc_move(self, actor: _FieldNpc, dx: float, dy: float) -> bool:
        game_map = self._map
        if game_map is None:
            return False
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
        game_map = self._map
        if game_map is None or not game_map.can_stand(x, y):
            return False
        return not self._hits_npc(x, y, self._player_radius())

    def _can_npc_occupy(self, actor: _FieldNpc, x: float, y: float) -> bool:
        game_map = self._map
        if game_map is None or not game_map.can_stand(x, y):
            return False
        radius = self._npc_radius()
        # Keep clear of the player.
        if math.hypot(x - self._position.x(), y - self._position.y()) < radius + self._player_radius():
            return False
        # Keep clear of other NPCs.
        for other in self._npc_actors:
            if other is actor:
                continue
            if math.hypot(x - other.x, y - other.y) < radius * 2:
                return False
        return True

    def _hits_npc(self, x: float, y: float, radius: float) -> bool:
        gap = radius + self._npc_radius()
        for actor in self._npc_actors:
            if math.hypot(x - actor.x, y - actor.y) < gap:
                return True
        return False

    def _player_radius(self) -> float:
        tile = self._map.tile_size if self._map is not None else 48
        return tile * PLAYER_RADIUS

    def _npc_radius(self) -> float:
        tile = self._map.tile_size if self._map is not None else 48
        return tile * NPC_RADIUS

    def _separate_overlaps(self) -> None:
        """Nudge spawn/NPC starts so bodies are not stacked on load."""
        game_map = self._map
        if game_map is None:
            return
        tile = float(game_map.tile_size)
        min_gap = self._player_radius() + self._npc_radius()
        for actor in self._npc_actors:
            dx = actor.x - self._position.x()
            dy = actor.y - self._position.y()
            dist = math.hypot(dx, dy)
            if dist >= min_gap or dist < 1e-6:
                if dist < 1e-6:
                    dx, dy, dist = tile, 0.0, tile
                else:
                    continue
            push = (min_gap - dist) / dist
            nx = actor.x + dx * push
            ny = actor.y + dy * push
            if self._can_npc_occupy(actor, nx, ny):
                actor.x, actor.y = nx, ny
            elif self._can_player_occupy(self._position.x() - dx * push, self._position.y() - dy * push):
                self._position.setX(self._position.x() - dx * push)
                self._position.setY(self._position.y() - dy * push)
        npc_gap = self._npc_radius() * 2
        for index, actor in enumerate(self._npc_actors):
            for other in self._npc_actors[:index]:
                dx = actor.x - other.x
                dy = actor.y - other.y
                dist = math.hypot(dx, dy)
                if dist >= npc_gap:
                    continue
                if dist < 1e-6:
                    dx, dy, dist = tile, 0.0, tile
                push = (npc_gap - dist) / (2 * dist)
                for target, sign in ((actor, 1.0), (other, -1.0)):
                    nx = target.x + dx * push * sign
                    ny = target.y + dy * push * sign
                    if self._can_npc_occupy(target, nx, ny):
                        target.x, target.y = nx, ny

    def _npc_sprite(self, actor: _FieldNpc) -> QPixmap | None:
        idle = self._npc_idle_pixmaps[actor.def_index] if actor.def_index < len(self._npc_idle_pixmaps) else {}
        walk = self._npc_walk_pixmaps[actor.def_index] if actor.def_index < len(self._npc_walk_pixmaps) else {}
        if actor.moving and actor.facing in walk and walk[actor.facing]:
            frames = walk[actor.facing]
            cycle = max(24.0, self._display_height * NPC_CYCLE_RATIO)
            phase = int(actor.travel / cycle * len(frames)) % len(frames)
            return frames[phase]
        return idle.get(actor.facing) or idle.get("S") or (next(iter(idle.values())) if idle else None)

    def _npc_sprite_content(self, sprite: QPixmap) -> QRectF | None:
        key = int(sprite.cacheKey())
        if key not in self._npc_content_bounds:
            self._npc_content_bounds[key] = _pixmap_opaque_bounds(sprite)
        return self._npc_content_bounds[key]

    def _nearest_npc(self, radius: float) -> _FieldNpc | None:
        best: _FieldNpc | None = None
        best_dist = radius
        px = self._position.x()
        py = self._position.y()
        for actor in self._npc_actors:
            dist = math.hypot(actor.x - px, actor.y - py)
            if dist <= best_dist:
                best = actor
                best_dist = dist
        return best

    def _update_talk_hint(self) -> None:
        if self._map is None or self._talk is not None:
            self._talk_hint = ""
            return
        actor = self._nearest_npc(NPC_TALK_RADIUS * self._map.tile_size)
        if actor is None or actor.def_index < 0 or actor.def_index >= len(self._map.npc_defs):
            self._talk_hint = ""
            return
        name = self._map.npc_defs[actor.def_index].name or "NPC"
        self._talk_hint = f"[E] {name}"

    def _paint_talk(self, painter: QPainter) -> None:
        talk = self._talk
        if talk is None:
            return
        margin = 16
        box_h = 132
        box = QRectF(margin, self.height() - box_h - 36, self.width() - margin * 2, box_h)
        painter.fillRect(box, QColor(20, 22, 28, 220))
        painter.setPen(QColor("#d8dee9"))
        painter.drawRect(box)
        text_left = box.left() + 14
        if talk.face is not None and not talk.face.isNull():
            face_size = 96.0
            face_rect = QRectF(box.left() + 12, box.top() + (box.height() - face_size) / 2, face_size, face_size)
            painter.fillRect(face_rect.adjusted(-4, -4, 4, 4), QColor(12, 14, 18, 180))
            painter.drawPixmap(
                face_rect,
                talk.face,
                QRectF(0, 0, talk.face.width(), talk.face.height()),
            )
            text_left = face_rect.right() + 16
        title = QFont(painter.font())
        title.setBold(True)
        title.setPointSize(max(11, title.pointSize() + 1))
        painter.setFont(title)
        painter.setPen(QColor("#eceff4"))
        painter.drawText(QRectF(text_left, box.top() + 14, box.right() - text_left - 12, 24), talk.name)
        body = QFont(painter.font())
        body.setBold(False)
        body.setPointSize(max(10, body.pointSize()))
        painter.setFont(body)
        line = talk.lines[talk.line_index] if talk.lines else ""
        painter.drawText(
            QRectF(text_left, box.top() + 44, box.right() - text_left - 12, box.height() - 56),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
            line,
        )

    def _paint_world(self, painter: QPainter) -> None:
        if self._map is None or not self._map_pixmaps:
            self._paint_tiles(painter)
            return
        painter.fillRect(self.rect(), QColor("#1b1b1e"))
        game_map = self._map
        size = game_map.tile_size
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        first_col = max(0, int((0 - origin_x) // size) - 1)
        first_row = max(0, int((0 - origin_y) // size) - 1)
        last_col = min(game_map.width - 1, int((self.width() - origin_x) // size) + 1)
        last_row = min(game_map.height - 1, int((self.height() - origin_y) // size) + 1)
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                for terrain_index, tile in game_map.cell_layers(col, row):
                    if terrain_index < 0 or terrain_index >= len(self._map_pixmaps):
                        continue
                    frames = self._map_pixmaps[terrain_index]
                    if not 0 <= tile < len(frames):
                        continue
                    pixmap = frames[tile]
                    painter.drawPixmap(
                        QRectF(origin_x + col * size, origin_y + row * size, size, size),
                        pixmap,
                        QRectF(0, 0, pixmap.width(), pixmap.height()),
                    )

    def _paint_tiles(self, painter: QPainter) -> None:
        tile = 48
        origin_x = self.width() / 2 - self._position.x()
        origin_y = self.height() / 2 - self._position.y()
        first_col = int((0 - origin_x) // tile) - 1
        first_row = int((0 - origin_y) // tile) - 1
        last_col = int((self.width() - origin_x) // tile) + 1
        last_row = int((self.height() - origin_y) // tile) + 1
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                color = QColor("#2d4a34") if (col + row) % 2 == 0 else QColor("#26412e")
                painter.fillRect(
                    int(origin_x + col * tile),
                    int(origin_y + row * tile),
                    tile,
                    tile,
                    color,
                )


def _held_names(held: set[int]) -> set[str]:
    return {DIRECTION_KEYS[key] for key in held if key in DIRECTION_KEYS}


def _talk_lines(npc: MapNpcDef) -> list[str]:
    name = npc.name or "NPC"
    behavior = (npc.behavior or BEHAVIOR_WANDER).strip() or BEHAVIOR_WANDER
    if behavior == BEHAVIOR_APPROACH:
        return [f"{name}: 어서 와요!", "무슨 일이 있으면 말해 주세요.", "(대화를 마칩니다.)"]
    if behavior == BEHAVIOR_FLEE:
        return [f"{name}: 잠깐… 너무 가깝지 않아요?", "조금만 떨어져 주세요.", "(대화를 마칩니다.)"]
    if behavior == BEHAVIOR_IDLE:
        return [f"{name}: 여기서 자리를 지키고 있어요.", "(대화를 마칩니다.)"]
    return [f"{name}: 안녕하세요!", "주변을 둘러보는 중이에요.", "(대화를 마칩니다.)"]


def _pixmaps(
    idle: dict[str, Image.Image],
    motions: dict[str, dict[str, list[Image.Image]]],
    actions: dict[str, list[Image.Image]],
) -> tuple[
    dict[str, QPixmap],
    dict[str, dict[str, list[QPixmap]]],
    dict[str, list[QPixmap]],
    tuple[int, int],
    int,
    dict[str, list[float]],
]:
    matched_idle, matched_motions, matched_actions, cell, body_height = match_motions(idle, motions, actions)
    if not matched_idle and not matched_motions and not matched_actions:
        return {}, {}, {}, (1, 1), 1, {}
    run_lift = {
        code: run_lifts(frames, body_height) for code, frames in (matched_motions.get("run") or {}).items()
    }
    idle_out = {code: _to_pixmap(image) for code, image in matched_idle.items()}
    motion_out = {
        kind: {code: [_to_pixmap(frame) for frame in frames] for code, frames in clips.items()}
        for kind, clips in matched_motions.items()
    }
    action_out = {
        action_id: [_to_pixmap(frame) for frame in frames]
        for action_id, frames in matched_actions.items()
    }
    return idle_out, motion_out, action_out, cell, body_height, run_lift


def _pil_opaque_bounds(image: Image.Image, *, alpha: int = 16) -> QRectF | None:
    """Tight rect of non-transparent pixels from a PIL image."""
    rgba = image.convert("RGBA")
    box = rgba.getchannel("A").point(lambda value: 255 if value >= alpha else 0).getbbox()
    if box is None:
        return None
    left, top, right, bottom = box
    return QRectF(left, top, right - left, bottom - top)


def _pixmap_opaque_bounds(pixmap: QPixmap, *, alpha: int = 16) -> QRectF | None:
    """Fallback tight rect when a pixmap was not registered from PIL."""
    if pixmap.isNull() or pixmap.width() <= 0 or pixmap.height() <= 0:
        return None
    qimage = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    width = qimage.width()
    height = qimage.height()
    min_x, min_y = width, height
    max_x, max_y = -1, -1
    for y in range(height):
        row_hit = False
        for x in range(width):
            if qimage.pixelColor(x, y).alpha() < alpha:
                continue
            row_hit = True
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
        if not row_hit:
            continue
        if y < min_y:
            min_y = y
        max_y = y
    if max_x < min_x or max_y < min_y:
        return None
    return QRectF(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)


def _to_pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())
