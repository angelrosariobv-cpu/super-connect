from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from src.core import bluetooth_manager, pnp_cleaner
from src.core.bluetooth_manager import (
    BluetoothManager,
    _pair_status_message,
    _parse_watcher_info,
    parse_windows_bluetooth_records,
)
from src.core.models import (
    ConnectionProtocol,
    ConnectionState,
    ConnectionStatus,
    ControllerProfile,
    DeviceType,
)
from src.core.pnp_cleaner import CleanupResult, PnpCleanerError, PnpNode

MAC1 = "AA:BB:CC:DD:EE:01"
MAC2 = "AA:BB:CC:DD:EE:02"
MAC3 = "AA:BB:CC:DD:EE:03"
MAC4 = "AA:BB:CC:DD:EE:04"
MAC5 = "AA:BB:CC:DD:EE:05"
MAC6 = "AA:BB:CC:DD:EE:06"
MAC9 = "AA:BB:CC:DD:EE:09"


def compact(mac: str) -> str:
    return mac.replace(":", "")


def primary_record(mac: str, name: str, *, ble: bool = False) -> dict[str, Any]:
    prefix = "BTHLE" if ble else "BTHENUM"
    instance = f"{prefix}\\DEV_{compact(mac)}\\8&2A485BA0&1&BLUETOOTHDEVICE_{compact(mac)}"
    return {
        "FriendlyName": name,
        "InstanceId": instance,
        "Status": "OK",
        "Present": True,
        "Class": "Bluetooth",
    }


def service_record(mac: str, name: str, vid8: str, pid4: str) -> dict[str, Any]:
    instance = (
        f"BTHENUM\\{{00001200-0000-1000-8000-00805F9B34FB}}_VID&{vid8}_PID&{pid4}"
        f"\\8&2A485BA0&1&{compact(mac)}_C00000000"
    )
    return {
        "FriendlyName": name,
        "InstanceId": instance,
        "Status": "OK",
        "Present": True,
        "Class": "Bluetooth",
    }


# --------------------------------------------------------------------------
# Windows PnP parsing
# --------------------------------------------------------------------------


def sample_windows_records() -> list[dict[str, Any]]:
    return [
        primary_record(MAC1, "Pro Controller"),
        service_record(MAC1, "Servicio de identificación de dispositivos", "0002057E", "2009"),
        primary_record(MAC2, "Wireless Controller"),
        service_record(MAC2, "Servicio de detección de servicios", "0002054C", "09CC"),
        service_record(MAC2, "Servicio de identificador", "0002054C", "09CC"),
        primary_record(MAC3, "Wireless Controller"),
        service_record(MAC3, "Servicio de identificador", "00021A2B", "3C4D"),
        primary_record(MAC4, "Gamepad Pro"),
        primary_record(MAC5, "DualSense Wireless Controller", ble=True),
        service_record(MAC5, "Servicio GATT", "0002054C", "0CE6"),
        primary_record(MAC6, "Gamepad Pro"),
        primary_record(MAC6, "Gamepad Pro", ble=True),
        # Service node without a primary device node: must never become a row.
        service_record(MAC9, "Servicio huérfano", "0002054C", "09CC"),
        {
            "FriendlyName": "Bluetooth Device (RFCOMM Protocol TDI)",
            "InstanceId": "BTH\\MS_RFCOMM\\7&2690852&0&0",
            "Status": "OK",
            "Present": True,
            "Class": "Bluetooth",
        },
        {
            "FriendlyName": "Realtek Bluetooth 5 Adapter",
            "InstanceId": "USB\\VID_0BDA&PID_B00C\\00E04C000001",
            "Status": "OK",
            "Present": True,
            "Class": "Bluetooth",
        },
        {
            "FriendlyName": "Cubitt Headphones Lite",
            "InstanceId": f"BTHENUM\\DEV_{compact('AA:BB:CC:DD:EE:07')}\\8&1",
            "Status": "OK",
            "Present": True,
            "Class": "Bluetooth",
        },
        service_record("AA:BB:CC:DD:EE:07", "Servicio A2DP", "000105D6", "000A"),
    ]


