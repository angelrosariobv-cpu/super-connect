"""Super Connect entry point.

Run in development with::

    python -m src.main

The frozen executable requests elevation through its UAC manifest
(``uac_admin=True`` in ``super_connect.spec``); when run from source without
admin rights the header offers a clickable elevation shortcut instead.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

# Allow both ``python -m src.main`` and ``python src/main.py`` (PyInstaller entry).
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QGuiApplication
from PyQt6.QtWidgets import QApplication, QMessageBox

from src import __app_name__, __version__
from src.core.bluetooth_manager import BluetoothManager
from src.core.paths import assets_dir, config_file, stylesheet_path
from src.ui.dialogs import ConfirmDialog
from src.ui.icons import app_icon
from src.ui.main_window import MainWindow
from src.ui.widgets import apply_dark_titlebar


def _ensure_stdio() -> None:
    """PyInstaller's windowed mode has no console; keep logging safe."""

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            "SuperConnect.Desktop.1"
        )
    except Exception:
        pass


def _load_stylesheet() -> str:
    path = stylesheet_path()
    try:
        css = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"[Super Connect] No se pudo cargar el tema ({path}): {exc}", file=sys.stderr)
        return ""
    # Qt resolves relative url() entries inconsistently across dev/frozen runs;
    # point the combo-box arrow at its absolute bundle path instead.
    arrow = path.with_name("chevron_down.png")
    if arrow.exists():
        css = css.replace("url(chevron_down.png)", f'url("{arrow.as_posix()}")')
    return css


def _install_excepthook(window: MainWindow) -> None:
    """Show unhandled UI exceptions in a styled dialog and keep a temp log."""

    def hook(exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        log_path = Path(tempfile.gettempdir()) / "superconnect-error.log"
        try:
            log_path.write_text(details, encoding="utf-8")
        except OSError:
            pass
        try:
            ConfirmDialog(
                window,
                title="Error inesperado",
                message=(
                    "Super Connect encontró un error inesperado, pero la aplicación "
                    "sigue abierta. Puedes reintentar la operación."
                ),
                detail=f"{exc_type.__name__}: {exc}\n\nDetalle técnico guardado en:\n{log_path}",
                confirm_text="Entendido",
                cancel_text=None,
                destructive=False,
                icon_name="info",
            ).exec()
        except Exception:
            sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook


def _create_application(argv: list[str]) -> QApplication:
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv)
    app.setApplicationName(__app_name__)
    app.setApplicationDisplayName(__app_name__)
    app.setOrganizationName("SuperConnect")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter"])
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyleSheet(_load_stylesheet())
    return app


