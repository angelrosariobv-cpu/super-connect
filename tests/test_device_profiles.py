from __future__ import annotations

from pathlib import Path

import pytest

from src.core.device_profiles import (
    PROFILE_ORDER,
    all_profile_meta,
    detect_device_type,
    extract_vid_pid,
    normalize_hex_id,
    profile_meta,
    recommended_protocol,
    suggest_alias,
)
from src.core.models import ConnectionProtocol, DeviceType

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("name", "vid", "pid", "protocol", "expected"),
    [
        ("Pro Controller", "057E", "2009", "classic", DeviceType.SWITCH_PRO),
        ("Nintendo Switch Pro Controller", None, None, None, DeviceType.SWITCH_PRO),
        ("Joy-Con (R)", "057E", "2007", "classic", DeviceType.SWITCH_PRO),
        ("Pro Controller", None, None, "classic", DeviceType.SWITCH_PRO),
        ("Wireless Controller", "054C", "09CC", "classic", DeviceType.DUALSHOCK4),
        ("DUALSHOCK 4 Wireless Controller", None, None, "classic", DeviceType.DUALSHOCK4),
        ("DualSense Wireless Controller", "054C", "0CE6", "classic", DeviceType.DUALSENSE),
        ("DualSense Edge", None, None, "classic", DeviceType.DUALSENSE),
        ("PS5 Controller", None, None, "classic", DeviceType.DUALSENSE),
        # Clones: PS4 name with a third-party VID, or a BLE "Wireless Controller".
        ("Wireless Controller", "1A2B", "3C4D", "classic", DeviceType.PS4_CLONE),
        ("Wireless Controller", "2E5A", "0001", "ble", DeviceType.PS4_CLONE),
        ("Wireless Controller", None, None, "ble", DeviceType.PS4_CLONE),
        ("PS4 Wireless Controller", "1234", "0002", "classic", DeviceType.PS4_CLONE),
        # Hybrid / Temu / WindSeeker / Xbox-Switch / BLE pads.
        ("WindSeeker II", None, None, "classic", DeviceType.HYBRID),
        ("WindSeeker II", "2E5A", "0001", "classic", DeviceType.HYBRID),
        ("WindSeeker", "1A2B", "3C4D", "ble", DeviceType.HYBRID),
        ("Gamepad", None, None, "classic", DeviceType.HYBRID),
        ("Gamepad Pro", None, None, None, DeviceType.HYBRID),
        ("Temu Pro", None, None, None, DeviceType.HYBRID),
        ("8BitDo Ultimate", None, None, "classic", DeviceType.HYBRID),
        ("GameSir T4 Pro", None, None, "ble", DeviceType.HYBRID),
        ("Xbox-Switch Pro", None, None, "auto", DeviceType.HYBRID),
        ("Gamepad", "2E5A", "0001", "ble", DeviceType.HYBRID),
        ("Pro Controller", "2E5A", "0001", "classic", DeviceType.HYBRID),
        # Xbox uses auto (Classic → BLE).
        ("Xbox Wireless Controller", None, None, "ble", DeviceType.XBOX),
        ("Xbox One Controller", None, None, "classic", DeviceType.XBOX),
        # Generic or unrelated Bluetooth devices.
        ("Gamepad", "2E5A", "0001", "classic", DeviceType.HYBRID),
        ("PC Gamepad", "2E5A", "0001", "classic", DeviceType.HYBRID),
        ("Cubitt Headphones Lite", "05D6", "000A", "classic", DeviceType.GENERIC),
        ("KM-A1520B", None, None, "classic", DeviceType.GENERIC),
        ("", None, None, None, DeviceType.GENERIC),
    ],
)
def test_detect_device_type(
    name: str,
    vid: str | None,
    pid: str | None,
    protocol: str | None,
    expected: DeviceType,
) -> None:
    assert detect_device_type(name, vid, pid, protocol) is expected