def test_parse_windows_records_classifies_all_required_profiles() -> None:
    devices = parse_windows_bluetooth_records(sample_windows_records())
    by_mac = {device.mac: device for device in devices}

    switch = by_mac[MAC1]
    assert switch.device_type is DeviceType.SWITCH_PRO
    assert switch.protocol is ConnectionProtocol.CLASSIC
    assert (switch.vendor_id, switch.product_id) == ("057E", "2009")

    ds4 = by_mac[MAC2]
    assert ds4.device_type is DeviceType.DUALSHOCK4
    assert ds4.vendor_id == "054C" and ds4.product_id == "09CC"
    assert ds4.protocol is ConnectionProtocol.CLASSIC

    clone = by_mac[MAC3]
    assert clone.device_type is DeviceType.PS4_CLONE
    assert clone.vendor_id == "1A2B" and clone.product_id == "3C4D"
    assert clone.protocol is ConnectionProtocol.CLASSIC

    hybrid = by_mac[MAC4]
    assert hybrid.device_type is DeviceType.HYBRID
    assert hybrid.protocol is ConnectionProtocol.AUTO

    dualsense = by_mac[MAC5]
    assert dualsense.device_type is DeviceType.DUALSENSE
    assert dualsense.vendor_id == "054C" and dualsense.product_id == "0CE6"
    assert dualsense.protocol is ConnectionProtocol.CLASSIC

    dual_transport = by_mac[MAC6]
    assert dual_transport.device_type is DeviceType.HYBRID
    assert dual_transport.protocol is ConnectionProtocol.AUTO
    assert dual_transport.node_count == 2

    headphones = by_mac["AA:BB:CC:DD:EE:07"]
    assert headphones.device_type is DeviceType.GENERIC
    assert headphones.vendor_id == "05D6"

    # Orphan service nodes, RFCOMM TDI and USB adapters are not candidates.
    assert MAC9 not in by_mac
    assert len(devices) == 7
    assert all(device.paired is True and device.source == "windows" for device in devices)
    # Controller families sort before generic devices.
    assert devices[-1].device_type is DeviceType.GENERIC


def test_parse_windows_records_prefers_sony_hint_when_services_conflict() -> None:
    records = [
        primary_record(MAC1, "Wireless Controller"),
        service_record(MAC1, "Generic GATT", "00021234", "5678"),
        service_record(MAC1, "Sony HID", "0002054C", "05C4"),
    ]
    devices = parse_windows_bluetooth_records(records)
    assert len(devices) == 1
    assert devices[0].device_type is DeviceType.DUALSHOCK4
    assert devices[0].vendor_id == "054C"


def test_parse_windows_records_handles_empty_and_bad_input() -> None:
    assert parse_windows_bluetooth_records([]) == []
    bad = [{"FriendlyName": "X", "InstanceId": "BTHENUM\\DEV_NOT_A_MAC\\1"}, "nonsense"]  # type: ignore[list-item]
    assert parse_windows_bluetooth_records(bad) == []


def test_parse_watcher_info_extracts_mac_and_name() -> None:
    info = SimpleNamespace(
        id="Bluetooth#Bluetooth02:00:00:00:00:aa-aa:bb:cc:dd:ee:01",
        name="DualSense Wireless Controller",
        pairing=SimpleNamespace(is_paired=False),
    )
    assert _parse_watcher_info(info) == ("DualSense Wireless Controller", MAC1, False)
    info_ble = SimpleNamespace(
        id="BluetoothLE#BluetoothLE02:00:00:00:00:aa-aa:bb:cc:dd:ee:02",
        name="Gamepad Pro",
        pairing=SimpleNamespace(is_paired=True),
    )
    assert _parse_watcher_info(info_ble) == ("Gamepad Pro", MAC2, True)
    assert _parse_watcher_info(SimpleNamespace(id="garbage", name="X")) is None
    assert _parse_watcher_info(SimpleNamespace(id=info.id, name="")) is None


# --------------------------------------------------------------------------
# Pairing stages with fake WinRT / Bleak objects
# --------------------------------------------------------------------------


class FakeStatus:
    def __init__(self, name: str) -> None:
        self.name = name


class FakePairing:
    def __init__(
        self,
        *,
        is_paired: bool = False,
        status: str = "PAIRED",
        exc: BaseException | None = None,
        delay: float = 0.0,
    ) -> None:
        self.is_paired = is_paired
        self.status = status
        self.exc = exc
        self.delay = delay
        self.pair_calls = 0

    async def pair_async(self) -> Any:
        self.pair_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(status=FakeStatus(self.status))


