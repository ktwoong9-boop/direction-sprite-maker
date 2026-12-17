"""Named NPCs kept beside the app. A map stores a copy when it is saved."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw

from direction_sprite.config import APP_DIR
from direction_sprite.npc import (
    BEHAVIOR_WANDER,
    DEFAULT_HEIGHT,
    DEFAULT_PICTURE_H,
    DEFAULT_PICTURE_W,
    DEFAULT_SPEED,
    DEFAULT_STYLE,
    DEFAULT_WIDTH,
    DialogueFaceSettings,
    NPC_DIRECTIONS,
    NpcSettings,
)
from direction_sprite.structure import DEFAULT_CAMERA

NPCS_DIR = APP_DIR / "npcs"
_INVALID = set('\\/:*?"<>|')


@dataclass
class SavedNpc:
    name: str
    settings: NpcSettings
    idle: dict[str, Image.Image] = field(default_factory=dict)
    walk: dict[str, list[Image.Image]] = field(default_factory=dict)
    preview: Image.Image | None = None
    dialogue_face_image: Image.Image | None = None
    base: Image.Image | None = None

    @property
    def behavior(self) -> str:
        return self.settings.behavior

    @property
    def speed(self) -> float:
        return self.settings.speed


def npcs_dir() -> Path:
    NPCS_DIR.mkdir(parents=True, exist_ok=True)
    return NPCS_DIR


def list_saved_npcs() -> list[tuple[str, Image.Image]]:
    root = npcs_dir()
    found: list[tuple[float, str, Image.Image]] = []
    for folder in root.iterdir():
        manifest_path = folder / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            preview = _load_preview(folder, data)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        name = str(data.get("name") or folder.name).strip()
        if name:
            found.append((folder.stat().st_mtime, name, preview))
    found.sort(key=lambda item: item[0])
    return [(name, preview) for _mtime, name, preview in found]


def list_npc_names() -> list[str]:
    return [name for name, _preview in list_saved_npcs()]


def npc_exists(name: str) -> bool:
    return _folder_for(name.strip()) is not None


def save_npc(
    name: str,
    *,
    settings: NpcSettings,
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]] | None = None,
    dialogue_face_image: Image.Image | None = None,
    base: Image.Image | None = None,
) -> Path:
    display = name.strip()
    if not display:
        raise ValueError("NPC 이름을 입력하세요.")
    if not idle:
        raise ValueError("저장할 NPC 정지 그림이 없습니다.")
    normalized = settings.normalized()
    folder = _folder_for(display) or (npcs_dir() / _safe_folder(display))
    _require_inside(folder)
    if folder.exists():
        shutil.rmtree(folder)
    idle_dir = folder / "idle"
    walk_dir = folder / "walk"
    idle_dir.mkdir(parents=True)
    walk_dir.mkdir(parents=True)

    base_path = ""
    base_image = base
    if base_image is None and "S" in idle:
        base_image = idle["S"]
    if base_image is not None:
        base_path = "base.png"
        base_image.save(folder / base_path, format="PNG")

    idle_files: dict[str, str] = {}
    for code in NPC_DIRECTIONS:
        image = idle.get(code)
        if image is None:
            continue
        relative = f"idle/{code}.png"
        image.save(folder / relative, format="PNG")
        idle_files[code] = relative

    walk_files: dict[str, list[str]] = {}
    for code, frames in (walk or {}).items():
        relatives: list[str] = []
        for index, image in enumerate(frames, start=1):
            relative = f"walk/{code}_{index:02d}.png"
            image.save(folder / relative, format="PNG")
            relatives.append(relative)
        if relatives:
            walk_files[code] = relatives

    face_path = ""
    if dialogue_face_image is not None:
        face_path = "dialogue_face.png"
        dialogue_face_image.save(folder / face_path, format="PNG")
    elif "S" in idle:
        face = make_dialogue_face(idle["S"], normalized.dialogue_face.mode)
        face_path = "dialogue_face.png"
        face.save(folder / face_path, format="PNG")

    preview = idle.get("S") or next(iter(idle.values()))
    preview.save(folder / "preview.png", format="PNG")

    payload = {
        "name": display,
        "subject": normalized.subject,
        "motion": normalized.motion,
        "width_tiles": normalized.width_tiles,
        "height_tiles": normalized.height_tiles,
        "picture_width": normalized.picture_width,
        "picture_height": normalized.picture_height,
        "style": normalized.style,
        "camera": normalized.camera,
        "behavior": normalized.behavior,
        "speed": normalized.speed,
        "facing": normalized.facing,
        "dialogue_face": normalized.dialogue_face.to_json(),
        "form": normalized.form,
        "count": 4,
        "base": base_path,
        "idle": idle_files,
        "walk": walk_files,
        "dialogue_face_image": face_path,
        "preview": "preview.png",
    }
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return folder


def load_saved_npc(name: str) -> SavedNpc:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("저장한 NPC를 찾지 못했습니다.")
    data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    settings = NpcSettings(
        subject=str(data.get("subject") or ""),
        motion=str(data.get("motion") or ""),
        width_tiles=int(data.get("width_tiles") or DEFAULT_WIDTH),
        height_tiles=int(data.get("height_tiles") or DEFAULT_HEIGHT),
        picture_width=float(data.get("picture_width") or DEFAULT_PICTURE_W),
        picture_height=float(data.get("picture_height") or DEFAULT_PICTURE_H),
        style=str(data.get("style") or DEFAULT_STYLE),
        camera=str(data.get("camera") or DEFAULT_CAMERA),
        behavior=str(data.get("behavior") or BEHAVIOR_WANDER),
        speed=float(data.get("speed") or DEFAULT_SPEED),
        facing=str(data.get("facing") or "S"),
        dialogue_face=DialogueFaceSettings.from_json(data.get("dialogue_face")),
        form=str(data.get("form") or "auto"),
    ).normalized()

    idle: dict[str, Image.Image] = {}
    for code, relative in (data.get("idle") or {}).items():
        path = folder / str(relative)
        if path.is_file():
            idle[str(code)] = _load_rgba(path)

    walk: dict[str, list[Image.Image]] = {}
    for code, frames in (data.get("walk") or {}).items():
        loaded: list[Image.Image] = []
        for relative in frames or []:
            path = folder / str(relative)
            if path.is_file():
                loaded.append(_load_rgba(path))
        if loaded:
            walk[str(code)] = loaded

    face_image = None
    face_rel = str(data.get("dialogue_face_image") or "").strip()
    if face_rel and (folder / face_rel).is_file():
        face_image = _load_rgba(folder / face_rel)

    base_image = None
    base_rel = str(data.get("base") or "").strip()
    if base_rel and (folder / base_rel).is_file():
        base_image = _load_rgba(folder / base_rel)
    elif "S" in idle:
        base_image = idle["S"]

    preview = _load_preview(folder, data)
    return SavedNpc(
        name=str(data.get("name") or folder.name),
        settings=settings,
        idle=idle,
        walk=walk,
        preview=preview,
        dialogue_face_image=face_image,
        base=base_image,
    )


def delete_npc(name: str) -> None:
    folder = _folder_for(name.strip())
    if folder is None:
        raise ValueError("지울 NPC를 찾지 못했습니다.")
    shutil.rmtree(folder)


def make_dialogue_face(idle_south: Image.Image, mode: str = "upper_body") -> Image.Image:
    """Crop a talk portrait. Default focuses on the upper body."""
    image = idle_south.convert("RGBA")
    width, height = image.size
    if mode == "full":
        return image.copy()
    top = 0
    bottom = max(1, int(height * 0.58))
    left = max(0, int(width * 0.12))
    right = min(width, int(width * 0.88))
    crop = image.crop((left, top, right, bottom))
    size = max(crop.width, crop.height, 64)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(crop, ((size - crop.width) // 2, (size - crop.height) // 2), crop)
    return canvas


def make_placeholder_base(settings: NpcSettings) -> Image.Image:
    """Single front silhouette for step 1 (no API)."""
    normalized = settings.normalized()
    cell = 96
    pw = max(24, int(cell * normalized.picture_width))
    ph = max(40, int(cell * normalized.picture_height))
    return _silhouette(pw, ph, (70, 140, 220, 255), "S", phase=0)


def make_placeholder_sprites(
    settings: NpcSettings,
    base: Image.Image | None = None,
) -> tuple[dict[str, Image.Image], dict[str, list[Image.Image]]]:
    """Temporary 4-dir stand/walk silhouettes so map placement can be tested before AI art."""
    normalized = settings.normalized()
    cell = 96
    pw = max(24, int(cell * normalized.picture_width))
    ph = max(40, int(cell * normalized.picture_height))
    colors = {
        "S": (70, 140, 220, 255),
        "N": (90, 160, 230, 255),
        "E": (60, 120, 200, 255),
        "W": (80, 150, 210, 255),
    }
    idle: dict[str, Image.Image] = {}
    walk: dict[str, list[Image.Image]] = {}
    for code in NPC_DIRECTIONS:
        if code == "S" and base is not None:
            idle[code] = base.convert("RGBA")
        else:
            idle[code] = _silhouette(pw, ph, colors[code], code, phase=0)
        walk[code] = [
            _silhouette(pw, ph, colors[code], code, phase=1),
            _silhouette(pw, ph, colors[code], code, phase=2),
            _silhouette(pw, ph, colors[code], code, phase=3),
            _silhouette(pw, ph, colors[code], code, phase=4),
        ]
    return idle, walk


def _silhouette(width: int, height: int, color: tuple[int, int, int, int], facing: str, *, phase: int) -> Image.Image:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cx = width // 2
    head_r = max(4, width // 8)
    head_y = max(head_r + 2, height // 6)
    body_top = head_y + head_r
    body_bottom = height - max(6, height // 10)
    sway = (phase % 4 - 1) * max(1, width // 28)
    draw.ellipse((cx - head_r + sway, head_y - head_r, cx + head_r + sway, head_y + head_r), fill=color)
    draw.rectangle((cx - width // 7 + sway, body_top, cx + width // 7 + sway, body_bottom), fill=color)
    # Facing notch.
    mark = {
        "S": (cx + sway, body_bottom - 2),
        "N": (cx + sway, body_top + 2),
        "E": (cx + width // 7 + sway, (body_top + body_bottom) // 2),
        "W": (cx - width // 7 + sway, (body_top + body_bottom) // 2),
    }[facing]
    r = max(2, width // 20)
    draw.ellipse((mark[0] - r, mark[1] - r, mark[0] + r, mark[1] + r), fill=(250, 250, 250, 255))
    if phase:
        leg = phase % 2
        draw.line(
            (cx - 4 + sway, body_bottom, cx - 8 + sway + leg * 3, height - 2),
            fill=color,
            width=max(2, width // 24),
        )
        draw.line(
            (cx + 4 + sway, body_bottom, cx + 8 + sway - leg * 3, height - 2),
            fill=color,
            width=max(2, width // 24),
        )
    return image


def _load_preview(folder: Path, data: dict) -> Image.Image:
    preview_name = str(data.get("preview") or "preview.png")
    path = folder / preview_name
    if path.is_file():
        return _load_rgba(path)
    idle = data.get("idle") or {}
    south = idle.get("S")
    if south and (folder / str(south)).is_file():
        return _load_rgba(folder / str(south))
    raise ValueError("미리보기가 없습니다.")


def _load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGBA")
        image.load()
        return image


def _folder_for(name: str) -> Path | None:
    target = name.strip()
    if not target:
        return None
    root = npcs_dir()
    for folder in root.iterdir():
        path = folder / "manifest.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(data.get("name") or folder.name).strip() == target:
            return folder
    return None


def _safe_folder(name: str) -> str:
    cleaned = "".join(char for char in name.strip() if char not in _INVALID and ord(char) >= 32)
    cleaned = cleaned.strip().rstrip(".")
    if cleaned in {"", ".", ".."}:
        raise ValueError("파일 이름으로 쓸 수 없는 문자만 있습니다. 다른 이름을 입력하세요.")
    return cleaned[:80]


def _require_inside(folder: Path) -> None:
    root = npcs_dir().resolve()
    resolved = folder.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("NPC 폴더 밖으로 저장할 수 없습니다.")
