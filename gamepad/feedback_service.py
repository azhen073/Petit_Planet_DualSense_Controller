"""Application boundary for Petit Planet feedback. No hardware calls from HTTP or input."""
from collections import deque
import ctypes as c
import sys
import threading
import time

from .feedback_audio import Audio, PCM
from .feedback_config import Presets, action_gain, output_gain
from .feedback_device import OFF, Writer, Output
from .feedback_events import Dataset, Detector
from .feedback_mixer import Mixer, Signal


def _reader_ready(reader) -> bool:
    if reader is None:
        return False
    ready = getattr(reader, "feedback_ready", None)
    if ready is not None:
        return bool(ready)
    return bool(getattr(reader, "usb_feedback_ready", False))


def _reader_hd(reader) -> bool:
    return bool(getattr(reader, "supports_hd_audio", True))


def _reader_triggers(reader) -> bool:
    return bool(getattr(reader, "supports_triggers", True))


def _reader_kind(reader) -> str:
    return str(getattr(reader, "feedback_kind", "") or "dualsense")


def _reader_name(reader) -> str:
    name = getattr(reader, "feedback_name", None)
    if name:
        return str(name)
    raw = getattr(reader, "name", None)
    if raw:
        return str(raw)
    return {
        "dualsense": "USB DualSense",
        "switch_pro": "Switch Pro 控制器",
        "xinput": "XInput 手柄",
    }.get(_reader_kind(reader), "手柄")


