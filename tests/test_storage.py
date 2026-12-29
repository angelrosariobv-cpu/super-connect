from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.models import ConnectionProtocol, ControllerProfile, DeviceType
from src.core.storage import SCHEMA_VERSION, ControllerStore, StorageError

ROOT = Path(__file__).resolve().parent.parent


def make_profile(mac: str = "02:00:00:00:00:01", alias: str = "Switch Pro") -> ControllerProfile:
    return ControllerProfile.create(
        alias=alias,
        mac=mac,
        device_type=DeviceType.SWITCH_PRO,
        protocol=ConnectionProtocol.CLASSIC,
        original_name="Pro Controller",
        vendor_id="057E",
        product_id="2009",
    )


def test_load_missing_file_returns_empty_list(tmp_path: Path) -> None:
    store = ControllerStore(tmp_path / "config" / "controllers.json")
    assert store.load() == []
    assert store.path == tmp_path / "config" / "controllers.json"


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    store = ControllerStore(tmp_path / "config" / "controllers.json")
    profile = make_profile()
    store.save([profile])

    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == SCHEMA_VERSION
    assert raw["controllers"][0]["mac"] == "02:00:00:00:00:01"
    assert raw["controllers"][0]["protocol"] == "classic"
    assert store.load() == [profile]
    assert not list(store.path.parent.glob("*.tmp"))


def test_add_update_delete_flow(tmp_path: Path) -> None:
    store = ControllerStore(tmp_path / "controllers.json")
    first = make_profile()
    second = make_profile("02:00:00:00:00:02", "DualSense")
    second.device_type = DeviceType.DUALSENSE
    second.protocol = ConnectionProtocol.BLE

    assert store.add(first) == [first]
    assert store.add(second) == [first, second]
    assert store.load()[1].protocol is ConnectionProtocol.BLE

    first.rename("Switch del salón")
    updated = store.update(first)
    assert updated[0].alias == "Switch del salón"

    remaining = store.delete(second.id)
    assert remaining == [first]
    assert store.load() == [first]


def test_add_rejects_duplicate_mac_even_with_different_separators(tmp_path: Path) -> None:
    store = ControllerStore(tmp_path / "controllers.json")
    store.add(make_profile())
    duplicate = make_profile("02-00-00-00-00-01", "Otro")
    with pytest.raises(StorageError, match="ya está registrado"):
        store.add(duplicate)


def test_update_and_delete_missing_profile_raise(tmp_path: Path) -> None:
    store = ControllerStore(tmp_path / "controllers.json")
    profile = make_profile()
    with pytest.raises(StorageError, match="actualizar"):
        store.update(profile)
    with pytest.raises(StorageError, match="eliminar"):
        store.delete("does-not-exist")


def test_corrupt_json_raises_and_can_be_quarantined(tmp_path: Path) -> None:
    path = tmp_path / "controllers.json"
    path.write_text("{ this is not json", encoding="utf-8")
    store = ControllerStore(path)

    with pytest.raises(StorageError, match="JSON válido"):
        store.load()

    backup = store.quarantine_corrupt()
    assert backup is not None and backup.exists()
    assert "controllers.corrupt-" in backup.name
    assert not path.exists()
    assert store.load() == []


def test_unknown_schema_and_duplicate_macs_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "controllers.json"
    store = ControllerStore(path)
    path.write_text(json.dumps({"schema_version": 99, "controllers": []}), encoding="utf-8")
    with pytest.raises(StorageError, match="Versión de esquema"):
        store.load()

    profile = make_profile().to_dict()
    path.write_text(
        json.dumps({"schema_version": 1, "controllers": [profile, {**profile, "id": "other"}]}),
        encoding="utf-8",
    )
    with pytest.raises(StorageError, match="MAC duplicada"):
        store.load()


def test_example_config_contains_the_five_required_profiles() -> None:
    example = ROOT / "config" / "controllers.example.json"
    store = ControllerStore(example)
    profiles = store.load()
    assert len(profiles) == 5
    by_type = {profile.device_type: profile for profile in profiles}
    assert set(by_type) == {
        DeviceType.SWITCH_PRO,
        DeviceType.DUALSHOCK4,
        DeviceType.DUALSENSE,
        DeviceType.PS4_CLONE,
        DeviceType.HYBRID,
    }
    assert all(profile.mac.startswith("02:00:00:") for profile in profiles)
    assert {profile.protocol for profile in profiles} == {
        ConnectionProtocol.CLASSIC,
        ConnectionProtocol.AUTO,
    }
    assert by_type[DeviceType.SWITCH_PRO].vendor_id == "057E"
    assert by_type[DeviceType.DUALSHOCK4].vendor_id == "054C"
    assert by_type[DeviceType.DUALSENSE].vendor_id == "054C"
    assert by_type[DeviceType.HYBRID].protocol is ConnectionProtocol.AUTO
