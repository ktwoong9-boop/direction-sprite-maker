"""Save a finished character by name and load it back onto the field."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from direction_sprite.actions import ACTION_BY_ID
from direction_sprite.config import APP_DIR
from direction_sprite.walk import match_all

CHARACTERS_DIR = APP_DIR / "characters"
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
) -> Path:
    display_name = name.strip()
    if not display_name:
        raise ValueError("캐릭터 이름을 입력하세요.")
    if not idle:
        raise ValueError("저장할 방향 시트가 없습니다.")
    matched_idle, matched_walk, matched_actions, _cell, _body = match_all(idle, walk, actions or {})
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
    walk_files: dict[str, list[str]] = {}
    for code, frames in matched_walk.items():
        relatives: list[str] = []
        for index, image in enumerate(frames, start=1):
            relative = f"walk/{code}_{index:02d}.png"
            image.save(folder / relative, format="PNG")
            relatives.append(relative)
        walk_files[code] = relatives
    action_dir = folder / "actions"
    action_dir.mkdir(parents=True, exist_ok=True)
    action_files: dict[str, dict[str, object]] = {}
    for action_id, frames in matched_actions.items():
        relatives = []
        for index, image in enumerate(frames, start=1):
            relative = f"actions/{action_id}_{index:02d}.png"
            image.save(folder / relative, format="PNG")
            relatives.append(relative)
        action_files[action_id] = {
            "label": ACTION_BY_ID[action_id].label if action_id in ACTION_BY_ID else action_id,
            "frames": relatives,
        }

    manifest = {
        "name": display_name,
        "count": count,
        "camera": camera,
        "labels": labels,
        "idle": idle_files,
        "walk": walk_files,
        "actions": action_files,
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
    count = int(data.get("count") or (8 if "SW" in idle else 4))
    return SavedCharacter(
        name=str(data.get("name") or name),
        count=count,
        camera=str(data.get("camera") or ""),
        labels=labels,
        idle=idle,
        walk=walk,
        actions=saved_actions,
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
