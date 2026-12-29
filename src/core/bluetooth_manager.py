"""Bluetooth orchestration: discovery, cache cleanup and re-pairing.

The public coroutines in :class:`BluetoothManager` are UI-agnostic. The Qt UI
runs them on dedicated worker threads with their own asyncio event loop, so a
slow inquiry or a Windows pairing prompt never blocks the interface.
"""

from __future__ import annotations

import asyncio
import logging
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
    DiscoveredDevice,
    ReconnectOutcome,
    clean_device_name,
    mac_to_int,
    normalize_mac,
)
from src.core.pnp_cleaner import CleanupResult, PnpCleanerError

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
        BluetoothConnectionStatus,
        BluetoothDevice,
        BluetoothLEDevice,
    )
    from winsdk.windows.devices.enumeration import DeviceInformation, DeviceInformationKind
except Exception as exc:  # pragma: no cover - allows importing modules on non-Windows
    BluetoothConnectionStatus = None  # type: ignore[assignment]
    BluetoothDevice = None  # type: ignore[assignment]
    BluetoothLEDevice = None  # type: ignore[assignment]
    DeviceInformation = None  # type: ignore[assignment]
    DeviceInformationKind = None  # type: ignore[assignment]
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
class PairAttemptResult:
    """Internal result of one Classic or BLE pairing attempt."""

    success: bool
    message: str
    detail: str = ""
    code: str = ""


_PRIMARY_NODE_RE = re.compile(
    r"^(BTHENUM|BTHLE)\\DEV_([0-9A-F]{2}(?:_?[0-9A-F]{2}){5})(?:\\|$)",
    re.IGNORECASE,
)
_COLON_MAC_AT_END_RE = re.compile(r"([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})$")
_HEX_ONLY_RE = re.compile(r"[^0-9A-F]")

_SCAN_CLASSIC = "classic"
_SCAN_BLE = "ble"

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
    if name in {"PAIRED", "ALREADY_PAIRED"}:
        if name == "PAIRED":
            return PairAttemptResult(True, "Emparejamiento completado.", code=name.lower())
        return PairAttemptResult(
            True,
            "Windows indica que el mando ya estaba emparejado.",
            code=name.lower(),
        )
    message = _PAIR_FAILURE_MESSAGES.get(
        name, "Windows no completó el emparejamiento (estado: %s)." % name
    )
    return PairAttemptResult(False, message, detail=f"DevicePairingResultStatus={name}", code=name.lower())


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


def _parse_watcher_info(info: Any) -> tuple[str, str, bool] | None:
    """Extract (name, mac, paired) from a WinRT AEP DeviceInformation object."""

    ident = str(getattr(info, "id", "") or "")
    match = _COLON_MAC_AT_END_RE.search(ident)
    if not match:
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
    return name, match.group(1).upper(), paired


