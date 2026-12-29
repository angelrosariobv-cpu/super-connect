"""Custom-painted widgets and reusable layout helpers for Super Connect."""

from __future__ import annotations

import ctypes
import os
from typing import Iterable

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.models import ConnectionState, ConnectionStatus
from src.ui.icons import draw_named_icon, make_icon


def qcolor(hex_color: str, alpha: int = 255) -> QColor:
    color = QColor(hex_color)
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


def repolish(widget: QWidget) -> None:
    """Re-evaluate dynamic-property selectors after a property change."""

    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def apply_dark_titlebar(widget: QWidget) -> None:
    """Ask DWM for a dark native title bar / rounded corners on Windows 10/11."""

    if os.name != "nt":
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi  # type: ignore[attr-defined]
        enabled = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
        # Windows 11 caption/border/text colours (COLORREF = 0x00BBGGRR).
        caption = ctypes.c_int(0x00170E0B)  # #0B0E17
        border = ctypes.c_int(0x00382A1D)  # #1D2A38
        text = ctypes.c_int(0x00F5F1EC)  # #ECF1F5
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), ctypes.sizeof(text))
    except Exception:
        # Older Windows builds simply ignore the cosmetic dark-frame hints.
        pass


def add_shadow(
    widget: QWidget,
    *,
    blur: int = 30,
    y_offset: int = 10,
    color: str = "#000000",
    alpha: int = 150,
) -> QGraphicsDropShadowEffect:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, y_offset)
    effect.setColor(qcolor(color, alpha))
    widget.setGraphicsEffect(effect)
    return effect


class BackdropWidget(QWidget):
    """Atmospheric gaming backdrop: deep navy, neon glows and a faint dot grid."""

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width, height = self.width(), self.height()
        if width <= 0 or height <= 0:
            return
        rect = QRectF(0, 0, width, height)
        base = QLinearGradient(0, 0, width, height)
        base.setColorAt(0.0, QColor("#0A1020"))
        base.setColorAt(0.45, QColor("#070B13"))
        base.setColorAt(1.0, QColor("#05080E"))
        painter.fillRect(rect, base)

        # Cool blue glow top-left.
        glow = QRadialGradient(QPointF(width * 0.10, height * 0.0), max(width, height) * 0.62)
        glow.setColorAt(0.0, qcolor("#1E5BFF", 58))
        glow.setColorAt(0.45, qcolor("#1E5BFF", 16))
        glow.setColorAt(1.0, qcolor("#1E5BFF", 0))
        painter.fillRect(rect, glow)

        # Violet halo top-right, warm ember bottom-right.
        glow2 = QRadialGradient(QPointF(width * 0.96, height * 0.04), width * 0.46)
        glow2.setColorAt(0.0, qcolor("#7A3CFF", 30))
        glow2.setColorAt(1.0, qcolor("#7A3CFF", 0))
        painter.fillRect(rect, glow2)

        glow3 = QRadialGradient(QPointF(width * 0.82, height * 0.98), width * 0.5)
        glow3.setColorAt(0.0, qcolor("#FF6B2C", 20))
        glow3.setColorAt(1.0, qcolor("#FF6B2C", 0))
        painter.fillRect(rect, glow3)

        # Subtle dot matrix (very low contrast so content stays dominant).
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(148, 163, 184, 15))
        step = 38
        for y in range(step, height, step):
            for x in range(step, width, step):
                painter.drawEllipse(QPointF(x, y), 1.0, 1.0)

        # Hairline highlight along the top edge.
        top = QLinearGradient(0, 0, width, 0)
        top.setColorAt(0.0, QColor(96, 165, 250, 0))
        top.setColorAt(0.35, QColor(96, 165, 250, 42))
        top.setColorAt(0.65, QColor(255, 140, 66, 35))
        top.setColorAt(1.0, QColor(255, 140, 66, 0))
        painter.fillRect(QRectF(0, 0, width, 1), top)
        painter.end()


