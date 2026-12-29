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
2. **Press ⚡ RECONNECT** — the app first removes the pairing's link key from Windows with a native WinRT
   `pairing.unpair_async()` (Classic and/or BLE), then deletes any residual `BTHENUM`/`BTHLE` ghost nodes and runs a
   live 14-second search (Classic `DeviceWatcher` + active `BleakScanner`) that matches the saved MAC **or** the
   controller name. As soon as the controller is seen, it pairs through that live `DeviceInformation.pairing.pair_async()`.
3. **Watch it happen** — each card shows a live, colour-coded status (`Limpiando caché...` →
   `Buscando mando en pairing...` → `Emparejando...` → `Conectado`) and a three-step tracker
   (`Limpiar caché → Emparejar → Conectado`). No operation blocks the UI.
4. **Reconnect all** — for local multiplayer sessions, **⚡ Reconectar todos** queues every saved controller and
   reconnects them one at a time, while the collapsible log records exactly what happened.

Other niceties:

- A modern dark “gaming/Fluent” interface built with PyQt6 and custom-painted widgets (no stock Tkinter look).
- Inline alias editing, clickable copy-safe MAC display, and a **Solo limpiar caché** action that unpairs natively and
  removes ghost nodes without starting a pairing.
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
| **Hybrid (Temu / Xbox-Switch / BLE)** | `Gamepad Pro`, `Temu Pro`, `8BitDo …`, `GameSir …`, `Flydigi …`, `Xbox-Switch …`, dual-transport `Gamepad` | Hybrid brand markers, or the same MAC seen over both Classic and BLE | `auto` (Classic → BLE) | Amber → pink gamepad with lightning bolt |
| **Xbox Wireless** | `Xbox Wireless Controller`, `Xbox One Controller` | `Xbox` name markers | `auto` | Green gamepad |
| **Generic** | headphones, keyboards, unknown Bluetooth devices | Fallback when no controller rule matches | `ble` / `classic` when observed, otherwise `auto` | Slate gamepad |

Protocol semantics (reconnect):

- **`classic`** — live search with `DeviceInformation.create_watcher(...)` using both
  `BluetoothDevice.get_device_selector_from_pairing_state(False)` (unpaired devices in pairing mode) and
  `BluetoothDevice.get_device_selector()` (paired cache); the first MAC/name match pairs through its
  `DeviceInformation.pairing.pair_async()`.
- **`ble`** — active `BleakScanner` search matched by MAC or name; the live BLE address is opened with
  `BluetoothLEDevice.from_bluetooth_address_async(...)` and paired through `device_information.pairing.pair_async()`.
- **`auto`** — Classic watchers and the BLE scanner run **in parallel** during the same 14-second window. If the first
  match is found but `pair_async()` fails, the other radio is searched again as a fallback.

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
  │     a) Native WinRT unpair (before touching PnP):
  │          BluetoothDevice.from_bluetooth_address_async(mac_int)      → Classic device_information
  │          BluetoothLEDevice.from_bluetooth_address_async(mac_int)    → BLE device_information
  │          if pairing.is_paired: await pairing.unpair_async()         (link key removed from the service cache)
  │          missing devices / already-unpaired / errors are silent no-ops
  │     b) Residual PnP nodes:
  │          PowerShell (hidden, -NoProfile -EncodedCommand):
  │            Get-PnpDevice
  │            filter InstanceId matching ^(BTHENUM|BTHLE|BTHLEDevice)\ and containing AABBCCDDEEFF
  │          For every node: pnputil /remove-device "<InstanceId>"     (CREATE_NO_WINDOW, no shell)
  │
  ├─ 2. Card → "Buscando mando en pairing..." (cyan, pulsing) — up to 14 s
  │     Classic (parallel):
  │       DeviceInformation.create_watcher(unpaired selector, ASSOCIATION_ENDPOINT)
  │       DeviceInformation.create_watcher(paired selector,   ASSOCIATION_ENDPOINT)
  │     BLE (parallel):
  │       BleakScanner(detection_callback=..., scanning_mode="active")
  │     Match = saved MAC (any separators) OR name (original_name / alias, case & punctuation insensitive)
  │
  ├─ 3. Card → "Emparejando..." (cyan, pulsing) as soon as the first match arrives
  │     Classic match → live DeviceInformation.pairing.pair_async()          (timeout 26 s)
  │     BLE match     → BluetoothLEDevice.from_bluetooth_address_async(live_mac)
  │                     → device_information.pairing.pair_async()          (timeout 26 s)
  │     If the live pairing still reports is_paired, unpair_async() is called once more first.
  │
  ├─ 4a. Success → "Conectado" (green), timestamp saved to controllers.json
  │      "Emparejamiento nativo eliminado en Windows (Classic HID) para DualSense. Sin nodos PnP fantasma.
  │       «DualSense» encontrado por nombre «DualSense Wireless Controller» vía Classic HID y conectado."
  │
  └─ 4b. Failure → "Error" (red) + tooltip/detail:
         e.g. "No se pudo reconectar «Temu Pro» por Classic ni por BLE."
              "Classic HID: El emparejamiento Classic HID agotó el tiempo de espera…"
              "BLE: No se detectó «Temu Pro» en modo pairing por BLE en 14 s…"
