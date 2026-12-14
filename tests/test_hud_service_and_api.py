"""Integration tests for HudService, HTTP /api/hud/* endpoints, fault isolation & native PetitHud.dll."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from gamepad.bindings import BindingStore
from gamepad.daemon import Daemon, Hub
from gamepad.engine import ConfigStore
from gamepad.haptic_config import HapticStore
from gamepad.hud_config import HudConfigStore
from gamepad.hud_overlay import BTN_PS_CROSS, NativeOverlayRenderer, OverlayRenderFrame, resolve_hud_dll
from gamepad.model import Button, Device, Kind, Reading
from gamepad.ui import serve


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=4.0) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class HudServiceAndApiTests(unittest.TestCase):
    def test_hud_http_api_workbench_preview_and_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hub = Hub()
            daemon = Daemon(
                hub=hub,
                store=BindingStore(root / "bindings.json"),
                haptic_store=HapticStore(root / "haptics.json"),
                config_store=ConfigStore(root / "config.json"),
                hud_config_store=HudConfigStore(root / "hud_config.json"),
            )
            srv = serve(hub, port=0)
            port = srv.server_address[1]
            base = f"http://127.0.0.1:{port}"
            same_origin = {"Origin": base}
            try:
                # HTML includes hud.css and hud.js
                with urllib.request.urlopen(base + "/", timeout=4.0) as r:
                    html = r.read().decode("utf-8")
                self.assertIn("hud.css", html)
                self.assertIn("hud.js", html)

                # GET /api/hud returns full config and glyph manifest
                code, full = _http_json(base + "/api/hud")
                self.assertEqual(code, 200)
                self.assertIn("config", full)
                self.assertIn("glyph_manifest", full)

                # GET /api/hud/glyph serves Switch South as B
                with urllib.request.urlopen(base + "/api/hud/glyph/switch/FACE_SOUTH?variant=pro_controller", timeout=4.0) as r:
                    svg = r.read().decode("utf-8")
                self.assertIn(">B<", svg)

                # POST /api/hud/config persists changes
                code, cfg_res = _http_json(
                    base + "/api/hud/config",
                    method="POST",
                    body={"hud": {"theme": "switch", "opacity": 0.86}},
                    headers=same_origin,
                )
                self.assertEqual(code, 200)
                self.assertEqual(cfg_res["config"]["hud"]["theme"], "switch")

                # Rebind interact in BindingStore and confirm preview immediately reflects new key
                daemon.update_bindings({"interact": "r1+north"})
                code, prev = _http_json(
                    base + "/api/hud/preview",
                    method="POST",
                    body={"theme": "switch", "scene": "EXPLORATION", "demo_hold": True},
                    headers=same_origin,
                )
                self.assertEqual(code, 200)
                self.assertTrue(prev["preview"]["preview"])
                self.assertFalse(prev["preview"]["live_game"])
                interact_item = next(it for it in prev["preview"]["items"] if it["action_id"] == "interact")
                self.assertEqual([b["label"] for b in interact_item["buttons"]], ["R", "X"])

                # Cross-origin POST is rejected with 403
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    _http_json(
                        base + "/api/hud/config",
                        method="POST",
                        body={"hud": {"enabled": False}},
                        headers={"Origin": "http://evil.example"},
                    )
                self.assertEqual(ctx.exception.code, 403)

                # Layout export/import & edit mode toggle
                _, exp = _http_json(base + "/api/hud/layout/export", method="POST", body={}, headers=same_origin)
                self.assertEqual(exp["export"]["kind"], "petitpad-hud-layout")
                _, imp = _http_json(base + "/api/hud/layout/import", method="POST", body=exp["export"], headers=same_origin)
                self.assertTrue(imp["ok"])
                _, ed = _http_json(base + "/api/hud/edit", method="POST", body={"active": True}, headers=same_origin)
                self.assertTrue(ed["edit_mode"])
                _, ed2 = _http_json(base + "/api/hud/edit", method="POST", body={"active": False}, headers=same_origin)
                self.assertFalse(ed2["edit_mode"])
            finally:
                srv.shutdown()
                srv.server_close()

    def test_hud_exception_does_not_break_input_or_haptics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daemon = Daemon(
                hub=Hub(),
                store=BindingStore(root / "bindings.json"),
                haptic_store=HapticStore(root / "haptics.json"),
                config_store=ConfigStore(root / "config.json"),
                hud_config_store=HudConfigStore(root / "hud_config.json"),
            )
            dev = Device(index=0, kind=Kind.PLAYSTATION, name="DualSense", vid=0x054C, pid=0x0CE6, transport="usb", native_hid=True)
            daemon.devices = [dev]
            daemon._selected_device_id = dev.device_id
            daemon.engine.config.target_any_window = True

            # Stub manager.read & sink.apply_actions & feedback.publish
            daemon.manager.read = lambda _d: Reading(
                connected=True, name="DualSense", kind=Kind.PLAYSTATION,
                pressed=frozenset({Button.SOUTH}), data_ok=True, frames=5,
            )
            applied = []
            daemon.sink.apply_actions = lambda **kw: (applied.append(kw) or True)
            fb_calls = []

            class DummyFeedback:
                def publish(self, *args):
                    fb_calls.append(args)

                def invalidate(self):
                    pass

            daemon.feedback = DummyFeedback()

            # Inject hard failure into HUD publish path
            def explode(**_kw):
                raise RuntimeError("simulated HUD crash")

            daemon.hud.publish_input = explode

            # Daemon.step() MUST succeed without raising and still deliver input + haptics
            daemon.step(1.0 / 120.0)
            self.assertEqual(len(applied), 1)
            self.assertIn("interact", applied[0]["held_actions"])
            self.assertEqual(len(fb_calls), 1)

    @unittest.skipUnless(sys.platform == "win32" and resolve_hud_dll().is_file(), "Requires compiled PetitHud.dll on Windows")
    def test_native_overlay_dll_lifecycle_and_wda_exclusion(self) -> None:
        renderer = NativeOverlayRenderer(allow_native=True)
        self.assertTrue(renderer.start(), renderer.error)
        try:
            frame = OverlayRenderFrame(
                visible=True,
                edit_mode=False,
                x=60,
                y=60,
                width=640,
                height=360,
                dpi_scale=1.0,
                global_opacity=0.9,
                ui_scale=1.0,
                theme="playstation",
                style="color",
                animate=True,
                scene_badge_visible=True,
                scene_title="自由探索",
                items=[
                    {
                        "id": "interact",
                        "px_x": 420,
                        "px_y": 280,
                        "width": 170,
                        "height": 38,
                        "buttons": [{"kind": BTN_PS_CROSS, "label": "×"}],
                        "label": "交互",
                        "mode": "hold",
                        "pressed": True,
                        "emphasized": False,
                        "hold_progress": 0.4,
                        "opacity": 1.0,
                    }
                ],
                covers=[],
            )
            self.assertTrue(renderer.submit(frame))
            time.sleep(0.35)
            st = renderer.stats()
            self.assertTrue(st["active"])
            self.assertTrue(st["visible"])
            self.assertTrue(st["wda_excluded"])
            self.assertGreater(st["rendered_frames"], 5)
            self.assertEqual(st["last_error"], 0)

            # Hide on minimize / game close
            frame.visible = False
            self.assertTrue(renderer.submit(frame))
            time.sleep(0.08)
            self.assertFalse(renderer.stats()["visible"])
        finally:
            renderer.stop()


if __name__ == "__main__":
    unittest.main()
