"""Main window: header, responsive controller grid and collapsible activity log."""

from __future__ import annotations

import time
from collections import deque
from html import escape

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QPropertyAnimation,
    QSize,
    Qt,
    QTimer,
)
from PyQt6.QtGui import QFont, QShowEvent
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src import __version__
from src.core.bluetooth_manager import BluetoothManager
from src.core.device_profiles import profile_meta
from src.core.elevation import is_admin, relaunch_elevated
from src.core.models import (
    ConnectionState,
    ConnectionStatus,
    ControllerProfile,
    DisconnectOutcome,
    ReconnectOutcome,
)
from src.core.storage import ControllerStore, StorageError
from src.ui.components.controller_card import ControllerCard
from src.ui.dialogs import ConfirmDialog
from src.ui.icons import app_icon, app_icon_pixmap, make_icon
from src.ui.register_dialog import RegisterDialog
from src.ui.widgets import (
    AdminPill,
    BackdropWidget,
    ElidedLabel,
    EmptyState,
    ResponsiveCardGrid,
    add_shadow,
    apply_dark_titlebar,
    repolish,
)
from src.ui.workers import AsyncWorker, DisconnectWorker, ReconnectWorker

_LEVEL_COLORS = {
    "info": "#60A5FA",
    "success": "#34D399",
    "warning": "#FBBF24",
    "error": "#F87171",
}
_LEVEL_BADGES = {
    "info": "INFO",
    "success": "OK",
    "warning": "AVISO",
    "error": "ERROR",
}


