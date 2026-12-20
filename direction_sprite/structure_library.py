"""Named props kept beside the app. A map stores its own copy when it is saved."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from direction_sprite.config import APP_DIR
from direction_sprite.structure import (
    BLOCK_BASE,
    FIT_CONTAIN,
    align_structure_frames,
    clamp_picture,
    picture_tiles,
    resolve_blocked,
    stabilize_structure_frames,
    tighten_frames,
)

STRUCTURES_DIR = APP_DIR / "structures"
_INVALID = set('\\/:*?"<>|')


@dataclass
class SavedStructure:
    name: str
    frames: list[Image.Image]
    width_tiles: int
    height_tiles: int
    fps: int
    block_mode: str
    preview: Image.Image
    subject: str = ""
    motion: str = ""
    style: str = ""
    camera: str = "side"
    blocked: list[bool] | None = None
    picture_width: float = 0.0
    picture_height: float = 0.0
    picture_offset_x: float = 0.0
    picture_offset_y: float = 0.0
    target_width: float = 0.0
    target_height: float = 0.0
    fit: str = FIT_CONTAIN

    @property
    def trimmed(self) -> bool:
        """False for older saves whose frames fill the whole footprint."""
        return self.picture_width > 0 and self.picture_height > 0


def list_saved_structures() -> list[tuple[str, Image.Image]]:
    root = structures_dir()
    found: list[tuple[float, str, Image.Image]] = []
    for folder in root.iterdir():
        manifest_path = folder / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            preview = _load_preview(folder)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        name = str(data.get("name") or folder.name).strip()
        if name:
            found.append((folder.stat().st_mtime, name, preview))
    found.sort(key=lambda item: item[0])
    return [(name, preview) for _mtime, name, preview in found]


def structure_exists(name: str) -> bool:
    return _folder_for(name.strip()) is not None


def save_structure(
    name: str,
    frames: list[Image.Image],
    *,
    subject: str = "",
    motion: str = "",
    width_tiles: int,
    height_tiles: int,
    fps: int,
    block_mode: str,
    style: str = "",
    camera: str = "side",
    blocked: list[bool] | None = None,
    target_width: float,
    target_height: float,
    fit: str = FIT_CONTAIN,
    picture_offset_x: float = 0.0,
    picture_offset_y: float = 0.0,
) -> Path:
    """Save trimmed frames and the size they take on the map, in tiles."""
    display_name = name.strip()
    if not display_name:
        raise ValueError("구조물 이름을 입력하세요.")
    if not frames:
        raise ValueError("저장할 구조물 그림이 없습니다.")
    fitted = tighten_frames(frames)
    picture_width, picture_height = picture_tiles(fitted, target_width, target_height, fit)
    folder = _folder_for(display_name) or (structures_dir() / _safe_folder(display_name))
    _require_inside(folder)
    if folder.exists():
        shutil.rmtree(folder)
    frame_dir = folder / "frames"
    frame_dir.mkdir(parents=True)
    names: list[str] = []
    for index, image in enumerate(fitted):
        filename = f"frame_{index:02d}.png"
        image.save(frame_dir / filename, format="PNG")
        names.append(filename)
    preview = _preview_image(fitted[0])
    preview.save(folder / "preview.png", format="PNG")
    payload = {
        "name": display_name,
        "subject": subject or display_name,
        "motion": motion,
        "width_tiles": int(width_tiles),
        "height_tiles": int(height_tiles),
        "frames": len(fitted),
        "fps": int(fps),
        "block_mode": block_mode or BLOCK_BASE,
        "blocked": [
            1 if cell else 0
            for cell in resolve_blocked(width_tiles, height_tiles, block_mode, blocked)
        ],
        "style": style,
        "camera": camera or "side",
        "picture_width": picture_width,
        "picture_height": picture_height,
        "picture_offset_x": round(float(picture_offset_x), 3),
        "picture_offset_y": round(float(picture_offset_y), 3),
        "target_width": clamp_picture(target_width),
        "target_height": clamp_picture(target_height),
        "fit": fit,
        "files": names,
    }
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return folder


def load_saved_structure(name: str) -> SavedStructure:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 구조물을 찾지 못했습니다.")
    data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    count = int(data.get("frames") or 1)
    frames = [_load_rgba(folder / "frames" / f"frame_{index:02d}.png") for index in range(count)]
    picture_width = float(data.get("picture_width") or 0)
    picture_height = float(data.get("picture_height") or 0)
    if picture_width <= 0 or picture_height <= 0:
        frames = align_structure_frames(frames)
        picture_width = picture_height = 0.0
    elif len(frames) > 1:
        frames = stabilize_structure_frames(frames)
    width_tiles = int(data.get("width_tiles") or 1)
    height_tiles = int(data.get("height_tiles") or 1)
    block_mode = str(data.get("block_mode") or BLOCK_BASE)
    raw_blocked = data.get("blocked")
    blocked = (
        [bool(cell) for cell in raw_blocked]
        if isinstance(raw_blocked, list)
        else None
    )
    return SavedStructure(
        name=str(data.get("name") or folder.name),
        frames=frames,
        width_tiles=width_tiles,
        height_tiles=height_tiles,
        fps=int(data.get("fps") or 4),
        block_mode=block_mode,
        preview=_preview_image(frames[0]),
        subject=str(data.get("subject") or ""),
        motion=str(data.get("motion") or ""),
        style=str(data.get("style") or ""),
        camera=str(data.get("camera") or "side"),
        blocked=resolve_blocked(width_tiles, height_tiles, block_mode, blocked),
        picture_width=picture_width,
        picture_height=picture_height,
        picture_offset_x=float(data.get("picture_offset_x") or 0),
        picture_offset_y=float(data.get("picture_offset_y") or 0),
        target_width=float(data.get("target_width") or picture_width),
        target_height=float(data.get("target_height") or picture_height),
        fit=str(data.get("fit") or FIT_CONTAIN),
    )


def delete_structure(name: str) -> None:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 구조물을 찾지 못했습니다.")
    _require_inside(folder)
    shutil.rmtree(folder)


def update_saved_mask(name: str, blocked: list[bool], block_mode: str) -> None:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 구조물을 찾지 못했습니다.")
    _require_inside(folder)
    path = folder / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["blocked"] = [1 if cell else 0 for cell in blocked]
    data["block_mode"] = block_mode
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def structures_dir() -> Path:
    STRUCTURES_DIR.mkdir(parents=True, exist_ok=True)
    return STRUCTURES_DIR


def _preview_image(frame: Image.Image) -> Image.Image:
    fitted = frame.convert("RGBA")
    fitted.thumbnail((128, 128), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (128, 128), (42, 36, 32, 255))
    left = (128 - fitted.width) // 2
    top = 128 - fitted.height - 4
    canvas.alpha_composite(fitted, (left, max(0, top)))
    return canvas


def _load_preview(folder: Path) -> Image.Image:
    path = folder / "preview.png"
    if path.is_file():
        return _load_rgba(path)
    return _preview_image(_load_rgba(folder / "frames" / "frame_00.png"))


def _folder_for(name: str) -> Path | None:
    target = name.strip()
    if not target:
        return None
    root = structures_dir()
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
    if cleaned in {"", ".", ".."}:
        raise ValueError("파일 이름으로 쓸 수 없는 문자만 있습니다. 다른 이름을 입력하세요.")
    return cleaned[:80]


def _require_inside(folder: Path) -> None:
    root = structures_dir().resolve()
    resolved = folder.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("구조물 폴더 위치가 올바르지 않습니다.")


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image
