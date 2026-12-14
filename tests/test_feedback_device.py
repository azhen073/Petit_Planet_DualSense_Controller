import time
import unittest
from gamepad.feedback_device import Output, RESET, Writer, trigger_block
from gamepad.hid_native import NativeHidReader


class FakeReader:
    path = "simulated-usb"

    def __init__(self):
        self.packets = []

    def write_feedback(self, packet):
        self.packets.append(packet)
        return True


class DeviceTests(unittest.TestCase):
    def test_usb_descriptor(self):
        reader = NativeHidReader("test", 0x054c, 0x0ce6, "DS", input_len=64, output_len=48)
        reader.transport, reader.report_mode, reader.connected = "hid-usb", "usb-full", True
        self.assertTrue(reader.usb_feedback_ready)
        reader.output_len = 0
        self.assertFalse(reader.usb_feedback_ready)
        reader.output_len, reader.transport = 48, "hid-bt"
        self.assertFalse(reader.usb_feedback_ready)

    def test_vectors(self):
        spec = dict(mode="fixed", start=1, end=2, force=3, frequency=30)
        block = trigger_block(spec)
        self.assertEqual(block, bytes.fromhex("21 06 00 90 00 00 00 00 00 00 00"))
        vib = trigger_block(dict(spec, mode="vibration"))
        self.assertEqual((vib[0], vib[9]), (38, 30))
        p = Output(.2, .1, block, vib).encode()
        self.assertEqual(p[:5], bytes([2, 15, 0, 26, 51]))
        self.assertEqual((p[11], p[22]), (38, 33))
        self.assertEqual(Output(.2, .1, block, vib, True).encode()[1:5], bytes([12, 0, 0, 0]))
        self.assertEqual(RESET.encode()[1], 12)
        with self.assertRaises(ValueError):
            Output(float("nan")).encode()

    def test_switch_reconnect_watchdog(self):
        a, b, w = FakeReader(), FakeReader(), Writer()
        w.thread.start()
        try:
            w.set(a, Output(.1))
            time.sleep(.04)
            w.set(a, Output(audio=True))
            time.sleep(.04)
            self.assertEqual(a.packets[-2], RESET.encode())
            w.set(b, Output(.1, .2))
            time.sleep(.22)
            self.assertEqual(a.packets[-1], RESET.encode())
            self.assertEqual(b.packets, [RESET.encode(), Output(.1, .2).encode(), RESET.encode()])
        finally:
            w.close()
