import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from gamepad.feedback_config import Presets, defaults
from gamepad.feedback_device import OFF
from gamepad.feedback_events import Detector, normalized
from gamepad.feedback_mixer import Mixer
from gamepad.feedback_service import FeedbackService


def transient(rms, rise, bands):
    bins = [0.] * 64
    for i, level in zip((2, 5, 11, 20, 40), bands):
        bins[i] = level * rms
    return [rms, 0, rise] + bins + [0] * 4


SWING = transient(.027, .012, (.17, .92, .26, .21, .11))
WOOD = transient(.062, .051, (.32, .65, .59, .27, .24))
MISS = transient(.073, .034, (.11, .84, .43, .31, .08))
TOOL = frozenset({"use_tool"})


class ChopTests(unittest.TestCase):
    def setUp(self):
        self.detector = Detector()

    def press(self, t=1.0):
        self.detector.context(t, TOOL, False, False, False)

    def detect(self, t, metrics, templates=(), mode="audio", enabled=True):
        return self.detector.detect(t, metrics, templates, mode, enabled)

    def test_release_before_contact_and_second_swing(self):
        for t in (1., 2.):
            self.press(t)
            self.assertIsNone(self.detect(t + .22, SWING))
            self.detector.context(t + .29, set(), False, False, False)
            self.assertEqual(self.detect(t + .45, WOOD), "TreeChop")
            self.assertIsNone(self.detect(t + .49, WOOD))
        self.assertEqual(len(self.detector.log), 2)

    def test_holding_does_not_rearm(self):
        self.press()
        self.detect(1.2, SWING)
        self.assertEqual(self.detect(1.45, WOOD), "TreeChop")
        self.press(2)
        self.detect(2.22, SWING)
        self.assertIsNone(self.detect(2.45, WOOD))

    def test_no_drop_requires_sustained_low_note_after_swing(self):
        tone = transient(.047, 0., (.44, .89, .12, .05, .03))
        self.press()
        self.assertIsNone(self.detect(1.28, SWING))
        self.assertIsNone(self.detect(1.51, tone))
        self.assertEqual(self.detect(1.52, tone), "TreeChop")
        self.assertIsNone(self.detect(1.53, tone))
        self.detector.reset()
        self.press()
        self.assertIsNone(self.detect(1.39, MISS))
        self.assertIsNone(self.detect(1.41, tone))
        self.assertIsNone(self.detect(1.48, tone))
        self.assertIsNone(self.detect(1.54, tone))
        self.assertIsNone(self.detect(1.55, tone))

    def test_no_tool_miss_late_weak_or_wrong_sound(self):
        self.detect(.2, SWING)
        self.assertIsNone(self.detect(.45, WOOD))
        self.press()
        self.assertIsNone(self.detect(1.39, MISS))
        self.assertIsNone(self.detect(1.45, WOOD))
        self.press(1.6)
        self.assertIsNone(self.detect(1.83, SWING))
        self.assertIsNone(self.detect(2.05, WOOD))
        self.detector.reset()
        self.press()
        self.detect(1.27, SWING)
        self.assertIsNone(self.detect(1.36, WOOD))
        self.assertIsNone(self.detect(1.42, SWING))
        self.assertIsNone(self.detect(1.45, transient(.05, .04, (1, 0, .5, 0, 0))))
        self.assertIsNone(self.detect(1.47, transient(.05, .006, (.32, .65, .59, .27, .24))))
        self.assertIsNone(self.detect(1.7, WOOD))

    def test_cancel_and_disable(self):
        for menu, building in [(True, False), (False, True), (False, False)]:
            self.detector.reset()
            self.press()
            self.detect(1.2, SWING)
            if menu or building:
                self.detector.context(1.3, set(), False, building, menu)
            else:
                self.detector.reset()
            self.assertIsNone(self.detect(1.45, WOOD))
        self.press()
        self.detect(1.2, SWING)
        self.assertIsNone(self.detect(1.45, WOOD, enabled=False))

    def test_templates_cannot_bypass_pair_or_negative_veto(self):
        vector = normalized(WOOD[3:67])
        for mode in ("audio", "event", "mixed"):
            for rival in (("TreeChop", False, vector), ("MiningHit", True, vector)):
                self.detector.reset()
                self.press()
                refs = [("TreeChop", True, vector)]
                self.assertIsNone(self.detect(1.18, WOOD, refs, mode))
                self.detect(1.23, SWING, refs, mode)
                self.assertIsNone(self.detect(1.45, WOOD, refs + [rival], mode))
                self.assertEqual(self.detector.log[-1]["event"], "Unknown")

    def test_capture_routes_once_and_resets_r2(self):
        for mode in ("audio", "event", "mixed"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as root:
                events = []
                svc = FeedbackService(Presets(Path(root)), on_game_event=lambda e, c: events.append(e))
                cfg = svc.store.config
                cfg.update(mode=mode, triggers=True)
                svc.audio = SimpleNamespace(read=lambda: b"")
                svc.mixer = Mixer(None)
                svc.mixer.signal = SimpleNamespace(process=lambda *args: None, metrics=SWING)
                svc.capturing, svc.recording = True, None
                svc.detector.context(1, TOOL, False, False, False)
                svc._capture(42, 1.22, cfg)
                self.assertFalse(svc.mixer.voices)
                svc.mixer.signal.metrics = WOOD
                svc._capture(42, 1.45, cfg)
                svc._capture(42, 1.46, cfg)
                self.assertEqual(events, ["TreeChop"])
                svc.mixer.signal = None
                out = svc.mixer.render(cfg, 1.46, False, True)
                self.assertGreater(out.right, out.left)
                self.assertGreater(out.left, 0)
                self.assertEqual(out.l2, OFF)
                self.assertEqual(out.r2[0], 0x26)
                self.assertEqual(out.r2[9], 35)
                for frame in range(1, 15):
                    out = svc.mixer.render(cfg, 1.46 + .01 * frame, True, True)
                self.assertEqual(out.r2, OFF)
                self.assertTrue(out.audio)

    def test_global_trigger_switch_is_independent_of_grips(self):
        cfg = defaults()
        mixer = Mixer(None)
        mixer.play(cfg, cfg["effects"]["TreeChop"], 1., {})
        out = mixer.render(cfg, 1., False, True)
        self.assertEqual(out.r2, OFF)
        self.assertGreater(out.right, 0)

    def test_top_vibration_attack_is_bounded_to_chop_and_r2(self):
        cfg = defaults()
        cfg.update(triggers=True, gain=.96)
        cfg["tracks"]["Trigger"]["gain"] = 1
        cfg["r2"].update(force=4, start=1, end=9)
        cfg["l2"] = dict(cfg["r2"])
        mixer = Mixer(None)
        effect = dict(cfg["effects"]["TreeChop"], ms=1500, trigger="both")
        mixer.play(cfg, effect, 1., {})
        out = mixer.render(cfg, 1., True, True)
        self.assertEqual(out.r2, bytes.fromhex("26 fe 03 f8 ff ff 3f 00 00 23 00"))
        self.assertEqual(out.l2[3] & 56, 3 << 3)
        self.assertEqual(mixer.render(cfg, 1.21, True, True).r2, out.l2)
        self.assertEqual(mixer.render(cfg, 1.31, True, True).r2, OFF)
        for key, mode, level in (("BuildingPlace", "vibration", 4), ("TreeChop", "fixed", 4),
                                 ("TreeChop", "vibration", 3)):
            mixer.clear()
            cfg["r2"].update(mode=mode, force=level)
            mixer.play(cfg, dict(effect, id=key), 2., {})
            block = mixer.render(cfg, 2., True, True).r2
            self.assertEqual(block[3] & 56, (level - 1) << 3)
