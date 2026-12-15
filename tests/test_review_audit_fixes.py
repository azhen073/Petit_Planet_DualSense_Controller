"""Regression tests for high-priority review audit findings:
1. Build mode sync waits for menu filtering & confirmed foreground delivery (no desync in dialogue/background).
2. Focus loss cancels delayed pending Enter / queued jobs while keeping keyup retry intact.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from gamepad.bindings import BindingStore
from gamepad.daemon import Daemon, Hub
from gamepad.engine import ConfigStore
from gamepad.haptic_config import HapticStore
from gamepad.menu_selection import MenuFrame, MenuLayout
from gamepad.model import Button, Device, Kind, Reading
from gamepad import sink as sm


def _make_daemon(root: Path, *, kind: Kind = Kind.XBOX) -> tuple[Daemon, Device]:
    daemon = Daemon(
        hub=Hub(),
        store=BindingStore(root / "bindings.json"),
        haptic_store=HapticStore(root / "haptics.json"),
        config_store=ConfigStore(root / "config.json"),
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


if __name__ == "__main__":
    unittest.main()
