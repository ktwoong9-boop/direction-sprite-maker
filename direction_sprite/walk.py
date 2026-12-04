"""Build a 4-frame walk cycle for each facing, then align the feet."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from direction_sprite.config import AppConfig
from direction_sprite.generator import FrameFile, export_job_zip
from direction_sprite.layout import Direction, camera_prompt, cell_instruction, walk_order
from direction_sprite.motion import PHASE_LABELS, WALK_PHASES
from direction_sprite.openai_client import OpenAIError, edit_character_sheet
from direction_sprite.sheet import remove_edge_background, slice_walk_cycle

FOOT_PAD = 4
MIN_SCALE = 0.2
MAX_SCALE = 5.0
CancelCheck = Callable[[], bool]
Log = Callable[[str], None]


@dataclass
class WalkFrame:
    code: str
    label: str
    phase: int
    phase_label: str
    path: Path


@dataclass
class WalkResult:
    output_dir: Path
    sheet_path: Path | None
    frames: list[WalkFrame]
    errors: dict[str, str]
    zip_path: Path | None
    count: int


def build_walk_prompt(direction: Direction, camera: str, extra: str, *, timed_by_front: bool) -> str:
    pose = cell_instruction(direction, camera)
    lines = [
        "Create one looping walk cycle of the character in the attached images.",
        "Keep the same identity, face, hair, outfit, colors, proportions, accessories, and art style.",
        "Asymmetric costume details stay on the character's own left and right. Do not mirror the design.",
        camera_prompt(camera),
        f"Facing locked for every cell: {pose}",
        "Do not turn the body toward another direction. Do not change the camera between cells.",
        "Layout: a perfect 2 columns by 2 rows of equal cells, read left to right, top to bottom.",
        "No grid lines, borders, labels, numbers, arrows, floor, cast shadow, scenery, or text.",
        "The background of every cell is fully transparent.",
        "Full body in every cell, the same scale, feet on the same ground line, head top at the same height.",
        "This is a walk, not a jump. The body stays at nearly the same height.",
        "Cell order is one loop: top-left, top-right, bottom-left, bottom-right, then back to top-left.",
        "- Top-left: contact pose. The character's own left foot is forward, the right foot is back, "
        "and the right arm swings forward.",
        "- Top-right: passing pose. Both feet are together under the hips and the arms are near the sides.",
        "- Bottom-left: contact pose. The character's own right foot is forward, the left foot is back, "
        "and the left arm swings forward.",
        "- Bottom-right: passing pose. Both feet are together under the hips and the other arm is slightly forward.",
        "The two contact poses are opposite steps of the same walk, not a copied frame and not a mirrored outfit.",
    ]
    if timed_by_front:
        lines.append(
            "Image 1 is the character already facing the correct direction. "
            "Image 2 is a front-view walk cycle used only as the foot-timing guide. "
            "Match Image 2's four phases in the same cell order, but do not copy Image 2's facing."
        )
    else:
        lines.append(
            "Image 1 is the standing front view to animate. "
            "If Image 2 is present, it is the same character and only reinforces identity."
        )
    note = extra.strip()
    if note:
        lines.append(
            "Additional user instructions. These must not override the 2 by 2 layout, "
            f"the phase order, the facing, or the transparent background: {note}"
        )
    return "\n".join(lines)


def reference_height(frames: list[Image.Image]) -> int | None:
    """Median torso height. Raised arms do not count, so actions stay the standing size."""
    heights = [height for frame in frames if (height := _body_height(frame)) > 0]
    if not heights:
        return None
    return sorted(heights)[len(heights) // 2]


def match_clips(
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
) -> tuple[dict[str, Image.Image], dict[str, list[Image.Image]], tuple[int, int]]:
    """Put standing and walking frames on one cell, at the standing body's height."""
    idle_out, walk_out, _actions, cell, _body = match_all(idle, walk, {})
    return idle_out, walk_out, cell


