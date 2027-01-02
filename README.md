# Super Connect

<p align="center">
  <img src="assets/icon.png" width="132" alt="Super Connect icon: neon gamepad and lightning bolt" />
</p>

<h3 align="center">One-click Bluetooth controller reconnect for Windows 10 & 11.</h3>

<p align="center">
  <a href="#installation"><img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-1f6feb?style=for-the-badge&logo=windows11&logoColor=white"></a>
  <a href="#installation"><img alt="Python" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-3776ab?style=for-the-badge&logo=python&logoColor=white"></a>
  <a href="#architecture"><img alt="UI" src="https://img.shields.io/badge/UI-PyQt6-41cd52?style=for-the-badge&logo=qt&logoColor=white"></a>
  <a href="#license"><img alt="License" src="https://img.shields.io/badge/license-MIT-f59e0b?style=for-the-badge"></a>
</p>

<p align="center">
  <img src="docs/screenshot.png" width="100%" alt="Super Connect main window showing five fictional controllers with different live states" />
</p>

Super Connect is a Windows desktop app that fixes the most annoying part of playing with Bluetooth controllers:
when Windows' pairing cache gets stuck, **you press one button instead of digging through Settings → Bluetooth →
Remove device → Add device** every time you switch between your PC and a console.

You register each controller once. From then on, **⚡ RECONNECT** wipes the stale PnP nodes for that exact MAC address
and asks Windows to pair the controller again, with live feedback for every step.

> The screenshots use fictional controllers (`02:00:00:00:00:0x` MACs) from
> [`config/controllers.example.json`](config/controllers.example.json). No real Bluetooth addresses live in this repository.

---

## Table of contents

