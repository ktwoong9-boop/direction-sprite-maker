"""A transparent prop: one footprint, optional looping frames, one image edit."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from direction_sprite.config import AppConfig
from direction_sprite.openai_client import edit_character_sheet
from direction_sprite.sheet import remove_edge_background, slice_equal_grid

ATLAS_SIZE = 1024
FRAME_CHOICES = (1, 2, 4)
MAX_FOOTPRINT = 6
DEFAULT_SIZE_PERCENT = 70
BLOCK_BASE = "base"
BLOCK_ALL = "all"
BLOCK_NONE = "none"
BLOCK_LABELS = (
    (BLOCK_BASE, "발밑만 막음"),
    (BLOCK_ALL, "그림 전체 막음"),
    (BLOCK_NONE, "지나갈 수 있음"),
)
DEFAULT_STYLE = "부드러운 탑다운 게임 일러스트. 조명은 위에서 고르게 비추고 그림자는 짧다."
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
    size_percent: int = DEFAULT_SIZE_PERCENT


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


def footprint_box(cell_w: int, cell_h: int, tiles_w: int, tiles_h: int) -> tuple[int, int, int, int]:
    """Bottom-centered rectangle with the footprint's aspect ratio."""
    tiles_w = max(1, tiles_w)
    tiles_h = max(1, tiles_h)
    if cell_w * tiles_h > cell_h * tiles_w:
        box_h = cell_h
        box_w = max(1, int(round(cell_h * tiles_w / tiles_h)))
    else:
        box_w = cell_w
        box_h = max(1, int(round(cell_w * tiles_h / tiles_w)))
    box_w = min(cell_w, box_w)
    box_h = min(cell_h, box_h)
    left = (cell_w - box_w) // 2
    top = cell_h - box_h
    return left, top, box_w, box_h


def render_guide(settings: StructureSettings) -> Image.Image:
    cols, rows = frame_grid(settings.frames)
    image = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cell_w = ATLAS_SIZE // cols
    cell_h = ATLAS_SIZE // rows
    for row in range(rows):
        for col in range(cols):
            left, top, box_w, box_h = footprint_box(
                cell_w, cell_h, settings.width_tiles, settings.height_tiles
            )
            origin_x = col * cell_w + left
            origin_y = row * cell_h + top
            rect = (origin_x, origin_y, origin_x + box_w - 1, origin_y + box_h - 1)
            _draw_max_bounds(draw, rect)
            _draw_target_box(draw, rect, settings.size_percent)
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


def _draw_target_box(draw: ImageDraw.ImageDraw, rect: tuple[int, int, int, int], size_percent: int) -> None:
    """Bottom-centered box at the requested share of the footprint."""
    left, top, right, bottom = rect
    percent = clamp_size_percent(size_percent) / 100
    box_w = max(1, right - left)
    box_h = max(1, bottom - top)
    inner_w = max(8, int(round(box_w * percent)))
    inner_h = max(8, int(round(box_h * percent)))
    inner_left = left + (box_w - inner_w) // 2
    inner_top = bottom - inner_h
    draw.rectangle((inner_left, inner_top, inner_left + inner_w, inner_top + inner_h), outline=_GUIDE)


def clamp_size_percent(value: int) -> int:
    return min(100, max(30, int(value)))


