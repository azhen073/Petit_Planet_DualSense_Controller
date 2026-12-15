"""Context-gated sound recognition and local, user-labelled transient templates."""
from collections import deque
import io
import json
import math
import time
import wave
import zipfile

from .feedback_config import atomic

CONTEXT = {
    "Footstep": {"moving"}, "JumpTakeoff": {"vault"}, "Landing": {"vault"}, "ItemPickup": {"interact"},
    "TreeChop": {"use_tool"}, "MiningHit": {"use_tool"}, "Watering": {"water_crop"},
    "Planting": {"sow_seed"}, "BuildingPlace": {"building"}, "BuildingRemove": {"building"},
    "FishingBite": {"use_tool"}, "FishingPull": {"use_tool"}, "WaterSplash": {"moving", "use_tool"},
    "Rain": {"ambient"}, "UIConfirm": {"menu"}, "UIError": {"menu"},
}


def normalized(bins):
    length = math.sqrt(sum(x*x for x in bins))
    return [x / length for x in bins] if length > .0001 else []


class TreeChop:
    """One swing followed by a separate wood transient, timed from tool down."""

    # Normalized band magnitudes from confirmed hits (512 points at 48 kHz).
    # Pool nearby bins to tolerate changes in alignment of the 10 ms blocks.
    BANDS = ((0, 3), (3, 9), (9, 16), (16, 32), (32, 64))
    WOOD = normalized((.33, .57, .62, .32, .21))
    THUD = normalized((.48, .85, .13, .07, .05))

    def __init__(self):
        self.reset()

    def reset(self, pressed=None):
        self.pressed = pressed
        self.swing = None
        self.peak = 0
        self.thud = None
        self.quiet_until = 0

    def match(self, now, metrics):
        if self.pressed is None:
            return
        previous_thud, self.thud = self.thud, None
        age = now - self.pressed
        if age > .61:
            self.reset()
            return
        rms, rise = metrics[0], metrics[2]
        if age < .14 or rms < .008:
            return
        bins = metrics[3:67]
        bands = normalized([math.sqrt(sum(x*x for x in bins[a:b])) for a, b in self.BANDS])
        if not bands:
            return
        # An empty swing can be louder than a hit. Only an early swing
        # qualifies for the sharp impact path below.
        if age <= .375 or (self.swing is None and age <= .44):
            if bands[1] >= .68 and rise >= .002 and rms > self.peak:
                self.swing, self.peak = now, rms
                self.quiet_until = self.pressed + .61
            return
        if self.swing is None:
            return
        gap = now - self.swing
        # A hit without a wood drop has a sustained low note instead of
        # a sharp crack. Require two adjacent 10 ms blocks, even on decay.
        if (.40 <= age and .05 <= gap <= .36 and rms >= max(.022, self.peak * .8)
                and math.hypot(*bands[3:]) < .15):
            score = sum(x*y for x, y in zip(bands, self.THUD))
            if score >= .94:
                self.thud = now
                if previous_thud is not None and 0 < now - previous_thud <= .025:
                    return score
        # The first strong wood transient can straddle two capture blocks.
        # Allow a softer onset only for a distinct crack after an early swing.
        if (self.swing - self.pressed > .375 or not .13 <= gap <= .32
                or rms < max(.017, self.peak * .65) or rise < .32 * rms):
            return
        score = sum(x*y for x, y in zip(bands, self.WOOD))
        sharp = rms >= .025 and rise >= (.62 if rms < .04 else .43) * rms
        if bands[2] >= .35 and (sharp or (score >= .96 and bands[4] >= .12 and age >= .39)):
            return score


