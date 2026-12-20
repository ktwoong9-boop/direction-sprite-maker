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
EFFECT_CHOICES = (
    (EFFECT_NONE, "없음"),
    (EFFECT_SNOW, "눈"),
    (EFFECT_RAIN, "비"),
    (EFFECT_SUN, "햇살"),
)


def normalize_effect(value: object) -> str:
    text = str(value or "").strip().lower()
    if text in {EFFECT_SNOW, EFFECT_RAIN, EFFECT_SUN}:
        return text
    return EFFECT_NONE


def paint_weather(painter: QPainter, effect: object, rect: QRectF, clock: float) -> None:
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
    """Warm light from the upper left, with soft shafts that fade and drift slowly."""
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

    drift = math.sin(clock * 0.16) * min(18.0, rect.width() * 0.025)
    sway = math.sin(clock * 0.11) * min(10.0, rect.height() * 0.012)
    for index, start in enumerate((0.10, 0.28, 0.46)):
        _paint_sun_shaft(painter, rect, start, drift, sway, breath, index)


def _paint_sun_shaft(
    painter: QPainter,
    rect: QRectF,
    start: float,
    drift: float,
    sway: float,
    breath: float,
    index: int,
) -> None:
    width = rect.width()
    height = rect.height()
    origin_x = rect.left() + width * start + drift
    origin_y = rect.top() - height * 0.10
    reach_x = width * (0.34 + index * 0.03)
    reach_y = height * 1.12 + sway
    length = math.hypot(reach_x, reach_y) or 1.0
    perp_x = -reach_y / length
    perp_y = reach_x / length
    half = min(width, height) * (0.070 + index * 0.012)
    steps = 8
    peak = 40 - index * 5
    for step in range(steps):
        t0 = step / steps
        t1 = (step + 1) / steps
        fade = (1.0 - t0) ** 1.15
        alpha = int(peak * fade * breath)
        if alpha <= 1:
            continue
        x0 = origin_x + reach_x * t0
        y0 = origin_y + reach_y * t0
        x1 = origin_x + reach_x * t1
        y1 = origin_y + reach_y * t1
        spread0 = half * (0.62 + t0 * 0.85)
        spread1 = half * (0.62 + t1 * 0.85)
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
