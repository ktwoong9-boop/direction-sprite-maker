"""Build a 4-frame walk cycle for each facing, then align the feet."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from direction_sprite.config import AppConfig
from direction_sprite.generator import FrameFile, export_job_zip
from direction_sprite.layout import Direction, camera_prompt, cell_instruction, walk_order
from direction_sprite.motion import PHASE_LABELS, WALK_PHASES
from direction_sprite.openai_client import OpenAIError, edit_character_sheet
from direction_sprite.sheet import clean_sprite_sheet, clear_edge_bleed, place_rgba, slice_walk_cycle

FOOT_PAD = 4
RUN_BOB = 0.03
RUN_LIFT_MAX = 0.12
# Run sheets made before the six-cell run still load and play.
LEGACY_RUN_PHASES = 4
# Six-cell strips need wider cells so strides do not cross the seams.
MIN_DENSE_MOTION_SIZE = "1536x1536"
MIN_SCALE = 0.2
MAX_SCALE = 5.0
MIRROR_SOURCES = {"E": "W", "NE": "NW", "SE": "SW"}
# Combat clips are cardinal-only even on an 8-way idle/walk character.
CARDINAL_CODES = ("S", "W", "N", "E")
DIAGONAL_TO_CARDINAL = {"NE": "N", "NW": "N", "SE": "S", "SW": "S"}
PROPORTION_LOCK = (
    "Lock the body proportions of Image 1 in every cell: the same head-to-body ratio, "
    "the same torso length, the same leg length, and the same limb thickness. "
    "Do not enlarge the head, shorten the legs, or turn the figure more chibi. "
    "If the figure must shrink to fit a cell, scale the whole body uniformly."
)
FACE_LOCK = (
    "Match Image 1's face in every cell: the same face shape, eyes, nose, mouth, "
    "hairline, and hairstyle silhouette. Do not redesign, beautify, age, or swap the face. "
    "Keep the same art style and line weight on the head."
)
COMBAT_FIT = (
    "Each figure must fit entirely inside its own cell: at most about 50 percent of the cell width and "
    "70 percent of the cell height, centered, with a fully transparent gutter on every side. "
    "Shrink the whole body uniformly to fit; never keep a large head on a shorter body. "
    "Hair, hands, feet, weapons, and effects must never touch or cross a cell boundary. "
    "Never draw any part of one pose into a neighboring cell."
)
CancelCheck = Callable[[], bool]
Log = Callable[[str], None]


@dataclass
class WalkFrame:
    code: str
    label: str
    phase: int
    phase_label: str
    path: Path


@dataclass
class WalkResult:
    output_dir: Path
    sheet_path: Path | None
    frames: list[WalkFrame]
    errors: dict[str, str]
    zip_path: Path | None
    count: int
    kind: str = "walk"


@dataclass(frozen=True)
class MotionSpec:
    """One directional motion on a two-row sheet. Only the wording and the frame handling differ."""

    kind: str
    label: str
    # Two rows of len(phases) // 2 cells.
    phases: tuple[str, ...]
    lines: tuple[str, ...]
    guide: str
    # Cell order after a left-right flip. Steps swap so phase 1 stays the character's own left foot.
    mirror_order: tuple[int, ...]
    # Cells whose body height is the standing height. Crouched or tucked cells must not set the scale.
    measure: tuple[int, ...]
    # Cells with both feet off the ground. The field raises them, since every frame is pinned by its feet.
    airborne: tuple[int, ...] = ()
    # A finished motion in the same facing that this one is traced from, cell by cell.
    traced_from: str | None = None
    traced_guide: str = ""
    # Extra rules for every facing except straight front and back, where the legs overlap in silhouette.
    side_lines: tuple[str, ...] = ()
    # When true, only N/S/W/E are generated even if the standing sheet is 8-way.
    cardinal_only: bool = False

    @property
    def frames(self) -> int:
        return len(self.phases)

    @property
    def cols(self) -> int:
        return len(self.phases) // 2


WALK = MotionSpec(
    kind="walk",
    label="걷기",
    phases=PHASE_LABELS,
    lines=(
        "Create one looping walk cycle of the character in the attached images.",
        "Full body in every cell, the same scale, feet on the same ground line, head top at the same height.",
        "This is a walk, not a jump. The body stays at nearly the same height.",
        "Cell order is one loop: top-left, top-right, bottom-left, bottom-right, then back to top-left.",
        "- Top-left: contact pose. The character's own left foot is forward, the right foot is back, "
        "and the right arm swings forward.",
        "- Top-right: passing pose. Both feet are together under the hips and the arms are near the sides.",
        "- Bottom-left: contact pose. The character's own right foot is forward, the left foot is back, "
        "and the left arm swings forward.",
        "- Bottom-right: passing pose. Both feet are together under the hips and the other arm is slightly forward.",
        "The two contact poses are opposite steps of the same walk, not a copied frame and not a mirrored outfit.",
    ),
    guide="Image 2 is a front-view walk cycle used only as the foot-timing guide. "
    "Match Image 2's four phases in the same cell order",
    mirror_order=(2, 3, 0, 1),
    measure=(0, 1, 2, 3),
)

RUN = MotionSpec(
    kind="run",
    label="달리기",
    phases=("왼발 착지", "왼발 디딤", "공중", "오른발 착지", "오른발 디딤", "공중"),
    lines=(
        "Create one looping run cycle of the character in the attached images, six poses in time order.",
        "Full body in every cell, the same scale as Image 1, feet near the same ground line.",
        "Each figure must fit entirely inside its own cell: at most about 55 percent of the cell width and "
        "75 percent of the cell height, centered, with a fully transparent gutter on every side. "
        "Shrink the whole body uniformly to fit; never keep a large head on a shorter body. "
        "Feet, heels, toes, and hands must never touch or cross a cell boundary. "
        "If a natural stride is too wide, shorten it so the whole pose stays inside the cell. "
        "Never draw any part of one pose into a neighboring cell.",
        "This is a run, clearly faster than a walk: the torso leans forward, the knees lift high, "
        "and the arms, bent at the elbow, pump strongly opposite to the legs.",
        "Cell order is one loop: top row left to right, then bottom row left to right, then back to top-left. "
        "The top row is the stride on the character's own left foot, the bottom row the stride on the right foot.",
        "- Top-left: contact. The character's own left foot strikes the ground in front, heel first; "
        "the right leg is stretched behind; the right arm swings forward.",
        "- Top-middle: down. The left foot is flat on the ground directly under the hips with the knee bent, "
        "so the body is at its lowest; the right knee swings forward past the left leg; arms pass the sides.",
        "- Top-right: flight. The left leg has just pushed off and trails behind; the right knee is driven "
        "forward and up to hip height; both feet are off the ground; the left arm swings forward.",
        "- Bottom-left: contact. The character's own right foot strikes the ground in front, heel first; "
        "the left leg is stretched behind; the left arm swings forward.",
        "- Bottom-middle: down. The right foot is flat under the hips with the knee bent, body at its lowest; "
        "the left knee swings forward past the right leg; arms pass the sides.",
        "- Bottom-right: flight. The right leg trails behind after pushing off; the left knee is driven forward "
        "and up to hip height; both feet are off the ground; the right arm swings forward.",
        "The two rows are opposite strides of the same run, not copied frames and not a mirrored outfit.",
        "Check before finishing: all six cells are different poses, the two contact cells have different legs "
        "in front, and the two flight cells lift different knees.",
    ),
    guide="Image 2 is a front-view run cycle used only as the stride-timing guide. "
    "Match Image 2's six phases in the same cell order",
    mirror_order=(3, 4, 5, 0, 1, 2),
    measure=(0, 3),
    airborne=(2, 5),
    traced_from="walk",
    traced_guide="Image 2 is this character's walk cycle in exactly this facing, as 2 by 2 cells: its top-left "
    "is the step on the left foot and its bottom-left the step on the right foot. Use Image 2 only to see "
    "which leg is which in this facing: the leg in front in Image 2's top-left is the leg in front in the "
    "top-left run cell, and the leg in front in Image 2's bottom-left leads the bottom row. "
    "Copy the facing and the legs from Image 2, not its walking poses or speed",
    side_lines=(
        "Side-view running rules. They win over Image 2 if the two disagree.",
        "Name the legs by what the viewer sees: the near leg is the one closer to the camera and drawn in front "
        "of the body; the far leg is partly hidden behind the body and drawn a little darker.",
        "- Top-left: the {a} leg reaches far forward with the heel striking the ground; the {b} leg is stretched "
        "straight back with the toes just leaving the ground. The {b} arm swings forward, the {a} arm back.",
        "- Top-middle: the {a} foot is flat under the hips, knee bent, body lowest; the {b} leg folds and "
        "swings forward, its knee passing in front of the {a} knee.",
        "- Top-right: flight, both feet clearly above the ground. The {a} leg is stretched behind after pushing "
        "off; the {b} knee is driven up to hip height in front. The {a} arm swings forward.",
        "- Bottom-left: the {b} leg reaches far forward with the heel striking the ground; the {a} leg is "
        "stretched straight back. The {a} arm swings forward, the {b} arm back.",
        "- Bottom-middle: the {b} foot is flat under the hips, knee bent, body lowest; the {a} leg folds and "
        "swings forward, its knee passing in front of the {b} knee.",
        "- Bottom-right: flight, both feet clearly above the ground. The {b} leg is stretched behind; "
        "the {a} knee is driven up to hip height in front. The {b} arm swings forward.",
        "The legs make a clear scissor shape in the contact and flight cells, but keep the whole pose "
        "inside the cell with transparent gutters; shorten the stride rather than crossing a boundary. "
        "Lean the whole body forward about 15 degrees in every cell, elbows bent at 90 degrees.",
        "Check before finishing: the {a} leg is in front in the top-left cell and the {b} leg in the "
        "bottom-left cell. If any two cells look alike, or if any limb touches a cell edge, redraw them.",
    ),
)

JUMP = MotionSpec(
    kind="jump",
    label="점프",
    phases=("웅크리기", "도약", "공중", "착지"),
    lines=(
        "Create one jump in place of the character in the attached images, as four poses in time order.",
        "Full body in every cell at the same scale as Image 1. Keep the feet near the bottom of each cell; "
        "the game lifts the sprite by itself, so do not draw the character high up inside the cell.",
        "Each figure must stay entirely inside its own cell with a transparent gutter on every side. "
        "Feet, hands, and hair must never touch or cross a cell boundary into a neighbor above, below, "
        "or beside. Never draw any part of one pose into another cell.",
        "The jump goes straight up and the character keeps facing the same direction.",
        "Cell order in time: top-left, top-right, bottom-left, bottom-right.",
        "- Top-left: crouch. Knees bent, hips lowered, arms swung back, both feet flat on the ground.",
        "- Top-right: take-off. The body is stretched straight at full standing height, arms swinging up, "
        "toes just leaving the ground.",
        "- Bottom-left: top of the jump. Knees tucked up a little, arms up or out for balance, both feet in the air.",
        "- Bottom-right: landing. Both feet back on the ground, knees bent to absorb the impact, arms coming down.",
    ),
    guide="Image 2 is a front-view jump used only as the pose-timing guide. "
    "Match Image 2's four poses in the same cell order",
    mirror_order=(0, 1, 2, 3),
    measure=(1,),
)

ATTACK = MotionSpec(
    kind="attack",
    label="일반공격",
    phases=("준비", "예비", "타격", "타격여운", "회수", "복귀"),
    lines=(
        "Create one looping basic-attack cycle of the character in the attached images, six poses in time order.",
        "Full body in every cell at the same character scale as Image 1, feet near the same ground line.",
        COMBAT_FIT,
        "This is a short basic attack facing the locked direction. Keep the motion readable and snappy.",
        "Cell order is one loop: top row left to right, then bottom row left to right, then back to top-left.",
        "- Top-left: ready. Standing in a combat stance, weapon or fists ready, weight set.",
        "- Top-middle: wind-up. Pull the striking limb or weapon back to load the hit.",
        "- Top-right: strike. The hit lands or the weapon extends forward, still fully inside the cell.",
        "- Bottom-left: follow-through. The strike has just passed the target; the body still leans into it.",
        "- Bottom-middle: recover. The limb or weapon starts returning toward the body.",
        "- Bottom-right: return. Back to a ready standing pose that can loop into the first cell.",
        "All six cells are different poses of the same attack on the same character. "
        "Do not redesign the outfit or add a new weapon unless the user instructions ask for one.",
    ),
    guide="Image 2 is a front-view basic-attack cycle used only as the pose-timing guide. "
    "Match Image 2's six phases in the same cell order",
    mirror_order=(0, 1, 2, 3, 4, 5),
    measure=(0, 5),
    cardinal_only=True,
)

SPECIAL = MotionSpec(
    kind="special",
    label="필살기",
    phases=("준비", "기모으기", "발동", "타격", "여운", "복귀"),
    lines=(
        "Create one special-attack sequence of the character in the attached images, six poses in time order.",
        "Full body in every cell at the same character scale as Image 1, feet near the same ground line.",
        COMBAT_FIT,
        "This is a stronger special attack facing the locked direction. Make the pose more dramatic than a "
        "basic attack, but keep the identical character, face, and body proportions from Image 1.",
        "Any glow, aura, spark, or energy must stay tight around the body and fully inside the cell gutter. "
        "Do not draw long beams, huge slashes, ground cracks, or oversized effects that leave the cell or "
        "crop against the border.",
        "Cell order is one loop: top row left to right, then bottom row left to right, then back to top-left.",
        "- Top-left: ready. Combat stance before the special begins.",
        "- Top-middle: charge. Power gathering or tension near the hands or weapon; keep effects on the body.",
        "- Top-right: release. The special starts; the striking or casting pose begins, still fully in-cell.",
        "- Bottom-left: impact. The special peaks with a compact effect around the character.",
        "- Bottom-middle: afterglow. The power fades; the body eases out of the peak pose.",
        "- Bottom-right: return. Back to a ready standing pose that matches Image 1's proportions.",
        "All six cells are different poses of the same special on the same person. "
        "Do not redesign the face, hair, or outfit unless the user instructions ask for it.",
    ),
    guide="Image 2 is a front-view special-attack sequence used only as the pose-timing guide. "
    "Match Image 2's six phases in the same cell order",
    mirror_order=(0, 1, 2, 3, 4, 5),
    measure=(0, 5),
    cardinal_only=True,
)

MOTIONS = {spec.kind: spec for spec in (WALK, RUN, JUMP, ATTACK, SPECIAL)}


def combat_facing(code: str) -> str:
    """Map an 8-way facing onto the cardinal clip used for attack/special."""
    return DIAGONAL_TO_CARDINAL.get(code, code)


def build_motion_prompt(
    spec: MotionSpec,
    direction: Direction,
    camera: str,
    extra: str,
    *,
    timed_by_front: bool,
    traced: bool = False,
) -> str:
    pose = cell_instruction(direction, camera)
    lines = [
        spec.lines[0],
        "Keep the same identity, face, hair, outfit, colors, proportions, accessories, and art style.",
        PROPORTION_LOCK,
        FACE_LOCK,
        "Asymmetric costume details stay on the character's own left and right. Do not mirror the design.",
        camera_prompt(camera),
        f"Facing locked for every cell: {pose}",
        "Do not turn the body toward another direction. Do not change the camera between cells.",
        f"Layout: a perfect {spec.cols} columns by 2 rows of equal cells, read left to right, top to bottom.",
        "No grid lines, borders, labels, numbers, arrows, floor, cast shadow, scenery, or text.",
        "The background of every cell is fully transparent.",
        *spec.lines[1:],
    ]
    if traced:
        lines.append(f"Image 1 is the character already facing the correct direction. {spec.traced_guide}.")
    elif timed_by_front:
        lines.append(
            "Image 1 is the character already facing the correct direction. "
            f"{spec.guide}, but do not copy Image 2's facing."
        )
    else:
        lines.append(
            "Image 1 is the standing front view to animate. "
            "If Image 2 is present, it is the same character and only reinforces identity."
        )
    if direction.code not in ("N", "S"):
        # The top-left stride is the character's own left foot, which is the near leg only when facing west.
        near_first = "W" in direction.code
        legs = {"a": "near" if near_first else "far", "b": "far" if near_first else "near"}
        lines.extend(line.format(**legs) for line in spec.side_lines)
    note = extra.strip()
    if note:
        lines.append(
            f"Additional user instructions. These must not override the {spec.cols} by 2 layout, "
            f"the phase order, the facing, or the transparent background: {note}"
        )
    return "\n".join(lines)


def reference_height(frames: list[Image.Image]) -> int | None:
    """Median torso height. Raised arms do not count, so actions stay the standing size."""
    heights = [height for frame in frames if (height := _body_height(frame)) > 0]
    if not heights:
        return None
    return sorted(heights)[len(heights) // 2]


def match_clips(
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
    *,
    target_height: int | None = None,
) -> tuple[dict[str, Image.Image], dict[str, list[Image.Image]], tuple[int, int]]:
    """Put standing and walking frames on one cell, at the standing body's height."""
    idle_out, walk_out, _actions, cell, _body = match_all(
        idle, walk, {}, target_height=target_height
    )
    return idle_out, walk_out, cell


