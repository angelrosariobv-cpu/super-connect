from __future__ import annotations

import asyncio
import ctypes
import threading
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from src.core import bluetooth_manager, pnp_cleaner
from src.core.bluetooth_manager import (
    BluetoothManager,
    _candidate_from_aep_info,
    _candidate_from_ble_detection,
    _candidate_from_watcher_info,
    _extract_aep_mac,
    _pair_status_message,
    _parse_watcher_info,
    match_aep_device_identity,
    match_device_identity,
    parse_windows_bluetooth_records,
    profile_match_names,
)
from src.core.models import (
    ConnectionProtocol,
    ConnectionState,
    ConnectionStatus,
    ControllerProfile,
    DeviceType,
)
from src.core.pnp_cleaner import (
    CacheCleanResult,
    ClassicInquiryDevice,
    CleanupResult,
    PnpCleanerError,
    PnpNode,
    UnpairResult,
)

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
# Live pairing search (DeviceWatcher + BleakScanner, MAC or name matching)
# --------------------------------------------------------------------------


SELECTOR_UNPAIRED = "SELECTOR_CLASSIC_UNPAIRED"
SELECTOR_PAIRED = "SELECTOR_CLASSIC_PAIRED"


class FakeStatus:
    def __init__(self, name: str) -> None:
        self.name = name


class FakePairingRequestedArgs:
    def __init__(self, pairing_kind: Any = None) -> None:
        self.pairing_kind = pairing_kind
        self.accept_calls = 0

    def accept(self) -> None:
        self.accept_calls += 1


class FakeCustomPairing:
    """Fake DeviceInformationCustomPairing for CONFIRM_ONLY pairing."""

    def __init__(
        self,
        *,
        status: str = "PAIRED",
        exc: BaseException | None = None,
        delay: float = 0.0,
        log: list[str] | None = None,
        on_request_exc: BaseException | None = None,
    ) -> None:
        self.status = status
        self.exc = exc
        self.delay = delay
        self.log = log if log is not None else []
        self.on_request_exc = on_request_exc
        self._next_token = 1
        self.handlers: list[tuple[int, Any]] = []
        self.added_tokens: list[int] = []
        self.removed_tokens: list[int] = []
        self.pair_calls: list[Any] = []
        self.request_args: list[FakePairingRequestedArgs] = []

    def add_pairing_requested(self, handler: Any) -> int:
        token = self._next_token
        self._next_token += 1
        self.handlers.append((token, handler))
        self.added_tokens.append(token)
        return token

    def remove_pairing_requested(self, token: int) -> None:
        self.removed_tokens.append(token)
        self.handlers = [(item, handler) for item, handler in self.handlers if item != token]

    async def pair_async(self, pairing_kinds: Any) -> Any:
        self.pair_calls.append(pairing_kinds)
        self.log.append("custom_pair")
        if self.on_request_exc is not None:
            raise self.on_request_exc
        accepted = True
        for _token, handler in list(self.handlers):
            args = FakePairingRequestedArgs(pairing_kinds)
            self.request_args.append(args)
            handler(self, args)
            accepted = accepted and args.accept_calls > 0
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc is not None:
            raise self.exc
        status = self.status if accepted else "REJECTED_BY_HANDLER"
        return SimpleNamespace(status=FakeStatus(status))


class FakePairing:
    """Fake DeviceInformationPairing recording custom-pair/unpair calls in order."""

    def __init__(
        self,
        *,
        is_paired: bool = False,
        status: str = "PAIRED",
        exc: BaseException | None = None,
        unpair_exc: BaseException | None = None,
        delay: float = 0.0,
        custom: FakeCustomPairing | None = None,
        on_request_exc: BaseException | None = None,
    ) -> None:
        self.is_paired = is_paired
        self.status = status
        self.exc = exc
        self.unpair_exc = unpair_exc
        self.delay = delay
        self.unpair_calls = 0
        self.log: list[str] = []
        self.custom = (
            custom
            if custom is not None
            else FakeCustomPairing(
                status=status,
                exc=exc,
                delay=delay,
                log=self.log,
                on_request_exc=on_request_exc,
            )
        )
        if self.custom.log is not self.log:
            self.custom.log = self.log

    @property
    def pair_calls(self) -> int:
        return len(self.custom.pair_calls) if self.custom is not None else 0

    async def unpair_async(self) -> Any:
        self.unpair_calls += 1
        self.log.append("unpair")
        if self.unpair_exc is not None:
            raise self.unpair_exc
        self.is_paired = False
        return SimpleNamespace(status=FakeStatus("UNPAIRED"))


def make_watcher_info(
    name: str,
    mac: str,
    *,
    pairing: FakePairing | None = None,
    paired: bool = False,
    properties: dict[str, Any] | None = None,
) -> Any:
    return SimpleNamespace(
        id=f"Bluetooth#Bluetooth02:00:00:00:00:aa-{mac.lower()}",
        name=name,
        pairing=pairing if pairing is not None else FakePairing(is_paired=paired),
        properties=properties,
    )


def make_ble_detection(
    name: str | None,
    address: str,
    *,
    local_name: str | None = None,
    rssi: int = -58,
) -> tuple[Any, Any]:
    device = SimpleNamespace(name=name, address=address)
    advertisement = SimpleNamespace(local_name=local_name, rssi=rssi)
    return device, advertisement


class FakeLEDevice:
    def __init__(self, pairing: FakePairing) -> None:
        self.device_information = SimpleNamespace(pairing=pairing)
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeBluetoothLEDevice:
    queue: list[Any] = []
    calls: list[int] = []

    @classmethod
    async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
        cls.calls.append(mac_int)
        if not cls.queue:
            return None
        return cls.queue.pop(0)


def install_live_search(
    monkeypatch: pytest.MonkeyPatch,
    *,
    unpaired: list[Any] | None = None,
    paired: list[Any] | None = None,
    aep: list[Any] | None = None,
    ble: list[tuple[Any, Any]] | None = None,
    classic_error: BaseException | None = None,
    ble_start_error: BaseException | None = None,
    ble_devices: list[Any] | None = None,
    from_id_results: dict[str, Any] | None = None,
) -> tuple[Any, type[FakeBluetoothLEDevice]]:
    """Install fake AEP watchers, DeviceInformation and BleakScanner."""

    created = SimpleNamespace(
        watchers=[],
        scanners=[],
        aqs_filter="",
        requested_properties=[],
        kind=None,
        plan={
            bluetooth_manager._CLASSIC_AEP_AQS: (
                list(unpaired or []) + list(paired or []) + list(aep or [])
            )
        },
        from_id_results=dict(from_id_results or {}),
        from_id_calls=[],
    )

    class FakeWatcher:
        def __init__(self, selector: str, infos: list[Any]) -> None:
            self.selector = selector
            self.infos = infos
            self.handlers: list[Any] = []
            self.updated_handlers: list[Any] = []
            self.started = False
            self.stopped = False

        def add_added(self, handler: Any) -> None:
            self.handlers.append(handler)

        def add_updated(self, handler: Any) -> None:
            self.updated_handlers.append(handler)

        def start(self) -> None:
            self.started = True
            loop = asyncio.get_running_loop()
            for info in self.infos:
                loop.call_soon(self._emit, info)

        def _emit(self, info: Any) -> None:
            if self.stopped:
                return
            for handler in self.handlers:
                handler(self, info)

        def stop(self) -> None:
            self.stopped = True

    class FakeBluetoothDevice:
        @classmethod
        async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
            return None

    class FakeDeviceInformation:
        @staticmethod
        def create_watcher(aqs_filter: str, properties: list[str], kind: Any) -> Any:
            created.aqs_filter = aqs_filter
            created.requested_properties = list(properties)
            created.kind = kind
            if classic_error is not None:
                raise classic_error
            watcher = FakeWatcher(aqs_filter, created.plan.get(aqs_filter, []))
            created.watchers.append(watcher)
            return watcher

        @staticmethod
        async def create_from_id_async(identifier: str) -> Any:
            created.from_id_calls.append(identifier)
            return created.from_id_results.get(identifier)

    class FakeBluetoothAdapter:
        @staticmethod
        async def get_default_async() -> Any:
            return SimpleNamespace(bluetooth_address=0x0200000000AA)

    class FakeBleakScanner:
        def __init__(self, detection_callback: Any = None, scanning_mode: str = "active") -> None:
            self.callback = detection_callback
            self.scanning_mode = scanning_mode
            self.started = False
            self.stopped = False
            created.scanners.append(self)

        async def start(self) -> None:
            if ble_start_error is not None:
                raise ble_start_error
            self.started = True
            loop = asyncio.get_running_loop()
            for index, (device, advertisement) in enumerate(ble or []):
                loop.call_later(0.01 * (index + 1), self._emit, device, advertisement)

        def _emit(self, device: Any, advertisement: Any) -> None:
            if not self.stopped and self.callback is not None:
                self.callback(device, advertisement)

        async def stop(self) -> None:
            self.stopped = True

    FakeBluetoothLEDevice.queue = list(ble_devices or [])
    FakeBluetoothLEDevice.calls = []
    monkeypatch.setattr(bluetooth_manager, "BluetoothDevice", FakeBluetoothDevice)
    monkeypatch.setattr(bluetooth_manager, "BluetoothAdapter", FakeBluetoothAdapter)
    monkeypatch.setattr(bluetooth_manager, "DeviceInformation", FakeDeviceInformation)
    monkeypatch.setattr(
        bluetooth_manager,
        "DeviceInformationKind",
        SimpleNamespace(ASSOCIATION_ENDPOINT=5),
    )
    monkeypatch.setattr(
        bluetooth_manager,
        "DevicePairingKinds",
        SimpleNamespace(CONFIRM_ONLY="CONFIRM_ONLY"),
    )
    monkeypatch.setattr(bluetooth_manager, "BluetoothLEDevice", FakeBluetoothLEDevice)
    monkeypatch.setattr(bluetooth_manager, "BleakScanner", FakeBleakScanner)
    return created, FakeBluetoothLEDevice


