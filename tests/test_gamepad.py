"""PetitPad 单元测试：全功能键位与组合键解析、DualSense 触控板双模、原生 HID、多协议发现与本地服务。"""
from __future__ import annotations

import contextlib
import ctypes
import http.client
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gamepad import __version__  # noqa: E402
from gamepad.bindings import (  # noqa: E402
    ACTION_CATALOG,
    ACTIONS_BY_ID,
    BindingSaveError,
    BindingStore,
    BindingValidationError,
    ChordResolver,
    DEFAULT_BINDINGS,
    normalize_chord,
)
from gamepad.daemon import Daemon, Hub, filter_taps_while_tool_held  # noqa: E402
from gamepad.devices import GamepadManager, discover, pair_slots  # noqa: E402
from gamepad.engine import ConfigStore, Engine, EngineConfig, apply_deadzone  # noqa: E402
from gamepad.haptic_config import HapticStore  # noqa: E402
from gamepad.haptics import (  # noqa: E402
    OUTPUT_BT_REPORT_ID,
    OUTPUT_USB_REPORT_ID,
    TRIGGER_BLOCK_OFFSET_LEFT,
    TRIGGER_BLOCK_OFFSET_RIGHT,
    TRIGGER_OFF,
    TRIGGER_VIBRATION,
    build_bt_report,
    build_trigger_off,
    build_trigger_vibration,
    build_usb_report,
)
from gamepad.hid_native import (  # noqa: E402
    DUALSENSE_PIDS,
    ERROR_IO_PENDING,
    ERROR_OPERATION_ABORTED,
    KEEPALIVE_INTERVAL,
    RECOVERY_COOLDOWN,
    REPORT_MODE_BT_FULL,
    REPORT_MODE_BT_SIMPLE,
    REPORT_MODE_USB_FULL,
    SONY_VID,
    NativeHidReader,
    WAIT_OBJECT_0,
    WAIT_TIMEOUT,
    _configure_hid,
    _configure_kernel32,
    bt_simple_hint,
    parse_dualshock4_report,
    parse_dualsense_report,
    parse_hid_report,
    parse_switch_pro_report,
    supports_native_hid,
)
from gamepad.model import Button, Device, Kind, Reading  # noqa: E402
from gamepad.profiles import PROFILES, classify, classify_detail, profile_for  # noqa: E402
from gamepad.sink import InputSink  # noqa: E402
from gamepad.touchpad import TouchpadProcessor  # noqa: E402
from gamepad.ui import MAX_REQUEST_BYTES, safe_json_for_script, serve  # noqa: E402


def workbench_source():
    return "\n".join(
        (ROOT / "ui" / name).read_text(encoding="utf-8")
        for name in ("index.html", "workbench.css", "workbench-api.js", "workbench.js")
    )


class ProfileTests(unittest.TestCase):
    def test_face_labels_follow_vendor(self):
        self.assertEqual(profile_for(Kind.XBOX).face_labels(), ["A", "B", "X", "Y"])
        self.assertEqual(profile_for(Kind.PLAYSTATION).face_labels(), ["×", "○", "□", "△"])
        self.assertEqual(profile_for(Kind.SWITCH).face_labels(), ["B", "A", "Y", "X"])
        self.assertEqual(profile_for(Kind.GENERIC).face_labels(), ["A", "B", "X", "Y"])

    def test_shoulder_and_trigger_naming(self):
        self.assertEqual(profile_for(Kind.XBOX).glyph(Button.L2).label, "LT")
        self.assertEqual(profile_for(Kind.PLAYSTATION).glyph(Button.L2).label, "L2")
        self.assertEqual(profile_for(Kind.SWITCH).glyph(Button.R2).label, "ZR")
        self.assertEqual(profile_for(Kind.SWITCH).glyph(Button.START).label, "+")

    def test_all_four_profiles_exist(self):
        self.assertEqual(set(PROFILES), {Kind.XBOX, Kind.PLAYSTATION, Kind.SWITCH, Kind.GENERIC})

    def test_classify_vendor_ids(self):
        self.assertEqual(classify(0x054C, 0x0CE6, "")[0], Kind.PLAYSTATION)
        self.assertEqual(classify(0x054C, 0x05C4, "")[1], "DualShock 4 无线控制器")
        self.assertEqual(classify(0x057E, 0x2009, "")[0], Kind.SWITCH)
        self.assertEqual(classify(0x057E, 0x2007, "")[1], "Joy-Con (R)")
        self.assertEqual(classify(0x045E, 0x0B13, "Xbox Wireless Controller")[0], Kind.XBOX)

    def test_classify_third_party_and_domestic_group_under_xbox(self):
        for vid, pid, raw_name, expected_brand in (
            (0x2DC8, 0x0000, "8BitDo Pro 2", "八位堂 8BitDo"),
            (0x0000, 0x0000, "BETOP 北通手柄", "北通 BETOP"),
            (0x0000, 0x0000, "Flydigi Direwolf 4", "飞智 Flydigi"),
            (0x0000, 0x0000, "Flydigi 飞智 八爪鱼", "飞智 Flydigi"),
            (0x3537, 0x0001, "GameSir Cyclone 2", "盖世小鸡 GameSir"),
            (0x352D, 0x0001, "BIGBIG WON Rainbow 2", "墨将 BIGBIG WON"),
            (0x31E3, 0x0001, "GuliKit KK3 Max", "谷粒 GuliKit"),
        ):
            kind, name, vendor, domestic = classify_detail(vid, pid, raw_name)
            self.assertEqual(kind, Kind.XBOX)
            self.assertEqual(name, raw_name)
            self.assertEqual(vendor, expected_brand)
            self.assertTrue(domestic)

        self.assertEqual(classify(0x0000, 0x0000, "Nintendo Switch Pro Controller")[0], Kind.SWITCH)
        self.assertEqual(classify(0x054C, 0x0CE6, "DualSense Wireless Controller")[0], Kind.PLAYSTATION)


class NativeHidParserTests(unittest.TestCase):
    def test_supports_native_hid_table(self):
        self.assertTrue(supports_native_hid(0x054C, 0x0CE6))
        self.assertTrue(supports_native_hid(0x054C, 0x09CC))
        self.assertTrue(supports_native_hid(0x057E, 0x2009))
        self.assertFalse(supports_native_hid(0x045E, 0x0B13))

    def test_dualsense_usb_report_with_touchpad_and_click(self):
        pkt = bytearray(64)
        pkt[0] = 0x01
        pkt[1] = 255
        pkt[2] = 0
        pkt[3] = 128
        pkt[4] = 128
        pkt[5] = 204
        pkt[6] = 51
        pkt[8] = 0x20 | 0x06
        pkt[9] = 0x01 | 0x20
        pkt[10] = 0x01 | 0x02  # PS + Touchpad click
        # Touchpad finger 0 active (bit7=0, id=5), x=960 (~0.5), y=540 (~0.5)
        x_raw, y_raw = 960, 540
        pkt[33] = 0x05
        pkt[34] = x_raw & 0xFF
        pkt[35] = ((x_raw >> 8) & 0x0F) | ((y_raw & 0x0F) << 4)
        pkt[36] = (y_raw >> 4) & 0xFF
        pkt[37] = 0x80  # finger 1 untouched
        pkt[53] = 0x08
        res = parse_dualsense_report(bytes(pkt))
        self.assertIsNotNone(res)
        reading, battery = res
        self.assertEqual(reading.kind, Kind.PLAYSTATION)
        self.assertIn(Button.SOUTH, reading.pressed)
        self.assertIn(Button.TOUCHPAD, reading.pressed)
        self.assertTrue(reading.touch_active)
        self.assertEqual(reading.touch_id, 5)
        self.assertAlmostEqual(reading.touch_x, 0.5, places=2)
        self.assertAlmostEqual(reading.touch_y, 0.5, places=2)
        self.assertFalse(reading.touch2_active)
        self.assertEqual(battery, 85)

    def test_dualsense_bluetooth_report_with_touchpad(self):
        pkt = bytearray(78)
        pkt[0] = 0x31
        pkt[2] = 0
        pkt[3] = 255
        pkt[4] = 128
        pkt[5] = 128
        pkt[6] = 255
        pkt[7] = 0
        pkt[9] = 0x80 | 0x00
        pkt[10] = 0x02
        pkt[11] = 0x02  # Touchpad click
        x_raw, y_raw = 1919, 0
        pkt[34] = 0x09  # active finger 0, id 9
        pkt[35] = x_raw & 0xFF
        pkt[36] = ((x_raw >> 8) & 0x0F) | ((y_raw & 0x0F) << 4)
        pkt[37] = (y_raw >> 4) & 0xFF
        pkt[54] = 0x06
        res = parse_hid_report(0x054C, 0x0CE6, bytes(pkt))
        self.assertIsNotNone(res)
        reading, battery = res
        self.assertIn(Button.NORTH, reading.pressed)
        self.assertIn(Button.TOUCHPAD, reading.pressed)
        self.assertTrue(reading.touch_active)
        self.assertAlmostEqual(reading.touch_x, 1.0, places=2)
        self.assertAlmostEqual(reading.touch_y, 0.0, places=2)
        self.assertEqual(battery, 65)

    def test_dualshock4_usb_report_parsing(self):
        pkt = bytearray(64)
        pkt[0] = 0x01
        pkt[1] = 128
        pkt[2] = 128
        pkt[3] = 255
        pkt[4] = 0
        pkt[5] = 0x40 | 0x02
        pkt[6] = 0x10
        pkt[7] = 0x02  # touchpad click
        pkt[8] = 128
        pkt[9] = 255
        res = parse_dualshock4_report(bytes(pkt))
        self.assertIsNotNone(res)
        reading, _ = res
        self.assertIn(Button.EAST, reading.pressed)
        self.assertIn(Button.TOUCHPAD, reading.pressed)

    def test_switch_pro_full_0x30_and_simple_0x3f_parsing(self):
        pkt30 = bytearray(49)
        pkt30[0] = 0x30
        pkt30[2] = 0x60
        pkt30[3] = 0x08 | 0x80
        pkt30[4] = 0x02 | 0x10
        pkt30[5] = 0x02 | 0x40
        pkt30[6], pkt30[7], pkt30[8] = 0x00, 0x08, 0x80
        pkt30[9], pkt30[10], pkt30[11] = 0x00, 0x08, 0x80
        res30 = parse_switch_pro_report(bytes(pkt30))
        self.assertIsNotNone(res30)
        reading, battery = res30
        self.assertEqual(reading.kind, Kind.SWITCH)
        self.assertIn(Button.EAST, reading.pressed)
        self.assertEqual(battery, 75)

        pkt3f = bytearray(12)
        pkt3f[0] = 0x3F
        pkt3f[1] = 0x01 | 0x10
        pkt3f[3] = 0x04
        pkt3f[4:6] = (65535).to_bytes(2, "little")
        pkt3f[6:8] = (32768).to_bytes(2, "little")
        pkt3f[8:10] = (32768).to_bytes(2, "little")
        pkt3f[10:12] = (32768).to_bytes(2, "little")
        res3f = parse_hid_report(0x057E, 0x2009, bytes(pkt3f))
        self.assertIsNotNone(res3f)
        self.assertIn(Button.SOUTH, res3f[0].pressed)


class BindingsAndChordTests(unittest.TestCase):
    def test_all_petit_planet_actions_have_defaults(self):
        # 常规动作 31 项（含新增场景按钮）+ 建造模式专属动作 17 项，共 48。
        self.assertEqual(len(ACTION_CATALOG), 48)
        # 常规动作默认都有绑定；phone 改为独立可绑定动作，默认由短按 B(close_ui) 承担 Esc；
        # 建造动作的默认键位在 build_overrides 覆盖层，除 build_toggle 外默认留空。
        for spec in ACTION_CATALOG:
            if spec.id == "phone":
                continue
            if spec.group == "build" and spec.id != "build_toggle":
                continue
            self.assertTrue(DEFAULT_BINDINGS[spec.id])
        for action_id in ("activity_center", "star_sea", "planet_build", "precision_plant"):
            self.assertNotIn("+", DEFAULT_BINDINGS[action_id])
        # 按用户决定，确认点击绑回 A
        self.assertEqual(DEFAULT_BINDINGS["confirm_click"], "south")

    def test_build_actions_live_in_override_layer(self):
        # 建造专属键位全部落在 build_overrides，且只作用于 group=build 的动作或让位屏蔽。
        from gamepad.bindings import ACTIONS_BY_ID, DEFAULT_BUILD_OVERRIDES
        for action_id in DEFAULT_BUILD_OVERRIDES:
            self.assertIn(action_id, ACTIONS_BY_ID)
        build_ids = [a.id for a in ACTION_CATALOG if a.group == "build"]
        self.assertEqual(len(build_ids), 17)
        for action_id in ("build_rotate", "build_focus", "build_reclaim",
                          "build_tool_1", "build_tool_2", "build_tool_3", "build_tool_4",
                          "build_river_1", "build_river_2", "build_river_3",
                          "build_hill_1", "build_hill_2", "build_hill_3",
                          "build_tool_cycle", "build_undo", "build_redo"):
            self.assertIn(action_id, DEFAULT_BUILD_OVERRIDES)
        # 让位键：普通功能在建造模式屏蔽（滚轮已恢复，不在让位列表）。
        for masked in ("bag", "planet_build", "precision_plant", "map", "emote",
                       "meal", "camera", "starbay", "dig_soil", "sow_seed",
                       "water_crop", "star_sea", "slow_walk"):
            self.assertEqual(DEFAULT_BUILD_OVERRIDES[masked], "")
        # 滚轮在建造模式恢复为 RB+↑/↓。
        self.assertEqual(DEFAULT_BUILD_OVERRIDES["wheel_up"], "r1+dpad_up")
        self.assertEqual(DEFAULT_BUILD_OVERRIDES["wheel_down"], "r1+dpad_down")

    def test_build_rb_combos_and_combo_key_output(self):
        # 点按 RB=切工具组；RB+LT=撤销；RB+RT=重做；RB+↑/↓=滚轮，四者互不串扰。
        from gamepad.sink import resolve_output_vks, VK
        store = BindingStore(path=None)
        build = store.effective_bindings(True)
        self.assertEqual(build["build_tool_cycle"], "r1")
        self.assertEqual(build["build_undo"], "r1+l2")
        self.assertEqual(build["build_redo"], "r1+r2")

        r = ChordResolver()
        r.step(frozenset({Button.R1}), build, now=0.0)
        f = r.step(frozenset(), build, now=0.1)  # 松开帧触发点按
        self.assertIn("build_tool_cycle", f.tapped_actions)
        self.assertNotIn("build_undo", f.tapped_actions)

        for pressed, expected in (
            (frozenset({Button.R1, Button.L2}), "build_undo"),
            (frozenset({Button.R1, Button.R2}), "build_redo"),
        ):
            f2 = ChordResolver().step(pressed, build, now=1.0)
            self.assertIn(expected, f2.tapped_actions)
            self.assertNotIn("build_tool_cycle", f2.tapped_actions)
        # RB+↑/↓ = 滚轮上/下（hold），不误触发工具组切换。
        fw = ChordResolver().step(frozenset({Button.R1, Button.DPAD_UP}), build, now=2.0)
        self.assertIn("wheel_up", fw.held_actions)
        self.assertNotIn("build_tool_cycle", fw.tapped_actions)

        self.assertEqual(resolve_output_vks("LCTRL+Z"), (VK["LCTRL"], VK["Z"]))
        self.assertEqual(resolve_output_vks("LCTRL+SHIFT+Z"),
                         (VK["LCTRL"], VK["SHIFT"], VK["Z"]))

    def test_build_toggle_long_press_and_override_inheritance(self):
        # 普通模式短按←=种植（松开帧触发）、长按←=build_toggle；回收已改到 X/□=west。
        from gamepad.bindings import LONG_PRESS_SECONDS
        store = BindingStore(path=None)
        normal = store.effective_bindings(False)
        build = store.effective_bindings(True)
        self.assertEqual(normal["precision_plant"], "dpad_left")
        self.assertEqual(build["build_reclaim"], "west")
        self.assertEqual(build["precision_plant"], "")  # precision_plant 让位

        r1 = ChordResolver()
        r1.step(frozenset({Button.DPAD_LEFT}), normal, now=0.0)
        rel = r1.step(frozenset(), normal, now=0.1)
        self.assertIn("precision_plant", rel.tapped_actions)

        r2 = ChordResolver()
        r2.step(frozenset({Button.DPAD_LEFT}), normal, now=1.0)
        held = r2.step(frozenset({Button.DPAD_LEFT}), normal, now=1.0 + LONG_PRESS_SECONDS + 0.01)
        self.assertIn("build_toggle", held.held_actions)

        r3 = ChordResolver()
        f = r3.step(frozenset({Button.WEST}), build, now=2.0)
        self.assertIn("build_reclaim", f.tapped_actions)
        self.assertNotIn("precision_plant", f.tapped_actions)

    def test_build_tool_groups_share_dpad_and_only_active_group_resolves(self):
        # 三组工具统一 ↑/↓/→；tool_group 决定哪一组生效，避免同帧触发三组。
        from gamepad.bindings import BUILD_TOOL_GROUPS, LONG_PRESS_SECONDS
        store = BindingStore(path=None)
        self.assertEqual(len(BUILD_TOOL_GROUPS), 3)
        for group_index, group in enumerate(BUILD_TOOL_GROUPS):
            eff = store.effective_bindings(True, group_index)
            # 当前组三键有效，其余两组六键全部置空
            for aid in group:
                self.assertTrue(eff[aid], f"组{group_index} 的 {aid} 应有效")
            for gi2, group2 in enumerate(BUILD_TOOL_GROUPS):
                if gi2 != group_index:
                    for aid in group2:
                        self.assertEqual(eff[aid], "", f"组{group_index} 下 {aid} 应置空")
            # 十字键↑ 只解析出当前组的一个工具动作（不含另两组）
            f = ChordResolver().step(frozenset({Button.DPAD_UP}), eff, now=group_index * 2.0)
            self.assertNotIn("build_rotate", f.held_actions)  # 短按未达阈值不触发长按
        # 长按时长达到阈值：旋转动作触发；短按松开：当前组工具 1 触发
        eff0 = store.effective_bindings(True, 0)
        r = ChordResolver()
        r.step(frozenset({Button.DPAD_UP}), eff0, now=0.0)
        h = r.step(frozenset({Button.DPAD_UP}), eff0, now=LONG_PRESS_SECONDS + 0.02)
        self.assertIn("build_rotate", h.held_actions)
        r2 = ChordResolver()
        r2.step(frozenset({Button.DPAD_UP}), eff0, now=0.0)
        t = r2.step(frozenset(), eff0, now=0.1)
        self.assertIn("build_tool_1", t.tapped_actions)
        # 滚轮在建造模式恢复
        self.assertEqual(eff0["wheel_up"], "r1+dpad_up")
        self.assertEqual(eff0["wheel_down"], "r1+dpad_down")

    def test_build_overrides_persist_across_reload(self):
        # 让位屏蔽项（普通动作）也必须在重载后保留，否则建造模式同键误触发。
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bindings.json"
            s1 = BindingStore(path=p)
            s1.update(build_overrides_patch={"build_rotate": "south", "map": "dpad_right"})
            raw = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(raw["build_overrides"]["build_rotate"], "south")
            s2 = BindingStore(path=p)
            self.assertEqual(s2.build_overrides["build_rotate"], "south")
            self.assertEqual(s2.build_overrides["map"], "dpad_right")
            self.assertEqual(s2.effective_bindings(True)["build_rotate"], "south")

    def test_chord_suppresses_plain_key_and_modifier_solo_tap(self):
        resolver = ChordResolver()
        # 1) 短按十字键上 -> 松开帧才触发地图 (map, tap)，绝不触发导航/表情。
        # ↑ 与长按表情共用，短按必须等松开判定才能避免长按同时开地图。
        f1a = resolver.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS)
        self.assertNotIn("map", f1a.tapped_actions)
        self.assertNotIn("emote", f1a.held_actions)
        f1b = resolver.step(frozenset(), DEFAULT_BINDINGS)
        self.assertIn("map", f1b.tapped_actions)
        self.assertNotIn("nav_up", f1b.held_actions)
        self.assertNotIn("emote", f1b.held_actions)

        # 2) Back 不再作为跳格修饰键：单按 Back 直接触发收工具 (stow_tool)；
        # 按住 Back+十字键上 不再产生任何 nav 跳格，十字键上仍保留原生地图。
        f_back = resolver.step(frozenset({Button.BACK}), DEFAULT_BINDINGS)
        self.assertIn("stow_tool", f_back.tapped_actions)
        f3 = resolver.step(frozenset({Button.BACK, Button.DPAD_UP}), DEFAULT_BINDINGS)
        self.assertFalse(any(a.startswith("nav_") for a in f3.tapped_actions | f3.held_actions))
        f3_release = resolver.step(frozenset(), DEFAULT_BINDINGS)
        self.assertIn("map", f3_release.tapped_actions)

        # 3) 新解析器：十字键上按下不出 map，松开补发 map（短按语义）
        resolver2 = ChordResolver()
        f4 = resolver2.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS)
        self.assertNotIn("map", f4.tapped_actions)
        f5 = resolver2.step(frozenset(), DEFAULT_BINDINGS)
        self.assertIn("map", f5.tapped_actions)

        # 4) RB/R1 + 十字键上 -> 滚轮上；组合期间用过 RB，松开不补发 RB 单键(F3)
        fw = resolver.step(frozenset({Button.R1, Button.DPAD_UP}), DEFAULT_BINDINGS)
        self.assertIn("wheel_up", fw.held_actions)
        f6 = resolver.step(frozenset(), DEFAULT_BINDINGS)
        self.assertNotIn("sprint", f6.tapped_actions)
        self.assertNotIn("star_sea", f6.tapped_actions)

        # 5) LB/L1 单按 -> 冲刺；按住 LB + 十字键上 -> 星湾
        r2 = ChordResolver()
        r2.step(frozenset({Button.L1}), DEFAULT_BINDINGS)
        f7 = r2.step(frozenset({Button.L1, Button.DPAD_UP}), DEFAULT_BINDINGS)
        self.assertIn("starbay", f7.tapped_actions)
        r3 = ChordResolver()
        r3.step(frozenset({Button.L1}), DEFAULT_BINDINGS)
        f8 = r3.step(frozenset(), DEFAULT_BINDINGS)
        self.assertIn("sprint", f8.tapped_actions)

        # 6) Back 单按 -> 快速收起工具（不再作为跳格修饰键，按下帧即触发）
        r4 = ChordResolver()
        f9 = r4.step(frozenset({Button.BACK}), DEFAULT_BINDINGS)
        self.assertIn("stow_tool", f9.tapped_actions)

    def test_binding_store_persists_resolves_conflicts_and_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            store = BindingStore(path=path)
            self.assertEqual(normalize_chord("L1 + DPAD_UP"), "l1+dpad_up")
            # 自由叠加：把 starbay 改成与 wheel_up 相同的组合键 r1+dpad_up，
            # 两个功能共用同一组合键，wheel_up 保留原样（不再被自动清空）。
            store.update({"starbay": "r1+dpad_up"}, {"up": "guidebook"})
            self.assertEqual(store.bindings["starbay"], "r1+dpad_up")
            self.assertEqual(store.bindings["wheel_up"], "r1+dpad_up")
            self.assertEqual(store.touchpad_swipes["up"], "guidebook")

            reloaded = BindingStore(path=path)
            self.assertEqual(reloaded.bindings["starbay"], "r1+dpad_up")
            self.assertEqual(reloaded.bindings["wheel_up"], "r1+dpad_up")
            self.assertEqual(reloaded.touchpad_swipes["up"], "guidebook")

            reloaded.reset()
            self.assertEqual(reloaded.bindings["starbay"], "l1+dpad_up")
            self.assertEqual(reloaded.bindings["wheel_up"], "r1+dpad_up")

    def test_binding_store_tolerates_corrupt_json_encoding_and_bad_nested_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) 非对象根 JSON（数组）不阻断启动
            p_arr = Path(tmp) / "arr.json"
            p_arr.write_text("[1, 2, 3]", encoding="utf-8")
            s_arr = BindingStore(path=p_arr)
            self.assertEqual(s_arr.bindings, DEFAULT_BINDINGS)

            # 2) 非法 UTF-8 编码不阻断启动
            p_bad_utf8 = Path(tmp) / "bad_utf8.json"
            p_bad_utf8.write_bytes(b"\xff\xfe\xfd")
            s_utf8 = BindingStore(path=p_bad_utf8)
            self.assertEqual(s_utf8.bindings, DEFAULT_BINDINGS)

            # 3) 嵌套值类型错误会被忽略而不崩溃
            p_nested = Path(tmp) / "nested.json"
            p_nested.write_text(
                json.dumps({
                    "bindings": {"map": 123, "bag": ["west"], "camera": "dpad_up"},
                    "touchpad_swipes": {"up": 999, "down": "map"},
                }),
                encoding="utf-8",
            )
            s_nested = BindingStore(path=p_nested)
            self.assertEqual(s_nested.bindings["map"], DEFAULT_BINDINGS["map"])
            self.assertEqual(s_nested.bindings["bag"], DEFAULT_BINDINGS["bag"])
            self.assertEqual(s_nested.bindings["camera"], "dpad_up")
            self.assertEqual(s_nested.touchpad_swipes["up"], "map")
            self.assertEqual(s_nested.touchpad_swipes["down"], "map")

    def test_binding_store_save_failure_preserves_old_mapping_on_update_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            store = BindingStore(path=path)
            store.update({"starbay": "r1+dpad_left"})
            before_bindings = dict(store.bindings)
            before_swipes = dict(store.touchpad_swipes)

            with mock.patch("gamepad.bindings.os.replace", side_effect=PermissionError("disk locked")):
                with self.assertRaises(BindingSaveError):
                    store.update({"starbay": "r1+dpad_right"}, {"up": "guidebook"})
            self.assertEqual(store.bindings, before_bindings)
            self.assertEqual(store.touchpad_swipes, before_swipes)
            # 确认临时文件已被清理
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

            with mock.patch("gamepad.bindings.os.replace", side_effect=PermissionError("disk locked")):
                with self.assertRaises(BindingSaveError):
                    store.reset()
            self.assertEqual(store.bindings, before_bindings)
            self.assertEqual(store.touchpad_swipes, before_swipes)

    def test_hold_action_can_share_modifier_key_and_is_not_silently_cleared(self):
        """一键多态：hold 单键可与组合键共用修饰键，保存/加载都保留，运行时隔离。

        用户反馈的根因：把「工具环」(hold) 绑回 LB(l1) 时，旧 validate 拒绝保存、
        旧 sanitize 在加载时静默清空成未绑定。ChordResolver 早已用 _modifier_used
        支持该配置（RB 一键三态同理），因此旧规则与运行时能力矛盾。
        """
        from gamepad.bindings import validate_bindings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            store = BindingStore(path=path)
            # 工具环(hold) 绑到 l1，而 l1 已是 starbay 等组合键的修饰键：应可保存
            store.update({"tool_wheel": "l1"})
            self.assertEqual(store.bindings["tool_wheel"], "l1")
            self.assertEqual(store.bindings["starbay"], "l1+dpad_up")
            # 重启加载后不静默清空，仍是用户设定的 LB
            loaded = BindingStore(path=path)
            self.assertEqual(loaded.bindings["tool_wheel"], "l1")

            # 自由叠加：同一组合键被两个动作占用也合法（同帧一起触发，用户自定）
            overlap = dict(DEFAULT_BINDINGS)
            overlap["lomi_trace"] = "l1+dpad_up"  # 与 starbay 共用同一组合
            self.assertIsNone(validate_bindings(overlap))

        # 直接给 ChordResolver 传该配置：单按 LB 触发工具环 hold，
        # LB+十字键上时只触发组合键，工具环让位；松开不补发任何点按。
        resolver = ChordResolver()
        raw_bindings = dict(DEFAULT_BINDINGS)
        raw_bindings["tool_wheel"] = "l1"
        f_down = resolver.step(frozenset({Button.L1}), raw_bindings)
        self.assertIn("tool_wheel", f_down.held_actions)
        f_chord = resolver.step(frozenset({Button.L1, Button.DPAD_UP}), raw_bindings)
        self.assertIn("starbay", f_chord.tapped_actions | f_chord.held_actions)
        self.assertNotIn("tool_wheel", f_chord.held_actions)

    def test_rerecording_one_shared_key_never_clears_the_others(self):
        """用户反馈：A 键默认叠加「交互/跳跃/确认」，重录其中一个后其余变未绑定且无法录回。

        自由叠加（搭积木）要求：重录任一功能只改它自己，共用同键的其他功能
        保持原绑定；反复重录、重启加载都不串扰。
        """
        from gamepad.bindings import validate_bindings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            store = BindingStore(path=path)
            # 默认三功能叠加在 south(A)：interact / confirm_click / vault
            self.assertEqual(store.bindings["interact"], "south")
            self.assertEqual(store.bindings["confirm_click"], "south")
            self.assertEqual(store.bindings["vault"], "south")

            # 重录交互到 west：只应改动 interact，另外两个仍在 south
            store.update({"interact": "west"})
            self.assertEqual(store.bindings["interact"], "west")
            self.assertEqual(store.bindings["confirm_click"], "south")
            self.assertEqual(store.bindings["vault"], "south")
            # 原本绑 west 的背包也不该被清空（自由叠加）
            self.assertEqual(store.bindings["bag"], DEFAULT_BINDINGS["bag"])

            # 再把确认点击改回 A：另外两个仍不受影响，背包保持
            store.update({"confirm_click": "south"})
            self.assertEqual(store.bindings["confirm_click"], "south")
            self.assertEqual(store.bindings["vault"], "south")
            self.assertEqual(store.bindings["bag"], DEFAULT_BINDINGS["bag"])
            self.assertIsNone(validate_bindings(store.bindings))

            # 重启加载后原样保留
            loaded = BindingStore(path=path)
            self.assertEqual(loaded.bindings["interact"], "west")
            self.assertEqual(loaded.bindings["confirm_click"], "south")
            self.assertEqual(loaded.bindings["vault"], "south")
            self.assertEqual(loaded.bindings["bag"], DEFAULT_BINDINGS["bag"])

        # 两个功能绑到同一组合键：同帧一起触发（叠加），且互不抑制
        resolver = ChordResolver()
        raw = dict(DEFAULT_BINDINGS)
        raw["lomi_trace"] = "l1+dpad_up"  # 与 starbay 共用 l1+dpad_up
        f = resolver.step(frozenset({Button.L1, Button.DPAD_UP}), raw)
        self.assertIn("starbay", f.tapped_actions)
        self.assertIn("lomi_trace", f.tapped_actions)



