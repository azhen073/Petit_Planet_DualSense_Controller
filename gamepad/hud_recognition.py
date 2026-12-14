"""Multi-scale keyboard UI prompt detector, target lifecycle tracker, and in-place cover planner.

Phase 1 computer vision stack (Sections 14 & 15):
- Dual-backend normalized cross-correlation (ZNCC) template matching:
  uses cv2.matchTemplate(TM_CCOEFF_NORMED) when OpenCV is installed, and transparently
  falls back to an equivalent vectorized NumPy ZNCC matcher when cv2 is absent.
- Supports multi-scale matching across resolutions (720p/1080p/1440p/4K), NMS deduplication,
  consecutive-frame confirmation, exponential position smoothing, disappearance cleanup,
  scene-change cache invalidation, and background-variance-aware visual cover strategies
  (opaque matched plate / translucent small mask / adjacent badge for dynamic backgrounds).
- Never fabricates game screenshots or recognition accuracy.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np

try:
    import cv2  # type: ignore

    HAS_OPENCV = True
except ImportError:
    cv2 = None
    HAS_OPENCV = False

from .controller_abstraction import BindingResolver
from .hud_capture import CapturedFrame
from .hud_overlay import _load_hud_dll, button_visual_kind
from .storage_paths import user_data_dir

_NATIVE_MATCHER_LIB = None
_NATIVE_MATCHER_PROBED = False


def _native_matcher():
    global _NATIVE_MATCHER_LIB, _NATIVE_MATCHER_PROBED
    if not _NATIVE_MATCHER_PROBED:
        _NATIVE_MATCHER_PROBED = True
        lib = _load_hud_dll()
        if lib is not None and hasattr(lib, "hud_match_template_zncc"):
            _NATIVE_MATCHER_LIB = lib
    return _NATIVE_MATCHER_LIB


def default_templates_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "assets" / "ui_templates"
    return Path(__file__).resolve().parent.parent / "assets" / "ui_templates"


def user_templates_root() -> Path:
    return user_data_dir() / "ui_templates"


@dataclass
class UiTemplate:
    template_id: str
    key_token: str          # e.g. "F", "E", "TAB", "SPACE", "1", "MOUSE_LEFT"
    gray: np.ndarray        # float32 2D grayscale image in [0, 1]
    base_resolution: tuple[int, int] = (1920, 1080)
    scales: tuple[float, ...] = (0.85, 1.0, 1.15)
    min_confidence: float = 0.85
    scene_hint: str = ""    # optional hint e.g. "BUILDING", "FISHING", ""


@dataclass(frozen=True)
class DetectionBox:
    template_id: str
    key_token: str
    x: float                # Game client coordinates (physical px)
    y: float
    width: float
    height: float
    confidence: float
    bg_argb: int
    bg_variance: float
    strategy: str           # "opaque" | "translucent" | "adjacent"
    scene_hint: str = ""


@dataclass
class TrackedTarget:
    track_id: str
    template_id: str
    key_token: str
    x: float
    y: float
    width: float
    height: float
    confidence: float
    bg_argb: int
    bg_variance: float
    strategy: str
    seen_frames: int = 1
    missed_frames: int = 0
    confirmed: bool = False
    first_seen_at: float = 0.0
    last_seen_at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.track_id,
            "template_id": self.template_id,
            "key_token": self.key_token,
            "x": round(self.x, 1),
            "y": round(self.y, 1),
            "width": round(self.width, 1),
            "height": round(self.height, 1),
            "confidence": round(self.confidence, 3),
            "strategy": self.strategy,
            "bg_variance": round(self.bg_variance, 1),
            "seen_frames": self.seen_frames,
            "missed_frames": self.missed_frames,
            "confirmed": self.confirmed,
            "age_ms": round(max(0.0, (self.last_seen_at - self.first_seen_at) * 1000.0), 1),
        }


def rgb_to_gray_f32(rgb: np.ndarray) -> np.ndarray:
    """Convert HxWx3 uint8 RGB to HxW float32 luminance in [0, 1]."""
    if rgb.ndim == 2:
        return rgb.astype(np.float32) / 255.0
    return (
        rgb[:, :, 0].astype(np.float32) * 0.299
        + rgb[:, :, 1].astype(np.float32) * 0.587
        + rgb[:, :, 2].astype(np.float32) * 0.114
    ) / 255.0


def resize_gray(img: np.ndarray, new_w: int, new_h: int) -> np.ndarray:
    new_w = max(4, int(new_w))
    new_h = max(4, int(new_h))
    if img.shape[1] == new_w and img.shape[0] == new_h:
        return img
    if HAS_OPENCV and cv2 is not None:
        return cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA if new_w < img.shape[1] else cv2.INTER_LINEAR)
    from PIL import Image

    pil = Image.fromarray(np.clip(img * 255.0, 0, 255).astype(np.uint8), mode="L")
    resized = pil.resize((new_w, new_h), Image.Resampling.BILINEAR)
    return np.asarray(resized, dtype=np.float32) / 255.0


def match_template_zncc(image: np.ndarray, template: np.ndarray) -> np.ndarray:
    """Compute zero-mean normalized cross-correlation map in [-1, 1].

    Uses OpenCV TM_CCOEFF_NORMED when available, else FFT-accelerated vectorized NumPy ZNCC.
    """
    ih, iw = image.shape[:2]
    th, tw = template.shape[:2]
    if th < 4 or tw < 4 or th > ih or tw > iw:
        return np.empty((0, 0), dtype=np.float32)

    if HAS_OPENCV and cv2 is not None:
        return cv2.matchTemplate(image.astype(np.float32), template.astype(np.float32), cv2.TM_CCOEFF_NORMED)

    # Pure NumPy FFT-based ZNCC: O(N log N), identical mathematical definition to TM_CCOEFF_NORMED
    tpl = template.astype(np.float64)
    tpl_zm = tpl - tpl.mean()
    tpl_norm = float(np.sqrt(np.sum(tpl_zm * tpl_zm)))
    if tpl_norm < 1e-6:
        return np.zeros((ih - th + 1, iw - tw + 1), dtype=np.float32)

    img = image.astype(np.float64)
    out_h = ih - th + 1
    out_w = iw - tw + 1

    # Integral images for local sum and local sum of squares in O(1) per pixel
    pad_img = np.pad(img, ((1, 0), (1, 0)), mode="constant")
    cs1 = pad_img.cumsum(axis=0).cumsum(axis=1)
    cs2 = (pad_img * pad_img).cumsum(axis=0).cumsum(axis=1)

    win_sum = cs1[th:, tw:] - cs1[:-th, tw:] - cs1[th:, :-tw] + cs1[:-th, :-tw]
    win_sq = cs2[th:, tw:] - cs2[:-th, tw:] - cs2[th:, :-tw] + cs2[:-th, :-tw]
    n_pix = float(th * tw)
    win_var = np.maximum(0.0, win_sq - (win_sum * win_sum) / n_pix)
    win_norm = np.sqrt(win_var)

    # Cross-correlation via 2D rFFT (flip template for correlation)
    fh = 1 << int(np.ceil(np.log2(ih + th - 1)))
    fw = 1 << int(np.ceil(np.log2(iw + tw - 1)))
    corr_full = np.fft.irfft2(
        np.fft.rfft2(img, s=(fh, fw)) * np.fft.rfft2(tpl_zm[::-1, ::-1], s=(fh, fw)),
        s=(fh, fw),
    )
    corr = corr_full[th - 1 : th - 1 + out_h, tw - 1 : tw - 1 + out_w]

    denom = win_norm * tpl_norm
    res = np.zeros_like(corr, dtype=np.float32)
    valid = denom > 1e-5
    res[valid] = np.clip(corr[valid] / denom[valid], -1.0, 1.0).astype(np.float32)
    return res


def sample_background_strategy(
    rgb: np.ndarray,
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    preferred_strategy: str = "auto",
) -> tuple[int, float, str]:
    """Sample ring pixels around a detected keyboard prompt to classify opaque/translucent/dynamic bg."""
    ih, iw = rgb.shape[:2]
    ring = max(2, min(5, min(w, h) // 6))
    x0 = max(0, x - ring)
    y0 = max(0, y - ring)
    x1 = min(iw, x + w + ring)
    y1 = min(ih, y + h + ring)

    samples: list[np.ndarray] = []
    if y0 < y:
        samples.append(rgb[y0:y, x0:x1].reshape(-1, 3))
    if y + h < y1:
        samples.append(rgb[y + h : y1, x0:x1].reshape(-1, 3))
    if x0 < x:
        samples.append(rgb[max(0, y) : min(ih, y + h), x0:x].reshape(-1, 3))
    if x + w < x1:
        samples.append(rgb[max(0, y) : min(ih, y + h), x + w : x1].reshape(-1, 3))

    if not samples:
        return 0xE61C2434, 0.0, "translucent"

    border = np.concatenate(samples, axis=0)
    if border.size == 0:
        return 0xE61C2434, 0.0, "translucent"

    med = np.median(border, axis=0)
    std = float(np.mean(np.std(border.astype(np.float32), axis=0)))
    r, g, b = int(med[0]), int(med[1]), int(med[2])

    if preferred_strategy in ("opaque", "translucent", "adjacent"):
        strategy = preferred_strategy
    elif std < 18.0:
        strategy = "opaque"
    elif std < 45.0:
        strategy = "translucent"
    else:
        strategy = "adjacent"

    alpha = 0xF5 if strategy == "opaque" else (0xCC if strategy == "translucent" else 0xD8)
    argb = (alpha << 24) | (r << 16) | (g << 8) | b
    return argb, std, strategy


def _iou(a: DetectionBox, b: DetectionBox) -> float:
    x0 = max(a.x, b.x)
    y0 = max(a.y, b.y)
    x1 = min(a.x + a.width, b.x + b.width)
    y1 = min(a.y + a.height, b.y + b.height)
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if inter <= 0.0:
        return 0.0
    area_a = max(1.0, a.width * a.height)
    area_b = max(1.0, b.width * b.height)
    return inter / (area_a + area_b - inter)


class TargetTracker:
    """Stabilizes detected keyboard prompts via multi-frame confirmation, smoothing & disappearance TTL."""

    def __init__(
        self,
        *,
        confirm_frames: int = 2,
        max_miss_frames: int = 2,
        match_distance_px: float = 36.0,
        smooth_alpha: float = 0.45,
    ) -> None:
        self.confirm_frames = max(1, int(confirm_frames))
        self.max_miss_frames = max(1, int(max_miss_frames))
        self.match_distance_px = float(match_distance_px)
        self.smooth_alpha = float(smooth_alpha)
        self._tracks: dict[str, TrackedTarget] = {}
        self._next_seq = 0

    def invalidate(self) -> None:
        self._tracks.clear()

    def update(self, detections: list[DetectionBox], *, now: float | None = None) -> list[TrackedTarget]:
        ts = time.monotonic() if now is None else float(now)
        used_tracks: set[str] = set()

        for det in detections:
            best_tid = ""
            best_dist = self.match_distance_px
            det_cx = det.x + det.width * 0.5
            det_cy = det.y + det.height * 0.5
            for tid, tr in self._tracks.items():
                if tid in used_tracks or tr.key_token != det.key_token:
                    continue
                tr_cx = tr.x + tr.width * 0.5
                tr_cy = tr.y + tr.height * 0.5
                dist = ((det_cx - tr_cx) ** 2 + (det_cy - tr_cy) ** 2) ** 0.5
                if dist <= best_dist:
                    best_dist = dist
                    best_tid = tid

            if best_tid:
                tr = self._tracks[best_tid]
                used_tracks.add(best_tid)
                a = self.smooth_alpha
                tr.x = tr.x * (1.0 - a) + det.x * a
                tr.y = tr.y * (1.0 - a) + det.y * a
                tr.width = tr.width * (1.0 - a) + det.width * a
                tr.height = tr.height * (1.0 - a) + det.height * a
                tr.confidence = det.confidence
                tr.bg_argb = det.bg_argb
                tr.bg_variance = det.bg_variance
                tr.strategy = det.strategy
                tr.seen_frames += 1
                tr.missed_frames = 0
                tr.last_seen_at = ts
                if tr.seen_frames >= self.confirm_frames:
                    tr.confirmed = True
            else:
                self._next_seq += 1
                tid = f"t{self._next_seq}-{det.key_token}"
                tr = TrackedTarget(
                    track_id=tid,
                    template_id=det.template_id,
                    key_token=det.key_token,
                    x=det.x,
                    y=det.y,
                    width=det.width,
                    height=det.height,
                    confidence=det.confidence,
                    bg_argb=det.bg_argb,
                    bg_variance=det.bg_variance,
                    strategy=det.strategy,
                    seen_frames=1,
                    missed_frames=0,
                    confirmed=self.confirm_frames <= 1,
                    first_seen_at=ts,
                    last_seen_at=ts,
                )
                self._tracks[tid] = tr
                used_tracks.add(tid)

        # Age unmatched tracks: unconfirmed candidates MUST hit consecutively (reset/drop on any miss),
        # while confirmed targets tolerate up to max_miss_frames to prevent flicker.
        for tid in list(self._tracks):
            if tid not in used_tracks:
                tr = self._tracks[tid]
                if not tr.confirmed:
                    del self._tracks[tid]
                    continue
                tr.missed_frames += 1
                if tr.missed_frames > self.max_miss_frames:
                    del self._tracks[tid]

        return [tr for tr in self._tracks.values() if tr.confirmed]

    def all_tracks(self) -> list[TrackedTarget]:
        return list(self._tracks.values())


class UiRecognizer:
    """Template library loader and multi-scale keyboard prompt recognizer."""

    def __init__(
        self,
        *,
        builtin_dir: Path | None = None,
        user_dir: Path | None = None,
    ) -> None:
        self.builtin_dir = Path(builtin_dir) if builtin_dir is not None else default_templates_root()
        self.user_dir = Path(user_dir) if user_dir is not None else user_templates_root()
        self.templates: list[UiTemplate] = []
        self.tracker = TargetTracker()
        self.last_process_ms = 0.0
        self.total_frames = 0
        self.reload_templates()

    def reload_templates(self) -> int:
        loaded: list[UiTemplate] = []
        for folder in (self.builtin_dir, self.user_dir):
            if not folder.is_dir():
                continue
            manifest_path = folder / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            entries = manifest.get("templates") if isinstance(manifest, dict) else None
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                img_rel = str(entry.get("image") or "").strip()
                key_token = str(entry.get("key") or "").strip().upper()
                if not img_rel or not key_token or ".." in img_rel:
                    continue
                img_path = folder / img_rel
                if not img_path.is_file():
                    continue
                try:
                    from PIL import Image

                    pil = Image.open(img_path).convert("L")
                    gray = np.asarray(pil, dtype=np.float32) / 255.0
                except Exception:
                    continue
                try:
                    base_res = entry.get("base_resolution")
                    if isinstance(base_res, (list, tuple)) and len(base_res) >= 2:
                        rw, rh = int(base_res[0]), int(base_res[1])
                        res_tuple = (rw, rh) if rw >= 16 and rh >= 16 else (1920, 1080)
                    else:
                        res_tuple = (1920, 1080)

                    raw_scales = entry.get("scales")
                    if isinstance(raw_scales, (list, tuple)):
                        parsed_scales = tuple(
                            float(s) for s in raw_scales
                            if isinstance(s, (int, float)) and 0.1 <= float(s) <= 4.0
                        )
                    else:
                        parsed_scales = ()
                    scales = parsed_scales or (0.85, 1.0, 1.15)

                    raw_conf = entry.get("min_confidence", 0.85)
                    min_conf = max(0.1, min(0.999, float(raw_conf)))
                    loaded.append(
                        UiTemplate(
                            template_id=str(entry.get("id") or img_path.stem),
                            key_token=key_token,
                            gray=gray,
                            base_resolution=res_tuple,
                            scales=scales,
                            min_confidence=min_conf,
                            scene_hint=str(entry.get("scene_hint") or "").upper(),
                        )
                    )
                except (ValueError, TypeError, IndexError):
                    continue
        self.templates = loaded
        return len(loaded)

    def add_memory_template(self, template: UiTemplate) -> None:
        self.templates.append(template)

    def invalidate(self) -> None:
        self.tracker.invalidate()

    def detect_frame(
        self,
        frame: CapturedFrame,
        *,
        confidence_threshold: float = 0.85,
        preferred_strategy: str = "auto",
        now: float | None = None,
    ) -> list[TrackedTarget]:
        t0 = time.perf_counter()
        if not self.templates:
            self.last_process_ms = (time.perf_counter() - t0) * 1000.0
            return self.tracker.update([], now=now)

        gray = rgb_to_gray_f32(frame.rgb)
        raw_boxes: list[DetectionBox] = []

        for tpl in self.templates:
            eff_thresh = max(float(confidence_threshold), float(tpl.min_confidence))
            # Adapt template scale automatically to current game resolution & capture scale
            res_ratio = (frame.client_height / float(max(1, tpl.base_resolution[1]))) * frame.scale_y
            native_lib = _native_matcher()
            for mul in tpl.scales:
                scale = res_ratio * mul
                tw = int(round(tpl.gray.shape[1] * scale))
                th = int(round(tpl.gray.shape[0] * scale))
                if tw < 8 or th < 8 or tw >= gray.shape[1] or th >= gray.shape[0]:
                    continue
                scaled_tpl = resize_gray(tpl.gray, tw, th)
                if native_lib is not None and not HAS_OPENCV:
                    import ctypes

                    img_c = np.ascontiguousarray(gray, dtype=np.float32)
                    tpl_c = np.ascontiguousarray(scaled_tpl, dtype=np.float32)
                    ox = ctypes.c_int32(0)
                    oy = ctypes.c_int32(0)
                    osc = ctypes.c_float(0.0)
                    found = native_lib.hud_match_template_zncc(
                        img_c.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                        ctypes.c_int32(img_c.shape[1]),
                        ctypes.c_int32(img_c.shape[0]),
                        tpl_c.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                        ctypes.c_int32(tpl_c.shape[1]),
                        ctypes.c_int32(tpl_c.shape[0]),
                        ctypes.c_float(eff_thresh),
                        ctypes.byref(ox),
                        ctypes.byref(oy),
                        ctypes.byref(osc),
                    )
                    if not found:
                        continue
                    mx, my, score = int(ox.value), int(oy.value), float(osc.value)
                else:
                    score_map = match_template_zncc(gray, scaled_tpl)
                    if score_map.size == 0:
                        continue
                    best_idx = int(np.argmax(score_map))
                    my, mx = divmod(best_idx, score_map.shape[1])
                    score = float(score_map[my, mx])
                    if score < eff_thresh:
                        continue

                bg_argb, bg_var, strat = sample_background_strategy(
                    frame.rgb, int(mx), int(my), tw, th, preferred_strategy=preferred_strategy
                )
                # Convert capture-image coordinates back to game client physical pixels
                cx = frame.roi_x + (mx / max(1e-6, frame.scale_x))
                cy = frame.roi_y + (my / max(1e-6, frame.scale_y))
                cw = tw / max(1e-6, frame.scale_x)
                ch = th / max(1e-6, frame.scale_y)
                raw_boxes.append(
                    DetectionBox(
                        template_id=tpl.template_id,
                        key_token=tpl.key_token,
                        x=cx,
                        y=cy,
                        width=cw,
                        height=ch,
                        confidence=score,
                        bg_argb=bg_argb,
                        bg_variance=bg_var,
                        strategy=strat,
                        scene_hint=tpl.scene_hint,
                    )
                )

        # Non-maximum suppression (keep highest confidence non-overlapping detections)
        raw_boxes.sort(key=lambda b: b.confidence, reverse=True)
        kept: list[DetectionBox] = []
        for cand in raw_boxes:
            if all(_iou(cand, prev) < 0.35 for prev in kept):
                kept.append(cand)

        confirmed = self.tracker.update(kept, now=now)
        self.total_frames += 1
        self.last_process_ms = (time.perf_counter() - t0) * 1000.0
        return confirmed

    def build_covers(
        self,
        targets: list[TrackedTarget],
        *,
        resolver: BindingResolver,
        theme: str,
        variant: str,
        build_mode: bool,
        tool_group: int,
        nintendo_confirm_east: bool,
        pressed_buttons: frozenset = frozenset(),
        hold_progress_by_button: dict | None = None,
    ) -> list[dict[str, Any]]:
        """Map confirmed keyboard UI targets into Mode B in-place overlay cover descriptors."""
        hold_map = hold_progress_by_button or {}
        covers: list[dict[str, Any]] = []
        for tr in targets:
            prompt = resolver.resolve_keyboard_token(
                tr.key_token,
                theme=theme,
                variant=variant,
                build_mode=build_mode,
                tool_group=tool_group,
                nintendo_confirm_east=nintendo_confirm_east,
            )
            if prompt is None:
                continue
            btns = [
                {
                    "physical": pb.value,
                    "kind": button_visual_kind(pb, theme),
                    "label": g,
                    "full_label": fl,
                }
                for pb, g, fl in zip(prompt.physical_buttons, prompt.short_glyphs, prompt.display_labels)
            ]
            is_pressed = bool(prompt.physical_buttons) and all(pb in pressed_buttons for pb in prompt.physical_buttons)
            hold_prog = float(hold_map.get(prompt.physical_buttons[-1], 0.0)) if (prompt.mode == "long" and prompt.physical_buttons) else 0.0
            covers.append(
                {
                    "id": tr.track_id,
                    "key_token": tr.key_token,
                    "action_id": prompt.action_id,
                    "px_x": tr.x,
                    "px_y": tr.y,
                    "width": tr.width,
                    "height": tr.height,
                    "strategy": tr.strategy,
                    "bg_argb": tr.bg_argb,
                    "buttons": btns,
                    "pressed": is_pressed,
                    "hold_progress": round(hold_prog, 3),
                    "confidence": round(tr.confidence, 3),
                }
            )
        return covers

    def stats(self) -> dict[str, Any]:
        backend = (
            "OpenCV TM_CCOEFF_NORMED"
            if HAS_OPENCV
            else ("PetitHud C++20 ZNCC" if _native_matcher() is not None else "NumPy FFT ZNCC")
        )
        return {
            "backend": backend,
            "opencv_available": HAS_OPENCV,
            "template_count": len(self.templates),
            "tracked_targets": [tr.as_dict() for tr in self.tracker.all_tracks()],
            "last_process_ms": round(self.last_process_ms, 2),
            "processed_frames": self.total_frames,
        }