def make_manager(**overrides: Any) -> BluetoothManager:
    settings: dict[str, Any] = {
        "lookup_timeout": 0.4,
        "classic_timeout": 0.5,
        "ble_timeout": 0.5,
        "search_timeout": 0.25,
        "unpair_timeout": 0.25,
        "pair_retry_delay": 0.0,
        "inquiry_fallback_delay": 6.0,
        "inquiry_timeout_multiplier": 4,
        "disconnect_attempts": 3,
        "disconnect_verify_checks": 1,
        "disconnect_check_delay": 0.0,
    }
    settings.update(overrides)
    return BluetoothManager(**settings)


def make_profile(
    *,
    mac: str = MAC2,
    alias: str = "Mando de prueba",
    original_name: str = "Wireless Controller",
    protocol: ConnectionProtocol = ConnectionProtocol.CLASSIC,
    device_type: DeviceType = DeviceType.DUALSHOCK4,
) -> ControllerProfile:
    return ControllerProfile(
        id="controller-1",
        alias=alias,
        mac=mac,
        device_type=device_type,
        protocol=protocol,
        original_name=original_name,
    )


def test_profile_match_names_uses_original_name_and_alias_but_skips_placeholders() -> None:
    profile = make_profile(alias="PS4 Azul", original_name="Wireless Controller")
    assert profile_match_names(profile) == ["Wireless Controller", "PS4 Azul"]

    duplicate = make_profile(alias="wireless-controller!", original_name="Wireless Controller")
    assert profile_match_names(duplicate) == ["Wireless Controller"]

    placeholder = make_profile(alias="Mando Bluetooth", original_name="")
    assert profile_match_names(placeholder) == []

    alias_only = make_profile(alias="Xbox Wireless Controller", original_name="")
    assert profile_match_names(alias_only) == ["Xbox Wireless Controller"]


def test_match_device_identity_by_mac_ignores_separators_and_case() -> None:
    profile = make_profile(mac="AA:BB:CC:DD:EE:05", original_name="Wireless Controller")
    assert match_device_identity(profile, name="Otro Nombre", mac="aa-bb-cc-dd-ee-05") == (
        "mac",
        "AA:BB:CC:DD:EE:05",
    )
    assert match_device_identity(profile, name="Otro Nombre", mac="aabbccddee05") == (
        "mac",
        "AA:BB:CC:DD:EE:05",
    )


def test_match_device_identity_by_name_with_rotated_mac() -> None:
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        alias="Temu Pro",
        device_type=DeviceType.HYBRID,
        protocol=ConnectionProtocol.AUTO,
    )
    rotated_mac = "AA:BB:CC:DD:EE:99"
    assert match_device_identity(profile, name="GAMEPAD-PRO", mac=rotated_mac) == (
        "name",
        "Gamepad Pro",
    )
    assert match_device_identity(profile, name="Pro Controller", mac=rotated_mac) is None
    assert match_device_identity(profile, name="Wireless Controller", mac=rotated_mac) is None


def test_candidate_from_watcher_info_prefers_mac_and_keeps_device_information() -> None:
    profile = make_profile(mac=MAC2, original_name="Wireless Controller")
    pairing = FakePairing()
    info = make_watcher_info("Otro Nombre", MAC2, pairing=pairing)
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None
    assert candidate.matched_by == "mac"
    assert candidate.mac == MAC2
    assert candidate.transport == "classic"
    assert candidate.device_info is info


def test_candidate_from_watcher_info_matches_by_name_when_mac_rotated() -> None:
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        device_type=DeviceType.HYBRID,
        protocol=ConnectionProtocol.AUTO,
    )
    info = make_watcher_info("gamepad pro", "AA:BB:CC:DD:EE:99", paired=True)
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None
    assert candidate.matched_by == "name"
    assert candidate.matched_value == "Gamepad Pro"
    assert candidate.mac == "AA:BB:CC:DD:EE:99"
    assert candidate.paired is True
    assert candidate.match_description == "nombre «Gamepad Pro»"


def test_candidate_from_ble_detection_matches_mac_or_rotated_name() -> None:
    profile = make_profile(mac="AA:BB:CC:DD:EE:05", original_name="Gamepad Pro")
    device, adv = make_ble_detection("Otro", "aa-bb-cc-dd-ee-05")
    candidate = _candidate_from_ble_detection(profile, device, adv)
    assert candidate is not None
    assert candidate.matched_by == "mac"
    assert candidate.mac == "AA:BB:CC:DD:EE:05"
    assert candidate.transport == "ble"
    assert candidate.rssi == -58

    rotated_device, rotated_adv = make_ble_detection("Gamepad Pro", "AA:BB:CC:DD:EE:77", rssi=-63)
    rotated = _candidate_from_ble_detection(profile, rotated_device, rotated_adv)
    assert rotated is not None
    assert rotated.matched_by == "name"
    assert rotated.matched_value == "Gamepad Pro"
    assert rotated.mac == "AA:BB:CC:DD:EE:77"

    unmatched_device, unmatched_adv = make_ble_detection("Smartwatch", "11:22:33:44:55:66")
    assert _candidate_from_ble_detection(profile, unmatched_device, unmatched_adv) is None


def test_extract_aep_mac_prefers_property_and_falls_back_to_id() -> None:
    info_with_property = SimpleNamespace(
        id="Bluetooth#Bluetooth02:00:00:00:00:aa-aa:bb:cc:dd:ee:99",
        name="Pro Controller",
        properties={"System.Devices.Aep.DeviceAddress": "AA-BB-CC-DD-EE-05"},
    )
    assert _extract_aep_mac(info_with_property) == "AA:BB:CC:DD:EE:05"

    info_with_numeric_property = SimpleNamespace(
        id="Bluetooth#Bluetooth02:00:00:00:00:aa-aa:bb:cc:dd:ee:99",
        name="Pro Controller",
        properties={"System.Devices.Aep.DeviceAddress": 0xAABBCCDDEE07},
    )
    assert _extract_aep_mac(info_with_numeric_property) == "AA:BB:CC:DD:EE:07"

    # Real winsdk 1.0.0b10 returns opaque boxed Objects for AEP properties; the
    # id always embeds the real MAC as the trailing segment.
    info_opaque = SimpleNamespace(
        id="Bluetooth#Bluetooth02:00:00:00:00:aa-AA:BB:CC:DD:EE:06",
        name="Pro Controller",
        properties={"System.Devices.Aep.DeviceAddress": object()},
    )
    assert _extract_aep_mac(info_opaque) == "AA:BB:CC:DD:EE:06"

    info_compact_id = SimpleNamespace(
        id="Bluetooth#Bluetooth02:00:00:00:00:aa-aabbccddee08",
        name="Pro Controller",
        properties=None,
    )
    assert _extract_aep_mac(info_compact_id) == "AA:BB:CC:DD:EE:08"


def test_match_aep_device_identity_contains_pro_controller_and_saved_names() -> None:
    switch_profile = make_profile(
        mac=MAC2,
        alias="Switch Pro",
        original_name="",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.SWITCH_PRO,
    )
    rotated_mac = MAC9
    # Saved alias "Switch Pro" does not appear in "Pro Controller"; the virtual
    # Pro Controller match covers the user's exact scenario.
    assert match_aep_device_identity(
        switch_profile, name="Pro Controller", mac=rotated_mac
    ) == ("name", "Pro Controller")
    assert match_aep_device_identity(
        switch_profile, name="Pro Controller (Bluetooth)", mac=rotated_mac
    ) == ("name", "Pro Controller")
    assert match_aep_device_identity(
        switch_profile, name="Nintendo Switch Pro Controller", mac=rotated_mac
    ) == ("name", "Switch Pro")
    assert match_aep_device_identity(
        switch_profile, name="Otro Mando", mac=MAC2
    ) == ("mac", MAC2)
    assert match_aep_device_identity(
        switch_profile, name="DualSense Wireless Controller", mac=rotated_mac
    ) is None

    hybrid_profile = make_profile(
        mac=MAC2,
        alias="Temu Pro",
        original_name="Gamepad Pro",
        protocol=ConnectionProtocol.AUTO,
        device_type=DeviceType.HYBRID,
    )
    assert match_aep_device_identity(
        hybrid_profile, name="Gamepad Pro (Bluetooth)", mac=rotated_mac
    ) == ("name", "Gamepad Pro")
    assert match_aep_device_identity(
        hybrid_profile, name="Gamepad", mac=rotated_mac
    ) == ("name", "Gamepad Pro")

    ds4_profile = make_profile(
        mac=MAC2,
        alias="PS4 Azul",
        original_name="Wireless Controller",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.DUALSHOCK4,
    )
    # Conflicting brands must not match via substring ("Xbox Wireless Controller").
    assert match_aep_device_identity(
        ds4_profile, name="Xbox Wireless Controller", mac=rotated_mac
    ) is None
    assert match_aep_device_identity(
        ds4_profile, name="Wireless Controller", mac=rotated_mac
    ) == ("name", "Wireless Controller")
    assert match_aep_device_identity(
        ds4_profile, name="Pro Controller", mac=rotated_mac
    ) is None