def match_all(
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
    actions: dict[str, list[Image.Image]],
) -> tuple[
    dict[str, Image.Image],
    dict[str, list[Image.Image]],
    dict[str, list[Image.Image]],
    tuple[int, int],
    int,
]:
    """Match standing, walking, and action frames to the standing body height."""
    sequence: list[Image.Image] = []
    marks: list[tuple[str, str]] = []
    groups: list[int] = []
    group_id = 0
    for code, image in idle.items():
        marks.append(("idle", code))
        sequence.append(image)
        groups.append(group_id)
        group_id += 1
        frames = walk.get(code) or []
        if len(frames) == WALK_PHASES:
            for frame in frames:
                marks.append(("walk", code))
                sequence.append(frame)
                groups.append(group_id)
            group_id += 1
    for action_id, frames in actions.items():
        if len(frames) != WALK_PHASES:
            continue
        for frame in frames:
            marks.append(("action", action_id))
            sequence.append(frame)
            groups.append(group_id)
        group_id += 1
    if not sequence:
        return {}, {}, {}, (1, 1), 1
    target = reference_height(list(idle.values())) or reference_height(sequence)
    placed, cell, body_height = align_to_feet(sequence, target_height=target, scale_groups=groups)
    idle_out: dict[str, Image.Image] = {}
    walk_out: dict[str, list[Image.Image]] = {}
    action_out: dict[str, list[Image.Image]] = {}
    for (kind, code), image in zip(marks, placed):
        if kind == "idle":
            idle_out[code] = image
        elif kind == "walk":
            walk_out.setdefault(code, []).append(image)
        else:
            action_out.setdefault(code, []).append(image)
    return idle_out, walk_out, action_out, cell, body_height


