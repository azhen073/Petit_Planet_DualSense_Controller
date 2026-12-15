"""Tests for multi-controller haptics (Xbox / domestic XInput & Switch Pro HID)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from gamepad.daemon import Daemon, Hub
from gamepad.devices import (
    Device,
    GamepadManager,
    Reading,
    XINPUT_VIBRATION,
    XInputBackend,
    XInputFeedbackAdapter,
    _xinput_motor_scale,
)
from gamepad.feedback_audio import Block, F, PCM
from gamepad.feedback_config import Presets
from gamepad.feedback_device import OFF, Output, Writer
from gamepad.feedback_mixer import Mixer
from gamepad.feedback_service import FeedbackService
from gamepad.hid_native import (
    NINTENDO_VID,
    SWITCH_PRO_NEUTRAL_RUMBLE,
    NativeHidReader,
    encode_switch_hd_rumble,
)
from gamepad.profiles import Kind


class _FakeKernel32:
    """Minimal WriteFile mock capturing raw HID output reports."""

    def __init__(self) -> None:
        self.writes: list[bytes] = []

    def CreateEventW(self, *_args):
        return 1

    def CloseHandle(self, _handle):
        return 1

    def WriteFile(self, _handle, buf, length, written_ptr, _ov):
        self.writes.append(bytes(buf.raw[:length]))
        return 1


class _FakeXInputDll:
    def __init__(self, *, connected: bool = True) -> None:
        self.connected = connected
        self.calls: list[tuple[int, int, int]] = []

    def XInputGetState(self, index, state_ptr):
        return 0 if self.connected else 1167

    def XInputSetState(self, index, vib_ptr):
        vib = ctypes.cast(vib_ptr, ctypes.POINTER(XINPUT_VIBRATION)).contents
        self.calls.append((int(index), int(vib.wLeftMotorSpeed), int(vib.wRightMotorSpeed)))
        return 0


class _FakeAudio:
    """Audio mock that records endpoint() calls and returns synthetic PCM."""

    def __init__(self) -> None:
        self.endpoint_calls = 0
        self.capture_calls = 0
        self.stats = (0, 0, 0, 0, 0)
        self.lib = None
        self._pcm = PCM()

    def endpoint(self, path, start=False):
        self.endpoint_calls += 1
        return {"id": "ep", "format": "48000 Hz · 4 ch", "key": "k"}

    def capture(self, pid):
        self.capture_calls += 1

    def read(self):
        return self._pcm

    def stop_capture(self):
        pass

    def stop_render(self):
        pass

    def write(self, block):
        return True

    def close(self):
        pass


class _FakeSignal:
    def __init__(self) -> None:
        self.block = Block()
        self.background = Block()
        self.metrics = (F * 71)()
        self.peak = (F * 2)()
        self.lib = self

    def process(self, pcm, dsp, gait):
        pass

    def clear(self):
        pass

    def pp_mix_channels(self, block, background, gain, bed, peak, lg, rg):
        peak[0] = min(0.45, max((abs(v) for v in block[0::2]), default=0.0) * gain) * lg
        peak[1] = min(0.45, max((abs(v) for v in block[1::2]), default=0.0) * gain) * rg

    def pp_voice(self, block, params, pcm, history):
        amp_l = params[9]
        amp_r = params[10]
        for i in range(0, len(block), 2):
            block[i] = max(-0.45, min(0.45, block[i] + amp_l))
            block[i + 1] = max(-0.45, min(0.45, block[i + 1] + amp_r))


def _prep_service(svc: FeedbackService, audio: _FakeAudio) -> None:
    svc.audio = audio
    svc.mixer = Mixer(_FakeSignal())
    svc.reader = svc.key = None
    svc.hd = svc.capturing = False
    svc.endpoint = {}
    svc.capture_status = svc.endpoint_status = ""
    svc.retry_cap = svc.retry_hd = svc.next_probe = 0
    svc.recording = None
    svc.unverified = ""
    svc.delay = None
    svc.full = 0


class SwitchProRumbleTests(unittest.TestCase):
    def test_encode_switch_hd_rumble_reference_vectors(self) -> None:
        self.assertEqual(encode_switch_hd_rumble(0.0), SWITCH_PRO_NEUTRAL_RUMBLE)
        self.assertEqual(encode_switch_hd_rumble(-0.5), SWITCH_PRO_NEUTRAL_RUMBLE)
        # Linux hid-nintendo / dekuNukem reference: 320 Hz / 160 Hz at amplitude 1.0
        self.assertEqual(
            encode_switch_hd_rumble(1.0, high_freq=320.0, low_freq=160.0),
            bytes((0x00, 0xC9, 0x40, 0x72)),
        )
        mid = encode_switch_hd_rumble(0.45, high_freq=280.0, low_freq=140.0)
        self.assertEqual(len(mid), 4)
        self.assertNotEqual(mid, SWITCH_PRO_NEUTRAL_RUMBLE)
        # Extreme frequencies clamp without error
        clamped = encode_switch_hd_rumble(2.0, high_freq=9999.0, low_freq=5.0)
        self.assertEqual(len(clamped), 4)

    def test_switch_pro_init_enables_vibration_and_writes_0x10_reports(self) -> None:
        k32 = _FakeKernel32()
        reader = NativeHidReader(
            "\\\\?\\hid#vid_057e&pid_2009",
            NINTENDO_VID,
            0x2009,
            "Nintendo Switch Pro 控制器",
            input_len=64,
            output_len=64,
            kernel32=k32,
        )
        reader.connected = True
        reader.transport = "hid-usb"
        reader._handle = 99

        reader._init_device(99)
        self.assertTrue(reader.handshake_results.get("48-01"))
        # Subcommand 0x48 = 0x01 should be present among init writes
        has_48 = any(len(w) >= 12 and w[0] == 0x01 and w[10] == 0x48 and w[11] == 0x01 for w in k32.writes)
        self.assertTrue(has_48)

        self.assertTrue(reader.switch_feedback_ready)
        self.assertTrue(reader.feedback_ready)
        self.assertFalse(reader.usb_feedback_ready)
        self.assertEqual(reader.feedback_kind, "switch_pro")
        self.assertFalse(reader.supports_hd_audio)
        self.assertFalse(reader.supports_triggers)

        k32.writes.clear()
        self.assertTrue(reader.write_output(Output(left=0.45, right=0.25)))
        self.assertEqual(len(k32.writes), 1)
        pkt = k32.writes[0]
        self.assertEqual(len(pkt), 64)
        self.assertEqual(pkt[0], 0x10)
        self.assertNotEqual(pkt[2:6], SWITCH_PRO_NEUTRAL_RUMBLE)
        self.assertNotEqual(pkt[6:10], SWITCH_PRO_NEUTRAL_RUMBLE)

        # Transition to zero sends neutral once; repeated neutral is deduplicated.
        self.assertTrue(reader.write_output(Output(0.0, 0.0)))
        self.assertEqual(len(k32.writes), 2)
        self.assertEqual(k32.writes[1][2:10], SWITCH_PRO_NEUTRAL_RUMBLE * 2)
        self.assertTrue(reader.write_output(Output(0.0, 0.0)))
        self.assertEqual(len(k32.writes), 2)


class XInputAdapterTests(unittest.TestCase):
    def test_motor_scale_deadzone_and_range(self) -> None:
        self.assertEqual(_xinput_motor_scale(0.0), 0.0)
        self.assertEqual(_xinput_motor_scale(0.01), 0.0)
        self.assertGreater(_xinput_motor_scale(0.02), 0.12)
        self.assertAlmostEqual(_xinput_motor_scale(0.45), 1.0, places=5)
        self.assertAlmostEqual(_xinput_motor_scale(0.9), 1.0, places=5)

    def test_xinput_adapter_writes_dedups_and_caches_in_manager(self) -> None:
        dll = _FakeXInputDll(connected=True)
        xi = XInputBackend()
        xi.dll = dll
        xi.available = True

        mgr = GamepadManager(xinput=xi)
        dev = Device(index=0, kind=Kind.XBOX, name="盖世小鸡 G7 SE", transport="xinput")

        adapter1 = mgr.feedback_reader(dev)
        adapter2 = mgr.feedback_reader(dev)
        self.assertIsInstance(adapter1, XInputFeedbackAdapter)
        self.assertIs(adapter1, adapter2)
        self.assertEqual(adapter1.feedback_kind, "xinput")
        self.assertEqual(adapter1.feedback_name, "盖世小鸡 G7 SE")
        self.assertFalse(adapter1.supports_hd_audio)
        self.assertFalse(adapter1.supports_triggers)
        self.assertTrue(adapter1.feedback_ready)

        # Zero write sent once on startup, then deduplicated on repeated zeros.
        before_threads = threading.active_count()
        self.assertTrue(adapter1.write_output(Output(0.0, 0.0)))
        self.assertTrue(adapter1.write_output(Output(0.0, 0.0)))
        self.assertEqual(dll.calls, [(0, 0, 0)])
        self.assertEqual(threading.active_count(), before_threads)

        # Active hit writes immediately; transition back to zero writes immediately.
        self.assertTrue(adapter1.write_output(Output(0.45, 0.225)))
        self.assertEqual(len(dll.calls), 2)
        self.assertEqual(dll.calls[1][0], 0)
        self.assertEqual(dll.calls[1][1], 65535)
        self.assertGreater(dll.calls[1][2], 30000)

        self.assertTrue(adapter1.write_output(Output(0.0, 0.0)))
        self.assertEqual(dll.calls[-1], (0, 0, 0))

        # Disconnect via read() invalidates adapter cleanly.
        dll.connected = False
        reading = mgr.read(dev)
        self.assertFalse(reading.connected)
        self.assertFalse(adapter1.feedback_ready)


class MultiControllerFeedbackServiceTests(unittest.TestCase):
    def test_xinput_service_skips_wasapi_probe_drives_motors_and_rejects_dualsense_only_ops(self) -> None:
        dll = _FakeXInputDll(connected=True)
        xi = XInputBackend()
        xi.dll = dll
        xi.available = True
        adapter = XInputFeedbackAdapter(xi, 0, "盖世小鸡 Nova Lite")

        with tempfile.TemporaryDirectory() as tmp:
            store = Presets(Path(tmp))
            store.update({"enabled": True, "gain": 0.8})
            audio = _FakeAudio()
            svc = FeedbackService(store=store, audio_factory=lambda: audio)
            _prep_service(svc, audio)
            svc.writer.thread.start()
            try:
                svc.latest = (10.0, adapter, 4321, True)
                svc._tick(10.01)

                # Never probes 4-ch WASAPI audio endpoint for XInput controllers
                self.assertEqual(audio.endpoint_calls, 0)
                self.assertTrue(svc.status["usb"])
                self.assertEqual(svc.status["deviceKind"], "xinput")
                self.assertEqual(svc.status["deviceName"], "盖世小鸡 Nova Lite")
                self.assertFalse(svc.status["supportsHd"])
                self.assertFalse(svc.status["supportsTriggers"])
                self.assertEqual(svc.status["output"], "双马达震动")
                self.assertFalse(svc.hd)

                # Play TreeChop manually and verify non-zero XInput motor output & stripped triggers
                svc.commands.append((10.02, svc.epoch, "preview", {"id": "TreeChop"}))
                svc._tick(10.03)
                time.sleep(0.06)

                non_zero = [c for c in dll.calls if c[1] > 0 or c[2] > 0]
                self.assertTrue(non_zero, f"expected non-zero XInput motor output, got {dll.calls}")
                self.assertEqual(svc.writer.desired[1].l2, OFF)
                self.assertEqual(svc.writer.desired[1].r2, OFF)

                # DualSense-only commands rejected cleanly while rumble/preview accepted
                with mock.patch.object(svc.worker, "is_alive", return_value=True):
                    for bad_op in ("l2", "r2", "ch3", "ch4"):
                        with self.assertRaises(ValueError):
                            svc.command(bad_op, {})
                    self.assertEqual(svc.command("rumble", {"strength": 0.5, "duration": 0.2}), {"ok": True})

                # Emergency stop zeros motors cleanly
                svc.stop(True)
                time.sleep(0.06)
                self.assertEqual(dll.calls[-1], (0, 0, 0))
            finally:
                svc.writer.close()

    def test_switch_pro_service_sends_hd_rumble_packets(self) -> None:
        k32 = _FakeKernel32()
        reader = NativeHidReader(
            "\\\\?\\hid#vid_057e&pid_2009",
            NINTENDO_VID,
            0x2009,
            "Switch Pro 控制器",
            input_len=64,
            output_len=64,
            kernel32=k32,
        )
        reader.connected = True
        reader.transport = "hid-usb"
        reader._handle = 77

        with tempfile.TemporaryDirectory() as tmp:
            store = Presets(Path(tmp))
            store.update({"enabled": True, "gain": 0.8})
            audio = _FakeAudio()
            svc = FeedbackService(store=store, audio_factory=lambda: audio)
            _prep_service(svc, audio)
            svc.writer.thread.start()
            try:
                svc.latest = (20.0, reader, 4321, True)
                svc._tick(20.01)

                self.assertEqual(audio.endpoint_calls, 0)
                self.assertEqual(svc.status["deviceKind"], "switch_pro")
                self.assertEqual(svc.status["output"], "HD Rumble")
                self.assertFalse(svc.status["supportsHd"])
                self.assertFalse(svc.status["supportsTriggers"])

                svc.commands.append((20.02, svc.epoch, "preview", {"id": "MiningHit"}))
                svc._tick(20.03)
                time.sleep(0.06)

                active_pkts = [
                    p for p in k32.writes
                    if p[0] == 0x10 and p[2:10] != SWITCH_PRO_NEUTRAL_RUMBLE * 2
                ]
                self.assertTrue(active_pkts, f"expected active Switch 0x10 rumble packets, got {len(k32.writes)}")

                svc.stop(True)
                time.sleep(0.06)
                self.assertEqual(k32.writes[-1][2:10], SWITCH_PRO_NEUTRAL_RUMBLE * 2)
            finally:
                svc.writer.close()


class DaemonMultiControllerFeedbackTests(unittest.TestCase):
    def test_daemon_publishes_xinput_and_switch_pro_to_feedback_service(self) -> None:
        dll = _FakeXInputDll(connected=True)
        xi = XInputBackend()
        xi.dll = dll
        xi.available = True
        mgr = GamepadManager(xinput=xi)

        hub = Hub()
        daemon = Daemon(hub)
        daemon.manager = mgr
        fake_fb = mock.MagicMock()
        fake_fb.worker.is_alive.return_value = True
        fake_fb.latest = (1.0, object(), 100, True)
        fake_fb.inhibit = False
        daemon.feedback = fake_fb

        # Seed XInput GameSir device
        dev_x = Device(index=0, kind=Kind.XBOX, name="盖世小鸡 G7 SE", transport="xinput")
        daemon.devices = [dev_x]
        daemon._selected_device_id = dev_x.device_id
        daemon._rescan_at = time.monotonic() + 60.0

        with mock.patch.object(mgr, "read", return_value=Reading(connected=True, name=dev_x.name, kind=Kind.XBOX)), \
             mock.patch.object(daemon, "_refresh_game_status", return_value={"game_pid": 999, "foreground": True, "game_running": True}), \
             mock.patch.object(daemon.sink, "apply_actions", return_value=True):
            daemon.sink.last_send_ok = True
            daemon.step(0.01)

        fake_fb.publish.assert_called_once()
        published_reader = fake_fb.publish.call_args.args[0]
        self.assertIsInstance(published_reader, XInputFeedbackAdapter)
        fake_fb.invalidate.assert_not_called()

        # Daemon.rumble routes through FeedbackService when alive and active
        self.assertTrue(daemon.rumble(0.5, 0.25))
        fake_fb.command.assert_called_once_with("rumble", {"strength": 0.5, "duration": 0.25})

        # Also verify Switch Pro native HID device publishes to FeedbackService
        fake_fb.publish.reset_mock()
        k32 = _FakeKernel32()
        sw_path = "\\\\?\\hid#vid_057e&pid_2009"
        sw_reader = NativeHidReader(sw_path, NINTENDO_VID, 0x2009, "Switch Pro 控制器", input_len=64, output_len=64, kernel32=k32)
        sw_reader.connected = True
        sw_reader.transport = "hid-usb"
        sw_reader._handle = 55
        mgr._hid_readers[sw_path] = sw_reader
        dev_sw = Device(index=0, kind=Kind.SWITCH, name="Switch Pro 控制器", vid=NINTENDO_VID, pid=0x2009, transport="hid-usb", path=sw_path, native_hid=True)
        daemon.devices = [dev_sw]
        daemon._selected_device_id = dev_sw.device_id

        with mock.patch.object(mgr, "read", return_value=Reading(connected=True, name=dev_sw.name, kind=Kind.SWITCH)), \
             mock.patch.object(daemon, "_refresh_game_status", return_value={"game_pid": 999, "foreground": True, "game_running": True}), \
             mock.patch.object(daemon.sink, "apply_actions", return_value=True):
            daemon.sink.last_send_ok = True
            daemon.step(0.01)

        fake_fb.publish.assert_called_once()
        self.assertIs(fake_fb.publish.call_args.args[0], sw_reader)
        fake_fb.invalidate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
