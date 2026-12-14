"""Unit tests for HudConfigStore, ContextManager, EventBus fault isolation, and InputModeDetector."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from gamepad.context_manager import ContextManager, GameScene
from gamepad.event_bus import EventBus
from gamepad.hud_config import HUD_CONFIG_VERSION, HudConfigStore, validate_hud_config
from gamepad.input_mode import (
    INPUT_MODE_CONTROLLER,
    INPUT_MODE_KBM,
    PETITPAD_EXTRA_INFO,
    InputModeDetector,
)
from gamepad.model import Button, Reading


class HudConfigAndContextTests(unittest.TestCase):
    def test_config_validation_atomic_persistence_and_corrupt_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "hud_config.json"
            store = HudConfigStore(cfg_path)
            self.assertEqual(store.data["version"], HUD_CONFIG_VERSION)

            # Invalid / out-of-range values are clamped safely
            updated = store.update(
                {
                    "hud": {
                        "theme": "playstation",
                        "opacity": 99.0,
                        "scale": 0.1,
                        "iconSize": 999,
                        "recognition": {"confidenceThreshold": 0.1, "captureFps": 120},
                        "layout": {
                            "anchor": "bottom_left",
                            "elementOverrides": {"interact": {"normX": 0.15, "normY": 0.85, "scale": 1.2}},
                        },
                    }
                }
            )
            self.assertEqual(updated["hud"]["theme"], "playstation")
            self.assertEqual(updated["hud"]["opacity"], 1.0)
            self.assertEqual(updated["hud"]["scale"], 0.6)
            self.assertEqual(updated["hud"]["iconSize"], 56)
            self.assertEqual(updated["hud"]["recognition"]["confidenceThreshold"], 0.5)
            self.assertEqual(updated["hud"]["recognition"]["captureFps"], 30)

            # Reload persists changes
            reloaded = HudConfigStore(cfg_path)
            self.assertEqual(reloaded.data["hud"]["theme"], "playstation")
            self.assertEqual(reloaded.data["hud"]["layout"]["elementOverrides"]["interact"]["normX"], 0.15)

            # Layout export & import
            exported = reloaded.export_layout()
            reloaded.reset()
            self.assertEqual(reloaded.data["hud"]["layout"]["anchor"], "bottom_right")
            reloaded.import_layout(exported)
            self.assertEqual(reloaded.data["hud"]["layout"]["anchor"], "bottom_left")

            # Corrupt JSON recovers safely & creates .bak backup
            cfg_path.write_text("{corrupt json!!!", encoding="utf-8")
            recovered = HudConfigStore(cfg_path)
            self.assertEqual(recovered.data["hud"]["theme"], "auto")
            self.assertTrue(recovered.last_error)
            backups = list(Path(tmp).glob("*.bak"))
            self.assertGreaterEqual(len(backups), 1)

    def test_event_bus_fault_isolation(self) -> None:
        bus = EventBus()
        received = []

        def broken(_ev):
            raise RuntimeError("subscriber crashed")

        def healthy(ev):
            received.append(ev.payload["value"])

        bus.subscribe("test.topic", broken)
        bus.subscribe("test.topic", healthy)
        bus.publish("test.topic", {"value": 42}, source="unit")

        self.assertEqual(received, [42])
        self.assertEqual(bus.stats()["errors"], 1)
        self.assertEqual(bus.stats()["published"], 1)

    def test_context_manager_confirmation_conflict_protection_and_audio_linkage(self) -> None:
        bus = EventBus()
        ctx = ContextManager(bus)

        # Game starts -> EXPLORATION
        snap = ctx.update_window_state(game_running=True, foreground=True, now=1.0)
        self.assertEqual(snap.scene, GameScene.EXPLORATION)

        # Visual scene requires 2 consecutive confirmed frames
        snap1 = ctx.submit_visual_scene("FISHING", 0.92, now=1.2)
        self.assertEqual(snap1.scene, GameScene.EXPLORATION)
        snap2 = ctx.submit_visual_scene("FISHING", 0.94, now=1.4)
        self.assertEqual(snap2.scene, GameScene.FISHING)

        # Authoritative BUILDING mode overrides visual and records conflicts without flipping away
        ctx.update_input_state(build_mode=True, build_tool_group=1, now=2.0)
        self.assertEqual(ctx.snapshot().scene, GameScene.BUILDING)
        ctx.submit_visual_scene("EXPLORATION", 0.95, now=2.1)
        ctx.submit_visual_scene("EXPLORATION", 0.96, now=2.2)
        self.assertEqual(ctx.snapshot().scene, GameScene.BUILDING)
        self.assertGreaterEqual(len(ctx.conflicts()), 1)
        self.assertEqual(ctx.conflicts()[-1]["resolution"], "kept_authoritative")

        # Exit build mode -> confirmed audio FishingBite puts context into FISHING
        ctx.update_input_state(build_mode=False, now=5.5)
        snap_fish = ctx.submit_audio_event("FishingBite", 0.96, now=5.6)
        self.assertEqual(snap_fish.scene, GameScene.FISHING)

    def test_input_mode_detector_filters_petitpad_synthetic_input(self) -> None:
        bus = EventBus()
        det = InputModeDetector(bus, enable_raw_input=False)
        self.assertEqual(det.mode(), INPUT_MODE_CONTROLLER)

        # PetitPad synthetic SendInput events (hDevice==NULL or PETITPAD_EXTRA_INFO) MUST NEVER hide HUD!
        det.note_raw_kbm_event(is_hardware=False, extra_info=0, kind="keyboard", now=1.0)
        det.note_raw_kbm_event(is_hardware=True, extra_info=PETITPAD_EXTRA_INFO, kind="mouse", dx=200, dy=0, now=1.1)
        self.assertEqual(det.mode(), INPUT_MODE_CONTROLLER)
        self.assertEqual(det.state()["synthetic_ignored"], 2)
        self.assertFalse(det.should_hide_hud(hide_on_kbm=True))

        # Tiny physical mouse jitter (<24px) must NOT switch mode
        det.note_raw_kbm_event(is_hardware=True, extra_info=0, kind="mouse", dx=6, dy=4, now=2.0)
        self.assertEqual(det.mode(), INPUT_MODE_CONTROLLER)

        # Real physical keyboard event switches to KBM mode & hides HUD
        det.note_raw_kbm_event(is_hardware=True, extra_info=0, kind="keyboard", now=3.0)
        self.assertEqual(det.mode(), INPUT_MODE_KBM)
        self.assertTrue(det.should_hide_hud(hide_on_kbm=True))

        # Controller button press restores Controller mode after cooldown
        det.note_controller_reading(Reading(connected=True, pressed=frozenset({Button.SOUTH})), now=3.5)
        self.assertEqual(det.mode(), INPUT_MODE_CONTROLLER)

        # Manual policy overrides auto switching
        det.set_policy("controller")
        det.note_raw_kbm_event(is_hardware=True, extra_info=0, kind="keyboard", now=5.0)
        self.assertEqual(det.mode(), INPUT_MODE_CONTROLLER)


if __name__ == "__main__":
    unittest.main()
