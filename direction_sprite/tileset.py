"""A fixed 16-tile corner tileset. The program draws the shapes; the model only paints them."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PIL import Image

from direction_sprite.config import AppConfig
from direction_sprite.openai_client import OpenAIError, edit_character_sheet
from direction_sprite.sheet import remove_edge_background

TILE_COUNT = 16
GRID = 4
# Corner bits, row-major. Index 0 is empty and index 15 is solid ground.
NW = 1
NE = 2
SW = 4
SE = 8

FILLED = (197, 200, 206, 255)
CLIFF = (96, 100, 108, 255)
EMPTY_MATERIAL = (138, 160, 180, 255)
MATERIAL_PRESETS = (
    "풀",
    "흙",
    "돌",
    "모래",
    "눈",
    "물",
    "용암",
    "숲 바닥",
    "던전 석재",
    "모래 해안",
)
STYLE_PRESETS = ("픽셀 아트", "손으로 그린 그림", "부드러운 게임 일러스트")


@dataclass
class TilesetSettings:
    filled_material: str
    empty_mode: str
    empty_material: str
    cliff: float
    roughness: float
    connection: float
    atlas_size: int
    style: str
    remove_background: bool
    tolerance: int


@dataclass
class TilesetResult:
    output_dir: Path
    atlas_path: Path
    tiles: list[Path]
    settings: TilesetSettings


def corners_of(index: int) -> tuple[bool, bool, bool, bool]:
    return (bool(index & NW), bool(index & NE), bool(index & SW), bool(index & SE))


def tile_index(nw: bool, ne: bool, sw: bool, se: bool) -> int:
    return (NW if nw else 0) | (NE if ne else 0) | (SW if sw else 0) | (SE if se else 0)


def render_tile(
    index: int,
    cell: int,
    *,
    cliff: float,
    roughness: float,
    connection: float,
    empty_transparent: bool,
) -> Image.Image:
    """One seamless corner tile. Edge pixels depend only on the two corners of that edge."""
    northwest, northeast, southwest, southeast = corners_of(index)
    threshold = 0.62 - 0.24 * _unit(connection)
    band = max(0.0, cliff) * 0.55
    rough = max(0.0, roughness) * 0.35
    empty = (0, 0, 0, 0) if empty_transparent else EMPTY_MATERIAL
    span = max(1, cell - 1)
    pixels: list[tuple[int, int, int, int]] = []
    for y in range(cell):
        v = y / span
        for x in range(cell):
            u = x / span
            amount = (
                northwest * (1 - u) * (1 - v)
                + northeast * u * (1 - v)
                + southwest * (1 - u) * v
                + southeast * u * v
            )
            if 0 < amount < 1:
                amount += (_wrap_noise(u, v) - 0.5) * rough
            if amount < threshold:
                pixels.append(empty)
            elif amount < threshold + band:
                pixels.append(CLIFF)
            else:
                pixels.append(FILLED)
    image = Image.new("RGBA", (cell, cell))
    image.putdata(pixels)
    return image


def render_atlas(
    cell: int,
    *,
    cliff: float,
    roughness: float,
    connection: float,
    empty_transparent: bool,
) -> tuple[Image.Image, list[Image.Image]]:
    tiles = [
        render_tile(
            index,
            cell,
            cliff=cliff,
            roughness=roughness,
            connection=connection,
            empty_transparent=empty_transparent,
        )
        for index in range(TILE_COUNT)
    ]
    atlas = Image.new("RGBA", (cell * GRID, cell * GRID), (0, 0, 0, 0))
    for index, tile in enumerate(tiles):
        atlas.paste(tile, ((index % GRID) * cell, (index // GRID) * cell), tile)
    return atlas, tiles


def build_tileset_prompt(settings: TilesetSettings, *, has_reference: bool) -> str:
    filled = settings.filled_material.strip() or "grass"
    lines = [
        "Texture this exact 4 by 4 terrain tileset.",
        "Do not add, remove, move, resize, or rotate cells. Every cell stays the same size.",
        "The gray shapes are already correct. Paint inside them and keep their silhouettes.",
        "Use one fixed top-down orthographic game camera. No perspective and no characters.",
        f"Paint the light gray ground as this material: {filled}.",
        "The same material, scale, and lighting continue across every cell.",
        "No text, numbers, labels, arrows, grid lines, or drop shadows.",
    ]
    if settings.empty_mode == "material":
        empty = settings.empty_material.strip() or "water"
        lines.append(
            f"Paint the blue-gray region as this second material: {empty}. Keep that region opaque."
        )
    else:
        lines.append("Keep every transparent pixel fully transparent. Do not invent a background.")
    style = settings.style.strip()
    if style:
        lines.append(f"Art style: {style}.")
    if has_reference:
        lines.append(
            "Image 2 is only a style reference for colors and texture. Do not draw that character."
        )
    return "\n".join(lines)


def generate_tileset(
    config: AppConfig,
    settings: TilesetSettings,
    *,
    reference_path: Path | None,
    log,
) -> TilesetResult:
    material = settings.filled_material.strip()
    if not material:
        raise ValueError("채워진 바닥의 재질을 입력하세요.")
    if settings.empty_mode == "material" and not settings.empty_material.strip():
        raise ValueError("빈 영역의 재질을 입력하세요.")
    cell = max(1, settings.atlas_size // GRID)
    empty_transparent = settings.empty_mode != "material"
    atlas, _tiles = render_atlas(
        cell,
        cliff=settings.cliff,
        roughness=settings.roughness,
        connection=settings.connection,
        empty_transparent=empty_transparent,
    )
    output_dir = _make_dir(config)
    base_path = output_dir / "base.png"
    base_path.write_bytes(_png_bytes(atlas))
    prompt = build_tileset_prompt(settings, has_reference=bool(reference_path and reference_path.is_file()))
    (output_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    images = [("base.png", base_path.read_bytes(), "image/png")]
    if reference_path and reference_path.is_file():
        images.append(("style.png", reference_path.read_bytes(), "image/png"))
    log("바닥 타일셋 이미지 편집을 요청합니다.")
    raw = edit_character_sheet(
        config.api_key,
        images=images,
        prompt=prompt,
        model=config.image_model,
        size=f"{settings.atlas_size}x{settings.atlas_size}",
        quality=config.image_quality,
    )
    painted = Image.open(BytesIO(raw)).convert("RGBA")
    if settings.remove_background and empty_transparent:
        painted, _changed = remove_edge_background(painted, settings.tolerance)
    tiles = _slice_tiles(painted, output_dir / "tiles")
    repaired = repair_tiles(
        [_load_rgba(path) for path in tiles],
        cliff=settings.cliff,
        roughness=settings.roughness,
        connection=settings.connection,
        clear_empty=empty_transparent,
    )
    for path, image in zip(tiles, repaired):
        image.save(path, format="PNG")
    atlas_path = output_dir / "atlas.png"
    atlas_path.write_bytes(_png_bytes(_stack_atlas(repaired)))
    _write_manifest(output_dir, settings, tiles)
    log(f"타일셋 저장: {output_dir}")
    return TilesetResult(output_dir, atlas_path, tiles, settings)


def load_tileset(folder: Path) -> tuple[list[Image.Image], Image.Image, dict]:
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("타일셋 기록이 없습니다.")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    tiles: list[Image.Image] = []
    for index in range(TILE_COUNT):
        path = folder / "tiles" / f"tile_{index:02d}.png"
        if not path.is_file():
            raise ValueError(f"{path.name} 파일이 없습니다.")
        tiles.append(_load_rgba(path))
    clear_empty = data.get("empty_mode", "transparent") != "material"
    tiles = repair_tiles(
        tiles,
        cliff=float(data.get("cliff", 0.12)),
        roughness=float(data.get("roughness", 0.3)),
        connection=float(data.get("connection", 0.5)),
        clear_empty=clear_empty,
    )
    atlas = _stack_atlas(tiles)
    return tiles, atlas, data


def repair_tiles(
    tiles: list[Image.Image],
    *,
    cliff: float = 0.12,
    roughness: float = 0.3,
    connection: float = 0.5,
    clear_empty: bool | None = None,
) -> list[Image.Image]:
    """Fill transparent holes inside the corner mask and keep the outside transparent.

    Image models often leave the middle of a solid cell transparent, so a filled
    region shows the dark map background as stripes. One shared texture, cut by
    the same mask for every cell, also makes two tilesets meet on that outline.
    """
    if len(tiles) != TILE_COUNT:
        return [tile.copy() for tile in tiles]
    cell = tiles[0].width
    if cell < 2 or tiles[0].height != cell:
        return [tile.copy() for tile in tiles]
    fitted = [
        tile if tile.size == (cell, cell) else tile.resize((cell, cell), Image.Resampling.LANCZOS)
        for tile in tiles
    ]
    masks = _corner_masks(cell, cliff=cliff, roughness=roughness, connection=connection)
    sources = [list(tile.convert("RGBA").getdata()) for tile in fitted]
    if clear_empty is None:
        clear_empty = _outside_is_empty(sources, masks)
    if not _needs_repair(sources, masks, clear_empty):
        return [tile.copy() for tile in fitted]
    canon = _canonical_texture(sources, masks, cell)
    if canon is None:
        return [tile.copy() for tile in fitted]
    repaired: list[Image.Image] = []
    for index in range(TILE_COUNT):
        mask = masks[index]
        pixels = sources[index]
        output: list[tuple[int, int, int, int]] = []
        for position, kind in enumerate(mask):
            if kind == 0:
                output.append((0, 0, 0, 0) if clear_empty else pixels[position])
                continue
            output.append((*canon[position], 255))
        image = Image.new("RGBA", (cell, cell))
        image.putdata(output)
        repaired.append(image)
    return repaired


_MASK_CACHE: dict[tuple[int, float, float, float], list[list[int]]] = {}


def _corner_masks(
    cell: int,
    *,
    cliff: float,
    roughness: float,
    connection: float,
) -> list[list[int]]:
    """0 empty, 1 cliff rim, 2 ground. The rim is not used as fill texture."""
    key = (cell, round(cliff, 4), round(roughness, 4), round(connection, 4))
    cached = _MASK_CACHE.get(key)
    if cached is not None:
        return cached
    masks: list[list[int]] = []
    for index in range(TILE_COUNT):
        base = render_tile(
            index,
            cell,
            cliff=cliff,
            roughness=roughness,
            connection=connection,
            empty_transparent=True,
        )
        kinds: list[int] = []
        for pixel in base.getdata():
            if pixel[3] == 0:
                kinds.append(0)
            elif pixel[:3] == CLIFF:
                kinds.append(1)
            else:
                kinds.append(2)
        masks.append(kinds)
    _MASK_CACHE[key] = masks
    return masks


def _outside_is_empty(
    sources: list[list[tuple[int, int, int, int]]],
    masks: list[list[int]],
) -> bool:
    outside = 0
    opaque = 0
    for pixels, mask in zip(sources, masks):
        for pixel, kind in zip(pixels, mask):
            if kind != 0:
                continue
            outside += 1
            if pixel[3] > 200:
                opaque += 1
    if outside == 0:
        return False
    return opaque / outside < 0.25


def _needs_repair(
    sources: list[list[tuple[int, int, int, int]]],
    masks: list[list[int]],
    clear_empty: bool,
) -> bool:
    inside = 0
    holes = 0
    fringe = 0
    for pixels, mask in zip(sources, masks):
        for pixel, kind in zip(pixels, mask):
            if kind:
                inside += 1
                if pixel[3] < 200:
                    holes += 1
            elif clear_empty and pixel[3] > 16:
                fringe += 1
    if inside == 0:
        return False
    return holes > inside * 0.02 or fringe > inside * 0.02


def _canonical_texture(
    sources: list[list[tuple[int, int, int, int]]],
    masks: list[list[int]],
    cell: int,
) -> list[tuple[int, int, int]] | None:
    count = cell * cell
    canon: list[tuple[int, int, int] | None] = [None] * count
    order = sorted(range(TILE_COUNT), key=lambda index: (bin(index).count("1"), index), reverse=True)
    interiors = [_interior_mask(mask, cell, max(12, cell // 8)) for mask in masks]
    for colorful_only in (True, False):
        for index in order:
            pixels = sources[index]
            mask = masks[index]
            interior = interiors[index]
            for position, kind in enumerate(mask):
                if canon[position] is not None or kind != 2:
                    continue
                if not colorful_only and not interior[position]:
                    continue
                red, green, blue, alpha = pixels[position]
                if alpha < 200 or red + green + blue < 48:
                    continue
                if colorful_only and not _colorful(red, green, blue):
                    continue
                canon[position] = (red, green, blue)
    if not _fill_texture_gaps(canon, cell):
        return None
    filled = [color if color is not None else (0, 0, 0) for color in canon]
    return _wrap_blend(filled, cell, max(4, cell // 16))


def _colorful(red: int, green: int, blue: int) -> bool:
    peak = max(red, green, blue)
    return peak - min(red, green, blue) >= 26 or peak >= 176


def _interior_mask(mask: list[int], cell: int, margin: int) -> list[bool]:
    """Ground pixels far enough from the rim that a painted border is left out."""
    count = cell * cell
    distance = [0 if kind != 2 else margin + 1 for kind in mask]
    pending = [index for index, kind in enumerate(mask) if kind != 2]
    radius = 0
    while pending and radius < margin:
        radius += 1
        nxt: list[int] = []
        for position in pending:
            x = position % cell
            y = position // cell
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if nx < 0 or ny < 0 or nx >= cell or ny >= cell:
                    continue
                neighbor = ny * cell + nx
                if distance[neighbor] > radius:
                    distance[neighbor] = radius
                    nxt.append(neighbor)
        pending = nxt
    return [kind == 2 and distance[index] >= margin for index, kind in zip(range(count), mask)]


def _fill_texture_gaps(canon: list[tuple[int, int, int] | None], cell: int) -> bool:
    if all(color is None for color in canon):
        return False
    pending = [index for index, color in enumerate(canon) if color is None]
    for step in (64, 32, 16, 8, 4, 2, 1):
        if not pending:
            break
        still: list[int] = []
        for position in pending:
            x = position % cell
            y = position // cell
            found: tuple[int, int, int] | None = None
            for dy in (0, step, -step):
                for dx in (0, step, -step):
                    if dx == 0 and dy == 0:
                        continue
                    nx = x + dx
                    ny = y + dy
                    if nx < 0 or ny < 0 or nx >= cell or ny >= cell:
                        continue
                    color = canon[ny * cell + nx]
                    if color is not None:
                        found = color
                        break
                if found is not None:
                    break
            if found is None:
                still.append(position)
            else:
                canon[position] = found
        pending = still
    if not pending:
        return True
    known = [color for color in canon if color is not None]
    if not known:
        return False
    average = tuple(sum(color[channel] for color in known) // len(known) for channel in range(3))
    for position in pending:
        canon[position] = average  # type: ignore[assignment]
    return True


def _wrap_blend(
    colors: list[tuple[int, int, int]],
    cell: int,
    band: int,
) -> list[tuple[int, int, int]]:
    """Make the right and bottom edges continue into the opposite side."""
    band = max(1, min(band, cell // 4))
    blended = list(colors)
    for y in range(cell):
        row = y * cell
        for offset in range(band):
            weight = (band - offset) / band
            right = cell - 1 - offset
            blended[row + right] = _mix(colors[row + right], colors[row + offset], weight)
    colors = blended
    blended = list(colors)
    for x in range(cell):
        for offset in range(band):
            weight = (band - offset) / band
            bottom = cell - 1 - offset
            blended[bottom * cell + x] = _mix(colors[bottom * cell + x], colors[offset * cell + x], weight)
    return blended


def _mix(
    source: tuple[int, int, int],
    target: tuple[int, int, int],
    weight: float,
) -> tuple[int, int, int]:
    keep = 1.0 - weight
    return (
        int(source[0] * keep + target[0] * weight),
        int(source[1] * keep + target[1] * weight),
        int(source[2] * keep + target[2] * weight),
    )


def list_tilesets(output_dir: Path, limit: int = 15) -> list[Path]:
    root = output_dir / "tilesets"
    if not root.is_dir():
        return []
    found = [folder for folder in root.iterdir() if (folder / "manifest.json").is_file()]
    found.sort(key=lambda folder: folder.stat().st_mtime, reverse=True)
    return found[:limit]


def _slice_tiles(atlas: Image.Image, folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    fitted = atlas.convert("RGBA")
    cell_w = fitted.width // GRID
    cell_h = fitted.height // GRID
    paths: list[Path] = []
    for index in range(TILE_COUNT):
        col = index % GRID
        row = index // GRID
        tile = fitted.crop((col * cell_w, row * cell_h, (col + 1) * cell_w, (row + 1) * cell_h))
        path = folder / f"tile_{index:02d}.png"
        tile.save(path, format="PNG")
        paths.append(path)
    return paths


def _write_manifest(folder: Path, settings: TilesetSettings, tiles: list[Path]) -> None:
    payload = {
        "kind": "corner16",
        "filled_material": settings.filled_material,
        "empty_mode": settings.empty_mode,
        "empty_material": settings.empty_material,
        "cliff": settings.cliff,
        "roughness": settings.roughness,
        "connection": settings.connection,
        "atlas_size": settings.atlas_size,
        "style": settings.style,
        "bits": "NW=1 NE=2 SW=4 SE=8",
        "tiles": [path.name for path in tiles],
    }
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _stack_atlas(tiles: list[Image.Image]) -> Image.Image:
    cell = tiles[0].width
    atlas = Image.new("RGBA", (cell * GRID, cell * GRID), (0, 0, 0, 0))
    for index, tile in enumerate(tiles):
        atlas.paste(tile, ((index % GRID) * cell, (index // GRID) * cell), tile)
    return atlas


def _make_dir(config: AppConfig) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = config.resolved_output_dir() / "tilesets" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _wrap_noise(u: float, v: float) -> float:
    period = 4
    x = u * period
    y = v * period
    x0 = int(x) % period
    y0 = int(y) % period
    x1 = (x0 + 1) % period
    y1 = (y0 + 1) % period
    fx = x - int(x)
    fy = y - int(y)
    fx = fx * fx * (3 - 2 * fx)
    fy = fy * fy * (3 - 2 * fy)
    n00 = _hash(x0, y0)
    n10 = _hash(x1, y0)
    n01 = _hash(x0, y1)
    n11 = _hash(x1, y1)
    top = n00 + (n10 - n00) * fx
    bottom = n01 + (n11 - n01) * fx
    return top + (bottom - top) * fy


def _hash(x: int, y: int) -> float:
    value = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    value = (value ^ (value >> 13)) * 1274126177 & 0xFFFFFFFF
    return (value & 255) / 255


def _unit(value: float) -> float:
    return min(1.0, max(0.0, value))


def _png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image
