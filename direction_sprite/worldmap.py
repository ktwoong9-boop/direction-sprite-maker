"""An RPG map: ground tiles, placed props, and collision."""

from __future__ import annotations

import json
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from direction_sprite.config import APP_DIR
from direction_sprite.structure import (
    BLOCK_ALL,
    BLOCK_BASE,
    BLOCK_NONE,
    mode_for_mask,
    resolve_blocked,
)
from direction_sprite.tileset import TILE_COUNT, repair_tiles, tile_index
from direction_sprite.weather import normalize_effect

MAPS_DIR = APP_DIR / "maps"
TILE_SIZE = 48
DEFAULT_WIDTH = 32
DEFAULT_HEIGHT = 24
_INVALID = set('\\/:*?"<>|')


@dataclass
class TerrainSet:
    name: str
    tiles: list[Image.Image]
    source: str = ""


@dataclass
class PropSet:
    name: str
    frames: list[Image.Image]
    width_tiles: int
    height_tiles: int
    fps: int
    block_mode: str
    source: str = ""
    blocked: list[bool] = field(default_factory=list)
    picture_width: float = 0.0
    picture_height: float = 0.0
    picture_offset_x: float = 0.0
    picture_offset_y: float = 0.0

    def mask(self) -> list[bool]:
        return resolve_blocked(self.width_tiles, self.height_tiles, self.block_mode, self.blocked)

    def picture_size(self) -> tuple[float, float]:
        """Drawn size in tiles. Older props without one fill their footprint."""
        if self.picture_width > 0 and self.picture_height > 0:
            return self.picture_width, self.picture_height
        return float(self.width_tiles), float(self.height_tiles)


@dataclass
class PlacedProp:
    prop_id: int
    x: int
    y: int


@dataclass
class MapNpcDef:
    """NPC catalog entry copied into a saved map."""

    name: str
    source: str
    behavior: str = "wander"
    speed: float = 1.0
    facing: str = "S"
    width_tiles: int = 1
    height_tiles: int = 1
    picture_width: float = 1.0
    picture_height: float = 2.0
    idle: dict = field(default_factory=dict)  # code -> Image
    walk: dict = field(default_factory=dict)  # code -> list[Image]
    dialogue_face: object | None = None  # Image.Image | None


@dataclass
class PlacedNpc:
    npc_id: int  # 1-based index into npc_defs
    x: int
    y: int
    facing: str = "S"
    uid: int = 0  # stable per-placement id for world dialogue binding


