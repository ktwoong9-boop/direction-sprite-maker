"""Light screen overlays for map weather. Particles follow the visible view only."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
)

EFFECT_NONE = ""
EFFECT_SNOW = "snow"
EFFECT_RAIN = "rain"
EFFECT_SUN = "sun"
EFFECT_DARK = "dark"
DARK_RADIUS_TILES = 2.8
EFFECT_CHOICES = (
    (EFFECT_NONE, "없음"),
    (EFFECT_SNOW, "눈"),
    (EFFECT_RAIN, "비"),
    (EFFECT_SUN, "햇살"),
    (EFFECT_DARK, "어둠"),
)


def normalize_effect(value: object) -> str:
    text = str(value or "").strip().lower()
    if text in {EFFECT_SNOW, EFFECT_RAIN, EFFECT_SUN, EFFECT_DARK}:
        return text
    return EFFECT_NONE


def paint_weather(
    painter: QPainter,
    effect: object,
    rect: QRectF,
    clock: float,
    focus: QPointF | None = None,
    clear_radius: float | None = None,
) -> None:
    """Draw weather inside rect. Cost depends on the view size, not the map size."""
    kind = normalize_effect(effect)
    if not kind or rect.width() <= 1 or rect.height() <= 1:
        return
    painter.save()
    painter.setClipRect(rect)
    if kind == EFFECT_SNOW:
        _paint_snow(painter, rect, clock)
    elif kind == EFFECT_RAIN:
        _paint_rain(painter, rect, clock)
    elif kind == EFFECT_DARK:
        center = focus if focus is not None else rect.center()
        radius = clear_radius if clear_radius is not None and clear_radius > 1 else min(rect.width(), rect.height()) * 0.28
        _paint_dark(painter, rect, center, radius)
    else:
        _paint_sun(painter, rect, clock)
    painter.restore()


def _particle_count(rect: QRectF, dense: int) -> int:
    area = max(1.0, rect.width() * rect.height())
    return max(10, min(dense, int(area / 8500)))


def _paint_snow(painter: QPainter, rect: QRectF, clock: float) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(245, 248, 255, 190))
    width = rect.width()
    height = rect.height()
    for index in range(_particle_count(rect, 80)):
        drift = 10 + (index % 5) * 3
        fall = 22 + (index % 7) * 4
        x = rect.left() + ((index * 73) + clock * drift) % width
        y = rect.top() + ((index * 47) + clock * fall) % height
        size = 1.6 + (index % 3) * 0.7
        painter.drawEllipse(QPointF(x, y), size, size)


def _paint_dark(painter: QPainter, rect: QRectF, focus: QPointF, clear_radius: float) -> None:
    """Clear circle, then fog that thickens with distance. One gradient, view-sized."""
    painter.setPen(Qt.PenStyle.NoPen)
    far = 1.0
    for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
        far = max(far, math.hypot(corner.x() - focus.x(), corner.y() - focus.y()))
    if clear_radius >= far:
        return
    edge = min(0.98, max(0.0, clear_radius / far))
    fog = QRadialGradient(focus, far)
    fog.setColorAt(0.0, QColor(4, 6, 12, 0))
    fog.setColorAt(edge, QColor(4, 6, 12, 0))
    fog.setColorAt(edge + (1.0 - edge) * 0.18, QColor(4, 6, 12, 128))
    fog.setColorAt(edge + (1.0 - edge) * 0.42, QColor(3, 4, 10, 196))
    fog.setColorAt(edge + (1.0 - edge) * 0.70, QColor(2, 3, 8, 232))
    fog.setColorAt(1.0, QColor(1, 2, 6, 248))
    painter.fillRect(rect, fog)


def _paint_rain(painter: QPainter, rect: QRectF, clock: float) -> None:
    painter.setPen(QPen(QColor(170, 200, 230, 150), 1))
    width = rect.width()
    height = rect.height()
    for index in range(_particle_count(rect, 70)):
        fall = 140 + (index % 6) * 18
        x = rect.left() + ((index * 61) + clock * 28) % width
        y = rect.top() + ((index * 39) + clock * fall) % height
        painter.drawLine(QPointF(x, y), QPointF(x - 3, y + 9))


def _paint_sun(painter: QPainter, rect: QRectF, clock: float) -> None:
    """Warm light from the upper left, with soft fan shafts that fade and drift slowly."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    breath = 0.94 + 0.06 * math.sin(clock * 0.35)

    wash = QLinearGradient(rect.topLeft(), rect.bottomRight())
    wash.setColorAt(0.0, QColor(255, 228, 184, int(28 * breath)))
    wash.setColorAt(0.42, QColor(255, 216, 164, int(12 * breath)))
    wash.setColorAt(0.78, QColor(255, 210, 158, int(4 * breath)))
    wash.setColorAt(1.0, QColor(255, 210, 158, 0))
    painter.fillRect(rect, wash)

    source = QPointF(rect.left() + rect.width() * 0.06, rect.top() + rect.height() * 0.02)
    glow = QRadialGradient(source, max(rect.width(), rect.height()) * 0.58)
    glow.setColorAt(0.0, QColor(255, 240, 206, int(36 * breath)))
    glow.setColorAt(0.38, QColor(255, 224, 176, int(12 * breath)))
    glow.setColorAt(1.0, QColor(255, 216, 168, 0))
    painter.fillRect(rect, glow)

    drift = math.sin(clock * 0.14) * min(10.0, rect.width() * 0.012)
    fan = math.sin(clock * 0.11) * 0.035
    origin_x = rect.left() - rect.width() * 0.03 + drift
    origin_y = rect.top() - rect.height() * 0.05
    for index, angle in enumerate((0.38, 0.62, 0.86, 1.12)):
        _paint_sun_shaft(painter, rect, origin_x, origin_y, angle + fan, breath, index)


