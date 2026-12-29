from __future__ import annotations

import asyncio
import base64
import ctypes
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from src.core import pnp_cleaner
from src.core.pnp_cleaner import (
    CacheCleanResult,
    CleanupResult,
    PnpCleanerError,
    PnpNode,
    UnpairResult,
    _run_powershell_json,
    find_device_nodes,
    inquiry_classic_devices,
    list_bluetooth_pnp_records,
    mac_from_ull,
    node_matches_mac,
    parse_node_records,
    remove_device,
    remove_pnp_node,
)

MAC = "AA:BB:CC:DD:EE:01"
OTHER_MAC = "AA:BB:CC:DD:EE:02"
CLASSIC_ID = "BTHENUM\\DEV_AABBCCDDEE01\\8&2A485BA0&1&BLUETOOTHDEVICE_AABBCCDDEE01"
BLE_ID = "BTHLE\\DEV_AA_BB_CC_DD_EE_01\\7&11111111&0&0000111122223333"


def make_node(instance_id: str = CLASSIC_ID, name: str = "Wireless Controller") -> PnpNode:
    return PnpNode(instance_id=instance_id, friendly_name=name, status="OK", class_name="Bluetooth", present=True)


@pytest.mark.parametrize("instance_id", [CLASSIC_ID, BLE_ID, "bthle\\dev_aabbccddee01\\7&abc"])
def test_node_matches_mac_accepts_bthenum_and_bthle(instance_id: str) -> None:
    assert node_matches_mac(instance_id, MAC) is True


@pytest.mark.parametrize(
    "instance_id",
    [
        "USB\\VID_057E&PID_2009\\AABBCCDDEE01",
        f"BTHENUM\\DEV_{OTHER_MAC.replace(':', '')}\\8&1",
        "BTHENUM\\MS_RFCOMM\\7&1",
        "HID\\VID_054C&PID_09CC\\AABBCCDDEE01",
        "",
    ],
)
def test_node_matches_mac_rejects_other_nodes(instance_id: str) -> None:
    assert node_matches_mac(instance_id, MAC) is False


def test_parse_node_records_filters_and_normalises_payload() -> None:
    payload = [
        {"InstanceId": CLASSIC_ID, "FriendlyName": "Wireless Controller", "Status": "OK", "Present": True},
        {"InstanceId": BLE_ID, "FriendlyName": "Wireless Controller", "Status": "Unknown", "Present": False},
        {"InstanceId": BLE_ID, "FriendlyName": "Duplicado", "Status": "OK", "Present": True},
        {"InstanceId": "USB\\VID_054C&PID_09CC\\AABBCCDDEE01", "FriendlyName": "No tocar"},
        {"InstanceId": f"BTHENUM\\DEV_{OTHER_MAC.replace(':', '')}\\8&1", "FriendlyName": "Otro mando"},
    ]
    nodes = parse_node_records(payload, MAC)
    assert [node.instance_id for node in nodes] == [CLASSIC_ID, BLE_ID]
    assert nodes[0].transport == "BTHENUM"
    assert nodes[1].transport == "BTHLE"
    assert nodes[1].present is False
    assert parse_node_records({"InstanceId": CLASSIC_ID}, MAC)[0].friendly_name == ""
    assert parse_node_records(None, MAC) == []


def test_find_device_nodes_embeds_only_the_compact_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_json(script: str, *, timeout: float = 30.0) -> Any:
        captured["script"] = script
        captured["timeout"] = timeout
        return [{"InstanceId": CLASSIC_ID, "FriendlyName": "Wireless Controller", "Present": True}]

    monkeypatch.setattr(pnp_cleaner, "_run_powershell_json", fake_json)
    nodes = find_device_nodes(MAC, timeout=12.0)
    assert [node.instance_id for node in nodes] == [CLASSIC_ID]
    assert "AABBCCDDEE01" in captured["script"]
    assert "AA:BB:CC:DD:EE:01" not in captured["script"]
    assert "Get-PnpDevice" in captured["script"]
    assert "BTHENUM|BTHLE|BTHLEDevice" in captured["script"]
    assert captured["timeout"] == 12.0


