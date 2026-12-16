"""多协议原生手柄发现与读取。

三条原生 Windows 通道协同，插上即自动识别（免 Steam / 免 DS4Windows）：
1. XInput（xinput1_4.dll）：Xbox 全系与 XInput 模式国产手柄，支持电量与震动；
2. 原生 HID（hid.dll + setupapi.dll + HidP_GetCaps）：按 UsagePage=0x01 / Usage=0x04|0x05
   精准定位手柄集合，直连 DualSense、DualShock 4、Switch Pro（USB 与蓝牙均支持）；
3. WinMM（winmm.dll joyGetPosEx）：兼容传统 DirectInput 手柄。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes

from .hid_native import NativeHidReader, supports_native_hid
from .model import Button, Device, Kind, Reading
from .profiles import MICROSOFT_VID, NINTENDO_VID, SONY_VID, classify_detail

MAX_CONTROLLERS = 4
HIDP_STATUS_SUCCESS = 0x00110000


class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wintypes.WORD),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


class XINPUT_VIBRATION(ctypes.Structure):
    _fields_ = [
        ("wLeftMotorSpeed", wintypes.WORD),
        ("wRightMotorSpeed", wintypes.WORD),
    ]


class XINPUT_BATTERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BatteryType", ctypes.c_ubyte),
        ("BatteryLevel", ctypes.c_ubyte),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class JOYINFOEX(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("dwXpos", wintypes.DWORD),
        ("dwYpos", wintypes.DWORD),
        ("dwZpos", wintypes.DWORD),
        ("dwRpos", wintypes.DWORD),
        ("dwUpos", wintypes.DWORD),
        ("dwVpos", wintypes.DWORD),
        ("dwButtons", wintypes.DWORD),
        ("dwButtonNumber", wintypes.DWORD),
        ("dwPOV", wintypes.DWORD),
        ("dwReserved1", wintypes.DWORD),
        ("dwReserved2", wintypes.DWORD),
    ]


class JOYCAPSW(ctypes.Structure):
    """WinMM joyGetDevCapsW 的能力结构（只列到 WinMM 实际保证的字段）。"""

    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("szPname", wintypes.WCHAR * 32),
        ("wXmin", wintypes.UINT),
        ("wXmax", wintypes.UINT),
        ("wYmin", wintypes.UINT),
        ("wYmax", wintypes.UINT),
        ("wZmin", wintypes.UINT),
        ("wZmax", wintypes.UINT),
        ("wNumButtons", wintypes.UINT),
        ("wPeriodMin", wintypes.UINT),
        ("wPeriodMax", wintypes.UINT),
        ("wRmin", wintypes.UINT),
        ("wRmax", wintypes.UINT),
        ("wUmin", wintypes.UINT),
        ("wUmax", wintypes.UINT),
        ("wVmin", wintypes.UINT),
        ("wVmax", wintypes.UINT),
        ("wCaps", wintypes.UINT),
        ("wMaxAxes", wintypes.UINT),
        ("wNumAxes", wintypes.UINT),
        ("wMaxButtons", wintypes.UINT),
        ("szRegKey", wintypes.WCHAR * 32),
        ("szOEMVxD", wintypes.WCHAR * 260),
        ("ProductGuid", GUID),
        ("ManufacturerGuid", GUID),
    ]


JOYCAPS_HASZ = 0x0001
JOYCAPS_HASR = 0x0004
JOYCAPS_HASU = 0x0008
JOYCAPS_HASV = 0x0010
JOYCAPS_HASPOV = 0x0020


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


BUTTON_BITS = (
    (0x0001, Button.DPAD_UP),
    (0x0002, Button.DPAD_DOWN),
    (0x0004, Button.DPAD_LEFT),
    (0x0008, Button.DPAD_RIGHT),
    (0x0010, Button.START),
    (0x0020, Button.BACK),
    (0x0040, Button.L3),
    (0x0080, Button.R3),
    (0x0100, Button.L1),
    (0x0200, Button.R1),
    (0x1000, Button.SOUTH),
    (0x2000, Button.EAST),
    (0x4000, Button.WEST),
    (0x8000, Button.NORTH),
)


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    ]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
SPDRP_DEVICEDESC = 0x00000000
SPDRP_FRIENDLYNAME = 0x0000000C
FILE_SHARE_READ = 0x01
FILE_SHARE_WRITE = 0x02
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
JOY_RETURNALL = 0x000000FF

PAD_KEYWORDS = (
    "xbox", "dualsense", "dualshock", "playstation", "switch", "joy-con",
    "pro controller", "gamepad", "controller", "手柄", "8bitdo", "betop",
    "beitong", "北通", "gamesir", "盖世小鸡", "flydigi", "飞智", "direwolf",
    "vader", "apex", "bigbigwon", "墨将", "gulikit", "谷粒", "machenike",
    "雷神", "mobapad", "魔派", "hori", "powera", "easysmx", "iine", "pxn",
    "wireless controller",
)

KNOWN_PAD_VIDS = frozenset({SONY_VID, NINTENDO_VID, MICROSOFT_VID})


def _load_xinput():
    if sys.platform != "win32":
        return None
    for name in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            dll = ctypes.WinDLL(name)
        except OSError:
            continue
        dll.XInputGetState.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_STATE)]
        dll.XInputGetState.restype = wintypes.DWORD
        if hasattr(dll, "XInputSetState"):
            dll.XInputSetState.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_VIBRATION)]
            dll.XInputSetState.restype = wintypes.DWORD
        if hasattr(dll, "XInputGetBatteryInformation"):
            dll.XInputGetBatteryInformation.argtypes = [
                wintypes.DWORD, ctypes.c_ubyte, ctypes.POINTER(XINPUT_BATTERY_INFORMATION)
            ]
            dll.XInputGetBatteryInformation.restype = wintypes.DWORD
        return dll
    return None


def _load_winmm():
    if sys.platform != "win32":
        return None
    try:
        dll = ctypes.WinDLL("winmm")
        dll.joyGetNumDevs.argtypes = []
        dll.joyGetNumDevs.restype = wintypes.UINT
        dll.joyGetPosEx.argtypes = [wintypes.UINT, ctypes.POINTER(JOYINFOEX)]
        dll.joyGetPosEx.restype = wintypes.DWORD
        dll.joyGetDevCapsW.argtypes = [wintypes.UINT, ctypes.POINTER(JOYCAPSW), wintypes.UINT]
        dll.joyGetDevCapsW.restype = wintypes.DWORD
        return dll
    except OSError:
        return None


XINPUT = _load_xinput()
WINMM = _load_winmm()


def _hid_guid() -> GUID | None:
    if sys.platform != "win32":
        return None
    try:
        hid = ctypes.WinDLL("hid")
        guid = GUID()
        hid.HidD_GetHidGuid(ctypes.byref(guid))
        return guid
    except OSError:
        return None


def _read_hid_meta(path: str) -> dict | None:
    """以只读元数据模式 (dwDesiredAccess=0) 查询 HID VID/PID、产品名与 UsagePage/Usage。"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hid = ctypes.WinDLL("hid", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]

    handle = kernel32.CreateFileW(
        path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None,
    )
    if handle in (None, INVALID_HANDLE_VALUE, ctypes.c_void_p(-1).value):
        return None
    try:
        attrs = HIDD_ATTRIBUTES(Size=ctypes.sizeof(HIDD_ATTRIBUTES))
        if not hid.HidD_GetAttributes(wintypes.HANDLE(handle), ctypes.byref(attrs)):
            return None

        pbuf = ctypes.create_unicode_buffer(256)
        product = ""
        if hid.HidD_GetProductString(wintypes.HANDLE(handle), pbuf, ctypes.sizeof(pbuf)):
            product = pbuf.value.strip("\x00 ").strip()

        mbuf = ctypes.create_unicode_buffer(256)
        manufacturer = ""
        if hid.HidD_GetManufacturerString(wintypes.HANDLE(handle), mbuf, ctypes.sizeof(mbuf)):
            manufacturer = mbuf.value.strip("\x00 ").strip()

        sbuf = ctypes.create_unicode_buffer(256)
        serial = ""
        if hasattr(hid, "HidD_GetSerialNumberString"):
            hid.HidD_GetSerialNumberString.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
            hid.HidD_GetSerialNumberString.restype = wintypes.BOOL
            if hid.HidD_GetSerialNumberString(wintypes.HANDLE(handle), sbuf, ctypes.sizeof(sbuf)):
                serial = sbuf.value.strip("\x00 ").strip()

        usage_page = 0
        usage = 0
        input_len = output_len = 0
        pp = ctypes.c_void_p()
        if hid.HidD_GetPreparsedData(wintypes.HANDLE(handle), ctypes.byref(pp)):
            try:
                caps = HIDP_CAPS()
                if hid.HidP_GetCaps(pp, ctypes.byref(caps)) == HIDP_STATUS_SUCCESS:
                    usage_page = int(caps.UsagePage)
                    usage = int(caps.Usage)
                    input_len = int(caps.InputReportByteLength)
                    output_len = int(caps.OutputReportByteLength)
            finally:
                hid.HidD_FreePreparsedData(pp)

        full_name = product
        if manufacturer and product and manufacturer.lower() not in product.lower():
            if any(k in manufacturer.lower() for k in ("flydigi", "gamesir", "betop", "beitong", "8bitdo", "gulikit", "bigbig", "machenike", "mobapad")):
                full_name = f"{manufacturer} {product}"

        return {
            "vid": int(attrs.VendorID),
            "pid": int(attrs.ProductID),
            "product": full_name or manufacturer,
            "manufacturer": manufacturer,
            "serial": serial,
            "usage_page": usage_page,
            "usage": usage,
            "input_len": input_len,
            "output_len": output_len,
            "path": path,
        }
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def list_hid_pads() -> list[dict]:
    """枚举当前在线的 HID 游戏控制器设备（优先筛选 UsagePage=0x01, Usage=0x04/0x05）。"""
    guid = _hid_guid()
    if guid is None:
        return []
    try:
        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    except OSError:
        return []
    setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    handle = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if handle in (None, INVALID_HANDLE_VALUE, ctypes.c_void_p(-1).value):
        return []

    found: list[dict] = []
    seen_paths: set[str] = set()
    cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
    try:
        index = 0
        while index < 512:
            data = SP_DEVICE_INTERFACE_DATA()
            data.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                wintypes.HANDLE(handle), None, ctypes.byref(guid), index, ctypes.byref(data)
            ):
                break
            index += 1
            required = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                wintypes.HANDLE(handle), ctypes.byref(data), None, 0,
                ctypes.byref(required), None,
            )
            if required.value < 8:
                continue
            buffer = ctypes.create_string_buffer(required.value)
            ctypes.memmove(buffer, ctypes.byref(wintypes.DWORD(cb_detail)), 4)
            devinfo = SP_DEVINFO_DATA(cbSize=ctypes.sizeof(SP_DEVINFO_DATA))
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                wintypes.HANDLE(handle), ctypes.byref(data), buffer, required.value,
                ctypes.byref(required), ctypes.byref(devinfo),
            ):
                continue
            # DevicePath 从缓冲区偏移 4 字节处开始（UTF-16LE NUL 结尾完整路径）
            path = ctypes.wstring_at(ctypes.addressof(buffer) + 4)
            if not path or path.lower() in seen_paths:
                continue
            seen_paths.add(path.lower())

            meta = _read_hid_meta(path)
            if meta is None:
                continue
            is_gamepad_usage = meta["usage_page"] == 0x01 and meta["usage"] in (0x04, 0x05)
            if not is_gamepad_usage:
                # 忽略耳机音量键、鼠标/键盘子集合、厂商配置通道，避免误抓非手柄句柄
                continue
            # 若 HID ProductString 缺失或仅为通用 XInput 描述，尝试补查注册表 FriendlyName
            if not meta["product"] or "xinput" in meta["product"].lower() or "hid-compliant" in meta["product"].lower():
                for prop in (SPDRP_FRIENDLYNAME, SPDRP_DEVICEDESC):
                    pbuf = ctypes.create_unicode_buffer(256)
                    if setupapi.SetupDiGetDeviceRegistryPropertyW(
                        wintypes.HANDLE(handle), ctypes.byref(devinfo), prop,
                        None, pbuf, ctypes.sizeof(pbuf), None,
                    ):
                        val = pbuf.value.strip()
                        if val and "hid-compliant" not in val.lower() and "符合 hid" not in val.lower():
                            meta["product"] = val
                            break
            found.append(meta)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(wintypes.HANDLE(handle))
    return found


