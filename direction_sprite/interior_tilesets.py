"""Hand-painted interior tilesets: floor, wall, and a clear skirting edge."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image

from direction_sprite.tileset import TILE_COUNT, _corner_masks
from direction_sprite.tileset_library import save_tileset

Pixel = tuple[int, int, int, int]
Paint = Callable[[int, int, int], Pixel]
CELL = 256
CLIFF = 0.28
ROUGHNESS = 0.12
CONNECTION = 0.62


@dataclass(frozen=True)
class InteriorTheme:
    name: str
    filled_material: str
    empty_material: str
    floor: Paint
    wall: Paint
    cliff: Paint


def _clamp(value: float) -> int:
    return max(0, min(255, int(round(value))))


def _rgba(r: float, g: float, b: float, a: float = 255) -> Pixel:
    return (_clamp(r), _clamp(g), _clamp(b), _clamp(a))


def _hash01(x: int, y: int, seed: int = 0) -> float:
    value = (x * 374761393 + y * 668265263 + seed * 1274126177) & 0xFFFFFFFF
    return value / 0xFFFFFFFF


def _mix(a: tuple[float, float, float], b: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _cabin_floor(x: int, y: int, cell: int) -> Pixel:
    plank = max(1, cell // 10)
    row = y // plank
    shade = 0.78 + 0.18 * _hash01(row, 3, 11) + 0.04 * math.sin(x * 0.09 + row)
    seam = 0.72 if y % plank < 2 or y % plank >= plank - 1 else 1.0
    knot = 0.88 if _hash01(x // 5, row, 19) > 0.97 else 1.0
    tone = _mix((118, 74, 38), (168, 112, 62), _hash01(row, 1, 7))
    return _rgba(tone[0] * shade * seam * knot, tone[1] * shade * seam * knot, tone[2] * shade * seam * knot)


def _cabin_wall(x: int, y: int, cell: int) -> Pixel:
    log = max(1, cell // 7)
    col = x // log
    shade = 0.7 + 0.22 * _hash01(col, 2, 23) + 0.05 * math.sin(y * 0.07)
    seam = 0.62 if x % log < 3 or x % log >= log - 2 else 1.0
    bark = 0.9 + 0.1 * _hash01(x, y // 4, 29)
    tone = _mix((74, 48, 30), (112, 78, 48), _hash01(col, 5, 13))
    return _rgba(tone[0] * shade * seam * bark, tone[1] * shade * seam * bark, tone[2] * shade * seam * bark)


def _cabin_cliff(x: int, y: int, cell: int) -> Pixel:
    shade = 0.55 + 0.2 * _hash01(x, y, 41)
    return _rgba(62 * shade, 38 * shade, 24 * shade)


def _castle_floor(x: int, y: int, cell: int) -> Pixel:
    block = max(1, cell // 6)
    bx, by = x // block, y // block
    mortar = x % block < 2 or y % block < 2
    shade = 0.72 + 0.2 * _hash01(bx, by, 17)
    if mortar:
        return _rgba(58 * shade, 58 * shade, 64 * shade)
    chip = 0.92 if _hash01(x, y, 53) > 0.93 else 1.0
    tone = _mix((126, 128, 136), (156, 158, 166), _hash01(bx, by, 3))
    return _rgba(tone[0] * shade * chip, tone[1] * shade * chip, tone[2] * shade * chip)


def _castle_wall(x: int, y: int, cell: int) -> Pixel:
    block = max(1, cell // 5)
    bx, by = x // block, (y + (block // 2 if (x // block) % 2 else 0)) // block
    mortar = x % block < 2 or ((y + (block // 2 if (x // block) % 2 else 0)) % block) < 2
    shade = 0.55 + 0.25 * _hash01(bx, by, 31)
    if mortar:
        return _rgba(42 * shade, 44 * shade, 50 * shade)
    tone = _mix((72, 76, 86), (98, 102, 114), _hash01(bx, by, 9))
    return _rgba(tone[0] * shade, tone[1] * shade, tone[2] * shade)


def _castle_cliff(x: int, y: int, cell: int) -> Pixel:
    shade = 0.45 + 0.2 * _hash01(x // 2, y, 61)
    return _rgba(36 * shade, 38 * shade, 46 * shade)


def _church_floor(x: int, y: int, cell: int) -> Pixel:
    tile = max(1, cell // 8)
    tx, ty = x // tile, y // tile
    checker = (tx + ty) % 2
    inset = 2 <= x % tile < tile - 1 and 2 <= y % tile < tile - 1
    shade = 0.8 + 0.12 * _hash01(tx, ty, 21)
    if not inset:
        return _rgba(88 * shade, 78 * shade, 68 * shade)
    if checker:
        tone = _mix((168, 150, 128), (188, 172, 148), _hash01(tx, ty, 4))
    else:
        tone = _mix((112, 104, 118), (132, 124, 140), _hash01(tx, ty, 8))
    cross = abs((x % tile) - tile / 2) < 1.2 or abs((y % tile) - tile / 2) < 1.2
    if cross and _hash01(tx, ty, 77) > 0.55:
        shade *= 0.9
    return _rgba(tone[0] * shade, tone[1] * shade, tone[2] * shade)


def _church_wall(x: int, y: int, cell: int) -> Pixel:
    band = max(1, cell // 12)
    row = y // band
    shade = 0.82 + 0.1 * _hash01(row, x // 8, 37) + 0.04 * math.sin(x * 0.04)
    mortar = y % band == 0
    if mortar:
        return _rgba(140 * shade, 132 * shade, 118 * shade)
    speck = 0.95 if _hash01(x, y, 88) > 0.9 else 1.0
    tone = _mix((214, 204, 186), (232, 224, 208), _hash01(row, 2, 14))
    return _rgba(tone[0] * shade * speck, tone[1] * shade * speck, tone[2] * shade * speck)


def _church_cliff(x: int, y: int, cell: int) -> Pixel:
    shade = 0.5 + 0.18 * _hash01(x, y // 3, 95)
    return _rgba(68 * shade, 48 * shade, 36 * shade)


THEMES: tuple[InteriorTheme, ...] = (
    InteriorTheme(
        name="통나무집 실내",
        filled_material="나무 마루",
        empty_material="통나무 벽",
        floor=_cabin_floor,
        wall=_cabin_wall,
        cliff=_cabin_cliff,
    ),
    InteriorTheme(
        name="성 내부",
        filled_material="성 석재 바닥",
        empty_material="성 석벽",
        floor=_castle_floor,
        wall=_castle_wall,
        cliff=_castle_cliff,
    ),
    InteriorTheme(
        name="교회 내부",
        filled_material="교회 타일 바닥",
        empty_material="교회 미장 벽",
        floor=_church_floor,
        wall=_church_wall,
        cliff=_church_cliff,
    ),
)


def paint_interior_tiles(
    theme: InteriorTheme,
    *,
    cell: int = CELL,
    cliff: float = CLIFF,
    roughness: float = ROUGHNESS,
    connection: float = CONNECTION,
) -> list[Image.Image]:
    """Build 16 corner tiles. Filled=floor, empty=wall, cliff=skirting."""
    masks = _corner_masks(cell, cliff=cliff, roughness=roughness, connection=connection)
    tiles: list[Image.Image] = []
    for index in range(TILE_COUNT):
        pixels: list[Pixel] = []
        mask = masks[index]
        for y in range(cell):
            for x in range(cell):
                kind = mask[y * cell + x]
                if kind == 0:
                    pixels.append(theme.wall(x, y, cell))
                elif kind == 1:
                    pixels.append(theme.cliff(x, y, cell))
                else:
                    pixels.append(theme.floor(x, y, cell))
        image = Image.new("RGBA", (cell, cell))
        image.putdata(pixels)
        tiles.append(image)
    return tiles


def install_interior_tilesets(*, cell: int = CELL) -> list[str]:
    """Write the built-in interior tilesets into the app tilesets folder."""
    names: list[str] = []
    for theme in THEMES:
        tiles = paint_interior_tiles(theme, cell=cell)
        save_tileset(
            theme.name,
            tiles,
            filled_material=theme.filled_material,
            empty_mode="material",
            empty_material=theme.empty_material,
            cliff=CLIFF,
            roughness=ROUGHNESS,
            connection=CONNECTION,
            style="직접 제작 · 바닥과 벽 구분",
            repair=False,
        )
        names.append(theme.name)
    return names
