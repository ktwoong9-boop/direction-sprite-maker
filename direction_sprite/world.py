"""World links between saved maps: transfers, music, protagonist, dialogue."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


_OPPOSITE_FACING = {
    "N": "S",
    "S": "N",
    "E": "W",
    "W": "E",
    "NE": "SW",
    "SW": "NE",
    "NW": "SE",
    "SE": "NW",
}


def opposite_facing(facing: str) -> str:
    return _OPPOSITE_FACING.get(facing, "S")


@dataclass
class MapTransfer:
    """Step onto (from_x, from_y) on from_map to arrive on to_map."""

    from_map: str
    from_x: int
    from_y: int
    to_map: str
    to_x: int
    to_y: int
    facing: str = "S"

    def reversed(self) -> MapTransfer:
        return MapTransfer(
            from_map=self.to_map,
            from_x=self.to_x,
            from_y=self.to_y,
            to_map=self.from_map,
            to_x=self.from_x,
            to_y=self.from_y,
            facing=opposite_facing(self.facing),
        )


@dataclass
class NpcDialogue:
    """Lines for one placed NPC on a map (keyed by placement uid)."""

    map_name: str
    placement_uid: int
    lines: list[str] = field(default_factory=list)


@dataclass
class WorldData:
    name: str
    main_map: str = ""
    protagonist: str = ""
    map_music: dict[str, str] = field(default_factory=dict)  # map name -> relative path under world folder
    transfers: list[MapTransfer] = field(default_factory=list)
    dialogues: list[NpcDialogue] = field(default_factory=list)

    def maps_used(self) -> list[str]:
        names: set[str] = set()
        if self.main_map.strip():
            names.add(self.main_map.strip())
        for transfer in self.transfers:
            if transfer.from_map.strip():
                names.add(transfer.from_map.strip())
            if transfer.to_map.strip():
                names.add(transfer.to_map.strip())
        for dialogue in self.dialogues:
            if dialogue.map_name.strip():
                names.add(dialogue.map_name.strip())
        for map_name in self.map_music:
            if map_name.strip():
                names.add(map_name.strip())
        return sorted(names)

    def transfer_at(self, map_name: str, x: int, y: int) -> MapTransfer | None:
        for transfer in self.transfers:
            if (
                transfer.from_map == map_name
                and transfer.from_x == x
                and transfer.from_y == y
            ):
                return transfer
        return None

    def set_transfer(self, transfer: MapTransfer, *, mutual: bool = True) -> None:
        """Link a cell to another map. By default also links the return path."""
        self.remove_transfer(transfer.from_map, transfer.from_x, transfer.from_y)
        self.transfers.append(transfer)
        if mutual:
            back = transfer.reversed()
            self.remove_transfer(back.from_map, back.from_x, back.from_y)
            self.transfers.append(back)

    def remove_transfer(self, map_name: str, x: int, y: int, *, mutual: bool = True) -> None:
        existing = self.transfer_at(map_name, x, y)
        self.transfers = [
            item
            for item in self.transfers
            if not (item.from_map == map_name and item.from_x == x and item.from_y == y)
        ]
        if mutual and existing is not None:
            self.transfers = [
                item
                for item in self.transfers
                if not (
                    item.from_map == existing.to_map
                    and item.from_x == existing.to_x
                    and item.from_y == existing.to_y
                    and item.to_map == existing.from_map
                    and item.to_x == existing.from_x
                    and item.to_y == existing.from_y
                )
            ]

    def linked_maps(self, map_name: str) -> list[str]:
        names = {
            item.to_map
            for item in self.transfers
            if item.from_map == map_name and item.to_map.strip()
        }
        return sorted(names)

    def dialogue_for(self, map_name: str, placement_uid: int) -> list[str]:
        for item in self.dialogues:
            if item.map_name == map_name and item.placement_uid == placement_uid:
                return list(item.lines)
        return []

    def set_dialogue(self, map_name: str, placement_uid: int, lines: list[str]) -> None:
        cleaned = [line.strip() for line in lines if line.strip()]
        self.dialogues = [
            item
            for item in self.dialogues
            if not (item.map_name == map_name and item.placement_uid == placement_uid)
        ]
        if cleaned:
            self.dialogues.append(NpcDialogue(map_name, placement_uid, cleaned))

    def music_for(self, map_name: str) -> str:
        return str(self.map_music.get(map_name) or "").strip()

    def set_music(self, map_name: str, relative: str) -> None:
        key = map_name.strip()
        if not key:
            return
        path = relative.strip()
        if path:
            self.map_music[key] = path
        else:
            self.map_music.pop(key, None)

    def to_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "main_map": self.main_map,
            "protagonist": self.protagonist,
            "map_music": dict(self.map_music),
            "transfers": [
                {
                    "from_map": item.from_map,
                    "from_x": item.from_x,
                    "from_y": item.from_y,
                    "to_map": item.to_map,
                    "to_x": item.to_x,
                    "to_y": item.to_y,
                    "facing": item.facing,
                }
                for item in self.transfers
            ],
            "dialogues": [
                {
                    "map": item.map_name,
                    "uid": item.placement_uid,
                    "lines": list(item.lines),
                }
                for item in self.dialogues
            ],
        }

    @classmethod
    def from_json(cls, data: dict, *, folder: Path | None = None) -> WorldData:
        del folder
        transfers = [
            MapTransfer(
                from_map=str(item.get("from_map") or ""),
                from_x=int(item.get("from_x") or 0),
                from_y=int(item.get("from_y") or 0),
                to_map=str(item.get("to_map") or ""),
                to_x=int(item.get("to_x") or 0),
                to_y=int(item.get("to_y") or 0),
                facing=str(item.get("facing") or "S"),
            )
            for item in data.get("transfers") or []
            if isinstance(item, dict)
        ]
        dialogues = [
            NpcDialogue(
                map_name=str(item.get("map") or ""),
                placement_uid=int(item.get("uid") or 0),
                lines=[str(line) for line in item.get("lines") or [] if str(line).strip()],
            )
            for item in data.get("dialogues") or []
            if isinstance(item, dict)
        ]
        music_raw = data.get("map_music") or {}
        music = {
            str(key): str(value)
            for key, value in music_raw.items()
            if str(key).strip() and str(value).strip()
        }
        return cls(
            name=str(data.get("name") or ""),
            main_map=str(data.get("main_map") or ""),
            protagonist=str(data.get("protagonist") or ""),
            map_music=music,
            transfers=transfers,
            dialogues=dialogues,
        )
