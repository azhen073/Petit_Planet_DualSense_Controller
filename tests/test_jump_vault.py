import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from gamepad.feedback_config import Presets, defaults
from gamepad.feedback_device import OFF
from gamepad.feedback_events import Detector, normalized
from gamepad.feedback_mixer import Mixer
from gamepad.feedback_service import FeedbackService


def tone_frame(bin_idx, rms, rise=0.002, high=0.0):
    bins = [0.] * 64
    bins[bin_idx] = rms
    if high > 0:
        bins[40] = high * rms
    return [rms, rms, rise] + bins + [0.] * 4


def landing_frame(rms=0.011, rise=0.0025, low_ratio=0.75):
    bins = [0.] * 64
    bins[1] = low_ratio * rms
    bins[5] = (1.0 - low_ratio) * rms
    return [rms, rms, rise] + bins + [0.] * 4


QUIET = [0.001, 0.001, 0.0] + [0.0001] * 64 + [0.] * 4
VAULT = frozenset({"vault", "interact"})


def sweep_frames(t0, bins=(4, 5, 6, 7, 8, 9, 10), rms_values=(0.012, 0.016, 0.022, 0.029, 0.032, 0.026, 0.018)):
    return [(t0 + i * 0.01, tone_frame(b, r)) for i, (b, r) in enumerate(zip(bins, rms_values))]