class MiningHit:
    """Heavy pickaxe downswing followed by a separate high-crack + low-thud rock impact."""

    BANDS = TreeChop.BANDS

    def __init__(self):
        self.reset()

    def reset(self, pressed=None):
        self.pressed = pressed
        self.early_swing = False
        self.strike = None
        self.strike_peak = 0.
        self.strike_low = False
        self.dip = False
        self.crack_at = None
        self.crack_hi = 0.
        self.quiet_until = 0.

    def match(self, now, metrics):
        if self.pressed is None:
            return
        age = now - self.pressed
        if age > .65:
            self.reset()
            return
        rms, rise = metrics[0], metrics[2]
        if age < .14 or rms < .004:
            return
        bins = metrics[3:67]
        bands = normalized([math.sqrt(sum(x*x for x in bins[a:b])) for a, b in self.BANDS])
        if not bands:
            return
        # Early mid-band swing whoosh belongs to the axe (TreeChop), not the pickaxe.
        if .14 <= age <= .34:
            if rms >= .020 and bands[1] >= .65:
                self.early_swing = True
            return
        if self.early_swing:
            return
        # Stage 1: Heavy low-weighted pickaxe downswing in [0.35, 0.49].
        if .35 <= age <= .49 and not self.dip:
            if rms >= .020 and bands[0] >= .50:
                self.strike_low = True
            if rms >= .024 and (rise >= .005 or self.strike is not None) and rms > self.strike_peak:
                self.strike = now
                self.strike_peak = rms
                self.quiet_until = self.pressed + .62
        if self.strike is None or not self.strike_low:
            return
        if rms < self.strike_peak * .65:
            self.dip = True
        if not self.dip:
            return
        gap = now - self.strike
        if age < .47 or not .03 <= gap <= .19:
            return
        # Stage 2: Rock impact has a metallic/stone high-band crack followed by a heavy sub-bass surge.
        hi = math.hypot(bands[3], bands[4])
        if rms >= .014 and hi >= .42 and bands[4] >= .22:
            self.crack_at = now
            self.crack_hi = max(self.crack_hi, hi)
        if (age >= .49 and self.crack_at is not None and 0. <= now - self.crack_at <= .055
                and rms >= .028 and bands[0] >= .50 and (rise >= .005 or bands[0] >= .62)):
            return min(.98, .88 + min(.10, (self.crack_hi - .42) * .25 + (bands[0] - .50) * .20))


class Fishing:
    """Recognize the cast, a delayed two-part bite cue, and the reel response."""

    # Band edges in the native 512-point spectrum, at 48 kHz.
    BANDS = ((0, 6), (6, 12), (12, 16), (16, 32), (32, 64))
    BITE = normalized((.15, .85, .21, .28, .32))
    REEL = normalized((.12, .25, .33, .67, .55))
    TIMEOUT = {"cast": .4, "wait": 60, "hooked": 2, "reel": .65}

    def __init__(self):
        self.reset()

    def reset(self):
        self.enter("idle", 0)

    def enter(self, phase, now):
        self.phase, self.since, self.first = phase, now, None

    def context(self, now, pressed, previous, cancel):
        if cancel:
            self.reset()
        elif pressed and not previous:
            hooked = self.phase == "hooked" and now - self.since <= 2
            self.enter("reel" if hooked else "aim", now)
        elif previous and not pressed:
            if self.phase == "aim" and now - self.since >= .25:
                self.enter("cast", now)
            else:
                self.reset()

    def match(self, now, metrics):
        phase, age = self.phase, now - self.since
        if phase in ("idle", "aim", "pull"):
            return
        if age > self.TIMEOUT[phase]:
            self.reset()
            return
        rms, rise = metrics[0], metrics[2]
        if (phase == "hooked" or rms < .011 or (phase == "wait" and age < .7)
                or (phase != "wait" and age < .06)):
            return
        bins = metrics[3:67]
        bands = normalized([math.sqrt(sum(x*x for x in bins[a:b])) for a, b in self.BANDS])
        if not bands:
            return
        if phase == "cast":
            # A falling tool edge alone also occurs on axe swings and UI actions.
            if rms >= .015 and bands[4] < .20:
                if self.first is not None and 0 < now - self.first <= .035 and bands[1] >= .76:
                    self.enter("wait", now)
                elif rise > .003 and bands[1] >= .86:
                    self.first = now
        elif phase == "wait":
            # The short high-frequency splash follows the tonal attack. Do
            # not wait for the player's reaction or infer a bite from a timer.
            if self.first is not None:
                onset, score, attack = self.first
                if .009 <= now - onset <= .085 and bands[4] > .55 and rms >= .012:
                    self.enter("hooked", now)
                    return "FishingBite", score, attack
            if rms >= .018 and rise >= .008 and bands[1] > .68:
                score = sum(x*y for x, y in zip(bands, self.BITE))
                if score >= .94:
                    self.first = now, score, bins
        elif phase == "reel" and rms >= .014 and rise >= .003:
            score = sum(x*y for x, y in zip(bands, self.REEL))
            if score >= .91:
                self.enter("pull", now)
                return "FishingPull", score, bins


