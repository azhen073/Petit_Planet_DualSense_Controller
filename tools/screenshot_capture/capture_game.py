"""User-invoked developer tool: capture verified Petit Planet game client frames for UI template creation.

Strict compliance:
- Runs ONLY when explicitly invoked by the user via CLI (never runs automatically in background).
- Targets ONLY the verified Petit Planet game window (never grabs unrelated windows or full desktop).
- Saves PNG frames + JSON metadata (client size, DPI, timestamp) locally to --output directory.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image
from gamepad.hud_capture import WindowCapturer
from gamepad.sink import find_game_window, game_window_metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture local Petit Planet client frames for HUD template creation")
    parser.add_argument("--output", type=Path, default=Path("captured_frames"), help="Output directory for PNG frames")
    parser.add_argument("--count", type=int, default=5, help="Number of frames to capture")
    parser.add_argument("--interval", type=float, default=1.0, help="Seconds between captures")
    parser.add_argument("--scene", type=str, default="exploration", help="Scene label stored in metadata")
    parser.add_argument("--max-width", type=int, default=1920, help="Max output width (0 = full native resolution)")
    parser.add_argument("--max-height", type=int, default=1080, help="Max output height (0 = full native resolution)")
    args = parser.parse_args(argv)

    hwnd = find_game_window()
    if not hwnd:
        print("[screenshot_capture] 未检测到运行中的《星布谷地》(PetitPlanet.exe) 窗口，已安全退出。")
        return 1

    args.output.mkdir(parents=True, exist_ok=True)
    capturer = WindowCapturer(allow_native=True)
    saved = 0
    for idx in range(max(1, args.count)):
        metrics = game_window_metrics(hwnd)
        if not metrics["running"] or metrics["minimized"]:
            print("[screenshot_capture] 游戏窗口已关闭或最小化，停止采集。")
            break
        frame = capturer.capture(hwnd, max_width=args.max_width, max_height=args.max_height)
        if frame is None:
            print(f"[screenshot_capture] 第 {idx + 1} 帧捕获失败（{capturer.stats().get('error', '')}）。")
        else:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            stem = f"{args.scene}_{stamp}_{idx + 1:03d}"
            img_path = args.output / f"{stem}.png"
            meta_path = args.output / f"{stem}.json"
            Image.fromarray(frame.rgb, mode="RGB").save(img_path)
            meta = {
                "scene": args.scene,
                "client_width": frame.client_width,
                "client_height": frame.client_height,
                "captured_width": int(frame.rgb.shape[1]),
                "captured_height": int(frame.rgb.shape[0]),
                "dpi": metrics.get("dpi", 96),
                "backend": frame.backend,
                "capture_ms": round(frame.capture_ms, 2),
                "captured_at": time.time(),
            }
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            saved += 1
            print(f"[screenshot_capture] 已保存 {img_path} ({frame.client_width}x{frame.client_height}, {frame.capture_ms:.1f}ms)")
        if idx + 1 < args.count:
            time.sleep(max(0.1, args.interval))

    print(f"[screenshot_capture] 完成，共保存 {saved} 帧。")
    return 0 if saved > 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
