import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from gamepad.feedback_config import Presets, defaults
from gamepad.feedback_device import OFF
from gamepad.feedback_events import Detector, normalized
from gamepad.feedback_mixer import Mixer
from gamepad.feedback_service import FeedbackService


def frame(rms, rise, bands):
    bins = [0.] * 64
    for i, level in zip((2, 5, 11, 20, 40), bands):
        bins[i] = level * rms
    return [rms, 0., rise] + bins + [0.] * 4


EARLY_AXE = frame(.028, .014, (.18, .92, .25, .18, .10))
STRIKE = frame(.063, .035, (.69, .63, .26, .21, .07))
EMPTY_SWING = frame(.049, .022, (.18, .91, .25, .23, .12))
DIP = frame(.012, 0., (.45, .86, .16, .15, .12))
CRACK = frame(.024, .012, (.21, .40, .55, .58, .35))
ROCK_THUD = frame(.041, .015, (.75, .52, .22, .22, .20))
SILENCE = [0.] * 71
TOOL = frozenset({"use_tool"})


class MiningTests(unittest.TestCase):
    def setUp(self):
        self.d = Detector()

    def press(self, t=1.0):
        self.d.context(t, TOOL, False, False, False)

    def detect(self, t, metrics, templates=(), mode="audio", chop=True, mining=True):
        return self.d.detect(t, metrics, templates, mode, chop, mining_enabled=mining)

    def test_mining_hit_all_modes_and_second_strike(self):
        for mode in ("audio", "event", "mixed"):
            with self.subTest(mode=mode):
                self.d.reset()
                self.d.log.clear()
                for t in (1.0, 2.5):
                    self.press(t)
                    self.assertIsNone(self.detect(t + .44, STRIKE, mode=mode))
                    self.d.context(t + .46, set(), False, False, False)
                    self.assertIsNone(self.detect(t + .49, DIP, mode=mode))
                    self.assertIsNone(self.detect(t + .51, CRACK, mode=mode))
                    self.assertEqual(self.detect(t + .54, ROCK_THUD, mode=mode), "MiningHit")
                    self.assertIsNone(self.detect(t + .56, ROCK_THUD, mode=mode))
                self.assertEqual(len(self.d.log), 2)

    def test_holding_does_not_rearm_and_no_press_is_silent(self):
        # No use_tool press -> silent
        self.assertIsNone(self.detect(.44, STRIKE))
        self.assertIsNone(self.detect(.49, DIP))
        self.assertIsNone(self.detect(.51, CRACK))
        self.assertIsNone(self.detect(.54, ROCK_THUD))

        # Press and hold does not rearm second strike
        self.press(1.0)
        self.detect(1.44, STRIKE)
        self.detect(1.49, DIP)
        self.detect(1.51, CRACK)
        self.assertEqual(self.detect(1.54, ROCK_THUD), "MiningHit")
        self.press(2.5)  # still held
        self.detect(2.94, STRIKE)
        self.detect(2.99, DIP)
        self.detect(3.01, CRACK)
        self.assertIsNone(self.detect(3.04, ROCK_THUD))

    def test_empty_swing_early_axe_and_timeout_rejected(self):
        # Empty pickaxe swing (mid-band whoosh, no low strike, no crack/thud)
        self.press(1.0)
        self.assertIsNone(self.detect(1.40, EMPTY_SWING))
        self.assertIsNone(self.detect(1.46, DIP))
        self.assertIsNone(self.detect(1.51, CRACK))
        self.assertIsNone(self.detect(1.54, ROCK_THUD))

        # Early axe swing vetoes MiningHit even if chop_enabled=False
        self.d.reset()
        self.press(2.0)
        self.assertIsNone(self.detect(2.24, EARLY_AXE, chop=False))
        self.assertIsNone(self.detect(2.44, STRIKE, chop=False))
        self.assertIsNone(self.detect(2.49, DIP, chop=False))
        self.assertIsNone(self.detect(2.51, CRACK, chop=False))
        self.assertIsNone(self.detect(2.54, ROCK_THUD, chop=False))

        # Strike + dip without crack -> rejected
        self.d.reset()
        self.press(3.0)
        self.detect(3.44, STRIKE)
        self.detect(3.49, DIP)
        self.assertIsNone(self.detect(3.54, ROCK_THUD))

        # Late rock thud past 0.65s window -> rejected
        self.d.reset()
        self.press(4.0)
        self.detect(4.44, STRIKE)
        self.detect(4.49, DIP)
        self.detect(4.51, CRACK)
        self.assertIsNone(self.detect(4.70, ROCK_THUD))

    def test_cancel_and_disable(self):
        for menu, building in ((True, False), (False, True), (False, False)):
            self.d.reset()
            self.press(1.0)
            self.detect(1.44, STRIKE)
            self.detect(1.49, DIP)
            self.detect(1.51, CRACK)
            if menu or building:
                self.d.context(1.52, set(), False, building, menu)
            else:
                self.d.reset()
            self.assertIsNone(self.detect(1.54, ROCK_THUD))

        self.d.reset()
        self.press(2.0)
        self.detect(2.44, STRIKE, mining=False)
        self.detect(2.49, DIP, mining=False)
        self.detect(2.51, CRACK, mining=False)
        self.assertIsNone(self.detect(2.54, ROCK_THUD, mining=False))

    def test_templates_cannot_bypass_or_override_veto(self):
        vector = normalized(ROCK_THUD[3:67])
        for mode in ("audio", "event", "mixed"):
            for rival in (("MiningHit", False, vector), ("TreeChop", True, vector)):
                self.d.reset()
                self.press(1.0)
                refs = [("MiningHit", True, vector)]
                # Single-frame positive template alone must not fire
                self.assertIsNone(self.detect(1.20, ROCK_THUD, refs, mode))
                # Full sequence vetoed by negative template or positive TreeChop rival
                self.detect(1.44, STRIKE, refs, mode)
                self.detect(1.49, DIP, refs, mode)
                self.detect(1.51, CRACK, refs, mode)
                self.assertIsNone(self.detect(1.54, ROCK_THUD, refs + [rival], mode))
                self.assertEqual(self.d.log[-1]["event"], "Unknown")

    def test_mining_r2_impact_boost_matches_tree_chop_and_routes_via_service(self):
        cfg = defaults()
        cfg.update(triggers=True, gain=.96)
        cfg["tracks"]["Trigger"]["gain"] = 1
        cfg["r2"].update(mode="vibration", force=4, start=1, end=9)
        self.assertEqual(cfg["effects"]["MiningHit"]["trigger"], "r2")
        self.assertEqual(cfg["effects"]["MiningHit"]["wave"], "sweep")

        mixer = Mixer(None)
        effect = dict(cfg["effects"]["MiningHit"], ms=1500)
        mixer.play(cfg, effect, 1., {})
        out = mixer.render(cfg, 1., True, True)
        # Front 200 ms heavy R2 vibration boost, then drops at 200 ms and resets at 300 ms
        self.assertEqual(out.r2, bytes.fromhex("26 fe 03 f8 ff ff 3f 00 00 23 00"))
        self.assertEqual(mixer.render(cfg, 1.21, True, True).r2[3] & 56, 3 << 3)
        self.assertEqual(mixer.render(cfg, 1.31, True, True).r2, OFF)

        # End-to-end FeedbackService._capture() routing
        for mode in ("audio", "event", "mixed"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as root:
                events = []
                svc = FeedbackService(Presets(Path(root)), on_game_event=lambda e, c: events.append(e))
                scfg = svc.store.config
                scfg.update(mode=mode, triggers=True)
                svc.audio = SimpleNamespace(read=lambda: b"")
                svc.mixer = Mixer(None)
                svc.mixer.signal = SimpleNamespace(process=lambda *args: None, metrics=STRIKE)
                svc.capturing, svc.recording = True, None
                svc.detector.context(1.0, TOOL, False, False, False)
                svc._capture(42, 1.44, scfg)
                self.assertFalse(svc.mixer.voices)
                self.assertGreaterEqual(svc.mixer.duck, 1.62)
                svc.mixer.signal.metrics = DIP
                svc._capture(42, 1.49, scfg)
                svc.mixer.signal.metrics = CRACK
                svc._capture(42, 1.51, scfg)
                svc.mixer.signal.metrics = ROCK_THUD
                svc._capture(42, 1.54, scfg)
                svc._capture(42, 1.55, scfg)
                self.assertEqual(events, ["MiningHit"])
                svc.mixer.signal = None
                out_live = svc.mixer.render(scfg, 1.55, False, True)
                self.assertGreater(out_live.right, 0)
                self.assertGreater(out_live.left, 0)
                self.assertEqual(out_live.l2, OFF)
                self.assertEqual(out_live.r2[0], 0x26)


if __name__ == "__main__":
    unittest.main()