def match_clips_by_facing(
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
    *,
    target_height: int | None = None,
) -> tuple[dict[str, Image.Image], dict[str, list[Image.Image]], tuple[int, int]]:
    """Match each facing's walk to that facing's idle on its own cell.

    One shared cell across all facings pads a narrow view (snake from the north)
    inside a side-view stride width. Per-facing cells keep fill similar to idle.
    A shared ``target_height`` keeps head/torso/leg proportions at one body scale
    for every facing and walk phase.
    """
    idle_out: dict[str, Image.Image] = {}
    walk_out: dict[str, list[Image.Image]] = {}
    max_w = 1
    max_h = 1
    codes = [direction.code for direction in walk_order(4)]
    target = target_height or reference_height(
        [idle[code] for code in codes if code in idle]
    )
    for code in codes:
        if code not in idle or code not in walk or not walk[code]:
            continue
        one_idle, one_walk, cell = match_clips(
            {code: idle[code]}, {code: walk[code]}, target_height=target
        )
        idle_out[code] = one_idle[code]
        walk_out[code] = one_walk[code]
        max_w = max(max_w, cell[0])
        max_h = max(max_h, cell[1])
    return idle_out, walk_out, (max_w, max_h)


def match_all(
    idle: dict[str, Image.Image],
    walk: dict[str, list[Image.Image]],
    actions: dict[str, list[Image.Image]],
    *,
    target_height: int | None = None,
) -> tuple[
    dict[str, Image.Image],
    dict[str, list[Image.Image]],
    dict[str, list[Image.Image]],
    tuple[int, int],
    int,
]:
    """Match standing, walking, and action frames to the standing body height."""
    idle_out, motions_out, action_out, cell, body_height = match_motions(
        idle, {"walk": walk}, actions, target_height=target_height
    )
    return idle_out, motions_out.get("walk", {}), action_out, cell, body_height


