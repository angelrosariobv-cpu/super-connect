"""Bluetooth cache cleanup for Windows: native WinRT unpair + ghost PnP nodes.

The cleanup is two-staged so Windows cannot resurrect a removed device:

1. ``unpair_device()`` finds the device through ``BluetoothDevice`` (Classic)
   and/or ``BluetoothLEDevice`` (BLE) by address and calls WinRT
   ``pairing.unpair_async()``. This removes the link key from the Bluetooth
   service cache while the process is elevated.
2. ``remove_device()`` removes any residual ``BTHENUM``/``BTHLE``/
   ``BTHLEDevice`` PnP node whose instance ID contains the controller's
   12-hex-digit address using ``pnputil /remove-device``.

Everything that launches a console tool uses hidden subprocesses
(``CREATE_NO_WINDOW``); no shell is involved and no user-supplied text is
interpolated into PowerShell.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any, Sequence

from src.core.elevation import is_admin
from src.core.models import normalize_mac

logger = logging.getLogger(__name__)

try:  # pragma: no cover - WinRT is only available on Windows
    from winsdk.windows.devices.bluetooth import (
        BluetoothDevice as _WinRtBluetoothDevice,
        BluetoothLEDevice as _WinRtBluetoothLEDevice,
    )
except Exception as exc:  # pragma: no cover - allows importing modules on non-Windows
    _WinRtBluetoothDevice = None  # type: ignore[assignment]
    _WinRtBluetoothLEDevice = None  # type: ignore[assignment]
    _WINSDK_UNAVAILABLE_REASON: BaseException | None = exc
else:
    _WINSDK_UNAVAILABLE_REASON = None

PNP_INSTANCE_PREFIXES: tuple[str, ...] = ("BTHENUM", "BTHLE", "BTHLEDEVICE")
_REMOVE_SUCCESS_CODES = frozenset({0, 3010})
_COMPACT_UPPER_RE = re.compile(r"^[0-9A-F]{12}$")
_UNPAIR_CLASSIC = "classic"
_UNPAIR_BLE = "ble"
_UNPAIR_LABELS = {_UNPAIR_CLASSIC: "Classic HID", _UNPAIR_BLE: "BLE"}
_UNPAIR_FAILED_STATUSES = frozenset({"FAILED", "ACCESS_DENIED", "OPERATION_ALREADY_IN_PROGRESS"})


class PnpCleanerError(RuntimeError):
    """Raised when Windows PnP/PowerShell cannot be queried or executed."""


@dataclass(slots=True)
class UnpairResult:
    """Outcome of the native WinRT ``unpair_async()`` stage."""

    mac: str
    unpaired: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def did_unpair(self) -> bool:
        return bool(self.unpaired)

    def summary_message(self, display_name: str = "") -> str:
        target = (display_name or "").strip() or f"Mando {self.mac}"
        if self.unpaired:
            labels = " y ".join(_UNPAIR_LABELS.get(item, item) for item in self.unpaired)
            return f"Emparejamiento nativo eliminado en Windows ({labels}) para {target}."
        return f"Sin emparejamiento activo en Windows para {target}."


@dataclass(slots=True)
class CacheCleanResult:
    """Combined result of native unpair + residual PnP node removal."""

    mac: str
    display_name: str
    unpair: UnpairResult
    cleanup: "CleanupResult"

    @property
    def nodes_found(self) -> list["PnpNode"]:
        return self.cleanup.nodes_found

    @property
    def removed(self) -> list["PnpNode"]:
        return self.cleanup.removed

    @property
    def failed(self) -> list[tuple["PnpNode", str]]:
        return self.cleanup.failed

    @property
    def removed_count(self) -> int:
        return self.cleanup.removed_count

    @property
    def requires_elevation(self) -> bool:
        return self.cleanup.requires_elevation

    @property
    def failure_detail(self) -> str:
        return self.cleanup.failure_detail

    @property
    def ok(self) -> bool:
        return self.cleanup.ok

    def summary_message(self) -> str:
        unpair_text = self.unpair.summary_message(self.display_name)
        nodes_text = self.cleanup.summary_message()
        return f"{unpair_text} {nodes_text}"


@dataclass(frozen=True, slots=True)
class PnpNode:
    """A Windows device node associated with a Bluetooth address."""

    instance_id: str
    friendly_name: str = ""
    status: str = ""
    class_name: str = ""
    present: bool = False

    @property
    def transport(self) -> str:
        return self.instance_id.split("\\", 1)[0].upper()


@dataclass(slots=True)
class CleanupResult:
    """Outcome of a cleanup request for one Bluetooth address."""

    mac: str
    display_name: str
    nodes_found: list[PnpNode] = field(default_factory=list)
    removed: list[PnpNode] = field(default_factory=list)
    failed: list[tuple[PnpNode, str]] = field(default_factory=list)
    elevated: bool = False
    dry_run: bool = False

    @property
    def found_count(self) -> int:
        return len(self.nodes_found)

    @property
    def removed_count(self) -> int:
        return len(self.removed)

    @property
    def ok(self) -> bool:
        return not self.failed

    @property
    def requires_elevation(self) -> bool:
        return bool(self.nodes_found) and not self.elevated and not self.dry_run

    @property
    def failure_detail(self) -> str:
        return "\n".join(f"{node.instance_id}: {reason}" for node, reason in self.failed)

    def summary_message(self) -> str:
        """Human-readable summary used by the status bar and logs."""

        if not self.nodes_found:
            return f"No se encontraron nodos PnP fantasma para {self.display_name}."
        if self.dry_run:
            return (
                f"Simulación: se eliminarían {self.found_count} nodo(s) "
                f"BTHENUM/BTHLE de {self.display_name}."
            )
        if self.removed and not self.failed:
            return (
                f"{self.removed_count} nodo(s) BTHENUM/BTHLE eliminado(s) "
                f"para {self.display_name}."
            )
        if self.removed and self.failed:
            return (
                f"{self.removed_count} nodo(s) eliminado(s) y {len(self.failed)} "
                f"no se pudieron quitar para {self.display_name}."
            )
        if self.requires_elevation:
            return (
                f"Se requieren permisos de administrador para limpiar la caché de "
                f"{self.display_name}."
            )
        return f"No se pudo limpiar la caché de {self.display_name}."


def _powershell_path() -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = os.path.join(
        root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
    )
    return candidate if os.path.exists(candidate) else "powershell.exe"


def _pnputil_path() -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = os.path.join(root, "System32", "pnputil.exe")
    return candidate if os.path.exists(candidate) else "pnputil.exe"


def _hidden_startupinfo() -> subprocess.STARTUPINFO | None:
    if os.name != "nt":
        return None
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = subprocess.SW_HIDE
    return info


def _creation_flags() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if os.name == "nt" else 0


def run_hidden_command(
    args: Sequence[str],
    *,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    """Run a console tool without flashing a window and capture UTF-8 output."""

    try:
        return subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=_creation_flags(),
            startupinfo=_hidden_startupinfo(),
        )
    except FileNotFoundError as exc:
        raise PnpCleanerError(f"No se encontró la herramienta: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise PnpCleanerError(
            f"La operación tardó más de {timeout:.0f} s y se canceló."
        ) from exc
    except OSError as exc:
        raise PnpCleanerError(f"No se pudo ejecutar {args[0]}: {exc}") from exc


def _run_powershell_json(script: str, *, timeout: float = 30.0) -> Any:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    completed = run_hidden_command(
        [
            _powershell_path(),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-OutputFormat",
            "Text",
            "-EncodedCommand",
            encoded,
        ],
        timeout=timeout,
    )
    stdout = (completed.stdout or "").strip().lstrip("\ufeff")
    stderr = (completed.stderr or "").strip()
    if completed.returncode != 0:
        detail = stderr or stdout or f"código de salida {completed.returncode}"
        raise PnpCleanerError(f"PowerShell falló: {detail}")
    if not stdout:
        return None
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        preview = stdout[:200].replace("\n", " ")
        raise PnpCleanerError(
            f"PowerShell devolvió una respuesta no válida: {preview}"
        ) from exc


def compact_mac(value: str) -> str:
    """Return the 12 uppercase hex digits of a normalised/raw MAC address."""

    return normalize_mac(value).replace(":", "")


def node_matches_mac(instance_id: str, mac: str) -> bool:
    """Defense-in-depth check: prefix must be a BLE/Classic node and ID must
    carry the exact 12-hex-digit address."""

    compact = compact_mac(mac)
    raw = (instance_id or "").strip().upper()
    prefix = raw.split("\\", 1)[0]
    if prefix not in PNP_INSTANCE_PREFIXES:
        return False
    hex_only = re.sub(r"[^0-9A-F]", "", raw)
    return compact in hex_only


def _records_to_list(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def parse_node_records(payload: Any, mac: str) -> list[PnpNode]:
    """Convert PowerShell JSON records into validated PnP nodes."""

    nodes: list[PnpNode] = []
    seen: set[str] = set()
    for record in _records_to_list(payload):
        instance_id = str(record.get("InstanceId") or "").strip()
        if not instance_id or instance_id in seen:
            continue
        if not node_matches_mac(instance_id, mac):
            continue
        seen.add(instance_id)
        nodes.append(
            PnpNode(
                instance_id=instance_id,
                friendly_name=str(record.get("FriendlyName") or ""),
                status=str(record.get("Status") or ""),
                class_name=str(record.get("Class") or ""),
                present=bool(record.get("Present", False)),
            )
        )
    return nodes


def find_device_nodes(mac: str, *, timeout: float = 30.0) -> list[PnpNode]:
    """Find BTHENUM/BTHLE device nodes that belong to ``mac``."""

    compact = compact_mac(mac)
    script = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$mac = '{compact}'
try {{
    $devices = @(Get-PnpDevice -ErrorAction Stop)
    $matches = @($devices | Where-Object {{
        $id = [string]$_.InstanceId
        if ($id -notmatch '^(?i)(BTHENUM|BTHLE|BTHLEDevice)\\\\') {{ return $false }}
        $compact = ($id -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
        return $compact.Contains($mac)
    }})
    $result = @($matches | ForEach-Object {{
        [PSCustomObject]@{{
            InstanceId   = [string]$_.InstanceId
            FriendlyName = [string]$_.FriendlyName
            Status       = [string]$_.Status
            Class        = [string]$_.Class
            Present      = [bool]$_.Present
        }}
    }})
    ConvertTo-Json -InputObject $result -Compress -Depth 3
}} catch {{
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}}
"""
    payload = _run_powershell_json(script, timeout=timeout)
    return parse_node_records(payload, compact)


