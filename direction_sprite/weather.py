"""Light screen overlays for map weather. Particles follow the visible view only."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF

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
    painter.fillRect(rect, QColor(255, 214, 120, 28))
    painter.setPen(Qt.PenStyle.NoPen)
    sway = (clock * 8) % 40
    for index in range(5):
        left = rect.left() + rect.width() * (0.08 + index * 0.18) + sway
        painter.setBrush(QColor(255, 236, 170, 26))
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(left, rect.top()),
                    QPointF(left + 28, rect.top()),
                    QPointF(left + 78, rect.bottom()),
                    QPointF(left + 42, rect.bottom()),
                ]
            )
        )
