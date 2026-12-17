"""NPC authoring settings: size, 4-dir motion, field behavior, dialogue face."""

from __future__ import annotations

from dataclasses import dataclass, field

from direction_sprite.structure import DEFAULT_CAMERA, STRUCTURE_CAMERAS

DEFAULT_STYLE = (
    "선명한 검은 먹선(태두리)의 게임 스프라이트. "
    "머리·몸 비율은 과장하지 않고, 조명은 약간 위에서 짧게."
)

# Defaults stay character-sized; caps match structures so large animals/bosses fit.
MIN_FOOTPRINT = 1
MAX_FOOTPRINT = 8
MIN_PICTURE = 0.5
MAX_PICTURE = 16.0
DEFAULT_WIDTH = 1
DEFAULT_HEIGHT = 1
DEFAULT_PICTURE_W = 1.0
DEFAULT_PICTURE_H = 2.0
DEFAULT_SPEED = 1.0
MIN_SPEED = 0.25
MAX_SPEED = 3.0
NPC_DIRECTIONS = ("S", "N", "E", "W")
NPC_DIRECTION_LABELS = {"S": "남", "N": "북", "E": "동", "W": "서"}

BEHAVIOR_APPROACH = "approach"
BEHAVIOR_FLEE = "flee"
BEHAVIOR_WANDER = "wander"
BEHAVIOR_IDLE = "idle"
BEHAVIOR_LABELS = (
    (BEHAVIOR_APPROACH, "주인공에게 접근"),
    (BEHAVIOR_FLEE, "주인공에게서 도망"),
    (BEHAVIOR_WANDER, "자유롭게 움직임"),
    (BEHAVIOR_IDLE, "제자리"),
)

FACE_UPPER = "upper_body"
FACE_FULL = "full"
FACE_LABELS = (
    (FACE_UPPER, "상체 확대 (기본)"),
    (FACE_FULL, "전신"),
)

NPC_CAMERAS = STRUCTURE_CAMERAS

FORM_AUTO = "auto"
FORM_ANIMAL = "animal"
FORM_OBJECT = "object"
FORM_CHARACTER = "character"
FORM_LABELS = (
    (FORM_ANIMAL, "순수 동물·생물 (사람 요소 없음)"),
    (FORM_OBJECT, "사물·물체"),
    (FORM_CHARACTER, "캐릭터 (사람·의인화)"),
    (FORM_AUTO, "자동 판별"),
)


@dataclass
class DialogueFaceSettings:
    mode: str = FACE_UPPER
    scale: float = 1.5

    def to_json(self) -> dict[str, object]:
        return {"mode": self.mode, "scale": float(self.scale)}

    @classmethod
    def from_json(cls, raw: object) -> DialogueFaceSettings:
        if not isinstance(raw, dict):
            return cls()
        mode = str(raw.get("mode") or FACE_UPPER).strip() or FACE_UPPER
        if mode not in {FACE_UPPER, FACE_FULL}:
            mode = FACE_UPPER
        try:
            scale = float(raw.get("scale") or 1.5)
        except (TypeError, ValueError):
            scale = 1.5
        return cls(mode=mode, scale=max(1.0, min(3.0, scale)))


