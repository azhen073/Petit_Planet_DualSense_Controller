"""Unit tests for multi-resolution/DPI layout geometry, ZNCC template recognition, tracking & template tool."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

from gamepad.bindings import BindingStore
from gamepad.controller_abstraction import BindingResolver, PhysicalButton
from gamepad.hud_capture import CapturedFrame
from gamepad.hud_config import default_hud_config
from gamepad.hud_engine import HoldProgressTracker, build_hud_items
from gamepad.hud_recognition import (
    UiRecognizer,
    UiTemplate,
    rgb_to_gray_f32,
    sample_background_strategy,
)
from tools.template_editor.build_templates import add_template


def _make_keycap_patch(letter: str, size: int = 36) -> np.ndarray:
    img = Image.new("RGB", (size, size), (28, 36, 52))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([2, 2, size - 3, size - 3], radius=6, fill=(42, 54, 78), outline=(235, 242, 255), width=2)
    # Draw crisp geometric glyph so matching does not depend on system font availability
    if letter == "F":
        draw.rectangle([11, 8, 15, 28], fill=(248, 250, 255))
        draw.rectangle([11, 8, 25, 12], fill=(248, 250, 255))
        draw.rectangle([11, 16, 22, 20], fill=(248, 250, 255))
    elif letter == "E":
        draw.rectangle([11, 8, 15, 28], fill=(248, 250, 255))
        draw.rectangle([11, 8, 25, 12], fill=(248, 250, 255))
        draw.rectangle([11, 16, 23, 20], fill=(248, 250, 255))
        draw.rectangle([11, 24, 25, 28], fill=(248, 250, 255))
    return np.asarray(img, dtype=np.uint8)


class HudRecognitionAndLayoutTests(unittest.TestCase):
    def test_multi_resolution_and_dpi_layout_stays_inside_viewport(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(Path(tmp) / "bindings.json")
            resolver = BindingResolver(store)
            cfg = default_hud_config()["hud"]

            resolutions = (
                (1280, 720, 1.0),
                (1920, 1080, 1.0),
                (1920, 1080, 1.25),
                (2560, 1440, 1.5),
                (3840, 2160, 2.0),
                (3440, 1440, 1.0),  # Ultrawide
            )
            for w, h, dpi_scale in resolutions:
                items = build_hud_items(
                    hud_cfg=cfg,
                    resolver=resolver,
                    scene="EXPLORATION",
                    build_mode=False,
                    build_tool_group=0,
                    theme="playstation",
                    variant="dualsense",
                    nintendo_confirm_east=False,
                    client_width=w,
                    client_height=h,
                    dpi_scale=dpi_scale,
                )
                self.assertGreater(len(items), 0)
                for it in items:
                    self.assertGreaterEqual(it["px_x"], 0.0, f"X underflow at {w}x{h}@{dpi_scale}")
                    self.assertGreaterEqual(it["px_y"], 0.0, f"Y underflow at {w}x{h}@{dpi_scale}")
                    self.assertLessEqual(it["px_x"] + it["width"], w + 1.0, f"X overflow at {w}x{h}@{dpi_scale}")
                    self.assertLessEqual(it["px_y"] + it["height"], h + 1.0, f"Y overflow at {w}x{h}@{dpi_scale}")

    def test_hold_progress_tracker_and_combo_emphasis(self) -> None:
        tracker = HoldProgressTracker(threshold_seconds=0.35)
        p0 = tracker.update({PhysicalButton.FACE_EAST}, now=1.0)
        self.assertAlmostEqual(p0[PhysicalButton.FACE_EAST], 0.0)
        p1 = tracker.update({PhysicalButton.FACE_EAST}, now=1.175)
        self.assertAlmostEqual(p1[PhysicalButton.FACE_EAST], 0.5, places=2)
        p2 = tracker.update({PhysicalButton.FACE_EAST}, now=1.5)
        self.assertAlmostEqual(p2[PhysicalButton.FACE_EAST], 1.0)
        p3 = tracker.update(set(), now=1.6)
        self.assertEqual(p3, {})

    def test_zncc_template_matching_tracking_disappearance_and_cover_strategies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(Path(tmp) / "bindings.json")
            resolver = BindingResolver(store)
            rec = UiRecognizer(builtin_dir=Path(tmp) / "b", user_dir=Path(tmp) / "u")

            patch_f = _make_keycap_patch("F", 36)
            rec.add_memory_template(
                UiTemplate(
                    template_id="tpl_f",
                    key_token="F",
                    gray=rgb_to_gray_f32(patch_f),
                    base_resolution=(640, 360),
                    scales=(1.0,),
                    min_confidence=0.85,
                )
            )

            # Compose a synthetic game frame with solid opaque panel behind F at (300, 180)
            canvas = np.full((360, 640, 3), (40, 50, 65), dtype=np.uint8)
            canvas[180:216, 300:336] = patch_f
            frame = CapturedFrame(
                rgb=canvas, client_width=640, client_height=360,
                roi_x=0, roi_y=0, roi_w=640, roi_h=360,
                scale_x=1.0, scale_y=1.0, captured_at=1.0, capture_ms=1.0, backend="synthetic",
            )

            # Frame 1: candidate seen but not yet confirmed (requires 2 frames)
            t1 = rec.detect_frame(frame, confidence_threshold=0.85, now=1.0)
            self.assertEqual(len(t1), 0)

            # Frame 2: confirmed! Coordinates match within 2px and uniform bg selects "opaque"
            t2 = rec.detect_frame(frame, confidence_threshold=0.85, now=1.1)
            self.assertEqual(len(t2), 1)
            self.assertEqual(t2[0].key_token, "F")
            self.assertLessEqual(abs(t2[0].x - 300.0), 2.0)
            self.assertLessEqual(abs(t2[0].y - 180.0), 2.0)
            self.assertEqual(t2[0].strategy, "opaque")

            # Build Mode B cover from confirmed target using Switch theme -> FACE_SOUTH = 'B'
            covers = rec.build_covers(
                t2, resolver=resolver, theme="switch", variant="pro_controller",
                build_mode=False, tool_group=0, nintendo_confirm_east=False,
            )
            self.assertEqual(len(covers), 1)
            self.assertEqual(covers[0]["action_id"], "interact")
            self.assertEqual(covers[0]["buttons"][0]["label"], "B")

            # Disappearance after icon vanishes (> max_miss_frames)
            empty_frame = CapturedFrame(
                rgb=np.full((360, 640, 3), (40, 50, 65), dtype=np.uint8),
                client_width=640, client_height=360, roi_x=0, roi_y=0, roi_w=640, roi_h=360,
                scale_x=1.0, scale_y=1.0, captured_at=1.2, capture_ms=1.0, backend="synthetic",
            )
            rec.detect_frame(empty_frame, now=1.2)
            rec.detect_frame(empty_frame, now=1.3)
            after_miss = rec.detect_frame(empty_frame, now=1.4)
            self.assertEqual(len(after_miss), 0)

    def test_background_strategy_classification_and_template_editor_roundtrip(self) -> None:
        # 1) High-variance noisy background -> adjacent strategy
        rng = np.random.default_rng(7)
        noisy = rng.integers(0, 255, size=(100, 100, 3), dtype=np.uint8)
        _, var_hi, strat_hi = sample_background_strategy(noisy, 30, 30, 32, 32)
        self.assertGreater(var_hi, 45.0)
        self.assertEqual(strat_hi, "adjacent")

        # 2) Template editor CLI helper creates manifest & reloadable PNG
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            shot = tdir / "shot.png"
            canvas = np.full((360, 640, 3), (30, 40, 55), dtype=np.uint8)
            canvas[120:156, 200:236] = _make_keycap_patch("E", 36)
            Image.fromarray(canvas, mode="RGB").save(shot)

            out_dir = tdir / "templates"
            saved = add_template(
                image_path=shot,
                key_token="E",
                bbox=(200, 120, 36, 36),
                template_id="bag_e",
                out_dir=out_dir,
                scene_hint="INVENTORY",
            )
            self.assertTrue(saved.is_file())
            rec = UiRecognizer(builtin_dir=tdir / "empty", user_dir=out_dir)
            self.assertEqual(len(rec.templates), 1)
            self.assertEqual(rec.templates[0].key_token, "E")
            self.assertEqual(rec.templates[0].scene_hint, "INVENTORY")


if __name__ == "__main__":
    unittest.main()
