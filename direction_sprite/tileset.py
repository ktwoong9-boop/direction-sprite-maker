"""A fixed 16-tile corner tileset. The program draws the shapes; the model only paints them."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

from direction_sprite.config import AppConfig
from direction_sprite.openai_client import OpenAIError, edit_character_sheet
from direction_sprite.sheet import place_rgba, remove_edge_background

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

TEXTURE_SCALES = (
    ("small", "잘게 (작은 무늬)"),
    ("medium", "보통"),
    ("large", "크게 (큰 무늬)"),
)
_SCALE_PROMPT = {
    "small": "Fine texture detail: individual elements (blades, pebbles, grains, stones) about 1/16 of a cell wide.",
    "medium": "Medium texture detail: individual elements (blades, pebbles, stones, tufts) about 1/8 of a cell wide.",
    "large": "Coarse texture detail: individual elements (stones, slabs, clumps) about 1/4 of a cell wide.",
}


@dataclass(frozen=True)
class TilesetTheme:
    key: str
    label: str
    filled: str
    empty_mode: str
    empty: str
    style: str
    palette: str


# One world look per theme: palette, light, and rendering stay fixed so every tileset matches.
THEMES = (
    TilesetTheme(
        "meadow", "초원 마을", "짧은 풀이 고르게 난 초원", "transparent", "",
        "부드러운 게임 일러스트",
        "fresh mid greens with soft yellow-green highlights and a few tiny wildflowers, warm afternoon light",
    ),
    TilesetTheme(
        "forest", "깊은 숲", "이끼와 낙엽이 섞인 숲 바닥", "transparent", "",
        "손으로 그린 그림",
        "deep moss greens, dark browns and muted ochre leaves, dim cool light filtered through trees",
    ),
    TilesetTheme(
        "desert", "사막", "고운 사막 모래", "transparent", "",
        "부드러운 게임 일러스트",
        "warm sand beige and ochre, faint wind ripples, bright dry midday light, low contrast",
    ),
    TilesetTheme(
        "snow", "설원", "다져진 눈밭", "transparent", "",
        "부드러운 게임 일러스트",
        "clean white snow with pale blue-lavender shadows and subtle sparkle, cold overcast light",
    ),
    TilesetTheme(
        "beach", "해변", "모래 해안", "material", "얕은 바닷물",
        "부드러운 게임 일러스트",
        "light golden sand and clear turquoise shallow water, bright sunny light",
    ),
    TilesetTheme(
        "dungeon", "던전", "오래된 회색 석판 바닥", "transparent", "",
        "손으로 그린 그림",
        "cold blue-gray stone with dark mortar gaps and faint moss, dim torch-lit ambience, desaturated",
    ),
    TilesetTheme(
        "volcano", "화산", "검은 현무암 바닥", "material", "흐르는 용암",
        "손으로 그린 그림",
        "charcoal black basalt with dark red-brown tints, glowing orange-yellow lava, hot dramatic light",
    ),
    TilesetTheme(
        "cave", "동굴", "울퉁불퉁한 동굴 바위 바닥", "transparent", "",
        "손으로 그린 그림",
        "muted brown-gray rock, damp darker patches, low cool light, desaturated",
    ),
    TilesetTheme(
        "pixel", "레트로 픽셀", "풀밭", "transparent", "",
        "픽셀 아트",
        "limited 16-color retro palette, crisp pixels, flat shading with one highlight tone",
    ),
)


def theme_by_key(key: str) -> TilesetTheme | None:
    return next((theme for theme in THEMES if theme.key == key), None)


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
    theme: str = ""
    palette: str = ""
    texture_scale: str = "medium"
    theme_reference: str = ""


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
        place_rgba(atlas, tile, ((index % GRID) * cell, (index // GRID) * cell))
    return atlas, tiles


def build_tileset_prompt(settings: TilesetSettings, *, has_reference: bool) -> str:
    filled = settings.filled_material.strip() or "grass"
    lines = [
        "Texture this exact 4 by 4 terrain tileset.",
        "Do not add, remove, move, resize, or rotate cells. Every cell stays the same size.",
        "The gray shapes are already correct. Paint inside them and keep their silhouettes.",
        "Use one fixed top-down orthographic game camera. No perspective and no characters.",
        f"Paint the light gray ground as this material: {filled}.",
        "It is ONE continuous seamless material: the texture flows straight across cell borders. "
        "No frames, borders, vignettes, darker corners, or separate lighting per cell.",
        "Even, flat lighting from the top-left in every cell; no large gradients or spotlights.",
        "Spread detail evenly. No single large unique feature (big rock, puddle, path, flower patch) "
        "that would visibly repeat when the tile is reused.",
        "The bottom-right cell is completely filled: paint it as the clean master swatch of the ground material.",
        _SCALE_PROMPT.get(settings.texture_scale, _SCALE_PROMPT["medium"]),
        "No text, numbers, labels, arrows, grid lines, or drop shadows.",
    ]
    if settings.empty_mode == "material":
        empty = settings.empty_material.strip() or "water"
        lines.append(
            f"Paint the blue-gray region as this second material: {empty}. Keep that region opaque. "
            "The top-left cell is entirely this second material: paint it as its clean seamless master swatch."
        )
    else:
        lines.append("Keep every transparent pixel fully transparent. Do not invent a background.")
    if settings.cliff > 0.02:
        lines.append("Paint the dark gray rim as the side or edge of the same ground, consistent in every cell.")
    palette = settings.palette.strip()
    if palette:
        lines.append(f"World theme and palette (keep exactly): {palette}.")
    style = settings.style.strip()
    if style:
        lines.append(f"Art style: {style}.")
    if has_reference and settings.theme_reference:
        lines.append(
            "Image 2 is a finished ground tile from the same game world. Match its palette, lighting, "
            "saturation, texture scale, and rendering style exactly so both tilesets look like one set. "
            "Do not copy its material unless it is the same material."
        )
    elif has_reference:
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
    (output_dir / "painted.png").write_bytes(_png_bytes(painted))
    tiles = _slice_tiles(painted, output_dir / "tiles")
    sliced = [_load_rgba(path) for path in tiles]
    repaired = compose_tiles(
        sliced,
        cliff=settings.cliff,
        roughness=settings.roughness,
        connection=settings.connection,
        empty_transparent=empty_transparent,
    )
    if repaired is None:
        log("기준 칸(오른쪽 아래)이 비어 있어 기존 보정으로 정리합니다.")
        repaired = repair_tiles(
            sliced,
            cliff=settings.cliff,
            roughness=settings.roughness,
            connection=settings.connection,
            clear_empty=empty_transparent,
        )
    else:
        log("한 장의 기준 재질로 16칸을 다시 합성해 이음새를 맞췄습니다.")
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


def compose_tiles(
    tiles: list[Image.Image],
    *,
    cliff: float,
    roughness: float,
    connection: float,
    empty_transparent: bool,
) -> list[Image.Image] | None:
    """Rebuild all 16 tiles from one seamless master swatch so neighbors always continue.

    Ground comes from the fully filled cell (15), the second material from the empty
    cell (0). Edges are anti-aliased from the same corner field that shapes the masks,
    so a tile edge is identical in both neighbors. None when the swatch is unusable.
    """
    if len(tiles) != TILE_COUNT:
        return None
    cell = tiles[0].width
    if cell < 8 or any(tile.size != (cell, cell) for tile in tiles):
        return None
    ground_src = _rgba_array(tiles[15])
    if _opaque_ratio(ground_src) < 0.9:
        return None
    ground = seamless_array(_fill_transparent(ground_src))
    empty: np.ndarray | None = None
    if not empty_transparent:
        empty_src = _rgba_array(tiles[0])
        if _opaque_ratio(empty_src) < 0.9:
            return None
        empty = seamless_array(_fill_transparent(empty_src))

    masks = _corner_masks(cell, cliff=cliff, roughness=roughness, connection=connection)
    rim_color = _rim_color(tiles, masks, ground)
    luminance = ground.mean(axis=2, keepdims=True)
    rim_texture = np.clip(rim_color * (luminance / max(1.0, float(luminance.mean()))), 0, 255)

    threshold = 0.62 - 0.24 * _unit(connection)
    band = max(0.0, cliff) * 0.55
    output: list[Image.Image] = []
    for index in range(TILE_COUNT):
        amount, grad = _amount_field(index, cell, roughness)
        depth = (amount - threshold) / grad
        cover = np.clip(depth / 1.25, 0.0, 1.0)
        if band > 0:
            ground_weight = np.clip((amount - threshold - band) / grad / 1.25 + 0.5, 0.0, 1.0)
            rim_pos = np.clip((amount - threshold) / band, 0.0, 1.0)
            rim = rim_texture * (0.8 + 0.2 * rim_pos)[..., None]
        else:
            ground_weight = np.ones_like(amount)
            rim = ground
        lip = 1.0 - 0.14 * np.clip(1.0 - depth / 6.0, 0.0, 1.0)
        color = (ground * ground_weight[..., None] + rim * (1.0 - ground_weight[..., None])) * lip[..., None]
        if empty is None:
            alpha = cover * 255.0
            rgb = color
        else:
            rgb = empty * (1.0 - cover[..., None]) + color * cover[..., None]
            alpha = np.full_like(cover, 255.0)
        stacked = np.dstack([np.clip(rgb, 0, 255), np.clip(alpha, 0, 255)]).round().astype(np.uint8)
        output.append(Image.fromarray(stacked, "RGBA"))
    return output


def seamless_array(colors: np.ndarray) -> np.ndarray:
    """Wrap-tileable texture: blend with a half-shifted copy, one axis at a time.

    The shifted copy is continuous across the borders; its own seam sits in the
    middle where the original fully covers it, and the original's edges (smears,
    frames, vignettes) end up where only the shifted copy shows.
    """
    result = colors.astype(np.float64)
    for axis in (1, 0):
        size = result.shape[axis]
        coords = np.arange(size, dtype=np.float64)
        edge = np.minimum(coords, size - 1 - coords) / max(1.0, size * 0.25)
        weight = np.clip(edge, 0.0, 1.0)
        weight = weight * weight * (3 - 2 * weight)
        shape = [1, 1, 1]
        shape[axis] = size
        weight = weight.reshape(shape)
        shifted = np.roll(result, size // 2, axis=axis)
        result = result * weight + shifted * (1.0 - weight)
    return result


def _rgba_array(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("RGBA"), dtype=np.float64)


def _opaque_ratio(rgba: np.ndarray) -> float:
    return float((rgba[..., 3] > 200).mean())


def _fill_transparent(rgba: np.ndarray) -> np.ndarray:
    rgb = rgba[..., :3].copy()
    solid = rgba[..., 3] > 200
    if not solid.all():
        rgb[~solid] = rgb[solid].mean(axis=0)
    return rgb


def _rim_color(tiles: list[Image.Image], masks: list[list[int]], ground: np.ndarray) -> np.ndarray:
    """Median painted rim color; a darker ground tone when the model left no rim."""
    samples: list[np.ndarray] = []
    for tile, mask in zip(tiles, masks):
        kinds = np.asarray(mask).reshape(tile.height, tile.width)
        rgba = _rgba_array(tile)
        picked = rgba[(kinds == 1) & (rgba[..., 3] > 200)][:, :3]
        if len(picked):
            samples.append(picked)
    fallback = ground.reshape(-1, 3).mean(axis=0) * 0.6
    if not samples:
        return fallback
    color = np.median(np.concatenate(samples), axis=0)
    if color.sum() < 30:
        return fallback
    return color


def _amount_field(index: int, cell: int, roughness: float) -> tuple[np.ndarray, np.ndarray]:
    """Same corner field as render_tile, plus its per-pixel slope for anti-aliasing."""
    northwest, northeast, southwest, southeast = (float(flag) for flag in corners_of(index))
    span = max(1, cell - 1)
    axis = np.arange(cell, dtype=np.float64) / span
    u, v = np.meshgrid(axis, axis)
    amount = (
        northwest * (1 - u) * (1 - v)
        + northeast * u * (1 - v)
        + southwest * (1 - u) * v
        + southeast * u * v
    )
    rough = max(0.0, roughness) * 0.35
    partial = (amount > 0) & (amount < 1)
    amount = np.where(partial, amount + (_wrap_noise_array(u, v) - 0.5) * rough, amount)
    du = (1 - v) * (northeast - northwest) + v * (southeast - southwest)
    dv = (1 - u) * (southwest - northwest) + u * (southeast - northeast)
    grad = np.sqrt(du * du + dv * dv) / span
    return amount, np.maximum(grad, 1e-6)


def _wrap_noise_array(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    period = 4
    table = np.array([[_hash(x, y) for x in range(period)] for y in range(period)])
    x = u * period
    y = v * period
    xi = np.floor(x).astype(int)
    yi = np.floor(y).astype(int)
    fx = x - xi
    fy = y - yi
    x0 = xi % period
    y0 = yi % period
    x1 = (x0 + 1) % period
    y1 = (y0 + 1) % period
    fx = fx * fx * (3 - 2 * fx)
    fy = fy * fy * (3 - 2 * fy)
    top = table[y0, x0] + (table[y0, x1] - table[y0, x0]) * fx
    bottom = table[y1, x0] + (table[y1, x1] - table[y1, x0]) * fx
    return top + (bottom - top) * fy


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
    cell = int(round(len(masks[0]) ** 0.5)) if masks else 0
    for pixels, mask in zip(sources, masks):
        # Anti-aliased outlines are soft on purpose; only holes away from the outline count.
        solid = _interior_mask([2 if kind else 0 for kind in mask], cell, 3)
        for pixel, kind, deep in zip(pixels, mask, solid):
            if kind:
                inside += 1
                if deep and pixel[3] < 200:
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
    filled = np.array(
        [color if color is not None else (0, 0, 0) for color in canon], dtype=np.float64
    ).reshape(cell, cell, 3)
    seamless = seamless_array(filled).round().clip(0, 255).astype(int)
    return [tuple(int(value) for value in pixel) for pixel in seamless.reshape(-1, 3)]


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
        "theme": settings.theme,
        "palette": settings.palette,
        "texture_scale": settings.texture_scale,
        "theme_reference": settings.theme_reference,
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
        place_rgba(atlas, tile, ((index % GRID) * cell, (index // GRID) * cell))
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
