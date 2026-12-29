"""Windows UAC helpers."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

from src.core.paths import config_root


def is_admin() -> bool:
    """Return True when the current process has an elevated token."""

    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return False


def relaunch_elevated() -> tuple[bool, str]:
    """Start a new elevated copy of Super Connect through the UAC prompt.

    Returns ``(True, "")`` when Windows accepted the launch request. The
    caller should normally close the current non-elevated instance.
    """

    if os.name != "nt":
        return False, "La elevación UAC solo está disponible en Windows."

    if getattr(sys, "frozen", False):
        executable = sys.executable
        params = ""
    else:
        executable = sys.executable
        entrypoint = Path(__file__).resolve().parents[1] / "main.py"
        params = subprocess.list2cmdline([str(entrypoint)])

    try:
        result = int(
            ctypes.windll.shell32.ShellExecuteW(  # type: ignore[attr-defined]
                None,
                "runas",
                executable,
                params,
                str(config_root()),
                1,
            )
        )
    except Exception as exc:  # pragma: no cover - defensive guard
        return False, f"No se pudo abrir el diálogo de UAC: {exc}"

    if result <= 32:
        # 5 == SE_ERR_ACCESSDENIED (the user dismissed the UAC prompt).
        if result == 5:
            return False, "Elevación cancelada."
        return False, f"Windows no pudo iniciar la instancia elevada (código {result})."
    return True, ""