```

Key details:

- **No ghost resurrection**: the link key is removed before `pnputil`. Windows' Bluetooth service can no longer rebuild
  the node behind our back (which is why removing only the PnP node made the device reappear while Settings stayed open).
- If cleanup finds nodes but the process is **not elevated**, pnputil is never invoked; the card turns red and explains
  how to elevate. Native unpairing itself does not require admin rights.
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
    M -->|"asyncio.to_thread + hidden PowerShell"| P["pnp_cleaner<br/>WinRT unpair_async · Get-PnpDevice · pnputil"]
    M -->|"DeviceWatcher: unpaired + paired selectors"| C["winsdk<br/>DeviceInformation.pairing"]
    M -->|"BleakScanner + WinRT BLE"| B["bleak + winsdk<br/>live MAC → BluetoothLEDevice"]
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
│   │   ├── pnp_cleaner.py         # native WinRT unpair_async first, then PowerShell + pnputil node removal
│   │   ├── bluetooth_manager.py   # listing, live DeviceWatcher/BLE search (MAC or name), pairing, reconnect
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
├── tests/                         # 141 pytest tests (models, storage, classification, PnP, live pairing)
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
4. Use the broom button to **only clean the cache**, the pencil to rename, and **✕** to remove the card from the list
   (this never touches Windows pairing data).
5. **⚡ Reconectar todos** processes the whole list sequentially. Buttons on other cards are locked while the batch runs.
6. Click **Registro** in the status bar to expand the timestamped activity log.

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
- native WinRT unpair: Classic + BLE `unpair_async()` calls, silent handling of missing devices, already-paired checks,
  exceptions, failed/already-unpaired statuses, and strict `unpair → pnputil` ordering;
- live pairing search with fake `DeviceWatcher` (unpaired + paired selectors) and `BleakScanner` objects: MAC matches
  with `:`/`-`/no separators, name matches (original name or alias) when the MAC rotates, parallel Classic + BLE
  search, BLE open retries/timeouts, defensive re-unpair, and pairing-result failure mapping;
- the full reconnect state machine (Classic success, Auto fallback to the other radio, both-fail, not-found with no
  retry, clean-only) including clear found-by-name/MAC and paired-by-Classic/BLE messages.

The UI flows (single reconnect, clean-only, sequential batch, registration from paired devices, live scan merging and
saving) were additionally exercised with a scripted offscreen Qt smoke run.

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

Super Connect targets those two layers in the correct order:

1. **Native WinRT `unpair_async()`** asks the Bluetooth service itself to forget the association and drop the link key.
   Removing only PnP nodes with `pnputil` is not enough on current Windows builds: the service still holds the pairing
   in memory and recreates the device node almost immediately (the “ghost device that comes back to life” while
   *Settings → Bluetooth* stays open).
2. **`pnputil /remove-device`** then removes whatever residual `BTHENUM`/`BTHLE` nodes the service left behind.
3. **Live search + pairing** finds the controller through a fresh Classic `DeviceWatcher` (unpaired inquiry selector and
   paired cache selector) and an active `BleakScanner`, matching the saved MAC **or** the device name. Many hybrid
   controllers rotate or mask their address in pairing mode; the live `DeviceInformation` therefore carries the real
   address Windows is currently seeing, and `pairing.pair_async()` is called on that object instead of a stale cached
   address. A fresh link key is negotiated and the controller connects again.

Caveats, honestly stated:

- Some adapters/drivers and newer Windows builds keep parts of the pairing state in the registry or in controller-side
  firmware. If a controller still refuses to pair after cleanup, remove it once from Settings, toggle Bluetooth off/on,
  or (for BLE devices with broken bonds) remove it from both the PC and the controller's own pairing list.
- Only one host can normally hold the active connection. Make sure the controller is disconnected from the console (or
  that the console is off) before pairing it with the PC.
- The live search waits up to 14 seconds and controllers only answer while in pairing mode. If the controller's
  broadcast name was changed or is completely empty, MAC matching still applies when the stored MAC is current.
- The PnP cleanup relies on administrator rights because `pnputil /remove-device` requires an elevated token; the native
  unpair happens first and is harmless when nothing is paired.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Amber **ELEVACIÓN REQUERIDA** and reconnect fails mentioning *administrador* | Click the pill to relaunch elevated, or launch the shortcut / exe and accept UAC. |
| “No se detectó «…» en modo pairing por Classic HID / BLE en 14 s” | Hold the controller's Sync/pairing buttons until the LED flashes quickly, keep it close, and make sure it is not connected to a console or another PC. If its broadcast name differs from the saved name and its MAC rotates, delete and re-register it while in pairing mode. |
| “Se detectó el mando por … vía BLE, pero Windows no pudo abrirlo” | The controller stopped advertising between the scan and pairing. Keep it in pairing mode and press **RECONECTAR** again. |
| The controller is visible in Windows Settings but reconnect says it was not found | Make sure it is in pairing mode (Windows Settings may show cached devices that are not currently pairable). The live search matches by MAC or by the saved original name/alias for up to 14 s. |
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
híbrido Temu/Xbox-Switch, Xbox o genérico) y protocolo explícito (`classic`, `ble` o `auto`). Al pulsar
**⚡ RECONECTAR**, primero ejecuta un `unpair_async()` nativo de WinRT (Classic y/o BLE) para borrar la clave de enlace
y evitar que el dispositivo fantasma «resucite»; después limpia los nodos PnP residuales `BTHENUM`/`BTHLE` con
PowerShell + `pnputil /remove-device`. A continuación inicia una búsqueda en vivo de hasta 14 segundos con
`DeviceWatcher` de Classic (selector de no emparejados + selector de emparejados) y `BleakScanner` en paralelo,
coincidiendo por MAC (con o sin separadores) **o** por nombre (nombre original o alias) para mandos que rotan su MAC en
modo pairing. En cuanto encuentra el dispositivo, empareja con `pair_async()` sobre su `DeviceInformation` real,
mostrando estados claros (`Limpiando caché...` → `Buscando mando en pairing...` → `Emparejando...` → `Conectado`) sin
bloquear la interfaz. **⚡ Reconectar todos** encola los mandos uno por uno y el registro de actividad es colapsable.

- **Stack:** Python 3.12, PyQt6 con QSS oscuro personalizado, `winsdk`, `bleak`, Pillow y PyInstaller.
- **Privacidad:** `config/controllers.json` está excluido en `.gitignore`; `config/controllers.example.json` solo contiene
  MAC ficticias (`02:00:00:00:00:0x`).
- **Compilación:** `powershell -ExecutionPolicy Bypass -File scripts\build.ps1` genera `dist\SuperConnect.exe`
  (`--onefile`, `--noconsole`, `--uac-admin`) y crea el acceso directo `Super Connect.lnk` en el Escritorio con
  `WorkingDirectory` en la raíz del proyecto, icono propio y permiso de administrador.
- **Uso desde código:** `.\.venv\Scripts\python.exe -m src.main`.
- **Pruebas:** `.\.venv\Scripts\python.exe -m pytest` (141 pruebas).
