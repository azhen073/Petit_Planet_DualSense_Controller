"""Local, user-labelled transient templates. No guessed game outcomes."""
from collections import deque
import io
import json
import math
import time
import wave
import zipfile

from .feedback_config import atomic

CONTEXT = {
    "Footstep": {"moving"}, "Landing": {"vault"}, "ItemPickup": {"interact"},
    "TreeChop": {"use_tool"}, "MiningHit": {"use_tool"}, "Watering": {"water_crop"},
    "Planting": {"sow_seed"}, "BuildingPlace": {"building"}, "BuildingRemove": {"building"},
    "FishingBite": {"use_tool"}, "FishingPull": {"use_tool"}, "WaterSplash": {"moving", "use_tool"},
    "Rain": {"ambient"}, "UIConfirm": {"menu"}, "UIError": {"menu"},
}


def normalized(bins):
    length = math.sqrt(sum(x*x for x in bins))
    return [x / length for x in bins] if length > .0001 else []


class Detector:
    def __init__(self):
        self.log = deque(maxlen=128)
        self.reset()

    def reset(self):
        self.until = {}
        self.previous = frozenset()
        self.next = 0
        self.gait = 0

    def context(self, now, actions, moving, building, menu):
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
            elif any(self.until.get(key, 0) >= now for key in CONTEXT[label]):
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