- [The problem](#the-problem)
- [The solution](#the-solution)
- [Supported controllers](#supported-controllers)
- [Screenshots](#screenshots)
- [How “RECONNECT” works](#how-reconnect-works)
- [Architecture](#architecture)
- [Installation](#installation)
- [Build & package](#build--package)
- [Usage](#usage)
- [Privacy & safety](#privacy--safety)
- [Testing](#testing)
- [Technical note: why Windows loses controller sync](#technical-note-why-windows-loses-controller-sync)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [License](#license)
- [Resumen en español](#resumen-en-español)

---

## The problem

Switching a controller between a PC and a Nintendo Switch, PlayStation or Xbox is a normal couch-gaming workflow:
pair it with the console, play, come back to the PC. Windows often does not survive that round trip gracefully.

The Bluetooth stack keeps several pieces of state that can disagree with reality:

- the pairing/link key stored by the Bluetooth service,
- Plug and Play (PnP) device nodes under `BTHENUM` (Classic) and `BTHLE` (Bluetooth Low Energy),
- device properties, services and cached friendly names in the registry.

When a controller is paired with another host, it may replace its link key. Windows still believes the old pairing is
valid, exposes a **ghost device node**, and every connection attempt fails authentication. The Settings app then shows
the device as paired, so “Add device” does nothing useful — the only reliable fix is to remove the device and pair from
scratch. Doing that for three or four controllers before every session is slow and error-prone.

## The solution

Super Connect turns that repair ritual into a saved profile and a single click:

1. **Register once** — pick a controller already known to Windows or scan for one in pairing mode (Classic inquiry +
   active BLE), give it an alias and confirm its category and protocol.
2. **Press ⚡ RECONNECT** — the app first removes the pairing at its root with Win32 `BluetoothRemoveDevice`
   (`bthprops.cpl`, which clears the link key / remembered device from the Bluetooth registry cache), then runs
   `unpair_async()` for Classic/BLE transport state, deletes any residual `BTHENUM`/`BTHLE` PnP nodes, and runs a live
   14-second live search — an **active Classic AEP watcher** (`System.Devices.Aep.ProtocolId` = BR/EDR protocol GUID,
   `ASSOCIATION_ENDPOINT`, the same query Windows Settings uses) plus an active `BleakScanner`; after 6 s without a
   Classic match a real Win32 `BluetoothFindFirstDevice(fIssueInquiry=True, cTimeoutMultiplier=4)` inquiry runs as a
   safety net. Matching uses the saved MAC **or** the controller name (including `Pro Controller`, `WindSeeker`,
   `Gamepad`, `Wireless Controller`, `Xbox Wireless Controller`). As soon as
   the controller is seen, it pairs through **Custom Pairing** (`CONFIRM_ONLY` + `args.accept()` handler) on the live
   `DeviceInformation.pairing.custom`.
3. **Watch it happen** — each card shows a live, colour-coded status (`Limpiando caché...` →
   `Buscando mando en pairing...` → `Emparejando...` → `Conectado`) and a three-step tracker
   (`Limpiar caché → Emparejar → Conectado`). No operation blocks the UI.
4. **Reconnect all** — for local multiplayer sessions, **⚡ Reconectar todos** queues every saved controller and
   reconnects them one at a time, while the collapsible log records exactly what happened.
5. **Power off cleanly** — **⏻ Apagar** on each card (and **⏻ Apagar todos** in the header) cuts the active Bluetooth
   ACL link through Win32 `IOCTL_BTH_DISCONNECT_DEVICE`. PS4, PS5 and Switch Pro controllers suspend/power off by
   themselves without triggering Steam/Big Picture and **without losing their pairing**.

Other niceties:

- A modern dark “gaming/Fluent” interface built with PyQt6 and custom-painted widgets (no stock Tkinter look).
- Inline alias editing, clickable copy-safe MAC display, and a **Solo limpiar caché** action that unpairs natively and
  removes ghost nodes without starting a pairing.
- Discrete **⏻ Apagar** button per controller (dark secondary style, subtle red hover) and **⏻ Apagar todos** in the
  top bar for ending a local session; the card transitions `Desconectando...` → `Apagado / Desconectado`.
- A clear header pill: green **ADMIN** when elevated, clickable amber **ELEVACIÓN REQUERIDA** when not.
- Atomic JSON storage with corruption quarantine, so a broken config never bricks the app.
- An explicit `classic` / `ble` / `auto` transport saved for every controller.
- A UAC-aware PyInstaller build and a desktop shortcut that requests elevation automatically.

## Supported controllers

Detection combines device names, USB VID/PID hints extracted from Windows service nodes, and observed transports.
The registration dialog always lets you confirm or override the suggested category and protocol before saving.

| Profile | Typical names / identifiers | Detection hints | Default protocol | Badge |
|---|---|---|---|---|
| **Nintendo Switch Pro** | `Pro Controller`, `Nintendo Switch Pro Controller`, `Joy-Con (R)` | VID `057E` (Nintendo), `Nintendo` / `Joy-Con` names | `classic` | Red gamepad + cyan accent |
| **Sony DualShock 4 (PS4)** | `Wireless Controller`, `DUALSHOCK 4` | VID `054C` + PID `05C4` / `09CC` (Sony) | `classic` | Blue gamepad with coloured face buttons |
| **Sony DualSense (PS5)** | `DualSense Wireless Controller`, `DualSense Edge` | `DualSense` / `PS5` names, VID `054C` + PID `0CE6` / `0DF2` | `classic` | Cyan → violet gamepad |
| **Generic PS4 clone** | `Wireless Controller`, `PS4 Wireless Controller` | PS4 name with a third-party VID, or a BLE-only `Wireless Controller` | `classic` | Indigo gamepad with clone sparkle |
| **Hybrid (Temu / WindSeeker / Xbox-Switch / BLE)** | `WindSeeker II`, `Gamepad`, `Gamepad Pro`, `Temu Pro`, `8BitDo …`, `GameSir …`, `Xbox-Switch …`, dual-transport pads | `WindSeeker` / `Gamepad` / hybrid brand markers, or the same MAC seen over both Classic and BLE | `auto` (Classic → BLE) | Amber → pink gamepad with lightning bolt |
| **Xbox Wireless** | `Xbox Wireless Controller`, `Xbox One Controller` | `Xbox` name markers | `auto` | Green gamepad |
| **Generic** | headphones, keyboards, unknown Bluetooth devices | Fallback when no controller rule matches | `ble` / `classic` when observed, otherwise `auto` | Slate gamepad |

Protocol semantics (reconnect):

- **`classic`** — active AEP watcher created with
  `DeviceInformation.create_watcher(aqs, requested_props, DeviceInformationKind.ASSOCIATION_ENDPOINT)` where
  `aqs = System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"` (Bluetooth Classic BR/EDR) and
  `requested_props = ["System.Devices.Aep.DeviceAddress", "System.Devices.Aep.IsConnected"]`. The old
  pairing-state selector watcher did **not** force a real inquiry, so brand-new pairing-mode controllers were never
  reported. If the AEP watcher has no match after 6 s, a Win32 inquiry with `fIssueInquiry=True` and
  `cTimeoutMultiplier=4` (~5.1 s) runs through `BluetoothFindFirstDevice`; a match is resolved back to its AEP
  `DeviceInformation` and paired with Custom Pairing.
- **`ble`** — active `BleakScanner` search matched by MAC or name; the live BLE address is opened with
  `BluetoothLEDevice.from_bluetooth_address_async(...)` and paired with Custom Pairing through its
  `device_information.pairing.custom`.
- **`auto`** — the Classic AEP watcher/inquiry and the BLE scanner run **in parallel** during the same 14-second
  window. If the first match is found but pairing fails, the other radio is searched again as a fallback.

**Custom Pairing (no PIN):** standard `pairing.pair_async()` fails silently on generic HID controllers such as the
*WindSeeker II* (Shenzhen Newdragon, Switch/PC multi-mode) that have no PIN. Super Connect registers a
`pairing_requested` handler that calls `args.accept()` and awaits
`custom.pair_async(DevicePairingKinds.CONFIRM_ONLY)`, always removing the handler token in `finally`. The exact
`result.status.name` (`PAIRED`, `ALREADY_PAIRED`, `FAILED`, `ACCESS_DENIED`, …) is shown in the activity log/status bar.

Why live search instead of `from_bluetooth_address_async(saved_mac)`? Many hybrid controllers rotate or mask their
Bluetooth address in pairing mode, so the stored MAC is not visible to Windows even though the controller appears in
*Settings → Bluetooth*. The live search matches the saved MAC **or** the device name (original Windows/Bluetooth name
or saved alias), and pairs using the live `DeviceInformation`, which is reliable even when the MAC changed. Matching
ignores case, spaces and punctuation; MAC matching is checked first for every candidate, and a defensive second
`unpair_async()` is issued before pairing if Windows has rebuilt a still-paired ghost entry.

Classification is intentionally transparent: a clone with an unusual name or a hybrid in Classic-only mode can be
re-categorised in the registration form before saving.

## Screenshots

| Register from Windows paired devices | Scan in pairing mode (Classic + BLE) |
|---|---|
| ![Register dialog — paired devices tab](docs/register-paired.png) | ![Register dialog — scanning tab](docs/register-scan.png) |

The second screenshot shows a hybrid controller discovered over both transports: it is automatically promoted to
**Híbrido** with the **Auto · Classic → BLE** protocol.

## How “RECONNECT” works

For a saved controller with MAC `AA:BB:CC:DD:EE:FF` and protocol `classic`, `ble` or `auto`:

```text
Click RECONNECT
  │
  ├─ 1. Card → "Limpiando caché..." (amber, pulsing)
  │     a) Root removal with Win32:
  │          BLUETOOTH_ADDRESS.ullLong = int("AABBCCDDEEFF", 16)   (+ 8 bytes, little-endian bytes)
  │          ctypes.WinDLL("bthprops.cpl").BluetoothRemoveDevice(byref(addr))
  │            return 0    → ERROR_SUCCESS: pairing removed from the Bluetooth registry cache
  │            return 1168 → ERROR_NOT_FOUND: already absent (treated as success)
  │            any other → exact return code logged; cleanup continues with secondary steps
  │     b) Native WinRT unpair (transport state):
  │          BluetoothDevice.from_bluetooth_address_async(mac_int)      → Classic device_information
  │          BluetoothLEDevice.from_bluetooth_address_async(mac_int)    → BLE device_information
  │          if pairing.is_paired: await pairing.unpair_async()
  │          missing devices / already-unpaired / errors are silent no-ops
  │     c) Residual PnP nodes (always after BluetoothRemoveDevice):
  │          PowerShell (hidden, -NoProfile -EncodedCommand):
  │            Get-PnpDevice
  │            filter InstanceId matching ^(BTHENUM|BTHLE|BTHLEDevice)\ and containing AABBCCDDEEFF
  │          For every node: pnputil /remove-device "<InstanceId>"     (CREATE_NO_WINDOW, no shell)
  │
  ├─ 2. Card → "Buscando mando en pairing..." (cyan, pulsing) — up to 14 s
  │     Classic AEP watcher (parallel with BLE):
  │       aqs = System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"
  │       props = ["System.Devices.Aep.DeviceAddress", "System.Devices.Aep.IsConnected"]
  │       DeviceInformation.create_watcher(aqs, props, ASSOCIATION_ENDPOINT)
  │       added/updated → real MAC from DeviceAddress property or AEP id; name substring match
  │       ("Pro Controller" for Switch/hybrid, saved original_name/alias, case-insensitive)
  │     If no match after 6 s → Win32 fallback (worker thread):
  │       BluetoothFindFirstDevice(fIssueInquiry=True, cTimeoutMultiplier=4, ~5.1 s)
  │       fReturnAuthenticated=True, fReturnRemembered=True, fReturnUnknown=True, hRadio=NULL
  │       matching device → AEP id → DeviceInformation.create_from_id_async → pairing.custom
  │     BLE (parallel):
  │       BleakScanner(detection_callback=..., scanning_mode="active")
  │
  ├─ 3. Card → "Emparejando..." (cyan, pulsing) as soon as the first match arrives
  │     Logs the matched name, the REAL MAC found and the match kind (MAC or name).
  │     Classic match → live watcher DeviceInformation.pairing.custom
  │                     (or resolved AEP DeviceInformation for the Win32 inquiry fallback)
  │     BLE match     → BluetoothLEDevice.from_bluetooth_address_async(live_mac)
  │                     → device_information.pairing.custom
  │     Custom Pairing (no PIN):
  │       def on_pairing_requested(sender, args): args.accept()
  │       token = custom.add_pairing_requested(on_pairing_requested)
  │       try:    result = await custom.pair_async(DevicePairingKinds.CONFIRM_ONLY)   (timeout 26 s)
  │       finally: custom.remove_pairing_requested(token)
  │     The exact result.status.name (PAIRED / ALREADY_PAIRED / FAILED / ACCESS_DENIED / …)
  │     is written to the activity log and status bar.
  │
  ├─ 4a. Success → "Conectado" (green), timestamp saved to controllers.json
  │      "BluetoothRemoveDevice (Win32) eliminó el registro de emparejamiento (código 0).
  │       Emparejamiento nativo eliminado en Windows (Classic HID) ... «WindSeeker II» encontrado por
  │       nombre «WindSeeker II» vía Classic HID y conectado. Emparejamiento completado.
  │       Custom pairing (CONFIRM_ONLY) status: PAIRED."
  │
  └─ 4b. Failure → "Error" (red) + tooltip/detail: every detail line is logged in the status bar,
         including the exact Custom Pairing status, e.g.:
         "No se pudo reconectar «WindSeeker II» por Classic HID."
         "Classic HID: Windows no completó el emparejamiento. (Custom pairing (CONFIRM_ONLY) status: FAILED)"
```

Key details:

- **No ghost resurrection**: `BluetoothRemoveDevice` deletes the pairing at the root in the Bluetooth registry cache
  before any secondary cleanup, so Windows' Bluetooth service cannot rebuild the node behind our back. WinRT
  `unpair_async()` and `pnputil` then clear transport and PnP leftovers.
- If cleanup finds nodes but the process is **not elevated**, pnputil is never invoked; the card turns red and explains
  how to elevate. The Win32 return code is still included in the error detail/log.
- For `auto`, Classic and BLE run together in the first search window. If a match was found but pairing failed, the
  other radio gets its own live-search window.
- Only exact MAC matches on `BTHENUM`/`BTHLE`/`BTHLEDevice` nodes (or explicitly supplied instance IDs that pass the
  same prefix + MAC guard) are ever touched — other devices, USB nodes and unrelated PnP entries are ignored.
- The **Reconectar todos** button runs the same flow sequentially, one controller at a time, through the same
  process-wide operation lock, so two pairings never fight over the Bluetooth radio.

## Architecture

```mermaid
flowchart LR
    UI["PyQt6 UI<br/>MainWindow · ControllerCard · RegisterDialog"] -->|"QThread + asyncio bridge<br/>signals: progress · succeeded · failed"| M["BluetoothManager"]
    M -->|"ctypes bthprops.cpl + asyncio.to_thread"| P["pnp_cleaner<br/>Win32 BluetoothRemoveDevice · unpair_async · pnputil"]
    M -->|"AEP DeviceWatcher + Win32 inquiry fallback"| C["winsdk<br/>pairing.custom · CONFIRM_ONLY"]
    M -->|"BleakScanner + WinRT BLE"| B["bleak + winsdk<br/>live MAC → pairing.custom"]
    M --> S["ControllerStore<br/>atomic JSON"]
    UI --> S
    S --> J[("config/controllers.json<br/>git-ignored")]
```

```text
super-connect/
├── assets/
│   ├── icon.ico / icon.png        # generated: dark tile, neon gamepad + lightning bolt
│   └── icons/                     # platform SVG badges
│       ├── switch_pro.svg  dualshock4.svg  dualsense.svg
│       ├── ps4_clone.svg   hybrid.svg      xbox.svg  generic.svg
├── config/
│   └── controllers.example.json   # 5 fictional profiles (Switch, DS4, DualSense, clone, hybrid)
├── docs/
│   ├── screenshot.png
│   ├── register-paired.png
│   └── register-scan.png
├── scripts/
│   ├── generate_icons.py          # Pillow icon + QSS arrow generator
│   ├── make_screenshots.py        # portfolio screenshots with fictional devices only
│   ├── build.ps1                  # venv → deps → icon → tests → PyInstaller → shortcut
│   └── create_shortcut.ps1        # Desktop\Super Connect.lnk + RunAsAdmin flag
├── src/
│   ├── main.py                    # entrypoint, UAC/admin header state, theme, --self-test
│   ├── core/
│   │   ├── models.py              # DeviceType, ConnectionProtocol, ConnectionState, ControllerProfile…
│   │   ├── storage.py             # atomic ControllerStore + corrupt-file quarantine
│   │   ├── device_profiles.py     # VID/PID parsing, classification rules, UI metadata
│   │   ├── pnp_cleaner.py         # Win32 BluetoothRemoveDevice (bthprops.cpl) → unpair_async → PowerShell + pnputil
│   │   ├── bluetooth_manager.py   # AEP Classic + Win32 inquiry + BLE + custom pairing + Win32 ACL disconnect (power-off)
│   │   ├── elevation.py           # IsUserAnAdmin + ShellExecuteW("runas")
│   │   └── paths.py               # dev / frozen / SUPER_CONNECT_HOME locations
│   └── ui/
│       ├── main_window.py         # header, responsive grid, batch queue, collapsible log
│       ├── register_dialog.py     # paired list, pairing scan tab, configuration form
│       ├── dialogs.py             # modern ConfirmDialog + AliasDialog
│       ├── widgets.py             # custom-painted backdrop, status pill, step track, radar…
│       ├── icons.py               # QPainter icon set + DPI-aware SVG loader
│       ├── workers.py             # AsyncWorker, ReconnectWorker, ScanWorker (QThread)
│       ├── components/
│       │   ├── controller_card.py # RECONNECT card with live status and step tracker
│       │   └── device_row.py      # selectable device row for registration
│       └── styles/
│           ├── dark_theme.qss     # complete dark gaming/Fluent theme
│           └── chevron_down.png   # generated arrow for QComboBox
├── tests/                         # 185 pytest tests (Win32/PnP, AEP live pairing, ACL power-off + verification)
├── requirements.txt
├── requirements-dev.txt
├── super_connect.spec             # PyInstaller: --onefile --noconsole --uac-admin + assets
└── README.md
```

### Threading model

The Qt event loop never performs Bluetooth, PowerShell or filesystem work:

- `AsyncWorker(QThread)` creates a private `asyncio` event loop, runs one coroutine and emits exactly one of
  `succeeded`, `failed` or `cancelled`. `cancel()` is thread-safe and schedules `Task.cancel()` on that loop.
- `ReconnectWorker` wraps `BluetoothManager.reconnect()` and re-emits each `ConnectionStatus` snapshot through a Qt
  signal; the UI updates the card on the main thread only.
- `ScanWorker` streams `DiscoveredDevice` objects as they are found; `RegisterDialog` deduplicates by MAC and promotes
  dual-transport devices to hybrids in real time.
- Blocking PowerShell/pnputil calls run through `asyncio.to_thread(...)` inside the worker loop, after the native
  `unpair_async()` stage completes; PowerShell itself is
  launched with `CREATE_NO_WINDOW`, `STARTF_USESHOWWINDOW`/`SW_HIDE` and `-EncodedCommand`, so no console flashes.
- Closing the app or the registration dialog cancels running workers and waits for them; unhandled UI exceptions are
  shown in a styled dialog and written to `%TEMP%\superconnect-error.log`.

### Saved profile format

```json
{
  "id": "11111111111111111111111111111105",
  "alias": "Temu Pro",
  "mac": "02:00:00:00:00:05",
  "device_type": "hybrid",
  "protocol": "auto",
  "original_name": "Gamepad Pro",
  "vendor_id": "2E5A",
  "product_id": "0001",
  "notes": "",
  "created_at": "2026-01-01T10:20:00Z",
  "last_connected_at": null
}
```

`device_type` is one of `switch_pro`, `dualshock4`, `dualsense`, `ps4_clone`, `hybrid`, `xbox`, `generic`.
`protocol` is always written explicitly as `classic`, `ble` or `auto`.

## Installation

### Requirements

- Windows 10 (2004+) or Windows 11, x64.
- A working Bluetooth Classic and/or Bluetooth LE adapter.
- **Python 3.11 or 3.12** (3.12 recommended). `winsdk 1.0.0b10` publishes wheels up to CPython 3.12; Python 3.13+
  cannot install it.
- Administrator rights are needed for the cache-cleanup step (`pnputil /remove-device`); the packaged app requests them
  automatically through its UAC manifest.

### Run from source

```powershell
git clone https://github.com/angelrosariobv-cpu/super-connect.git
cd super-connect

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# optional: regenerate icons and QSS arrow
.\.venv\Scripts\python.exe scripts\generate_icons.py

# launch
.\.venv\Scripts\python.exe -m src.main
```

Without elevation the header shows **ELEVACIÓN REQUERIDA**; click it to relaunch through UAC. Read-only actions
(registering, scanning, listing paired devices) work without admin rights.

## Build & package

The one-command build creates/reuses `.venv`, installs dependencies, regenerates icons, runs the tests, builds the
single-file executable and creates the desktop shortcut:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

Or build step by step:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean super_connect.spec
```

`super_connect.spec` is equivalent to the following PyInstaller flags, plus hooks for `winsdk`/`winrt`/`bleak` and
data files (`assets/`, `ui/styles/`):

```text
--noconsole --onefile --icon=assets/icon.ico --name=SuperConnect --uac-admin
```

Outputs:

| Artefact | Location |
|---|---|
| Portable executable | `dist\SuperConnect.exe` (~47 MB, no console, UAC manifest requests admin) |
| Desktop shortcut | `%USERPROFILE%\Desktop\Super Connect.lnk` |

Create the shortcut manually at any time:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\create_shortcut.ps1
```

The shortcut points to the absolute path of `dist\SuperConnect.exe`, uses the repository root as its
**WorkingDirectory** (so `config\controllers.json` is resolved there), uses `assets\icon.ico`, and has the
**Run as administrator** bit set in the `.lnk` header (`LinkFlags` byte `0x15`, bit `0x20`).

### Frozen-executable self-test

The packaged app has a headless, non-destructive smoke test that verifies bundled assets, the stylesheet, WinRT
projections, the Bleak WinRT backend, PowerShell PnP listing and the asyncio manager wiring without pairing anything:

```powershell
.\dist\SuperConnect.exe --self-test "$env:TEMP\super_connect_self_test.json"
Get-Content "$env:TEMP\super_connect_self_test.json"
```

It writes only counts and status flags — never MAC addresses. (Because the release manifest requests admin, the UAC
prompt appears before the self-test runs.)

## Usage

1. **Register a controller** — click **＋ Registrar mando**.
   - *Ya emparejados en Windows* lists devices found by `Get-PnpDevice -Class Bluetooth` (already-known controllers
     can be re-registered after deletion).
   - *Escanear en modo pairing* starts a 12-second active BLE scan and Classic inquiry in parallel. Put the controller
     in pairing mode (usually hold Sync/Share + PS or the top Sync button until the light flashes quickly).
2. Pick a device, edit its **Alias**, confirm **Categoría e icono** and **Protocolo de reconexión**, then
   **Guardar mando**. The profile is stored in `config/controllers.json`.
3. Put the controller in pairing mode and press **⚡ RECONECTAR** on its card.
4. To finish playing without touching the PS/Home button (which Steam may intercept), press **⏻ Apagar** on the card.
   The link is cut, the controller sleeps/powers off, and its pairing stays saved. **⏻ Apagar todos** does the same for
   the whole list sequentially.
5. Use the broom button to **only clean the cache**, the pencil to rename, and **✕** to remove the card from the list
   (this never touches Windows pairing data).
6. **⚡ Reconectar todos** processes the whole list sequentially. Buttons on other cards are locked while the batch runs.
7. Click **Registro** in the status bar to expand the timestamped activity log.

## Privacy & safety

- **`config/controllers.json` is git-ignored.** It contains real Bluetooth addresses and aliases and must never be
  committed. `config/controllers.example.json` uses fictional locally administered addresses (`02:00:00:00:00:0x`).
- No telemetry, network calls or accounts. The app only talks to local Windows APIs, PowerShell/pnputil and the local
  Bluetooth radio.
- **Scoped deletion**: pnputil only receives instance IDs whose prefix is `BTHENUM`, `BTHLE` or `BTHLEDevice` and whose
  compact form contains the controller's exact 12-hex-digit MAC. The filter is applied twice (PowerShell and Python).
- **No shell injection**: no `shell=True`; PowerShell receives a Base64 UTF-16LE `-EncodedCommand` with a validated
  MAC, and pnputil receives an argument list.
- **Hidden helpers**: PowerShell and pnputil run with `CREATE_NO_WINDOW` and a hidden `STARTUPINFO`; no console window
  flashes.
- **Atomic storage**: saves write a temporary file, `fsync` it and `os.replace()` it. Corrupt files are moved to
  `controllers.corrupt-<timestamp>.json` so the app can start with an empty list instead of crashing.
- **Worker isolation**: cancellation is cooperative, closing with an operation in progress asks for confirmation, and
  callbacks from worker threads never touch widgets directly.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The suite covers:

- MAC/alias normalisation, strict `ControllerProfile` serialisation and all three explicit protocol values;
- atomic `ControllerStore` behaviours, duplicate rejection, corrupt-file quarantine and the five example profiles;
- classification rules for Switch Pro, DualSense, DualShock 4, PS4 clones, hybrids, Xbox and generic devices;
- `Get-PnpDevice` JSON parsing (service-node filtering, VID/PID hints, dual-transport promotion);
- PnP node filtering, optional instance-ID inputs, PowerShell encoding, `pnputil` return codes, non-admin refusal and
  dry runs;
- Win32 root removal: `BLUETOOTH_ADDRESS.ullLong` encoding, `bthprops.cpl` loading, return codes `0`/`1168`/other,
  exact-code logging, and strict `BluetoothRemoveDevice → unpair → pnputil` ordering;
- native WinRT unpair: Classic + BLE `unpair_async()` calls, silent handling of missing devices, already-paired checks,
  exceptions, failed/already-unpaired statuses;
- active Classic AEP search with fake AEP `DeviceInformation` watchers (`aqs`, requested properties, updated handler):
  real MAC from `System.Devices.Aep.DeviceAddress` or AEP id fallback, substring/name matching including
  `Pro Controller` for Switch/hybrid profiles and saved-name containment, conflicting-brand rejection;
- Win32 inquiry fallback: `BluetoothFindFirstDevice` structures/sizes, `fIssueInquiry=True`,
  `cTimeoutMultiplier=4` (clamped 1..48), flags, handle close, `ullLong → MAC` conversion, 6 s delay honouring,
  AEP-id resolution via `create_from_id_async`, rotated-MAC pairing, and graceful handling of missing APIs;
- BLE pairing search with fake `BleakScanner`: MAC/name matching, parallel Classic + BLE, open retries/timeouts,
  defensive re-unpair, and pairing-result failure mapping;
- Custom Pairing (`CONFIRM_ONLY`): `pairing_requested` handler registration, `args.accept()` invocation, handler
  removal in `finally` on success/failure/timeout/exception, missing `custom` rejection, and exact `status.name` logging
  (`PAIRED`, `ALREADY_PAIRED`, `FAILED`, `ACCESS_DENIED`, `REJECTED_BY_HANDLER`, `TIMEOUT`);
- the full reconnect state machine (Classic success, Auto fallback to the other radio, both-fail, not-found with no
  retry, clean-only) including clear found-by-name/MAC and paired-by-Classic/BLE messages;
- Win32 ACL power-off: `IOCTL_BTH_DISCONNECT_DEVICE` (`0x41000C`) with the 8-byte `ullLong` MAC buffer, radio
  enumeration across multiple radios, handle/find-handle closing, `1167`/`1168` already-disconnected no-op, human
  messages for invalid handle/access denied/unknown errors/no radio/loader failure, off-thread manager execution
  (`Desconectando...` → `Apagado / Desconectado`, pairing retained), and post-IOCTL verification with two link-state
  checks, DualSense-style reconnect retries, confirmed failure after exhausting attempts, and no retry on hard failures.

The UI flows (single reconnect, clean-only, sequential reconnect batch, single/lote power-off, registration from paired
devices, live scan merging and saving) were additionally exercised with a scripted offscreen Qt smoke run.

## Technical note: why Windows loses controller sync

Windows treats a Bluetooth controller as a small computer peripheral with several layers of state:

1. **Bluetooth pairing database / link keys** — the Bluetooth stack stores a long-term key (and, for BLE, bonding
   information) for each paired device. Controllers such as DualShock 4, DualSense and Switch Pro keep only a limited
   set of host keys; pairing with a console or another PC can overwrite the key the controller associates with your PC.
2. **PnP device nodes** — after pairing, Windows creates device instances under `BTHENUM` (Classic HID, A2DP, AVRCP,
   SDP services) and `BTHLE` (GATT/BLE). These nodes cache the device's address, services, VID/PID, friendly name and
   driver bindings.
3. **Settings / association cache** — the “Bluetooth & devices” page and the Devices registry keys remember that the
   controller was paired.

When the controller's key changes, layers 2 and 3 still advertise a valid pairing, so Windows never starts a fresh
pairing handshake. The controller rejects the stale link key (authentication failure/timeout), Windows reports a vague
connection error, and choosing **Add device** again does not help because Windows already considers the device paired.
Even removing the device in Settings sometimes leaves non-present (“ghost”) PnP nodes behind, which can make the next
pairing reuse the broken state.

Super Connect targets those layers in the correct order:

1. **Win32 `BluetoothRemoveDevice`** (`bthprops.cpl`) is the root removal: Windows deletes the device's remembered
   authentication and cached service information from the Bluetooth registry cache (the actual link key entry).
   Without this call, `unpair_async()` + `pnputil` left the key behind and the device could come back while
   *Settings → Bluetooth* stayed open. Return code `0` means removed; `1168` (`ERROR_NOT_FOUND`) means it was already
   absent; any other code is logged exactly and the secondary cleanup still runs.
2. **WinRT `unpair_async()`** then clears any remaining Classic/BLE transport association state.
3. **`pnputil /remove-device`** removes whatever residual `BTHENUM`/`BTHLE` PnP nodes are left.
4. **Active search + Custom Pairing** finds the controller with a Classic AEP watcher on
   `System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"`
   (`DeviceInformationKind.ASSOCIATION_ENDPOINT`), the same query Windows Settings uses. The previous pairing-state
   selector watcher did not force a real BR/EDR inquiry, so a brand-new pairing-mode controller (for example a
   `Pro Controller` whose MAC was not cached) was never reported even though *Add a device* saw it. If the AEP watcher
   has no match after 6 s, a real Win32 `BluetoothFindFirstDevice(fIssueInquiry=True, cTimeoutMultiplier=4)` inquiry
   runs for about 5.1 s. Matching accepts the saved MAC (any separators), the saved original name/alias as a
   case-insensitive substring, or `Pro Controller` for Switch/hybrid profiles; conflicting brands are ignored. Once
   matched, the real MAC and name are logged and the live `DeviceInformation` is paired with Custom Pairing
   (`pairing_requested → args.accept()`, `pairing.custom.pair_async(DevicePairingKinds.CONFIRM_ONLY)`, handler removed in
   `finally`). The exact `result.status.name` is logged so failures such as `FAILED` or `ACCESS_DENIED` are visible
   instead of silent.

5. **Clean power-off without unpairing (verified, with retry for DualSense)** — **⏻ Apagar** opens each local radio
   with `BluetoothFindFirstRadio` and calls
   `kernel32.DeviceIoControl(radio, IOCTL_BTH_DISCONNECT_DEVICE=0x41000C, &BLUETOOTH_ADDRESS.ullLong, 8, …)`, then
   closes the radio handles and the radio-find handle. Dropping the ACL link makes PS4, PS5 and Switch Pro pads enter
   suspend/power-off on their own, avoids the PS-button path intercepted by Steam/Big Picture, and keeps the stored
   pairing/link key intact so **⚡ RECONECTAR** can wake them later. Some DualSense units briefly auto-reconnect after the
   first IOCTL; Super Connect therefore checks the real link state with WinRT `BluetoothDevice.connection_status`
   (two checks, 0.35 s apart), retries up to 3 times if the link is still active, and only reports
   `Apagado / Desconectado` after the link is confirmed down. If it stays up, the card shows a red error with guidance
   (close Steam/DS4Windows or toggle Bluetooth) instead of a false success. Already-disconnected controllers
   (`1167`/`1168`) are treated as a successful no-op.

Caveats, honestly stated:

- Some adapters/drivers and newer Windows builds keep parts of the pairing state in the registry or in controller-side
  firmware. If a controller still refuses to pair after cleanup, remove it once from Settings, toggle Bluetooth off/on,
  or (for BLE devices with broken bonds) remove it from both the PC and the controller's own pairing list.
- Only one host can normally hold the active connection. Make sure the controller is disconnected from the console (or
  that the console is off) before pairing it with the PC.
- The live search waits up to 14 seconds; the AEP watcher starts immediately and the Win32 inquiry fallback runs after
  6 s (~5.1 s active inquiry), so both complete inside the window. Controllers only answer while in pairing mode. If
  the controller's broadcast name changed and its MAC rotated, matching by the saved name or `Pro Controller` still
  applies; update the alias/re-register if the broadcast name is unrelated.
- The PnP cleanup relies on administrator rights because `pnputil /remove-device` requires an elevated token. Win32
  `BluetoothRemoveDevice` and `unpair_async()` run first; both are harmless when nothing is paired.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Amber **ELEVACIÓN REQUERIDA** and reconnect fails mentioning *administrador* | Click the pill to relaunch elevated, or launch the shortcut / exe and accept UAC. |
| “No se detectó «…» en modo pairing por Classic HID / BLE en 14 s” | Hold the controller's Sync/pairing buttons until the LED flashes quickly, keep it close, and make sure it is not connected to a console or another PC. If its broadcast name differs from the saved name and its MAC rotates, delete and re-register it while in pairing mode. |
| “Se detectó el mando por … vía BLE, pero Windows no pudo abrirlo” | The controller stopped advertising between the scan and pairing. Keep it in pairing mode and press **RECONECTAR** again. |
| The controller is visible in Windows Settings but reconnect says it was not found | Make sure it is in pairing mode (Windows Settings may show cached devices that are not currently pairable). The live search matches by MAC or by the saved original name/alias (`WindSeeker II`, `Gamepad`, …) for up to 14 s. |
| `Custom pairing (CONFIRM_ONLY) status: FAILED / ACCESS_DENIED / AUTHENTICATION_TIMEOUT` | The exact `result.status.name` is written to the activity log and status bar. `ACCESS_DENIED` → run elevated; `AUTHENTICATION_TIMEOUT` / `FAILED` → put the controller back in pairing mode and retry. |
| `BluetoothRemoveDevice (Win32) devolvió el código …` | `0` = removed, `1168` = already absent; any other Win32 error is logged and the app continues with `unpair_async` + `pnputil`. A code other than `0`/`1168` usually means access denied (run elevated) or a Bluetooth stack/driver error. |
| **⏻ Apagar** shows `El mando ya estaba desconectado o fuera de alcance.` | The link was already down; the card is marked **Apagado / Desconectado** and the pairing is still saved. Press **⚡ RECONECTAR** when you want to wake the controller. |
| **⏻ Apagar** shows invalid handle / access denied | Restart Bluetooth or the adapter and retry, or run Super Connect elevated if Windows denied access to the radio. |
| `«DualSense…» sigue conectado tras N intento(s) de desconexión` | The IOCTL succeeded but Windows/WinRT still sees the link active (the controller reconnected itself, or Steam/DS4Windows/another tool reopened it). The app already retried 3× with two link-state checks. Close Steam/DS4Windows or toggle Bluetooth off/on and retry. |
| Scan shows watches/headphones as **Genérico** | The scanner lists every named Bluetooth device in range; only save the ones you want. Use the category selector to label unusual controllers. |
| Config error on startup | A backup `config/controllers.corrupt-<timestamp>.json` is created automatically; inspect it and re-register if needed. |
| Unexpected error dialog | Technical details are in `%TEMP%\superconnect-error.log`. |

## Roadmap

- Optional live connection polling to refresh card states in the background.
- Per-controller notes and last-connected timestamps surfaced in the card.
- English UI localisation alongside Spanish.
- Code-signed release binaries and an MSIX/WiX installer.
- Export/import of profiles without MAC addresses (template sharing).

## License

[MIT](LICENSE) © 2026 Super Connect contributors.

Built by [angelrosariobv-cpu](https://github.com/angelrosariobv-cpu).

---

## Resumen en español

**Super Connect** es una aplicación de escritorio para Windows 10/11 que resuelve un problema muy concreto: cuando
Windows corrompe la caché de emparejamiento de mandos Bluetooth (especialmente al alternar entre PC y consolas), el
mando aparece como emparejado pero no conecta y hay que borrarlo y volver a emparejarlo manualmente.

La app guarda cada mando una sola vez con su alias, MAC, categoría (Switch Pro, DualShock 4, DualSense, clon PS4,
híbrido Temu/Xbox-Switch/WindSeeker, Xbox o genérico) y protocolo explícito (`classic`, `ble` o `auto`). Al pulsar
**⚡ RECONECTAR**, primero borra el emparejamiento de raíz con Win32 `BluetoothRemoveDevice` (`bthprops.cpl`; código `0`
= eliminado, `1168` = ya no existía) para que el dispositivo fantasma no «resucite»; después ejecuta `unpair_async()` de
WinRT y limpia los nodos PnP residuales `BTHENUM`/`BTHLE` con PowerShell + `pnputil /remove-device`. A continuación
inicia una búsqueda activa de hasta 14 segundos: un watcher **AEP de Bluetooth Classic (BR/EDR)** con
`System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"` y `DeviceInformationKind.ASSOCIATION_ENDPOINT`
(el mismo que usa Configuración de Windows), más `BleakScanner` activo en paralelo. Si el AEP no encuentra nada en 6 s,
ejecuta un *inquiry* Classic real de Win32 con `BluetoothFindFirstDevice(fIssueInquiry=True, cTimeoutMultiplier=4)`
(~5,1 s). Coincide por MAC (con o sin separadores), por nombre guardado (original o alias, como subcadena sin distinguir
mayúsculas) o por `Pro Controller` para perfiles Switch/híbridos, evitando marcas en conflicto. Al encontrar el mando
registra su nombre, la MAC real encontrada y si coincidió por MAC o nombre, y empareja con **Custom Pairing**
(`CONFIRM_ONLY` + `args.accept()`) sobre `pairing.custom`, registrando el `result.status.name` exacto (`PAIRED`,
`ALREADY_PAIRED`, `FAILED`, `ACCESS_DENIED`, …). Muestra estados claros (`Limpiando caché...` → `Buscando mando en
pairing...` → `Emparejando...` → `Conectado`) sin bloquear la interfaz. Al terminar de jugar, **⏻ Apagar** (en cada
tarjeta) o **⏻ Apagar todos** (en la cabecera) corta el enlace ACL activo mediante Win32
`IOCTL_BTH_DISCONNECT_DEVICE` (`0x41000C`) con `BluetoothFindFirstRadio` + `DeviceIoControl`: el mando PS4/PS5/Switch
Pro entra en suspensión o se apaga solo sin pasar por el botón PS (evitando que Steam lo intercepte) y **sin perder el
emparejamiento**. La tarjeta pasa por `Desconectando...` → `Apagado / Desconectado`. En mandos PS5/DualSense que
pueden reconectarse solos tras el primer corte, Super Connect verifica el estado real del enlace con WinRT
(`BluetoothDevice.connection_status`, dos comprobaciones separadas 0,35 s), reintenta el IOCTL hasta 3 veces y solo
muestra `Apagado / Desconectado` cuando el enlace está confirmado caído; si sigue activo, muestra un error claro con
instrucciones en lugar de un falso éxito. **⚡ Reconectar todos** y **⏻ Apagar todos** procesan los mandos uno por uno y
el registro de actividad es colapsable.

- **Stack:** Python 3.12, PyQt6 con QSS oscuro personalizado, `winsdk`, `bleak`, Pillow y PyInstaller.
- **Privacidad:** `config/controllers.json` está excluido en `.gitignore`; `config/controllers.example.json` solo contiene
  MAC ficticias (`02:00:00:00:00:0x`).
- **Compilación:** `powershell -ExecutionPolicy Bypass -File scripts\build.ps1` genera `dist\SuperConnect.exe`
  (`--onefile`, `--noconsole`, `--uac-admin`) y crea el acceso directo `Super Connect.lnk` en el Escritorio con
  `WorkingDirectory` en la raíz del proyecto, icono propio y permiso de administrador.
- **Uso desde código:** `.\.venv\Scripts\python.exe -m src.main`.
- **Pruebas:** `.\.venv\Scripts\python.exe -m pytest` (185 pruebas).
