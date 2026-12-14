import base64
import io
import math
from pathlib import Path
import tempfile
import unittest
import wave
import time

from gamepad.feedback_audio import Audio, DLL, PCM
from gamepad.feedback_config import Presets, defaults, merge, decode_wav
from gamepad.feedback_events import Detector, Dataset
from gamepad.feedback_mixer import Mixer, Signal
from gamepad.feedback_service import FeedbackService


class ConfigTests(unittest.TestCase):
    def test_store_legacy_and_future(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / "haptics.json"
            old.write_text('{"enabled":true}')
            store = Presets(root)
            store.update({"effects": {"TreeChop": {"hz": 135}}})
            self.assertEqual(Presets(root).config["effects"]["TreeChop"]["hz"], 135)
            self.assertFalse(store.config["enabled"])
            self.assertEqual(old.read_text(), '{"enabled":true}')
            store.file.write_text('{"version":42}')
            with self.assertRaises(ValueError):
                Presets(root).update({})
            self.assertEqual(store.file.read_text(), '{"version":42}')

    def test_reject_invalid(self):
        for patch in ({"gain": math.nan}, {"triggers": 1}, {"dsp": {"lowPass": 100, "highPass": 120}},
                      {"l2": {"start": 9}}, {"effects": {"Rain": {"wav": "../"}}},
                      {"effects": {"Rain": {"attack": -1}}}, {"gain": True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                merge(defaults(), patch)

    def test_quad_import_and_resampling(self):
        data = io.BytesIO()
        with wave.open(data, "wb") as w:
            w.setparams((4, 2, 24000, 0, "NONE", ""))
            w.writeframes(bytes([1, 0, 2, 0, 3, 0, 4, 0]) * 32)
        with tempfile.TemporaryDirectory() as root:
            p = Presets(Path(root))
            key = p.upload(base64.b64encode(data.getvalue()))
            p.update({"effects": {"Rain": {"wav": key, "wave": "wav"}}})
            self.assertEqual(p.samples[key], bytes([3, 0, 4, 0]) * 64)
        with self.assertRaises(ValueError):
            decode_wav(data.getvalue()[:-1])

    def test_context_required_and_negative_veto(self):
        d = Detector()
        v = [1.] + [0.] * 63
        metrics = [.2, .12, .05] + v
        refs = [("MiningHit", True, v)]
        self.assertIsNone(d.match(1, metrics, refs))
        d.context(1, {"use_tool"}, False, False, False)
        self.assertIsNone(d.match(1, metrics, []))
        self.assertIsNone(d.match(1, metrics, refs + [("MiningHit", False, v)]))
        self.assertEqual(d.match(1.1, metrics, refs), "MiningHit")
        self.assertIsNone(d.match(1.12, metrics, refs))
        self.assertIsNone(d.match(1.6, metrics, refs))

    def test_label_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Dataset(Path(tmp))
            d.label((bytes(3840), [.1] * 64, .1), "Footstep", False)
            self.assertEqual(len(d.templates), 1)
            self.assertTrue(Path(d.export([])).exists())
            d.remove(next(iter(d.items)))
            self.assertFalse(d.templates)

    def test_no_dll_fallback_safety(self):
        class Reader:
            usb_feedback_ready = True
            path = "fake"

            def __init__(self):
                self.logs = []

            def write_feedback(self, data):
                self.logs.append(data)
                return True
        with tempfile.TemporaryDirectory() as tmp:
            def fail():
                raise OSError("模拟故障")
            engine = FeedbackService(Presets(Path(tmp)), fail)
            reader = Reader()
            engine.start()
            try:
                engine.publish(reader, {}, set(), False, False, False)
                engine.command("rumble", {})
                time.sleep(.12)
                self.assertTrue(any(p[3] for p in reader.logs))
                engine.command("stop", {})
                time.sleep(.05)
                self.assertFalse(reader.logs[-1][3])
                with self.assertRaises(ValueError):
                    engine.command("rumble", {})
            finally:
                engine.close()
            self.assertFalse(engine.worker.is_alive())


@unittest.skipUnless(DLL.is_file(), "build PetitAudio first")
class DSPTests(unittest.TestCase):
    def setUp(self):
        self.audio = Audio()
        self.addCleanup(self.audio.close)
        self.s = Signal(self.audio.lib)
        self.cfg = defaults()

    def test_process_and_fft(self):
        cfg = self.cfg["dsp"]
        pcm = PCM(*(int(9000*math.sin(math.tau*(i//2)*187.5/48000)) for i in range(960)))
        self.s.process(pcm, cfg)
        self.assertGreater(self.s.metrics[2], .1)
        self.assertEqual(max(range(64), key=lambda i: self.s.metrics[3+i]), 2)
        for _ in range(70):
            self.s.process(PCM(), cfg)
        self.assertLess(max(self.s.background), .0001)

    def test_waveforms_limiting_mixing_and_cooldown(self):
        cfg, s = self.cfg, self.s
        m = Mixer(s)
        for key, effect in cfg["effects"].items():
            self.assertTrue(m.play(cfg, effect, 0, {}))
            self.assertFalse(m.play(cfg, effect, .01, {}))
            m.render(cfg, .01, True, True)
            self.assertGreater(max(s.block), 0)
            m.clear()
        for _ in range(12):
            m.play(cfg, cfg["effects"]["TreeChop"], 0, {}, True)
        self.assertEqual(len(m.voices), 8)
        m.render(cfg, 0, True, False)
        self.assertLessEqual(max(s.block), .45)
        self.assertFalse(m.render(cfg, 1, False, False).left)

    def test_wav_channels_and_continuous_limit(self):
        m, cfg = Mixer(self.s), self.cfg
        effect = dict(cfg["effects"]["TreeChop"], wave="wav", wav="a")
        m.play(cfg, effect, 0, {"a": bytes([0, 90, 0, 0]) * 480})
        out = m.render(cfg, 0, False, False)
        self.assertGreater(out.left, 0)
        self.assertEqual(out.right, 0)
        self.s.background[0] = 1
        m.render(cfg, 1, False, True)
        self.assertEqual(m.render(cfg, 6.01, False, True).left, 0)
        self.assertGreater(m.render(cfg, 7.1, False, True).left, 0)

    def test_cadence_from_audio_without_periodic_fake_steps(self):
        burst = PCM(*(int(sum(1800 * math.sin(f * math.tau * (i // 2) / 48000)
                               for f in (110, 450, 1100, 2300, 5100, 9400))) for i in range(960)))
        for period, expected in ((45, 1), (33, 2), (28, 3)):
            with self.subTest(period=period):
                self.s.clear()
                hits = []
                for i in range(8 * period):
                    self.s.process(burst if i % period < 4 else PCM(), self.cfg["dsp"])
                    if self.s.metrics[70]:
                        hits.append(i)
                self.assertEqual(hits, list(range(period, 8 * period, period)))
                self.assertEqual(self.s.metrics[68], expected)
                for _ in range(120):
                    self.s.process(PCM(), self.cfg["dsp"])
                    self.assertEqual(self.s.metrics[70], 0)
                self.assertEqual(self.s.metrics[68], 0)

    def test_control_and_sprint_are_hints_only(self):
        d = Detector()
        d.context(1, {"slow_walk"}, True, False, False)
        self.assertEqual(d.gait, 1)
        d.context(1.02, {"sprint"}, True, False, False)
        self.assertEqual(d.gait, 3)
        d.context(1.03, {"slow_walk"}, True, False, True)
        self.assertEqual(d.gait, 0)
        for _ in range(60):
            self.s.process(PCM(), self.cfg["dsp"], 3)
            self.assertFalse(self.s.metrics[70])

    def test_no_pid_and_no_endpoint(self):
        with self.assertRaises(OSError):
            self.audio.capture(0)
        with self.assertRaises(OSError):
            self.audio.endpoint("invalid")
