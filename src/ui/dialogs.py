"""Small modern modal dialogs (confirmation, destructive actions, alias edit)."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QShowEvent
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.models import MAX_ALIAS_LENGTH, normalize_alias
from src.ui.icons import make_icon
from src.ui.widgets import apply_dark_titlebar, repolish


class ConfirmDialog(QDialog):
    """Dark, keyboard-friendly confirmation dialog replacing stock QMessageBox."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        title: str,
        message: str,
        detail: str = "",
        confirm_text: str = "Confirmar",
        cancel_text: str | None = "Cancelar",
        destructive: bool = True,
        icon_name: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title.replace("¿", "").replace("?", "") + " — Super Connect")
        self.setModal(True)
        self.setFixedWidth(486)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 24)
        root.setSpacing(0)

        top = QHBoxLayout()
        top.setSpacing(16)
        icon_badge = QLabel(self)
        icon_badge.setObjectName("dialogIcon")
        icon_badge.setProperty("tone", "danger" if destructive else "info")
        icon_badge.setFixedSize(46, 46)
        icon_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph = icon_name or ("trash" if destructive else "info")
        icon_color = "#FCA5A5" if destructive else "#93C5FD"
        icon_badge.setPixmap(make_icon(glyph, icon_color, 22).pixmap(QSize(22, 22)))
        top.addWidget(icon_badge, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(7)
        title_label = QLabel(title, self)
        title_label.setObjectName("dialogTitle")
        title_label.setWordWrap(True)
        text_col.addWidget(title_label)
        message_label = QLabel(message, self)
        message_label.setObjectName("dialogMessage")
        message_label.setWordWrap(True)
        text_col.addWidget(message_label)
        top.addLayout(text_col, 1)
        root.addLayout(top)

        self._detail_label: QLabel | None = None
        if detail:
            root.addSpacing(14)
            self._detail_label = QLabel(detail, self)
            self._detail_label.setObjectName("dialogDetail")
            self._detail_label.setWordWrap(True)
            root.addWidget(self._detail_label)

        root.addSpacing(24)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self._cancel_button: QPushButton | None = None
        if cancel_text:
            self._cancel_button = QPushButton(cancel_text, self)
            self._cancel_button.setObjectName("ghostButton")
            self._cancel_button.setFixedHeight(40)
            self._cancel_button.setMinimumWidth(104)
            self._cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._cancel_button.setAutoDefault(False)
            self._cancel_button.clicked.connect(self.reject)
            buttons.addWidget(self._cancel_button)

        self._confirm_button = QPushButton(confirm_text, self)
        self._confirm_button.setObjectName("dangerButton" if destructive else "primaryButton")
        self._confirm_button.setFixedHeight(40)
        self._confirm_button.setMinimumWidth(124)
        self._confirm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._confirm_button.setDefault(True)
        self._confirm_button.clicked.connect(self.accept)
        buttons.addWidget(self._confirm_button)
        root.addLayout(buttons)

        apply_dark_titlebar(self)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API name
        super().showEvent(event)
        apply_dark_titlebar(self)
        self._confirm_button.setFocus()


class AliasDialog(QDialog):
    """Rename a saved controller without touching its MAC or protocol."""

    def __init__(self, parent: QWidget | None, current_alias: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Editar alias — Super Connect")
        self.setModal(True)
        self.setFixedWidth(440)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 24)
        root.setSpacing(0)

        title = QLabel("Editar alias", self)
        title.setObjectName("dialogTitle")
        root.addWidget(title)
        root.addSpacing(6)
        subtitle = QLabel(
            "Es el nombre que verás en la tarjeta. La MAC y el protocolo no cambian.",
            self,
        )
        subtitle.setObjectName("dialogMessage")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)
        root.addSpacing(18)

        field_label = QLabel("Alias del mando", self)
        field_label.setObjectName("fieldLabel")
        root.addWidget(field_label)
        root.addSpacing(7)
        self._input = QLineEdit(self)
        self._input.setObjectName("formInput")
        self._input.setMaxLength(MAX_ALIAS_LENGTH)
        self._input.setPlaceholderText("Ej. PS4 azul de mi primo")
        self._input.setText(current_alias)
        self._input.setFixedHeight(42)
        self._input.setClearButtonEnabled(True)
        self._input.textChanged.connect(self._on_text_changed)
        self._input.returnPressed.connect(self._try_accept)
        root.addWidget(self._input)
        root.addSpacing(7)
        self._hint = QLabel(f"Máximo {MAX_ALIAS_LENGTH} caracteres.", self)
        self._hint.setObjectName("fieldHint")
        root.addWidget(self._hint)
        root.addSpacing(22)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar", self)
        cancel.setObjectName("ghostButton")
        cancel.setFixedHeight(40)
        cancel.setMinimumWidth(104)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)

        self._save = QPushButton("Guardar cambios", self)
        self._save.setObjectName("primaryButton")
        self._save.setFixedHeight(40)
        self._save.setMinimumWidth(140)
        self._save.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save.setDefault(True)
        self._save.clicked.connect(self._try_accept)
        buttons.addWidget(self._save)
        root.addLayout(buttons)

        self._on_text_changed(current_alias)
        apply_dark_titlebar(self)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API name
        super().showEvent(event)
        apply_dark_titlebar(self)
        QTimer.singleShot(0, self._focus_input)

    def _focus_input(self) -> None:
        self._input.setFocus()
        self._input.selectAll()

    def _on_text_changed(self, text: str) -> None:
        valid = bool(text.strip())
        self._save.setEnabled(valid)
        self._hint.setProperty("tone", "muted" if valid else "error")
        self._hint.setText(
            f"Máximo {MAX_ALIAS_LENGTH} caracteres."
            if valid
            else "El alias no puede estar vacío."
        )
        repolish(self._hint)

    def _try_accept(self) -> None:
        try:
            normalize_alias(self._input.text())
        except ValueError:
            self._save.setEnabled(False)
            return
        self.accept()

    def alias(self) -> str:
        return normalize_alias(self._input.text())

    def show_for_result(self) -> str | None:
        return self.alias() if self.exec() == QDialog.DialogCode.Accepted else None
