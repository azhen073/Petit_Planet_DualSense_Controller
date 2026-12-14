"""InputModeDetector: cleanly distinguishes real controller vs real keyboard/mouse input.

Critical safety invariant (Section 21):
PetitPad maps controller inputs into Windows SendInput WASD / mouse / wheel events.
This detector MUST NOT treat PetitPad's own synthetic SendInput events as real keyboard/mouse
activity!

How it achieves hardware-level separation on Windows without any DLL hook or injection:
1. Optional background message-only Win32 Raw Input window (WM_INPUT with RIDEV_INPUTSINK):
   Windows sets RAWINPUTHEADER.hDevice == NULL for ALL SendInput-synthesized events, and a
   non-null hardware device handle ONLY for physical keyboards and mice.
2. In addition, InputSink tags every SendInput with PETITPAD_EXTRA_INFO and calls
   note_synthetic_output() so even fallback/non-RawInput timing checks never false-trigger.
3. Physical mouse noise filter requires cumulative movement >= MOUSE_MOVE_THRESHOLD_PX
   within 250ms before switching to Keyboard & Mouse mode.
4. Supports explicit modes: "auto", "controller" (manual lock), "kbm" (manual lock).
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
import time
from typing import Any, Callable

from .event_bus import EventBus
from .model import Reading

# Magic tag stamped into INPUT.ki.dwExtraInfo / INPUT.mi.dwExtraInfo by InputSink
PETITPAD_EXTRA_INFO = 0x50504144  # ASCII "PPAD"

INPUT_MODE_CONTROLLER = "controller"
INPUT_MODE_KBM = "kbm"
INPUT_MODE_MANUAL = "manual"

# Win32 Raw Input constants
WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WM_CLOSE = 0x0010
RID_INPUT = 0x10000003
RIM_TYPEMOUSE = 0
RIM_TYPEKEYBOARD = 1
RIDEV_INPUTSINK = 0x00000100
HWND_MESSAGE = ctypes.c_void_p(-3)


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class RAWMOUSE_BUTTONS(ctypes.Structure):
    _fields_ = [
        ("usButtonFlags", wintypes.USHORT),
        ("usButtonData", wintypes.USHORT),
    ]


class RAWMOUSE_UNION(ctypes.Union):
    _fields_ = [
        ("ulButtons", wintypes.ULONG),
        ("buttons", RAWMOUSE_BUTTONS),
    ]


class RAWMOUSE(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("usFlags", wintypes.USHORT),
        ("u", RAWMOUSE_UNION),
        ("ulRawButtons", wintypes.ULONG),
        ("lLastX", wintypes.LONG),
        ("lLastY", wintypes.LONG),
        ("ulExtraInformation", wintypes.ULONG),
    ]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [
        ("MakeCode", wintypes.USHORT),
        ("Flags", wintypes.USHORT),
        ("Reserved", wintypes.USHORT),
        ("VKey", wintypes.USHORT),
        ("Message", wintypes.UINT),
        ("ExtraInformation", wintypes.ULONG),
    ]


class _RAWDATA(ctypes.Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _RAWDATA)]


class InputModeDetector:
    """Detects active player input device (Controller vs physical Keyboard/Mouse) safely."""

    STICK_DEADZONE = 0.25
    TRIGGER_DEADZONE = 0.20
    MOUSE_MOVE_THRESHOLD_PX = 24
    MOUSE_WINDOW_SECONDS = 0.25
    SWITCH_COOLDOWN_SECONDS = 0.35
    SYNTHETIC_GRACE_SECONDS = 0.12

    def __init__(
        self,
        bus: EventBus | None = None,
        *,
        enable_raw_input: bool = True,
        on_physical_input: Callable[[str, int], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._bus = bus
        self._enable_raw_input = bool(enable_raw_input and sys.platform == "win32")
        self.on_physical_input = on_physical_input
        self._policy = "auto"  # "auto" | "controller" | "kbm"
        self._active_mode = INPUT_MODE_CONTROLLER
        self._last_controller_mono = 0.0
        self._last_real_kbm_mono = 0.0
        self._last_synthetic_mono = 0.0
        self._last_switch_mono = 0.0
        self._mouse_accum_px = 0.0
        self._mouse_window_start = 0.0
        self._synthetic_ignored_count = 0
        self._real_kbm_count = 0
        self._real_controller_count = 0
        self._raw_input_active = False
        self._raw_thread: threading.Thread | None = None
        self._raw_hwnd: int = 0
        self._stop_event = threading.Event()
        self._wndproc_ref = None

    def start(self) -> None:
        if not self._enable_raw_input or self._raw_thread is not None:
            return
        self._stop_event.clear()
        self._raw_thread = threading.Thread(
            target=self._raw_input_loop,
            name="petitpad-raw-input",
            daemon=True,
        )
        self._raw_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        hwnd = self._raw_hwnd
        if hwnd and sys.platform == "win32":
            try:
                ctypes.WinDLL("user32").PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)
            except OSError:
                pass
        if self._raw_thread is not None and self._raw_thread.is_alive():
            self._raw_thread.join(timeout=1.0)
        self._raw_thread = None
        self._raw_input_active = False

    def set_policy(self, policy: str) -> str:
        norm = str(policy or "auto").strip().lower()
        if norm not in ("auto", "controller", "kbm"):
            norm = "auto"
        with self._lock:
            self._policy = norm
            if norm in (INPUT_MODE_CONTROLLER, INPUT_MODE_KBM):
                self._set_mode_locked(norm, reason="manual_policy", now=time.monotonic(), force=True)
            return self._policy

    def note_synthetic_output(self, *, now: float | None = None) -> None:
        """Called whenever PetitPad emits a SendInput event."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._last_synthetic_mono = ts

    def note_controller_reading(self, reading: Reading | None, *, now: float | None = None) -> str:
        """Feed a live controller frame; switches back to controller mode on meaningful activity."""
        ts = time.monotonic() if now is None else float(now)
        active = False
        if reading is not None and reading.connected and getattr(reading, "data_ok", True):
            active = bool(
                reading.pressed
                or reading.left_trigger >= self.TRIGGER_DEADZONE
                or reading.right_trigger >= self.TRIGGER_DEADZONE
                or abs(reading.left_x) >= self.STICK_DEADZONE
                or abs(reading.left_y) >= self.STICK_DEADZONE
                or abs(reading.right_x) >= self.STICK_DEADZONE
                or abs(reading.right_y) >= self.STICK_DEADZONE
                or getattr(reading, "touch_active", False)
            )
        with self._lock:
            if active:
                self._last_controller_mono = ts
                self._real_controller_count += 1
                if self._policy == "auto":
                    self._set_mode_locked(INPUT_MODE_CONTROLLER, reason="controller_input", now=ts)
            return self._active_mode

    def note_raw_kbm_event(
        self,
        *,
        is_hardware: bool,
        extra_info: int = 0,
        kind: str = "keyboard",
        dx: int = 0,
        dy: int = 0,
        button_flags: int = 0,
        vkey: int = 0,
        is_key_up: bool = False,
        now: float | None = None,
    ) -> str:
        """Process a keyboard/mouse event (from Raw Input or test harness), filtering synthetic input."""
        ts = time.monotonic() if now is None else float(now)
        fire_callback = False
        cb: Callable[[str, int], None] | None = None
        with self._lock:
            # Rule 1: Any event with hDevice==NULL (is_hardware=False) or PetitPad magic extra info is synthetic!
            if not is_hardware or int(extra_info) == PETITPAD_EXTRA_INFO:
                self._synthetic_ignored_count += 1
                return self._active_mode

            # Rule 2: For mouse movement without clicks, require real travel above noise threshold
            if kind == "mouse" and button_flags == 0:
                if (ts - self._mouse_window_start) > self.MOUSE_WINDOW_SECONDS:
                    self._mouse_window_start = ts
                    self._mouse_accum_px = 0.0
                self._mouse_accum_px += abs(int(dx)) + abs(int(dy))
                if self._mouse_accum_px < self.MOUSE_MOVE_THRESHOLD_PX:
                    return self._active_mode

            self._last_real_kbm_mono = ts
            self._real_kbm_count += 1
            if self._policy == "auto":
                # Avoid flapping while player is actively pressing controller buttons in same instant
                if (ts - self._last_controller_mono) >= self.SYNTHETIC_GRACE_SECONDS:
                    self._set_mode_locked(INPUT_MODE_KBM, reason=f"physical_{kind}", now=ts)
            if (kind == "keyboard" and not is_key_up) or kind == "mouse":
                cb = self.on_physical_input
                fire_callback = cb is not None
            mode_now = self._active_mode

        if fire_callback and cb is not None:
            try:
                cb(kind, int(vkey))
            except Exception:
                pass
        return mode_now

    def _set_mode_locked(self, target: str, *, reason: str, now: float, force: bool = False) -> None:
        if target == self._active_mode:
            return
        if not force and (now - self._last_switch_mono) < self.SWITCH_COOLDOWN_SECONDS:
            return
        prev = self._active_mode
        self._active_mode = target
        self._last_switch_mono = now
        if self._bus is not None:
            self._bus.publish(
                "input.mode_changed",
                {
                    "previous": prev,
                    "mode": target,
                    "policy": self._policy,
                    "reason": reason,
                },
                source="input_mode_detector",
            )

    def mode(self) -> str:
        with self._lock:
            if self._policy in (INPUT_MODE_CONTROLLER, INPUT_MODE_KBM):
                return self._policy
            return self._active_mode

    def should_hide_hud(self, *, hide_on_kbm: bool) -> bool:
        if not hide_on_kbm:
            return False
        return self.mode() == INPUT_MODE_KBM

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "policy": self._policy,
                "mode": self.mode(),
                "raw_input_active": self._raw_input_active,
                "real_controller_events": self._real_controller_count,
                "real_kbm_events": self._real_kbm_count,
                "synthetic_ignored": self._synthetic_ignored_count,
            }

    def _raw_input_loop(self) -> None:
        """Win32 message-only Raw Input listener (non-injective, zero global hooks)."""
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
            hinst = kernel32.GetModuleHandleW(None)

            WNDPROCTYPE = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
            )

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROCTYPE),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON),
                ]

            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = ctypes.c_ssize_t
            user32.GetRawInputData.argtypes = [
                wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT
            ]
            user32.GetRawInputData.restype = wintypes.UINT

            def _wndproc(hwnd, msg, wparam, lparam):
                if msg == WM_INPUT:
                    size = wintypes.UINT(0)
                    user32.GetRawInputData(
                        wintypes.HANDLE(lparam), RID_INPUT, None, ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER)
                    )
                    if 0 < size.value <= 256:
                        buf = ctypes.create_string_buffer(size.value)
                        got = user32.GetRawInputData(
                            wintypes.HANDLE(lparam), RID_INPUT, buf, ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER)
                        )
                        if got == size.value:
                            raw = RAWINPUT.from_buffer(buf)
                            is_hw = bool(raw.header.hDevice)
                            if raw.header.dwType == RIM_TYPEKEYBOARD:
                                self.note_raw_kbm_event(
                                    is_hardware=is_hw,
                                    extra_info=int(raw.data.keyboard.ExtraInformation),
                                    kind="keyboard",
                                    vkey=int(raw.data.keyboard.VKey),
                                    is_key_up=bool(raw.data.keyboard.Flags & 0x0001),
                                )
                            elif raw.header.dwType == RIM_TYPEMOUSE:
                                self.note_raw_kbm_event(
                                    is_hardware=is_hw,
                                    extra_info=int(raw.data.mouse.ulExtraInformation),
                                    kind="mouse",
                                    dx=int(raw.data.mouse.lLastX),
                                    dy=int(raw.data.mouse.lLastY),
                                    button_flags=int(raw.data.mouse.buttons.usButtonFlags),
                                )
                    return 0
                if msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROCTYPE(_wndproc)
            cls_name = f"PetitPadRawInput_{threading.get_ident()}"
            wc = WNDCLASSEXW(
                cbSize=ctypes.sizeof(WNDCLASSEXW),
                lpfnWndProc=self._wndproc_ref,
                hInstance=hinst,
                lpszClassName=cls_name,
            )
            user32.RegisterClassExW(ctypes.byref(wc))
            user32.CreateWindowExW.restype = wintypes.HWND
            hwnd = user32.CreateWindowExW(0, cls_name, "", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
            if not hwnd:
                return
            self._raw_hwnd = int(hwnd)

            devices = (RAWINPUTDEVICE * 2)(
                RAWINPUTDEVICE(usUsagePage=0x01, usUsage=0x02, dwFlags=RIDEV_INPUTSINK, hwndTarget=hwnd),  # Mouse
                RAWINPUTDEVICE(usUsagePage=0x01, usUsage=0x06, dwFlags=RIDEV_INPUTSINK, hwndTarget=hwnd),  # Keyboard
            )
            if not user32.RegisterRawInputDevices(devices, 2, ctypes.sizeof(RAWINPUTDEVICE)):
                user32.DestroyWindow(hwnd)
                self._raw_hwnd = 0
                return

            self._raw_input_active = True
            msg = wintypes.MSG()
            while not self._stop_event.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self._raw_input_active = False
        finally:
            self._raw_input_active = False
            self._raw_hwnd = 0
