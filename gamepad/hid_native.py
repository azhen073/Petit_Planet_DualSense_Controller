"""原生 HID 协议解析与非阻塞读取：免 Steam / 免 DS4Windows 直连 DualSense、DualShock 4 与 Switch Pro。

全部使用 Windows 标准系统库（hid.dll / setupapi.dll / kernel32.dll），
不依赖第三方驱动，也不读写任何游戏进程。
"""
from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from ctypes import wintypes

from .model import Button, Kind, Reading

SONY_VID = 0x054C
NINTENDO_VID = 0x057E

DUALSENSE_PIDS = frozenset({0x0CE6, 0x0DF2, 0x0CDA})
DUALSHOCK4_PIDS = frozenset({0x05C4, 0x09CC, 0x0BA0})
SWITCH_PRO_PIDS = frozenset({0x2009})

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x01
FILE_SHARE_WRITE = 0x02
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
ERROR_OPERATION_ABORTED = 995
ERROR_IO_PENDING = 997
ERROR_NOT_FOUND = 1168
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# 最后一帧有效输入的有效期（秒）。超过它仍未解析出新报文，就把按键/摇杆
# 恢复为安全中立状态，避免无效报文或读帧停滞时旧按键被无限期保留（H2）。
# 0.75s 足以容忍蓝牙偶发丢帧 / 手柄省电抖动，又不至于让失效输入长时间卡住。
HID_INPUT_STALE_SECONDS = 0.75


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


def _configure_kernel32(dll):
    """按 Win32 ABI 显式声明句柄与指针参数签名，避免 64 位截断。"""
    dll.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    dll.CreateFileW.restype = wintypes.HANDLE

    dll.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    dll.CreateEventW.restype = wintypes.HANDLE

    dll.ResetEvent.argtypes = [wintypes.HANDLE]
    dll.ResetEvent.restype = wintypes.BOOL

    dll.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(OVERLAPPED),
    ]
    dll.ReadFile.restype = wintypes.BOOL

    dll.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(OVERLAPPED),
    ]
    dll.WriteFile.restype = wintypes.BOOL

    dll.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    dll.WaitForSingleObject.restype = wintypes.DWORD

    dll.GetOverlappedResult.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
    ]
    dll.GetOverlappedResult.restype = wintypes.BOOL

    dll.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED)]
    dll.CancelIoEx.restype = wintypes.BOOL

    dll.CloseHandle.argtypes = [wintypes.HANDLE]
    dll.CloseHandle.restype = wintypes.BOOL
    return dll


def _configure_hid(dll):
    dll.HidD_GetFeature.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
    dll.HidD_GetFeature.restype = wintypes.BOOL
    return dll


_KERNEL32 = None
_HID = None


def _get_kernel32():
    global _KERNEL32
    if _KERNEL32 is None and sys.platform == "win32":
        _KERNEL32 = _configure_kernel32(ctypes.WinDLL("kernel32", use_last_error=True))
    return _KERNEL32


def _get_hid():
    global _HID
    if _HID is None and sys.platform == "win32":
        _HID = _configure_hid(ctypes.WinDLL("hid", use_last_error=True))
    return _HID


# D-pad 4-bit hat switch -> 逻辑方向键
_HAT_MAP: dict[int, tuple[Button, ...]] = {
    0: (Button.DPAD_UP,),
    1: (Button.DPAD_UP, Button.DPAD_RIGHT),
    2: (Button.DPAD_RIGHT,),
    3: (Button.DPAD_RIGHT, Button.DPAD_DOWN),
    4: (Button.DPAD_DOWN,),
    5: (Button.DPAD_DOWN, Button.DPAD_LEFT),
    6: (Button.DPAD_LEFT,),
    7: (Button.DPAD_LEFT, Button.DPAD_UP),
}


def _norm_u8_axis(raw: int, *, invert_y: bool = False) -> float:
    val = (raw - 127.5) / 127.5
    if invert_y:
        val = -val
    return max(-1.0, min(1.0, val))


def _norm_12bit_axis(raw: int) -> float:
    # Switch Pro 12-bit 摇杆典型范围约 600..3500，中位约 2048
    val = (raw - 2048.0) / 1450.0
    return max(-1.0, min(1.0, val))


SWITCH_PRO_NEUTRAL_RUMBLE = bytes((0x00, 0x01, 0x40, 0x40))


