"""Registration dialog: pick an already-paired controller or scan in pairing mode."""

from __future__ import annotations

import time
from typing import Any

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QShowEvent
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.bluetooth_manager import BluetoothManager
from src.core.device_profiles import (
    all_profile_meta,
    profile_meta,
    suggest_alias,
)
from src.core.models import (
    MAX_ALIAS_LENGTH,
    ConnectionProtocol,
    ControllerProfile,
    DeviceType,
    DiscoveredDevice,
    clean_device_name,
    normalize_mac,
)
from src.ui.components.device_row import DeviceRow
from src.ui.icons import make_icon, platform_pixmap
from src.ui.widgets import (
    RadarWidget,
    apply_dark_titlebar,
    repolish,
)
from src.ui.workers import AsyncWorker, ScanWorker


class _ListPlaceholder(QFrame):
    """Empty / loading / error state inside a device list."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("listPlaceholder")
        self.setMinimumHeight(224)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 28, 26, 28)
        layout.setSpacing(8)
        layout.addStretch(1)
        self._icon = QLabel(self)
        self._icon.setObjectName("placeholderIcon")
        self._icon.setFixedSize(54, 54)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self._title = QLabel(self)
        self._title.setObjectName("placeholderTitle")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setWordWrap(True)
        layout.addWidget(self._title)
        self._subtitle = QLabel(self)
        self._subtitle.setObjectName("placeholderSubtitle")
        self._subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._subtitle.setWordWrap(True)
        self._subtitle.setMaximumWidth(430)
        layout.addWidget(self._subtitle, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

    def show_message(self, icon_name: str, title: str, subtitle: str, tone: str = "muted") -> None:
        colors = {
            "muted": "#7C93B5",
            "accent": "#60A5FA",
            "error": "#F87171",
            "warn": "#FBBF24",
            "success": "#4ADE80",
        }
        color = colors.get(tone, colors["muted"])
        self._icon.setPixmap(make_icon(icon_name, color, 26).pixmap(QSize(26, 26)))
        self._icon.setProperty("tone", tone)
        repolish(self._icon)
        self._title.setText(title)
        self._subtitle.setText(subtitle)


class RegisterDialog(QDialog):
    """Modal wizard that returns a configured :class:`ControllerProfile`."""

    SCAN_DURATION = 12.0

    def __init__(
        self,
        manager: BluetoothManager,
        existing_macs: set[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self._existing_macs: set[str] = set()
        for value in existing_macs or set():
            try:
                self._existing_macs.add(normalize_mac(value))
            except ValueError:
                continue

        self.profile: ControllerProfile | None = None
        self._selected_device: DiscoveredDevice | None = None
        self._selected_row: DeviceRow | None = None
        self._paired_rows: dict[str, DeviceRow] = {}
        self._scan_rows: dict[str, DeviceRow] = {}
        self._paired_worker: AsyncWorker | None = None
        self._scan_worker: ScanWorker | None = None
        self._paired_loaded = False
        self._scanning = False
        self._scan_started_at = 0.0
        self._scan_has_results = False
        self._updating_form = False

        self.setWindowTitle("Registrar mando — Super Connect")
        self.setModal(True)
        self.resize(1010, 710)
        self.setMinimumSize(930, 650)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(150)
        self._scan_timer.timeout.connect(self._update_scan_clock)

        self._build_ui()
        apply_dark_titlebar(self)
        QTimer.singleShot(120, self._load_paired_devices)

    # ================================================================== UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(16)

        # ------------------------------------------------------------ header
        header = QHBoxLayout()
        header.setSpacing(14)
        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        title = QLabel("Registrar un mando", self)
        title.setObjectName("dialogTitleBig")
        title_col.addWidget(title)
        subtitle = QLabel(
            "Elige un mando detectado, personaliza su alias y guárdalo. "
            "Solo tendrás que hacerlo una vez.",
            self,
        )
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setWordWrap(True)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)
        root.addLayout(header)

        # -------------------------------------------------------------- body
        body = QHBoxLayout()
        body.setSpacing(18)
        body.addLayout(self._build_left_column(), 1)
        body.addWidget(self._build_form_panel(), 0)
        root.addLayout(body, 1)

    def _build_left_column(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(12)

        # Segmented tabs.
        segment_bar = QFrame(self)
        segment_bar.setObjectName("segmentBar")
        segment_layout = QHBoxLayout(segment_bar)
        segment_layout.setContentsMargins(4, 4, 4, 4)
        segment_layout.setSpacing(4)
        self._tab_paired = QPushButton("  Ya emparejados en Windows", segment_bar)
        self._tab_paired.setObjectName("segmentButton")
        self._tab_paired.setIcon(make_icon("bluetooth", "#A9BCDA", 16))
        self._tab_paired.setIconSize(QSize(16, 16))
        self._tab_paired.setCheckable(True)
        self._tab_paired.setAutoExclusive(True)
        self._tab_paired.setChecked(True)
        self._tab_paired.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tab_paired.setFixedHeight(38)
        self._tab_paired.clicked.connect(lambda: self._switch_tab(0))

        self._tab_scan = QPushButton("  Escanear en modo pairing", segment_bar)
        self._tab_scan.setObjectName("segmentButton")
        self._tab_scan.setIcon(make_icon("search", "#A9BCDA", 16))
        self._tab_scan.setIconSize(QSize(16, 16))
        self._tab_scan.setCheckable(True)
        self._tab_scan.setAutoExclusive(True)
        self._tab_scan.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tab_scan.setFixedHeight(38)
        self._tab_scan.clicked.connect(lambda: self._switch_tab(1))
        segment_layout.addWidget(self._tab_paired, 1)
        segment_layout.addWidget(self._tab_scan, 1)
        column.addWidget(segment_bar)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("dialogStack")
        self._stack.addWidget(self._build_paired_page())
        self._stack.addWidget(self._build_scan_page())
        column.addWidget(self._stack, 1)
        return column

    def _make_scroll(self) -> QScrollArea:
        scroll = QScrollArea(self)
        scroll.setObjectName("dialogScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        return scroll

    def _build_paired_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("listPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setSpacing(8)
        self._paired_info = QLabel("Consultando dispositivos emparejados…", page)
        self._paired_info.setObjectName("listInfo")
        toolbar.addWidget(self._paired_info, 1)
        self._refresh_paired_btn = QPushButton("  Actualizar", page)
        self._refresh_paired_btn.setObjectName("ghostButtonSmall")
        self._refresh_paired_btn.setIcon(make_icon("refresh", "#A8B8CF", 14))
        self._refresh_paired_btn.setIconSize(QSize(14, 14))
        self._refresh_paired_btn.setFixedHeight(32)
        self._refresh_paired_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_paired_btn.setToolTip("Volver a consultar Get-PnpDevice -Class Bluetooth")
        self._refresh_paired_btn.clicked.connect(self._reload_paired)
        toolbar.addWidget(self._refresh_paired_btn, 0)
        layout.addLayout(toolbar)

        self._paired_scroll = self._make_scroll()
        content = QWidget()
        content.setObjectName("dialogScrollContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 4, 4)
        content_layout.setSpacing(8)
        self._paired_placeholder = _ListPlaceholder(content)
        content_layout.addWidget(self._paired_placeholder)
        self._paired_rows_host = QWidget(content)
        self._paired_rows_host.setObjectName("rowsHost")
        self._paired_rows_layout = QVBoxLayout(self._paired_rows_host)
        self._paired_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._paired_rows_layout.setSpacing(8)
        self._paired_rows_layout.addStretch(1)
        content_layout.addWidget(self._paired_rows_host)
        self._paired_scroll.setWidget(content)
        layout.addWidget(self._paired_scroll, 1)
        return page

    def _build_scan_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("scanPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        hero = QFrame(page)
        hero.setObjectName("scanHero")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(16, 14, 16, 14)
        hero_layout.setSpacing(14)
        self._radar = RadarWidget(hero)
        hero_layout.addWidget(self._radar, 0, Qt.AlignmentFlag.AlignVCenter)

        hero_text = QVBoxLayout()
        hero_text.setSpacing(4)
        self._scan_title = QLabel("Pon el mando en modo pairing", hero)
        self._scan_title.setObjectName("scanTitle")
        hero_text.addWidget(self._scan_title)
        self._scan_subtitle = QLabel(
            "Mantén pulsados los botones de sincronización hasta que la luz parpadee. "
            "Buscaremos por Classic HID y BLE al mismo tiempo.",
            hero,
        )
        self._scan_subtitle.setObjectName("scanSubtitle")
        self._scan_subtitle.setWordWrap(True)
        hero_text.addWidget(self._scan_subtitle)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 2, 0, 0)
        controls.setSpacing(12)
        self._scan_button = QPushButton("  Iniciar escaneo", hero)
        self._scan_button.setObjectName("scanButton")
        self._scan_button.setIcon(make_icon("search", "#06121F", 16))
        self._scan_button.setIconSize(QSize(16, 16))
        self._scan_button.setFixedHeight(38)
        self._scan_button.setMinimumWidth(158)
        self._scan_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._scan_button.clicked.connect(self._toggle_scan)
        controls.addWidget(self._scan_button, 0)
        self._scan_status = QLabel("Listo para escanear", hero)
        self._scan_status.setObjectName("scanStatus")
        controls.addWidget(self._scan_status, 1)
        hero_text.addLayout(controls)

        self._scan_progress = QProgressBar(hero)
        self._scan_progress.setObjectName("scanProgress")
        self._scan_progress.setRange(0, 1000)
        self._scan_progress.setValue(0)
        self._scan_progress.setTextVisible(False)
        self._scan_progress.setFixedHeight(5)
        hero_text.addWidget(self._scan_progress)
        hero_layout.addLayout(hero_text, 1)
        layout.addWidget(hero)

        header = QHBoxLayout()
        header.setContentsMargins(2, 2, 2, 0)
        self._scan_results_label = QLabel("Dispositivos detectados", page)
        self._scan_results_label.setObjectName("listInfo")
        header.addWidget(self._scan_results_label, 1)
        layout.addLayout(header)

        self._scan_scroll = self._make_scroll()
        content = QWidget()
        content.setObjectName("dialogScrollContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 4, 4)
        content_layout.setSpacing(8)
        self._scan_placeholder = _ListPlaceholder(content)
        self._scan_placeholder.show_message(
            "search",
            "Listo para buscar",
            "Pulsa «Iniciar escaneo» con el mando en modo pairing. "
            "Los dispositivos aparecerán aquí en cuanto se anuncien.",
            "muted",
        )
        content_layout.addWidget(self._scan_placeholder)
        self._scan_rows_host = QWidget(content)
        self._scan_rows_host.setObjectName("rowsHost")
        self._scan_rows_layout = QVBoxLayout(self._scan_rows_host)
        self._scan_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._scan_rows_layout.setSpacing(8)
        self._scan_rows_layout.addStretch(1)
        content_layout.addWidget(self._scan_rows_host)
        self._scan_rows_host.hide()
        self._scan_scroll.setWidget(content)
        layout.addWidget(self._scan_scroll, 1)
        return page

    def _build_form_panel(self) -> QFrame:
        panel = QFrame(self)
        panel.setObjectName("formPanel")
        panel.setFixedWidth(336)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(0)

        title = QLabel("Configuración del mando", panel)
        title.setObjectName("formTitle")
        layout.addWidget(title)
        hint = QLabel("Así aparecerá en tu lista de Super Connect.", panel)
        hint.setObjectName("formHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addSpacing(14)

        summary = QHBoxLayout()
        summary.setSpacing(10)
        self._form_badge = QLabel(panel)
        self._form_badge.setFixedSize(48, 48)
        self._form_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        summary.addWidget(self._form_badge, 0, Qt.AlignmentFlag.AlignTop)
        summary_text = QVBoxLayout()
        summary_text.setSpacing(2)
        self._form_name = QLabel("Ningún mando seleccionado", panel)
        self._form_name.setObjectName("formDeviceName")
        self._form_name.setWordWrap(True)
        summary_text.addWidget(self._form_name)
        self._form_meta = QLabel("Elige un dispositivo de la lista", panel)
        self._form_meta.setObjectName("formDeviceMeta")
        self._form_meta.setWordWrap(True)
        summary_text.addWidget(self._form_meta)
        summary.addLayout(summary_text, 1)
        layout.addLayout(summary)
        layout.addSpacing(14)

        divider = QFrame(panel)
        divider.setObjectName("formDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addSpacing(14)

        alias_label = QLabel("Alias", panel)
        alias_label.setObjectName("fieldLabel")
        layout.addWidget(alias_label)
        layout.addSpacing(6)
        self._alias_input = QLineEdit(panel)
        self._alias_input.setObjectName("formInput")
        self._alias_input.setMaxLength(MAX_ALIAS_LENGTH)
        self._alias_input.setPlaceholderText("Ej. PS4 azul de mi primo")
        self._alias_input.setFixedHeight(40)
        self._alias_input.setClearButtonEnabled(True)
        self._alias_input.textChanged.connect(self._validate_form)
        layout.addWidget(self._alias_input)
        layout.addSpacing(5)
        alias_hint = QLabel("Ponle un nombre que reconozcas.", panel)
        alias_hint.setObjectName("fieldHint")
        layout.addWidget(alias_hint)
        layout.addSpacing(12)

        category_label = QLabel("Categoría e icono", panel)
        category_label.setObjectName("fieldLabel")
        layout.addWidget(category_label)
        layout.addSpacing(6)
        self._category_combo = self._make_combo(panel)
        for meta in all_profile_meta():
            self._category_combo.addItem(
                QIcon(platform_pixmap(meta.device_type, 20)),
                meta.label,
                meta.device_type.value,
            )
        self._category_combo.currentIndexChanged.connect(self._on_category_changed)
        layout.addWidget(self._category_combo)
        layout.addSpacing(12)

        protocol_label = QLabel("Protocolo de reconexión", panel)
        protocol_label.setObjectName("fieldLabel")
        layout.addWidget(protocol_label)
        layout.addSpacing(6)
        self._protocol_combo = self._make_combo(panel)
        protocol_items = (
            ("Classic HID (recomendado)", ConnectionProtocol.CLASSIC, "bluetooth", "#60A5FA"),
            ("Bluetooth Low Energy (BLE)", ConnectionProtocol.BLE, "bluetooth", "#22D3EE"),
            ("Auto · Classic → BLE", ConnectionProtocol.AUTO, "refresh", "#FBBF24"),
        )
        for text, protocol, icon_name, color in protocol_items:
            self._protocol_combo.addItem(
                make_icon(icon_name, color, 16), text, protocol.value
            )
        self._protocol_combo.currentIndexChanged.connect(self._on_protocol_changed)
        layout.addWidget(self._protocol_combo)
        layout.addSpacing(6)
        self._protocol_hint = QLabel("", panel)
        self._protocol_hint.setObjectName("fieldHint")
        self._protocol_hint.setWordWrap(True)
        self._protocol_hint.setMinimumHeight(34)
        layout.addWidget(self._protocol_hint)

        layout.addStretch(1)

        self._duplicate_note = QLabel("", panel)
        self._duplicate_note.setObjectName("duplicateNote")
        self._duplicate_note.setWordWrap(True)
        self._duplicate_note.hide()
        layout.addWidget(self._duplicate_note)
        layout.addSpacing(8)

        self._save_button = QPushButton("  Guardar mando", panel)
        self._save_button.setObjectName("primaryButton")
        self._save_button.setIcon(make_icon("check", "#FFFFFF", 17))
        self._save_button.setIconSize(QSize(17, 17))
        self._save_button.setFixedHeight(42)
        self._save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_button.setDefault(True)
        self._save_button.clicked.connect(self._save)
        layout.addWidget(self._save_button)
        layout.addSpacing(8)

        cancel = QPushButton("Cancelar", panel)
        cancel.setObjectName("ghostButton")
        cancel.setFixedHeight(38)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)

        self._reset_form()
        return panel

    def _make_combo(self, parent: QWidget) -> QComboBox:
        combo = QComboBox(parent)
        combo.setObjectName("formCombo")
        combo.setIconSize(QSize(20, 20))
        combo.setFixedHeight(40)
        combo.setCursor(Qt.CursorShape.PointingHandCursor)
        combo.setMaxVisibleItems(8)
        return combo

    @staticmethod
    def _combo_set_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    # ============================================================== tabs
    def _switch_tab(self, index: int) -> None:
        index = max(0, min(1, index))
        if index == 0:
            self._tab_paired.setChecked(True)
        else:
            self._tab_scan.setChecked(True)
        if index != 1 and self._scan_worker is not None and self._scanning:
            self._stop_scan()
        self._clear_selection()
        self._stack.setCurrentIndex(index)
        if index == 0 and not self._paired_loaded and self._paired_worker is None:
            self._load_paired_devices()

    # ====================================================== paired devices
    def _reload_paired(self) -> None:
        if self._paired_worker is not None:
            return
        self._load_paired_devices()

    def _load_paired_devices(self) -> None:
        if self._paired_worker is not None:
            return
        self._clear_selection()
        self._clear_rows(self._paired_rows_layout, self._paired_rows)
        self._paired_loaded = False
        self._paired_placeholder.show_message(
            "search",
            "Buscando mandos emparejados…",
            "Consultando Get-PnpDevice -Class Bluetooth en Windows.",
            "accent",
        )
        self._paired_placeholder.show()
        self._paired_rows_host.hide()
        self._paired_info.setText("Consultando dispositivos emparejados…")
        self._refresh_paired_btn.setEnabled(False)

        worker = AsyncWorker(self.manager.list_windows_paired)
        self._paired_worker = worker
        worker.succeeded.connect(self._on_paired_loaded)
        worker.failed.connect(self._on_paired_failed)
        worker.cancelled.connect(self._on_paired_cancelled)
        worker.finished.connect(lambda w=worker: self._on_paired_worker_finished(w))
        worker.start()

    def _on_paired_loaded(self, devices: Any) -> None:
        if self._paired_worker is None:
            return
        device_list: list[DiscoveredDevice] = list(devices or [])
        self._clear_rows(self._paired_rows_layout, self._paired_rows)
        self._paired_loaded = True
        for device in device_list:
            row = DeviceRow(device, registered=device.mac in self._existing_macs, parent=self._paired_rows_host)
            row.clicked.connect(self._on_row_clicked)
            self._paired_rows_layout.insertWidget(self._paired_rows_layout.count() - 1, row)
            self._paired_rows[device.mac] = row
        count = len(device_list)
        self._paired_info.setText(
            f"{count} dispositivo{'s' if count != 1 else ''} encontrado{'s' if count != 1 else ''}"
            if count
            else "Sin dispositivos emparejados"
        )
        if count:
            self._paired_placeholder.hide()
            self._paired_rows_host.show()
        else:
            self._paired_placeholder.show_message(
                "bluetooth",
                "No hay mandos emparejados en Windows",
                "Pon tu mando en modo pairing y usa la pestaña «Escanear en modo pairing» "
                "para detectarlo por Classic HID o BLE.",
                "muted",
            )
            self._paired_placeholder.show()
            self._paired_rows_host.hide()

    def _on_paired_failed(self, message: str, detail: str) -> None:
        if self._paired_worker is None:
            return
        self._paired_info.setText("No se pudo consultar Windows")
        self._paired_placeholder.show_message(
            "info",
            "No se pudo consultar Windows",
            message,
            "error",
        )
        self._paired_placeholder.setToolTip(detail)
        self._paired_placeholder.show()
        self._paired_rows_host.hide()

    def _on_paired_cancelled(self) -> None:
        if self._paired_worker is not None and self._paired_rows_host.isHidden():
            self._paired_placeholder.show_message(
                "search", "Consulta cancelada", "Pulsa «Actualizar» para volver a intentarlo.", "muted"
            )

    def _on_paired_worker_finished(self, worker: AsyncWorker) -> None:
        if self._paired_worker is worker:
            self._paired_worker = None
            worker.deleteLater()
            self._refresh_paired_btn.setEnabled(True)

    # =============================================================== scan
    def _toggle_scan(self) -> None:
        if self._scanning:
            self._stop_scan()
        else:
            self._start_scan()

    def _start_scan(self) -> None:
        if self._scan_worker is not None:
            return
        self._clear_selection()
        self._clear_rows(self._scan_rows_layout, self._scan_rows)
        self._scan_has_results = False
        self._scan_placeholder.show_message(
            "search",
            "Buscando mandos en modo pairing…",
            "Mantén el mando en modo pairing. Los resultados aparecerán aquí en cuanto se anuncien.",
            "accent",
        )
        self._scan_placeholder.show()
        self._scan_rows_host.hide()
        self._scan_results_label.setText("Dispositivos detectados")
        self._scan_progress.setValue(0)
        self._scan_title.setText("Escaneando…")
        self._scan_subtitle.setText(
            "Buscando por Classic HID y BLE al mismo tiempo. Mantén el mando en modo pairing."
        )
        self._scan_status.setText("Escaneando… 0 s · Classic + BLE")
        self._set_scanning_ui(True)
        self._scanning = True
        self._scan_started_at = time.monotonic()
        self._scan_timer.start()

        worker = ScanWorker(self.manager, duration=self.SCAN_DURATION)
        self._scan_worker = worker
        worker.discovered.connect(self._on_scan_device)
        worker.succeeded.connect(self._on_scan_finished)
        worker.failed.connect(self._on_scan_failed)
        worker.cancelled.connect(self._on_scan_cancelled)
        worker.finished.connect(lambda w=worker: self._on_scan_worker_finished(w))
        worker.start()

    def _stop_scan(self) -> None:
        if self._scan_worker is None:
            return
        self._scan_timer.stop()
        if self._scan_status.text().startswith("Escaneando"):
            self._scan_status.setText("Deteniendo escaneo…")
        self._scan_worker.cancel()

    def _set_scanning_ui(self, scanning: bool) -> None:
        self._radar.set_scanning(scanning)
        self._scan_button.setProperty("scanning", scanning)
        if scanning:
            self._scan_button.setText("  Detener escaneo")
            self._scan_button.setIcon(make_icon("stop", "#FCA5A5", 15))
        else:
            self._scan_button.setText("  Buscar de nuevo")
            self._scan_button.setIcon(make_icon("refresh", "#06121F", 15))
        repolish(self._scan_button)

    def _update_scan_clock(self) -> None:
        if not self._scanning:
            self._scan_timer.stop()
            return
        elapsed = max(0.0, time.monotonic() - self._scan_started_at)
        ratio = min(0.995, elapsed / self.SCAN_DURATION)
        self._scan_progress.setValue(int(ratio * 1000))
        self._scan_status.setText(
            f"Escaneando… {int(elapsed):02d} s / {int(self.SCAN_DURATION)} s · Classic + BLE"
        )

    def _on_scan_device(self, device: DiscoveredDevice) -> None:
        if not isinstance(device, DiscoveredDevice):
            return
        mac = device.mac
        row = self._scan_rows.get(mac)
        if row is None:
            row = DeviceRow(
                device,
                registered=mac in self._existing_macs,
                parent=self._scan_rows_host,
            )
            row.clicked.connect(self._on_row_clicked)
            self._scan_rows_layout.insertWidget(self._scan_rows_layout.count() - 1, row)
            self._scan_rows[mac] = row
            self._scan_has_results = True
            self._scan_placeholder.hide()
            self._scan_rows_host.show()
        else:
            row.set_device(device)
            row.set_registered(mac in self._existing_macs)
            if self._selected_row is row:
                self._populate_form(device, preserve_alias=True)
        count = len(self._scan_rows)
        self._scan_results_label.setText(
            f"Dispositivos detectados · {count}"
        )

    def _finish_scan_ui(self, *, completed: bool) -> None:
        self._scanning = False
        self._scan_timer.stop()
        self._set_scanning_ui(False)
        count = len(self._scan_rows)
        if completed:
            self._scan_progress.setValue(1000)
            self._scan_status.setText("Escaneo completado")
            if count:
                self._scan_title.setText("Escaneo finalizado")
                self._scan_subtitle.setText(
                    f"Se detectaron {count} dispositivo{'s' if count != 1 else ''}. "
                    "Selecciona uno de la lista para configurarlo y guardarlo."
                )
            else:
                self._scan_title.setText("No se detectaron mandos")
                self._scan_subtitle.setText(
                    "Asegúrate de que el mando esté en modo pairing (luz parpadeando), "
                    "cerca del PC, y vuelve a intentarlo."
                )
                self._scan_placeholder.show_message(
                    "bluetooth",
                    "Sin resultados por ahora",
                    "Mantén pulsados los botones de pairing hasta que la luz parpadee "
                    "y pulsa «Buscar de nuevo».",
                    "muted",
                )
                self._scan_placeholder.show()
                self._scan_rows_host.hide()
                self._scan_results_label.setText("Dispositivos detectados · 0")
        else:
            self._scan_progress.setValue(0)
            self._scan_status.setText("Escaneo detenido")
            self._scan_title.setText("Escaneo detenido")
            if count:
                self._scan_subtitle.setText(
                    f"Se detectaron {count} dispositivo{'s' if count != 1 else ''} antes de detener. "
                    "Puedes seleccionar uno o buscar de nuevo."
                )
            else:
                self._scan_subtitle.setText(
                    "Puedes iniciar otro escaneo cuando quieras con el mando en modo pairing."
                )
                self._scan_placeholder.show_message(
                    "search",
                    "Escaneo detenido",
                    "Pulsa «Buscar de nuevo» para reiniciar el escaneo Classic + BLE.",
                    "muted",
                )
                self._scan_placeholder.show()
                self._scan_rows_host.hide()

    def _on_scan_finished(self, devices: Any) -> None:
        if self._scan_worker is None:
            return
        self._finish_scan_ui(completed=True)

    def _on_scan_failed(self, message: str, detail: str) -> None:
        if self._scan_worker is None:
            return
        self._scanning = False
        self._scan_timer.stop()
        self._set_scanning_ui(False)
        self._scan_progress.setValue(0)
        self._scan_status.setText("Error de escaneo")
        self._scan_title.setText("No se pudo completar el escaneo")
        self._scan_subtitle.setText(message)
        self._scan_placeholder.show_message(
            "info",
            "No se pudo completar el escaneo",
            message,
            "error",
        )
        self._scan_placeholder.setToolTip(detail)
        self._scan_placeholder.show()
        if not self._scan_rows:
            self._scan_rows_host.hide()

    def _on_scan_cancelled(self) -> None:
        if self._scan_worker is None:
            return
        self._finish_scan_ui(completed=False)

    def _on_scan_worker_finished(self, worker: ScanWorker) -> None:
        if self._scan_worker is worker:
            self._scan_worker = None
            worker.deleteLater()

    # ==================================================== selection/form
    def _on_row_clicked(self, row: DeviceRow) -> None:
        if row is self._selected_row:
            return
        if self._selected_row is not None:
            self._selected_row.set_selected(False)
        self._selected_row = row
        row.set_selected(True)
        self._populate_form(row.device, preserve_alias=False)

    def _clear_selection(self) -> None:
        if self._selected_row is not None:
            try:
                self._selected_row.set_selected(False)
            except RuntimeError:
                pass
        self._selected_row = None
        self._selected_device = None
        self._reset_form()

    def _reset_form(self) -> None:
        self._updating_form = True
        self._selected_device = None
        self._form_badge.setObjectName("formBadgeEmpty")
        self._form_badge.setPixmap(make_icon("gamepad", "#5F7598", 24).pixmap(QSize(24, 24)))
        self._form_badge.setToolTip("")
        repolish(self._form_badge)
        self._form_name.setText("Ningún mando seleccionado")
        self._form_meta.setText("Elige un dispositivo de la lista")
        self._alias_input.clear()
        self._alias_input.setEnabled(False)
        self._category_combo.setCurrentIndex(-1)
        self._category_combo.setEnabled(False)
        self._protocol_combo.setCurrentIndex(-1)
        self._protocol_combo.setEnabled(False)
        self._protocol_hint.setText(
            "Selecciona un mando para ver qué protocolo le recomienda Super Connect."
        )
        repolish(self._protocol_hint)
        self._duplicate_note.hide()
        self._save_button.setEnabled(False)
        self._updating_form = False

    def _populate_form(self, device: DiscoveredDevice, *, preserve_alias: bool) -> None:
        previous_alias = self._alias_input.text() if preserve_alias else ""
        self._updating_form = True
        self._selected_device = device
        meta = profile_meta(device.device_type)
        self._form_badge.setObjectName("formBadge")
        self._form_badge.setPixmap(platform_pixmap(device.device_type, 48))
        self._form_badge.setToolTip(meta.label)
        repolish(self._form_badge)
        self._form_name.setText(clean_device_name(device.name))
        self._form_meta.setText(f"{device.mac}  ·  {device.source_label}")
        self._alias_input.setEnabled(True)
        if preserve_alias and previous_alias.strip():
            self._alias_input.setText(previous_alias)
        else:
            self._alias_input.setText(suggest_alias(device.name, device.device_type))
        self._category_combo.setEnabled(True)
        self._combo_set_data(self._category_combo, device.device_type.value)
        self._protocol_combo.setEnabled(True)
        self._combo_set_data(self._protocol_combo, device.protocol.value)
        self._refresh_protocol_hint()
        duplicate = device.mac in self._existing_macs
        if duplicate:
            self._duplicate_note.setText(
                "Este mando ya está en tu lista. Elimínalo primero si quieres volver a registrarlo."
            )
            self._duplicate_note.show()
        else:
            self._duplicate_note.hide()
        self._updating_form = False
        self._validate_form()

    def _on_category_changed(self, index: int) -> None:
        if self._updating_form or index < 0:
            return
        try:
            device_type = DeviceType(self._category_combo.itemData(index))
        except ValueError:
            return
        meta = profile_meta(device_type)
        self._form_badge.setPixmap(platform_pixmap(device_type, 48))
        self._form_badge.setToolTip(meta.label)
        self._updating_form = True
        self._combo_set_data(self._protocol_combo, meta.default_protocol.value)
        self._updating_form = False
        self._refresh_protocol_hint()
        self._validate_form()

    def _on_protocol_changed(self, index: int) -> None:
        if self._updating_form or index < 0:
            return
        self._refresh_protocol_hint()
        self._validate_form()

    def _refresh_protocol_hint(self) -> None:
        data = self._protocol_combo.currentData()
        if not data:
            return
        try:
            protocol = ConnectionProtocol(str(data))
        except ValueError:
            return
        self._protocol_hint.setText(protocol.description)
        repolish(self._protocol_hint)

    def _validate_form(self, *_args: object) -> None:
        if self._selected_device is None:
            self._save_button.setEnabled(False)
            return
        alias_ok = bool(self._alias_input.text().strip())
        duplicate = self._selected_device.mac in self._existing_macs
        self._save_button.setEnabled(alias_ok and not duplicate)

    # ============================================================== save
    def _save(self) -> None:
        if self._selected_device is None:
            return
        alias_text = self._alias_input.text().strip()
        if not alias_text:
            self._alias_input.setFocus()
            return
        if self._selected_device.mac in self._existing_macs:
            self._duplicate_note.show()
            return
        try:
            device_type = DeviceType(str(self._category_combo.currentData()))
            protocol = ConnectionProtocol(str(self._protocol_combo.currentData()))
            profile = ControllerProfile.create(
                alias=alias_text,
                mac=self._selected_device.mac,
                device_type=device_type,
                protocol=protocol,
                original_name=self._selected_device.name,
                vendor_id=self._selected_device.vendor_id,
                product_id=self._selected_device.product_id,
            )
        except ValueError as exc:
            self._duplicate_note.setText(str(exc))
            self._duplicate_note.show()
            return
        self.profile = profile
        self._shutdown_workers()
        self.accept()

    # ========================================================= lifecycle
    def _clear_rows(self, layout: QVBoxLayout, rows: dict[str, DeviceRow]) -> None:
        for row in list(rows.values()):
            if row is self._selected_row:
                self._clear_selection()
            layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        rows.clear()

    def _shutdown_workers(self) -> None:
        self._scan_timer.stop()
        self._scanning = False
        workers: list[AsyncWorker | ScanWorker] = []
        if self._scan_worker is not None:
            workers.append(self._scan_worker)
        if self._paired_worker is not None:
            workers.append(self._paired_worker)
        for worker in workers:
            try:
                if worker.isRunning():
                    worker.cancel()
                    if not worker.wait(3500):
                        worker.terminate()
                        worker.wait(500)
            except RuntimeError:
                pass
        self._scan_worker = None
        self._paired_worker = None
        self._radar.set_scanning(False)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API name
        super().showEvent(event)
        apply_dark_titlebar(self)

    def reject(self) -> None:
        self._shutdown_workers()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._shutdown_workers()
        super().closeEvent(event)