class FakeClassicDevice:
    def __init__(self, pairing: FakePairing, connection_status: int = 0) -> None:
        self.pairing = pairing
        self.device_information = SimpleNamespace(pairing=pairing)
        self.connection_status = connection_status
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeBluetoothDevice:
    queue: list[Any] = []
    calls: list[int] = []

    @classmethod
    async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
        cls.calls.append(mac_int)
        if not cls.queue:
            return None
        return cls.queue.pop(0)


class FakeLEDevice(FakeClassicDevice):
    pass


class FakeBluetoothLEDevice:
    queue: list[Any] = []
    calls: list[int] = []

    @classmethod
    async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
        cls.calls.append(mac_int)
        if not cls.queue:
            return None
        return cls.queue.pop(0)


def install_fake_winrt(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeBluetoothDevice.queue = []
    FakeBluetoothDevice.calls = []
    FakeBluetoothLEDevice.queue = []
    FakeBluetoothLEDevice.calls = []
    monkeypatch.setattr(bluetooth_manager, "BluetoothDevice", FakeBluetoothDevice)
    monkeypatch.setattr(bluetooth_manager, "BluetoothLEDevice", FakeBluetoothLEDevice)
    monkeypatch.setattr(
        bluetooth_manager,
        "BluetoothConnectionStatus",
        SimpleNamespace(CONNECTED=1, DISCONNECTED=0),
    )


def install_fake_bleak(monkeypatch: pytest.MonkeyPatch, results: list[Any]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def find_device_by_address(address: str, timeout: float = 10.0) -> Any:
        calls.append({"address": address, "timeout": timeout})
        if not results:
            return None
        return results.pop(0)

    monkeypatch.setattr(bluetooth_manager, "BleakScanner", SimpleNamespace(find_device_by_address=find_device_by_address))
    return calls


def make_profile(protocol: ConnectionProtocol = ConnectionProtocol.CLASSIC) -> ControllerProfile:
    return ControllerProfile(
        id="controller-1",
        alias="Mando de prueba",
        mac=MAC2,
        device_type=DeviceType.DUALSHOCK4,
        protocol=protocol,
    )


def test_pair_classic_success_calls_pair_async_and_closes_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_winrt(monkeypatch)
    pairing = FakePairing(status="PAIRED")
    device = FakeClassicDevice(pairing)
    FakeBluetoothDevice.queue = [device]
    manager = BluetoothManager(state_delay=0.0)

    result = asyncio.run(manager._pair_classic(make_profile()))

    assert result.success is True
    assert pairing.pair_calls == 1
    assert device.closed is True
    assert FakeBluetoothDevice.calls == [int(compact(MAC2), 16)]
    assert result.code == "paired"


def test_pair_classic_already_paired_and_connected_skips_pair_async(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_winrt(monkeypatch)
    pairing = FakePairing(is_paired=True)
    device = FakeClassicDevice(pairing, connection_status=1)
    FakeBluetoothDevice.queue = [device]
    manager = BluetoothManager(state_delay=0.0)

    result = asyncio.run(manager._pair_classic(make_profile()))

    assert result.success is True
    assert result.code == "already_connected"
    assert pairing.pair_calls == 0
    assert device.closed is True


def test_pair_classic_stale_pairing_reports_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_winrt(monkeypatch)
    pairing = FakePairing(is_paired=True)
    device = FakeClassicDevice(pairing, connection_status=0)
    FakeBluetoothDevice.queue = [device]
    manager = BluetoothManager(state_delay=0.0)

    result = asyncio.run(manager._pair_classic(make_profile()))

    assert result.success is False
    assert result.code == "stale_pairing"
    assert "Solo limpiar caché" in result.message
    assert pairing.pair_calls == 0
    assert device.closed is True


def test_pair_classic_not_found_and_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_winrt(monkeypatch)
    manager = BluetoothManager(state_delay=0.0)

    result = asyncio.run(manager._pair_classic(make_profile()))
    assert result.success is False and result.code == "not_found"
    assert "No se encontró" in result.message

    pairing = FakePairing(exc=OSError("Bluetooth está desactivado"))
    FakeBluetoothDevice.queue = [FakeClassicDevice(pairing)]
    result = asyncio.run(manager._pair_classic(make_profile()))
    assert result.success is False and result.code == "exception"
    assert "Bluetooth está desactivado" in result.message


def test_pair_classic_timeout_and_failure_statuses(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_winrt(monkeypatch)
    manager = BluetoothManager(classic_timeout=0.03, state_delay=0.0)
    pairing = FakePairing(delay=0.2)
    FakeBluetoothDevice.queue = [FakeClassicDevice(pairing)]
    result = asyncio.run(manager._pair_classic(make_profile()))
    assert result.success is False and result.code == "pair_timeout"
    assert "tiempo de espera" in result.message

    pairing = FakePairing(status="AUTHENTICATION_TIMEOUT")
    FakeBluetoothDevice.queue = [FakeClassicDevice(pairing)]
    result = asyncio.run(manager._pair_classic(make_profile()))
    assert result.success is False and result.code == "authentication_timeout"
    assert "no respondió a tiempo" in result.message


@pytest.mark.parametrize(
    ("status", "expected_success", "fragment"),
    [
        ("PAIRED", True, "Emparejamiento completado"),
        ("ALREADY_PAIRED", True, "ya estaba emparejado"),
        ("CONNECTION_REJECTED", False, "rechazó la conexión"),
        ("ACCESS_DENIED", False, "administrador"),
        ("NO_SUPPORTED_PROFILES", False, "perfil HID"),
        ("SOMETHING_NEW", False, "SOMETHING_NEW"),
    ],
)
def test_pair_status_message_mapping(status: str, expected_success: bool, fragment: str) -> None:
    result = _pair_status_message(SimpleNamespace(status=FakeStatus(status)))
    assert result.success is expected_success
    assert fragment in result.message


def test_pair_ble_not_advertising(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_winrt(monkeypatch)
    scan_calls = install_fake_bleak(monkeypatch, [])
    manager = BluetoothManager(advertisement_timeout=0.05, state_delay=0.0)
    profile = make_profile(ConnectionProtocol.BLE)

    result = asyncio.run(manager._pair_ble(profile))

    assert result.success is False and result.code == "not_advertising"
    assert "BLE" in result.message
    assert len(scan_calls) == 1 and scan_calls[0]["address"] == MAC2


def test_pair_ble_scans_then_pairs(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_winrt(monkeypatch)
    scan_calls = install_fake_bleak(monkeypatch, [SimpleNamespace(address=MAC2)])
    pairing = FakePairing(status="PAIRED")
    device = FakeLEDevice(pairing)
    FakeBluetoothLEDevice.queue = [None, device]
    manager = BluetoothManager(advertisement_timeout=0.5, state_delay=0.0)

    result = asyncio.run(manager._pair_ble(make_profile(ConnectionProtocol.BLE)))

    assert result.success is True
    assert pairing.pair_calls == 1
    assert device.closed is True
    assert len(scan_calls) == 1
    assert len(FakeBluetoothLEDevice.calls) == 2


def test_pair_ble_found_but_cannot_open(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_winrt(monkeypatch)
    install_fake_bleak(monkeypatch, [SimpleNamespace(address=MAC2)])
    FakeBluetoothLEDevice.queue = [None, None]
    manager = BluetoothManager(advertisement_timeout=0.05, state_delay=0.0)
    result = asyncio.run(manager._pair_ble(make_profile(ConnectionProtocol.BLE)))
    assert result.success is False and result.code == "open_failed"


# --------------------------------------------------------------------------
# reconnect() orchestration
# --------------------------------------------------------------------------


def make_cleanup(
    *,
    removed: int = 1,
    failed: int = 0,
    elevated: bool = True,
    mac: str = MAC2,
) -> CleanupResult:
    nodes = [PnpNode(instance_id=f"BTHENUM\\DEV_{compact(mac)}\\{index}") for index in range(removed + failed)]
    result = CleanupResult(mac=mac, display_name="Mando de prueba", nodes_found=nodes, elevated=elevated)
    result.removed = nodes[:removed]
    if failed:
        result.nodes_found = nodes
        result.failed = [(node, "pnputil devolvió el código 5.") for node in nodes[removed:]]
    return result


def patch_cleanup(monkeypatch: pytest.MonkeyPatch, factory: Any) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def fake_remove(mac: str, name: str = "", *, timeout: float = 30.0, dry_run: bool = False) -> CleanupResult:
        calls.append((mac, name))
        return factory(mac, name)

    monkeypatch.setattr(pnp_cleaner, "remove_device", fake_remove)
    return calls


def test_reconnect_classic_happy_path_emits_progress_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup())
    calls: list[str] = []

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("classic")
        return bluetooth_manager.PairAttemptResult(True, "Emparejamiento completado.", code="paired")

    async def fake_ble(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("ble")
        return bluetooth_manager.PairAttemptResult(True, "ble", code="paired")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    monkeypatch.setattr(manager, "_pair_ble", fake_ble)
    statuses: list[ConnectionStatus] = []

    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append))

    assert outcome.success is True
    assert outcome.state is ConnectionState.CONNECTED
    assert outcome.method == "classic"
    assert outcome.removed_nodes == 1
    assert calls == ["classic"]
    assert [status.state for status in statuses] == [
        ConnectionState.CLEANING,
        ConnectionState.WAITING,
        ConnectionState.PAIRING,
        ConnectionState.CONNECTED,
    ]
    assert "1 nodo(s) BTHENUM/BTHLE eliminado(s)" in statuses[1].detail
    assert "Classic HID" in statuses[2].detail
    assert "conectado por Classic HID" in statuses[3].detail


def test_reconnect_auto_falls_back_to_ble(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup(removed=2))
    calls: list[str] = []

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("classic")
        return bluetooth_manager.PairAttemptResult(False, "No se encontró el mando por Bluetooth Classic.", code="not_found")

    async def fake_ble(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("ble")
        return bluetooth_manager.PairAttemptResult(True, "Emparejamiento completado.", code="paired")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    monkeypatch.setattr(manager, "_pair_ble", fake_ble)
    statuses: list[ConnectionStatus] = []
    profile = make_profile(ConnectionProtocol.AUTO)
    profile.device_type = DeviceType.HYBRID

    outcome = asyncio.run(manager.reconnect(profile, on_progress=statuses.append))

    assert outcome.success is True
    assert outcome.method == "ble"
    assert calls == ["classic", "ble"]
    states = [status.state for status in statuses]
    assert states == [
        ConnectionState.CLEANING,
        ConnectionState.WAITING,
        ConnectionState.PAIRING,
        ConnectionState.WAITING,
        ConnectionState.PAIRING,
        ConnectionState.CONNECTED,
    ]
    assert "Classic HID no respondió" in statuses[3].detail
    assert "Bluetooth Low Energy" in statuses[3].detail
    assert "conectado por BLE" in statuses[5].detail


def test_reconnect_ble_only_never_calls_classic(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup(removed=0, failed=0, elevated=False))
    calls: list[str] = []

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("classic")
        raise AssertionError("classic should not be called for a BLE profile")

    async def fake_ble(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("ble")
        return bluetooth_manager.PairAttemptResult(True, "Emparejamiento completado.")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    monkeypatch.setattr(manager, "_pair_ble", fake_ble)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(
        manager.reconnect(make_profile(ConnectionProtocol.BLE), on_progress=statuses.append)
    )
    assert outcome.success is True and outcome.method == "ble" and outcome.removed_nodes == 0
    assert calls == ["ble"]
    assert "No se encontraron nodos PnP fantasma" in statuses[1].detail


def test_reconnect_auto_reports_both_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup())

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        return bluetooth_manager.PairAttemptResult(False, "Falló Classic.", detail="st=FAILED")

    async def fake_ble(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        return bluetooth_manager.PairAttemptResult(False, "Falló BLE.", detail="no advertising")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    monkeypatch.setattr(manager, "_pair_ble", fake_ble)
    statuses: list[ConnectionStatus] = []
    profile = make_profile(ConnectionProtocol.AUTO)

    outcome = asyncio.run(manager.reconnect(profile, on_progress=statuses.append))

    assert outcome.success is False
    assert outcome.state is ConnectionState.ERROR
    assert "por Classic ni por BLE" in outcome.message
    assert "Classic HID: Falló Classic." in outcome.detail
    assert "BLE: Falló BLE." in outcome.detail
    assert statuses[-1].state is ConnectionState.ERROR
    assert "Falló Classic." in statuses[-1].detail


def test_reconnect_single_transport_failure_does_not_try_ble(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup())
    calls: list[str] = []

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("classic")
        return bluetooth_manager.PairAttemptResult(False, "Falló Classic.")

    async def fake_ble(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("ble")
        return bluetooth_manager.PairAttemptResult(True, "ok")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    monkeypatch.setattr(manager, "_pair_ble", fake_ble)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.reconnect(make_profile(ConnectionProtocol.CLASSIC), on_progress=statuses.append))
    assert outcome.success is False
    assert calls == ["classic"]
    assert [s.state for s in statuses] == [
        ConnectionState.CLEANING,
        ConnectionState.WAITING,
        ConnectionState.PAIRING,
        ConnectionState.ERROR,
    ]


def test_reconnect_without_admin_stops_before_pairing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup(removed=0, failed=1, elevated=False))
    calls: list[str] = []

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        calls.append("classic")
        return bluetooth_manager.PairAttemptResult(True, "unexpected")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append))

    assert outcome.success is False
    assert "administrador" in outcome.message
    assert "pnputil /remove-device" in outcome.detail
    assert calls == []
    assert [s.state for s in statuses] == [ConnectionState.CLEANING, ConnectionState.ERROR]


def test_reconnect_handles_cleanup_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(mac: str, name: str = "", *, timeout: float = 30.0, dry_run: bool = False) -> CleanupResult:
        raise PnpCleanerError("PowerShell no disponible")

    monkeypatch.setattr(pnp_cleaner, "remove_device", boom)
    manager = BluetoothManager(state_delay=0.0)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append))
    assert outcome.success is False
    assert "No se pudo consultar la caché PnP" in outcome.message
    assert "PowerShell no disponible" in outcome.detail
    assert [s.state for s in statuses] == [ConnectionState.CLEANING, ConnectionState.ERROR]


def test_reconnect_partial_cleanup_still_pairs(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup(removed=1, failed=1, elevated=True))

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        return bluetooth_manager.PairAttemptResult(True, "Emparejamiento completado.")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)
    outcome = asyncio.run(manager.reconnect(make_profile()))
    assert outcome.success is True
    assert "Avisos de limpieza" in outcome.detail
    assert outcome.removed_nodes == 1


def test_clean_only_emits_ready_and_never_pairs(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup(removed=2))

    async def fail_pair(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        raise AssertionError("clean_only must not pair")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fail_pair)
    monkeypatch.setattr(manager, "_pair_ble", fail_pair)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append, clean_only=True))
    assert outcome.success is True
    assert outcome.clean_only is True
    assert outcome.state is ConnectionState.READY
    assert outcome.removed_nodes == 2
    assert [s.state for s in statuses] == [ConnectionState.CLEANING, ConnectionState.READY]
    assert "2 nodo(s) BTHENUM/BTHLE eliminado(s)" in statuses[1].detail