def list_bluetooth_pnp_records(*, timeout: float = 30.0) -> list[dict[str, Any]]:
    """Return raw ``Get-PnpDevice -Class Bluetooth`` records for the UI."""

    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    $devices = @(Get-PnpDevice -Class Bluetooth -ErrorAction Stop | ForEach-Object {
        [PSCustomObject]@{
            FriendlyName = [string]$_.FriendlyName
            InstanceId   = [string]$_.InstanceId
            Status       = [string]$_.Status
            Present      = [bool]$_.Present
            Class        = [string]$_.Class
        }
    })
    ConvertTo-Json -InputObject $devices -Compress -Depth 3
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""
    payload = _run_powershell_json(script, timeout=timeout)
    return _records_to_list(payload)


def remove_pnp_node(instance_id: str, *, timeout: float = 30.0) -> tuple[bool, str]:
    """Remove a single PnP node using ``pnputil /remove-device``."""

    completed = run_hidden_command(
        [_pnputil_path(), "/remove-device", instance_id],
        timeout=timeout,
    )
    output = " ".join(
        part.strip() for part in (completed.stdout or "", completed.stderr or "") if part.strip()
    )
    if completed.returncode in _REMOVE_SUCCESS_CODES:
        return True, output
    reason = output or f"pnputil devolvió el código {completed.returncode}."
    return False, reason


