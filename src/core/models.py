"""Domain models shared by the core services and the Qt UI.

The module is deliberately free of Qt and Windows imports so that it can be
unit-tested on any platform.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Mapping

MAX_ALIAS_LENGTH = 48
_MAC_CLEAN_RE = re.compile(r"[\s:.\-_]")
_MAC_VALID_RE = re.compile(r"^[0-9A-F]{12}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def utc_now_iso() -> str:
    """Return the current UTC timestamp in a compact, sortable ISO-8601 form."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_mac(value: str) -> str:
    """Normalise a Bluetooth address to ``AA:BB:CC:DD:EE:FF``.

    Accepts colon, dash, dot, underscore or whitespace separators and an
    optional ``0x`` prefix. Raises :class:`ValueError` for anything else.
    """

    if not isinstance(value, str):
        raise ValueError("La dirección MAC debe ser texto.")
    candidate = value.strip()
    if candidate.lower().startswith("0x"):
        candidate = candidate[2:]
    candidate = _MAC_CLEAN_RE.sub("", candidate).upper()
    if not _MAC_VALID_RE.fullmatch(candidate):
        raise ValueError(f"Dirección MAC no válida: {value!r}")
    return ":".join(candidate[i : i + 2] for i in range(0, 12, 2))


def mac_to_int(value: str) -> int:
    """Convert a MAC address into the 48-bit integer WinRT expects."""

    return int(normalize_mac(value).replace(":", ""), 16)


def normalize_alias(value: str, *, fallback: str = "") -> str:
    """Clean a user-facing alias (trim, collapse spaces, strip control chars)."""

    if not isinstance(value, str):
        raise ValueError("El alias debe ser texto.")
    cleaned = _CONTROL_CHARS_RE.sub(" ", value)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        cleaned = " ".join(_CONTROL_CHARS_RE.sub(" ", fallback).split())
    if not cleaned:
        raise ValueError("El alias no puede estar vacío.")
    if len(cleaned) > MAX_ALIAS_LENGTH:
        cleaned = cleaned[:MAX_ALIAS_LENGTH].rstrip()
    return cleaned


def clean_device_name(value: str, *, default: str = "Mando Bluetooth") -> str:
    """Clean a name reported by Windows/Bluetooth without raising on garbage."""

    if not isinstance(value, str):
        return default
    cleaned = " ".join(_CONTROL_CHARS_RE.sub(" ", value).split())
    return cleaned or default


class DeviceType(StrEnum):
    """Controller families recognised by Super Connect."""

    SWITCH_PRO = "switch_pro"
    DUALSHOCK4 = "dualshock4"
    DUALSENSE = "dualsense"
    PS4_CLONE = "ps4_clone"
    HYBRID = "hybrid"
    XBOX = "xbox"
    GENERIC = "generic"


class ConnectionProtocol(StrEnum):
    """Transport used to re-establish a pairing."""

    CLASSIC = "classic"
    BLE = "ble"
    AUTO = "auto"

    @property
    def label(self) -> str:
        return {
            ConnectionProtocol.CLASSIC: "Classic",
            ConnectionProtocol.BLE: "BLE",
            ConnectionProtocol.AUTO: "Auto",
        }[self]

    @property
    def full_label(self) -> str:
        return {
            ConnectionProtocol.CLASSIC: "Bluetooth Classic HID",
            ConnectionProtocol.BLE: "Bluetooth Low Energy (BLE)",
            ConnectionProtocol.AUTO: "Auto · Classic → BLE",
        }[self]

    @property
    def description(self) -> str:
        return {
            ConnectionProtocol.CLASSIC: (
                "Usa Bluetooth Classic HID. Es la ruta nativa de Switch Pro, "
                "DualShock 4, DualSense y clones PS4."
            ),
            ConnectionProtocol.BLE: (
                "Usa Bluetooth Low Energy. Ideal para mandos que solo se anuncian por BLE."
            ),
            ConnectionProtocol.AUTO: (
                "Intenta Classic HID primero y recurre a BLE si el mando no responde."
            ),
        }[self]


class ConnectionState(StrEnum):
    """Live state of a controller card."""

    READY = "ready"
    CLEANING = "cleaning"
    WAITING = "waiting"
    SEARCHING = "searching"
    PAIRING = "pairing"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"
    OFF = "off"
    ERROR = "error"

    @property
    def label(self) -> str:
        return {
            ConnectionState.READY: "Listo",
            ConnectionState.CLEANING: "Limpiando caché...",
            ConnectionState.WAITING: "Esperando pairing...",
            ConnectionState.SEARCHING: "Buscando mando en pairing...",
            ConnectionState.PAIRING: "Emparejando...",
            ConnectionState.CONNECTED: "Conectado",
            ConnectionState.DISCONNECTING: "Desconectando...",
            ConnectionState.OFF: "Apagado / Desconectado",
            ConnectionState.ERROR: "Error",
        }[self]

    @property
    def is_busy(self) -> bool:
        return self in {
            ConnectionState.CLEANING,
            ConnectionState.WAITING,
            ConnectionState.SEARCHING,
            ConnectionState.PAIRING,
            ConnectionState.DISCONNECTING,
        }


@dataclass(slots=True)
class ConnectionStatus:
    """Snapshot emitted while an operation progresses."""

    state: ConnectionState = ConnectionState.READY
    message: str = "Listo para reconectar"
    detail: str = ""
    updated_at: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        if not isinstance(self.state, ConnectionState):
            self.state = ConnectionState(self.state)
        self.message = str(self.message)
        self.detail = str(self.detail)

    @property
    def tooltip(self) -> str:
        if self.detail and self.detail != self.message:
            return f"{self.message}\n{self.detail}"
        return self.message