def test_run_powershell_json_uses_encoded_hidden_command(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_run(args: Any, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        captured["args"] = list(args)
        captured["timeout"] = timeout
        return subprocess.CompletedProcess(args, 0, stdout='[{"InstanceId": "x"}]', stderr="")

    monkeypatch.setattr(pnp_cleaner, "run_hidden_command", fake_run)
    payload = _run_powershell_json("Write-Output 'hola'", timeout=7.0)
    assert payload == [{"InstanceId": "x"}]
    args = captured["args"]
    assert args[0].lower().endswith("powershell.exe")
    assert "-EncodedCommand" in args
    assert "-NoProfile" in args
    encoded = args[args.index("-EncodedCommand") + 1]
    assert base64.b64decode(encoded).decode("utf-16-le") == "Write-Output 'hola'"
    assert captured["timeout"] == 7.0


def test_run_powershell_json_errors_are_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(args: Any, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="Access denied")

    monkeypatch.setattr(pnp_cleaner, "run_hidden_command", failing)
    with pytest.raises(PnpCleanerError, match="PowerShell falló: Access denied"):
        _run_powershell_json("x")

    def garbage(args: Any, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="not json", stderr="")

    monkeypatch.setattr(pnp_cleaner, "run_hidden_command", garbage)
    with pytest.raises(PnpCleanerError, match="respuesta no válida"):
        _run_powershell_json("x")

    def empty(args: Any, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="\ufeff  ", stderr="")

    monkeypatch.setattr(pnp_cleaner, "run_hidden_command", empty)
    assert _run_powershell_json("x") is None


def test_list_bluetooth_pnp_records_accepts_single_object_and_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pnp_cleaner, "_run_powershell_json", lambda *a, **k: {"InstanceId": "one"})
    assert list_bluetooth_pnp_records() == [{"InstanceId": "one"}]
    monkeypatch.setattr(pnp_cleaner, "_run_powershell_json", lambda *a, **k: None)
    assert list_bluetooth_pnp_records() == []


def test_remove_pnp_node_uses_pnputil_and_treats_3010_as_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args: Any, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 3010, stdout="Reboot required", stderr="")

    monkeypatch.setattr(pnp_cleaner, "run_hidden_command", fake_run)
    ok, detail = remove_pnp_node(CLASSIC_ID)
    assert ok is True
    assert "Reboot" in detail
    assert calls[0][1:] == ["/remove-device", CLASSIC_ID]

    def denied(args: Any, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 5, stdout="", stderr="Access is denied.")

    monkeypatch.setattr(pnp_cleaner, "run_hidden_command", denied)
    ok, detail = remove_pnp_node(CLASSIC_ID)
    assert ok is False
    assert "Access is denied" in detail


def test_remove_device_elevated_removes_each_node(monkeypatch: pytest.MonkeyPatch) -> None:
    nodes = [make_node(CLASSIC_ID), make_node(BLE_ID)]
    monkeypatch.setattr(pnp_cleaner, "is_admin", lambda: True)
    monkeypatch.setattr(pnp_cleaner, "find_device_nodes", lambda mac, *, timeout=30.0: nodes)
    monkeypatch.setattr(pnp_cleaner, "remove_pnp_node", lambda node_id, *, timeout=30.0: (True, "ok"))
    result = remove_device(MAC, "PS4 Azul")
    assert result.ok is True
    assert result.removed_count == 2
    assert result.failed == []
    assert result.elevated is True
    assert result.requires_elevation is False
    assert "2 nodo(s) BTHENUM/BTHLE eliminado(s) para PS4 Azul." == result.summary_message()


def test_remove_device_partial_failures_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    nodes = [make_node(CLASSIC_ID), make_node(BLE_ID)]

    def fake_remove(node_id: str, *, timeout: float = 30.0) -> tuple[bool, str]:
        if node_id == CLASSIC_ID:
            return True, "ok"
        raise PnpCleanerError("timeout")

    monkeypatch.setattr(pnp_cleaner, "is_admin", lambda: True)
    monkeypatch.setattr(pnp_cleaner, "find_device_nodes", lambda mac, *, timeout=30.0: nodes)
    monkeypatch.setattr(pnp_cleaner, "remove_pnp_node", fake_remove)
    result = remove_device(MAC, "DualSense")
    assert result.ok is False
    assert result.removed_count == 1
    assert len(result.failed) == 1
    assert "timeout" in result.failed[0][1]
    assert "1 nodo(s) eliminado(s) y 1 no se pudieron quitar" in result.summary_message()
    assert "timeout" in result.failure_detail


