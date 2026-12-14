"""Unified multi-controller physical button abstraction, device detector, and 3-layer binding resolver.

Strictly separates:
    PhysicalButton  -->  GameAction (from live BindingStore)  -->  ControllerGlyph (PS / Xbox / Switch)

Never hardcodes Confirm/Cancel/Jump to specific face letters, never copies Xbox ABXY layout onto Switch,
and flags virtual-controller uncertainty (Steam Input / DS4Windows / ViGEm) cleanly while supporting
manual user theme overrides.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import threading
import time
from typing import Any

from .bindings import ACTIONS_BY_ID, ActionSpec, BindingStore, parse_chords
from .hid_native import DUALSHOCK4_PIDS, DUALSENSE_PIDS, NINTENDO_VID, SONY_VID, SWITCH_PRO_PIDS
from .model import Button, Device, Kind, Reading
from .profiles import MICROSOFT_VID, XBOX_PIDS


class PhysicalButton(str, Enum):
    """Cross-platform physical button identifiers independent of printed face labels."""

    FACE_SOUTH = "FACE_SOUTH"
    FACE_EAST = "FACE_EAST"
    FACE_WEST = "FACE_WEST"
    FACE_NORTH = "FACE_NORTH"
    LEFT_BUMPER = "LEFT_BUMPER"
    RIGHT_BUMPER = "RIGHT_BUMPER"
    LEFT_TRIGGER = "LEFT_TRIGGER"
    RIGHT_TRIGGER = "RIGHT_TRIGGER"
    LEFT_STICK = "LEFT_STICK"
    RIGHT_STICK = "RIGHT_STICK"
    LEFT_STICK_PRESS = "LEFT_STICK_PRESS"
    RIGHT_STICK_PRESS = "RIGHT_STICK_PRESS"
    DPAD_UP = "DPAD_UP"
    DPAD_DOWN = "DPAD_DOWN"
    DPAD_LEFT = "DPAD_LEFT"
    DPAD_RIGHT = "DPAD_RIGHT"
    MENU = "MENU"
    VIEW = "VIEW"
    HOME = "HOME"
    # Optional device-specific inputs
    TOUCHPAD = "TOUCHPAD"
    TOUCHPAD_PRESS = "TOUCHPAD_PRESS"
    MICROPHONE_MUTE = "MICROPHONE_MUTE"
    CAPTURE = "CAPTURE"
    SL = "SL"
    SR = "SR"


class DeviceCapability(str, Enum):
    """Optional hardware capabilities that vary across PlayStation / Xbox / Switch devices."""

    TOUCHPAD = "TOUCHPAD"
    TOUCHPAD_PRESS = "TOUCHPAD_PRESS"
    MICROPHONE_MUTE = "MICROPHONE_MUTE"
    CAPTURE = "CAPTURE"
    GYROSCOPE = "GYROSCOPE"
    ACCELEROMETER = "ACCELEROMETER"
    PADDLE = "PADDLE"
    RUMBLE = "RUMBLE"
    ADAPTIVE_TRIGGERS = "ADAPTIVE_TRIGGERS"
    HD_AUDIO_HAPTICS = "HD_AUDIO_HAPTICS"
    SINGLE_JOYCON_HORIZONTAL = "SINGLE_JOYCON_HORIZONTAL"


# Exact lossless bidirectional mapping between PetitPad's existing Button enum and PhysicalButton.
BUTTON_TO_PHYSICAL: dict[Button, PhysicalButton] = {
    Button.SOUTH: PhysicalButton.FACE_SOUTH,
    Button.EAST: PhysicalButton.FACE_EAST,
    Button.WEST: PhysicalButton.FACE_WEST,
    Button.NORTH: PhysicalButton.FACE_NORTH,
    Button.L1: PhysicalButton.LEFT_BUMPER,
    Button.R1: PhysicalButton.RIGHT_BUMPER,
    Button.L2: PhysicalButton.LEFT_TRIGGER,
    Button.R2: PhysicalButton.RIGHT_TRIGGER,
    Button.L3: PhysicalButton.LEFT_STICK_PRESS,
    Button.R3: PhysicalButton.RIGHT_STICK_PRESS,
    Button.DPAD_UP: PhysicalButton.DPAD_UP,
    Button.DPAD_DOWN: PhysicalButton.DPAD_DOWN,
    Button.DPAD_LEFT: PhysicalButton.DPAD_LEFT,
    Button.DPAD_RIGHT: PhysicalButton.DPAD_RIGHT,
    Button.START: PhysicalButton.MENU,
    Button.BACK: PhysicalButton.VIEW,
    Button.GUIDE: PhysicalButton.HOME,
    Button.SHARE: PhysicalButton.CAPTURE,
    Button.TOUCHPAD: PhysicalButton.TOUCHPAD_PRESS,
}

PHYSICAL_TO_BUTTON: dict[PhysicalButton, Button] = {v: k for k, v in BUTTON_TO_PHYSICAL.items()}
PHYSICAL_TO_BUTTON[PhysicalButton.TOUCHPAD] = Button.TOUCHPAD
PHYSICAL_TO_BUTTON[PhysicalButton.MICROPHONE_MUTE] = Button.SHARE

# Canonical string aliases accepted when importing/migrating older or external configs
_LEGACY_TOKEN_ALIASES: dict[str, PhysicalButton] = {
    "south": PhysicalButton.FACE_SOUTH,
    "face_south": PhysicalButton.FACE_SOUTH,
    "east": PhysicalButton.FACE_EAST,
    "face_east": PhysicalButton.FACE_EAST,
    "west": PhysicalButton.FACE_WEST,
    "face_west": PhysicalButton.FACE_WEST,
    "north": PhysicalButton.FACE_NORTH,
    "face_north": PhysicalButton.FACE_NORTH,
    "l1": PhysicalButton.LEFT_BUMPER,
    "lb": PhysicalButton.LEFT_BUMPER,
    "left_bumper": PhysicalButton.LEFT_BUMPER,
    "r1": PhysicalButton.RIGHT_BUMPER,
    "rb": PhysicalButton.RIGHT_BUMPER,
    "right_bumper": PhysicalButton.RIGHT_BUMPER,
    "l2": PhysicalButton.LEFT_TRIGGER,
    "lt": PhysicalButton.LEFT_TRIGGER,
    "zl": PhysicalButton.LEFT_TRIGGER,
    "left_trigger": PhysicalButton.LEFT_TRIGGER,
    "r2": PhysicalButton.RIGHT_TRIGGER,
    "rt": PhysicalButton.RIGHT_TRIGGER,
    "zr": PhysicalButton.RIGHT_TRIGGER,
    "right_trigger": PhysicalButton.RIGHT_TRIGGER,
    "l3": PhysicalButton.LEFT_STICK_PRESS,
    "ls": PhysicalButton.LEFT_STICK_PRESS,
    "left_stick_press": PhysicalButton.LEFT_STICK_PRESS,
    "r3": PhysicalButton.RIGHT_STICK_PRESS,
    "rs": PhysicalButton.RIGHT_STICK_PRESS,
    "right_stick_press": PhysicalButton.RIGHT_STICK_PRESS,
    "left_stick": PhysicalButton.LEFT_STICK,
    "right_stick": PhysicalButton.RIGHT_STICK,
    "dpad_up": PhysicalButton.DPAD_UP,
    "dpad_down": PhysicalButton.DPAD_DOWN,
    "dpad_left": PhysicalButton.DPAD_LEFT,
    "dpad_right": PhysicalButton.DPAD_RIGHT,
    "start": PhysicalButton.MENU,
    "options": PhysicalButton.MENU,
    "plus": PhysicalButton.MENU,
    "menu": PhysicalButton.MENU,
    "back": PhysicalButton.VIEW,
    "select": PhysicalButton.VIEW,
    "create": PhysicalButton.VIEW,
    "minus": PhysicalButton.VIEW,
    "view": PhysicalButton.VIEW,
    "guide": PhysicalButton.HOME,
    "ps": PhysicalButton.HOME,
    "home": PhysicalButton.HOME,
    "share": PhysicalButton.CAPTURE,
    "capture": PhysicalButton.CAPTURE,
    "touchpad": PhysicalButton.TOUCHPAD_PRESS,
    "touchpad_press": PhysicalButton.TOUCHPAD_PRESS,
    "microphone_mute": PhysicalButton.MICROPHONE_MUTE,
    "mute": PhysicalButton.MICROPHONE_MUTE,
    "sl": PhysicalButton.SL,
    "sr": PhysicalButton.SR,
}


def to_physical(button: Button | PhysicalButton | str) -> PhysicalButton | None:
    if isinstance(button, PhysicalButton):
        return button
    if isinstance(button, Button):
        return BUTTON_TO_PHYSICAL.get(button)
    token = str(button or "").strip().lower()
    return _LEGACY_TOKEN_ALIASES.get(token)


def to_legacy_button(physical: PhysicalButton | Button | str) -> Button | None:
    if isinstance(physical, Button):
        return physical
    phys = to_physical(physical)
    if phys is None:
        return None
    return PHYSICAL_TO_BUTTON.get(phys)


def migrate_chord_to_physical(chord: str) -> list[tuple[PhysicalButton, ...]]:
    """Convert PetitPad chord string ('l1+dpad_up|r1+west') into canonical PhysicalButton tuples."""
    groups: list[tuple[PhysicalButton, ...]] = []
    for raw_alias in str(chord or "").split("|"):
        parts = [p.strip() for p in raw_alias.split("+") if p.strip()]
        phys_parts: list[PhysicalButton] = []
        for part in parts:
            phys = to_physical(part)
            if phys is not None and phys not in phys_parts:
                phys_parts.append(phys)
        if phys_parts:
            groups.append(tuple(phys_parts))
    return groups


def migrate_physical_chord_to_legacy(chord: str) -> str:
    """Convert a canonical physical chord ('LEFT_BUMPER+FACE_SOUTH') back to PetitPad bindings.json format."""
    aliases: list[str] = []
    for raw_alias in str(chord or "").split("|"):
        parts = [p.strip() for p in raw_alias.split("+") if p.strip()]
        legacy_parts: list[str] = []
        for part in parts:
            btn = to_legacy_button(part)
            if btn is not None and btn.value not in legacy_parts:
                legacy_parts.append(btn.value)
        if legacy_parts:
            aliases.append("+".join(legacy_parts[:2]))
    return "|".join(aliases)


# Exact printed labels per controller theme — Switch B/A/Y/X strictly matches physical Nintendo layout!
THEME_LABELS: dict[str, dict[PhysicalButton, str]] = {
    "playstation": {
        PhysicalButton.FACE_SOUTH: "Cross",
        PhysicalButton.FACE_EAST: "Circle",
        PhysicalButton.FACE_WEST: "Square",
        PhysicalButton.FACE_NORTH: "Triangle",
        PhysicalButton.LEFT_BUMPER: "L1",
        PhysicalButton.RIGHT_BUMPER: "R1",
        PhysicalButton.LEFT_TRIGGER: "L2",
        PhysicalButton.RIGHT_TRIGGER: "R2",
        PhysicalButton.LEFT_STICK: "L",
        PhysicalButton.RIGHT_STICK: "R",
        PhysicalButton.LEFT_STICK_PRESS: "L3",
        PhysicalButton.RIGHT_STICK_PRESS: "R3",
        PhysicalButton.DPAD_UP: "↑",
        PhysicalButton.DPAD_DOWN: "↓",
        PhysicalButton.DPAD_LEFT: "←",
        PhysicalButton.DPAD_RIGHT: "→",
        PhysicalButton.MENU: "Options",
        PhysicalButton.VIEW: "Create",
        PhysicalButton.HOME: "PS",
        PhysicalButton.TOUCHPAD: "Touchpad",
        PhysicalButton.TOUCHPAD_PRESS: "Touchpad",
        PhysicalButton.MICROPHONE_MUTE: "Mute",
        PhysicalButton.CAPTURE: "Create",
    },
    "xbox": {
        PhysicalButton.FACE_SOUTH: "A",
        PhysicalButton.FACE_EAST: "B",
        PhysicalButton.FACE_WEST: "X",
        PhysicalButton.FACE_NORTH: "Y",
        PhysicalButton.LEFT_BUMPER: "LB",
        PhysicalButton.RIGHT_BUMPER: "RB",
        PhysicalButton.LEFT_TRIGGER: "LT",
        PhysicalButton.RIGHT_TRIGGER: "RT",
        PhysicalButton.LEFT_STICK: "LS",
        PhysicalButton.RIGHT_STICK: "RS",
        PhysicalButton.LEFT_STICK_PRESS: "L3",
        PhysicalButton.RIGHT_STICK_PRESS: "R3",
        PhysicalButton.DPAD_UP: "↑",
        PhysicalButton.DPAD_DOWN: "↓",
        PhysicalButton.DPAD_LEFT: "←",
        PhysicalButton.DPAD_RIGHT: "→",
        PhysicalButton.MENU: "Menu",
        PhysicalButton.VIEW: "View",
        PhysicalButton.HOME: "Xbox",
        PhysicalButton.CAPTURE: "Share",
    },
    "switch": {
        # Nintendo physical layout: South=B, East=A, West=Y, North=X (NEVER copy Xbox ABXY!)
        PhysicalButton.FACE_SOUTH: "B",
        PhysicalButton.FACE_EAST: "A",
        PhysicalButton.FACE_WEST: "Y",
        PhysicalButton.FACE_NORTH: "X",
        PhysicalButton.LEFT_BUMPER: "L",
        PhysicalButton.RIGHT_BUMPER: "R",
        PhysicalButton.LEFT_TRIGGER: "ZL",
        PhysicalButton.RIGHT_TRIGGER: "ZR",
        PhysicalButton.LEFT_STICK: "L",
        PhysicalButton.RIGHT_STICK: "R",
        PhysicalButton.LEFT_STICK_PRESS: "LS",
        PhysicalButton.RIGHT_STICK_PRESS: "RS",
        PhysicalButton.DPAD_UP: "↑",
        PhysicalButton.DPAD_DOWN: "↓",
        PhysicalButton.DPAD_LEFT: "←",
        PhysicalButton.DPAD_RIGHT: "→",
        PhysicalButton.MENU: "+",
        PhysicalButton.VIEW: "−",
        PhysicalButton.HOME: "Home",
        PhysicalButton.CAPTURE: "Capture",
        PhysicalButton.SL: "SL",
        PhysicalButton.SR: "SR",
    },
}

THEME_SHORT_GLYPHS: dict[str, dict[PhysicalButton, str]] = {
    "playstation": {
        **THEME_LABELS["playstation"],
        PhysicalButton.FACE_SOUTH: "×",
        PhysicalButton.FACE_EAST: "○",
        PhysicalButton.FACE_WEST: "□",
        PhysicalButton.FACE_NORTH: "△",
        PhysicalButton.MENU: "OPT",
        PhysicalButton.VIEW: "CRT",
        PhysicalButton.TOUCHPAD_PRESS: "PAD",
    },
    "xbox": {
        **THEME_LABELS["xbox"],
        PhysicalButton.LEFT_STICK_PRESS: "LS",
        PhysicalButton.RIGHT_STICK_PRESS: "RS",
    },
    "switch": {
        **THEME_LABELS["switch"],
        PhysicalButton.MENU: "+",
        PhysicalButton.VIEW: "−",
        PhysicalButton.CAPTURE: "CAP",
    },
}

JOYCON_L_PID = 0x2006
JOYCON_R_PID = 0x2007
JOYCON_GRIP_PID = 0x200E
DUALSENSE_EDGE_PID = 0x0DF2
VIRTUAL_PATH_HINTS = (
    "vigem",
    "x360ce",
    "ds4windows",
    "hidhide",
    "vjoy",
    "steam",
    "virtual",
    "nefarius",
    "rewasd",
)


@dataclass(frozen=True)
class DetectedController:
    device_id: str
    display_name: str
    reported_theme: str          # "playstation" | "xbox" | "switch"
    physical_theme: str          # best-known underlying physical controller family
    model: str                   # "dualsense" | "dualsense_edge" | "dualshock4" | "xbox_series" | "xbox_one" | "xbox_third_party" | "switch_pro" | "switch_joycon_pair" | "switch_joycon_single_l" | "switch_joycon_single_r"
    variant: str                 # glyph sub-variant: "dualsense" | "dualshock" | "default" | "pro_controller" | "joycon"
    confidence: str              # "high" | "medium" | "uncertain"
    is_virtual_suspected: bool
    virtual_reason: str
    single_joycon_horizontal: bool
    capabilities: frozenset[DeviceCapability]
    vid: int = 0
    pid: int = 0
    transport: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "display_name": self.display_name,
            "reported_theme": self.reported_theme,
            "physical_theme": self.physical_theme,
            "model": self.model,
            "variant": self.variant,
            "confidence": self.confidence,
            "is_virtual_suspected": self.is_virtual_suspected,
            "virtual_reason": self.virtual_reason,
            "single_joycon_horizontal": self.single_joycon_horizontal,
            "capabilities": sorted(c.value for c in self.capabilities),
            "usb_id": f"{self.vid:04X}:{self.pid:04X}" if (self.vid or self.pid) else "",
            "transport": self.transport,
        }


def inspect_controller(
    device: Device | None,
    *,
    all_devices: list[Device] | tuple[Device, ...] = (),
) -> DetectedController:
    """Classify a single Device with VID/PID, HID path, transport, capabilities, and virtual-pad checks."""
    if device is None:
        return DetectedController(
            device_id="",
            display_name="未连接手柄",
            reported_theme="xbox",
            physical_theme="xbox",
            model="none",
            variant="default",
            confidence="uncertain",
            is_virtual_suspected=False,
            virtual_reason="",
            single_joycon_horizontal=False,
            capabilities=frozenset(),
        )

    vid = int(getattr(device, "vid", 0) or 0)
    pid = int(getattr(device, "pid", 0) or 0)
    path = str(getattr(device, "path", "") or "").lower()
    name = str(getattr(device, "name", "") or "")
    name_lower = name.lower()
    transport = str(getattr(device, "transport", "") or "").lower()
    native_hid = bool(getattr(device, "native_hid", False))

    # 1) Determine reported theme from PetitPad's Kind
    reported_theme = {
        Kind.PLAYSTATION: "playstation",
        Kind.SWITCH: "switch",
        Kind.XBOX: "xbox",
        Kind.GENERIC: "xbox",
    }.get(device.kind, "xbox")

    # 2) Detect Joy-Con pair vs single Joy-Con horizontal grip
    has_jc_l = any(int(getattr(d, "vid", 0) or 0) == NINTENDO_VID and int(getattr(d, "pid", 0) or 0) == JOYCON_L_PID for d in all_devices)
    has_jc_r = any(int(getattr(d, "vid", 0) or 0) == NINTENDO_VID and int(getattr(d, "pid", 0) or 0) == JOYCON_R_PID for d in all_devices)

    # 3) Check virtual controller heuristics (Steam Input / DS4Windows / ViGEm / reWASD)
    is_virtual = False
    virtual_reason = ""
    if any(hint in path or hint in name_lower for hint in VIRTUAL_PATH_HINTS):
        is_virtual = True
        virtual_reason = "检测到虚拟手柄路径或驱动标识（Steam Input / DS4Windows / ViGEm）"
    elif transport == "xinput" and not native_hid and (vid == 0 and pid == 0):
        is_virtual = True
        virtual_reason = "XInput 槽位缺少物理 USB VID/PID，可能由 Steam Input 或虚拟映射软件提供"
    elif transport == "xinput" and not native_hid and vid == MICROSOFT_VID and pid == 0x028E:
        # Xbox 360 Controller VID/PID is the standard ViGEm/DS4Windows/Steam virtual emulation target
        other_non_xbox = [
            d for d in all_devices
            if d.device_id != device.device_id and d.kind in (Kind.PLAYSTATION, Kind.SWITCH)
        ]
        if other_non_xbox:
            is_virtual = True
            virtual_reason = "同时检测到 PlayStation/Switch 物理设备与虚拟 Xbox 360 XInput 槽位"

    # 4) Resolve concrete model, variant, physical theme, and capabilities
    physical_theme = reported_theme
    model = "xbox_third_party"
    variant = "default"
    confidence = "medium"
    single_joycon = False
    caps: set[DeviceCapability] = {DeviceCapability.RUMBLE}

    if vid == SONY_VID or reported_theme == "playstation":
        physical_theme = "playstation"
        if pid == DUALSENSE_EDGE_PID or "edge" in name_lower:
            model = "dualsense_edge"
            variant = "dualsense"
            caps.update({
                DeviceCapability.TOUCHPAD,
                DeviceCapability.TOUCHPAD_PRESS,
                DeviceCapability.MICROPHONE_MUTE,
                DeviceCapability.GYROSCOPE,
                DeviceCapability.ACCELEROMETER,
                DeviceCapability.PADDLE,
                DeviceCapability.ADAPTIVE_TRIGGERS,
                DeviceCapability.HD_AUDIO_HAPTICS,
            })
            confidence = "high" if vid == SONY_VID else "medium"
        elif pid in DUALSENSE_PIDS or "dualsense" in name_lower:
            model = "dualsense"
            variant = "dualsense"
            caps.update({
                DeviceCapability.TOUCHPAD,
                DeviceCapability.TOUCHPAD_PRESS,
                DeviceCapability.MICROPHONE_MUTE,
                DeviceCapability.GYROSCOPE,
                DeviceCapability.ACCELEROMETER,
                DeviceCapability.ADAPTIVE_TRIGGERS,
                DeviceCapability.HD_AUDIO_HAPTICS,
            })
            confidence = "high" if vid == SONY_VID else "medium"
        elif pid in DUALSHOCK4_PIDS or "dualshock" in name_lower or "ps4" in name_lower:
            model = "dualshock4"
            variant = "dualshock"
            caps.update({
                DeviceCapability.TOUCHPAD,
                DeviceCapability.TOUCHPAD_PRESS,
                DeviceCapability.GYROSCOPE,
                DeviceCapability.ACCELEROMETER,
            })
            confidence = "high" if vid == SONY_VID else "medium"
        else:
            model = "dualsense"
            variant = "dualsense"
            caps.update({DeviceCapability.TOUCHPAD, DeviceCapability.TOUCHPAD_PRESS})
            confidence = "medium"
    elif vid == NINTENDO_VID or reported_theme == "switch":
        physical_theme = "switch"
        caps.update({DeviceCapability.CAPTURE, DeviceCapability.GYROSCOPE, DeviceCapability.ACCELEROMETER})
        if pid == JOYCON_L_PID:
            if has_jc_r:
                model = "switch_joycon_pair"
                variant = "joycon"
                confidence = "high"
            else:
                model = "switch_joycon_single_l"
                variant = "joycon"
                single_joycon = True
                caps.add(DeviceCapability.SINGLE_JOYCON_HORIZONTAL)
                confidence = "high"
        elif pid == JOYCON_R_PID:
            if has_jc_l:
                model = "switch_joycon_pair"
                variant = "joycon"
                confidence = "high"
            else:
                model = "switch_joycon_single_r"
                variant = "joycon"
                single_joycon = True
                caps.add(DeviceCapability.SINGLE_JOYCON_HORIZONTAL)
                confidence = "high"
        elif pid in SWITCH_PRO_PIDS or "pro" in name_lower:
            model = "switch_pro"
            variant = "pro_controller"
            confidence = "high" if vid == NINTENDO_VID else "medium"
        else:
            model = "switch_pro"
            variant = "pro_controller"
            confidence = "medium"
    else:
        physical_theme = "xbox"
        variant = "default"
        if vid == MICROSOFT_VID and pid in XBOX_PIDS:
            if pid >= 0x0B00:
                model = "xbox_series"
                caps.add(DeviceCapability.CAPTURE)
            else:
                model = "xbox_one"
            confidence = "high" if not is_virtual else "uncertain"
        elif vid != 0:
            model = "xbox_third_party"
            confidence = "medium" if not is_virtual else "uncertain"
        else:
            model = "generic_xinput"
            confidence = "uncertain"

    if is_virtual:
        # Try associating a lone physical PlayStation/Switch device if present, but keep uncertain flag
        non_xbox_phys = [
            d for d in all_devices
            if d.device_id != device.device_id and d.kind in (Kind.PLAYSTATION, Kind.SWITCH)
        ]
        if len(non_xbox_phys) == 1:
            phys = non_xbox_phys[0]
            physical_theme = "playstation" if phys.kind == Kind.PLAYSTATION else "switch"
        confidence = "uncertain"

    return DetectedController(
        device_id=device.device_id,
        display_name=name or "手柄",
        reported_theme=reported_theme,
        physical_theme=physical_theme,
        model=model,
        variant=variant,
        confidence=confidence,
        is_virtual_suspected=is_virtual,
        virtual_reason=virtual_reason,
        single_joycon_horizontal=single_joycon,
        capabilities=frozenset(caps),
        vid=vid,
        pid=pid,
        transport=transport,
    )


class ControllerDetector:
    """Tracks connected controllers, resolves effective UI theme, and debounces multi-pad switches."""

    STICK_ACTIVE_DEADZONE = 0.28
    TRIGGER_ACTIVE_DEADZONE = 0.22
    DEBOUNCE_SECONDS = 0.08
    SWITCH_COOLDOWN_SECONDS = 0.45

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._theme_preference: str = "auto"  # "auto" | "playstation" | "xbox" | "switch"
        self._active_theme: str = "xbox"
        self._active_variant: str = "default"
        self._active_controller: DetectedController = inspect_controller(None)
        self._all_detected: list[DetectedController] = []
        self._last_switch_mono: float = 0.0
        self._pending_device_id: str = ""
        self._pending_since: float = 0.0
        self._last_valid_input_by_device: dict[str, float] = {}

    def set_theme_preference(self, theme: str) -> str:
        norm = str(theme or "auto").strip().lower()
        if norm not in ("auto", "playstation", "xbox", "switch"):
            norm = "auto"
        with self._lock:
            self._theme_preference = norm
            self._sync_effective_theme_locked()
            return self._theme_preference

    def _has_meaningful_input(self, reading: Reading | None) -> bool:
        if reading is None or not reading.connected or not getattr(reading, "data_ok", True):
            return False
        if reading.pressed:
            return True
        if reading.left_trigger >= self.TRIGGER_ACTIVE_DEADZONE or reading.right_trigger >= self.TRIGGER_ACTIVE_DEADZONE:
            return True
        if (
            abs(reading.left_x) >= self.STICK_ACTIVE_DEADZONE
            or abs(reading.left_y) >= self.STICK_ACTIVE_DEADZONE
            or abs(reading.right_x) >= self.STICK_ACTIVE_DEADZONE
            or abs(reading.right_y) >= self.STICK_ACTIVE_DEADZONE
        ):
            return True
        return bool(getattr(reading, "touch_active", False))

    def update(
        self,
        active_device: Device | None,
        all_devices: list[Device] | tuple[Device, ...] = (),
        reading: Reading | None = None,
        *,
        other_readings: dict[str, Reading] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Update controller detection and apply deadzone + debounce + cooldown theme switching."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            detected_list = [inspect_controller(d, all_devices=all_devices) for d in all_devices]
            self._all_detected = detected_list
            by_id = {d.device_id: d for d in detected_list}

            if active_device is not None and active_device.device_id not in by_id:
                active_det = inspect_controller(active_device, all_devices=all_devices)
                by_id[active_det.device_id] = active_det
            else:
                active_det = by_id.get(active_device.device_id) if active_device is not None else inspect_controller(None)

            # Check whether another connected controller just had valid input
            candidate_det = active_det
            if active_device is not None and self._has_meaningful_input(reading):
                self._last_valid_input_by_device[active_device.device_id] = ts

            if other_readings:
                for dev_id, other_reading in other_readings.items():
                    if dev_id in by_id and self._has_meaningful_input(other_reading):
                        self._last_valid_input_by_device[dev_id] = ts
                        if active_device is None or dev_id != active_device.device_id:
                            if not self._has_meaningful_input(reading):
                                candidate_det = by_id[dev_id]

            # Debounce + cooldown before changing active controller theme
            if candidate_det.device_id != self._active_controller.device_id:
                if not self._active_controller.device_id:
                    # First device connection switches immediately
                    self._active_controller = candidate_det
                    self._last_switch_mono = ts
                    self._pending_device_id = ""
                else:
                    if self._pending_device_id != candidate_det.device_id:
                        self._pending_device_id = candidate_det.device_id
                        self._pending_since = ts
                    elif (
                        (ts - self._pending_since) >= self.DEBOUNCE_SECONDS
                        and (ts - self._last_switch_mono) >= self.SWITCH_COOLDOWN_SECONDS
                    ):
                        self._active_controller = candidate_det
                        self._last_switch_mono = ts
                        self._pending_device_id = ""
            else:
                self._active_controller = candidate_det
                self._pending_device_id = ""

            self._sync_effective_theme_locked()
            return self.state_locked()

    def _sync_effective_theme_locked(self) -> None:
        if self._theme_preference != "auto":
            self._active_theme = self._theme_preference
            self._active_variant = {
                "playstation": "dualsense",
                "xbox": "default",
                "switch": "pro_controller",
            }[self._theme_preference]
            return

        det = self._active_controller
        # When virtual controller is uncertain, prefer its correlated physical family if known, else reported
        chosen = det.physical_theme if det.physical_theme in THEME_LABELS else det.reported_theme
        self._active_theme = chosen if chosen in THEME_LABELS else "xbox"
        if self._active_theme == "playstation":
            self._active_variant = det.variant if det.variant in ("dualsense", "dualshock") else "dualsense"
        elif self._active_theme == "switch":
            self._active_variant = det.variant if det.variant in ("pro_controller", "joycon") else "pro_controller"
        else:
            self._active_variant = "default"

    def state_locked(self) -> dict[str, Any]:
        return {
            "theme_preference": self._theme_preference,
            "active_theme": self._active_theme,
            "active_variant": self._active_variant,
            "active_controller": self._active_controller.as_dict(),
            "controllers": [c.as_dict() for c in self._all_detected],
        }

    def state(self) -> dict[str, Any]:
        with self._lock:
            return self.state_locked()


@dataclass(frozen=True)
class ResolvedPrompt:
    action_id: str
    action_name: str
    group: str
    mode: str                                   # "tap" | "hold" | "long"
    key_label: str                              # original game key/mouse label
    output: str                                 # raw output token ("F", "TAB", "mouse_left", ...)
    physical_buttons: tuple[PhysicalButton, ...]
    display_labels: tuple[str, ...]
    short_glyphs: tuple[str, ...]
    theme: str
    variant: str
    chord_raw: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_name": self.action_name,
            "group": self.group,
            "mode": self.mode,
            "key_label": self.key_label,
            "output": self.output,
            "physical_buttons": [b.value for b in self.physical_buttons],
            "display_labels": list(self.display_labels),
            "short_glyphs": list(self.short_glyphs),
            "theme": self.theme,
            "variant": self.variant,
            "chord_raw": self.chord_raw,
        }


# Normalize keyboard prompt labels (from UI template recognition or action output) to ActionSpec.output tokens
KEY_TOKEN_TO_OUTPUT: dict[str, str] = {
    "F": "F",
    "SPACE": "SPACE",
    "E": "E",
    "TAB": "TAB",
    "ESC": "ESC",
    "M": "M",
    "C": "C",
    "Q": "Q",
    "Z": "Z",
    "R": "R",
    "T": "T",
    "K": "K",
    "X": "X",
    "G": "G",
    "L": "L",
    "J": "J",
    "ENTER": "ENTER",
    "F2": "F2",
    "F3": "F3",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
    "CTRL": "LCTRL",
    "LCTRL": "LCTRL",
    "LEFTCTRL": "LCTRL",
    "CTRL+Z": "LCTRL+Z",
    "LCTRL+Z": "LCTRL+Z",
    "CTRL+SHIFT+Z": "LCTRL+SHIFT+Z",
    "LCTRL+SHIFT+Z": "LCTRL+SHIFT+Z",
    "MOUSE_LEFT": "mouse_left",
    "LMB": "mouse_left",
    "MOUSE_RIGHT": "mouse_right",
    "RMB": "mouse_right",
    "WHEEL_UP": "WHEEL_UP",
    "WHEEL_DOWN": "WHEEL_DOWN",
}


class BindingResolver:
    """3-layer dynamic resolver: PhysicalButton <-> GameAction <-> ControllerGlyph.

    Always reads directly from the live BindingStore so user rebinds reflect immediately.
    """

    def __init__(self, store: BindingStore) -> None:
        self.store = store

    def _display_physical(
        self,
        phys: PhysicalButton,
        *,
        theme: str,
        nintendo_confirm_east: bool,
    ) -> PhysicalButton:
        """If Nintendo confirm-east swap is active on Switch, invert the face swap so the HUD
        shows the actual physical button the player presses."""
        if theme == "switch" and nintendo_confirm_east:
            if phys == PhysicalButton.FACE_SOUTH:
                return PhysicalButton.FACE_EAST
            if phys == PhysicalButton.FACE_EAST:
                return PhysicalButton.FACE_SOUTH
        return phys

    def label_for(
        self,
        physical: PhysicalButton,
        theme: str,
        *,
        short: bool = False,
        variant: str = "default",
    ) -> str:
        table = THEME_SHORT_GLYPHS if short else THEME_LABELS
        norm_theme = theme if theme in table else "xbox"
        if norm_theme == "playstation" and variant == "dualshock" and physical == PhysicalButton.VIEW:
            return "SHR" if short else "Share"
        return table[norm_theme].get(physical, physical.value)

    def resolve_action(
        self,
        action_id: str,
        *,
        theme: str = "xbox",
        variant: str = "default",
        build_mode: bool = False,
        tool_group: int = 0,
        nintendo_confirm_east: bool = False,
    ) -> ResolvedPrompt | None:
        spec: ActionSpec | None = ACTIONS_BY_ID.get(action_id)
        if spec is None:
            return None
        effective = self.store.effective_bindings(build_mode, tool_group)
        raw_chord = effective.get(action_id, "")
        parsed = parse_chords(raw_chord)
        if not parsed:
            return None
        mod, key = parsed[0]
        raw_buttons: list[PhysicalButton] = []
        if mod is not None:
            m_phys = to_physical(mod)
            if m_phys is not None:
                raw_buttons.append(self._display_physical(m_phys, theme=theme, nintendo_confirm_east=nintendo_confirm_east))
        k_phys = to_physical(key)
        if k_phys is not None:
            raw_buttons.append(self._display_physical(k_phys, theme=theme, nintendo_confirm_east=nintendo_confirm_east))
        if not raw_buttons:
            return None
        return ResolvedPrompt(
            action_id=spec.id,
            action_name=spec.name,
            group=spec.group,
            mode=spec.mode,
            key_label=spec.key_label,
            output=spec.output,
            physical_buttons=tuple(raw_buttons),
            display_labels=tuple(self.label_for(b, theme, short=False, variant=variant) for b in raw_buttons),
            short_glyphs=tuple(self.label_for(b, theme, short=True, variant=variant) for b in raw_buttons),
            theme=theme,
            variant=variant,
            chord_raw=raw_chord,
        )

    def resolve_actions(
        self,
        action_ids: list[str] | tuple[str, ...],
        *,
        theme: str = "xbox",
        variant: str = "default",
        build_mode: bool = False,
        tool_group: int = 0,
        nintendo_confirm_east: bool = False,
    ) -> list[ResolvedPrompt]:
        resolved: list[ResolvedPrompt] = []
        for aid in action_ids:
            item = self.resolve_action(
                aid,
                theme=theme,
                variant=variant,
                build_mode=build_mode,
                tool_group=tool_group,
                nintendo_confirm_east=nintendo_confirm_east,
            )
            if item is not None:
                resolved.append(item)
        return resolved

    def resolve_keyboard_token(
        self,
        key_token: str,
        *,
        theme: str = "xbox",
        variant: str = "default",
        build_mode: bool = False,
        tool_group: int = 0,
        nintendo_confirm_east: bool = False,
        preferred_actions: tuple[str, ...] = (),
    ) -> ResolvedPrompt | None:
        """Reverse lookup: game keyboard/mouse icon token -> live user controller binding."""
        norm = str(key_token or "").strip().upper()
        output = KEY_TOKEN_TO_OUTPUT.get(norm, norm)
        effective = self.store.effective_bindings(build_mode, tool_group)

        candidates: list[str] = []
        for aid, chord in effective.items():
            if not chord:
                continue
            spec = ACTIONS_BY_ID.get(aid)
            if spec is not None and spec.output.lower() == output.lower():
                candidates.append(aid)

        if not candidates:
            return None

        # Prefer scene-relevant actions first, then build-group actions in build mode
        for pref in preferred_actions:
            if pref in candidates:
                return self.resolve_action(
                    pref,
                    theme=theme,
                    variant=variant,
                    build_mode=build_mode,
                    tool_group=tool_group,
                    nintendo_confirm_east=nintendo_confirm_east,
                )
        if build_mode:
            build_first = [aid for aid in candidates if ACTIONS_BY_ID[aid].group == "build"]
            if build_first:
                candidates = build_first
        return self.resolve_action(
            candidates[0],
            theme=theme,
            variant=variant,
            build_mode=build_mode,
            tool_group=tool_group,
            nintendo_confirm_east=nintendo_confirm_east,
        )