def test_candidate_from_aep_info_uses_property_mac_and_pairing_object() -> None:
    pairing = FakePairing(status="PAIRED")
    info = SimpleNamespace(
        id="Bluetooth#Bluetooth02:00:00:00:00:aa-aa:bb:cc:dd:ee:99",
        name="Pro Controller",
        pairing=pairing,
        properties={"System.Devices.Aep.DeviceAddress": "AA-BB-CC-DD-EE-02"},
    )
    profile = make_profile(mac=MAC2, original_name="Wireless Controller")
    candidate = _candidate_from_aep_info(profile, info)
    assert candidate is not None
    assert candidate.matched_by == "mac"
    assert candidate.mac == MAC2
    assert candidate.transport == "classic"
    assert candidate.device_info is info

    switch_profile = make_profile(
        mac="AA:BB:CC:DD:EE:10",
        alias="Switch Pro",
        original_name="",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.SWITCH_PRO,
    )
    rotated = make_watcher_info(
        "Pro Controller",
        "AA:BB:CC:DD:EE:99",
        pairing=FakePairing(status="PAIRED"),
    )
    candidate = _candidate_from_aep_info(switch_profile, rotated)
    assert candidate is not None
    assert candidate.matched_by == "name"
    assert candidate.matched_value == "Pro Controller"
    assert candidate.mac == "AA:BB:CC:DD:EE:99"


def test_aep_live_search_matches_pro_controller_and_logs_real_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairing = FakePairing(status="PAIRED")
    rotated_mac = "AA:BB:CC:DD:EE:99"
    info = make_watcher_info("Pro Controller", rotated_mac, pairing=pairing)
    install_live_search(monkeypatch, aep=[info])
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:10",
        alias="Switch Pro",
        original_name="",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.SWITCH_PRO,
    )
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(
        make_manager()._search_and_pair(profile, ("classic",), statuses.append)
    )

    assert result.success is True
    assert result.transport == "classic"
    assert result.matched_by == "name"
    assert result.matched_value == "Pro Controller"
    assert result.candidate_mac == rotated_mac
    assert result.candidate_name == "Pro Controller"
    assert pairing.custom.pair_calls == ["CONFIRM_ONLY"]
    assert pairing.custom.request_args[0].accept_calls == 1
    assert [status.state for status in statuses] == [
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
    ]
    assert "Mando encontrado: «Pro Controller»" in statuses[1].detail
    assert f"MAC real {rotated_mac}" in statuses[1].detail
    assert "encontrado por nombre «Pro Controller»" in statuses[1].detail


def test_classic_inquiry_fallback_finds_and_pairs_rotated_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rotated_mac = "AA:BB:CC:DD:EE:77"
    expected_aep_id = "Bluetooth#Bluetooth02:00:00:00:00:aa-aa:bb:cc:dd:ee:77"
    fallback_pairing = FakePairing(status="PAIRED")
    fallback_info = make_watcher_info("Pro Controller", rotated_mac, pairing=fallback_pairing)
    created, fake_ledevice = install_live_search(
        monkeypatch,
        from_id_results={expected_aep_id: fallback_info},
    )
    inquiry_calls: list[int] = []

    def fake_inquiry(*, timeout_multiplier: int = 4) -> list[ClassicInquiryDevice]:
        inquiry_calls.append(timeout_multiplier)
        return [
            ClassicInquiryDevice(name="Otro Mando", mac="AA:BB:CC:DD:EE:66"),
            ClassicInquiryDevice(name="Pro Controller", mac=rotated_mac, remembered=False),
        ]

    monkeypatch.setattr(pnp_cleaner, "inquiry_classic_devices", fake_inquiry)
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:10",
        alias="Switch Pro",
        original_name="",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.SWITCH_PRO,
    )
    manager = make_manager(
        search_timeout=0.8,
        inquiry_fallback_delay=0.03,
        inquiry_timeout_multiplier=4,
        classic_timeout=0.5,
    )
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(manager._search_and_pair(profile, ("classic",), statuses.append))

    assert result.success is True
    assert result.transport == "classic"
    assert result.matched_by == "name"
    assert result.matched_value == "Pro Controller"
    assert result.candidate_mac == rotated_mac
    assert result.candidate_name == "Pro Controller"
    assert inquiry_calls == [4]
    assert created.from_id_calls == [expected_aep_id]
    assert created.aqs_filter == bluetooth_manager._CLASSIC_AEP_AQS
    assert fallback_pairing.custom.pair_calls == ["CONFIRM_ONLY"]
    assert fallback_pairing.custom.request_args[0].accept_calls == 1
    assert fake_ledevice.calls == []
    assert len(created.watchers) == 1 and created.watchers[0].stopped
    assert len(created.scanners) == 0
    assert [status.state for status in statuses] == [
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
    ]
    assert "MAC real AA:BB:CC:DD:EE:77" in statuses[1].detail


def test_classic_inquiry_fallback_builds_aep_id_without_watcher_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Same fallback, but resolution via create_from_id_async fails and the
    # BluetoothDevice.from_bluetooth_address_async path also returns None.
    rotated_mac = "AA:BB:CC:DD:EE:78"
    created, fake_ledevice = install_live_search(monkeypatch)
    monkeypatch.setattr(
        pnp_cleaner,
        "inquiry_classic_devices",
        lambda *, timeout_multiplier=4: [
            ClassicInquiryDevice(name="Pro Controller", mac=rotated_mac)
        ],
    )
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:10",
        alias="Switch Pro",
        original_name="",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.SWITCH_PRO,
    )
    manager = make_manager(
        search_timeout=0.5,
        inquiry_fallback_delay=0.02,
        inquiry_timeout_multiplier=4,
    )
    result = asyncio.run(manager._search_and_pair(profile, ("classic",), None))

    assert result.success is False
    assert result.code == "classic_open_failed"
    assert result.matched_by == "name"
    assert result.candidate_mac == rotated_mac
    assert "Pro Controller" in result.message
    assert rotated_mac in result.message
    expected_aep_id = "Bluetooth#Bluetooth02:00:00:00:00:aa-aa:bb:cc:dd:ee:78"
    assert created.from_id_calls == [expected_aep_id]
    assert fake_ledevice.calls == []


def test_classic_inquiry_fallback_respects_delay_without_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_live_search(monkeypatch)
    calls: list[int] = []

    def fake_inquiry(*, timeout_multiplier: int = 4) -> list[ClassicInquiryDevice]:
        calls.append(timeout_multiplier)
        return [ClassicInquiryDevice(name="Otro Mando", mac="AA:BB:CC:DD:EE:66")]

    monkeypatch.setattr(pnp_cleaner, "inquiry_classic_devices", fake_inquiry)
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:10",
        alias="Switch Pro",
        original_name="",
        protocol=ConnectionProtocol.CLASSIC,
        device_type=DeviceType.SWITCH_PRO,
    )
    manager = make_manager(
        search_timeout=0.35,
        inquiry_fallback_delay=0.04,
        inquiry_timeout_multiplier=4,
    )
    result = asyncio.run(manager._search_and_pair(profile, ("classic",), None))

    assert result.success is False
    assert result.code == "not_found"
    assert calls == [4]


def test_default_inquiry_fallback_is_six_seconds_and_multiplier_four() -> None:
    manager = BluetoothManager()
    assert manager._inquiry_fallback_delay == 6.0
    assert manager._inquiry_timeout_multiplier == 4


@pytest.mark.parametrize(
    ("status", "expected_success", "fragment"),
    [
        ("PAIRED", True, "Emparejamiento completado"),
        ("ALREADY_PAIRED", True, "ya estaba emparejado"),
        ("CONNECTION_REJECTED", False, "rechazó la conexión"),
        ("ACCESS_DENIED", False, "administrador"),
        ("AUTHENTICATION_TIMEOUT", False, "no respondió a tiempo"),
        ("NO_SUPPORTED_PROFILES", False, "perfil HID"),
        ("SOMETHING_NEW", False, "SOMETHING_NEW"),
    ],
)
def test_pair_status_message_mapping(status: str, expected_success: bool, fragment: str) -> None:
    result = _pair_status_message(SimpleNamespace(status=FakeStatus(status)))
    assert result.success is expected_success
    assert fragment in result.message
    assert result.pairing_status == status
    assert result.detail == f"Custom pairing (CONFIRM_ONLY) status: {status}"