def encode_switch_hd_rumble(amplitude: float, *, high_freq: float = 320.0, low_freq: float = 160.0) -> bytes:
    """Encode a 4-byte Switch Pro HD Rumble block (Nintendo / Linux hid-nintendo spec)."""
    amp = max(0.0, min(1.0, float(amplitude)))
    if amp < 0.015:
        return SWITCH_PRO_NEUTRAL_RUMBLE
    hf_hz = max(82.0, min(1253.0, float(high_freq)))
    lf_hz = max(41.0, min(626.0, float(low_freq)))
    hf_enc = max(0, min(0x7F, int(round(math.log2(hf_hz / 10.0) * 32.0)) - 0x60)) * 4
    lf_enc = max(0, min(0x7F, int(round(math.log2(lf_hz / 10.0) * 32.0)) - 0x40))
    if amp > 0.23:
        enc_amp = int(round(math.log2(amp * 8.7) * 32.0))
    elif amp > 0.12:
        enc_amp = int(round(math.log2(amp * 17.0) * 16.0))
    else:
        enc_amp = int(round((amp / 0.12) * 16.0))
    enc_amp = max(0, min(0x64, enc_amp))
    hf_amp = min(0xC8, enc_amp * 2)
    lf_amp = (enc_amp // 2) + 0x40
    b0 = hf_enc & 0xFF
    b1 = (hf_amp & 0xFE) | ((hf_enc >> 8) & 0x01)
    b2 = lf_enc | ((enc_amp & 0x01) << 7)
    b3 = lf_amp & 0xFF
    return bytes((b0, b1, b2, b3))


def supports_native_hid(vid: int, pid: int) -> bool:
    """判断该 VID/PID 是否具备原生 HID 报文解析器。"""
    if vid == SONY_VID and (pid in DUALSENSE_PIDS or pid in DUALSHOCK4_PIDS):
        return True
    if vid == NINTENDO_VID and pid in SWITCH_PRO_PIDS:
        return True
    return False


# DualSense 输入报告模式。bt-simple 是「玩一会儿后按键全失效、只剩左摇杆」的根因：
# 蓝牙链路回落到 0x01 简化报告，而 Windows 仍按 78B 缓冲返回、尾部补零，
# 旧代码把 0x01 一律当 USB 64B 完整报告解析，摇杆偏移恰好一致、按钮却全错位。
REPORT_MODE_USB_FULL = "usb-full"
REPORT_MODE_BT_FULL = "bt-full"
REPORT_MODE_BT_SIMPLE = "bt-simple"

# 链路保活与主动恢复的节流：保活包是**零强度** output report，不产生任何震动。
KEEPALIVE_INTERVAL = 8.0
RECOVERY_COOLDOWN = 2.0


def bt_simple_hint(data: bytes) -> bool | None:
    """从 0x01 帧内容推断是否为蓝牙简化报告；无法判断返回 None。

    USB 完整报告尾部有触控板状态与电量字节：无触摸时 data[33] 的 bit7 恒为 1，
    data[53] 的电量/状态字节也几乎不可能为 0。蓝牙简化报告只有前 10 字节有效，
    Windows 按报告描述符的最大长度补齐后尾部整段为 0 —— 这与「长度」无关，
    是内容特征，因此可以在纯解析函数里兜底判定。
    """
    if len(data) < 12 or data[0] != 0x01:
        return None
    checked = False
    if len(data) >= 41:
        checked = True
        if any(b != 0 for b in data[33:41]):
            return False
    if len(data) > 53:
        checked = True
        if data[53] != 0:
            return False
    return True if checked else None


def parse_dualsense_report(
    data: bytes, *, name: str = "DualSense 无线控制器", bt_simple: bool | None = None
) -> tuple[Reading, int | None] | None:
    """解析 DualSense 输入报文，返回 (Reading, battery_percent_or_None)。

    USB 与蓝牙**共用 report id 0x01 但字节布局完全不同**，且蓝牙还有两种模式：

    ============  ======  =========  ==========  ==========  =============
    模式          长度    摇杆       按钮        扳机        其它
    ============  ======  =========  ==========  ==========  =============
    USB 0x01      64B     [1..4]     [8..10]     [5..6]      触控板/电量
    BT 0x31 完整  78B     [2..5]     [9..11]     [6..7]      触控板/电量
    BT 0x01 简化  78B     [1..4]     [5..7]      [8..9]      无
    ============  ======  =========  ==========  ==========  =============

    Windows HID 的 ReadFile 按报告描述符声明的最大长度返回（蓝牙 78 字节），
    尾部补零，因此「BT 0x01 简化」和「USB 0x01」都满足 len(data) >= 12，
    **不能靠长度区分**。判定优先级：调用方显式 bt_simple（依据报告历史 /
    InputReportByteLength / 设备路径）> 报文内容启发式（尾部整段补零）>
    短包保守回退。解析结果会在 Reading.report_mode 标出模式，供界面诊断。
    """
    if len(data) < 10:
        return None
    report_id = data[0]
    battery: int | None = None
    report_mode = ""

    touch_active = False
    touch_x = 0.0
    touch_y = 0.0
    touch_id = 0
    touch2_active = False

    # 蓝牙简化报告：显式指定，或用内容启发式（0x01 且尾部补零），
    # 或短包（旧蓝牙 basic report，仅 10 字节有效）。
    # 摇杆偏移与 USB 一致，但按钮/扳机整体互换 —— 误判会让按键全失效而摇杆还能动。
    if bt_simple is None and report_id == 0x01:
        bt_simple = bt_simple_hint(data)
    is_bt_simple = report_id == 0x01 and (
        bt_simple is True or (bt_simple is None and len(data) < 12)
    )

    if is_bt_simple:
        report_mode = REPORT_MODE_BT_SIMPLE
        lx = _norm_u8_axis(data[1])
        ly = _norm_u8_axis(data[2], invert_y=True)
        rx = _norm_u8_axis(data[3])
        ry = _norm_u8_axis(data[4], invert_y=True)
        b0, b1, b2 = data[5], data[6], data[7]
        l2 = data[8] / 255.0
        r2 = data[9] / 255.0
        # 简化报告不含触控板 / 电量数据，尾部补零绝不能当触控点解析。
    elif report_id == 0x01 and len(data) >= 12 and bt_simple is not True:
        # USB 64-byte full report
        report_mode = REPORT_MODE_USB_FULL
        lx = _norm_u8_axis(data[1])
        ly = _norm_u8_axis(data[2], invert_y=True)
        rx = _norm_u8_axis(data[3])
        ry = _norm_u8_axis(data[4], invert_y=True)
        l2 = data[5] / 255.0
        r2 = data[6] / 255.0
        b0, b1, b2 = data[8], data[9], data[10]
        if len(data) >= 41:
            touch_active = (data[33] & 0x80) == 0
            touch_id = data[33] & 0x7F
            tx_raw = data[34] | ((data[35] & 0x0F) << 8)
            ty_raw = (data[35] >> 4) | (data[36] << 4)
            touch_x = max(0.0, min(1.0, tx_raw / 1919.0))
            touch_y = max(0.0, min(1.0, ty_raw / 1079.0))
            touch2_active = (data[37] & 0x80) == 0
        if len(data) > 53:
            battery = min(100, (data[53] & 0x0F) * 10 + 5)
    elif report_id == 0x31 and len(data) >= 12:
        # Bluetooth 78-byte full report (payload starts at byte 2)
        report_mode = REPORT_MODE_BT_FULL
        lx = _norm_u8_axis(data[2])
        ly = _norm_u8_axis(data[3], invert_y=True)
        rx = _norm_u8_axis(data[4])
        ry = _norm_u8_axis(data[5], invert_y=True)
        l2 = data[6] / 255.0
        r2 = data[7] / 255.0
        b0, b1, b2 = data[9], data[10], data[11]
        if len(data) >= 42:
            touch_active = (data[34] & 0x80) == 0
            touch_id = data[34] & 0x7F
            tx_raw = data[35] | ((data[36] & 0x0F) << 8)
            ty_raw = (data[36] >> 4) | (data[37] << 4)
            touch_x = max(0.0, min(1.0, tx_raw / 1919.0))
            touch_y = max(0.0, min(1.0, ty_raw / 1079.0))
            touch2_active = (data[38] & 0x80) == 0
        if len(data) > 54:
            battery = min(100, (data[54] & 0x0F) * 10 + 5)
    else:
        return None

    pressed: set[Button] = set(_HAT_MAP.get(b0 & 0x0F, ()))
    if b0 & 0x10:
        pressed.add(Button.WEST)   # □
    if b0 & 0x20:
        pressed.add(Button.SOUTH)  # ×
    if b0 & 0x40:
        pressed.add(Button.EAST)   # ○
    if b0 & 0x80:
        pressed.add(Button.NORTH)  # △

    if b1 & 0x01:
        pressed.add(Button.L1)
    if b1 & 0x02:
        pressed.add(Button.R1)
    if b1 & 0x04:
        pressed.add(Button.L2)
    if b1 & 0x08:
        pressed.add(Button.R2)
    if b1 & 0x10:
        pressed.add(Button.BACK)   # Create
    if b1 & 0x20:
        pressed.add(Button.START)  # Options
    if b1 & 0x40:
        pressed.add(Button.L3)
    if b1 & 0x80:
        pressed.add(Button.R3)

    if b2 & 0x01:
        pressed.add(Button.GUIDE)     # PS
    if b2 & 0x02:
        pressed.add(Button.TOUCHPAD)  # Touchpad click
    if b2 & 0x04:
        pressed.add(Button.SHARE)     # Mute

    return (
        Reading(
            connected=True,
            name=name,
            kind=Kind.PLAYSTATION,
            pressed=frozenset(pressed),
            left_x=lx,
            left_y=ly,
            right_x=rx,
            right_y=ry,
            left_trigger=l2,
            right_trigger=r2,
            touch_active=touch_active,
            touch_x=touch_x,
            touch_y=touch_y,
            touch_id=touch_id,
            touch2_active=touch2_active,
            report_mode=report_mode,
        ),
        battery,
    )


def parse_dualshock4_report(data: bytes, *, name: str = "DualShock 4 无线控制器") -> tuple[Reading, int | None] | None:
    """解析 Sony DualShock 4 USB (0x01) 或蓝牙 (0x11) 输入报文。"""
    if len(data) < 10:
        return None
    report_id = data[0]
    offset = 0
    if report_id == 0x01:
        offset = 1
    elif report_id == 0x11 and len(data) >= 12:
        offset = 3
    else:
        return None

    lx = _norm_u8_axis(data[offset])
    ly = _norm_u8_axis(data[offset + 1], invert_y=True)
    rx = _norm_u8_axis(data[offset + 2])
    ry = _norm_u8_axis(data[offset + 3], invert_y=True)
    b0 = data[offset + 4]
    b1 = data[offset + 5]
    b2 = data[offset + 6]
    l2 = data[offset + 7] / 255.0
    r2 = data[offset + 8] / 255.0

    battery: int | None = None
    bat_idx = offset + 29
    if len(data) > bat_idx:
        battery = min(100, (data[bat_idx] & 0x0F) * 10 + 5)

    pressed: set[Button] = set(_HAT_MAP.get(b0 & 0x0F, ()))
    if b0 & 0x10:
        pressed.add(Button.WEST)
    if b0 & 0x20:
        pressed.add(Button.SOUTH)
    if b0 & 0x40:
        pressed.add(Button.EAST)
    if b0 & 0x80:
        pressed.add(Button.NORTH)
    if b1 & 0x01:
        pressed.add(Button.L1)
    if b1 & 0x02:
        pressed.add(Button.R1)
    if b1 & 0x04:
        pressed.add(Button.L2)
    if b1 & 0x08:
        pressed.add(Button.R2)
    if b1 & 0x10:
        pressed.add(Button.BACK)
    if b1 & 0x20:
        pressed.add(Button.START)
    if b1 & 0x40:
        pressed.add(Button.L3)
    if b1 & 0x80:
        pressed.add(Button.R3)
    if b2 & 0x01:
        pressed.add(Button.GUIDE)
    if b2 & 0x02:
        pressed.add(Button.TOUCHPAD)

    touch_active = False
    touch_x = 0.0
    touch_y = 0.0
    touch_id = 0
    touch2_active = False
    t_off = offset + 34
    if len(data) >= t_off + 8:
        touch_active = (data[t_off] & 0x80) == 0
        touch_id = data[t_off] & 0x7F
        tx_raw = data[t_off + 1] | ((data[t_off + 2] & 0x0F) << 8)
        ty_raw = (data[t_off + 2] >> 4) | (data[t_off + 3] << 4)
        touch_x = max(0.0, min(1.0, tx_raw / 1919.0))
        touch_y = max(0.0, min(1.0, ty_raw / 941.0))
        touch2_active = (data[t_off + 4] & 0x80) == 0

    return (
        Reading(
            connected=True,
            name=name,
            kind=Kind.PLAYSTATION,
            pressed=frozenset(pressed),
            left_x=lx,
            left_y=ly,
            right_x=rx,
            right_y=ry,
            left_trigger=l2,
            right_trigger=r2,
            touch_active=touch_active,
            touch_x=touch_x,
            touch_y=touch_y,
            touch_id=touch_id,
            touch2_active=touch2_active,
        ),
        battery,
    )


def parse_switch_pro_report(data: bytes, *, name: str = "Switch Pro 控制器") -> tuple[Reading, int | None] | None:
    """解析 Nintendo Switch Pro 完整模式 (0x30) 或简洁 HID 模式 (0x3F) 报文。"""
    if len(data) < 12:
        return None
    report_id = data[0]

    if report_id == 0x30 and len(data) >= 12:
        # Standard full report: byte 2 = battery/conn, bytes 3..5 = buttons, bytes 6..11 = 12-bit sticks
        bat_level = (data[2] >> 5) & 0x07
        battery = min(100, int(round(bat_level * 25)))
        right_b, shared_b, left_b = data[3], data[4], data[5]
        pressed: set[Button] = set()
        if right_b & 0x01:
            pressed.add(Button.WEST)   # Y
        if right_b & 0x02:
            pressed.add(Button.NORTH)  # X
        if right_b & 0x04:
            pressed.add(Button.SOUTH)  # B
        if right_b & 0x08:
            pressed.add(Button.EAST)   # A
        if right_b & 0x40:
            pressed.add(Button.R1)     # R
        if right_b & 0x80:
            pressed.add(Button.R2)     # ZR

        if shared_b & 0x01:
            pressed.add(Button.BACK)   # -
        if shared_b & 0x02:
            pressed.add(Button.START)  # +
        if shared_b & 0x04:
            pressed.add(Button.R3)
        if shared_b & 0x08:
            pressed.add(Button.L3)
        if shared_b & 0x10:
            pressed.add(Button.GUIDE)  # Home
        if shared_b & 0x20:
            pressed.add(Button.SHARE)  # Capture

        if left_b & 0x01:
            pressed.add(Button.DPAD_DOWN)
        if left_b & 0x02:
            pressed.add(Button.DPAD_UP)
        if left_b & 0x04:
            pressed.add(Button.DPAD_RIGHT)
        if left_b & 0x08:
            pressed.add(Button.DPAD_LEFT)
        if left_b & 0x40:
            pressed.add(Button.L1)     # L
        if left_b & 0x80:
            pressed.add(Button.L2)     # ZL

        lx_raw = data[6] | ((data[7] & 0x0F) << 8)
        ly_raw = (data[7] >> 4) | (data[8] << 4)
        rx_raw = data[9] | ((data[10] & 0x0F) << 8)
        ry_raw = (data[10] >> 4) | (data[11] << 4)
        return (
            Reading(
                connected=True,
                name=name,
                kind=Kind.SWITCH,
                pressed=frozenset(pressed),
                left_x=_norm_12bit_axis(lx_raw),
                left_y=_norm_12bit_axis(ly_raw),
                right_x=_norm_12bit_axis(rx_raw),
                right_y=_norm_12bit_axis(ry_raw),
                left_trigger=1.0 if Button.L2 in pressed else 0.0,
                right_trigger=1.0 if Button.R2 in pressed else 0.0,
            ),
            battery,
        )

    if report_id == 0x3F and len(data) >= 12:
        # Simple HID report (default over BT before subcommand 0x03)
        b1, b2, hat = data[1], data[2], data[3] & 0x0F
        pressed = set(_HAT_MAP.get(hat, ()))
        if b1 & 0x01:
            pressed.add(Button.SOUTH)  # B
        if b1 & 0x02:
            pressed.add(Button.EAST)   # A
        if b1 & 0x04:
            pressed.add(Button.WEST)   # Y
        if b1 & 0x08:
            pressed.add(Button.NORTH)  # X
        if b1 & 0x10:
            pressed.add(Button.L1)
        if b1 & 0x20:
            pressed.add(Button.R1)
        if b1 & 0x40:
            pressed.add(Button.L2)
        if b1 & 0x80:
            pressed.add(Button.R2)
        if b2 & 0x01:
            pressed.add(Button.BACK)
        if b2 & 0x02:
            pressed.add(Button.START)
        if b2 & 0x04:
            pressed.add(Button.L3)
        if b2 & 0x08:
            pressed.add(Button.R3)
        if b2 & 0x10:
            pressed.add(Button.GUIDE)
        if b2 & 0x20:
            pressed.add(Button.SHARE)

        lx_u16 = int.from_bytes(data[4:6], "little")
        ly_u16 = int.from_bytes(data[6:8], "little")
        rx_u16 = int.from_bytes(data[8:10], "little")
        ry_u16 = int.from_bytes(data[10:12], "little")
        return (
            Reading(
                connected=True,
                name=name,
                kind=Kind.SWITCH,
                pressed=frozenset(pressed),
                left_x=max(-1.0, min(1.0, (lx_u16 - 32768.0) / 32767.0)),
                left_y=max(-1.0, min(1.0, -(ly_u16 - 32768.0) / 32767.0)),
                right_x=max(-1.0, min(1.0, (rx_u16 - 32768.0) / 32767.0)),
                right_y=max(-1.0, min(1.0, -(ry_u16 - 32768.0) / 32767.0)),
                left_trigger=1.0 if Button.L2 in pressed else 0.0,
                right_trigger=1.0 if Button.R2 in pressed else 0.0,
            ),
            None,
        )

    return None


def parse_hid_report(
    vid: int, pid: int, data: bytes, *, name: str = "", bt_simple: bool | None = None
) -> tuple[Reading, int | None] | None:
    """按 VID/PID 分发到对应厂商原生 HID 解析器。

    bt_simple 只对 DualSense 有意义：由读取器依据设备路径 / 最近报告 id
    判定当前 0x01 帧是蓝牙简化报告还是 USB 完整报告（两者布局不同）。
    """
    if vid == SONY_VID and pid in DUALSENSE_PIDS:
        return parse_dualsense_report(
            data, name=name or "DualSense 无线控制器", bt_simple=bt_simple
        )
    if vid == SONY_VID and pid in DUALSHOCK4_PIDS:
        return parse_dualshock4_report(data, name=name or "DualShock 4 无线控制器")
    if vid == NINTENDO_VID and pid in SWITCH_PRO_PIDS:
        return parse_switch_pro_report(data, name=name or "Switch Pro 控制器")
    return None


class NativeHidReader:
    """Windows 原生 HID 异步读取器，后台持续缓存最新帧，断连自动安全关闭。"""

    def __init__(
        self,
        path: str,
        vid: int,
        pid: int,
        name: str,
        *,
        input_len: int = 0,
        output_len: int = 0,
        kernel32=None,
        hid=None,
        get_last_error=None,
    ) -> None:
        self.path = path
        self.vid = vid
        self.pid = pid
        self.name = name
        self.transport = "hid"
        self.battery: int | None = None
        self.connected = False
        self._lock = threading.Lock()
        self._handle_lock = threading.Lock()
        self._io_idle = threading.Condition(self._handle_lock)
        self._active_ops = 0
        self._closing = False
        self._reading = Reading(connected=False, name=name)
        self._stop = threading.Event()
        self._handle = None
        self._thread: threading.Thread | None = None
        self._pkt_counter = 0
        # 数据帧诊断：句柄打开成功只说明设备在线，能否读到可解析的报文是另一回事。
        self.frames_received = 0
        self.last_report_id = 0
        self.unsupported_reports: dict[int, int] = {}
        # 只读诊断：区分「设备完全不发数据」与「发了但格式不认识」。
        # read_attempts=ReadFile 调用数；read_timeouts=120ms 超时或 0 字节；
        # handshake_results=Switch 握手三条命令的写入结果（None=未发送）。
        self.read_attempts = 0
        self.read_timeouts = 0
        self.handshake_results: dict[str, bool] = {}
        # 最后一帧有效输入的时间戳（单调时钟）。read() 据此判断状态是否过期。
        self._last_valid_at = 0.0
        # DualSense 报告模式跟踪。蓝牙 input_len=78B、USB=64B；一旦见过 0x31
        # 完整报告，后续 0x01 就一定是「回落」到简化报告，不会再是 USB 布局。
        self.input_len = int(input_len or 0)
        self.output_len = output_len
        self._output_lock = threading.RLock()
        self._writable = True
        self._last_switch_rumble: bytes | None = None
        self._last_switch_rumble_at = 0.0
        self.report_mode = ""
        self.recovery_attempts = 0
        self.keepalives_sent = 0
        self._seen_bt_full = False
        self._last_recovery_at = 0.0
        self._last_keepalive_at = 0.0
        self._bluetooth_path = any(
            token in path.lower() for token in ("bth", "bluetooth", "bthport")
        )
        self._kernel32 = kernel32
        self._hid = hid
        self._get_last_error = get_last_error or ctypes.get_last_error

    @property
    def _is_dualsense(self) -> bool:
        return self.vid == SONY_VID and self.pid in DUALSENSE_PIDS

    def _k32(self):
        return self._kernel32 if self._kernel32 is not None else _get_kernel32()

    def _hid_dll(self):
        return self._hid if self._hid is not None else _get_hid()

    def _acquire_handle(self):
        with self._handle_lock:
            if self._closing or self._handle is None:
                return None
            self._active_ops += 1
            return self._handle

    def _release_handle(self) -> None:
        with self._handle_lock:
            if self._active_ops > 0:
                self._active_ops -= 1
            if self._active_ops == 0:
                self._io_idle.notify_all()

    def start(self) -> bool:
        if (sys.platform != "win32" and self._kernel32 is None) or not self.path:
            return False
        kernel32 = self._k32()
        if kernel32 is None:
            return False
        writable = True
        handle = kernel32.CreateFileW(
            self.path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            None,
        )
        if handle in (None, 0, INVALID_HANDLE_VALUE):
            # 某些蓝牙设备只允许只读打开
            writable = False
            handle = kernel32.CreateFileW(
                self.path,
                GENERIC_READ,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                FILE_FLAG_OVERLAPPED,
                None,
            )
        if handle in (None, 0, INVALID_HANDLE_VALUE):
            return False
        self._writable = writable
        with self._handle_lock:
            self._handle = handle
            self._closing = False
        self._stop.clear()
        # 重连后重新计数，避免沿用上一次连接的帧数掩盖「这次一帧都没读到」。
        with self._lock:
            self.frames_received = 0
            self.last_report_id = 0
            self.unsupported_reports.clear()
            self.read_attempts = 0
            self.read_timeouts = 0
            self.handshake_results.clear()
            self._last_valid_at = 0.0
            self._reading = Reading(connected=False, name=self.name)
            self.report_mode = ""
            self.recovery_attempts = 0
            self.keepalives_sent = 0
            self._seen_bt_full = False
            self._last_recovery_at = 0.0
            self._last_keepalive_at = 0.0
        self.connected = True
        self._init_device(handle)
        self._thread = threading.Thread(
            target=self._loop, name=f"hid-{self.vid:04x}-{self.pid:04x}", daemon=True
        )
        self._thread.start()
        return True

    def _request_full_report(self, handle) -> bool:
        """读一次 Feature Report 0x05，触发蓝牙 DualSense 切回完整 0x31 报文。

        这是纯 HID 标准读取，不写入任何马达/扳机状态；回落时重复请求即可，
        不需要重新打开句柄。返回值只表示 Win32 调用是否成功（部分蓝牙栈会
        返回失败但设备仍已切换，故调用方不据此判定结果）。
        """
        hid = self._hid_dll()
        if hid is None or handle in (None, 0, INVALID_HANDLE_VALUE):
            return False
        try:
            buf = ctypes.create_string_buffer(41)
            buf[0] = b"\x05"
            return bool(hid.HidD_GetFeature(handle, buf, len(buf)))
        except OSError:
            return False

    def _init_device(self, handle) -> None:
        """按设备协议做轻量级标准初始化（无副作用）。"""
        try:
            if self._is_dualsense:
                self._request_full_report(handle)
            elif self.vid == NINTENDO_VID and self.pid in SWITCH_PRO_PIDS:
                # USB Switch Pro 握手并切到标准 0x30 报文，蓝牙忽略写失败即可。
                # 部分 Windows HID 驱动要求写入缓冲不小于 OutputReportByteLength，
                # 短包会被静默丢弃导致设备一直停在 0x3F / 非标准报告上，
                # 因此短包失败后再补一次 64 字节对齐包。
                results = {"80-02": bool(self._write_switch_cmd(handle, bytes([0x80, 0x02])))}
                time.sleep(0.02)
                results["80-04"] = bool(self._write_switch_cmd(handle, bytes([0x80, 0x04])))
                time.sleep(0.02)
                pkt_len = self.output_len if self.output_len >= 12 else 64
                pkt = bytearray(pkt_len)
                pkt[0] = 0x01
                pkt[1] = self._next_pkt()
                pkt[2:6] = SWITCH_PRO_NEUTRAL_RUMBLE
                pkt[6:10] = SWITCH_PRO_NEUTRAL_RUMBLE
                pkt[10] = 0x03
                pkt[11] = 0x30
                results["03-30"] = bool(self._write_raw(handle, bytes(pkt)))
                time.sleep(0.015)
                # Enable Switch Pro HD Rumble (subcommand 0x48 = 0x01).
                vib = bytearray(pkt_len)
                vib[0] = 0x01
                vib[1] = self._next_pkt()
                vib[2:6] = SWITCH_PRO_NEUTRAL_RUMBLE
                vib[6:10] = SWITCH_PRO_NEUTRAL_RUMBLE
                vib[10] = 0x48
                vib[11] = 0x01
                results["48-01"] = bool(self._write_raw(handle, bytes(vib)))
                # 诊断字段与 diag_snapshot() 并发读写：写入必须在锁内完成，
                # 否则快照里的 dict(self.handshake_results) 可能撞上
                # 「dictionary changed size during iteration」。
                with self._lock:
                    self.handshake_results.update(results)
        except OSError:
            pass

    def _next_pkt(self) -> int:
        val = self._pkt_counter & 0x0F
        self._pkt_counter += 1
        return val

    def _write_raw(self, handle, payload: bytes) -> bool:
        try:
            kernel32 = self._k32()
            if kernel32 is None or handle in (None, 0, INVALID_HANDLE_VALUE):
                return False
            event = kernel32.CreateEventW(None, True, False, None)
            if not event:
                return False
            try:
                buf = ctypes.create_string_buffer(payload, len(payload))
                ov = OVERLAPPED(hEvent=event)
                written = wintypes.DWORD(0)
                ok = kernel32.WriteFile(
                    handle,
                    buf,
                    len(payload),
                    ctypes.byref(written),
                    ctypes.byref(ov),
                )
                if not ok:
                    if self._get_last_error() != ERROR_IO_PENDING:
                        return False
                    wait = kernel32.WaitForSingleObject(event, 80)
                    if wait == WAIT_OBJECT_0:
                        return bool(
                            kernel32.GetOverlappedResult(
                                handle, ctypes.byref(ov), ctypes.byref(written), False
                            )
                        )
                    # 超时后取消并等待异步 I/O 终态，确保内核不再访问 OVERLAPPED / 缓冲区 / 事件
                    kernel32.CancelIoEx(handle, ctypes.byref(ov))
                    completed = bool(
                        kernel32.GetOverlappedResult(
                            handle, ctypes.byref(ov), ctypes.byref(written), True
                        )
                    )
                    return completed
                return True
            finally:
                kernel32.CloseHandle(event)
        except OSError:
            return False

    def _write_switch_cmd(self, handle, payload: bytes) -> bool:
        """Switch Pro 握手：先按协议短包，失败再补 64 字节对齐包。"""
        if self._write_raw(handle, payload):
            return True
        padded = bytearray(64)
        padded[: len(payload)] = payload
        return self._write_raw(handle, bytes(padded))

    @property
    def usb_feedback_ready(self):
        return (self.connected and self.vid == SONY_VID and self.pid == 0x0CE6
                and self.transport == "hid-usb" and self.report_mode == REPORT_MODE_USB_FULL
                and self.input_len == 64 and self.output_len == 48 and not self._bluetooth_path)

    @property
    def switch_feedback_ready(self) -> bool:
        if not (self.connected and self.vid == NINTENDO_VID and self.pid in SWITCH_PRO_PIDS):
            return False
        if not self._writable:
            return False
        if "48-01" in self.handshake_results and not self.handshake_results["48-01"]:
            return False
        return True

    @property
    def feedback_ready(self) -> bool:
        return bool(self.usb_feedback_ready or self.switch_feedback_ready)

    @property
    def feedback_kind(self) -> str:
        if self.usb_feedback_ready:
            return "dualsense"
        if self.switch_feedback_ready:
            return "switch_pro"
        return ""

    @property
    def feedback_name(self) -> str:
        if self.usb_feedback_ready:
            return self.name or "USB DualSense"
        if self.switch_feedback_ready:
            return self.name or "Switch Pro 控制器"
        return self.name or ""

    @property
    def supports_hd_audio(self) -> bool:
        return bool(self.usb_feedback_ready)

    @property
    def supports_triggers(self) -> bool:
        return bool(self.usb_feedback_ready)

    def write_feedback(self, packet):
        with self._output_lock:
            if not self.usb_feedback_ready or len(packet) != 48 or packet[0] != 2:
                return False
            handle = self._acquire_handle()
            if handle is None:
                return False
            try:
                return self._write_raw(handle, packet)
            finally:
                self._release_handle()

    def write_switch_rumble(self, left: float, right: float) -> bool:
        """Send a Switch Pro HD Rumble report (0x10) scaled from Mixer [0..0.45] levels."""
        with self._output_lock:
            if not self.switch_feedback_ready:
                self._last_switch_rumble = None
                return False
            # Mixer peaks at ~0.45; map cleanly into [0..0.85] safe LRA range.
            l_amp = min(0.85, max(0.0, float(left)) / 0.45 * 0.85) if left > 0.0 else 0.0
            r_amp = min(0.85, max(0.0, float(right)) / 0.45 * 0.85) if right > 0.0 else 0.0
            rumble_bytes = (
                encode_switch_hd_rumble(l_amp, high_freq=280.0, low_freq=140.0)
                + encode_switch_hd_rumble(r_amp, high_freq=340.0, low_freq=170.0)
            )
            now = time.monotonic()
            neutral = SWITCH_PRO_NEUTRAL_RUMBLE + SWITCH_PRO_NEUTRAL_RUMBLE
            if rumble_bytes == self._last_switch_rumble:
                if rumble_bytes == neutral or (now - self._last_switch_rumble_at) < 0.15:
                    return True
            handle = self._acquire_handle()
            if handle is None:
                self._last_switch_rumble = None
                return False
            try:
                pkt_len = self.output_len if self.output_len >= 10 else (64 if self.transport == "hid-usb" else 49)
                pkt = bytearray(pkt_len)
                pkt[0] = 0x10
                pkt[1] = self._next_pkt()
                pkt[2:10] = rumble_bytes
                ok = self._write_raw(handle, bytes(pkt))
                if ok:
                    self._last_switch_rumble = rumble_bytes
                    self._last_switch_rumble_at = now
                else:
                    self._last_switch_rumble = None
                return ok
            finally:
                self._release_handle()

    def write_output(self, state) -> bool:
        if self.usb_feedback_ready:
            return self.write_feedback(state.encode())
        if self.switch_feedback_ready:
            return self.write_switch_rumble(state.left, state.right)
        return False

    def rumble(self, strength: float = 0.45, duration: float = 0.22) -> bool:
        """向 DualSense USB 或 Switch Pro 发送一次轻柔震动脉冲。"""
        if not self.connected or self.usb_feedback_ready:
            return False
        if self.switch_feedback_ready:
            level = max(0.0, min(0.45, float(strength) * 0.45))
            ok = self.write_switch_rumble(level, level)
            if ok and level > 0.0:
                def _stop_switch() -> None:
                    time.sleep(max(0.05, min(0.8, duration)))
                    self.write_switch_rumble(0.0, 0.0)
                threading.Thread(target=_stop_switch, daemon=True).start()
            return ok
        if self.vid == SONY_VID and self.pid in DUALSENSE_PIDS:
            level = max(0, min(255, int(strength * 180)))
            pkt = bytearray(48)
            pkt[0] = 0x02
            pkt[1] = 0x03  # enable compatible rumble motors
            pkt[3] = level
            pkt[4] = level
            handle = self._acquire_handle()
            if handle is None:
                return False
            try:
                ok = self._write_raw(handle, bytes(pkt))
            finally:
                self._release_handle()
            if ok:
                def _stop_motor() -> None:
                    time.sleep(max(0.05, min(0.8, duration)))
                    stop_handle = self._acquire_handle()
                    if stop_handle is None:
                        return
                    try:
                        off = bytearray(48)
                        off[0] = 0x02
                        off[1] = 0x03
                        self._write_raw(stop_handle, bytes(off))
                    finally:
                        self._release_handle()

                threading.Thread(target=_stop_motor, daemon=True).start()
            return ok
        return False

    def feedback(
        self,
        rumble: float = 0.0,
        *,
        trigger_strength: float = 0.0,
        trigger_frequency: int = 40,
        trigger: str = "both",
        duration: float = 0.22,
        trigger_ramp: bool = False,
        high: float | None = None,
        low: float | None = None,
        auto_off: bool = True,
    ) -> bool:
        """发送一次 DualSense 触觉反馈（手柄震动 + 自适应扳机震动）。

        USB 走 output report 0x02；蓝牙走 0x31 + CRC32。duration 后自动发关闭包，
        避免扳机震动/马达持续运行。仅 DualSense 有效，其它手柄返回 False。
        high/low 可分别控制高频/低频马达，用来做下沉感与步伐感；
        trigger_ramp 让扳机强度随行程线性递增（捕捉昆虫）。
        """
        from .haptics import build_bt_report, build_usb_report

        if not self.connected or self.usb_feedback_ready:
            return False
        if self.vid != SONY_VID or self.pid not in DUALSENSE_PIDS:
            return False
        high = rumble if high is None else high
        low = rumble if low is None else low
        if high <= 0.0 and low <= 0.0 and trigger_strength <= 0.0:
            return False

        handle = self._acquire_handle()
        if handle is None:
            return False
        try:
            usb = build_usb_report(
                rumble,
                trigger_strength=trigger_strength,
                trigger_frequency=trigger_frequency,
                trigger=trigger,
                trigger_ramp=trigger_ramp,
                high=high,
                low=low,
            )
            payload = self._to_output_bytes(usb)
            ok = self._write_raw(handle, payload)
        finally:
            self._release_handle()

        if ok and auto_off and (high > 0.0 or low > 0.0 or trigger_strength > 0.0):
            def _stop() -> None:
                time.sleep(max(0.02, min(1.0, duration)))
                stop_handle = self._acquire_handle()
                if stop_handle is None:
                    return
                try:
                    off = build_usb_report(0.0, trigger_strength=0.0)
                    self._write_raw(stop_handle, self._to_output_bytes(off))
                finally:
                    self._release_handle()

            threading.Thread(target=_stop, daemon=True).start()
        return ok

    def clear_feedback(self) -> bool:
        """立即关闭 DualSense 马达与自适应扳机效果。"""
        from .haptics import build_usb_report

        if self.usb_feedback_ready or not self.connected or self.vid != SONY_VID or self.pid not in DUALSENSE_PIDS:
            return False
        handle = self._acquire_handle()
        if handle is None:
            return False
        try:
            off = build_usb_report(0.0, trigger_strength=0.0)
            return self._write_raw(handle, self._to_output_bytes(off))
        finally:
            self._release_handle()

    def _to_output_bytes(self, usb_report: bytes) -> bytes:
        """按传输方式把 48 字节 USB 报告转成实际写入的字节。"""
        from .haptics import build_bt_report

        if self.transport == "hid-bt":
            return build_bt_report(usb_report[1:48])
        return usb_report

    def _bt_simple_expected(self, rid: int) -> bool | None:
        """告诉解析器当前 0x01 帧是否应按蓝牙简化报告解析。

        True  = 明确是蓝牙回落（见过 0x31 / 78B 输入报告长度 / 蓝牙设备路径）
        None  = 交给解析器的内容启发式（USB 完整报告会判为 False）
        """
        if rid != 0x01 or not self._is_dualsense:
            return None
        if self._seen_bt_full or self.input_len > 64 or self._bluetooth_path:
            return True
        return None

    def _recover_full_report(self) -> None:
        """检测到蓝牙简化报告时节流地重新请求完整 0x31 模式。"""
        now = time.monotonic()
        if self._last_recovery_at and now - self._last_recovery_at < RECOVERY_COOLDOWN:
            return
        self._last_recovery_at = now
        self.recovery_attempts += 1
        handle = self._acquire_handle()
        if handle is None:
            return
        try:
            self._request_full_report(handle)
        finally:
            self._release_handle()

    def _maybe_keepalive(self) -> None:
        """蓝牙 DualSense 周期性零强度保活，减少链路回落到 0x01 简化报告。

        发送的是 build_usb_report(0.0, trigger_strength=0.0)：flags=0、马达=0、
        自适应扳机块为 disengage(0x05)，**不含任何震动或阻力**，与已停用的
        自动触觉反馈无关。仅用于让 HID 输出通道保持活跃，USB 设备不发送。
        """
        if not self._is_dualsense or self.transport != "hid-bt":
            return
        now = time.monotonic()
        if self._last_keepalive_at and now - self._last_keepalive_at < KEEPALIVE_INTERVAL:
            return
        self._last_keepalive_at = now
        handle = self._acquire_handle()
        if handle is None:
            return
        try:
            from .haptics import build_usb_report

            off = build_usb_report(0.0, trigger_strength=0.0)
            if self._write_raw(handle, self._to_output_bytes(off)):
                self.keepalives_sent += 1
        finally:
            self._release_handle()

    def _handle_frame(self, raw: bytes) -> None:
        """处理一帧原生 HID 输入（同步；供 _loop 与回归测试共用）。"""
        if not raw:
            return
        rid = int(raw[0])
        parsed = parse_hid_report(
            self.vid,
            self.pid,
            raw,
            name=self.name,
            bt_simple=self._bt_simple_expected(rid),
        )
        recover = False
        with self._lock:
            if parsed is not None:
                reading, battery = parsed
                mode = reading.report_mode or ""
                if rid in (0x31, 0x11):
                    self.transport = "hid-bt"
                    self._seen_bt_full = True
                elif rid == 0x01:
                    # 蓝牙简化模式同样要按 hid-bt 发 output report，否则
                    # 少了 0x31 头与 CRC32，保活 / 恢复包设备根本不认。
                    self.transport = "hid-bt" if mode == REPORT_MODE_BT_SIMPLE else "hid-usb"
                elif rid == 0x30:
                    self.transport = "hid-usb"
                self.frames_received += 1
                self.last_report_id = rid
                reading.data_ok = True
                reading.frames = self.frames_received
                reading.last_report_id = f"0x{rid:02X}"
                if mode:
                    self.report_mode = mode
                reading.report_mode = self.report_mode
                self._reading = reading
                # 记录有效帧时刻：read() 用它在输入停滞时释放旧按键（H2）。
                self._last_valid_at = time.monotonic()
                if battery is not None:
                    self.battery = battery
                recover = mode == REPORT_MODE_BT_SIMPLE and self._is_dualsense
            else:
                # 设备在线但报告格式不被解析（蓝牙 Pro / 新型号协议），
                # 记下报文 ID，界面可直接告诉用户「卡在哪一帧」。
                self.last_report_id = rid
                self.unsupported_reports[rid] = self.unsupported_reports.get(rid, 0) + 1
        if recover:
            self._recover_full_report()

    def _loop(self) -> None:
        kernel32 = self._k32()
        if kernel32 is None:
            self.connected = False
            return
        event = kernel32.CreateEventW(None, True, False, None)
        if not event:
            self.connected = False
            return
        buf = ctypes.create_string_buffer(128)
        try:
            while not self._stop.is_set():
                self._maybe_keepalive()
                handle = self._acquire_handle()
                if handle is None:
                    break
                try:
                    kernel32.ResetEvent(event)
                    ov = OVERLAPPED(hEvent=event)
                    read_bytes = wintypes.DWORD(0)
                    # 诊断计数与 diag_snapshot() 并发读写，统一持锁递增。
                    with self._lock:
                        self.read_attempts += 1
                    ok = kernel32.ReadFile(
                        handle,
                        buf,
                        len(buf),
                        ctypes.byref(read_bytes),
                        ctypes.byref(ov),
                    )
                    if not ok:
                        err = self._get_last_error()
                        if err == ERROR_IO_PENDING:
                            wait = kernel32.WaitForSingleObject(event, 120)
                            if wait == WAIT_OBJECT_0:
                                if not kernel32.GetOverlappedResult(
                                    handle, ctypes.byref(ov), ctypes.byref(read_bytes), False
                                ):
                                    self.connected = False
                                    break
                            else:
                                # 超时或取消：先 CancelIoEx，再阻塞等待 I/O 终态，避免提前复用/释放资源
                                with self._lock:
                                    self.read_timeouts += 1
                                kernel32.CancelIoEx(handle, ctypes.byref(ov))
                                completed = bool(
                                    kernel32.GetOverlappedResult(
                                        handle, ctypes.byref(ov), ctypes.byref(read_bytes), True
                                    )
                                )
                                if not completed:
                                    cancel_err = self._get_last_error()
                                    if self._stop.is_set():
                                        break
                                    if cancel_err == ERROR_OPERATION_ABORTED:
                                        continue
                                    self.connected = False
                                    break
                        else:
                            self.connected = False
                            break
                    if read_bytes.value <= 0:
                        with self._lock:
                            self.read_timeouts += 1
                        continue
                    raw = buf.raw[: read_bytes.value]
                finally:
                    self._release_handle()

                self._handle_frame(raw)
        finally:
            kernel32.CloseHandle(event)

    def _kind(self):
        if self.vid == SONY_VID:
            return Kind.PLAYSTATION
        if self.vid == NINTENDO_VID:
            return Kind.SWITCH
        return Kind.GENERIC

    def _neutral_reading(self, *, frames: int) -> Reading:
        """构造安全中立帧：保持设备在线，但无任何按键 / 轴输入。

        用于在「句柄在线但输入已过期或未解析出任何帧」时替代最后一份有效状态，
        避免旧按键被无限期保留造成持续移动 / 卡键（H2）。connected 保持 True
        是为了不让 daemon 误判断连而整帧丢弃；data_ok=False 让诊断如实反映。
        """
        return Reading(
            connected=True,
            data_ok=False,
            frames=frames,
            last_report_id=f"0x{self.last_report_id:02X}" if self.last_report_id else "",
            name=self.name,
            kind=self._kind(),
            report_mode=self.report_mode,
        )

    def diag_snapshot(self) -> dict[str, object]:
        """只读诊断快照：线程安全地取出「为什么读不到帧」的计数与结果。"""
        with self._lock:
            attempts = self.read_attempts
            timeouts = self.read_timeouts
            unsupported = dict(self.unsupported_reports)
            handshake = dict(self.handshake_results)
        return {
            "hid_read_attempts": attempts,
            "hid_read_timeouts": timeouts,
            "hid_unsupported": ", ".join(
                f"0x{rid:02X}×{count}" for rid, count in sorted(unsupported.items())
            ),
            "hid_handshake": ", ".join(
                f"{name}:{'ok' if ok else 'fail'}" for name, ok in sorted(handshake.items())
            ),
        }

    def read(self) -> Reading:
        with self._lock:
            if not self.connected:
                return Reading(connected=False)
            if self.frames_received == 0:
                # 句柄在线但一帧都没解析出来，不能再报「断连」：daemon 会因
                # connected=False 整帧丢弃输入并清空状态，形成永久静默。
                return self._neutral_reading(frames=0)
            # 有过有效帧，但距最后一帧已超过有效期 → 旧按键/摇杆必须释放。
            stale = (
                self._last_valid_at > 0.0
                and time.monotonic() - self._last_valid_at >= HID_INPUT_STALE_SECONDS
            )
            if stale:
                return self._neutral_reading(frames=self.frames_received)
            return self._reading

    def close(self) -> None:
        self._stop.set()
        with self._handle_lock:
            self._closing = True
            self.connected = False
            handle = self._handle
            thread = self._thread
        kernel32 = self._k32()
        if handle is not None and kernel32 is not None:
            try:
                kernel32.CancelIoEx(handle, None)
            except OSError:
                pass
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=2.0)
        handle_to_close = None
        with self._handle_lock:
            deadline = time.monotonic() + 2.0
            while self._active_ops > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._io_idle.wait(timeout=remaining)
            if self._active_ops == 0 and self._handle is not None:
                handle_to_close = self._handle
                self._handle = None
        if handle_to_close is not None and kernel32 is not None:
            try:
                kernel32.CloseHandle(handle_to_close)
            except OSError:
                pass