class JumpVault:
    """Two-stage jump/vault recognition: upward takeoff sweep, then grounded landing."""

    # Normalized band magnitudes from verified vault captures (512 points at 48 kHz).
    BANDS = ((0, 3), (3, 9), (9, 16), (16, 32), (32, 64))
    TAKEOFF_WINDOW = .72
    AIRBORNE_WINDOW = .45

    def __init__(self):
        self.reset()

    def reset(self):
        self.phase = "idle"
        self.pressed = None
        self.deadline = 0.
        self.takeoff_at = 0.
        self.air_min_rms = None
        self.queued_press = None
        self._clear_sweep()

    def _clear_sweep(self):
        self.sweep_start = None
        self.min_bin = 64
        self.max_bin = -1
        self.tonal = 0
        self.peak_rms = 0.
        self.peak_purity = 0.
        self.peak_bins = None

    def _arm_takeoff(self, now):
        self.phase = "wait_takeoff"
        self.pressed = now
        self.deadline = now + self.TAKEOFF_WINDOW
        self.queued_press = None
        self._clear_sweep()

    def context(self, now, pressed, previous, cancel):
        if cancel:
            self.reset()
        elif pressed and not previous:
            if self.phase == "airborne" and now - self.takeoff_at <= self.AIRBORNE_WINDOW:
                # Keep tracking the imminent landing if the player taps A again mid-air.
                self.queued_press = now
            elif self.phase == "wait_takeoff" and self.pressed is not None and now <= self.deadline:
                # Extend the takeoff window without losing an already-started windup.
                self.deadline = now + self.TAKEOFF_WINDOW
            else:
                self._arm_takeoff(now)

    def _finish_airborne(self, now):
        queued = self.queued_press
        self.reset()
        if queued is not None and now - queued <= self.TAKEOFF_WINDOW:
            self._arm_takeoff(queued)

    def match(self, now, metrics):
        if self.phase == "idle":
            return
        rms, rise = metrics[0], metrics[2]
        bins = metrics[3:67]
        bands = normalized([math.sqrt(sum(x*x for x in bins[a:b])) for a, b in self.BANDS])
        if self.phase == "wait_takeoff":
            if now > self.deadline:
                self.reset()
                return
            if now - self.pressed < .05 or not bands:
                return
            pb = max(range(16), key=lambda k: bins[k])
            min_rms = .008 if self.tonal >= 3 else .010
            is_tonal = (
                rms >= min_rms
                and (bands[1] + bands[2]) >= .84
                and bands[3] <= .30
                and bands[4] <= .21
                and 3 <= pb <= 12
            )
            if is_tonal:
                if self.tonal == 0 or self.max_bin - pb >= 3 or (self.max_bin >= 6 and self.max_bin - pb >= 2):
                    self.sweep_start = now
                    self.min_bin = pb
                    self.max_bin = pb
                    self.tonal = 1
                    self.peak_rms = rms
                    self.peak_purity = math.hypot(bands[1], bands[2])
                    self.peak_bins = list(bins)
                else:
                    if pb < self.min_bin and self.max_bin <= 5:
                        self.min_bin = pb
                    if pb > self.max_bin:
                        self.max_bin = pb
                    self.tonal += 1
                    if rms > self.peak_rms:
                        self.peak_rms = rms
                        self.peak_purity = math.hypot(bands[1], bands[2])
                        self.peak_bins = list(bins)
                dur = now - self.sweep_start
                if (
                    self.tonal >= 6
                    and self.min_bin <= 4
                    and self.max_bin >= 8
                    and (self.max_bin - self.min_bin) >= 4
                    and self.peak_rms >= .015
                    and .055 <= dur <= .245
                ):
                    score = min(.98, max(.88, self.peak_purity))
                    attack = self.peak_bins or list(bins)
                    self.phase = "airborne"
                    self.takeoff_at = now
                    self.air_min_rms = None
                    self._clear_sweep()
                    return "JumpTakeoff", score, attack
            elif not self.tonal or now - self.sweep_start > self.tonal * .01 + .005:
                # A single noisy frame must not erase the rising pitch contour.
                self._clear_sweep()
            return

        if self.phase == "airborne":
            air = now - self.takeoff_at
            if air > self.AIRBORNE_WINDOW:
                self._finish_airborne(now)
                return
            if .08 <= air < .20:
                self.air_min_rms = rms if self.air_min_rms is None else min(self.air_min_rms, rms)
                return
            if air < .20 or not bands:
                return
            floor = self.air_min_rms if self.air_min_rms is not None else 0.
            if rms >= max(.0048, floor + .0015) and (rise >= .0010 or bands[0] >= .60):
                score = min(.98, .88 + min(.10, max(0., rms - floor) * 8.))
                self._finish_airborne(now)
                return "Landing", score, list(bins)


