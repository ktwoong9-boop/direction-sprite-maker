"""Named worlds kept beside the app under worlds/<name>/."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from direction_sprite.config import APP_DIR
from direction_sprite.world import WorldData

WORLDS_DIR = APP_DIR / "worlds"
_INVALID = set('\\/:*?"<>|')
MUSIC_FILTER_EXT = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}


def worlds_dir() -> Path:
    WORLDS_DIR.mkdir(parents=True, exist_ok=True)
    return WORLDS_DIR


def list_worlds() -> list[str]:
    root = worlds_dir()
    found: list[tuple[float, str]] = []
    for folder in root.iterdir():
        path = folder / "world.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            found.append((folder.stat().st_mtime, str(data.get("name") or folder.name)))
        except (OSError, json.JSONDecodeError):
            continue
    found.sort(key=lambda item: item[0], reverse=True)
    return [name for _mtime, name in found]


def world_exists(name: str) -> bool:
    return _folder_for(name.strip()) is not None


def world_folder(name: str) -> Path | None:
    return _folder_for(name.strip())


def save_world(world: WorldData) -> Path:
    display = world.name.strip()
    if not display:
        raise ValueError("월드 이름을 입력하세요.")
    folder = _folder_for(display) or (worlds_dir() / _safe_folder(display))
    _require_inside(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "music").mkdir(exist_ok=True)
    world.name = display
    (folder / "world.json").write_text(
        json.dumps(world.to_json(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return folder


def load_world(name: str) -> WorldData:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 월드를 찾지 못했습니다.")
    data = json.loads((folder / "world.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("월드 파일이 올바르지 않습니다.")
    world = WorldData.from_json(data, folder=folder)
    if not world.name.strip():
        world.name = folder.name
    return world


def worlds_using_map(map_name: str) -> list[str]:
    target = map_name.strip()
    if not target:
        return []
    found: list[str] = []
    for name in list_worlds():
        try:
            world = load_world(name)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if target in world.maps_used():
            found.append(name)
    return found


def snapshot_worlds(names: list[str]) -> dict[str, bytes]:
    snapshots: dict[str, bytes] = {}
    for name in names:
        folder = _folder_for(name.strip())
        if folder is None:
            continue
        path = folder / "world.json"
        if path.is_file():
            snapshots[name] = path.read_bytes()
    return snapshots


def restore_world_snapshots(snapshots: dict[str, bytes]) -> None:
    for name, payload in snapshots.items():
        folder = _folder_for(name.strip())
        if folder is None:
            continue
        (folder / "world.json").write_bytes(payload)


def detach_map_from_worlds(map_name: str) -> list[str]:
    """Drop one map from every saved world before that map folder is deleted."""
    names = worlds_using_map(map_name)
    snapshots = snapshot_worlds(names)
    updated: list[str] = []
    try:
        for name in names:
            world = load_world(name)
            world.drop_map(map_name)
            save_world(world)
            updated.append(name)
    except (OSError, ValueError, json.JSONDecodeError):
        restore_world_snapshots(snapshots)
        raise
    return updated


def delete_world(name: str) -> None:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 월드를 찾지 못했습니다.")
    _require_inside(folder)
    shutil.rmtree(folder)


def copy_music_into_world(world_name: str, source: Path) -> str:
    """Copy an audio file into worlds/<name>/music/ and return the relative path."""
    folder = _folder_for(world_name.strip())
    if folder is None:
        raise ValueError("먼저 월드를 저장하세요.")
    source = Path(source)
    if not source.is_file():
        raise ValueError("음악 파일을 찾지 못했습니다.")
    if source.suffix.lower() not in MUSIC_FILTER_EXT:
        raise ValueError("지원하는 음악 형식: mp3, wav, ogg, m4a, flac")
    music_dir = folder / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    target = music_dir / source.name
    if target.resolve() != source.resolve():
        shutil.copy2(source, target)
    return f"music/{target.name}"


def resolve_music_path(world_name: str, relative: str) -> Path | None:
    folder = _folder_for(world_name.strip())
    if folder is None or not relative.strip():
        return None
    path = (folder / relative).resolve()
    root = folder.resolve()
    if root not in path.parents and path != root:
        return None
    return path if path.is_file() else None


def _folder_for(name: str) -> Path | None:
    target = name.strip()
    if not target:
        return None
    root = worlds_dir()
    for folder in root.iterdir():
        path = folder / "world.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(data.get("name") or "").strip() == target:
            return folder
    safe = root / _safe_folder(target)
    if (safe / "world.json").is_file():
        return safe
    return None


def _safe_folder(name: str) -> str:
    cleaned = "".join(char for char in name.strip() if char not in _INVALID and ord(char) >= 32)
    cleaned = cleaned.strip().rstrip(".")
    if cleaned in {"", ".", ".."}:
        raise ValueError("파일 이름으로 쓸 수 없는 문자만 있습니다. 다른 이름을 입력하세요.")
    return cleaned[:80]


def _require_inside(folder: Path) -> None:
    root = worlds_dir().resolve()
    resolved = folder.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("월드 폴더 위치가 올바르지 않습니다.")
