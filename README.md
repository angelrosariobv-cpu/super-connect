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
2. **Press ⚡ RECONNECT** — the app removes the ghost `BTHENUM`/`BTHLE` nodes that contain that controller's MAC
   and immediately asks Windows to pair it again through WinRT, using Classic HID, BLE, or an automatic
   Classic → BLE fallback.
3. **Watch it happen** — each card shows a live, colour-coded status and a three-step tracker
   (`Limpiar caché → Emparejar → Conectado`). No operation blocks the UI.
4. **Reconnect all** — for local multiplayer sessions, **⚡ Reconectar todos** queues every saved controller and
   reconnects them one at a time, while the collapsible log records exactly what happened.

Other niceties:

- A modern dark “gaming/Fluent” interface built with PyQt6 and custom-painted widgets (no stock Tkinter look).
- Inline alias editing, clickable copy-safe MAC display, and a **Solo limpiar caché** action that removes ghost nodes
  without starting a pairing.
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

Protocol semantics:

- **`classic`** — `BluetoothDevice.from_bluetooth_address_async(mac)` → `pairing.pair_async()`.
- **`ble`** — `BluetoothLEDevice.from_bluetooth_address_async(mac)` → `BleakScanner` wait for an advertisement if needed
  → `pairing.pair_async()`.
- **`auto`** — try Classic HID first; if it fails, wait for a BLE advertisement and try BLE.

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
  │     PowerShell (hidden, -NoProfile -EncodedCommand):
  │       Get-PnpDevice
  │       filter InstanceId matching ^(BTHENUM|BTHLE|BTHLEDevice)\ and containing AABBCCDDEEFF
  │     For every node: pnputil /remove-device "<InstanceId>"   (CREATE_NO_WINDOW, no shell)
  │
  ├─ 2. Card → "Esperando pairing..." (cyan)
  │     "Acerca el mando y ponlo en modo pairing (luz parpadeando)."
  │
  ├─ 3. Card → "Emparejando..." (cyan, pulsing)
  │     classic / auto → BluetoothDevice.from_bluetooth_address_async(mac_int)
  │                        if not paired → pairing.pair_async()  (timeout 26 s)
  │     ble / auto fallback → BluetoothLEDevice.from_bluetooth_address_async(mac_int)
  │                        if None → BleakScanner.find_device_by_address(mac, timeout=7 s)
  │                        → BluetoothLEDevice… → pairing.pair_async()
  │
  ├─ 4a. Success → "Conectado" (green), timestamp saved to controllers.json
  │      "1 nodo(s) BTHENUM/BTHLE eliminado(s) para DualSense. «DualSense» conectado por Classic HID."
  │
  └─ 4b. Failure → "Error" (red) + tooltip/detail:
         e.g. "No se pudo reconectar «Temu Pro» por Classic ni por BLE."
              "Classic HID: El mando no respondió a tiempo…"
              "BLE: No se detectó publicidad BLE del mando…"
```

Key details:

- If cleanup finds nodes but the process is **not elevated**, pnputil is never invoked; the card turns red and explains
  how to elevate. Nothing is deleted without admin rights.
- If the profile is `auto` and Classic reports that Windows still has a stale pairing, BLE is tried next.
- Only exact MAC matches on `BTHENUM`/`BTHLE`/`BTHLEDevice` nodes are ever touched — other devices, USB nodes and
  unrelated PnP entries are ignored (the filter is re-validated in Python as defence in depth).
- The **Reconectar todos** button runs the same flow sequentially, one controller at a time, through the same
  process-wide operation lock, so two pairings never fight over the Bluetooth radio.

## Architecture

```mermaid
flowchart LR
    UI["PyQt6 UI<br/>MainWindow · ControllerCard · RegisterDialog"] -->|"QThread + asyncio bridge<br/>signals: progress · succeeded · failed"| M["BluetoothManager"]
    M -->|"thread + hidden PowerShell"| P["pnp_cleaner<br/>Get-PnpDevice · pnputil"]
    M -->|"WinRT Classic HID"| C["winsdk<br/>BluetoothDevice"]
    M -->|"BLE advertising + WinRT pairing"| B["bleak + winsdk<br/>BluetoothLEDevice"]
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
│   │   ├── pnp_cleaner.py         # PowerShell + pnputil node discovery/removal
│   │   ├── bluetooth_manager.py   # listing, Classic/BLE scanning, pairing, reconnect orchestration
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
├── tests/                         # 124 pytest tests (models, storage, classification, PnP, pairing)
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
- Blocking PowerShell/pnputil calls run through `asyncio.to_thread(...)` inside the worker loop; PowerShell itself is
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
- PnP node filtering, PowerShell encoding, `pnputil` return codes, non-admin refusal and dry runs;
- Classic/BLE pairing stages with fake WinRT/Bleak objects (already paired, stale pairing, timeout, failure mapping,
  scan fallback) and the full reconnect state machine (Classic success, Auto fallback, both-fail, clean-only).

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