class TouchpadTests(unittest.TestCase):
    def test_four_way_ghost_of_tsushima_swipes(self):
        tp = TouchpadProcessor()
        self.assertEqual(tp.mode, "gesture")
        # 上滑 (y: 0.7 -> 0.4) -> 触发一次 up，持续上滑不重复连发
        tp.step(Reading(connected=True, touch_active=True, touch_x=0.5, touch_y=0.7, touch_id=1), now=1.0)
        ev = tp.step(Reading(connected=True, touch_active=True, touch_x=0.5, touch_y=0.4, touch_id=1), now=1.05)
        self.assertEqual(ev.swipe, "up")
        ev2 = tp.step(Reading(connected=True, touch_active=True, touch_x=0.5, touch_y=0.2, touch_id=1), now=1.10)
        self.assertEqual(ev2.swipe, "")
        tp.step(Reading(connected=True, touch_active=False), now=1.15)

        # 左滑 (x: 0.7 -> 0.35) -> 触发 left
        tp.step(Reading(connected=True, touch_active=True, touch_x=0.7, touch_y=0.5, touch_id=2), now=1.2)
        ev3 = tp.step(Reading(connected=True, touch_active=True, touch_x=0.35, touch_y=0.5, touch_id=2), now=1.25)
        self.assertEqual(ev3.swipe, "left")

    def test_click_toggles_mouse_mode_and_split_left_right_taps(self):
        tp = TouchpadProcessor()
        # 物理按下触控板 -> 切入鼠标模式
        ev = tp.step(Reading(connected=True, pressed=frozenset({Button.TOUCHPAD})), now=2.0)
        self.assertEqual(ev.mode, "mouse")
        self.assertTrue(ev.mode_changed)
        tp.step(Reading(connected=True), now=2.05)

        # 单指滑动 -> 输出鼠标位移，抬手时不误判成轻点
        tp.step(Reading(connected=True, touch_active=True, touch_x=0.3, touch_y=0.5, touch_id=10), now=2.1)
        move_ev = tp.step(Reading(connected=True, touch_active=True, touch_x=0.45, touch_y=0.55, touch_id=10), now=2.15)
        self.assertGreater(move_ev.mouse_dx, 50.0)
        self.assertGreater(move_ev.mouse_dy, 10.0)
        lift_after_drag = tp.step(Reading(connected=True, touch_active=False), now=2.2)
        self.assertFalse(lift_after_drag.mouse_left_tap)
        self.assertFalse(lift_after_drag.mouse_right_tap)

        # 轻点左半触控板 (x=0.25) -> 鼠标左键点击
        tp.step(Reading(connected=True, touch_active=True, touch_x=0.25, touch_y=0.5, touch_id=11), now=2.5)
        tap_l = tp.step(Reading(connected=True, touch_active=False), now=2.58)
        self.assertTrue(tap_l.mouse_left_tap)
        self.assertFalse(tap_l.mouse_right_tap)

        # 轻点右半触控板 (x=0.78) -> 鼠标右键点击
        tp.step(Reading(connected=True, touch_active=True, touch_x=0.78, touch_y=0.5, touch_id=12), now=2.7)
        tap_r = tp.step(Reading(connected=True, touch_active=False), now=2.78)
        self.assertTrue(tap_r.mouse_right_tap)
        self.assertFalse(tap_r.mouse_left_tap)

        # 再次物理按下触控板 -> 切回快捷手势模式
        back = tp.step(Reading(connected=True, pressed=frozenset({Button.TOUCHPAD})), now=3.0)
        self.assertEqual(back.mode, "gesture")
        self.assertTrue(back.mode_changed)


class EngineTests(unittest.TestCase):
    def test_deadzone_stretches_to_edge(self):
        self.assertEqual(apply_deadzone(0.1, 0.18), 0.0)
        self.assertAlmostEqual(apply_deadzone(1.0, 0.18), 1.0)
        self.assertLess(apply_deadzone(0.5, 0.18), 0.5)
        self.assertAlmostEqual(apply_deadzone(-1.0, 0.18), -1.0)

    def test_edges_are_reported_once(self):
        engine = Engine()
        first = engine.step(Reading(connected=True, pressed=frozenset({Button.SOUTH})))
        self.assertEqual(first.just_pressed, frozenset({Button.SOUTH}))
        second = engine.step(Reading(connected=True, pressed=frozenset({Button.SOUTH})))
        self.assertEqual(second.just_pressed, frozenset())
        third = engine.step(Reading(connected=True))
        self.assertEqual(third.just_released, frozenset({Button.SOUTH}))

    def test_trigger_becomes_button_and_stick_sprint(self):
        command = Engine().step(Reading(connected=True, left_trigger=0.8, left_y=0.95))
        self.assertIn(Button.L2, command.pressed)
        self.assertTrue(command.sprint)

    def test_trigger_hysteresis_filters_linear_trigger_jitter(self):
        """飞智沙漠狐等线性扳机在阈值附近抖动时，L2 不应反复按下/松开。

        单一阈值下 0.35 附近抖动会产生多次 just_pressed/just_released，
        导致 hold 型「工具环」(Tab) 快速开关循环。迟滞窗口应吸收这种抖动。
        """
        engine = Engine(EngineConfig(trigger_threshold=0.35, trigger_release=0.20, trigger_min_hold=0.08))
        seq = [0.30, 0.34, 0.36, 0.35, 0.34, 0.35, 0.36, 0.34, 0.35, 0.36]
        edges = []
        for value in seq:
            cmd = engine.step(Reading(connected=True, left_trigger=value), dt=1 / 90)
            edges.append((value, Button.L2 in cmd.pressed,
                          Button.L2 in cmd.just_pressed, Button.L2 in cmd.just_released))
        # 0.36 越过按下阈值后，0.34~0.36 的抖动都应维持按下，只产生一次 just_pressed
        pressed_count = sum(1 for _, down, _, _ in edges if down)
        press_edges = sum(1 for _, _, p, _ in edges if p)
        release_edges = sum(1 for _, _, _, r in edges if r)
        self.assertGreater(pressed_count, 0)
        self.assertEqual(press_edges, 1, edges)
        self.assertEqual(release_edges, 0, edges)

    def test_trigger_releases_below_release_threshold_after_min_hold(self):
        engine = Engine(EngineConfig(trigger_threshold=0.35, trigger_release=0.20, trigger_min_hold=0.08))
        engine.step(Reading(connected=True, right_trigger=0.9), dt=1 / 90)
        # 跌到迟滞窗口内：仍保持按下
        cmd = engine.step(Reading(connected=True, right_trigger=0.30), dt=1 / 90)
        self.assertIn(Button.R2, cmd.pressed)
        # 跌破松开阈值但还在最小保持期内：仍保持
        cmd = engine.step(Reading(connected=True, right_trigger=0.10), dt=1 / 90)
        self.assertIn(Button.R2, cmd.pressed)
        # 维持足够时长后松开，捕获松开发生的那一帧
        released_seen = False
        for _ in range(12):
            cmd = engine.step(Reading(connected=True, right_trigger=0.10), dt=1 / 90)
            if Button.R2 in cmd.just_released:
                released_seen = True
                break
        self.assertFalse(Button.R2 in cmd.pressed)
        self.assertTrue(released_seen)

    def test_trigger_release_configuration_keeps_hysteresis_gap(self):
        cfg = EngineConfig()
        cfg.update({"trigger_threshold": 0.15})
        self.assertLess(cfg.trigger_release, cfg.trigger_threshold)
        self.assertGreaterEqual(round(cfg.trigger_threshold - cfg.trigger_release, 2), 0.10)

    def test_disconnect_releases_everything(self):
        engine = Engine()
        engine.step(Reading(connected=True, pressed=frozenset({Button.NORTH})))
        command = engine.step(Reading(connected=False))
        self.assertEqual(command.just_released, frozenset({Button.NORTH}))

    def test_config_sensitivity_invert_and_nintendo_confirm_swap(self):
        cfg = EngineConfig(look_sensitivity=1.5, invert_y=True, nintendo_confirm_east=True)
        engine = Engine(config=cfg)
        cmd = engine.step(
            Reading(connected=True, kind=Kind.SWITCH, pressed=frozenset({Button.EAST}), right_y=1.0)
        )
        self.assertIn(Button.SOUTH, cmd.pressed)
        self.assertNotIn(Button.EAST, cmd.pressed)
        self.assertAlmostEqual(cmd.look_y, -1.5, places=2)

    def test_sink_non_blocking_tap_pulse_releases_after_window(self):
        sink = InputSink()
        sent_events: list[tuple[str, int | str, bool]] = []
        sink._key = lambda vk, down: (sent_events.append(("key", vk, down)), True)[1]
        sink._mouse_button = lambda which, down: (sent_events.append(("mouse", which, down)), True)[1]
        sink._move = lambda dx, dy: None

        sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset({"tool_wheel"}),
            tapped_actions=frozenset({"sprint"}),
            allow_any_window=True, now=10.0,
        )
        # Tab 按住，鼠标右键点按脉冲按下
        self.assertIn(("key", 0x09, True), sent_events)
        self.assertIn(("mouse", "right", True), sent_events)

        # 60ms 后点按脉冲自动释放，按住键松开后也释放
        sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset(),
            tapped_actions=frozenset(),
            allow_any_window=True, now=10.06,
        )
        self.assertIn(("mouse", "right", False), sent_events)
        self.assertIn(("key", 0x09, False), sent_events)


class DeviceTests(unittest.TestCase):
    def test_sony_and_nintendo_pads_are_paired_first(self):
        pads = [
            {"vid": 0x045E, "pid": 0x0B12, "product": "Xbox Controller"},
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense"},
        ]
        pairs = pair_slots([0, 1], pads)
        self.assertEqual(pairs[0]["vid"], 0x045E)
        self.assertEqual(pairs[1]["vid"], 0x054C)

    def test_unmatched_slots_get_best_effort_pairing(self):
        pairs = pair_slots([2], [{"vid": 0x054C, "pid": 0x0CE6, "product": "Wireless Controller"}])
        self.assertEqual(pairs[2]["vid"], 0x054C)

    def test_no_slots_and_no_hid_means_no_devices(self):
        class EmptyBackend:
            def state(self, index):
                return None

        self.assertEqual(discover(EmptyBackend(), hid_pads=[]), [])

    def test_native_hid_dualsense_and_switch_discovered_without_xinput(self):
        class EmptyBackend:
            def state(self, index):
                return None

        pads = [
            {"vid": 0x054C, "pid": 0x0CE6, "product": "Wireless Controller", "path": r"\\?\hid#ds5"},
            {"vid": 0x057E, "pid": 0x2009, "product": "Pro Controller", "path": r"\\?\hid#pro"},
        ]
        devices = discover(EmptyBackend(), hid_pads=pads)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].kind, Kind.PLAYSTATION)
        self.assertTrue(devices[0].native_hid)
        self.assertEqual(devices[1].kind, Kind.SWITCH)
        self.assertTrue(devices[1].native_hid)

    def test_native_hid_diag_fields_are_exposed_to_ui(self):
        class EmptyBackend:
            def state(self, index):
                return None

        pads = [
            {
                "vid": 0x057E, "pid": 0x2009, "product": "Pro Controller",
                "path": r"\\?\hid#pro", "usage_page": 0x01, "usage": 0x05,
            },
        ]
        devices = discover(EmptyBackend(), hid_pads=pads)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].hid_usage, "0x01/0x05")
        data = devices[0].as_dict()
        for key in (
            "hid_read_attempts", "hid_read_timeouts", "hid_unsupported",
            "hid_handshake", "hid_usage",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["hid_usage"], "0x01/0x05")

    def test_two_identical_native_hid_pads_both_discovered_with_stable_ids(self):
        class EmptyBackend:
            def state(self, index):
                return None

        pads = [
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense", "path": r"\\?\hid#vid_054c&pid_0ce6#devA"},
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense", "path": r"\\?\hid#vid_054c&pid_0ce6#devB"},
        ]
        devices = discover(EmptyBackend(), hid_pads=pads)
        self.assertEqual(len(devices), 2)
        self.assertNotEqual(devices[0].device_id, devices[1].device_id)

        # 第一只拔出后，第二只的 device_id 保持不变
        after = discover(EmptyBackend(), hid_pads=[pads[1]])
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0].device_id, devices[1].device_id)

        # 确认相同 serial 的重复接口条目会被去重为 1 只
        dup_serial = [
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense", "serial": "ABC123", "path": r"\\?\hid#a"},
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense", "serial": "abc123", "path": r"\\?\hid#b"},
        ]
        deduped = discover(EmptyBackend(), hid_pads=dup_serial)
        self.assertEqual(len(deduped), 1)

    def test_native_hid_open_failure_does_not_fallback_to_xinput_slot(self):
        class FakeXInput:
            def __init__(self):
                self.read_called = False

            def state(self, index):
                return None

            def battery(self, index):
                return 90

            def read(self, index, *, device=None):
                self.read_called = True
                return Reading(connected=True, name="Wrong XInput", pressed=frozenset({Button.SOUTH}))

        xinput = FakeXInput()
        mgr = GamepadManager(xinput=xinput)
        dev = Device(
            index=0,
            kind=Kind.PLAYSTATION,
            name="DualSense",
            vid=0x054C,
            pid=0x0CE6,
            transport="hid",
            path=r"\\?\hid#unopenable",
            native_hid=True,
        )
        reading = mgr.read(dev)
        self.assertFalse(reading.connected)
        self.assertFalse(dev.connected)
        self.assertFalse(xinput.read_called)


class NativeHidAsyncIoTests(unittest.TestCase):
    def test_win32_abi_signatures_declared(self):
        class DummyFn:
            argtypes = None
            restype = None

        class DummyK32:
            def __init__(self):
                for name in (
                    "CreateFileW", "CreateEventW", "ResetEvent", "ReadFile", "WriteFile",
                    "WaitForSingleObject", "GetOverlappedResult", "CancelIoEx", "CloseHandle",
                ):
                    setattr(self, name, DummyFn())

        class DummyHid:
            def __init__(self):
                self.HidD_GetFeature = DummyFn()

        k32 = _configure_kernel32(DummyK32())
        hid = _configure_hid(DummyHid())
        self.assertEqual(len(k32.CreateFileW.argtypes), 7)
        self.assertEqual(len(k32.ReadFile.argtypes), 5)
        self.assertEqual(len(k32.WriteFile.argtypes), 5)
        self.assertEqual(len(k32.GetOverlappedResult.argtypes), 4)
        self.assertEqual(len(k32.CancelIoEx.argtypes), 2)
        self.assertEqual(len(k32.CloseHandle.argtypes), 1)
        self.assertEqual(len(hid.HidD_GetFeature.argtypes), 3)

    def test_write_raw_checks_overlapped_failure_and_waits_after_cancel(self):
        events: list[str] = []
        last_err = [0]

        class FakeK32:
            def __init__(self, *, wait_result: int, overlapped_result: int):
                self.wait_result = wait_result
                self.overlapped_result = overlapped_result

            def CreateEventW(self, *_args):
                events.append("CreateEventW")
                return 0x200

            def WriteFile(self, *_args):
                events.append("WriteFile")
                last_err[0] = ERROR_IO_PENDING
                return 0

            def WaitForSingleObject(self, *_args):
                events.append("WaitForSingleObject")
                return self.wait_result

            def CancelIoEx(self, *_args):
                events.append("CancelIoEx")
                return 1

            def GetOverlappedResult(self, _h, _ov, _n, b_wait):
                events.append(f"GetOverlappedResult:{bool(b_wait)}")
                return self.overlapped_result

            def CloseHandle(self, h):
                events.append(f"CloseHandle:{h}")
                return 1

        # 1) 异步写入 Wait 成功但 GetOverlappedResult 返回失败 -> 必须返回 False
        k32_fail = FakeK32(wait_result=WAIT_OBJECT_0, overlapped_result=0)
        reader1 = NativeHidReader("fake", 0x054C, 0x0CE6, "DS5", kernel32=k32_fail, get_last_error=lambda: last_err[0])
        self.assertFalse(reader1._write_raw(0x100, b"\x02\x03"))
        self.assertIn("GetOverlappedResult:False", events)

        # 2) 异步写入超时 -> CancelIoEx 后必须阻塞等待 GetOverlappedResult(True) 再 CloseHandle(event)
        events.clear()
        k32_timeout = FakeK32(wait_result=WAIT_TIMEOUT, overlapped_result=0)
        reader2 = NativeHidReader("fake", 0x054C, 0x0CE6, "DS5", kernel32=k32_timeout, get_last_error=lambda: last_err[0])
        self.assertFalse(reader2._write_raw(0x100, b"\x02\x03"))
        self.assertLess(events.index("CancelIoEx"), events.index("GetOverlappedResult:True"))
        self.assertLess(events.index("GetOverlappedResult:True"), events.index("CloseHandle:512"))

    def test_read_loop_waits_for_cancel_completion_and_close_waits_for_active_io(self):
        trace: list[str] = []
        last_err = [0]
        read_entered = threading.Event()
        release_cancel_wait = threading.Event()
        read_calls = [0]

        class FakeK32:
            def CreateFileW(self, *_args):
                return 0x100

            def CreateEventW(self, *_args):
                return 0x200

            def ResetEvent(self, *_args):
                return 1

            def ReadFile(self, *_args):
                read_calls[0] += 1
                trace.append(f"ReadFile:{read_calls[0]}")
                last_err[0] = ERROR_IO_PENDING
                return 0

            def WaitForSingleObject(self, *_args):
                trace.append(f"Wait:{read_calls[0]}")
                if read_calls[0] == 1:
                    return WAIT_TIMEOUT
                read_entered.set()
                release_cancel_wait.wait(timeout=2.0)
                return WAIT_TIMEOUT

            def CancelIoEx(self, _h, ov_ptr):
                trace.append("CancelIoEx:all" if ov_ptr is None else f"CancelIoEx:{read_calls[0]}")
                if ov_ptr is None:
                    release_cancel_wait.set()
                return 1

            def GetOverlappedResult(self, _h, _ov, _n, b_wait):
                trace.append(f"GetOverlappedResult:{read_calls[0]}:{bool(b_wait)}")
                last_err[0] = ERROR_OPERATION_ABORTED
                return 0

            def CloseHandle(self, h):
                trace.append(f"CloseHandle:{h}")
                return 1

        class FakeHid:
            def HidD_GetFeature(self, *_args):
                return 1

        reader = NativeHidReader(
            r"\\?\hid#mock", 0x054C, 0x0CE6, "DS5",
            kernel32=FakeK32(), hid=FakeHid(), get_last_error=lambda: last_err[0],
        )
        self.assertTrue(reader.start())
        self.assertTrue(read_entered.wait(timeout=2.0))
        reader.close()

        # 第一次读超时必须先 CancelIoEx -> GetOverlappedResult(True) 才发起第二次 ReadFile
        self.assertLess(trace.index("CancelIoEx:1"), trace.index("GetOverlappedResult:1:True"))
        self.assertLess(trace.index("GetOverlappedResult:1:True"), trace.index("ReadFile:2"))
        # 关闭句柄 (0x100=256) 必须在第二次读的 GetOverlappedResult(True) 完成后发生
        self.assertLess(trace.index("GetOverlappedResult:2:True"), trace.index("CloseHandle:256"))


