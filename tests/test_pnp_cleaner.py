from __future__ import annotations

import base64
import subprocess
from typing import Any

import pytest

from src.core import pnp_cleaner
from src.core.pnp_cleaner import (
    CleanupResult,
    PnpCleanerError,
    PnpNode,
    _run_powershell_json,
    find_device_nodes,
    list_bluetooth_pnp_records,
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
