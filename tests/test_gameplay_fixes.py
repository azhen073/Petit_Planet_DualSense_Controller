"""Regression tests for the 4 live gameplay fixes:
1. B/O short-press Alt-unlock state machine in 3D cursor-locked mode + v2->v3 close_ui conflict cleanup.
2. Right-edge height-anchored multi-aspect-ratio context button positioning + cursor calibration.
3. Y/Triangle (planet_build -> K) automatic build-mode sync + Esc/phone exit sync.
4. Right-stick radial deadzone, nonlinear response curve, and low-latency EMA smoothing.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from gamepad.bindings import BINDINGS_SCHEMA_VERSION, BindingStore
from gamepad.daemon import Daemon, Hub
from gamepad.engine import ConfigStore, Engine, EngineConfig, apply_radial_deadzone
from gamepad.haptic_config import HapticStore
from gamepad.hud_config import HudConfigStore
from gamepad.model import Button, Device, Kind, Reading
from gamepad import sink as sm


class GameplayFixesTests(unittest.TestCase):
    def test_v2_triple_east_conflict_auto_clears_close_ui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            path.write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "bindings": {
                            "close_ui": "east",
                            "context_exit": "east",
                            "phone": "east",
                        },
                    }
                ),
                encoding="utf-8",
            )
            store = BindingStore(path)
            self.assertEqual(store.bindings["close_ui"], "")
            self.assertEqual(store.bindings["context_exit"], "east")
            self.assertEqual(store.bindings["phone"], "east")
            self.assertEqual(BINDINGS_SCHEMA_VERSION, 3)

            # Custom close_ui binding is strictly preserved
            path2 = Path(tmp) / "bindings2.json"
            path2.write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "bindings": {
                            "close_ui": "start",
                            "context_exit": "east",
                            "phone": "east",
                        },
                    }
                ),
                encoding="utf-8",
            )
            store2 = BindingStore(path2)
            self.assertEqual(store2.bindings["close_ui"], "start")

    def test_context_button_3d_locked_cursor_holds_alt_before_moving_and_clicking(self) -> None:
        sink = sm.InputSink()
        events: list[tuple] = []
        sink._key = lambda vk, down: (events.append(("key", vk, down)), True)[1]
        sink._mouse_button = lambda which, down: (events.append(("mouse", which, down)), True)[1]
        sink._move_absolute = lambda x, y: (events.append(("move", x, y)), True)[1]

        bounds = (0, 0, 1920, 1080)
        ex, ey = sm.resolve_context_button_pos(bounds)

        with mock.patch.object(sm, "USER32", object()), \
                mock.patch.object(sm, "foreground_game_client", return_value=bounds), \
                mock.patch.object(sink, "cursor_visible", return_value=False), \
                mock.patch.object(sm, "cursor_pos", return_value=(ex, ey)):
            # Frame 1 (t=1.000): cursor hidden -> presses LALT ONLY, does NOT move mouse yet!
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset({"context_exit"}),
                allow_any_window=True, now=1.000,
            )
            self.assertIn(("key", sm.VK["LALT"], True), events)
            self.assertFalse(any(e[0] == "move" for e in events))
            self.assertFalse(any(e[0] == "mouse" for e in events))

            # Frame 2 (t=1.060, after Alt wait): moves mouse to right-edge height-anchored target & clicks left!
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=1.060,
            )
            self.assertIn(("move", ex, ey), events)
            self.assertIn(("mouse", "left", True), events)
            # LALT stays held during click
            self.assertNotIn(("key", sm.VK["LALT"], False), events)

            # Frame 3 (t=1.120): left button releases
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=1.120,
            )
            self.assertIn(("mouse", "left", False), events)

            # Frame 4 (t=1.160): LALT releases cleanly after grace window
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=1.160,
            )
            self.assertIn(("key", sm.VK["LALT"], False), events)

    def test_context_button_right_edge_height_anchoring_across_aspect_ratios(self) -> None:
        # 1920x1200 (16:10 reference): 1920 - round(1200 * 0.6048) = 1194
        x_1610, y_1610 = sm.resolve_context_button_pos((0, 0, 1920, 1200))
        self.assertEqual((x_1610, y_1610), (1194, 42))

        # 1920x1080 (16:9): stays anchored to right HUD by height (1920 - 653 = 1267)
        x_169, y_169 = sm.resolve_context_button_pos((0, 0, 1920, 1080))
        self.assertEqual((x_169, y_169), (1267, 38))

        # 3440x1440 (21:9 ultrawide): distance from right scales cleanly with height, never stuck in center
        x_uw, y_uw = sm.resolve_context_button_pos((0, 0, 3440, 1440))
        self.assertEqual(3440 - x_uw, round(1440 * sm.CONTEXT_BUTTON_RIGHT_H))
        self.assertEqual(y_uw, round(1440 * sm.CONTEXT_BUTTON_TOP_H))

    def test_planet_build_y_auto_enters_build_mode_and_esc_exits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daemon = Daemon(
                hub=Hub(),
                store=BindingStore(root / "bindings.json"),
                haptic_store=HapticStore(root / "haptics.json"),
                config_store=ConfigStore(root / "config.json"),
                hud_config_store=HudConfigStore(root / "hud_config.json"),
            )
            self.assertFalse(daemon._build_mode)

            # Pressing Y/Triangle (planet_build -> K) automatically activates build_mode
            held: set[str] = set()
            tapped = {"planet_build"}
            daemon._apply_build_toggle(held, tapped)
            self.assertTrue(daemon._build_mode)
            self.assertIn("planet_build", tapped)  # Still sends K to the game!

            # Long-pressing B (phone -> Esc) while in build_mode automatically exits build_mode
            daemon._apply_build_toggle({"phone"}, set())
            self.assertFalse(daemon._build_mode)

    def test_right_stick_radial_deadzone_curve_and_smooth_zero_return(self) -> None:
        # 45-degree diagonal stick at radius 0.25 (> 0.12 deadzone): both axes smooth & equal, zero cross-snap!
        dx, dy = apply_radial_deadzone(0.18, 0.18, deadzone=0.12, curve=1.8)
        self.assertGreater(dx, 0.0)
        self.assertAlmostEqual(dx, dy, places=6)

        # Gentle deflection is finer than linear; full deflection reaches exact 1.0
        half_curve, _ = apply_radial_deadzone(0.56, 0.0, deadzone=0.12, curve=1.8)
        half_linear, _ = apply_radial_deadzone(0.56, 0.0, deadzone=0.12, curve=1.0)
        self.assertLess(half_curve, half_linear)
        full_x, _ = apply_radial_deadzone(1.0, 0.0, deadzone=0.12, curve=1.8)
        self.assertAlmostEqual(full_x, 1.0, places=5)

        # EMA smoothing ramps smoothly over 120Hz ticks and zeroes cleanly on stick release
        eng = Engine(EngineConfig(deadzone_right=0.12, look_curve=1.8, look_smoothing=0.35, look_sensitivity=1.0))
        c1 = eng.step(Reading(connected=True, right_x=1.0), dt=1.0 / 120.0)
        c2 = eng.step(Reading(connected=True, right_x=1.0), dt=1.0 / 120.0)
        c3 = eng.step(Reading(connected=True, right_x=1.0), dt=1.0 / 120.0)
        self.assertGreater(c1.look_x, 0.0)
        self.assertLess(c1.look_x, c2.look_x)
        self.assertLess(c2.look_x, c3.look_x)
        c_stop = eng.step(Reading(connected=True, right_x=0.0), dt=1.0 / 120.0)
        self.assertEqual(c_stop.look_x, 0.0)


if __name__ == "__main__":
    unittest.main()
