"""USB output arbiter. One writer, one expiring desired state, no delayed stop threads."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from .haptics import build_trigger_off, build_usb_report

OFF = build_trigger_off()


def trigger_block(spec, scale=1.0, *, impact=False):
    mode = spec["mode"]
    if mode == "off" or scale <= 0 or not spec["force"]:
        return OFF
    if mode not in ("fixed", "ramp", "segmented", "dynamic", "vibration"):
        raise ValueError("不支持的扳机模式")
    start, end = spec["start"], spec["end"]
    if not 0 <= start <= end <= 9 or not 1 <= spec["frequency"] <= 100:
        raise ValueError("扳机参数超出范围")
    mask = levels = 0
    # Only the short, explicitly selected top vibration preset may use
    # the full three-bit amplitude range. Resistance stays capped at four.
    boost = impact and mode == "vibration" and spec["force"] == 4
    limit = 8 if boost else 4
    strength = 8 if boost else spec["force"]
    for i in range(start, end + 1):
        ratio = (i - start + 1) / (end - start + 1)
        if mode == "segmented":
            ratio = .5 if ratio <= .5 else 1
        elif mode != "ramp":
            ratio = 1
        level = max(1, min(limit, round(strength * scale * ratio)))
        mask |= 1 << i
        levels |= (level - 1) << (3 * i)
    block = bytearray(11)
    block[0] = 0x26 if mode == "vibration" else 0x21
    block[1:3] = mask.to_bytes(2, "little")
    block[3:7] = levels.to_bytes(4, "little")
    if mode == "vibration":
        block[9] = spec["frequency"]
    return bytes(block)


@dataclass(frozen=True)
class Output:
    left: float = 0
    right: float = 0
    l2: bytes = OFF
    r2: bytes = OFF
    audio: bool = False

    def encode(self):
        if not (0 <= self.left <= .55 and 0 <= self.right <= .55):
            raise ValueError("震动强度越界")
        packet = bytearray(build_usb_report(low=0 if self.audio else self.left,
                                            high=0 if self.audio else self.right))
        packet[1] |= 0x0c  # Both trigger blocks, including explicit release, are valid.
        for offset, block in ((11, self.r2), (22, self.l2)):
            if len(block) != 11 or block[0] not in (5, 0x21, 0x26):
                raise ValueError("未知扳机报文")
            packet[offset:offset + 11] = block
        return bytes(packet)


RESET = Output()


class Writer:
    """Audio owner waits for the mode change before submitting PCM."""
    def __init__(self):
        self.wake = threading.Event()
        self.done = threading.Event()
        self.desired = (None, RESET, 0)
        self.applied = (None, RESET)
        self.errors = 0
        self.thread = threading.Thread(target=self._run, name="petitpad-hid-output", daemon=True)

    def set(self, reader=None, state=RESET):
        self.desired = (reader, state, time.perf_counter() + .12)
        self.wake.set()

    def _send(self, reader, state):
        try:
            write_out = getattr(reader, "write_output", None)
            if callable(write_out):
                if write_out(state):
                    return True
            elif reader.write_feedback(state.encode()):
                return True
        except Exception:
            pass
        self.errors += 1
        return False

    def _run(self):
        old = None
        last = None
        pending_stop = None  # (reader, remaining_retries)
        try:
            while not self.done.is_set():
                self.wake.wait(.03)
                self.wake.clear()
                reader, state, expires = self.desired
                if time.perf_counter() >= expires:
                    state = RESET
                if pending_stop is not None:
                    p_reader, remaining = pending_stop
                    if p_reader is reader:
                        pending_stop = None
                    elif self._send(p_reader, RESET) or remaining <= 1:
                        pending_stop = None
                    else:
                        pending_stop = (p_reader, remaining - 1)
                if old is not reader:
                    self.applied = (None, RESET)
                    if old is not None and last != RESET:
                        if not self._send(old, RESET):
                            pending_stop = (old, 4)
                    last, old = None, reader
                if reader is None:
                    continue
                if last is None or (last.audio != state.audio and (last.left or last.right)):
                    if not self._send(reader, RESET):
                        continue
                    last = RESET
                if last != state:
                    if not self._send(reader, state):
                        self.applied = (None, RESET)
                        last = None
                        continue
                    last = state
                self.applied = (reader, last)
        finally:
            targets = []
            if pending_stop is not None:
                targets.append(pending_stop[0])
            if old is not None and old not in targets:
                targets.append(old)
            for target in targets:
                for attempt in range(3):
                    if self._send(target, RESET):
                        break
                    if attempt < 2:
                        time.sleep(.01)

    def close(self):
        self.done.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join(1)