class DaemonAndApiTests(unittest.TestCase):
    def test_suppress_confirm_click_while_tool_held(self):
        """手持工具时剔除 A 键的确认点击，修复拿工具无法跳跃。"""
        held = {"use_tool", "interact", "vault"}
        tapped = {"confirm_click"}
        # 开启抑制：确认点击被剔除
        self.assertEqual(filter_taps_while_tool_held(held, set(tapped), True), set())
        # 关闭抑制：原样保留（恢复手持工具时按 A 抛竿的旧行为）
        self.assertEqual(filter_taps_while_tool_held(held, set(tapped), False), {"confirm_click"})
        # 没拿工具：即使开启也不动
        self.assertEqual(
            filter_taps_while_tool_held({"vault"}, set(tapped), True), {"confirm_click"}
        )
        # 只剔除 confirm_click，其它 tap 保留
        mixed = {"confirm_click", "bag", "map"}
        self.assertEqual(
            filter_taps_while_tool_held(held, mixed, True), {"bag", "map"}
        )

    def test_suppress_click_config_default_and_update(self):
        cfg = EngineConfig()
        self.assertTrue(cfg.suppress_click_while_tool)
        self.assertIn("suppress_click_while_tool", cfg.as_dict())
        cfg.update({"suppress_click_while_tool": False})
        self.assertFalse(cfg.suppress_click_while_tool)
        cfg.update({"suppress_click_while_tool": True})
        self.assertTrue(cfg.suppress_click_while_tool)

    def test_ui_server_supports_custom_bindings_capture_and_touchpad_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(path=Path(tmp) / "bindings.json")
            config_store = ConfigStore(path=Path(tmp) / "config.json")
            hub = Hub()
            daemon = Daemon(hub=hub, fps=60, store=store, config_store=config_store)
            server = serve(hub, port=0)
            port = server.server_address[1]
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as resp:
                    body = resp.read().decode("utf-8")
                self.assertIn("window.__BOOT__=", body)
                self.assertNotIn("<!--BOOT-->", body)

                def _post(endpoint: str, data: dict) -> dict:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{endpoint}",
                        data=json.dumps(data).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                self.assertFalse(_post("/api/toggle", {"enabled": False})["enabled"])
                self.assertFalse(daemon.enabled)
                cfg_res = _post("/api/config", {"touchpad_sensitivity": 1.4, "auto_alt_mouse_mode": True})
                self.assertEqual(cfg_res["config"]["touchpad_sensitivity"], 1.4)
                self.assertTrue(daemon.engine.config.auto_alt_mouse_mode)

                bind_res = _post("/api/bindings", {"bindings": {"starbay": "r1+dpad_left"}, "touchpad_swipes": {"up": "starbay"}})
                self.assertEqual(bind_res["bindings"]["starbay"], "r1+dpad_left")
                self.assertEqual(bind_res["touchpad_swipes"]["up"], "starbay")

                self.assertEqual(_post("/api/touchpad/mode", {"mode": "mouse"})["mode"], "mouse")
                self.assertTrue(_post("/api/capture", {"active": True})["capture_active"])
                self.assertFalse(_post("/api/capture", {"active": False})["capture_active"])

                rst = _post("/api/bindings/reset", {})
                self.assertEqual(rst["bindings"]["starbay"], "l1+dpad_up")
                self.assertIn("devices", _post("/api/rescan", {}))
                self.assertIn("ok", _post("/api/rumble", {"strength": 0.3}))
                self.assertFalse(hub.stop_event.is_set())
                self.assertTrue(_post("/api/shutdown", {})["ok"])
                self.assertTrue(hub.stop_event.wait(timeout=2.0))
            finally:
                server.shutdown()
                server.server_close()

    def test_ui_server_enforces_host_origin_content_type_size_and_safe_boot_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(path=Path(tmp) / "bindings.json")
            hub = Hub()
            daemon = Daemon(hub=hub, fps=60, store=store)
            hub.publish(game_title='</script><script>alert(1)</script>\u2028')
            server = serve(hub, port=0)
            port = server.server_address[1]
            try:
                def _raw_req(method: str, path: str, *, headers: dict | None = None, body: bytes = b"") -> tuple[int, str]:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    try:
                        conn.putrequest(method, path, skip_host=True)
                        hdrs = dict(headers or {})
                        if "Host" not in hdrs:
                            hdrs["Host"] = f"127.0.0.1:{port}"
                        for k, v in hdrs.items():
                            conn.putheader(k, v)
                        if body or method == "POST":
                            if "Content-Length" not in hdrs:
                                conn.putheader("Content-Length", str(len(body)))
                        conn.endheaders()
                        if body:
                            conn.send(body)
                        resp = conn.getresponse()
                        return resp.status, resp.read().decode("utf-8", errors="replace")
                    finally:
                        conn.close()

                # 1) 非预期 Host 拒绝 (GET & POST)
                st, _ = _raw_req("GET", "/api/state", headers={"Host": "evil.example:8765"})
                self.assertEqual(st, 403)
                st, _ = _raw_req(
                    "POST", "/api/toggle",
                    headers={"Host": "evil.example", "Content-Type": "application/json"},
                    body=b'{"enabled":false}',
                )
                self.assertEqual(st, 403)
                self.assertTrue(daemon.enabled)

                # 2) 跨来源 Origin / Referer / Sec-Fetch-Site 拒绝
                for bad_hdrs in (
                    {"Origin": "http://evil.example", "Content-Type": "application/json"},
                    {"Origin": "null", "Content-Type": "application/json"},
                    {"Referer": "https://evil.example/csrf", "Content-Type": "application/json"},
                    {"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
                ):
                    st, _ = _raw_req("POST", "/api/toggle", headers=bad_hdrs, body=b'{"enabled":false}')
                    self.assertEqual(st, 403)
                self.assertTrue(daemon.enabled)

                # 3) 合法同源 Origin + Sec-Fetch-Site 放行
                st, body = _raw_req(
                    "POST", "/api/toggle",
                    headers={
                        "Origin": f"http://127.0.0.1:{port}",
                        "Sec-Fetch-Site": "same-origin",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    body=b'{"enabled":false}',
                )
                self.assertEqual(st, 200)
                self.assertFalse(json.loads(body)["enabled"])

                # 4) 非 JSON Content-Type 拒绝 (415)
                st, _ = _raw_req("POST", "/api/toggle", headers={"Content-Type": "text/plain"}, body=b'{"enabled":true}')
                self.assertEqual(st, 415)

                # 5) 超大请求体拒绝 (413) & 非对象/非法 JSON 拒绝 (400)
                st, _ = _raw_req(
                    "POST", "/api/config",
                    headers={"Content-Type": "application/json"},
                    body=b"{" + b" " * (MAX_REQUEST_BYTES + 16) + b"}",
                )
                self.assertEqual(st, 413)
                st, _ = _raw_req("POST", "/api/config", headers={"Content-Type": "application/json"}, body=b"[1,2]")
                self.assertEqual(st, 400)
                st, _ = _raw_req("POST", "/api/config", headers={"Content-Type": "application/json"}, body=b"{bad")
                self.assertEqual(st, 400)

                # 6) 首页初始状态安全序列化，不能闭合 <script> 标签
                st, html = _raw_req("GET", "/")
                self.assertEqual(st, 200)
                self.assertNotIn("</script><script>alert(1)</script>", html)
                self.assertIn(r"\u003c/script\u003e\u003cscript\u003ealert(1)\u003c/script\u003e", html)
                self.assertIn(r"\u2028", safe_json_for_script("\u2028"))

                # 7) 非法改键（非字符串绑定值）通过 HTTP API 返回 400 和可见错误原因。
                # 注意：hold 单键兼作组合修饰键（如 south+dpad_up）现已合法，
                # 因为 ChordResolver 用 _modifier_used 隔离，属于用户要的 LB 一键多态。
                st, err_body = _raw_req(
                    "POST", "/api/bindings",
                    headers={"Content-Type": "application/json"},
                    body=json.dumps({"bindings": {"starbay": 123}}).encode("utf-8"),
                )
                self.assertEqual(st, 400)
                err_data = json.loads(err_body)
                self.assertFalse(err_data["ok"])
                self.assertIn("starbay", err_data["error"])
            finally:
                server.shutdown()
                server.server_close()

    def test_rejected_post_drains_body_without_reset(self):
        """回归：提前拒绝必须排空请求体，否则 Windows RST 会让客户端读不到响应。

        曾偶发 ConnectionAbortedError(WinError 10053)，命中 403/413/415/400
        等所有「未读 body 就回包」的路径。这里连续压测这些路径，确保稳定。
        """
        hub = Hub()
        server = serve(hub, port=0)
        port = server.server_address[1]
        cases = (
            ({"Host": "evil.example", "Content-Type": "application/json"}, b'{"enabled":true}', 403),
            ({"Content-Type": "text/plain"}, b'{"enabled":true}', 415),
            ({"Content-Type": "application/json"}, b"[1,2]", 400),
            ({"Content-Type": "application/json"}, b"{" + b" " * (MAX_REQUEST_BYTES + 16) + b"}", 413),
        )
        try:
            for _ in range(16):
                for headers, body, expected in cases:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    try:
                        conn.putrequest("POST", "/api/toggle", skip_host=True)
                        hdrs = dict(headers)
                        hdrs.setdefault("Host", f"127.0.0.1:{port}")
                        for key, value in hdrs.items():
                            conn.putheader(key, value)
                        conn.putheader("Content-Length", str(len(body)))
                        conn.endheaders()
                        if body:
                            conn.send(body)
                        resp = conn.getresponse()
                        self.assertEqual(resp.status, expected)
                        resp.read()
                    finally:
                        conn.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_daemon_serializes_step_with_pause_capture_switch_and_stop_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(path=Path(tmp) / "bindings.json")
            hub = Hub()
            daemon = Daemon(hub=hub, fps=60, store=store)
            daemon.engine.config.target_any_window = True

            sent: list[tuple[str, object]] = []
            daemon.sink._key = lambda vk, down: (sent.append(("key", (vk, down))), True)[1]
            daemon.sink._mouse_button = lambda which, down: (sent.append(("mouse", (which, down))), True)[1]
            daemon.sink._move = lambda dx, dy: None

            dev1 = Device(index=0, kind=Kind.PLAYSTATION, name="DS5-A", vid=0x054C, pid=0x0CE6, path=r"\\?\hid#a", native_hid=True)
            dev2 = Device(index=1, kind=Kind.PLAYSTATION, name="DS5-B", vid=0x054C, pid=0x0CE6, path=r"\\?\hid#b", native_hid=True)
            daemon.devices = [dev1, dev2]
            daemon._selected_device_id = dev1.device_id

            in_read = threading.Event()
            allow_read_finish = threading.Event()

            def _blocking_read(_dev):
                in_read.set()
                allow_read_finish.wait(timeout=2.0)
                return Reading(connected=True, kind=Kind.PLAYSTATION, pressed=frozenset({Button.SOUTH}))

            daemon.manager.read = _blocking_read

            # 1) 帧中阻塞时并发调用暂停：暂停必须等当前帧结束并释放输出，返回后不再发键
            step_thread = threading.Thread(target=daemon.step, args=(1 / 60,))
            step_thread.start()
            self.assertTrue(in_read.wait(timeout=2.0))

            pause_done = threading.Event()

            def _pause():
                daemon.set_enabled(False)
                pause_done.set()

            pause_thread = threading.Thread(target=_pause)
            pause_thread.start()
            time.sleep(0.03)
            self.assertFalse(pause_done.is_set())
            allow_read_finish.set()
            step_thread.join(timeout=2.0)
            pause_thread.join(timeout=2.0)
            self.assertTrue(pause_done.is_set())
            self.assertFalse(daemon.sink.active)
            # 暂停完成后，最后一笔关于 F 键 (0x46) 的输出必为释放 (False)
            f_events = [down for kind, (vk, down) in sent if kind == "key" and vk == 0x46]
            self.assertTrue(f_events)
            self.assertFalse(f_events[-1])

            # 2) 重新启用 -> 按住 -> 进入录制立即释放
            daemon.set_enabled(True)
            daemon.manager.read = lambda _d: Reading(connected=True, kind=Kind.PLAYSTATION, pressed=frozenset({Button.SOUTH}))
            daemon.step(1 / 60)
            self.assertTrue(daemon.sink.active)
            daemon.set_capture(True)
            self.assertFalse(daemon.sink.active)
            daemon.set_capture(False)

            # 3) 切换设备清理旧状态；重扫时若第一台断开仍保持选中第二台
            daemon.step(1 / 60)
            self.assertTrue(daemon.sink.active)
            self.assertTrue(daemon.select_device(dev2.device_id))
            self.assertFalse(daemon.sink.active)
            daemon.manager.scan = lambda: [dev2]
            daemon.force_rescan()
            self.assertEqual(daemon._device().device_id, dev2.device_id)

            # 4) 停止 run() 时释放状态并关闭 manager
            closed = [False]
            daemon.manager.close = lambda: closed.__setitem__(0, True)
            daemon.step(1 / 60)
            self.assertTrue(daemon.sink.active)
            stop_ev = threading.Event()
            stop_ev.set()
            # P0-1：单测不真的调用系统 timeBeginPeriod，只验证停止时的状态清理。
            with mock.patch("gamepad.daemon._high_res_timer", contextlib.nullcontext):
                daemon.run(stop=stop_ev)
            self.assertFalse(daemon.sink.active)
            self.assertTrue(closed[0])


class MenuNavigationTests(unittest.TestCase):
    """菜单光标导航（十字键方向键）+ A键确认点击 + 滚轮 的回归测试。"""

    def _frame(self, sink, held=(), tapped=(), now=1.0):
        return sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset(held), tapped_actions=frozenset(tapped),
            allow_any_window=True, now=now,
        )

    def test_a_merges_confirm_click_and_interact(self):
        """按用户决定：A 键一次按下同时发 F + Space(hold) 与鼠标左键点击(tap)。"""
        f = ChordResolver().step(frozenset({Button.SOUTH}), DEFAULT_BINDINGS)
        self.assertIn("interact", f.held_actions)
        self.assertIn("vault", f.held_actions)
        self.assertIn("confirm_click", f.tapped_actions)
        self.assertEqual(DEFAULT_BINDINGS["interact"], "south")
        self.assertEqual(DEFAULT_BINDINGS["vault"], "south")
        self.assertEqual(DEFAULT_BINDINGS["confirm_click"], "south")  # 绑回 A
        # 使用手持工具仍是 RT（hold 鼠标左键），与 A 的 tap 左键各自独立触发
        self.assertEqual(DEFAULT_BINDINGS["use_tool"], "r2")
        r2 = ChordResolver().step(frozenset({Button.R2}), DEFAULT_BINDINGS)
        self.assertIn("use_tool", r2.held_actions)

    def test_a_key_emits_mouse_left_tap(self):
        """端到端：绑回 A 后按 A 会产生一次鼠标左键点击（与 RT 抛竿重合，用户已知悉）。"""
        f = ChordResolver().step(frozenset({Button.SOUTH}), DEFAULT_BINDINGS)
        sink = InputSink()
        mouse: list[tuple] = []
        sink._mouse_button = lambda which, down: (mouse.append((which, down)), True)[1]
        self._frame(sink, held=f.held_actions, tapped=f.tapped_actions, now=1.0)
        self._frame(sink, now=1.01)
        self._frame(sink, now=1.2)
        self.assertIn(("left", True), mouse)
        self.assertIn(("left", False), mouse)

    def test_confirm_click_emits_mouse_left_pulse(self):
        sink = InputSink()
        mouse = []
        sink._mouse_button = lambda which, down: (mouse.append((which, down)), True)[1]
        self._frame(sink, tapped=("confirm_click",), now=1.0)
        # 点按在下一帧同步为按下，48ms 后释放
        self._frame(sink, now=1.01)
        self.assertIn(("left", True), mouse)
        self._frame(sink, now=1.2)
        self.assertIn(("left", False), mouse)

    def test_sprint_toggle_emits_independent_clicks_even_when_rapid(self):
        """切换式冲刺（点一下开、再点一下关）：每次点按都必须是完整独立的一对 down/up。

        旧实现用 max(pulse_until, ts+HOLD) 合并脉冲，两次间隔 <48ms 的点按会被
        并成一次长按，游戏只看到「开」丢掉「关」，卡在持续冲刺、方向锁定。
        新实现用待发 click 队列逐帧发独立 down→up，点击次数与真实点按一致。
        """
        for gap, label in ((0.30, "正常间隔"), (0.02, "20ms 快速连点")):
            with self.subTest(gap=gap, label=label):
                sink = InputSink()
                mouse: list[tuple[str, bool]] = []
                sink._mouse_button = lambda which, down: (mouse.append((which, down)), True)[1]

                base = 1.0
                for g in (0.0, gap):
                    self._frame(sink, tapped=("sprint",), now=base + g)
                # 排空队列：让脉冲自然松开、下一次 down/up 发出
                for i in range(1, 9):
                    self._frame(sink, now=base + gap + i * 0.02)

                rights = [down for which, down in mouse if which == "right"]
                self.assertEqual(rights.count(True), 2, f"{label}: 应有 2 次按下")
                self.assertEqual(rights.count(False), 2, f"{label}: 应有 2 次松开，取消点击不能丢")
                # 严格交替 down/up，不能出现连续两次 down（被当成一次长按）
                self.assertEqual(rights, [True, False, True, False])

    def test_original_dpad_actions_and_lb_sprint_rb_wheel(self):
        # 十字键：↑短按地图 / ↑长按表情、↓餐食(hold)、←精准种植、→相机
        self.assertEqual(DEFAULT_BINDINGS["map"], "dpad_up")
        self.assertEqual(DEFAULT_BINDINGS["emote"], "dpad_up")
        self.assertEqual(ACTIONS_BY_ID["emote"].mode, "long")
        self.assertEqual(DEFAULT_BINDINGS["meal"], "dpad_down")
        self.assertEqual(ACTIONS_BY_ID["meal"].mode, "hold")
        self.assertEqual(DEFAULT_BINDINGS["precision_plant"], "dpad_left")
        self.assertEqual(DEFAULT_BINDINGS["camera"], "dpad_right")
        # v4：短按 B=Esc(关闭当前界面/返回/手机)、长按 B=场景按钮；phone 留作独立可绑定 Esc；Menu 让给 F2
        self.assertEqual(DEFAULT_BINDINGS["close_ui"], "east")
        self.assertEqual(DEFAULT_BINDINGS["context_exit"], "east")
        self.assertEqual(DEFAULT_BINDINGS["phone"], "")
        self.assertEqual(DEFAULT_BINDINGS["activity_center"], "start")
        # LB 冲刺
        self.assertEqual(DEFAULT_BINDINGS["sprint"], "l1")
        self.assertEqual(DEFAULT_BINDINGS["stow_tool"], "back")
        # RB+十字键 = 滚轮：↑向上（拉近），↓向下（拉远）
        self.assertEqual(DEFAULT_BINDINGS["wheel_up"], "r1+dpad_up")
        self.assertEqual(DEFAULT_BINDINGS["wheel_down"], "r1+dpad_down")
        # 跳跃/翻越归到 A 键；工具使用仍是 RT
        self.assertEqual(DEFAULT_BINDINGS["vault"], "south")
        self.assertEqual(DEFAULT_BINDINGS["use_tool"], "r2")
        # 选格/跳格功能已移除：不存在 nav_* 动作
        self.assertFalse(any(k.startswith("nav_") for k in DEFAULT_BINDINGS))

    def test_ui_has_confirm_and_dpad_actions(self):
        html = workbench_source()
        for token in ("confirm_click", "stow_tool", "十字键原生功能"):
            self.assertIn(token, html)
        for token in ("nav_up", "cfgGridStep", "gridMoveCount"):
            self.assertNotIn(token, html)


class AssetTests(unittest.TestCase):
    def test_workbench_state_contract_across_platforms(self):
        state = Hub().snapshot()
        android = (ROOT / "android/src/com/petitpad/gamepad/PadState.java").read_text(encoding="utf-8")
        android_state = android.split("String buildStateJson()", 1)[1]
        android_action = android.split("JSONObject toJson()", 1)[1].split("class DeviceInfo", 1)[0]
        state_fields = {
            "enabled", "device", "devices", "config", "actions", "bindings",
            "touchpad_swipes", "touchpad", "reading", "active_actions", "active_modifiers",
        }
        action_fields = {"id", "name", "group", "mode", "key_label", "default_chord"}
        self.assertLessEqual(state_fields, state.keys())
        self.assertLessEqual(state_fields, set(re.findall(r'root\.put\("([^"]+)"', android_state)))
        self.assertLessEqual(action_fields, set(re.findall(r'o\.put\("([^"]+)"', android_action)))
        self.assertTrue(all(action_fields <= action.keys() for action in state["actions"]))

        android_ids = set(re.findall(r'new ActionSpec\("([^"]+)"', android))
        windows_ids = {action["id"] for action in state["actions"]}
        self.assertLessEqual({"use_tool", "vault", "interact", "close_ui"}, android_ids)
        self.assertLessEqual(android_ids, windows_ids)

    def test_workbench_loads_local_scripts_and_styles(self):
        server = serve(Hub(), port=0)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with urllib.request.urlopen(base, timeout=3) as response:
                html = response.read().decode("utf-8")
            self.assertLess(html.index('src="workbench-api.js"'), html.index('src="workbench.js"'))
            for name, attr, mime in (
                ("workbench.css", "href", "text/css"),
                ("workbench-api.js", "src", "text/javascript"),
                ("workbench.js", "src", "text/javascript"),
            ):
                with self.subTest(asset=name):
                    self.assertIn(f'{attr}="{name}"', html)
                    with urllib.request.urlopen(f"{base}/{name}", timeout=3) as response:
                        self.assertEqual(response.headers.get_content_type(), mime)
                        self.assertEqual(response.read(), (ROOT / "ui" / name).read_bytes())
        finally:
            server.shutdown()
            server.server_close()

    def test_workbench_build_section_and_catalog_sync(self):
        js = (ROOT / "ui" / "workbench.js").read_text(encoding="utf-8")
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        # 前端动作目录必须与后端 ACTION_CATALOG 同步（含 17 项建造动作）。
        js_ids = set(re.findall(r'\{id:"([^"]+)", name:"', js))
        backend_ids = {a.id for a in ACTION_CATALOG}
        self.assertEqual(js_ids & backend_ids, backend_ids)
        for token in ("state.capture_active", "lastState.mouse_mode", "buildActions", "buildModeBadge", "buildOverrides",
                      "build_overrides", "buildMode", "effectiveBuildBindings",
                      "buildToolGroup", "build_tool_group", "BUILD_GROUPS"):
            self.assertIn(token, js)
        self.assertIn('id="buildActions"', html)
        self.assertIn('id="buildModeBadge"', html)
        # 建造模式键位编辑走独立字段，不能误写普通 bindings。
        self.assertIn("build_overrides: {[actId]: newChord}", js)

    def test_ui_has_three_native_controller_illustrations(self):
        html = workbench_source()
        for token in ("XBOX_BODY", "PS_BODY", "SWITCH_BODY", "psSymbol", "pressedRing", "<!--BOOT-->"):
            self.assertIn(token, html)
        for symbol in ("triangle", "circle", "square", "cross"):
            self.assertIn(symbol, html)
        self.assertIn("color-scheme:light", html)
        self.assertNotIn("MaaPetit", html)

    def test_no_legacy_automation_files_left(self):
        skip = {".venv", "build", "dist", "__pycache__"}
        files = {
            p.name
            for p in ROOT.rglob("*")
            if p.is_file() and not (skip & set(p.relative_to(ROOT).parts))
        }
        for legacy in ("interface.json", "Fishing.json", "Cooking.json", "Presets.json",
                       "beacon_nav.py", "claim_tasks.py"):
            self.assertNotIn(legacy, files)

    def test_version_is_set(self):
        self.assertTrue(__version__)


class HapticFeedbackTests(unittest.TestCase):
    """DualSense 触觉反馈：USB/蓝牙报告构造、触发配置与设备输出。"""

    def test_usb_report_header_and_flags(self):
        pkt = build_usb_report(0.5, trigger_strength=0.6, trigger_frequency=40)
        self.assertEqual(len(pkt), 48)
        self.assertEqual(pkt[0], OUTPUT_USB_REPORT_ID)
        # 0x01|0x02 马达 + 0x04 右扳机 + 0x08 左扳机 = 0x0F
        self.assertEqual(pkt[1], 0x0F)
        self.assertGreater(pkt[3], 0)
        self.assertGreater(pkt[4], 0)

    def test_usb_report_rumble_only_no_trigger_flags(self):
        pkt = build_usb_report(0.4, trigger_strength=0.0)
        self.assertEqual(pkt[1], 0x03)
        self.assertEqual(pkt[TRIGGER_BLOCK_OFFSET_RIGHT], TRIGGER_OFF)
        self.assertEqual(pkt[TRIGGER_BLOCK_OFFSET_LEFT], TRIGGER_OFF)

    def test_usb_report_single_trigger(self):
        pkt = build_usb_report(0.0, trigger_strength=0.7, trigger="right")
        self.assertEqual(pkt[1], 0x04)  # 仅右扳机
        self.assertEqual(pkt[TRIGGER_BLOCK_OFFSET_RIGHT], TRIGGER_VIBRATION)
        self.assertEqual(pkt[TRIGGER_BLOCK_OFFSET_LEFT], TRIGGER_OFF)
        self.assertEqual(pkt[3], 0)  # 不启马达

    def test_trigger_vibration_block_layout(self):
        block = build_trigger_vibration(1.0, 200)
        self.assertEqual(len(block), 11)
        self.assertEqual(block[0], TRIGGER_VIBRATION)
        # 全行程区域掩码 = 0x03FF
        self.assertEqual(block[1], 0xFF)
        self.assertEqual(block[2], 0x03)
        # 全强度：每区域 3bit=7，10 区域打包成 30bit 全 1
        self.assertEqual(block[3:7], b"\xff\xff\xff\x3f")
        self.assertEqual(block[9], 200)  # parameters[8] = frequency

    def test_trigger_vibration_start_zone(self):
        block = build_trigger_vibration(0.5, 40, start_zone=2, zone_count=3)
        # bit2..4 = 1 -> 0b11100 = 0x1C
        self.assertEqual(block[1], 0x1C)
        self.assertEqual(block[2], 0x00)

    def test_trigger_off_is_mode_05(self):
        self.assertEqual(build_trigger_off()[0], TRIGGER_OFF)
        self.assertEqual(set(build_trigger_off()[1:]), {0})

    def test_bt_report_crc(self):
        usb = build_usb_report(0.5, trigger_strength=0.5)
        bt = build_bt_report(usb[1:48], sequence=3)
        self.assertEqual(bt[0], OUTPUT_BT_REPORT_ID)
        self.assertEqual(len(bt), 1 + 1 + 1 + 47 + 24 + 4)  # 78
        self.assertEqual(bt[1] & 0x0F, 3)
        # CRC 覆盖 0xA2 种子 + 除末尾 4 字节外的全部报告字节
        import zlib
        expected = zlib.crc32(bytes([0xA2]) + bt[:-4]) & 0xFFFFFFFF
        self.assertEqual(int.from_bytes(bt[-4:], "little"), expected)

    def test_report_validation(self):
        with self.assertRaises(ValueError):
            build_usb_report(1.5)
        with self.assertRaises(ValueError):
            build_trigger_vibration(0.5, 0)
        # zone_count 超范围被 clamp，而不是抛错
        clamped = build_trigger_vibration(0.5, 40, start_zone=8, zone_count=20)
        self.assertEqual(clamped[2], 0x03)  # bit8-9 = 0x0300

    def test_haptic_store_defaults_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            store = HapticStore(path=Path(td) / "haptics.json")
            cfg = store.as_dict()
            self.assertFalse(cfg["enabled"])  # 震动功能已整体停用
            self.assertTrue(cfg["trigger_enabled"])
            # A 键相关动作不再列入默认震动触发：不能一按 A 就震
            self.assertEqual(cfg["trigger_actions"], [])
            self.assertFalse(store.should_fire({"interact", "vault", "confirm_click"}))
            for name in ("jump", "fish_nibble", "fish_hooked", "fish_reel", "insect_grip", "footstep"):
                self.assertIn(name, cfg["events"])
            self.assertEqual(cfg["active_tool"], "fish")
            store.update({"enabled": False, "trigger_strength": 2.0, "trigger_actions": ["vault", "bogus"]})
            reloaded = HapticStore(path=Path(td) / "haptics.json")
            self.assertFalse(reloaded.config["enabled"])
            self.assertEqual(reloaded.config["trigger_strength"], 1.0)  # 被 clamp
            self.assertEqual(reloaded.config["trigger_actions"], ["vault"])  # 非法动作被过滤
            reloaded.reset()
            self.assertFalse(reloaded.config["enabled"])  # 恢复默认仍是停用

    def test_feedback_disabled_store_fires_nothing(self):
        store = HapticStore(path=Path("/nonexistent/haptics.json"))
        store.update({"enabled": False}, persist=False)
        self.assertFalse(store.should_fire({"interact"}))
        params = store.manual_feedback()
        self.assertEqual(params["rumble"], 0.0)
        self.assertEqual(params["trigger_strength"], 0.0)

    def test_reader_feedback_uses_hid_write(self):
        """拦截真实 _write_raw，确认 DualSense 会收到 on + off 两个报告。"""
        from gamepad.hid_native import DUALSENSE_PIDS, SONY_VID

        reader = NativeHidReader("fake-path", SONY_VID, next(iter(DUALSENSE_PIDS)), "DualSense")
        reader.connected = True
        reader.transport = "hid-usb"
        reader._handle = 1  # 让 _acquire_handle 返回有效句柄
        written = []
        reader._write_raw = lambda handle, payload: written.append(payload) or True
        # 关闭 off 定时器等待，改为直接检查 on 报告 + 触发后等待短时长
        ok = reader.feedback(0.5, trigger_strength=0.6, trigger_frequency=40, duration=0.03)
        self.assertTrue(ok)
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0][0], OUTPUT_USB_REPORT_ID)
        self.assertEqual(written[0][TRIGGER_BLOCK_OFFSET_RIGHT], TRIGGER_VIBRATION)
        time.sleep(0.08)
        self.assertEqual(len(written), 2)  # off 报告已发出
        self.assertEqual(written[1][TRIGGER_BLOCK_OFFSET_RIGHT], TRIGGER_OFF)

    def test_sustained_feedback_skips_auto_off_timer(self):
        """收线/捕虫的持续脉冲不能各自挂延时全关线程，否则会互相掐断。"""
        from gamepad.hid_native import DUALSENSE_PIDS, SONY_VID

        reader = NativeHidReader("fake-path", SONY_VID, next(iter(DUALSENSE_PIDS)), "DualSense")
        reader.connected = True
        reader.transport = "hid-usb"
        reader._handle = 1
        written = []
        reader._write_raw = lambda handle, payload: written.append(payload) or True

        with mock.patch("gamepad.hid_native.threading.Thread") as thread_cls:
            self.assertTrue(reader.feedback(
                0, trigger_strength=0.6, trigger="right", duration=0.30, auto_off=False
            ))
            thread_cls.assert_not_called()  # 没有延时关闭线程
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0][TRIGGER_BLOCK_OFFSET_RIGHT], TRIGGER_VIBRATION)

    def test_manager_passes_auto_off_to_native_reader(self):
        from gamepad.devices import GamepadManager
        from gamepad.hid_native import DUALSENSE_PIDS, SONY_VID

        manager = GamepadManager()
        device = Device(index=0, kind=Kind.PLAYSTATION, name="DS", vid=SONY_VID,
                        pid=next(iter(DUALSENSE_PIDS)), path="fake-path", native_hid=True)
        reader = mock.Mock()
        reader.connected = True
        manager._hid_readers["fake-path"] = reader
        manager.feedback(device, 0, trigger_strength=0.5, auto_off=False)
        self.assertFalse(reader.feedback.call_args.kwargs["auto_off"])

    def test_reader_feedback_rejects_wrong_device(self):
        reader = NativeHidReader("fake-path", 0x1234, 0x5678, "Generic")
        reader.connected = True
        reader._write_raw = lambda handle, payload: True
        self.assertFalse(reader.feedback(0.5, trigger_strength=0.5))