class Detector:
    def __init__(self):
        self.log = deque(maxlen=128)
        self.chop = TreeChop()
        self.mining = MiningHit()
        self.fishing = Fishing()
        self.vault = JumpVault()
        self.reset()

    def reset(self):
        self.chop.reset()
        self.mining.reset()
        self.fishing.reset()
        self.vault.reset()
        self.until = {}
        self.previous = frozenset()
        self.next = 0
        self.gait = 0

    def context(self, now, actions, moving, building, menu):
        cancel = menu or building or "close_ui" in actions or "context_exit" in actions
        self.fishing.context(now, "use_tool" in actions, "use_tool" in self.previous, cancel)
        self.vault.context(now, "vault" in actions, "vault" in self.previous,
                           cancel or self.fishing.phase in ("reel", "pull"))
        if menu or building or self.fishing.phase in ("reel", "pull"):
            self.chop.reset()
            self.mining.reset()
        elif "use_tool" in actions and "use_tool" not in self.previous:
            self.chop.reset(now)
            self.mining.reset(now)
        for action in actions - self.previous:
            self.until[action] = now + (.95 if action == "vault" else .4)
        self.previous = actions
        self.gait = 0
        if moving and not menu:
            if "slow_walk" in actions:
                self.gait = 1
            elif "sprint" in actions:
                self.gait = 3
        for key, active in (("moving", moving), ("building", building), ("menu", menu),
                            ("ambient", True), ("use_tool", "use_tool" in actions)):
            if active:
                self.until[key] = now + .18

    def _accept_tool(self, label, score, bins, templates, threshold=.94):
        vector = normalized(bins)
        rival = 0
        for name, positive, sample in templates:
            similarity = sum(a*b for a, b in zip(vector, sample))
            if positive and name == label:
                score = max(score, similarity)
            elif not positive or "use_tool" in CONTEXT[name]:
                rival = max(rival, similarity)
        accepted = score >= threshold and score - rival > .07
        self.log.append(dict(time=time.time(), event=label if accepted else "Unknown",
                             candidate=label, confidence=round(score, 4), rival=round(rival, 4)))
        return accepted

    def _accept_vault(self, label, score, bins, templates, threshold=.88):
        vector = normalized(bins)
        rival = 0
        for name, positive, sample in templates:
            similarity = sum(a*b for a, b in zip(vector, sample))
            if positive and name == label:
                score = max(score, similarity)
            elif not positive:
                rival = max(rival, similarity)
        accepted = score >= threshold and score - rival > .07
        self.log.append(dict(time=time.time(), event=label if accepted else "Unknown",
                             candidate=label, confidence=round(min(1., score), 4), rival=round(rival, 4)))
        return accepted

    def detect(self, now, metrics, templates, mode, chop_enabled, vault_enabled=True, mining_enabled=True):
        fish = self.fishing.match(now, metrics)
        if fish:
            label, score, bins = fish
            if self._accept_tool(label, score, bins, templates, .91 if label == "FishingPull" else .94):
                self.next = now + .15
                return label
            self.fishing.reset()
            return
        if vault_enabled:
            vault = self.vault.match(now, metrics)
            if vault:
                label, score, bins = vault
                if self._accept_vault(label, score, bins, templates):
                    self.next = now + (.12 if label == "JumpTakeoff" else .15)
                    return label
                if label == "JumpTakeoff":
                    self.vault.reset()
                return
        if chop_enabled:
            score = self.chop.match(now, metrics)
            if score is not None and now >= self.next:
                if self._accept_tool("TreeChop", score, metrics[3:67], templates):
                    self.chop.pressed = None
                    self.mining.reset()
                    self.fishing.reset()
                    self.next = now + .4
                    return "TreeChop"
                return
        if mining_enabled:
            score = self.mining.match(now, metrics)
            if score is not None and now >= self.next:
                if self._accept_tool("MiningHit", score, metrics[3:67], templates, .88):
                    self.mining.pressed = None
                    self.chop.reset()
                    self.fishing.reset()
                    self.next = now + .4
                    return "MiningHit"
                return
        if mode != "audio":
            return self.match(now, metrics, templates)

    def match(self, now, metrics, templates):
        if not templates or metrics[2] < .012 or metrics[0] < .018 or now < self.next:
            return
        vector = normalized(metrics[3:67])
        if not vector:
            return
        scores = {}
        negative = 0
        for label, positive, sample in templates:
            score = sum(a*b for a, b in zip(vector, sample))
            if not positive:
                negative = max(negative, score)
            elif label not in ("TreeChop", "MiningHit", "FishingBite", "FishingPull", "JumpTakeoff", "Landing") and any(
                    self.until.get(key, 0) >= now for key in CONTEXT[label]):
                scores[label] = max(score, scores.get(label, 0))
        ranking = sorted(scores.items(), key=lambda x: -x[1])
        if not ranking:
            return
        label, score = ranking[0]
        competitor = max(negative, ranking[1][1] if len(ranking) > 1 else 0)
        accepted = score >= .94 and score - competitor > .07
        self.log.append(dict(time=time.time(), event=label if accepted else "Unknown",
                             candidate=label, confidence=round(min(1, score), 4), rival=round(competitor, 4)))
        self.next = now + (.15 if accepted else .05)
        if accepted:
            return label


