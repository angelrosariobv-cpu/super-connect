"""Controller classification rules and visual metadata.

Detection is intentionally heuristic: Windows exposes different levels of
detail depending on whether a device came from PnP, Classic inquiry or a BLE
advertisement. The registration dialog always lets the user confirm the
suggested category and protocol before saving.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from src.core.models import ConnectionProtocol, DeviceType

NINTENDO_VID = "057E"
SONY_VID = "054C"
DUALSENSE_PIDS = frozenset({"0CE6", "0DF2"})
DUALSHOCK4_PIDS = frozenset({"05C4", "09CC", "0CC0"})

_VID_RE = re.compile(r"VID[&_]([0-9A-Fa-f]{4,8})(?![0-9A-Fa-f])")
_PID_RE = re.compile(r"PID[&_]([0-9A-Fa-f]{4})(?![0-9A-Fa-f])")
_SEPARATORS_RE = re.compile(r"[\s_\-/]+")

_HYBRID_NAME_MARKERS = (
    "8bitdo",
    "8 bitdo",
    "gamesir",
    "flydigi",
    "gulikit",
    "mobapad",
    "easysmx",
    "ipega",
    "dareu",
    "betop",
    "machenike",
    "windseeker",
    "gamepad",
    "game pad",
    "mando pro",
    "control pro",
    "temu",
    "aliexpress",
    "ali express",
    "xbox-switch",
    "xbox switch",
    "xinput",
    "x-input",
    "x input",
    "switch pro",
    "pro 2",
    "pro2",
    "hybrid",
    "hibrido",
)

_XBOX_NAME_MARKERS = ("xbox", "x-box")
_DUALSENSE_NAME_MARKERS = ("dualsense", "dual sense", "ps5")
_PS4_NAME_MARKERS = ("dualshock", "dual shock", "ps4")
_GENERIC_GAMEPAD_NAMES = frozenset(
    {
        "gamepad",
        "game pad",
        "wireless gamepad",
        "game controller",
        "wireless game controller",
        "controller",
        "mando",
        "mando bluetooth",
        "mando inalambrico",
        "joystick",
        "bluetooth gamepad",
        "pc gamepad",
        "control",
        "control inalambrico",
    }
)
_GENERIC_ALIAS_NAMES = _GENERIC_GAMEPAD_NAMES | frozenset(
    {"pro controller", "wireless controller"}
)


@dataclass(frozen=True, slots=True)
class DeviceProfileMeta:
    """Presentation and default-transport metadata for a controller family."""

    device_type: DeviceType
    label: str
    short_label: str
    badge: str
    subtitle: str
    icon_file: str
    accent: str
    default_protocol: ConnectionProtocol
    description: str


PROFILE_META: dict[DeviceType, DeviceProfileMeta] = {
    DeviceType.SWITCH_PRO: DeviceProfileMeta(
        device_type=DeviceType.SWITCH_PRO,
        label="Nintendo Switch Pro",
        short_label="Switch Pro",
        badge="SWITCH",
        subtitle="Pro Controller · Classic HID",
        icon_file="switch_pro.svg",
        accent="#FF4D5E",
        default_protocol=ConnectionProtocol.CLASSIC,
        description="Switch Pro Controller, Joy-Con y mandos Switch por Bluetooth Classic.",
    ),
    DeviceType.DUALSHOCK4: DeviceProfileMeta(
        device_type=DeviceType.DUALSHOCK4,
        label="DualShock 4 (PS4)",
        short_label="DualShock 4",
        badge="PS4 · DS4",
        subtitle="Wireless Controller · Classic HID",
        icon_file="dualshock4.svg",
        accent="#2F8CFF",
        default_protocol=ConnectionProtocol.CLASSIC,
        description="DualShock 4 original (VID 054C) por Bluetooth Classic HID.",
    ),
    DeviceType.DUALSENSE: DeviceProfileMeta(
        device_type=DeviceType.DUALSENSE,
        label="DualSense (PS5)",
        short_label="DualSense",
        badge="PS5 · DUALSENSE",
        subtitle="DualSense Wireless Controller · Classic HID",
        icon_file="dualsense.svg",
        accent="#22D3EE",
        default_protocol=ConnectionProtocol.CLASSIC,
        description="DualSense y DualSense Edge por Bluetooth Classic HID.",
    ),
    DeviceType.PS4_CLONE: DeviceProfileMeta(
        device_type=DeviceType.PS4_CLONE,
        label="Clón genérico PS4",
        short_label="Clon PS4",
        badge="PS4 · CLONE",
        subtitle="Wireless Controller · HID genérico",
        icon_file="ps4_clone.svg",
        accent="#7C6CFF",
        default_protocol=ConnectionProtocol.CLASSIC,
        description="Clones de PS4 que se anuncian como «Wireless Controller» con VID de terceros.",
    ),
    DeviceType.HYBRID: DeviceProfileMeta(
        device_type=DeviceType.HYBRID,
        label="Híbrido (Temu / Xbox-Switch)",
        short_label="Híbrido",
        badge="HYBRID · BLE",
        subtitle="Classic + BLE · Auto",
        icon_file="hybrid.svg",
        accent="#FFB020",
        default_protocol=ConnectionProtocol.AUTO,
        description="Mandos híbridos que pueden emparejarse por Classic (XInput/HID) y por BLE.",
    ),
    DeviceType.XBOX: DeviceProfileMeta(
        device_type=DeviceType.XBOX,
        label="Xbox Wireless",
        short_label="Xbox",
        badge="XBOX",
        subtitle="XInput · BLE / Classic",
        icon_file="xbox.svg",
        accent="#2ED573",
        default_protocol=ConnectionProtocol.AUTO,
        description="Mandos Xbox con nombre «Xbox Wireless Controller»; prueba Classic y BLE.",
    ),
    DeviceType.GENERIC: DeviceProfileMeta(
        device_type=DeviceType.GENERIC,
        label="Genérico",
        short_label="Genérico",
        badge="GENERIC",
        subtitle="Bluetooth HID",
        icon_file="generic.svg",
        accent="#94A3B8",
        default_protocol=ConnectionProtocol.AUTO,
        description="Cualquier otro dispositivo Bluetooth: la app usará el protocolo que elijas.",
    ),
}

#: Order used in selectors and sorting: controller families first, generic last.
PROFILE_ORDER: tuple[DeviceType, ...] = (
    DeviceType.SWITCH_PRO,
    DeviceType.DUALSHOCK4,
    DeviceType.DUALSENSE,
    DeviceType.PS4_CLONE,
    DeviceType.HYBRID,
    DeviceType.XBOX,
    DeviceType.GENERIC,
)


def profile_meta(device_type: DeviceType) -> DeviceProfileMeta:
    return PROFILE_META[device_type]


def all_profile_meta() -> list[DeviceProfileMeta]:
    return [PROFILE_META[item] for item in PROFILE_ORDER]


def normalize_hex_id(value: str | int | None, *, length: int = 4) -> str | None:
    """Normalise a USB/Bluetooth VID or PID to ``length`` uppercase hex digits."""

    if value is None:
        return None
    if isinstance(value, int):
        if value < 0:
            return None
        text = f"{value:0{length}X}"[-length:]
        return text
    text = str(value).strip().upper()
    if text.startswith("0X"):
        text = text[2:]
    text = re.sub(r"[^0-9A-F]", "", text)
    if not text:
        return None
    return text[-length:]


def extract_vid_pid(text: str) -> tuple[str | None, str | None]:
    """Extract ``(vendor_id, product_id)`` from PnP instance IDs such as
    ``..._VID&0002054C_PID&09CC\\...``.

    Windows prefixes the vendor ID with a 4-digit source (``0002`` for USB-IF
    assigned IDs), so only the trailing four hex digits are kept.
    """

    if not text:
        return None, None
    vid_match = _VID_RE.search(text)
    pid_match = _PID_RE.search(text)
    vid = normalize_hex_id(vid_match.group(1)) if vid_match else None
    pid = normalize_hex_id(pid_match.group(1)) if pid_match else None
    return vid, pid


def _normalise_protocol_hint(protocol: ConnectionProtocol | str | None) -> ConnectionProtocol | None:
    if protocol is None:
        return None
    if isinstance(protocol, ConnectionProtocol):
        return protocol
    try:
        return ConnectionProtocol(str(protocol).lower())
    except ValueError:
        return None


def _normalise_text(name: str) -> str:
    return " ".join(_SEPARATORS_RE.sub(" ", (name or "").lower()).split())


def _has_marker(text: str, markers: Iterable[str]) -> bool:
    return any(marker in text for marker in markers)


def detect_device_type(
    name: str,
    vendor_id: str | int | None = None,
    product_id: str | int | None = None,
    protocol: ConnectionProtocol | str | None = None,
    *,
    both_transports: bool = False,
) -> DeviceType:
    """Classify a controller using its name, USB VID/PID and transport hints."""

    vid = normalize_hex_id(vendor_id)
    pid = normalize_hex_id(product_id)
    text = _normalise_text(name)
    hint = _normalise_protocol_hint(protocol)
    has_ble_signal = both_transports or hint in {ConnectionProtocol.BLE, ConnectionProtocol.AUTO}
    third_party_vid = vid is not None and vid not in {SONY_VID, NINTENDO_VID}

    # 1. Nintendo: explicit VID or first-party names are decisive.
    if (
        vid == NINTENDO_VID
        or _has_marker(text, ("nintendo", "joy-con", "joycon"))
        or "joy con" in text
    ):
        return DeviceType.SWITCH_PRO

    # 2. Sony DualSense. The DualSense name wins over generic "Wireless Controller".
    if _has_marker(text, _DUALSENSE_NAME_MARKERS) or (
        vid == SONY_VID and pid in DUALSENSE_PIDS
    ):
        return DeviceType.DUALSENSE

    # 3. Known hybrid brands and dual-mode labels must run before Xbox/PS4/Switch
    #    heuristics: e.g. "Xbox-Switch Pro" or "8BitDo Ultimate" are hybrids.
    if _has_marker(text, _HYBRID_NAME_MARKERS):
        return DeviceType.HYBRID

    # 4. Xbox controllers use XInput and can appear over Classic or BLE.
    if _has_marker(text, _XBOX_NAME_MARKERS):
        return DeviceType.XBOX

    # 5. PS4 family. A third-party VID or a BLE-only "Wireless Controller"
    #    reveals a clone; genuine DualShock 4 is a Sony Classic HID device.
    is_ps4_name = _has_marker(text, _PS4_NAME_MARKERS) or "wireless controller" in text
    if is_ps4_name or (vid == SONY_VID and pid in DUALSHOCK4_PIDS):
        if vid == SONY_VID:
            return DeviceType.DUALSHOCK4
        if third_party_vid:
            return DeviceType.PS4_CLONE
        if has_ble_signal:
            return DeviceType.PS4_CLONE
        return DeviceType.DUALSHOCK4

    # 6. Switch-branded third-party pads that did not match a hybrid brand.
    if "switch" in text:
        return DeviceType.SWITCH_PRO

    # 7. A bare "Pro Controller" is the Switch Pro name, unless a third-party
    #    vendor or a BLE/auto-only transport reveals a clone/hybrid.
    if text == "pro controller" or text.startswith("pro controller "):
        if vid in (None, NINTENDO_VID) and not has_ble_signal:
            return DeviceType.SWITCH_PRO
        return DeviceType.HYBRID

    # 8. Generic gamepad names: BLE/auto means hybrid; a third-party Classic
    #    HID pad is treated as a PS4-style clone; otherwise assume hybrid.
    if text in _GENERIC_GAMEPAD_NAMES:
        if has_ble_signal:
            return DeviceType.HYBRID
        if third_party_vid:
            return DeviceType.PS4_CLONE
        return DeviceType.HYBRID

    # 9. Unnamed/unknown devices that both transports saw together are hybrids
    #    only when a VID/PID identifies them as a third-party gamepad.
    if both_transports and vid is not None and pid is not None:
        return DeviceType.HYBRID

    return DeviceType.GENERIC


def recommended_protocol(
    device_type: DeviceType,
    transports: Iterable[str] | None = None,
) -> ConnectionProtocol:
    """Return the safest default protocol for a controller family.

    ``transports`` contains the observed transports (``"classic"``, ``"ble"``).
    It only refines the generic family; the dedicated families have a stable
    recommended transport.
    """

    meta = PROFILE_META[device_type]
    if device_type is DeviceType.GENERIC:
        seen = {str(item).lower() for item in (transports or ())}
        if seen == {"ble"}:
            return ConnectionProtocol.BLE
        if seen == {"classic"}:
            return ConnectionProtocol.CLASSIC
    return meta.default_protocol


def suggest_alias(name: str, device_type: DeviceType) -> str:
    """Suggest a short, recognisable alias for the registration form."""

    cleaned = " ".join((name or "").split())
    if not cleaned or cleaned.lower() in _GENERIC_ALIAS_NAMES:
        return PROFILE_META[device_type].short_label
    return cleaned[:48].rstrip()