class WheelInputTests(unittest.TestCase):
    """滚轮：真实 SendInput 结构与 RB+十字键全链路。"""

    def test_wheel_sendinput_real_structure(self):
        from gamepad import sink as sm
        caps: list[tuple[int, int]] = []

        def fake(n, p, cb):
            it = ctypes.cast(p, ctypes.POINTER(sm.INPUT)).contents
            caps.append((it.mi.dwFlags, it.mi.mouseData))
            return 1

        sink = sm.InputSink()
        with mock.patch.object(sm.USER32, "SendInput", fake):
            self.assertTrue(sink._wheel(1))
            self.assertTrue(sink._wheel(-1))
        self.assertEqual([c[0] for c in caps], [sm.MOUSEEVENTF_WHEEL] * 2)
        self.assertEqual(caps[0][1], 120)
        self.assertEqual(caps[1][1], (-120) & 0xFFFFFFFF)
        self.assertEqual((sink.wheel_up_sent, sink.wheel_down_sent), (1, 1))
        self.assertGreater(sink.last_wheel_at, 0.0)

    def test_rb_dpad_scrolls_both_directions_from_resolver(self):
        from gamepad import sink as sm
        caps: list[int] = []

        def fake(n, p, cb):
            it = ctypes.cast(p, ctypes.POINTER(sm.INPUT)).contents
            if it.type == sm.INPUT_MOUSE and it.mi.dwFlags == sm.MOUSEEVENTF_WHEEL:
                caps.append(1 if it.mi.mouseData == 120 else -1)
            return 1

        resolver = ChordResolver()
        sink = sm.InputSink()
        pressed = [
            frozenset(), frozenset({Button.R1, Button.DPAD_UP}),
            frozenset(), frozenset({Button.R1, Button.DPAD_DOWN}),
        ]
        with mock.patch.object(sm.USER32, "SendInput", fake):
            for i, p in enumerate(pressed):
                frame = resolver.step(p, DEFAULT_BINDINGS)
                sink.apply_actions(
                    move_x=0, move_y=0, look_x=0, look_y=0,
                    held_actions=frame.held_actions, tapped_actions=frame.tapped_actions,
                    allow_any_window=True, now=float(i),
                )
        self.assertEqual(caps, [1, -1])


class HapticRuntimeTests(unittest.TestCase):
    """按游戏情境触发触觉，静止按 A 不震、无动作完全静默。"""

    def setUp(self):
        from gamepad.haptic_runtime import HapticRuntime

        # 触觉运行时代码保留但默认关闭；这里显式启用以继续验证内部逻辑。
        self.store = HapticStore(path=Path("/nonexistent/haptics.json"))
        self.store.update({"enabled": True}, persist=False)
        self.runtime = HapticRuntime()

    def frame(self, *, held=(), tapped=(), mx=0.0, my=0.0, now=1.0, rt=0.0, events=None):
        return self.runtime.frame(
            held=frozenset(held), tapped=frozenset(tapped),
            move_x=mx, move_y=my, now=now, config=self.store,
            rt=rt, game_events=events,
        )

    def test_idle_and_plain_a_emit_nothing(self):
        self.assertEqual(self.frame(), [])
        # 静止按 A（菜单确认/交互）不应震动
        self.assertEqual(self.frame(tapped=("vault", "confirm_click", "interact")), [])

    def test_jump_requires_motion_and_is_low_freq_dominant(self):
        out = self.frame(tapped=("vault",), mx=0.8, now=2.0)
        self.assertEqual(len(out), 1)
        self.assertGreater(out[0].low, out[0].high * 2)
        self.assertEqual(self.frame(tapped=("vault",), mx=0.8, now=2.05), [])

    def test_long_press_a_also_vibrates_without_movement(self):
        self.frame(held=("vault",), now=6.0)  # 第一帧仅记录按下
        out = self.frame(held=("vault",), now=6.06)  # 长按翻越
        self.assertEqual(len(out), 1)

    def test_fish_events_never_trigger_from_a_button(self):
        # 旧逻辑：RT + A = 上钩；现在 RT 只驱动收线扳机震动，绝不产生手柄突震。
        out = self.frame(held=("use_tool",), tapped=("confirm_click",), now=3.0, rt=0.8)
        self.assertTrue(all(f.high == 0.0 and f.low == 0.0 for f in out))

    def test_fish_nibble_and_hook_require_real_game_events(self):
        nibble = self.frame(now=3.0, events={"tool": "fish", "nibble": True})
        self.assertEqual(len(nibble), 1)
        self.assertLessEqual(nibble[0].low, 0.40)  # 试探咬钩轻震
        # 同一事件持续存在时不重复震动
        self.assertEqual(self.frame(now=3.1, events={"tool": "fish", "nibble": True}), [])
        hooked = self.frame(now=3.5, events={"tool": "fish", "hooked": True})
        self.assertEqual(len(hooked), 1)
        self.assertGreaterEqual(hooked[0].low, 0.70)  # 上钩猛震（主强度的满档）
        self.assertEqual(self.frame(now=3.6, events={"tool": "fish", "hooked": True}), [])

    def test_reel_trigger_strength_follows_tension_and_decays(self):
        pulses = []
        for i in range(30):
            out = self.frame(held=("use_tool",), now=4.0 + i * 0.2, rt=0.8)
            pulses.extend(f.trigger_strength for f in out if f.trigger_strength > 0)
        self.assertGreater(len(pulses), 3)
        self.assertLess(pulses[0], pulses[-1])  # 张力随收线时长上升
        # 松开 RT 后扳机力度变小，最后主动关闭
        release = []
        release_frames = []
        for i in range(20):
            frame = self.frame(now=10.0 + i * 0.2, rt=0.0)
            release_frames.extend(frame)
            release.extend(f.trigger_strength for f in frame if f.trigger_strength > 0)
        self.assertTrue(release)
        self.assertLess(release[-1], release[0])
        self.assertTrue(any(f.clear for f in release_frames))

    def test_real_line_tension_overrides_estimate(self):
        low = self.frame(held=("use_tool",), now=5.0, rt=1.0, events={"line_tension": 0.05})
        high = self.frame(held=("use_tool",), now=5.2, rt=1.0, events={"line_tension": 0.95})
        self.assertLess(low[0].trigger_strength, high[0].trigger_strength)

    def test_insect_mode_stays_linear(self):
        self.store.update({"active_tool": "insect"})
        out = self.frame(held=("use_tool",), now=4.0, rt=0.8)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].trigger_ramp)
        self.assertTrue(out[0].sustained)

    def test_sustained_pulses_clear_on_tool_switch(self):
        out = self.frame(held=("use_tool",), now=1.0, rt=0.9)
        self.assertTrue(out)
        self.assertTrue(all(f.sustained for f in out))  # 收线脉冲不该各自自动关闭
        self.store.update({"active_tool": "insect"}, persist=False)
        out = self.frame(held=("use_tool",), now=1.2, rt=0.9)
        self.assertTrue(any(f.clear for f in out))  # 切换工具先关掉上一情境

    def test_disabling_reel_event_clears_active_trigger(self):
        self.frame(held=("use_tool",), now=1.0, rt=0.9)
        self.store.update(
            {"events": {"fish_reel": {"enabled": False, "strength": 0.4}}}, persist=False
        )
        out = self.frame(held=("use_tool",), now=1.2, rt=0.9)
        self.assertTrue(any(f.clear for f in out))  # 关闭事件时不能残留震动

    def test_insect_grip_is_linear_trigger_and_clears_on_release(self):
        self.store.update({"active_tool": "insect"}, persist=False)
        out = self.frame(held=("use_tool",), now=4.0)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].trigger_ramp)
        self.assertGreater(out[0].trigger_strength, 0.0)
        self.assertEqual(self.frame(held=("use_tool",), now=4.1), [])
        self.assertTrue(any(f.clear for f in self.frame(now=4.2)))

    def test_footsteps_follow_move_speed(self):
        slow = self.frame(mx=0.8, now=5.0)
        fast = type(self.runtime).frame(
            type(self.runtime)(),
            held=frozenset(), tapped=frozenset(), move_x=1.0, move_y=0.0,
            now=5.0, config=self.store,
        )
        self.assertEqual(len(slow), 1)
        self.assertEqual(len(fast), 1)
        self.assertGreater(fast[0].low, slow[0].low)
        self.assertEqual(self.frame(mx=0.3, now=5.2), [])  # 慢走不震

    def test_ramp_trigger_levels_increase(self):
        block = build_trigger_vibration(1.0, 40, ramp=True)
        levels = [(int.from_bytes(block[3:7], "little") >> (3 * i)) & 7 for i in range(10)]
        self.assertEqual(levels, sorted(levels))
        self.assertEqual(levels[0], 1)
        self.assertEqual(levels[-1], 7)


class StartupAndUiRobustnessTests(unittest.TestCase):
    """回归：端口被占用 / 服务端异常，不能让守护进程停摆或页面变成零字节空响应。"""

    @staticmethod
    def _occupy_with_free_next():
        """占住端口 p，并保证 p+1 空闲，用于验证端口回退。"""
        while True:
            probe = socket.socket()
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            check = socket.socket()
            try:
                check.bind(("127.0.0.1", port + 1))
            except OSError:
                check.close()
                continue
            check.close()
            blocker = socket.socket()
            try:
                blocker.bind(("127.0.0.1", port))
                blocker.listen(1)
            except OSError:
                blocker.close()
                continue
            return blocker, port

    def test_health_endpoint_works_without_daemon(self):
        from gamepad import __main__ as app_main

        server = serve(Hub(), port=0)
        port = server.server_address[1]
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["service"], "petitpad")
            self.assertTrue(app_main._probe_petitpad(port))
        finally:
            server.shutdown()
            server.server_close()

    def test_broken_snapshot_returns_500_json_not_empty_response(self):
        hub = Hub()
        server = serve(hub, port=0)
        port = server.server_address[1]
        try:
            with mock.patch.object(hub, "snapshot", side_effect=RuntimeError("boom")):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                conn.request("GET", "/api/state")
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
            self.assertEqual(resp.status, 500)
            self.assertIn(b"internal error", body)
        finally:
            server.shutdown()
            server.server_close()

    def test_serve_falls_back_to_next_port_when_occupied(self):
        blocker, port = self._occupy_with_free_next()
        server = None
        try:
            server = serve(Hub(), port=port)
            self.assertEqual(server.server_address[1], port + 1)
            with urllib.request.urlopen(
                f"http://127.0.0.1:{server.server_address[1]}/api/health", timeout=3
            ) as resp:
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            blocker.close()

    def test_foreign_port_listener_does_not_stop_daemon(self):
        """核心回归：过去只要端口有监听者，main() 就开个窗口退出、Daemon 完全不启动。"""
        from gamepad import __main__ as app_main

        blocker, port = self._occupy_with_free_next()
        started: list[bool] = []
        old_argv = sys.argv
        try:
            with mock.patch.object(app_main, "_open_app_window"), \
                    mock.patch.object(app_main, "TrayIcon") as tray_cls, \
                    mock.patch.object(app_main, "HudController") as hud_cls, \
                    mock.patch.object(app_main, "Daemon") as daemon_cls:
                tray_cls.return_value.start.return_value = False
                daemon_cls.return_value.run = lambda: started.append(True)
                sys.argv = ["gamepad", "--port", str(port)]
                app_main.main()
            self.assertTrue(started, "端口被占用时守护进程必须照常启动")
            tray_cls.return_value.stop.assert_called_once()
            hud_cls.return_value.start.assert_called_once()
            hud_cls.return_value.stop.assert_called_once()
        finally:
            sys.argv = old_argv
            blocker.close()

    def test_probe_rejects_foreign_listener(self):
        from gamepad import __main__ as app_main

        blocker, port = self._occupy_with_free_next()
        try:
            self.assertFalse(app_main._probe_petitpad(port))
        finally:
            blocker.close()

    def test_live_instance_is_reused_without_second_daemon(self):
        """探活成功时仍只弹界面，不能启动第二份守护进程抢同一手柄。"""
        from gamepad import __main__ as app_main

        server = serve(Hub(), port=0)
        port = server.server_address[1]
        opened: list[str] = []
        started: list[bool] = []
        old_argv = sys.argv
        try:
            with mock.patch.object(app_main, "_open_app_window", side_effect=opened.append), \
                    mock.patch.object(app_main, "HudController"), \
                    mock.patch.object(app_main, "Daemon") as daemon_cls:
                daemon_cls.return_value.run = lambda: started.append(True)
                sys.argv = ["gamepad", "--port", str(port)]
                app_main.main()
            self.assertEqual(len(opened), 1)
            self.assertEqual(started, [])
        finally:
            sys.argv = old_argv
            server.shutdown()
            server.server_close()

    def test_hub_snapshot_survives_broken_wheel_stats(self):
        hub = Hub()

        class BrokenSink:
            def wheel_stats(self):
                raise RuntimeError("boom")

        hub.owner = type("Owner", (), {"sink": BrokenSink()})()
        snap = hub.snapshot()
        self.assertIn("wheel_up_sent", snap)
        self.assertEqual(snap["wheel_up_sent"], 0)

    def test_unity_class_alone_cannot_identify_game(self):
        """H1：仅凭 Unity 窗口类（进程名/标题均读不到）必须安全失败。"""
        import gamepad.sink as sink_mod

        with mock.patch.object(sink_mod, "_window_process_exe", return_value=""), \
                mock.patch.object(sink_mod, "_window_title", return_value=""), \
                mock.patch.object(sink_mod, "_window_class", return_value="unitywndclass"):
            self.assertFalse(sink_mod._matches_game(1234))


class DeviceDiagnosticsTests(unittest.TestCase):
    """回归：手柄「被识别」与「真的读到输入帧」必须可区分。"""

    @staticmethod
    def _run_one_report(reader, payload: bytes) -> None:
        """让 _loop 同步处理一帧报文后退出，不启动真实线程。"""
        calls = [0]

        class FakeK32:
            def CreateFileW(self, *_a):
                return 0x100

            def CreateEventW(self, *_a):
                return 0x200

            def ResetEvent(self, *_a):
                return 1

            def ReadFile(self, _h, buf, length, nread, _ov):
                if calls[0] == 0:
                    calls[0] += 1
                    ctypes.memmove(buf, payload, len(payload))
                    nread._obj.value = len(payload)
                    return 1
                reader._stop.set()
                nread._obj.value = 0
                return 1

            def CloseHandle(self, *_a):
                return 1

        reader._kernel32 = FakeK32()
        reader._handle = 0x100
        reader.connected = True
        reader._loop()

    def test_model_exposes_frame_diagnostics(self):
        d = Device(index=0, kind=Kind.SWITCH, name="Pro", data_ok=False, last_report_id="0x09", activity=2)
        r = Reading(connected=True, data_ok=False, last_report_id="0x09", activity=2)
        self.assertFalse(d.as_dict()["data_ok"])
        self.assertEqual(d.as_dict()["last_report_id"], "0x09")
        self.assertFalse(r.as_dict()["data_ok"])
        self.assertEqual(r.as_dict()["activity"], 2)

    def test_unrelated_process_with_unity_class_is_rejected(self):
        """H1：进程名不匹配 + Unity 类名，即使标题读不到也不能放行。"""
        import gamepad.sink as sink_mod

        with mock.patch.object(sink_mod, "_window_process_exe", return_value="launcher.exe"), \
                mock.patch.object(sink_mod, "_window_title", return_value=""), \
                mock.patch.object(sink_mod, "_window_class", return_value="unitycontainerwndclass"):
            self.assertFalse(sink_mod._matches_game(1234))

    def test_cached_game_window_keeps_foreground_when_process_query_fails(self):
        import gamepad.sink as sink_mod

        class FakeUser32:
            def GetForegroundWindow(self):
                return 4321

            def IsWindow(self, hwnd):
                return True

        old = sink_mod._game_hwnd_cache
        try:
            sink_mod._game_hwnd_cache = 4321
            with mock.patch.object(sink_mod, "USER32", FakeUser32()), \
                    mock.patch.object(sink_mod, "_window_process_exe", return_value=""), \
                    mock.patch.object(sink_mod, "_window_title", return_value=""), \
                    mock.patch.object(sink_mod, "_window_class", return_value=""):
                self.assertTrue(sink_mod.is_game_foreground())
        finally:
            sink_mod._game_hwnd_cache = old

    def test_game_status_reports_foreground_diagnostics(self):
        import gamepad.sink as sink_mod

        class FakeUser32:
            def GetForegroundWindow(self):
                return 999

        with mock.patch.object(sink_mod, "find_game_window", return_value=0), \
                mock.patch.object(sink_mod, "USER32", FakeUser32()), \
                mock.patch.object(sink_mod, "_window_process_exe", return_value="explorer.exe"), \
                mock.patch.object(sink_mod, "_window_title", return_value="桌面"), \
                mock.patch.object(sink_mod, "_window_class", return_value="progman"), \
                mock.patch.object(sink_mod, "is_admin", return_value=False):
            st = sink_mod.game_status()
        self.assertEqual(st["fg_exe"], "explorer.exe")
        self.assertEqual(st["fg_class"], "progman")
        self.assertFalse(st["fg_matched"])

    def test_native_hid_zero_frames_is_online_but_has_no_data(self):
        reader = NativeHidReader("fake", 0x057E, 0x2009, "Pro", kernel32=object(), hid=object())
        reader.connected = True
        reader.last_report_id = 0x09
        r = reader.read()
        self.assertTrue(r.connected)
        self.assertFalse(r.data_ok)
        self.assertEqual(r.last_report_id, "0x09")
        self.assertEqual(r.kind, Kind.SWITCH)

        reader.frames_received = 3
        reader._reading = Reading(connected=True, data_ok=True, frames=3, last_report_id="0x30", kind=Kind.SWITCH)
        r2 = reader.read()
        self.assertTrue(r2.data_ok)
        self.assertEqual(r2.frames, 3)

    def test_unsupported_hid_report_is_recorded_without_faking_disconnect(self):
        reader = NativeHidReader("fake", 0x057E, 0x2009, "Pro", kernel32=object(), hid=object())
        self._run_one_report(reader, bytes([0x09]) + bytes(15))
        self.assertEqual(reader.frames_received, 0)
        self.assertEqual(reader.unsupported_reports.get(0x09), 1)
        self.assertEqual(reader.last_report_id, 0x09)
        self.assertTrue(reader.read().connected)
        self.assertFalse(reader.read().data_ok)

    def test_supported_hid_report_increments_frames(self):
        reader = NativeHidReader("fake", 0x057E, 0x2009, "Pro", kernel32=object(), hid=object())
        self._run_one_report(reader, bytes([0x30]) + bytes(15))
        self.assertEqual(reader.frames_received, 1)
        self.assertEqual(reader.last_report_id, 0x30)
        self.assertTrue(reader.read().data_ok)

    def test_hid_diag_snapshot_reports_unsupported_and_read_counts(self):
        reader = NativeHidReader("fake", 0x057E, 0x2009, "Pro", kernel32=object(), hid=object())
        self._run_one_report(reader, bytes([0x21]) + bytes(15))
        # _loop 实际发起了 2 次 ReadFile（1 次有帧、1 次 0 字节后退出）
        self.assertEqual(reader.read_attempts, 2)
        self.assertEqual(reader.read_timeouts, 1)
        reader.read_attempts = 42
        reader.read_timeouts = 42
        snap = reader.diag_snapshot()
        self.assertEqual(snap["hid_read_attempts"], 42)
        self.assertEqual(snap["hid_read_timeouts"], 42)
        self.assertEqual(snap["hid_unsupported"], "0x21×1")
        self.assertEqual(snap["hid_handshake"], "")

    def test_switch_handshake_results_recorded_even_when_write_fails(self):
        reader = NativeHidReader("fake", 0x057E, 0x2009, "Pro", kernel32=object(), hid=object())
        reader._write_switch_cmd = lambda handle, payload: payload != bytes([0x80, 0x04])
        reader._write_raw = lambda handle, payload: False
        reader._init_device(object())
        self.assertEqual(
            reader.handshake_results,
            {"80-02": True, "80-04": False, "03-30": False, "48-01": False},
        )
        self.assertEqual(
            reader.diag_snapshot()["hid_handshake"],
            "03-30:fail, 48-01:fail, 80-02:ok, 80-04:fail",
        )

    def test_xinput_activity_tracks_packet_changes(self):
        from gamepad.devices import XInputBackend

        backend = XInputBackend()
        packets = [1, 1, 2, 3]

        class FakeDll:
            def XInputGetState(self, index, out):
                out._obj.dwPacketNumber = packets.pop(0)
                return 0

        backend.dll = FakeDll()
        backend.available = True
        backend.state(0)
        backend.state(0)
        self.assertEqual(backend.activity(0), 0)
        backend.state(0)
        backend.state(0)
        self.assertEqual(backend.activity(0), 2)

    def test_daemon_auto_switches_away_from_idle_xinput_slot(self):
        hub = Hub()
        daemon = Daemon(hub)
        dev0 = Device(index=0, kind=Kind.XBOX, name="Virtual", transport="xinput")
        dev1 = Device(index=1, kind=Kind.XBOX, name="Real Xbox", transport="xinput")
        daemon.devices = [dev0, dev1]
        daemon._selected_device_id = dev0.device_id

        class FakeBackend:
            def activity(self, index):
                return 0 if index == 0 else 5

            def rumble(self, *_a):
                return False

        daemon.manager.xinput = FakeBackend()
        self.assertFalse(daemon._maybe_switch_xinput_slot(100.0, dev0, Reading(connected=True, activity=1)))
        self.assertTrue(daemon._maybe_switch_xinput_slot(100.0, dev0, Reading(connected=True, activity=0)))
        self.assertEqual(daemon._selected_device_id, dev1.device_id)
        self.assertIn("自动切换", hub.snapshot()["notice"])

    def test_health_reports_build_id(self):
        from gamepad.ui import build_fingerprint

        server = serve(Hub(), port=0)
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{server.server_address[1]}/api/health", timeout=3
            ) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["build_id"], build_fingerprint())
            self.assertTrue(data["build_id"].startswith(("src-", "exe-")))
        finally:
            server.shutdown()
            server.server_close()

    def test_ui_shows_frame_and_build_diagnostics(self):
        html = workbench_source()
        for token in ("diagFrames", "diagBuild", "zeroFrameHint", "data_ok === false", "state.build_id", "last_report_id"):
            self.assertIn(token, html)


