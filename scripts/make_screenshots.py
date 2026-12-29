"""Generate portfolio screenshots in ``docs/`` using fictional controllers only.

The script never touches the real Windows configuration or Bluetooth stack:
it points ``SUPER_CONNECT_HOME`` at a temporary folder and uses an in-memory
fake manager for the registration dialog.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Use the real Windows platform plugin (and therefore real fonts) while keeping
# windows off-screen. ``WA_DontShowOnScreen`` also lets the widget exceed the
# desktop work area for high-resolution portfolio images.
os.environ.pop("QT_QPA_PLATFORM", None)

from PIL import Image
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from src.core.models import (
    ConnectionProtocol,
    ConnectionState,
    ConnectionStatus,
    DeviceType,
    DiscoveredDevice,
)
from src.main import _create_application
from src.ui.main_window import MainWindow
from src.ui.register_dialog import RegisterDialog


class FakeManager:
    """In-memory stand-in for BluetoothManager used only for screenshots."""

    PAIRED = [
        DiscoveredDevice(
            name="Pro Controller",
            mac="02:00:00:00:00:01",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.SWITCH_PRO,
            source="windows",
            paired=True,
            vendor_id="057E",
            product_id="2009",
        ),
        DiscoveredDevice(
            name="Wireless Controller",
            mac="02:00:00:00:00:02",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.DUALSHOCK4,
            source="windows",
            paired=True,
            vendor_id="054C",
            product_id="09CC",
        ),
        DiscoveredDevice(
            name="DualSense Wireless Controller",
            mac="02:00:00:00:00:03",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.DUALSENSE,
            source="windows",
            paired=True,
            vendor_id="054C",
            product_id="0CE6",
        ),
        DiscoveredDevice(
            name="Wireless Controller",
            mac="02:00:00:00:00:04",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.PS4_CLONE,
            source="windows",
            paired=True,
            vendor_id="1A2B",
            product_id="3C4D",
        ),
        DiscoveredDevice(
            name="Gamepad Pro",
            mac="02:00:00:00:00:05",
            protocol=ConnectionProtocol.AUTO,
            device_type=DeviceType.HYBRID,
            source="windows",
            paired=True,
            vendor_id="2E5A",
            product_id="0001",
        ),
    ]
    SCAN = [
        DiscoveredDevice(
            name="Wireless Controller",
            mac="02:00:00:00:00:04",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.DUALSHOCK4,
            source="classic",
            rssi=-54,
        ),
        DiscoveredDevice(
            name="Gamepad Pro",
            mac="02:00:00:00:00:05",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.HYBRID,
            source="classic",
            rssi=-61,
        ),
        DiscoveredDevice(
            name="Gamepad Pro",
            mac="02:00:00:00:00:05",
            protocol=ConnectionProtocol.AUTO,
            device_type=DeviceType.HYBRID,
            source="classic+ble",
            rssi=-59,
        ),
        DiscoveredDevice(
            name="Pro Controller",
            mac="02:00:00:00:00:06",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.SWITCH_PRO,
            source="classic",
            rssi=-67,
        ),
        DiscoveredDevice(
            name="DualSense Wireless Controller",
            mac="02:00:00:00:00:03",
            protocol=ConnectionProtocol.CLASSIC,
            device_type=DeviceType.DUALSENSE,
            source="ble",
            rssi=-72,
        ),
    ]

    async def list_windows_paired(self) -> list[DiscoveredDevice]:
        await asyncio.sleep(0.15)
        return list(self.PAIRED)

    async def power_off(self, profile, on_progress=None, **kwargs):
        message = (
            "Enlace Bluetooth cortado. El mando entrará en suspensión o se apagará automáticamente."
        )
        if on_progress is not None:
            on_progress(
                ConnectionStatus(
                    ConnectionState.DISCONNECTING,
                    "Desconectando...",
                    f"Cortando el enlace Bluetooth de «{profile.alias}» (el emparejamiento se conserva)…",
                )
            )
            on_progress(
                ConnectionStatus(
                    ConnectionState.OFF,
                    "Apagado / Desconectado",
                    f"«{profile.alias}»: {message} Emparejamiento conservado.",
                )
            )
        return SimpleNamespace(success=True, state=ConnectionState.OFF, message=message, detail=message)

    async def scan_pairing(self, duration: float = 12.0, on_device=None) -> list[DiscoveredDevice]:
        for index, device in enumerate(self.SCAN):
            await asyncio.sleep(0.28 if index else 0.2)
            if on_device is not None:
                on_device(device)
        await asyncio.sleep(25.0)
        return list(self.SCAN)


def _save_downscaled(raw: Path, final: Path, width: int) -> None:
    image = Image.open(raw).convert("RGB")
    if image.width > width:
        height = int(round(image.height * width / image.width))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    final.parent.mkdir(parents=True, exist_ok=True)
    image.save(final, format="PNG", optimize=True)


def _wait_until(predicate, timeout_ms: int = 3000) -> bool:
    waited = 0
    while waited < timeout_ms:
        if predicate():
            return True
        QTest.qWait(25)
        waited += 25
    return bool(predicate())


def make_main_screenshot(raw_dir: Path, app: QApplication) -> Path:
    _ = app  # keep the QApplication alive for the whole script
    demo_home = raw_dir / "demo_home"
    if demo_home.exists():
        shutil.rmtree(demo_home)
    (demo_home / "config").mkdir(parents=True)
    shutil.copy(ROOT / "config" / "controllers.example.json", demo_home / "config" / "controllers.json")
    os.environ["SUPER_CONNECT_HOME"] = str(demo_home)

    window = MainWindow(admin=True)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(1660, 1020)
    ids = [profile.id for profile in window._profiles]

    window._apply_card_status(
        ids[0],
        ConnectionStatus(ConnectionState.READY, "Listo para reconectar", "Listo para reconectar cuando quieras."),
    )
    window._apply_card_status(
        ids[1],
        ConnectionStatus(
            ConnectionState.CONNECTED,
            "Conectado",
            "BluetoothRemoveDevice (Win32) eliminó el registro de emparejamiento (código 0). "
            "Emparejamiento nativo eliminado en Windows (Classic HID) para PS4 Azul de mi primo. "
            "«PS4 Azul de mi primo» encontrado por MAC vía Classic HID y conectado. "
            "Custom pairing (CONFIRM_ONLY) status: PAIRED.",
        ),
    )
    window._apply_card_status(
        ids[2],
        ConnectionStatus(
            ConnectionState.CLEANING,
            "Limpiando caché...",
            "Desemparejando «DualSense Living» y eliminando nodos PnP fantasma…",
        ),
    )
    window._apply_card_status(
        ids[3],
        ConnectionStatus(
            ConnectionState.SEARCHING,
            "Buscando mando en pairing...",
            "Buscando «Clon PS4 Negro» por Classic HID + BLE "
            "(MAC o nombre «Wireless Controller»)…",
        ),
    )
    window._apply_card_status(
        ids[4],
        ConnectionStatus(
            ConnectionState.OFF,
            "Apagado / Desconectado",
            "Enlace Bluetooth cortado. El mando entrará en suspensión o se "
            "apagará automáticamente. Emparejamiento conservado.",
        ),
    )
    for text, level in (
        ("PS4 Azul de mi primo: BluetoothRemoveDevice (Win32) eliminó el registro de emparejamiento (código 0).", "info"),
        ("PS4 Azul de mi primo: «PS4 Azul de mi primo» encontrado por MAC vía Classic HID y conectado. Custom pairing (CONFIRM_ONLY) status: PAIRED.", "success"),
        ("DualSense Living: Desemparejando «DualSense Living» y eliminando nodos PnP fantasma…", "warning"),
        ("Clon PS4 Negro: Buscando «Clon PS4 Negro» por Classic HID + BLE (MAC o nombre «Wireless Controller»)…", "info"),
        ("Temu Pro: Enlace Bluetooth cortado. El mando entrará en suspensión o se apagará automáticamente. Emparejamiento conservado.", "success"),
    ):
        window._log(text, level)

    window.show()
    QTest.qWait(180)
    window._toggle_log()
    QTest.qWait(320)

    raw = raw_dir / "main_raw.png"
    window.grab().save(str(raw))
    window._force_close = True
    window.close()
    QTest.qWait(60)
    return raw


def make_register_screenshots(raw_dir: Path, app: QApplication) -> tuple[Path, Path]:
    _ = app  # keep the QApplication alive for the whole script
    manager = FakeManager()
    registered = {"02:00:00:00:00:01"}

    # --- Paired tab --------------------------------------------------------
    paired_dialog = RegisterDialog(manager, set(registered))
    paired_dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    paired_dialog.show()
    _wait_until(lambda: paired_dialog._paired_loaded)
    QTest.qWait(120)
    ds4_row = paired_dialog._paired_rows.get("02:00:00:00:00:02")
    if ds4_row is not None:
        paired_dialog._on_row_clicked(ds4_row)
    paired_dialog._alias_input.setText("PS4 Azul de mi primo")
    QTest.qWait(120)
    paired_raw = raw_dir / "register_paired_raw.png"
    paired_dialog.grab().save(str(paired_raw))
    paired_dialog.reject()
    QTest.qWait(80)

    # --- Scan tab (captured mid-scan) --------------------------------------
    scan_dialog = RegisterDialog(manager, set(registered))
    scan_dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scan_dialog.show()
    _wait_until(lambda: scan_dialog._paired_loaded)
    scan_dialog._switch_tab(1)
    scan_dialog._start_scan()
    _wait_until(lambda: "02:00:00:00:00:05" in scan_dialog._scan_rows, timeout_ms=3000)
    QTest.qWait(520)
    hybrid_row = scan_dialog._scan_rows.get("02:00:00:00:00:05")
    if hybrid_row is not None:
        scan_dialog._on_row_clicked(hybrid_row)
    scan_dialog._alias_input.setText("Temu Pro")
    QTest.qWait(260)
    scan_raw = raw_dir / "register_scan_raw.png"
    scan_dialog.grab().save(str(scan_raw))
    scan_dialog.reject()
    QTest.qWait(120)
    return paired_raw, scan_raw


def main() -> int:
    raw_dir = Path(tempfile.mkdtemp(prefix="superconnect_shots_"))
    docs = ROOT / "docs"
    try:
        app = QApplication.instance() or _create_application(sys.argv)
        main_raw = make_main_screenshot(raw_dir, app)
        paired_raw, scan_raw = make_register_screenshots(raw_dir, app)
        _save_downscaled(main_raw, docs / "screenshot.png", 1800)
        _save_downscaled(paired_raw, docs / "register-paired.png", 1500)
        _save_downscaled(scan_raw, docs / "register-scan.png", 1500)
        for name in ("screenshot.png", "register-paired.png", "register-scan.png"):
            target = docs / name
            print(f"Generated {target.relative_to(ROOT)} ({target.stat().st_size:,} bytes)")
    finally:
        shutil.rmtree(raw_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