def build_structure_prompt(settings: StructureSettings, *, has_reference: bool) -> str:
    cols, rows = frame_grid(settings.frames)
    subject = settings.subject.strip() or "small tree"
    lines = [
        "Paint a single top-down game prop on a transparent background.",
        f"The sheet is {cols} columns by {rows} rows. Every cell is the same size.",
        "Use one fixed top-down orthographic game camera. No perspective.",
        "Each cell contains the same object at the same size.",
        "The pale gray corner marks are the tile boundary, the largest area the object may use.",
        "The inner pale rectangle is the target size. Match the object to that rectangle.",
        f"The object should occupy about {clamp_size_percent(settings.size_percent)} percent of the tile area.",
        "Keep its natural proportions. Do not draw it larger or smaller than the inner rectangle.",
        "The base stands on the bottom line. Leave unused space transparent.",
        "Leave every pixel outside the corner marks fully transparent.",
        "Do not draw the marks, the rectangle, a floor, dirt, grass, a cast shadow, text, or labels.",
        f"The object is: {subject}.",
        f"The tile boundary is {settings.width_tiles} tiles across and {settings.height_tiles} tiles tall.",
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
    settings.size_percent = clamp_size_percent(settings.size_percent)
    if settings.block_mode not in {BLOCK_BASE, BLOCK_ALL, BLOCK_NONE}:
        settings.block_mode = BLOCK_BASE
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
    """Put every frame's base on the same bottom line and keep one shared height."""
    if not frames:
        return []
    box = frames[0].size
    measured: list[tuple[Image.Image, tuple[int, int, int, int] | None]] = []
    heights: list[int] = []
    for frame in frames:
        image = frame.convert("RGBA")
        if image.size != box:
            image = image.resize(box, Image.Resampling.LANCZOS)
        bbox = image.getbbox()
        measured.append((image, bbox))
        if bbox is not None:
            heights.append(bbox[3] - bbox[1])
    if not heights:
        return [image for image, _bbox in measured]
    target = sorted(heights)[len(heights) // 2]
    target = max(1, min(target, box[1] - 2))
    aligned: list[Image.Image] = []
    resample = Image.Resampling.NEAREST if max(box) <= 256 else Image.Resampling.LANCZOS
    for image, bbox in measured:
        canvas = Image.new("RGBA", box, (0, 0, 0, 0))
        if bbox is None:
            aligned.append(canvas)
            continue
        crop = image.crop(bbox)
        scale = target / max(1, crop.height)
        new_w = max(1, int(round(crop.width * scale)))
        new_h = target
        if new_w > box[0] - 2:
            fit = (box[0] - 2) / new_w
            new_w = max(1, int(round(new_w * fit)))
            new_h = max(1, int(round(new_h * fit)))
        resized = crop.resize((new_w, new_h), resample)
        left = (box[0] - new_w) // 2
        top = box[1] - new_h - 2
        canvas.paste(resized, (left, max(0, top)), resized)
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
    """Scale every frame so the object occupies the requested share of the footprint."""
    cols, rows = frame_grid(settings.frames)
    cells = slice_equal_grid(sheet, cols, rows)
    _left, _top, box_w, box_h = footprint_box(
        cells[0].width, cells[0].height, settings.width_tiles, settings.height_tiles
    )
    cleaned: list[Image.Image] = []
    boxes: list[tuple[int, int, int, int] | None] = []
    for cell in cells:
        image, _changed = remove_edge_background(cell.convert("RGBA"), 32)
        cleaned.append(image)
        boxes.append(image.getbbox())
    limit_w = max(1, box_w - 4)
    limit_h = max(1, box_h - 4)
    fits = [
        min(limit_w / max(1, bbox[2] - bbox[0]), limit_h / max(1, bbox[3] - bbox[1]))
        for bbox in boxes
        if bbox is not None
    ]
    portion = clamp_size_percent(settings.size_percent) / 100
    if fits:
        ordered = sorted(fits)
        scale = min(ordered[len(ordered) // 2] * portion, min(fits))
    else:
        scale = 1.0
    resample = Image.Resampling.NEAREST if max(box_w, box_h) <= 256 else Image.Resampling.LANCZOS
    frames: list[Image.Image] = []
    for image, bbox in zip(cleaned, boxes):
        canvas = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        if bbox is None:
            frames.append(canvas)
            continue
        crop = image.crop(bbox)
        resized = crop.resize(
            (max(1, int(round(crop.width * scale))), max(1, int(round(crop.height * scale)))),
            resample,
        )
        left = (box_w - resized.width) // 2
        top = box_h - resized.height - 2
        canvas.paste(resized, (left, max(0, top)), resized)
        frames.append(canvas)
    return frames


def content_scale_limit(frames: list[Image.Image]) -> float:
    """Largest multiplier that still keeps every frame inside its own canvas."""
    limits: list[float] = []
    for frame in frames:
        bbox = frame.getbbox()
        if bbox is None:
            continue
        width = max(1, bbox[2] - bbox[0])
        height = max(1, bbox[3] - bbox[1])
        box_w, box_h = frame.size
        limits.append(min((box_w - 4) / width, (box_h - 4) / height))
    return min(limits) if limits else 1.0


def scale_structure_frames(frames: list[Image.Image], scale: float) -> list[Image.Image]:
    """Resize the painted object inside each frame. The base stays on the bottom."""
    if not frames:
        return []
    scale = min(max(0.3, float(scale)), content_scale_limit(frames))
    scaled: list[Image.Image] = []
    for frame in frames:
        image = frame.convert("RGBA")
        canvas = Image.new("RGBA", image.size, (0, 0, 0, 0))
        bbox = image.getbbox()
        if bbox is None:
            scaled.append(canvas)
            continue
        crop = image.crop(bbox)
        new_w = max(1, int(round(crop.width * scale)))
        new_h = max(1, int(round(crop.height * scale)))
        resized = crop.resize((new_w, new_h), Image.Resampling.LANCZOS)
        left = (image.width - new_w) // 2
        top = image.height - new_h - 2
        canvas.paste(resized, (left, max(0, top)), resized)
        scaled.append(canvas)
    return scaled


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
        "size_percent": clamp_size_percent(settings.size_percent),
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