class DualSenseReportModeTests(unittest.TestCase):
    """回归：蓝牙 DualSense 玩一会儿回落到 0x01 简化报告，只剩左摇杆还能动。

    根因：USB 与蓝牙都使用 report id 0x01 但字节布局不同，Windows 按报告
    描述符的最大长度把蓝牙简化报告补齐到 78B；旧代码只看 len>=12 就按 USB
    64B 完整报告解析，摇杆偏移碰巧一致、按钮字节全错位。
    """

    PID = sorted(DUALSENSE_PIDS)[0]

    @staticmethod
    def _bt_simple_frame(*, usb_tail: bool = False) -> bytes:
        """78B 蓝牙 0x01 简化报告（尾部补零），usb_tail=True 时伪装 USB 特征字节。"""
        pkt = bytearray(78)
        pkt[0] = 0x01
        pkt[1], pkt[2], pkt[3], pkt[4] = 64, 191, 128, 128  # 左摇杆左上，右摇杆居中
        pkt[5], pkt[6], pkt[7] = 0x20, 0x01, 0x00           # SOUTH + L1
        pkt[8], pkt[9] = 0, 255                               # L2=0 / R2=1
        if usb_tail:
            pkt[33] = 0x80
            pkt[53] = 0x08
        return bytes(pkt)

    @staticmethod
    def _usb_full_frame() -> bytes:
        pkt = bytearray(64)
        pkt[0] = 0x01
        pkt[1], pkt[2], pkt[3], pkt[4] = 64, 191, 128, 128
        pkt[5], pkt[6] = 0, 255
        pkt[8], pkt[9], pkt[10] = 0x20, 0x01, 0x00
        pkt[33] = 0x80  # USB 完整报告：无触摸时 bit7=1
        pkt[53] = 0x08
        return bytes(pkt)

    @staticmethod
    def _bt_full_frame() -> bytes:
        pkt = bytearray(78)
        pkt[0] = 0x31
        pkt[2], pkt[3], pkt[4], pkt[5] = 64, 191, 128, 128
        pkt[6], pkt[7] = 0, 255
        pkt[9], pkt[10], pkt[11] = 0x20, 0x01, 0x00
        pkt[34] = 0x80
        pkt[54] = 0x08
        return bytes(pkt)

    def test_bt_simple_78b_explicit_layout(self):
        reading, battery = parse_hid_report(
            SONY_VID, self.PID, self._bt_simple_frame(), name="DS5", bt_simple=True
        )
        self.assertEqual(reading.report_mode, REPORT_MODE_BT_SIMPLE)
        self.assertEqual(
            set(reading.pressed),
            {Button.DPAD_UP, Button.L1, Button.SOUTH},
        )
        self.assertAlmostEqual(reading.left_trigger, 0.0, places=3)
        self.assertAlmostEqual(reading.right_trigger, 1.0, places=3)
        self.assertFalse(reading.touch_active)
        self.assertFalse(reading.touch2_active)
        self.assertIsNone(battery)

    def test_bt_simple_78b_autodetected_by_zero_tail(self):
        """不传 bt_simple 时靠「尾部整段补零」自动判定，不靠长度。"""
        frame = self._bt_simple_frame()
        self.assertTrue(bt_simple_hint(frame))
        reading, _ = parse_hid_report(SONY_VID, self.PID, frame, name="DS5")
        self.assertEqual(reading.report_mode, REPORT_MODE_BT_SIMPLE)
        self.assertIn(Button.SOUTH, reading.pressed)

    def test_old_misparse_reproduces_only_left_stick_symptom(self):
        """同一帧按 USB 解析会丢掉真实按键、误触发一堆按钮，但摇杆值不变。"""
        frame = self._bt_simple_frame()
        wrong, _ = parse_hid_report(SONY_VID, self.PID, frame, name="DS5", bt_simple=False)
        right, _ = parse_hid_report(SONY_VID, self.PID, frame, name="DS5", bt_simple=True)
        self.assertEqual(wrong.report_mode, REPORT_MODE_USB_FULL)
        self.assertAlmostEqual(wrong.left_x, right.left_x, places=6)
        self.assertAlmostEqual(wrong.left_y, right.left_y, places=6)
        self.assertNotIn(Button.SOUTH, wrong.pressed)
        self.assertNotEqual(set(wrong.pressed), set(right.pressed))
        self.assertIn(Button.BACK, wrong.pressed)  # 扳机字节被当成按钮位

    def test_usb_full_64b_keeps_usb_layout(self):
        frame = self._usb_full_frame()
        self.assertFalse(bt_simple_hint(frame))
        reading, battery = parse_hid_report(SONY_VID, self.PID, frame, name="DS5")
        self.assertEqual(reading.report_mode, REPORT_MODE_USB_FULL)
        self.assertEqual(set(reading.pressed), {Button.DPAD_UP, Button.L1, Button.SOUTH})
        self.assertEqual(battery, 85)

    def test_bt_full_0x31_report_mode(self):
        reading, battery = parse_hid_report(
            SONY_VID, self.PID, self._bt_full_frame(), name="DS5"
        )
        self.assertEqual(reading.report_mode, REPORT_MODE_BT_FULL)
        self.assertEqual(set(reading.pressed), {Button.DPAD_UP, Button.L1, Button.SOUTH})
        self.assertEqual(battery, 85)

    def test_zero_tail_hint_never_confuses_real_usb_touch_frame(self):
        """USB 帧即使带真实触控坐标，内容启发式也不能判成蓝牙简化。"""
        pkt = bytearray(64)
        pkt[0] = 0x01
        pkt[33] = 0x05
        pkt[34] = 0xC0
        pkt[53] = 0x08
        self.assertFalse(bt_simple_hint(bytes(pkt)))

    def test_keepalive_report_is_zero_strength_no_haptics(self):
        """保活包必须零强度：flags=0、马达=0、扳机 disengage，绝不产生震动。"""
        off = build_usb_report(0.0, trigger_strength=0.0)
        self.assertEqual(off[0], OUTPUT_USB_REPORT_ID)
        self.assertEqual(off[1], 0)
        self.assertEqual(off[3], 0)
        self.assertEqual(off[4], 0)
        self.assertEqual(set(off[1:]), {0, TRIGGER_OFF})
        self.assertEqual(off[TRIGGER_BLOCK_OFFSET_RIGHT], TRIGGER_OFF)
        self.assertEqual(off[TRIGGER_BLOCK_OFFSET_LEFT], TRIGGER_OFF)
        bt = build_bt_report(off[1:48])
        self.assertEqual(bt[0], OUTPUT_BT_REPORT_ID)
        payload = bt[3:50]
        self.assertEqual(set(payload), {0, TRIGGER_OFF})
        # 触觉入口对零强度依旧短路，保活不会绕过「自动触觉已停用」。
        reader = NativeHidReader("fake", SONY_VID, self.PID, "DS5")
        reader.connected = True
        reader._write_raw = lambda _h, _p: True
        self.assertFalse(reader.feedback(0.0, trigger_strength=0.0))

    def test_reader_marks_bt_simple_and_requests_recovery(self):
        reader = NativeHidReader("fake", SONY_VID, self.PID, "DS5", input_len=78)
        reader.connected = True
        reader._handle = 1
        calls: list = []
        reader._request_full_report = lambda h: calls.append(h) or True
        reader._write_raw = lambda _h, _p: True
        reader._handle_frame(self._bt_simple_frame())
        reading = reader.read()
        self.assertEqual(reading.report_mode, REPORT_MODE_BT_SIMPLE)
        self.assertEqual(reader.report_mode, REPORT_MODE_BT_SIMPLE)
        self.assertEqual(reader.transport, "hid-bt")
        self.assertEqual(len(calls), 1)
        self.assertEqual(reader.recovery_attempts, 1)
        self.assertIn(Button.SOUTH, reading.pressed)

    def test_seen_bt_full_forces_simple_on_later_0x01(self):
        """见过 0x31 后，后续 0x01 一律是回落，报告历史优先于内容启发式。"""
        reader = NativeHidReader("fake", SONY_VID, self.PID, "DS5", input_len=0)
        reader.connected = True
        reader._handle = 1
        reader._request_full_report = lambda _h: True
        reader._write_raw = lambda _h, _p: True
        reader._handle_frame(self._bt_full_frame())
        self.assertTrue(reader._seen_bt_full)
        self.assertEqual(reader.read().report_mode, REPORT_MODE_BT_FULL)
        reader._handle_frame(self._bt_simple_frame(usb_tail=True))
        self.assertEqual(reader.read().report_mode, REPORT_MODE_BT_SIMPLE)
        self.assertEqual(reader.transport, "hid-bt")

    def test_recovery_is_throttled(self):
        reader = NativeHidReader("fake", SONY_VID, self.PID, "DS5", input_len=78)
        reader.connected = True
        reader._handle = 1
        calls: list = []
        reader._request_full_report = lambda h: calls.append(h) or True
        reader._write_raw = lambda _h, _p: True
        for _ in range(5):
            reader._handle_frame(self._bt_simple_frame())
        self.assertEqual(len(calls), 1)
        reader._last_recovery_at = time.monotonic() - RECOVERY_COOLDOWN - 1
        reader._handle_frame(self._bt_simple_frame())
        self.assertEqual(len(calls), 2)

    def test_keepalive_only_on_bluetooth_and_uses_zero_bt_report(self):
        reader = NativeHidReader("fake", SONY_VID, self.PID, "DS5", input_len=78)
        reader.connected = True
        reader._handle = 1
        reader.transport = "hid-bt"
        written: list[bytes] = []
        reader._write_raw = lambda _h, p: written.append(p) or True
        reader._maybe_keepalive()
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0][0], OUTPUT_BT_REPORT_ID)
        self.assertEqual(set(written[0][3:50]), {0, TRIGGER_OFF})
        self.assertEqual(reader.keepalives_sent, 1)
        reader._maybe_keepalive()  # 间隔内不重复发
        self.assertEqual(len(written), 1)
        reader._last_keepalive_at = time.monotonic() - KEEPALIVE_INTERVAL - 1
        reader._maybe_keepalive()
        self.assertEqual(len(written), 2)

        usb_reader = NativeHidReader("fake", SONY_VID, self.PID, "DS5", input_len=64)
        usb_reader.connected = True
        usb_reader._handle = 1
        usb_reader.transport = "hid-usb"
        usb_written: list[bytes] = []
        usb_reader._write_raw = lambda _h, p: usb_written.append(p) or True
        usb_reader._maybe_keepalive()
        self.assertEqual(usb_written, [])  # USB 不需要保活

    def test_model_and_hub_expose_report_mode(self):
        d = Device(index=0, kind=Kind.PLAYSTATION, name="DS5", report_mode=REPORT_MODE_BT_SIMPLE)
        r = Reading(connected=True, report_mode=REPORT_MODE_BT_SIMPLE)
        self.assertEqual(d.as_dict()["report_mode"], REPORT_MODE_BT_SIMPLE)
        self.assertEqual(r.as_dict()["report_mode"], REPORT_MODE_BT_SIMPLE)
        self.assertEqual(Hub().snapshot()["report_mode"], "")

    def test_daemon_publishes_report_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(path=Path(tmp) / "bindings.json")
            hub = Hub()
            daemon = Daemon(hub=hub, fps=60, store=store)
            dev = Device(
                index=0, kind=Kind.PLAYSTATION, name="DS5", vid=SONY_VID,
                pid=self.PID, path="fake", native_hid=True,
                report_mode=REPORT_MODE_BT_SIMPLE,
            )
            daemon.devices = [dev]
            daemon._selected_device_id = dev.device_id
            reading = Reading(
                connected=True, data_ok=True, frames=12, last_report_id="0x01",
                report_mode=REPORT_MODE_BT_SIMPLE, kind=Kind.PLAYSTATION,
            )
            daemon.manager.read = lambda _d: reading
            daemon.sink.apply_actions = lambda **_kw: True
            daemon.sink.release_all = lambda: None
            daemon.step(0.016)
            self.assertEqual(hub.snapshot()["report_mode"], REPORT_MODE_BT_SIMPLE)

    def test_ui_shows_report_mode_diagnostics(self):
        html = workbench_source()
        for token in (
            "diagReportMode", "蓝牙简化报告", "蓝牙简化 · 已尝试恢复",
            "report_mode === \"bt-simple\"", "零强度保活包",
        ):
            self.assertIn(token, html)


class DualSenseAutoShowMouseTests(unittest.TestCase):
    """DualSense 专属优化：切到触控板鼠标模式自动显现光标，其它手柄不受影响。"""

    PID = sorted(DUALSENSE_PIDS)[0]

    def _daemon(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = BindingStore(path=Path(tmp.name) / "bindings.json")
        config_store = ConfigStore(path=Path(tmp.name) / "config.json")
        return Daemon(hub=Hub(), fps=60, store=store, config_store=config_store)

    def _device(self, kind, *, vid=0, pid=0, native_hid=False):
        return Device(
            index=0, kind=kind, name="test", vid=vid, pid=pid,
            path="fake" if native_hid else "", native_hid=native_hid,
        )

    def test_config_default_on_and_switch_still_works(self):
        cfg = EngineConfig()
        self.assertTrue(cfg.auto_alt_mouse_mode)
        self.assertTrue(cfg.as_dict()["auto_alt_mouse_mode"])
        self.assertTrue(Hub().snapshot()["config"]["auto_alt_mouse_mode"])
        # 「保留自动显现鼠标功能」：开关本身仍存在，且可以手动关闭。
        self.assertFalse(cfg.update({"auto_alt_mouse_mode": False})["auto_alt_mouse_mode"])

    def test_r3_toggles_global_mouse_mode(self):
        self.assertEqual(DEFAULT_BINDINGS.get("show_mouse"), "r3")
        self.assertEqual(ACTIONS_BY_ID["show_mouse"].output, "")
        self.assertEqual(ACTIONS_BY_ID["show_mouse"].mode, "tap")
        daemon = self._daemon()
        daemon.devices = [self._device(Kind.XBOX)]
        daemon.engine.config.menu_navigation = False
        daemon.manager.read = mock.Mock(return_value=Reading(connected=True))
        daemon.sink = mock.Mock(active=True, last_send_ok=True)
        r3 = frozenset({Button.R3})
        with mock.patch("gamepad.daemon.time.monotonic") as clock:
            clock.return_value = 40.0
            daemon.manager.read.return_value = Reading(connected=True, pressed=r3)
            daemon.step(0.01)
            self.assertTrue(daemon._mouse_mode)
            out = daemon.sink.apply_actions.call_args.kwargs
            self.assertTrue(out["hold_alt_override"])
            # 再按一次退出，Alt 不再下发。
            daemon.manager.read.return_value = Reading(connected=True)
            daemon.step(0.01)
            daemon.manager.read.return_value = Reading(connected=True, pressed=r3)
            daemon.step(0.01)
            self.assertFalse(daemon._mouse_mode)
            out = daemon.sink.apply_actions.call_args.kwargs
            self.assertFalse(out["hold_alt_override"])

    def test_hold_only_for_dualsense_mouse_mode(self):
        daemon = self._daemon()
        dualsense = self._device(
            Kind.PLAYSTATION, vid=SONY_VID, pid=self.PID, native_hid=True
        )
        ds4 = self._device(
            Kind.PLAYSTATION, vid=SONY_VID, pid=0x09CC, native_hid=True
        )
        switch_pro = self._device(
            Kind.SWITCH, vid=0x057E, pid=0x2009, native_hid=True
        )
        xbox = self._device(Kind.XBOX)
        virtual_xinput = self._device(
            Kind.PLAYSTATION, vid=SONY_VID, pid=self.PID, native_hid=False
        )

        self.assertTrue(daemon._auto_show_mouse_hold(dualsense, "mouse"))
        self.assertFalse(daemon._auto_show_mouse_hold(dualsense, "gesture"))
        for dev in (ds4, switch_pro, xbox, virtual_xinput, None):
            self.assertFalse(daemon._auto_show_mouse_hold(dev, "mouse"))

        # 手动关闭开关后，DualSense 也不再自动显现。
        daemon.engine.config.update({"auto_alt_mouse_mode": False})
        self.assertFalse(daemon._auto_show_mouse_hold(dualsense, "mouse"))

    def test_step_passes_hold_alt_override_only_for_dualsense(self):
        daemon = self._daemon()
        daemon._maybe_switch_xinput_slot = lambda *_a: False
        daemon.touchpad.set_mode("mouse")
        seen: list[dict] = []
        daemon.sink.apply_actions = lambda **kw: seen.append(kw) or True
        daemon.sink.release_all = lambda: None

        dualsense = self._device(
            Kind.PLAYSTATION, vid=SONY_VID, pid=self.PID, native_hid=True
        )
        daemon.devices = [dualsense]
        daemon._selected_device_id = dualsense.device_id
        daemon.manager.read = lambda _d: Reading(
            connected=True, kind=Kind.PLAYSTATION, data_ok=True, frames=20
        )
        daemon.step(0.016)
        self.assertTrue(seen)
        self.assertTrue(seen[-1]["hold_alt_override"])

        xbox = self._device(Kind.XBOX)
        daemon.devices = [xbox]
        daemon._selected_device_id = xbox.device_id
        daemon.manager.read = lambda _d: Reading(
            connected=True, kind=Kind.XBOX, data_ok=True, frames=20
        )
        seen.clear()
        daemon.step(0.016)
        self.assertTrue(seen)
        self.assertFalse(seen[-1]["hold_alt_override"])

    def test_ui_defaults_and_wording(self):
        html = workbench_source()
        for token in (
            "auto_alt_mouse_mode: true",
            'id="cfgAutoAlt" checked',
            "仅 DualSense",
            "自动显现光标",
            'id:"show_mouse"',
            'default_chord:"r3"',
        ):
            self.assertIn(token, html)


class FramePacingHighResTimerTests(unittest.TestCase):
    """P0-1：Windows 高精度计时器，避免 120Hz sleep 被 15.6ms 粒度量化成 ~64Hz。"""

    def setUp(self):
        import gamepad.daemon as daemon_mod
        self.dm = daemon_mod

    def _fake_winmm(self, begin_result=0):
        dll = mock.MagicMock()
        dll.timeBeginPeriod.return_value = begin_result
        dll.timeEndPeriod.return_value = 0
        return dll

    def test_windows_enables_and_restores_paired(self):
        dll = self._fake_winmm()
        with mock.patch.object(self.dm, "sys", mock.Mock(platform="win32")), \
             mock.patch.object(self.dm.ctypes, "WinDLL", return_value=dll):
            with self.dm._high_res_timer() as enabled:
                self.assertTrue(enabled)
                dll.timeBeginPeriod.assert_called_once_with(1)
                dll.timeEndPeriod.assert_not_called()
            dll.timeEndPeriod.assert_called_once_with(1)

    def test_begin_failure_never_calls_end(self):
        dll = self._fake_winmm(begin_result=11)
        with mock.patch.object(self.dm, "sys", mock.Mock(platform="win32")), \
             mock.patch.object(self.dm.ctypes, "WinDLL", return_value=dll):
            with self.dm._high_res_timer() as enabled:
                self.assertFalse(enabled)
            dll.timeEndPeriod.assert_not_called()

    def test_non_windows_is_noop(self):
        with mock.patch.object(self.dm, "sys", mock.Mock(platform="linux")), \
             mock.patch.object(self.dm.ctypes, "WinDLL") as loader:
            with self.dm._high_res_timer() as enabled:
                self.assertFalse(enabled)
            loader.assert_not_called()

    def test_dll_load_failure_is_noop(self):
        with mock.patch.object(self.dm, "sys", mock.Mock(platform="win32")), \
             mock.patch.object(self.dm.ctypes, "WinDLL", side_effect=OSError("no winmm")):
            with self.dm._high_res_timer() as enabled:
                self.assertFalse(enabled)

    def test_exception_still_restores_timer(self):
        dll = self._fake_winmm()
        with mock.patch.object(self.dm, "sys", mock.Mock(platform="win32")), \
             mock.patch.object(self.dm.ctypes, "WinDLL", return_value=dll):
            with self.assertRaises(RuntimeError):
                with self.dm._high_res_timer():
                    raise RuntimeError("boom")
            dll.timeEndPeriod.assert_called_once_with(1)

    def test_run_enters_and_exits_high_res_timer(self):
        calls = []

        @contextlib.contextmanager
        def fake_timer():
            calls.append("enter")
            try:
                yield True
            finally:
                calls.append("exit")

        daemon = Daemon(hub=Hub(), fps=120)
        daemon.manager.close = lambda: None
        daemon._clear_input_state_locked = lambda: None
        daemon.hub.publish = lambda **kw: None
        stop_ev = threading.Event()
        stop_ev.set()
        with mock.patch("gamepad.daemon._high_res_timer", fake_timer):
            daemon.run(stop=stop_ev)
        self.assertEqual(calls, ["enter", "exit"])

    def test_frame_pacing_scope_p0_1_p0_2_p1_2(self):
        """P0-1 高精度计时器 + P0-2 绝对截止节拍 + P1-2 后台监控均已落地。"""
        src = (ROOT / "gamepad" / "daemon.py").read_text(encoding="utf-8")
        for token in (
            "def _high_res_timer():",
            "timeBeginPeriod(",
            "timeEndPeriod(",
            "with _high_res_timer():",
            "next_tick += self.interval",
            "sleep_for = next_tick - time.monotonic()",
            "time.sleep(sleep_for - 0.0005)",
            "def _background_monitor(",
            "list_hid_pads()",
            "scan(pads=pads)",
            "if not self._bg_monitor_active:",
        ):
            self.assertIn(token, src)
        # 裸 sleep(interval) 已被按截止时间补眠取代。
        self.assertNotIn("time.sleep(self.interval)", src)


class FramePacingP0_2AndP1_2Tests(unittest.TestCase):
    """P0-2 绝对截止节拍 + P1-2 慢速枚举移出主循环。"""

    def test_scan_with_pads_skips_slow_enumeration(self):
        """GamepadManager.scan(pads=...) 必须跳过锁内的 SetupAPI 全量枚举。"""
        from gamepad import devices as devices_mod
        mgr = GamepadManager(xinput=mock.MagicMock(), winmm=mock.MagicMock())
        mgr.winmm.available = False
        pads = [{"path": "fake"}]
        with mock.patch.object(devices_mod, "list_hid_pads") as enum, \
             mock.patch.object(devices_mod, "discover", return_value=[]) as disc:
            mgr.scan(pads=pads)
            enum.assert_not_called()
            self.assertEqual(disc.call_args.kwargs.get("hid_pads"), pads)
            mgr.scan()
            enum.assert_called_once()

    def test_rescan_passes_pads_to_manager(self):
        daemon = Daemon(hub=Hub(), fps=120)
        pads = [{"path": "fake"}]
        daemon.manager.scan = mock.MagicMock(return_value=[])
        daemon._rescan(time.monotonic(), pads=pads)
        daemon.manager.scan.assert_called_once_with(pads=pads)

    def test_background_monitor_enumerates_outside_lock(self):
        import gamepad.daemon as daemon_mod
        daemon = Daemon(hub=Hub(), fps=120)
        stop = threading.Event()
        enum_calls, scan_calls, status_calls = [], [], []

        def fake_enum():
            enum_calls.append(True)
            owned = getattr(daemon._op_lock, "_is_owned", None)
            if owned is not None:
                self.assertFalse(owned(), "SetupAPI 枚举必须在 _op_lock 外执行")
            return [{"path": "fake"}]

        def fake_scan(pads=None):
            scan_calls.append(pads)
            owned = getattr(daemon._op_lock, "_is_owned", None)
            if owned is not None:
                self.assertTrue(owned(), "应用扫描结果必须在 _op_lock 内")
            return []

        def fake_status():
            status_calls.append(True)
            stop.set()  # 跑完一轮即退出
            return {"game_running": False}

        daemon.manager.scan = fake_scan
        with mock.patch.object(daemon_mod, "list_hid_pads", side_effect=fake_enum), \
             mock.patch.object(daemon_mod, "game_status", side_effect=fake_status):
            daemon._background_monitor(stop)

        self.assertEqual(len(enum_calls), 1)
        self.assertEqual(scan_calls, [[{"path": "fake"}]])
        self.assertEqual(len(status_calls), 1)
        self.assertFalse(daemon._bg_monitor_active)

    def test_refresh_game_status_cache_and_fallback(self):
        import gamepad.daemon as daemon_mod
        daemon = Daemon(hub=Hub(), fps=120)
        daemon._cached_game_status = {"marker": 1}
        daemon._bg_monitor_active = True
        with mock.patch.object(daemon_mod, "game_status") as gs:
            self.assertEqual(daemon._refresh_game_status(time.monotonic() + 100)["marker"], 1)
            gs.assert_not_called()

        daemon._bg_monitor_active = False
        daemon._status_at = 0.0
        with mock.patch.object(daemon_mod, "game_status", return_value={"marker": 2}) as gs:
            a = daemon._refresh_game_status(time.monotonic())
            b = daemon._refresh_game_status(time.monotonic())
            self.assertEqual(gs.call_count, 1)  # 0.35s 节流仍生效
        self.assertEqual(a["marker"], 2)
        self.assertEqual(b["marker"], 2)

    def test_absolute_deadline_compensates_frame_work(self):
        """可控时钟：每帧 3ms 处理耗时被 sleep 补偿，帧周期稳定在 interval。"""
        import gamepad.daemon as daemon_mod
        daemon = Daemon(hub=Hub(), fps=120)
        clock = {"t": 100.0}
        sleeps, frame_starts, monitor_calls = [], [], []

        class FakeTime:
            @staticmethod
            def monotonic():
                return clock["t"]

            @staticmethod
            def sleep(duration):
                sleeps.append(duration)
                clock["t"] += max(0.0, duration)

            @staticmethod
            def time():
                return clock["t"]

        def fake_monitor(stop_ev):
            monitor_calls.append("enter")
            try:
                stop_ev.wait(timeout=0.05)
            finally:
                monitor_calls.append("exit")

        daemon._background_monitor = fake_monitor
        daemon._hotkey = lambda: None
        daemon.manager.close = lambda: None
        daemon._clear_input_state_locked = lambda: None
        daemon.hub.publish = lambda **kw: None
        stop = threading.Event()
        frames = [0]

        def fake_step(dt):
            frame_starts.append(clock["t"])
            frames[0] += 1
            clock["t"] += 0.003  # 每帧 3ms 处理耗时
            if frames[0] >= 5:
                stop.set()

        daemon.step = fake_step

        with mock.patch.object(daemon_mod, "time", FakeTime), \
             mock.patch.object(daemon_mod, "_high_res_timer", contextlib.nullcontext):
            daemon.run(stop=stop)

        self.assertGreaterEqual(len(frame_starts), 5)
        gaps = [b - a for a, b in zip(frame_starts, frame_starts[1:])]
        for gap in gaps[1:]:
            self.assertAlmostEqual(gap, daemon.interval, delta=0.0005)
        # 裸 sleep(interval) 会是 interval + 3ms ≈ 11.33ms；补偿后 sleep 明显更短。
        self.assertTrue(sleeps)
        self.assertTrue(all(s < daemon.interval for s in sleeps))
        self.assertLess(gaps[-1], daemon.interval + 0.0005)
        self.assertEqual(monitor_calls, ["enter", "exit"])


class FrameDeltaAndLookQuantizationTests(unittest.TestCase):
    """P1-1 单帧 dt 上限 + P2 视角位移量化的回归测试。"""

    # ---------- P1-1 ----------
    @staticmethod
    def _run_with_clock(bumps):
        """用可控时钟跑 run()，bumps={帧号: 帧尾额外推进的秒数}。"""
        import gamepad.daemon as daemon_mod
        daemon = Daemon(hub=Hub(), fps=120)
        clock = {"t": 100.0}

        class FakeTime:
            @staticmethod
            def monotonic():
                return clock["t"]

            @staticmethod
            def sleep(duration):
                clock["t"] += max(0.0, duration)

            @staticmethod
            def time():
                return clock["t"]

        daemon._background_monitor = lambda stop_ev: None
        daemon._hotkey = lambda: None
        daemon.manager.close = lambda: None
        daemon._clear_input_state_locked = lambda: None
        daemon.hub.publish = lambda **kw: None
        stop = threading.Event()
        dts = []
        frames = [0]

        def fake_step(dt):
            dts.append(dt)
            frames[0] += 1
            if frames[0] in bumps:
                clock["t"] += bumps[frames[0]]
            if frames[0] >= 6:
                stop.set()

        daemon.step = fake_step
        with mock.patch.object(daemon_mod, "time", FakeTime), \
             mock.patch.object(daemon_mod, "_high_res_timer", contextlib.nullcontext):
            daemon.run(stop=stop)
        return daemon, dts

    def test_p1_1_dt_cap_is_two_frames(self):
        import gamepad.daemon as daemon_mod
        src = (ROOT / "gamepad" / "daemon.py").read_text(encoding="utf-8")
        self.assertEqual(daemon_mod.MAX_DT_FRAMES, 2.0)
        self.assertIn("MAX_DT_FRAMES = 2.0", src)
        self.assertIn("min(self.interval * MAX_DT_FRAMES, max(0.0, now - last))", src)
        self.assertNotIn("min(0.05, now - last)", src)

    def test_p1_1_long_stall_does_not_inject_50ms(self):
        _, dts = self._run_with_clock({3: 0.5})
        self.assertGreaterEqual(len(dts), 5)
        self.assertAlmostEqual(dts[3], 2.0 / 120, delta=0.0005)
        self.assertLess(dts[3], 0.05)
        self.assertGreater(dts[3], 0.0)

    def test_p1_1_clock_rollback_never_negative_or_huge(self):
        import gamepad.daemon as daemon_mod
        _, dts = self._run_with_clock({3: -0.2})
        self.assertGreaterEqual(len(dts), 5)
        cap = 2.0 / 120
        # P0-2 的绝对截止节拍会把回拨的补眠追回来，dt 通常是正常帧长；
        # 关键是既不会出现负 dt，也不会灌入 cap 之外的位移。
        self.assertGreaterEqual(dts[3], 0.0)
        self.assertLessEqual(dts[3], cap + 0.001)
        # max(0.0, ...) 对真正的负增量兜底
        dt_expr = min((1 / 120) * daemon_mod.MAX_DT_FRAMES, max(0.0, 100.0 - 100.2))
        self.assertEqual(dt_expr, 0.0)

    def test_p1_1_normal_frame_dt_preserved(self):
        _, dts = self._run_with_clock({})
        self.assertGreaterEqual(len(dts), 5)
        for dt in dts[1:3]:
            self.assertAlmostEqual(dt, 1 / 120, delta=0.001)

    def test_p1_1_cap_cuts_single_frame_displacement_by_two_thirds(self):
        from gamepad.sink import LOOK_SPEED
        old = LOOK_SPEED * 0.05          # 旧：50ms 一帧灌 75px
        new = LOOK_SPEED * (2.0 / 120)  # 新：2 帧 ≈ 25px
        self.assertEqual(old, 75.0)
        self.assertEqual(new, 25.0)
        self.assertLess(new, old / 2)

    # ---------- P2 ----------
    @staticmethod
    def _series(deltas, *, phase0=0.0):
        from gamepad.sink import LOOK_SPEED
        dt = 1 / 120
        sink = InputSink()
        sink._dither_phase = phase0
        events = []
        frame = [0]
        sink._move = lambda dx, dy: events.append((frame[0], dx, dy))
        t = 1.0
        for d in deltas:
            sink.apply_actions(
                move_x=0, move_y=0, look_x=d / (LOOK_SPEED * dt), look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=t, dt=dt,
            )
            t += dt
            frame[0] += 1
        return sink, events

    def test_p2_average_speed_strictly_conserved(self):
        n = 1200
        _, events = self._series([0.3] * n)
        total = sum(dx for _, dx, _ in events)
        self.assertAlmostEqual(total, n * 0.3, delta=2.0)

    def test_p2_dither_breaks_regular_staircase(self):
        _, events = self._series([0.3] * 1200)
        idx = [i for i, _, _ in events]
        gaps = [b - a for a, b in zip(idx, idx[1:])]
        # 旧 int() 逻辑只有 {3, 4} 两种固定间隔；抖动后间隔被打散。
        self.assertGreaterEqual(len(set(gaps)), 3)
        self.assertEqual(min(gaps), 1)

    def test_p2_no_drift_after_release(self):
        _, events = self._series([0.3] * 5 + [0.0] * 30)
        self.assertEqual([e for e in events if e[0] >= 5], [])

    def test_p2_direction_flip_responds_on_first_frame(self):
        from gamepad.sink import LOOK_SPEED
        dt = 1 / 120
        sink = InputSink()
        sent = []
        sink._move = lambda dx, dy: sent.append((dx, dy))

        def frame(d, t):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=d / (LOOK_SPEED * dt), look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=t, dt=dt,
            )

        frame(0.4, 1.0)
        self.assertGreater(sink._carry_x, 0.0)  # 留下 +0.4px 残余
        frame(-0.9, 1.01)
        self.assertTrue(sent)
        self.assertLess(sent[-1][0], 0)  # 首帧即向新方向发位移，无迟滞

    def test_p2_large_delta_unchanged(self):
        _, events = self._series([12.5] * 20)
        self.assertEqual(sum(dx for _, dx, _ in events), 250)
        self.assertEqual(set(dx for _, dx, _ in events), {12, 13})

    def test_p2_is_deterministic_without_random(self):
        _, a = self._series([0.37] * 200)
        _, b = self._series([0.37] * 200)
        self.assertEqual(a, b)
        src = (ROOT / "gamepad" / "sink.py").read_text(encoding="utf-8")
        self.assertIn("_DITHER_STEP", src)
        self.assertNotIn("import random", src)
        self.assertNotIn("random.random", src)

    def test_p2_quantize_axis_boundaries(self):
        from gamepad.sink import _quantize_axis
        self.assertEqual(_quantize_axis(0.0, 1.0, 0.5), 0)
        self.assertEqual(_quantize_axis(0.4, 1.0, 0.5), 0)
        self.assertEqual(_quantize_axis(0.5, 1.0, 0.5), 1)
        self.assertEqual(_quantize_axis(1.4, 1.0, 0.5), 1)
        # 与输入方向异号时不产生反向脉冲
        self.assertEqual(_quantize_axis(-0.4, 1.0, 0.5), 0)
        # 同向负位移正常发送
        self.assertEqual(_quantize_axis(-0.9, -1.0, 0.5), -1)

    def test_p2_xy_use_independent_dither_phases(self):
        from gamepad.sink import LOOK_SPEED
        src = (ROOT / "gamepad" / "sink.py").read_text(encoding="utf-8")
        self.assertIn("(self._dither_phase + 0.5) % 1.0", src)
        dt = 1 / 120
        sink = InputSink()
        events = []
        frame = [0]
        sink._move = lambda dx, dy: events.append((frame[0], dx, dy))
        t = 1.0
        for _ in range(200):
            sink.apply_actions(
                move_x=0, move_y=0,
                look_x=0.3 / (LOOK_SPEED * dt), look_y=0.3 / (LOOK_SPEED * dt),
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=t, dt=dt,
            )
            t += dt
            frame[0] += 1
        only_one_axis = [e for e in events if bool(e[1]) != bool(e[2])]
        self.assertTrue(only_one_axis)

    def test_p2_release_all_resets_dither_state(self):
        sink = InputSink()
        sink._move = lambda dx, dy: None
        sink._dither_phase = 0.42
        sink._last_delta_x = 1.0
        sink._last_delta_y = -1.0
        sink._carry_x = 0.7
        sink._carry_y = -0.3
        sink.release_all()
        self.assertEqual(sink._dither_phase, 0.0)
        self.assertEqual(sink._last_delta_x, 0.0)
        self.assertEqual(sink._last_delta_y, 0.0)
        self.assertEqual((sink._carry_x, sink._carry_y), (0.0, 0.0))


