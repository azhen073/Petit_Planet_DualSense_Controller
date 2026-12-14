"""Regression tests for all 9 high/medium-priority review audit findings:
1. Build mode sync waits for menu filtering & confirmed foreground delivery (no desync in dialogue/background).
2. Focus loss cancels delayed pending Enter / queued jobs while keeping keyup retry intact.
3. HudService.start(enable_native=True) enables native PetitHud.dll capture for Lite builds.
4. Malformed template manifest fields (short base_resolution / bad scales / bad confidence) never crash startup.
5. F8 pause / disconnect / stale HID / capture mode clears stale HUD highlights & active actions.
6. HUD auto-hide tracks Y axes, triggers, and touchpad activity (walking forward stays visible).
7. Switch nintendo_confirm_east swap highlights ONLY the pressed action (never both confirm & cancel).
8. Overlay stats() is read-only so workbench polling never steals Esc exit or drag events from _sync_once().
9. TargetTracker consecutive-frame confirmation rejects hit -> miss -> hit sequences.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

from gamepad.bindings import BindingStore
from gamepad.controller_abstraction import PhysicalButton
from gamepad.daemon import Daemon, Hub
from gamepad.engine import ConfigStore
from gamepad.haptic_config import HapticStore
from gamepad.hud_capture import WindowCapturer
from gamepad.hud_config import HudConfigStore
from gamepad.hud_overlay import NativeOverlayRenderer
from gamepad.hud_recognition import DetectionBox, TargetTracker, UiRecognizer
from gamepad.hud_service import HudService
from gamepad.menu_selection import MenuFrame, MenuLayout
from gamepad.model import Button, Device, Kind, Reading
from gamepad import sink as sm


def _make_daemon(root: Path, *, kind: Kind = Kind.XBOX) -> tuple[Daemon, Device]:
    daemon = Daemon(
        hub=Hub(),
        store=BindingStore(root / "bindings.json"),
        haptic_store=HapticStore(root / "haptics.json"),
        config_store=ConfigStore(root / "config.json"),
        hud_config_store=HudConfigStore(root / "hud_config.json"),
    )
    daemon.engine.config.menu_navigation = False
    daemon.engine.config.target_any_window = False
    daemon._maybe_switch_xinput_slot = lambda *_a: False
    dev = Device(index=0, name=f"Test {kind.value}", kind=kind, native_hid=(kind == Kind.SWITCH))
    daemon.devices = [dev]
    daemon._selected_device_id = dev.device_id
    return daemon, dev


class ReviewAuditFixesTests(unittest.TestCase):
    # ---- Issue 1: Build mode sync must wait for menu filter + confirmed foreground delivery ----
    def test_issue1_dialogue_and_background_y_never_toggle_build_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = _make_daemon(Path(tmp), kind=Kind.XBOX)
            events: list[tuple[int, bool]] = []
            daemon.sink._key = lambda vk, down: (events.append((vk, down)), True)[1]
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True

            # Case A: Game is in background -> pressing Y MUST NOT enter build mode
            with mock.patch.object(sm, "is_game_foreground", return_value=False), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=10.0):
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.NORTH}))
                daemon.step(1 / 120)
                self.assertFalse(daemon._build_mode)
                self.assertEqual(events, [])

            # Release Y
            with mock.patch.object(sm, "is_game_foreground", return_value=False), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=10.05):
                daemon.manager.read = lambda _d: Reading(connected=True)
                daemon.step(1 / 120)

            # Case B: Game is foreground, NPC dialogue active -> pressing Y is eaten by menu nav,
            # MUST NOT send K and MUST NOT enter build mode!
            daemon.engine.config.menu_navigation = True
            dialog_frame = MenuFrame(
                bounds=(0, 0, 1920, 1080),
                size=(550, 309),
                layout=MenuLayout("dialog", (((380, 160),), ((380, 190),))),
                captured_at=10.10,
            )
            daemon.menu_capture.latest = dialog_frame
            with mock.patch.object(sm, "is_game_foreground", return_value=True), \
                    mock.patch("gamepad.daemon.foreground_game_client", return_value=(0, 0, 1920, 1080)), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=10.12):
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.NORTH}))
                daemon.step(1 / 120)
                self.assertFalse(daemon._build_mode)
                self.assertNotIn((sm.VK["K"], True), events)

            # Exit dialogue & release Y, then press Y in foreground gameplay -> sends K AND enters build mode!
            daemon.menu_capture.latest = None
            daemon._menu_consuming = False
            daemon.engine.config.menu_navigation = False
            with mock.patch.object(sm, "is_game_foreground", return_value=True), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=10.40):
                daemon.manager.read = lambda _d: Reading(connected=True)
                daemon.step(1 / 120)
            with mock.patch.object(sm, "is_game_foreground", return_value=True), \
                    mock.patch("gamepad.daemon.time.monotonic", return_value=10.45):
                daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.NORTH}))
                daemon.step(1 / 120)
                self.assertTrue(daemon._build_mode)
                self.assertIn((sm.VK["K"], True), events)
                self.assertNotIn((sm.VK["F"], True), events)

    # ---- Issue 2: Focus loss cancels delayed Enter & queued jobs; keeps keyup retry ----
    def test_issue2_focus_loss_cancels_pending_enter_no_delayed_fire_on_return(self) -> None:
        sink = sm.InputSink()
        events: list[tuple[int, bool]] = []
        sink._key = lambda vk, down: (events.append((vk, down)), True)[1]
        sink._mouse_button = lambda which, down: True
        sink._move = lambda dx, dy: True
        alt, enter = sm.VK["LALT"], sm.VK["ENTER"]

        # 1) Foreground + mouse mode holds LALT
        with mock.patch.object(sm, "is_game_foreground", return_value=True):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                hold_alt_override=True, allow_any_window=False, now=1.00,
            )
            self.assertIn((alt, True), events)
            events.clear()

            # 2) Trigger chat -> releases LALT immediately & schedules pending Enter (+55ms)
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset({"chat"}),
                hold_alt_override=False, allow_any_window=False, now=1.01,
            )
            self.assertEqual(events, [(alt, False)])
            self.assertFalse(sink.has_pending_release())
            self.assertTrue(sink.has_pending_jobs())

        # 3) Game loses foreground BEFORE 55ms elapses -> pending Enter MUST be cancelled!
        events.clear()
        with mock.patch.object(sm, "is_game_foreground", return_value=False):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                hold_alt_override=False, allow_any_window=False, now=1.02,
            )
            self.assertFalse(sink.has_pending_jobs())

        # 4) 9 seconds later, game regains foreground -> MUST NOT fire stale Enter!
        with mock.patch.object(sm, "is_game_foreground", return_value=True):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                hold_alt_override=False, allow_any_window=False, now=10.02,
            )
            self.assertNotIn((enter, True), events)
            self.assertEqual(events, [])

    # ---- Issue 3: HudService.start(enable_native=True) enables native DLL capture ----
    def test_issue3_hud_start_enables_native_capturer_for_lite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_dll = mock.Mock()
            with mock.patch("gamepad.hud_capture._load_hud_dll", return_value=fake_dll):
                hud = HudService(
                    binding_store=BindingStore(root / "bindings.json"),
                    config_store=HudConfigStore(root / "hud_config.json"),
                    allow_native=False,
                )
                self.assertEqual(hud.capturer.stats()["backend"], "PIL Client Fallback")
                self.assertIsNone(hud.capturer._lib)

                # Enabling native on capturer via start(enable_native=True) switches to PetitHud DLL
                with mock.patch.object(hud.input_mode, "start"), \
                        mock.patch.object(hud.overlay, "start", return_value=False), \
                        mock.patch.object(hud, "_sync_loop"), \
                        mock.patch.object(hud, "_vision_loop"):
                    hud.start(enable_native=True)
                    try:
                        self.assertIs(hud.capturer._lib, fake_dll)
                        self.assertEqual(hud.capturer.stats()["backend"], "PetitHud PrintWindow (Client)")
                    finally:
                        hud.stop()

    # ---- Issue 4: Malformed template manifest entries never crash startup ----
    def test_issue4_malformed_template_manifest_does_not_crash_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # Create a real tiny grayscale PNG so manifest reaches base_resolution parsing
            from PIL import Image

            Image.fromarray(np.full((16, 16), 128, dtype=np.uint8)).save(tdir / "key_f.png")
            manifest = {
                "version": 1,
                "templates": [
                    {
                        "id": "short_res",
                        "key": "F",
                        "image": "key_f.png",
                        "base_resolution": [1920],  # Missing height! Used to raise IndexError
                        "scales": ["bad", 1.0],
                        "min_confidence": 0.88,
                    },
                    {
                        "id": "bad_conf",
                        "key": "E",
                        "image": "key_f.png",
                        "base_resolution": "not-a-list",
                        "min_confidence": "invalid",
                    },
                ],
            }
            (tdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            rec = UiRecognizer(builtin_dir=tdir, user_dir=tdir / "none")
            self.assertEqual(len(rec.templates), 1)
            self.assertEqual(rec.templates[0].template_id, "short_res")
            self.assertEqual(rec.templates[0].base_resolution, (1920, 1080))
            self.assertEqual(rec.templates[0].scales, (1.0,))

    # ---- Issue 5: F8 pause / disconnect clears stale HUD pressed buttons & active actions ----
    def test_issue5_pause_and_disconnect_clear_stale_hud_highlights(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = _make_daemon(Path(tmp), kind=Kind.XBOX)
            daemon.engine.config.target_any_window = True
            daemon.sink._key = lambda vk, down: True
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True

            # Active press populates HUD pressed buttons and active actions
            daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.SOUTH}))
            daemon.step(1 / 120)
            self.assertIn(PhysicalButton.FACE_SOUTH, daemon.hud._pressed_physical)
            self.assertIn("interact", daemon.hud._active_actions)

            # F8 pause (enabled=False) immediately clears HUD pressed & active actions
            daemon.set_enabled(False)
            daemon.step(1 / 120)
            self.assertEqual(daemon.hud._pressed_physical, frozenset())
            self.assertEqual(daemon.hud._active_actions, frozenset())

            # Re-enable, press again, then disconnect -> clears HUD highlights immediately
            daemon.set_enabled(True)
            daemon.manager.read = lambda _d: Reading(connected=True, pressed=frozenset({Button.WEST}))
            daemon.step(1 / 120)
            self.assertIn(PhysicalButton.FACE_WEST, daemon.hud._pressed_physical)

            daemon.manager.read = lambda _d: Reading(connected=False)
            daemon.step(1 / 120)
            self.assertEqual(daemon.hud._pressed_physical, frozenset())
            self.assertEqual(daemon.hud._active_actions, frozenset())

    # ---- Issue 6: HUD auto-hide tracks Y stick axes, triggers, and touchpad ----
    def test_issue6_hud_autohide_tracks_forward_walk_left_y_and_triggers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hud = HudService(
                binding_store=BindingStore(root / "bindings.json"),
                config_store=HudConfigStore(root / "hud_config.json"),
                allow_native=False,
            )
            hud.update_config({"hud": {"autoHideSeconds": 2.0, "hideWhenInactive": False}})
            dev = Device(index=0, name="Xbox", kind=Kind.XBOX)

            # Initial button press at t=1.0 sets last input time
            hud.publish_input(
                device=dev, all_devices=[dev],
                reading=Reading(connected=True, pressed=frozenset({Button.SOUTH})),
                pressed_buttons=frozenset({Button.SOUTH}),
                active_actions=frozenset({"interact"}),
                active_modifiers=frozenset(),
                build_mode=False, build_tool_group=0, nintendo_confirm_east=False,
                game_hwnd=1234, game_running=True, foreground=True, now=1.0,
            )
            self.assertEqual(hud._last_input_mono, 1.0)

            # Walking straight forward (left_y = 1.0, left_x = 0.0) at t=4.0 refreshes activity!
            hud.publish_input(
                device=dev, all_devices=[dev],
                reading=Reading(connected=True, left_x=0.0, left_y=1.0),
                pressed_buttons=frozenset(),
                active_actions=frozenset(),
                active_modifiers=frozenset(),
                build_mode=False, build_tool_group=0, nintendo_confirm_east=False,
                game_hwnd=1234, game_running=True, foreground=True, now=4.0,
            )
            self.assertEqual(hud._last_input_mono, 4.0)

            # Right stick Y pitch at t=5.0 also refreshes activity!
            hud.publish_input(
                device=dev, all_devices=[dev],
                reading=Reading(connected=True, right_y=-0.9),
                pressed_buttons=frozenset(),
                active_actions=frozenset(),
                active_modifiers=frozenset(),
                build_mode=False, build_tool_group=0, nintendo_confirm_east=False,
                game_hwnd=1234, game_running=True, foreground=True, now=5.0,
            )
            self.assertEqual(hud._last_input_mono, 5.0)

            # Trigger press at t=6.0 also refreshes activity!
            hud.publish_input(
                device=dev, all_devices=[dev],
                reading=Reading(connected=True, right_trigger=0.8),
                pressed_buttons=frozenset(),
                active_actions=frozenset(),
                active_modifiers=frozenset(),
                build_mode=False, build_tool_group=0, nintendo_confirm_east=False,
                game_hwnd=1234, game_running=True, foreground=True, now=6.0,
            )
            self.assertEqual(hud._last_input_mono, 6.0)

    # ---- Issue 7: Switch nintendo_confirm_east highlights ONLY confirm on physical East (A) ----
    def test_issue7_switch_confirm_east_highlights_only_confirm_not_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _dev = _make_daemon(Path(tmp), kind=Kind.SWITCH)
            daemon.engine.config.target_any_window = True
            daemon.engine.config.nintendo_confirm_east = True
            daemon.sink._key = lambda vk, down: True
            daemon.sink._mouse_button = lambda which, down: True
            daemon.sink._move = lambda dx, dy: True
            daemon.hud.update_config({"hud": {"theme": "switch", "layout": {"maxItems": 9}}})
            daemon._bg_monitor_active = True
            daemon._cached_game_status = {
                "game_running": True, "foreground": True, "game_hwnd": 1001,
                "game_pid": 1234, "game_title": "星布谷地", "is_admin": False,
                "game_elevated": False, "uipi_blocked": False,
                "fg_exe": "petitplanet.exe", "fg_title": "星布谷地", "fg_class": "UnityWndClass", "fg_matched": True,
            }

            # Press physical Switch East (A = Confirm when nintendo_confirm_east=True)
            daemon.manager.read = lambda _d: Reading(
                connected=True, kind=Kind.SWITCH, pressed=frozenset({Button.EAST})
            )
            daemon.step(1 / 120)

            # HUD must receive physical FACE_EAST (NOT swapped FACE_SOUTH)
            self.assertEqual(daemon.hud._pressed_physical, frozenset({PhysicalButton.FACE_EAST}))

            frame = daemon.hud._sync_once(now=2.0, poll_window=False)
            by_id = {it["id"]: it for it in frame.items}
            self.assertTrue(by_id["interact"]["pressed"])
            self.assertFalse(by_id["close_ui"]["pressed"])
            self.assertFalse(by_id["context_exit"]["pressed"])
            self.assertEqual(by_id["context_exit"]["hold_progress"], 0.0)

            # Now press physical Switch South (B = Cancel) -> ONLY cancel highlights, NOT interact!
            daemon.manager.read = lambda _d: Reading(
                connected=True, kind=Kind.SWITCH, pressed=frozenset({Button.SOUTH})
            )
            daemon.step(1 / 120)
            frame2 = daemon.hud._sync_once(now=2.1, poll_window=False)
            by_id2 = {it["id"]: it for it in frame2.items}
            self.assertFalse(by_id2["interact"]["pressed"])
            self.assertTrue(by_id2["close_ui"]["pressed"])

    # ---- Issue 8: Read-only stats() polling never steals Esc exit or drag events ----
    def test_issue8_workbench_state_poll_does_not_consume_overlay_edit_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class FakeOverlay:
                def __init__(self) -> None:
                    self._allow_native = False
                    self.available = True
                    self.exit_flag = True
                    self.drag_dx = 24.0
                    self.drag_dy = -16.0
                    self.submitted = []

                def stats(self) -> dict:
                    # Strictly read-only telemetry (matches fixed C++ get_stats)
                    return {
                        "active": True,
                        "visible": True,
                        "edit_mode": True,
                        "edit_exit_requested": self.exit_flag,
                        "drag_dx": self.drag_dx,
                        "drag_dy": self.drag_dy,
                        "fps": 60.0,
                        "backend": "Fake",
                    }

                def consume_edit_events(self) -> dict:
                    res = {
                        "edit_exit_requested": self.exit_flag,
                        "drag_dx": self.drag_dx,
                        "drag_dy": self.drag_dy,
                    }
                    self.exit_flag = False
                    self.drag_dx = 0.0
                    self.drag_dy = 0.0
                    return res

                def submit(self, frame) -> bool:
                    self.submitted.append(frame)
                    return True

            ov = FakeOverlay()
            hud = HudService(
                binding_store=BindingStore(root / "bindings.json"),
                config_store=HudConfigStore(root / "hud_config.json"),
                overlay=ov,  # type: ignore[arg-type]
                allow_native=False,
            )
            # The fake drag below uses one physical pixel per layout unit.
            # Do not inherit DPI from an actual game open during this test.
            hud._window_metrics["scale"] = 1.0
            hud.set_edit_mode(True)
            orig_x = hud.config_store.data["hud"]["layout"]["offsetX"]
            orig_y = hud.config_store.data["hud"]["layout"]["offsetY"]

            # Multiple workbench /api/hud/state polls MUST NOT steal pending edit events!
            _ = hud.state()
            _ = hud.state()
            self.assertTrue(ov.exit_flag)
            self.assertEqual(ov.drag_dx, 24.0)

            # Now _sync_once consumes them exactly once -> exits edit mode & applies offset!
            hud._sync_once(now=1.0, poll_window=False)
            self.assertFalse(hud._edit_mode)
            self.assertFalse(ov.exit_flag)
            self.assertEqual(hud.config_store.data["hud"]["layout"]["offsetX"], orig_x + 24)
            self.assertEqual(hud.config_store.data["hud"]["layout"]["offsetY"], orig_y - 16)

    # ---- Issue 9: Consecutive frame confirmation rejects hit -> miss -> hit ----
    def test_issue9_tracker_requires_consecutive_hits_before_confirming(self) -> None:
        tracker = TargetTracker(confirm_frames=2, max_miss_frames=3)
        det = DetectionBox(
            template_id="k_f", key_token="F",
            x=100, y=200, width=32, height=32,
            confidence=0.95, bg_argb=0xFF202020, bg_variance=10.0, strategy="opaque",
        )

        # Frame 1: hit -> unconfirmed
        self.assertEqual(tracker.update([det], now=1.0), [])
        # Frame 2: miss -> unconfirmed candidate MUST be dropped/reset!
        self.assertEqual(tracker.update([], now=1.05), [])
        # Frame 3: hit -> still only 1 consecutive hit, MUST NOT confirm!
        self.assertEqual(tracker.update([det], now=1.10), [])
        # Frame 4: consecutive hit #2 -> NOW confirms!
        confirmed = tracker.update([det], now=1.15)
        self.assertEqual(len(confirmed), 1)
        self.assertTrue(confirmed[0].confirmed)

        # Once confirmed, a single brief miss preserves track (anti-flicker)
        self.assertEqual(len(tracker.update([], now=1.20)), 1)
        self.assertEqual(len(tracker.update([det], now=1.25)), 1)

        # Exceeding max_miss_frames (4 consecutive misses) prunes confirmed track
        for i in range(4):
            res = tracker.update([], now=1.30 + i * 0.05)
        self.assertEqual(res, [])


if __name__ == "__main__":
    unittest.main()