def test_classic_live_search_matches_by_mac_and_pairs_through_device_information(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairing = FakePairing(status="PAIRED")
    info = make_watcher_info("Otro Nombre", MAC2, pairing=pairing)
    created, fake_ledevice = install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2, original_name="Wireless Controller")
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(
        make_manager()._search_and_pair(profile, ("classic",), statuses.append)
    )

    assert result.success is True
    assert result.code == "paired"
    assert result.transport == "classic"
    assert result.matched_by == "mac"
    assert result.matched_value == MAC2
    assert result.pairing_status == "PAIRED"
    assert result.detail == "Custom pairing (CONFIRM_ONLY) status: PAIRED"
    assert pairing.pair_calls == 1
    assert pairing.custom.pair_calls == ["CONFIRM_ONLY"]
    assert len(pairing.custom.request_args) == 1
    assert pairing.custom.request_args[0].accept_calls == 1
    assert pairing.custom.added_tokens == [1]
    assert pairing.custom.removed_tokens == [1]
    assert pairing.custom.handlers == []
    assert pairing.unpair_calls == 0
    assert fake_ledevice.calls == []
    assert created.aqs_filter == bluetooth_manager._CLASSIC_AEP_AQS
    assert created.requested_properties == bluetooth_manager._CLASSIC_AEP_PROPERTIES
    assert created.kind == 5
    assert len(created.watchers) == 1
    watcher = created.watchers[0]
    assert watcher.started and watcher.stopped
    assert watcher.updated_handlers
    assert created.scanners == []
    assert [status.state for status in statuses] == [
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
    ]
    assert statuses[0].state.label == "Buscando mando en pairing..."
    assert "encontrado por MAC" in statuses[1].detail
    assert "Classic HID" in statuses[1].detail
    assert "Custom Pairing (CONFIRM_ONLY)" in statuses[1].detail


def test_classic_live_search_uses_paired_selector_and_matches_rotated_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairing = FakePairing(status="PAIRED")
    rotated_mac = "AA:BB:CC:DD:EE:99"
    info = make_watcher_info("gamepad-pro", rotated_mac, pairing=pairing)
    created, _ = install_live_search(monkeypatch, paired=[info])
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        alias="Temu Pro",
        device_type=DeviceType.HYBRID,
        protocol=ConnectionProtocol.AUTO,
    )
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(
        make_manager()._search_and_pair(profile, ("classic",), statuses.append)
    )

    assert result.success is True
    assert result.transport == "classic"
    assert result.matched_by == "name"
    assert result.matched_value == "Gamepad Pro"
    assert result.candidate_mac == rotated_mac
    assert pairing.pair_calls == 1
    assert created.aqs_filter == bluetooth_manager._CLASSIC_AEP_AQS
    assert len(created.watchers) == 1
    watcher = created.watchers[0]
    assert watcher.stopped and watcher.updated_handlers
    assert "Mando encontrado: «gamepad-pro»" in statuses[1].detail
    assert f"MAC real {rotated_mac}" in statuses[1].detail
    assert "encontrado por nombre «Gamepad Pro»" in statuses[1].detail
    assert "vía Classic HID" in statuses[1].detail


def test_pair_candidate_unpairs_again_when_ghost_still_paired(monkeypatch: pytest.MonkeyPatch) -> None:
    pairing = FakePairing(is_paired=True, status="PAIRED")
    info = make_watcher_info("Wireless Controller", MAC2, pairing=pairing)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2)
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None

    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))

    assert result.success is True
    assert pairing.log == ["unpair", "custom_pair"]
    assert pairing.is_paired is False
    assert pairing.custom.request_args[0].accept_calls == 1
    assert pairing.custom.removed_tokens == [1]


def test_pair_candidate_unpair_failure_still_attempts_pair(monkeypatch: pytest.MonkeyPatch) -> None:
    pairing = FakePairing(is_paired=True, unpair_exc=RuntimeError("unpair refused"), status="PAIRED")
    info = make_watcher_info("Wireless Controller", MAC2, pairing=pairing)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2)
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None

    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))

    assert result.success is True
    assert pairing.unpair_calls == 1 and pairing.pair_calls == 1


def test_custom_pairing_reports_failed_status_and_removes_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairing = FakePairing(status="FAILED")
    info = make_watcher_info("WindSeeker II", MAC2, pairing=pairing)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2, original_name="WindSeeker II")
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None

    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))

    assert result.success is False
    assert result.code == "failed"
    assert result.pairing_status == "FAILED"
    assert result.detail == "Custom pairing (CONFIRM_ONLY) status: FAILED"
    assert result.message == "Windows no completó el emparejamiento."
    assert pairing.custom.pair_calls == ["CONFIRM_ONLY"]
    assert pairing.custom.request_args[0].accept_calls == 1
    assert pairing.custom.added_tokens == [1]
    assert pairing.custom.removed_tokens == [1]
    assert pairing.custom.handlers == []


def test_custom_pairing_reports_access_denied_and_already_paired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    denied = FakePairing(status="ACCESS_DENIED")
    info = make_watcher_info("WindSeeker II", MAC2, pairing=denied)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2, original_name="WindSeeker II")
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None

    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))
    assert result.success is False
    assert result.pairing_status == "ACCESS_DENIED"
    assert result.detail == "Custom pairing (CONFIRM_ONLY) status: ACCESS_DENIED"
    assert "administrador" in result.message

    already = FakePairing(status="ALREADY_PAIRED")
    info = make_watcher_info("WindSeeker II", MAC2, pairing=already)
    install_live_search(monkeypatch, unpaired=[info])
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None
    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))
    assert result.success is True
    assert result.pairing_status == "ALREADY_PAIRED"
    assert "ya estaba emparejado" in result.message


def test_custom_pairing_missing_custom_object_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    pairing = FakePairing(status="PAIRED")
    pairing.custom = None  # type: ignore[assignment]
    info = make_watcher_info("WindSeeker II", MAC2, pairing=pairing)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2, original_name="WindSeeker II")
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None

    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))

    assert result.success is False
    assert result.code == "no_custom_pairing"
    assert "Custom Pairing" in result.message
    assert pairing.pair_calls == 0


def test_custom_pairing_timeout_and_exception_still_remove_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slow = FakePairing(status="PAIRED", delay=0.2)
    info = make_watcher_info("WindSeeker II", MAC2, pairing=slow)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2, protocol=ConnectionProtocol.CLASSIC, original_name="WindSeeker II")
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None

    timed_out = asyncio.run(
        make_manager(classic_timeout=0.03)._pair_candidate(profile, candidate)
    )
    assert timed_out.success is False
    assert timed_out.code == "pair_timeout"
    assert timed_out.pairing_status == "TIMEOUT"
    assert "TIMEOUT" in timed_out.detail
    assert slow.custom.removed_tokens == [1]
    assert slow.custom.handlers == []

    exploding = FakePairing(exc=RuntimeError("custom pairing boom"))
    info = make_watcher_info("WindSeeker II", MAC2, pairing=exploding)
    install_live_search(monkeypatch, unpaired=[info])
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None
    failed = asyncio.run(make_manager()._pair_candidate(profile, candidate))
    assert failed.success is False
    assert failed.code == "exception"
    assert "custom pairing boom" in failed.detail
    assert exploding.custom.request_args[0].accept_calls == 1
    assert exploding.custom.removed_tokens == [1]
    assert exploding.custom.handlers == []


def test_custom_pairing_accept_handler_failure_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    pairing = FakePairing(status="PAIRED")
    info = make_watcher_info("WindSeeker II", MAC2, pairing=pairing)
    install_live_search(monkeypatch, unpaired=[info])
    profile = make_profile(mac=MAC2, original_name="WindSeeker II")
    candidate = _candidate_from_watcher_info(profile, info)
    assert candidate is not None
    original_accept = FakePairingRequestedArgs.accept

    def broken_accept(self: FakePairingRequestedArgs) -> None:
        raise RuntimeError("accept failed")

    monkeypatch.setattr(FakePairingRequestedArgs, "accept", broken_accept)
    # Pairing fails at the handler simulation because no accept occurred; production
    # must still remove its handler and surface the resulting status without crashing.
    result = asyncio.run(make_manager()._pair_candidate(profile, candidate))
    monkeypatch.setattr(FakePairingRequestedArgs, "accept", original_accept)
    assert result.success is False
    assert result.pairing_status == "REJECTED_BY_HANDLER"
    assert pairing.custom.removed_tokens == [1]


def test_classic_live_search_timeout_reports_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    created, _ = install_live_search(monkeypatch)
    profile = make_profile(mac=MAC2, protocol=ConnectionProtocol.CLASSIC)
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(
        make_manager(search_timeout=0.08)._search_and_pair(profile, ("classic",), statuses.append)
    )

    assert result.success is False
    assert result.code == "not_found"
    assert result.transport == ""
    assert result.searched_transports == ("classic",)
    assert "No se detectó" in result.message
    assert "Classic HID" in result.message
    assert [status.state for status in statuses] == [ConnectionState.SEARCHING]
    assert len(created.watchers) == 1 and created.watchers[0].stopped