def _paint_sun_shaft(
    painter: QPainter,
    rect: QRectF,
    origin_x: float,
    origin_y: float,
    angle: float,
    breath: float,
    index: int,
) -> None:
    width = rect.width()
    height = rect.height()
    reach = math.hypot(width, height) * 1.22
    dir_x = math.cos(angle)
    dir_y = math.sin(angle)
    perp_x = -dir_y
    perp_y = dir_x
    half_near = min(width, height) * 0.016
    half_far = min(width, height) * (0.070 + index * 0.006)
    steps = 8
    peak = 34 - index * 3
    for step in range(steps):
        t0 = step / steps
        t1 = (step + 1) / steps
        emerge = min(1.0, t0 / 0.10)
        fade = (1.0 - t0) ** 1.08
        alpha = int(peak * emerge * fade * breath)
        if alpha <= 1:
            continue
        x0 = origin_x + dir_x * reach * t0
        y0 = origin_y + dir_y * reach * t0
        x1 = origin_x + dir_x * reach * t1
        y1 = origin_y + dir_y * reach * t1
        spread0 = half_near + (half_far - half_near) * t0
        spread1 = half_near + (half_far - half_near) * t1
        shaft = QPolygonF(
            [
                QPointF(x0 + perp_x * spread0, y0 + perp_y * spread0),
                QPointF(x0 - perp_x * spread0, y0 - perp_y * spread0),
                QPointF(x1 - perp_x * spread1, y1 - perp_y * spread1),
                QPointF(x1 + perp_x * spread1, y1 + perp_y * spread1),
            ]
        )
        across = QLinearGradient(
            QPointF(x0 + perp_x * spread0, y0 + perp_y * spread0),
            QPointF(x0 - perp_x * spread0, y0 - perp_y * spread0),
        )
        across.setColorAt(0.0, QColor(255, 236, 198, 0))
        across.setColorAt(0.35, QColor(255, 244, 214, int(alpha * 0.55)))
        across.setColorAt(0.5, QColor(255, 246, 220, alpha))
        across.setColorAt(0.65, QColor(255, 244, 214, int(alpha * 0.55)))
        across.setColorAt(1.0, QColor(255, 236, 198, 0))
        painter.setBrush(across)
        painter.drawPolygon(shaft)
