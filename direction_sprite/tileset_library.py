"""Named tilesets kept beside the app, separate from a map's painted cells."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from direction_sprite.config import APP_DIR
from direction_sprite.tileset import TILE_COUNT, repair_tiles

TILESETS_DIR = APP_DIR / "tilesets"
_INVALID = set('\\/:*?"<>|')


@dataclass
class SavedTileset:
    name: str
    tiles: list[Image.Image]
    preview: Image.Image


def list_saved_tilesets() -> list[tuple[str, Image.Image]]:
    root = tilesets_dir()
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


def tileset_exists(name: str) -> bool:
    return _folder_for(name.strip()) is not None


def delete_tileset(name: str) -> None:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 타일셋을 찾지 못했습니다.")
    _require_inside(folder)
    shutil.rmtree(folder)


def save_tileset(
    name: str,
    tiles: list[Image.Image],
    *,
    filled_material: str = "",
    empty_mode: str = "transparent",
    empty_material: str = "",
    cliff: float = 0.12,
    roughness: float = 0.3,
    connection: float = 0.5,
    style: str = "",
    repair: bool = True,
    extra: dict[str, object] | None = None,
) -> Path:
    display_name = name.strip()
    if not display_name:
        raise ValueError("타일셋 이름을 입력하세요.")
    if len(tiles) != TILE_COUNT:
        raise ValueError("바닥 타일 16장이 필요합니다.")
    if repair:
        repaired = repair_tiles(
            tiles,
            cliff=cliff,
            roughness=roughness,
            connection=connection,
            clear_empty=empty_mode != "material",
        )
    else:
        repaired = [tile.convert("RGBA") for tile in tiles]
    folder = _folder_for(display_name) or (tilesets_dir() / _safe_folder(display_name))
    _require_inside(folder)
    if folder.exists():
        shutil.rmtree(folder)
    tile_dir = folder / "tiles"
    tile_dir.mkdir(parents=True)
    names: list[str] = []
    for index, image in enumerate(repaired):
        filename = f"tile_{index:02d}.png"
        image.save(tile_dir / filename, format="PNG")
        names.append(filename)
    preview = _preview_image(repaired[15])
    preview.save(folder / "preview.png", format="PNG")
    payload = {
        "name": display_name,
        "filled_material": filled_material or display_name,
        "empty_mode": empty_mode,
        "empty_material": empty_material,
        "cliff": cliff,
        "roughness": roughness,
        "connection": connection,
        "style": style,
        "tiles": names,
        **(extra or {}),
    }
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return folder


def load_saved_tileset(name: str) -> SavedTileset:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 타일셋을 찾지 못했습니다.")
    data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    tiles = [
        _load_rgba(folder / "tiles" / f"tile_{index:02d}.png")
        for index in range(TILE_COUNT)
    ]
    clear_empty = data.get("empty_mode", "transparent") != "material"
    tiles = repair_tiles(
        tiles,
        cliff=float(data.get("cliff", 0.12)),
        roughness=float(data.get("roughness", 0.3)),
        connection=float(data.get("connection", 0.5)),
        clear_empty=clear_empty,
    )
    return SavedTileset(
        name=str(data.get("name") or folder.name),
        tiles=tiles,
        preview=_preview_image(tiles[15]),
    )


def tileset_preview_path(name: str) -> Path | None:
    folder = _folder_for(name.strip())
    if folder is None:
        return None
    preview = folder / "preview.png"
    return preview if preview.is_file() else None


def tileset_swatch_path(name: str) -> Path | None:
    """The fully filled tile of a saved set, used as a theme reference for new sets."""
    folder = _folder_for(name.strip())
    if folder is None:
        return None
    swatch = folder / "tiles" / "tile_15.png"
    return swatch if swatch.is_file() else None


def tilesets_dir() -> Path:
    TILESETS_DIR.mkdir(parents=True, exist_ok=True)
    return TILESETS_DIR


def _preview_image(tile: Image.Image) -> Image.Image:
    fitted = tile.convert("RGBA").resize((128, 128), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (128, 128), (42, 36, 32, 255))
    canvas.alpha_composite(fitted)
    return canvas


def _load_preview(folder: Path) -> Image.Image:
    path = folder / "preview.png"
    if path.is_file():
        return _load_rgba(path)
    return _preview_image(_load_rgba(folder / "tiles" / "tile_15.png"))


def _folder_for(name: str) -> Path | None:
    target = name.strip()
    if not target:
        return None
    root = tilesets_dir()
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
    root = tilesets_dir().resolve()
    resolved = folder.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("타일셋 폴더 위치가 올바르지 않습니다.")


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image