class MainWindow(QMainWindow):
    """Super Connect's single window."""

    LOG_OPEN_HEIGHT = 168

    def __init__(
        self,
        store: ControllerStore | None = None,
        manager: BluetoothManager | None = None,
        *,
        admin: bool | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("Super Connect")
        self.setWindowIcon(app_icon())
        self.resize(1280, 880)
        self.setMinimumSize(1080, 720)

        self.store = store or ControllerStore()
        self.manager = manager or BluetoothManager()
        self._admin = is_admin() if admin is None else bool(admin)

        self._profiles: list[ControllerProfile] = []
        self._statuses: dict[str, ConnectionStatus] = {}
        self._cards: dict[str, ControllerCard] = {}
        self._startup_messages: list[tuple[str, str]] = []

        self._active_workers: set[AsyncWorker] = set()
        self._active_ids: set[str] = set()
        self._batch_active = False
        self._batch_kind = "reconnect"
        self._batch_queue: deque[str] = deque()
        self._batch_current: str | None = None
        self._batch_ok = 0
        self._batch_fail = 0
        self._force_close = False

        self._log_expanded = False
        self._log_animation: QPropertyAnimation | None = None

        self._load_profiles()
        self._build_ui()
        self._populate_cards()
        self._post_startup()

    # =========================================================== persistence
    def _load_profiles(self) -> None:
        try:
            self._profiles = self.store.load()
        except StorageError as exc:
            backup = self.store.quarantine_corrupt()
            self._profiles = []
            message = f"No se pudo leer controllers.json: {exc}"
            if backup is not None:
                message += (
                    f" Se guardó una copia dañada como {backup.name} "
                    "y se inició una lista vacía."
                )
            else:
                message += " Se inició una lista vacía."
            self._startup_messages.append(("error", message))
        for profile in self._profiles:
            self._statuses[profile.id] = ConnectionStatus()

    # ================================================================ build
    def _build_ui(self) -> None:
        backdrop = BackdropWidget(self)
        backdrop.setObjectName("backdrop")
        self.setCentralWidget(backdrop)
        root = QVBoxLayout(backdrop)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header(backdrop))
        root.addWidget(self._build_page_header(backdrop))
        root.addWidget(self._build_content(backdrop), 1)
        root.addWidget(self._build_log_panel(backdrop), 0)
        root.addWidget(self._build_status_strip(backdrop), 0)

    def _build_header(self, parent: QWidget) -> QWidget:
        wrapper = QWidget(parent)
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(34, 22, 34, 0)
        layout.setSpacing(11)

        logo = QLabel(wrapper)
        logo.setFixedSize(48, 48)
        logo.setPixmap(app_icon_pixmap(48))
        logo.setToolTip("Super Connect")
        layout.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(0)
        title = QLabel("SUPER CONNECT", wrapper)
        title.setObjectName("appTitle")
        title_font = QFont(title.font())
        title_font.setPixelSize(21)
        title_font.setWeight(QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        title.setFont(title_font)
        title_col.addWidget(title)
        tagline = QLabel("CONTROLLER RECONNECT STUDIO", wrapper)
        tagline.setObjectName("appTagline")
        tagline_font = QFont(tagline.font())
        tagline_font.setPixelSize(9)
        tagline_font.setWeight(QFont.Weight.DemiBold)
        tagline_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        tagline.setFont(tagline_font)
        title_col.addWidget(tagline)
        layout.addLayout(title_col)
        layout.addSpacing(4)

        self._admin_pill = AdminPill(self._admin, wrapper)
        self._admin_pill.clicked.connect(self._on_admin_clicked)
        layout.addWidget(self._admin_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)

        self._batch_button = QPushButton("  Reconectar todos", wrapper)
        self._batch_button.setObjectName("secondaryButton")
        self._batch_button.setIcon(make_icon("bolt", "#F8FAFC", 16))
        self._batch_button.setIconSize(QSize(16, 16))
        self._batch_button.setFixedHeight(42)
        self._batch_button.setMinimumWidth(166)
        self._batch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._batch_button.clicked.connect(self._start_reconnect_all)
        layout.addWidget(self._batch_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addSpacing(0)

        self._power_all_button = QPushButton("  Apagar todos", wrapper)
        self._power_all_button.setObjectName("secondaryButton")
        self._power_all_button.setIcon(make_icon("power", "#F8FAFC", 16))
        self._power_all_button.setIconSize(QSize(16, 16))
        self._power_all_button.setFixedHeight(42)
        self._power_all_button.setMinimumWidth(146)
        self._power_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._power_all_button.clicked.connect(self._start_power_off_all)
        layout.addWidget(self._power_all_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addSpacing(2)

        self._register_button = QPushButton("  Registrar mando", wrapper)
        self._register_button.setObjectName("primaryButton")
        self._register_button.setIcon(make_icon("plus", "#FFFFFF", 17))
        self._register_button.setIconSize(QSize(17, 17))
        self._register_button.setFixedHeight(42)
        self._register_button.setMinimumWidth(164)
        self._register_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._register_button.clicked.connect(self._open_register_dialog)
        add_shadow(self._register_button, blur=28, y_offset=7, color="#1F6BFF", alpha=92)
        layout.addWidget(self._register_button, 0, Qt.AlignmentFlag.AlignVCenter)
        return wrapper

    def _build_page_header(self, parent: QWidget) -> QWidget:
        wrapper = QWidget(parent)
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(34, 24, 34, 12)
        layout.setSpacing(16)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(3)
        title = QLabel("Mis mandos", wrapper)
        title.setObjectName("pageTitle")
        title_font = QFont(title.font())
        title_font.setPixelSize(27)
        title_font.setWeight(QFont.Weight.Bold)
        title.setFont(title_font)
        text_col.addWidget(title)
        subtitle = QLabel(
            "Limpia la caché Bluetooth y reconecta con un solo clic.", wrapper
        )
        subtitle.setObjectName("pageSubtitle")
        text_col.addWidget(subtitle)
        layout.addLayout(text_col, 1)

        self._count_chip = QLabel("Sin mandos guardados", wrapper)
        self._count_chip.setObjectName("countChip")
        self._count_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._count_chip.setFixedHeight(32)
        layout.addWidget(self._count_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        return wrapper

    def _build_content(self, parent: QWidget) -> QScrollArea:
        self._scroll = QScrollArea(parent)
        self._scroll.setObjectName("contentScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().setAutoFillBackground(False)

        self._content_host = QWidget()
        self._content_host.setObjectName("scrollContent")
        content_layout = QVBoxLayout(self._content_host)
        content_layout.setContentsMargins(34, 6, 34, 20)
        content_layout.setSpacing(16)

        self._empty_state = EmptyState(self._content_host)
        self._empty_state.register_requested.connect(self._open_register_dialog)
        content_layout.addWidget(self._empty_state)

        self._grid = ResponsiveCardGrid(self._content_host)
        content_layout.addWidget(self._grid)
        self._scroll.setWidget(self._content_host)
        return self._scroll

    def _build_log_panel(self, parent: QWidget) -> QWidget:
        wrapper = QWidget(parent)
        wrapper.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        wrapper_layout = QHBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(34, 0, 34, 8)
        wrapper_layout.setSpacing(0)

        self._log_panel = QFrame(wrapper)
        self._log_panel.setObjectName("logPanel")
        self._log_panel.setMinimumHeight(0)
        self._log_panel.setMaximumHeight(0)
        self._log_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        panel_layout = QVBoxLayout(self._log_panel)
        panel_layout.setContentsMargins(14, 10, 8, 10)
        panel_layout.setSpacing(0)

        self._log_text = QTextEdit(self._log_panel)
        self._log_text.setObjectName("logText")
        self._log_text.setReadOnly(True)
        self._log_text.setFrameShape(QFrame.Shape.NoFrame)
        self._log_text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._log_text.document().setDocumentMargin(2)
        panel_layout.addWidget(self._log_text)
        self._log_panel.hide()
        wrapper_layout.addWidget(self._log_panel)
        return wrapper

    def _build_status_strip(self, parent: QWidget) -> QWidget:
        wrapper = QWidget(parent)
        wrapper.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        wrapper_layout = QHBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(34, 0, 34, 16)
        wrapper_layout.setSpacing(0)

        strip = QFrame(wrapper)
        strip.setObjectName("statusStrip")
        strip.setFixedHeight(48)
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(16, 0, 9, 0)
        layout.setSpacing(9)

        self._status_dot = QLabel(strip)
        self._status_dot.setObjectName("statusEventDot")
        self._status_dot.setProperty("level", "info")
        self._status_dot.setFixedSize(9, 9)
        layout.addWidget(self._status_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self._status_text = ElidedLabel("Iniciando Super Connect…", strip)
        self._status_text.setObjectName("statusEventText")
        self._status_text.setMinimumHeight(20)
        layout.addWidget(self._status_text, 1)

        version = QLabel(f"v{__version__}", strip)
        version.setObjectName("statusVersion")
        layout.addWidget(version, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addSpacing(4)

        self._log_toggle = QPushButton("  Registro", strip)
        self._log_toggle.setObjectName("logToggle")
        self._log_toggle.setCheckable(True)
        self._log_toggle.setIcon(make_icon("chevron_down", "#A8B8CF", 15))
        self._log_toggle.setIconSize(QSize(15, 15))
        self._log_toggle.setFixedHeight(32)
        self._log_toggle.setMinimumWidth(138)
        self._log_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._log_toggle.setToolTip("Mostrar u ocultar el registro de actividad")
        self._log_toggle.clicked.connect(self._toggle_log)
        layout.addWidget(self._log_toggle, 0, Qt.AlignmentFlag.AlignVCenter)

        wrapper_layout.addWidget(strip)
        return wrapper

    def _populate_cards(self) -> None:
        for profile in self._profiles:
            card = ControllerCard(profile)
            self._connect_card(card)
            self._cards[profile.id] = card
            card.set_status(self._statuses.get(profile.id, ConnectionStatus()))
        self._relayout_cards()

    def _connect_card(self, card: ControllerCard) -> None:
        card.reconnect_requested.connect(self._on_reconnect_clicked)
        card.power_off_requested.connect(self._on_power_off_clicked)
        card.clean_requested.connect(self._on_clean_clicked)
        card.delete_requested.connect(self._on_delete_clicked)
        card.alias_changed.connect(self._on_alias_changed)

    def _post_startup(self) -> None:
        for level, message in self._startup_messages:
            self._log(message, level)
        count = len(self._profiles)
        if count:
            self._log(
                f"Super Connect listo. {count} mando{'s' if count != 1 else ''} en tu lista.",
                "info",
            )
        else:
            self._log(
                "Super Connect listo. Registra tu primer mando para empezar.",
                "info",
            )

    # ================================================================ cards
    def _relayout_cards(self) -> None:
        cards = [self._cards[item.id] for item in self._profiles if item.id in self._cards]
        self._grid.set_cards(cards)
        self._empty_state.setVisible(len(cards) == 0)
        self._grid.setVisible(bool(cards))
        self._update_header_actions()
        self._update_count_chip()

    def _update_count_chip(self) -> None:
        count = len(self._profiles)
        if count == 0:
            text = "Sin mandos guardados"
        elif count == 1:
            text = "1 mando guardado"
        else:
            text = f"{count} mandos guardados"
        connected = sum(
            1
            for item in self._profiles
            if self._statuses.get(item.id, ConnectionStatus()).state is ConnectionState.CONNECTED
        )
        if connected:
            text += f"  ·  {connected} conectado{'s' if connected != 1 else ''}"
        self._count_chip.setText(text)

    def _update_header_actions(self) -> None:
        has_profiles = bool(self._profiles)
        if not has_profiles:
            batch_tip = "Registra al menos un mando para usar la reconexión en lote."
            power_tip = "Registra al menos un mando para usar el apagado en lote."
        elif self._batch_active:
            action = "Reconexión" if self._batch_kind == "reconnect" else "Apagado"
            batch_tip = f"{action} en lote en curso: los mandos se procesan uno por uno."
            power_tip = batch_tip
        elif self._active_ids:
            batch_tip = "Espera a que termine la operación en curso."
            power_tip = "Espera a que termine la operación en curso."
        else:
            batch_tip = (
                "Encola todos los mandos registrados y reconéctalos uno por uno. "
                "Ideal para sesiones locales con varios mandos."
            )
            power_tip = (
                "Apaga / desconecta todos los mandos en secuencia sin borrar su "
                "emparejamiento. Ideal al terminar una sesión de juego."
            )
        can_batch = has_profiles and not self._batch_active and not self._active_ids
        self._batch_button.setEnabled(can_batch)
        self._batch_button.setToolTip(batch_tip)
        self._power_all_button.setEnabled(can_batch)
        self._power_all_button.setToolTip(power_tip)
        self._register_button.setEnabled(not self._batch_active)

    # ============================================================ registration
    def _open_register_dialog(self) -> None:
        if self._batch_active:
            return
        dialog = RegisterDialog(
            self.manager,
            existing_macs={item.mac for item in self._profiles},
            parent=self,
        )
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted and dialog.profile is not None:
            self._add_profile(dialog.profile)
        dialog.deleteLater()

    def _add_profile(self, profile: ControllerProfile) -> None:
        try:
            self._profiles = self.store.add(profile)
        except StorageError as exc:
            self._log(f"No se pudo guardar «{profile.alias}»: {exc}", "error")
            ConfirmDialog(
                self,
                title="No se pudo guardar el mando",
                message="El mando no se añadió a tu lista.",
                detail=str(exc),
                confirm_text="Entendido",
                cancel_text=None,
                destructive=False,
                icon_name="info",
            ).exec()
            return

        self._statuses[profile.id] = ConnectionStatus()
        card = ControllerCard(profile)
        self._connect_card(card)
        card.set_status(self._statuses[profile.id])
        self._cards[profile.id] = card
        self._relayout_cards()
        meta = profile_meta(profile.device_type)
        self._log(
            f"«{profile.alias}» registrado como {meta.label} ({profile.protocol.label}).",
            "success",
        )

    def _on_alias_changed(self, controller_id: str, new_alias: str) -> None:
        profile = self._find_profile(controller_id)
        if profile is None:
            return
        old_alias = profile.alias
        try:
            profile.rename(new_alias)
            self._profiles = self.store.update(profile)
        except (ValueError, StorageError) as exc:
            self._log(f"No se pudo cambiar el alias: {exc}", "error")
            return
        card = self._cards.get(controller_id)
        if card is not None:
            card.update_profile(profile)
        self._log(f"Alias actualizado: «{old_alias}» → «{profile.alias}».", "info")

    def _on_delete_clicked(self, controller_id: str) -> None:
        if self._batch_active or controller_id in self._active_ids:
            return
        profile = self._find_profile(controller_id)
        if profile is None:
            return
        dialog = ConfirmDialog(
            self,
            title="¿Eliminar este mando?",
            message=f"«{profile.alias}» se quitará de tu lista de Super Connect.",
            detail=(
                "No se modificará el emparejamiento de Windows ni se eliminará ningún nodo "
                "del sistema. Podrás volver a registrarlo cuando quieras."
            ),
            confirm_text="Eliminar de la lista",
            cancel_text="Cancelar",
            destructive=True,
            icon_name="trash",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._profiles = self.store.delete(controller_id)
        except StorageError as exc:
            self._log(f"No se pudo eliminar «{profile.alias}»: {exc}", "error")
            return
        self._statuses.pop(controller_id, None)
        card = self._cards.pop(controller_id, None)
        if card is not None:
            card.setParent(None)
            card.deleteLater()
        self._relayout_cards()
        self._log(f"«{profile.alias}» eliminado de la lista.", "info")

    # ============================================================== operations
    def _find_profile(self, controller_id: str) -> ControllerProfile | None:
        for profile in self._profiles:
            if profile.id == controller_id:
                return profile
        return None

    def _apply_card_status(self, controller_id: str, status: ConnectionStatus) -> None:
        self._statuses[controller_id] = status
        card = self._cards.get(controller_id)
        if card is not None:
            card.set_status(status)
        self._update_count_chip()

    def _on_reconnect_clicked(self, controller_id: str) -> None:
        if self._batch_active or controller_id in self._active_ids:
            return
        self._start_operation(controller_id, clean_only=False)

    def _on_power_off_clicked(self, controller_id: str) -> None:
        if self._batch_active or controller_id in self._active_ids:
            return
        self._start_power_off(controller_id)

    def _on_clean_clicked(self, controller_id: str) -> None:
        if self._batch_active or controller_id in self._active_ids:
            return
        self._start_operation(controller_id, clean_only=True)

    def _start_power_off(self, controller_id: str) -> None:
        if controller_id in self._active_ids:
            return
        profile = self._find_profile(controller_id)
        card = self._cards.get(controller_id)
        if profile is None or card is None:
            return

        self._apply_card_status(
            controller_id,
            ConnectionStatus(
                ConnectionState.DISCONNECTING,
                "Desconectando...",
                f"Cortando el enlace Bluetooth de «{profile.alias}» "
                "(el emparejamiento se conserva)…",
            ),
        )
        worker = DisconnectWorker(self.manager, profile)
        self._active_ids.add(controller_id)
        self._active_workers.add(worker)
        worker.progress.connect(
            lambda status, cid=controller_id: self._on_operation_progress(cid, status)
        )
        worker.succeeded.connect(
            lambda outcome, cid=controller_id: self._on_power_off_succeeded(cid, outcome)
        )
        worker.failed.connect(
            lambda message, detail, cid=controller_id: self._on_operation_failed(
                cid, message, detail
            )
        )
        worker.finished.connect(lambda w=worker: self._on_worker_finished(w))
        worker.start()
        self._update_header_actions()

    def _start_operation(self, controller_id: str, *, clean_only: bool) -> None:
        if controller_id in self._active_ids:
            return
        profile = self._find_profile(controller_id)
        card = self._cards.get(controller_id)
        if profile is None or card is None:
            return

        initial_detail = (
            f"Desemparejando «{profile.alias}» y buscando nodos PnP fantasma…"
            if clean_only
            else f"Desemparejando «{profile.alias}» y eliminando nodos PnP fantasma…"
        )
        self._apply_card_status(
            controller_id,
            ConnectionStatus(ConnectionState.CLEANING, "Limpiando caché...", initial_detail),
        )

        worker = ReconnectWorker(self.manager, profile, clean_only=clean_only)
        self._active_ids.add(controller_id)
        self._active_workers.add(worker)
        worker.progress.connect(
            lambda status, cid=controller_id: self._on_operation_progress(cid, status)
        )
        worker.succeeded.connect(
            lambda outcome, cid=controller_id, only=clean_only: self._on_operation_succeeded(
                cid, outcome, only
            )
        )
        worker.failed.connect(
            lambda message, detail, cid=controller_id: self._on_operation_failed(
                cid, message, detail
            )
        )
        worker.finished.connect(lambda w=worker: self._on_worker_finished(w))
        worker.start()
        self._update_header_actions()

    def _on_operation_progress(self, controller_id: str, status: ConnectionStatus) -> None:
        if controller_id not in self._cards:
            return
        self._apply_card_status(controller_id, status)
        profile = self._find_profile(controller_id)
        alias = profile.alias if profile is not None else "Mando"
        state = status.state
        if state is ConnectionState.CLEANING:
            self._log(f"{alias}: {status.detail or status.message}", "warning")
        elif state in {
            ConnectionState.WAITING,
            ConnectionState.SEARCHING,
            ConnectionState.PAIRING,
        }:
            self._log(f"{alias}: {status.detail or status.message}", "info")
        elif state is ConnectionState.DISCONNECTING:
            self._log(f"{alias}: {status.detail or status.message}", "warning")
        elif state is ConnectionState.CONNECTED:
            self._log(f"{alias}: {status.detail or status.message}", "success")
        elif state is ConnectionState.OFF:
            self._log(f"{alias}: {status.detail or status.message}", "success")
        elif state is ConnectionState.ERROR:
            self._log(f"{alias}: {status.message}", "error")
            for detail_line in status.detail.splitlines():
                if detail_line.strip():
                    self._log(f"{alias}: {detail_line.strip()}", "error")
        elif state is ConnectionState.READY:
            self._log(f"{alias}: {status.detail or 'Caché lista.'}", "success")

    def _on_operation_succeeded(
        self,
        controller_id: str,
        outcome: ReconnectOutcome,
        clean_only: bool,
    ) -> None:
        self._active_ids.discard(controller_id)
        profile = self._find_profile(controller_id)
        if outcome.success and not clean_only and profile is not None:
            try:
                profile.mark_connected()
                self._profiles = self.store.update(profile)
            except StorageError as exc:
                self._log(f"No se pudo guardar la fecha de conexión: {exc}", "warning")

        expected = (
            ConnectionState.READY
            if clean_only and outcome.success
            else (ConnectionState.CONNECTED if outcome.success else ConnectionState.ERROR)
        )
        current = self._statuses.get(controller_id)
        if controller_id in self._cards and (current is None or current.state is not expected):
            if expected is ConnectionState.READY:
                message, detail = "Listo para reconectar", outcome.detail or outcome.message
            elif expected is ConnectionState.CONNECTED:
                message, detail = "Conectado", outcome.detail or outcome.message
            else:
                message, detail = outcome.message, outcome.detail
            self._apply_card_status(
                controller_id,
                ConnectionStatus(expected, message, detail),
            )

        if not self._complete_batch_item(controller_id, outcome.success):
            self._update_header_actions()

    def _on_power_off_succeeded(
        self,
        controller_id: str,
        outcome: DisconnectOutcome,
    ) -> None:
        self._active_ids.discard(controller_id)
        expected = ConnectionState.OFF if outcome.success else ConnectionState.ERROR
        current = self._statuses.get(controller_id)
        if controller_id in self._cards and (current is None or current.state is not expected):
            if expected is ConnectionState.OFF:
                self._apply_card_status(
                    controller_id,
                    ConnectionStatus(
                        ConnectionState.OFF,
                        "Apagado / Desconectado",
                        outcome.detail or outcome.message,
                    ),
                )
            else:
                self._apply_card_status(
                    controller_id,
                    ConnectionStatus(ConnectionState.ERROR, outcome.message, outcome.detail),
                )
        if not self._complete_batch_item(controller_id, outcome.success):
            self._update_header_actions()

    def _on_operation_failed(self, controller_id: str, message: str, detail: str) -> None:
        self._active_ids.discard(controller_id)
        current = self._statuses.get(controller_id)
        alias = "Mando"
        profile = self._find_profile(controller_id)
        if profile is not None:
            alias = profile.alias
        if controller_id in self._cards and (current is None or current.state is not ConnectionState.ERROR):
            self._apply_card_status(
                controller_id,
                ConnectionStatus(
                    ConnectionState.ERROR,
                    f"No se pudo completar la operación: {message}",
                    detail,
                ),
            )
        self._log(f"{alias}: {message}", "error")
        if not self._complete_batch_item(controller_id, False):
            self._update_header_actions()

    def _on_worker_finished(self, worker: AsyncWorker) -> None:
        self._active_workers.discard(worker)
        worker.deleteLater()
        self._update_header_actions()

    # ================================================================ batch
    def _start_reconnect_all(self) -> None:
        self._start_batch("reconnect")

    def _start_power_off_all(self) -> None:
        self._start_batch("power_off")

    def _start_batch(self, kind: str) -> None:
        if self._batch_active or self._active_ids or not self._profiles:
            return
        queue = deque(item.id for item in self._profiles if item.id in self._cards)
        if not queue:
            return
        self._batch_active = True
        self._batch_kind = kind
        self._batch_queue = queue
        self._batch_current = None
        self._batch_ok = 0
        self._batch_fail = 0
        queued_text = (
            "En cola para reconectar…" if kind == "reconnect" else "En cola para apagar…"
        )
        for card in self._cards.values():
            card.set_external_lock(True)
            card.set_queued(True, queued_text)
        self._update_header_actions()
        count = len(queue)
        noun = f"mando{'s' if count != 1 else ''}"
        if kind == "power_off":
            self._log(
                f"Apagado en lote iniciado para {count} {noun}. Se desconectarán uno por uno.",
                "info",
            )
        else:
            self._log(
                f"Reconexión en lote iniciada para {count} {noun}. Se procesarán uno por uno.",
                "info",
            )
        QTimer.singleShot(160, self._advance_batch)

    def _advance_batch(self) -> None:
        if not self._batch_active:
            return
        while self._batch_queue:
            controller_id = self._batch_queue.popleft()
            card = self._cards.get(controller_id)
            if card is None or self._find_profile(controller_id) is None:
                continue
            self._batch_current = controller_id
            card.set_queued(False)
            if self._batch_kind == "power_off":
                self._start_power_off(controller_id)
            else:
                self._start_operation(controller_id, clean_only=False)
            return
        self._finish_batch()

    def _complete_batch_item(self, controller_id: str, success: bool) -> bool:
        if not self._batch_active or controller_id != self._batch_current:
            return False
        self._batch_current = None
        if success:
            self._batch_ok += 1
        else:
            self._batch_fail += 1
        if self._batch_queue:
            QTimer.singleShot(520, self._advance_batch)
        else:
            QTimer.singleShot(220, self._finish_batch)
        return True

    def _finish_batch(self) -> None:
        if not self._batch_active:
            return
        self._batch_active = False
        self._batch_current = None
        self._batch_queue.clear()
        for card in self._cards.values():
            card.set_queued(False)
            card.set_external_lock(False)
        self._update_header_actions()
        total = self._batch_ok + self._batch_fail
        if total == 0:
            return
        if self._batch_kind == "power_off":
            plural_ok = "s" if self._batch_ok != 1 else ""
            if self._batch_fail == 0:
                message = (
                    f"Apagado en lote completado: {self._batch_ok} de {total} "
                    f"mando{'s' if total != 1 else ''} desconectado{plural_ok}."
                )
                level = "success"
            elif self._batch_ok > 0:
                message = (
                    f"Apagado en lote finalizado: {self._batch_ok} desconectado{plural_ok}, "
                    f"{self._batch_fail} con error."
                )
                level = "warning"
            else:
                message = (
                    f"Apagado en lote finalizado sin desconexiones: {self._batch_fail} "
                    f"mando{'s' if self._batch_fail != 1 else ''} con error."
                )
                level = "error"
            self._log(message, level)
            return
        if self._batch_fail == 0:
            message = (
                f"Reconexión en lote completada: {self._batch_ok} de {total} "
                f"mando{'s' if total != 1 else ''} conectado{'s' if self._batch_ok != 1 else ''}."
            )
            level = "success"
        elif self._batch_ok > 0:
            message = (
                f"Reconexión en lote finalizada: {self._batch_ok} conectado"
                f"{'s' if self._batch_ok != 1 else ''}, {self._batch_fail} con error."
            )
            level = "warning"
        else:
            message = (
                f"Reconexión en lote finalizada sin conexiones: {self._batch_fail} "
                f"mando{'s' if self._batch_fail != 1 else ''} con error."
            )
            level = "error"
        self._log(message, level)

    # ============================================================ log & status
    def _log(self, message: str, level: str = "info") -> None:
        level = level if level in _LEVEL_COLORS else "info"
        timestamp = time.strftime("%H:%M:%S")
        color = _LEVEL_COLORS[level]
        badge = _LEVEL_BADGES[level]
        safe_message = escape(message)
        html = (
            f'<span style="color:#52627A;">[{timestamp}]</span> '
            f'<span style="color:{color}; font-weight:700;">{badge}</span> '
            f'<span style="color:#D5DFEE;">{safe_message}</span>'
        )
        self._log_text.append(html)

        self._status_text.setText(message)
        self._status_text.setToolTip(message)
        self._status_dot.setProperty("level", level)
        repolish(self._status_dot)
        self._status_dot.update()

    def _toggle_log(self) -> None:
        self._log_expanded = not self._log_expanded
        if self._log_animation is not None:
            self._log_animation.stop()
        target = self.LOG_OPEN_HEIGHT if self._log_expanded else 0
        animation = QPropertyAnimation(self._log_panel, b"maximumHeight", self)
        animation.setDuration(190)
        if self._log_expanded:
            self._log_panel.setMaximumHeight(0)
            self._log_panel.show()
            animation.setStartValue(0)
        else:
            animation.setStartValue(max(1, self._log_panel.maximumHeight()))
        animation.setEndValue(target)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        if not self._log_expanded:
            animation.finished.connect(self._on_log_collapsed)
        animation.start(QAbstractAnimation.DeletionPolicy.KeepWhenStopped)
        self._log_animation = animation

        self._log_toggle.setChecked(self._log_expanded)
        self._log_toggle.setText("  Ocultar registro" if self._log_expanded else "  Registro")
        self._log_toggle.setIcon(
            make_icon("chevron_up" if self._log_expanded else "chevron_down", "#A8B8CF", 15)
        )
        if self._log_expanded:
            QTimer.singleShot(
                210,
                lambda: self._log_text.verticalScrollBar().setValue(
                    self._log_text.verticalScrollBar().maximum()
                ),
            )

    def _on_log_collapsed(self) -> None:
        if not self._log_expanded:
            self._log_panel.setMaximumHeight(0)
            self._log_panel.hide()

    # ================================================================ admin
    def _on_admin_clicked(self) -> None:
        if self._admin:
            self._log("Super Connect ya se está ejecutando con privilegios de administrador.", "info")
            return
        if self._active_workers or self._batch_active:
            self._log(
                "Espera a que termine la operación en curso antes de elevar permisos.", "warning"
            )
            return
        ok, error = relaunch_elevated()
        if ok:
            self._force_close = True
            self.close()
            app = QApplication.instance()
            if app is not None:
                app.quit()
        else:
            self._log(f"No se pudo solicitar la elevación: {error}", "error")

    # ============================================================== lifecycle
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API name
        super().showEvent(event)
        apply_dark_titlebar(self)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if self._force_close:
            event.accept()
            return
        if self._active_workers:
            dialog = ConfirmDialog(
                self,
                title="¿Salir con una operación en curso?",
                message="Super Connect está limpiando la caché o emparejando un mando.",
                detail=(
                    "Si sales ahora, el emparejamiento podría quedar a medias. "
                    "Podrás reintentarlo la próxima vez que abras la aplicación."
                ),
                confirm_text="Salir de todos modos",
                cancel_text="Seguir aquí",
                destructive=True,
                icon_name="info",
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                event.ignore()
                return
        workers = list(self._active_workers)
        for worker in workers:
            try:
                if worker.isRunning():
                    worker.cancel()
            except RuntimeError:
                pass
        for worker in workers:
            try:
                if worker.isRunning() and not worker.wait(4000):
                    worker.terminate()
                    worker.wait(600)
            except RuntimeError:
                pass
        event.accept()