class SupplementSevenActionsTests(unittest.TestCase):
    """实机补充 7 项键位：动作定义、虚拟键码、默认单键/叠加与防误触。"""

    NEW_ACTIONS = {
        "activity_center": ("F2", "start", "menu"),
        "star_sea": ("F3", "r1", "menu"),
        "planet_build": ("K", "north", "menu"),
        "precision_plant": ("T", "dpad_left", "menu"),
        "dig_soil": ("1", "l1+west", "core"),
        "sow_seed": ("2", "l1+south", "core"),
        "water_crop": ("3", "l1+east", "core"),
    }

    def _frame(self, sink, tapped=(), now=1.0):
        sink._key = lambda vk, down: True
        sink._mouse_button = lambda which, down: True
        sink._move = lambda dx, dy: None
        return sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset(), tapped_actions=frozenset(tapped),
            allow_any_window=True, now=now,
        )

    def test_specs_and_vk_codes(self):
        from gamepad import sink as sm
        for action_id, (output, chord, group) in self.NEW_ACTIONS.items():
            with self.subTest(action=action_id):
                spec = ACTIONS_BY_ID[action_id]
                self.assertEqual(spec.output, output)
                self.assertIn(output, sm.VK, "output 必须在 sink.VK 中，否则动作不会发出按键")
                self.assertEqual(spec.mode, "tap")
                self.assertEqual(spec.group, group)
                self.assertEqual(DEFAULT_BINDINGS[action_id], chord)
        self.assertEqual(sm.VK["F2"], 0x71)
        self.assertEqual(sm.VK["F3"], 0x72)
        self.assertEqual(sm.VK["K"], 0x4B)
        self.assertEqual(sm.VK["T"], 0x54)
        self.assertEqual((sm.VK["1"], sm.VK["2"], sm.VK["3"]), (0x31, 0x32, 0x33))

    def test_validation_accepts_new_chords(self):
        from gamepad.bindings import validate_bindings
        self.assertIsNone(validate_bindings(DEFAULT_BINDINGS))

    def test_panels_use_single_keys_no_menu_back_combos(self):
        # 四个补充面板全部落在单键上，且没有任何 Menu(start)/Back 组合键。
        for action_id in ("activity_center", "star_sea", "planet_build", "precision_plant"):
            chord = DEFAULT_BINDINGS[action_id]
            self.assertNotIn("+", chord)
            self.assertNotIn("start+", chord)
            self.assertNotIn("back+", chord)
        # Menu 单键触发活动中心，不再触发手机
        resolver = ChordResolver()
        f = resolver.step(frozenset({Button.START}), DEFAULT_BINDINGS)
        self.assertIn("activity_center", f.tapped_actions)
        self.assertNotIn("phone", f.tapped_actions)
        # Menu 不是修饰键：Menu + 十字键上时两个单键各自触发，不产生 Menu 组合
        resolver.step(frozenset(), DEFAULT_BINDINGS)
        f2 = resolver.step(frozenset({Button.START, Button.DPAD_UP}), DEFAULT_BINDINGS)
        self.assertIn("activity_center", f2.tapped_actions)
        # map 与长按表情共用 ↑，短按改在松开帧触发
        self.assertNotIn("map", f2.tapped_actions)
        f2b = resolver.step(frozenset(), DEFAULT_BINDINGS)
        self.assertIn("map", f2b.tapped_actions)
        self.assertNotIn("emote", f2b.held_actions)

    def test_short_b_clicks_scene_button_long_b_opens_phone(self):
        from gamepad.bindings import LONG_PRESS_SECONDS
        # v4 默认：短按 B = Esc(close_ui)，长按 B = 场景按钮(context_exit)，phone 留作独立可绑定动作。
        self.assertEqual(DEFAULT_BINDINGS["close_ui"], "east")
        self.assertEqual(DEFAULT_BINDINGS["context_exit"], "east")
        self.assertEqual(DEFAULT_BINDINGS["phone"], "")
        self.assertEqual(ACTIONS_BY_ID["close_ui"].mode, "tap")
        self.assertEqual(ACTIONS_BY_ID["context_exit"].mode, "long")

        short = ChordResolver()
        short.step(frozenset({Button.EAST}), DEFAULT_BINDINGS, now=0.0)
        f_short = short.step(frozenset(), DEFAULT_BINDINGS, now=0.1)
        self.assertIn("close_ui", f_short.tapped_actions)
        self.assertNotIn("context_exit", f_short.held_actions)
        self.assertNotIn("context_exit", f_short.tapped_actions)

        long_press = ChordResolver()
        long_press.step(frozenset({Button.EAST}), DEFAULT_BINDINGS, now=0.0)
        f_long = long_press.step(
            frozenset({Button.EAST}), DEFAULT_BINDINGS,
            now=LONG_PRESS_SECONDS + 0.02,
        )
        self.assertIn("context_exit", f_long.held_actions)
        self.assertNotIn("close_ui", f_long.tapped_actions)

    def test_context_button_click_targets_game_window(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        moves: list[tuple[int, int]] = []
        sink._mouse_button = lambda which, down: True
        sink._move_absolute = lambda x, y: moves.append((x, y)) or True
        bounds = (100, 50, 1020, 650)
        expected_x, expected_y = sm.resolve_context_button_pos(bounds)
        with mock.patch.object(sm, "foreground_game_client", return_value=bounds), \
                mock.patch.object(sink, "cursor_visible", return_value=True), \
                mock.patch.object(sm, "cursor_pos", return_value=(expected_x, expected_y)):
            self._frame(sink, tapped=("context_exit",), now=1.0)
        self.assertEqual(moves, [(expected_x, expected_y)])
        # 同一帧内 click 队列已被消费，左键应处于按下等待释放的脉冲状态。
        self.assertTrue(sink._left)
        self.assertGreater(sink._left_pulse_until, 1.0)

    def test_rb_single_press_opens_star_sea(self):
        # 短按 RB 松开 -> F3；按住 RB 参与滚轮组合后松开不得补发 F3。
        resolver = ChordResolver()
        resolver.step(frozenset({Button.R1}), DEFAULT_BINDINGS)
        f = resolver.step(frozenset(), DEFAULT_BINDINGS)
        self.assertIn("star_sea", f.tapped_actions)
        r2 = ChordResolver()
        r2.step(frozenset({Button.R1, Button.DPAD_UP}), DEFAULT_BINDINGS)
        f2 = r2.step(frozenset(), DEFAULT_BINDINGS)
        self.assertNotIn("star_sea", f2.tapped_actions)

    def test_dpad_left_is_precision_plant_and_dpad_down_is_meal(self):
        # T 移到 ←；↓ 绑回 Z(hold)，短按/长按由游戏区分餐食与背包加餐。
        # ← 现在与长按 build_toggle 共用，短按改为松开帧触发（与十字键↑同理）。
        self.assertEqual(DEFAULT_BINDINGS["precision_plant"], "dpad_left")
        self.assertEqual(DEFAULT_BINDINGS["meal"], "dpad_down")
        resolver = ChordResolver()
        resolver.step(frozenset({Button.DPAD_LEFT}), DEFAULT_BINDINGS, now=0.0)
        f = resolver.step(frozenset(), DEFAULT_BINDINGS, now=0.1)
        self.assertIn("precision_plant", f.tapped_actions)
        self.assertNotIn("emote", f.held_actions)
        resolver.step(frozenset(), DEFAULT_BINDINGS)
        f2 = resolver.step(frozenset({Button.DPAD_DOWN}), DEFAULT_BINDINGS)
        self.assertIn("meal", f2.held_actions)
        self.assertNotIn("precision_plant", f2.tapped_actions)

    def test_lb_face_chords_do_not_leak_single_keys(self):
        f = ChordResolver().step(frozenset({Button.L1, Button.SOUTH}), DEFAULT_BINDINGS)
        self.assertIn("sow_seed", f.tapped_actions)
        self.assertNotIn("interact", f.held_actions)
        self.assertNotIn("vault", f.held_actions)
        self.assertNotIn("confirm_click", f.tapped_actions)
        self.assertNotIn("sprint", f.tapped_actions)
        f2 = ChordResolver().step(frozenset({Button.L1, Button.WEST}), DEFAULT_BINDINGS)
        self.assertIn("dig_soil", f2.tapped_actions)
        self.assertNotIn("bag", f2.tapped_actions)
        f3 = ChordResolver().step(frozenset({Button.L1, Button.EAST}), DEFAULT_BINDINGS)
        self.assertIn("water_crop", f3.tapped_actions)
        self.assertNotIn("close_ui", f3.tapped_actions)
        self.assertNotIn("phone", f3.tapped_actions)

    def test_rb_x_opens_bag_without_leaking_planting_star_sea(self):
        # 精准种植底部背包=游戏 E；X 单键在 LB+X 挖土时被占用，
        # 追加 RB+X 作为等价键，且不误触 RB 单键的星海唤舟。
        self.assertEqual(DEFAULT_BINDINGS["bag"], "west|r1+west")
        f = ChordResolver().step(
            frozenset({Button.R1, Button.WEST}), DEFAULT_BINDINGS, now=0.0
        )
        self.assertIn("bag", f.tapped_actions)
        self.assertNotIn("dig_soil", f.tapped_actions)
        self.assertNotIn("star_sea", f.tapped_actions)

    def test_lb_rb_x_only_opens_bag_in_both_modifier_orders(self):
        for first, second in ((Button.L1, Button.R1), (Button.R1, Button.L1)):
            with self.subTest(first=first.value, second=second.value):
                resolver = ChordResolver()
                resolver.step(frozenset({first}), DEFAULT_BINDINGS, now=0.0)
                resolver.step(frozenset({first, second}), DEFAULT_BINDINGS, now=0.01)
                f = resolver.step(
                    frozenset({first, second, Button.WEST}), DEFAULT_BINDINGS, now=0.02
                )
                self.assertIn("bag", f.tapped_actions)
                self.assertNotIn("dig_soil", f.tapped_actions)

    def test_rapid_undo_taps_are_independent_key_presses(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        events = []

        def key(vk, down):
            events.append((vk, down))
            return True

        sink._key = key
        sink._mouse_button = lambda which, down: True
        sink._move = lambda dx, dy: None
        z_vk = sm.VK["Z"]
        for t in (1.0, 1.03):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset({"build_undo"}),
                allow_any_window=True, now=t,
            )
        for t in (1.06, 1.09, 1.14):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                allow_any_window=True, now=t,
            )
        self.assertEqual(events.count((z_vk, True)), 2)
        self.assertEqual(events.count((z_vk, False)), 2)
        # 每组按下都必须在上一组松开之后。
        first_up = events.index((z_vk, False))
        second_down = events.index((z_vk, True), first_up + 1)
        self.assertGreater(second_down, first_up)

    def test_each_planting_action_is_exclusive(self):
        for action_id, face in (("dig_soil", Button.WEST),
                                ("sow_seed", Button.SOUTH),
                                ("water_crop", Button.EAST)):
            with self.subTest(action=action_id):
                resolver = ChordResolver()
                f = resolver.step(frozenset({Button.L1, face}), DEFAULT_BINDINGS)
                self.assertIn(action_id, f.tapped_actions)
                self.assertEqual(
                    len([a for a in f.tapped_actions if a in self.NEW_ACTIONS]), 1
                )

    def test_sink_emits_supplement_keys(self):
        from gamepad import sink as sm
        for action_id, (output, _, _) in self.NEW_ACTIONS.items():
            with self.subTest(action=action_id):
                sink = sm.InputSink()
                self._frame(sink, tapped=(action_id,), now=1.0)
                self.assertIn(sm.VK[output], sink._key_pulse_until)


class LongPressActionsTests(unittest.TestCase):
    """十字键↑ 短按地图 / 长按表情；↓ 按住 Z（短按餐食、长按背包加餐）。"""

    def test_short_press_up_opens_map_and_never_emote(self):
        from gamepad.bindings import LONG_PRESS_SECONDS
        r = ChordResolver()
        down = r.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS, now=1.0)
        self.assertNotIn("map", down.tapped_actions)
        self.assertNotIn("emote", down.held_actions)
        mid = r.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS,
                     now=1.0 + LONG_PRESS_SECONDS - 0.05)
        self.assertNotIn("emote", mid.held_actions)
        up = r.step(frozenset(), DEFAULT_BINDINGS,
                    now=1.0 + LONG_PRESS_SECONDS - 0.02)
        self.assertIn("map", up.tapped_actions)
        self.assertNotIn("emote", up.held_actions)

    def test_long_press_up_holds_emote_and_skips_map(self):
        from gamepad.bindings import LONG_PRESS_SECONDS
        r = ChordResolver()
        r.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS, now=1.0)
        hold = r.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS,
                      now=1.0 + LONG_PRESS_SECONDS + 0.01)
        self.assertIn("emote", hold.held_actions)
        self.assertNotIn("map", hold.tapped_actions)
        keep = r.step(frozenset({Button.DPAD_UP}), DEFAULT_BINDINGS,
                      now=1.0 + LONG_PRESS_SECONDS + 0.2)
        self.assertIn("emote", keep.held_actions)
        up = r.step(frozenset(), DEFAULT_BINDINGS,
                    now=1.0 + LONG_PRESS_SECONDS + 0.3)
        self.assertNotIn("map", up.tapped_actions)
        self.assertNotIn("emote", up.held_actions)

    def test_combo_on_dpad_up_suppresses_short_and_long(self):
        from gamepad.bindings import LONG_PRESS_SECONDS
        # L1+↑ = 星湾：长按也不得冒出表情，松开也不得补发地图。
        r = ChordResolver()
        f = r.step(frozenset({Button.L1, Button.DPAD_UP}), DEFAULT_BINDINGS, now=1.0)
        self.assertIn("starbay", f.tapped_actions)
        hold = r.step(frozenset({Button.L1, Button.DPAD_UP}), DEFAULT_BINDINGS,
                      now=1.0 + LONG_PRESS_SECONDS + 0.1)
        self.assertNotIn("emote", hold.held_actions)
        up = r.step(frozenset(), DEFAULT_BINDINGS,
                    now=1.0 + LONG_PRESS_SECONDS + 0.2)
        self.assertNotIn("map", up.tapped_actions)

    def test_sink_holds_Q_and_Z_while_long_actions_active(self):
        from gamepad import sink as sm
        self.assertIn("Q", sm.VK)
        self.assertIn("Z", sm.VK)
        sink = InputSink()
        sink._key = lambda vk, down: True
        sink._mouse_button = lambda which, down: True
        sink._move = lambda dx, dy: None
        sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset({"emote", "meal"}), tapped_actions=frozenset(),
            allow_any_window=True, now=1.0,
        )
        self.assertIn(sm.VK["Q"], sink._keys)
        self.assertIn(sm.VK["Z"], sink._keys)
        sink.apply_actions(
            move_x=0, move_y=0, look_x=0, look_y=0,
            held_actions=frozenset(), tapped_actions=frozenset(),
            allow_any_window=True, now=1.1,
        )
        self.assertNotIn(sm.VK["Q"], sink._keys)
        self.assertNotIn(sm.VK["Z"], sink._keys)


class Win32HelpersTests(unittest.TestCase):
    def test_helpers_never_raise(self):
        from gamepad.sink import InputSink
        sink = InputSink()
        self.assertIsInstance(sink.foreground_client_width(), int)
        self.assertIsInstance(sink.cursor_visible(), bool)