class FeedbackService:
    # Keep USB haptics connected across brief mapping-thread stalls; only drop
    # on true reader disconnect or an actual mapping-thread hang (>= 2.5 s).
    STALE_WARN_S = .20
    STALE_ABORT_S = 2.50
    FRAME_MAX_AGE_S = .45

    def __init__(self, store=None, audio_factory=Audio, on_game_event=None):
        self.store = store or Presets()
        self.dataset = Dataset(self.store.root)
        self.detector = Detector()
        self.audio_factory = audio_factory
        self.on_game_event = on_game_event
        self.frames = deque(maxlen=128)
        self.commands = deque(maxlen=16)
        self.errors = deque(maxlen=12)
        self.interrupts = deque(maxlen=24)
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
        self.stalls = self.expired_frames = self.capture_catchups = 0
        self.max_input_lag_ms = 0.
        self._stalled = False
        self._seen_bg_limits = self._seen_voice_limits = 0
        self.tests = set()
        self.connected = None
        self.audio_clock = None

    def start(self):
        self.writer.thread.start()
        self.worker.start()

    def publish(self, reader, game, actions, moving, building, menu):
        now = time.perf_counter()
        self.latest = (now, reader, game.get("game_pid", 0), game.get("foreground", False))
        if self.store.config["enabled"] and reader:
            self.frames.append((now, self.epoch, actions, moving, building, menu))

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
                      templateCount=len(self.dataset.templates),
                      stalls=self.stalls, maxInputLagMs=self.max_input_lag_ms,
                      expiredFrames=self.expired_frames, captureCatchups=self.capture_catchups,
                      bgLimits=self._seen_bg_limits, voiceLimits=self._seen_voice_limits,
                      interrupts=list(self.interrupts)[-12:])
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
            reader = self.latest[1]
            if self.inhibit:
                raise ValueError("已紧急停止，请先恢复")
            if not self.worker.is_alive() or reader is None:
                raise ValueError("请连接支持震动的手柄（DualSense USB / Xbox / 国产 XInput / Switch Pro）并启用手柄映射")
            if op == "preview" and data.get("id") not in cfg["effects"]:
                raise ValueError("请选择触觉素材")
            if op in ("l2", "r2"):
                if not _reader_triggers(reader):
                    raise ValueError("当前手柄不支持自适应扳机（仅 USB DualSense 可用）")
                if not (cfg["gain"] and output_gain(cfg, op)):
                    raise ValueError("请先启用对应扳机和预设，确认强度大于 0")
            if op in ("ch3", "ch4", "rumble"):
                if op in ("ch3", "ch4") and not _reader_hd(reader):
                    raise ValueError("当前手柄走双马达/握把震动，无需四声道试播")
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

    def _interrupt(self, reason, detail=""):
        now = time.time()
        if self.interrupts:
            last = self.interrupts[-1]
            if last["reason"] == reason and last["detail"] == detail and now - last["time"] < .5:
                return
        self.interrupts.append(dict(time=now, reason=reason, detail=detail))

    def _run(self):
        self.audio = None
        if sys.platform == "win32":
            try:
                k32 = c.WinDLL("kernel32", use_last_error=True)
                k32.GetCurrentThread.restype = c.c_void_p
                k32.SetThreadPriority.argtypes = [c.c_void_p, c.c_int]
                k32.SetThreadPriority(k32.GetCurrentThread(), 1)  # THREAD_PRIORITY_ABOVE_NORMAL
            except OSError:
                pass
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
            self.audio_clock = None
            deadline = time.perf_counter()
            while not self.done.is_set():
                now = time.perf_counter()
                try:
                    self._tick(now)
                except Exception as exc:
                    self._error(type(exc).__name__ + " " + str(exc))
                    self._interrupt("worker_error", f"{type(exc).__name__}: {exc}")
                    self.stop(True)
                    self._reset()
                    self.done.wait(.1)
                deadline += .01 if self.reader else .05
                after = time.perf_counter()
                if deadline < after - .02:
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

    def _reset(self, *, clear_frames=True):
        if self.audio:
            self.audio.stop_render()
            self.audio.stop_capture()
        self.writer.set()
        self.capturing = self.hd = False
        self.audio_clock = None
        self.unverified = ""
        self.recording = None
        self.mixer.clear()
        self.detector.reset()
        if clear_frames:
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
            stats = getattr(audio, "stats", None)
            if stats is not None and stats[0] >= 960:
                blocks = [PCM.from_buffer_copy(pcm)]
                for _ in range(3):
                    if stats[0] < 480:
                        break
                    blocks.append(PCM.from_buffer_copy(audio.read()))
                self.capture_catchups += len(blocks) - 1
            else:
                blocks = (pcm,)
        except OSError as exc:
            self.capture_status = "进程采集失败 " + str(exc)
            self._error(self.capture_status)
            self._interrupt("capture_error", str(exc))
            self.retry_cap = now + 4
            self.capturing = False
            self.audio_clock = None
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
        self.capture_status = "正在采集进程树"
        effects = cfg["effects"]
        detector, mixer = self.detector, self.mixer
        total = len(blocks)
        remaining_s = min(.12, max(0., stats[0] / 48000.)) if (stats is not None and stats[0] > 0) else 0.
        raw_first = now - remaining_s - (total - 1) * .01
        bt_start = raw_first if self.audio_clock is None else max(self.audio_clock + .01, raw_first)
        for idx, block_pcm in enumerate(blocks):
            bt = bt_start + idx * .01
            signal.process(block_pcm, cfg["dsp"], gait)
            metrics = signal.metrics
            self.impulses += int(metrics[70])
            if self.recording is not None:
                frames, spectrum, peak = self.recording
                frames.extend(block_pcm)
                if metrics[2] > peak:
                    spectrum, peak = metrics[3:67], metrics[2]
                self.recording = (frames, spectrum, peak)
                if len(frames) >= 384000:
                    self.clip = self.recording
                    self.recording = None
            # Recognition must continue for muted actions. Otherwise the raw
            # audio can leak through and a muted takeoff loses its landing.
            stage = {"wait_takeoff": "JumpTakeoff", "airborne": "Landing"}.get(detector.vault.phase)
            stage_effect = effects.get(stage) if stage else None
            if stage_effect is not None and not action_gain(cfg, stage_effect):
                mixer.quiet_until = max(mixer.quiet_until, now + .08)
            event = detector.detect(bt, metrics, self.dataset.templates, cfg["mode"], True)
            for key, tool in (("TreeChop", detector.chop), ("MiningHit", detector.mining)):
                if bt < tool.quiet_until:
                    tool_effect = effects.get(key)
                    if tool_effect is not None and action_gain(cfg, tool_effect):
                        mixer.duck = max(mixer.duck, tool.quiet_until)
                    else:
                        mixer.quiet_until = max(mixer.quiet_until, tool.quiet_until)
            if event:
                effect = effects.get(event)
                if effect is None:
                    self._error("缺少触觉素材 " + str(event))
                elif not action_gain(cfg, effect):
                    mixer.quiet_until = max(mixer.quiet_until, now + min(.55, max(.16, effect["ms"] / 1000)))
                else:
                    mixer.play(cfg, effect, now, self.store.samples)
                if self.on_game_event is not None:
                    try:
                        self.on_game_event(event, self.detector.log[-1]["confidence"])
                    except Exception:
                        pass
        self.audio_clock = bt_start + (total - 1) * .01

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
        self._interrupt("render_error", str(exc))
        self.endpoint = {}
        self.next_probe = self.retry_hd

    def _tick(self, now):
        stamp, raw_reader, pid, fg = self.latest
        usb_ready = _reader_ready(raw_reader)
        input_age = max(0., now - stamp) if (usb_ready and stamp > 0) else 0.
        timed_out = bool(usb_ready and stamp > 0 and input_age > self.STALE_ABORT_S)
        if usb_ready and not timed_out:
            reader = raw_reader
            lag_ms = round(input_age * 1000, 1)
            if lag_ms > self.max_input_lag_ms:
                self.max_input_lag_ms = lag_ms
            if input_age > self.STALE_WARN_S:
                if not self._stalled:
                    self._stalled = True
                    self.stalls += 1
                    self._interrupt("mapping_stall", f"映射线程延迟 {round(input_age * 1000)} ms（保持连接）")
            else:
                self._stalled = False
        else:
            reader = None
            self._stalled = False
            if timed_out and self.reader is not None:
                self._interrupt("mapping_timeout", f"映射线程超时 {round(input_age * 1000)} ms")
            elif self.reader is not None:
                self._interrupt("reader_lost", "手柄反馈通道已断开或未就绪")
        cfg = self.store.config
        live = bool(reader and cfg["enabled"] and pid and not self.inhibit and (fg or not cfg["pause"]))
        key = (reader, pid, live, self.epoch)
        if key != self.key:
            old_key = self.key
            preserve_frames = bool(live and (old_key is None or old_key[0] in (None, reader)))
            if old_key is not None:
                old_reader, old_pid, old_live, old_epoch = old_key
                if self.epoch != old_epoch:
                    self._interrupt("config_reset", "配置更新或手动复位")
                elif old_live and not live and reader is not None:
                    if not pid and old_pid:
                        self._interrupt("pid_lost", "游戏进程已退出")
                    elif not fg and cfg["pause"]:
                        self._interrupt("focus_pause", "游戏失去前台暂停")
                    elif not cfg["enabled"]:
                        self._interrupt("disabled", "自动触觉已关闭")
                    elif self.inhibit:
                        self._interrupt("emergency_stop", "已紧急停止")
            # Preserve fresh current-epoch action frames on first connect, recovery, and post-save.
            self._reset(clear_frames=not preserve_frames)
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
            self.status = dict(
                usb=False, pid=pid, capture="等待支持震动的手柄", output="已停止",
                deviceKind="", deviceName="", supportsHd=False, supportsTriggers=False,
            )
            return
        supports_hd = _reader_hd(reader)
        supports_triggers = _reader_triggers(reader)
        device_kind = _reader_kind(reader)
        device_name = _reader_name(reader)
        if supports_hd:
            if not self.hd and now >= self.next_probe:
                self._probe(now)
        else:
            self.endpoint = {}
            self.endpoint_status = (
                "Switch Pro HD Rumble 握把模式（无自适应扳机）"
                if device_kind == "switch_pro"
                else "XInput 双马达震动模式（无自适应扳机）"
            )
        while self.frames:
            try:
                frame = self.frames.popleft()
            except IndexError:
                break
            if len(frame) == 6:
                ts, frame_epoch, actions, moving, building, menu = frame
                if frame_epoch != self.epoch:
                    continue
            else:
                ts, actions, moving, building, menu = frame
            if not live:
                continue
            if now - ts <= self.FRAME_MAX_AGE_S:
                self.detector.context(ts, actions, moving, building, menu)
            else:
                self.expired_frames += 1
                self._interrupt("frame_expired", f"动作帧过期 {round((now - ts) * 1000)} ms")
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
        fresh_stamp, fresh_reader = self.latest[0], self.latest[1]
        if (self.epoch != key[-1] or fresh_reader is not reader
                or (fresh_stamp > 0 and now - fresh_stamp > self.STALE_ABORT_S)):
            return
        if not self.inhibit:
            self._manual(now, cfg)
        verified = bool(supports_hd and self.endpoint and self.endpoint["key"] == self.store.verified)
        if not self.mixer.voices:
            self.unverified = ""
        want = bool(supports_hd and self.endpoint and (self.unverified or (verified and (live or self.mixer.voices))))
        self._route(want, now)
        if self.unverified and not self.hd:
            self.mixer.clear()
            self.unverified = ""
        out = self.mixer.render(cfg, now, self.hd, live and not self.unverified,
                                pulling=self.detector.fishing.phase == "pull",
                                moving=now <= self.detector.until.get("moving", 0))
        if not supports_triggers and (out.l2 != OFF or out.r2 != OFF):
            out = Output(out.left, out.right, audio=out.audio)
        if self.mixer.bg_limit_hits > self._seen_bg_limits:
            self._seen_bg_limits = self.mixer.bg_limit_hits
            self._interrupt("bg_limit", "连续背景达 6 秒，背景冷却 1 秒（独立动作继续触发）")
        if self.mixer.voice_limit_hits > self._seen_voice_limits:
            self._seen_voice_limits = self.mixer.voice_limit_hits
            self._interrupt("voice_limit", "连续动作震动异常达 6 秒，已保护性冷却 1 秒")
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
        if self.hd:
            output_label = "音频触觉"
        elif active:
            output_label = (
                "HD Rumble" if device_kind == "switch_pro"
                else "双马达震动" if device_kind == "xinput"
                else "传统震动"
            )
        else:
            output_label = "就绪"
        self.status = dict(usb=True, pid=pid, foreground=fg, endpoint=self.endpoint,
                           deviceKind=device_kind, deviceName=device_name,
                           supportsHd=supports_hd, supportsTriggers=supports_triggers,
                           format=self.endpoint_status, verified=verified, capturing=self.capturing,
                           capture=self.capture_status, output=output_label,
                           voices=[v.effect["id"] for v in self.mixer.voices],
                           fishing=self.detector.fishing.phase,
                           vault=self.detector.vault.phase,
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
