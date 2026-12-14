"""Unit tests for unified physical buttons, controller detection, BindingResolver and GlyphProvider."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from gamepad.bindings import BindingStore
from gamepad.controller_abstraction import (
    BindingResolver,
    ControllerDetector,
    DeviceCapability,
    PhysicalButton,
    inspect_controller,
    migrate_chord_to_physical,
    migrate_physical_chord_to_legacy,
    to_legacy_button,
    to_physical,
)
from gamepad.glyph_provider import GlyphProvider
from gamepad.model import Button, Device, Kind, Reading


class ControllerAbstractionTests(unittest.TestCase):
    def test_bidirectional_button_mapping_and_chord_migration(self) -> None:
        for btn in Button:
            phys = to_physical(btn)
            self.assertIsNotNone(phys, f"Missing physical mapping for {btn}")
            back = to_legacy_button(phys)
            self.assertEqual(back, btn)

        groups = migrate_chord_to_physical("l1+dpad_up|r1+west")
        self.assertEqual(
            groups,
            [
                (PhysicalButton.LEFT_BUMPER, PhysicalButton.DPAD_UP),
                (PhysicalButton.RIGHT_BUMPER, PhysicalButton.FACE_WEST),
            ],
        )
        self.assertEqual(
            migrate_physical_chord_to_legacy("LEFT_BUMPER+FACE_SOUTH|RIGHT_BUMPER+FACE_WEST"),
            "l1+south|r1+west",
        )

    def test_switch_vs_xbox_vs_playstation_face_labels_never_confused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(Path(tmp) / "bindings.json")
            resolver = BindingResolver(store)

            # Default interact = south; context_exit = east; bag = west; planet_build = north
            ps_south = resolver.resolve_action("interact", theme="playstation")
            xb_south = resolver.resolve_action("interact", theme="xbox")
            sw_south = resolver.resolve_action("interact", theme="switch")
            sw_east = resolver.resolve_action("context_exit", theme="switch")
            sw_west = resolver.resolve_action("bag", theme="switch")
            sw_north = resolver.resolve_action("planet_build", theme="switch")

            self.assertEqual(ps_south.display_labels, ("Cross",))
            self.assertEqual(ps_south.short_glyphs, ("×",))
            self.assertEqual(xb_south.display_labels, ("A",))
            # Switch MUST follow Nintendo physical layout: South=B, East=A, West=Y, North=X
            self.assertEqual(sw_south.display_labels, ("B",))
            self.assertEqual(sw_east.display_labels, ("A",))
            self.assertEqual(sw_west.display_labels, ("Y",))
            self.assertEqual(sw_north.display_labels, ("X",))

            # Nintendo confirm-east swap updates displayed physical button accordingly
            sw_south_swapped = resolver.resolve_action("interact", theme="switch", nintendo_confirm_east=True)
            self.assertEqual(sw_south_swapped.physical_buttons, (PhysicalButton.FACE_EAST,))
            self.assertEqual(sw_south_swapped.display_labels, ("A",))

    def test_live_rebind_and_reverse_keyboard_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(Path(tmp) / "bindings.json")
            resolver = BindingResolver(store)

            # Rebind interact (F) from south to l1+north
            store.update({"interact": "l1+north"}, persist=False)
            prompt = resolver.resolve_keyboard_token("F", theme="playstation")
            self.assertIsNotNone(prompt)
            self.assertEqual(prompt.action_id, "interact")
            self.assertEqual(prompt.physical_buttons, (PhysicalButton.LEFT_BUMPER, PhysicalButton.FACE_NORTH))
            self.assertEqual(prompt.short_glyphs, ("L1", "△"))

            # Build mode reverses '1' to current active build tool group
            b0 = resolver.resolve_keyboard_token("1", theme="xbox", build_mode=True, tool_group=0)
            b1 = resolver.resolve_keyboard_token("1", theme="xbox", build_mode=True, tool_group=1)
            b2 = resolver.resolve_keyboard_token("1", theme="xbox", build_mode=True, tool_group=2)
            self.assertEqual(b0.action_id, "build_tool_1")
            self.assertEqual(b1.action_id, "build_river_1")
            self.assertEqual(b2.action_id, "build_hill_1")

    def test_controller_detector_models_virtual_uncertainty_and_single_joycon(self) -> None:
        ds_edge = Device(index=0, kind=Kind.PLAYSTATION, name="DualSense Edge", vid=0x054C, pid=0x0DF2, transport="usb", native_hid=True)
        det_edge = inspect_controller(ds_edge, all_devices=[ds_edge])
        self.assertEqual(det_edge.model, "dualsense_edge")
        self.assertEqual(det_edge.confidence, "high")
        self.assertIn(DeviceCapability.PADDLE, det_edge.capabilities)
        self.assertIn(DeviceCapability.ADAPTIVE_TRIGGERS, det_edge.capabilities)
        self.assertFalse(det_edge.is_virtual_suspected)

        ds4 = Device(index=0, kind=Kind.PLAYSTATION, name="DualShock 4", vid=0x054C, pid=0x09CC, transport="usb", native_hid=True)
        det_ds4 = inspect_controller(ds4, all_devices=[ds4])
        self.assertEqual(det_ds4.model, "dualshock4")
        self.assertEqual(det_ds4.variant, "dualshock")

        # Single Joy-Con must be treated as horizontal grip, NOT standard dual-stick
        jc_l = Device(index=0, kind=Kind.SWITCH, name="Joy-Con (L)", vid=0x057E, pid=0x2006, transport="bluetooth", native_hid=False)
        det_single = inspect_controller(jc_l, all_devices=[jc_l])
        self.assertTrue(det_single.single_joycon_horizontal)
        self.assertIn(DeviceCapability.SINGLE_JOYCON_HORIZONTAL, det_single.capabilities)

        # Paired Joy-Con L + R recognized as combined pair
        jc_r = Device(index=1, kind=Kind.SWITCH, name="Joy-Con (R)", vid=0x057E, pid=0x2007, transport="bluetooth", native_hid=False)
        det_pair = inspect_controller(jc_l, all_devices=[jc_l, jc_r])
        self.assertFalse(det_pair.single_joycon_horizontal)
        self.assertEqual(det_pair.model, "switch_joycon_pair")

        # Virtual Xbox controller via ViGEm / missing VID/PID flagged as uncertain
        virt = Device(index=0, kind=Kind.XBOX, name="Xbox 360 Controller", vid=0, pid=0, transport="xinput", native_hid=False)
        det_virt = inspect_controller(virt, all_devices=[virt, ds_edge])
        self.assertTrue(det_virt.is_virtual_suspected)
        self.assertEqual(det_virt.confidence, "uncertain")
        self.assertEqual(det_virt.physical_theme, "playstation")

    def test_multi_controller_deadzone_debounce_and_manual_theme(self) -> None:
        det = ControllerDetector()
        ps = Device(index=0, kind=Kind.PLAYSTATION, name="DualSense", vid=0x054C, pid=0x0CE6, transport="usb", native_hid=True)
        sw = Device(index=1, kind=Kind.SWITCH, name="Switch Pro", vid=0x057E, pid=0x2009, transport="usb", native_hid=True)

        # Connect PS first -> immediate switch
        st = det.update(ps, [ps, sw], Reading(connected=True, kind=Kind.PLAYSTATION), now=1.0)
        self.assertEqual(st["active_theme"], "playstation")

        # Minor stick drift on Switch (< 0.28 deadzone) must NOT switch theme
        drift = Reading(connected=True, kind=Kind.SWITCH, left_x=0.15)
        st = det.update(ps, [ps, sw], Reading(connected=True, kind=Kind.PLAYSTATION), other_readings={sw.device_id: drift}, now=2.0)
        self.assertEqual(st["active_theme"], "playstation")

        # Real button press on Switch: needs debounce >= 80ms and cooldown >= 450ms
        sw_press = Reading(connected=True, kind=Kind.SWITCH, pressed=frozenset({Button.SOUTH}))
        det.update(ps, [ps, sw], Reading(connected=True, kind=Kind.PLAYSTATION), other_readings={sw.device_id: sw_press}, now=2.0)
        st_early = det.update(ps, [ps, sw], Reading(connected=True, kind=Kind.PLAYSTATION), other_readings={sw.device_id: sw_press}, now=2.03)
        self.assertEqual(st_early["active_theme"], "playstation")
        st_ok = det.update(ps, [ps, sw], Reading(connected=True, kind=Kind.PLAYSTATION), other_readings={sw.device_id: sw_press}, now=2.12)
        self.assertEqual(st_ok["active_theme"], "switch")

        # Manual override wins over auto detection
        det.set_theme_preference("xbox")
        self.assertEqual(det.state()["active_theme"], "xbox")

    def test_glyph_provider_assets_styles_and_custom_pack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            packs = Path(tmp)
            provider = GlyphProvider(packs_root=packs)
            manifest = provider.manifest()
            self.assertGreaterEqual(manifest["total_assets"], 150)

            # Verify Switch South SVG renders 'B', Xbox South renders 'A', PS South renders cross path
            sw_svg = provider.get_asset("switch", PhysicalButton.FACE_SOUTH, variant="pro_controller")[0].decode("utf-8")
            xb_svg = provider.get_asset("xbox", PhysicalButton.FACE_SOUTH)[0].decode("utf-8")
            ps_svg = provider.get_asset("playstation", PhysicalButton.FACE_SOUTH, variant="dualsense")[0].decode("utf-8")
            self.assertIn(">B<", sw_svg)
            self.assertIn(">A<", xb_svg)
            self.assertIn("M21 21 L43 43", ps_svg)

            # Mono style strips Xbox classic green accent
            xb_mono = provider.get_asset("xbox", PhysicalButton.FACE_SOUTH, style="mono")[0].decode("utf-8")
            self.assertNotIn("#4CD964", xb_mono)

            # Pressed state applies cobalt stroke
            ps_pressed = provider.get_asset("playstation", PhysicalButton.FACE_SOUTH, state="pressed")[0].decode("utf-8")
            self.assertIn("#2B82FF", ps_pressed)

            # Custom icon pack override
            custom_file = packs / "mypack" / "xbox" / "FACE_SOUTH.svg"
            custom_file.parent.mkdir(parents=True, exist_ok=True)
            custom_file.write_text("<svg>CUSTOM_XBOX_A</svg>", encoding="utf-8")
            self.assertEqual(provider.list_custom_packs(), ["mypack"])
            overridden = provider.get_asset("xbox", PhysicalButton.FACE_SOUTH, custom_pack="mypack")[0].decode("utf-8")
            self.assertIn("CUSTOM_XBOX_A", overridden)


if __name__ == "__main__":
    unittest.main()