class XInputBackend:
    """读取 XInput 槽位状态，并支持标准电量查询与震动反馈。"""

    BATTERY_CACHE_SECONDS = 5.0

    def __init__(self) -> None:
        self.dll = XINPUT
        self.available = self.dll is not None
        # XInputGetState 成功只说明槽位存在；dwPacketNumber 是否变化才能区分
        # 「真实手柄在动」与「Steam Input / reWASD 造出的虚拟设备占着槽位」。
        self._packets: dict[int, int] = {}
        self._activity: dict[int, int] = {}
        self._battery_cache: dict[int, tuple[float, int | None]] = {}
        self._rumbling: set[int] = set()
        self._rumble_gen: dict[int, int] = {}
        self._rumble_lock = threading.Lock()

    def state(self, index: int) -> XINPUT_STATE | None:
        if not self.available:
            return None
        state = XINPUT_STATE()
        if self.dll.XInputGetState(index, ctypes.byref(state)) != 0:
            self._packets.pop(index, None)
            self._battery_cache.pop(index, None)
            self._rumbling.discard(index)
            return None
        packet = int(state.dwPacketNumber)
        previous = self._packets.get(index)
        if previous is not None and packet != previous:
            self._activity[index] = self._activity.get(index, 0) + 1
        self._packets[index] = packet
        return state

    def activity(self, index: int) -> int:
        """该槽位自启动以来出现过的状态变化次数（0 = 从未动过，疑似虚拟设备）。"""
        return int(self._activity.get(index, 0))

    def battery(self, index: int) -> int | None:
        if not self.available or not hasattr(self.dll, "XInputGetBatteryInformation"):
            return None
        now = time.monotonic()
        cached = self._battery_cache.get(index)
        if cached is not None and now - cached[0] < self.BATTERY_CACHE_SECONDS:
            return cached[1]
        info = XINPUT_BATTERY_INFORMATION()
        level: int | None = None
        if self.dll.XInputGetBatteryInformation(index, 0, ctypes.byref(info)) == 0:
            if info.BatteryType == 1:
                level = 100
            elif info.BatteryType in (2, 3):
                level = {0: 10, 1: 35, 2: 70, 3: 100}.get(info.BatteryLevel)
        self._battery_cache[index] = (now, level)
        return level

    def set_motors(self, index: int, left: float, right: float) -> bool:
        """直接设置左右马达持续转速 [0.0..1.0]（无定时线程，供触觉引擎高频驱动）。"""
        if not self.available or not hasattr(self.dll, "XInputSetState"):
            return False
        l_speed = max(0, min(65535, int(round(max(0.0, min(1.0, float(left))) * 65535))))
        r_speed = max(0, min(65535, int(round(max(0.0, min(1.0, float(right))) * 65535))))
        with self._rumble_lock:
            self._rumble_gen[index] = self._rumble_gen.get(index, 0) + 1
            vib = XINPUT_VIBRATION(wLeftMotorSpeed=l_speed, wRightMotorSpeed=r_speed)
            ok = self.dll.XInputSetState(index, ctypes.byref(vib)) == 0
            if ok:
                if l_speed or r_speed:
                    self._rumbling.add(index)
                else:
                    self._rumbling.discard(index)
            elif l_speed or r_speed:
                # 写入非零失败时保持原状态；写入零失败时绝不清除 _rumbling，留待后续重试。
                pass
            return ok

    def stop_rumble(self, index: int, *, force: bool = False, retries: int = 3) -> bool:
        if not self.available or not hasattr(self.dll, "XInputSetState"):
            return False
        with self._rumble_lock:
            if not force and index not in self._rumbling:
                return True
            self._rumble_gen[index] = self._rumble_gen.get(index, 0) + 1
            zero = XINPUT_VIBRATION(0, 0)
            ok = False
            attempts = max(1, int(retries))
            for attempt in range(attempts):
                if self.dll.XInputSetState(index, ctypes.byref(zero)) == 0:
                    ok = True
                    break
                if attempt + 1 < attempts:
                    time.sleep(0.005)
            if ok:
                self._rumbling.discard(index)
            return ok

    def rumble(self, index: int, strength: float = 0.45, duration: float = 0.22) -> bool:
        if not self.available or not hasattr(self.dll, "XInputSetState"):
            return False
        speed = max(0, min(65535, int(strength * 65535)))
        if speed == 0:
            return self.stop_rumble(index, force=True)
        with self._rumble_lock:
            vib = XINPUT_VIBRATION(wLeftMotorSpeed=speed, wRightMotorSpeed=int(speed * 0.7))
            if self.dll.XInputSetState(index, ctypes.byref(vib)) != 0:
                return False
            gen = self._rumble_gen.get(index, 0) + 1
            self._rumble_gen[index] = gen
            self._rumbling.add(index)

        def _stop() -> None:
            time.sleep(max(0.05, min(0.8, duration)))
            with self._rumble_lock:
                if self._rumble_gen.get(index) != gen:
                    return
                zero = XINPUT_VIBRATION(0, 0)
                for attempt in range(3):
                    if self.dll.XInputSetState(index, ctypes.byref(zero)) == 0:
                        self._rumbling.discard(index)
                        return
                    if attempt < 2:
                        time.sleep(0.005)

        threading.Thread(target=_stop, daemon=True).start()
        return True

    def read(self, index: int, *, device: Device | None = None) -> Reading:
        state = self.state(index)
        if state is None:
            return Reading(connected=False)
        pad = state.Gamepad
        pressed = frozenset(button for bit, button in BUTTON_BITS if pad.wButtons & bit)
        return Reading(
            connected=True,
            name=device.name if device else "XInput 手柄",
            kind=device.kind if device else Kind.XBOX,
            pressed=pressed,
            left_x=max(-1.0, min(1.0, pad.sThumbLX / 32767.0)),
            left_y=max(-1.0, min(1.0, pad.sThumbLY / 32767.0)),
            right_x=max(-1.0, min(1.0, pad.sThumbRX / 32767.0)),
            right_y=max(-1.0, min(1.0, pad.sThumbRY / 32767.0)),
            left_trigger=pad.bLeftTrigger / 255.0,
            right_trigger=pad.bRightTrigger / 255.0,
            activity=self.activity(index),
        )


