"""Quick checks for world save/load, map bake, and tab wiring."""

from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from direction_sprite.config import AppConfig
from direction_sprite.library import list_characters
from direction_sprite.ui.dialogue_dialog import DialogueEditorDialog
from direction_sprite.ui.game_view import GameWindow, _chunk_pixmap, _prepare_map, render_map_overview
from direction_sprite.ui.main_window import MainWindow
from direction_sprite.world import (
    SPEAKER_HERO,
    SPEAKER_NPC,
    DialogueBeat,
    DialogueBranch,
    DialogueChoice,
    DialogueNode,
    MapTransfer,
    WorldData,
)
from direction_sprite.world_library import delete_world, list_worlds, load_world, save_world
from direction_sprite.worldmap import list_maps, load_map


def main() -> int:
    app = QApplication(sys.argv)
    maps = list_maps()
    heroes = list_characters()
    if not maps or not heroes:
        print("smoke_world: need at least one saved map and character")
        return 1

    game_map = load_map(maps[0])
    game_map.ensure_npc_uids()
    assert all(placed.uid > 0 for placed in game_map.npc_placements)
    overview = render_map_overview(game_map, max_side=160)
    assert overview.width() > 0 and overview.height() > 0
    cache = _prepare_map(game_map)
    assert _chunk_pixmap(cache, 0, 0) is not None
    assert cache.chunks

    world = WorldData(
        name="__smoke_world__",
        main_map=maps[0],
        protagonist=heroes[0],
        transfers=[
            MapTransfer(
                maps[0],
                0,
                0,
                maps[min(1, len(maps) - 1)],
                1,
                1,
                "S",
            )
        ],
    )
    if game_map.npc_placements:
        world.set_dialogue(maps[0], game_map.npc_placements[0].uid, ["smoke", "line"])
    save_world(world)
    loaded = load_world("__smoke_world__")
    assert loaded.main_map == maps[0]
    assert loaded.protagonist == heroes[0]
    legacy = WorldData.from_json(
        {
            "name": "legacy",
            "main_map": maps[0],
            "transfers": [
                {
                    "from_map": maps[0],
                    "from_x": 2,
                    "from_y": 3,
                    "to_map": maps[min(1, len(maps) - 1)],
                    "to_x": 4,
                    "to_y": 5,
                    "facing": "E",
                }
            ],
        }
    )
    assert legacy.transfer_at(maps[0], 2, 3) is not None
    assert legacy.transfer_at(maps[0], 2, 4) is None
    if len(maps) > 1 and game_map.width > 3 and game_map.height > 3:
        other = load_map(maps[1])
        if other.width > 4 and other.height > 4:
            region = MapTransfer(
                maps[0],
                1,
                1,
                maps[1],
                2,
                2,
                "S",
                from_cells=[(1, 1), (2, 1)],
                to_cells=[(2, 2), (3, 2)],
            )
            world.set_transfer(region, mutual=True)
            save_world(world)
            loaded = load_world("__smoke_world__")
            found = loaded.transfer_at(maps[0], 2, 1)
            assert found is not None
            assert found.arrival_for(2, 1) == (3, 2)
            back = loaded.transfer_at(maps[1], 3, 2)
            assert back is not None
            assert back.arrival_for(3, 2) == (2, 1)
            window = GameWindow(loaded, world_name="__smoke_world__")
            size = game_map.tile_size
            window._canvas._transfer_lock = False
            window._canvas._transfer_ready_at = 0.0
            window._canvas._position.setX((2 + 0.5) * size)
            window._canvas._position.setY((1 + 0.5) * size)
            window._canvas._check_transfer()
            window._canvas._apply_pending_transfer()
            assert window._canvas.current_map_name() == maps[1]
            arrived_x = int(window._canvas._position.x() // other.tile_size)
            arrived_y = int(window._canvas._position.y() // other.tile_size)
            assert (arrived_x, arrived_y) == (3, 2)
            window.close()
            loaded.remove_transfer(maps[0], 2, 1, mutual=True)
            assert loaded.transfer_at(maps[0], 1, 1) is None
            assert loaded.transfer_at(maps[1], 2, 2) is None
            world = loaded

    window = GameWindow(loaded, world_name="__smoke_world__")
    assert window._canvas.current_map_name() == maps[0]
    window._canvas.jump()
    assert window._canvas._jump_time == 0.0
    window._canvas._tick()
    sprite, _phase = window._canvas._current_sprite()
    assert sprite is not None
    window._canvas._jump_time = None
    if game_map.npc_placements:
        placed = game_map.npc_placements[0]
        size = game_map.tile_size
        window._canvas._position.setX((placed.x + 0.5) * size)
        window._canvas._position.setY((placed.y + 1.4) * size)
        assert window._canvas._dialogue_actor() is not None
        window._canvas._interact()
        assert window._canvas._talk is not None
        assert window._canvas._talk.line() == "smoke"
        window._canvas._interact()
        assert window._canvas._talk is not None
        assert window._canvas._talk.line() == "line"
        window._canvas._interact()
        assert window._canvas._talk is None
        world.set_dialogue_graph(
            maps[0],
            game_map.npc_placements[0].uid,
            "ask",
            [
                DialogueNode(
                    id="ask",
                    text="어디로 갈까?",
                    choices=[
                        DialogueChoice("왼쪽", "left"),
                        DialogueChoice("오른쪽", "right"),
                    ],
                ),
                DialogueNode(id="left", text="왼쪽이야.", next_id=""),
                DialogueNode(id="right", text="오른쪽이야.", next_id=""),
            ],
        )
        save_world(world)
        loaded = load_world("__smoke_world__")
        window.close()
        window = GameWindow(loaded, world_name="__smoke_world__")
        window._canvas._position.setX((placed.x + 0.5) * size)
        window._canvas._position.setY((placed.y + 1.4) * size)
        window._canvas._interact()
        assert window._canvas._talk is not None
        assert window._canvas._talk.line() == "어디로 갈까?"
        assert len(window._canvas._talk.choices()) == 2
        window._canvas._talk.choice_index = 1
        window._canvas._advance_talk()
        assert window._canvas._talk is not None
        assert window._canvas._talk.line() == "오른쪽이야."
        window._canvas._advance_talk()
        assert window._canvas._talk is None
        world.set_dialogue_script(
            maps[0],
            game_map.npc_placements[0].uid,
            [
                DialogueBeat(SPEAKER_NPC, "안녕"),
                DialogueBeat(SPEAKER_HERO, "응"),
                DialogueBeat(SPEAKER_NPC, "어디로 갈까?"),
                DialogueBeat(SPEAKER_HERO, "왼쪽", choice=True),
                DialogueBeat(SPEAKER_HERO, "오른쪽", choice=True),
                DialogueBeat(SPEAKER_NPC, "알겠어"),
            ],
        )
        save_world(world)
        loaded = load_world("__smoke_world__")
        window.close()
        window = GameWindow(loaded, world_name="__smoke_world__")
        window._canvas._position.setX((placed.x + 0.5) * size)
        window._canvas._position.setY((placed.y + 1.4) * size)
        window._canvas._interact()
        assert window._canvas._talk is not None
        assert window._canvas._talk.line() == "안녕"
        assert window._canvas._talk.speaker() == SPEAKER_NPC
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "응"
        assert window._canvas._talk.speaker() == SPEAKER_HERO
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "어디로 갈까?"
        assert [choice.text for choice in window._canvas._talk.choices()] == ["왼쪽", "오른쪽"]
        window._canvas._talk = None
        world.set_dialogue_script(
            maps[0],
            game_map.npc_placements[0].uid,
            [
                DialogueBeat(
                    SPEAKER_NPC,
                    "어디로 갈까?",
                    branches=[
                        DialogueBranch("왼쪽", [DialogueBeat(SPEAKER_NPC, "왼쪽 길로 가자.")]),
                        DialogueBranch("오른쪽", [DialogueBeat(SPEAKER_NPC, "오른쪽 길로 가자.")]),
                    ],
                )
            ],
        )
        save_world(world)
        loaded = load_world("__smoke_world__")
        window.close()
        window = GameWindow(loaded, world_name="__smoke_world__")
        window._canvas._position.setX((placed.x + 0.5) * size)
        window._canvas._position.setY((placed.y + 1.4) * size)
        window._canvas._interact()
        assert [choice.text for choice in window._canvas._talk.choices()] == ["왼쪽", "오른쪽"]
        window._canvas._talk.choice_index = 0
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "왼쪽 길로 가자."
        window._canvas._talk = None
        window._canvas._interact()
        window._canvas._talk.choice_index = 1
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "오른쪽 길로 가자."
        window._canvas._advance_talk()
        assert window._canvas._talk is None
        world.set_dialogue_script(
            maps[0],
            game_map.npc_placements[0].uid,
            [
                DialogueBeat(
                    SPEAKER_HERO,
                    "",
                    choice=True,
                    branches=[
                        DialogueBranch("왼쪽", [DialogueBeat(SPEAKER_NPC, "왼쪽 길로 가자.")]),
                        DialogueBranch("오른쪽", [DialogueBeat(SPEAKER_NPC, "오른쪽 길로 가자.")]),
                    ],
                ),
                DialogueBeat(SPEAKER_NPC, "같이 가자."),
            ],
        )
        save_world(world)
        loaded = load_world("__smoke_world__")
        window.close()
        window = GameWindow(loaded, world_name="__smoke_world__")
        window._canvas._position.setX((placed.x + 0.5) * size)
        window._canvas._position.setY((placed.y + 1.4) * size)
        window._canvas._interact()
        window._canvas._talk.choice_index = 0
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "왼쪽 길로 가자."
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "같이 가자."
        window._canvas._talk = None
        window._canvas._interact()
        window._canvas._talk.choice_index = 1
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "오른쪽 길로 가자."
        window._canvas._advance_talk()
        assert window._canvas._talk.line() == "같이 가자."
    window.close()

    main_window = MainWindow(AppConfig())
    tabs = [main_window.tabs.tabText(index) for index in range(main_window.tabs.count())]
    assert tabs == ["시트", "NPC", "타일셋", "구조물", "맵", "월드맵", "필드"], tabs
    assert hasattr(main_window.world_panel, "open_dialogue_button")
    dialog = DialogueEditorDialog(
        "스모크",
        [
            DialogueBeat(
                SPEAKER_HERO,
                "",
                choice=True,
                branches=[
                    DialogueBranch("왼쪽", [DialogueBeat(SPEAKER_NPC, "왼쪽")]),
                    DialogueBranch("오른쪽", [DialogueBeat(SPEAKER_NPC, "오른쪽")]),
                ],
            )
        ],
    )
    dialog.show()
    app.processEvents()
    assert dialog.flow.scene().items()
    dialog.mark_clean()
    dialog.close()

    delete_world("__smoke_world__")
    assert "__smoke_world__" not in list_worlds()
    print("smoke_world: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
