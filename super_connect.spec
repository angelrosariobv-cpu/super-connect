# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for Super Connect.

Equivalent CLI flags:
    pyinstaller --noconsole --onefile --icon=assets/icon.ico ^
        --name=SuperConnect --uac-admin --add-data "assets;assets" ^
        --add-data "src/ui/styles;ui/styles" src/main.py

Set SUPER_CONNECT_SKIP_UAC=1 only for automated smoke-builds that cannot answer
the UAC prompt; normal builds always request administrator elevation.
"""

import os
from importlib.metadata import distributions
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, collect_dynamic_libs

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "src" / "ui" / "styles"), "ui/styles"),
]

# ---------------------------------------------------------------------------
# winsdk ships a single native runtime (_winrt.pyd) plus pure-Python
# projections; winrt (used by bleak's WinRT backend) ships projection tables
# and runtime DLLs that PyInstaller cannot discover by static analysis alone.
# ---------------------------------------------------------------------------
binaries = []
try:
    import winsdk

    winsdk_root = Path(next(iter(winsdk.__path__)))
    runtime_pyd = winsdk_root / "_winrt.pyd"
    if runtime_pyd.is_file():
        binaries.append((str(runtime_pyd), "winsdk"))
except Exception as exc:  # pragma: no cover - surfaced in the build log
    print(f"[super_connect.spec] winsdk runtime not found: {exc}")

for dist in distributions():
    dist_name = (dist.metadata.get("Name") or "").lower()
    if not dist_name.startswith("winrt"):
        continue
    for file in dist.files or []:
        if file.name == "_table.pywinrt":
            package = "/".join(file.parts[:-1])
            datas.append((str(dist.locate_file(file)), package))
        elif file.name.lower().endswith(".dll"):
            package = "/".join(file.parts[:-1])
            binaries.append((str(dist.locate_file(file)), package))

hiddenimports = [
    "winsdk.system",
    "winsdk.windows.devices.bluetooth",
    "winsdk.windows.devices.bluetooth.advertisement",
    "winsdk.windows.devices.bluetooth.genericattributeprofile",
    "winsdk.windows.devices.bluetooth.rfcomm",
    "winsdk.windows.devices.enumeration",
    "winsdk.windows.devices.radios",
    "winsdk.windows.foundation",
    "winsdk.windows.foundation.collections",
    "winsdk.windows.storage.streams",
    "winrt.system",
    "winrt.windows.devices.bluetooth",
    "winrt.windows.devices.bluetooth.advertisement",
    "winrt.windows.devices.bluetooth.genericattributeprofile",
    "winrt.windows.devices.enumeration",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.storage.streams",
]
hiddenimports += collect_submodules("bleak.backends.winrt")
binaries += collect_dynamic_libs("winrt")

uac_admin = os.environ.get("SUPER_CONNECT_SKIP_UAC") != "1"

a = Analysis(
    [str(ROOT / "src" / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PIL", "numpy", "unittest"],
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="SuperConnect",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(ROOT / "assets" / "icon.ico")],
    uac_admin=uac_admin,
    uac_uiaccess=False,
)