Super Connect targets that stale middle layer: `pnputil /remove-device` removes the `BTHENUM`/`BTHLE` device instances
for the exact controller address, which tears down the cached association and forces Windows to perform a clean
pairing when `DeviceInformation.pairing.pair_async()` is called. A fresh link key is negotiated and the controller
connects again.

Caveats, honestly stated:

- Some adapters/drivers and newer Windows builds keep parts of the pairing state in the registry or in controller-side
  firmware. If a controller still refuses to pair after cleanup, remove it once from Settings, toggle Bluetooth off/on,
  or (for BLE devices with broken bonds) remove it from both the PC and the controller's own pairing list.
- Only one host can normally hold the active connection. Make sure the controller is disconnected from the console (or
  that the console is off) before pairing it with the PC.
- Classic inquiry and BLE scanning can take several seconds; controllers only respond while in pairing mode.
- The cleanup relies on administrator rights because `pnputil /remove-device` requires an elevated token.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Amber **ELEVACIÓN REQUERIDA** and reconnect fails mentioning *administrador* | Click the pill to relaunch elevated, or launch the shortcut / exe and accept UAC. |
| “No se encontró el mando por Bluetooth Classic” | Is the controller in pairing mode and close to the PC? Try the category's `Auto` protocol or **Solo limpiar caché** first. |
| “Windows aún conserva el emparejamiento… pero no está conectado” | Use **Solo limpiar caché**, then **RECONECTAR** again; if it persists, remove the device once in Windows Settings. |
| “No se detectó publicidad BLE del mando” | Hold the controller's pairing buttons until the LED flashes quickly; move it closer; make sure it is not connected to another host. |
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
**⚡ RECONECTAR**, limpia los nodos PnP fantasma `BTHENUM`/`BTHLE` de esa MAC con PowerShell + `pnputil /remove-device`
y solicita el re-emparejamiento automático mediante `winsdk` (Classic HID) y `bleak` (BLE), mostrando el estado en vivo
sin bloquear la interfaz. **⚡ Reconectar todos** encola los mandos uno por uno y el registro de actividad es
colapsable.

- **Stack:** Python 3.12, PyQt6 con QSS oscuro personalizado, `winsdk`, `bleak`, Pillow y PyInstaller.
- **Privacidad:** `config/controllers.json` está excluido en `.gitignore`; `config/controllers.example.json` solo contiene
  MAC ficticias (`02:00:00:00:00:0x`).
- **Compilación:** `powershell -ExecutionPolicy Bypass -File scripts\build.ps1` genera `dist\SuperConnect.exe`
  (`--onefile`, `--noconsole`, `--uac-admin`) y crea el acceso directo `Super Connect.lnk` en el Escritorio con
  `WorkingDirectory` en la raíz del proyecto, icono propio y permiso de administrador.
- **Uso desde código:** `.\.venv\Scripts\python.exe -m src.main`.
- **Pruebas:** `.\.venv\Scripts\python.exe -m pytest` (124 pruebas).