class WinMMBackend:
    """DirectInput / 传统 USB 手柄回退通道（Windows 标准 winmm.dll）。"""

    _WINMM_BUTTONS = (
        (0x0001, Button.SOUTH),
        (0x0002, Button.EAST),
        (0x0004, Button.WEST),
        (0x0008, Button.NORTH),
        (0x0010, Button.L1),
        (0x0020, Button.R1),
        (0x0040, Button.BACK),
        (0x0080, Button.START),
        (0x0100, Button.L3),
        (0x0200, Button.R3),
    )

    def __init__(self) -> None:
        self.dll = WINMM
        self.available = self.dll is not None

    def device_count(self) -> int:
        """WinMM 自己报告的设备数；不受 XInput 的四槽上限约束。"""
        if not self.available or not hasattr(self.dll, "joyGetNumDevs"):
            return MAX_CONTROLLERS
        try:
            return max(0, int(self.dll.joyGetNumDevs()))
        except (OSError, ValueError, TypeError):
            return MAX_CONTROLLERS

    def caps(self, index: int) -> JOYCAPSW | None:
        if not self.available or not hasattr(self.dll, "joyGetDevCapsW"):
            return None
        if index >= self.device_count():
            return None
        info = JOYCAPSW()
        try:
            if self.dll.joyGetDevCapsW(index, ctypes.byref(info), ctypes.sizeof(info)) != 0:
                return None
        except (OSError, ValueError, TypeError):
            return None
        return info

    @staticmethod
    def _axis(value: int, low: int, high: int) -> float:
        if high <= low:
            return 0.0
        center = (low + high) / 2
        half = max(1.0, (high - low) / 2)
        return max(-1.0, min(1.0, (float(value) - center) / half))

    @staticmethod
    def _trigger(value: int, low: int, high: int) -> float:
        if high <= low:
            return 0.0
        return max(0.0, min(1.0, (float(value) - low) / (high - low)))

    def probe(self, index: int) -> JOYINFOEX | None:
        if not self.available:
            return None
        if index >= self.device_count():
            return None
        info = JOYINFOEX(dwSize=ctypes.sizeof(JOYINFOEX), dwFlags=JOY_RETURNALL)
        if self.dll.joyGetPosEx(index, ctypes.byref(info)) != 0:
            return None
        return info

    def read(self, index: int, *, device: Device | None = None) -> Reading:
        info = self.probe(index)
        if info is None:
            return Reading(connected=False)
        caps = self.caps(index)
        pressed = {btn for bit, btn in self._WINMM_BUTTONS if info.dwButtons & bit}
        pov = info.dwPOV
        if caps is not None and not caps.wCaps & JOYCAPS_HASPOV:
            pov = 0xFFFF
        if pov != 0xFFFF and pov <= 36000:
            sector = int(((pov + 2250) % 36000) // 4500)
            if sector in (7, 0, 1):
                pressed.add(Button.DPAD_UP)
            if sector in (1, 2, 3):
                pressed.add(Button.DPAD_RIGHT)
            if sector in (3, 4, 5):
                pressed.add(Button.DPAD_DOWN)
            if sector in (5, 6, 7):
                pressed.add(Button.DPAD_LEFT)
        wx0, wx1 = (32767, 32768) if caps is None else (caps.wXmin, caps.wXmax)
        wy0, wy1 = (32767, 32768) if caps is None else (caps.wYmin, caps.wYmax)
        wr0, wr1 = (32767, 32768) if caps is None else (caps.wRmin, caps.wRmax)
        wu0, wu1 = (32767, 32768) if caps is None else (caps.wUmin, caps.wUmax)
        wz0, wz1 = (0, 255) if caps is None else (caps.wZmin, caps.wZmax)
        has_r = caps is None or bool(caps.wCaps & JOYCAPS_HASR)
        has_u = caps is None or bool(caps.wCaps & JOYCAPS_HASU)
        has_z = caps is None or bool(caps.wCaps & JOYCAPS_HASZ)
        return Reading(
            connected=True,
            name=device.name if device else "DirectInput 手柄",
            kind=device.kind if device else Kind.XBOX,
            pressed=frozenset(pressed),
            left_x=self._axis(info.dwXpos, wx0, wx1),
            left_y=-self._axis(info.dwYpos, wy0, wy1),
            right_x=self._axis(info.dwRpos, wr0, wr1) if has_r else 0.0,
            right_y=-self._axis(info.dwUpos, wu0, wu1) if has_u else 0.0,
            left_trigger=self._trigger(info.dwZpos, wz0, wz1) if has_z else 0.0,
            right_trigger=0.0,  # WinMM 没有独立的右扳机轴，绝不把 Z 反向当满量程。
        )


def _rank(pad: dict) -> int:
    """Sony / Nintendo 设备优先配对，其次国产 / 第三方。"""
    return 0 if int(pad.get("vid", 0) or 0) in (SONY_VID, NINTENDO_VID) else 1


def pair_slots(slots: list[int], pads: list[dict]) -> dict[int, dict]:
    """把 HID 设备信息配到 XInput 槽位上，返回 {槽位: 设备信息}。"""
    pairs: dict[int, dict] = {}
    taken: set[int] = set()
    for slot in slots:
        if slot < len(pads) and int(pads[slot].get("vid", 0) or 0):
            pairs[slot] = pads[slot]
            taken.add(slot)
    rest = [pad for index, pad in enumerate(pads) if index not in taken]
    rest.sort(key=_rank)
    for slot in slots:
        if slot in pairs:
            continue
        if rest:
            pairs[slot] = rest.pop(0)
    return pairs


def _hid_physical_key(pad: dict) -> str | None:
    """提取能唯一标识同一物理 HID 设备的键；无可靠标识时返回 None，避免误去重。"""
    vid = int(pad.get("vid", 0) or 0)
    pid = int(pad.get("pid", 0) or 0)
    serial = str(pad.get("serial", "") or "").strip().lower()
    if serial:
        return f"serial:{vid:04X}:{pid:04X}:{serial}"
    instance_id = str(pad.get("instance_id", "") or "").strip().lower()
    if instance_id:
        return f"inst:{instance_id}"
    path = str(pad.get("path", "") or "").strip().lower()
    if path:
        return f"path:{path}"
    return None


def _copy_hid_diag(dev: Device, reader) -> None:
    """把读取器的只读诊断计数同步到设备，供 UI 定位「已连接但零帧」。"""
    snapshot = getattr(reader, "diag_snapshot", None)
    if not callable(snapshot):
        return
    for key, value in snapshot().items():
        setattr(dev, key, value)


def _device_identity(source: object) -> tuple[str, object] | None:
    """可验证的设备身份：USB VID/PID、HID 路径或 WinMM ProductGuid。"""
    if source is None:
        return None
    if hasattr(source, "vid") and hasattr(source, "pid"):
        vid = int(getattr(source, "vid", 0) or 0)
        pid = int(getattr(source, "pid", 0) or 0)
        if vid and pid:
            return ("vidpid", (vid, pid))
        path = str(getattr(source, "path", "") or "")
        if path:
            return ("hidpath", path.lower())
    if isinstance(source, dict):
        vid = int(source.get("vid", 0) or 0)
        pid = int(source.get("pid", 0) or 0)
        if vid and pid:
            return ("vidpid", (vid, pid))
        path = str(source.get("path", "") or "")
        if path:
            return ("hidpath", path.lower())
        product = str(source.get("product", "") or "")
        if product:
            return ("product", product)
    if isinstance(source, JOYCAPSW):
        guid = (
            int(source.ProductGuid.Data1),
            int(source.ProductGuid.Data2),
            int(source.ProductGuid.Data3),
            bytes(source.ProductGuid.Data4),
        )
        if any(guid[:3]) or any(guid[3]):
            return ("winmmguid", guid)
        name = str(source.szPname or "")
        if name:
            return ("product", name)
    return None


def discover(
    backend: XInputBackend | None = None,
    *,
    hid_pads: list[dict] | None = None,
    include_native_hid: bool = True,
) -> list[Device]:
    """列出所有在线手柄（XInput + 原生 HID DualSense / DS4 / Switch Pro）。"""
    backend = backend or XInputBackend()
    slots = [index for index in range(MAX_CONTROLLERS) if backend.state(index) is not None]
    pads = list_hid_pads() if hid_pads is None else list(hid_pads)
    devices: list[Device] = []
    used_physical_keys: set[str] = set()

    if slots:
        # XInput 槽位只优先匹配非原生 HID 设备，或与槽位对齐的设备
        xinput_candidates = [p for p in pads if not supports_native_hid(int(p.get("vid", 0) or 0), int(p.get("pid", 0) or 0))]
        pool = xinput_candidates if len(xinput_candidates) >= len(slots) else pads
        pairs = pair_slots(slots, pool)
        for index in slots:
            info = pairs.get(index, {})
            vid = int(info.get("vid", 0) or 0)
            pid = int(info.get("pid", 0) or 0)
            product = str(info.get("product", "") or "")
            path = str(info.get("path", "") or "")
            serial = str(info.get("serial", "") or "")
            kind, name, vendor, domestic = classify_detail(vid, pid, product)
            battery = backend.battery(index) if hasattr(backend, "battery") else None
            activity = getattr(backend, "activity", None)
            devices.append(
                Device(
                    index=index,
                    kind=kind,
                    name=name,
                    vendor=vendor,
                    domestic=domestic,
                    vid=vid,
                    pid=pid,
                    transport="xinput",
                    path=path,
                    serial=serial,
                    battery=battery,
                    native_hid=False,
                    activity=int(activity(index)) if callable(activity) else 0,
                )
            )
            phys_key = _hid_physical_key(info)
            if phys_key:
                used_physical_keys.add(phys_key)

    if include_native_hid:
        native_idx = 0
        seen_physical_keys: set[str] = set()
        for pad in pads:
            vid = int(pad.get("vid", 0) or 0)
            pid = int(pad.get("pid", 0) or 0)
            path = str(pad.get("path", "") or "")
            serial = str(pad.get("serial", "") or "")
            if not supports_native_hid(vid, pid):
                continue
            phys_key = _hid_physical_key(pad)
            if phys_key is not None:
                if phys_key in used_physical_keys or phys_key in seen_physical_keys:
                    continue
                seen_physical_keys.add(phys_key)
            kind, name, vendor, domestic = classify_detail(vid, pid, str(pad.get("product", "") or ""))
            devices.append(
                Device(
                    index=native_idx,
                    kind=kind,
                    name=name,
                    vendor=vendor,
                    domestic=domestic,
                    vid=vid,
                    pid=pid,
                    transport="hid",
                    path=path,
                    serial=serial,
                    native_hid=True,
                    input_len=int(pad.get("input_len", 0) or 0),
                    output_len=int(pad.get("output_len", 0) or 0),
                    hid_usage="0x{:02X}/0x{:02X}".format(
                        int(pad.get("usage_page", 0) or 0),
                        int(pad.get("usage", 0) or 0),
                    ),
                )
            )
            native_idx += 1

    return devices


def _xinput_motor_scale(level: float) -> float:
    """将 Mixer [0..0.45] 输出映射到 ERM 偏心马达 [0..1.0]，带启转补偿与底噪死区。"""
    val = max(0.0, float(level))
    if val < 0.015:
        return 0.0
    norm = min(1.0, val / 0.45)
    return min(1.0, 0.12 + 0.88 * norm)


class XInputFeedbackAdapter:
    """把 XInput 手柄（Xbox / 盖世小鸡 / 飞智 / 北通等）适配为 FeedbackService 输出端。"""

    feedback_kind = "xinput"
    supports_hd_audio = False
    supports_triggers = False

    def __init__(self, xinput: XInputBackend, index: int, name: str = "") -> None:
        self._xinput = xinput
        self.index = int(index)
        self.name = str(name or "")
        self.path = f"xinput:{self.index}"
        self.connected = True
        self._last_motors: tuple[int, int] | None = None
        self._last_send_at = 0.0

    @property
    def feedback_name(self) -> str:
        return self.name or f"XInput 手柄 #{self.index + 1}"

    @property
    def feedback_ready(self) -> bool:
        return bool(self.connected and getattr(self._xinput, "available", False))

    @property
    def usb_feedback_ready(self) -> bool:
        return self.feedback_ready

    def write_output(self, state) -> bool:
        if not self.feedback_ready:
            self._last_motors = None
            return False
        left = _xinput_motor_scale(getattr(state, "left", 0.0))
        right = _xinput_motor_scale(getattr(state, "right", 0.0))
        l_speed = max(0, min(65535, int(round(left * 65535))))
        r_speed = max(0, min(65535, int(round(right * 65535))))
        target = (l_speed, r_speed)
        now = time.monotonic()
        prev = self._last_motors
        if prev is not None:
            if target == prev:
                return True
            # On active motors, coalesce tiny <2% fluctuations within 30 ms so wireless
            # 2.4 GHz dongles (GameSir / Xbox) never see redundant 100 Hz IOCTL storms,
            # while transitions to or from zero always take effect immediately.
            both_active = (target != (0, 0)) and (prev != (0, 0))
            if both_active and max(abs(l_speed - prev[0]), abs(r_speed - prev[1])) < 1310 and (now - self._last_send_at) < 0.03:
                return True
        set_motors = getattr(self._xinput, "set_motors", None)
        if callable(set_motors):
            ok = bool(set_motors(self.index, left, right))
        else:
            ok = bool(self._xinput.rumble(self.index, max(left, right), 0.12))
        if ok:
            self._last_motors = target
            self._last_send_at = now
        else:
            self._last_motors = None
        return ok


class GamepadManager:
    """统一管理 XInput、原生 HID（DualSense/DS4/Switch Pro）与 WinMM 回退读取。"""

    def __init__(self, xinput: XInputBackend | None = None, winmm: WinMMBackend | None = None) -> None:
        self.xinput = xinput or XInputBackend()
        self.winmm = winmm or WinMMBackend()
        self._hid_readers: dict[str, NativeHidReader] = {}
        self._xinput_adapters: dict[int, XInputFeedbackAdapter] = {}
        self._lock = threading.RLock()

    def scan(self, pads: list[dict] | None = None) -> list[Device]:
        """扫描在线设备。

        pads 由后台监控线程在锁外预枚举后传入；此时跳过 SetupAPI 全量枚举，
        避免每 1.2s 一次的慢速 CreateFileW / HidD_* 阻塞 120Hz 主循环。
        不传时保持原有同步行为（界面「重新扫描」、后台线程缺席时的兜底）。
        """
        with self._lock:
            if pads is None:
                pads = list_hid_pads()
            devices = discover(self.xinput, hid_pads=pads)
            active_paths: set[str] = set()
            active_xinput_slots: set[int] = set()

            for dev in devices:
                if not dev.native_hid and dev.transport == "xinput":
                    active_xinput_slots.add(dev.index)
                    adapter = self._xinput_adapters.get(dev.index)
                    if adapter is not None:
                        adapter.name = dev.name
                        adapter.connected = True
                    activity = getattr(self.xinput, "activity", None)
                    dev.activity = int(activity(dev.index)) if callable(activity) else 0
                    continue
                if dev.native_hid and dev.path:
                    active_paths.add(dev.path)
                    reader = self._hid_readers.get(dev.path)
                    if reader is None or not reader.connected:
                        if reader is not None:
                            reader.close()
                            self._hid_readers.pop(dev.path, None)
                        reader = NativeHidReader(
                            dev.path, dev.vid, dev.pid, dev.name, input_len=dev.input_len,
                            output_len=dev.output_len
                        )
                        if reader.start():
                            self._hid_readers[dev.path] = reader
                        else:
                            reader = None
                    if reader is not None:
                        dev.connected = reader.connected
                        dev.transport = reader.transport
                        dev.battery = reader.battery
                        dev.frames = int(getattr(reader, "frames_received", 0))
                        dev.data_ok = dev.frames > 0
                        rid = int(getattr(reader, "last_report_id", 0) or 0)
                        dev.last_report_id = f"0x{rid:02X}" if rid else ""
                        dev.report_mode = str(getattr(reader, "report_mode", "") or "")
                        _copy_hid_diag(dev, reader)
                    else:
                        dev.connected = False
                        dev.data_ok = False

            for stale in list(self._hid_readers):
                if stale not in active_paths:
                    self._hid_readers.pop(stale).close()
            for stale_slot in list(self._xinput_adapters):
                if stale_slot not in active_xinput_slots:
                    adapter = self._xinput_adapters.pop(stale_slot)
                    adapter.connected = False
                    stop = getattr(self.xinput, "stop_rumble", None)
                    if callable(stop):
                        stop(stale_slot)

            # WinMM 兼容通道独立扫描（M1）：不再因为已经发现 XInput / 原生 HID
            # 设备就跳过。XInput 手柄通常也会出现在 WinMM 的 joystick 枚举里，
            # 因此跳过已被 XInput 活跃槽位占用的 index，避免同一设备被重复注册；
            # 独立的 WinMM 手柄（在别的 index）则会被正常发现。
            if self.winmm.available:
                xinput_indices = {
                    d.index for d in devices if d.transport == "xinput"
                }
                known = {
                    identity
                    for dev in devices
                    if (identity := _device_identity(dev)) is not None
                }
                count = getattr(self.winmm, "device_count", None)
                total = count() if callable(count) else MAX_CONTROLLERS
                for slot in range(max(0, int(total))):
                    if self.winmm.probe(slot) is None:
                        continue
                    caps = self.winmm.caps(slot) if hasattr(self.winmm, "caps") else None
                    info = pads[slot] if slot < len(pads) else (pads[0] if pads else {})
                    identity = _device_identity(info)
                    if identity is None:
                        identity = _device_identity(caps)
                    # 身份可验证时按身份去重；身份不明时只用 XInput 同槽抑制，
                    # 独立 WinMM 槽（含 5 号槽）仍然保留为可选设备。
                    if identity is not None and identity in known:
                        continue
                    if identity is None and slot in xinput_indices:
                        continue
                    if identity is not None:
                        known.add(identity)
                    vid = int(info.get("vid", 0) or 0)
                    pid = int(info.get("pid", 0) or 0)
                    product = str(info.get("product", "") or "") or (
                        str(caps.szPname or "") if caps is not None else ""
                    )
                    kind, name, vendor, domestic = classify_detail(vid, pid, product)
                    devices.append(
                        Device(
                            index=slot,
                            kind=kind,
                            name=name if (vid or product) else f"DirectInput 手柄 #{slot + 1}",
                            vendor=vendor,
                            domestic=domestic,
                            vid=vid,
                            pid=pid,
                            transport="winmm",
                        )
                    )
            return devices

    def feedback_reader(self, device):
        with self._lock:
            if device is None:
                return None
            if device.native_hid:
                reader = self._hid_readers.get(device.path)
                if reader is None:
                    return None
                ready = getattr(reader, "feedback_ready", reader.usb_feedback_ready)
                return reader if ready else None
            if device.transport == "xinput" and getattr(self.xinput, "available", False):
                adapter = self._xinput_adapters.get(device.index)
                if adapter is None or not adapter.connected:
                    adapter = XInputFeedbackAdapter(self.xinput, device.index, device.name)
                    self._xinput_adapters[device.index] = adapter
                else:
                    adapter.name = device.name
                return adapter if adapter.feedback_ready else None
            return None

    def read(self, device: Device) -> Reading:
        with self._lock:
            if device.native_hid:
                reader = self._hid_readers.get(device.path) if device.path else None
                if reader is None or not reader.connected:
                    device.connected = False
                    return Reading(connected=False, name=device.name, kind=device.kind)
                device.connected = True
                device.transport = reader.transport
                device.battery = reader.battery
                reading = reader.read()
                device.frames = int(getattr(reader, "frames_received", 0))
                device.data_ok = bool(getattr(reading, "data_ok", True))
                device.last_report_id = str(getattr(reading, "last_report_id", "") or "")
                device.report_mode = str(getattr(reading, "report_mode", "") or "") or str(
                    getattr(reader, "report_mode", "") or ""
                )
                _copy_hid_diag(device, reader)
                return reading
            if device.transport == "winmm":
                return self.winmm.read(device.index, device=device)
            device.battery = self.xinput.battery(device.index)
            reading = self.xinput.read(device.index, device=device)
            adapter = self._xinput_adapters.get(device.index)
            if adapter is not None:
                adapter.connected = bool(reading.connected)
                if not reading.connected:
                    self._xinput_adapters.pop(device.index, None)
            device.activity = int(getattr(reading, "activity", 0) or 0)
            return reading

    def rumble(self, device: Device | None, strength: float = 0.45, duration: float = 0.22) -> bool:
        with self._lock:
            if device is None:
                return False
            if device.native_hid:
                reader = self._hid_readers.get(device.path) if device.path else None
                if reader is None or not reader.connected:
                    return False
                return reader.rumble(strength, duration)
            if device.transport == "xinput":
                return self.xinput.rumble(device.index, strength, duration)
            return False

    def feedback(
        self,
        device: "Device | None",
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
        """DualSense 触觉反馈；非原生 HID 手柄回退到 XInput 马达震动。"""
        with self._lock:
            if device is None:
                return False
            if device.native_hid:
                reader = self._hid_readers.get(device.path) if device.path else None
                if reader is None or not reader.connected:
                    return False
                return reader.feedback(
                    rumble,
                    trigger_strength=trigger_strength,
                    trigger_frequency=trigger_frequency,
                    trigger=trigger,
                    duration=duration,
                    trigger_ramp=trigger_ramp,
                    high=high,
                    low=low,
                    auto_off=auto_off,
                )
            if device.transport == "xinput" and trigger_strength <= 0.0:
                return self.xinput.rumble(device.index, rumble, duration)
            return False

    def clear_feedback(self, device: "Device | None") -> bool:
        """立即关闭手柄震动与扳机效果（工具松开、离开游戏等场景）。"""
        with self._lock:
            if device is None:
                return False
            if device.native_hid:
                reader = self._hid_readers.get(device.path) if device.path else None
                return reader.clear_feedback() if reader is not None else False
            if device.transport == "xinput":
                stop = getattr(self.xinput, "stop_rumble", None)
                if callable(stop):
                    return stop(device.index)
                return self.xinput.rumble(device.index, 0.0, 0.02)
            return False

    def close(self) -> None:
        with self._lock:
            for reader in self._hid_readers.values():
                reader.close()
            self._hid_readers.clear()
            for slot, adapter in list(self._xinput_adapters.items()):
                adapter.connected = False
                stop = getattr(self.xinput, "stop_rumble", None)
                if callable(stop):
                    stop(slot)
            self._xinput_adapters.clear()
