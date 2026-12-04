"""Facing and movement shared by the walk sheet and the field test."""

from __future__ import annotations

import math

from direction_sprite.layout import FACING_BY_SECTOR

WALK_PHASES = 4
PHASE_LABELS = ("왼발", "모음", "오른발", "모음")


def move_vector(dx: int, dy: int) -> tuple[float, float]:
    """Unit vector. Diagonals keep the same speed as the cardinal directions."""
    if dx == 0 and dy == 0:
        return 0.0, 0.0
    length = math.hypot(dx, dy)
    return dx / length, dy / length


def facing_code(dx: float, dy: float, count: int) -> str | None:
    """Nearest sprite facing. +x is east and +y is south, matching the screen."""
    if dx == 0 and dy == 0:
        return None
    if count == 4:
        if abs(dx) >= abs(dy):
            return "E" if dx > 0 else "W"
        return "S" if dy > 0 else "N"
    if count != 8:
        raise ValueError("방향 수는 4 또는 8만 선택할 수 있습니다.")
    sector = math.pi / 4
    turned = (math.atan2(dy, dx) + sector / 2) % math.tau
    return FACING_BY_SECTOR[int(turned // sector) % 8]


def input_axes(held: set[str]) -> tuple[int, int]:
    dx = int("right" in held) - int("left" in held)
    dy = int("down" in held) - int("up" in held)
    return dx, dy