def test_clean_only_requires_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup(removed=0, failed=1, elevated=False))
    manager = BluetoothManager(state_delay=0.0)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append, clean_only=True))
    assert outcome.success is False
    assert "administrador" in outcome.message
    assert [s.state for s in statuses] == [ConnectionState.CLEANING, ConnectionState.ERROR]


def test_progress_callback_exception_does_not_abort(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cleanup(monkeypatch, lambda mac, name: make_cleanup())

    async def fake_classic(profile: ControllerProfile) -> bluetooth_manager.PairAttemptResult:
        return bluetooth_manager.PairAttemptResult(True, "ok")

    manager = BluetoothManager(state_delay=0.0)
    monkeypatch.setattr(manager, "_pair_classic", fake_classic)

    def exploding_callback(status: ConnectionStatus) -> None:
        raise RuntimeError("UI callback failure")

    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=exploding_callback))
    assert outcome.success is True


def test_reconnect_unavailable_winsdk_emits_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bluetooth_manager, "_WINSDK_IMPORT_ERROR", ImportError("no winsdk"))
    monkeypatch.setattr(bluetooth_manager, "BluetoothDevice", None)
    manager = BluetoothManager(state_delay=0.0)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append))
    assert outcome.success is False
    assert [s.state for s in statuses] == [ConnectionState.ERROR]
    assert "winsdk" in outcome.detail
