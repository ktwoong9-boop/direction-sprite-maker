"""Load a sprite-sheet job saved earlier in the output folder."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from direction_sprite.generator import FrameFile, GenerationResult
from direction_sprite.layout import CAMERAS
from direction_sprite.walk import MOTIONS, WalkFrame, WalkResult

EXTRA_MOTIONS = ("run", "jump", "attack", "special")


@dataclass(frozen=True)
class RecentSheet:
    folder: Path
    modified: float
    count: int
    camera: str
    has_walk: bool
    action_ids: tuple[str, ...]
    motion_kinds: tuple[str, ...] = ()

    def label(self) -> str:
        stamp = _pretty_time(self.folder.name, self.modified)
        camera = CAMERAS.get(self.camera, (self.camera or "시점", ""))[0]
        extras: list[str] = []
        if self.has_walk:
            extras.append("걷기")
        extras.extend(MOTIONS[kind].label for kind in self.motion_kinds)
        if self.action_ids:
            extras.append("행동")
        suffix = f" · {', '.join(extras)}" if extras else ""
        return f"{stamp} · {self.count}방향 · {camera}{suffix}"


@dataclass
class LoadedSheet:
    result: GenerationResult
    walk: WalkResult | None
    actions: dict[str, list[Path]]
    action_labels: dict[str, str]
    motions: dict[str, WalkResult] = field(default_factory=dict)


def list_recent_sheets(output_dir: Path, limit: int = 15) -> list[RecentSheet]:
    if not output_dir.is_dir():
        return []
    found: list[RecentSheet] = []
    for folder in output_dir.iterdir():
        manifest_path = folder / "manifest.json"
        if not folder.is_dir() or not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            modified = folder.stat().st_mtime
        except (OSError, json.JSONDecodeError):
            continue
        action_ids = _action_ids(folder)
        found.append(
            RecentSheet(
                folder=folder,
                modified=modified,
                count=int(data.get("directions") or 8),
                camera=str(data.get("camera") or "side"),
                has_walk=(folder / "walk" / "manifest.json").is_file(),
                action_ids=action_ids,
                motion_kinds=tuple(
                    kind for kind in EXTRA_MOTIONS if (folder / kind / "manifest.json").is_file()
                ),
            )
        )
    found.sort(key=lambda sheet: sheet.modified, reverse=True)
    return found[:limit]


def load_recent_sheet(folder: Path) -> LoadedSheet:
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("이 폴더에는 스프라이트 시트 기록이 없습니다.")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    frames: list[FrameFile] = []
    for item in data.get("frames") or []:
        path = folder / "frames" / str(item.get("file") or "")
        if not path.is_file():
            continue
        frames.append(
            FrameFile(
                index=int(item.get("index") or len(frames) + 1),
                code=str(item.get("code") or ""),
                label=str(item.get("label") or ""),
                path=path,
            )
        )
    if not frames:
        raise ValueError("방향 프레임 파일을 찾지 못했습니다.")
    sheet_path = folder / "sheet.png"
    if not sheet_path.is_file():
        sheet_path = frames[0].path
    prompt_path = folder / "prompt.txt"
    prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
    result = GenerationResult(
        output_dir=folder,
        sheet_path=sheet_path,
        frames=frames,
        zip_path=folder / "sprite_sheet.zip",
        prompt=prompt,
        count=int(data.get("directions") or (8 if any(frame.code == "SW" for frame in frames) else 4)),
        camera=str(data.get("camera") or "side"),
    )
    motions = {
        kind: loaded
        for kind in EXTRA_MOTIONS
        if (loaded := _load_motion(folder, result.count, kind)) is not None
    }
    return LoadedSheet(result, _load_motion(folder, result.count), *_load_actions(folder), motions)


def _load_motion(folder: Path, count: int, kind: str = "walk") -> WalkResult | None:
    manifest_path = folder / kind / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    frames: list[WalkFrame] = []
    for item in data.get("frames") or []:
        path = folder / kind / "frames" / str(item.get("file") or "")
        if not path.is_file():
            continue
        frames.append(
            WalkFrame(
                code=str(item.get("code") or ""),
                label=str(item.get("label") or ""),
                phase=int(item.get("phase") or 1),
                phase_label=str(item.get("phase_label") or ""),
                path=path,
            )
        )
    if not frames:
        return None
    sheet_path = folder / kind / f"{kind}_sheet.png"
    zip_path = folder / kind / f"{kind}_sheet.zip"
    return WalkResult(
        output_dir=folder,
        sheet_path=sheet_path if sheet_path.is_file() else None,
        frames=frames,
        errors={str(key): str(value) for key, value in (data.get("errors") or {}).items()},
        zip_path=zip_path if zip_path.is_file() else None,
        count=int(data.get("directions") or count),
        kind=kind,
    )


def _load_actions(folder: Path) -> tuple[dict[str, list[Path]], dict[str, str]]:
    manifest_path = folder / "actions" / "manifest.json"
    if not manifest_path.is_file():
        return {}, {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, {}
    actions: dict[str, list[Path]] = {}
    labels: dict[str, str] = {}
    for action_id, item in (data.get("actions") or {}).items():
        frames: list[Path] = []
        for filename in item.get("frames") or []:
            path = folder / "actions" / "frames" / str(filename)
            if path.is_file():
                frames.append(path)
        if len(frames) == 4:
            actions[str(action_id)] = frames
            labels[str(action_id)] = str(item.get("label") or action_id)
    return actions, labels


def _action_ids(folder: Path) -> tuple[str, ...]:
    actions, _labels = _load_actions(folder)
    return tuple(actions)


def _pretty_time(folder_name: str, modified: float) -> str:
    try:
        stamp = datetime.strptime(folder_name, "%Y%m%d_%H%M%S")
    except ValueError:
        stamp = datetime.fromtimestamp(modified)
    return stamp.strftime("%Y-%m-%d %H:%M")
