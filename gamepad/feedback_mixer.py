"""10 ms scheduling. DSP and waveform inner loops run in PetitAudio."""
import ctypes as c
from dataclasses import dataclass
import math

from .feedback_audio import Block, F, PCM, Ptr
from .feedback_config import WAVES, action_gain, output_gain
from .feedback_device import OFF, Output, trigger_block


class Signal:
    def __init__(self, lib):
        self.lib = lib
        lib.pp_process.argtypes = [PCM, Block, Ptr, Ptr, Ptr]
        lib.pp_voice.argtypes = [Block, Ptr, Ptr, Ptr]
        lib.pp_mix_channels.argtypes = [Block, Block, F, F, Ptr, F, F]
        for fn in (lib.pp_process, lib.pp_voice, lib.pp_mix_channels):
            fn.restype = None
        self.state = (F * 18)()
        self.metrics = (F * 71)()
        self.background = Block()
        self.block = Block()
        self.peak = (F * 2)()
        self.cfg = None

    def process(self, pcm, config, gait=0):
        if config is not self.cfg:
            self.cfg = config
            self.params = (F * 8)(*(config[k] for k in ("highPass", "lowPass", "gate", "threshold", "boost", "background", "stepGate")))
        self.params[7] = gait
        self.lib.pp_process(pcm, self.background, self.state, self.params, self.metrics)

    def clear(self):
        for buffer in (self.background, self.metrics, self.state, self.block):
            c.memset(buffer, 0, c.sizeof(buffer))


@dataclass
class Voice:
    effect: dict
    priority: int
    started: float
    params: object
    pcm: bytes
    history: object
    position: int = 0
    manual: bool = False