def test_remove_device_without_admin_never_calls_pnputil(monkeypatch: pytest.MonkeyPatch) -> None:
    nodes = [make_node(CLASSIC_ID)]
    called: list[str] = []
    monkeypatch.setattr(pnp_cleaner, "is_admin", lambda: False)
    monkeypatch.setattr(pnp_cleaner, "find_device_nodes", lambda mac, *, timeout=30.0: nodes)
    monkeypatch.setattr(pnp_cleaner, "remove_pnp_node", lambda node_id, *, timeout=30.0: called.append(node_id) or (True, "ok"))
    result = remove_device(MAC, "Switch Pro")
    assert called == []
    assert result.removed == []
    assert result.requires_elevation is True
    assert result.ok is False
    assert "administrador" in result.summary_message()
    assert "administrador" in result.failed[0][1]


def test_remove_device_no_nodes_and_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pnp_cleaner, "is_admin", lambda: False)
    monkeypatch.setattr(pnp_cleaner, "find_device_nodes", lambda mac, *, timeout=30.0: [])
    result = remove_device(MAC, "Genérico")
    assert result.ok is True and result.removed == [] and result.requires_elevation is False
    assert result.summary_message() == "No se encontraron nodos PnP fantasma para Genérico."

    nodes = [make_node(CLASSIC_ID)]
    called: list[str] = []
    monkeypatch.setattr(pnp_cleaner, "is_admin", lambda: True)
    monkeypatch.setattr(pnp_cleaner, "find_device_nodes", lambda mac, *, timeout=30.0: nodes)
    monkeypatch.setattr(pnp_cleaner, "remove_pnp_node", lambda node_id, *, timeout=30.0: called.append(node_id) or (True, "ok"))
    result = remove_device(MAC, "Switch Pro", dry_run=True)
    assert called == [] and result.dry_run is True and result.ok is True
    assert "Simulación" in result.summary_message()


def test_cleanup_result_properties() -> None:
    node = make_node()
    result = CleanupResult(mac=MAC, display_name="Mando", nodes_found=[node])
    assert result.found_count == 1 and result.removed_count == 0
    assert result.ok is True
    assert result.requires_elevation is True
    assert "administrador" in result.summary_message()


def test_creation_flags_request_no_console_window() -> None:
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        assert pnp_cleaner._creation_flags() == subprocess.CREATE_NO_WINDOW

# --------------------------------------------------------------------------
# Native WinRT unpair stage + combined cache cleanup
# --------------------------------------------------------------------------


class _FakeUnpairStatus:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeUnpairPairing:
    def __init__(
        self,
        *,
        is_paired: bool = True,
        status: str = "UNPAIRED",
        exc: BaseException | None = None,
        log: list[str] | None = None,
        transport: str = "",
    ) -> None:
        self.is_paired = is_paired
        self.status = status
        self.exc = exc
        self.log = log if log is not None else []
        self.transport = transport
        self.unpair_calls = 0

    async def unpair_async(self) -> Any:
        self.unpair_calls += 1
        self.log.append(f"unpair:{self.transport}")
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(status=_FakeUnpairStatus(self.status))


class _FakeUnpairDevice:
    def __init__(self, pairing: _FakeUnpairPairing) -> None:
        self.device_information = SimpleNamespace(pairing=pairing)
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _fake_winrt_class(result_factory: Any, calls: list[int], label: str) -> Any:
    class _FakeClass:
        @classmethod
        async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
            calls.append(mac_int)
            result = result_factory(label)
            if isinstance(result, BaseException):
                raise result
            return result

    return _FakeClass


