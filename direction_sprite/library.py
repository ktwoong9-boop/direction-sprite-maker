"""Save a finished character by name and load it back onto the field."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image

from direction_sprite.actions import ACTION_BY_ID
from direction_sprite.config import APP_DIR
from direction_sprite.layout import camera_label, directions_for, grid_shape, walk_order
from direction_sprite.sheet import place_rgba
from direction_sprite.walk import MOTIONS, match_motions

CHARACTERS_DIR = APP_DIR / "characters"
EXTRA_MOTIONS = ("run", "jump", "attack", "special")
_INVALID = set('\\/:*?"<>|')


@dataclass
class SavedCharacter:
    name: str
    count: int
    camera: str
    labels: dict[str, str]
    idle: dict[str, Image.Image]
    walk: dict[str, list[Image.Image]]
    actions: dict[str, list[Image.Image]] = field(default_factory=dict)
    motions: dict[str, dict[str, list[Image.Image]]] = field(default_factory=dict)


def list_characters() -> list[str]:
    root = characters_dir()
    names: list[str] = []
    for folder in root.iterdir():
        manifest_path = folder / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = str(data.get("name") or folder.name).strip()
        if name:
            names.append(name)
    return sorted(names)


def character_exists(name: str) -> bool:
    return _folder_for(name) is not None


def save_character(
    name: str,
    *,
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
    labels: dict[str, str],
    count: int,
    camera: str,
    actions: dict[str, list[Image.Image]] | None = None,
    motions: dict[str, dict[str, list[Image.Image]]] | None = None,
) -> Path:
    display_name = name.strip()
    if not display_name:
        raise ValueError("캐릭터 이름을 입력하세요.")
    if not idle:
        raise ValueError("저장할 방향 시트가 없습니다.")
    clips = {"walk": walk, **{kind: frames for kind, frames in (motions or {}).items() if kind != "walk"}}
    matched_idle, matched_motions, matched_actions, _cell, _body = match_motions(idle, clips, actions or {})
    matched_walk = matched_motions.get("walk", {})
    folder = _folder_for(display_name) or (characters_dir() / _safe_folder(display_name))
    _require_inside(folder)
    if folder.exists():
        shutil.rmtree(folder)
    idle_dir = folder / "idle"
    walk_dir = folder / "walk"
    idle_dir.mkdir(parents=True)
    walk_dir.mkdir(parents=True)

    idle_files: dict[str, str] = {}
    for code, image in matched_idle.items():
        relative = f"idle/{code}.png"
        image.save(folder / relative, format="PNG")
        idle_files[code] = relative
    sheets: dict[str, str] = {}
    idle_sheet = _save_idle_sheet(folder, matched_idle, count)
    if idle_sheet is not None:
        sheets["idle"] = idle_sheet
    walk_files: dict[str, list[str]] = {}
    for code, frames in matched_walk.items():
        relatives: list[str] = []
        for index, image in enumerate(frames, start=1):
            relative = f"walk/{code}_{index:02d}.png"
            image.save(folder / relative, format="PNG")
            relatives.append(relative)
        walk_files[code] = relatives
    walk_sheet = _save_motion_sheet(folder, "walk", matched_walk, count)
    if walk_sheet is not None:
        sheets["walk"] = walk_sheet
    motion_files: dict[str, dict[str, list[str]]] = {}
    for kind in EXTRA_MOTIONS:
        clips_for_kind = matched_motions.get(kind) or {}
        if not clips_for_kind:
            continue
        (folder / kind).mkdir(parents=True, exist_ok=True)
        files: dict[str, list[str]] = {}
        for code, frames in clips_for_kind.items():
            relatives = []
            for index, image in enumerate(frames, start=1):
                relative = f"{kind}/{code}_{index:02d}.png"
                image.save(folder / relative, format="PNG")
                relatives.append(relative)
            files[code] = relatives
        motion_files[kind] = files
        motion_sheet = _save_motion_sheet(folder, kind, clips_for_kind, count)
        if motion_sheet is not None:
            sheets[kind] = motion_sheet
    action_dir = folder / "actions"
    action_dir.mkdir(parents=True, exist_ok=True)
    action_files: dict[str, dict[str, object]] = {}
    for action_id, frames in matched_actions.items():
        relatives = []
        for index, image in enumerate(frames, start=1):
            relative = f"actions/{action_id}_{index:02d}.png"
            image.save(folder / relative, format="PNG")
            relatives.append(relative)
        sheet_name = _save_action_sheet(folder, action_id, frames)
        entry: dict[str, object] = {
            "label": ACTION_BY_ID[action_id].label if action_id in ACTION_BY_ID else action_id,
            "frames": relatives,
        }
        if sheet_name is not None:
            entry["sheet"] = sheet_name
        action_files[action_id] = entry

    manifest = {
        "name": display_name,
        "count": count,
        "camera": camera,
        "labels": labels,
        "idle": idle_files,
        "walk": walk_files,
        **motion_files,
        "actions": action_files,
        "sheets": sheets,
    }
    (folder / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return folder


def load_character(name: str) -> SavedCharacter:
    folder = _folder_for(name)
    if folder is None:
        raise ValueError(f"저장된 캐릭터를 찾지 못했습니다: {name}")
    data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    idle = {
        code: _load_rgba(folder / relative)
        for code, relative in (data.get("idle") or {}).items()
    }
    walk = {
        code: [_load_rgba(folder / relative) for relative in relatives]
        for code, relatives in (data.get("walk") or {}).items()
    }
    labels = {str(code): str(label) for code, label in (data.get("labels") or {}).items()}
    saved_actions: dict[str, list[Image.Image]] = {}
    for action_id, item in (data.get("actions") or {}).items():
        relatives = item.get("frames") if isinstance(item, dict) else item
        frames = [_load_rgba(folder / relative) for relative in relatives or [] if (folder / relative).is_file()]
        if frames:
            saved_actions[str(action_id)] = frames
    motions: dict[str, dict[str, list[Image.Image]]] = {}
    for kind in EXTRA_MOTIONS:
        clips: dict[str, list[Image.Image]] = {}
        for code, relatives in (data.get(kind) or {}).items():
            frames = [_load_rgba(folder / relative) for relative in relatives if (folder / relative).is_file()]
            if frames:
                clips[str(code)] = frames
        if clips:
            motions[kind] = clips
    count = int(data.get("count") or (8 if "SW" in idle else 4))
    return SavedCharacter(
        name=str(data.get("name") or name),
        count=count,
        camera=str(data.get("camera") or ""),
        labels=labels,
        idle=idle,
        walk=walk,
        actions=saved_actions,
        motions=motions,
    )


def stage_character_for_edit(name: str, output_root: Path) -> Path:
    """Copy a saved character into a new output job so the sheet tab can edit it."""
    character = load_character(name)
    if not character.idle:
        raise ValueError("서 있는 방향 그림이 없어 시트로 불러올 수 없습니다.")
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = root / stamp
    suffix = 1
    while folder.exists():
        folder = root / f"{stamp}_{suffix:02d}"
        suffix += 1
    folder.mkdir(parents=True)

    camera = character.camera or "side"
    count = character.count
    order = directions_for(count)
    frame_dir = folder / "frames"
    frame_dir.mkdir()
    frame_entries: list[dict[str, object]] = []
    for index, direction in enumerate(order, start=1):
        image = character.idle.get(direction.code)
        if image is None:
            continue
        filename = f"{index:02d}_{direction.code}.png"
        image.save(frame_dir / filename, format="PNG")
        label = character.labels.get(direction.code) or direction.label
        frame_entries.append(
            {"index": index, "code": direction.code, "label": label, "file": filename}
        )
    if not frame_entries:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError("서 있는 방향 그림이 없어 시트로 불러올 수 없습니다.")

    _save_idle_sheet(folder, character.idle, count)
    front = character.idle.get("S") or next(iter(character.idle.values()))
    front.save(folder / "reference.png", format="PNG")
    (folder / "prompt.txt").write_text(
        f"편집용으로 불러온 캐릭터: {character.name}\n",
        encoding="utf-8",
    )
    cols, rows = grid_shape(count)
    try:
        cam_label = camera_label(camera)
    except ValueError:
        cam_label = camera or "시점"
    (folder / "manifest.json").write_text(
        json.dumps(
            {
                "directions": count,
                "camera": camera,
                "camera_label": cam_label,
                "grid": f"{cols}x{rows}",
                "character": character.name,
                "staged_from": "character",
                "frames": frame_entries,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    motion_clips = {"walk": character.walk, **character.motions}
    for kind, clips in motion_clips.items():
        if not clips:
            continue
        _stage_motion(folder, kind, clips, count, camera)

    if character.actions:
        _stage_actions(folder, character.actions)

    return folder


def _stage_motion(
    folder: Path,
    kind: str,
    clips: dict[str, list[Image.Image]],
    count: int,
    camera: str,
) -> None:
    spec = MOTIONS.get(kind)
    if spec is None:
        return
    motion_dir = folder / kind
    frame_dir = motion_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    frames_meta: list[dict[str, object]] = []
    for direction in walk_order(count):
        images = clips.get(direction.code) or []
        if not images:
            continue
        for phase, image in enumerate(images, start=1):
            filename = f"{direction.code}_{phase:02d}.png"
            image.save(frame_dir / filename, format="PNG")
            phase_label = (
                spec.phases[phase - 1]
                if phase <= len(spec.phases)
                else f"장면 {phase}"
            )
            frames_meta.append(
                {
                    "code": direction.code,
                    "label": direction.label,
                    "phase": phase,
                    "phase_label": phase_label,
                    "file": filename,
                }
            )
    if not frames_meta:
        shutil.rmtree(motion_dir, ignore_errors=True)
        return
    _save_motion_sheet(folder, kind, clips, count)
    (motion_dir / "manifest.json").write_text(
        json.dumps(
            {
                "motion": kind,
                "directions": count,
                "camera": camera,
                "phases": list(spec.phases),
                "cancelled": False,
                "mirrored": [],
                "errors": {},
                "frames": frames_meta,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _stage_actions(folder: Path, actions: dict[str, list[Image.Image]]) -> None:
    action_dir = folder / "actions"
    frame_dir = action_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, dict[str, object]] = {}
    for action_id, images in actions.items():
        if len(images) != 4:
            continue
        names: list[str] = []
        for index, image in enumerate(images, start=1):
            filename = f"{action_id}_{index:02d}.png"
            image.save(frame_dir / filename, format="PNG")
            names.append(filename)
        sheet_name = _save_action_sheet(folder, action_id, images)
        label = ACTION_BY_ID[action_id].label if action_id in ACTION_BY_ID else action_id
        entry: dict[str, object] = {"label": label, "frames": names}
        if sheet_name is not None:
            # history expects sheet next to actions/, save_action_sheet writes actions/{id}_sheet.png
            entry["sheet"] = Path(sheet_name).name
        payload[action_id] = entry
    if not payload:
        shutil.rmtree(action_dir, ignore_errors=True)
        return
    (action_dir / "manifest.json").write_text(
        json.dumps({"actions": payload, "errors": {}}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def characters_dir() -> Path:
    CHARACTERS_DIR.mkdir(parents=True, exist_ok=True)
    return CHARACTERS_DIR


def _folder_for(name: str) -> Path | None:
    target = name.strip()
    if not target:
        return None
    root = characters_dir()
    for folder in root.iterdir():
        manifest_path = folder / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(data.get("name") or "").strip() == target:
            return folder
    return None


def _safe_folder(name: str) -> str:
    cleaned = "".join(char for char in name.strip() if char not in _INVALID and ord(char) >= 32)
    cleaned = cleaned.strip().rstrip(".")
    if not cleaned:
        raise ValueError("파일 이름으로 쓸 수 없는 문자만 있습니다. 다른 이름을 입력하세요.")
    return cleaned[:80]


def _require_inside(folder: Path) -> None:
    root = characters_dir().resolve()
    resolved = folder.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("캐릭터 폴더 위치가 올바르지 않습니다.")


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image


def _assemble_rows(rows: list[list[Image.Image]]) -> Image.Image:
    cell_w, cell_h = rows[0][0].size
    width = max(len(row) for row in rows)
    sheet = Image.new("RGBA", (cell_w * width, cell_h * len(rows)), (0, 0, 0, 0))
    for row_index, row in enumerate(rows):
        for col_index, frame in enumerate(row):
            place_rgba(sheet, frame, (col_index * cell_w, row_index * cell_h))
    return sheet


def _save_idle_sheet(folder: Path, idle: dict[str, Image.Image], count: int) -> str | None:
    if not idle:
        return None
    sample = next(iter(idle.values()))
    cell_w, cell_h = sample.size
    directions = directions_for(count)
    cols = max(direction.col for direction in directions) + 1
    rows = max(direction.row for direction in directions) + 1
    sheet = Image.new("RGBA", (cell_w * cols, cell_h * rows), (0, 0, 0, 0))
    for direction in directions:
        image = idle.get(direction.code)
        if image is None:
            continue
        place_rgba(sheet, image, (direction.col * cell_w, direction.row * cell_h))
    relative = "sheet.png"
    sheet.save(folder / relative, format="PNG")
    return relative


def _save_motion_sheet(
    folder: Path,
    kind: str,
    clips: dict[str, list[Image.Image]],
    count: int,
) -> str | None:
    rows: list[list[Image.Image]] = []
    for direction in walk_order(count):
        frames = clips.get(direction.code) or []
        if frames:
            rows.append(list(frames))
    if not rows:
        return None
    (folder / kind).mkdir(parents=True, exist_ok=True)
    relative = f"{kind}/{kind}_sheet.png"
    _assemble_rows(rows).save(folder / relative, format="PNG")
    return relative


def _save_action_sheet(folder: Path, action_id: str, frames: list[Image.Image]) -> str | None:
    if not frames:
        return None
    relative = f"actions/{action_id}_sheet.png"
    _assemble_rows([list(frames)]).save(folder / relative, format="PNG")
    return relative