def match_motions(
    idle: dict[str, Image.Image],
    motions: dict[str, dict[str, list[Image.Image]]],
    actions: dict[str, list[Image.Image]],
    *,
    target_height: int | None = None,
) -> tuple[
    dict[str, Image.Image],
    dict[str, dict[str, list[Image.Image]]],
    dict[str, list[Image.Image]],
    tuple[int, int],
    int,
]:
    """Put standing, every directional motion, and action frames on one cell at the standing height."""
    sequence: list[Image.Image] = []
    marks: list[tuple[str, str]] = []
    groups: list[int] = []
    measured: list[bool] = []
    group_id = 0

    def add_group(kind: str, code: str, frames: list[Image.Image], measure: tuple[int, ...]) -> None:
        nonlocal group_id
        for index, frame in enumerate(frames):
            marks.append((kind, code))
            sequence.append(frame)
            groups.append(group_id)
            measured.append(index in measure)
        group_id += 1

    for code, image in idle.items():
        add_group("idle", code, [image], (0,))
        for kind, clips in motions.items():
            frames = clips.get(code) or []
            roles = frame_roles(kind, len(frames))
            if roles is not None:
                add_group(kind, code, frames, roles[0])
    for action_id, frames in actions.items():
        if len(frames) == WALK_PHASES:
            add_group("action", action_id, frames, tuple(range(WALK_PHASES)))
    if not sequence:
        return {}, {}, {}, (1, 1), 1
    target = target_height or reference_height(list(idle.values())) or reference_height(sequence)
    placed, cell, body_height = align_to_feet(
        sequence,
        target_height=target,
        scale_groups=groups,
        measured=measured,
    )
    idle_out: dict[str, Image.Image] = {}
    motions_out: dict[str, dict[str, list[Image.Image]]] = {}
    action_out: dict[str, list[Image.Image]] = {}
    for (kind, code), image in zip(marks, placed):
        if kind == "idle":
            idle_out[code] = image
        elif kind == "action":
            action_out.setdefault(code, []).append(image)
        else:
            motions_out.setdefault(kind, {}).setdefault(code, []).append(image)
    return idle_out, motions_out, action_out, cell, body_height


