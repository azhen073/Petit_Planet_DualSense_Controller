"""Regression tests for all 9 audit findings (P0/P1/P2)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from gamepad.bindings import ACTION_CATALOG
from gamepad.daemon import Daemon, Hub
from gamepad.devices import (
    Device,
    GamepadManager,
    Reading,
    XINPUT_VIBRATION,
    XInputBackend,
    XInputFeedbackAdapter,
)
from gamepad.feedback_audio import Block, F, PCM
from gamepad.feedback_config import Presets
from gamepad.feedback_device import Output, RESET, Writer
from gamepad.feedback_mixer import Mixer
from gamepad.feedback_service import FeedbackService
from gamepad.hid_native import (
    GENERIC_READ,
    GENERIC_WRITE,
    INVALID_HANDLE_VALUE,
    NINTENDO_VID,
    NativeHidReader,
)
from gamepad.profiles import Kind


class _FakeXInputDll:
    def __init__(self, *, fail_zeros: int = 0) -> None:
        self.fail_zeros = fail_zeros
        self.calls: list[tuple[int, int, int, bool]] = []

    def XInputGetState(self, index, state_ptr):
        return 0

    def XInputSetState(self, index, vib_ptr):
        vib = ctypes.cast(vib_ptr, ctypes.POINTER(XINPUT_VIBRATION)).contents
        l_spd, r_spd = int(vib.wLeftMotorSpeed), int(vib.wRightMotorSpeed)
        if l_spd == 0 and r_spd == 0 and self.fail_zeros > 0:
            self.fail_zeros -= 1
            self.calls.append((int(index), l_spd, r_spd, False))
            return 1167
        self.calls.append((int(index), l_spd, r_spd, True))
        return 0


class _FakeSignal:
    def __init__(self) -> None:
        self.block = Block()
        self.background = Block()
        self.metrics = (F * 71)()
        self.peak = (F * 2)()
        self.lib = self

    def process(self, pcm, dsp, gait):
        pass

    def clear(self):
        pass

    def pp_mix_channels(self, block, background, gain, bed, peak, lg, rg):
        peak[0] = peak[1] = 0.0

    def pp_voice(self, block, params, pcm, history):
        pass


class _BacklogAudio:
    """Audio stub simulating 80 ms capture backlog (3840 frames)."""

    def __init__(self, initial_frames: int = 3840) -> None:
        self.buffered = initial_frames
        self.stats = [self.buffered, 0, 0, 0, 0]
        self.lib = None
        self._pcm = PCM()

    def endpoint(self, path, start=False):
        return {"id": "ep", "format": "48000 Hz · 4 ch", "key": "k"}

    def capture(self, pid):
        pass

    def read(self):
        self.buffered = max(0, self.buffered - 480)
        self.stats[0] = self.buffered
        return self._pcm

    def stop_capture(self):
        pass

    def stop_render(self):
        pass

    def write(self, block):
        return True

    def close(self):
        pass


def _prep_service(svc: FeedbackService, audio) -> None:
    svc.audio = audio
    svc.mixer = Mixer(_FakeSignal())
    svc.reader = svc.key = None
    svc.hd = svc.capturing = False
    svc.endpoint = {}
    svc.capture_status = svc.endpoint_status = ""
    svc.retry_cap = svc.retry_hd = svc.next_probe = 0
    svc.recording = None
    svc.unverified = ""
    svc.delay = None
    svc.full = 0
    svc.audio_clock = None


class AuditRegressionTests(unittest.TestCase):
    # ---- Issue 1: Emergency stop & muted grips must never fall through to raw rumble ----
    def test_issue1_emergency_stop_and_muted_grips_cannot_trigger_rumble(self) -> None:
        dll = _FakeXInputDll()
        xi = XInputBackend()
        xi.dll = dll
        xi.available = True
        mgr = GamepadManager(xinput=xi)

        hub = Hub()
        daemon = Daemon(hub)
        daemon.manager = mgr
        dev = Device(index=0, kind=Kind.XBOX, name="盖世小鸡 G7 SE", transport="xinput")
        daemon.devices = [dev]
        daemon._selected_device_id = dev.device_id

        with tempfile.TemporaryDirectory() as tmp:
            store = Presets(Path(tmp))
            svc = FeedbackService(store=store)
            daemon.feedback = svc

            # Case A: Emergency stop while FeedbackService has latest[1] == None
            svc.stop(True)
            self.assertIsNone(svc.latest[1])
            ok, reason, blocked = daemon.rumble_detailed(0.5, 0.25)
            self.assertFalse(ok)
            self.assertTrue(blocked)
            self.assertIn("紧急停止", reason)
            self.assertEqual(dll.calls, [])

            # Case B: Resumed, worker alive, grips muted -> rejected & NEVER falls back to manager.rumble
            svc.inhibit = False
            svc.store.update({"grips": False})
            svc.latest = (time.perf_counter(), mgr.feedback_reader(dev), 100, True)
            with mock.patch.object(svc.worker, "is_alive", return_value=True):
                ok2, reason2, blocked2 = daemon.rumble_detailed(0.5, 0.25)
            self.assertFalse(ok2)
            self.assertTrue(blocked2)
            self.assertTrue(reason2)
            self.assertEqual(dll.calls, [])

    # ---- Issue 2: Analog LT/RT triggers must be filtered as stale after pause/capture ----
    def test_issue2_held_rt_does_not_fire_use_tool_after_capture_or_pause(self) -> None:
        hub = Hub()
        daemon = Daemon(hub)
        dev = Device(index=0, kind=Kind.XBOX, name="Xbox 手柄", transport="xinput")
        daemon.devices = [dev]
        daemon._selected_device_id = dev.device_id
        daemon._rescan_at = time.monotonic() + 60.0

        rt_held = Reading(connected=True, name=dev.name, kind=Kind.XBOX, right_trigger=1.0)
        rt_released = Reading(connected=True, name=dev.name, kind=Kind.XBOX, right_trigger=0.0)
        applied_held: list[frozenset[str]] = []

        def fake_apply(**kwargs):
            applied_held.append(frozenset(kwargs.get("held_actions", ())))
            daemon.sink.last_send_ok = True
            return True

        with mock.patch.object(daemon, "_refresh_game_status", return_value={"game_pid": 999, "foreground": True, "game_running": True}), \
             mock.patch.object(daemon.sink, "apply_actions", side_effect=fake_apply):
            # Scenario A: Hold RT during capture, then cancel capture while still holding RT
            daemon.set_capture(True)
            with mock.patch.object(daemon.manager, "read", return_value=rt_held):
                daemon.step(0.01)
            daemon.set_capture(False)
            with mock.patch.object(daemon.manager, "read", return_value=rt_held):
                daemon.step(0.01)
            self.assertNotIn("use_tool", applied_held[-1])

            # Release RT, then press RT again -> now use_tool fires normally
            with mock.patch.object(daemon.manager, "read", return_value=rt_released):
                daemon.step(0.01)
            with mock.patch.object(daemon.manager, "read", return_value=rt_held):
                daemon.step(0.01)
            self.assertIn("use_tool", applied_held[-1])

            # Scenario B: Pause while holding RT, resume while still holding RT -> must NOT fire
            daemon.set_enabled(False)
            daemon.set_enabled(True)
            with mock.patch.object(daemon.manager, "read", return_value=rt_held):
                daemon.step(0.01)
            self.assertNotIn("use_tool", applied_held[-1])

    # ---- Issue 3: Motor stop failure keeps rumbling flag and retries ----
    def test_issue3_xinput_stop_failure_preserves_state_and_retries(self) -> None:
        dll = _FakeXInputDll(fail_zeros=2)
        xi = XInputBackend()
        xi.dll = dll
        xi.available = True

        self.assertTrue(xi.set_motors(0, 0.8, 0.5))
        self.assertIn(0, xi._rumbling)

        # set_motors(0, 0, 0) fails once -> slot MUST remain in _rumbling
        self.assertFalse(xi.set_motors(0, 0.0, 0.0))
        self.assertIn(0, xi._rumbling)

        # stop_rumble fails on 1st attempt (fail_zeros left=1), succeeds on 2nd attempt
        self.assertTrue(xi.stop_rumble(0, retries=3))
        self.assertNotIn(0, xi._rumbling)
        self.assertEqual(dll.calls[-1], (0, 0, 0, True))

    def test_issue3_writer_retries_failed_reset_on_disconnect(self) -> None:
        class FlakyStopReader:
            def __init__(self) -> None:
                self.states: list[Output] = []
                self.fail_next_reset = True

            def write_output(self, state: Output) -> bool:
                if state == RESET and self.states and self.fail_next_reset:
                    self.fail_next_reset = False
                    return False
                self.states.append(state)
                return True

        reader = FlakyStopReader()
        writer = Writer()
        writer.thread.start()
        try:
            writer.set(reader, Output(0.3, 0.3))
            time.sleep(0.05)
            # Clear desired reader -> first RESET fails, writer MUST retry and succeed!
            writer.set()
            time.sleep(0.09)
            self.assertEqual(reader.states[-1], RESET)
        finally:
            writer.close()

    # ---- Issue 4: XInput analog triggers appear in capture reading.pressed ----
    def test_issue4_xinput_analog_trigger_visible_in_capture_reading(self) -> None:
        hub = Hub()
        daemon = Daemon(hub)
        dev = Device(index=0, kind=Kind.XBOX, name="Xbox 手柄", transport="xinput")
        daemon.devices = [dev]
        daemon._selected_device_id = dev.device_id
        daemon._rescan_at = time.monotonic() + 60.0

        daemon.set_capture(True)
        rt_only = Reading(connected=True, name=dev.name, kind=Kind.XBOX, left_trigger=0.95, right_trigger=1.0)
        with mock.patch.object(daemon.manager, "read", return_value=rt_only), \
             mock.patch.object(daemon, "_refresh_game_status", return_value={"game_pid": 999, "foreground": True, "game_running": True}):
            daemon.step(0.01)

        snap = hub.snapshot()
        self.assertTrue(snap["capture_active"])
        self.assertIn("r2", snap["reading"]["pressed"])
        self.assertIn("l2", snap["reading"]["pressed"])

    # ---- Issue 5: Capture catch-up timeline is strictly monotonic ----
    def test_issue5_capture_catchup_timestamps_never_go_backwards(self) -> None:
        audio = _BacklogAudio(initial_frames=3840)  # 80 ms backlog
        seen_ts: list[float] = []

        with tempfile.TemporaryDirectory() as tmp:
            store = Presets(Path(tmp))
            store.update({"enabled": True})
            svc = FeedbackService(store=store, audio_factory=lambda: audio)
            _prep_service(svc, audio)
            orig_detect = svc.detector.detect

            def record_detect(bt, *args, **kwargs):
                seen_ts.append(round(bt, 6))
                return orig_detect(bt, *args, **kwargs)

            svc.detector.detect = record_detect
            svc._capture(1234, 5.08, store.config)
            # 10 ms later, 1 new block (480 frames) arrived while backlog drains
            audio.buffered += 480
            audio.stats[0] = audio.buffered
            svc._capture(1234, 5.09, store.config)

            self.assertEqual(len(seen_ts), 8)
            for earlier, later in zip(seen_ts, seen_ts[1:]):
                self.assertGreater(later, earlier, f"timestamp went backwards: {seen_ts}")

    # ---- Issue 6: First connect and post-save preserve fresh current-epoch action frames ----
    def test_issue6_first_connect_and_post_save_preserve_queued_vault(self) -> None:
        class _FakeReader:
            path = "xinput:0"
            feedback_kind = "xinput"
            feedback_name = "Xbox 手柄"
            supports_hd_audio = False
            supports_triggers = False
            feedback_ready = True
            usb_feedback_ready = True

            def write_output(self, state):
                return True

        reader = _FakeReader()
        audio = _BacklogAudio(initial_frames=0)
        with tempfile.TemporaryDirectory() as tmp:
            store = Presets(Path(tmp))
            store.update({"enabled": True})
            svc = FeedbackService(store=store, audio_factory=lambda: audio)
            _prep_service(svc, audio)

            # First connection: publish vault before first _tick()
            svc.publish(reader, {"game_pid": 100, "foreground": True}, frozenset({"vault"}), False, False, False)
            now = svc.latest[0] + 0.005
            svc._tick(now)
            self.assertEqual(svc.detector.vault.phase, "wait_takeoff")

            # After config save: epoch increments, new frame published with new epoch before next _tick()
            svc.command("save", {"config": {"gain": 0.55}})
            svc.publish(reader, {"game_pid": 100, "foreground": True}, frozenset({"vault"}), False, False, False)
            now2 = svc.latest[0] + 0.005
            svc._tick(now2)
            self.assertEqual(svc.detector.vault.phase, "wait_takeoff")

    # ---- Issue 7: Switch Pro feedback_ready requires writable handle and successful 48-01 ----
    def test_issue7_switch_pro_readonly_or_failed_handshake_is_not_feedback_ready(self) -> None:
        class _ReadOnlyKernel32:
            def CreateFileW(self, path, access, share, sec, disp, flags, tmpl):
                if access & GENERIC_WRITE:
                    return INVALID_HANDLE_VALUE
                return 42 if (access & GENERIC_READ) else INVALID_HANDLE_VALUE

            def CreateEventW(self, *_a):
                return 1

            def CloseHandle(self, _h):
                return 1

            def WriteFile(self, *_a):
                return 0

            def ReadFile(self, *_a):
                return 0

            def CancelIoEx(self, *_a):
                return 1

        reader = NativeHidReader(
            "\\\\?\\hid#vid_057e&pid_2009",
            NINTENDO_VID,
            0x2009,
            "Switch Pro 控制器",
            kernel32=_ReadOnlyKernel32(),
        )
        # Simulate start() read-only fallback without spinning background thread
        with mock.patch("gamepad.hid_native.threading.Thread"):
            self.assertTrue(reader.start())
        self.assertFalse(reader._writable)
        self.assertFalse(reader.switch_feedback_ready)
        self.assertFalse(reader.feedback_ready)

        # Writable handle, but 48-01 vibration enable failed -> also not feedback_ready
        reader2 = NativeHidReader("\\\\?\\hid#vid_057e&pid_2009", NINTENDO_VID, 0x2009, "Pro")
        reader2.connected = True
        reader2._writable = True
        reader2.handshake_results = {"80-02": True, "80-04": True, "03-30": True, "48-01": False}
        self.assertFalse(reader2.switch_feedback_ready)
        reader2.handshake_results["48-01"] = True
        self.assertTrue(reader2.switch_feedback_ready)

    # ---- Issue 8: Missing effect JSON does not crash FeedbackService or trigger emergency stop ----
    def test_issue8_missing_effect_asset_does_not_crash_feedback_service(self) -> None:
        audio = _BacklogAudio(initial_frames=0)
        with tempfile.TemporaryDirectory() as tmp:
            store = Presets(Path(tmp))
            store.update({"enabled": True})
            svc = FeedbackService(store=store, audio_factory=lambda: audio)
            _prep_service(svc, audio)
            # Simulate missing JumpTakeoff.json
            store.config["effects"].pop("JumpTakeoff", None)
            svc.detector.vault.phase = "wait_takeoff"
            with mock.patch.object(svc.detector, "detect", return_value="JumpTakeoff"):
                svc._capture(1234, 10.0, store.config)
            self.assertFalse(svc.inhibit)
            self.assertTrue(any("JumpTakeoff" in err for err in svc.errors))

    # ---- Issue 9: README matches actual B/O short/long defaults in bindings.py ----
    def test_issue9_readme_matches_bindings_b_short_long_defaults(self) -> None:
        by_id = {spec.id: spec for spec in ACTION_CATALOG}
        self.assertEqual(by_id["close_ui"].default_chord, "east")
        self.assertEqual(by_id["close_ui"].mode, "tap")
        self.assertEqual(by_id["context_exit"].default_chord, "east")
        self.assertEqual(by_id["context_exit"].mode, "long")

        readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
        self.assertIn("关闭当前界面 / 返回 / 手机 | `Esc` | 点按 | `B` / `○` 短按", readme)
        self.assertIn("场景按钮（星海=回家 / 拜访星球=离开） | 点击右上角手机形按钮 | 长按 0.35 秒 | `B` / `○` 长按", readme)


if __name__ == "__main__":
    unittest.main()
