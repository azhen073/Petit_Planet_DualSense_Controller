import json
from pathlib import Path
import tempfile
import unittest

from gamepad.feedback_config import Presets, defaults
from gamepad.feedback_device import OFF
from gamepad.feedback_events import Detector
from gamepad.feedback_mixer import Mixer


def frame(rms, rise, levels):
    bins = [0.] * 64
    for k, v in levels.items():
        bins[k] = v * rms
    return [rms, 0, rise] + bins + [0.] * 4


class FeedbackTuningTests(unittest.TestCase):
    def test_wood_follows_delayed_swing_despite_earlier_ambient_noise(self):
        d = Detector()
        d.context(1., {"use_tool"}, False, False, False)
        for t, m in [(1.22, frame(.0095, .0021, {5: .74, 2: .65})),
                     (1.36, frame(.022, .008, {5: .94, 11: .2}))]:
            self.assertIsNone(d.detect(t, m, [], "audio", True))
        crack = frame(.063, .056, {2: .33, 5: .62, 11: .60, 20: .29, 40: .24})
        self.assertEqual(d.detect(1.54, crack, [], "audio", True), "TreeChop")
        self.assertIsNone(d.detect(1.55, crack, [], "audio", True))

    def test_lower_volume_crack_and_single_empty_swing(self):
        d = Detector()
        d.context(1., {"use_tool"}, False, False, False)
        d.detect(1.29, frame(.014, .006, {5: 1}), [], "audio", True)
        crack = frame(.021, .009, {2: .33, 5: .57, 11: .62, 20: .32, 40: .21})
        self.assertEqual(d.detect(1.48, crack, [], "audio", True), "TreeChop")
        d.reset()
        d.context(2., {"use_tool"}, False, False, False)
        self.assertIsNone(d.detect(2.38, frame(.06, .03, {5: 1}), [], "audio", True))
        self.assertIsNone(d.detect(2.54, crack, [], "audio", True))

    def test_sweep_with_one_noisy_block_and_soft_landing(self):
        d = Detector()
        if not hasattr(d, "vault"):
            self.skipTest("requires vault detector")
        d.context(1., {"vault"}, False, False, False)
        events = []
        for i, pitch in enumerate((4, 4, 5, 5, 6, 6, 7, 7, 8)):
            m = frame(.017, .002, {pitch: 1, 40: .55 if i == 4 else .15})
            events.append(d.detect(1.42 + i * .01, m, [], "audio", True))
        self.assertEqual([x for x in events if x], ["JumpTakeoff"])
        self.assertIsNone(d.detect(1.60, frame(.003, 0, {2: 1}), [], "audio", True))
        self.assertEqual(d.detect(1.80, frame(.0052, .0016, {2: 1}), [], "audio", True), "Landing")

    def test_legacy_envelope_upgrade_preserves_controls_and_custom_sound(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            old = defaults()
            del old["tuning"]
            bite = old["effects"]["FishingBite"]
            bite.update(track="Interaction", hz=132, endHz=58, ms=240, attack=2, decay=145,
                        sustain=.84, release=55, repeats=1, gain=.67, trigger="l2", enabled=False)
            old["effects"]["Landing"]["hz"] = 149
            original = json.dumps(old).encode()
            (path / "settings.json").write_bytes(original)
            store = Presets(path)
            self.assertFalse(store.error)
            new = store.config["effects"]["FishingBite"]
            self.assertEqual((new["repeats"], new["track"]), (2, "Impact"))
            self.assertEqual((new["gain"], new["trigger"], new["enabled"]), (.67, "l2", False))
            self.assertEqual(store.config["effects"]["Landing"]["hz"], 149)
            store.update({"effects": {"FishingBite": {"ms": 266}}})
            self.assertEqual((path / "settings.before-tuning.json").read_bytes(), original)
            self.assertEqual(Presets(path).config["effects"]["FishingBite"]["ms"], 266)
            bite["hz"] = 170
            (path / "settings.json").write_bytes(json.dumps(old).encode())
            custom = Presets(path).config["effects"]["FishingBite"]
            self.assertEqual((custom["track"], custom["hz"], custom["repeats"]), ("Interaction", 170, 1))

    def test_bite_double_pulse_and_reel_cutover(self):
        c = defaults()
        c["gain"] = .96
        c["tracks"]["Interaction"]["gain"] = .4
        c["tracks"]["Impact"]["gain"] = 1
        mix = Mixer(None)
        self.assertTrue(mix.play(c, c["effects"]["FishingBite"], 1., {}))
        out = [mix.render(c, 1. + i / 100, False, True) for i in range(25)]
        self.assertGreater(out[2].left, .4)
        self.assertEqual(out[15].right, 0)
        self.assertGreater(out[21].right, .4)
        self.assertEqual(out[21].r2, OFF)
        self.assertTrue(mix.play(c, c["effects"]["FishingPull"], 1.25, {}))
        self.assertLess(mix.render(c, 1.25, False, True).right, .22)
        self.assertEqual([v.effect["id"] for v in mix.voices], ["FishingPull"])