def test_both_transports_promotes_generic_and_clone_to_hybrid() -> None:
    assert (
        detect_device_type("Wireless Controller", protocol="auto", both_transports=True)
        is DeviceType.PS4_CLONE
    )
    # Unknown third-party device seen over both radios -> hybrid only with VID/PID.
    assert (
        detect_device_type("Mystery Pad", "2E5A", "0001", "auto", both_transports=True)
        is DeviceType.HYBRID
    )
    assert (
        detect_device_type("Mystery Pad", None, None, "auto", both_transports=True)
        is DeviceType.GENERIC
    )


@pytest.mark.parametrize(
    ("device_type", "expected"),
    [
        (DeviceType.SWITCH_PRO, ConnectionProtocol.CLASSIC),
        (DeviceType.DUALSHOCK4, ConnectionProtocol.CLASSIC),
        (DeviceType.DUALSENSE, ConnectionProtocol.CLASSIC),
        (DeviceType.PS4_CLONE, ConnectionProtocol.CLASSIC),
        (DeviceType.HYBRID, ConnectionProtocol.AUTO),
        (DeviceType.XBOX, ConnectionProtocol.AUTO),
        (DeviceType.GENERIC, ConnectionProtocol.AUTO),
    ],
)
def test_recommended_protocol_defaults(device_type: DeviceType, expected: ConnectionProtocol) -> None:
    assert recommended_protocol(device_type) is expected


def test_recommended_protocol_for_generic_uses_observed_transport() -> None:
    assert recommended_protocol(DeviceType.GENERIC, {"ble"}) is ConnectionProtocol.BLE
    assert recommended_protocol(DeviceType.GENERIC, {"classic"}) is ConnectionProtocol.CLASSIC
    assert recommended_protocol(DeviceType.GENERIC, {"classic", "ble"}) is ConnectionProtocol.AUTO
    # Specific families ignore transport hints.
    assert recommended_protocol(DeviceType.DUALSENSE, {"ble"}) is ConnectionProtocol.CLASSIC


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"BTHENUM\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&09CC\8&1", ("054C", "09CC")),
        (r"BTHENUM\{00001200}_VID&0002057E_PID&2009\8&1", ("057E", "2009")),
        ("USB\\VID_057E&PID_2009", ("057E", "2009")),
        (r"BTHENUM\{00001124}_VID&00021234_PID&ABCD\7&2", ("1234", "ABCD")),
        ("no ids here", (None, None)),
        ("", (None, None)),
    ],
)
def test_extract_vid_pid(text: str, expected: tuple[str | None, str | None]) -> None:
    assert extract_vid_pid(text) == expected


def test_normalize_hex_id() -> None:
    assert normalize_hex_id("0x057e") == "057E"
    assert normalize_hex_id("VID&0002054C") == "054C"
    assert normalize_hex_id(0x0CE6) == "0CE6"
    assert normalize_hex_id(None) is None
    assert normalize_hex_id("  ") is None
    assert normalize_hex_id(-1) is None


def test_profile_metadata_is_complete_and_icons_exist() -> None:
    assert [meta.device_type for meta in all_profile_meta()] == list(PROFILE_ORDER)
    for meta in all_profile_meta():
        assert meta.label and meta.short_label and meta.badge and meta.subtitle
        assert meta.accent.startswith("#") and len(meta.accent) == 7
        assert (ROOT / "assets" / "icons" / meta.icon_file).is_file()
        assert profile_meta(meta.device_type) is meta


def test_suggest_alias_uses_friendly_names_for_generic_labels() -> None:
    assert suggest_alias("Wireless Controller", DeviceType.DUALSHOCK4) == "DualShock 4"
    assert suggest_alias("Pro Controller", DeviceType.SWITCH_PRO) == "Switch Pro"
    assert suggest_alias("Gamepad Pro", DeviceType.HYBRID) == "Gamepad Pro"
    assert suggest_alias("", DeviceType.DUALSENSE) == "DualSense"