def test_auto_live_search_runs_classic_and_ble_in_parallel(monkeypatch: pytest.MonkeyPatch) -> None:
    pairing = FakePairing(status="PAIRED")
    ble_device = FakeLEDevice(pairing)
    detection = make_ble_detection("Gamepad Pro", "AA:BB:CC:DD:EE:77", rssi=-52)
    created, fake_ledevice = install_live_search(monkeypatch, ble=[detection], ble_devices=[ble_device])
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        protocol=ConnectionProtocol.AUTO,
        device_type=DeviceType.HYBRID,
    )
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(
        make_manager()._search_and_pair(profile, ("classic", "ble"), statuses.append)
    )

    assert result.success is True
    assert result.transport == "ble"
    assert result.matched_by == "name"
    assert result.candidate_mac == "AA:BB:CC:DD:EE:77"
    assert pairing.pair_calls == 1
    assert ble_device.closed is True
    assert len(created.watchers) == 1 and created.watchers[0].stopped
    assert created.watchers[0].updated_handlers
    assert len(created.scanners) == 1
    scanner = created.scanners[0]
    assert scanner.started and scanner.stopped and scanner.scanning_mode == "active"
    assert fake_ledevice.calls == [int("AABBCCDDEE77", 16)]
    assert [status.state for status in statuses] == [
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
    ]
    assert "encontrado por nombre «Gamepad Pro»" in statuses[1].detail
    assert "vía BLE" in statuses[1].detail
    assert "AABBCCDDEE77" not in statuses[1].detail  # formatted with colons only


def test_ble_live_search_pairs_by_mac_even_without_a_name(monkeypatch: pytest.MonkeyPatch) -> None:
    pairing = FakePairing(status="PAIRED")
    ble_device = FakeLEDevice(pairing)
    detection = make_ble_detection(None, "AA:BB:CC:DD:EE:05", local_name=None)
    created, fake_ledevice = install_live_search(monkeypatch, ble=[detection], ble_devices=[ble_device])
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        protocol=ConnectionProtocol.BLE,
        device_type=DeviceType.HYBRID,
    )
    statuses: list[ConnectionStatus] = []

    result = asyncio.run(make_manager()._search_and_pair(profile, ("ble",), statuses.append))

    assert result.success is True
    assert result.transport == "ble"
    assert result.matched_by == "mac"
    assert result.candidate_mac == "AA:BB:CC:DD:EE:05"
    assert fake_ledevice.calls == [int("AABBCCDDEE05", 16)]
    assert created.watchers == []
    assert len(created.scanners) == 1 and created.scanners[0].stopped
    assert "encontrado por MAC vía BLE" in statuses[1].detail


def test_ble_live_search_reports_open_failure_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    detection = make_ble_detection("Gamepad Pro", "AA:BB:CC:DD:EE:77")
    _, fake_ledevice = install_live_search(monkeypatch, ble=[detection], ble_devices=[])
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        protocol=ConnectionProtocol.BLE,
        device_type=DeviceType.HYBRID,
    )

    failed_open = asyncio.run(
        make_manager(pair_retry_delay=0.0)._search_and_pair(profile, ("ble",), None)
    )
    assert failed_open.success is False
    assert failed_open.code == "open_failed"
    assert failed_open.transport == "ble"
    assert failed_open.matched_by == "name"
    assert len(fake_ledevice.calls) == 3
    assert "no pudo abrirlo" in failed_open.message

    # Device opens, but pair_async never answers within ble_timeout.
    slow_pairing = FakePairing(delay=0.2, status="PAIRED")
    slow_device = FakeLEDevice(slow_pairing)
    install_live_search(monkeypatch, ble=[detection], ble_devices=[slow_device])
    timed_out = asyncio.run(
        make_manager(ble_timeout=0.03)._search_and_pair(profile, ("ble",), None)
    )
    assert timed_out.success is False
    assert timed_out.code == "pair_timeout"
    assert timed_out.transport == "ble"
    assert "tiempo de espera" in timed_out.message
    assert slow_device.closed is True


def test_ble_live_search_timeout_without_detections(monkeypatch: pytest.MonkeyPatch) -> None:
    created, fake_ledevice = install_live_search(monkeypatch)
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        protocol=ConnectionProtocol.BLE,
        device_type=DeviceType.HYBRID,
    )

    result = asyncio.run(
        make_manager(search_timeout=0.08)._search_and_pair(profile, ("ble",), None)
    )

    assert result.success is False and result.code == "not_found"
    assert result.searched_transports == ("ble",)
    assert "BLE" in result.message
    assert fake_ledevice.calls == []
    assert len(created.scanners) == 1 and created.scanners[0].stopped


def test_live_search_raises_when_all_scanners_fail_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    install_live_search(
        monkeypatch,
        classic_error=RuntimeError("watcher roto"),
        ble_start_error=RuntimeError("radio BLE ocupada"),
    )
    profile = make_profile(
        mac="AA:BB:CC:DD:EE:05",
        original_name="Gamepad Pro",
        protocol=ConnectionProtocol.AUTO,
        device_type=DeviceType.HYBRID,
    )

    result = asyncio.run(
        make_manager(search_timeout=0.5)._search_and_pair(profile, ("classic", "ble"), None)
    )

    assert result.success is False
    assert result.code == "search_error"
    assert "Classic HID + BLE" in result.message
    assert "watcher roto" in result.detail
    assert "radio BLE ocupada" in result.detail


# --------------------------------------------------------------------------
# Win32 ACL disconnect (IOCTL_BTH_DISCONNECT_DEVICE / power-off)
# --------------------------------------------------------------------------


def _handle_value(handle: Any) -> Any:
    return handle.value if isinstance(handle, ctypes.c_void_p) else handle


def install_disconnect_api(
    monkeypatch: pytest.MonkeyPatch,
    *,
    radios: list[int] | None = None,
    results: list[tuple[bool, int]] | None = None,
    no_radio_error: int = 259,
    find_handle: int = 9001,
) -> dict[str, Any]:
    radio_list = list([101] if radios is None else radios)
    result_list = list([(True, 0)] if results is None else results)
    state: dict[str, Any] = {
        "radios": radio_list,
        "results": result_list,
        "params_size": None,
        "dio_calls": [],
        "closed": [],
        "find_next_calls": [],
        "find_closed": [],
        "failure_errors": [],
        "error_index": 0,
        "current_index": 0,
        "no_radio_error": no_radio_error,
    }

    def fake_find_first(params_ptr: Any, radio_ptr: Any) -> Any:
        state["params_size"] = int(params_ptr._obj.dwSize)
        if not state["radios"]:
            return None
        radio_ptr._obj.value = state["radios"][0]
        state["current_index"] = 0
        return find_handle

    def fake_find_next(handle: Any, radio_ptr: Any) -> int:
        state["find_next_calls"].append(_handle_value(handle))
        next_index = state["current_index"] + 1
        if next_index >= len(state["radios"]):
            return 0
        state["current_index"] = next_index
        radio_ptr._obj.value = state["radios"][next_index]
        return 1

    def fake_radio_close(handle: Any) -> int:
        state["find_closed"].append(_handle_value(handle))
        return 1

    def fake_device_io_control(
        radio: Any,
        ioctl: Any,
        in_ptr: Any,
        in_size: Any,
        out_ptr: Any,
        out_size: Any,
        returned_ptr: Any,
        overlapped: Any,
    ) -> int:
        index = state["current_index"]
        state["dio_calls"].append(
            {
                "radio": _handle_value(radio),
                "ioctl": int(ioctl),
                "addr": int(in_ptr._obj.ullLong),
                "in_size": int(in_size),
                "out_ptr": out_ptr,
                "out_size": int(out_size),
                "returned_ptr": returned_ptr,
                "overlapped": overlapped,
            }
        )
        ok, error = state["results"][index] if index < len(state["results"]) else (False, 1167)
        if not ok:
            state["failure_errors"].append(error)
        return 1 if ok else 0

    def fake_close_handle(handle: Any) -> int:
        state["closed"].append(_handle_value(handle))
        return 1

    def fake_last_error() -> int:
        if state["error_index"] < len(state["failure_errors"]):
            error = state["failure_errors"][state["error_index"]]
            state["error_index"] += 1
            return error
        return state["no_radio_error"]

    bthprops = SimpleNamespace(
        BluetoothFindFirstRadio=fake_find_first,
        BluetoothFindNextRadio=fake_find_next,
        BluetoothFindRadioClose=fake_radio_close,
    )
    kernel32 = SimpleNamespace(
        DeviceIoControl=fake_device_io_control,
        CloseHandle=fake_close_handle,
    )
    monkeypatch.setattr(
        bluetooth_manager, "_load_bluetooth_disconnect_api", lambda: (bthprops, kernel32)
    )
    monkeypatch.setattr(bluetooth_manager, "_win32_last_error", fake_last_error)
    return state


