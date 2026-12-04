"""Direction grids for 4-way and 8-way turnaround sheets."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Direction:
    code: str
    label: str
    facing: str
    row: int
    col: int


CAMERAS: dict[str, tuple[str, str]] = {
    "side": (
        "측면 (눈높이)",
        "Use one fixed orthographic camera at neutral eye level for every cell. "
        "No perspective, no lens distortion, and no change in camera height. "
        "This is a character turnaround on a blank field, not a scene.",
    ),
    "topdown": (
        "탑다운",
        "Use one fixed high-angle top-down RPG camera for every cell, "
        "like a classic overhead adventure sprite. The camera pitch is identical "
        "in every cell. Only the character's facing direction changes.",
    ),
    "iso": (
        "아이소메트릭",
        "Use one fixed orthographic 2:1 isometric game camera for every cell. "
        "Do not switch to perspective or to a flat side view. "
        "Diagonal facings stay on the same isometric axes.",
    ),
}

# Row-major, center cell of the 3x3 is left empty. Same order as a typical
# compass sheet: NW N NE / W · E / SW S SE.
DIRECTIONS_8: tuple[Direction, ...] = (
    Direction("NW", "북서", "three-quarter view facing up-left (northwest)", 0, 0),
    Direction("N", "북", "back view facing away from the camera (north)", 0, 1),
    Direction("NE", "북동", "three-quarter view facing up-right (northeast)", 0, 2),
    Direction("W", "서", "left side profile facing screen-left (west)", 1, 0),
    Direction("E", "동", "right side profile facing screen-right (east)", 1, 2),
    Direction("SW", "남서", "three-quarter front view facing down-left (southwest)", 2, 0),
    Direction("S", "남", "front view facing the camera (south), matching the reference", 2, 1),
    Direction("SE", "남동", "three-quarter front view facing down-right (southeast)", 2, 2),
)

# 2x2 reading order: N E / S W.
DIRECTIONS_4: tuple[Direction, ...] = (
    Direction("N", "북", "back view facing away from the camera (north)", 0, 0),
    Direction("E", "동", "right side profile facing screen-right (east)", 0, 1),
    Direction("S", "남", "front view facing the camera (south), matching the reference", 1, 0),
    Direction("W", "서", "left side profile facing screen-left (west)", 1, 1),
)


# Clockwise from south, the order of rows in a walk sheet.
WALK_ORDER_8: tuple[str, ...] = ("S", "SW", "W", "NW", "N", "NE", "E", "SE")
WALK_ORDER_4: tuple[str, ...] = ("S", "W", "N", "E")

# Screen axes: +x east, +y south. Index 0 is east.
FACING_BY_SECTOR: tuple[str, ...] = ("E", "SE", "S", "SW", "W", "NW", "N", "NE")


def directions_for(count: int) -> tuple[Direction, ...]:
    if count == 4:
        return DIRECTIONS_4
    if count == 8:
        return DIRECTIONS_8
    raise ValueError("방향 수는 4 또는 8만 선택할 수 있습니다.")


def direction_by_code(count: int) -> dict[str, Direction]:
    return {direction.code: direction for direction in directions_for(count)}


def walk_order(count: int) -> tuple[Direction, ...]:
    codes = WALK_ORDER_8 if count == 8 else WALK_ORDER_4
    found = direction_by_code(count)
    return tuple(found[code] for code in codes)


def grid_shape(count: int) -> tuple[int, int]:
    if count == 4:
        return 2, 2
    if count == 8:
        return 3, 3
    raise ValueError("방향 수는 4 또는 8만 선택할 수 있습니다.")


def camera_prompt(camera: str) -> str:
    try:
        return CAMERAS[camera][1]
    except KeyError as exc:
        raise ValueError("카메라 시점을 선택하세요.") from exc


def camera_label(camera: str) -> str:
    try:
        return CAMERAS[camera][0]
    except KeyError as exc:
        raise ValueError("카메라 시점을 선택하세요.") from exc


def cell_instruction(direction: Direction, camera: str) -> str:
    """Describe one cell without letting the camera jump between views."""
    if camera == "topdown":
        return (
            "the same character from the fixed top-down camera, "
            f"{direction.facing}. Do not draw an eye-level portrait in this cell."
        )
    if camera == "iso":
        return (
            "the same character from the fixed 2:1 isometric camera, "
            f"{direction.facing}."
        )
    return f"the same character at eye level, {direction.facing}."
