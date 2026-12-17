"""Build the turnaround prompt and save a sliced sprite sheet."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from direction_sprite.config import AppConfig
from direction_sprite.layout import camera_label, camera_prompt, cell_instruction, directions_for, grid_shape
from direction_sprite.openai_client import edit_character_sheet
from direction_sprite.sheet import CLEAN_LABELS, clean_sprite_sheet, prepare_reference, slice_sheet

MOTION_FOLDERS = ("walk", "run", "jump", "attack", "special")


@dataclass
class FrameFile:
    index: int
    code: str
    label: str
    path: Path


@dataclass
class GenerationResult:
    output_dir: Path
    sheet_path: Path
    frames: list[FrameFile]
    zip_path: Path
    prompt: str
    count: int
    camera: str


def build_prompt(count: int, camera: str, extra: str) -> str:
    cols, rows = grid_shape(count)
    lines = [
        "Edit the attached character reference into one game-ready turnaround sprite sheet.",
        "The reference image is the only character. Keep the same identity, face, hair, "
        "outfit, colors, proportions, accessories, and art style.",
        "Lock the reference's body proportions in every cell: the same head-to-body ratio, "
        "the same torso length, the same leg length, and the same limb thickness. "
        "Do not enlarge the head, shorten the legs, or turn the figure more chibi. "
        "If a view must shrink to fit a cell, scale the whole body uniformly.",
        "Do not redesign, age, or re-costume the character. Asymmetric details stay on "
        "the character's own left and right as the body turns. Do not mirror the design.",
        camera_prompt(camera),
        "Pose: the same neutral standing idle in every cell. Full body visible, same scale, "
        "centered, with the feet on the same ground line inside each cell.",
        f"Layout: one square image divided into a perfect {cols} by {rows} grid of equal cells.",
        "No grid lines, borders, labels, numbers, arrows, floor, shadow blob, scenery, or text.",
        "Background of every cell, including gaps around the character, is fully transparent.",
    ]
    if count == 8:
        lines.append("The exact center cell is completely empty and fully transparent.")
    lines.append("Cell contents, row by row from the top, left to right:")
    for direction in directions_for(count):
        lines.append(
            f"- Row {direction.row + 1}, column {direction.col + 1}: "
            f"{cell_instruction(direction, camera)}"
        )
    lines.append(
        "Each character fills about 80 percent of the cell height, with a small even margin. "
        "Keep every view readable as the same person from that direction."
    )
    note = extra.strip()
    if note:
        lines.append(
            "Additional user instructions. These must not override the grid, the empty cells, "
            f"the transparent background, or the character identity: {note}"
        )
    return "\n".join(lines)


def generate_sheet(
    config: AppConfig,
    *,
    reference_path: Path,
    count: int,
    camera: str,
    extra: str,
    remove_background: bool,
    tolerance: int,
    log,
) -> GenerationResult:
    prompt = build_prompt(count, camera, extra)
    log("참조 이미지를 준비하는 중...")
    image_bytes, mime_type = prepare_reference(reference_path)
    log(
        f"OpenAI 이미지 편집 요청 ({config.image_model}, {config.image_size}, {config.image_quality}). "
        "1분 안팎 걸릴 수 있습니다."
    )
    raw = edit_character_sheet(
        config.api_key,
        image_bytes=image_bytes,
        mime_type=mime_type,
        prompt=prompt,
        model=config.image_model,
        size=config.image_size,
        quality=config.image_quality,
    )
    output_dir = _make_output_dir(config)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "reference.png").write_bytes(image_bytes)
    (output_dir / "sheet_raw.png").write_bytes(raw)
    (output_dir / "prompt.txt").write_text(prompt, encoding="utf-8")

    strength = config.cleanup_strength
    if remove_background:
        log(f"배경, 남은 얼룩, 흰 테두리를 정리하는 중... (강도: {CLEAN_LABELS.get(strength, strength)})")
    sheet_path, frames, zip_path = _write_sheet(
        output_dir,
        Image.open(BytesIO(raw)),
        count,
        remove_background=remove_background,
        tolerance=tolerance,
        strength=strength,
        log=log,
    )

    manifest = {
        "directions": count,
        "camera": camera,
        "camera_label": camera_label(camera),
        "grid": f"{grid_shape(count)[0]}x{grid_shape(count)[1]}",
        "background_removed": remove_background,
        "cleanup": strength,
        "model": config.image_model,
        "size": config.image_size,
        "quality": config.image_quality,
        "frames": [
            {"index": frame.index, "code": frame.code, "label": frame.label, "file": frame.path.name}
            for frame in frames
        ],
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _refresh_bundle(output_dir, log)
    log(f"저장 완료: {output_dir}")
    return GenerationResult(output_dir, sheet_path, frames, zip_path, prompt, count, camera)


def reclean_sheet(
    output_dir: Path,
    *,
    remove_background: bool,
    tolerance: int,
    strength: str,
    log,
) -> bool:
    """Clean the saved AI original again and rewrite the standing sheet. No image request."""
    raw_path = output_dir / "sheet_raw.png"
    manifest_path = output_dir / "manifest.json"
    if not raw_path.is_file() or not manifest_path.is_file():
        log("서 있는 시트의 원본(sheet_raw.png)이 없어 건너뜁니다.")
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    count = int(manifest.get("directions") or 8)
    with Image.open(raw_path) as source:
        raw = source.convert("RGBA")
    _sheet_path, frames, _zip_path = _write_sheet(
        output_dir,
        raw,
        count,
        remove_background=remove_background,
        tolerance=tolerance,
        strength=strength,
        log=log,
    )
    manifest["background_removed"] = remove_background
    manifest["cleanup"] = strength
    manifest["frames"] = [
        {"index": frame.index, "code": frame.code, "label": frame.label, "file": frame.path.name}
        for frame in frames
    ]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def _write_sheet(
    output_dir: Path,
    raw: Image.Image,
    count: int,
    *,
    remove_background: bool,
    tolerance: int,
    strength: str,
    log,
) -> tuple[Path, list[FrameFile], Path]:
    sheet = clean_sprite_sheet(
        raw,
        remove_background=remove_background,
        tolerance=tolerance,
        strength=strength,
    )
    sheet_path = output_dir / "sheet.png"
    sheet.save(sheet_path, format="PNG")

    frames_dir = output_dir / "frames"
    frames_dir.mkdir(exist_ok=True)
    frames: list[FrameFile] = []
    for index, (direction, frame) in enumerate(slice_sheet(sheet, count), start=1):
        filename = f"frame_{index:02d}_{direction.code}.png"
        path = frames_dir / filename
        frame.save(path, format="PNG")
        frames.append(FrameFile(index, direction.code, direction.label, path))
        log(f"프레임 {index}: {direction.label} ({direction.code})")
    zip_path = output_dir / "sprite_sheet.zip"
    _write_zip(zip_path, sheet_path, frames)
    return sheet_path, frames, zip_path


def _refresh_bundle(output_dir: Path, log) -> None:
    try:
        names = export_job_zip(output_dir, output_dir / "sprites.zip")
    except (OSError, ValueError) as exc:
        log(f"전체 ZIP 저장 실패: {exc}")
        return
    log(f"전체 ZIP 저장: sprites.zip ({len(names)}개 파일)")


def _make_output_dir(config: AppConfig) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return config.resolved_output_dir() / stamp


def _write_zip(zip_path: Path, sheet_path: Path, frames: list[FrameFile]) -> None:
    with ZipFile(zip_path, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(sheet_path, arcname="sheet.png")
        for frame in frames:
            archive.write(frame.path, arcname=f"frames/{frame.path.name}")


def export_job_zip(output_dir: Path, destination: Path) -> list[str]:
    """Pack the standing sheet, walk cycle, and action sheets into one zip."""
    entries = _export_entries(output_dir)
    if not entries:
        raise ValueError("저장할 시트가 없습니다.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
        for path, arcname in entries:
            archive.write(path, arcname=arcname)
    temporary.replace(destination)
    return [arcname for _path, arcname in entries]


def _export_entries(output_dir: Path) -> list[tuple[Path, str]]:
    entries: list[tuple[Path, str]] = []

    def add(path: Path, arcname: str) -> None:
        if path.is_file():
            entries.append((path, arcname))

    def add_pngs(folder: Path, prefix: str) -> None:
        if not folder.is_dir():
            return
        for path in sorted(folder.glob("*.png")):
            add(path, f"{prefix}{path.name}")

    add(output_dir / "manifest.json", "manifest.json")
    add(output_dir / "sheet.png", "sheet.png")
    add_pngs(output_dir / "frames", "frames/")
    for kind in MOTION_FOLDERS:
        add(output_dir / kind / "manifest.json", f"{kind}/manifest.json")
        add(output_dir / kind / f"{kind}_sheet.png", f"{kind}/{kind}_sheet.png")
        add_pngs(output_dir / kind / "frames", f"{kind}/frames/")
    add(output_dir / "actions" / "manifest.json", "actions/manifest.json")
    for path in sorted((output_dir / "actions").glob("*_sheet.png")) if (output_dir / "actions").is_dir() else []:
        add(path, f"actions/{path.name}")
    add_pngs(output_dir / "actions" / "frames", "actions/frames/")
    return entries