def test_unpair_device_calls_unpair_async_on_classic_and_ble(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    classic_pairing = _FakeUnpairPairing(log=log, transport="classic")
    ble_pairing = _FakeUnpairPairing(log=log, transport="ble")
    classic_device = _FakeUnpairDevice(classic_pairing)
    ble_device = _FakeUnpairDevice(ble_pairing)
    classic_calls: list[int] = []
    ble_calls: list[int] = []
    encoder = MAC.replace(":", "")
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothDevice",
        _fake_winrt_class(lambda _label: classic_device, classic_calls, "classic"),
    )
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothLEDevice",
        _fake_winrt_class(lambda _label: ble_device, ble_calls, "ble"),
    )

    result = asyncio.run(pnp_cleaner.unpair_device(MAC, "DualSense", timeout=2.0))

    assert result.unpaired == ["classic", "ble"]
    assert result.did_unpair is True
    assert result.errors == []
    assert classic_pairing.unpair_calls == 1 and ble_pairing.unpair_calls == 1
    assert classic_device.closed is True and ble_device.closed is True
    assert classic_calls == [int(encoder, 16)] and ble_calls == [int(encoder, 16)]
    assert log == ["unpair:classic", "unpair:ble"]
    assert "Emparejamiento nativo eliminado en Windows (Classic HID y BLE) para DualSense." == result.summary_message("DualSense")


def test_unpair_device_is_silent_when_not_paired_or_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    classic_pairing = _FakeUnpairPairing(is_paired=False, log=log, transport="classic")
    classic_device = _FakeUnpairDevice(classic_pairing)
    classic_calls: list[int] = []
    ble_calls: list[int] = []
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothDevice",
        _fake_winrt_class(lambda _label: classic_device, classic_calls, "classic"),
    )
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothLEDevice",
        _fake_winrt_class(lambda _label: None, ble_calls, "ble"),
    )

    result = asyncio.run(pnp_cleaner.unpair_device(MAC, "Mando", timeout=2.0))

    assert result.unpaired == []
    assert result.errors == []
    assert result.did_unpair is False
    assert classic_pairing.unpair_calls == 0
    assert classic_device.closed is True
    assert result.summary_message("Mando") == "Sin emparejamiento activo en Windows para Mando."


def test_unpair_device_swallows_lookup_and_unpair_exceptions(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    ble_pairing = _FakeUnpairPairing(exc=TimeoutError("unpair timeout"), log=log, transport="ble")
    ble_device = _FakeUnpairDevice(ble_pairing)
    classic_calls: list[int] = []
    ble_calls: list[int] = []
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothDevice",
        _fake_winrt_class(lambda _label: RuntimeError("classic boom"), classic_calls, "classic"),
    )
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothLEDevice",
        _fake_winrt_class(lambda _label: ble_device, ble_calls, "ble"),
    )

    result = asyncio.run(pnp_cleaner.unpair_device(MAC, "Híbrido", timeout=2.0))

    assert result.unpaired == []
    assert result.did_unpair is False
    assert len(result.errors) == 2
    assert any("RuntimeError" in item for item in result.errors)
    assert any("TimeoutError" in item for item in result.errors)
    assert ble_device.closed is True
    assert "Sin emparejamiento activo" in result.summary_message("Híbrido")


def test_unpair_device_handles_failed_and_already_unpaired_statuses(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    failed_pairing = _FakeUnpairPairing(status="FAILED", log=log, transport="classic")
    already_pairing = _FakeUnpairPairing(status="ALREADY_UNPAIRED", log=log, transport="ble")
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothDevice",
        _fake_winrt_class(lambda _label: _FakeUnpairDevice(failed_pairing), [], "classic"),
    )
    monkeypatch.setattr(
        pnp_cleaner,
        "_WinRtBluetoothLEDevice",
        _fake_winrt_class(lambda _label: _FakeUnpairDevice(already_pairing), [], "ble"),
    )

    result = asyncio.run(pnp_cleaner.unpair_device(MAC, "Mando", timeout=2.0))

    assert result.unpaired == []
    assert any("DeviceUnpairingResultStatus=FAILED" in item for item in result.errors)
    assert failed_pairing.unpair_calls == 1 and already_pairing.unpair_calls == 1
    assert "Sin emparejamiento activo" in result.summary_message("Mando")