class ChordLongPressM2Tests(unittest.TestCase):
    """M2：组合键作为完整逻辑输入，长按必须按阈值触发而非刚按下就点按。"""

    def setUp(self):
        self.bindings = dict(DEFAULT_BINDINGS)
        self.bindings["emote"] = "l1+south"
        # 移除其它占用 l1+south 的动作，隔离测试
        for k in list(self.bindings):
            if k != "emote" and "l1+south" in self.bindings[k]:
                self.bindings[k] = ""

    def _step(self, r, pressed, t):
        return r.step(frozenset(pressed), self.bindings, now=t)

    def test_single_tap_and_single_long_unchanged(self):
        """单键点按/长按行为不受影响（需求10）。"""
        from gamepad.bindings import LONG_PRESS_SECONDS
        r = ChordResolver()
        # 单键点按：dpad_up 按下即触发 map（该键无 long 绑定时的既有语义）
        f = self._step(r, {Button.DPAD_UP}, 1.0)
        self.assertIn("map", f.tapped_actions)
        # 单键长按：emote 阈值后 held（用独立绑定）
        r2 = ChordResolver()
        b2 = dict(self.bindings); b2["emote"] = "dpad_up"
        r2.step(frozenset({Button.DPAD_UP}), b2, now=2.0)
        f2 = r2.step(frozenset({Button.DPAD_UP}), b2,
                     now=2.0 + LONG_PRESS_SECONDS + 0.05)
        self.assertIn("emote", f2.held_actions)

    def test_lb_a_press_does_not_fire_immediately(self):
        """组合刚按下不触发点按、也不提前长按。"""
        r = ChordResolver()
        self._step(r, {Button.L1}, 1.0)
        f = self._step(r, {Button.L1, Button.SOUTH}, 1.05)
        self.assertNotIn("emote", f.tapped_actions)
        self.assertNotIn("emote", f.held_actions)

    def test_lb_a_short_press_fires_tap_on_release(self):
        r = ChordResolver()
        self._step(r, {Button.L1}, 1.0)
        self._step(r, {Button.L1, Button.SOUTH}, 1.05)
        f = self._step(r, {Button.L1}, 1.10)
        self.assertIn("emote", f.tapped_actions)
        self.assertNotIn("emote", f.held_actions)

    def test_lb_a_long_press_fires_held_after_threshold(self):
        from gamepad.bindings import LONG_PRESS_SECONDS
        r = ChordResolver()
        self._step(r, {Button.L1}, 2.0)
        self._step(r, {Button.L1, Button.SOUTH}, 2.05)
        below = self._step(r, {Button.L1, Button.SOUTH},
                           2.05 + LONG_PRESS_SECONDS - 0.05)
        self.assertNotIn("emote", below.held_actions)
        above = self._step(r, {Button.L1, Button.SOUTH},
                           2.05 + LONG_PRESS_SECONDS + 0.05)
        self.assertIn("emote", above.held_actions)
        # 长按后松开不补点按
        rel = self._step(r, {Button.L1}, 3.0)
        self.assertNotIn("emote", rel.tapped_actions)

    def test_reversed_order_same_long_behavior(self):
        """先按 A 再按 LB，长按阈值从「两者都按下」起算。"""
        from gamepad.bindings import LONG_PRESS_SECONDS
        r = ChordResolver()
        self._step(r, {Button.SOUTH}, 4.0)
        self._step(r, {Button.L1, Button.SOUTH}, 4.05)
        below = self._step(r, {Button.L1, Button.SOUTH},
                           4.05 + LONG_PRESS_SECONDS - 0.05)
        self.assertNotIn("emote", below.held_actions)
        above = self._step(r, {Button.L1, Button.SOUTH},
                           4.05 + LONG_PRESS_SECONDS + 0.05)
        self.assertIn("emote", above.held_actions)

    def test_release_one_member_ends_chord(self):
        """组合中途释放成员 → 组合结束，不残留 long 状态。"""
        from gamepad.bindings import LONG_PRESS_SECONDS
        r = ChordResolver()
        self._step(r, {Button.L1}, 5.0)
        self._step(r, {Button.L1, Button.SOUTH}, 5.05)
        self._step(r, {Button.L1}, 5.10)  # 松开 A
        # 再次单独按 A（无 LB），不应触发 emote
        f = self._step(r, {Button.SOUTH}, 5.20)
        self.assertNotIn("emote", f.held_actions)
        self.assertNotIn("emote", f.tapped_actions)

    def test_two_consecutive_chord_presses(self):
        """连续两次短按组合键，每次各触发一次点按，不重复。"""
        r = ChordResolver()
        for base in (1.0, 2.0):
            self._step(r, {Button.L1}, base)
            self._step(r, {Button.L1, Button.SOUTH}, base + 0.05)
            rel = self._step(r, {Button.L1}, base + 0.10)
            self.assertEqual(
                [a for a in rel.tapped_actions if a == "emote"], ["emote"],
                "每次组合短按只补一次点按",
            )
            self._step(r, set(), base + 0.15)


class MixedDevicesM1Tests(unittest.TestCase):
    """M1：XInput 与 WinMM 混插时两种通道都要独立扫描。"""

    @staticmethod
    def _xinput(active_slots):
        class B:
            def state(self, index):
                return object() if index in active_slots else None
            def battery(self, index):
                return None
            def activity(self, index):
                return 1
        return B()

    @staticmethod
    def _winmm(active_slots):
        class B:
            available = True
            def probe(self, index):
                return object() if index in active_slots else None
        return B()

    def _scan(self, xinput_slots, winmm_slots, pads=None):
        from gamepad.devices import GamepadManager
        mgr = GamepadManager(
            xinput=self._xinput(xinput_slots), winmm=self._winmm(winmm_slots)
        )
        return mgr.scan(pads=pads or [])

    def test_only_xinput(self):
        devs = self._scan({0}, set())
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0].transport, "xinput")

    def test_only_winmm(self):
        devs = self._scan(set(), {0})
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0].transport, "winmm")

    def test_xinput_and_winmm_both_discovered(self):
        """混插：XInput slot0 + 独立 WinMM slot1 都要出现。"""
        devs = self._scan({0}, {1})
        transports = sorted(d.transport for d in devs)
        self.assertEqual(transports, ["winmm", "xinput"])

    def test_same_index_not_registered_twice(self):
        """XInput 与 WinMM 同一 index（同一物理手柄）只保留 XInput 一条。"""
        devs = self._scan({0}, {0})
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0].transport, "xinput")

    def test_winmm_still_scanned_with_native_hid_present(self):
        """存在原生 HID 手柄时，WinMM 独立手柄仍能被发现。"""
        pads = [
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense", "path": r"\\?\hid#ds5"},
            {"vid": 0x045E, "pid": 0xB000, "product": "Generic Pad"},
        ]
        # HID slot0 被原生 HID 占用；WinMM 用 slot1（独立设备）
        devs = self._scan(set(), {1}, pads=pads)
        transports = sorted(d.transport for d in devs)
        self.assertIn("winmm", transports)
        self.assertIn("hid", transports)

    def test_winmm_uses_own_device_count_and_keeps_slot_five(self):
        from gamepad.devices import GamepadManager
        class B:
            available = True
            def device_count(self):
                return 8
            def probe(self, index):
                return object() if index in (0, 5) else None
            def caps(self, index):
                return None
        mgr = GamepadManager(xinput=self._xinput({0}), winmm=B())
        devs = mgr.scan(pads=[])
        # XInput 槽 0 与 WinMM 槽 0 视为同一设备只留 XInput；独立槽 5 必须保留。
        self.assertEqual(
            sorted((d.transport, d.index) for d in devs),
            [("winmm", 5), ("xinput", 0)],
        )

    def test_dualsense_hid_and_winmm_dedup_by_identity(self):
        pads = [
            {"vid": 0x054C, "pid": 0x0CE6, "product": "DualSense", "path": r"\\?\hid#ds5"},
        ]
        devs = self._scan(set(), {0}, pads=pads)
        hid_devices = [d for d in devs if d.transport == "hid"]
        winmm_devices = [d for d in devs if d.transport == "winmm"]
        self.assertEqual(len(hid_devices), 1)
        self.assertEqual(winmm_devices, [], "同一 DualSense 不应再以 WinMM 独立设备出现")

    def test_winmm_missing_axes_are_not_full_scale(self):
        from types import SimpleNamespace
        from gamepad.devices import JOYCAPS_HASZ, WinMMBackend
        backend = WinMMBackend()
        backend.probe = lambda index: SimpleNamespace(
            dwXpos=512, dwYpos=512, dwZpos=128, dwRpos=32767,
            dwUpos=32767, dwVpos=0, dwButtons=0, dwPOV=0xFFFF,
        )
        backend.caps = lambda index: SimpleNamespace(
            wXmin=0, wXmax=1023, wYmin=0, wYmax=1023,
            wZmin=0, wZmax=255, wRmin=0, wRmax=65535,
            wUmin=0, wUmax=65535, wVmin=0, wVmax=65535,
            wCaps=JOYCAPS_HASZ, szPname="Legacy Pad",
        )
        reading = backend.read(0)
        self.assertTrue(reading.connected)
        self.assertAlmostEqual(reading.left_x, 0.0009775, places=4)
        self.assertEqual(reading.right_x, 0.0, "缺失右摇杆 X 轴不得解释为中位以外输入")
        self.assertEqual(reading.right_y, 0.0, "缺失右摇杆 Y 轴不得解释为满量程")
        self.assertEqual(reading.right_trigger, 0.0, "WinMM 无独立右扳机轴")

    def test_rescan_after_unplug_drops_winmm_device(self):
        """拔插：重新扫描时 WinMM 设备消失则不再列出。"""
        from gamepad.devices import GamepadManager
        winmm = self._winmm({0})
        mgr = GamepadManager(xinput=self._xinput(set()), winmm=winmm)
        self.assertEqual([d.transport for d in mgr.scan(pads=[])], ["winmm"])
        winmm.probe = lambda index: None
        self.assertEqual(mgr.scan(pads=[]), [])


class SendFailureStateH3Tests(unittest.TestCase):
    """H3：键鼠发送失败不得提交内部状态，必须支持重试且释放优先。"""

    def _send_script(self, results):
        """返回 SendInput 替身，按 results 序列逐个成功(1)/失败(0)。"""
        from gamepad import sink as sm
        calls = []
        idx = [0]

        def fake(n, p, cb):
            it = ctypes.cast(p, ctypes.POINTER(sm.INPUT)).contents
            if it.type == sm.INPUT_KEYBOARD:
                down = not (it.ki.dwFlags & sm.KEYEVENTF_KEYUP)
                calls.append(("key", it.ki.wVk, down))
            else:
                up = it.mi.dwFlags in (sm.MOUSEEVENTF_LEFTUP, sm.MOUSEEVENTF_RIGHTUP)
                calls.append(("mouse", it.mi.dwFlags, not up))
            r = results[idx[0]] if idx[0] < len(results) else 1
            idx[0] += 1
            return r
        return fake, calls

    def test_first_press_failure_retries_next_frame(self):
        from gamepad import sink as sm
        vkF = sm.VK["F"]
        sink = sm.InputSink()
        fake, calls = self._send_script([0, 1])  # 第一次按下失败，第二次成功
        with mock.patch.object(sm.USER32, "SendInput", fake):
            sink._sync_keys({vkF})
            self.assertNotIn(vkF, sink._keys, "发送失败不得记为已按下")
            sink._sync_keys({vkF})
            self.assertIn(vkF, sink._keys, "下一帧重试成功后才记为按下")
        downs = [c for c in calls if c[0] == "key" and c[1] == vkF and c[2]]
        self.assertEqual(len(downs), 2)

    def test_held_key_not_lost_after_first_failure(self):
        """持续按住：首帧失败后，中间帧重试成功，键状态最终保持。"""
        from gamepad import sink as sm
        vkF = sm.VK["F"]
        sink = sm.InputSink()
        fake, _ = self._send_script([0, 1])
        with mock.patch.object(sm.USER32, "SendInput", fake):
            for _ in range(3):
                sink._sync_keys({vkF})  # 一直按住
        self.assertIn(vkF, sink._keys)

    def test_release_failure_keeps_pending_release(self):
        from gamepad import sink as sm
        vkF = sm.VK["F"]
        sink = sm.InputSink()
        fake, _ = self._send_script([1, 0, 1])  # 按下成功、释放失败、释放重试成功
        with mock.patch.object(sm.USER32, "SendInput", fake):
            sink._sync_keys({vkF})
            self.assertIn(vkF, sink._keys)
            sink._sync_keys(set())
            self.assertIn(vkF, sink._keys, "释放失败必须保留待释放状态")
            sink._sync_keys(set())
            self.assertNotIn(vkF, sink._keys, "释放重试成功后清除")
        ups = [c for c in _ if c[0] == "key" and c[1] == vkF and not c[2]]
        self.assertEqual(len(ups), 2)

    def test_release_is_prioritized_over_press(self):
        """同一帧内先发释放再发按下，降低卡键风险。"""
        from gamepad import sink as sm
        vkF, vkZ = sm.VK["F"], sm.VK["Z"]
        sink = sm.InputSink()
        fake, calls = self._send_script([1, 1, 1])  # 先按下 F
        with mock.patch.object(sm.USER32, "SendInput", fake):
            sink._sync_keys({vkF})
            calls.clear()
            # 同帧：松开 F、按下 Z
            sink._sync_keys({vkZ})
        kinds = [(c[1], c[2]) for c in calls if c[0] == "key"]
        self.assertEqual(kinds[0], (vkF, False), "应先释放 F")
        self.assertEqual(kinds[1], (vkZ, True), "再按下 Z")

    def test_mouse_down_failure_not_committed(self):
        """鼠标按下发送失败时，apply_actions 不得把 _left 置为 True。"""
        from gamepad import sink as sm
        sink = sm.InputSink()
        # 拦截 _mouse_button：模拟发送失败（返回 False），验证调用方不提交状态。
        with mock.patch.object(sink, "_mouse_button", return_value=False) as mb:
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset({"use_tool"}), tapped_actions=frozenset(),
                allow_any_window=True, now=1.0,
            )
            mb.assert_called()
        self.assertFalse(sink._left, "左键按下发送失败不提交内部状态")

    def test_normal_press_hold_release_flow(self):
        from gamepad import sink as sm
        vkF = sm.VK["F"]
        sink = sm.InputSink()
        fake, calls = self._send_script([1, 1])
        with mock.patch.object(sm.USER32, "SendInput", fake):
            sink._sync_keys({vkF})
            self.assertIn(vkF, sink._keys)
            sink._sync_keys({vkF})  # 按住：不应重复发送
            self.assertEqual(len([c for c in calls if c[0] == "key"]), 1)
            sink._sync_keys(set())
            self.assertNotIn(vkF, sink._keys)
        self.assertEqual(calls[-1], ("key", vkF, False))


class HidStaleStateH2Tests(unittest.TestCase):
    """H2：最后一份有效 HID 输入过期后必须释放为中立状态。"""

    @staticmethod
    def _valid_frame():
        pkt = bytearray(64)
        pkt[0] = 0x01
        pkt[1] = 255
        pkt[2] = 0
        pkt[3] = 128
        pkt[4] = 128
        pkt[5] = 204
        pkt[6] = 51
        pkt[8] = 0x20 | 0x06
        pkt[9] = 0x01 | 0x20
        pkt[10] = 0x01  # SOUTH 按下
        return bytes(pkt)

    def _reader(self):
        from gamepad.hid_native import NativeHidReader
        r = NativeHidReader("fake", 0x054C, 0x0CE6, "DS5", input_len=64)
        r.connected = True
        return r

    def _feed(self, reader, frame):
        """喂一帧，并固定按 USB 完整报告解析，隔离报告模式启发式。"""
        with mock.patch.object(reader, "_bt_simple_expected", return_value=False):
            reader._handle_frame(frame)

    def test_valid_input_read_back(self):
        r = self._reader()
        self._feed(r, self._valid_frame())
        got = r.read()
        self.assertTrue(got.connected)
        self.assertTrue(got.data_ok)
        self.assertIn(Button.SOUTH, got.pressed)

    def test_ten_invalid_frames_do_not_keep_old_button(self):
        """有效帧后连续 10 帧无效报文；超过有效期后按键必须释放。"""
        import gamepad.hid_native as hn
        r = self._reader()
        self._feed(r, self._valid_frame())
        self.assertIn(Button.SOUTH, r.read().pressed)
        for _ in range(10):
            r._handle_frame(b"\xFE" + b"\x00" * 3)  # 无法解析
        # 回拨时间戳模拟这些无效帧跨越了有效期
        r._last_valid_at = time.monotonic() - hn.HID_INPUT_STALE_SECONDS - 0.1
        got = r.read()
        self.assertTrue(got.connected, "保持在线，避免 daemon 误判断连")
        self.assertFalse(got.data_ok)
        self.assertEqual(got.pressed, frozenset())
        self.assertEqual(got.left_x, 0.0)
        self.assertEqual(got.right_y, 0.0)

    def test_stale_threshold_boundary(self):
        r = self._reader()
        self._feed(r, self._valid_frame())
        # 未到阈值：仍保留有效输入
        r._last_valid_at = time.monotonic() - 0.1
        self.assertIn(Button.SOUTH, r.read().pressed)
        # 超过阈值：释放
        r._last_valid_at = time.monotonic() - 1.0
        self.assertEqual(r.read().pressed, frozenset())

    def test_disconnect_returns_neutral(self):
        r = self._reader()
        self._feed(r, self._valid_frame())
        r.connected = False
        got = r.read()
        self.assertFalse(got.connected)
        self.assertEqual(got.pressed, frozenset())

    def test_valid_frame_after_stale_rebuilds_state(self):
        r = self._reader()
        self._feed(r, self._valid_frame())
        r._last_valid_at = time.monotonic() - 2.0
        self.assertEqual(r.read().pressed, frozenset())  # 已释放
        # 恢复有效报文后重新读到按键
        self._feed(r, self._valid_frame())
        self.assertIn(Button.SOUTH, r.read().pressed)
        self.assertTrue(r.read().data_ok)


class SystemTrayTests(unittest.TestCase):
    """系统托盘：退出回调/打开回调/生命周期，全部离线 mock，不弹真实菜单。"""

    @staticmethod
    def _fake_dlls():
        user32 = mock.MagicMock()
        shell32 = mock.MagicMock()
        user32.GetModuleHandleW.return_value = 1
        user32.RegisterClassW.return_value = 1
        user32.CreateWindowExW.return_value = 12345
        user32.CreatePopupMenu.return_value = 777
        user32.GetCursorPos.return_value = 1
        user32.DefWindowProcW.return_value = 0
        user32.LoadIconW.return_value = 99   # 合法 HICON（整数），避免 MagicMock 赋值结构字段报错
        user32.LoadImageW.return_value = 99
        return user32, shell32

    def test_available_with_injected_dlls(self):
        from gamepad import tray as tm
        u, s = self._fake_dlls()
        t = tm.TrayIcon(user32=u, shell32=s)
        self.assertTrue(t.available)

    def test_wndproc_left_click_opens(self):
        from gamepad import tray as tm
        u, s = self._fake_dlls()
        opened = []
        t = tm.TrayIcon(on_open=lambda: opened.append(1), user32=u, shell32=s)
        t._wnd_proc(12345, tm.TRAY_CALLBACK, 1, tm.WM_LBUTTONUP)
        self.assertEqual(opened, [1])

    def test_wndproc_exit_menu_calls_on_exit(self):
        from gamepad import tray as tm
        u, s = self._fake_dlls()
        exited = []
        t = tm.TrayIcon(on_exit=lambda: exited.append(1), user32=u, shell32=s)
        t._wnd_proc(12345, tm.WM_COMMAND, tm.IDM_EXIT, 0)
        self.assertEqual(exited, [1])

    def test_wndproc_open_menu_calls_on_open(self):
        from gamepad import tray as tm
        u, s = self._fake_dlls()
        opened = []
        t = tm.TrayIcon(on_open=lambda: opened.append(1), user32=u, shell32=s)
        t._wnd_proc(12345, tm.WM_COMMAND, tm.IDM_OPEN, 0)
        self.assertEqual(opened, [1])

    def test_callback_exception_does_not_escape(self):
        from gamepad import tray as tm
        u, s = self._fake_dlls()
        def boom():
            raise RuntimeError("callback fail")
        t = tm.TrayIcon(on_exit=boom, user32=u, shell32=s)
        # 不应抛异常
        t._wnd_proc(12345, tm.WM_COMMAND, tm.IDM_EXIT, 0)

    def test_thread_main_adds_and_cleanup_deletes(self):
        """线程启动走 NIM_ADD；清理走 NIM_DELETE（幽灵图标防护）。"""
        from gamepad import tray as tm
        u, s = self._fake_dlls()
        # GetMessageW 返回 0 → 消息循环立即结束 → finally cleanup
        u.GetMessageW.return_value = 0
        t = tm.TrayIcon(user32=u, shell32=s, icon_path=tm.default_icon_path())
        t._thread_main()  # 直接在测试线程跑，避免后台时序
        calls = [c[0][0] for c in s.Shell_NotifyIconW.call_args_list]
        self.assertIn(tm.NIM_ADD, calls, "必须添加托盘图标")
        self.assertIn(tm.NIM_DELETE, calls, "退出必须移除托盘图标，避免幽灵图标")

    def test_default_icon_path_points_to_ico(self):
        from gamepad.tray import default_icon_path
        p = default_icon_path()
        self.assertEqual(p.name, "petitpad.ico")
        self.assertTrue(p.exists())

    def test_non_windows_degrades(self):
        from gamepad import tray as tm
        with mock.patch.object(tm.sys, "platform", "linux"):
            t = tm.TrayIcon()
            u, s = t._dlls()
            self.assertIsNone(u)
            self.assertFalse(t.available)
            self.assertFalse(t.start())


class WindowIdentityH1Tests(unittest.TestCase):
    """H1：目标窗口识别只认进程名/标题，Unity 窗口类不带身份信息。"""

    def setUp(self):
        self.sm = __import__("gamepad.sink", fromlist=["x"])
        self._old_cache = self.sm._game_hwnd_cache
        self.sm._game_hwnd_cache = 0

    def tearDown(self):
        self.sm._game_hwnd_cache = self._old_cache

    def _match(self, exe, title, cls="unitywndclass"):
        with mock.patch.object(self.sm, "_window_process_exe", return_value=exe), \
                mock.patch.object(self.sm, "_window_title", return_value=title), \
                mock.patch.object(self.sm, "_window_class", return_value=cls):
            return self.sm._matches_game(1234)

    def test_target_game_by_exe_with_foreign_title(self):
        """目标游戏：进程名命中即识别；游戏更新改了标题也不影响。"""
        self.assertTrue(self._match("PetitPlanet.exe", "Some Updated Title 2027"))

    def test_target_game_by_title_when_exe_blocked(self):
        """反作弊读不到进程名时，标题命中仍能识别。"""
        self.assertTrue(self._match("", "星布谷地 - 星海漫游"))

    def test_unrelated_unity_game_rejected(self):
        """无关 Unity 游戏：进程名/标题都不符，即便类名是 Unity 也不识别。"""
        self.assertFalse(self._match("OtherGame.exe", "Totally Different Game"))

    def test_unity_class_with_no_identity_fails_safe(self):
        """身份完全无法确认（exe/标题均空）→ 安全失败。"""
        self.assertFalse(self._match("", ""))

    def test_exe_mismatch_cannot_pass_on_class_alone(self):
        """进程名不匹配 + 标题空 + Unity 类名 → 不通过。"""
        self.assertFalse(self._match("launcher.exe", ""))

    def test_title_mismatch_cannot_pass_on_class_alone(self):
        """进程名读不到 + 标题明确不符 + Unity 类名 → 不通过。"""
        self.assertFalse(self._match("", "Some Other Unity Title"))

    def test_two_unity_windows_selects_only_target(self):
        """多个 Unity 窗口并存时只选中进程名命中的那个。"""
        sm = self.sm
        class FakeUser32:
            def GetForegroundWindow(self):
                return 0
            def FindWindowW(self, _cls, title):
                return {"星布谷地": 42}.get(title, 0)
            def IsWindowVisible(self, _hwnd):
                return True
            def EnumWindows(self, cb, _p):
                # 两个无关 Unity 窗口 + 一个目标窗口
                cb(11, 0); cb(12, 0); cb(42, 0)
                return 1
        names = {11: "OtherA.exe", 12: "OtherB.exe", 42: "PetitPlanet.exe"}
        titles = {11: "Game A", 12: "Game B", 42: "星布谷地"}
        with mock.patch.object(sm, "USER32", FakeUser32()), \
                mock.patch.object(sm, "_window_process_exe", side_effect=lambda h: names.get(h, "")), \
                mock.patch.object(sm, "_window_title", side_effect=lambda h: titles.get(h, "")), \
                mock.patch.object(sm, "_window_class", return_value="unitywndclass"):
            hwnd = sm.find_game_window()
        self.assertEqual(hwnd, 42)

    def test_cached_window_invalidated_on_identity_change(self):
        """缓存窗口句柄被复用给别的进程 → is_game_foreground 不再放行。"""
        sm = self.sm
        class FakeUser32:
            def GetForegroundWindow(self):
                return 4321
        sm._game_hwnd_cache = 4321
        with mock.patch.object(sm, "USER32", FakeUser32()), \
                mock.patch.object(sm, "_window_alive", return_value=True), \
                mock.patch.object(sm, "_window_process_exe", return_value="OtherGame.exe"), \
                mock.patch.object(sm, "_window_title", return_value="Other Game"), \
                mock.patch.object(sm, "_window_class", return_value="unitywndclass"):
            self.assertFalse(sm.is_game_foreground())

    def test_cached_window_survives_anticheat_query_denial(self):
        """反作弊间歇拒绝身份查询（exe/标题都读不到）→ 已确认缓存继续信任。"""
        sm = self.sm
        class FakeUser32:
            def GetForegroundWindow(self):
                return 4321
        sm._game_hwnd_cache = 4321
        with mock.patch.object(sm, "USER32", FakeUser32()), \
                mock.patch.object(sm, "_window_alive", return_value=True), \
                mock.patch.object(sm, "_window_process_exe", return_value=""), \
                mock.patch.object(sm, "_window_title", return_value=""):
            self.assertTrue(sm.is_game_foreground())


