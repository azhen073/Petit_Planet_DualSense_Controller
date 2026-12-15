"""Regression tests for feedback stability, timeout isolation, queue retention, and limiter separation."""
from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from gamepad.feedback_audio import Audio, Block, DLL, F, PCM
from gamepad.feedback_config import Presets, defaults
from gamepad.feedback_device import OFF
from gamepad.feedback_mixer import Mixer, Signal
from gamepad.feedback_service import FeedbackService


class FakeUsbReader:
    path = "usb-dualsense"

    def __init__(self, ready: bool = True) -> None:
        self.usb_feedback_ready = ready
        self.packets: list[bytes] = []

    def write_feedback(self, data: bytes) -> bool:
        self.packets.append(data)
        return True


class FakeAudio:
    def __init__(self, *, backlog_frames: int = 0) -> None:
        self.stats = [backlog_frames, 0, 0, 480, 0]
        self.captures = 0
        self.stop_captures = 0
        self.stop_renders = 0
        self.reads = 0
        self.writes = 0
        self.pcm = PCM()

    def endpoint(self, path, start=False):
        return {"id": "fake-ep", "format": "48000 Hz · 4 ch", "key": "fake-key"}

    def capture(self, pid):
        self.captures += 1

    def read(self):
        self.reads += 1
        if self.stats[0] >= 480:
            self.stats[0] -= 480
        return self.pcm

    def write(self, block):
        self.writes += 1
        return True

    def stop_render(self):
        self.stop_renders += 1

    def stop_capture(self):
        self.stop_captures += 1

    def close(self):
        pass


def _make_service(root: Path, audio: FakeAudio | None = None) -> tuple[FeedbackService, FakeAudio]:
    svc = FeedbackService(Presets(root))
    svc.store.update({"enabled": True, "triggers": True})
    fa = audio or FakeAudio()
    svc.audio = fa
    svc.mixer = Mixer(None)
    sig_lib = SimpleNamespace(
        pp_voice=lambda *args: None,
        pp_mix_channels=lambda block, bg, gain, bed, peak, lg, rg: (
            peak.__setitem__(0, .2 if svc.mixer.voices else 0.),
            peak.__setitem__(1, .2 if svc.mixer.voices else 0.),
        ),
    )
    svc.mixer.signal = SimpleNamespace(
        lib=sig_lib,
        process=lambda *args: None,
        clear=lambda: None,
        metrics=(F * 71)(),
        background=Block(),
        block=Block(),
        peak=(F * 2)(),
    )
    svc.reader = svc.key = None
    svc.hd = svc.capturing = False
    svc.endpoint = {}
    svc.capture_status = svc.endpoint_status = ""
    svc.retry_cap = svc.retry_hd = svc.next_probe = 0
    svc.recording = None
    svc.unverified = ""
    svc.delay = None
    svc.full = 0
    return svc, fa