def _run_self_test(args: list[str]) -> int:
    """Headless packaging smoke test: ``SuperConnect.exe --self-test [out.json]``.

    It never pairs, unpairs or deletes anything and never writes real MAC
    addresses to the report; it only reports feature availability and counts.
    """

    output_path: Path | None = None
    for index, arg in enumerate(args):
        if arg == "--self-test" and index + 1 < len(args) and not args[index + 1].startswith("-"):
            output_path = Path(args[index + 1]).expanduser()
            break
        if arg.startswith("--self-test="):
            output_path = Path(arg.split("=", 1)[1]).expanduser()
            break
    if output_path is None:
        output_path = Path(tempfile.gettempdir()) / "super_connect_self_test.json"

    report: dict[str, object] = {
        "app": __app_name__,
        "version": __version__,
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "checks": {},
    }
    checks: dict[str, object] = {}
    report["checks"] = checks

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks[name] = {"ok": ok, "detail": detail}

    try:
        assets = assets_dir()
        required = [
            assets / "icon.ico",
            assets / "icon.png",
            *(assets / "icons" / name for name in (
                "switch_pro.svg", "dualshock4.svg", "dualsense.svg",
                "ps4_clone.svg", "hybrid.svg", "xbox.svg", "generic.svg",
            )),
        ]
        missing = [item.name for item in required if not item.exists()]
        record("assets", not missing, f"missing={missing}")
        record("stylesheet", stylesheet_path().is_file(), str(stylesheet_path()))

        from winsdk.windows.devices.bluetooth import BluetoothDevice, BluetoothLEDevice

        classic_selector = BluetoothDevice.get_device_selector_from_pairing_state(False)
        ble_selector = BluetoothLEDevice.get_device_selector_from_pairing_state(False)
        record("winsdk", bool(classic_selector and ble_selector), "WinRT selectors built")

        from winsdk.windows.devices.enumeration import DevicePairingResultStatus

        record(
            "winsdk_pairing_enum",
            getattr(DevicePairingResultStatus, "PAIRED", None) is not None,
            "DevicePairingResultStatus disponible",
        )

        from bleak import BleakScanner

        scanner = BleakScanner()
        backend = getattr(scanner, "_backend", scanner)
        backend_module = type(backend).__module__
        record("bleak", "winrt" in backend_module.lower(), f"BleakScanner backend={backend_module}")

        from src.core.pnp_cleaner import list_bluetooth_pnp_records
        from src.core.bluetooth_manager import parse_windows_bluetooth_records

        records = list_bluetooth_pnp_records(timeout=20.0)
        devices = parse_windows_bluetooth_records(records)
        record("powershell_pnp", True, f"records={len(records)}, controllers={len(devices)}")

        pair_attempt = asyncio.run(_async_self_test())
        record("async_manager_scan_import", True, pair_attempt)

        record("config_path", True, str(config_file()))
        record("ui_imports", True, "MainWindow/RegisterDialog importados")
    except Exception as exc:
        record("exception", False, f"{type(exc).__name__}: {exc}")
        report["traceback"] = traceback.format_exc()

    report["success"] = all(
        bool(item.get("ok")) for item in checks.values() if isinstance(item, dict)
    )
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return 0 if report["success"] else 1


async def _async_self_test() -> str:
    # Exercise the manager coroutine wiring and the native unpair path without
    # touching any real device: the MAC below is a fictional locally
    # administered address that cannot exist.
    from src.core import pnp_cleaner
    from src.core.bluetooth_manager import disconnect_controller

    manager = BluetoothManager()
    devices = await manager.list_windows_paired()
    win32_codes: list[int] = []
    win32_ok = pnp_cleaner.remove_bluetooth_device_win32(
        "02:00:00:00:00:99", code_out=win32_codes
    )
    unpair = await pnp_cleaner.unpair_device("02:00:00:00:00:99", timeout=1.0)
    power_ok, power_message = await asyncio.to_thread(
        disconnect_controller, "02:00:00:00:00:99"
    )
    win32_detail = f"ok={win32_ok}, code={win32_codes[0] if win32_codes else 'n/a'}"
    return (
        f"list_windows_paired ok ({len(devices)} dispositivos); "
        f"BluetoothRemoveDevice no-op ({win32_detail}); "
        f"unpair_device no-op ok ({len(unpair.unpaired)} cambios, {len(unpair.errors)} avisos); "
        f"power-off IOCTL probe ok={power_ok} ({power_message})"
    )


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio()
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in args or any(arg.startswith("--self-test=") for arg in args):
        return _run_self_test(args)
    if "--version" in args:
        print(f"{__app_name__} {__version__}")
        return 0

    _set_windows_app_id()
    try:
        app = _create_application([sys.argv[0], *args])
    except Exception as exc:  # pragma: no cover - startup failure fallback
        print(f"[Super Connect] Error al iniciar Qt: {exc}", file=sys.stderr)
        return 1

    try:
        window = MainWindow()
        _install_excepthook(window)
        window.show()
        apply_dark_titlebar(window)
    except Exception as exc:  # pragma: no cover - startup failure fallback
        traceback.print_exc()
        QMessageBox.critical(
            None,
            "Super Connect",
            f"No se pudo iniciar la aplicación:\n\n{type(exc).__name__}: {exc}",
        )
        return 1
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