def _safe_close_winrt(device: Any) -> None:
    close = getattr(device, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # pragma: no cover - best effort cleanup
            pass


async def _unpair_one_transport(
    transport: str,
    device_class: Any,
    mac_int: int,
    *,
    timeout: float,
) -> tuple[bool, str | None]:
    """Return ``(unpaired_now, error)`` for one WinRT transport class.

    Missing devices, absent pairing interfaces and already-unpaired devices are
    all treated as a silent no-op; errors are captured for diagnostics only.
    """

    if device_class is None:
        return False, None
    device: Any = None
    try:
        device = await asyncio.wait_for(
            device_class.from_bluetooth_address_async(mac_int), timeout=timeout
        )
        if device is None:
            return False, None
        device_information = getattr(device, "device_information", None)
        pairing = getattr(device_information, "pairing", None)
        if pairing is None:
            return False, None
        try:
            is_paired = bool(pairing.is_paired)
        except Exception:
            is_paired = False
        if not is_paired:
            return False, None
        try:
            unpair_result = await asyncio.wait_for(pairing.unpair_async(), timeout=timeout)
        except Exception as exc:
            return False, f"{transport}: {type(exc).__name__}: {exc}"
        status = getattr(unpair_result, "status", None)
        status_name = (getattr(status, "name", None) or str(status or "")).upper()
        if status_name in _UNPAIR_FAILED_STATUSES:
            return False, f"{transport}: DeviceUnpairingResultStatus={status_name}"
        if status_name == "ALREADY_UNPAIRED":
            return False, None
        return True, None
    except Exception as exc:
        # A timeout or an already-vanished device is not an error for the user:
        # the subsequent pnputil pass still removes any residual node.
        logger.debug("unpair %s omitido para %s: %s", transport, type(exc).__name__, exc)
        return False, f"{transport}: {type(exc).__name__}: {exc}"
    finally:
        _safe_close_winrt(device)


async def unpair_device(
    mac: str,
    name: str = "",
    *,
    timeout: float = 6.0,
) -> UnpairResult:
    """Remove the Windows link key for ``mac`` with native WinRT unpairing.

    Looks up the address through both ``BluetoothDevice`` (Classic HID) and
    ``BluetoothLEDevice`` (BLE). If ``device_information.pairing.is_paired``
    is true, ``unpair_async()`` is awaited so the Bluetooth service drops the
    association before PnP cleanup. Every failure mode is handled silently so
    the caller can always continue with the residual-node pass.
    """

    normalized = normalize_mac(mac)
    mac_int = int(normalized.replace(":", ""), 16)
    result = UnpairResult(mac=normalized)
    transports = (
        (_UNPAIR_CLASSIC, _WinRtBluetoothDevice),
        (_UNPAIR_BLE, _WinRtBluetoothLEDevice),
    )
    for transport, device_class in transports:
        unpaired_now, error = await _unpair_one_transport(
            transport, device_class, mac_int, timeout=timeout
        )
        if unpaired_now:
            result.unpaired.append(transport)
        if error:
            result.errors.append(error)
            logger.debug("Desemparejamiento %s no completado para %s: %s", transport, normalized, error)
    return result


async def clean_bluetooth_cache(
    mac: str,
    name: str = "",
    *,
    dry_run: bool = False,
    timeout: float = 30.0,
    unpair_timeout: float = 6.0,
) -> CacheCleanResult:
    """Run the full cleanup order: native ``unpair_async`` → ``pnputil``.

    The PnP query happens *after* unpairing, so only nodes that Windows has not
    already torn down are passed to ``pnputil /remove-device``.
    """

    normalized = normalize_mac(mac)
    display_name = (name or "").strip() or f"Mando {normalized}"
    unpair_result = await unpair_device(normalized, display_name, timeout=unpair_timeout)
    cleanup = await asyncio.to_thread(
        remove_device, normalized, display_name, dry_run=dry_run, timeout=timeout
    )
    return CacheCleanResult(
        mac=normalized,
        display_name=display_name,
        unpair=unpair_result,
        cleanup=cleanup,
    )


def remove_device(
    mac: str,
    name: str = "",
    *,
    instance_ids: Sequence[str] | None = None,
    dry_run: bool = False,
    timeout: float = 30.0,
) -> CleanupResult:
    """Locate residual ghost nodes for ``mac`` and remove each with pnputil.

    Nodes are found by MAC (contained in the instance ID) and, optionally, by
    explicit ``instance_ids`` that still pass the BTHENUM/BTHLE + MAC guard.
    When the process is not elevated, nodes are listed but removal is skipped
    and reported as failed with a clear elevation hint.
    """

    normalized = normalize_mac(mac)
    display_name = (name or "").strip() or f"Mando {normalized}"
    elevated = is_admin()
    nodes = find_device_nodes(normalized, timeout=timeout)
    known_ids = {node.instance_id for node in nodes}
    for raw_instance_id in instance_ids or ():
        instance_id = str(raw_instance_id or "").strip()
        if not instance_id or instance_id in known_ids:
            continue
        if not node_matches_mac(instance_id, normalized):
            continue
        known_ids.add(instance_id)
        nodes.append(PnpNode(instance_id=instance_id))
    result = CleanupResult(
        mac=normalized,
        display_name=display_name,
        nodes_found=list(nodes),
        elevated=elevated,
        dry_run=dry_run,
    )
    if dry_run or not nodes:
        return result

    if not elevated:
        reason = (
            "Se requieren privilegios de administrador (UAC) para ejecutar "
            "pnputil /remove-device."
        )
        result.failed.extend((node, reason) for node in nodes)
        return result

    for node in nodes:
        try:
            ok, detail = remove_pnp_node(node.instance_id, timeout=timeout)
        except PnpCleanerError as exc:
            ok, detail = False, str(exc)
        if ok:
            result.removed.append(node)
        else:
            result.failed.append((node, detail))
    return result
