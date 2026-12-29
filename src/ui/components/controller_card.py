"""Controller card: identity, live status, step tracker and reconnect controls."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QEnterEvent, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.device_profiles import profile_meta
from src.core.models import (
    ConnectionState,
    ConnectionStatus,
    ControllerProfile,
)
from src.ui.dialogs import AliasDialog
from src.ui.icons import make_icon, platform_pixmap
from src.ui.widgets import (
    ElidedLabel,
    StatusPill,
    StepTrack,
    add_shadow,
    qcolor,
    repolish,
)


class ControllerCard(QFrame):
    """Card for one registered controller, driven by :class:`ConnectionStatus`."""

    reconnect_requested = pyqtSignal(str)
    power_off_requested = pyqtSignal(str)
    clean_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)
    alias_changed = pyqtSignal(str, str)

    def __init__(
        self,
        profile: ControllerProfile,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.profile = profile
        self._status = ConnectionStatus()
        self._last_busy_state: ConnectionState | None = None
        self._hovered = False
        self._queued = False
        self._queued_text = "En cola para reconectar…"
        self._external_lock = False

        self.setObjectName("controllerCard")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedHeight(264)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        add_shadow(self, blur=34, y_offset=10, color="#000000", alpha=150)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(0)

        # ---------------------------------------------------------- top row
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(13)

        self._badge = QLabel(self)
        self._badge.setFixedSize(58, 58)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self._badge, 0, Qt.AlignmentFlag.AlignTop)

        identity = QVBoxLayout()
        identity.setContentsMargins(0, 2, 0, 0)
        identity.setSpacing(4)

        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(2)
        self._name_label = ElidedLabel(profile.alias, self)
        self._name_label.setObjectName("cardName")
        self._name_label.setMinimumHeight(26)
        name_row.addWidget(self._name_label, 1)
        self._edit_button = QPushButton(self)
        self._edit_button.setObjectName("inlineIconButton")
        self._edit_button.setIcon(make_icon("pencil", "#7F91AD", 15))
        self._edit_button.setIconSize(QSize(15, 15))
        self._edit_button.setFixedSize(26, 26)
        self._edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._edit_button.setToolTip("Editar alias")
        self._edit_button.clicked.connect(self._edit_alias)
        name_row.addWidget(self._edit_button, 0, Qt.AlignmentFlag.AlignVCenter)
        identity.addLayout(name_row)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(7)
        self._category_label = QLabel(self)
        self._category_label.setObjectName("cardCategory")
        self._mac_label = QLabel(profile.mac, self)
        self._mac_label.setObjectName("cardMac")
        self._mac_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dot_one = QLabel("·", self)
        dot_one.setObjectName("cardMetaDot")
        dot_two = QLabel("·", self)
        dot_two.setObjectName("cardMetaDot")
        meta_row.addWidget(self._category_label, 0)
        meta_row.addWidget(dot_one, 0)
        meta_row.addWidget(self._mac_label, 0)
        meta_row.addWidget(dot_two, 0)
        self._original_label = ElidedLabel("", self)
        self._original_label.setObjectName("cardOriginalName")
        meta_row.addWidget(self._original_label, 1)
        identity.addLayout(meta_row)
        top.addLayout(identity, 1)

        self._protocol_chip = QLabel(self)
        self._protocol_chip.setObjectName("protocolChip")
        self._protocol_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._protocol_chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        top.addWidget(self._protocol_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(top)

        # ----------------------------------------------------------- steps
        root.addSpacing(13)
        self._steps = StepTrack(self)
        root.addWidget(self._steps)
        root.addSpacing(5)

        # ------------------------------------------- live status + detail
        detail_row = QHBoxLayout()
        detail_row.setContentsMargins(0, 0, 0, 0)
        detail_row.setSpacing(10)
        self._detail_label = ElidedLabel("", self)
        self._detail_label.setObjectName("cardDetail")
        self._detail_label.setFixedHeight(24)
        detail_row.addWidget(self._detail_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self._pill = StatusPill(self)
        detail_row.addWidget(self._pill, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(detail_row)
        root.addSpacing(10)

        # --------------------------------------------------------- actions
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)

        self._reconnect_button = QPushButton(self)
        self._reconnect_button.setObjectName("reconnectButton")
        self._reconnect_button.setFixedHeight(50)
        self._reconnect_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._reconnect_button.setIconSize(QSize(18, 18))
        self._reconnect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reconnect_button.setToolTip(
            "Limpia los nodos PnP fantasma y vuelve a emparejar el mando con Windows."
        )
        self._reconnect_button.clicked.connect(self._emit_reconnect)
        self._reconnect_shadow = QGraphicsDropShadowEffect(self._reconnect_button)
        self._reconnect_shadow.setBlurRadius(26)
        self._reconnect_shadow.setOffset(0, 7)
        self._reconnect_shadow.setColor(qcolor("#FF6B1F", 100))
        self._reconnect_button.setGraphicsEffect(self._reconnect_shadow)
        actions.addWidget(self._reconnect_button, 1)

        self._power_button = QPushButton("  Apagar", self)
        self._power_button.setObjectName("powerButton")
        self._power_button.setIcon(make_icon("power", "#A8B8CF", 15))
        self._power_button.setIconSize(QSize(15, 15))
        self._power_button.setFixedHeight(46)
        self._power_button.setMinimumWidth(88)
        self._power_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._power_button.setToolTip(
            "Apagar / desconectar (⏻)\nCorta el enlace Bluetooth activo sin borrar el emparejamiento. "
            "El mando entrará en suspensión o se apagará solo."
        )
        self._power_button.clicked.connect(self._emit_power_off)
        actions.addWidget(self._power_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self._clean_button = QPushButton(self)
        self._clean_button.setObjectName("toolButton")
        self._clean_button.setIcon(make_icon("broom", "#A8B8CF", 19))
        self._clean_button.setIconSize(QSize(19, 19))
        self._clean_button.setFixedSize(46, 46)
        self._clean_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clean_button.setToolTip(
            "Solo limpiar caché\nElimina los nodos PnP fantasma sin iniciar el emparejamiento."
        )
        self._clean_button.clicked.connect(self._emit_clean)
        actions.addWidget(self._clean_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self._delete_button = QPushButton(self)
        self._delete_button.setObjectName("toolButtonDanger")
        self._delete_button.setIcon(make_icon("close", "#A8B8CF", 17))
        self._delete_button.setIconSize(QSize(17, 17))
        self._delete_button.setFixedSize(46, 46)
        self._delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._delete_button.setToolTip("Eliminar de la lista\nNo modifica el emparejamiento de Windows.")
        self._delete_button.clicked.connect(self._emit_delete)
        actions.addWidget(self._delete_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(actions)

        self._refresh_identity()
        self._apply_status()

    # ---------------------------------------------------------------- API
    @property
    def status(self) -> ConnectionStatus:
        return self._status

    def set_status(self, status: ConnectionStatus) -> None:
        previous_state = self._status.state
        previous_busy = previous_state if previous_state.is_busy else self._last_busy_state
        self._status = status
        if status.state.is_busy:
            self._last_busy_state = status.state
        elif status.state in {ConnectionState.READY, ConnectionState.CONNECTED}:
            self._last_busy_state = None
        self._pill.set_status(status)
        self._steps.set_state(status.state, previous_busy)
        self._apply_status()

    def update_profile(self, profile: ControllerProfile) -> None:
        self.profile = profile
        self._refresh_identity()
        self.update()

    def set_queued(self, queued: bool, text: str | None = None) -> None:
        if text is not None:
            self._queued_text = text
        if self._queued == queued and text is None:
            return
        self._queued = queued
        self._apply_status()

    def set_external_lock(self, locked: bool) -> None:
        if self._external_lock == locked:
            return
        self._external_lock = locked
        self._apply_controls()

    # ----------------------------------------------------------- identity
    def _refresh_identity(self) -> None:
        meta = profile_meta(self.profile.device_type)
        self._badge.setPixmap(platform_pixmap(self.profile.device_type, 58))
        self._badge.setToolTip(f"{meta.label}\n{meta.description}")
        self._name_label.setText(self.profile.alias)
        self._category_label.setText(meta.short_label.upper())
        self._category_label.setStyleSheet(f"color: {meta.accent};")
        self._category_label.setToolTip(f"{meta.label} — {meta.description}")
        self._original_label.setText(self.profile.original_name)
        self._original_label.setToolTip(f"Nombre original detectado: {self.profile.original_name}")
        self._original_label.setVisible(bool(self.profile.original_name))
        self._protocol_chip.setText(self.profile.protocol.label.upper())
        self._protocol_chip.setProperty("protocol", self.profile.protocol.value)
        self._protocol_chip.setToolTip(
            f"Protocolo: {self.profile.protocol.full_label}\n{self.profile.protocol.description}"
        )
        repolish(self._protocol_chip)
        self.update()

    # ------------------------------------------------------------- status
    def _apply_status(self) -> None:
        status = self._status
        state = status.state
        if state is ConnectionState.ERROR:
            detail = status.message
            full_detail = f"{status.message}\n{status.detail}".strip()
            tone = "error"
        elif state in {
            ConnectionState.CLEANING,
            ConnectionState.WAITING,
            ConnectionState.SEARCHING,
            ConnectionState.PAIRING,
            ConnectionState.DISCONNECTING,
        }:
            detail = status.detail or status.message
            full_detail = detail
            tone = "busy"
        elif state is ConnectionState.CONNECTED:
            detail = status.detail or status.message
            full_detail = detail
            tone = "success"
        else:
            if self._queued:
                detail = self._queued_text
                full_detail = detail
                tone = "busy"
            else:
                detail = status.detail or "Listo para reconectar cuando quieras."
                full_detail = detail
                tone = "muted"
        self._detail_label.setText(detail)
        self._detail_label.setToolTip(full_detail)
        self._detail_label.setProperty("tone", tone)
        repolish(self._detail_label)
        self._apply_controls()

    def _apply_controls(self) -> None:
        state = self._status.state
        busy = state.is_busy
        can_act = not busy and not self._queued and not self._external_lock
        self._reconnect_button.setEnabled(can_act)
        self._power_button.setEnabled(can_act)
        self._clean_button.setEnabled(can_act)
        self._delete_button.setEnabled(not busy and not self._queued and not self._external_lock)
        self._edit_button.setEnabled(can_act)
        self._reconnect_shadow.setEnabled(can_act)

        if self._queued:
            text = "EN COLA"
            icon = make_icon("refresh", "#E6C9B8", 18)
            tooltip = f"{self._queued_text} El lote lo iniciará automáticamente."
        elif state is ConnectionState.CLEANING:
            text = "LIMPIANDO CACHÉ..."
            icon = make_icon("refresh", "#D6B8A9", 18)
            tooltip = "Eliminando nodos PnP fantasma…"
        elif state is ConnectionState.WAITING:
            text = "ESPERANDO PAIRING..."
            icon = make_icon("refresh", "#D6B8A9", 18)
            tooltip = "Esperando la señal de pairing del mando…"
        elif state is ConnectionState.SEARCHING:
            text = "BUSCANDO EN PAIRING..."
            icon = make_icon("search", "#D6B8A9", 18)
            tooltip = "Buscando el mando en vivo por Classic HID y BLE (MAC o nombre)…"
        elif state is ConnectionState.PAIRING:
            text = "EMPAREJANDO..."
            icon = make_icon("refresh", "#D6B8A9", 18)
            tooltip = "Solicitando el emparejamiento a Windows…"
        elif state is ConnectionState.DISCONNECTING:
            text = "DESCONECTANDO..."
            icon = make_icon("power", "#D6B8A9", 18)
            tooltip = "Cortando el enlace Bluetooth activo (sin borrar el emparejamiento)…"
        else:
            text = "RECONECTAR"
            icon = make_icon("bolt", "#FFFFFF", 18)
            tooltip = "Limpia los nodos PnP fantasma y vuelve a emparejar el mando con Windows."
            if self._external_lock and not busy:
                tooltip = "Operación en lote en curso…"
        self._reconnect_button.setText(text)
        self._reconnect_button.setIcon(icon)
        self._reconnect_button.setToolTip(tooltip)
        self._reconnect_button.setProperty("busy", busy or self._queued)
        repolish(self._reconnect_button)
        # The power button turns subtly red on hover through QSS; keep its icon
        # readable while it is disabled during an operation.
        self._power_button.setIcon(make_icon("power", "#A8B8CF" if can_act else "#52627A", 15))

    # ------------------------------------------------------------- events
    def _emit_reconnect(self) -> None:
        if self._reconnect_button.isEnabled():
            self.reconnect_requested.emit(self.profile.id)

    def _emit_power_off(self) -> None:
        if self._power_button.isEnabled():
            self.power_off_requested.emit(self.profile.id)

    def _emit_clean(self) -> None:
        if self._clean_button.isEnabled():
            self.clean_requested.emit(self.profile.id)

    def _emit_delete(self) -> None:
        if self._delete_button.isEnabled():
            self.delete_requested.emit(self.profile.id)

    def _edit_alias(self) -> None:
        if not self._edit_button.isEnabled():
            return
        new_alias = AliasDialog(self, self.profile.alias).show_for_result()
        if new_alias is not None and new_alias != self.profile.alias:
            self.alias_changed.emit(self.profile.id, new_alias)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802 - Qt API name
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    # -------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        path = QPainterPath()
        path.addRoundedRect(rect, 22.0, 22.0)

        meta = profile_meta(self.profile.device_type)
        state = self._status.state

        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, QColor("#131D31"))
        base.setColorAt(0.48, QColor("#0D1422"))
        base.setColorAt(1.0, QColor("#0A0F1A"))
        painter.fillPath(path, base)

        painter.save()
        painter.setClipPath(path)
        # Platform-tinted ambient glow near the badge.
        glow = QRadialGradient(rect.left() + 74.0, rect.top() + 32.0, 255.0)
        glow.setColorAt(0.0, qcolor(meta.accent, 44))
        glow.setColorAt(0.55, qcolor(meta.accent, 10))
        glow.setColorAt(1.0, qcolor(meta.accent, 0))
        painter.fillRect(rect, glow)

        # Cool wash on the right edge.
        edge = QRadialGradient(rect.right() - 20.0, rect.bottom() - 10.0, 210.0)
        edge.setColorAt(0.0, QColor(47, 123, 255, 20))
        edge.setColorAt(1.0, QColor(47, 123, 255, 0))
        painter.fillRect(rect, edge)

        # Fine top-edge highlight.
        highlight = QLinearGradient(rect.left(), 0, rect.right(), 0)
        highlight.setColorAt(0.0, QColor(255, 255, 255, 0))
        highlight.setColorAt(0.5, QColor(255, 255, 255, 24))
        highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 1.2), highlight)
        painter.restore()

        if state is ConnectionState.ERROR:
            border_color, border_alpha, width = QColor("#EF4444"), 138, 1.4
        elif state.is_busy:
            border_color, border_alpha, width = QColor(meta.accent), 176, 1.4
        elif state is ConnectionState.CONNECTED:
            border_color, border_alpha, width = QColor("#22C55E"), 96, 1.2
        elif self._hovered:
            border_color, border_alpha, width = QColor(meta.accent), 142, 1.2
        else:
            border_color, border_alpha, width = QColor(meta.accent), 58, 1.1
        border_color.setAlpha(border_alpha)
        painter.setPen(QPen(border_color, width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()