def align_to_feet(
    frames: list[Image.Image],
    target_height: int | None = None,
    scale_groups: list[int] | None = None,
) -> tuple[list[Image.Image], tuple[int, int], int]:
    """Scale sprites to one torso height and pin the chest and the feet.

    The chest, not the outer silhouette, stays on the cell center. An arm
    waving to one side therefore does not drag the body with it. Frames that
    share a scale group keep one scale, so a nod or a step is not resized away.
    """
    if not frames:
        blank = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        return [blank], (32, 32), 32
    resample = (
        Image.Resampling.NEAREST
        if max(max(frame.size) for frame in frames) <= 256
        else Image.Resampling.LANCZOS
    )
    crops: list[Image.Image | None] = []
    metrics: list[tuple[int, int] | None] = []
    for frame in frames:
        box = _opaque_bbox(frame)
        if box is None:
            crops.append(None)
            metrics.append(None)
            continue
        crop = frame.crop(box)
        crops.append(crop)
        metrics.append(_body_metrics(crop))
    body_heights = [item[1] for item in metrics if item is not None]
    if not body_heights:
        size = frames[0].size
        return [Image.new("RGBA", size, (0, 0, 0, 0)) for _ in frames], size, max(1, size[1])

    target = target_height or sorted(body_heights)[len(body_heights) // 2]
    group_scale = _group_scales(metrics, scale_groups, target)
    fitted: list[Image.Image | None] = []
    placed_metrics: list[tuple[int, int, int] | None] = []
    for index, crop in enumerate(crops):
        if crop is None or metrics[index] is None or crop.height <= 0:
            fitted.append(None)
            placed_metrics.append(None)
            continue
        scale = group_scale[index]
        if abs(scale - 1) > 0.02:
            crop = crop.resize(
                (max(1, round(crop.width * scale)), max(1, round(crop.height * scale))),
                resample,
            )
        core_x, _body_height = _body_metrics(crop)
        fitted.append(crop)
        placed_metrics.append((core_x, crop.height, crop.width))

    usable = [item for item in placed_metrics if item is not None]
    left_room = max(item[0] for item in usable)
    right_room = max(item[2] - item[0] for item in usable)
    side = max(left_room, right_room) + FOOT_PAD
    anchor_x = side
    cell_w = side * 2
    above = max(item[1] for item in usable)
    cell_h = above + FOOT_PAD * 2
    ground = cell_h - FOOT_PAD
    placed: list[Image.Image] = []
    for crop, item in zip(fitted, placed_metrics):
        canvas = Image.new("RGBA", (cell_w, cell_h), (0, 0, 0, 0))
        if crop is not None and item is not None:
            core_x, foot_y, _width = item
            canvas.paste(crop, (anchor_x - core_x, ground - foot_y), crop)
        placed.append(canvas)
    return placed, (cell_w, cell_h), target


def _group_scales(
    metrics: list[tuple[int, int] | None],
    scale_groups: list[int] | None,
    target: int,
) -> list[float]:
    buckets: dict[int, list[int]] = {}
    group_ids: list[int] = []
    for index, item in enumerate(metrics):
        group_id = scale_groups[index] if scale_groups and index < len(scale_groups) else index
        group_ids.append(group_id)
        if item is not None:
            buckets.setdefault(group_id, []).append(item[1])
    chosen: dict[int, float] = {}
    for group_id, heights in buckets.items():
        median = sorted(heights)[len(heights) // 2]
        chosen[group_id] = min(MAX_SCALE, max(MIN_SCALE, target / max(1, median)))
    return [chosen.get(group_id, 1.0) for group_id in group_ids]


def generate_walk(
    config: AppConfig,
    *,
    idle_frames: list[FrameFile],
    output_dir: Path,
    count: int,
    camera: str,
    extra: str,
    remove_background: bool,
    tolerance: int,
    only: set[str] | None,
    log: Log,
    should_cancel: CancelCheck | None = None,
) -> WalkResult:
    order = walk_order(count)
    idle = {frame.code: _load_rgba(frame.path) for frame in idle_frames}
    missing = [direction.label for direction in order if direction.code not in idle]
    if missing:
        raise ValueError(f"서 있는 그림이 없습니다: {', '.join(missing)}")

    walk_dir = output_dir / "walk"
    strip_dir = walk_dir / "strips"
    prompt_dir = walk_dir / "prompts"
    frame_dir = walk_dir / "frames"
    for folder in (strip_dir, prompt_dir, frame_dir):
        folder.mkdir(parents=True, exist_ok=True)

    errors: dict[str, str] = {}
    cancelled = False
    targets = [direction for direction in order if only is None or direction.code in only]
    total = len(targets)
    for index, direction in enumerate(targets, start=1):
        if should_cancel and should_cancel():
            cancelled = True
            errors["cancelled"] = "남은 방향은 만들지 않고 멈췄습니다."
            log("걷기 생성을 멈췄습니다.")
            break
        if direction.code != "S" and not (strip_dir / "S.png").exists():
            errors[direction.code] = "정면 걷기 시트가 없어 만들지 않았습니다."
            log(f"{direction.label}: 정면 걷기가 먼저 필요합니다.")
            continue
        if direction.code == "S" and any(
            (strip_dir / f"{other.code}.png").is_file() for other in order if other.code != "S"
        ):
            log("정면 걸음을 다시 만들면 다른 방향과 발 타이밍이 어긋날 수 있습니다.")
        log(f"걷기 {index}/{total}: {direction.label} ({direction.code})")
        try:
            _generate_direction(
                config,
                direction,
                camera=camera,
                extra=extra,
                idle_image=idle[direction.code],
                reference_path=output_dir / "reference.png",
                front_strip=strip_dir / "S.png",
                strip_dir=strip_dir,
                prompt_dir=prompt_dir,
                remove_background=remove_background,
                tolerance=tolerance,
            )
        except OpenAIError as exc:
            errors[direction.code] = str(exc)
            log(f"{direction.label} 실패: {exc}")
        except Exception as exc:
            errors[direction.code] = str(exc)
            log(f"{direction.label} 실패: {exc}")

    standing_height = reference_height(list(idle.values()))
    if standing_height:
        log(f"걷기 그림의 키를 서 있는 그림({standing_height}px)에 맞춥니다.")
    frames, sheet_path = _publish(
        order,
        strip_dir,
        frame_dir,
        walk_dir,
        log,
        errors,
        standing_height,
    )
    zip_path = _write_walk_zip(walk_dir, sheet_path, frames) if sheet_path else None
    manifest = {
        "directions": count,
        "camera": camera,
        "phases": list(PHASE_LABELS),
        "cancelled": cancelled,
        "errors": errors,
        "frames": [
            {
                "code": frame.code,
                "label": frame.label,
                "phase": frame.phase,
                "phase_label": frame.phase_label,
                "file": frame.path.name,
            }
            for frame in frames
        ],
    }
    (walk_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if sheet_path:
        log(f"걷기 시트 저장: {sheet_path}")
    else:
        log("완성된 걷기 시트가 없습니다.")
    _refresh_export(output_dir, log)
    return WalkResult(output_dir, sheet_path, frames, errors, zip_path, count)


def _generate_direction(
    config: AppConfig,
    direction: Direction,
    *,
    camera: str,
    extra: str,
    idle_image: Image.Image,
    reference_path: Path,
    front_strip: Path,
    strip_dir: Path,
    prompt_dir: Path,
    remove_background: bool,
    tolerance: int,
) -> None:
    timed_by_front = direction.code != "S"
    prompt = build_walk_prompt(direction, camera, extra, timed_by_front=timed_by_front)
    (prompt_dir / f"{direction.code}.txt").write_text(prompt, encoding="utf-8")
    images = [(f"idle_{direction.code}.png", _png_bytes(idle_image), "image/png")]
    if timed_by_front:
        images.append(("front_walk.png", front_strip.read_bytes(), "image/png"))
    elif reference_path.is_file():
        images.append(("character.png", reference_path.read_bytes(), "image/png"))
    raw = edit_character_sheet(
        config.api_key,
        images=images,
        prompt=prompt,
        model=config.image_model,
        size=config.image_size,
        quality=config.image_quality,
    )
    cleaned = _clean_sheet(raw, remove_background, tolerance)
    destination = strip_dir / f"{direction.code}.png"
    temporary = destination.with_suffix(".tmp.png")
    temporary.write_bytes(_png_bytes(cleaned))
    temporary.replace(destination)
    (strip_dir / f"{direction.code}_raw.png").write_bytes(raw)


def _publish(
    order: tuple[Direction, ...],
    strip_dir: Path,
    frame_dir: Path,
    walk_dir: Path,
    log: Log,
    errors: dict[str, str],
    standing_height: int | None = None,
) -> tuple[list[WalkFrame], Path | None]:
    grouped: list[tuple[Direction, list[Image.Image]]] = []
    for direction in order:
        strip_path = strip_dir / f"{direction.code}.png"
        if not strip_path.is_file():
            continue
        try:
            grouped.append((direction, slice_walk_cycle(_load_rgba(strip_path))))
        except Exception as exc:
            errors[direction.code] = f"칸 나누기 실패: {exc}"
            log(f"{direction.label} 칸 나누기 실패: {exc}")
    if not grouped:
        return [], None

    flat = [frame for _direction, frames in grouped for frame in frames]
    groups: list[int] = []
    for index, (_direction, frames) in enumerate(grouped):
        groups.extend([index] * len(frames))
    placed, _size, _body = align_to_feet(flat, target_height=standing_height, scale_groups=groups)
    for old in frame_dir.glob("*.png"):
        old.unlink()
    cursor = 0
    rows: list[list[Image.Image]] = []
    saved: list[WalkFrame] = []
    for direction, frames in grouped:
        row = placed[cursor : cursor + len(frames)]
        cursor += len(frames)
        rows.append(row)
        for phase, image in enumerate(row, start=1):
            path = frame_dir / f"{direction.code}_{phase:02d}.png"
            image.save(path, format="PNG")
            saved.append(
                WalkFrame(direction.code, direction.label, phase, PHASE_LABELS[phase - 1], path)
            )
    sheet = _assemble(rows)
    sheet_path = walk_dir / "walk_sheet.png"
    sheet.save(sheet_path, format="PNG")
    return saved, sheet_path


def _assemble(rows: list[list[Image.Image]]) -> Image.Image:
    cell_w, cell_h = rows[0][0].size
    sheet = Image.new("RGBA", (cell_w * WALK_PHASES, cell_h * len(rows)), (0, 0, 0, 0))
    for row_index, row in enumerate(rows):
        for col_index, frame in enumerate(row):
            sheet.paste(frame, (col_index * cell_w, row_index * cell_h), frame)
    return sheet


def _write_walk_zip(walk_dir: Path, sheet_path: Path, frames: list[WalkFrame]) -> Path:
    zip_path = walk_dir / "walk_sheet.zip"
    with ZipFile(zip_path, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(sheet_path, arcname="walk_sheet.png")
        for frame in frames:
            archive.write(frame.path, arcname=f"frames/{frame.path.name}")
    return zip_path


def _clean_sheet(raw: bytes, remove_background: bool, tolerance: int) -> Image.Image:
    sheet = Image.open(BytesIO(raw)).convert("RGBA")
    if not remove_background:
        return sheet
    cleaned, _changed = remove_edge_background(sheet, tolerance)
    return cleaned


def _refresh_export(output_dir: Path, log: Log) -> None:
    try:
        names = export_job_zip(output_dir, output_dir / "sprites.zip")
    except (OSError, ValueError) as exc:
        log(f"전체 ZIP 저장 실패: {exc}")
        return
    log(f"전체 ZIP 저장: sprites.zip ({len(names)}개 파일)")


def _png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image


def _content_height(image: Image.Image) -> int:
    box = _opaque_bbox(image)
    if box is None:
        return 0
    return box[3] - box[1]


def _body_height(image: Image.Image) -> int:
    box = _opaque_bbox(image)
    if box is None:
        return 0
    _core_x, height = _body_metrics(image.crop(box))
    return height


def _body_metrics(crop: Image.Image) -> tuple[int, int]:
    """Torso x and head-to-feet height, ignoring limbs that stick out from the body."""
    width, height = crop.size
    if width <= 0 or height <= 0:
        return 0, 1
    pixels = crop.getchannel("A").load()
    top = int(height * 0.30)
    bottom = int(height * 0.75)
    if bottom <= top:
        top, bottom = 0, height
    counts = [0] * width
    for y in range(top, bottom):
        for x in range(width):
            if pixels[x, y] >= 16:
                counts[x] += 1
    peak = max(counts) if counts else 0
    if peak <= 0:
        return width // 2, max(1, height)
    # The chest covers the whole torso band. An outstretched arm covers only a few rows.
    xs = [x for x, count in enumerate(counts) if count >= max(1, int(peak * 0.65))]
    core_x = xs[len(xs) // 2]
    band = max(1, int(width * 0.14))
    x0 = max(0, core_x - band)
    x1 = min(width, core_x + band + 1)
    rows = [y for y in range(height) if any(pixels[x, y] >= 16 for x in range(x0, x1))]
    if not rows:
        return core_x, max(1, height)
    return core_x, max(1, rows[-1] - rows[0] + 1)


def _opaque_bbox(image: Image.Image) -> tuple[int, int, int, int] | None:
    alpha = image.getchannel("A")
    mask = alpha.point(lambda value: 255 if value >= 16 else 0)
    return mask.getbbox()