class BluetoothManager:
    """High-level Bluetooth operations consumed by the UI workers."""

    def __init__(
        self,
        *,
        lookup_timeout: float = 8.0,
        classic_timeout: float = 26.0,
        ble_timeout: float = 26.0,
        advertisement_timeout: float = 7.0,
        state_delay: float = 0.45,
    ) -> None:
        self._lookup_timeout = max(0.1, float(lookup_timeout))
        self._classic_timeout = max(0.1, float(classic_timeout))
        self._ble_timeout = max(0.1, float(ble_timeout))
        self._advertisement_timeout = max(0.1, float(advertisement_timeout))
        self._state_delay = max(0.0, float(state_delay))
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
        _require_winsdk()
        assert BluetoothDevice is not None
        assert DeviceInformation is not None
        assert DeviceInformationKind is not None
        selector = BluetoothDevice.get_device_selector_from_pairing_state(False)
        properties = [
            "System.Devices.Aep.DeviceAddress",
            "System.Devices.Aep.SignalStrength",
            "System.Devices.Aep.IsPaired",
        ]
        watcher = DeviceInformation.create_watcher(
            selector, properties, DeviceInformationKind.ASSOCIATION_ENDPOINT
        )
        if watcher is None:
            raise BluetoothManagerError("Windows no pudo crear el observador de descubrimiento Classic.")

        def on_added(_watcher: Any, info: Any) -> None:
            try:
                parsed = _parse_watcher_info(info)
                if parsed is None:
                    return
                name, mac, paired = parsed
                add_candidate(name, mac, _SCAN_CLASSIC, paired=paired)
            except Exception:  # pragma: no cover - watcher events are best effort
                logger.debug("Evento Classic ignorado por formato inesperado", exc_info=True)

        handlers = [on_added]
        watcher.add_added(on_added)
        try:
            watcher.start()
            await asyncio.sleep(duration)
        finally:
            try:
                watcher.stop()
            except Exception:
                pass
            await asyncio.sleep(0.15)
        _ = handlers  # keep callback references alive until the watcher stops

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
            f"Buscando nodos PnP fantasma de «{alias}»…",
        )
        cleanup, error_detail = await self._cleanup_nodes(profile)
        if cleanup is None:
            message = f"No se pudo consultar la caché PnP de «{alias}»."
            _notify(on_progress, ConnectionState.ERROR, message, error_detail)
            return ReconnectOutcome(False, ConnectionState.ERROR, message, detail=error_detail)

        if cleanup.failed and not cleanup.removed:
            message, detail = self._cleanup_failure(profile, cleanup)
            _notify(on_progress, ConnectionState.ERROR, message, detail)
            return ReconnectOutcome(
                False,
                ConnectionState.ERROR,
                message,
                detail=detail,
                removed_nodes=cleanup.removed_count,
                clean_only=True,
            )

        summary = cleanup.summary_message()
        detail = f"{summary} La caché está lista para un nuevo emparejamiento."
        if cleanup.failed:
            detail = f"{detail}\nAvisos: {cleanup.failure_detail}"
        _notify(on_progress, ConnectionState.READY, "Listo para reconectar", detail)
        return ReconnectOutcome(
            True,
            ConnectionState.READY,
            "Caché limpia",
            detail=detail,
            removed_nodes=cleanup.removed_count,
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
            f"Eliminando nodos PnP fantasma de «{alias}»…",
        )
        cleanup, error_detail = await self._cleanup_nodes(profile)
        if cleanup is None:
            message = f"No se pudo consultar la caché PnP de «{alias}»."
            _notify(on_progress, ConnectionState.ERROR, message, error_detail)
            return ReconnectOutcome(False, ConnectionState.ERROR, message, detail=error_detail)

        if cleanup.failed and not cleanup.removed:
            message, detail = self._cleanup_failure(profile, cleanup)
            _notify(on_progress, ConnectionState.ERROR, message, detail)
            return ReconnectOutcome(
                False,
                ConnectionState.ERROR,
                message,
                detail=detail,
                removed_nodes=cleanup.removed_count,
            )

        cleanup_summary = cleanup.summary_message()
        warning_suffix = ""
        if cleanup.failed:
            warning_suffix = f"\nAvisos de limpieza: {cleanup.failure_detail}"

        if profile.protocol is ConnectionProtocol.CLASSIC:
            transports = [_SCAN_CLASSIC]
        elif profile.protocol is ConnectionProtocol.BLE:
            transports = [_SCAN_BLE]
        else:
            transports = [_SCAN_CLASSIC, _SCAN_BLE]

        failures: list[tuple[str, PairAttemptResult]] = []
        for index, transport in enumerate(transports):
            label = _label_for(transport)
            if index == 0:
                wait_detail = (
                    f"{cleanup_summary} Acerca el mando y ponlo en modo pairing "
                    "(luz parpadeando)."
                )
            else:
                previous = failures[0][1] if failures else None
                reason = previous.message if previous is not None else "sin respuesta"
                wait_detail = (
                    f"Classic HID no respondió: {reason} {cleanup_summary} "
                    "Probando ahora por Bluetooth Low Energy (BLE)…"
                )
            _notify(on_progress, ConnectionState.WAITING, "Esperando pairing...", wait_detail)
            await self._pause_before_pairing()
            _notify(
                on_progress,
                ConnectionState.PAIRING,
                "Emparejando...",
                f"Solicitando emparejamiento {label} a Windows para «{alias}»…",
            )
            if transport == _SCAN_CLASSIC:
                attempt = await self._pair_classic(profile)
            else:
                attempt = await self._pair_ble(profile)
            if attempt.success:
                extra = f" {attempt.message}" if attempt.message else ""
                detail = f"{cleanup_summary} «{alias}» conectado por {label}.{extra}{warning_suffix}"
                _notify(on_progress, ConnectionState.CONNECTED, "Conectado", detail.strip())
                return ReconnectOutcome(
                    True,
                    ConnectionState.CONNECTED,
                    f"«{alias}» conectado por {label}.",
                    detail=detail.strip(),
                    method=transport,
                    removed_nodes=cleanup.removed_count,
                )
            failures.append((transport, attempt))
            if profile.protocol is not ConnectionProtocol.AUTO:
                break

        if len(failures) > 1:
            message = f"No se pudo reconectar «{alias}» por Classic ni por BLE."
        elif failures:
            message = f"No se pudo reconectar «{alias}» por {_label_for(failures[0][0])}."
        else:  # pragma: no cover - transports is never empty
            message = f"No se pudo reconectar «{alias}»."
        detail_lines = [
            f"{_label_for(transport)}: {attempt.message}"
            + (f" ({attempt.detail})" if attempt.detail else "")
            for transport, attempt in failures
        ]
        detail = "\n".join(detail_lines) + warning_suffix
        _notify(on_progress, ConnectionState.ERROR, message, detail.strip())
        return ReconnectOutcome(
            False,
            ConnectionState.ERROR,
            message,
            detail=detail.strip(),
            removed_nodes=cleanup.removed_count,
        )

    async def _pause_before_pairing(self) -> None:
        # Gives the user a visible "Esperando pairing..." beat before the
        # blocking WinRT call and lets Qt paint the status transition.
        if self._state_delay > 0:
            await asyncio.sleep(self._state_delay)

    async def _cleanup_nodes(
        self, profile: ControllerProfile
    ) -> tuple[CleanupResult | None, str]:
        try:
            cleanup = await asyncio.to_thread(
                pnp_cleaner.remove_device, profile.mac, profile.alias, timeout=30.0
            )
        except (PnpCleanerError, ValueError, OSError) as exc:
            return None, str(exc)
        return cleanup, ""

    @staticmethod
    def _cleanup_failure(
        profile: ControllerProfile, cleanup: CleanupResult
    ) -> tuple[str, str]:
        if cleanup.requires_elevation:
            message = "Se requieren permisos de administrador para limpiar la caché Bluetooth."
            detail = (
                "Super Connect necesita privilegios de administrador para ejecutar "
                "pnputil /remove-device. Pulsa «Elevación requerida» en la cabecera "
                "o vuelve a abrir la app como administrador y reintenta."
            )
            return message, detail
        message = f"No se pudo limpiar la caché de «{profile.alias}»."
        detail = cleanup.failure_detail or cleanup.summary_message()
        return message, detail

    async def _pair_classic(self, profile: ControllerProfile) -> PairAttemptResult:
        assert BluetoothDevice is not None
        alias = profile.alias
        mac_int = mac_to_int(profile.mac)
        device: Any = None
        try:
            try:
                device = await asyncio.wait_for(
                    BluetoothDevice.from_bluetooth_address_async(mac_int),
                    timeout=self._lookup_timeout,
                )
            except TimeoutError:
                return PairAttemptResult(
                    False,
                    "Windows tardó demasiado en localizar el mando por Classic HID.",
                    detail=f"from_bluetooth_address_async > {self._lookup_timeout:.1f}s",
                    code="lookup_timeout",
                )
            if device is None:
                return PairAttemptResult(
                    False,
                    (
                        "No se encontró el mando por Bluetooth Classic. Asegúrate de que "
                        "está encendido, en modo pairing y cerca del PC."
                    ),
                    detail="BluetoothDevice.from_bluetooth_address_async devolvió None.",
                    code="not_found",
                )
            pairing = device.device_information.pairing
            if pairing.is_paired:
                if self._is_connected(device):
                    return PairAttemptResult(
                        True,
                        f"«{alias}» ya estaba emparejado y conectado.",
                        code="already_connected",
                    )
                return PairAttemptResult(
                    False,
                    (
                        "Windows aún conserva el emparejamiento de este mando, pero no está "
                        "conectado. Usa «Solo limpiar caché» y vuelve a intentarlo."
                    ),
                    detail="pairing.is_paired=True y connection_status no es CONNECTED.",
                    code="stale_pairing",
                )
            try:
                result = await asyncio.wait_for(
                    pairing.pair_async(), timeout=self._classic_timeout
                )
            except TimeoutError:
                return PairAttemptResult(
                    False,
                    (
                        "El emparejamiento Classic HID agotó el tiempo de espera. "
                        "Pon el mando en modo pairing y vuelve a intentarlo."
                    ),
                    detail=f"pair_async > {self._classic_timeout:.1f}s",
                    code="pair_timeout",
                )
            return _pair_status_message(result)
        except Exception as exc:
            return PairAttemptResult(
                False,
                _friendly_stage_exception(_SCAN_CLASSIC, exc),
                detail=f"{type(exc).__name__}: {exc}",
                code="exception",
            )
        finally:
            _safe_close(device)

    async def _pair_ble(self, profile: ControllerProfile) -> PairAttemptResult:
        assert BluetoothLEDevice is not None
        alias = profile.alias
        mac_int = mac_to_int(profile.mac)
        device: Any = None
        try:
            try:
                device = await asyncio.wait_for(
                    BluetoothLEDevice.from_bluetooth_address_async(mac_int),
                    timeout=self._lookup_timeout,
                )
            except TimeoutError:
                device = None

            if device is None:
                if BleakScanner is None:
                    return PairAttemptResult(
                        False,
                        "No se pudo cargar bleak para buscar el mando por BLE.",
                        detail=str(_BLEAK_IMPORT_ERROR or "BleakScanner no disponible"),
                        code="bleak_unavailable",
                    )
                try:
                    found = await asyncio.wait_for(
                        BleakScanner.find_device_by_address(
                            profile.mac, timeout=self._advertisement_timeout
                        ),
                        timeout=self._advertisement_timeout + 4.0,
                    )
                except TimeoutError:
                    found = None
                except Exception as exc:
                    return PairAttemptResult(
                        False,
                        _friendly_stage_exception(_SCAN_BLE, exc),
                        detail=f"BleakScanner: {type(exc).__name__}: {exc}",
                        code="ble_scan_error",
                    )
                if found is None:
                    return PairAttemptResult(
                        False,
                        (
                            "No se detectó publicidad BLE del mando. Asegúrate de que está "
                            "en modo pairing, encendido y cerca del PC."
                        ),
                        detail=(
                            "BluetoothLEDevice.from_bluetooth_address_async devolvió None y "
                            f"BleakScanner no lo vio en {self._advertisement_timeout:.1f}s."
                        ),
                        code="not_advertising",
                    )
                try:
                    device = await asyncio.wait_for(
                        BluetoothLEDevice.from_bluetooth_address_async(mac_int),
                        timeout=self._lookup_timeout,
                    )
                except TimeoutError:
                    device = None
                if device is None:
                    return PairAttemptResult(
                        False,
                        (
                            "El mando se anunció por BLE, pero Windows no pudo abrirlo. "
                            "Acércalo y vuelve a intentarlo."
                        ),
                        detail="BluetoothLEDevice.from_bluetooth_address_async devolvió None tras el escaneo.",
                        code="open_failed",
                    )

            pairing = device.device_information.pairing
            if pairing.is_paired:
                if self._is_connected(device):
                    return PairAttemptResult(
                        True,
                        f"«{alias}» ya estaba emparejado y conectado por BLE.",
                        code="already_connected",
                    )
                return PairAttemptResult(
                    False,
                    (
                        "Windows aún conserva el emparejamiento BLE de este mando, pero no está "
                        "conectado. Usa «Solo limpiar caché» y vuelve a intentarlo."
                    ),
                    detail="pairing.is_paired=True y connection_status no es CONNECTED.",
                    code="stale_pairing",
                )
            try:
                result = await asyncio.wait_for(
                    pairing.pair_async(), timeout=self._ble_timeout
                )
            except TimeoutError:
                return PairAttemptResult(
                    False,
                    (
                        "El emparejamiento BLE agotó el tiempo de espera. "
                        "Pon el mando en modo pairing y vuelve a intentarlo."
                    ),
                    detail=f"pair_async > {self._ble_timeout:.1f}s",
                    code="pair_timeout",
                )
            return _pair_status_message(result)
        except Exception as exc:
            return PairAttemptResult(
                False,
                _friendly_stage_exception(_SCAN_BLE, exc),
                detail=f"{type(exc).__name__}: {exc}",
                code="exception",
            )
        finally:
            _safe_close(device)

    @staticmethod
    def _is_connected(device: Any) -> bool:
        connection_status = getattr(device, "connection_status", None)
        if BluetoothConnectionStatus is None or connection_status is None:
            return False
        try:
            return bool(connection_status == BluetoothConnectionStatus.CONNECTED)
        except Exception:
            return False
