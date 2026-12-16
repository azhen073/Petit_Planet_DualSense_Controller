"""手柄领域模型。

这里的「原生」指的是一等公民式的接入：手柄直接作为输入设备被识别，
按型号套用厂商自己的按键语义与按键图标，国产手柄自动识别品牌型号并归入 Xbox 布局。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import Enum


class Kind(str, Enum):
    """手柄家族。决定按键标签、图标形状与面键顺序。"""

    XBOX = "xbox"
    PLAYSTATION = "playstation"
    SWITCH = "switch"
    GENERIC = "generic"


class Button(str, Enum):
    """与具体厂商无关的逻辑按键。"""

    SOUTH = "south"
    EAST = "east"
    WEST = "west"
    NORTH = "north"
    L1 = "l1"
    R1 = "r1"
    L2 = "l2"
    R2 = "r2"
    L3 = "l3"
    R3 = "r3"
    DPAD_UP = "dpad_up"
    DPAD_DOWN = "dpad_down"
    DPAD_LEFT = "dpad_left"
    DPAD_RIGHT = "dpad_right"
    START = "start"
    BACK = "back"
    GUIDE = "guide"
    SHARE = "share"
    TOUCHPAD = "touchpad"


FACE_BUTTONS: tuple[Button, Button, Button, Button] = (
    Button.SOUTH,
    Button.EAST,
    Button.WEST,
    Button.NORTH,
)


@dataclass(frozen=True)
class Glyph:
    """一个按键在界面上的画法。"""

    label: str
    shape: str = "circle"
    accent: int = 0
    hint: str = ""

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "shape": self.shape,
            "accent": self.accent,
            "hint": self.hint,
        }


@dataclass(frozen=True)
class Profile:
    """某一型号手柄的原生布局档案。"""

    kind: Kind
    name: str
    vendor: str
    glyphs: dict[Button, Glyph]
    notes: str = ""

    def glyph(self, button: Button) -> Glyph:
        return self.glyphs.get(button, Glyph("?"))

    def face_labels(self) -> list[str]:
        return [self.glyph(button).label for button in FACE_BUTTONS]

    def as_dict(self) -> dict:
        return {
            "kind": self.kind.value,
            "name": self.name,
            "vendor": self.vendor,
            "notes": self.notes,
            "glyphs": {button.value: glyph.as_dict() for button, glyph in self.glyphs.items()},
        }


@dataclass
class Device:
    """一个被识别到的手柄。"""

    index: int
    kind: Kind
    name: str
    vid: int = 0
    pid: int = 0
    transport: str = "xinput"
    connected: bool = True
    path: str = ""
    battery: int | None = None
    native_hid: bool = False
    vendor: str = ""
    domestic: bool = False
    serial: str = ""
    # HID 报告描述符声明的输入报告长度：蓝牙 DualSense 为 78B、USB 为 64B，
    # 用于在 0x01 帧上区分「蓝牙简化报告」与「USB 完整报告」。
    input_len: int = 0
    output_len: int = 0
    # 诊断字段：设备被枚举到 ≠ 读到有效数据帧。Steam 虚拟 XInput 槽位、
    # 蓝牙 Switch Pro 报文格式不符、Switch 2 Pro 私有协议都会造成「已连接但全零」。
    data_ok: bool = True
    frames: int = 0
    last_report_id: str = ""
    activity: int = 0
    # 当前报告模式：usb-full / bt-full / bt-simple / ""（未知）。
    # bt-simple 是「玩一会儿只剩左摇杆」的根因，需要单独显示并主动恢复。
    report_mode: str = ""
    # 只读诊断：原生 HID 「已连接但零帧」的原因定位。
    # hid_read_attempts/read_timeouts 区分设备不发数据与读取失败；
    # hid_unsupported 记录收到但未解析的报文 ID；hid_handshake 记录 Switch 握手写入结果；
    # hid_usage 是实际打开的 HID 接口 UsagePage/Usage（多接口手柄可能选错）。
    hid_read_attempts: int = 0
    hid_read_timeouts: int = 0
    hid_unsupported: str = ""
    hid_handshake: str = ""
    hid_usage: str = ""

    @property
    def device_id(self) -> str:
        if self.native_hid:
            stable = ""
            if self.serial:
                stable = f"serial:{self.serial.strip().lower()}"
            elif self.path:
                stable = f"path:{self.path.strip().lower()}"
            if stable:
                digest = hashlib.sha1(stable.encode("utf-8")).hexdigest()[:12]
                return f"hid:{self.vid:04X}:{self.pid:04X}:{digest}"
            return f"hid:{self.vid:04X}:{self.pid:04X}:{self.index}"
        return f"{self.transport}:{self.index}"

    @property
    def usb_id(self) -> str:
        if not self.vid and not self.pid:
            return ""
        return f"{self.vid:04X}:{self.pid:04X}"

    def as_dict(self) -> dict:
        return {
            "id": self.device_id,
            "index": self.index,
            "kind": self.kind.value,
            "name": self.name,
            "vendor": self.vendor,
            "domestic": self.domestic,
            "usb_id": self.usb_id,
            "transport": self.transport,
            "connected": self.connected,
            "battery": self.battery,
            "native_hid": self.native_hid,
            "data_ok": self.data_ok,
            "frames": self.frames,
            "last_report_id": self.last_report_id,
            "activity": self.activity,
            "report_mode": self.report_mode,
            "hid_read_attempts": self.hid_read_attempts,
            "hid_read_timeouts": self.hid_read_timeouts,
            "hid_unsupported": self.hid_unsupported,
            "hid_handshake": self.hid_handshake,
            "hid_usage": self.hid_usage,
        }


@dataclass
class Reading:
    """某一帧的手柄状态，已归一化为逻辑按键与模拟量。"""

    connected: bool = False
    name: str = ""
    kind: Kind = Kind.XBOX
    pressed: frozenset[Button] = frozenset()
    left_x: float = 0.0
    left_y: float = 0.0
    right_x: float = 0.0
    right_y: float = 0.0
    left_trigger: float = 0.0
    right_trigger: float = 0.0
    touch_active: bool = False
    touch_x: float = 0.0
    touch_y: float = 0.0
    touch_id: int = 0
    touch2_active: bool = False
    # 诊断字段：connected 只表示句柄/槽位在线，data_ok 表示真的解析到了输入帧。
    data_ok: bool = True
    frames: int = 0
    last_report_id: str = ""
    activity: int = 0
    report_mode: str = ""

    def down(self, button: Button) -> bool:
        return button in self.pressed

    def as_dict(self) -> dict:
        return {
            "connected": self.connected,
            "name": self.name,
            "kind": self.kind.value,
            "pressed": sorted(button.value for button in self.pressed),
            "left_stick": [round(self.left_x, 3), round(self.left_y, 3)],
            "right_stick": [round(self.right_x, 3), round(self.right_y, 3)],
            "triggers": [round(self.left_trigger, 3), round(self.right_trigger, 3)],
            "touch": {
                "active": self.touch_active,
                "x": round(self.touch_x, 3),
                "y": round(self.touch_y, 3),
                "id": self.touch_id,
                "click": Button.TOUCHPAD in self.pressed,
                "two_fingers": self.touch2_active,
            },
            "data_ok": self.data_ok,
            "frames": self.frames,
            "last_report_id": self.last_report_id,
            "activity": self.activity,
            "report_mode": self.report_mode,
        }
