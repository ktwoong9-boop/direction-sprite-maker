"""Front-view action loops: wave, laugh, sad, and dance."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image

from direction_sprite.config import AppConfig
from direction_sprite.generator import FrameFile, export_job_zip
from direction_sprite.layout import camera_prompt, cell_instruction, direction_by_code
from direction_sprite.openai_client import OpenAIError, edit_character_sheet
from direction_sprite.sheet import clean_sprite_sheet, place_rgba, slice_walk_cycle
from direction_sprite.walk import WALK_PHASES, align_to_feet, reference_height

CancelCheck = Callable[[], bool]
Log = Callable[[str], None]


@dataclass(frozen=True)
class ActionSpec:
    action_id: str
    label: str
    key: str
    motion: str


ACTIONS: tuple[ActionSpec, ...] = (
    ActionSpec(
        "wave",
        "인사",
        "1",
        "Wave hello toward the camera with one hand. "
        "Frame 1: the hand starts beside the hip. "
        "Frame 2: that hand is raised beside the head. "
        "Frame 3: the hand waves outward. "
        "Frame 4: the hand waves back toward the head. "
        "The other arm stays quiet. Feet stay planted.",
    ),
    ActionSpec(
        "laugh",
        "크게 웃기",
        "2",
        "Laugh out loud toward the camera. "
        "Frame 1: a growing smile. "
        "Frame 2: mouth wide open, eyes narrowed. "
        "Frame 3: the biggest laugh, shoulders lifted a little, hands near the chest. "
        "Frame 4: the laugh eases back toward the smile so the loop is smooth. "
        "Feet stay on the ground.",
    ),
    ActionSpec(
        "sad",
        "슬퍼하기",
        "3",
        "Look sad toward the camera. "
        "Frame 1: the smile fades and the head tips down a little. "
        "Frame 2: shoulders drop and the eyes look down. "
        "Frame 3: a small sorrowful sway. "
        "Frame 4: still sad, returning toward frame 1 so the loop is smooth. "
        "Feet stay planted. This is not crying with the whole body on the ground.",
    ),
    ActionSpec(
        "dance",
        "춤추기",
        "4",
        "A simple looping dance facing the camera. "
        "Frame 1: weight on the character's left foot, the right arm lifted. "
        "Frame 2: weight centered, arms passing the body. "
        "Frame 3: weight on the character's right foot, the left arm lifted. "
        "Frame 4: weight centered again so the loop returns to frame 1. "
        "Keep both feet near the same ground line.",
    ),
)

ACTION_BY_ID = {spec.action_id: spec for spec in ACTIONS}


@dataclass
class ActionResult:
    output_dir: Path
    clips: dict[str, list[Path]]
    labels: dict[str, str]
    errors: dict[str, str]
    sheets: dict[str, Path]


def build_action_prompt(spec: ActionSpec, camera: str, extra: str) -> str:
    facing = cell_instruction(direction_by_code(8)["S"], camera)
    lines = [
        "Create one looping 4-frame action of the character in the attached images.",
        "Keep the same identity, face, hair, outfit, colors, proportions, accessories, and art style.",
        "Lock the body proportions of Image 1 in every cell: the same head-to-body ratio, "
        "the same torso length, the same leg length, and the same limb thickness. "
        "Do not enlarge the head, shorten the legs, or turn the figure more chibi. "
        "If the figure must shrink to fit a cell, scale the whole body uniformly.",
        "Asymmetric costume details stay on the character's own left and right. Do not mirror the design.",
        camera_prompt(camera),
        f"Facing locked for every cell: {facing}",
        "Do not turn the body to a side or back view.",
        "Layout: a perfect 2 columns by 2 rows of equal cells, read left to right, top to bottom.",
        "The loop order is top-left, top-right, bottom-left, bottom-right, then back to top-left.",
        "No grid lines, borders, labels, numbers, arrows, floor, cast shadow, scenery, or text.",
        "The background of every cell is fully transparent.",
        "Full body in every cell, the same scale, feet on the same ground line.",
        "The chest stays on the same vertical center line in every cell. "
        "Only the limbs leave that line. Do not slide the torso left, right, up, or down.",
        spec.motion,
    ]
    note = extra.strip()
    if note:
        lines.append(
            "Additional user instructions. These must not override the facing, the 2 by 2 layout, "
            f"or the transparent background: {note}"
        )
    return "\n".join(lines)


def generate_actions(
    config: AppConfig,
    *,
    idle_frames: list[FrameFile],
    output_dir: Path,
    camera: str,
    extra: str,
    remove_background: bool,
    tolerance: int,
    only: set[str] | None,
    log: Log,
    should_cancel: CancelCheck | None = None,
) -> ActionResult:
    idle = {frame.code: _load_rgba(frame.path) for frame in idle_frames}
    if "S" not in idle:
        raise ValueError("정면(남) 그림이 없어 행동을 만들 수 없습니다.")
    standing_height = reference_height([idle["S"]])
    action_dir = output_dir / "actions"
    strip_dir = action_dir / "strips"
    frame_dir = action_dir / "frames"
    prompt_dir = action_dir / "prompts"
    for folder in (strip_dir, frame_dir, prompt_dir):
        folder.mkdir(parents=True, exist_ok=True)

    errors: dict[str, str] = {}
    targets = [spec for spec in ACTIONS if only is None or spec.action_id in only]
    for index, spec in enumerate(targets, start=1):
        if should_cancel and should_cancel():
            errors["cancelled"] = "남은 행동은 만들지 않고 멈췄습니다."
            log("행동 생성을 멈췄습니다.")
            break
        log(f"행동 {index}/{len(targets)}: {spec.label}")
        try:
            _generate_one(
                config,
                spec,
                camera=camera,
                extra=extra,
                idle_image=idle["S"],
                reference_path=output_dir / "reference.png",
                strip_dir=strip_dir,
                prompt_dir=prompt_dir,
                remove_background=remove_background,
                tolerance=tolerance,
            )
        except OpenAIError as exc:
            errors[spec.action_id] = str(exc)
            log(f"{spec.label} 실패: {exc}")
        except Exception as exc:
            errors[spec.action_id] = str(exc)
            log(f"{spec.label} 실패: {exc}")

    clips, labels, sheets = _publish(strip_dir, frame_dir, action_dir, standing_height, log, errors)
    _write_manifest(action_dir, clips, labels, errors)
    if clips:
        log(f"행동 시트 저장: {action_dir}")
    else:
        log("완성된 행동 시트가 없습니다.")
    _refresh_export(output_dir, log)
    return ActionResult(output_dir, clips, labels, errors, sheets)


def reclean_actions(
    output_dir: Path,
    *,
    idle_frames: list[FrameFile],
    remove_background: bool,
    tolerance: int,
    strength: str,
    log: Log,
) -> bool:
    """Clean every saved AI action original again and rebuild the action sheets. No image request."""
    action_dir = output_dir / "actions"
    strip_dir = action_dir / "strips"
    if not strip_dir.is_dir():
        return False
    cleaned = 0
    for spec in ACTIONS:
        raw_path = strip_dir / f"{spec.action_id}_raw.png"
        if not raw_path.is_file():
            continue
        with Image.open(raw_path) as source:
            sheet = clean_sprite_sheet(
                source,
                remove_background=remove_background,
                tolerance=tolerance,
                strength=strength,
            )
        destination = strip_dir / f"{spec.action_id}.png"
        temporary = destination.with_suffix(".tmp.png")
        temporary.write_bytes(_png_bytes(sheet))
        temporary.replace(destination)
        cleaned += 1
        log(f"행동 {spec.label}: 원본에서 다시 정리했습니다.")
    if not cleaned:
        return False
    front = [_load_rgba(frame.path) for frame in idle_frames if frame.code == "S"]
    errors: dict[str, str] = {}
    clips, labels, _sheets = _publish(
        strip_dir,
        action_dir / "frames",
        action_dir,
        reference_height(front),
        log,
        errors,
    )
    _write_manifest(action_dir, clips, labels, errors)
    return True


def _write_manifest(
    action_dir: Path,
    clips: dict[str, list[Path]],
    labels: dict[str, str],
    errors: dict[str, str],
) -> None:
    manifest = {
        "actions": {
            action_id: {"label": labels[action_id], "frames": [path.name for path in frames]}
            for action_id, frames in clips.items()
        },
        "errors": errors,
    }
    (action_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _generate_one(
    config: AppConfig,
    spec: ActionSpec,
    *,
    camera: str,
    extra: str,
    idle_image: Image.Image,
    reference_path: Path,
    strip_dir: Path,
    prompt_dir: Path,
    remove_background: bool,
    tolerance: int,
) -> None:
    prompt = build_action_prompt(spec, camera, extra)
    (prompt_dir / f"{spec.action_id}.txt").write_text(prompt, encoding="utf-8")
    images = [(f"idle_{spec.action_id}.png", _png_bytes(idle_image), "image/png")]
    if reference_path.is_file():
        images.append(("character.png", reference_path.read_bytes(), "image/png"))
    raw = edit_character_sheet(
        config.api_key,
        images=images,
        prompt=prompt,
        model=config.image_model,
        size=config.image_size,
        quality=config.image_quality,
    )
    sheet = clean_sprite_sheet(
        Image.open(BytesIO(raw)),
        remove_background=remove_background,
        tolerance=tolerance,
        strength=config.cleanup_strength,
    )
    destination = strip_dir / f"{spec.action_id}.png"
    temporary = destination.with_suffix(".tmp.png")
    temporary.write_bytes(_png_bytes(sheet))
    temporary.replace(destination)
    (strip_dir / f"{spec.action_id}_raw.png").write_bytes(raw)


def _publish(
    strip_dir: Path,
    frame_dir: Path,
    action_dir: Path,
    standing_height: int | None,
    log: Log,
    errors: dict[str, str],
) -> tuple[dict[str, list[Path]], dict[str, str], dict[str, Path]]:
    grouped: list[tuple[ActionSpec, list[Image.Image]]] = []
    for spec in ACTIONS:
        strip_path = strip_dir / f"{spec.action_id}.png"
        if not strip_path.is_file():
            continue
        try:
            grouped.append((spec, slice_walk_cycle(_load_rgba(strip_path))))
        except Exception as exc:
            errors[spec.action_id] = f"칸 나누기 실패: {exc}"
            log(f"{spec.label} 칸 나누기 실패: {exc}")
    clips: dict[str, list[Path]] = {}
    labels: dict[str, str] = {}
    sheets: dict[str, Path] = {}
    if grouped:
        flat = [frame for _spec, frames in grouped for frame in frames]
        groups = [index for index, (_spec, frames) in enumerate(grouped) for _frame in frames]
        placed, _size, _body = align_to_feet(flat, target_height=standing_height, scale_groups=groups)
        cursor = 0
        for spec, frames in grouped:
            row = placed[cursor : cursor + len(frames)]
            cursor += len(frames)
            saved: list[Path] = []
            for phase, image in enumerate(row, start=1):
                path = frame_dir / f"{spec.action_id}_{phase:02d}.png"
                image.save(path, format="PNG")
                saved.append(path)
            clips[spec.action_id] = saved
            labels[spec.action_id] = spec.label
            sheet = Image.new("RGBA", (row[0].width * WALK_PHASES, row[0].height), (0, 0, 0, 0))
            for index, image in enumerate(row):
                place_rgba(sheet, image, (index * image.width, 0))
            sheet_path = action_dir / f"{spec.action_id}_sheet.png"
            sheet.save(sheet_path, format="PNG")
            sheets[spec.action_id] = sheet_path
    for spec in ACTIONS:
        if spec.action_id in clips:
            continue
        paths = [frame_dir / f"{spec.action_id}_{phase:02d}.png" for phase in range(1, WALK_PHASES + 1)]
        if not all(path.is_file() for path in paths):
            continue
        clips[spec.action_id] = paths
        labels[spec.action_id] = spec.label
        sheet_path = action_dir / f"{spec.action_id}_sheet.png"
        if sheet_path.is_file():
            sheets[spec.action_id] = sheet_path
    return clips, labels, sheets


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
