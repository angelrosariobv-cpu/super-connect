"""Bluetooth orchestration: discovery, cache cleanup and re-pairing.

The public coroutines in :class:`BluetoothManager` are UI-agnostic. The Qt UI
runs them on dedicated worker threads with their own asyncio event loop, so a
slow inquiry or a Windows pairing prompt never blocks the interface.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from src.core import pnp_cleaner
from src.core.device_profiles import (
    NINTENDO_VID,
    PROFILE_ORDER,
    SONY_VID,
    detect_device_type,
    extract_vid_pid,
    recommended_protocol,
)
from src.core.models import (
    ConnectionProtocol,
    ConnectionState,
    ConnectionStatus,
    ControllerProfile,
    DeviceType,
    DisconnectOutcome,
    DiscoveredDevice,
    ReconnectOutcome,
    clean_device_name,
    mac_to_int,
    normalize_mac,
)
from src.core.pnp_cleaner import CacheCleanResult, PnpCleanerError

logger = logging.getLogger(__name__)

try:  # pragma: no cover - import paths are exercised on Windows in the test-suite
    from bleak import BleakScanner
except Exception as exc:  # pragma: no cover - optional at import time for tests
    BleakScanner = None  # type: ignore[assignment]
    _BLEAK_IMPORT_ERROR: BaseException | None = exc
else:
    _BLEAK_IMPORT_ERROR = None

try:  # pragma: no cover - WinRT is only available on Windows
    from winsdk.windows.devices.bluetooth import (
        BluetoothAdapter,
        BluetoothConnectionStatus,
        BluetoothDevice,
        BluetoothLEDevice,
    )
    from winsdk.windows.devices.enumeration import (
        DeviceInformation,
        DeviceInformationKind,
        DevicePairingKinds,
    )
except Exception as exc:  # pragma: no cover - allows importing modules on non-Windows
    BluetoothAdapter = None  # type: ignore[assignment]
    BluetoothConnectionStatus = None  # type: ignore[assignment]
    BluetoothDevice = None  # type: ignore[assignment]
    BluetoothLEDevice = None  # type: ignore[assignment]
    DeviceInformation = None  # type: ignore[assignment]
    DeviceInformationKind = None  # type: ignore[assignment]
    DevicePairingKinds = None  # type: ignore[assignment]
    _WINSDK_IMPORT_ERROR: BaseException | None = exc
else:
    _WINSDK_IMPORT_ERROR = None


class BluetoothManagerError(RuntimeError):
    """A user-presentable Bluetooth operation error."""


class BluetoothUnavailableError(BluetoothManagerError):
    """Raised when winsdk/bleak cannot be loaded in this environment."""


ProgressCallback = Callable[[ConnectionStatus], None]
DeviceCallback = Callable[[DiscoveredDevice], None]


@dataclass(slots=True)
class PairingCandidate:
    """A live device that matched a saved profile by MAC or by name."""

    name: str
    mac: str
    transport: str
    matched_by: str
    matched_value: str
    device_info: Any = None
    paired: bool = False
    rssi: int | None = None
    aep_id: str = ""
    owner_object: Any = None

    @property
    def match_description(self) -> str:
        if self.matched_by == "name":
            return f"nombre «{self.matched_value}»"
        return "MAC"


@dataclass(slots=True)
class PairAttemptResult:
    """Result of one live search + pairing round."""

    success: bool
    message: str
    detail: str = ""
    code: str = ""
    pairing_status: str = ""
    transport: str = ""
    matched_by: str = ""
    matched_value: str = ""
    candidate_mac: str = ""
    candidate_name: str = ""
    searched_transports: tuple[str, ...] = ()

    @property
    def match_description(self) -> str:
        if self.matched_by == "name":
            return f"nombre «{self.matched_value}»"
        if self.matched_by == "mac":
            return "MAC"
        return ""


_PRIMARY_NODE_RE = re.compile(
    r"^(BTHENUM|BTHLE)\\DEV_([0-9A-F]{2}(?:_?[0-9A-F]{2}){5})(?:\\|$)",
    re.IGNORECASE,
)
_COLON_MAC_AT_END_RE = re.compile(r"([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})$")
_HEX_ONLY_RE = re.compile(r"[^0-9A-F]")
_MATCH_KEY_RE = re.compile(r"[^a-z0-9]+")
_PLACEHOLDER_NAMES = frozenset({"mandobluetooth", "unknown", "desconocido"})

_SCAN_CLASSIC = "classic"
_SCAN_BLE = "ble"
_BLE_OPEN_RETRIES = 3

# Bluetooth Classic (BR/EDR) Association Endpoint protocol — the same query
# Windows Settings uses for "Add a device". Unlike the old pairing-state
# selector watcher, an AEP watcher on this protocol starts a real inquiry.
_CLASSIC_AEP_AQS = 'System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"'
_CLASSIC_AEP_PROPERTIES = [
    "System.Devices.Aep.DeviceAddress",
    "System.Devices.Aep.IsConnected",
]
_AEP_DEVICE_ADDRESS_PROPERTY = "System.Devices.Aep.DeviceAddress"
_DEFAULT_INQUIRY_FALLBACK_DELAY = 6.0
_DEFAULT_INQUIRY_TIMEOUT_MULTIPLIER = 4
_MAC_TOKEN_RE = re.compile(r"(?i)([0-9a-f]{2}(?:[:\-][0-9a-f]{2}){5})")
_MAC_TAIL_12HEX_RE = re.compile(r"(?i)([0-9a-f]{12})$")
_BRAND_KEYS: dict[str, tuple[str, ...]] = {
    "xbox": ("xbox",),
    "nintendo": ("nintendo", "switch", "joycon"),
    "playstation": ("playstation", "dualsense", "dualshock", "sony", "ps4", "ps5"),
}

# Win32 ACL disconnect (keeps the pairing/link key, just drops the active link).
IOCTL_BTH_DISCONNECT_DEVICE = 0x41000C
_ERROR_SUCCESS = 0
_ERROR_INVALID_HANDLE = 6
_ERROR_ACCESS_DENIED = 5
_ERROR_DEVICE_NOT_CONNECTED = 1167
_ERROR_NOT_FOUND = 1168
_DEFAULT_DISCONNECT_ATTEMPTS = 3
_DEFAULT_DISCONNECT_VERIFY_CHECKS = 2
_DEFAULT_DISCONNECT_CHECK_DELAY = 0.35


class BLUETOOTH_FIND_RADIO_PARAMS(ctypes.Structure):
    """Win32 ``BLUETOOTH_FIND_RADIO_PARAMS`` (single ``dwSize`` field)."""

    _fields_ = [("dwSize", ctypes.c_ulong)]

_PAIR_FAILURE_MESSAGES: dict[str, str] = {
    "AUTHENTICATION_TIMEOUT": (
        "El mando no respondió a tiempo. Mantenlo en modo pairing, cerca del PC, "
        "y vuelve a intentarlo."
    ),
    "AUTHENTICATION_FAILURE": (
        "Windows no pudo autenticar el mando. Vuelve a ponerlo en modo pairing y reintenta."
    ),
    "AUTHENTICATION_NOT_ALLOWED": (
        "El mando no permite autenticación en su estado actual. Comprueba que esté en modo pairing."
    ),
    "CONNECTION_REJECTED": (
        "El mando rechazó la conexión. Comprueba que no esté conectado a una consola u otro equipo."
    ),
    "ACCESS_DENIED": (
        "Windows denegó el acceso al emparejamiento. Ejecuta Super Connect como administrador."
    ),
    "NOT_READY_TO_PAIR": (
        "El mando aún no está listo para emparejarse. Espera unos segundos y vuelve a intentarlo."
    ),
    "PAIRING_CANCELED": "El emparejamiento se canceló antes de terminar.",
    "NO_SUPPORTED_PROFILES": "Windows no encontró un perfil HID compatible con este mando.",
    "PROTECTION_LEVEL_COULD_NOT_BE_MET": (
        "El mando no admite el nivel de seguridad que solicita Windows."
    ),
    "TOO_MANY_CONNECTIONS": (
        "Hay demasiadas conexiones Bluetooth activas. Desconecta otro dispositivo y reintenta."
    ),
    "HARDWARE_FAILURE": "El adaptador Bluetooth informó de un fallo de hardware.",
    "REMOTE_DEVICE_HAS_ASSOCIATION": (
        "El mando ya está asociado a otro equipo. Elimínalo allí o ponlo de nuevo en pairing."
    ),
    "FAILED": "Windows no completó el emparejamiento.",
}


def _require_winsdk() -> None:
    if _WINSDK_IMPORT_ERROR is not None or BluetoothDevice is None or BluetoothLEDevice is None:
        detail = f" ({_WINSDK_IMPORT_ERROR})" if _WINSDK_IMPORT_ERROR else ""
        raise BluetoothUnavailableError(
            "No se pudo cargar el módulo Bluetooth de Windows (winsdk). "
            f"Usa Python 3.11 o 3.12 en Windows 10/11 con winsdk instalado{detail}."
        )


def _require_bleak() -> None:
    if _BLEAK_IMPORT_ERROR is not None or BleakScanner is None:
        detail = f" ({_BLEAK_IMPORT_ERROR})" if _BLEAK_IMPORT_ERROR else ""
        raise BluetoothUnavailableError(
            f"No se pudo cargar bleak para el escaneo BLE{detail}."
        )


def _notify(
    callback: ProgressCallback | None,
    state: ConnectionState,
    message: str,
    detail: str = "",
) -> ConnectionStatus:
    status = ConnectionStatus(state=state, message=message, detail=detail)
    if callback is not None:
        try:
            callback(status)
        except Exception:  # pragma: no cover - a UI callback must never abort pairing
            logger.exception("El callback de progreso lanzó una excepción")
    return status


def _label_for(transport: str) -> str:
    return "Classic HID" if transport == _SCAN_CLASSIC else "BLE"


def _attempt_label(attempt: PairAttemptResult) -> str:
    if attempt.transport:
        return _label_for(attempt.transport)
    if attempt.searched_transports:
        return " + ".join(_label_for(item) for item in attempt.searched_transports)
    return "Bluetooth"


def _friendly_stage_exception(transport: str, exc: BaseException) -> str:
    label = _label_for(transport)
    text = str(exc).strip()
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) in {10060, 10061, 10065}:
        return f"Windows no pudo alcanzar el mando por {label}: está apagado o fuera de rango."
    if text:
        return f"Windows no pudo completar el emparejamiento {label}: {text}"
    return f"Windows no pudo completar el emparejamiento {label} ({type(exc).__name__})."


def _status_name(status: Any) -> str:
    name = getattr(status, "name", None)
    if name:
        return str(name).upper()
    text = str(status)
    return text.rsplit(".", 1)[-1].upper() if text else "UNKNOWN"


def _pair_status_message(result: Any) -> PairAttemptResult:
    status = getattr(result, "status", None)
    name = _status_name(status)
    detail = f"Custom pairing (CONFIRM_ONLY) status: {name}"
    if name in {"PAIRED", "ALREADY_PAIRED"}:
        if name == "PAIRED":
            return PairAttemptResult(
                True,
                "Emparejamiento completado.",
                detail=detail,
                code=name.lower(),
                pairing_status=name,
            )
        return PairAttemptResult(
            True,
            "Windows indica que el mando ya estaba emparejado.",
            detail=detail,
            code=name.lower(),
            pairing_status=name,
        )
    message = _PAIR_FAILURE_MESSAGES.get(
        name, "Windows no completó el emparejamiento (estado: %s)." % name
    )
    return PairAttemptResult(
        False,
        message,
        detail=detail,
        code=name.lower(),
        pairing_status=name,
    )


def _safe_close(device: Any) -> None:
    close = getattr(device, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # pragma: no cover - best effort cleanup
            pass


def _device_sort_key(device: DiscoveredDevice) -> tuple[int, str]:
    try:
        order = PROFILE_ORDER.index(device.device_type)
    except ValueError:
        order = len(PROFILE_ORDER)
    return order, device.name.casefold()


def _choose_vendor_hint(
    hints: Sequence[tuple[str | None, str | None]],
) -> tuple[str | None, str | None]:
    """Prefer first-party Sony/Nintendo VID/PID hints when several services exist."""

    for vid, pid in hints:
        if vid == SONY_VID and pid is not None:
            return vid, pid
    for vid, pid in hints:
        if vid == NINTENDO_VID and pid is not None:
            return vid, pid
    for vid, pid in hints:
        if vid is not None:
            return vid, pid
    return None, None


def parse_windows_bluetooth_records(
    records: Sequence[Mapping[str, Any]],
) -> list[DiscoveredDevice]:
    """Build controller candidates from ``Get-PnpDevice -Class Bluetooth`` rows.

    Only primary device nodes (``BTHENUM\\DEV_<MAC>`` / ``BTHLE\\DEV_<MAC>``)
    become entries. Service nodes are ignored as entries, but their VID/PID
    hints are attached to the matching MAC to tell genuine Sony/Nintendo
    controllers apart from third-party clones.
    """

    primary_transports: dict[str, set[str]] = {}
    primary_names: dict[str, list[str]] = {}
    primary_node_counts: dict[str, int] = {}
    hints: dict[str, list[tuple[str | None, str | None]]] = {}

    for record in records:
        if not isinstance(record, Mapping):
            continue
        instance_id = str(record.get("InstanceId") or "").strip()
        if not instance_id:
            continue
        match = _PRIMARY_NODE_RE.match(instance_id)
        if not match:
            continue
        prefix = match.group(1).upper()
        transport = _SCAN_BLE if prefix.startswith("BTHLE") else _SCAN_CLASSIC
        try:
            mac = normalize_mac(match.group(2).replace("_", ""))
        except ValueError:
            continue
        primary_transports.setdefault(mac, set()).add(transport)
        primary_node_counts[mac] = primary_node_counts.get(mac, 0) + 1
        friendly = clean_device_name(str(record.get("FriendlyName") or ""), default="")
        if friendly:
            primary_names.setdefault(mac, []).append(friendly)

    if not primary_transports:
        return []

    # Second pass: collect VID/PID hints from service instances for known MACs.
    compact_macs = {mac: mac.replace(":", "") for mac in primary_transports}
    for record in records:
        if not isinstance(record, Mapping):
            continue
        instance_id = str(record.get("InstanceId") or "").strip()
        if not instance_id or _PRIMARY_NODE_RE.match(instance_id):
            continue
        vid, pid = extract_vid_pid(instance_id)
        if vid is None and pid is None:
            continue
        compact_id = _HEX_ONLY_RE.sub("", instance_id.upper())
        for mac, compact in compact_macs.items():
            if compact in compact_id:
                hints.setdefault(mac, []).append((vid, pid))
                break

    devices: list[DiscoveredDevice] = []
    for mac, transports in primary_transports.items():
        names = primary_names.get(mac, [])
        name = max(names, key=len) if names else "Mando Bluetooth"
        vendor_id, product_id = _choose_vendor_hint(hints.get(mac, []))
        both = len(transports) >= 2
        hint_protocol = (
            ConnectionProtocol.AUTO
            if both
            else (ConnectionProtocol.BLE if transports == {_SCAN_BLE} else ConnectionProtocol.CLASSIC)
        )
        device_type = detect_device_type(
            name,
            vendor_id,
            product_id,
            hint_protocol,
            both_transports=both,
        )
        if both and device_type in {DeviceType.GENERIC, DeviceType.PS4_CLONE}:
            device_type = DeviceType.HYBRID
        protocol = recommended_protocol(device_type, transports)
        devices.append(
            DiscoveredDevice(
                name=name,
                mac=mac,
                protocol=protocol,
                device_type=device_type,
                source="windows",
                paired=True,
                vendor_id=vendor_id,
                product_id=product_id,
                node_count=primary_node_counts.get(mac, 1),
            )
        )
    devices.sort(key=_device_sort_key)
    return devices


def _extract_mac_from_aep_id(identifier: str) -> str:
    """Extract the device MAC from an AEP id like ``Bluetooth#Bluetooth<radio>-<mac>``.

    Accepts ``:`` or ``-`` separators and a trailing 12-hex-digit token.
    """

    text = str(identifier or "").strip()
    tail = _MAC_TAIL_12HEX_RE.search(text)
    if tail:
        try:
            return normalize_mac(tail.group(1))
        except ValueError:
            pass
    matches = _MAC_TOKEN_RE.findall(text)
    if matches:
        try:
            return normalize_mac(matches[-1])
        except ValueError:
            pass
    return ""


def _extract_mac_from_id(identifier: str) -> str:
    return _extract_mac_from_aep_id(identifier)


def _mac_from_aep_property_value(value: Any) -> str:
    """Best-effort extraction of ``System.Devices.Aep.DeviceAddress`` values.

    Depending on the winsdk/WinRT projection the property is a plain string,
    a number, or an opaque boxed ``Object``. Opaque objects are ignored here
    and the caller falls back to the MAC embedded in ``DeviceInformation.id``.
    """

    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, int):
        if not value:
            return ""
        return normalize_mac(f"{value & 0xFFFFFFFFFFFF:012X}")
    if isinstance(value, str):
        matches = _MAC_TOKEN_RE.findall(value)
        if matches:
            try:
                return normalize_mac(matches[-1])
            except ValueError:
                pass
        tail = _MAC_TAIL_12HEX_RE.search(value.strip())
        if tail:
            try:
                return normalize_mac(tail.group(1))
            except ValueError:
                pass
        return ""
    for attribute in ("string", "value", "String", "Value"):
        try:
            candidate = getattr(value, attribute)
        except Exception:
            continue
        if candidate is None or candidate is value:
            continue
        if callable(candidate):
            try:
                candidate = candidate()
            except Exception:
                continue
        if isinstance(candidate, (str, int)):
            extracted = _mac_from_aep_property_value(candidate)
            if extracted:
                return extracted
    return ""


def _extract_aep_mac(info: Any) -> str:
    """Read the real MAC from AEP properties or the AEP id as fallback."""

    properties = getattr(info, "properties", None)
    if properties is not None:
        raw_value: Any = None
        try:
            getter = getattr(properties, "get", None)
            raw_value = getter(_AEP_DEVICE_ADDRESS_PROPERTY) if callable(getter) else None
        except Exception:
            raw_value = None
        if raw_value is None:
            try:
                raw_value = properties[_AEP_DEVICE_ADDRESS_PROPERTY]
            except Exception:
                raw_value = None
        mac = _mac_from_aep_property_value(raw_value)
        if mac:
            return mac
    return _extract_mac_from_aep_id(str(getattr(info, "id", "") or ""))


def _parse_watcher_info(info: Any) -> tuple[str, str, bool] | None:
    """Extract (name, mac, paired) from a WinRT AEP DeviceInformation object."""

    mac = _extract_mac_from_id(str(getattr(info, "id", "") or ""))
    if not mac:
        return None
    name = clean_device_name(str(getattr(info, "name", "") or ""), default="")
    if not name:
        return None
    paired = False
    pairing = getattr(info, "pairing", None)
    if pairing is not None:
        try:
            paired = bool(pairing.is_paired)
        except Exception:
            paired = False
    return name, mac, paired


def _match_key(value: str) -> str:
    """Canonical comparison key: case/punctuation/separator insensitive."""

    return _MATCH_KEY_RE.sub("", (value or "").casefold())


def profile_match_names(profile: ControllerProfile) -> list[str]:
    """Names that identify the saved controller during a live pairing scan.

    Both the original Windows/Bluetooth name and the user's alias are accepted
    (the alias matters for legacy profiles without ``original_name``). Empty,
    very short and placeholder names are ignored.
    """

    names: list[str] = []
    seen_keys: set[str] = set()
    for raw in (profile.original_name, profile.alias):
        cleaned = " ".join((raw or "").split())
        key = _match_key(cleaned)
        if len(key) < 3 or key in _PLACEHOLDER_NAMES or key in seen_keys:
            continue
        seen_keys.add(key)
        names.append(cleaned)
    return names


def match_device_identity(
    profile: ControllerProfile,
    *,
    name: str = "",
    mac: str = "",
) -> tuple[str, str] | None:
    """Return ``("mac", mac)`` or ``("name", target_name)`` for a candidate.

    The saved MAC is compared without separators (``:``, ``-``, etc. are
    normalised). If it does not match, the live device name is compared
    case/punctuation-insensitively against the profile's original name and
    alias. This covers hybrids that rotate or mask their address in pairing
    mode.
    """

    if mac:
        try:
            if normalize_mac(mac) == profile.mac:
                return "mac", profile.mac
        except ValueError:
            pass
    candidate_key = _match_key(name)
    if candidate_key:
        for target in profile_match_names(profile):
            if _match_key(target) == candidate_key:
                return "name", target
    return None


def _brands_for_key(key: str) -> set[str]:
    return {
        brand
        for brand, markers in _BRAND_KEYS.items()
        if any(marker in key for marker in markers)
    }


def match_aep_device_identity(
    profile: ControllerProfile,
    *,
    name: str = "",
    mac: str = "",
) -> tuple[str, str] | None:
    """Flexible Classic AEP match: saved MAC, contained name, or Pro Controller.

    AEP names can carry suffixes such as ``(Bluetooth)`` and Windows often
    reports ``Pro Controller`` while the saved alias is ``Switch Pro``. The
    candidate name is compared case/punctuation-insensitively as a substring
    of the saved names (and vice versa), rejecting conflicting Xbox /
    PlayStation / Nintendo brands. ``Pro Controller`` is accepted as a virtual
    match for Switch Pro and hybrid profiles.
    """

    if mac:
        try:
            if normalize_mac(mac) == profile.mac:
                return "mac", profile.mac
        except ValueError:
            pass
    candidate_key = _match_key(name)
    if not candidate_key:
        return None
    candidate_brands = _brands_for_key(candidate_key)
    for target in profile_match_names(profile):
        target_key = _match_key(target)
        if not target_key:
            continue
        target_brands = _brands_for_key(target_key)
        if candidate_brands and not (candidate_brands & target_brands):
            continue
        if (
            candidate_key == target_key
            or (len(target_key) >= 4 and target_key in candidate_key)
            or (len(candidate_key) >= 4 and candidate_key in target_key)
        ):
            return "name", target
    if "procontroller" in candidate_key and profile.device_type in {
        DeviceType.SWITCH_PRO,
        DeviceType.HYBRID,
    }:
        return "name", "Pro Controller"
    return None


def _candidate_from_aep_info(
    profile: ControllerProfile,
    info: Any,
    transport: str = _SCAN_CLASSIC,
) -> PairingCandidate | None:
    """Build a Classic candidate from an active AEP ``DeviceInformation``."""

    raw_name = str(getattr(info, "name", "") or "")
    name = clean_device_name(raw_name, default="")
    mac = _extract_aep_mac(info)
    match = match_aep_device_identity(profile, name=raw_name, mac=mac)
    if match is None:
        return None
    paired = False
    pairing = getattr(info, "pairing", None)
    if pairing is not None:
        try:
            paired = bool(pairing.is_paired)
        except Exception:
            paired = False
    return PairingCandidate(
        name=name or profile.alias,
        mac=mac,
        transport=transport,
        matched_by=match[0],
        matched_value=match[1],
        device_info=info,
        paired=paired,
    )


def _create_aep_watcher(aqs_filter: str, properties: Sequence[str], kind: Any) -> Any:
    """Create an AEP watcher across winsdk binding variants."""

    if DeviceInformation is None:
        return None
    long_name = getattr(
        DeviceInformation,
        "create_watcher_aqs_filter_and_additional_properties_and_kind",
        None,
    )
    if callable(long_name):
        return long_name(aqs_filter, list(properties), kind)
    return DeviceInformation.create_watcher(aqs_filter, list(properties), kind)


def _win32_last_error() -> int:
    return int(ctypes.get_last_error())


def _format_win32_error(error_code: int) -> str:
    if not error_code:
        return ""
    try:
        return ctypes.FormatError(error_code).strip()
    except Exception:
        return ""


def _as_find_handle(find_handle: Any) -> Any:
    if isinstance(find_handle, int):
        return ctypes.c_void_p(find_handle)
    return find_handle


def _load_bluetooth_disconnect_api() -> tuple[Any, Any]:
    """Load and type the Win32 radio/IOCTL entry points used for power-off."""

    if os.name != "nt":
        raise OSError("La API Win32 de Bluetooth solo existe en Windows.")
    bthprops = ctypes.WinDLL("bthprops.cpl", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    find_first = bthprops.BluetoothFindFirstRadio
    find_first.argtypes = [
        ctypes.POINTER(BLUETOOTH_FIND_RADIO_PARAMS),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    find_first.restype = ctypes.c_void_p
    find_next = bthprops.BluetoothFindNextRadio
    find_next.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    find_next.restype = ctypes.c_int
    find_close = bthprops.BluetoothFindRadioClose
    find_close.argtypes = [ctypes.c_void_p]
    find_close.restype = ctypes.c_int

    device_io_control = kernel32.DeviceIoControl
    device_io_control.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.c_void_p,
    ]
    device_io_control.restype = ctypes.c_int
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int
    return bthprops, kernel32


def disconnect_controller(mac_address: str) -> tuple[bool, str]:
    """Cut the active Bluetooth ACL link without deleting the pairing.

    Opens every local radio with ``BluetoothFindFirstRadio`` and sends
    ``IOCTL_BTH_DISCONNECT_DEVICE`` (``0x41000C``) through
    ``kernel32.DeviceIoControl`` with the controller's ``BLUETOOTH_ADDRESS``
    (``c_ulonglong``) as the 8-byte input buffer. PS4, PS5 and Switch Pro pads
    suspend/power off by themselves when the ACL link drops, without Steam
    seeing a PS-button press and without losing their pairing.

    Returns ``(success, human_message)``. An already disconnected controller
    (``ERROR_DEVICE_NOT_CONNECTED``/``ERROR_NOT_FOUND``) is treated as a
    successful no-op so the UI can show the "Apagado / Desconectado" state.
    """

    try:
        normalized = normalize_mac(mac_address)
    except ValueError as exc:
        return False, str(exc)
    if os.name != "nt":
        return False, "La desconexión Bluetooth solo está disponible en Windows."

    address = pnp_cleaner.BLUETOOTH_ADDRESS()
    address.ullLong = int(normalized.replace(":", ""), 16)
    try:
        bthprops, kernel32 = _load_bluetooth_disconnect_api()
    except Exception as exc:
        return False, f"No se pudo cargar la API Bluetooth de Windows: {exc}"

    params = BLUETOOTH_FIND_RADIO_PARAMS()
    params.dwSize = ctypes.sizeof(params)
    radio = ctypes.c_void_p()
    try:
        find_handle = bthprops.BluetoothFindFirstRadio(
            ctypes.byref(params), ctypes.byref(radio)
        )
    except Exception as exc:
        return False, f"No se pudo abrir el adaptador Bluetooth: {exc}"
    if not find_handle:
        error_code = _win32_last_error()
        detail = (
            f" (código Win32 {error_code}: {_format_win32_error(error_code)})"
            if error_code
            else ""
        )
        return False, f"No se encontró ningún adaptador Bluetooth activo{detail}."

    last_error = _ERROR_SUCCESS
    disconnected = False
    try:
        while True:
            returned = ctypes.c_ulong(0)
            try:
                ctypes.set_last_error(0)
            except Exception:
                pass
            ok = bool(
                kernel32.DeviceIoControl(
                    radio,
                    IOCTL_BTH_DISCONNECT_DEVICE,
                    ctypes.byref(address),
                    ctypes.sizeof(address),
                    None,
                    0,
                    ctypes.byref(returned),
                    None,
                )
            )
            if ok:
                disconnected = True
                break
            last_error = _win32_last_error()
            try:
                kernel32.CloseHandle(radio)
            except Exception:
                pass
            radio = ctypes.c_void_p()
            try:
                has_next = bool(
                    bthprops.BluetoothFindNextRadio(
                        _as_find_handle(find_handle), ctypes.byref(radio)
                    )
                )
            except Exception:
                has_next = False
            if not has_next:
                break
    except Exception as exc:
        return False, f"No se pudo enviar IOCTL_BTH_DISCONNECT_DEVICE al adaptador Bluetooth: {exc}"
    finally:
        if radio.value:
            try:
                kernel32.CloseHandle(radio)
            except Exception:
                pass
        try:
            bthprops.BluetoothFindRadioClose(_as_find_handle(find_handle))
        except Exception:
            pass

    if disconnected:
        logger.info("ACL desconectada para %s mediante IOCTL_BTH_DISCONNECT_DEVICE.", normalized)
        return True, (
            "Enlace Bluetooth cortado. El mando entrará en suspensión o se apagará automáticamente."
        )
    if last_error in {_ERROR_DEVICE_NOT_CONNECTED, _ERROR_NOT_FOUND}:
        logger.info("El mando %s ya estaba desconectado (código Win32 %d).", normalized, last_error)
        return True, "El mando ya estaba desconectado o fuera de alcance."
    if last_error == _ERROR_INVALID_HANDLE:
        return False, (
            "Windows devolvió un handle de Bluetooth no válido. Reinicia Bluetooth o el "
            "adaptador y vuelve a intentarlo."
        )
    if last_error == _ERROR_ACCESS_DENIED:
        return False, (
            "Windows denegó el acceso al adaptador Bluetooth. Ejecuta Super Connect como administrador."
        )
    human = _format_win32_error(last_error)
    detail = f"código Win32 {last_error}" + (f": {human}" if human else "")
    logger.warning("IOCTL_BTH_DISCONNECT_DEVICE falló para %s (%s).", normalized, detail)
    return False, f"No se pudo desconectar el mando ({detail})."


def _candidate_from_watcher_info(
    profile: ControllerProfile,
    info: Any,
    transport: str = _SCAN_CLASSIC,
) -> PairingCandidate | None:
    """Build a candidate from a WinRT DeviceInformation delivered by a watcher."""

    raw_name = str(getattr(info, "name", "") or "")
    name = clean_device_name(raw_name, default="")
    raw_mac = _extract_mac_from_id(str(getattr(info, "id", "") or ""))
    match = match_device_identity(profile, name=raw_name, mac=raw_mac)
    if match is None:
        return None
    mac = ""
    if raw_mac:
        try:
            mac = normalize_mac(raw_mac)
        except ValueError:
            mac = ""
    paired = False
    pairing = getattr(info, "pairing", None)
    if pairing is not None:
        try:
            paired = bool(pairing.is_paired)
        except Exception:
            paired = False
    return PairingCandidate(
        name=name or profile.alias,
        mac=mac,
        transport=transport,
        matched_by=match[0],
        matched_value=match[1],
        device_info=info,
        paired=paired,
    )


def _candidate_from_ble_detection(
    profile: ControllerProfile,
    device: Any,
    advertisement: Any,
) -> PairingCandidate | None:
    """Build a BLE candidate from a BleakScanner detection callback."""

    raw_name = getattr(device, "name", None) or getattr(advertisement, "local_name", None) or ""
    raw_address = str(getattr(device, "address", "") or "")
    match = match_device_identity(profile, name=str(raw_name), mac=raw_address)
    if match is None:
        return None
    try:
        mac = normalize_mac(raw_address)
    except ValueError:
        # A BLE candidate needs its live address to be opened for pairing.
        return None
    rssi_value = getattr(advertisement, "rssi", None)
    if rssi_value is None:
        rssi_value = getattr(device, "rssi", None)
    try:
        rssi = int(rssi_value) if rssi_value is not None else None
    except (TypeError, ValueError):
        rssi = None
    name = clean_device_name(str(raw_name), default=profile.alias)
    return PairingCandidate(
        name=name,
        mac=mac,
        transport=_SCAN_BLE,
        matched_by=match[0],
        matched_value=match[1],
        device_info=None,
        paired=False,
        rssi=rssi,
    )


class BluetoothManager:
    """High-level Bluetooth operations consumed by the UI workers."""

    def __init__(
        self,
        *,
        lookup_timeout: float = 8.0,
        classic_timeout: float = 26.0,
        ble_timeout: float = 26.0,
        search_timeout: float = 14.0,
        unpair_timeout: float = 6.0,
        pair_retry_delay: float = 0.35,
        inquiry_fallback_delay: float = _DEFAULT_INQUIRY_FALLBACK_DELAY,
        inquiry_timeout_multiplier: int = _DEFAULT_INQUIRY_TIMEOUT_MULTIPLIER,
        disconnect_attempts: int = _DEFAULT_DISCONNECT_ATTEMPTS,
        disconnect_verify_checks: int = _DEFAULT_DISCONNECT_VERIFY_CHECKS,
        disconnect_check_delay: float = _DEFAULT_DISCONNECT_CHECK_DELAY,
    ) -> None:
        self._lookup_timeout = max(0.1, float(lookup_timeout))
        self._classic_timeout = max(0.1, float(classic_timeout))
        self._ble_timeout = max(0.1, float(ble_timeout))
        self._search_timeout = max(0.05, float(search_timeout))
        self._unpair_timeout = max(0.1, float(unpair_timeout))
        self._pair_retry_delay = max(0.0, float(pair_retry_delay))
        self._inquiry_fallback_delay = max(0.0, float(inquiry_fallback_delay))
        self._inquiry_timeout_multiplier = max(1, min(48, int(inquiry_timeout_multiplier)))
        self._disconnect_attempts = max(1, min(10, int(disconnect_attempts)))
        self._disconnect_verify_checks = max(1, min(10, int(disconnect_verify_checks)))
        self._disconnect_check_delay = max(0.0, float(disconnect_check_delay))
        self._op_lock = threading.Lock()

    # ------------------------------------------------------------------ listing
    async def list_windows_paired(self) -> list[DiscoveredDevice]:
        """Read controllers already known to Windows via PowerShell/PnP."""

        try:
            records = await asyncio.to_thread(pnp_cleaner.list_bluetooth_pnp_records)
        except PnpCleanerError as exc:
            raise BluetoothManagerError(
                f"No se pudo consultar el Administrador de dispositivos: {exc}"
            ) from exc
        return parse_windows_bluetooth_records(records)

    # ----------------------------------------------------------------- scanning
    async def scan_pairing(
        self,
        duration: float = 12.0,
        on_device: DeviceCallback | None = None,
    ) -> list[DiscoveredDevice]:
        """Actively scan for pairable controllers over Classic inquiry + BLE.

        Results stream through ``on_device`` as soon as they are found. If the
        same MAC is seen on both transports it is re-emitted as a hybrid.
        """

        _require_winsdk()
        _require_bleak()
        duration = max(1.0, float(duration))

        state_lock = threading.RLock()
        found: dict[str, DiscoveredDevice] = {}
        transports_seen: dict[str, set[str]] = {}

        def add_candidate(
            name: str,
            address: str,
            transport: str,
            *,
            rssi: int | None = None,
            paired: bool = False,
        ) -> None:
            try:
                mac = normalize_mac(address)
            except ValueError:
                return
            cleaned = clean_device_name(name, default="")
            if not cleaned:
                return
            with state_lock:
                seen = transports_seen.setdefault(mac, set())
                seen.add(transport)
                previous = found.get(mac)
                chosen_name = cleaned
                if previous is not None and len(previous.name) >= len(cleaned):
                    chosen_name = previous.name
                both = len(seen) >= 2
                if both:
                    hint_protocol = ConnectionProtocol.AUTO
                elif transport == _SCAN_BLE:
                    hint_protocol = ConnectionProtocol.BLE
                else:
                    hint_protocol = ConnectionProtocol.CLASSIC
                device_type = detect_device_type(chosen_name, protocol=hint_protocol, both_transports=both)
                if both and device_type in {DeviceType.GENERIC, DeviceType.PS4_CLONE}:
                    device_type = DeviceType.HYBRID
                protocol = recommended_protocol(device_type, seen)
                device = DiscoveredDevice(
                    name=chosen_name,
                    mac=mac,
                    protocol=protocol,
                    device_type=device_type,
                    source="classic+ble" if both else transport,
                    paired=paired or (previous.paired if previous else False),
                    rssi=rssi if rssi is not None else (previous.rssi if previous else None),
                    node_count=1,
                )
                found[mac] = device
            if on_device is not None:
                try:
                    on_device(device)
                except Exception:  # pragma: no cover - UI callback must not break scanning
                    logger.exception("El callback de escaneo lanzó una excepción")

        tasks = [
            asyncio.create_task(self._scan_ble(duration, add_candidate)),
            asyncio.create_task(self._scan_classic(duration, add_candidate)),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        errors = [item for item in results if isinstance(item, BaseException)]
        if len(errors) == len(tasks):
            detail = " / ".join(f"{type(item).__name__}: {item}" for item in errors)
            raise BluetoothManagerError(f"No se pudo iniciar el escaneo Bluetooth: {detail}")
        if errors:
            for item in errors:
                logger.warning("Un transporte de escaneo falló: %s", item)
        with state_lock:
            devices = list(found.values())
        devices.sort(key=_device_sort_key)
        return devices

    async def _scan_ble(self, duration: float, add_candidate: Callable[..., None]) -> None:
        _require_bleak()

        def on_detection(device: Any, advertisement: Any) -> None:
            try:
                name = getattr(device, "name", None) or getattr(advertisement, "local_name", None)
                address = getattr(device, "address", "")
                rssi_value = getattr(advertisement, "rssi", None)
                if rssi_value is None:
                    rssi_value = getattr(device, "rssi", None)
                rssi = int(rssi_value) if rssi_value is not None else None
                add_candidate(str(name or ""), str(address), _SCAN_BLE, rssi=rssi)
            except Exception:  # pragma: no cover - advertisements can be malformed
                logger.debug("Anuncio BLE ignorado por formato inesperado", exc_info=True)

        scanner = BleakScanner(detection_callback=on_detection, scanning_mode="active")
        await scanner.start()
        try:
            await asyncio.sleep(duration)
        finally:
            await scanner.stop()

    async def _scan_classic(self, duration: float, add_candidate: Callable[..., None]) -> None:
        """Discover Classic BR/EDR devices with the active AEP inquiry watcher."""

        _require_winsdk()
        assert DeviceInformationKind is not None
        watcher = _create_aep_watcher(
            _CLASSIC_AEP_AQS,
            _CLASSIC_AEP_PROPERTIES,
            DeviceInformationKind.ASSOCIATION_ENDPOINT,
        )
        if watcher is None:
            raise BluetoothManagerError(
                "Windows no pudo crear el observador AEP de descubrimiento Classic."
            )

        def on_added(_watcher: Any, info: Any) -> None:
            try:
                name = clean_device_name(str(getattr(info, "name", "") or ""), default="")
                mac = _extract_aep_mac(info)
                if not name or not mac:
                    return
                paired = False
                pairing = getattr(info, "pairing", None)
                if pairing is not None:
                    try:
                        paired = bool(pairing.is_paired)
                    except Exception:
                        paired = False
                add_candidate(name, mac, _SCAN_CLASSIC, paired=paired)
            except Exception:  # pragma: no cover - watcher events are best effort
                logger.debug("Evento AEP Classic ignorado por formato inesperado", exc_info=True)

        handlers = [on_added]
        fallback_task: asyncio.Task[Any] | None = None
        try:
            watcher.add_added(on_added)
            watcher.start()
            if self._inquiry_fallback_delay < max(0.0, duration - 0.5):
                fallback_task = asyncio.create_task(
                    self._scan_classic_inquiry_fallback(duration, add_candidate)
                )
            await asyncio.sleep(duration)
        finally:
            if fallback_task is not None:
                fallback_task.cancel()
                await asyncio.gather(fallback_task, return_exceptions=True)
            try:
                watcher.stop()
            except Exception:
                pass
            await asyncio.sleep(0.15)
        _ = handlers  # keep callback references alive until the watcher stops

    async def _scan_classic_inquiry_fallback(
        self,
        duration: float,
        add_candidate: Callable[..., None],
    ) -> None:
        await asyncio.sleep(self._inquiry_fallback_delay)
        if self._inquiry_fallback_delay >= max(0.0, duration - 0.5):
            return
        try:
            devices = await asyncio.to_thread(
                pnp_cleaner.inquiry_classic_devices,
                timeout_multiplier=self._inquiry_timeout_multiplier,
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            logger.warning("Fallback de inquiry Win32 para registro falló: %s", exc)
            return
        for device in devices:
            if device.name and device.mac:
                add_candidate(device.name, device.mac, _SCAN_CLASSIC, paired=device.remembered)

    # ---------------------------------------------------------------- pairing
    async def reconnect(
        self,
        profile: ControllerProfile,
        on_progress: ProgressCallback | None = None,
        *,
        clean_only: bool = False,
    ) -> ReconnectOutcome:
        """Clean ghost PnP nodes and re-pair ``profile`` in one operation.

        The pair is attempted under a process-wide lock so queued or double
        clicked operations never fight over the same Bluetooth radio.
        """

        if not clean_only:
            try:
                _require_winsdk()
            except BluetoothUnavailableError as exc:
                message = "El módulo Bluetooth de Windows no está disponible."
                _notify(on_progress, ConnectionState.ERROR, message, str(exc))
                return ReconnectOutcome(False, ConnectionState.ERROR, message, detail=str(exc))

        with self._op_lock:
            if clean_only:
                return await self._run_clean_only(profile, on_progress)
            return await self._run_reconnect(profile, on_progress)

    async def power_off(
        self,
        profile: ControllerProfile,
        on_progress: ProgressCallback | None = None,
    ) -> DisconnectOutcome:
        """Disconnect the controller's active ACL link without unpairing it.

        Sends ``IOCTL_BTH_DISCONNECT_DEVICE`` and then verifies with WinRT that
        the link is really down. DualSense controllers can briefly auto-reconnect;
        in that case the IOCTL is retried (up to ``disconnect_attempts``) so the
        card never reports "Apagado" while the controller is still connected.
        """

        alias = profile.alias
        _notify(
            on_progress,
            ConnectionState.DISCONNECTING,
            "Desconectando...",
            f"Cortando el enlace Bluetooth de «{alias}» (el emparejamiento se conserva)…",
        )
        message = ""
        ok = False
        still_connected = False
        attempts_used = 0
        for attempt in range(1, self._disconnect_attempts + 1):
            attempts_used = attempt
            try:
                with self._op_lock:
                    ok, message = await asyncio.to_thread(disconnect_controller, profile.mac)
            except Exception as exc:
                message = f"No se pudo desconectar «{alias}»."
                detail = f"{type(exc).__name__}: {exc}"
                _notify(on_progress, ConnectionState.ERROR, message, detail)
                return DisconnectOutcome(False, ConnectionState.ERROR, message, detail)
            if not ok:
                break
            still_connected = False
            for _check in range(self._disconnect_verify_checks):
                if self._disconnect_check_delay > 0:
                    await asyncio.sleep(self._disconnect_check_delay)
                if await self._bluetooth_connection_active(profile.mac):
                    still_connected = True
                    break
            if not still_connected:
                break
            if attempt < self._disconnect_attempts:
                logger.warning(
                    "«%s» sigue conectado tras el intento %d; reintentando IOCTL_BTH_DISCONNECT_DEVICE…",
                    alias,
                    attempt,
                )
                _notify(
                    on_progress,
                    ConnectionState.DISCONNECTING,
                    "Desconectando...",
                    (
                        f"El enlace de «{alias}» sigue activo; reintentando desconexión "
                        f"({attempt + 1}/{self._disconnect_attempts})…"
                    ),
                )

        if ok and not still_connected:
            logger.info("Mando %s apagado/desconectado (intentos=%d): %s", alias, attempts_used, message)
            detail = f"{message} Emparejamiento conservado."
            if attempts_used > 1:
                detail += f" (Enlace cortado tras {attempts_used} intentos)."
            _notify(on_progress, ConnectionState.OFF, "Apagado / Desconectado", detail)
            return DisconnectOutcome(True, ConnectionState.OFF, message, detail=detail)
        if ok and still_connected:
            failure_message = (
                f"«{alias}» sigue conectado tras {attempts_used} intento(s) de desconexión."
            )
            detail = (
                "IOCTL_BTH_DISCONNECT_DEVICE devolvió éxito, pero Windows sigue viendo el enlace "
                "activo. El mando pudo reconectarse solo (habitual en DualSense si sigue encendido) "
                "o Steam/DS4Windows lo está reabriendo. Cierra esos programas y reintenta, o "
                "desactiva Bluetooth manualmente."
            )
            logger.warning("Power-off no confirmado para %s: %s", alias, detail)
            _notify(on_progress, ConnectionState.ERROR, failure_message, detail)
            return DisconnectOutcome(False, ConnectionState.ERROR, failure_message, detail)
        _notify(
            on_progress,
            ConnectionState.ERROR,
            message,
            f"IOCTL_BTH_DISCONNECT_DEVICE ({profile.mac}): {message}",
        )
        return DisconnectOutcome(False, ConnectionState.ERROR, message, detail=message)

    async def _bluetooth_connection_active(self, mac: str) -> bool:
        """Return True only when WinRT reports the Classic link as connected."""

        if BluetoothDevice is None or BluetoothConnectionStatus is None:
            return False
        device: Any = None
        try:
            device = await asyncio.wait_for(
                BluetoothDevice.from_bluetooth_address_async(mac_to_int(mac)),
                timeout=min(self._lookup_timeout, 2.0),
            )
            if device is None:
                return False
            try:
                return bool(device.connection_status == BluetoothConnectionStatus.CONNECTED)
            except Exception:
                return False
        except Exception:
            return False
        finally:
            _safe_close(device)

    async def _run_clean_only(
        self,
        profile: ControllerProfile,
        on_progress: ProgressCallback | None,
    ) -> ReconnectOutcome:
        alias = profile.alias
        _notify(
            on_progress,
            ConnectionState.CLEANING,
            "Limpiando caché...",
            f"Desemparejando «{alias}» y buscando nodos PnP fantasma…",
        )
        cache, error_detail = await self._cleanup_nodes(profile)
        if cache is None:
            message = f"No se pudo consultar la caché PnP de «{alias}»."
            _notify(on_progress, ConnectionState.ERROR, message, error_detail)
            return ReconnectOutcome(False, ConnectionState.ERROR, message, detail=error_detail)

        if cache.failed and not cache.removed:
            message, detail = self._cleanup_failure(profile, cache)
            _notify(on_progress, ConnectionState.ERROR, message, detail)
            return ReconnectOutcome(
                False,
                ConnectionState.ERROR,
                message,
                detail=detail,
                removed_nodes=cache.removed_count,
                clean_only=True,
            )

        summary = cache.summary_message()
        detail = f"{summary} La caché está lista para un nuevo emparejamiento."
        if cache.failed:
            detail = f"{detail}\nAvisos: {cache.failure_detail}"
        _notify(on_progress, ConnectionState.READY, "Listo para reconectar", detail)
        return ReconnectOutcome(
            True,
            ConnectionState.READY,
            "Caché limpia",
            detail=detail,
            removed_nodes=cache.removed_count,
            clean_only=True,
        )

    async def _run_reconnect(
        self,
        profile: ControllerProfile,
        on_progress: ProgressCallback | None,
    ) -> ReconnectOutcome:
        alias = profile.alias
        _notify(
            on_progress,
            ConnectionState.CLEANING,
            "Limpiando caché...",
            f"Desemparejando «{alias}» y eliminando nodos PnP fantasma…",
        )
        cache, error_detail = await self._cleanup_nodes(profile)
        if cache is None:
            message = f"No se pudo consultar la caché PnP de «{alias}»."
            _notify(on_progress, ConnectionState.ERROR, message, error_detail)
            return ReconnectOutcome(False, ConnectionState.ERROR, message, detail=error_detail)

        if cache.failed and not cache.removed:
            message, detail = self._cleanup_failure(profile, cache)
            _notify(on_progress, ConnectionState.ERROR, message, detail)
            return ReconnectOutcome(
                False,
                ConnectionState.ERROR,
                message,
                detail=detail,
                removed_nodes=cache.removed_count,
            )

        cleanup_summary = cache.summary_message()
        warning_suffix = ""
        if cache.failed:
            warning_suffix = f"\nAvisos de limpieza: {cache.failure_detail}"

        # Live search: AUTO runs Classic watchers + BLE scanner in parallel.
        if profile.protocol is ConnectionProtocol.CLASSIC:
            first_transports: tuple[str, ...] = (_SCAN_CLASSIC,)
        elif profile.protocol is ConnectionProtocol.BLE:
            first_transports = (_SCAN_BLE,)
        else:
            first_transports = (_SCAN_CLASSIC, _SCAN_BLE)

        failures: list[PairAttemptResult] = []
        first_attempt = await self._search_and_pair(profile, first_transports, on_progress)
        if first_attempt.success:
            return self._connected_outcome(
                profile, cache, cleanup_summary, warning_suffix, first_attempt, on_progress
            )
        failures.append(first_attempt)

        # AUTO fallback: only when a real device was found but pairing failed.
        # Retry with the other radio using the live search again.
        if profile.protocol is ConnectionProtocol.AUTO and first_attempt.transport:
            other_transport = (
                _SCAN_BLE if first_attempt.transport == _SCAN_CLASSIC else _SCAN_CLASSIC
            )
            fallback_attempt = await self._search_and_pair(
                profile, (other_transport,), on_progress
            )
            if fallback_attempt.success:
                return self._connected_outcome(
                    profile, cache, cleanup_summary, warning_suffix, fallback_attempt, on_progress
                )
            failures.append(fallback_attempt)

        if profile.protocol is ConnectionProtocol.AUTO:
            message = f"No se pudo reconectar «{alias}» por Classic ni por BLE."
        elif profile.protocol is ConnectionProtocol.BLE:
            message = f"No se pudo reconectar «{alias}» por BLE."
        else:
            message = f"No se pudo reconectar «{alias}» por Classic HID."
        detail_lines = [
            f"{_attempt_label(attempt)}: {attempt.message}"
            + (f" ({attempt.detail})" if attempt.detail else "")
            + (
                f" — mando «{attempt.candidate_name}», MAC real {attempt.candidate_mac or 'desconocida'}"
                if (attempt.candidate_mac or attempt.candidate_name)
                else ""
            )
            for attempt in failures
        ]
        detail = "\n".join(detail_lines) + warning_suffix
        _notify(on_progress, ConnectionState.ERROR, message, detail.strip())
        return ReconnectOutcome(
            False,
            ConnectionState.ERROR,
            message,
            detail=detail.strip(),
            removed_nodes=cache.removed_count,
        )

    def _connected_outcome(
        self,
        profile: ControllerProfile,
        cache: CacheCleanResult,
        cleanup_summary: str,
        warning_suffix: str,
        attempt: PairAttemptResult,
        on_progress: ProgressCallback | None,
    ) -> ReconnectOutcome:
        alias = profile.alias
        label = _label_for(attempt.transport)
        match_text = attempt.match_description or "MAC"
        found_name = attempt.candidate_name or alias
        real_mac = attempt.candidate_mac or "desconocida"
        detail = (
            f"{cleanup_summary} «{alias}» encontrado por {match_text} vía {label} y conectado "
            f"(nombre «{found_name}», MAC real {real_mac}). "
            f"{attempt.message}"
            + (f" {attempt.detail}" if attempt.detail else "")
            + warning_suffix
        ).strip()
        _notify(on_progress, ConnectionState.CONNECTED, "Conectado", detail)
        status_note = f"; {attempt.pairing_status}" if attempt.pairing_status else ""
        return ReconnectOutcome(
            True,
            ConnectionState.CONNECTED,
            (
                f"«{alias}» conectado por {label} (encontrado por {match_text}; "
                f"MAC real {real_mac}{status_note})."
            ),
            detail=detail,
            method=attempt.transport,
            removed_nodes=cache.removed_count,
        )

    async def _search_and_pair(
        self,
        profile: ControllerProfile,
        transports: Sequence[str],
        on_progress: ProgressCallback | None,
    ) -> PairAttemptResult:
        """Run a live watcher/BLE search and pair with the first match."""

        searched = tuple(transports)
        labels = " + ".join(_label_for(item) for item in searched)
        target_names = profile_match_names(profile)
        targets = f"MAC {profile.mac}"
        if target_names:
            targets += " o nombre " + " / ".join(f"«{name}»" for name in target_names)
        _notify(
            on_progress,
            ConnectionState.SEARCHING,
            "Buscando mando en pairing...",
            f"Buscando «{profile.alias}» por {labels} ({targets})…",
        )
        try:
            candidate = await self._live_search(profile, searched)
        except BluetoothUnavailableError as exc:
            return PairAttemptResult(
                False,
                "El escáner Bluetooth en vivo no está disponible.",
                detail=str(exc),
                code="scanner_unavailable",
                searched_transports=searched,
            )
        except BluetoothManagerError as exc:
            return PairAttemptResult(
                False,
                f"No se pudo iniciar la búsqueda en vivo por {labels}.",
                detail=str(exc),
                code="search_error",
                searched_transports=searched,
            )
        except Exception as exc:
            return PairAttemptResult(
                False,
                f"No se pudo completar la búsqueda en vivo por {labels}.",
                detail=f"{type(exc).__name__}: {exc}",
                code="search_exception",
                searched_transports=searched,
            )
        if candidate is None:
            seconds = int(round(self._search_timeout))
            return PairAttemptResult(
                False,
                (
                    f"No se detectó «{profile.alias}» en modo pairing por {labels} en {seconds} s. "
                    "Asegúrate de que está encendido, en modo pairing y cerca del PC."
                ),
                detail=f"Sin coincidencias por {targets}.",
                code="not_found",
                searched_transports=searched,
            )

        label = _label_for(candidate.transport)
        match_text = candidate.match_description
        real_mac = candidate.mac or "desconocida"
        _notify(
            on_progress,
            ConnectionState.PAIRING,
            "Emparejando...",
            (
                f"Mando encontrado: «{candidate.name}» (MAC real {real_mac}) — encontrado por "
                f"{match_text} vía {label}. Solicitando Custom Pairing (CONFIRM_ONLY) {label} a Windows…"
            ),
        )
        attempt = await self._pair_candidate(profile, candidate)
        if not attempt.searched_transports:
            attempt.searched_transports = (candidate.transport,)
        return attempt

    async def _live_search(
        self,
        profile: ControllerProfile,
        transports: Sequence[str],
    ) -> PairingCandidate | None:
        """Run Classic AEP watchers and the BLE scanner concurrently.

        Returns the first matching candidate (MAC matches are checked before
        name matches inside each candidate) or ``None`` after the configured
        12–15 s live-search window.
        """

        loop = asyncio.get_running_loop()
        found: asyncio.Future[PairingCandidate] = loop.create_future()

        def resolve(candidate: PairingCandidate) -> None:
            if not found.done():
                found.set_result(candidate)

        def offer(candidate: PairingCandidate) -> None:
            # Watcher callbacks arrive on WinRT threads; BLE callbacks on the
            # loop thread. call_soon_threadsafe handles both safely.
            try:
                loop.call_soon_threadsafe(resolve, candidate)
            except RuntimeError:
                pass

        tasks: list[asyncio.Task[Any]] = []
        if _SCAN_CLASSIC in transports:
            tasks.append(asyncio.create_task(self._classic_live_watch(profile, offer)))
        if _SCAN_BLE in transports:
            tasks.append(asyncio.create_task(self._ble_live_scan(profile, offer)))
        if not tasks:
            return None

        pending: set[asyncio.Task[Any]] = set(tasks)
        errors: list[str] = []
        deadline = loop.time() + self._search_timeout
        try:
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                done, _ = await asyncio.wait(
                    {found, *pending},
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if found in done:
                    return found.result()
                if not done:
                    break
                for task in done & pending:
                    pending.discard(task)
                    if task.cancelled():
                        continue
                    exc = task.exception()
                    if exc is not None:
                        errors.append(f"{type(exc).__name__}: {exc}")
                        logger.warning("Búsqueda en vivo interrumpida: %s", exc)
                    else:
                        errors.append("Un escáner terminó sin encontrar el mando.")
                if not pending:
                    raise BluetoothManagerError(
                        " / ".join(errors) or "Ningún escáner pudo iniciar."
                    )
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return None

    async def _classic_live_watch(
        self,
        profile: ControllerProfile,
        offer: Callable[[PairingCandidate], None],
    ) -> None:
        """Active Classic AEP watcher + Win32 inquiry fallback.

        ``DeviceInformation.create_watcher`` over the Classic BR/EDR protocol
        AQS (``DeviceInformationKind.ASSOCIATION_ENDPOINT``) is the same query
        Windows Settings uses to populate "Add a device". If no match arrives
        within ``inquiry_fallback_delay`` (6 s), a real Win32
        ``BluetoothFindFirstDevice(fIssueInquiry=True)`` runs in a worker thread.
        """

        _require_winsdk()
        assert DeviceInformation is not None
        assert DeviceInformationKind is not None
        watcher = _create_aep_watcher(
            _CLASSIC_AEP_AQS,
            _CLASSIC_AEP_PROPERTIES,
            DeviceInformationKind.ASSOCIATION_ENDPOINT,
        )
        if watcher is None:
            raise BluetoothManagerError(
                "Windows no pudo crear el watcher AEP de Bluetooth Classic (BR/EDR)."
            )

        known_infos: dict[str, Any] = {}

        def inspect(info: Any) -> None:
            try:
                mac = _extract_aep_mac(info)
                if mac:
                    known_infos[mac] = info
                candidate = _candidate_from_aep_info(profile, info, _SCAN_CLASSIC)
                if candidate is not None:
                    offer(candidate)
            except Exception:  # pragma: no cover - watcher events are best effort
                logger.debug("Evento AEP Classic ignorado por formato inesperado", exc_info=True)

        def on_added(_watcher: Any, info: Any) -> None:
            inspect(info)

        def on_updated(_watcher: Any, update: Any) -> None:
            try:
                mac = _extract_mac_from_aep_id(str(getattr(update, "id", "") or ""))
                info = known_infos.get(mac)
                if info is not None:
                    inspect(info)
            except Exception:  # pragma: no cover - watcher events are best effort
                logger.debug("Actualización AEP Classic ignorada", exc_info=True)

        callbacks: list[Any] = [on_added, on_updated, inspect]
        fallback_task: asyncio.Task[Any] | None = None
        try:
            watcher.add_added(on_added)
            watcher.add_updated(on_updated)
            watcher.start()
            fallback_task = asyncio.create_task(self._classic_inquiry_fallback(profile, offer))
            await asyncio.Event().wait()
        finally:
            if fallback_task is not None:
                fallback_task.cancel()
                await asyncio.gather(fallback_task, return_exceptions=True)
            try:
                watcher.stop()
            except Exception:
                pass
            _ = callbacks

    async def _classic_inquiry_fallback(
        self,
        profile: ControllerProfile,
        offer: Callable[[PairingCandidate], None],
    ) -> None:
        """Run a real Win32 BR/EDR inquiry after the AEP grace period."""

        await asyncio.sleep(self._inquiry_fallback_delay)
        logger.info(
            "AEP Classic sin coincidencias tras %.1f s; ejecutando inquiry Win32 activa "
            "(timeout_multiplier=%d, ~%.1f s)…",
            self._inquiry_fallback_delay,
            self._inquiry_timeout_multiplier,
            self._inquiry_timeout_multiplier * 1.28,
        )
        try:
            devices = await asyncio.to_thread(
                pnp_cleaner.inquiry_classic_devices,
                timeout_multiplier=self._inquiry_timeout_multiplier,
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            logger.warning("Fallback de inquiry Win32 falló: %s", exc)
            return
        for device in devices:
            try:
                candidate = await self._candidate_from_inquiry_device(profile, device)
            except Exception:
                logger.debug("Dispositivo de inquiry Win32 ignorado", exc_info=True)
                continue
            if candidate is not None:
                logger.info(
                    "Inquiry Win32 encontró al mando: %r (MAC real %s, coincidencia por %s).",
                    candidate.name,
                    candidate.mac or "desconocida",
                    candidate.match_description,
                )
                offer(candidate)
                return

    async def _candidate_from_inquiry_device(
        self,
        profile: ControllerProfile,
        device: Any,
    ) -> PairingCandidate | None:
        raw_name = str(getattr(device, "name", "") or "")
        raw_mac = str(getattr(device, "mac", "") or "")
        match = match_aep_device_identity(profile, name=raw_name, mac=raw_mac)
        if match is None:
            return None
        mac = ""
        if raw_mac:
            try:
                mac = normalize_mac(raw_mac)
            except ValueError:
                mac = ""
        aep_id = await self._classic_aep_id_for(mac) if mac else ""
        return PairingCandidate(
            name=clean_device_name(raw_name, default=profile.alias),
            mac=mac,
            transport=_SCAN_CLASSIC,
            matched_by=match[0],
            matched_value=match[1],
            device_info=None,
            aep_id=aep_id,
        )

    async def _classic_aep_id_for(self, mac: str) -> str:
        """Build the AEP endpoint id ``Bluetooth#Bluetooth<radio>-<device>``."""

        if BluetoothAdapter is None or not mac:
            return ""
        try:
            adapter = await asyncio.wait_for(
                BluetoothAdapter.get_default_async(),
                timeout=min(self._lookup_timeout, 2.0),
            )
        except Exception as exc:
            logger.debug("No se pudo leer el adaptador Bluetooth local: %s", exc)
            return ""
        if adapter is None:
            return ""
        try:
            local_address = int(adapter.bluetooth_address)
        except Exception:
            return ""
        if not local_address:
            return ""
        local_mac = ":".join(
            f"{(local_address >> shift) & 0xFF:02X}" for shift in (40, 32, 24, 16, 8, 0)
        ).lower()
        try:
            device_mac = normalize_mac(mac).lower()
        except ValueError:
            return ""
        return f"Bluetooth#Bluetooth{local_mac}-{device_mac}"

    async def _open_classic_device_info(
        self,
        candidate: PairingCandidate,
    ) -> tuple[Any, Any]:
        """Resolve a live AEP ``DeviceInformation`` for a Win32-inquiry match."""

        assert DeviceInformation is not None
        aep_id = candidate.aep_id
        if not aep_id and candidate.mac:
            aep_id = await self._classic_aep_id_for(candidate.mac)
        fallback_info: Any = None
        if aep_id:
            try:
                info = await asyncio.wait_for(
                    DeviceInformation.create_from_id_async(aep_id),
                    timeout=self._lookup_timeout,
                )
            except Exception as exc:
                logger.debug("create_from_id_async(%s) falló: %s", aep_id, exc)
                info = None
            if info is not None:
                pairing = getattr(info, "pairing", None)
                if pairing is not None and getattr(pairing, "custom", None) is not None:
                    return info, None
                fallback_info = info
        if candidate.mac and BluetoothDevice is not None:
            try:
                device = await asyncio.wait_for(
                    BluetoothDevice.from_bluetooth_address_async(mac_to_int(candidate.mac)),
                    timeout=self._lookup_timeout,
                )
            except Exception as exc:
                logger.debug("from_bluetooth_address_async falló tras inquiry: %s", exc)
                device = None
            if device is not None:
                info = getattr(device, "device_information", None)
                if info is not None:
                    return info, device
                _safe_close(device)
        if fallback_info is not None:
            return fallback_info, None
        return None, None

    async def _ble_live_scan(
        self,
        profile: ControllerProfile,
        offer: Callable[[PairingCandidate], None],
    ) -> None:
        """Run an active BLE scan in parallel with the Classic watchers."""

        _require_bleak()

        def on_detection(device: Any, advertisement: Any) -> None:
            try:
                candidate = _candidate_from_ble_detection(profile, device, advertisement)
                if candidate is not None:
                    offer(candidate)
            except Exception:  # pragma: no cover - advertisements can be malformed
                logger.debug("Anuncio BLE ignorado por formato inesperado", exc_info=True)

        scanner = BleakScanner(detection_callback=on_detection, scanning_mode="active")
        await scanner.start()
        try:
            await asyncio.Event().wait()
        finally:
            try:
                await scanner.stop()
            except Exception:
                pass

    async def _pair_candidate(
        self,
        profile: ControllerProfile,
        candidate: PairingCandidate,
    ) -> PairAttemptResult:
        """Pair a live match with Custom Pairing (``CONFIRM_ONLY`` + accept handler)."""

        label = _label_for(candidate.transport)
        base_fields: dict[str, Any] = {
            "transport": candidate.transport,
            "matched_by": candidate.matched_by,
            "matched_value": candidate.matched_value,
            "candidate_mac": candidate.mac,
            "candidate_name": candidate.name,
            "searched_transports": (candidate.transport,),
        }
        device_info = candidate.device_info
        ble_device: Any = None
        resolved_owner: Any = candidate.owner_object
        try:
            if device_info is None and candidate.transport == _SCAN_CLASSIC:
                device_info, opened_owner = await self._open_classic_device_info(candidate)
                if opened_owner is not None:
                    resolved_owner = opened_owner
                if device_info is None:
                    return PairAttemptResult(
                        False,
                        (
                            f"Se detectó «{candidate.name}» por {candidate.match_description} vía Classic HID "
                            f"(MAC real {candidate.mac or 'desconocida'}), pero Windows no pudo abrir su "
                            "DeviceInformation para emparejar. Mantenlo en modo pairing y reintenta."
                        ),
                        detail="create_from_id_async / BluetoothDevice.from_bluetooth_address_async devolvieron None.",
                        code="classic_open_failed",
                        **base_fields,
                    )
            elif device_info is None:
                if candidate.transport != _SCAN_BLE or not candidate.mac:
                    return PairAttemptResult(
                        False,
                        (
                            f"El mando encontrado por {candidate.match_description} no expone "
                            "DeviceInformation para emparejar."
                        ),
                        code="no_device_info",
                        **base_fields,
                    )
                ble_device = await self._open_ble_device(candidate.mac)
                if ble_device is None:
                    return PairAttemptResult(
                        False,
                        (
                            f"Se detectó el mando por {candidate.match_description} vía BLE, "
                            "pero Windows no pudo abrirlo para emparejar. Acércalo y reintenta."
                        ),
                        detail=(
                            "BluetoothLEDevice.from_bluetooth_address_async devolvió None tras "
                            f"{_BLE_OPEN_RETRIES} intentos para {candidate.mac}."
                        ),
                        code="open_failed",
                        **base_fields,
                    )
                device_info = getattr(ble_device, "device_information", None)

            pairing = getattr(device_info, "pairing", None)
            if pairing is None:
                return PairAttemptResult(
                    False,
                    f"Windows no expuso la interfaz de emparejamiento para el mando encontrado vía {label}.",
                    code="no_pairing",
                    **base_fields,
                )

            # Defensive second unpair: if the Bluetooth service rebuilt the
            # ghost node between cleanup and discovery, remove the pairing
            # again so custom pairing negotiates a fresh one instead of ALREADY_PAIRED.
            try:
                if bool(getattr(pairing, "is_paired", False)):
                    await asyncio.wait_for(pairing.unpair_async(), timeout=self._unpair_timeout)
            except Exception as exc:  # pragma: no cover - defensive best effort
                logger.debug("No se pudo desemparejar antes del custom pairing (%s): %s", label, exc)

            custom = getattr(pairing, "custom", None)
            if custom is None:
                return PairAttemptResult(
                    False,
                    (
                        f"Windows no expuso Custom Pairing para el mando encontrado vía {label}. "
                        "No se usó el pair_async estándar porque falla con mandos HID sin PIN."
                    ),
                    code="no_custom_pairing",
                    **base_fields,
                )
            if DevicePairingKinds is None:
                return PairAttemptResult(
                    False,
                    "winsdk no expuso DevicePairingKinds para el Custom Pairing.",
                    code="no_pairing_kinds",
                    **base_fields,
                )

            def on_pairing_requested(_sender: Any, args: Any) -> None:
                # HID controllers without a PIN only need the confirmation event
                # to be accepted; this is what the stock pair_async() failed to do.
                try:
                    args.accept()
                except Exception:  # pragma: no cover - handler must never abort pairing
                    logger.debug("No se pudo aceptar la solicitud de pairing", exc_info=True)

            timeout = self._classic_timeout if candidate.transport == _SCAN_CLASSIC else self._ble_timeout
            token: Any = None
            try:
                token = custom.add_pairing_requested(on_pairing_requested)
                try:
                    result = await asyncio.wait_for(
                        custom.pair_async(DevicePairingKinds.CONFIRM_ONLY),
                        timeout=timeout,
                    )
                except TimeoutError:
                    return PairAttemptResult(
                        False,
                        (
                            f"El Custom Pairing {label} agotó el tiempo de espera. "
                            "Pon el mando en modo pairing y vuelve a intentarlo."
                        ),
                        detail=f"Custom pairing (CONFIRM_ONLY) status: TIMEOUT (>{timeout:.1f}s)",
                        code="pair_timeout",
                        pairing_status="TIMEOUT",
                        **base_fields,
                    )
            finally:
                if token is not None:
                    try:
                        custom.remove_pairing_requested(token)
                    except Exception:  # pragma: no cover - best effort cleanup
                        logger.debug("No se pudo retirar el handler de pairing", exc_info=True)

            outcome = _pair_status_message(result)
            logger.info(
                "Custom pairing CONFIRM_ONLY %s (%s) -> %s",
                label,
                candidate.match_description,
                outcome.pairing_status,
            )
            for key, value in base_fields.items():
                setattr(outcome, key, value)
            return outcome
        except Exception as exc:
            return PairAttemptResult(
                False,
                _friendly_stage_exception(candidate.transport, exc),
                detail=f"{type(exc).__name__}: {exc}",
                code="exception",
                **base_fields,
            )
        finally:
            _safe_close(ble_device)
            if resolved_owner is not ble_device:
                _safe_close(resolved_owner)

    async def _open_ble_device(self, mac: str) -> Any:
        """Open the live BLE device using the address just seen by BleakScanner."""

        assert BluetoothLEDevice is not None
        mac_int = mac_to_int(mac)
        lookup_timeout = min(self._lookup_timeout, 4.0)
        for attempt in range(_BLE_OPEN_RETRIES):
            device: Any = None
            try:
                device = await asyncio.wait_for(
                    BluetoothLEDevice.from_bluetooth_address_async(mac_int),
                    timeout=lookup_timeout,
                )
            except TimeoutError:
                device = None
            if device is not None:
                return device
            if attempt < _BLE_OPEN_RETRIES - 1:
                await asyncio.sleep(self._pair_retry_delay)
        return None

    async def _cleanup_nodes(
        self, profile: ControllerProfile
    ) -> tuple[CacheCleanResult | None, str]:
        try:
            cache = await pnp_cleaner.clean_bluetooth_cache(
                profile.mac,
                profile.alias,
                timeout=30.0,
                unpair_timeout=self._unpair_timeout,
            )
        except (PnpCleanerError, ValueError, OSError) as exc:
            return None, str(exc)
        return cache, ""

    @staticmethod
    def _cleanup_failure(
        profile: ControllerProfile, cache: CacheCleanResult
    ) -> tuple[str, str]:
        parts: list[str] = []
        if cache.requires_elevation:
            message = "Se requieren permisos de administrador para limpiar la caché Bluetooth."
            parts.append(
                "Super Connect necesita privilegios de administrador para ejecutar "
                "pnputil /remove-device. Pulsa «Elevación requerida» en la cabecera "
                "o vuelve a abrir la app como administrador y reintenta."
            )
        else:
            message = f"No se pudo limpiar la caché de «{profile.alias}»."
            parts.append(cache.failure_detail or cache.summary_message())
        summary = cache.summary_message()
        if summary and summary not in parts[0]:
            parts.append(summary)
        return message, "\n".join(part for part in parts if part)