def test_disconnect_controller_success_sends_ioctl_with_ullong_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = install_disconnect_api(monkeypatch, radios=[101], results=[(True, 0)])

    ok, message = bluetooth_manager.disconnect_controller(MAC2)

    assert ok is True
    assert "Enlace Bluetooth cortado" in message
    assert state["params_size"] == ctypes.sizeof(bluetooth_manager.BLUETOOTH_FIND_RADIO_PARAMS) == 4
    assert len(state["dio_calls"]) == 1
    call = state["dio_calls"][0]
    assert call["radio"] == 101
    assert call["ioctl"] == 0x41000C == bluetooth_manager.IOCTL_BTH_DISCONNECT_DEVICE
    assert call["addr"] == int(compact(MAC2), 16)
    assert call["in_size"] == 8
    assert call["out_ptr"] is None and call["out_size"] == 0
    assert call["returned_ptr"] is not None and call["overlapped"] is None
    assert state["closed"] == [101]
    assert state["find_closed"] == [9001]


def test_disconnect_controller_tries_all_radios_and_closes_handles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = install_disconnect_api(
        monkeypatch,
        radios=[101, 102],
        results=[(False, 1167), (True, 0)],
    )

    ok, message = bluetooth_manager.disconnect_controller("aa-bb-cc-dd-ee-05")

    assert ok is True
    assert "Enlace Bluetooth cortado" in message
    assert [call["radio"] for call in state["dio_calls"]] == [101, 102]
    assert all(call["addr"] == 0xAABBCCDDEE05 for call in state["dio_calls"])
    assert state["closed"] == [101, 102]
    assert state["find_next_calls"] == [9001]
    assert state["find_closed"] == [9001]


@pytest.mark.parametrize("error_code", [1167, 1168])
def test_disconnect_controller_already_disconnected_is_success_noop(
    monkeypatch: pytest.MonkeyPatch, error_code: int
) -> None:
    state = install_disconnect_api(monkeypatch, radios=[101], results=[(False, error_code)])

    ok, message = bluetooth_manager.disconnect_controller(MAC2)

    assert ok is True
    assert message == "El mando ya estaba desconectado o fuera de alcance."
    assert state["closed"] == [101]
    assert state["find_closed"] == [9001]


@pytest.mark.parametrize(
    ("error_code", "fragment"),
    [
        (6, "handle de Bluetooth no válido"),
        (5, "administrador"),
        (87, "código Win32 87"),
    ],
)
def test_disconnect_controller_maps_errors_to_human_messages(
    monkeypatch: pytest.MonkeyPatch, error_code: int, fragment: str
) -> None:
    state = install_disconnect_api(monkeypatch, radios=[101], results=[(False, error_code)])

    ok, message = bluetooth_manager.disconnect_controller(MAC2)

    assert ok is False
    assert fragment in message
    assert state["closed"] == [101]
    assert state["find_closed"] == [9001]


def test_disconnect_controller_no_radio_invalid_mac_and_loader_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = install_disconnect_api(monkeypatch, radios=[], no_radio_error=259)
    ok, message = bluetooth_manager.disconnect_controller(MAC2)
    assert ok is False
    assert "No se encontró ningún adaptador Bluetooth activo" in message
    assert state["params_size"] == 4
    assert state["dio_calls"] == []
    assert state["find_closed"] == []

    ok, message = bluetooth_manager.disconnect_controller("not-a-mac")
    assert ok is False and "MAC" in message

    def broken_loader() -> tuple[Any, Any]:
        raise OSError("bthprops.cpl ausente")

    monkeypatch.setattr(bluetooth_manager, "_load_bluetooth_disconnect_api", broken_loader)
    ok, message = bluetooth_manager.disconnect_controller(MAC2)
    assert ok is False
    assert "No se pudo cargar la API Bluetooth" in message


def test_disconnect_controller_ioctl_exception_still_closes_handles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = install_disconnect_api(monkeypatch)
    closed: list[int] = []

    def exploding_ioctl(*_args: Any) -> int:
        raise OSError("DeviceIoControl boom")

    def fake_close(handle: Any) -> int:
        closed.append(_handle_value(handle))
        return 1

    bthprops = SimpleNamespace(
        BluetoothFindFirstRadio=lambda params_ptr, radio_ptr: (
            setattr(radio_ptr._obj, "value", 101) or 9001
        ),
        BluetoothFindNextRadio=lambda *_args: 0,
        BluetoothFindRadioClose=lambda handle: state["find_closed"].append(_handle_value(handle)) or 1,
    )
    kernel32 = SimpleNamespace(DeviceIoControl=exploding_ioctl, CloseHandle=fake_close)
    monkeypatch.setattr(
        bluetooth_manager, "_load_bluetooth_disconnect_api", lambda: (bthprops, kernel32)
    )

    ok, message = bluetooth_manager.disconnect_controller(MAC2)

    assert ok is False
    assert "No se pudo enviar IOCTL_BTH_DISCONNECT_DEVICE" in message
    assert closed == [101]
    assert state["find_closed"] == [9001]


def test_manager_power_off_emits_states_and_runs_off_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_thread = threading.get_ident()
    worker_threads: list[int] = []
    called: list[str] = []

    def fake_disconnect(mac: str) -> tuple[bool, str]:
        called.append(mac)
        worker_threads.append(threading.get_ident())
        return True, "Enlace Bluetooth cortado. El mando entrará en suspensión o se apagará automáticamente."

    monkeypatch.setattr(bluetooth_manager, "disconnect_controller", fake_disconnect)
    async def fake_active(mac: str) -> bool:
        return False

    manager = make_manager()
    monkeypatch.setattr(manager, "_bluetooth_connection_active", fake_active)
    statuses: list[ConnectionStatus] = []
    profile = make_profile(mac=MAC2)

    outcome = asyncio.run(manager.power_off(profile, statuses.append))

    assert called == [MAC2]
    assert worker_threads and worker_threads[0] != main_thread
    assert outcome.success is True
    assert outcome.state is ConnectionState.OFF
    assert "Emparejamiento conservado" in outcome.detail
    assert [status.state for status in statuses] == [
        ConnectionState.DISCONNECTING,
        ConnectionState.OFF,
    ]
    assert statuses[0].state.label == "Desconectando..."
    assert statuses[1].state.label == "Apagado / Desconectado"


def test_manager_power_off_failure_and_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = make_manager()
    profile = make_profile(mac=MAC2)

    monkeypatch.setattr(
        bluetooth_manager,
        "disconnect_controller",
        lambda mac: (False, "Windows denegó el acceso al adaptador Bluetooth. Ejecuta Super Connect como administrador."),
    )
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.power_off(profile, statuses.append))
    assert outcome.success is False
    assert outcome.state is ConnectionState.ERROR
    assert "administrador" in outcome.message
    assert [status.state for status in statuses] == [
        ConnectionState.DISCONNECTING,
        ConnectionState.ERROR,
    ]

    def exploding_disconnect(mac: str) -> tuple[bool, str]:
        raise RuntimeError("radio boom")

    monkeypatch.setattr(bluetooth_manager, "disconnect_controller", exploding_disconnect)
    statuses = []
    outcome = asyncio.run(manager.power_off(profile, statuses.append))
    assert outcome.success is False
    assert outcome.state is ConnectionState.ERROR
    assert "No se pudo desconectar" in outcome.message
    assert "RuntimeError: radio boom" in outcome.detail
    assert [status.state for status in statuses] == [
        ConnectionState.DISCONNECTING,
        ConnectionState.ERROR,
    ]


def test_manager_power_off_callback_exception_does_not_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bluetooth_manager, "disconnect_controller", lambda mac: (True, "Enlace Bluetooth cortado.")
    )
    manager = make_manager()

    async def fake_active(mac: str) -> bool:
        return False

    monkeypatch.setattr(manager, "_bluetooth_connection_active", fake_active)

    def exploding_callback(status: ConnectionStatus) -> None:
        raise RuntimeError("UI callback failure")

    outcome = asyncio.run(manager.power_off(make_profile(), exploding_callback))
    assert outcome.success is True and outcome.state is ConnectionState.OFF


@pytest.mark.parametrize(
    ("active_sequence", "expected_success", "expected_calls"),
    [
        ([True, False], True, 2),
        ([True, True, False], True, 3),
        ([True, True, True], False, 3),
    ],
)
def test_manager_power_off_verifies_link_and_retries_for_dualsense_reconnect(
    monkeypatch: pytest.MonkeyPatch,
    active_sequence: list[bool],
    expected_success: bool,
    expected_calls: int,
) -> None:
    calls: list[str] = []

    def fake_disconnect(mac: str) -> tuple[bool, str]:
        calls.append(mac)
        return True, "Enlace Bluetooth cortado. El mando entrará en suspensión o se apagará automáticamente."

    monkeypatch.setattr(bluetooth_manager, "disconnect_controller", fake_disconnect)
    manager = make_manager(disconnect_attempts=3, disconnect_check_delay=0.0)
    active_states = list(active_sequence)

    async def fake_active(mac: str) -> bool:
        return active_states.pop(0) if active_states else False

    monkeypatch.setattr(manager, "_bluetooth_connection_active", fake_active)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(manager.power_off(make_profile(mac=MAC2), statuses.append))

    assert len(calls) == expected_calls
    assert outcome.success is expected_success
    if expected_success:
        assert outcome.state is ConnectionState.OFF
        if expected_calls > 1:
            assert f"tras {expected_calls} intentos" in outcome.detail
        assert [s.state for s in statuses if s.state is ConnectionState.OFF] == [ConnectionState.OFF]
    else:
        assert outcome.state is ConnectionState.ERROR
        assert "sigue conectado" in outcome.message
        assert "Steam/DS4Windows" in outcome.detail
        assert statuses[-1].state is ConnectionState.ERROR
    # Each retry emits an informative Desconectando... progress update.
    assert len([s for s in statuses if s.state is ConnectionState.DISCONNECTING]) == expected_calls


