"""Local, window-scoped game frame capture for PetitPad HUD recognition.

Strict privacy & compliance guarantees (Section 13):
- Targets ONLY the verified Petit Planet HWND (never grabs the whole desktop by default).
- PetitPad's own overlay sets WDA_EXCLUDEFROMCAPTURE so captured frames never contain our HUD.
- Zero network upload; zero automatic screenshot saving to disk.
- Supports normalized ROI [x, y, w, h], downscaling cap, and measured FPS/latency telemetry.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import importlib
import time
from typing import Any

import numpy as np

from .hud_overlay import _load_hud_dll
from .sink import foreground_game_client, game_window_metrics


@dataclass
class CapturedFrame:
    rgb: np.ndarray            # H x W x 3 uint8 RGB
    client_width: int          # Original game client width in physical pixels
    client_height: int         # Original game client height in physical pixels
    roi_x: int                 # Captured ROI origin X in client pixels
    roi_y: int                 # Captured ROI origin Y in client pixels
    roi_w: int                 # Captured ROI width in client pixels
    roi_h: int                 # Captured ROI height in client pixels
    scale_x: float             # rgb.shape[1] / roi_w
    scale_y: float             # rgb.shape[0] / roi_h
    captured_at: float
    capture_ms: float
    backend: str


class WindowCapturer:
    """Captures client-area pixels of a verified game HWND using PetitHud.dll or verified-rect fallback."""

    MAX_BUFFER_BYTES = 1920 * 1080 * 4  # 8 MB reusable BGRA staging buffer

    def __init__(self, *, allow_native: bool = True) -> None:
        self._allow_native = bool(allow_native)
        self._lib = None
        self._buf = None
        self._frames = 0
        self._fps = 0.0
        self._fps_window_start = time.monotonic()
        self._fps_window_count = 0
        self._last_ms = 0.0
        self._last_error = ""
        self._last_size = (0, 0)
        self._backend = "PIL Client Fallback"
        self.set_allow_native(self._allow_native)

    def set_allow_native(self, allow_native: bool) -> bool:
        """Enable or disable native PetitHud.dll window capture (required for Pillow-free Lite builds)."""
        self._allow_native = bool(allow_native)
        if not self._allow_native:
            self._lib = None
            self._buf = None
            self._backend = "PIL Client Fallback"
            return False
        if self._lib is None:
            self._lib = _load_hud_dll()
        if self._lib is not None:
            if self._buf is None:
                self._buf = (ctypes.c_uint8 * self.MAX_BUFFER_BYTES)()
            self._backend = "PetitHud PrintWindow (Client)"
            return True
        self._buf = None
        self._backend = "PIL Client Fallback"
        return False

    def capture(
        self,
        hwnd: int,
        *,
        roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        max_width: int = 1280,
        max_height: int = 720,
    ) -> CapturedFrame | None:
        """Capture ROI of the specified verified game HWND. Never captures unrelated windows."""
        if not hwnd:
            return None
        t0 = time.perf_counter()
        metrics = game_window_metrics(hwnd)
        if not metrics["running"] or metrics["minimized"] or metrics["width"] <= 0 or metrics["height"] <= 0:
            return None

        cw = int(metrics["width"])
        ch = int(metrics["height"])
        rx_n, ry_n, rw_n, rh_n = roi
        roi_x = max(0, min(cw - 1, int(round(cw * rx_n))))
        roi_y = max(0, min(ch - 1, int(round(ch * ry_n))))
        roi_w = max(1, min(cw - roi_x, int(round(cw * rw_n))))
        roi_h = max(1, min(ch - roi_y, int(round(ch * rh_n))))

        rgb: np.ndarray | None = None
        backend = self._backend

        if self._lib is not None and self._buf is not None:
            out_w = ctypes.c_int32(0)
            out_h = ctypes.c_int32(0)
            ok = self._lib.hud_capture_window_roi(
                ctypes.c_uint64(hwnd),
                ctypes.c_int32(roi_x),
                ctypes.c_int32(roi_y),
                ctypes.c_int32(roi_w),
                ctypes.c_int32(roi_h),
                ctypes.c_int32(max_width),
                ctypes.c_int32(max_height),
                self._buf,
                ctypes.c_int32(self.MAX_BUFFER_BYTES),
                ctypes.byref(out_w),
                ctypes.byref(out_h),
            )
            if ok and out_w.value > 0 and out_h.value > 0:
                w, h = int(out_w.value), int(out_h.value)
                nbytes = w * h * 4
                raw = np.frombuffer(self._buf, dtype=np.uint8, count=nbytes).reshape((h, w, 4))
                # BGRA -> RGB copy (detaches from reusable ctypes staging buffer)
                rgb = raw[:, :, [2, 1, 0]].copy()
                backend = "PetitHud PrintWindow (Client)"
            else:
                self._last_error = "PrintWindow 未返回帧，尝试前台客户区后备"

        if rgb is None:
            # Strict fallback: ONLY capture if verified foreground_game_client() matches game window!
            bounds = foreground_game_client()
            if bounds is None:
                return None
            try:
                Image = importlib.import_module("PIL.Image")
                ImageGrab = importlib.import_module("PIL.ImageGrab")

                left, top, right, bottom = bounds
                crop_box = (left + roi_x, top + roi_y, left + roi_x + roi_w, top + roi_y + roi_h)
                img = ImageGrab.grab(bbox=crop_box, all_screens=True).convert("RGB")
                if max_width > 0 and img.width > max_width:
                    nh = max(1, round(img.height * max_width / img.width))
                    img = img.resize((max_width, nh), Image.Resampling.BILINEAR)
                if max_height > 0 and img.height > max_height:
                    nw = max(1, round(img.width * max_height / img.height))
                    img = img.resize((nw, max_height), Image.Resampling.BILINEAR)
                rgb = np.asarray(img, dtype=np.uint8)
                backend = "PIL Foreground Client"
            except Exception as exc:
                self._last_error = f"画面捕获失败: {exc}"
                return None

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        now_m = time.monotonic()
        self._frames += 1
        self._fps_window_count += 1
        self._last_ms = elapsed_ms
        self._last_size = (int(rgb.shape[1]), int(rgb.shape[0]))
        self._last_error = ""
        self._backend = backend
        win = now_m - self._fps_window_start
        if win >= 0.5:
            self._fps = self._fps_window_count / win
            self._fps_window_count = 0
            self._fps_window_start = now_m

        return CapturedFrame(
            rgb=rgb,
            client_width=cw,
            client_height=ch,
            roi_x=roi_x,
            roi_y=roi_y,
            roi_w=roi_w,
            roi_h=roi_h,
            scale_x=rgb.shape[1] / float(roi_w),
            scale_y=rgb.shape[0] / float(roi_h),
            captured_at=now_m,
            capture_ms=elapsed_ms,
            backend=backend,
        )

    def stats(self) -> dict[str, Any]:
        return {
            "backend": self._backend,
            "fps": round(self._fps, 1),
            "last_ms": round(self._last_ms, 2),
            "frames": self._frames,
            "frame_size": list(self._last_size),
            "error": self._last_error,
        }