@dataclass
class NpcSettings:
    """Authoring form for one NPC (structure-like size + RPG behavior)."""

    subject: str
    motion: str = ""
    width_tiles: int = DEFAULT_WIDTH
    height_tiles: int = DEFAULT_HEIGHT
    picture_width: float = DEFAULT_PICTURE_W
    picture_height: float = DEFAULT_PICTURE_H
    style: str = DEFAULT_STYLE
    camera: str = DEFAULT_CAMERA
    behavior: str = BEHAVIOR_WANDER
    speed: float = DEFAULT_SPEED
    facing: str = "S"
    dialogue_face: DialogueFaceSettings = field(default_factory=DialogueFaceSettings)
    form: str = FORM_AUTO

    def normalized(self) -> NpcSettings:
        width = max(MIN_FOOTPRINT, min(MAX_FOOTPRINT, int(self.width_tiles)))
        height = max(MIN_FOOTPRINT, min(MAX_FOOTPRINT, int(self.height_tiles)))
        behavior = self.behavior if self.behavior in dict(BEHAVIOR_LABELS) else BEHAVIOR_WANDER
        facing = self.facing if self.facing in NPC_DIRECTIONS else "S"
        camera = self.camera if self.camera in NPC_CAMERAS else DEFAULT_CAMERA
        return NpcSettings(
            subject=self.subject.strip(),
            motion=self.motion.strip(),
            width_tiles=width,
            height_tiles=height,
            picture_width=max(MIN_PICTURE, min(MAX_PICTURE, float(self.picture_width))),
            picture_height=max(MIN_PICTURE, min(MAX_PICTURE, float(self.picture_height))),
            style=self.style.strip() or DEFAULT_STYLE,
            camera=camera,
            behavior=behavior,
            speed=max(MIN_SPEED, min(MAX_SPEED, float(self.speed))),
            facing=facing,
            dialogue_face=self.dialogue_face,
            form=self.form if self.form in dict(FORM_LABELS) else FORM_AUTO,
        )


def behavior_label(behavior: str) -> str:
    return dict(BEHAVIOR_LABELS).get(behavior, behavior)


def npc_camera_label(camera: str) -> str:
    try:
        return NPC_CAMERAS[camera][0]
    except KeyError as exc:
        raise ValueError("NPC 시점을 선택하세요.") from exc


def npc_camera_prompt(camera: str) -> str:
    try:
        return NPC_CAMERAS[camera][1]
    except KeyError as exc:
        raise ValueError("NPC 시점을 선택하세요.") from exc


def npc_contain_scale(box_w: float, box_h: float, content_w: float, content_h: float) -> float:
    """Uniform scale that fits one content rect inside the picture box (no stretch)."""
    box_w = max(1.0, float(box_w))
    box_h = max(1.0, float(box_h))
    if content_w <= 0 or content_h <= 0:
        return 1.0
    return min(box_w / content_w, box_h / content_h)


def npc_shared_scale(
    box_w: float,
    box_h: float,
    sizes: list[tuple[float, float]],
) -> float:
    """One uniform scale for every idle/walk frame of an NPC.

    Uses the most constrained facing/phase so wide side-views are not clipped and
    turning or walking never changes on-screen size or body proportions.
    """
    scales = [
        npc_contain_scale(box_w, box_h, width, height)
        for width, height in sizes
        if width > 0 and height > 0
    ]
    return min(scales) if scales else 1.0


def npc_content_dest(
    feet_x: float,
    feet_y: float,
    box_w: float,
    box_h: float,
    content_w: float,
    content_h: float,
    *,
    feet_ratio: float = 0.92,
    scale: float | None = None,
) -> tuple[float, float, float, float]:
    """Uniform fit of opaque content inside the picture box.

    Pass a shared ``scale`` (from ``npc_shared_scale``) so every facing and walk
    phase uses the same pixels-per-body ratio — size and head/torso/leg proportions
    stay stable. Without ``scale``, fits this content alone (contain).

    Returns (left, top, width, height) with the bottom near the feet.
    """
    box_w = max(1.0, float(box_w))
    box_h = max(1.0, float(box_h))
    if content_w <= 0 or content_h <= 0:
        return feet_x - box_w / 2, feet_y - box_h * feet_ratio, box_w, box_h
    if scale is None:
        scale = npc_contain_scale(box_w, box_h, content_w, content_h)
    else:
        scale = max(0.0, float(scale))
    out_w = content_w * scale
    out_h = content_h * scale
    return feet_x - out_w / 2, feet_y - out_h * feet_ratio, out_w, out_h
