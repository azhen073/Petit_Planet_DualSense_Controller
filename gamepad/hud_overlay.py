"""Python ctypes binding and safe fallback wrapper for PetitHud.dll (Win32 + D3D11 + D2D + DComp overlay)."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import hashlib
from pathlib import Path
import sys
from typing import Any

from .controller_abstraction import PhysicalButton


def resolve_hud_dll() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "PetitHud.dll"
    return Path(__file__).resolve().parent.parent / "build" / "hud" / "PetitHud.dll"


# Mirrors ButtonKind enum in native/hud_overlay.cpp
BTN_CIRCLE = 0
BTN_PS_CROSS = 1
BTN_PS_CIRCLE = 2
BTN_PS_SQUARE = 3
BTN_PS_TRIANGLE = 4
BTN_XBOX_A = 5
BTN_XBOX_B = 6
BTN_XBOX_X = 7
BTN_XBOX_Y = 8
BTN_PILL = 9
BTN_TRIGGER_L = 10
BTN_TRIGGER_R = 11
BTN_DPAD_UP = 12
BTN_DPAD_DOWN = 13
BTN_DPAD_LEFT = 14
BTN_DPAD_RIGHT = 15
BTN_STICK = 16
BTN_STICK_PRESS = 17

THEME_IDS = {"playstation": 0, "xbox": 1, "switch": 2}
STYLE_IDS = {"color": 0, "mono": 1, "light": 2, "dark": 3}
MODE_IDS = {"tap": 0, "hold": 1, "long": 2, "repeat": 3}
COVER_STRATEGY_IDS = {"opaque": 0, "translucent": 1, "adjacent": 2}


def button_visual_kind(physical: PhysicalButton, theme: str) -> int:
    if physical == PhysicalButton.DPAD_UP:
        return BTN_DPAD_UP
    if physical == PhysicalButton.DPAD_DOWN:
        return BTN_DPAD_DOWN
    if physical == PhysicalButton.DPAD_LEFT:
        return BTN_DPAD_LEFT
    if physical == PhysicalButton.DPAD_RIGHT:
        return BTN_DPAD_RIGHT
    if physical in (PhysicalButton.LEFT_BUMPER, PhysicalButton.RIGHT_BUMPER, PhysicalButton.MENU, PhysicalButton.VIEW, PhysicalButton.TOUCHPAD, PhysicalButton.TOUCHPAD_PRESS, PhysicalButton.MICROPHONE_MUTE, PhysicalButton.CAPTURE, PhysicalButton.SL, PhysicalButton.SR):
        return BTN_PILL
    if physical == PhysicalButton.LEFT_TRIGGER:
        return BTN_TRIGGER_L
    if physical == PhysicalButton.RIGHT_TRIGGER:
        return BTN_TRIGGER_R
    if physical in (PhysicalButton.LEFT_STICK, PhysicalButton.RIGHT_STICK):
        return BTN_STICK
    if physical in (PhysicalButton.LEFT_STICK_PRESS, PhysicalButton.RIGHT_STICK_PRESS):
        return BTN_STICK_PRESS

    if theme == "playstation":
        return {
            PhysicalButton.FACE_SOUTH: BTN_PS_CROSS,
            PhysicalButton.FACE_EAST: BTN_PS_CIRCLE,
            PhysicalButton.FACE_WEST: BTN_PS_SQUARE,
            PhysicalButton.FACE_NORTH: BTN_PS_TRIANGLE,
        }.get(physical, BTN_CIRCLE)
    if theme == "xbox":
        return {
            PhysicalButton.FACE_SOUTH: BTN_XBOX_A,
            PhysicalButton.FACE_EAST: BTN_XBOX_B,
            PhysicalButton.FACE_WEST: BTN_XBOX_X,
            PhysicalButton.FACE_NORTH: BTN_XBOX_Y,
        }.get(physical, BTN_CIRCLE)
    # Switch uses crisp circular face buttons with B/A/Y/X text
    return BTN_CIRCLE


class HudItemDesc(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("id_hash", ctypes.c_uint32),
        ("px_x", ctypes.c_float),
        ("px_y", ctypes.c_float),
        ("width", ctypes.c_float),
        ("height", ctypes.c_float),
        ("button_count", ctypes.c_int32),
        ("btn0_kind", ctypes.c_int32),
        ("btn1_kind", ctypes.c_int32),
        ("btn0_label", ctypes.c_wchar * 16),
        ("btn1_label", ctypes.c_wchar * 16),
        ("action_label", ctypes.c_wchar * 48),
        ("mode", ctypes.c_int32),
        ("pressed", ctypes.c_int32),
        ("emphasized", ctypes.c_int32),
        ("hold_progress", ctypes.c_float),
        ("opacity", ctypes.c_float),
    ]


class HudCoverDesc(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("id_hash", ctypes.c_uint32),
        ("px_x", ctypes.c_float),
        ("px_y", ctypes.c_float),
        ("width", ctypes.c_float),
        ("height", ctypes.c_float),
        ("strategy", ctypes.c_int32),
        ("bg_argb", ctypes.c_uint32),
        ("button_count", ctypes.c_int32),
        ("btn0_kind", ctypes.c_int32),
        ("btn1_kind", ctypes.c_int32),
        ("btn0_label", ctypes.c_wchar * 16),
        ("btn1_label", ctypes.c_wchar * 16),
        ("pressed", ctypes.c_int32),
        ("hold_progress", ctypes.c_float),
        ("confidence", ctypes.c_float),
    ]


class HudFrameDesc(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("visible", ctypes.c_int32),
        ("edit_mode", ctypes.c_int32),
        ("x", ctypes.c_int32),
        ("y", ctypes.c_int32),
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("dpi_scale", ctypes.c_float),
        ("global_opacity", ctypes.c_float),
        ("ui_scale", ctypes.c_float),
        ("theme", ctypes.c_int32),
        ("style", ctypes.c_int32),
        ("animate", ctypes.c_int32),
        ("scene_badge_visible", ctypes.c_int32),
        ("scene_title", ctypes.c_wchar * 64),
        ("item_count", ctypes.c_int32),
        ("cover_count", ctypes.c_int32),
    ]


class HudOverlayStats(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("fps", ctypes.c_double),
        ("avg_frame_ms", ctypes.c_double),
        ("rendered_frames", ctypes.c_uint64),
        ("dropped_frames", ctypes.c_uint64),
        ("hwnd", ctypes.c_uint64),
        ("active", ctypes.c_int32),
        ("visible", ctypes.c_int32),
        ("edit_mode", ctypes.c_int32),
        ("edit_exit_requested", ctypes.c_int32),
        ("wda_excluded", ctypes.c_int32),
        ("hardware_accel", ctypes.c_int32),
        ("last_error", ctypes.c_int32),
        ("drag_dx", ctypes.c_float),
        ("drag_dy", ctypes.c_float),
        ("backend_name", ctypes.c_wchar * 64),
    ]


def stable_hash32(key: str) -> int:
    return int.from_bytes(hashlib.blake2b(key.encode("utf-8"), digest_size=4).digest(), "little")


def _load_hud_dll(dll_path: Path | None = None):
    if sys.platform != "win32":
        return None
    path = dll_path or resolve_hud_dll()
    if not path.is_file():
        return None
    lib = ctypes.CDLL(str(path))
    lib.hud_abi_version.argtypes = []
    lib.hud_abi_version.restype = ctypes.c_int32
    lib.hud_overlay_create.argtypes = []
    lib.hud_overlay_create.restype = ctypes.c_void_p
    lib.hud_overlay_destroy.argtypes = [ctypes.c_void_p]
    lib.hud_overlay_destroy.restype = None
    lib.hud_overlay_update.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(HudFrameDesc),
        ctypes.POINTER(HudItemDesc),
        ctypes.POINTER(HudCoverDesc),
    ]
    lib.hud_overlay_update.restype = ctypes.c_int32
    lib.hud_overlay_stats.argtypes = [ctypes.c_void_p, ctypes.POINTER(HudOverlayStats)]
    lib.hud_overlay_stats.restype = ctypes.c_int32
    if hasattr(lib, "hud_overlay_consume_edit_events"):
        lib.hud_overlay_consume_edit_events.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float),
        ]
        lib.hud_overlay_consume_edit_events.restype = ctypes.c_int32
    lib.hud_capture_window_roi.argtypes = [
        ctypes.c_uint64,
        ctypes.c_int32, ctypes.c_int32, ctypes.c_int32, ctypes.c_int32,
        ctypes.c_int32, ctypes.c_int32,
        ctypes.POINTER(ctypes.c_uint8), ctypes.c_int32,
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
    ]
    lib.hud_capture_window_roi.restype = ctypes.c_int32
    if hasattr(lib, "hud_match_template_zncc"):
        lib.hud_match_template_zncc.argtypes = [
            ctypes.POINTER(ctypes.c_float), ctypes.c_int32, ctypes.c_int32,
            ctypes.POINTER(ctypes.c_float), ctypes.c_int32, ctypes.c_int32,
            ctypes.c_float,
            ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_float),
        ]
        lib.hud_match_template_zncc.restype = ctypes.c_int32
    return lib


@dataclass
class OverlayRenderFrame:
    visible: bool
    edit_mode: bool
    x: int
    y: int
    width: int
    height: int
    dpi_scale: float
    global_opacity: float
    ui_scale: float
    theme: str
    style: str
    animate: bool
    scene_badge_visible: bool
    scene_title: str
    items: list[dict[str, Any]]
    covers: list[dict[str, Any]]


class NativeOverlayRenderer:
    """Manages the lifecycle of PetitHud.dll overlay window with safe degradation."""

    def __init__(self, *, dll_path: Path | None = None, allow_native: bool = True) -> None:
        self._dll_path = dll_path
        self._allow_native = bool(allow_native)
        self._lib = None
        self._handle: int | None = None
        self._error: str = ""
        self._last_frame: OverlayRenderFrame | None = None

    @property
    def available(self) -> bool:
        return self._lib is not None and self._handle is not None

    @property
    def error(self) -> str:
        return self._error

    def start(self) -> bool:
        if self._handle is not None:
            return True
        if not self._allow_native:
            self._error = "原生覆盖层已禁用（无头/测试模式）"
            return False
        try:
            self._lib = _load_hud_dll(self._dll_path)
            if self._lib is None:
                self._error = "未找到 PetitHud.dll，仅启用工作台预览模式"
                return False
            handle = self._lib.hud_overlay_create()
            if not handle:
                self._error = "原生覆盖层窗口初始化失败"
                return False
            self._handle = int(handle)
            self._error = ""
            return True
        except OSError as exc:
            self._error = f"加载 PetitHud.dll 失败: {exc}"
            self._lib = None
            self._handle = None
            return False

    def stop(self) -> None:
        if self._lib is not None and self._handle is not None:
            try:
                self._lib.hud_overlay_destroy(ctypes.c_void_p(self._handle))
            except Exception:
                pass
        self._handle = None

    def submit(self, frame: OverlayRenderFrame) -> bool:
        self._last_frame = frame
        if self._lib is None or self._handle is None:
            return False

        n_items = min(len(frame.items), 48)
        n_covers = min(len(frame.covers), 32)
        c_items = (HudItemDesc * max(1, n_items))()
        for i in range(n_items):
            it = frame.items[i]
            d = c_items[i]
            d.id_hash = stable_hash32(str(it.get("id", f"item-{i}")))
            d.px_x = float(it.get("px_x", 0.0))
            d.px_y = float(it.get("px_y", 0.0))
            d.width = float(it.get("width", 140.0))
            d.height = float(it.get("height", 38.0))
            btns = it.get("buttons") or []
            d.button_count = min(2, len(btns))
            if d.button_count >= 1:
                d.btn0_kind = int(btns[0].get("kind", BTN_CIRCLE))
                d.btn0_label = str(btns[0].get("label", ""))[:15]
            if d.button_count >= 2:
                d.btn1_kind = int(btns[1].get("kind", BTN_CIRCLE))
                d.btn1_label = str(btns[1].get("label", ""))[:15]
            d.action_label = str(it.get("label", ""))[:47]
            d.mode = MODE_IDS.get(str(it.get("mode", "tap")), 0)
            d.pressed = 1 if it.get("pressed") else 0
            d.emphasized = 1 if it.get("emphasized") else 0
            d.hold_progress = float(it.get("hold_progress", 0.0))
            d.opacity = float(it.get("opacity", 1.0))

        c_covers = (HudCoverDesc * max(1, n_covers))()
        for i in range(n_covers):
            cov = frame.covers[i]
            d = c_covers[i]
            d.id_hash = stable_hash32(str(cov.get("id", f"cov-{i}")))
            d.px_x = float(cov.get("px_x", 0.0))
            d.px_y = float(cov.get("px_y", 0.0))
            d.width = float(cov.get("width", 32.0))
            d.height = float(cov.get("height", 32.0))
            d.strategy = COVER_STRATEGY_IDS.get(str(cov.get("strategy", "translucent")), 1)
            d.bg_argb = int(cov.get("bg_argb", 0xD81C2434)) & 0xFFFFFFFF
            btns = cov.get("buttons") or []
            d.button_count = min(2, len(btns))
            if d.button_count >= 1:
                d.btn0_kind = int(btns[0].get("kind", BTN_CIRCLE))
                d.btn0_label = str(btns[0].get("label", ""))[:15]
            if d.button_count >= 2:
                d.btn1_kind = int(btns[1].get("kind", BTN_CIRCLE))
                d.btn1_label = str(btns[1].get("label", ""))[:15]
            d.pressed = 1 if cov.get("pressed") else 0
            d.hold_progress = float(cov.get("hold_progress", 0.0))
            d.confidence = float(cov.get("confidence", 0.9))

        desc = HudFrameDesc(
            visible=1 if frame.visible else 0,
            edit_mode=1 if frame.edit_mode else 0,
            x=int(frame.x),
            y=int(frame.y),
            width=int(frame.width),
            height=int(frame.height),
            dpi_scale=float(frame.dpi_scale),
            global_opacity=float(frame.global_opacity),
            ui_scale=float(frame.ui_scale),
            theme=THEME_IDS.get(frame.theme, 1),
            style=STYLE_IDS.get(frame.style, 0),
            animate=1 if frame.animate else 0,
            scene_badge_visible=1 if frame.scene_badge_visible else 0,
            scene_title=str(frame.scene_title or "")[:63],
            item_count=n_items,
            cover_count=n_covers,
        )
        return bool(
            self._lib.hud_overlay_update(
                ctypes.c_void_p(self._handle),
                ctypes.byref(desc),
                c_items,
                c_covers,
            )
        )

    def stats(self) -> dict[str, Any]:
        if self._lib is None or self._handle is None:
            return {
                "active": False,
                "visible": False,
                "edit_mode": False,
                "edit_exit_requested": False,
                "fps": 0.0,
                "avg_frame_ms": 0.0,
                "rendered_frames": 0,
                "dropped_frames": 0,
                "hwnd": 0,
                "wda_excluded": False,
                "hardware_accel": False,
                "last_error": 0,
                "drag_dx": 0.0,
                "drag_dy": 0.0,
                "backend": "Unavailable",
                "error": self._error,
            }
        st = HudOverlayStats()
        ok = self._lib.hud_overlay_stats(ctypes.c_void_p(self._handle), ctypes.byref(st))
        if not ok:
            return {"active": False, "backend": "Error", "error": "stats query failed"}
        return {
            "active": bool(st.active),
            "visible": bool(st.visible),
            "edit_mode": bool(st.edit_mode),
            "edit_exit_requested": bool(st.edit_exit_requested),
            "fps": round(float(st.fps), 1),
            "avg_frame_ms": round(float(st.avg_frame_ms), 3),
            "rendered_frames": int(st.rendered_frames),
            "dropped_frames": int(st.dropped_frames),
            "hwnd": int(st.hwnd),
            "wda_excluded": bool(st.wda_excluded),
            "hardware_accel": bool(st.hardware_accel),
            "last_error": int(st.last_error),
            "drag_dx": float(st.drag_dx),
            "drag_dy": float(st.drag_dy),
            "backend": str(st.backend_name),
            "error": self._error,
        }

    def consume_edit_events(self) -> dict[str, Any]:
        """Atomically consume pending overlay edit-mode exit & drag deltas (single-consumer API)."""
        if self._lib is None or self._handle is None:
            return {"edit_exit_requested": False, "drag_dx": 0.0, "drag_dy": 0.0}
        if hasattr(self._lib, "hud_overlay_consume_edit_events"):
            exit_req = ctypes.c_int32(0)
            drag_dx = ctypes.c_float(0.0)
            drag_dy = ctypes.c_float(0.0)
            ok = self._lib.hud_overlay_consume_edit_events(
                ctypes.c_void_p(self._handle),
                ctypes.byref(exit_req),
                ctypes.byref(drag_dx),
                ctypes.byref(drag_dy),
            )
            if ok:
                return {
                    "edit_exit_requested": bool(exit_req.value),
                    "drag_dx": float(drag_dx.value),
                    "drag_dy": float(drag_dy.value),
                }
            return {"edit_exit_requested": False, "drag_dx": 0.0, "drag_dy": 0.0}
        # Backwards fallback for older DLL builds without hud_overlay_consume_edit_events
        st = self.stats()
        return {
            "edit_exit_requested": bool(st.get("edit_exit_requested", False)),
            "drag_dx": float(st.get("drag_dx") or 0.0),
            "drag_dy": float(st.get("drag_dy") or 0.0),
        }
