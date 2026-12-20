"""A transparent prop: one footprint, optional looping frames, one image edit."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from direction_sprite.config import AppConfig
from direction_sprite.openai_client import edit_character_sheet
from direction_sprite.sheet import place_rgba, remove_edge_background, slice_equal_grid, solidify_alpha

ATLAS_SIZE = 1024
FRAME_CHOICES = (1, 2, 4)
MAX_FOOTPRINT = 8
MIN_PICTURE = 0.25
MAX_PICTURE = 16.0
GUIDE_FILL = 0.94
FIT_HEIGHT = "height"
FIT_WIDTH = "width"
FIT_CONTAIN = "contain"
FIT_LABELS = (
    (FIT_CONTAIN, "가로·높이 안에 맞춤"),
    (FIT_HEIGHT, "높이에 맞춤"),
    (FIT_WIDTH, "가로에 맞춤"),
)
BLOCK_BASE = "base"
BLOCK_ALL = "all"
BLOCK_NONE = "none"
BLOCK_LABELS = (
    (BLOCK_BASE, "발밑만 막음"),
    (BLOCK_ALL, "그림 전체 막음"),
    (BLOCK_NONE, "지나갈 수 있음"),
)
DEFAULT_STYLE = "부드러운 게임 일러스트. 조명은 약간 위에서 비추고 그림자는 짧다."
DEFAULT_CAMERA = "side"
# Same three viewpoints as characters, worded for props so depth matches the sprite sheet.
STRUCTURE_CAMERAS: dict[str, tuple[str, str]] = {
    "side": (
        "측면 (눈높이)",
        "Use one fixed orthographic camera at a mild elevated eye level, about 25 degrees above the "
        "horizon — the same depth cues as a classic 2D RPG character turnaround. "
        "Show the object's front face clearly; tall objects must read as upright sprites standing on "
        "the ground line, not as a flat roof plan. "
        "Do not use a bird's-eye or straight-down view. No perspective foreshortening.",
    ),
    "topdown": (
        "탑다운",
        "Use one fixed high-angle top-down RPG camera, like a classic overhead adventure prop. "
        "The camera pitch is identical in every cell. Keep the object readable from above.",
    ),
    "iso": (
        "아이소메트릭",
        "Use one fixed orthographic 2:1 isometric game camera for every cell. "
        "Keep the same isometric axes; do not switch to a flat side view or a bird's-eye roof plan.",
    ),
}
_GUIDE = (180, 190, 200, 255)


@dataclass
class StructureSettings:
    subject: str
    motion: str
    width_tiles: int
    height_tiles: int
    frames: int
    fps: int
    block_mode: str
    style: str
    blocked: list[bool] = field(default_factory=list)
    picture_width: float = 1.0
    picture_height: float = 2.0
    fit: str = FIT_CONTAIN
    camera: str = DEFAULT_CAMERA


def structure_camera_prompt(camera: str) -> str:
    try:
        return STRUCTURE_CAMERAS[camera][1]
    except KeyError as exc:
        raise ValueError("구조물 시점을 선택하세요.") from exc


def structure_camera_label(camera: str) -> str:
    try:
        return STRUCTURE_CAMERAS[camera][0]
    except KeyError as exc:
        raise ValueError("구조물 시점을 선택하세요.") from exc


@dataclass
class StructureResult:
    output_dir: Path
    sheet_path: Path
    frames: list[Path]
    settings: StructureSettings


def frame_grid(count: int) -> tuple[int, int]:
    if count == 2:
        return 2, 1
    if count == 4:
        return 2, 2
    return 1, 1


def clamp_picture(value: float) -> float:
    return round(min(MAX_PICTURE, max(MIN_PICTURE, float(value))), 2)


def picture_box(cell_w: int, cell_h: int, picture_w: float, picture_h: float) -> tuple[int, int, int, int]:
    """Bottom-centered rectangle with the picture's aspect, filling most of one cell."""
    usable_w = cell_w * GUIDE_FILL
    usable_h = cell_h * GUIDE_FILL
    ratio = clamp_picture(picture_w) / clamp_picture(picture_h)
    if usable_w / usable_h > ratio:
        box_h = usable_h
        box_w = usable_h * ratio
    else:
        box_w = usable_w
        box_h = usable_w / ratio
    box_w = max(8, int(round(box_w)))
    box_h = max(8, int(round(box_h)))
    left = (cell_w - box_w) // 2
    top = cell_h - box_h - int(cell_h * (1 - GUIDE_FILL) / 2)
    return left, top, box_w, box_h


