"""Selectable list row used in the registration dialog."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.core.device_profiles import profile_meta
from src.core.models import DiscoveredDevice
from src.ui.icons import make_icon, platform_pixmap
from src.ui.widgets import ElidedLabel, repolish


class DeviceRow(QFrame):
    """A controller candidate with platform badge, transport and selection state."""

    clicked = pyqtSignal(object)

    def __init__(
        self,
        device: DiscoveredDevice,
        *,
        registered: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._device = device
        self._registered = registered
        self._selected = False
        self.setObjectName("deviceRow")
        self.setFixedHeight(68)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", False)
        self.setProperty("registered", registered)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(12)

        self._badge = QLabel(self)
        self._badge.setFixedSize(44, 44)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._badge, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(3)
        self._name = ElidedLabel("", self)
        self._name.setObjectName("rowName")
        self._meta = ElidedLabel("", self)
        self._meta.setObjectName("rowMeta")
        text_col.addWidget(self._name)
        text_col.addWidget(self._meta)
        layout.addLayout(text_col, 1)

        right = QHBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(6)
        self._registered_chip = QLabel("YA REGISTRADO", self)
        self._registered_chip.setObjectName("registeredChip")
        self._registered_chip.setVisible(registered)
        right.addWidget(self._registered_chip, 0, Qt.AlignmentFlag.AlignVCenter)

        self._source_chip = QLabel(self)
        self._source_chip.setObjectName("sourceChip")
        right.addWidget(self._source_chip, 0, Qt.AlignmentFlag.AlignVCenter)

        self._check = QLabel(self)
        self._check.setFixedSize(24, 24)
        self._check.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._check.setPixmap(make_icon("check", "#7CB7FF", 16).pixmap(QSize(16, 16)))
        self._check.setVisible(False)
        right.addWidget(self._check, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(right)

        self.set_device(device)

    @property
    def device(self) -> DiscoveredDevice:
        return self._device

    @property
    def registered(self) -> bool:
        return self._registered

    @property
    def selected(self) -> bool:
        return self._selected

    def set_device(self, device: DiscoveredDevice) -> None:
        self._device = device
        meta = profile_meta(device.device_type)
        self._badge.setPixmap(platform_pixmap(device.device_type, 44))
        self._name.setText(device.name)
        self._meta.setText(f"{device.mac}   ·   {meta.short_label}   ·   {device.protocol.label}")
        self._meta.setToolTip(f"{device.mac} · {meta.label} · {device.protocol.full_label}")
        self._source_chip.setText(device.source_label.upper())
        self._source_chip.setProperty("source", device.source)
        repolish(self._source_chip)

    def set_registered(self, registered: bool) -> None:
        self._registered = bool(registered)
        self.setProperty("registered", self._registered)
        self._registered_chip.setVisible(self._registered)
        self._update_check()
        repolish(self)

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self.setProperty("selected", self._selected)
        self._update_check()
        repolish(self)
        repolish(self._name)
        repolish(self._meta)

    def _update_check(self) -> None:
        self._check.setVisible(self._selected and not self._registered)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API name
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self)
            event.accept()
            return
        super().mousePressEvent(event)