def test_manager_power_off_detects_dualsense_reconnect_after_first_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        bluetooth_manager,
        "disconnect_controller",
        lambda mac: (calls.append(mac) or True, "Enlace Bluetooth cortado."),
    )
    manager = make_manager(disconnect_attempts=3, disconnect_verify_checks=2, disconnect_check_delay=0.0)
    active_states = [False, True, False, False]

    async def fake_active(mac: str) -> bool:
        return active_states.pop(0) if active_states else False

    monkeypatch.setattr(manager, "_bluetooth_connection_active", fake_active)
    outcome = asyncio.run(manager.power_off(make_profile(mac=MAC2)))
    assert outcome.success is True
    assert len(calls) == 2
    assert "tras 2 intentos" in outcome.detail


def test_manager_power_off_does_not_retry_hard_ioctl_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        bluetooth_manager,
        "disconnect_controller",
        lambda mac: (calls.append(mac) or False, "Windows denegó el acceso al adaptador Bluetooth."),
    )
    manager = make_manager(disconnect_attempts=3, disconnect_check_delay=0.0)

    async def fake_active(mac: str) -> bool:
        raise AssertionError("verification must not run after a hard IOCTL failure")

    monkeypatch.setattr(manager, "_bluetooth_connection_active", fake_active)
    outcome = asyncio.run(manager.power_off(make_profile(mac=MAC2)))
    assert outcome.success is False
    assert outcome.state is ConnectionState.ERROR
    assert len(calls) == 1


def test_bluetooth_connection_active_reads_winrt_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = make_manager(lookup_timeout=0.2)

    class FakeStatus:
        CONNECTED = 1
        DISCONNECTED = 0

    class FakeDevice:
        def __init__(self, status: int) -> None:
            self.connection_status = status
            self.closed = False

        def close(self) -> None:
            self.closed = True

    devices: list[Any] = []

    class FakeBluetoothDevice:
        @classmethod
        async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
            return devices.pop(0) if devices else None

    monkeypatch.setattr(bluetooth_manager, "BluetoothDevice", FakeBluetoothDevice)
    monkeypatch.setattr(bluetooth_manager, "BluetoothConnectionStatus", FakeStatus)

    connected = FakeDevice(1)
    disconnected = FakeDevice(0)
    devices.extend([connected, disconnected])
    assert asyncio.run(manager._bluetooth_connection_active(MAC2)) is True
    assert connected.closed is True
    assert asyncio.run(manager._bluetooth_connection_active(MAC2)) is False
    assert disconnected.closed is True
    # None (device not currently known to WinRT) is treated as not connected.
    assert asyncio.run(manager._bluetooth_connection_active(MAC2)) is False

    class ExplodingDevice:
        @classmethod
        async def from_bluetooth_address_async(cls, mac_int: int) -> Any:
            raise RuntimeError("winrt hiccup")

    monkeypatch.setattr(bluetooth_manager, "BluetoothDevice", ExplodingDevice)
    assert asyncio.run(manager._bluetooth_connection_active(MAC2)) is False


def test_default_disconnect_verification_settings() -> None:
    manager = BluetoothManager()
    assert manager._disconnect_attempts == 3
    assert manager._disconnect_verify_checks == 2
    assert manager._disconnect_check_delay == 0.35


# --------------------------------------------------------------------------
# reconnect() orchestration
# --------------------------------------------------------------------------


def make_cache(
    *,
    removed: int = 1,
    failed: int = 0,
    elevated: bool = True,
    mac: str = MAC2,
    unpaired: tuple[str, ...] = ("classic",),
    win32_code: int = 0,
) -> CacheCleanResult:
    nodes = [
        PnpNode(instance_id=f"BTHENUM\\DEV_{compact(mac)}\\{index}")
        for index in range(removed + failed)
    ]
    cleanup = CleanupResult(mac=mac, display_name="Mando de prueba", nodes_found=nodes, elevated=elevated)
    cleanup.removed = nodes[:removed]
    if failed:
        cleanup.failed = [(node, "pnputil devolvió el código 5.") for node in nodes[removed:]]
    return CacheCleanResult(
        mac=mac,
        display_name="Mando de prueba",
        unpair=UnpairResult(mac=mac, unpaired=list(unpaired)),
        cleanup=cleanup,
        win32_removed=win32_code in {0, 1168},
        win32_code=win32_code,
    )


def patch_cache(monkeypatch: pytest.MonkeyPatch, factory: Any) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_clean(
        mac: str,
        name: str = "",
        *,
        dry_run: bool = False,
        timeout: float = 30.0,
        unpair_timeout: float = 6.0,
    ) -> CacheCleanResult:
        calls.append(
            {
                "mac": mac,
                "name": name,
                "dry_run": dry_run,
                "timeout": timeout,
                "unpair_timeout": unpair_timeout,
            }
        )
        return factory(mac, name)

    monkeypatch.setattr(pnp_cleaner, "clean_bluetooth_cache", fake_clean)
    return calls


def make_search_fake(
    calls: list[tuple[str, ...]],
    results: list[bluetooth_manager.PairAttemptResult],
) -> Any:
    pending = list(results)

    async def fake_search(
        _self: Any,
        profile: ControllerProfile,
        transports: Sequence[str],
        on_progress: Any,
    ) -> Any:
        searched = tuple(transports)
        calls.append(searched)
        result = pending.pop(0)
        if on_progress is not None:
            bluetooth_manager._notify(
                on_progress,
                ConnectionState.SEARCHING,
                "Buscando mando en pairing...",
                "Buscando…",
            )
            if result.transport:
                bluetooth_manager._notify(
                    on_progress,
                    ConnectionState.PAIRING,
                    "Emparejando...",
                    "Emparejando…",
                )
        if not result.searched_transports:
            result.searched_transports = searched
        return result

    return fake_search


def success_attempt(
    transport: str,
    *,
    matched_by: str = "mac",
    matched_value: str = MAC2,
    message: str = "Emparejamiento completado.",
) -> bluetooth_manager.PairAttemptResult:
    return bluetooth_manager.PairAttemptResult(
        True,
        message,
        detail="Custom pairing (CONFIRM_ONLY) status: PAIRED",
        code="paired",
        pairing_status="PAIRED",
        transport=transport,
        matched_by=matched_by,
        matched_value=matched_value,
    )


def failure_attempt(
    transport: str,
    message: str,
    *,
    code: str = "not_found",
    detail: str = "",
    matched_by: str = "",
    matched_value: str = "",
    pairing_status: str = "",
) -> bluetooth_manager.PairAttemptResult:
    return bluetooth_manager.PairAttemptResult(
        False,
        message,
        detail=detail,
        code=code,
        pairing_status=pairing_status,
        transport=transport,
        matched_by=matched_by,
        matched_value=matched_value,
    )


def test_reconnect_classic_happy_path_emits_progress_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cleanup_calls = patch_cache(monkeypatch, lambda mac, name: make_cache(removed=1))
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(
            search_calls,
            [
                success_attempt(
                    "classic",
                    matched_by="name",
                    matched_value="Wireless Controller",
                )
            ],
        ),
    )
    manager = make_manager()
    statuses: list[ConnectionStatus] = []

    outcome = asyncio.run(manager.reconnect(make_profile(), on_progress=statuses.append))

    assert outcome.success is True
    assert outcome.state is ConnectionState.CONNECTED
    assert outcome.method == "classic"
    assert outcome.removed_nodes == 1
    assert "encontrado por nombre «Wireless Controller»" in outcome.message
    assert "conectado por Classic HID" in outcome.message
    assert "PAIRED" in outcome.message
    assert "BluetoothRemoveDevice (Win32) eliminó el registro de emparejamiento (código 0)." in outcome.detail
    assert "Emparejamiento nativo eliminado en Windows (Classic HID)" in outcome.detail
    assert "encontrado por nombre «Wireless Controller» vía Classic HID y conectado" in outcome.detail
    assert "Custom pairing (CONFIRM_ONLY) status: PAIRED" in outcome.detail
    assert search_calls == [("classic",)]
    assert cleanup_calls[0]["unpair_timeout"] == manager._unpair_timeout
    assert [status.state for status in statuses] == [
        ConnectionState.CLEANING,
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
        ConnectionState.CONNECTED,
    ]
    assert "Desemparejando" in statuses[0].detail
    assert statuses[1].state.label == "Buscando mando en pairing..."