class ElidedLabel(QLabel):
    """Single-line label that elides its text and exposes the full text as tooltip."""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft,
    ) -> None:
        super().__init__(parent)
        self._draw_alignment = alignment | Qt.AlignmentFlag.AlignVCenter
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API name
        clean = "" if text is None else str(text)
        super().setText(clean)
        self.setToolTip(clean)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        color = self.palette().color(self.foregroundRole())
        painter.setPen(color)
        painter.setFont(self.font())
        elided = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(0, self.width())
        )
        painter.drawText(self.rect(), int(self._draw_alignment), elided)
        painter.end()


class AdminPill(QPushButton):
    """Small header indicator showing whether the process is elevated."""

    def __init__(self, elevated: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("adminPill")
        self.setFixedHeight(30)
        self.setIconSize(QSize(15, 15))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._elevated = not elevated
        self.set_admin(elevated)

    @property
    def elevated(self) -> bool:
        return self._elevated

    def set_admin(self, elevated: bool) -> None:
        self._elevated = bool(elevated)
        self.setProperty("level", "admin" if elevated else "warn")
        color = "#4ADE80" if elevated else "#FBBF24"
        self.setIcon(make_icon("shield_check" if elevated else "shield", color, 16))
        self.setText("ADMIN" if elevated else "ELEVACIÓN REQUERIDA")
        if elevated:
            self.setToolTip(
                "Super Connect se está ejecutando con privilegios de administrador.\n"
                "La limpieza de nodos PnP con pnputil está disponible."
            )
        else:
            self.setToolTip(
                "La limpieza de la caché Bluetooth necesita permisos de administrador.\n"
                "Haz clic aquí para reiniciar Super Connect con UAC."
            )
        self.setCursor(
            Qt.CursorShape.ArrowCursor if elevated else Qt.CursorShape.PointingHandCursor
        )
        repolish(self)


class StatusPill(QFrame):
    """Live status badge with colour-coded states and a pulsing busy dot."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statusPill")
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 11, 0)
        layout.setSpacing(6)
        self.dot = QLabel(self)
        self.dot.setObjectName("pillDot")
        self.dot.setFixedSize(8, 8)
        self.label = QLabel("Listo", self)
        self.label.setObjectName("pillText")
        layout.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.label, 0, Qt.AlignmentFlag.AlignVCenter)

        self._opacity = QGraphicsOpacityEffect(self.dot)
        self._opacity.setOpacity(1.0)
        self.dot.setGraphicsEffect(self._opacity)
        self._pulse = QPropertyAnimation(self._opacity, b"opacity", self)
        self._pulse.setDuration(720)
        self._pulse.setStartValue(1.0)
        self._pulse.setKeyValueAt(0.5, 0.25)
        self._pulse.setEndValue(1.0)
        self._pulse.setLoopCount(-1)
        self._pulse.setEasingCurve(QEasingCurve.Type.InOutSine)
        self.set_status(ConnectionStatus())

    def set_status(self, status: ConnectionStatus) -> None:
        self.setProperty("state", status.state.value)
        self.label.setText(status.state.label)
        self.setToolTip(status.tooltip)
        repolish(self)
        repolish(self.label)
        repolish(self.dot)
        if status.state.is_busy:
            if self._pulse.state() != QAbstractAnimation.State.Running:
                self._pulse.start()
        else:
            self._pulse.stop()
            self._opacity.setOpacity(1.0)
        self.adjustSize()


class StepTrack(QWidget):
    """Three-step visual story: clean cache → pair → connected."""

    LABELS = ("Limpiar caché", "Emparejar", "Conectado")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._active = -1
        self._error = -1
        self._done = 0
        self._connected = False

    def set_state(self, state: ConnectionState, previous_busy: ConnectionState | None) -> None:
        self._connected = False
        self._error = -1
        if state in {
            ConnectionState.READY,
            ConnectionState.OFF,
            ConnectionState.DISCONNECTING,
        }:
            self._active, self._done = -1, 0
        elif state is ConnectionState.CLEANING:
            self._active, self._done = 0, 0
        elif state in {
            ConnectionState.WAITING,
            ConnectionState.SEARCHING,
            ConnectionState.PAIRING,
        }:
            self._active, self._done = 1, 1
        elif state is ConnectionState.CONNECTED:
            self._active, self._done, self._connected = 2, 2, True
        else:  # ERROR
            if previous_busy is ConnectionState.CLEANING:
                self._error, self._done = 0, 0
            elif previous_busy in {
                ConnectionState.WAITING,
                ConnectionState.SEARCHING,
                ConnectionState.PAIRING,
            }:
                self._error, self._done = 1, 1
            else:
                # Disconnect failure: the three reconnect steps are not relevant.
                self._error, self._done = -1, 0
            self._active = -1
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        width = self.width()
        if width < 120:
            return
        xs = [50.0, width / 2.0, width - 50.0]
        cy = 12.0
        radius = 10.0

        line_pen_done = QPen(QColor("#22C55E"), 2.0)
        line_pen_done.setCapStyle(Qt.PenCapStyle.RoundCap)
        line_pen_pending = QPen(QColor("#24324A"), 2.0)
        line_pen_pending.setCapStyle(Qt.PenCapStyle.RoundCap)
        for index in range(2):
            x1 = xs[index] + radius + 5
            x2 = xs[index + 1] - radius - 5
            if x2 <= x1:
                continue
            completed = self._done > index or (self._connected and index < 2)
            painter.setPen(line_pen_done if completed else line_pen_pending)
            painter.drawLine(QPointF(x1, cy), QPointF(x2, cy))

        active_styles = {
            0: ("#3B2C13", "#FBBF24", "#FDE68A", "#FCD34D"),
            1: ("#0D3441", "#22D3EE", "#A5F3FC", "#67E8F9"),
            2: ("#113826", "#22C55E", "#86EFAC", "#86EFAC"),
        }
        label_font = QFont(self.font())
        label_font.setPixelSize(10)
        label_font.setWeight(QFont.Weight.DemiBold)
        number_font = QFont(self.font())
        number_font.setPixelSize(10)
        number_font.setWeight(QFont.Weight.Bold)

        for index in range(3):
            cx = xs[index]
            center = QPointF(cx, cy)
            if index == self._error:
                fill, border, icon_color, label_color = "#3A1717", "#EF4444", "#FCA5A5", "#FCA5A5"
                mode = "error"
            elif self._done > index or (self._connected and index <= 2):
                fill, border, icon_color, label_color = "#113826", "#22C55E", "#86EFAC", "#86EFAC"
                mode = "done"
            elif index == self._active:
                fill, border, icon_color, label_color = active_styles[index]
                mode = "check" if self._connected else "active"
            else:
                fill, border, icon_color, label_color = "#111A2B", "#2A3852", "#64748B", "#64748B"
                mode = "pending"

            if mode in {"active", "error"} or (self._connected and index == 2):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor(border, 38 if mode == "active" else 46))
                painter.drawEllipse(center, radius + 4.0, radius + 4.0)

            painter.setPen(QPen(QColor(border), 1.6))
            painter.setBrush(QColor(fill))
            painter.drawEllipse(center, radius, radius)

            if mode in {"done", "check"}:
                painter.save()
                painter.translate(cx - 7.0, cy - 7.0)
                painter.scale(14.0 / 24.0, 14.0 / 24.0)
                draw_named_icon(painter, "check", icon_color)
                painter.restore()
            elif mode == "error":
                painter.save()
                painter.translate(cx - 6.0, cy - 6.0)
                painter.scale(12.0 / 24.0, 12.0 / 24.0)
                draw_named_icon(painter, "close", icon_color)
                painter.restore()
            else:
                painter.setFont(number_font)
                painter.setPen(QColor(icon_color))
                painter.drawText(
                    QRectF(cx - 10, cy - 9, 20, 18),
                    int(Qt.AlignmentFlag.AlignCenter),
                    str(index + 1),
                )

            painter.setFont(label_font)
            painter.setPen(QColor(label_color))
            painter.drawText(
                QRectF(cx - 70, 27, 140, 18),
                int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
                self.LABELS[index],
            )
        painter.end()


class RadarWidget(QWidget):
    """Animated radar/beacon used while scanning for pairing controllers."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(88, 88)
        self._phase = 0.0
        self._scanning = False
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_scanning(self, scanning: bool) -> None:
        self._scanning = bool(scanning)
        if scanning:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.045) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(qcolor("#2B4A7A", 120), 1.4))
        painter.drawEllipse(QPointF(cx, cy), 41.0, 41.0)
        painter.setPen(QPen(qcolor("#22385C", 140), 1.2, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), 31.0, 31.0)

        if self._scanning:
            for offset in (0.0, 0.5):
                t = (self._phase + offset) % 1.0
                ring_radius = 22.0 + 21.0 * t
                alpha = int(160 * (1.0 - t))
                painter.setPen(QPen(qcolor("#22D3EE", alpha), 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), ring_radius, ring_radius)

        orb = QRadialGradient(QPointF(cx - 6, cy - 8), 32)
        orb.setColorAt(0.0, QColor("#2F7BFF"))
        orb.setColorAt(0.65, QColor("#153A86"))
        orb.setColorAt(1.0, QColor("#0B1D45"))
        painter.setPen(QPen(qcolor("#4C93FF", 170), 1.6))
        painter.setBrush(orb)
        painter.drawEllipse(QPointF(cx, cy), 21.0, 21.0)

        painter.save()
        painter.translate(cx - 10.0, cy - 10.0)
        painter.scale(20.0 / 24.0, 20.0 / 24.0)
        draw_named_icon(painter, "bluetooth", "#E0F2FE")
        painter.restore()

        if self._scanning:
            angle = self._phase * 6.28318
            import math

            sx = cx + math.cos(angle) * 37.0
            sy = cy + math.sin(angle) * 37.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#67E8F9"))
            painter.drawEllipse(QPointF(sx, sy), 2.6, 2.6)
        painter.end()


