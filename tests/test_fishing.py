import unittest

from gamepad.feedback_config import defaults
from gamepad.feedback_device import OFF
from gamepad.feedback_events import Detector, normalized
from gamepad.feedback_mixer import Mixer


def frame(rms, rise, levels):
    bins = [0.] * 64
    for i, value in zip((3, 8, 13, 23, 46), levels):
        bins[i] = value * rms
    return [rms, 0, rise] + bins + [0.] * 4


CAST = frame(.033, .012, (.14, .94, .18, .13, .08))
BITE = frame(.043, .029, (.13, .85, .22, .29, .34))
SPLASH = frame(.019, .003, (.15, .22, .08, .28, .85))
REEL = frame(.024, .012, (.12, .25, .32, .67, .55))
SILENCE = [0.] * 71


class FishingTests(unittest.TestCase):
    def setUp(self):
        self.d = Detector()
        self.mode = "audio"
        self.refs = ()

    def press(self, t, active):
        self.d.context(t, {"use_tool"} if active else set(), False, False, False)

    def listen(self, t, sound):
        return self.d.detect(t, sound, self.refs, self.mode, True)

    def cast(self):
        self.press(1, True)
        self.press(2, False)
        self.assertIsNone(self.listen(2.17, CAST))
        self.assertIsNone(self.listen(2.18, CAST))
        self.assertEqual(self.d.fishing.phase, "wait")

    def test_bite_before_input_only_once_then_reel(self):
        for self.mode in ("audio", "event", "mixed"):
            with self.subTest(mode=self.mode):
                self.d.reset()
                self.cast()
                self.assertIsNone(self.listen(2.45, SPLASH))
                self.assertIsNone(self.listen(13, BITE))
                self.assertEqual(self.listen(13.04, SPLASH), "FishingBite")
                self.assertIsNone(self.listen(13.11, BITE))
                self.assertIsNone(self.listen(13.14, SPLASH))
                self.press(13.38, True)
                self.assertIsNone(self.listen(13.4, SILENCE))
                self.assertEqual(self.listen(13.51, REEL), "FishingPull")
                self.assertIsNone(self.listen(13.65, REEL))
                self.press(14, False)
                self.assertEqual(self.d.fishing.phase, "idle")

    def test_no_guess_from_tool_or_single_frame_template(self):
        self.refs = [("FishingBite", True, normalized(BITE[3:67]))]
        self.mode = "mixed"
        self.press(1, True)
        self.assertIsNone(self.listen(1.1, BITE))
        self.press(1.13, False)
        self.listen(1.30, CAST)
        self.listen(1.31, CAST)
        self.assertIsNone(self.listen(2.8, BITE))
        self.assertIsNone(self.listen(2.85, SPLASH))
        self.assertIsNone(self.listen(3, REEL))

    def test_non_bites_and_timeout(self):
        self.cast()
        for t, sound in ((2.35, BITE), (2.38, SPLASH), (4, SPLASH), (5, BITE),
                         (5.25, SPLASH), (6, SILENCE), (63, BITE), (63.04, SPLASH)):
            self.assertIsNone(self.listen(t, sound))
        self.assertEqual(self.d.fishing.phase, "idle")

    def test_cancellation_and_recast(self):
        for actions, build, menu in ((set(), True, False), (set(), False, True),
                                     ({"close_ui"}, False, False), ({"use_tool"}, False, False)):
            self.d.reset()
            self.cast()
            self.listen(4, BITE)
            self.d.context(4.01, actions, False, build, menu)
            self.assertIsNone(self.listen(4.04, SPLASH))
        self.d.reset()
        self.assertIsNone(self.listen(5, BITE))
        self.assertIsNone(self.listen(5.04, SPLASH))

    def test_negative_veto_uses_attack_and_disarms_reeling(self):
        self.cast()
        self.refs = [("FishingBite", False, normalized(BITE[3:67]))]
        self.listen(4, BITE)
        self.assertIsNone(self.listen(4.04, SPLASH))
        self.assertEqual(self.d.log[-1]["event"], "Unknown")
        self.press(4.3, True)
        self.assertIsNone(self.listen(4.45, REEL))

    def test_reel_requires_recent_bite_and_sound(self):
        self.cast()
        self.listen(4, BITE)
        self.listen(4.04, SPLASH)
        self.press(7, True)
        self.assertIsNone(self.listen(7.11, REEL))
        self.assertIsNone(self.listen(8, REEL))

    def test_grip_impact_and_release_on_reel_cancel(self):
        cfg, mixer = defaults(), Mixer(None)
        cfg["triggers"] = True
        self.assertTrue(mixer.play(cfg, cfg["effects"]["FishingBite"], 1., {}))
        hit = mixer.render(cfg, 1., False, True, pulling=False)
        self.assertEqual(hit.r2, OFF)
        self.assertGreater(min(hit.left, hit.right), 0)
        pull = cfg["effects"]["FishingPull"]
        self.assertTrue(mixer.play(cfg, pull, 1.4, {}))
        start = mixer.render(cfg, 1.4, False, True, pulling=True)
        self.assertEqual(start.r2[0], 0x26)
        self.assertLess(start.right, hit.right)
        self.assertEqual(mixer.render(cfg, 1.41, True, True, pulling=False).r2, OFF)
        self.assertFalse(mixer.voices)
        mixer.play(cfg, pull, 2., {}, manual=True)
        self.assertNotEqual(mixer.render(cfg, 2., True, False, pulling=False).r2, OFF)