def frame_roles(kind: str, count: int) -> tuple[tuple[int, ...], tuple[int, ...]] | None:
    """Scale cells and airborne cells for a clip of this length, or None if the length is unknown."""
    spec = MOTIONS.get(kind, WALK)
    if count == spec.frames:
        return spec.measure, spec.airborne
    if kind == "run" and count == LEGACY_RUN_PHASES:
        return (0, 2), (1, 3)
    return None


def run_lifts(frames: list[Image.Image], body_height: int) -> list[float]:
    """How far to raise each run frame above the ground, as a fraction of the body height.

    Frames are pinned by their lowest pixel, so a tucked airborne frame would sink
    below the contact frames. Raise it back to the contact head height, then a bit
    more, so the body peaks in the air instead of dipping.
    """
    roles = frame_roles("run", len(frames))
    if roles is None or body_height <= 0:
        return [0.0] * len(frames)
    contacts, airborne = roles
    tops = []
    for frame in frames:
        box = frame.getchannel("A").getbbox()
        tops.append(box[1] if box else 0)
    contact_top = min(tops[index] for index in contacts)
    lifts = []
    for index, top in enumerate(tops):
        if index not in airborne:
            lifts.append(0.0)
            continue
        sink = max(0, top - contact_top) / body_height
        lifts.append(min(RUN_LIFT_MAX, sink + RUN_BOB))
    return lifts