def test_clean_bluetooth_cache_runs_win32_then_unpair_before_pnputil(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    seen: dict[str, Any] = {}

    def fake_win32(mac_address: str, *, code_out: list[int] | None = None) -> bool:
        order.append("win32")
        seen["win32"] = mac_address
        if code_out is not None:
            code_out.append(0)
        return True

    async def fake_unpair(mac: str, name: str = "", *, timeout: float = 6.0) -> UnpairResult:
        order.append("unpair")
        seen["unpair"] = (mac, name, timeout)
        return UnpairResult(mac=mac, unpaired=["classic"])

    def fake_remove(mac: str, name: str = "", *, dry_run: bool = False, timeout: float = 30.0) -> CleanupResult:
        order.append("remove")
        seen["remove"] = (mac, name, dry_run, timeout)
        return CleanupResult(mac=mac, display_name=name, elevated=True)

    monkeypatch.setattr(pnp_cleaner, "remove_bluetooth_device_win32", fake_win32)
    monkeypatch.setattr(pnp_cleaner, "unpair_device", fake_unpair)
    monkeypatch.setattr(pnp_cleaner, "remove_device", fake_remove)

    result = asyncio.run(
        pnp_cleaner.clean_bluetooth_cache(MAC, "Switch Pro", timeout=17.0, unpair_timeout=3.0)
    )

    assert order == ["win32", "unpair", "remove"]
    assert seen["win32"] == MAC
    assert seen["unpair"] == (MAC, "Switch Pro", 3.0)
    assert seen["remove"] == (MAC, "Switch Pro", False, 17.0)
    assert isinstance(result, CacheCleanResult)
    assert result.win32_removed is True and result.win32_code == 0
    assert result.unpair.unpaired == ["classic"]
    assert result.removed == [] and result.ok is True
    assert result.summary_message() == (
        "BluetoothRemoveDevice (Win32) eliminó el registro de emparejamiento (código 0). "
        "Emparejamiento nativo eliminado en Windows (Classic HID) para Switch Pro. "
        "No se encontraron nodos PnP fantasma para Switch Pro."
    )


class _FakeRemoveFunction:
    def __init__(self, return_code: int) -> None:
        self.return_code = return_code
        self.addresses: list[int] = []

    def __call__(self, address_pointer: Any) -> int:
        self.addresses.append(int(address_pointer._obj.ullLong))
        return self.return_code


class _FakeBthprops:
    def __init__(self, return_code: int) -> None:
        self.BluetoothRemoveDevice = _FakeRemoveFunction(return_code)


@pytest.mark.parametrize(
    ("return_code", "expected_ok", "summary_fragment"),
    [
        (0, True, "eliminó el registro de emparejamiento (código 0)"),
        (1168, True, "el registro ya no existía (código 1168)"),
        (5, False, "devolvió el código 5"),
    ],
)
def test_remove_bluetooth_device_win32_uses_ullong_and_maps_return_codes(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    return_code: int,
    expected_ok: bool,
    summary_fragment: str,
) -> None:
    fake_library = _FakeBthprops(return_code)
    monkeypatch.setattr(pnp_cleaner, "_load_bthprops_library", lambda: fake_library)
    captured_codes: list[int] = []

    with caplog.at_level("DEBUG", logger="src.core.pnp_cleaner"):
        result = pnp_cleaner.remove_bluetooth_device_win32(MAC, code_out=captured_codes)

    assert isinstance(pnp_cleaner.BLUETOOTH_ADDRESS(), pnp_cleaner.BLUETOOTH_ADDRESS)
    assert ctypes.sizeof(pnp_cleaner.BLUETOOTH_ADDRESS) == 8
    assert fake_library.BluetoothRemoveDevice.addresses == [0xAABBCCDDEE01]
    assert captured_codes == [return_code]
    assert result is expected_ok
    assert str(return_code) in caplog.text
    cache = pnp_cleaner.CacheCleanResult(
        mac=MAC,
        display_name="Mando",
        unpair=UnpairResult(mac=MAC),
        cleanup=CleanupResult(mac=MAC, display_name="Mando", elevated=True),
        win32_removed=result,
        win32_code=return_code,
    )
    assert summary_fragment in cache.summary_message()


def test_remove_bluetooth_device_win32_handles_library_failure_and_invalid_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_call(mac_int: int) -> tuple[int, str | None]:
        return -1, "bthprops.cpl no disponible"

    monkeypatch.setattr(pnp_cleaner, "_call_bluetooth_remove_device", broken_call)
    codes: list[int] = []
    assert pnp_cleaner.remove_bluetooth_device_win32(MAC, code_out=codes) is False
    assert codes == [-1]
    with pytest.raises(ValueError):
        pnp_cleaner.remove_bluetooth_device_win32("not-a-mac")


def test_load_bthprops_library_uses_bthprops_cpl(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[str] = []

    class FakeFn:
        argtypes: Any = None
        restype: Any = None

    class FakeDll:
        BluetoothRemoveDevice = FakeFn()

    def fake_win_dll(name: str, *, use_last_error: bool = False) -> Any:
        created.append(name)
        return FakeDll()

    monkeypatch.setattr(pnp_cleaner, "_bthprops_library", None)
    monkeypatch.setattr(pnp_cleaner, "_bthprops_load_error", None)
    monkeypatch.setattr(pnp_cleaner.os, "name", "nt")
    monkeypatch.setattr(pnp_cleaner.ctypes, "WinDLL", fake_win_dll, raising=False)
    library = pnp_cleaner._load_bthprops_library()
    assert created == ["bthprops.cpl"]
    assert library is not None
    assert library.BluetoothRemoveDevice.argtypes is not None
    monkeypatch.setattr(pnp_cleaner, "_bthprops_library", None)


def test_remove_device_accepts_extra_instance_ids_with_mac_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    extra_valid = "BTHENUM\\DEV_AABBCCDDEE01\\RESIDUAL_NODE"
    removed_ids: list[str] = []
    monkeypatch.setattr(pnp_cleaner, "is_admin", lambda: True)
    monkeypatch.setattr(pnp_cleaner, "find_device_nodes", lambda mac, *, timeout=30.0: [])
    monkeypatch.setattr(
        pnp_cleaner,
        "remove_pnp_node",
        lambda node_id, *, timeout=30.0: removed_ids.append(node_id) or (True, "ok"),
    )

    result = remove_device(
        MAC,
        "PS4",
        instance_ids=[
            extra_valid,
            extra_valid,
            "USB\\VID_054C&PID_09CC\\AABBCCDDEE01",
            "BTHENUM\\DEV_CCDDEEFF0011\\OTRO",
            "",
        ],
    )

    assert [node.instance_id for node in result.removed] == [extra_valid]
    assert removed_ids == [extra_valid]

# --------------------------------------------------------------------------
# Win32 active Classic inquiry fallback (BluetoothFindFirstDevice)
# --------------------------------------------------------------------------


def test_mac_from_ull_and_inquiry_struct_sizes() -> None:
    assert mac_from_ull(0xAABBCCDDEEFF) == "AA:BB:CC:DD:EE:FF"
    assert mac_from_ull(0x123456789ABC) == "12:34:56:78:9A:BC"
    assert ctypes.sizeof(pnp_cleaner.BLUETOOTH_DEVICE_SEARCH_PARAMS) == 40
    assert ctypes.sizeof(pnp_cleaner.BLUETOOTH_DEVICE_INFO) == 560


def test_inquiry_classic_devices_runs_active_win32_inquiry(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    state = {"index": 0, "closed": None}
    devices_data = [
        ("Pro Controller", 0xAABBCCDDEE01, False, False, False),
        ("Gamepad Pro", 0xAABBCCDDEE02, True, True, False),
    ]

    def fill_info(info: Any, entry: tuple[str, int, bool, bool, bool]) -> None:
        name, address, remembered, authenticated, connected = entry
        info.Address.ullLong = address
        info.szName = name
        info.fRemembered = int(remembered)
        info.fAuthenticated = int(authenticated)
        info.fConnected = int(connected)

    class FakeFindFirst:
        argtypes: Any = None
        restype: Any = None

        def __call__(self, search_pointer: Any, info_pointer: Any) -> int:
            search = search_pointer._obj
            captured["search"] = {
                "dwSize": int(search.dwSize),
                "fReturnAuthenticated": int(search.fReturnAuthenticated),
                "fReturnRemembered": int(search.fReturnRemembered),
                "fReturnUnknown": int(search.fReturnUnknown),
                "fReturnConnected": int(search.fReturnConnected),
                "fIssueInquiry": int(search.fIssueInquiry),
                "cTimeoutMultiplier": int(search.cTimeoutMultiplier),
                "hRadio": search.hRadio,
            }
            captured["info_size"] = int(info_pointer._obj.dwSize)
            fill_info(info_pointer._obj, devices_data[0])
            state["index"] = 1
            return 4242

    class FakeFindNext:
        argtypes: Any = None
        restype: Any = None

        def __call__(self, handle: int, info_pointer: Any) -> int:
            captured.setdefault("handles", []).append(handle)
            if state["index"] >= len(devices_data):
                return 0
            fill_info(info_pointer._obj, devices_data[state["index"]])
            state["index"] += 1
            return 1

    class FakeFindClose:
        argtypes: Any = None
        restype: Any = None

        def __call__(self, handle: int) -> int:
            state["closed"] = handle
            return 1

    class FakeLibrary:
        BluetoothFindFirstDevice = FakeFindFirst()
        BluetoothFindNextDevice = FakeFindNext()
        BluetoothFindDeviceClose = FakeFindClose()

    monkeypatch.setattr(pnp_cleaner, "_load_bthprops_library", lambda: FakeLibrary())

    devices = inquiry_classic_devices(timeout_multiplier=4)

    assert [device.name for device in devices] == ["Pro Controller", "Gamepad Pro"]
    assert [device.mac for device in devices] == ["AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"]
    assert devices[0].remembered is False
    assert devices[1].remembered is True and devices[1].authenticated is True
    assert captured["search"]["dwSize"] == ctypes.sizeof(pnp_cleaner.BLUETOOTH_DEVICE_SEARCH_PARAMS)
    assert captured["search"]["fReturnAuthenticated"] == 1
    assert captured["search"]["fReturnRemembered"] == 1
    assert captured["search"]["fReturnUnknown"] == 1
    assert captured["search"]["fReturnConnected"] == 1
    assert captured["search"]["fIssueInquiry"] == 1
    assert captured["search"]["cTimeoutMultiplier"] == 4
    assert captured["search"]["hRadio"] is None
    assert captured["info_size"] == ctypes.sizeof(pnp_cleaner.BLUETOOTH_DEVICE_INFO)
    assert captured["handles"] == [4242, 4242]
    assert state["closed"] == 4242


def test_inquiry_classic_devices_clamps_multiplier_and_handles_missing_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, int] = {}

    class FakeFindFirst:
        argtypes: Any = None
        restype: Any = None

        def __call__(self, search_pointer: Any, info_pointer: Any) -> None:
            captured["multiplier"] = int(search_pointer._obj.cTimeoutMultiplier)
            return None

    class FakeLibrary:
        def __init__(self) -> None:
            self.BluetoothFindFirstDevice = FakeFindFirst()
            self.BluetoothFindNextDevice = lambda *_args: 0  # noqa: E731
            self.BluetoothFindDeviceClose = lambda *_args: 1  # noqa: E731

    monkeypatch.setattr(pnp_cleaner, "_load_bthprops_library", lambda: FakeLibrary())
    assert inquiry_classic_devices(timeout_multiplier=0) == []
    assert captured["multiplier"] == 1
    assert inquiry_classic_devices(timeout_multiplier=999) == []
    assert captured["multiplier"] == 48

    def broken_loader() -> Any:
        raise PnpCleanerError("bthprops.cpl ausente")

    monkeypatch.setattr(pnp_cleaner, "_load_bthprops_library", broken_loader)
    assert inquiry_classic_devices(timeout_multiplier=4) == []

    class MissingFunctionsLibrary:
        pass

    monkeypatch.setattr(pnp_cleaner, "_load_bthprops_library", lambda: MissingFunctionsLibrary())
    assert inquiry_classic_devices(timeout_multiplier=4) == []