@dataclass
class GameMap:
    name: str
    width: int
    height: int
    tile_size: int = TILE_SIZE
    corners: list[int] = field(default_factory=list)
    collision: list[int] = field(default_factory=list)
    objects: list[int] = field(default_factory=list)
    start_x: int = 0
    start_y: int = 0
    terrains: list[TerrainSet] = field(default_factory=list)
    props: list[PropSet] = field(default_factory=list)
    placements: list[PlacedProp] = field(default_factory=list)
    npc_defs: list[MapNpcDef] = field(default_factory=list)
    npc_placements: list[PlacedNpc] = field(default_factory=list)
    next_npc_uid: int = 1
    effect: str = ""
    _stamps: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._fit_arrays()
        self.ensure_npc_uids()

    def add_terrain(
        self,
        tiles: list[Image.Image],
        name: str,
        *,
        source: str = "",
        reuse: bool = False,
        repair: bool = True,
    ) -> int:
        """Return the 1-based terrain id.

        A saved tileset that is already on the map is selected again.
        Pictures already used by painted cells stay as they are.
        Saved maps pass repair=False so loading does not rebuild every tile again.
        """
        if len(tiles) != TILE_COUNT:
            raise ValueError("바닥 타일 16장이 필요합니다.")
        label = name.strip() or f"지형 {len(self.terrains) + 1}"
        key = source.strip()
        if reuse and key:
            for index, terrain in enumerate(self.terrains):
                if terrain.source == key:
                    return index + 1
        copies = repair_tiles(tiles) if repair else [tile.copy() for tile in tiles]
        self.terrains.append(TerrainSet(label, copies, key))
        return len(self.terrains)

    def add_prop(
        self,
        frames: list[Image.Image],
        name: str,
        *,
        width_tiles: int,
        height_tiles: int,
        fps: int,
        block_mode: str,
        source: str = "",
        reuse: bool = False,
        blocked: list[bool] | None = None,
        picture_width: float = 0.0,
        picture_height: float = 0.0,
        picture_offset_x: float = 0.0,
        picture_offset_y: float = 0.0,
    ) -> int:
        """Return the 1-based prop id.

        A prop already on the map is selected again, and its pictures and drawn size
        are refreshed so placed copies follow the saved structure. Its footprint stays.
        """
        if not frames:
            raise ValueError("구조물 그림이 없습니다.")
        label = name.strip() or f"구조물 {len(self.props) + 1}"
        key = source.strip()
        if reuse and key:
            for index, prop in enumerate(self.props):
                if prop.source == key:
                    prop.frames = [frame.copy() for frame in frames]
                    prop.fps = min(8, max(2, int(fps)))
                    prop.picture_width = max(0.0, float(picture_width))
                    prop.picture_height = max(0.0, float(picture_height))
                    prop.picture_offset_x = float(picture_offset_x)
                    prop.picture_offset_y = float(picture_offset_y)
                    return index + 1
        width = max(1, int(width_tiles))
        height = max(1, int(height_tiles))
        mode = block_mode if block_mode in {BLOCK_BASE, BLOCK_ALL, BLOCK_NONE, "custom"} else BLOCK_BASE
        mask = resolve_blocked(width, height, mode, blocked)
        self.props.append(
            PropSet(
                label,
                [frame.copy() for frame in frames],
                width,
                height,
                min(8, max(2, int(fps))),
                mode_for_mask(width, height, mask),
                key,
                mask,
                max(0.0, float(picture_width)),
                max(0.0, float(picture_height)),
                float(picture_offset_x),
                float(picture_offset_y),
            )
        )
        return len(self.props)

    def remove_terrain(self, terrain_id: int) -> None:
        """Drop one loaded tileset and the ground painted with it."""
        index = terrain_id - 1
        if index < 0 or index >= len(self.terrains):
            return
        del self.terrains[index]
        for corner, value in enumerate(self.corners):
            if value == terrain_id:
                self.corners[corner] = 0
            elif value > terrain_id:
                self.corners[corner] = value - 1
        self.restamp()

    def remove_prop(self, prop_id: int) -> None:
        """Drop one loaded structure and every copy placed on the map."""
        index = prop_id - 1
        if index < 0 or index >= len(self.props):
            return
        del self.props[index]
        kept: list[PlacedProp] = []
        for placed in self.placements:
            if placed.prop_id == prop_id:
                continue
            if placed.prop_id > prop_id:
                placed.prop_id -= 1
            kept.append(placed)
        self.placements = kept
        self.rebuild_objects()

    def clear_loaded(self) -> None:
        """Remove every loaded tileset and structure, and what they painted or placed."""
        self.terrains.clear()
        self.props.clear()
        self.placements.clear()
        self.corners = [0] * ((self.width + 1) * (self.height + 1))
        self.objects = [-1] * (self.width * self.height)
        self.restamp()

    def place_prop(self, x: int, y: int, prop_id: int) -> bool:
        """Stand the prop on this cell.

        A passable cell may overlap another prop. Two blocked cells may not share a tile.
        """
        prop = self._prop(prop_id)
        if prop is None:
            return False
        cells = self.footprint_cells(x, y, prop.width_tiles, prop.height_tiles)
        if not cells or self._blocked_conflict(cells, prop.mask()):
            return False
        self.placements.append(PlacedProp(prop_id, x, y))
        self._stamp_objects()
        return True

    def erase_prop(self, x: int, y: int) -> None:
        instance = self.prop_instance_at(x, y)
        if instance < 0:
            return
        del self.placements[instance]
        self.rebuild_objects()

    def add_npc(
        self,
        *,
        name: str,
        source: str,
        behavior: str,
        speed: float,
        facing: str,
        width_tiles: int,
        height_tiles: int,
        picture_width: float,
        picture_height: float,
        idle: dict,
        walk: dict | None = None,
        dialogue_face: object | None = None,
        reuse: bool = True,
    ) -> int:
        """Return 1-based npc def id. Reuses the same source name when asked."""
        key = source.strip() or name.strip()
        if reuse and key:
            for index, npc in enumerate(self.npc_defs):
                if npc.source == key or npc.name == key:
                    npc.idle = dict(idle)
                    npc.walk = {code: list(frames) for code, frames in (walk or {}).items()}
                    npc.behavior = behavior
                    npc.speed = speed
                    npc.facing = facing
                    npc.width_tiles = max(1, width_tiles)
                    npc.height_tiles = max(1, height_tiles)
                    npc.picture_width = picture_width
                    npc.picture_height = picture_height
                    npc.dialogue_face = dialogue_face
                    return index + 1
        self.npc_defs.append(
            MapNpcDef(
                name=name.strip() or f"NPC {len(self.npc_defs) + 1}",
                source=key,
                behavior=behavior,
                speed=speed,
                facing=facing or "S",
                width_tiles=max(1, width_tiles),
                height_tiles=max(1, height_tiles),
                picture_width=picture_width,
                picture_height=picture_height,
                idle=dict(idle),
                walk={code: list(frames) for code, frames in (walk or {}).items()},
                dialogue_face=dialogue_face,
            )
        )
        return len(self.npc_defs)

    def place_npc(self, x: int, y: int, npc_id: int, facing: str | None = None) -> bool:
        npc = self._npc(npc_id)
        if npc is None or not self._in_cells(x, y):
            return False
        if self.collision[self._cell_index(x, y)] == 1:
            return False
        self.npc_placements.append(
            PlacedNpc(
                npc_id,
                x,
                y,
                facing or npc.facing or "S",
                uid=self.allocate_npc_uid(),
            )
        )
        return True

    def allocate_npc_uid(self) -> int:
        uid = max(1, int(self.next_npc_uid or 1))
        self.next_npc_uid = uid + 1
        return uid

    def ensure_npc_uids(self) -> None:
        """Give every placement a stable uid (older maps may have none)."""
        used = {placed.uid for placed in self.npc_placements if placed.uid > 0}
        next_uid = max([self.next_npc_uid, 1] + ([max(used) + 1] if used else [1]))
        for placed in self.npc_placements:
            if placed.uid > 0:
                continue
            while next_uid in used:
                next_uid += 1
            placed.uid = next_uid
            used.add(next_uid)
            next_uid += 1
        self.next_npc_uid = max(next_uid, self.next_npc_uid, 1)

    def erase_npc(self, x: int, y: int) -> None:
        index = self.npc_instance_at(x, y)
        if index < 0:
            return
        del self.npc_placements[index]

    def npc_instance_at(self, x: int, y: int) -> int:
        if not self._in_cells(x, y):
            return -1
        for index in range(len(self.npc_placements) - 1, -1, -1):
            placed = self.npc_placements[index]
            if placed.x == x and placed.y == y:
                return index
        return -1

    def remove_npc_def(self, npc_id: int) -> None:
        index = npc_id - 1
        if index < 0 or index >= len(self.npc_defs):
            return
        del self.npc_defs[index]
        kept: list[PlacedNpc] = []
        for placed in self.npc_placements:
            if placed.npc_id == npc_id:
                continue
            if placed.npc_id > npc_id:
                placed.npc_id -= 1
            kept.append(placed)
        self.npc_placements = kept

    def _npc(self, npc_id: int) -> MapNpcDef | None:
        index = npc_id - 1
        if index < 0 or index >= len(self.npc_defs):
            return None
        return self.npc_defs[index]

    def prop_instance_at(self, x: int, y: int) -> int:
        """The prop to grab: a blocked part in front, otherwise the front-most picture."""
        if not self._in_cells(x, y):
            return -1
        occupants = self._occupants(x, y)
        if not occupants:
            return self._picture_at(x + 0.5, y + 0.5)
        blocking = [instance for instance, blocks in occupants if blocks]
        chosen = blocking or [instance for instance, _blocks in occupants]
        return max(chosen, key=lambda instance: (self.placements[instance].y, instance))

    def can_move_prop(self, instance: int, new_x: int, new_y: int) -> bool:
        if instance < 0 or instance >= len(self.placements):
            return False
        placed = self.placements[instance]
        prop = self._prop(placed.prop_id)
        if prop is None:
            return False
        cells = self.footprint_cells(new_x, new_y, prop.width_tiles, prop.height_tiles)
        return bool(cells) and not self._blocked_conflict(cells, prop.mask(), ignore=instance)

    def move_prop(self, instance: int, new_x: int, new_y: int) -> bool:
        """Move one placed prop so its base stands on the new cell."""
        if not self.can_move_prop(instance, new_x, new_y):
            return False
        placed = self.placements[instance]
        if (placed.x, placed.y) == (new_x, new_y):
            return True
        placed.x = new_x
        placed.y = new_y
        self.rebuild_objects()
        return True

    def footprint_cells(self, anchor_x: int, anchor_y: int, width: int, height: int) -> list[tuple[int, int]]:
        left = anchor_x - (width - 1) // 2
        top = anchor_y - (height - 1)
        return [(left + dx, top + dy) for dy in range(height) for dx in range(width)]

    def picture_rect(self, anchor_x: int, anchor_y: int, prop: PropSet) -> tuple[float, float, float, float]:
        """Left, top, width, height in tiles. Offset 0 stands the picture on the footprint bottom."""
        left = anchor_x - (prop.width_tiles - 1) // 2
        center_x = left + prop.width_tiles / 2 + float(prop.picture_offset_x)
        bottom = anchor_y + 1 + float(prop.picture_offset_y)
        picture_w, picture_h = prop.picture_size()
        return center_x - picture_w / 2, bottom - picture_h, picture_w, picture_h

    def _picture_at(self, x: float, y: float) -> int:
        """The front-most placed picture covering this point, or -1."""
        found = -1
        for instance, placed in enumerate(self.placements):
            prop = self._prop(placed.prop_id)
            if prop is None:
                continue
            left, top, width, height = self.picture_rect(placed.x, placed.y, prop)
            if left <= x < left + width and top <= y < top + height:
                if found < 0 or (placed.y, instance) > (self.placements[found].y, found):
                    found = instance
        return found

    def rebuild_objects(self) -> None:
        kept: list[PlacedProp] = []
        for placed in self.placements:
            prop = self._prop(placed.prop_id)
            if prop is None:
                continue
            cells = self.footprint_cells(placed.x, placed.y, prop.width_tiles, prop.height_tiles)
            if not cells or any(not self._in_cells(cx, cy) for cx, cy in cells):
                continue
            kept.append(placed)
        self.placements = kept
        self._stamp_objects()

    def _occupants(self, x: int, y: int) -> list[tuple[int, bool]]:
        found: list[tuple[int, bool]] = []
        for instance, placed in enumerate(self.placements):
            prop = self._prop(placed.prop_id)
            if prop is None:
                continue
            cells = self.footprint_cells(placed.x, placed.y, prop.width_tiles, prop.height_tiles)
            mask = prop.mask()
            for index, (cell_x, cell_y) in enumerate(cells):
                if cell_x == x and cell_y == y:
                    found.append((instance, bool(mask[index]) if index < len(mask) else False))
                    break
        return found

    def _blocked_conflict(
        self,
        cells: list[tuple[int, int]],
        mask: list[bool],
        *,
        ignore: int = -1,
    ) -> bool:
        for index, (cell_x, cell_y) in enumerate(cells):
            if not self._in_cells(cell_x, cell_y):
                return True
            if index >= len(mask) or not mask[index]:
                continue
            for other, blocks in self._occupants(cell_x, cell_y):
                if other != ignore and blocks:
                    return True
        return False

    def _stamp_objects(self) -> None:
        self.objects = [-1] * (self.width * self.height)
        for instance, placed in enumerate(self.placements):
            prop = self._prop(placed.prop_id)
            if prop is None:
                continue
            cells = self.footprint_cells(placed.x, placed.y, prop.width_tiles, prop.height_tiles)
            mask = prop.mask()
            for index, (cell_x, cell_y) in enumerate(cells):
                if not self._in_cells(cell_x, cell_y):
                    continue
                slot = self._cell_index(cell_x, cell_y)
                blocks = index < len(mask) and mask[index]
                if self.objects[slot] < 0 or blocks:
                    self.objects[slot] = instance

    def paint_terrain(self, x: int, y: int, terrain_id: int) -> None:
        if not self._in_cells(x, y):
            return
        if terrain_id < 0 or terrain_id > len(self.terrains):
            return
        for dy in (0, 1):
            for dx in (0, 1):
                self.corners[self._corner_index(x + dx, y + dy)] = terrain_id
        self._refresh_around(x, y)

    def resize(self, width: int, height: int) -> None:
        width = max(1, width)
        height = max(1, height)
        old_corners = self.corners
        old_collision = self.collision
        old_objects = self.objects
        old_width, old_height = self.width, self.height
        self.width = width
        self.height = height
        self.corners = [0] * ((width + 1) * (height + 1))
        self.collision = [1] * (width * height)
        self.objects = [-1] * (width * height)
        for y in range(min(old_height, height) + 1):
            for x in range(min(old_width, width) + 1):
                self.corners[y * (width + 1) + x] = old_corners[y * (old_width + 1) + x]
        for y in range(min(old_height, height)):
            for x in range(min(old_width, width)):
                self.collision[y * width + x] = old_collision[y * old_width + x]
                self.objects[y * width + x] = old_objects[y * old_width + x]
        self.start_x = min(self.start_x, width - 1)
        self.start_y = min(self.start_y, height - 1)
        self.rebuild_objects()
        self.npc_placements = [
            placed
            for placed in self.npc_placements
            if 0 <= placed.x < self.width and 0 <= placed.y < self.height
        ]
        self.restamp()

    def cell_layers(self, x: int, y: int) -> list[tuple[int, int]]:
        """Bottom-to-top (terrain index, tile index). Higher terrain shows through transparency."""
        if not self._in_cells(x, y):
            return []
        ids = (
            self.corners[self._corner_index(x, y)],
            self.corners[self._corner_index(x + 1, y)],
            self.corners[self._corner_index(x, y + 1)],
            self.corners[self._corner_index(x + 1, y + 1)],
        )
        present = sorted({value for value in ids if value > 0})
        layers: list[tuple[int, int]] = []
        for position, terrain_id in enumerate(present):
            if position == 0:
                bits = tuple(value >= terrain_id for value in ids)
            else:
                bits = tuple(value == terrain_id for value in ids)
            if not any(bits):
                continue
            layers.append((terrain_id - 1, tile_index(*bits)))
        return layers

    def set_blocked(self, x: int, y: int, blocked: bool) -> None:
        if not self._in_cells(x, y):
            return
        self.collision[y * self.width + x] = 1 if blocked else 0

    def set_start(self, x: int, y: int) -> None:
        if self._in_cells(x, y):
            self.start_x = x
            self.start_y = y

    def blocks_point(self, x: float, y: float) -> bool:
        cell_x = math.floor(x / self.tile_size)
        cell_y = math.floor(y / self.tile_size)
        if not self._in_cells(cell_x, cell_y):
            return True
        if self.collision[cell_y * self.width + cell_x] == 1:
            return True
        return self.prop_blocks(cell_x, cell_y)

    def prop_blocks(self, cell_x: int, cell_y: int) -> bool:
        if not self._in_cells(cell_x, cell_y):
            return False
        return any(blocks for _instance, blocks in self._occupants(cell_x, cell_y))

    def set_prop_mask(self, prop_id: int, blocked: list[bool]) -> None:
        prop = self._prop(prop_id)
        if prop is None or len(blocked) != prop.width_tiles * prop.height_tiles:
            return
        prop.blocked = [bool(cell) for cell in blocked]
        prop.block_mode = mode_for_mask(prop.width_tiles, prop.height_tiles, prop.blocked)

    def can_stand(self, x: float, y: float) -> bool:
        radius = self.tile_size * 0.22
        samples = ((0, 0), (radius, 0), (-radius, 0), (0, radius), (0, -radius))
        return all(not self.blocks_point(x + dx, y + dy) for dx, dy in samples)

    def spawn_pixel(self) -> tuple[float, float]:
        for cell_x, cell_y in self._spawn_cells():
            x = (cell_x + 0.5) * self.tile_size
            y = (cell_y + 0.5) * self.tile_size
            if self.can_stand(x, y):
                return x, y
        cell_x, cell_y = self._spawn_cells()[0]
        return (cell_x + 0.5) * self.tile_size, (cell_y + 0.5) * self.tile_size

    def restamp(self) -> None:
        self._stamps = [self._stamp(x, y) for y in range(self.height) for x in range(self.width)]

    def _spawn_cells(self) -> list[tuple[int, int]]:
        found: list[tuple[int, int, int]] = []
        for y in range(self.height):
            for x in range(self.width):
                if self.collision[y * self.width + x] == 0:
                    distance = abs(x - self.start_x) + abs(y - self.start_y)
                    found.append((distance, y, x))
        if not found:
            return [(self.start_x, self.start_y)]
        found.sort()
        return [(x, y) for _distance, y, x in found]

    def _refresh_around(self, x: int, y: int) -> None:
        for cy in range(y - 1, y + 2):
            for cx in range(x - 1, x + 2):
                if not self._in_cells(cx, cy):
                    continue
                index = cy * self.width + cx
                stamp = self._stamp(cx, cy)
                if stamp == self._stamps[index]:
                    continue
                self._stamps[index] = stamp
                self.collision[index] = 0 if stamp else 1

    def _stamp(self, x: int, y: int) -> int:
        values = (
            self.corners[self._corner_index(x, y)],
            self.corners[self._corner_index(x + 1, y)],
            self.corners[self._corner_index(x, y + 1)],
            self.corners[self._corner_index(x + 1, y + 1)],
        )
        if not any(values):
            return 0
        return values[0] | (values[1] << 8) | (values[2] << 16) | (values[3] << 24)

    def _fit_arrays(self) -> None:
        corner_count = (self.width + 1) * (self.height + 1)
        cell_count = self.width * self.height
        if len(self.corners) != corner_count:
            self.corners = [0] * corner_count
        if len(self.collision) != cell_count:
            self.collision = [1] * cell_count
        if len(self.objects) != cell_count:
            self.objects = [-1] * cell_count
        if len(self._stamps) != cell_count:
            self.restamp()

    def _prop(self, prop_id: int) -> PropSet | None:
        index = prop_id - 1
        if index < 0 or index >= len(self.props):
            return None
        return self.props[index]

    def _cell_index(self, x: int, y: int) -> int:
        return y * self.width + x

    def _corner_index(self, x: int, y: int) -> int:
        return y * (self.width + 1) + x

    def _in_cells(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height


def new_map(
    tiles: list[Image.Image],
    *,
    name: str = "",
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    filled_material: str = "",
) -> GameMap:
    game_map = GameMap(
        name=name,
        width=width,
        height=height,
        start_x=width // 2,
        start_y=height // 2,
    )
    game_map.add_terrain(tiles, filled_material)
    return game_map


def save_map(game_map: GameMap) -> Path:
    display_name = game_map.name.strip()
    if not display_name:
        raise ValueError("맵 이름을 입력하세요.")
    if not game_map.terrains:
        raise ValueError("저장할 바닥 타일이 없습니다.")
    folder = _folder_for(display_name) or (maps_dir() / _safe_folder(display_name))
    _require_inside(folder)
    if folder.exists():
        shutil.rmtree(folder)
    terrains_payload: list[dict[str, object]] = []
    for terrain_index, terrain in enumerate(game_map.terrains):
        tile_dir = folder / "terrains" / str(terrain_index)
        tile_dir.mkdir(parents=True)
        names: list[str] = []
        for tile_index, image in enumerate(terrain.tiles):
            filename = f"tile_{tile_index:02d}.png"
            image.save(tile_dir / filename, format="PNG")
            names.append(filename)
        terrains_payload.append(
            {"name": terrain.name, "tiles": names, "source": terrain.source}
        )
    props_payload: list[dict[str, object]] = []
    for prop_index, prop in enumerate(game_map.props):
        frame_dir = folder / "props" / str(prop_index)
        frame_dir.mkdir(parents=True)
        names: list[str] = []
        for frame_index, image in enumerate(prop.frames):
            filename = f"frame_{frame_index:02d}.png"
            image.save(frame_dir / filename, format="PNG")
            names.append(filename)
        props_payload.append(
            {
                "name": prop.name,
                "source": prop.source,
                "width_tiles": prop.width_tiles,
                "height_tiles": prop.height_tiles,
                "fps": prop.fps,
                "block_mode": prop.block_mode,
                "blocked": [1 if cell else 0 for cell in prop.mask()],
                "picture_width": prop.picture_width,
                "picture_height": prop.picture_height,
                "picture_offset_x": prop.picture_offset_x,
                "picture_offset_y": prop.picture_offset_y,
                "frames": names,
            }
        )
    payload = {
        "name": display_name,
        "tile_size": game_map.tile_size,
        "width": game_map.width,
        "height": game_map.height,
        "corners": game_map.corners,
        "objects": game_map.objects,
        "collision": game_map.collision,
        "start": {"x": game_map.start_x, "y": game_map.start_y},
        "terrains": terrains_payload,
        "props": props_payload,
        "placements": [
            {"prop": placed.prop_id, "x": placed.x, "y": placed.y}
            for placed in game_map.placements
        ],
        "effect": normalize_effect(game_map.effect),
    }
    npc_payload: list[dict[str, object]] = []
    for npc_index, npc in enumerate(game_map.npc_defs):
        npc_dir = folder / "npcs" / str(npc_index)
        idle_dir = npc_dir / "idle"
        walk_dir = npc_dir / "walk"
        idle_dir.mkdir(parents=True)
        walk_dir.mkdir(parents=True)
        idle_files: dict[str, str] = {}
        for code, image in npc.idle.items():
            filename = f"{code}.png"
            image.save(idle_dir / filename, format="PNG")
            idle_files[str(code)] = f"idle/{filename}"
        walk_files: dict[str, list[str]] = {}
        for code, frames in npc.walk.items():
            relatives: list[str] = []
            for frame_index, image in enumerate(frames, start=1):
                filename = f"{code}_{frame_index:02d}.png"
                image.save(walk_dir / filename, format="PNG")
                relatives.append(f"walk/{filename}")
            if relatives:
                walk_files[str(code)] = relatives
        face_rel = ""
        if npc.dialogue_face is not None:
            face_rel = "dialogue_face.png"
            npc.dialogue_face.save(npc_dir / face_rel, format="PNG")
        npc_payload.append(
            {
                "name": npc.name,
                "source": npc.source,
                "behavior": npc.behavior,
                "speed": npc.speed,
                "facing": npc.facing,
                "width_tiles": npc.width_tiles,
                "height_tiles": npc.height_tiles,
                "picture_width": npc.picture_width,
                "picture_height": npc.picture_height,
                "idle": idle_files,
                "walk": walk_files,
                "dialogue_face": face_rel,
            }
        )
    payload["npc_defs"] = npc_payload
    game_map.ensure_npc_uids()
    payload["next_npc_uid"] = game_map.next_npc_uid
    payload["npc_placements"] = [
        {
            "npc": placed.npc_id,
            "x": placed.x,
            "y": placed.y,
            "facing": placed.facing,
            "uid": placed.uid,
        }
        for placed in game_map.npc_placements
    ]
    (folder / "map.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return folder


def load_map(name: str) -> GameMap:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 맵을 찾지 못했습니다.")
    return _read_map(folder)


def list_maps() -> list[str]:
    root = maps_dir()
    names: list[tuple[float, str]] = []
    for folder in root.iterdir():
        path = folder / "map.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            names.append((folder.stat().st_mtime, str(data.get("name") or folder.name)))
        except (OSError, json.JSONDecodeError):
            continue
    names.sort(key=lambda item: item[0], reverse=True)
    return [name for _mtime, name in names]


def map_exists(name: str) -> bool:
    return _folder_for(name.strip()) is not None


def delete_map(name: str) -> None:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 맵을 찾지 못했습니다.")
    _require_inside(folder)
    shutil.rmtree(folder)


def maps_dir() -> Path:
    MAPS_DIR.mkdir(parents=True, exist_ok=True)
    return MAPS_DIR


def _read_map(folder: Path) -> GameMap:
    data = json.loads((folder / "map.json").read_text(encoding="utf-8"))
    start = data.get("start") or {}
    game_map = GameMap(
        name=str(data.get("name") or folder.name),
        width=int(data["width"]),
        height=int(data["height"]),
        tile_size=int(data.get("tile_size") or TILE_SIZE),
        corners=[int(value) for value in data.get("corners") or []],
        collision=[int(value) for value in data.get("collision") or []],
        objects=[int(value) for value in data.get("objects") or []],
        start_x=int(start.get("x") or 0),
        start_y=int(start.get("y") or 0),
        effect=normalize_effect(data.get("effect")),
    )
    terrains = data.get("terrains")
    if isinstance(terrains, list) and terrains:
        for terrain_index, item in enumerate(terrains):
            tiles = [
                _load_rgba(folder / "terrains" / str(terrain_index) / str(filename))
                for filename in item.get("tiles") or []
            ]
            game_map.add_terrain(
                tiles,
                str(item.get("name") or ""),
                source=str(item.get("source") or ""),
                repair=False,
            )
    else:
        tiles = [
            _load_rgba(folder / "tiles" / str(filename))
            for filename in data.get("tiles") or []
        ]
        game_map.add_terrain(tiles, str(data.get("filled_material") or "바닥"), repair=False)
    for item in data.get("props") or []:
        if not isinstance(item, dict):
            continue
        frames = [
            _load_rgba(folder / "props" / str(len(game_map.props)) / str(filename))
            for filename in item.get("frames") or []
        ]
        if not frames:
            continue
        game_map.add_prop(
            frames,
            str(item.get("name") or ""),
            width_tiles=int(item.get("width_tiles") or 1),
            height_tiles=int(item.get("height_tiles") or 1),
            fps=int(item.get("fps") or 4),
            block_mode=str(item.get("block_mode") or BLOCK_BASE),
            source=str(item.get("source") or ""),
            blocked=[bool(cell) for cell in item.get("blocked") or []] or None,
            picture_width=float(item.get("picture_width") or 0),
            picture_height=float(item.get("picture_height") or 0),
            picture_offset_x=float(item.get("picture_offset_x") or 0),
            picture_offset_y=float(item.get("picture_offset_y") or 0),
        )
    game_map.placements = [
        PlacedProp(int(item.get("prop") or 0), int(item.get("x") or 0), int(item.get("y") or 0))
        for item in data.get("placements") or []
        if isinstance(item, dict)
    ]
    for npc_index, item in enumerate(data.get("npc_defs") or []):
        if not isinstance(item, dict):
            continue
        idle: dict[str, Image.Image] = {}
        for code, relative in (item.get("idle") or {}).items():
            path = folder / "npcs" / str(npc_index) / str(relative)
            if path.is_file():
                idle[str(code)] = _load_rgba(path)
        walk: dict[str, list[Image.Image]] = {}
        for code, frames in (item.get("walk") or {}).items():
            loaded: list[Image.Image] = []
            for relative in frames or []:
                path = folder / "npcs" / str(npc_index) / str(relative)
                if path.is_file():
                    loaded.append(_load_rgba(path))
            if loaded:
                walk[str(code)] = loaded
        if not idle:
            continue
        face = None
        face_rel = str(item.get("dialogue_face") or "").strip()
        if face_rel:
            face_path = folder / "npcs" / str(npc_index) / face_rel
            if face_path.is_file():
                face = _load_rgba(face_path)
        game_map.npc_defs.append(
            MapNpcDef(
                name=str(item.get("name") or ""),
                source=str(item.get("source") or ""),
                behavior=str(item.get("behavior") or "wander"),
                speed=float(item.get("speed") or 1.0),
                facing=str(item.get("facing") or "S"),
                width_tiles=int(item.get("width_tiles") or 1),
                height_tiles=int(item.get("height_tiles") or 1),
                picture_width=float(item.get("picture_width") or 1.0),
                picture_height=float(item.get("picture_height") or 2.0),
                idle=idle,
                walk=walk,
                dialogue_face=face,
            )
        )
    game_map.next_npc_uid = max(1, int(data.get("next_npc_uid") or 1))
    game_map.npc_placements = [
        PlacedNpc(
            int(item.get("npc") or 0),
            int(item.get("x") or 0),
            int(item.get("y") or 0),
            str(item.get("facing") or "S"),
            uid=int(item.get("uid") or 0),
        )
        for item in data.get("npc_placements") or []
        if isinstance(item, dict)
    ]
    game_map.ensure_npc_uids()
    game_map.rebuild_objects()
    game_map.restamp()
    return game_map


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image


def _folder_for(name: str) -> Path | None:
    target = name.strip()
    if not target:
        return None
    root = maps_dir()
    for folder in root.iterdir():
        path = folder / "map.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(data.get("name") or "").strip() == target:
            return folder
    return None


def _safe_folder(name: str) -> str:
    cleaned = "".join(char for char in name.strip() if char not in _INVALID and ord(char) >= 32)
    cleaned = cleaned.strip().rstrip(".")
    if cleaned in {"", ".", ".."}:
        raise ValueError("파일 이름으로 쓸 수 없는 문자만 있습니다. 다른 이름을 입력하세요.")
    return cleaned[:80]


def _require_inside(folder: Path) -> None:
    root = maps_dir().resolve()
    resolved = folder.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("맵 폴더 위치가 올바르지 않습니다.")