class JumpVaultTests(unittest.TestCase):
    def setUp(self):
        self.d = Detector()

    def press_vault(self, t, active=True):
        self.d.context(t, VAULT if active else set(), False, False, False)

    def feed_sweep(self, t0, mode="audio", templates=(), enabled=True):
        out = []
        for t, frame in sweep_frames(t0):
            ev = self.d.detect(t, frame, templates, mode, True, vault_enabled=enabled)
            if ev:
                out.append((t, ev))
        return out

    def test_two_stage_takeoff_and_landing_all_modes(self):
        for mode in ("audio", "event", "mixed"):
            with self.subTest(mode=mode):
                self.d.reset()
                self.d.log.clear()
                self.press_vault(1.0, True)
                self.press_vault(1.08, False)
                takeoffs = self.feed_sweep(1.40, mode=mode)
                self.assertEqual([e for _, e in takeoffs], ["JumpTakeoff"])
                t_takeoff = takeoffs[0][0]
                self.assertEqual(self.d.vault.phase, "airborne")
                # Mid-air quiet frames establish floor
                for k in range(8, 20):
                    self.assertIsNone(self.d.detect(t_takeoff + k * 0.01, QUIET, (), mode, True))
                # Landing thump inside [0.20, 0.45]
                self.assertEqual(self.d.detect(t_takeoff + 0.28, landing_frame(), (), mode, True), "Landing")
                self.assertEqual(self.d.vault.phase, "idle")
                # Subsequent thump does not double-fire
                self.assertIsNone(self.d.detect(t_takeoff + 0.30, landing_frame(), (), mode, True))
                self.assertEqual(len(self.d.log), 2)
                self.assertEqual(self.d.log[-2]["event"], "JumpTakeoff")
                self.assertEqual(self.d.log[-1]["event"], "Landing")

    def test_requires_vault_press_and_holding_does_not_rearm(self):
        # No vault press -> silent even on real sweep + landing
        self.assertEqual(self.feed_sweep(1.40), [])
        self.assertIsNone(self.d.detect(1.75, landing_frame(), (), "audio", True))

        # Press and hold vault -> first jump succeeds, holding does not rearm second
        self.press_vault(2.0, True)
        self.assertEqual([e for _, e in self.feed_sweep(2.40)], ["JumpTakeoff"])
        self.assertEqual(self.d.detect(2.74, landing_frame(), (), "audio", True), "Landing")
        self.press_vault(3.0, True)  # still held, no rising edge
        self.assertEqual(self.feed_sweep(3.40), [])

    def test_negative_audio_rejected(self):
        # Flat tone at bin 6
        self.press_vault(1.0, True)
        for i in range(8):
            self.assertIsNone(self.d.detect(1.40 + i * 0.01, tone_frame(6, 0.028), (), "audio", True))
        self.assertEqual(self.d.vault.phase, "wait_takeoff")

        # Downward sweep 10 -> 4
        self.d.reset()
        self.press_vault(2.0, True)
        for i, b in enumerate((10, 9, 8, 7, 6, 5, 4)):
            self.assertIsNone(self.d.detect(2.40 + i * 0.01, tone_frame(b, 0.028), (), "audio", True))

        # Oscillating BGM chord (drops >=2 bins after reaching bin 6+) is rejected
        self.d.reset()
        self.press_vault(2.5, True)
        for i, b in enumerate((5, 4, 6, 7, 5, 7, 8)):
            self.assertIsNone(self.d.detect(2.90 + i * 0.01, tone_frame(b, 0.024), (), "audio", True))

        # High-frequency noisy burst fails purity gate
        self.d.reset()
        self.press_vault(3.0, True)
        for i, b in enumerate((4, 5, 6, 7, 8, 9, 10)):
            self.assertIsNone(self.d.detect(3.40 + i * 0.01, tone_frame(b, 0.028, high=0.5), (), "audio", True))

        # Faint sweep below peak_rms >= 0.018
        self.d.reset()
        self.press_vault(4.0, True)
        for i, b in enumerate((4, 5, 6, 7, 8, 9, 10)):
            self.assertIsNone(self.d.detect(4.40 + i * 0.01, tone_frame(b, 0.012), (), "audio", True))

        # Sweep after 0.72s timeout
        self.d.reset()
        self.press_vault(5.0, True)
        self.assertEqual(self.feed_sweep(5.80), [])
        self.assertEqual(self.d.vault.phase, "idle")

        # Landing outside airborne window (>0.45s) times out cleanly
        self.d.reset()
        self.press_vault(7.0, True)
        takeoffs = self.feed_sweep(7.40)
        self.assertEqual(len(takeoffs), 1)
        t0 = takeoffs[0][0]
        self.assertIsNone(self.d.detect(t0 + 0.12, landing_frame(), (), "audio", True))
        self.assertIsNone(self.d.detect(t0 + 0.50, landing_frame(), (), "audio", True))
        self.assertEqual(self.d.vault.phase, "idle")

    def test_cancellation_and_disable(self):
        for actions, build, menu in (
            (set(), True, False),
            (set(), False, True),
            ({"close_ui"}, False, False),
            ({"context_exit"}, False, False),
        ):
            self.d.reset()
            self.press_vault(1.0, True)
            self.d.context(1.10, actions, False, build, menu)
            self.assertEqual(self.d.vault.phase, "idle")
            self.assertEqual(self.feed_sweep(1.40), [])

        # Disabled vault flag suppresses both stages
        self.d.reset()
        self.press_vault(2.0, True)
        self.assertEqual(self.feed_sweep(2.40, enabled=False), [])

    def test_midair_tap_preserves_landing_and_queues_next_jump(self):
        self.press_vault(1.0, True)
        self.press_vault(1.05, False)
        takeoffs = self.feed_sweep(1.40)
        t0 = takeoffs[0][0]
        # Tap A again while airborne
        self.press_vault(t0 + 0.12, True)
        self.press_vault(t0 + 0.16, False)
        self.assertEqual(self.d.vault.phase, "airborne")
        self.assertIsNone(self.d.detect(t0 + 0.14, QUIET, (), "audio", True))
        # Landing still fires!
        self.assertEqual(self.d.detect(t0 + 0.28, landing_frame(), (), "audio", True), "Landing")
        # Queued press keeps next takeoff armed
        self.assertEqual(self.d.vault.phase, "wait_takeoff")

    def test_templates_cannot_bypass_or_override_negative_veto(self):
        peak_vec = normalized(tone_frame(8, 0.032)[3:67])
        land_vec = normalized(landing_frame()[3:67])
        for mode in ("audio", "event", "mixed"):
            self.d.reset()
            self.press_vault(1.0, True)
            # Single-frame positive template alone must NOT bypass JumpVault
            refs = [("JumpTakeoff", True, peak_vec), ("Landing", True, land_vec)]
            self.assertIsNone(self.d.detect(1.20, tone_frame(8, 0.032, rise=0.02), refs, mode, True))
            self.assertIsNone(self.d.detect(1.25, landing_frame(0.03, 0.02), refs, mode, True))

            # Negative template vetoes JumpTakeoff AND disarms Landing
            self.d.reset()
            self.press_vault(2.0, True)
            neg = [("JumpTakeoff", False, peak_vec)]
            self.assertEqual(self.feed_sweep(2.40, mode=mode, templates=neg), [])
            self.assertEqual(self.d.vault.phase, "idle")
            self.assertEqual(self.d.log[-1]["event"], "Unknown")
            self.assertIsNone(self.d.detect(2.74, landing_frame(), neg, mode, True))

    def test_presets_upgrade_and_two_stage_haptic_feel(self):
        cfg = defaults()
        self.assertIn("JumpTakeoff", cfg["effects"])
        self.assertIn("Landing", cfg["effects"])
        takeoff = cfg["effects"]["JumpTakeoff"]
        landing = cfg["effects"]["Landing"]
        # Takeoff is lighter, shorter, and sweeps upward; Landing is heavier, longer, and sweeps downward
        self.assertLess(takeoff["hz"], takeoff["endHz"])
        self.assertGreater(landing["hz"], landing["endHz"])
        self.assertLess(takeoff["ms"], landing["ms"])
        self.assertLess(max(takeoff["left"], takeoff["right"]), max(landing["left"], landing["right"]))

        # Old settings.json without JumpTakeoff loads cleanly and inherits JumpTakeoff
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = dict(cfg)
            legacy["effects"] = {k: v for k, v in cfg["effects"].items() if k != "JumpTakeoff"}
            (root / "settings.json").write_text(json.dumps(legacy), encoding="utf8")
            store = Presets(root)
            self.assertEqual(store.error, "")
            self.assertIn("JumpTakeoff", store.config["effects"])

        # Mixer renders distinct lighter takeoff vs stronger landing, triggers stay OFF
        mixer = Mixer(None)
        cfg["triggers"] = True
        self.assertTrue(mixer.play(cfg, takeoff, 1.0, {}))
        out_takeoff = mixer.render(cfg, 1.01, False, True)
        self.assertEqual(out_takeoff.l2, OFF)
        self.assertEqual(out_takeoff.r2, OFF)
        self.assertGreater(max(out_takeoff.left, out_takeoff.right), 0)

        mixer.clear()
        self.assertTrue(mixer.play(cfg, landing, 2.0, {}))
        out_landing = mixer.render(cfg, 2.01, False, True)
        self.assertEqual(out_landing.l2, OFF)
        self.assertEqual(out_landing.r2, OFF)
        self.assertGreater(out_landing.left, out_takeoff.left)
        self.assertGreater(out_landing.right, out_takeoff.right)

    def test_service_capture_routes_two_stages_and_per_stage_toggles(self):
        for mode in ("audio", "event", "mixed"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as root:
                events = []
                svc = FeedbackService(Presets(Path(root)), on_game_event=lambda e, c: events.append(e))
                cfg = svc.store.config
                cfg.update(mode=mode)
                svc.audio = SimpleNamespace(read=lambda: b"")
                svc.mixer = Mixer(None)
                svc.mixer.signal = SimpleNamespace(process=lambda *args: None, metrics=QUIET)
                svc.capturing, svc.recording = True, None

                svc.detector.context(1.0, VAULT, False, False, False)
                svc.detector.context(1.08, set(), False, False, False)
                for t, frame in sweep_frames(1.40):
                    svc.mixer.signal.metrics = frame
                    svc._capture(42, t, cfg)
                self.assertEqual(events, ["JumpTakeoff"])
                self.assertEqual([v.effect["id"] for v in svc.mixer.voices], ["JumpTakeoff"])

                t_takeoff = svc.detector.vault.takeoff_at
                svc.mixer.signal.metrics = QUIET
                svc._capture(42, t_takeoff + 0.12, cfg)
                svc.mixer.signal.metrics = landing_frame()
                svc._capture(42, t_takeoff + 0.28, cfg)
                self.assertEqual(events, ["JumpTakeoff", "Landing"])
                self.assertIn("Landing", [v.effect["id"] for v in svc.mixer.voices])

        # Disabling JumpTakeoff alone still lets Landing play after verified takeoff
        with tempfile.TemporaryDirectory() as root:
            svc = FeedbackService(Presets(Path(root)))
            cfg = svc.store.config
            cfg["effects"]["JumpTakeoff"]["enabled"] = False
            svc.audio = SimpleNamespace(read=lambda: b"")
            svc.mixer = Mixer(None)
            svc.mixer.signal = SimpleNamespace(process=lambda *args: None, metrics=QUIET)
            svc.capturing, svc.recording = True, None
            svc.detector.context(1.0, VAULT, False, False, False)
            for t, frame in sweep_frames(1.40):
                svc.mixer.signal.metrics = frame
                svc._capture(42, t, cfg)
            self.assertFalse(svc.mixer.voices)
            t_takeoff = svc.detector.vault.takeoff_at
            svc.mixer.signal.metrics = QUIET
            svc._capture(42, t_takeoff + 0.12, cfg)
            svc.mixer.signal.metrics = landing_frame()
            svc._capture(42, t_takeoff + 0.28, cfg)
            self.assertEqual([v.effect["id"] for v in svc.mixer.voices], ["Landing"])


if __name__ == "__main__":
    unittest.main()