def render_guide(settings: StructureSettings) -> Image.Image:
    cols, rows = frame_grid(settings.frames)
    image = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cell_w = ATLAS_SIZE // cols
    cell_h = ATLAS_SIZE // rows
    for row in range(rows):
        for col in range(cols):
            left, top, box_w, box_h = picture_box(
                cell_w, cell_h, settings.picture_width, settings.picture_height
            )
            origin_x = col * cell_w + left
            origin_y = row * cell_h + top
            rect = (origin_x, origin_y, origin_x + box_w - 1, origin_y + box_h - 1)
            _draw_max_bounds(draw, rect)
    return image


def _draw_max_bounds(draw: ImageDraw.ImageDraw, rect: tuple[int, int, int, int]) -> None:
    """Corner ticks mark the largest area. A heavier line marks the ground."""
    left, top, right, bottom = rect
    span = max(right - left, bottom - top)
    tick = max(10, min(span // 8, 36))
    draw.line((left, bottom, right, bottom), fill=_GUIDE, width=3)
    corners = (
        ((left, top + tick), (left, top), (left + tick, top)),
        ((right - tick, top), (right, top), (right, top + tick)),
        ((left, bottom - tick), (left, bottom), (left + tick, bottom)),
        ((right - tick, bottom), (right, bottom), (right, bottom - tick)),
    )
    for start, corner, end in corners:
        draw.line((*start, *corner), fill=_GUIDE, width=2)
        draw.line((*corner, *end), fill=_GUIDE, width=2)


def build_structure_prompt(settings: StructureSettings, *, has_reference: bool) -> str:
    cols, rows = frame_grid(settings.frames)
    subject = settings.subject.strip() or "small tree"
    picture_w = clamp_picture(settings.picture_width)
    picture_h = clamp_picture(settings.picture_height)
    camera = settings.camera if settings.camera in STRUCTURE_CAMERAS else DEFAULT_CAMERA
    lines = [
        "Paint a single RPG game prop on a transparent background.",
        f"The sheet is {cols} columns by {rows} rows. Every cell is the same size.",
        structure_camera_prompt(camera),
        "Match the sense of depth used for standing character sprites in the same game: "
        "the prop should look like it belongs next to those characters, not like a map icon "
        "drawn from a steeper overhead angle.",
        "Each cell contains the same object at the same size.",
        "The pale gray corner marks and the heavy bottom line frame the picture area.",
        "Draw the object large so it fills that area: the base sits on the bottom line, "
        "and the object reaches the top marks or both side marks.",
        f"The picture area is {picture_w:g} wide by {picture_h:g} tall in game tiles, "
        f"standing on a ground footprint of {settings.width_tiles} by {settings.height_tiles} tiles.",
        "Keep the object's natural proportions inside that area.",
        "Leave every pixel outside the corner marks fully transparent.",
        "Do not draw the marks, the bottom line, a floor, dirt, grass, a cast shadow, text, or labels.",
        f"The object is: {subject}.",
        "The base stays on the same bottom line in every cell. The object does not slide, grow, or shrink.",
    ]
    if settings.frames == 1:
        lines.append("Paint one still pose.")
    else:
        motion = settings.motion.strip() or "a gentle repeating motion"
        lines.append(
            "The cells are one seamless loop in reading order. "
            f"Only this motion changes: {motion}."
        )
    style = settings.style.strip()
    if style:
        lines.append(f"Art style: {style}.")
    if has_reference:
        lines.append("Image 2 is only a style reference for colors and texture. Do not copy that picture.")
    return "\n".join(lines)


def generate_structure(
    config: AppConfig,
    settings: StructureSettings,
    *,
    reference_path: Path | None,
    log,
) -> StructureResult:
    subject = settings.subject.strip()
    if not subject:
        raise ValueError("구조물이 무엇인지 입력하세요.")
    if settings.frames not in FRAME_CHOICES:
        raise ValueError("장면 수는 1, 2, 4 중 하나여야 합니다.")
    settings.width_tiles = min(MAX_FOOTPRINT, max(1, int(settings.width_tiles)))
    settings.height_tiles = min(MAX_FOOTPRINT, max(1, int(settings.height_tiles)))
    settings.fps = min(8, max(2, int(settings.fps)))
    settings.picture_width = clamp_picture(settings.picture_width)
    settings.picture_height = clamp_picture(settings.picture_height)
    if settings.fit not in {FIT_HEIGHT, FIT_WIDTH, FIT_CONTAIN}:
        settings.fit = FIT_CONTAIN
    if settings.block_mode not in {BLOCK_BASE, BLOCK_ALL, BLOCK_NONE}:
        settings.block_mode = BLOCK_BASE
    if settings.camera not in STRUCTURE_CAMERAS:
        settings.camera = DEFAULT_CAMERA
    guide = render_guide(settings)
    output_dir = _make_dir(config)
    guide_path = output_dir / "guide.png"
    guide_path.write_bytes(_png_bytes(guide))
    prompt = build_structure_prompt(settings, has_reference=bool(reference_path and reference_path.is_file()))
    (output_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    images = [("guide.png", guide_path.read_bytes(), "image/png")]
    if reference_path and reference_path.is_file():
        images.append(("style.png", reference_path.read_bytes(), "image/png"))
    log("구조물 이미지 편집을 요청합니다.")
    raw = edit_character_sheet(
        config.api_key,
        images=images,
        prompt=prompt,
        model=config.image_model,
        size=f"{ATLAS_SIZE}x{ATLAS_SIZE}",
        quality=config.image_quality,
    )
    painted = Image.open(BytesIO(raw)).convert("RGBA")
    sheet_path = output_dir / "sheet.png"
    sheet_path.write_bytes(_png_bytes(painted))
    frames = frames_from_sheet(painted, settings)
    frame_dir = output_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for index, frame in enumerate(frames):
        path = frame_dir / f"frame_{index:02d}.png"
        frame.save(path, format="PNG")
        paths.append(path)
    _write_manifest(output_dir, settings, paths)
    log(f"구조물 저장: {output_dir}")
    return StructureResult(output_dir, sheet_path, paths, settings)


def load_structure(folder: Path) -> tuple[list[Image.Image], dict]:
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("구조물 기록이 없습니다.")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    count = int(data.get("frames") or 1)
    frames = [
        _load_rgba(folder / "frames" / f"frame_{index:02d}.png")
        for index in range(count)
    ]
    return frames, data


def list_structures(output_dir: Path, limit: int = 15) -> list[Path]:
    root = output_dir / "structures"
    if not root.is_dir():
        return []
    found = [folder for folder in root.iterdir() if (folder / "manifest.json").is_file()]
    found.sort(key=lambda folder: folder.stat().st_mtime, reverse=True)
    return found[:limit]


def align_structure_frames(frames: list[Image.Image]) -> list[Image.Image]:
    """Put every frame on one canvas: shared scale, bottom line, base-anchored x.

    Frames keep their native pixel scale until base-span fitting. Stretching every
    cell to the first frame's size first would squash taller poses and make the
    prop pulse.
    """
    if not frames:
        return []
    if len(frames) > 1:
        return stabilize_structure_frames(frames)
    box = frames[0].size
    crops: list[Image.Image | None] = []
    for frame in frames:
        image = frame.convert("RGBA")
        bbox = image.getbbox()
        crops.append(None if bbox is None else image.crop(bbox))
    fitted = _fit_structure_crops([crop for crop in crops if crop is not None])
    if not fitted:
        return [Image.new("RGBA", box, (0, 0, 0, 0)) for _ in frames]
    canvas_w, canvas_h, center, anchors = _structure_canvas(fitted)
    canvas_w = max(box[0], canvas_w)
    canvas_h = max(box[1], canvas_h)
    aligned: list[Image.Image] = []
    cursor = 0
    for crop in crops:
        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        if crop is None:
            aligned.append(canvas)
            continue
        placed = fitted[cursor]
        anchor = anchors[cursor]
        cursor += 1
        left = center - anchor
        top = canvas_h - placed.height - 2
        place_rgba(canvas, placed, (left, max(0, top)))
        aligned.append(canvas)
    return aligned


def default_blocked(width: int, height: int, mode: str) -> list[bool]:
    """Row-major mask. The first row is the north side and the last row is the base."""
    width = max(1, int(width))
    height = max(1, int(height))
    if mode == BLOCK_ALL:
        return [True] * (width * height)
    if mode == BLOCK_NONE:
        return [False] * (width * height)
    mask = [False] * (width * height)
    start = (height - 1) * width
    for column in range(width):
        mask[start + column] = True
    return mask


def resolve_blocked(width: int, height: int, mode: str, blocked: list[bool] | None) -> list[bool]:
    expected = max(1, int(width)) * max(1, int(height))
    if blocked is not None and len(blocked) == expected:
        return [bool(cell) for cell in blocked]
    return default_blocked(width, height, mode)


def mode_for_mask(width: int, height: int, blocked: list[bool]) -> str:
    if blocked == default_blocked(width, height, BLOCK_ALL):
        return BLOCK_ALL
    if blocked == default_blocked(width, height, BLOCK_NONE):
        return BLOCK_NONE
    if blocked == default_blocked(width, height, BLOCK_BASE):
        return BLOCK_BASE
    return "custom"


def remap_blocked(
    old_width: int,
    old_height: int,
    blocked: list[bool],
    new_width: int,
    new_height: int,
) -> list[bool]:
    """Keep each cell tied to the base when the footprint grows or shrinks."""
    result = [False] * (new_width * new_height)
    for y in range(old_height):
        for x in range(old_width):
            index = y * old_width + x
            if index >= len(blocked) or not blocked[index]:
                continue
            new_y = new_height - (old_height - y)
            new_x = x + (new_width - old_width) // 2
            if 0 <= new_y < new_height and 0 <= new_x < new_width:
                result[new_y * new_width + new_x] = True
    return result


def frames_from_sheet(sheet: Image.Image, settings: StructureSettings) -> list[Image.Image]:
    """Cut the painted object out of every cell, trimmed to the object itself."""
    cols, rows = frame_grid(settings.frames)
    cleaned: list[Image.Image] = []
    for cell in slice_equal_grid(sheet, cols, rows):
        image, _changed = remove_edge_background(cell.convert("RGBA"), 32)
        cleaned.append(solidify_alpha(image))
    return tighten_frames(cleaned)


def tighten_frames(frames: list[Image.Image]) -> list[Image.Image]:
    """Trim frames onto one canvas without letting motion shift the solid body.

    A single frame is cropped to the object. Several frames keep their shared
    placement and are registered to the first frame, because cropping each
    silhouette and bottom-aligning it moves pillars, trunks, and bases whenever
    glow, leaves, or flames change the outline.
    """
    images = [frame.convert("RGBA") for frame in frames]
    if not images:
        return []
    if len(images) == 1:
        bbox = images[0].getbbox()
        return [images[0] if bbox is None else images[0].crop(bbox)]
    return stabilize_structure_frames(images)


def stabilize_structure_frames(frames: list[Image.Image]) -> list[Image.Image]:
    """Shift later frames so the unmoving body matches the first frame."""
    images = [frame.convert("RGBA") for frame in frames]
    if len(images) <= 1:
        return tighten_frames(images)
    canvas_w = max(image.width for image in images)
    canvas_h = max(image.height for image in images)
    placed = [_paste_on_canvas(image, canvas_w, canvas_h) for image in images]
    shifts = [(0, 0)]
    for image in placed[1:]:
        shifts.append(_accepted_shift(placed[0], image))
    pad_left = max(0, max(-dx for dx, _dy in shifts))
    pad_top = max(0, max(-dy for _dx, dy in shifts))
    pad_right = max(0, max(dx for dx, _dy in shifts))
    pad_bottom = max(0, max(dy for _dx, dy in shifts))
    out_w = canvas_w + pad_left + pad_right
    out_h = canvas_h + pad_top + pad_bottom
    registered: list[Image.Image] = []
    for image, (dx, dy) in zip(placed, shifts):
        canvas = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        place_rgba(canvas, image, (pad_left + dx, pad_top + dy))
        registered.append(canvas)
    return _shared_crop(registered)


def _paste_on_canvas(image: Image.Image, width: int, height: int) -> Image.Image:
    if image.size == (width, height):
        return image
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    place_rgba(canvas, image, (0, 0))
    return canvas


def _shared_crop(frames: list[Image.Image]) -> list[Image.Image]:
    boxes = [frame.getbbox() for frame in frames]
    present = [box for box in boxes if box is not None]
    if not present:
        return frames
    left = min(box[0] for box in present)
    top = min(box[1] for box in present)
    right = max(box[2] for box in present)
    bottom = max(box[3] for box in present)
    return [frame.crop((left, top, right, bottom)) for frame in frames]


def _accepted_shift(reference: Image.Image, frame: Image.Image) -> tuple[int, int]:
    radius = max(24, min(reference.width, reference.height) // 6)
    dx, dy, score, zero = _best_body_shift(reference, frame, radius)
    gain = score - zero
    if (dx == 0 and dy == 0) or gain < 0.008:
        return 0, 0
    # A body that already matches should not jump for a one-pixel leaf or spark.
    if zero >= 0.55 and gain < 0.035:
        return 0, 0
    return dx, dy


def _best_body_shift(
    reference: Image.Image, frame: Image.Image, radius: int
) -> tuple[int, int, float, float]:
    ref = np.asarray(reference.convert("RGBA"))
    mov = np.asarray(frame.convert("RGBA"))
    step = max(1, int(np.ceil(max(ref.shape[0], ref.shape[1]) / 160)))
    ref_s = ref[::step, ::step]
    mov_s = mov[::step, ::step]
    rad = max(1, int(np.ceil(radius / step)))
    best_dx, best_dy, best_score = 0, 0, -1.0
    for dy in range(-rad, rad + 1):
        for dx in range(-rad, rad + 1):
            score = _overlap_score(ref_s, mov_s, dx, dy)
            if score > best_score:
                best_dx, best_dy, best_score = dx, dy, score
    guess_x, guess_y = best_dx * step, best_dy * step
    refined = (guess_x, guess_y, -1.0)
    for dy in range(guess_y - step, guess_y + step + 1):
        for dx in range(guess_x - step, guess_x + step + 1):
            if abs(dx) > radius or abs(dy) > radius:
                continue
            score = _overlap_score(ref, mov, dx, dy)
            if score > refined[2]:
                refined = (dx, dy, score)
    zero = _overlap_score(ref, mov, 0, 0)
    return refined[0], refined[1], refined[2], zero


def _overlap_score(ref: np.ndarray, mov: np.ndarray, dx: int, dy: int) -> float:
    """Share of the reference body that lands on a similar pixel after the shift."""
    rh, rw = ref.shape[:2]
    mh, mw = mov.shape[:2]
    x0 = max(0, dx)
    y0 = max(0, dy)
    x1 = min(rw, mw + dx)
    y1 = min(rh, mh + dy)
    if x1 <= x0 or y1 <= y0:
        return -1.0
    piece_r = ref[y0:y1, x0:x1]
    piece_m = mov[y0 - dy : y1 - dy, x0 - dx : x1 - dx]
    both = (piece_r[:, :, 3] >= 40) & (piece_m[:, :, 3] >= 40)
    if not np.any(both):
        return 0.0
    diff = np.abs(piece_r[:, :, :3].astype(np.int16) - piece_m[:, :, :3].astype(np.int16)).sum(axis=2)
    similar = both & (diff <= 54)
    opaque = max(1, int((ref[:, :, 3] >= 40).sum()))
    return float(similar.sum()) / opaque


def _fit_structure_crops(crops: list[Image.Image]) -> list[Image.Image]:
    """Match body scale across frames using the base span, not silhouette height."""
    if not crops:
        return []
    spans = [_base_span(crop) for crop in crops]
    target = sorted(spans)[len(spans) // 2]
    target = max(1, target)
    fitted: list[Image.Image] = []
    for crop, span in zip(crops, spans):
        scale = target / max(1, span)
        if abs(scale - 1.0) <= 0.03:
            fitted.append(crop)
            continue
        new_w = max(1, int(round(crop.width * scale)))
        new_h = max(1, int(round(crop.height * scale)))
        fitted.append(crop.resize((new_w, new_h), Image.Resampling.LANCZOS))
    return fitted


def _structure_canvas(
    fitted: list[Image.Image],
) -> tuple[int, int, int, list[int]]:
    anchors = [_base_anchor_x(crop) for crop in fitted]
    left_room = max(anchors) if anchors else 0
    right_room = max(
        (crop.width - anchor for crop, anchor in zip(fitted, anchors)),
        default=0,
    )
    canvas_w = max(1, left_room + right_room)
    canvas_h = max((crop.height for crop in fitted), default=1)
    return canvas_w, canvas_h, left_room, anchors


def _content_band(crop: Image.Image) -> tuple[int, int, int, int] | None:
    """Opaque content box and the y where the ground band starts."""
    bbox = crop.getbbox()
    if bbox is None:
        return None
    left, top, right, bottom = bbox
    content_h = max(1, bottom - top)
    y0 = top + int(content_h * 0.68)
    return left, right, y0, bottom


def _base_span(crop: Image.Image) -> int:
    """Opaque width of the lower band — a stable size reference for the footprint."""
    band = _content_band(crop)
    if band is None:
        return max(1, crop.width)
    left, right, y0, bottom = band
    alpha = crop.getchannel("A")
    pixels = alpha.load()
    min_x = right
    max_x = left
    found = False
    for y in range(y0, bottom):
        for x in range(left, right):
            if pixels[x, y] < 16:
                continue
            found = True
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
    if not found:
        return max(1, right - left)
    return max(1, max_x - min_x + 1)


def _base_anchor_x(crop: Image.Image) -> int:
    """Horizontal center of the object's lower band — the part that sits on the ground.

    Always measures against the opaque content box, so padding around an already
    aligned frame does not pull the anchor toward a waving canopy or flame.
    The returned x is in the original image's coordinates.
    """
    width, height = crop.size
    if width <= 0 or height <= 0:
        return 0
    band = _content_band(crop)
    if band is None:
        return width // 2
    left, right, y0, bottom = band
    alpha = crop.getchannel("A")
    pixels = alpha.load()
    total = 0
    weight = 0
    for y in range(y0, bottom):
        for x in range(left, right):
            value = pixels[x, y]
            if value < 16:
                continue
            total += x * value
            weight += value
    if weight <= 0:
        return (left + right) // 2
    return int(round(total / weight))


def bottom_empty_pixels(frames: list[Image.Image], *, alpha: int = 16) -> int:
    """Trailing rows that are transparent in every frame."""
    if not frames:
        return 0
    empty: int | None = None
    for frame in frames:
        channel = np.asarray(frame.convert("RGBA").getchannel("A"))
        count = 0
        for row in channel[::-1]:
            if int(row.max()) >= alpha:
                break
            count += 1
        empty = count if empty is None else min(empty, count)
    return int(empty or 0)


def crop_frames_bottom(frames: list[Image.Image], pixels: int) -> list[Image.Image]:
    """Cut the same number of rows from the bottom of every frame."""
    cut = max(0, int(pixels))
    if cut <= 0:
        return [frame.convert("RGBA") for frame in frames]
    cropped: list[Image.Image] = []
    for frame in frames:
        image = frame.convert("RGBA")
        keep = max(1, image.height - cut)
        cropped.append(image.crop((0, 0, image.width, keep)))
    return cropped


def drop_footprint_bottom(
    width: int, height: int, blocked: list[bool]
) -> tuple[int, list[bool]]:
    """Remove the bottom footprint row. The new base is the row that was above it."""
    width = max(1, int(width))
    height = max(1, int(height))
    if height <= 1:
        return height, list(blocked)
    new_height = height - 1
    expected = width * height
    mask = [bool(cell) for cell in blocked] if len(blocked) == expected else default_blocked(width, height, BLOCK_BASE)
    return new_height, mask[: width * new_height]


def picture_tiles(
    frames: list[Image.Image], picture_width: float, picture_height: float, fit: str
) -> tuple[float, float]:
    """On-map size of trimmed frames, in tiles. The object keeps its own proportions."""
    target_w = clamp_picture(picture_width)
    target_h = clamp_picture(picture_height)
    if not frames:
        return target_w, target_h
    width, height = frames[0].size
    aspect = max(1, width) / max(1, height)
    if fit == FIT_WIDTH:
        out_w, out_h = target_w, target_w / aspect
    elif fit == FIT_HEIGHT:
        out_w, out_h = target_h * aspect, target_h
    else:
        out_h = min(target_h, target_w / aspect)
        out_w = out_h * aspect
    return round(out_w, 2), round(out_h, 2)


def visible_tiles(frames: list[Image.Image], width_tiles: int, height_tiles: int) -> tuple[float, float]:
    """Size of the drawn object in an old frame that filled its whole footprint."""
    if not frames:
        return float(width_tiles), float(height_tiles)
    frame = frames[0].convert("RGBA")
    bbox = frame.getbbox()
    if bbox is None:
        return float(width_tiles), float(height_tiles)
    return (
        round((bbox[2] - bbox[0]) / frame.width * width_tiles, 2),
        round((bbox[3] - bbox[1]) / frame.height * height_tiles, 2),
    )


def _write_manifest(folder: Path, settings: StructureSettings, frames: list[Path]) -> None:
    payload = {
        "subject": settings.subject,
        "motion": settings.motion,
        "width_tiles": settings.width_tiles,
        "height_tiles": settings.height_tiles,
        "frames": settings.frames,
        "fps": settings.fps,
        "block_mode": settings.block_mode,
        "blocked": [1 if cell else 0 for cell in resolve_blocked(
            settings.width_tiles, settings.height_tiles, settings.block_mode, settings.blocked
        )],
        "style": settings.style,
        "camera": settings.camera,
        "camera_label": structure_camera_label(settings.camera),
        "target_width": clamp_picture(settings.picture_width),
        "target_height": clamp_picture(settings.picture_height),
        "fit": settings.fit,
        "files": [path.name for path in frames],
    }
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _make_dir(config: AppConfig) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = config.resolved_output_dir() / "structures" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image