class TestMainLoopResilience(unittest.TestCase):
    """主循环逐帧异常隔离：单帧异常不得杀死 120Hz 循环（跑几分钟失灵的头号根因）。"""

    def _daemon(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = BindingStore(path=Path(tmp.name) / "bindings.json")
        config_store = ConfigStore(path=Path(tmp.name) / "config.json")
        d = Daemon(hub=Hub(), fps=120, store=store, config_store=config_store)
        d.manager.close = lambda: None
        d._clear_input_state_locked = lambda: None
        d.hub.publish = lambda **kw: None
        d.sink.release_all = mock.Mock()
        return d

    def test_single_frame_exception_does_not_stop_loop(self):
        """step() 抛一次异常后循环继续，stop 事件仍能正常终止。"""
        daemon = self._daemon()
        calls = {"n": 0}

        def flaky_step(dt):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("one-off HID glitch")

        daemon.step = flaky_step
        stop_ev = threading.Event()

        def stop_after_a_few(_dt):
            # 该回调在 step 之后由循环调用：这里用计数触发 stop
            if calls["n"] >= 5:
                stop_ev.set()

        # _hotkey 每帧在 step 前调用：用它触发 stop（_rescan 只在后台线程
        # 缺席时走，run() 会重启后台线程，故不能依赖 _rescan 触发停止）。
        daemon._hotkey = lambda: stop_after_a_few(None)
        with mock.patch("gamepad.daemon._high_res_timer", contextlib.nullcontext), \
                mock.patch.object(Daemon, "_background_monitor", lambda *a, **k: None), \
                mock.patch("gamepad.daemon._log_runtime_error"):
            daemon.run(stop=stop_ev)

        self.assertGreaterEqual(calls["n"], 5, "异常后循环应继续推进多帧")
        self.assertEqual(daemon._frame_error_streak, 0, "成功后连续错误计数应清零")
        daemon.sink.release_all.assert_called()

    def test_persistent_exception_releases_keys_and_does_not_escape(self):
        """step() 持续抛异常：循环不退出、反复松手、日志节流、不向外抛。"""
        daemon = self._daemon()
        calls = {"n": 0}

        def always_fail(_dt):
            calls["n"] += 1
            raise RuntimeError("persistent")

        daemon.step = always_fail
        stop_ev = threading.Event()

        def hotkey():
            if calls["n"] >= 12:
                stop_ev.set()

        daemon._hotkey = hotkey
        with mock.patch("gamepad.daemon._high_res_timer", contextlib.nullcontext), \
                mock.patch.object(Daemon, "_background_monitor", lambda *a, **k: None), \
                mock.patch("gamepad.daemon._log_runtime_error") as log:
            daemon.run(stop=stop_ev)  # 不得抛出

        self.assertGreaterEqual(calls["n"], 12)
        self.assertGreaterEqual(daemon.sink.release_all.call_count, 12)
        # 只在第 1 次记录（12 帧远未到 30），节流生效
        self.assertEqual(log.call_count, 1)

    def test_log_runtime_error_swallows_write_failure(self):
        """落盘日志自身失败也不能抛出（避免二次崩溃）。"""
        import gamepad.daemon as daemon_mod
        with mock.patch("builtins.open", side_effect=OSError("disk full")):
            daemon_mod._log_runtime_error("test")  # 不得抛出


class ClickSuppressTimingTests(unittest.TestCase):
    """P2-2：先按 A 后按 RT 时，确认点击被追溯性取消。"""

    def setUp(self):
        from gamepad.daemon import ClickSuppressor
        self.sup = ClickSuppressor()

    def test_press_a_then_rt_cancels_click(self):
        """先按 A（RT 未按住）挂起，窗口内按下 RT → 点击取消。"""
        t0 = self.sup.submit({"confirm_click"}, set(), True, 1.0)
        self.assertNotIn("confirm_click", t0)
        self.assertTrue(self.sup.pending)
        # 下一帧 RT 按下
        t1 = self.sup.submit(set(), {"use_tool"}, True, 1.02)
        self.assertNotIn("confirm_click", t1)
        self.assertFalse(self.sup.pending, "窗口内按 RT 应取消待发点击")

    def test_press_a_without_rt_releases_after_window(self):
        """只按 A、不按 RT → 窗口过后点击放行（普通菜单确认）。"""
        t0 = self.sup.submit({"confirm_click"}, set(), True, 1.0)
        self.assertNotIn("confirm_click", t0)
        # 窗口内
        t1 = self.sup.submit(set(), set(), True, 1.04)
        self.assertNotIn("confirm_click", t1)
        # 窗口后
        t2 = self.sup.submit(set(), set(), True, 1.07)
        self.assertIn("confirm_click", t2)
        self.assertFalse(self.sup.pending)

    def test_rt_already_held_discards_immediately(self):
        """先按 RT 再按 A → 同步丢弃，不挂起。"""
        t = self.sup.submit({"confirm_click"}, {"use_tool"}, True, 1.0)
        self.assertNotIn("confirm_click", t)
        self.assertFalse(self.sup.pending)

    def test_interact_held_discards_click_immediately(self):
        """F 交互生效（配肥 / 收获肥料）→ A 附带的左键点击同步丢弃。"""
        t = self.sup.submit({"confirm_click"}, {"interact"}, True, 1.0)
        self.assertNotIn("confirm_click", t)
        self.assertFalse(self.sup.pending)

    def test_press_a_then_interact_cancels_pending(self):
        """先按 A 挂起，窗口内 F 交互生效 → 追溯取消，配肥不被左键打断。"""
        self.sup.submit({"confirm_click"}, set(), True, 1.0)
        t = self.sup.submit(set(), {"interact"}, True, 1.02)
        self.assertNotIn("confirm_click", t)
        self.assertFalse(self.sup.pending, "F 交互生效应取消待发点击")

    def test_bypass_passes_through(self):
        """菜单导航激活时透传，不改变其时序。"""
        t = self.sup.submit({"confirm_click"}, set(), True, 1.0, bypass=True)
        self.assertIn("confirm_click", t)
        self.assertFalse(self.sup.pending)

    def test_suppress_disabled_passes_through(self):
        t = self.sup.submit({"confirm_click"}, set(), False, 1.0)
        self.assertIn("confirm_click", t)

    def test_new_click_refreshes_window(self):
        """窗口内再次点按 A → 顺延窗口，给 RT 完整等待期。"""
        self.sup.submit({"confirm_click"}, set(), True, 1.0)
        self.sup.submit({"confirm_click"}, set(), True, 1.04)
        # 若按第一次计时 1.06 已超时，但刷新后应仍未放行
        t = self.sup.submit(set(), set(), True, 1.06)
        self.assertNotIn("confirm_click", t)
        t = self.sup.submit(set(), set(), True, 1.11)
        self.assertIn("confirm_click", t)

    def test_reset_clears_pending(self):
        self.sup.submit({"confirm_click"}, set(), True, 1.0)
        self.sup.reset()
        self.assertFalse(self.sup.pending)
        t = self.sup.submit(set(), set(), True, 2.0)
        self.assertNotIn("confirm_click", t, "reset 后不应再放行旧点击")

    def test_daemon_end_to_end_a_then_rt(self):
        """端到端：daemon.step 先处理 A 点击、后按 RT，左键点击不发出。"""
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("gamepad.daemon.game_status", return_value={}):
            daemon = Daemon(
                hub=Hub(), fps=120,
                store=BindingStore(path=Path(tmp) / "bindings.json"),
                config_store=ConfigStore(path=Path(tmp) / "config.json"),
            )
            daemon.devices = [Device(0, Kind.XBOX, "Fixture")]
            daemon.engine.config.menu_navigation = False
            daemon.manager.read = mock.Mock(return_value=Reading(connected=True))
            daemon.sink = mock.Mock(active=True, last_send_ok=True)
            with mock.patch("gamepad.daemon.time.monotonic") as clock:
                # 第 1 帧：按 A，产生 confirm_click tap
                clock.return_value = 10.0
                daemon.manager.read.return_value = Reading(
                    connected=True, pressed=frozenset({Button.SOUTH})
                )
                daemon.step(0.01)
                # 第 2 帧：A 松开，RT 按下（use_tool 进入 held）
                clock.return_value = 10.02
                daemon.manager.read.return_value = Reading(
                    connected=True, pressed=frozenset({Button.R2}), right_trigger=0.9
                )
                daemon.step(0.01)
                out = daemon.sink.apply_actions.call_args.kwargs
                self.assertFalse(out["touch_left_tap"], "先按 A 后按 RT，左键点击应被取消")
                self.assertIn("use_tool", out["held_actions"], "RT 工具动作应正常保持")

    def test_daemon_end_to_end_a_alone_f_interaction_has_no_click(self):
        """端到端：单按 A 配肥时只发 F + Space，不再多发鼠标左键点击。"""
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("gamepad.daemon.game_status", return_value={}):
            daemon = Daemon(
                hub=Hub(), fps=120,
                store=BindingStore(path=Path(tmp) / "bindings.json"),
                config_store=ConfigStore(path=Path(tmp) / "config.json"),
            )
            daemon.devices = [Device(0, Kind.XBOX, "Fixture")]
            daemon.engine.config.menu_navigation = False
            daemon.manager.read = mock.Mock(return_value=Reading(connected=True))
            daemon.sink = mock.Mock(active=True, last_send_ok=True)
            with mock.patch("gamepad.daemon.time.monotonic") as clock:
                clock.return_value = 10.0
                daemon.manager.read.return_value = Reading(
                    connected=True, pressed=frozenset({Button.SOUTH})
                )
                daemon.step(0.01)
                out = daemon.sink.apply_actions.call_args.kwargs
                self.assertIn("interact", out["held_actions"], "F 交互应正常发出")
                self.assertIn("vault", out["held_actions"], "Space 仍照常叠加")
                self.assertNotIn("confirm_click", out["tapped_actions"])
                self.assertFalse(out["touch_left_tap"], "配肥 / 收获肥料不应被左键打断")


class ConfigPersistenceTests(unittest.TestCase):
    """P2-1：扳机迟滞参数可持久化，且不碰截屏菜单导航开关。"""

    def test_round_trip_trigger_params(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            store = ConfigStore(path=path)
            cfg = EngineConfig()
            cfg.update({
                "trigger_threshold": 0.5,
                "trigger_release": 0.3,
                "trigger_min_hold": 0.2,
            })
            store.save(cfg)
            loaded = store.load(EngineConfig())
            self.assertEqual(loaded.trigger_threshold, 0.5)
            self.assertEqual(loaded.trigger_release, 0.3)
            self.assertEqual(loaded.trigger_min_hold, 0.2)

    def test_menu_navigation_preserves_explicit_preference(self):
        """旧配置保持默认关闭，已选择的开关状态在重启后保留。"""
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            store = ConfigStore(path=path)
            path.write_text(json.dumps({"trigger_release": 0.25}), encoding="utf-8")
            cfg = store.load(EngineConfig())
            self.assertFalse(cfg.menu_navigation)
            cfg.update({"menu_navigation": True, "trigger_release": 0.25})
            store.save(cfg)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(payload["menu_navigation"], True)
            self.assertEqual(payload["trigger_release"], 0.25)
            loaded = store.load(EngineConfig())
            self.assertTrue(loaded.menu_navigation)
            loaded.update({"menu_navigation": False})
            store.save(loaded)
            self.assertFalse(store.load(EngineConfig()).menu_navigation)

    def test_bad_json_falls_back_to_defaults(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            path.write_text("{broken", encoding="utf-8")
            loaded = ConfigStore(path=path).load(EngineConfig())
            self.assertEqual(loaded.trigger_release, EngineConfig().trigger_release)

    def test_daemon_update_config_persists(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            store = BindingStore(path=Path(d) / "bindings.json")
            cstore = ConfigStore(path=Path(d) / "config.json")
            daemon = Daemon(hub=Hub(), store=store, config_store=cstore)
            daemon.update_config({"trigger_min_hold": 0.3})
            reloaded = ConfigStore(path=Path(d) / "config.json").load(EngineConfig())
            self.assertEqual(reloaded.trigger_min_hold, 0.3)

    def test_ui_has_trigger_controls(self):
        html = workbench_source()
        for token in ("cfgTrigRel", "cfgTrigHold", "trigger_release", "trigger_min_hold", "config.json"):
            self.assertIn(token, html)
        # 菜单导航控件保持原样（本次未改）
        self.assertIn("cfgMenuNavigation", html)


class PersistentPathTests(unittest.TestCase):
    """打包版配置路径：多 exe 副本共用一份，旧配置自动迁移且不丢。"""

    def _paths(self, temp: str):
        from gamepad import storage_paths

        exe_dir = Path(temp) / "app"
        local = Path(temp) / "localappdata"
        exe_dir.mkdir()
        local.mkdir()
        return storage_paths, exe_dir, local

    def test_source_run_keeps_project_root(self):
        from gamepad import storage_paths

        with mock.patch.object(sys, "frozen", False, create=True):
            expected = Path(storage_paths.__file__).resolve().parent.parent / "bindings.json"
            self.assertEqual(storage_paths.persistent_path("bindings.json"), expected)

    def test_frozen_uses_user_data_dir_and_migrates_legacy_file(self):
        with tempfile.TemporaryDirectory() as temp:
            storage_paths, exe_dir, local = self._paths(temp)
            legacy = exe_dir / "bindings.json"
            legacy.write_text('{"bindings": {"bag": "south"}}', encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe_dir / "PetitPad.exe")), \
                    mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                target = storage_paths.persistent_path("bindings.json")
                self.assertEqual(target, local / storage_paths.APP_DIR_NAME / "bindings.json")
                self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["bindings"]["bag"], "south")
                # 旧文件保留，避免其它副本仍在用时突然丢配置。
                self.assertTrue(legacy.is_file())

    def test_frozen_never_overwrites_existing_new_file(self):
        with tempfile.TemporaryDirectory() as temp:
            storage_paths, exe_dir, local = self._paths(temp)
            legacy = exe_dir / "config.json"
            legacy.write_text('{"v": "old"}', encoding="utf-8")
            target_dir = local / storage_paths.APP_DIR_NAME
            target_dir.mkdir()
            target = target_dir / "config.json"
            target.write_text('{"v": "new"}', encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe_dir / "PetitPad.exe")), \
                    mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                self.assertEqual(storage_paths.persistent_path("config.json"), target)
                self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["v"], "new")

    def test_frozen_falls_back_to_exe_dir_when_user_dir_unusable(self):
        with tempfile.TemporaryDirectory() as temp:
            storage_paths, exe_dir, local = self._paths(temp)
            # LOCALAPPDATA 指向一个文件而不是目录：mkdir 必然失败。
            blocked = local / "not-a-dir"
            blocked.write_text("", encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe_dir / "PetitPad.exe")), \
                    mock.patch.dict(os.environ, {"LOCALAPPDATA": str(blocked)}):
                self.assertEqual(
                    storage_paths.persistent_path("bindings.json"),
                    exe_dir / "bindings.json",
                )

    def test_all_three_configs_share_one_user_dir(self):
        with tempfile.TemporaryDirectory() as temp:
            storage_paths, exe_dir, local = self._paths(temp)
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe_dir / "PetitPad.exe")), \
                    mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                paths = [storage_paths.persistent_path(name)
                         for name in ("bindings.json", "config.json", "haptics.json")]
            self.assertTrue(all(p.parent == local / storage_paths.APP_DIR_NAME for p in paths))
            self.assertEqual(len({p.name for p in paths}), 3)


class BindingMigrationTests(unittest.TestCase):
    """1.3.1 → 1.3.2 键位存档迁移。"""

    def test_new_install_uses_v2_defaults(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            store = BindingStore(path=Path(tmp) / "bindings.json")
            self.assertEqual(store.bindings["close_ui"], "east")
            self.assertEqual(store.bindings["context_exit"], "east")
            self.assertEqual(store.bindings["phone"], "")

    def test_legacy_upgrade_clears_close_ui_and_keeps_custom(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            legacy = {
                "bindings": {
                    "close_ui": "east",
                    "phone": "east",
                    "bag": "back",
                    "map": "",
                }
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            store = BindingStore(path=path)
            self.assertEqual(store.bindings["close_ui"], "east")
            self.assertEqual(store.bindings["context_exit"], "east")
            self.assertEqual(store.bindings["phone"], "")
            self.assertEqual(store.bindings["bag"], "back")
            self.assertEqual(store.bindings["map"], "")
            resolver = ChordResolver()
            resolver.step(frozenset({Button.EAST}), store.bindings, now=0.0)
            frame = resolver.step(frozenset(), store.bindings, now=0.1)
            self.assertIn("close_ui", frame.tapped_actions)
            self.assertNotIn("context_exit", frame.tapped_actions)
            # 迁移后重新写盘再启动，结果稳定。
            store.save()
            again = BindingStore(path=path)
            self.assertEqual(again.bindings["close_ui"], "east")
            self.assertEqual(again.bindings["context_exit"], "east")
            self.assertEqual(again.bindings["phone"], "")
            self.assertEqual(again.bindings["bag"], "back")

    def test_existing_v2_config_is_untouched(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            current = {
                "schema": 2,
                "bindings": {"close_ui": "start", "phone": "east", "context_exit": "east"},
            }
            path.write_text(json.dumps(current), encoding="utf-8")
            store = BindingStore(path=path)
            self.assertEqual(store.bindings["close_ui"], "start")
            self.assertEqual(store.bindings["context_exit"], "east")


class HidTimeoutAndReleaseTests(unittest.TestCase):
    """HID 数据过期、失焦与松键重试的回归。"""

    def _daemon(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch("gamepad.daemon.game_status", return_value={}):
            daemon = Daemon(
                hub=Hub(), fps=120,
                store=BindingStore(path=Path(tmp.name) / "bindings.json"),
                config_store=ConfigStore(path=Path(tmp.name) / "config.json"),
            )
        daemon.devices = [Device(0, Kind.XBOX, "Fixture")]
        daemon.engine.config.menu_navigation = False
        daemon.manager.read = mock.Mock(return_value=Reading(connected=True))
        daemon.sink = mock.Mock(active=True, last_send_ok=True)
        return daemon

    def test_data_ok_false_cancels_sequence_and_requires_release(self):
        daemon = self._daemon()
        pressed = frozenset({Button.EAST, Button.L1, Button.DPAD_UP})
        with mock.patch("gamepad.daemon.time.monotonic") as clock:
            clock.return_value = 10.0
            # 第一帧有效：B(场景点击) / LB(冲刺) / ↑(地图) 正常触发。
            daemon.manager.read.return_value = Reading(connected=True, pressed=pressed)
            daemon.step(0.01)
            daemon.sink.apply_actions.reset_mock()
            # 第二帧 HID 超时：不得发送任何动作。
            daemon.manager.read.return_value = Reading(
                connected=True, pressed=pressed, data_ok=False
            )
            daemon.step(0.01)
            self.assertFalse(daemon.sink.apply_actions.called)
            # 第三帧恢复但三个键仍物理按住：必须先释放再重新按下，不得触发。
            daemon.manager.read.return_value = Reading(connected=True, pressed=pressed)
            daemon.step(0.01)
            out = daemon.sink.apply_actions.call_args.kwargs
            for action in ("context_exit", "star_sea", "map", "sprint"):
                self.assertNotIn(action, out["held_actions"] | out["tapped_actions"])
            self.assertFalse(out["touch_left_tap"])
            # 松开后再次按下才恢复。
            daemon.manager.read.return_value = Reading(connected=True)
            daemon.step(0.01)
            daemon.manager.read.return_value = Reading(connected=True, pressed=pressed)
            daemon.step(0.01)
            out = daemon.sink.apply_actions.call_args.kwargs
            # LB 此时是组合修饰键，会走星湾 / 浇水；但至少确认新按键已恢复响应。
            self.assertIn("starbay", out["tapped_actions"])
            self.assertIn("water_crop", out["tapped_actions"])

    def test_capture_end_requires_release_before_game_action(self):
        daemon = self._daemon()
        north = frozenset({Button.NORTH})
        daemon._last_pressed = north
        daemon.set_capture(True)
        self.assertTrue(daemon.hub.snapshot()["capture_active"])
        daemon.set_capture(False)
        self.assertFalse(daemon.hub.snapshot()["capture_active"])
        with mock.patch("gamepad.daemon.time.monotonic") as clock:
            clock.return_value = 30.0
            daemon.manager.read.return_value = Reading(connected=True, pressed=north)
            daemon.step(0.01)
            out = daemon.sink.apply_actions.call_args.kwargs
            self.assertNotIn("planet_build", out["tapped_actions"])
            daemon.manager.read.return_value = Reading(connected=True)
            daemon.step(0.01)
            daemon.manager.read.return_value = Reading(connected=True, pressed=north)
            daemon.step(0.01)
            out = daemon.sink.apply_actions.call_args.kwargs
            self.assertIn("planet_build", out["tapped_actions"])

    def test_pause_then_resume_requires_release(self):
        daemon = self._daemon()
        daemon._last_pressed = frozenset({Button.EAST})
        daemon.set_enabled(False)
        daemon.set_enabled(True)
        with mock.patch("gamepad.daemon.time.monotonic") as clock:
            clock.return_value = 20.0
            daemon.manager.read.return_value = Reading(
                connected=True, pressed=frozenset({Button.EAST})
            )
            daemon.step(0.01)
            out = daemon.sink.apply_actions.call_args.kwargs
            self.assertNotIn("close_ui", out["tapped_actions"])
            daemon.manager.read.return_value = Reading(connected=True)
            daemon.step(0.01)
            daemon.manager.read.return_value = Reading(
                connected=True, pressed=frozenset({Button.EAST})
            )
            daemon.step(0.01)
            # 短按 B 在松开帧触发 close_ui(Esc)。
            daemon.manager.read.return_value = Reading(connected=True)
            daemon.step(0.01)
            out = daemon.sink.apply_actions.call_args.kwargs
            self.assertIn("close_ui", out["tapped_actions"])

    def test_release_retry_uses_pending_state_not_active_flag(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        sink._keys = {sm.VK["ESC"]}
        sink._left = True
        sink.active = False
        events = []

        def mouse_button(which, down):
            events.append((which, down))
            return True

        sink._mouse_button = mouse_button
        sink._key = lambda vk, down: events.append(("key", vk, down)) or True
        # active=False 仍必须按 pending 状态重试松键。
        with mock.patch.object(sm, "is_game_foreground", return_value=False):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset(), tapped_actions=frozenset(),
                now=1.0,
            )
        self.assertIn(("key", sm.VK["ESC"], False), events)
        self.assertIn(("left", False), events)
        self.assertFalse(sink.has_pending_release())

    def test_chat_enter_releases_alt_before_press(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        events = []
        sink._key = lambda vk, down: events.append((vk, down)) or True
        sink._mouse_button = lambda which, down: True
        sink._move = lambda dx, dy: None
        alt, enter = sm.VK["LALT"], sm.VK["ENTER"]

        def frame(t, tapped=()):
            sink.apply_actions(
                move_x=0, move_y=0, look_x=0, look_y=0,
                held_actions=frozenset({"show_mouse"}),
                tapped_actions=frozenset(tapped),
                hold_alt_override=True,
                allow_any_window=True, now=t,
            )

        frame(1.0)
        self.assertIn((alt, True), events)
        events.clear()
        # 聊天 Enter 触发：本帧必须先松开 Alt 且绝不与 Enter 同帧按下（避免 Alt+Enter 变视窗）。
        frame(1.01, ("chat",))
        self.assertEqual(events, [(alt, False)])
        # 安全等待窗口内，既不按 Enter 也不重新按回 Alt。
        events.clear()
        frame(1.03)
        self.assertEqual(events, [])
        # 跨过前置安全帧间隔（>=55ms）后，发出干净的 Enter 按下，Alt 保持抬起。
        frame(1.07)
        self.assertIn((enter, True), events)
        self.assertNotIn((alt, True), events)
        # Enter 释放并经过后置宽限期后，底层若调用方仍显式要求 hold_alt_override 才可恢复。
        events.clear()
        frame(1.13)
        self.assertIn((enter, False), events)
        self.assertNotIn((alt, True), events)
        events.clear()
        frame(1.22)
        self.assertIn((alt, True), events)

    def test_absolute_move_maps_negative_virtual_desktop_origin(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        sent = []
        sink._send = lambda item: sent.append(item) or True
        with mock.patch.object(sm, "virtual_desktop", return_value=(-1920, 0, 3840, 1080)):
            self.assertTrue(sink._move_absolute(0, 100))
        item = sent[0]
        nx = round(1920 * 65535 / 3839)
        ny = round(100 * 65535 / 1079)
        self.assertEqual((item.mi.dx, item.mi.dy), (nx, ny))
        self.assertEqual(item.mi.dwFlags, sm.MOUSEEVENTF_MOVE | sm.MOUSEEVENTF_ABSOLUTE | sm.MOUSEEVENTF_VIRTUALDESK)

    def test_context_click_uses_secondary_monitor_bounds(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        moves = []
        sink._move_absolute = lambda x, y: moves.append((x, y)) or True
        bounds = (-1900, -100, -100, 500)
        with mock.patch.object(sm, "foreground_game_client", return_value=bounds), \
                mock.patch.object(sink, "cursor_visible", return_value=True):
            sink._click_context_button()
        expected_x, expected_y = sm.resolve_context_button_pos(bounds)
        self.assertEqual(moves, [(expected_x, expected_y)])
        self.assertEqual(sink._context_click_target, (bounds, expected_x, expected_y))

    def test_context_click_cancelled_if_window_or_cursor_changed(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        bounds = (100, 50, 1020, 650)
        sink._context_click_target = (bounds, 670, 70)
        sink._left_clicks_pending = 1
        sink._mouse_button = mock.Mock(return_value=True)
        # 光标被挪走：取消，不发送左键按下。
        with mock.patch.object(sm, "foreground_game_client", return_value=bounds), \
                mock.patch.object(sm, "cursor_pos", return_value=(300, 300)):
            sink._sync_mouse_clicks("left", 1.2, False)
        self.assertFalse(sink._mouse_button.called)
        self.assertEqual(sink._left_clicks_pending, 0)
        self.assertIsNone(sink._context_click_target)

    def test_keyup_failure_then_success_keeps_state_consistent(self):
        from gamepad import sink as sm
        sink = sm.InputSink()
        sink._keys = {sm.VK["ESC"]}
        sink._key = mock.Mock(return_value=False)
        sink.release_all()
        self.assertEqual(sink._keys, {sm.VK["ESC"]})
        self.assertTrue(sink.has_pending_release())
        sink._key = mock.Mock(return_value=True)
        sink.release_all()
        self.assertEqual(sink._keys, set())
        self.assertFalse(sink.has_pending_release())


if __name__ == "__main__":
    unittest.main(verbosity=2)
