"""Application boundary for Petit Planet feedback. No hardware calls from HTTP or input."""
from collections import deque
import ctypes as c
import threading
import time

from .feedback_audio import Audio
from .feedback_config import Presets, action_gain, output_gain
from .feedback_device import Writer, Output
from .feedback_events import Dataset, Detector
from .feedback_mixer import Mixer, Signal


class FeedbackService:
    def __init__(self, store=None, audio_factory=Audio, on_game_event=None):
        self.store = store or Presets()
        self.dataset = Dataset(self.store.root)
        self.detector = Detector()
        self.audio_factory = audio_factory
        self.on_game_event = on_game_event
        self.frames = deque(maxlen=24)
        self.commands = deque(maxlen=16)
        self.errors = deque(maxlen=12)
        self.writer = Writer()
        self.done = threading.Event()
        self.worker = threading.Thread(target=self._run, name="petitpad-feedback", daemon=True)
        self.status = {}
        self.record_at = 0
        self.clip = None
        self.epoch = 0
        self.inhibit = False
        self.latest = (0, None, 0, False)
        self.dropped = self.impulses = 0
        self.tests = set()
        self.connected = None

    def start(self):
        self.writer.thread.start()
        self.worker.start()

    def publish(self, reader, game, actions, moving, building, menu):
        now = time.perf_counter()
        self.latest = (now, reader, game.get("game_pid", 0), game.get("foreground", False))
        if self.store.config["enabled"] and reader:
            self.frames.append((now, actions, moving, building, menu))

    def invalidate(self):
        if self.latest[1] is not None:
            self.latest = (0, None, 0, False)
            self.stop()

    def stop(self, emergency=False):
        self.record_at = 0
        if emergency:
            self.inhibit = True
        self.epoch += 1
        self.commands.clear()
        self.frames.clear()
        self.writer.set()

    def close(self):
        self.stop(True)
        self.done.set()
        if self.worker.is_alive():
            self.worker.join(2.5)
        self.writer.close()

    def state(self, full=False):
        result = dict(self.status, running=self.worker.is_alive(), errors=list(self.errors),
                      queue=len(self.commands), dropped=self.dropped, hidErrors=self.writer.errors,
                      paused=self.inhibit, configError=self.store.error, log=list(self.detector.log)[-12:],
                      templateCount=len(self.dataset.templates))
        if full:
            result.update(config=self.store.config, samples=self.dataset.items)
        return result

    def command(self, op, data):
        if op == "stop":
            self.stop(True)
        elif op == "cut":
            self.stop()
        elif op == "resume":
            self.inhibit = False
        elif op in ("save", "reset"):
            self.store.update(data.get("config", {}), reset=op == "reset")
            self.stop()
        elif op == "import":
            return {"wav": self.store.upload(data["data"])}
        elif op == "wave":
            from .feedback_audio import DLL
            signal = Signal(c.CDLL(str(DLL)))
            mixer = Mixer(signal)
            cfg = self.store.config
            effect = cfg["effects"][data["id"]]
            mixer.play(cfg, effect, 0, self.store.samples, manual=True)
            left, right = [], []
            stride = max(1, effect["ms"] * 48 // 960)
            for i in range(0, effect["ms"], 10):
                mixer.render(cfg, i / 1000, True, False)
                left.extend(signal.block[::stride * 2])
                right.extend(signal.block[1::stride * 2])
            return dict(left=left, right=right)
        elif op == "verify":
            key = self.status.get("endpoint", {}).get("key")
            if not key or not all((key, side) in self.tests for side in ("ch3", "ch4")):
                raise ValueError("请先分别完成声道 3 和 4 的试播")
            self.store.verify(key)
        elif op == "label":
            self.dataset.label(self.clip, data["event"], data["positive"])
        elif op == "remove":
            self.dataset.remove(data["key"])
        elif op == "export":
            return {"path": self.dataset.export(list(self.detector.log))}
        elif op in ("preview", "rumble", "l2", "r2", "ch3", "ch4", "record"):
            cfg = self.store.config
            if self.inhibit:
                raise ValueError("已紧急停止，请先恢复")
            if not self.worker.is_alive() or self.latest[1] is None:
                raise ValueError("请连接 USB DualSense 并启用手柄映射")
            if op == "preview" and data.get("id") not in cfg["effects"]:
                raise ValueError("请选择触觉素材")
            if op in ("l2", "r2") and not (cfg["gain"] and output_gain(cfg, op)):
                raise ValueError("请先启用对应扳机和预设，确认强度大于 0")
            if op in ("ch3", "ch4", "rumble"):
                sides = {"ch3": ("left",), "ch4": ("right",), "rumble": ("left", "right")}
                if not cfg["gain"] or not any(output_gain(cfg, side) for side in sides[op]):
                    raise ValueError("请先启用对应握把，确认强度大于 0")
            if op == "record":
                if not cfg["enabled"] or not self.latest[2]:
                    raise ValueError("需先启用反馈并启动星布谷地")
                self.record_at = time.perf_counter() + 6
                self.clip = None
                return {"ok": True}
            if op in ("ch3", "ch4") and not self.status.get("endpoint"):
                raise ValueError("没有匹配的四声道端点")
            if len(self.commands) >= self.commands.maxlen:
                raise ValueError("测试队列已满")
            self.commands.append((time.perf_counter(), self.epoch, op, data))
        else:
            raise ValueError("未知操作")
        return {"ok": True}

    def _error(self, text):
        if not self.errors or self.errors[-1] != text:
            self.errors.append(text)

    def _run(self):
        self.audio = None
        try:
            try:
                self.audio = self.audio_factory()
                signal = Signal(self.audio.lib)
            except (AttributeError, OSError) as exc:
                self._error("原生音频不可用 " + str(exc))
                if self.audio:
                    self.audio.close()
                self.audio = signal = None
            self.mixer = Mixer(signal)
            self.reader = self.key = None
            self.hd = self.capturing = False
            self.endpoint = {}
            self.capture_status = self.endpoint_status = ""
            self.retry_cap = self.retry_hd = self.next_probe = 0
            self.recording = None
            self.unverified = ""
            self.delay = None
            self.full = 0
            deadline = time.perf_counter()
            while not self.done.is_set():
                now = time.perf_counter()
                try:
                    self._tick(now)
                except Exception as exc:
                    self._error(type(exc).__name__ + " " + str(exc))
                    self.stop(True)
                    self._reset()
                    self.done.wait(.1)
                deadline += .01 if self.reader else .05
                after = time.perf_counter()
                if deadline < after - .01:
                    deadline = after
                # CPython 3.12 uses a high-resolution waitable timer for sleep.
                # Event.wait can round 10 ms up to a full Windows scheduler tick.
                if self.reader:
                    time.sleep(max(0, deadline - after))
                else:
                    self.done.wait(max(0, deadline - after))
        except Exception as exc:
            self._error("反馈线程停止 " + str(exc))
        finally:
            self.writer.set()
            if self.audio:
                self.audio.close()

    def _reset(self):
        if self.audio:
            self.audio.stop_render()
            self.audio.stop_capture()
        self.writer.set()
        self.capturing = self.hd = False
        self.unverified = ""
        self.recording = None
        self.mixer.clear()
        self.detector.reset()
        self.frames.clear()
        self.retry_cap = self.retry_hd = 0

    def _probe(self, now):
        self.next_probe = now + 4
        self.endpoint = {}
        if self.audio:
            try:
                self.endpoint = self.audio.endpoint(self.reader.path)
                self.endpoint_status = self.endpoint["format"]
            except OSError as exc:
                self.endpoint_status = str(exc)
                self._error(self.endpoint_status)
        else:
            self.endpoint_status = "缺少原生音频模块"

    def _capture(self, pid, now, cfg):
        audio = self.audio
        if not audio:
            self.capture_status = "原生音频不可用"
            return
        if not self.capturing and now < self.retry_cap:
            return
        try:
            if not self.capturing:
                audio.capture(pid)
                self.capturing = True
            pcm = audio.read()
        except OSError as exc:
            self.capture_status = "进程采集失败 " + str(exc)
            self._error(self.capture_status)
            self.retry_cap = now + 4
            self.capturing = False
            self.recording = None
            audio.stop_capture()
            self.mixer.signal.clear()
            self.detector.reset()
            return
        signal = self.mixer.signal
        gait = self.detector.gait
        if self.latest[3]:
            from .sink import USER32
            if USER32 is not None:
                if USER32.GetAsyncKeyState(0x11) & 0x8000:
                    gait = 1
                elif USER32.GetAsyncKeyState(0x02) & 0x8000:
                    gait = 3
        signal.process(pcm, cfg["dsp"], gait)
        self.capture_status = "正在采集进程树"
        metrics = signal.metrics
        self.impulses += int(metrics[70])
        if self.recording is not None:
            frames, spectrum, peak = self.recording
            frames.extend(pcm)
            if metrics[2] > peak:
                spectrum, peak = metrics[3:67], metrics[2]
            self.recording = (frames, spectrum, peak)
            if len(frames) >= 384000:
                self.clip = self.recording
                self.recording = None
        # Recognition must continue for muted actions. Otherwise the raw
        # audio can leak through and a muted bite loses its reel response.
        effects = cfg["effects"]
        detector, mixer = self.detector, self.mixer
        event = detector.detect(now, metrics, self.dataset.templates, cfg["mode"], True)
        for key, tool in (("TreeChop", detector.chop),):
            if now < tool.quiet_until:
                if action_gain(cfg, effects[key]):
                    mixer.duck = max(mixer.duck, tool.quiet_until)
                else:
                    mixer.quiet_until = max(mixer.quiet_until, tool.quiet_until)
        if event:
            effect = effects[event]
            if not action_gain(cfg, effect):
                mixer.quiet_until = max(mixer.quiet_until, now + min(.55, max(.16, effect["ms"] / 1000)))
            else:
                mixer.play(cfg, effect, now, self.store.samples)
            if self.on_game_event is not None:
                try:
                    self.on_game_event(event, self.detector.log[-1]["confidence"])
                except Exception:
                    pass

    def _manual(self, now, cfg):
        while self.commands:
            try:
                created, epoch, op, data = self.commands.popleft()
            except IndexError:
                return
            if epoch != self.epoch or now - created > .25:
                self.dropped += 1
                continue
            effect = cfg["effects"].get(data.get("id"), cfg["effects"]["UIConfirm"])
            if op != "preview":
                strength = max(0., min(.55, float(data.get("strength", .5))))
                ms = int(max(50, min(3000, float(data.get("duration", .4)) * 1000)))
                effect = dict(effect, id="test-" + op, wave="sine", wav="", hz=100, ms=ms,
                              left=strength, right=strength, attack=5, sustain=1, release=15,
                              trigger="none", repeats=1, gain=1.)
                if op in ("ch3", "ch4"):
                    self.mixer.clear()
                    self.unverified = op
                    effect.update(left=.5 if op == "ch3" else 0, right=.5 if op == "ch4" else 0)
                elif op in ("l2", "r2"):
                    effect.update(trigger=op, left=0, right=0, ms=2000)
            self.mixer.play(cfg, effect, now, self.store.samples, manual=True)

    def _route(self, want, now):
        if self.hd and not want:
            self.audio.stop_render()
            self.hd = False
        if want and not self.hd and now >= self.retry_hd:
            try:
                actual = self.audio.endpoint(self.reader.path, True)
                if actual != self.endpoint:
                    self.audio.stop_render()
                    raise OSError("音频端点变化，请重新检测")
                self.hd = True
            except OSError as exc:
                self._failed_render(now, exc)

    def _failed_render(self, now, exc):
        self.audio.stop_render()
        self.hd = False
        self.retry_hd = now + 4
        self.endpoint_status = "已降级至传统震动 " + str(exc)
        self._error(self.endpoint_status)
        self.endpoint = {}
        self.next_probe = self.retry_hd

    def _tick(self, now):
        stamp, reader, pid, fg = self.latest
        if now - stamp > .18 or not reader or not reader.usb_feedback_ready:
            reader = None
        cfg = self.store.config
        live = bool(reader and cfg["enabled"] and pid and not self.inhibit and (fg or not cfg["pause"]))
        key = (reader, pid, live, self.epoch)
        if key != self.key:
            self._reset()
            if self.reader is not reader:
                self.endpoint = {}
                self.endpoint_status = ""
                self.next_probe = 0
                self.tests.clear()
            self.reader, self.key = reader, key
            if reader and self.connected is not reader and not self.inhibit:
                self.writer.set(reader)
            self.connected = reader
        if not reader:
            self.status = dict(usb=False, pid=pid, capture="等待 USB DualSense", output="已停止")
            return
        if not self.hd and now >= self.next_probe:
            self._probe(now)
        while self.frames:
            try:
                frame = self.frames.popleft()
            except IndexError:
                break
            if live and now - frame[0] < .1:
                self.detector.context(*frame)
        if self.record_at and now >= self.record_at:
            self.record_at = 0
            if live:
                self.recording = (bytearray(), [], 0)
            else:
                self._error("录制取消，游戏未处于可采集状态")
        if live:
            self._capture(pid, now, cfg)
        else:
            self.capture_status = ("已暂停" if self.inhibit or not cfg["enabled"] else
                                   "等待游戏进入前台" if pid else "未找到可验证的游戏进程")
        if self.epoch != key[-1] or self.latest[1] is not reader or time.perf_counter() - stamp > .18:
            return
        if not self.inhibit:
            self._manual(now, cfg)
        verified = bool(self.endpoint and self.endpoint["key"] == self.store.verified)
        if not self.mixer.voices:
            self.unverified = ""
        want = bool(self.endpoint and (self.unverified or (verified and (live or self.mixer.voices))))
        self._route(want, now)
        if self.unverified and not self.hd:
            self.mixer.clear()
            self.unverified = ""
        out = self.mixer.render(cfg, now, self.hd, live and not self.unverified,
                                pulling=self.detector.fishing.phase == "pull",
                                moving=now <= self.detector.until.get("moving", 0))
        if self.epoch != key[-1] or self.inhibit:
            self.writer.set()
        elif live or self.mixer.voices or self.hd:
            self.writer.set(reader, out)
        else:
            if self.writer.desired[0] is not None and self.writer.applied[0] is reader:
                self.writer.set()
        signal = self.mixer.signal
        if self.hd and self.writer.applied[0] is reader and self.writer.applied[1].audio:
            try:
                if not self.audio.write(signal.block):
                    self.full += 1
                elif self.unverified and cfg["gain"] > 0 and max(signal.peak) > .01:
                    self.tests.add((self.endpoint["key"], self.unverified))
            except OSError as exc:
                self._failed_render(now, exc)
        active = live or bool(self.mixer.voices)
        self.delay = round((time.perf_counter() - now) * 1000, 3) if active else None
        clip = self.clip
        self.status = dict(usb=True, pid=pid, foreground=fg, endpoint=self.endpoint,
                           format=self.endpoint_status, verified=verified, capturing=self.capturing,
                           capture=self.capture_status, output="音频触觉" if self.hd else "传统震动" if active else "就绪",
                           voices=[v.effect["id"] for v in self.mixer.voices],
                           fishing=self.detector.fishing.phase,
                           gait=int(signal.metrics[68]) if self.capturing else 0, impulses=self.impulses,
                           period=round(signal.metrics[69]) if self.capturing else 0,
                           stats=list(self.audio.stats) if self.audio and self.capturing else [],
                           full=self.full, processingMs=self.delay, recording=bool(self.record_at) or self.recording is not None,
                           clip=bool(clip), rms=signal.metrics[0] if signal and live else None,
                           spectrum=signal.metrics[3:67] if signal and self.capturing else [],
                           left=signal.block[::8] if signal and active else [],
                           right=signal.block[1::8] if signal and active else [],
                           clipWave=list(memoryview(clip[0]).cast("h")[::1200]) if clip else [],
                           clipSpectrum=clip[1] if clip else [])