def test_reconnect_auto_falls_back_to_the_other_radio(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache(removed=2, unpaired=("classic", "ble")))
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(
            search_calls,
            [
                failure_attempt(
                    "classic",
                    "El emparejamiento Classic HID agotó el tiempo de espera.",
                    code="pair_timeout",
                    matched_by="mac",
                    matched_value=MAC2,
                ),
                success_attempt(
                    "ble",
                    matched_by="name",
                    matched_value="Gamepad Pro",
                ),
            ],
        ),
    )
    manager = make_manager()
    profile = make_profile(protocol=ConnectionProtocol.AUTO, device_type=DeviceType.HYBRID)
    statuses: list[ConnectionStatus] = []

    outcome = asyncio.run(manager.reconnect(profile, on_progress=statuses.append))

    assert outcome.success is True
    assert outcome.method == "ble"
    assert outcome.removed_nodes == 2
    assert search_calls == [("classic", "ble"), ("ble",)]
    assert "encontrado por nombre «Gamepad Pro»" in outcome.message
    assert "vía BLE" in outcome.detail
    assert [status.state for status in statuses] == [
        ConnectionState.CLEANING,
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
        ConnectionState.CONNECTED,
    ]


def test_reconnect_auto_first_ble_falls_back_to_classic(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache())
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(
            search_calls,
            [
                failure_attempt("ble", "Falló BLE.", matched_by="name", matched_value="Gamepad Pro"),
                success_attempt("classic", matched_by="name", matched_value="Gamepad Pro"),
            ],
        ),
    )
    profile = make_profile(protocol=ConnectionProtocol.AUTO, device_type=DeviceType.HYBRID)
    outcome = asyncio.run(make_manager().reconnect(profile))
    assert outcome.success is True and outcome.method == "classic"
    assert search_calls == [("classic", "ble"), ("classic",)]


def test_reconnect_auto_not_found_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache())
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(
            search_calls,
            [failure_attempt("", "No se detectó «Mando de prueba» en modo pairing por Classic HID + BLE en 14 s.")],
        ),
    )
    profile = make_profile(protocol=ConnectionProtocol.AUTO, device_type=DeviceType.HYBRID)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(make_manager().reconnect(profile, on_progress=statuses.append))
    assert outcome.success is False
    assert outcome.message == "No se pudo reconectar «Mando de prueba» por Classic ni por BLE."
    assert "Classic HID + BLE: No se detectó" in outcome.detail
    assert search_calls == [("classic", "ble")]
    assert [status.state for status in statuses] == [
        ConnectionState.CLEANING,
        ConnectionState.SEARCHING,
        ConnectionState.ERROR,
    ]


def test_reconnect_auto_reports_both_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache())
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(
            search_calls,
            [
                failure_attempt(
                    "classic",
                    "Falló Classic.",
                    detail="Custom pairing (CONFIRM_ONLY) status: FAILED",
                    matched_by="name",
                    matched_value="Gamepad Pro",
                    pairing_status="FAILED",
                ),
                failure_attempt("", "No se detectó por BLE en 14 s."),
            ],
        ),
    )
    profile = make_profile(protocol=ConnectionProtocol.AUTO, device_type=DeviceType.HYBRID)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(make_manager().reconnect(profile, on_progress=statuses.append))
    assert outcome.success is False
    assert outcome.state is ConnectionState.ERROR
    assert "por Classic ni por BLE" in outcome.message
    assert "Classic HID: Falló Classic." in outcome.detail
    assert "BLE: No se detectó por BLE en 14 s." in outcome.detail
    assert statuses[-1].state is ConnectionState.ERROR
    assert search_calls == [("classic", "ble"), ("ble",)]


def test_reconnect_single_transport_failure_does_not_try_other_radio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache())
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(search_calls, [failure_attempt("classic", "Falló Classic.", code="pair_timeout")]),
    )
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(
        make_manager().reconnect(
            make_profile(protocol=ConnectionProtocol.CLASSIC), on_progress=statuses.append
        )
    )
    assert outcome.success is False
    assert outcome.message == "No se pudo reconectar «Mando de prueba» por Classic HID."
    assert search_calls == [("classic",)]
    assert [status.state for status in statuses] == [
        ConnectionState.CLEANING,
        ConnectionState.SEARCHING,
        ConnectionState.PAIRING,
        ConnectionState.ERROR,
    ]


def test_reconnect_ble_only_uses_only_ble(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache(removed=0, elevated=False, unpaired=()))
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(
            search_calls,
            [success_attempt("ble", matched_by="mac", matched_value=MAC2)],
        ),
    )
    profile = make_profile(protocol=ConnectionProtocol.BLE, device_type=DeviceType.HYBRID)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(make_manager().reconnect(profile, on_progress=statuses.append))
    assert outcome.success is True and outcome.method == "ble" and outcome.removed_nodes == 0
    assert search_calls == [("ble",)]
    assert "Sin emparejamiento activo en Windows" in statuses[3].detail
    assert "No se encontraron nodos PnP fantasma" in statuses[3].detail


def test_reconnect_without_admin_stops_before_live_search(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache(removed=0, failed=1, elevated=False, unpaired=()))
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(search_calls, [success_attempt("classic")]),
    )
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(make_manager().reconnect(make_profile(), on_progress=statuses.append))

    assert outcome.success is False
    assert "administrador" in outcome.message
    assert "pnputil /remove-device" in outcome.detail
    assert search_calls == []
    assert [status.state for status in statuses] == [ConnectionState.CLEANING, ConnectionState.ERROR]


def test_reconnect_handles_cleanup_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(
        mac: str,
        name: str = "",
        *,
        dry_run: bool = False,
        timeout: float = 30.0,
        unpair_timeout: float = 6.0,
    ) -> CacheCleanResult:
        raise PnpCleanerError("PowerShell no disponible")

    monkeypatch.setattr(pnp_cleaner, "clean_bluetooth_cache", boom)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(make_manager().reconnect(make_profile(), on_progress=statuses.append))
    assert outcome.success is False
    assert "No se pudo consultar la caché PnP" in outcome.message
    assert "PowerShell no disponible" in outcome.detail
    assert [status.state for status in statuses] == [ConnectionState.CLEANING, ConnectionState.ERROR]


def test_reconnect_partial_cleanup_still_searches_and_pairs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache(removed=1, failed=1))
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(search_calls, [success_attempt("classic")]),
    )
    outcome = asyncio.run(make_manager().reconnect(make_profile()))
    assert outcome.success is True
    assert "Avisos de limpieza" in outcome.detail
    assert outcome.removed_nodes == 1
    assert search_calls == [("classic",)]


def test_clean_only_unpairs_cleans_and_never_searches(monkeypatch: pytest.MonkeyPatch) -> None:
    cleanup_calls = patch_cache(
        monkeypatch,
        lambda mac, name: make_cache(removed=2, unpaired=("classic", "ble")),
    )
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(search_calls, [success_attempt("classic")]),
    )
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(
        make_manager().reconnect(make_profile(), on_progress=statuses.append, clean_only=True)
    )
    assert outcome.success is True
    assert outcome.clean_only is True
    assert outcome.state is ConnectionState.READY
    assert outcome.removed_nodes == 2
    assert search_calls == []
    assert len(cleanup_calls) == 1
    assert [status.state for status in statuses] == [ConnectionState.CLEANING, ConnectionState.READY]
    assert "BluetoothRemoveDevice (Win32) eliminó el registro de emparejamiento (código 0)" in statuses[1].detail
    assert "Emparejamiento nativo eliminado en Windows (Classic HID y BLE)" in statuses[1].detail
    assert "2 nodo(s) BTHENUM/BTHLE eliminado(s)" in statuses[1].detail
    assert "La caché está lista" in statuses[1].detail


def test_clean_only_requires_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache(removed=0, failed=1, elevated=False, unpaired=()))
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(
        make_manager().reconnect(make_profile(), on_progress=statuses.append, clean_only=True)
    )
    assert outcome.success is False
    assert "administrador" in outcome.message
    assert [status.state for status in statuses] == [ConnectionState.CLEANING, ConnectionState.ERROR]


def test_progress_callback_exception_does_not_abort(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_cache(monkeypatch, lambda mac, name: make_cache())
    search_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        BluetoothManager,
        "_search_and_pair",
        make_search_fake(search_calls, [success_attempt("classic")]),
    )

    def exploding_callback(status: ConnectionStatus) -> None:
        raise RuntimeError("UI callback failure")

    outcome = asyncio.run(make_manager().reconnect(make_profile(), on_progress=exploding_callback))
    assert outcome.success is True


def test_reconnect_unavailable_winsdk_emits_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bluetooth_manager, "_WINSDK_IMPORT_ERROR", ImportError("no winsdk"))
    monkeypatch.setattr(bluetooth_manager, "BluetoothDevice", None)
    statuses: list[ConnectionStatus] = []
    outcome = asyncio.run(make_manager().reconnect(make_profile(), on_progress=statuses.append))
    assert outcome.success is False
    assert [status.state for status in statuses] == [ConnectionState.ERROR]
    assert "winsdk" in outcome.detail
