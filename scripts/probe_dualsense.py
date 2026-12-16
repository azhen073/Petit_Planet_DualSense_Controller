"""Read-only USB capability probe by default. Start PetitPad only after this exits."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gamepad.devices import GamepadManager
from gamepad.feedback_audio import Audio, Block
from gamepad.feedback_device import Output, Writer, trigger_block


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", choices=["left", "right", "l2", "r2", "ch3", "ch4", "switch"])
    args = parser.parse_args()
    manager, writer = GamepadManager(), Writer()
    audio = None
    try:
        audio = Audio()
        pads = [d for d in manager.scan() if d.native_hid and (d.vid, d.pid) == (0x054c, 0x0ce6)]
        time.sleep(.4)
        matches = []
        for d in pads:
            manager.read(d)
            reader = manager.feedback_reader(d)
            print(d.name, d.transport, d.report_mode, d.input_len, d.output_len)
            if reader:
                matches.append(reader)
                try:
                    print(json.dumps(audio.endpoint(d.path), ensure_ascii=False))
                except OSError as exc:
                    print(exc)
        if not matches:
            print("未发现报告格式匹配的 USB DualSense")
        if not args.test:
            return
        if len(matches) != 1:
            parser.error("测试时请仅连接一只 USB DualSense")
        reader = matches[0]
        writer.thread.start()
        for test in (["left", "ch3", "right"] if args.test == "switch" else [args.test]):
            spec = dict(force=2, mode="fixed", start=3, end=7, frequency=30)
            hd = test.startswith("ch")
            state = Output(.15 if test == "left" else 0, .15 if test == "right" else 0,
                           audio=hd, **({test: trigger_block(spec)} if test in ("l2", "r2") else {}))
            if hd:
                audio.endpoint(reader.path, True)
            writer.set(reader, state)
            time.sleep(.05)
            if writer.applied != (reader, state):
                raise OSError("HID 写入未确认")
            import math
            block = Block()
            for i in range(480):
                block[i * 2 + int(test == "ch4")] = .07 * math.sin(i * math.tau / 480)
            for _ in range(25):
                writer.set(reader, state)
                if hd and not audio.write(block):
                    raise OSError("音频缓冲区已满")
                time.sleep(.01)
            audio.stop_render()
            writer.set()
            time.sleep(.25)
        print("已提交测试，HID 错误数", writer.errors, "。请人工核对位置和停止状态。")
    finally:
        if audio:
            audio.close()
        writer.close()
        manager.close()


if __name__ == "__main__":
    main()
