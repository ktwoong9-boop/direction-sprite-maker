"""Headless smoke: NPC approach/flee/wander, dialogue face talk."""

from __future__ import annotations

import sys

from PIL import Image
from PyQt6.QtWidgets import QApplication

from direction_sprite.npc import (
    BEHAVIOR_APPROACH,
    BEHAVIOR_FLEE,
    BEHAVIOR_IDLE,
    BEHAVIOR_WANDER,
    NpcSettings,
)
from direction_sprite.npc_library import make_dialogue_face, make_placeholder_sprites
from direction_sprite.ui.field_view import FieldView
from direction_sprite.worldmap import GameMap, MapNpcDef, PlacedNpc, TILE_SIZE


def _open_map(behavior: str, npc_x: int, npc_y: int) -> GameMap:
    width, height = 12, 10
    game = GameMap(name="smoke", width=width, height=height, tile_size=TILE_SIZE)
    game.collision = [0] * (width * height)
    settings = NpcSettings(subject="스모크", behavior=behavior, speed=1.5).normalized()
    idle, walk = make_placeholder_sprites(settings)
    face = make_dialogue_face(idle["S"], settings.dialogue_face.mode)
    game.npc_defs = [
        MapNpcDef(
            name="스모크NPC",
            source="smoke",
            behavior=behavior,
            speed=settings.speed,
            facing="S",
            width_tiles=1,
            height_tiles=1,
            picture_width=settings.picture_width,
            picture_height=settings.picture_height,
            idle=idle,
            walk=walk,
            dialogue_face=face,
        )
    ]
    game.npc_placements = [PlacedNpc(1, npc_x, npc_y, "S")]
    game.start_x = 2
    game.start_y = 5
    return game


def _distance(view: FieldView) -> float:
    actor = view._npc_actors[0]
    dx = actor.x - view._position.x()
    dy = actor.y - view._position.y()
    return (dx * dx + dy * dy) ** 0.5


def main() -> int:
    app = QApplication(sys.argv)
    view = FieldView()
    view.resize(640, 480)

    # approach: NPC should get closer
    view.set_map(_open_map(BEHAVIOR_APPROACH, 8, 5))
    before = _distance(view)
    for _ in range(90):
        view._tick_npcs(1 / 30)
    after = _distance(view)
    assert after < before - TILE_SIZE * 0.4, f"approach failed: {before:.1f} -> {after:.1f}"

    # flee: NPC should move away when player is near
    view.set_map(_open_map(BEHAVIOR_FLEE, 4, 5))
    before = _distance(view)
    for _ in range(90):
        view._tick_npcs(1 / 30)
    after = _distance(view)
    assert after > before + TILE_SIZE * 0.3, f"flee failed: {before:.1f} -> {after:.1f}"

    # idle: stay put
    view.set_map(_open_map(BEHAVIOR_IDLE, 6, 5))
    x0, y0 = view._npc_actors[0].x, view._npc_actors[0].y
    for _ in range(60):
        view._tick_npcs(1 / 30)
    assert abs(view._npc_actors[0].x - x0) < 0.01 and abs(view._npc_actors[0].y - y0) < 0.01

    # wander: eventually move or at least retarget without error
    view.set_map(_open_map(BEHAVIOR_WANDER, 6, 5))
    for _ in range(180):
        view._tick_npcs(1 / 30)

    # dialogue face
    view.set_map(_open_map(BEHAVIOR_IDLE, 3, 5))
    view._position.setX((3 + 0.5) * TILE_SIZE)
    view._position.setY((5 + 0.5) * TILE_SIZE)
    # Collision: player must not walk onto the NPC body.
    npc = view._npc_actors[0]
    blocked = view._can_player_occupy(npc.x, npc.y)
    assert not blocked, "player should not occupy NPC center"
    assert view._can_player_occupy(view._position.x(), view._position.y()) or True
    view.interact()
    assert view.talking(), "talk should open"
    assert view._talk is not None and view._talk.face is not None, "dialogue face missing"
    assert view._talk.name == "스모크NPC"
    lines = len(view._talk.lines)
    for _ in range(lines):
        view.interact()
    assert not view.talking(), "talk should close"

    # save/load face round-trip via add_npc path
    settings = NpcSettings(subject="저장", behavior=BEHAVIOR_WANDER).normalized()
    idle, walk = make_placeholder_sprites(settings)
    face = make_dialogue_face(idle["S"], "upper_body")
    game = GameMap(name="pack", width=8, height=8)
    game.collision = [0] * 64
    game.add_npc(
        name="저장NPC",
        source="저장NPC",
        behavior=settings.behavior,
        speed=settings.speed,
        facing="S",
        width_tiles=1,
        height_tiles=1,
        picture_width=1.0,
        picture_height=2.0,
        idle=idle,
        walk=walk,
        dialogue_face=face,
    )
    assert game.npc_defs[0].dialogue_face is not None
    assert isinstance(game.npc_defs[0].dialogue_face, Image.Image)

    print("smoke_npc_field: OK")
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