class Mixer:
    def __init__(self, signal):
        self.signal = signal
        self.bg_limit_hits = 0
        self.voice_limit_hits = 0
        self.clear()

    def clear(self):
        self.voices = []
        self.cooldown = {}
        self.alternate = False
        self.since = None
        self.voice_since = None
        self.blocked = self.bg_blocked = self.voice_blocked = 0
        self.duck = self.last_active = self.voice_last_active = 0
        self.quiet_until = 0
        if self.signal:
            self.signal.clear()

    def play(self, cfg, effect, now, samples, manual=False):
        track = cfg["tracks"][effect["track"]]
        key = effect["id"]
        if not manual and (not action_gain(cfg, effect) or now < self.cooldown.get(key, 0)):
            return False
        if not manual and key == "FishingPull":
            # A fast reel can arrive during the second bite pulse.
            self.voices = [v for v in self.voices if v.manual or v.effect["id"] != "FishingBite"]
        priority = 300 if manual else effect["priority"] + track["priority"]
        if len(self.voices) >= 8:
            weak = min(self.voices, key=lambda v: v.priority)
            if weak.priority > priority:
                return False
            self.voices.remove(weak)
        if not manual:
            self.cooldown[key] = now + effect["cooldown"] / 1000
            self.duck = max(self.duck, now + max(.12, effect["ms"] / 1000))
        left, right = effect["left"], effect["right"]
        if key == "Footstep":
            if self.alternate:
                left, right = right, left
            self.alternate = not self.alternate
        gain = (1 if manual else track["gain"]) * effect["gain"]
        pcm = samples.get(effect["wav"], b"")
        if effect["wave"] == "wav" and not pcm:
            return False
        params = (F * 14)(WAVES.index(effect["wave"]), 0, effect["ms"], effect["hz"],
                          effect["endHz"], effect["attack"], effect["decay"], effect["sustain"],
                          effect["release"], left * gain, right * gain, len(pcm) // 4,
                          effect["repeats"], int(now * 1000) % 65536)
        self.voices.append(Voice(effect, priority, now, params, pcm, (F * 2)(), manual=manual))
        self.voices.sort(key=lambda voice: -voice.priority)
        return True

    def render(self, cfg, now, hd, live, *, pulling=True, moving=False):
        s = self.signal
        if s:
            c.memset(s.block, 0, c.sizeof(s.block))
        self.voices = [v for v in self.voices if v.position < v.effect["ms"] * 48
                       and now - v.started < v.effect["ms"] / 1000 + .04
                       and (pulling or v.manual or v.effect["id"] != "FishingPull")]
        left = right = 0
        blocks = {}
        for voice in self.voices:
            p, effect = voice.params, voice.effect
            p[1] = voice.position
            if s:
                s.lib.pp_voice(s.block, p, voice.pcm or None, voice.history)
            else:
                # HID emergency fallback even when the optional DLL cannot load.
                period = effect["ms"] / effect["repeats"]
                ms = (voice.position / 48 + 5) % period
                env = min(1, ms / max(1, p[5]), (period - ms) / max(1, p[8]))
                if ms > p[5]:
                    env *= 1 - (1 - p[7]) * min(1, (ms - p[5]) / max(1, p[6]))
                if p[12] == 1 or ms < period * .68:
                    left += p[9] * env
                    right += p[10] * env
            if cfg["triggers"] and cfg["gain"] > 0:
                for side in ("l2", "r2"):
                    if side not in blocks and effect["trigger"] in (side, "both"):
                        spec = cfg[side]
                        force = output_gain(cfg, side) * min(1, cfg["gain"] * 2) * effect["gain"]
                        if spec["mode"] == "dynamic":
                            force *= .25 + .75 * abs(math.sin(math.pi * voice.position / (48 * p[2])))
                        impact = effect["id"] in ("TreeChop", "MiningHit") and side == "r2" and spec["mode"] == "vibration"
                        if impact and (voice.position >= 300 * 48 or now - voice.started >= .3):
                            blocks[side] = OFF
                        else:
                            boost = impact and voice.position < 200 * 48 and now - voice.started < .2
                            blocks[side] = trigger_block(spec, force, impact=boost)
            voice.position += 480
        bg = cfg["tracks"]["Environment"]
        bed = bg["gain"] if live and bg["enabled"] and cfg["mode"] != "event" else 0
        # Steps are synthesized in the native audio bed, independently of
        # Footstep voices. Cover the entire accent and its decay, even for
        # keyboard movement where no stick input is available.
        if bed and s and (moving or s.metrics[67] > .0001):
            bed *= action_gain(cfg, cfg["effects"]["Footstep"])
        if now < self.quiet_until or now < self.bg_blocked:
            bed = 0
        elif now < self.duck:
            bed *= .08
        elif cfg["mode"] == "mixed":
            bed *= .32
        lg, rg = output_gain(cfg, "left"), output_gain(cfg, "right")
        if s:
            s.lib.pp_mix_channels(s.block, s.background, cfg["gain"], bed, s.peak, lg, rg)
            left, right = s.peak
        else:
            left, right = min(.45, left * cfg["gain"]) * lg, min(.45, right * cfg["gain"]) * rg
        has_voice = bool(self.voices)
        voice_trigger = any(b != OFF for b in blocks.values())
        # Separate runaway continuous voice protection from continuous background
        # cooldown so a 6 s ambient/footstep rumble never silences discrete hits.
        if (has_voice and max(left, right) > .012) or voice_trigger:
            self.voice_last_active = now
            if self.voice_since is None:
                self.voice_since = now
            elif now - self.voice_since >= 6:
                self.voice_blocked = now + 1
                self.voice_since = None
                self.voices.clear()
                self.voice_limit_hits += 1
        elif now - self.voice_last_active >= .05:
            self.voice_since = None
        if max(left, right) > .012 or voice_trigger:
            self.last_active = now
            if self.since is None:
                self.since = now
            elif now - self.since >= 6:
                self.bg_blocked = now + 1
                self.blocked = self.bg_blocked
                self.since = None
                self.bg_limit_hits += 1
                if not has_voice and not voice_trigger:
                    if s:
                        c.memset(s.block, 0, c.sizeof(s.block))
                    return Output(audio=hd)
        elif now - self.last_active >= .05:
            self.since = None
        if now < self.voice_blocked:
            if s:
                c.memset(s.block, 0, c.sizeof(s.block))
            return Output(audio=hd)
        return Output(0 if hd else left, 0 if hd else right, audio=hd, **blocks)