def align_to_feet(
    frames: list[Image.Image],
    target_height: int | None = None,
    scale_groups: list[int] | None = None,
    measured: list[bool] | None = None,
) -> tuple[list[Image.Image], tuple[int, int], int]:
    """Scale sprites to one torso height and pin the chest and the feet.

    The chest, not the outer silhouette, stays on the cell center. An arm
    waving to one side therefore does not drag the body with it. Frames that
    share a scale group keep one scale, so a nod or a step is not resized away.
    """
    if not frames:
        blank = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        return [blank], (32, 32), 32
    resample = (
        Image.Resampling.NEAREST
        if max(max(frame.size) for frame in frames) <= 256
        else Image.Resampling.LANCZOS
    )
    crops: list[Image.Image | None] = []
    metrics: list[tuple[int, int] | None] = []
    for frame in frames:
        box = _opaque_bbox(frame)
        if box is None:
            crops.append(None)
            metrics.append(None)
            continue
        crop = frame.crop(box)
        crops.append(crop)
        metrics.append(_body_metrics(crop))
    body_heights = [item[1] for item in metrics if item is not None]
    if not body_heights:
        size = frames[0].size
        return [Image.new("RGBA", size, (0, 0, 0, 0)) for _ in frames], size, max(1, size[1])

    target = target_height or sorted(body_heights)[len(body_heights) // 2]
    group_scale = _group_scales(metrics, scale_groups, target, measured)
    fitted: list[Image.Image | None] = []
    placed_metrics: list[tuple[int, int, int] | None] = []
    for index, crop in enumerate(crops):
        if crop is None or metrics[index] is None or crop.height <= 0:
            fitted.append(None)
            placed_metrics.append(None)
            continue
        scale = group_scale[index]
        if abs(scale - 1) > 0.02:
            crop = crop.resize(
                (max(1, round(crop.width * scale)), max(1, round(crop.height * scale))),
                resample,
            )
        core_x, _body_height = _body_metrics(crop)
        fitted.append(crop)
        placed_metrics.append((core_x, crop.height, crop.width))

    usable = [item for item in placed_metrics if item is not None]
    left_room = max(item[0] for item in usable)
    right_room = max(item[2] - item[0] for item in usable)
    side = max(left_room, right_room) + FOOT_PAD
    anchor_x = side
    cell_w = side * 2
    above = max(item[1] for item in usable)
    cell_h = above + FOOT_PAD * 2
    ground = cell_h - FOOT_PAD
    placed: list[Image.Image] = []
    for crop, item in zip(fitted, placed_metrics):
        canvas = Image.new("RGBA", (cell_w, cell_h), (0, 0, 0, 0))
        if crop is not None and item is not None:
            core_x, foot_y, _width = item
            place_rgba(canvas, crop, (anchor_x - core_x, ground - foot_y))
        placed.append(canvas)
    return placed, (cell_w, cell_h), target


def _group_scales(
    metrics: list[tuple[int, int] | None],
    scale_groups: list[int] | None,
    target: int,
    measured: list[bool] | None = None,
) -> list[float]:
    buckets: dict[int, list[int]] = {}
    fallback: dict[int, list[int]] = {}
    group_ids: list[int] = []
    for index, item in enumerate(metrics):
        group_id = scale_groups[index] if scale_groups and index < len(scale_groups) else index
        group_ids.append(group_id)
        if item is None:
            continue
        fallback.setdefault(group_id, []).append(item[1])
        if measured is None or index >= len(measured) or measured[index]:
            buckets.setdefault(group_id, []).append(item[1])
    for group_id, heights in fallback.items():
        buckets.setdefault(group_id, heights)
    chosen: dict[int, float] = {}
    for group_id, heights in buckets.items():
        median = sorted(heights)[len(heights) // 2]
        chosen[group_id] = min(MAX_SCALE, max(MIN_SCALE, target / max(1, median)))
    return [chosen.get(group_id, 1.0) for group_id in group_ids]


def generated_codes(
    count: int,
    mirror: bool,
    only: set[str] | None = None,
    *,
    kind: str | None = None,
) -> list[str]:
    """Directions that need an image edit. Mirrored facings are drawn from their source instead."""
    codes = [direction.code for direction in walk_order(count)]
    spec = MOTIONS.get(kind) if kind else None
    if spec is not None and spec.cardinal_only:
        allowed = set(CARDINAL_CODES)
        codes = [code for code in codes if code in allowed]
        if only is not None:
            only = {combat_facing(code) for code in only}
    if only is not None:
        wanted = {MIRROR_SOURCES.get(code, code) if mirror else code for code in only}
        codes = [code for code in codes if code in wanted]
    if mirror:
        codes = [code for code in codes if code not in MIRROR_SOURCES]
    return codes


def mirror_walk_strip(strip: Image.Image, order: tuple[int, ...] = WALK.mirror_order) -> Image.Image:
    """Flip every cell. With the default order the two steps swap, so phase 1 is still the left foot."""
    frames = slice_walk_cycle(strip, len(order))
    cols = len(order) // 2
    # Frames from an adaptive cut differ in size; pack them on a roomy common cell
    # with an empty gap so the mirrored strip re-slices without losing any pixels.
    pad = max(8, max(frame.width for frame in frames) // 20)
    cell_w = max(frame.width for frame in frames) + pad * 2
    cell_h = max(frame.height for frame in frames) + pad * 2
    sheet = Image.new("RGBA", (cell_w * cols, cell_h * 2), (0, 0, 0, 0))
    for index, source in enumerate(order):
        flipped = frames[source].transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        x = (index % cols) * cell_w + (cell_w - flipped.width) // 2
        y = (index // cols) * cell_h + cell_h - pad - flipped.height
        place_rgba(sheet, flipped, (x, y))
    return sheet


def generate_motion(
    config: AppConfig,
    *,
    kind: str = "walk",
    idle_frames: list[FrameFile],
    output_dir: Path,
    count: int,
    camera: str,
    extra: str,
    remove_background: bool,
    tolerance: int,
    only: set[str] | None,
    log: Log,
    should_cancel: CancelCheck | None = None,
    mirror: bool = False,
) -> WalkResult:
    spec = MOTIONS[kind]
    order = walk_order(count)
    idle = {frame.code: _load_rgba(frame.path) for frame in idle_frames}
    missing = [direction.label for direction in order if direction.code not in idle]
    if missing:
        raise ValueError(f"서 있는 그림이 없습니다: {', '.join(missing)}")

    motion_dir = output_dir / spec.kind
    strip_dir = motion_dir / "strips"
    prompt_dir = motion_dir / "prompts"
    frame_dir = motion_dir / "frames"
    for folder in (strip_dir, prompt_dir, frame_dir):
        folder.mkdir(parents=True, exist_ok=True)

    errors: dict[str, str] = {}
    cancelled = False
    codes = generated_codes(count, mirror, only, kind=spec.kind)
    targets = [direction for direction in order if direction.code in codes]
    total = len(targets)
    if mirror:
        log(f"좌우 대칭: 동쪽 방향은 서쪽 {spec.label}를 뒤집어 만듭니다.")
    motion_size = _motion_image_size(config.image_size, spec)
    if motion_size != config.image_size:
        log(f"{spec.label}는 칸이 좁지 않도록 {motion_size}로 요청합니다 (설정 {config.image_size}).")
    for index, direction in enumerate(targets, start=1):
        if should_cancel and should_cancel():
            cancelled = True
            errors["cancelled"] = "남은 방향은 만들지 않고 멈췄습니다."
            log(f"{spec.label} 생성을 멈췄습니다.")
            break
        traced = (
            output_dir / spec.traced_from / "strips" / f"{direction.code}.png" if spec.traced_from else None
        )
        if traced is not None and not traced.is_file():
            traced = None
        if traced is None and direction.code != "S" and not (strip_dir / "S.png").exists():
            errors[direction.code] = f"정면 {spec.label} 시트가 없어 만들지 않았습니다."
            log(f"{direction.label}: 정면 {spec.label}가 먼저 필요합니다.")
            continue
        if traced is None and direction.code == "S" and any(
            (strip_dir / f"{other.code}.png").is_file() for other in order if other.code != "S"
        ):
            log(f"정면 {spec.label}를 다시 만들면 다른 방향과 타이밍이 어긋날 수 있습니다.")
        log(f"{spec.label} {index}/{total}: {direction.label} ({direction.code})")
        try:
            _generate_direction(
                config,
                spec,
                direction,
                camera=camera,
                extra=extra,
                idle_image=idle[direction.code],
                reference_path=output_dir / "reference.png",
                front_strip=strip_dir / "S.png",
                traced_strip=traced,
                strip_dir=strip_dir,
                prompt_dir=prompt_dir,
                remove_background=remove_background,
                tolerance=tolerance,
            )
        except OpenAIError as exc:
            errors[direction.code] = str(exc)
            log(f"{direction.label} 실패: {exc}")
        except Exception as exc:
            errors[direction.code] = str(exc)
            log(f"{direction.label} 실패: {exc}")

    mirrored: list[str] = []
    if mirror:
        fresh = {direction.code for direction in targets if direction.code not in errors}
        mirrored = _mirror_strips(spec, order, strip_dir, fresh, errors, log)

    standing_height = reference_height(list(idle.values()))
    if standing_height:
        log(f"{spec.label} 그림의 키를 서 있는 그림({standing_height}px)에 맞춥니다.")
    frames, sheet_path = _publish(
        spec,
        order,
        strip_dir,
        frame_dir,
        motion_dir,
        log,
        errors,
        standing_height,
    )
    zip_path = _write_walk_zip(spec, motion_dir, sheet_path, frames) if sheet_path else None
    _write_walk_manifest(motion_dir, spec, count, camera, cancelled, mirrored, errors, frames)
    if sheet_path:
        log(f"{spec.label} 시트 저장: {sheet_path}")
    else:
        log(f"완성된 {spec.label} 시트가 없습니다.")
    _refresh_export(output_dir, log)
    return WalkResult(output_dir, sheet_path, frames, errors, zip_path, count, spec.kind)


def reclean_motion(
    output_dir: Path,
    *,
    kind: str = "walk",
    idle_frames: list[FrameFile],
    remove_background: bool,
    tolerance: int,
    strength: str,
    log: Log,
) -> bool:
    """Clean every saved AI original of one motion again and rebuild its sheet. No image request."""
    spec = MOTIONS[kind]
    walk_dir = output_dir / spec.kind
    strip_dir = walk_dir / "strips"
    manifest_path = walk_dir / "manifest.json"
    if not manifest_path.is_file() or not strip_dir.is_dir():
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    count = int(manifest.get("directions") or 8)
    order = walk_order(count)
    cleaned: set[str] = set()
    for direction in order:
        raw_path = strip_dir / f"{direction.code}_raw.png"
        if not raw_path.is_file():
            continue
        _write_strip(
            strip_dir / f"{direction.code}.png",
            _clean_sheet(raw_path.read_bytes(), remove_background, tolerance, strength),
        )
        cleaned.add(direction.code)
        log(f"{spec.label} {direction.label}: 원본에서 다시 정리했습니다.")
    if not cleaned:
        log(f"{spec.label} 원본이 없어 건너뜁니다.")
        return False
    errors: dict[str, str] = {}
    flipped_sources = {
        source
        for target, source in MIRROR_SOURCES.items()
        if source in cleaned and not (strip_dir / f"{target}_raw.png").is_file()
    }
    _mirror_strips(spec, order, strip_dir, flipped_sources, errors, log)
    mirrored = [
        direction.code
        for direction in order
        if direction.code in MIRROR_SOURCES
        and (strip_dir / f"{direction.code}.png").is_file()
        and not (strip_dir / f"{direction.code}_raw.png").is_file()
    ]
    idle = [_load_rgba(frame.path) for frame in idle_frames]
    frames, sheet_path = _publish(
        spec,
        order,
        strip_dir,
        walk_dir / "frames",
        walk_dir,
        log,
        errors,
        reference_height(idle),
    )
    if sheet_path:
        _write_walk_zip(spec, walk_dir, sheet_path, frames)
    _write_walk_manifest(
        walk_dir,
        spec,
        count,
        str(manifest.get("camera") or "side"),
        False,
        mirrored,
        errors,
        frames,
    )
    return True


def _write_walk_manifest(
    walk_dir: Path,
    spec: MotionSpec,
    count: int,
    camera: str,
    cancelled: bool,
    mirrored: list[str],
    errors: dict[str, str],
    frames: list[WalkFrame],
) -> None:
    manifest = {
        "motion": spec.kind,
        "directions": count,
        "camera": camera,
        "phases": list(spec.phases),
        "cancelled": cancelled,
        "mirrored": mirrored,
        "errors": errors,
        "frames": [
            {
                "code": frame.code,
                "label": frame.label,
                "phase": frame.phase,
                "phase_label": frame.phase_label,
                "file": frame.path.name,
            }
            for frame in frames
        ],
    }
    (walk_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _generate_direction(
    config: AppConfig,
    spec: MotionSpec,
    direction: Direction,
    *,
    camera: str,
    extra: str,
    idle_image: Image.Image,
    reference_path: Path,
    front_strip: Path,
    strip_dir: Path,
    prompt_dir: Path,
    traced_strip: Path | None = None,
    remove_background: bool,
    tolerance: int,
) -> None:
    timed_by_front = direction.code != "S"
    traced = traced_strip is not None
    prompt = build_motion_prompt(spec, direction, camera, extra, timed_by_front=timed_by_front, traced=traced)
    (prompt_dir / f"{direction.code}.txt").write_text(prompt, encoding="utf-8")
    images = [(f"idle_{direction.code}.png", _png_bytes(idle_image), "image/png")]
    if traced_strip is not None:
        images.append((f"{spec.traced_from}_{direction.code}.png", traced_strip.read_bytes(), "image/png"))
    elif timed_by_front:
        images.append((f"front_{spec.kind}.png", front_strip.read_bytes(), "image/png"))
    elif reference_path.is_file():
        images.append(("character.png", reference_path.read_bytes(), "image/png"))
    size = _motion_image_size(config.image_size, spec)
    raw = edit_character_sheet(
        config.api_key,
        images=images,
        prompt=prompt,
        model=config.image_model,
        size=size,
        quality=config.image_quality,
    )
    cleaned = _clean_sheet(raw, remove_background, tolerance, config.cleanup_strength)
    _write_strip(strip_dir / f"{direction.code}.png", cleaned)
    (strip_dir / f"{direction.code}_raw.png").write_bytes(raw)


def _write_strip(destination: Path, image: Image.Image) -> None:
    temporary = destination.with_suffix(".tmp.png")
    temporary.write_bytes(_png_bytes(image))
    temporary.replace(destination)


def _mirror_strips(
    spec: MotionSpec,
    order: tuple[Direction, ...],
    strip_dir: Path,
    fresh: set[str],
    errors: dict[str, str],
    log: Log,
) -> list[str]:
    """Rebuild mirrored facings whose source was just drawn or that have no strip yet."""
    labels = {direction.code: direction.label for direction in order}
    done: list[str] = []
    for direction in order:
        source = MIRROR_SOURCES.get(direction.code)
        if source is None or source not in labels:
            continue
        destination = strip_dir / f"{direction.code}.png"
        if source not in fresh and destination.is_file():
            continue
        source_path = strip_dir / f"{source}.png"
        if not source_path.is_file():
            errors[direction.code] = f"{labels[source]} {spec.label}가 없어 좌우 대칭으로 만들지 못했습니다."
            log(f"{direction.label}: {labels[source]} {spec.label}가 먼저 필요합니다.")
            continue
        try:
            flipped = mirror_walk_strip(_load_rgba(source_path), spec.mirror_order)
        except Exception as exc:
            errors[direction.code] = f"좌우 대칭 실패: {exc}"
            log(f"{direction.label} 좌우 대칭 실패: {exc}")
            continue
        _write_strip(destination, flipped)
        (strip_dir / f"{direction.code}_raw.png").unlink(missing_ok=True)
        errors.pop(direction.code, None)
        done.append(direction.code)
        log(f"{direction.label}: {labels[source]} {spec.label}를 좌우로 뒤집어 만들었습니다.")
    return done


def _publish(
    spec: MotionSpec,
    order: tuple[Direction, ...],
    strip_dir: Path,
    frame_dir: Path,
    walk_dir: Path,
    log: Log,
    errors: dict[str, str],
    standing_height: int | None = None,
) -> tuple[list[WalkFrame], Path | None]:
    grouped: list[tuple[Direction, list[Image.Image]]] = []
    for direction in order:
        strip_path = strip_dir / f"{direction.code}.png"
        if not strip_path.is_file():
            continue
        try:
            cells = [
                clear_edge_bleed(cell) for cell in slice_walk_cycle(_load_rgba(strip_path), spec.frames)
            ]
            grouped.append((direction, cells))
        except Exception as exc:
            errors[direction.code] = f"칸 나누기 실패: {exc}"
            log(f"{direction.label} 칸 나누기 실패: {exc}")
    if not grouped:
        return [], None

    flat = [frame for _direction, frames in grouped for frame in frames]
    groups: list[int] = []
    measured: list[bool] = []
    for index, (_direction, frames) in enumerate(grouped):
        groups.extend([index] * len(frames))
        measured.extend(phase in spec.measure for phase in range(len(frames)))
    placed, _size, _body = align_to_feet(
        flat,
        target_height=standing_height,
        scale_groups=groups,
        measured=measured,
    )
    for old in frame_dir.glob("*.png"):
        old.unlink()
    cursor = 0
    rows: list[list[Image.Image]] = []
    saved: list[WalkFrame] = []
    for direction, frames in grouped:
        row = placed[cursor : cursor + len(frames)]
        cursor += len(frames)
        rows.append(row)
        for phase, image in enumerate(row, start=1):
            path = frame_dir / f"{direction.code}_{phase:02d}.png"
            image.save(path, format="PNG")
            saved.append(
                WalkFrame(direction.code, direction.label, phase, spec.phases[phase - 1], path)
            )
    sheet = _assemble(rows)
    sheet_path = walk_dir / f"{spec.kind}_sheet.png"
    sheet.save(sheet_path, format="PNG")
    return saved, sheet_path


def _assemble(rows: list[list[Image.Image]]) -> Image.Image:
    cell_w, cell_h = rows[0][0].size
    width = max(len(row) for row in rows)
    sheet = Image.new("RGBA", (cell_w * width, cell_h * len(rows)), (0, 0, 0, 0))
    for row_index, row in enumerate(rows):
        for col_index, frame in enumerate(row):
            place_rgba(sheet, frame, (col_index * cell_w, row_index * cell_h))
    return sheet


def _write_walk_zip(spec: MotionSpec, walk_dir: Path, sheet_path: Path, frames: list[WalkFrame]) -> Path:
    zip_path = walk_dir / f"{spec.kind}_sheet.zip"
    with ZipFile(zip_path, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(sheet_path, arcname=sheet_path.name)
        for frame in frames:
            archive.write(frame.path, arcname=f"frames/{frame.path.name}")
    return zip_path


def _motion_image_size(configured: str, spec: MotionSpec) -> str:
    """Widen dense sheets so poses and small effects stay inside each cell."""
    if spec.kind in ("attack", "special"):
        target = "2048x2048"
    elif spec.frames >= 6:
        target = MIN_DENSE_MOTION_SIZE
    else:
        return configured
    try:
        width = int(str(configured).split("x", 1)[0])
        minimum = int(target.split("x", 1)[0])
    except ValueError:
        return target
    return configured if width >= minimum else target


def _clean_sheet(raw: bytes, remove_background: bool, tolerance: int, strength: str) -> Image.Image:
    return clean_sprite_sheet(
        Image.open(BytesIO(raw)),
        remove_background=remove_background,
        tolerance=tolerance,
        strength=strength,
    )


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


def _content_height(image: Image.Image) -> int:
    box = _opaque_bbox(image)
    if box is None:
        return 0
    return box[3] - box[1]


def _body_height(image: Image.Image) -> int:
    box = _opaque_bbox(image)
    if box is None:
        return 0
    _core_x, height = _body_metrics(image.crop(box))
    return height


def _body_metrics(crop: Image.Image) -> tuple[int, int]:
    """Torso x and head-to-feet height, ignoring arms that stick out above the body.

    The head is found above the torso, but the feet are the lowest pixel anywhere:
    in a side-view stride the feet land far in front of and behind the torso.
    """
    width, height = crop.size
    if width <= 0 or height <= 0:
        return 0, 1
    pixels = crop.getchannel("A").load()
    top = int(height * 0.30)
    bottom = int(height * 0.75)
    if bottom <= top:
        top, bottom = 0, height
    counts = [0] * width
    for y in range(top, bottom):
        for x in range(width):
            if pixels[x, y] >= 16:
                counts[x] += 1
    peak = max(counts) if counts else 0
    if peak <= 0:
        return width // 2, max(1, height)
    # The chest covers the whole torso band. An outstretched arm covers only a few rows.
    xs = [x for x, count in enumerate(counts) if count >= max(1, int(peak * 0.65))]
    core_x = xs[len(xs) // 2]
    band = max(1, int(width * 0.14))
    x0 = max(0, core_x - band)
    x1 = min(width, core_x + band + 1)
    rows = [y for y in range(height) if any(pixels[x, y] >= 16 for x in range(x0, x1))]
    if not rows:
        return core_x, max(1, height)
    return core_x, max(1, height - rows[0])


def _opaque_bbox(image: Image.Image) -> tuple[int, int, int, int] | None:
    alpha = image.getchannel("A")
    mask = alpha.point(lambda value: 255 if value >= 16 else 0)
    return mask.getbbox()