class FeedbackStabilityTests(unittest.TestCase):
    def test_brief_mapping_stall_does_not_disconnect_or_reset_state(self) -> None:
        """Reproduces the 181 ms audit stall: must stay connected and preserve voices & detectors."""
        with tempfile.TemporaryDirectory() as tmp:
            svc, fa = _make_service(Path(tmp))
            reader = FakeUsbReader(ready=True)
            svc.latest = (10.0, reader, 1234, True)
            svc._tick(10.01)
            self.assertTrue(svc.status["usb"])
            self.assertTrue(svc.capturing)

            # Arm active fishing wait state, airborne jump state, and an active 500 ms voice
            svc.detector.fishing.enter("wait", 10.01)
            svc.detector.vault.phase = "airborne"
            svc.detector.vault.takeoff_at = 10.01
            long_chop = dict(svc.store.config["effects"]["TreeChop"], ms=500)
            self.assertTrue(svc.mixer.play(svc.store.config, long_chop, 10.01, {}))
            stops_before = fa.stop_captures

            # Simulate 250 ms mapping-thread stall (> old 180 ms timeout, < 2.5 s hang abort)
            svc._tick(10.26)
            self.assertTrue(svc.status["usb"])
            self.assertEqual(svc.capturing, True)
            self.assertEqual(fa.stop_captures, stops_before)
            self.assertEqual(svc.detector.fishing.phase, "wait")
            self.assertEqual(svc.detector.vault.phase, "airborne")
            self.assertEqual([v.effect["id"] for v in svc.mixer.voices], ["TreeChop"])
            self.assertEqual(svc.stalls, 1)
            self.assertGreaterEqual(svc.max_input_lag_ms, 250.0)
            self.assertEqual(svc.interrupts[-1]["reason"], "mapping_stall")

            # Real mapping-thread hang (> 2.5 s) DOES engage failsafe disconnect
            svc._tick(12.60)
            self.assertFalse(svc.status["usb"])
            self.assertEqual(svc.status["output"], "已停止")
            self.assertEqual(svc.interrupts[-1]["reason"], "mapping_timeout")

    def test_true_usb_disconnect_still_stops_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc, fa = _make_service(Path(tmp))
            reader = FakeUsbReader(ready=True)
            svc.latest = (10.0, reader, 1234, True)
            svc._tick(10.01)
            self.assertTrue(svc.status["usb"])
            stops_before = fa.stop_captures

            reader.usb_feedback_ready = False
            svc._tick(10.02)
            self.assertFalse(svc.status["usb"])
            self.assertEqual(fa.stop_captures, stops_before + 1)
            self.assertEqual(svc.interrupts[-1]["reason"], "reader_lost")

    def test_recovery_preserves_first_queued_jump_and_extended_frame_window(self) -> None:
        """First vault press upon recovery and 180 ms delayed frames must NOT be dropped."""
        with tempfile.TemporaryDirectory() as tmp:
            svc, _fa = _make_service(Path(tmp))
            reader = FakeUsbReader(ready=True)

            # Start paused (game not in foreground)
            svc.latest = (10.0, reader, 1234, False)
            svc._tick(10.01)
            self.assertEqual(svc.detector.vault.phase, "idle")

            # Game regains foreground AND user presses jump (vault) in the exact recovery frame
            svc.latest = (10.20, reader, 1234, True)
            svc.frames.append((10.20, svc.epoch, frozenset({"vault", "interact"}), False, False, False))
            # Even if feedback tick wakes 180 ms later (previously dropped at 100 ms), it must arm!
            svc._tick(10.38)
            self.assertEqual(svc.detector.vault.phase, "wait_takeoff")
            self.assertEqual(svc.expired_frames, 0)

            # Pre-stop epoch frames must be ignored; ancient > 450 ms frames must be counted
            svc.frames.append((10.40, svc.epoch - 1, frozenset({"use_tool"}), False, False, False))
            svc.frames.append((9.80, svc.epoch, frozenset({"use_tool"}), False, False, False))
            svc.latest = (10.45, reader, 1234, True)
            svc._tick(10.46)
            self.assertIsNone(svc.detector.chop.pressed)
            self.assertEqual(svc.expired_frames, 1)
            self.assertEqual(svc.interrupts[-1]["reason"], "frame_expired")

    def test_capture_catchup_drains_backlog_with_strict_10ms_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fa = FakeAudio(backlog_frames=1920)  # 40 ms backlog -> 1 normal + 3 catch-up blocks
            svc, _ = _make_service(Path(tmp), audio=fa)
            seen_ts: list[float] = []
            svc.detector.detect = lambda t, *args, **kwargs: (seen_ts.append(round(t, 4)), None)[1]
            svc.capturing = True
            svc.latest = (5.0, FakeUsbReader(), 1234, True)

            svc._capture(1234, 5.05, svc.store.config)
            self.assertEqual(fa.reads, 4)
            self.assertEqual(svc.capture_catchups, 3)
            self.assertEqual(seen_ts, [5.02, 5.03, 5.04, 5.05])

    @unittest.skipUnless(DLL.is_file(), "build PetitAudio first")
    def test_background_6s_cooldown_never_silences_discrete_actions(self) -> None:
        """6 s continuous ambient bed cools down background ONLY; Landing/TreeChop/FishingBite still fire."""
        audio = Audio()
        self.addCleanup(audio.close)
        sig = Signal(audio.lib)
        cfg = defaults()
        cfg.update(triggers=True, gain=.96)
        cfg["tracks"]["Trigger"]["gain"] = 1.
        cfg["r2"].update(mode="vibration", force=4, start=1, end=9)
        m = Mixer(sig)

        # Continuous background rumble for > 6 s triggers background cooldown
        sig.background[:] = [.4] * len(sig.background)
        self.assertGreater(m.render(cfg, 1.0, False, True).left, 0)
        muted = m.render(cfg, 7.01, False, True)
        self.assertEqual((muted.left, muted.right), (0, 0))
        self.assertEqual(m.bg_limit_hits, 1)
        self.assertEqual(m.voice_limit_hits, 0)

        # Inside the 1 s background cooldown (t=7.30), background alone stays muted...
        still_muted = m.render(cfg, 7.20, False, True)
        self.assertEqual((still_muted.left, still_muted.right), (0, 0))

        # ...but discrete Landing, FishingBite, TreeChop, and MiningHit MUST still fire cleanly!
        for t, key, want_r2 in (
            (7.30, "Landing", False),
            (7.50, "FishingBite", False),
            (7.70, "TreeChop", True),
            (7.90, "MiningHit", True),
        ):
            m.voices.clear()
            m.cooldown.clear()
            self.assertTrue(m.play(cfg, cfg["effects"][key], t, {}))
            out = m.render(cfg, t, False, True)
            self.assertGreater(max(out.left, out.right), 0, f"{key} was wrongly silenced during bg cooldown")
            if want_r2:
                self.assertNotEqual(out.r2, OFF, f"{key} R2 trigger was wrongly silenced during bg cooldown")

        # After cooldown ends (t >= 8.05), background resumes automatically
        m.voices.clear()
        self.assertGreater(m.render(cfg, 8.10, False, True).left, 0)

    def test_runaway_continuous_voice_still_protected_by_6s_safety_cut(self) -> None:
        cfg = defaults()
        m = Mixer(None)
        stuck = dict(cfg["effects"]["TreeChop"], ms=3000)
        # Keep chaining voices nonstop for > 6 s without a 50 ms break
        m.play(cfg, stuck, 1.0, {}, manual=True)
        self.assertGreater(m.render(cfg, 1.0, False, False).left, 0)
        m.play(cfg, stuck, 4.0, {}, manual=True)
        self.assertGreater(m.render(cfg, 4.0, False, False).left, 0)
        m.play(cfg, stuck, 7.05, {}, manual=True)
        cut = m.render(cfg, 7.05, False, False)
        self.assertEqual((cut.left, cut.right), (0, 0))
        self.assertEqual(m.voice_limit_hits, 1)
        self.assertFalse(m.voices)

    def test_xinput_clear_feedback_spawns_no_threads_and_battery_is_cached(self) -> None:
        """XInput (e.g. GameSir) clear_feedback/battery must not spawn 120Hz threads or IOCTL storms."""
        from unittest import mock
        from gamepad.devices import GamepadManager, XInputBackend
        from gamepad.model import Device, Kind

        class FakeXInputDll:
            def __init__(self) -> None:
                self.set_calls = 0
                self.bat_calls = 0

            def XInputSetState(self, index, ptr):
                self.set_calls += 1
                return 0

            def XInputGetBatteryInformation(self, index, dev_type, ptr):
                self.bat_calls += 1
                return 0

        dll = FakeXInputDll()
        xi = XInputBackend()
        xi.dll = dll
        xi.available = True
        mgr = GamepadManager(xinput=xi)
        dev = Device(index=0, kind=Kind.XBOX, name="GameSir Cyclone 2", transport="xinput")

        with mock.patch("gamepad.devices.threading.Thread") as thread_cls:
            for _ in range(120):
                self.assertTrue(mgr.clear_feedback(dev))
            self.assertEqual(thread_cls.call_count, 0)
            self.assertEqual(dll.set_calls, 0)

            # Even rumble(0.0) spawns zero threads
            self.assertTrue(xi.rumble(0, 0.0, 0.02))
            self.assertEqual(thread_cls.call_count, 0)
            self.assertEqual(dll.set_calls, 1)

        # Battery query is cached across 120 Hz reads (only 1 syscall within 5s window)
        for _ in range(120):
            xi.battery(0)
        self.assertEqual(dll.bat_calls, 1)


if __name__ == "__main__":
    unittest.main()
