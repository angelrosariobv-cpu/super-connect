from __future__ import annotations

import pytest

from src.core.models import (
    ConnectionProtocol,
    ConnectionState,
    ConnectionStatus,
    ControllerProfile,
    DeviceType,
    DiscoveredDevice,
    clean_device_name,
    mac_to_int,
    normalize_alias,
    normalize_mac,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("aa:bb:cc:dd:ee:ff", "AA:BB:CC:DD:EE:FF"),
        ("AA-BB-CC-DD-EE-FF", "AA:BB:CC:DD:EE:FF"),
        ("aabbccddeeff", "AA:BB:CC:DD:EE:FF"),
        ("0xAABBCCDDEEFF", "AA:BB:CC:DD:EE:FF"),
        (" aa.bb.cc.dd.ee.ff ", "AA:BB:CC:DD:EE:FF"),
    ],
)
def test_normalize_mac_accepts_common_formats(raw: str, expected: str) -> None:
    assert normalize_mac(raw) == expected


@pytest.mark.parametrize("raw", ["", "AA:BB:CC", "GG:BB:CC:DD:EE:FF", "AA:BB:CC:DD:EE:FF:00", None])
def test_normalize_mac_rejects_invalid_values(raw: object) -> None:
    with pytest.raises(ValueError):
        normalize_mac(raw)  # type: ignore[arg-type]


def test_mac_to_int() -> None:
    assert mac_to_int("02:00:00:00:00:01") == 0x020000000001


def test_normalize_alias_collapses_space_and_strips_control_chars() -> None:
    assert normalize_alias("  PS4\tAzul\n de   mi primo  ") == "PS4 Azul de mi primo"
    assert normalize_alias("", fallback="Switch Pro") == "Switch Pro"
    assert len(normalize_alias("x" * 120)) == 48
    with pytest.raises(ValueError):
        normalize_alias("   ")


def test_clean_device_name_never_raises() -> None:
    assert clean_device_name("  Pro\x00 Controller \n") == "Pro Controller"
    assert clean_device_name("", default="Mando Bluetooth") == "Mando Bluetooth"


def test_controller_profile_roundtrip_preserves_explicit_protocol() -> None:
    profile = ControllerProfile.create(
        alias="  Temu   Pro ",
        mac="02-00-00-00-00-05",
        device_type=DeviceType.HYBRID,
        protocol=ConnectionProtocol.AUTO,
        original_name="Gamepad Pro",
        vendor_id="2e5a",
        product_id="0x0001",
    )
    payload = profile.to_dict()
    assert payload["protocol"] == "auto"
    assert payload["device_type"] == "hybrid"
    assert payload["mac"] == "02:00:00:00:00:05"
    assert payload["alias"] == "Temu Pro"
    assert payload["vendor_id"] == "2E5A"
    assert payload["product_id"] == "0001"

    restored = ControllerProfile.from_dict(payload)
    assert restored == profile


@pytest.mark.parametrize(
    ("protocol", "expected"),
    [
        (ConnectionProtocol.CLASSIC, "classic"),
        (ConnectionProtocol.BLE, "ble"),
        (ConnectionProtocol.AUTO, "auto"),
    ],
)
def test_protocol_is_serialized_explicitly(protocol: ConnectionProtocol, expected: str) -> None:
    profile = ControllerProfile.create(
        alias="Mando",
        mac="02:00:00:00:00:09",
        device_type=DeviceType.GENERIC,
        protocol=protocol,
    )
    assert profile.to_dict()["protocol"] == expected
    assert ControllerProfile.from_dict(profile.to_dict()).protocol is protocol


def test_controller_profile_from_dict_reports_missing_and_unknown_fields() -> None:
    with pytest.raises(ValueError, match="Faltan campos"):
        ControllerProfile.from_dict({"id": "x", "alias": "A"})
    base = {
        "id": "x",
        "alias": "A",
        "mac": "02:00:00:00:00:01",
        "device_type": "dualsense",
        "protocol": "classic",
    }
    with pytest.raises(ValueError, match="Tipo de mando desconocido"):
        ControllerProfile.from_dict({**base, "device_type": "dreamcast"})
    with pytest.raises(ValueError, match="Protocolo desconocido"):
        ControllerProfile.from_dict({**base, "protocol": "zigbee"})
    with pytest.raises(ValueError, match="MAC"):
        ControllerProfile.from_dict({**base, "mac": "not-a-mac"})


def test_profile_mark_connected_and_rename() -> None:
    profile = ControllerProfile.create(
        alias="Mando",
        mac="02:00:00:00:00:01",
        device_type=DeviceType.SWITCH_PRO,
        protocol=ConnectionProtocol.CLASSIC,
    )
    assert profile.last_connected_at is None
    profile.mark_connected()
    assert profile.last_connected_at is not None
    profile.rename("  Switch del salón ")
    assert profile.alias == "Switch del salón"


def test_connection_status_labels_and_busy_flags() -> None:
    assert ConnectionState.READY.label == "Listo"
    assert ConnectionState.CLEANING.label == "Limpiando caché..."
    assert ConnectionState.WAITING.label == "Esperando pairing..."
    assert ConnectionState.SEARCHING.label == "Buscando mando en pairing..."
    assert ConnectionState.PAIRING.label == "Emparejando..."
    assert ConnectionState.CONNECTED.label == "Conectado"
    assert ConnectionState.DISCONNECTING.label == "Desconectando..."
    assert ConnectionState.OFF.label == "Apagado / Desconectado"
    assert ConnectionState.ERROR.label == "Error"
    assert ConnectionState.CLEANING.is_busy
    assert ConnectionState.WAITING.is_busy
    assert ConnectionState.SEARCHING.is_busy
    assert ConnectionState.PAIRING.is_busy
    assert ConnectionState.DISCONNECTING.is_busy
    assert not ConnectionState.OFF.is_busy
    assert not ConnectionState.READY.is_busy
    assert not ConnectionState.CONNECTED.is_busy
    assert not ConnectionState.ERROR.is_busy

    status = ConnectionStatus(ConnectionState.ERROR, "Falló", "Detalle técnico")
    assert status.tooltip == "Falló\nDetalle técnico"
    assert ConnectionStatus().state is ConnectionState.READY


def test_discovered_device_normalises_fields() -> None:
    device = DiscoveredDevice(
        name="  Gamepad   Pro ",
        mac="02-00-00-00-00-05",
        protocol="auto",  # type: ignore[arg-type]
        device_type="hybrid",  # type: ignore[arg-type]
        source="classic+ble",
        vendor_id="2e5a",
    )
    assert device.name == "Gamepad Pro"
    assert device.mac == "02:00:00:00:00:05"
    assert device.protocol is ConnectionProtocol.AUTO
    assert device.device_type is DeviceType.HYBRID
    assert device.source_label == "Classic + BLE"
