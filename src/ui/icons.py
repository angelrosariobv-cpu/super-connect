"""Vector-quality icons painted with QPainter and SVG platform badges.

Painting UI glyphs in code keeps them razor-sharp at any DPI, lets every
button tint its icon independently, and avoids shipping dozens of tiny PNGs.
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Final

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtSvg import QSvgRenderer

from src.core.device_profiles import profile_meta
from src.core.models import DeviceType
from src.core.paths import assets_dir

ICON_NAMES: Final[tuple[str, ...]] = (
    "plus",
    "close",
    "bolt",
    "refresh",
    "broom",
    "trash",
    "pencil",
    "shield",
    "shield_check",
    "chevron_down",
    "chevron_up",
    "search",
    "check",
    "gamepad",
    "bluetooth",
    "info",
    "arrow_right",
    "lock",
    "copy",
    "stop",
    "power",
)


def _pen(color: QColor, width: float = 2.0) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw_bolt(painter: QPainter, color: QColor) -> None:
    polygon = QPolygonF(
        [
            QPointF(13.4, 1.9),
            QPointF(4.4, 13.4),
            QPointF(10.8, 13.4),
            QPointF(9.9, 22.1),
            QPointF(19.6, 10.2),
            QPointF(13.5, 10.2),
        ]
    )
    painter.setPen(_pen(color, 1.0))
    painter.setBrush(color)
    painter.drawPolygon(polygon)
    painter.setBrush(Qt.BrushStyle.NoBrush)


def _draw_arc_arrow(painter: QPainter, color: QColor) -> None:
    rect = QRectF(4.2, 4.2, 15.6, 15.6)
    start_deg, span_deg = 48.0, 288.0
    painter.setPen(_pen(color, 2.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawArc(rect, int(start_deg * 16), int(span_deg * 16))
    # Arrowhead at the arc start, pointing in the counter-clockwise direction.
    cx, cy, radius = 12.0, 12.0, 7.8
    theta = math.radians(start_deg)
    point = QPointF(cx + radius * math.cos(theta), cy - radius * math.sin(theta))
    tangent = QPointF(-math.sin(theta), -math.cos(theta))
    normal = QPointF(math.cos(theta), -math.sin(theta))
    tip = point + tangent * 2.7
    left = point - tangent * 0.7 + normal * 2.3
    right = point - tangent * 0.7 - normal * 2.3
    painter.setPen(_pen(color, 1.6))
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF([tip, left, right]))
    painter.setBrush(Qt.BrushStyle.NoBrush)


def _draw_broom(painter: QPainter, color: QColor) -> None:
    painter.setPen(_pen(color, 2.0))
    painter.drawLine(QPointF(20.2, 3.8), QPointF(12.6, 11.4))
    head = QPainterPath()
    head.moveTo(13.2, 10.6)
    head.lineTo(17.0, 14.4)
    head.lineTo(11.8, 20.8)
    head.lineTo(3.6, 12.6)
    head.lineTo(9.8, 6.8)
    head.closeSubpath()
    painter.setPen(_pen(color, 1.9))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(head)
    # Bristle strokes.
    painter.setPen(_pen(color, 1.4))
    painter.drawLine(QPointF(8.8, 10.4), QPointF(13.4, 15.0))
    painter.drawLine(QPointF(6.5, 13.0), QPointF(11.1, 17.6))


def _draw_gamepad(painter: QPainter, color: QColor) -> None:
    path = QPainterPath()
    path.moveTo(6.8, 7.7)
    path.cubicTo(4.4, 7.7, 3.2, 9.8, 2.8, 13.2)
    path.lineTo(2.2, 17.2)
    path.cubicTo(2.0, 19.3, 4.6, 20.2, 6.0, 18.4)
    path.lineTo(7.7, 16.2)
    path.lineTo(16.3, 16.2)
    path.lineTo(18.0, 18.4)
    path.cubicTo(19.4, 20.2, 22.0, 19.3, 21.8, 17.2)
    path.lineTo(21.2, 13.2)
    path.cubicTo(20.8, 9.8, 19.6, 7.7, 17.2, 7.7)
    path.closeSubpath()
    painter.setPen(_pen(color, 2.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    # D-pad.
    painter.drawLine(QPointF(5.5, 12.0), QPointF(10.1, 12.0))
    painter.drawLine(QPointF(7.8, 9.7), QPointF(7.8, 14.3))
    # Face buttons.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(QPointF(15.8, 10.8), 1.15, 1.15)
    painter.drawEllipse(QPointF(17.5, 12.5), 1.15, 1.15)
    painter.setBrush(Qt.BrushStyle.NoBrush)


def _draw_trash(painter: QPainter, color: QColor) -> None:
    painter.setPen(_pen(color, 2.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawLine(QPointF(4.0, 7.0), QPointF(20.0, 7.0))
    body = QPainterPath()
    body.moveTo(9.2, 7.0)
    body.lineTo(9.2, 4.8)
    body.cubicTo(9.2, 4.2, 9.6, 3.8, 10.2, 3.8)
    body.lineTo(13.8, 3.8)
    body.cubicTo(14.4, 3.8, 14.8, 4.2, 14.8, 4.8)
    body.lineTo(14.8, 7.0)
    painter.drawPath(body)
    bin_path = QPainterPath()
    bin_path.moveTo(6.2, 7.0)
    bin_path.lineTo(7.2, 19.6)
    bin_path.cubicTo(7.3, 20.4, 7.9, 21.0, 8.7, 21.0)
    bin_path.lineTo(15.3, 21.0)
    bin_path.cubicTo(16.1, 21.0, 16.7, 20.4, 16.8, 19.6)
    bin_path.lineTo(17.8, 7.0)
    painter.drawPath(bin_path)
    painter.setPen(_pen(color, 1.6))
    painter.drawLine(QPointF(10.1, 10.6), QPointF(10.4, 17.4))
    painter.drawLine(QPointF(13.9, 10.6), QPointF(13.6, 17.4))


def draw_named_icon(painter: QPainter, name: str, color: QColor | str) -> None:
    """Paint ``name`` inside the current 24x24 logical coordinate system."""

    tint = QColor(color) if isinstance(color, str) else color
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(_pen(tint, 2.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "plus":
        painter.drawLine(QPointF(12.0, 5.0), QPointF(12.0, 19.0))
        painter.drawLine(QPointF(5.0, 12.0), QPointF(19.0, 12.0))
    elif name == "close":
        painter.drawLine(QPointF(6.0, 6.0), QPointF(18.0, 18.0))
        painter.drawLine(QPointF(18.0, 6.0), QPointF(6.0, 18.0))
    elif name == "bolt":
        _draw_bolt(painter, tint)
    elif name == "refresh":
        _draw_arc_arrow(painter, tint)
    elif name == "broom":
        _draw_broom(painter, tint)
    elif name == "gamepad":
        _draw_gamepad(painter, tint)
    elif name == "trash":
        _draw_trash(painter, tint)
    elif name == "pencil":
        body = QPainterPath()
        body.moveTo(4.0, 20.0)
        body.lineTo(5.1, 15.3)
        body.lineTo(15.4, 5.0)
        body.lineTo(19.0, 8.6)
        body.lineTo(8.7, 18.9)
        body.closeSubpath()
        painter.setPen(_pen(tint, 1.9))
        painter.drawPath(body)
        painter.drawLine(QPointF(13.0, 7.4), QPointF(16.6, 11.0))
        painter.drawLine(QPointF(5.1, 15.3), QPointF(8.7, 18.9))
    elif name in {"shield", "shield_check"}:
        shield = QPainterPath()
        shield.moveTo(12.0, 2.6)
        shield.lineTo(19.4, 5.7)
        shield.lineTo(19.4, 11.6)
        shield.cubicTo(19.4, 16.2, 16.2, 19.8, 12.0, 21.4)
        shield.cubicTo(7.8, 19.8, 4.6, 16.2, 4.6, 11.6)
        shield.lineTo(4.6, 5.7)
        shield.closeSubpath()
        painter.setPen(_pen(tint, 1.9))
        painter.drawPath(shield)
        if name == "shield_check":
            painter.drawLine(QPointF(8.4, 11.9), QPointF(11.0, 14.5))
            painter.drawLine(QPointF(11.0, 14.5), QPointF(15.8, 9.2))
        else:
            painter.drawLine(QPointF(12.0, 8.4), QPointF(12.0, 12.6))
            painter.drawPoint(QPointF(12.0, 15.6))
    elif name == "chevron_down":
        painter.drawPolyline(
            QPolygonF([QPointF(6.0, 9.0), QPointF(12.0, 15.0), QPointF(18.0, 9.0)])
        )
    elif name == "chevron_up":
        painter.drawPolyline(
            QPolygonF([QPointF(6.0, 15.0), QPointF(12.0, 9.0), QPointF(18.0, 15.0)])
        )
    elif name == "search":
        painter.drawEllipse(QRectF(3.5, 3.5, 12.5, 12.5))
        painter.drawLine(QPointF(14.7, 14.7), QPointF(20.3, 20.3))
    elif name == "check":
        painter.drawPolyline(
            QPolygonF([QPointF(4.5, 12.6), QPointF(9.5, 17.6), QPointF(19.5, 6.6)])
        )
    elif name == "bluetooth":
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(6.6, 6.8),
                    QPointF(17.4, 17.6),
                    QPointF(12.0, 22.2),
                    QPointF(12.0, 1.8),
                    QPointF(17.4, 6.4),
                    QPointF(6.6, 17.2),
                ]
            )
        )
    elif name == "info":
        painter.drawEllipse(QRectF(3.2, 3.2, 17.6, 17.6))
        painter.setPen(_pen(tint, 2.2))
        painter.drawLine(QPointF(12.0, 11.0), QPointF(12.0, 16.6))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawEllipse(QPointF(12.0, 7.8), 1.25, 1.25)
    elif name == "arrow_right":
        painter.drawLine(QPointF(4.0, 12.0), QPointF(20.0, 12.0))
        painter.drawPolyline(
            QPolygonF([QPointF(14.0, 6.0), QPointF(20.0, 12.0), QPointF(14.0, 18.0)])
        )
    elif name == "lock":
        painter.drawRoundedRect(QRectF(5.0, 10.4, 14.0, 10.2), 2.4, 2.4)
        painter.drawArc(QRectF(8.0, 3.8, 8.0, 12.0), 0, 180 * 16)
        painter.drawLine(QPointF(12.0, 14.2), QPointF(12.0, 17.0))
    elif name == "copy":
        front = QPainterPath()
        front.addRoundedRect(QRectF(8.4, 8.4, 11.2, 11.2), 2.2, 2.2)
        painter.drawPath(front)
        back = QPainterPath()
        back.moveTo(6.0, 15.4)
        back.lineTo(5.6, 15.4)
        back.cubicTo(4.6, 15.4, 4.0, 14.8, 4.0, 13.8)
        back.lineTo(4.0, 5.8)
        back.cubicTo(4.0, 4.8, 4.6, 4.2, 5.6, 4.2)
        back.lineTo(13.6, 4.2)
        back.cubicTo(14.6, 4.2, 15.2, 4.8, 15.2, 5.8)
        back.lineTo(15.2, 6.2)
        painter.drawPath(back)
    elif name == "stop":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(QRectF(6.4, 6.4, 11.2, 11.2), 2.2, 2.2)
    elif name == "power":
        # Power symbol: open ring at the top + vertical stroke.
        painter.setPen(_pen(tint, 2.1))
        painter.drawArc(QRectF(4.2, 4.8, 15.6, 15.6), 130 * 16, 280 * 16)
        painter.drawLine(QPointF(12.0, 2.8), QPointF(12.0, 11.6))
    else:  # pragma: no cover - developer safety net
        raise KeyError(f"Icono no soportado: {name}")
    painter.restore()


@lru_cache(maxsize=256)
def make_icon(name: str, color: str = "#FFFFFF", size: int = 20) -> QIcon:
    """Create a DPI-aware QIcon tinted with ``color``."""

    dpr = 2.0
    pixel_size = int(round(size * dpr))
    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)
    painter = QPainter(pixmap)
    scale = size / 24.0
    painter.scale(scale, scale)
    draw_named_icon(painter, name, color)
    painter.end()
    return QIcon(pixmap)


@lru_cache(maxsize=64)
def _render_svg_cached(path_str: str, size: int, dpr: float) -> QPixmap:
    renderer = QSvgRenderer(path_str)
    pixel_size = int(round(size * dpr))
    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def svg_pixmap(path: Path, size: int, dpr: float = 2.0) -> QPixmap:
    return _render_svg_cached(str(path), size, dpr)


def platform_pixmap(device_type: DeviceType, size: int = 58) -> QPixmap:
    meta = profile_meta(device_type)
    return svg_pixmap(assets_dir() / "icons" / meta.icon_file, size)


def app_icon_pixmap(size: int = 52) -> QPixmap:
    path = assets_dir() / "icon.png"
    dpr = 2.0
    pixmap = QPixmap(str(path))
    if pixmap.isNull():
        return QPixmap(size, size)
    pixmap = pixmap.scaled(
        int(size * dpr),
        int(size * dpr),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def app_icon() -> QIcon:
    icon_path = assets_dir() / "icon.ico"
    if icon_path.exists():
        return QIcon(str(icon_path))
    return QIcon(str(assets_dir() / "icon.png"))