@dataclass(slots=True)
class ControllerProfile:
    """A controller saved by the user in ``config/controllers.json``."""

    id: str
    alias: str
    mac: str
    device_type: DeviceType
    protocol: ConnectionProtocol
    original_name: str = ""
    vendor_id: str | None = None
    product_id: str | None = None
    notes: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    last_connected_at: str | None = None

    def __post_init__(self) -> None:
        self.id = str(self.id).strip()
        if not self.id:
            raise ValueError("El identificador del mando no puede estar vacío.")
        self.alias = normalize_alias(self.alias)
        self.mac = normalize_mac(self.mac)
        if not isinstance(self.device_type, DeviceType):
            self.device_type = DeviceType(self.device_type)
        if not isinstance(self.protocol, ConnectionProtocol):
            self.protocol = ConnectionProtocol(self.protocol)
        self.original_name = clean_device_name(str(self.original_name), default="")
        self.vendor_id = _optional_hex_id(self.vendor_id, 4, "vendor_id")
        self.product_id = _optional_hex_id(self.product_id, 4, "product_id")
        self.notes = _CONTROL_CHARS_RE.sub(" ", str(self.notes)).strip()
        self.created_at = str(self.created_at or utc_now_iso())
        self.last_connected_at = (
            str(self.last_connected_at) if self.last_connected_at else None
        )

    @classmethod
    def create(
        cls,
        *,
        alias: str,
        mac: str,
        device_type: DeviceType,
        protocol: ConnectionProtocol,
        original_name: str = "",
        vendor_id: str | None = None,
        product_id: str | None = None,
        notes: str = "",
    ) -> "ControllerProfile":
        return cls(
            id=uuid.uuid4().hex,
            alias=alias,
            mac=mac,
            device_type=device_type,
            protocol=protocol,
            original_name=original_name,
            vendor_id=vendor_id,
            product_id=product_id,
            notes=notes,
        )

    def rename(self, alias: str) -> None:
        self.alias = normalize_alias(alias)

    def mark_connected(self) -> None:
        self.last_connected_at = utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "alias": self.alias,
            "mac": self.mac,
            "device_type": self.device_type.value,
            "protocol": self.protocol.value,
            "original_name": self.original_name,
            "vendor_id": self.vendor_id,
            "product_id": self.product_id,
            "notes": self.notes,
            "created_at": self.created_at,
            "last_connected_at": self.last_connected_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ControllerProfile":
        if not isinstance(data, Mapping):
            raise ValueError("Cada mando guardado debe ser un objeto JSON.")
        missing = [
            key for key in ("id", "alias", "mac", "device_type", "protocol") if key not in data
        ]
        if missing:
            raise ValueError(f"Faltan campos obligatorios: {', '.join(missing)}.")
        try:
            device_type = DeviceType(str(data["device_type"]))
        except ValueError as exc:
            raise ValueError(f"Tipo de mando desconocido: {data['device_type']!r}.") from exc
        try:
            protocol = ConnectionProtocol(str(data["protocol"]))
        except ValueError as exc:
            raise ValueError(f"Protocolo desconocido: {data['protocol']!r}.") from exc
        return cls(
            id=str(data["id"]),
            alias=str(data["alias"]),
            mac=str(data["mac"]),
            device_type=device_type,
            protocol=protocol,
            original_name=str(data.get("original_name") or ""),
            vendor_id=data.get("vendor_id"),
            product_id=data.get("product_id"),
            notes=str(data.get("notes") or ""),
            created_at=str(data.get("created_at") or utc_now_iso()),
            last_connected_at=(
                str(data["last_connected_at"]) if data.get("last_connected_at") else None
            ),
        )


def _optional_hex_id(value: object, length: int, field_name: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    if text.startswith("0X"):
        text = text[2:]
    if not text:
        return None
    if len(text) > length:
        text = text[-length:]
    if not re.fullmatch(rf"[0-9A-F]{{{length}}}", text):
        raise ValueError(f"{field_name} no válido: {value!r}")
    return text


@dataclass(slots=True)
class DiscoveredDevice:
    """A device found through Windows PnP, Classic inquiry or BLE scanning."""

    name: str
    mac: str
    protocol: ConnectionProtocol
    device_type: DeviceType
    source: str = "windows"
    paired: bool = False
    rssi: int | None = None
    vendor_id: str | None = None
    product_id: str | None = None
    node_count: int = 0

    def __post_init__(self) -> None:
        self.name = clean_device_name(self.name)
        self.mac = normalize_mac(self.mac)
        if not isinstance(self.protocol, ConnectionProtocol):
            self.protocol = ConnectionProtocol(self.protocol)
        if not isinstance(self.device_type, DeviceType):
            self.device_type = DeviceType(self.device_type)
        self.source = str(self.source or "windows")
        self.paired = bool(self.paired)
        self.vendor_id = _optional_hex_id(self.vendor_id, 4, "vendor_id")
        self.product_id = _optional_hex_id(self.product_id, 4, "product_id")

    @property
    def source_label(self) -> str:
        return {
            "windows": "Windows",
            "classic": "Classic",
            "ble": "BLE",
            "classic+ble": "Classic + BLE",
        }.get(self.source, self.source)


@dataclass(slots=True)
class ReconnectOutcome:
    """Final result of a reconnect or clean-cache operation."""

    success: bool
    state: ConnectionState
    message: str
    detail: str = ""
    method: str = ""
    removed_nodes: int = 0
    clean_only: bool = False


@dataclass(slots=True)
class DisconnectOutcome:
    """Final result of a power-off (ACL disconnect) operation."""

    success: bool
    state: ConnectionState
    message: str
    detail: str = ""
