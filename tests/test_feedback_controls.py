import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from gamepad.feedback_audio import Audio, DLL, PCM
from gamepad.feedback_config import Presets, defaults, merge
from gamepad.feedback_device import OFF
from gamepad.feedback_mixer import Mixer, Signal
from gamepad.feedback_service import FeedbackService


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.cfg = defaults()
        self.cfg["triggers"] = True
        self.cfg["tracks"]["Trigger"]["gain"] = 1.
        self.cfg["r2"]["force"] = 4

    def test_upgrade_preserves_old_customizations_and_first_backup(self):
        old = self.cfg
        for key in ("grips", "jump", "outputs"):
            del old[key]
        for effect in old["effects"].values():
            del effect["gain"]
        old["effects"]["TreeChop"]["ms"] = 300
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = json.dumps(old).encode()
            (root / "settings.json").write_bytes(original)
            store = Presets(root)
            self.assertFalse(store.error)
            self.assertTrue(store.config["jump"])
            self.assertEqual(store.config["effects"]["Footstep"]["gain"], 1)
            store.update({"outputs": {"r2": {"gain": .35}}, "jump": False})
            store.update({"effects": {"Footstep": {"enabled": False}}})
            cfg = Presets(root).config
            self.assertFalse(cfg["jump"])
            self.assertFalse(cfg["effects"]["Footstep"]["enabled"])
            self.assertEqual(cfg["effects"]["TreeChop"]["ms"], 300)
            self.assertEqual(cfg["outputs"]["r2"]["gain"], .35)
            self.assertEqual(cfg["r2"]["force"], 4)
            self.assertEqual((root / "settings.before-controls.json").read_bytes(), original)

    def test_invalid_controls(self):
        for patch in ({"jump": 0}, {"grips": "no"}, {"outputs": {"r2": {"gain": 1.1}}},
                      {"outputs": {"left": {"enabled": 1}}}, {"effects": {"Landing": {"gain": -.1}}}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                merge(self.cfg, patch)

    def test_jump_master_preserves_stage_choice_and_other_impacts(self):
        c = self.cfg
        stages = [dict(c["effects"]["Landing"], id=key) for key in ("JumpTakeoff", "Landing")]
        stages[0]["enabled"] = False
        c["jump"] = False
        mixer = Mixer(None)
        for stage in stages:
            self.assertFalse(mixer.play(c, stage, 1, {}))
        self.assertTrue(mixer.play(c, c["effects"]["TreeChop"], 1, {}))
        c["jump"] = True
        self.assertFalse(mixer.play(c, stages[0], 2, {}))
        self.assertTrue(mixer.play(c, stages[1], 2, {}))

    def test_independent_actuators_without_dll(self):
        c = self.cfg
        effect = dict(c["effects"]["TreeChop"], trigger="both")
        mixer = Mixer(None)
        mixer.play(c, effect, 1, {})
        c["outputs"]["left"]["enabled"] = False
        c["outputs"]["r2"]["gain"] = 0
        out = mixer.render(c, 1, False, True)
        self.assertEqual((out.left, out.r2), (0, OFF))
        self.assertGreater(out.right, 0)
        self.assertNotEqual(out.l2, OFF)
        c["grips"] = False
        c["outputs"]["r2"]["gain"] = 1
        c["outputs"]["l2"]["enabled"] = False
        out = mixer.render(c, 1.01, False, True)
        self.assertEqual((out.left, out.right, out.l2), (0, 0, OFF))
        self.assertNotEqual(out.r2, OFF)
        c["triggers"] = False
        self.assertEqual(mixer.render(c, 1.02, False, True).r2, OFF)

    def test_action_and_trigger_gains_stack(self):
        c = self.cfg
        def render(gain, trim):
            mixer = Mixer(None)
            c["outputs"]["r2"]["gain"] = trim
            mixer.play(c, dict(c["effects"]["TreeChop"], gain=gain), 1, {})
            return mixer.render(c, 1, False, True)
        full, action, side = render(1, 1), render(.5, 1), render(1, .5)
        self.assertAlmostEqual(full.left * .5, action.left)
        self.assertEqual(full.left, side.left)
        self.assertNotEqual(action.r2, full.r2)
        self.assertEqual(action.r2, side.r2)
        self.assertEqual(render(0, 1).r2, OFF)

    def test_muted_action_preview_still_respects_output_switches(self):
        c = self.cfg
        effect = dict(c["effects"]["FishingPull"], enabled=False, trigger="r2")
        mixer = Mixer(None)
        self.assertFalse(mixer.play(c, effect, 1, {}))
        self.assertTrue(mixer.play(c, effect, 1, {}, manual=True))
        c["grips"] = False
        c["outputs"]["r2"]["enabled"] = False
        out = mixer.render(c, 1, False, True)
        self.assertEqual((out.left, out.right, out.r2), (0, 0, OFF))

    def test_disabled_manual_channel_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            svc = FeedbackService(Presets(Path(folder)))
            svc.worker = SimpleNamespace(is_alive=lambda: True)
            svc.latest = (1, object(), 0, False)
            svc.store.update({"grips": False, "triggers": True, "outputs": {"r2": {"enabled": False}}})
            for op in ("ch3", "ch4", "rumble", "r2"):
                with self.assertRaises(ValueError):
                    svc.command(op, {})
            svc.command("l2", {})
            self.assertEqual(len(svc.commands), 1)
            svc.command("save", {"config": {"triggers": False}})
            self.assertFalse(svc.commands)


@unittest.skipUnless(DLL.is_file(), "build PetitAudio first")
class NativeControlTests(unittest.TestCase):
    def setUp(self):
        audio = Audio()
        self.addCleanup(audio.close)
        self.signal = Signal(audio.lib)
        self.cfg = defaults()
        self.mixer = Mixer(self.signal)
        self.signal.background[:] = [.4] * len(self.signal.background)

    def test_pcm_and_hid_peak_have_same_trims(self):
        c, s = self.cfg, self.signal
        base = self.mixer.render(c, 1, False, True)
        self.assertGreater(base.right, 0)
        c["outputs"]["right"]["gain"] = .25
        c["outputs"]["left"]["enabled"] = False
        hid = self.mixer.render(c, 1.01, False, True)
        self.assertEqual(hid.left, 0)
        self.assertAlmostEqual(hid.right, base.right * .25)
        hd = self.mixer.render(c, 1.02, True, True)
        self.assertEqual((hd.left, hd.right), (0, 0))
        self.assertFalse(any(s.block[::2]))
        self.assertAlmostEqual(max(s.block[1::2]), hid.right)
        c["grips"] = False
        self.mixer.render(c, 1.03, True, True)
        self.assertFalse(any(s.block))

    def test_step_mute_covers_accent_decay_and_stick_but_keeps_chop(self):
        c, s = self.cfg, self.signal
        step = c["effects"]["Footstep"]
        for mode in ("audio", "mixed"):
            c["mode"] = mode
            step["enabled"] = False
            for accent, moving in ((1., False), (.005, False), (0, True)):
                s.metrics[67] = accent
                self.mixer.render(c, 1, True, True, moving=moving)
                self.assertFalse(any(s.block))
            self.mixer.render(c, 1, True, True)
            self.assertGreater(max(s.peak), 0)
        self.assertTrue(self.mixer.play(c, c["effects"]["TreeChop"], 1, {}))
        self.mixer.render(c, 1, True, True, moving=True)
        self.assertGreater(max(s.peak), 0)

    def test_step_level_and_track_mute(self):
        c, s = self.cfg, self.signal
        s.metrics[67] = 1
        full = self.mixer.render(c, 1, False, True)
        c["effects"]["Footstep"]["gain"] = .5
        reduced = self.mixer.render(c, 1.01, False, True)
        self.assertGreater(reduced.left, 0)
        self.assertLess(reduced.left, full.left)
        c["tracks"]["Movement"]["enabled"] = False
        self.mixer.render(c, 1.02, True, True)
        self.assertFalse(any(s.block))

    def test_muted_event_suppresses_audio_without_blocking_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            svc = FeedbackService(Presets(Path(folder)))
            svc.audio = SimpleNamespace(read=PCM)
            svc.capturing = True
            svc.recording = None
            svc.mixer = self.mixer
            c = self.cfg
            c["jump"] = False
            events = iter(("Landing", "TreeChop"))
            svc.detector.detect = lambda *args: next(events)
            svc._capture(1, 1, c)
            self.assertFalse(self.mixer.voices)
            self.signal.background[:] = [.4] * len(self.signal.background)
            self.mixer.render(c, 1.03, True, True)
            self.assertFalse(any(self.signal.block))
            svc._capture(1, 1.05, c)
            self.mixer.render(c, 1.05, True, True)
            self.assertGreater(max(self.signal.peak), 0)
            self.mixer.clear()
            self.assertEqual(self.mixer.quiet_until, 0)
