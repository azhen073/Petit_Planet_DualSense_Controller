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
from gamepad.hid_native import DUALSENSE_PIDS, SONY_VID
from gamepad.hud_config import HudConfigStore
from gamepad.input_mode import PETITPAD_EXTRA_INFO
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
            self.assertEqual(store.bindings["close_ui"], "east")
            self.assertEqual(store.bindings["context_exit"], "east")
            self.assertEqual(store.bindings["phone"], "")
            self.assertEqual(BINDINGS_SCHEMA_VERSION, 4)

            # v3 default (close_ui="", context_exit="east", phone="east") migrates cleanly to v4
            path3 = Path(tmp) / "bindings3.json"
            path3.write_text(
                json.dumps(
                    {
                        "schema": 3,
                        "bindings": {
                            "close_ui": "",
                            "context_exit": "east",
                            "phone": "east",
                        },
                    }
                ),
                encoding="utf-8",
            )
            store3 = BindingStore(path3)
            self.assertEqual(store3.bindings["close_ui"], "east")
            self.assertEqual(store3.bindings["context_exit"], "east")
            self.assertEqual(store3.bindings["phone"], "")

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

    def _make_daemon(self, root: Path, *, dualsense: bool = True) -> tuple[Daemon, Device]:
        daemon = Daemon(
            hub=Hub(),
            store=BindingStore(root / "bindings.json"),
            haptic_store=HapticStore(root / "haptics.json"),
            config_store=ConfigStore(root / "config.json"),
            hud_config_store=HudConfigStore(root / "hud_config.json"),
        )
        daemon.engine.config.menu_navigation = False
        daemon.engine.config.target_any_window = True
        daemon._maybe_switch_xinput_slot = lambda *_a: False
        if dualsense:
            dev = Device(
                index=0, name="DualSense", kind=Kind.PLAYSTATION,
                vid=SONY_VID, pid=next(iter(DUALSENSE_PIDS)),
                native_hid=True,
            )
        else:
            dev = Device(index=0, name="Xbox", kind=Kind.XBOX)
        daemon.devices = [dev]
        daemon._selected_device_id = dev.device_id
        return daemon, dev

    def test_chat_enter_exits_mouse_mode_with_safe_gap_and_never_reholds_alt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=True)
            events: list[tuple[int, bool]] = []
            daemon.sink._key = lambda vk, down: (events.append((vk, down)), True)[1]
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True
            alt, enter = sm.VK["LALT"], sm.VK["ENTER"]

            with mock.patch("gamepad.daemon.time.monotonic") as clock:
                # 1) Turn on R3 mouse mode AND DualSense touchpad mouse mode -> LALT held
                daemon.touchpad.set_mode("mouse")
                daemon._mouse_mode = True
                clock.return_value = 10.00
                daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION)
                daemon.step(1 / 120)
                self.assertIn((alt, True), events)
                events.clear()

                # 2) Trigger chat via L1 + Triangle (l1+north -> chat -> ENTER)
                clock.return_value = 10.02
                daemon.manager.read = lambda _d: Reading(
                    connected=True, kind=Kind.PLAYSTATION,
                    pressed=frozenset({Button.L1, Button.NORTH}),
                )
                daemon.step(1 / 120)
                # Both mouse modes exit immediately; ONLY LALT UP is emitted on this frame!
                self.assertFalse(daemon._mouse_mode)
                self.assertEqual(daemon.touchpad.mode, "gesture")
                self.assertEqual(events, [(alt, False)])

                # 3) Mid-guard wait (20ms later): neither ENTER nor LALT pressed
                events.clear()
                clock.return_value = 10.04
                daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION)
                daemon.step(1 / 120)
                self.assertEqual(events, [])

                # 4) After >=55ms clean gap: ENTER is pressed cleanly without LALT
                clock.return_value = 10.08
                daemon.step(1 / 120)
                self.assertEqual(events, [(enter, True)])

                # 5) After ENTER releases & long afterward: LALT is NEVER re-pressed so typing works!
                events.clear()
                clock.return_value = 10.14
                daemon.step(1 / 120)
                self.assertEqual(events, [(enter, False)])

                events.clear()
                clock.return_value = 10.50
                daemon.step(1 / 120)
                self.assertEqual(events, [])
                self.assertNotIn(alt, daemon.sink._keys)

    def test_chat_enter_queued_behind_prior_pulse_keeps_alt_suppressed_throughout(self) -> None:
        sink = sm.InputSink()
        events: list[tuple[int, bool]] = []
        sink._key = lambda vk, down: (events.append((vk, down)), True)[1]
        sink._mouse_button = lambda which, down: True
        sink._move = lambda dx, dy: True
        alt, enter = sm.VK["LALT"], sm.VK["ENTER"]

        # Hold LALT + start a bag ('E') pulse right before chat
        sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset(), tapped_actions=frozenset({"bag"}),
            hold_alt_override=True, allow_any_window=True, now=1.00,
        )
        self.assertIn((alt, True), events)
        events.clear()

        # Trigger chat while 'E' pulse is still active: LALT must drop immediately and stay down
        # until AFTER ENTER finishes (never re-press LALT during ENTER!)
        sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset(), tapped_actions=frozenset({"chat"}),
            hold_alt_override=True, allow_any_window=True, now=1.01,
        )
        self.assertIn((alt, False), events)
        self.assertNotIn((enter, True), events)

        for step_t in (1.03, 1.06, 1.09, 1.11, 1.13, 1.15):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                hold_alt_override=True, allow_any_window=True, now=step_t,
            )
            # Invariant: LALT and ENTER are NEVER simultaneously held!
            self.assertFalse(alt in sink._keys and enter in sink._keys)

        self.assertIn((enter, True), events)
        self.assertIn((enter, False), events)

    def test_physical_keyboard_exits_mouse_mode_and_ignores_synthetic_sendinput(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=True)
            events: list[tuple[int, bool]] = []
            daemon.sink._key = lambda vk, down: (events.append((vk, down)), True)[1]
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True
            alt = sm.VK["LALT"]

            daemon._mouse_mode = True
            daemon.touchpad.set_mode("mouse")
            daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION)
            daemon.step(1 / 120)
            self.assertIn(alt, daemon.sink._keys)
            events.clear()

            # Synthetic SendInput (is_hardware=False or PETITPAD_EXTRA_INFO) MUST NOT exit mouse mode
            daemon.hud.input_mode.note_raw_kbm_event(
                is_hardware=False, extra_info=0, kind="keyboard", vkey=0x41, now=2.0
            )
            daemon.hud.input_mode.note_raw_kbm_event(
                is_hardware=True, extra_info=PETITPAD_EXTRA_INFO, kind="keyboard", vkey=0x41, now=2.01
            )
            self.assertTrue(daemon._mouse_mode)
            self.assertEqual(daemon.touchpad.mode, "mouse")
            self.assertIn(alt, daemon.sink._keys)

            # Real physical keyboard typing ('A' = 0x41) MUST immediately exit both mouse modes & release LALT
            daemon.hud.input_mode.note_raw_kbm_event(
                is_hardware=True, extra_info=0, kind="keyboard", vkey=0x41, now=2.05
            )
            self.assertFalse(daemon._mouse_mode)
            self.assertEqual(daemon.touchpad.mode, "gesture")
            self.assertNotIn(alt, daemon.sink._keys)
            self.assertEqual(events, [(alt, False)])

    def test_unified_r3_and_touchpad_mouse_mode_exit_prevents_stuck_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=True)
            daemon.sink._key = lambda vk, down: True
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True

            # Case 1: Enter via DualSense touchpad -> press R3 ONCE exits BOTH & releases LALT
            daemon.touchpad.set_mode("mouse")
            daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION)
            daemon.step(1 / 120)
            self.assertIn(sm.VK["LALT"], daemon.sink._keys)

            daemon.manager.read = lambda _d: Reading(
                connected=True, kind=Kind.PLAYSTATION, pressed=frozenset({Button.R3})
            )
            daemon.step(1 / 120)
            self.assertFalse(daemon._mouse_mode)
            self.assertEqual(daemon.touchpad.mode, "gesture")
            self.assertNotIn(sm.VK["LALT"], daemon.sink._keys)

            # Release R3
            daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION)
            daemon.step(1 / 120)

            # Case 2: Enter via R3 -> click DualSense touchpad ONCE exits BOTH & releases LALT
            daemon.manager.read = lambda _d: Reading(
                connected=True, kind=Kind.PLAYSTATION, pressed=frozenset({Button.R3})
            )
            daemon.step(1 / 120)
            self.assertTrue(daemon._mouse_mode)
            self.assertIn(sm.VK["LALT"], daemon.sink._keys)

            daemon.manager.read = lambda _d: Reading(
                connected=True, kind=Kind.PLAYSTATION, pressed=frozenset({Button.TOUCHPAD})
            )
            daemon.step(1 / 120)
            self.assertFalse(daemon._mouse_mode)
            self.assertEqual(daemon.touchpad.mode, "gesture")
            self.assertNotIn(sm.VK["LALT"], daemon.sink._keys)

    def test_focus_loss_exits_mouse_mode_so_alt_never_reengages_on_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=True)
            daemon.engine.config.target_any_window = False
            daemon.sink._key = lambda vk, down: True
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True
            daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION)

            with mock.patch.object(sm, "is_game_foreground", return_value=True):
                daemon._mouse_mode = True
                daemon.touchpad.set_mode("mouse")
                daemon.step(1 / 120)
                self.assertIn(sm.VK["LALT"], daemon.sink._keys)

            # Game loses foreground (e.g. Alt+Tab / window switch) -> exits BOTH mouse modes
            with mock.patch.object(sm, "is_game_foreground", return_value=False):
                daemon.step(1 / 120)
                self.assertFalse(daemon._mouse_mode)
                self.assertEqual(daemon.touchpad.mode, "gesture")
                self.assertNotIn(sm.VK["LALT"], daemon.sink._keys)

            # Game returns to foreground -> LALT stays OFF so right-stick rotates 3D camera immediately
            with mock.patch.object(sm, "is_game_foreground", return_value=True):
                daemon.step(1 / 120)
                self.assertNotIn(sm.VK["LALT"], daemon.sink._keys)

    def test_mouse_mode_a_confirms_cleanly_b_sends_esc_and_left_stick_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=False)
            key_events: list[tuple[int, bool]] = []
            mouse_events: list[tuple[str, bool]] = []
            daemon.sink._key = lambda vk, down: (key_events.append((vk, down)), True)[1]
            daemon.sink._mouse_button = lambda which, down: (mouse_events.append((which, down)), True)[1]
            daemon.sink._move = lambda dx, dy: True

            with mock.patch("gamepad.daemon.time.monotonic") as clock:
                # Enter global mouse mode via R3
                clock.return_value = 20.00
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.R3}))
                daemon.step(1 / 120)
                self.assertTrue(daemon._mouse_mode)
                key_events.clear()
                mouse_events.clear()

                # Press A (south) while pushing left stick: MUST fire pure mouse_left, NO F/Space/WASD!
                clock.return_value = 20.02
                daemon.manager.read = lambda _d: Reading(
                    connected=True, left_y=1.0, pressed=frozenset({Button.SOUTH})
                )
                daemon.step(1 / 120)
                self.assertIn(("left", True), mouse_events)
                self.assertNotIn((sm.VK["F"], True), key_events)
                self.assertNotIn((sm.VK["SPACE"], True), key_events)
                self.assertNotIn((sm.VK["W"], True), key_events)

                # Short-press B (east) in mouse mode -> sends Esc ONLY (never teleports cursor / swings tool)
                key_events.clear()
                mouse_events.clear()
                clock.return_value = 20.10
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.EAST}))
                daemon.step(1 / 120)
                clock.return_value = 20.15
                daemon.manager.read = lambda _d: Reading(connected=True)
                daemon.step(1 / 120)
                self.assertIn((sm.VK["ESC"], True), key_events)
                self.assertNotIn(("left", True), mouse_events)

    def test_2d_cursor_visible_allows_a_confirm_while_3d_keeps_f_and_space_no_tool_swing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=False)
            key_events: list[tuple[int, bool]] = []
            mouse_events: list[tuple[str, bool]] = []
            daemon.sink._key = lambda vk, down: (key_events.append((vk, down)), True)[1]
            daemon.sink._mouse_button = lambda which, down: (mouse_events.append((which, down)), True)[1]
            daemon.sink._move = lambda dx, dy: True

            # 1) 3D exploration (cursor hidden): A sends F + Space together, NEVER swings tool (mouse_left)
            with mock.patch("gamepad.daemon.USER32", object()), \
                    mock.patch.object(daemon.sink, "cursor_visible", return_value=False), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=30.0):
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.SOUTH}))
                daemon.step(1 / 120)
                self.assertIn((sm.VK["F"], True), key_events)
                self.assertIn((sm.VK["SPACE"], True), key_events)
                self.assertNotIn(("left", True), mouse_events)

            # Release A
            with mock.patch("gamepad.daemon.USER32", object()), \
                    mock.patch.object(daemon.sink, "cursor_visible", return_value=True), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=30.1):
                daemon.manager.read = lambda _d: Reading(connected=True)
                daemon.step(1 / 120)

            # 2) 2D UI (cursor visible, RT not held): A confirms with mouse_left immediately!
            mouse_events.clear()
            with mock.patch("gamepad.daemon.USER32", object()), \
                    mock.patch.object(daemon.sink, "cursor_visible", return_value=True), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=30.2):
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.SOUTH}))
                daemon.step(1 / 120)
                self.assertIn(("left", True), mouse_events)

    def test_short_b_sends_esc_and_exits_build_long_b_triggers_context_button_once(self) -> None:
        from gamepad.bindings import LONG_PRESS_SECONDS

        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=False)
            key_events: list[tuple[int, bool]] = []
            ctx_calls: list[float] = []
            daemon.sink._key = lambda vk, down: (key_events.append((vk, down)), True)[1]
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True
            daemon.sink._click_context_button = lambda **kw: ctx_calls.append(float(kw.get("ts") or 0.0))

            with mock.patch("gamepad.daemon.time.monotonic") as clock:
                # Build mode + short-press B -> sends Esc AND exits build mode, zero context clicks!
                daemon._build_mode = True
                clock.return_value = 40.00
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.EAST}))
                daemon.step(1 / 120)
                clock.return_value = 40.08
                daemon.manager.read = lambda _d: Reading(connected=True)
                daemon.step(1 / 120)
                self.assertIn((sm.VK["ESC"], True), key_events)
                self.assertFalse(daemon._build_mode)
                self.assertEqual(ctx_calls, [])

                # Exploration + long-press B (>=0.35s) held across multiple frames -> clicks context button ONCE!
                key_events.clear()
                clock.return_value = 41.00
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.EAST}))
                daemon.step(1 / 120)
                clock.return_value = 41.00 + LONG_PRESS_SECONDS + 0.02
                daemon.step(1 / 120)
                clock.return_value = 41.00 + LONG_PRESS_SECONDS + 0.06
                daemon.step(1 / 120)
                self.assertEqual(len(ctx_calls), 1)
                self.assertNotIn((sm.VK["ESC"], True), key_events)

    def test_show_mouse_respects_custom_rebind_and_build_tool_4_stays_active_in_all_groups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = self._make_daemon(Path(tmp), dualsense=False)
            daemon.sink._key = lambda vk, down: True
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True

            # Rebind show_mouse from r3 -> l3: R3 must NOT toggle mouse mode, L3 MUST!
            daemon.update_bindings({"show_mouse": "l3"})
            daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.R3}))
            daemon.step(1 / 120)
            self.assertFalse(daemon._mouse_mode)

            daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.L3}))
            daemon.step(1 / 120)
            self.assertTrue(daemon._mouse_mode)

            # build_tool_4 (l1+dpad_up -> 4) stays active across all 3 build tool groups!
            for g in (0, 1, 2):
                eff = daemon.store.effective_bindings(True, g)
                self.assertEqual(eff["build_tool_4"], "l1+dpad_up")


if __name__ == "__main__":
    unittest.main()