class Dataset:
    def __init__(self, root):
        self.path = root / "samples"
        self.templates = ()
        self.items = {}
        self.reload()

    def reload(self):
        records, templates = {}, []
        for file in sorted(self.path.glob("*.json"))[-256:]:
            try:
                data = json.loads(file.read_text(encoding="utf8"))
                vector = data["spectrum"]
                if data["event"] not in CONTEXT or len(vector) != 64 or not all(
                        type(x) in (int, float) and 0 <= x <= 4 for x in vector):
                    continue
                if not file.with_suffix(".wav").is_file() or not file.stem.isdecimal():
                    continue
                records[file.stem] = data
                templates.append((data["event"], data["positive"], normalized(vector)))
            except (KeyError, TypeError, ValueError, OSError):
                continue
        self.items, self.templates = records, tuple(templates)

    def label(self, clip, event, positive):
        if event not in CONTEXT or type(positive) is not bool or not clip:
            raise ValueError("请先录制游戏片段并选择事件")
        frames, spectrum, transient = clip
        if not normalized(spectrum) or transient < .012:
            raise ValueError("片段缺少明显瞬态，请重新采集")
        if len(self.items) >= 256:
            raise ValueError("请先导出并清理样本")
        key = str(time.time_ns())
        meta = dict(event=event, positive=positive, spectrum=spectrum, transient=transient)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setparams((2, 2, 48000, 0, "NONE", ""))
            out.writeframes(frames)
        atomic(self.path / (key + ".wav"), buf.getvalue())
        atomic(self.path / (key + ".json"), json.dumps(meta).encode())
        self.reload()

    def remove(self, key):
        if key not in self.items:
            raise ValueError("找不到样本")
        for suffix in (".json", ".wav"):
            (self.path / (key + suffix)).unlink(missing_ok=True)
        self.reload()

    def export(self, log):
        path = self.path.parent / ("dataset-" + str(time.time_ns()) + ".zip")
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as z:
            for key in self.items:
                for suffix in (".json", ".wav"):
                    z.write(self.path / (key + suffix), key + suffix)
            z.writestr("detections.json", json.dumps(log))
        return str(path)
