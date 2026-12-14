"""Offline CPU benchmark. No device activation, game, audio recording or HID output."""
import argparse
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gamepad.feedback_audio import Audio, PCM
from gamepad.feedback_config import defaults
from gamepad.feedback_mixer import Signal, Mixer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--blocks", type=int, default=60000)
    count = parser.parse_args().blocks
    if count < 100:
        parser.error("minimum 100 blocks")
    audio = Audio()
    try:
        s = Signal(audio.lib)
        cfg = defaults()
        mixer = Mixer(s)
        costs = []
        pcm = PCM(*([1600, -700, 2100, -300] * 240))
        start = time.perf_counter()
        for i in range(count):
            now = i * .01
            before = time.perf_counter_ns()
            if not i % 10:
                for name in ("TreeChop", "Landing", "MiningHit", "UIConfirm"):
                    mixer.play(cfg, cfg["effects"][name], now, {}, manual=True)
            s.process(pcm, cfg["dsp"])
            mixer.render(cfg, now, True, True)
            costs.append((time.perf_counter_ns() - before) / 1e6)
            if not all(0 <= x <= .45 for x in s.peak):
                raise ValueError("invalid output")
        print("blocks", count, "wall_seconds", round(time.perf_counter() - start, 3),
              "median_ms", statistics.median(costs), "p95_ms", sorted(costs)[95 * count // 100],
              "max_ms", max(costs))
    finally:
        audio.close()


if __name__ == "__main__":
    main()