class EmptyIllustration(QWidget):
    """Neon controller orb for the empty state."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(170, 126)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0 + 2.0

        halo = QRadialGradient(QPointF(cx, cy), 78)
        halo.setColorAt(0.0, qcolor("#2F7BFF", 74))
        halo.setColorAt(0.55, qcolor("#7A3CFF", 28))
        halo.setColorAt(1.0, qcolor("#7A3CFF", 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), 82.0, 62.0)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(qcolor("#36527E", 130), 1.4))
        painter.drawEllipse(QPointF(cx, cy), 56.0, 56.0)
        painter.setPen(QPen(qcolor("#2B4268", 150), 1.2, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), 66.0, 66.0)

        orb = QRadialGradient(QPointF(cx - 14, cy - 18), 76)
        orb.setColorAt(0.0, QColor("#2A63D8"))
        orb.setColorAt(0.55, QColor("#132F68"))
        orb.setColorAt(1.0, QColor("#0A1834"))
        painter.setPen(QPen(qcolor("#5B9CFF", 175), 1.8))
        painter.setBrush(orb)
        painter.drawEllipse(QPointF(cx, cy), 46.0, 46.0)

        painter.save()
        painter.translate(cx - 27.0, cy - 25.0)
        painter.scale(54.0 / 24.0, 54.0 / 24.0)
        draw_named_icon(painter, "gamepad", "#F1F7FF")
        painter.restore()

        # Floating neon bolt badge.
        badge_glow = QRadialGradient(QPointF(cx + 39, cy - 39), 28)
        badge_glow.setColorAt(0.0, qcolor("#FF8A3D", 120))
        badge_glow.setColorAt(1.0, qcolor("#FF8A3D", 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(badge_glow)
        painter.drawEllipse(QPointF(cx + 39, cy - 39), 28.0, 28.0)
        painter.setBrush(QColor("#FF7A1A"))
        painter.setPen(QPen(QColor("#FFD7B8"), 1.4))
        painter.drawEllipse(QPointF(cx + 39, cy - 39), 15.0, 15.0)
        painter.save()
        painter.translate(cx + 39 - 9.0, cy - 39 - 9.5)
        painter.scale(18.0 / 24.0, 18.0 / 24.0)
        draw_named_icon(painter, "bolt", "#FFFFFF")
        painter.restore()

        # Sparkles.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("#67E8F9", 170))
        painter.drawEllipse(QPointF(cx - 52, cy - 24), 2.4, 2.4)
        painter.setBrush(qcolor("#FBBF24", 170))
        painter.drawEllipse(QPointF(cx + 56, cy + 14), 2.0, 2.0)
        painter.setBrush(qcolor("#A78BFA", 150))
        painter.drawEllipse(QPointF(cx - 34, cy + 44), 1.8, 1.8)
        painter.end()


class EmptyState(QFrame):
    """Landing panel shown when no controllers have been registered yet."""

    register_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("emptyState")
        self.setMinimumHeight(448)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 30, 36, 30)
        layout.setSpacing(0)
        layout.addStretch(1)

        illustration = EmptyIllustration(self)
        layout.addWidget(illustration, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(10)

        title = QLabel("Aún no hay mandos registrados", self)
        title.setObjectName("emptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        layout.addSpacing(8)

        body = QLabel(
            "Empareja tu mando una sola vez, guárdalo con el nombre que quieras y "
            "reconéctalo con un clic cuando vuelvas a jugar en PC.",
            self,
        )
        body.setObjectName("emptyBody")
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setWordWrap(True)
        body.setFixedWidth(600)
        body.setFixedHeight(46)
        body.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(20)

        cta = QPushButton("  Registrar mi primer mando", self)
        cta.setObjectName("primaryCta")
        cta.setIcon(make_icon("plus", "#FFFFFF", 18))
        cta.setIconSize(QSize(18, 18))
        cta.setFixedHeight(46)
        cta.setMinimumWidth(258)
        cta.setCursor(Qt.CursorShape.PointingHandCursor)
        cta.clicked.connect(self.register_requested.emit)
        add_shadow(cta, blur=28, y_offset=8, color="#FF6B1A", alpha=95)
        layout.addWidget(cta, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(24)

        steps = QHBoxLayout()
        steps.setSpacing(8)
        steps.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        step_texts = ("Empareja una vez", "Guárdalo con tu alias", "Reconecta con un clic")
        for index, text in enumerate(step_texts):
            chip = QLabel(f"{index + 1}  ·  {text}", self)
            chip.setObjectName("howStepChip")
            steps.addWidget(chip)
            if index < len(step_texts) - 1:
                arrow = QLabel(self)
                arrow.setPixmap(make_icon("arrow_right", "#475569", 16).pixmap(QSize(16, 16)))
                arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
                steps.addWidget(arrow)
        layout.addLayout(steps)
        layout.addStretch(1)


class ResponsiveCardGrid(QWidget):
    """Grid that reflows controller cards between 1, 2 and 3 columns."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("cardGrid")
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(18)
        self._grid.setVerticalSpacing(18)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._cards: list[QWidget] = []
        self._columns = 0

    def cards(self) -> list[QWidget]:
        return list(self._cards)

    def set_cards(self, cards: Iterable[QWidget]) -> None:
        self._cards = list(cards)
        self._columns = 0
        self._reflow(force=True)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._reflow()

    def _column_count(self) -> int:
        width = self.width()
        if width >= 1580:
            return 3
        if width >= 840:
            return 2
        return 1

    def _reflow(self, *, force: bool = False) -> None:
        columns = self._column_count()
        if not force and columns == self._columns:
            return
        self._columns = columns
        while self._grid.count():
            self._grid.takeAt(0)
        for column in range(4):
            self._grid.setColumnStretch(column, 0)
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // columns, index % columns)
        for column in range(columns):
            self._grid.setColumnStretch(column, 1)
