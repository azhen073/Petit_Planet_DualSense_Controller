"""游戏内按键提示 HUD 单元测试：原生键名→手柄标签映射、截屏识别、覆盖绘制与配置。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import numpy as np
    from PIL import Image
except Exception:  # pragma: no cover - 精简运行环境
    np = None
    Image = None

from gamepad import hud  # noqa: E402
from gamepad.bindings import DEFAULT_BINDINGS, DEFAULT_BUILD_OVERRIDES  # noqa: E402
from gamepad.engine import ConfigStore, EngineConfig  # noqa: E402
from gamepad.model import Button, Kind  # noqa: E402
from gamepad.profiles import PROFILE_PLAYSTATION, PROFILE_SWITCH, PROFILE_XBOX, profile_for  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hud"


class HudGlyphMappingTests(unittest.TestCase):
    """原生键名 → 手柄按键标签（纯逻辑，不依赖 Pillow / Win32）。"""

    def test_xbox_defaults(self):
        glyphs = hud.native_label_glyphs(dict(DEFAULT_BINDINGS), PROFILE_XBOX)
        self.assertEqual(glyphs["Esc"], "B")
        self.assertEqual(glyphs["E"], "X")
        self.assertEqual(glyphs["Tab"], "LT")
        self.assertEqual(glyphs["C"], "→")
        self.assertEqual(glyphs["Alt"], "RS")
        self.assertEqual(glyphs["G"], "LB+↓")
        self.assertEqual(glyphs["Q"], "↑")
        self.assertEqual(glyphs["Enter"], "LB+Y")
        self.assertEqual(glyphs["F"], "A")          # 场景里的 [F] 交互/拾取提示 → A
        self.assertEqual(glyphs["F2"], "Menu")
        self.assertEqual(glyphs["F3"], "RB")
        self.assertEqual(glyphs["X"], "LB+↑")
        self.assertEqual(glyphs["L"], "LB+←")
        self.assertEqual(glyphs["K"], "Y")
        self.assertEqual(glyphs["R"], "View")       # 快速收起工具 → Back/View
        self.assertEqual(glyphs["Z"], "↓")          # 便携餐食 → 十字键↓
        self.assertEqual(glyphs["Space"], "A")      # 跳跃 / 翻越
        self.assertEqual(glyphs["1"], "LB+X")       # 种植 / 建造工具栏的数字角标
        self.assertEqual(glyphs["2"], "LB+A")
        self.assertEqual(glyphs["3"], "LB+B")
        self.assertEqual(glyphs["MOUSE_LEFT"], "RT")
        self.assertEqual(glyphs["MOUSE_RIGHT"], "LB")
        # 普通模式没有 4 号工具、F1 没有对应手柄动作：不覆盖，保留原生提示。
        self.assertNotIn("4", glyphs)
        self.assertNotIn("F1", glyphs)

    def test_playstation_labels(self):
        glyphs = hud.native_label_glyphs(dict(DEFAULT_BINDINGS), PROFILE_PLAYSTATION)
        self.assertEqual(glyphs["Esc"], "○")
        self.assertEqual(glyphs["E"], "□")
        self.assertEqual(glyphs["Tab"], "L2")
        self.assertEqual(glyphs["Alt"], "R3")
        self.assertEqual(glyphs["K"], "△")
        self.assertEqual(glyphs["F"], "×")
        self.assertEqual(glyphs["Enter"], "L1+△")
        self.assertEqual(glyphs["Space"], "×")
        self.assertEqual(glyphs["R"], "Create")
        self.assertEqual(glyphs["Z"], "↓")
        self.assertEqual(glyphs["1"], "L1+□")
        self.assertEqual(glyphs["MOUSE_LEFT"], "R2")
        self.assertEqual(glyphs["MOUSE_RIGHT"], "L1")
        self.assertEqual(glyphs["F2"], "Options")

    def test_switch_labels_follow_profile(self):
        glyphs = hud.native_label_glyphs(dict(DEFAULT_BINDINGS), PROFILE_SWITCH)
        self.assertEqual(glyphs["K"], "X")       # north -> X (任天堂布局)
        self.assertEqual(glyphs["Tab"], "ZL")
        self.assertEqual(glyphs["Alt"], "RS")
        self.assertEqual(glyphs["G"], "L+↓")
        self.assertEqual(glyphs["Space"], "B")
        self.assertEqual(glyphs["R"], "−")

    def test_chord_alias_prefers_shortest(self):
        self.assertEqual(hud.format_chord_glyph("west|r1+west", PROFILE_XBOX), "X")
        self.assertEqual(hud.format_chord_glyph("r1+west|west", PROFILE_XBOX), "X")
        self.assertEqual(hud.format_chord_glyph("l1+dpad_up", PROFILE_XBOX), "LB+↑")
        self.assertEqual(hud.format_chord_glyph("l1+dpad_up", PROFILE_PLAYSTATION), "L1+↑")
        self.assertEqual(hud.format_chord_glyph("", PROFILE_XBOX), "")
        self.assertEqual(hud.format_chord_glyph("notabutton", PROFILE_XBOX), "")
        self.assertEqual(hud.format_chord_glyph("south+notabutton", PROFILE_XBOX), "")

    def test_rebinding_changes_hint_and_unbound_skips(self):
        bindings = dict(DEFAULT_BINDINGS)
        bindings["bag"] = "r1+west"
        self.assertEqual(hud.native_label_glyphs(bindings, PROFILE_XBOX)["E"], "RB+X")
        bindings["bag"] = ""
        self.assertNotIn("E", hud.native_label_glyphs(bindings, PROFILE_XBOX))
        # 取消 phone 后 Esc 回退到 close_ui
        bindings["phone"] = ""
        bindings["context_exit"] = ""
        bindings["close_ui"] = "back"
        self.assertEqual(hud.native_label_glyphs(bindings, PROFILE_XBOX)["Esc"], "View")

    def test_build_mode_remaps_e_to_rotate(self):
        normal = hud.native_label_glyphs(dict(DEFAULT_BINDINGS), PROFILE_XBOX, build_mode=False)
        self.assertEqual(normal["E"], "X")
        effective = hud.effective_bindings_map(
            dict(DEFAULT_BINDINGS),
            {"build_rotate": "dpad_up", "bag": ""},
            build_mode=True,
            tool_group=0,
        )
        build = hud.native_label_glyphs(effective, PROFILE_XBOX, build_mode=True)
        self.assertEqual(build["E"], "↑")
        # 建造模式里 F 是「找角度回到物体」（Y），普通模式里才是交互/拾取（A）
        self.assertIn("F", build)
        build_f = hud.native_label_glyphs(
            hud.effective_bindings_map(
                dict(DEFAULT_BINDINGS), dict(DEFAULT_BUILD_OVERRIDES), build_mode=True, tool_group=0
            ),
            PROFILE_XBOX,
            build_mode=True,
        )
        self.assertEqual(build_f["F"], "Y")
        # 建造模式的工具组切换仍只激活当前组（这里只验证 helper 与 BindingStore 一致）。
        effective_build = hud.effective_bindings_map(
            dict(DEFAULT_BINDINGS), dict(DEFAULT_BUILD_OVERRIDES), build_mode=True, tool_group=1
        )
        self.assertEqual(effective_build["build_tool_1"], "")
        self.assertEqual(effective_build["build_river_1"], "dpad_up")

    def test_build_mode_remaps_tools_and_reclaim(self):
        """建造模式：数字角标变成当前工具组的工具，R 变成回收，Z 被屏蔽。"""
        effective0 = hud.effective_bindings_map(
            dict(DEFAULT_BINDINGS), dict(DEFAULT_BUILD_OVERRIDES), build_mode=True, tool_group=0
        )
        build0 = hud.native_label_glyphs(effective0, PROFILE_XBOX, build_mode=True)
        self.assertEqual((build0["1"], build0["2"], build0["3"], build0["4"]), ("↑", "↓", "→", "LB+↑"))
        self.assertEqual(build0["R"], "X")
        self.assertEqual(build0["Space"], "A")
        self.assertNotIn("Z", build0)
        # 河流 / 山体组的 1/2/3 换成该组工具；4 号移动物品在三个工具组下常驻（LB+↑）
        effective1 = hud.effective_bindings_map(
            dict(DEFAULT_BINDINGS), dict(DEFAULT_BUILD_OVERRIDES), build_mode=True, tool_group=1
        )
        build1 = hud.native_label_glyphs(effective1, PROFILE_XBOX, build_mode=True)
        self.assertEqual((build1["1"], build1["2"], build1["3"]), ("↑", "↓", "→"))
        self.assertEqual(build1["4"], "LB+↑")
        # DualSense：回收 R → □，工具 1 仍是十字键↑
        build0_ps = hud.native_label_glyphs(effective0, PROFILE_PLAYSTATION, build_mode=True)
        self.assertEqual(build0_ps["R"], "□")
        self.assertEqual(build0_ps["1"], "↑")

    def test_glyph_map_from_snapshot_uses_profile_and_falls_back(self):
        snap = {
            "profile": PROFILE_PLAYSTATION.as_dict(),
            "bindings": dict(DEFAULT_BINDINGS),
            "build_overrides": {},
            "build_mode": False,
            "build_tool_group": 0,
        }
        glyphs, kind = hud.glyph_map_from_snapshot(snap, Kind.XBOX)
        self.assertEqual(kind, Kind.PLAYSTATION)
        self.assertEqual(glyphs["E"], "□")
        # 未连接手柄（无 profile）沿用上次识别到的家族
        glyphs2, kind2 = hud.glyph_map_from_snapshot({"bindings": dict(DEFAULT_BINDINGS)}, Kind.PLAYSTATION)
        self.assertEqual(kind2, Kind.PLAYSTATION)
        self.assertEqual(glyphs2["E"], "□")
        # 默认回退 Xbox
        glyphs3, kind3 = hud.glyph_map_from_snapshot({}, Kind.XBOX)
        self.assertEqual(kind3, Kind.XBOX)
        self.assertEqual(glyphs3["Tab"], "LT")

    def test_profile_for_each_kind_matches(self):
        self.assertEqual(profile_for(Kind.XBOX), PROFILE_XBOX)
        self.assertEqual(profile_for(Kind.PLAYSTATION), PROFILE_PLAYSTATION)


class HudConfigTests(unittest.TestCase):
    def test_defaults_and_update_clamps(self):
        cfg = EngineConfig()
        self.assertTrue(cfg.hud_enabled)
        self.assertEqual(cfg.hud_opacity, 1.0)
        data = cfg.as_dict()
        self.assertIn("hud_enabled", data)
        self.assertIn("hud_opacity", data)
        cfg.update({"hud_enabled": False})
        self.assertFalse(cfg.hud_enabled)
        cfg.update({"hud_enabled": "yes"})  # 只接受严格的 True
        self.assertFalse(cfg.hud_enabled)
        cfg.update({"hud_enabled": True})
        self.assertTrue(cfg.hud_enabled)
        cfg.update({"hud_opacity": 0.2})
        self.assertEqual(cfg.hud_opacity, 0.5)
        cfg.update({"hud_opacity": 5})
        self.assertEqual(cfg.hud_opacity, 1.0)
        cfg.update({"hud_opacity": "abc"})
        self.assertEqual(cfg.hud_opacity, 1.0)
        cfg.update({"hud_opacity": 0.85})
        self.assertEqual(cfg.hud_opacity, 0.85)

    def test_config_store_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = EngineConfig()
            cfg.update({"hud_enabled": False, "hud_opacity": 0.75})
            ConfigStore(path=path).save(cfg)
            loaded = ConfigStore(path=path).load(EngineConfig())
            self.assertFalse(loaded.hud_enabled)
            self.assertEqual(loaded.hud_opacity, 0.75)

    def test_build_info_reports_hud_availability(self):
        import json

        from gamepad import __main__ as app_main
        from gamepad import __version__

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "info.json"
            old_argv = sys.argv
            try:
                sys.argv = ["gamepad", "--build-info", str(out)]
                app_main.main()
            finally:
                sys.argv = old_argv
            info = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(info["version"], __version__)
        self.assertEqual(info["hud_available"], hud.hud_available())
        self.assertIn("hud_enabled", info)


class HudWindowIdentityTests(unittest.TestCase):
    def test_workbench_window_title_not_mistaken_for_game(self):
        """PetitPad 工作台标题也含「星布谷地」，但进程是 msedge → 不得当作游戏前台。"""
        from gamepad import sink as sink_mod

        with mock.patch.object(sink_mod, "_window_process_exe", return_value="msedge.exe"), \
                mock.patch.object(sink_mod, "_window_title", return_value="PetitPad · 星布谷地原生手柄工作台"):
            self.assertFalse(sink_mod._matches_game(1234))

    def test_hub_advertises_hud_availability(self):
        from gamepad.daemon import Hub

        snap = Hub().snapshot()
        self.assertIsInstance(snap.get("hud_available"), bool)


class HudTrayToggleTests(unittest.TestCase):
    def test_tray_menu_hud_item_reflects_state_and_calls_back(self):
        from gamepad import tray as tm

        user32 = mock.MagicMock()
        user32.CreatePopupMenu.return_value = 777
        user32.GetCursorPos.return_value = 1
        toggled: list[int] = []
        enabled_state = {"value": True}
        t = tm.TrayIcon(
            user32=user32, shell32=mock.MagicMock(),
            on_toggle_hud=lambda: toggled.append(1),
            hud_enabled=lambda: enabled_state["value"],
        )
        t._show_menu(12345)
        hud_calls = [
            call.args for call in user32.AppendMenuW.call_args_list
            if len(call.args) >= 4 and call.args[2] == tm.IDM_HUD
        ]
        self.assertEqual(len(hud_calls), 1)
        self.assertTrue(hud_calls[0][1] & tm.MF_CHECKED)
        self.assertEqual(hud_calls[0][3], "游戏内按键提示 HUD")
        enabled_state["value"] = False
        user32.AppendMenuW.reset_mock()
        t._show_menu(12345)
        hud_calls = [
            call.args for call in user32.AppendMenuW.call_args_list
            if len(call.args) >= 4 and call.args[2] == tm.IDM_HUD
        ]
        self.assertFalse(hud_calls[0][1] & tm.MF_CHECKED)
        t._wnd_proc(12345, tm.WM_COMMAND, tm.IDM_HUD, 0)
        self.assertEqual(toggled, [1])

    def test_tray_menu_without_hud_callback_has_no_hud_item(self):
        from gamepad import tray as tm

        user32 = mock.MagicMock()
        user32.CreatePopupMenu.return_value = 777
        user32.GetCursorPos.return_value = 1
        t = tm.TrayIcon(user32=user32, shell32=mock.MagicMock())
        t._show_menu(12345)
        ids = [call.args[2] for call in user32.AppendMenuW.call_args_list if len(call.args) >= 4]
        self.assertNotIn(tm.IDM_HUD, ids)


@unittest.skipUnless(hud.hud_available(), "HUD 需要 Windows + Pillow + numpy")
class HudRecognitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if Image is None:
            raise unittest.SkipTest("Pillow unavailable")
        cls.rec = hud.PromptRecognizer()

    def _recognize(self, name: str, reference_width: int):
        image = Image.open(FIXTURES / name).convert("RGB")
        rgb = np.asarray(image, dtype=np.uint8)
        return self.rec.recognize(rgb, reference_width=reference_width)

    def _labels(self, prompts):
        return [p.label for p in prompts]

    def test_live_top_bar_all_labels(self):
        prompts = self._recognize("live_top.png", 1920)
        self.assertEqual(
            self._labels(prompts),
            ["F1", "F2", "F3", "X", "L", "K", "E"],
        )

    def test_live_corner_prompts(self):
        self.assertEqual(self._labels(self._recognize("live_esc.png", 1920)), ["Esc"])
        self.assertEqual(self._labels(self._recognize("live_tab.png", 1920)), ["Tab"])
        self.assertEqual(
            self._labels(self._recognize("live_bottom_left.png", 1920)),
            ["Q", "C", "Enter", "Alt"],
        )

    def test_item_tool_space_and_toolbar_badges_recognized(self):
        """场景道具 / 工具图标下方的小键帽与工具栏数字角标（实机裁片，1200p）。"""
        self.assertEqual(self._labels(self._recognize("z_key.png", 1920)), ["Z"])
        self.assertEqual(self._labels(self._recognize("r_key.png", 1920)), ["R"])
        self.assertEqual(self._labels(self._recognize("space_key.png", 1920)), ["Space"])
        self.assertEqual(self._labels(self._recognize("build_toolbar.png", 1920)), ["1", "2", "3", "4"])

    def test_scene_shortcut_keycaps_survive_scaling(self):
        """新补的 Z / R / 空格 / 数字角标在缩放到 1440p 后仍可识别。"""
        expected = {
            "z_key.png": ["Z"],
            "r_key.png": ["R"],
            "space_key.png": ["Space"],
            "build_toolbar.png": ["1", "2", "3", "4"],
        }
        for name, labels in expected.items():
            image = Image.open(FIXTURES / name).convert("RGB")
            scaled = image.resize((round(image.width * 4 / 3), round(image.height * 4 / 3)), Image.LANCZOS)
            prompts = self.rec.recognize(np.asarray(scaled, dtype=np.uint8), reference_width=2560)
            self.assertEqual(self._labels(prompts), labels, name)

    def test_live_mouse_right_icon(self):
        prompts = self._recognize("live_mouse_right.png", 1920)
        self.assertEqual(self._labels(prompts), ["MOUSE_RIGHT"])
        p = prompts[0]
        self.assertTrue(20 <= p.w <= 34 and 26 <= p.h <= 40, (p.w, p.h))

    def test_full_res_shared_labels_and_mice(self):
        """2560×1440 截图的按键帽与鼠标图标：与 1200p 是不同分辨率 / 字模来源。"""
        self.assertEqual(self._labels(self._recognize("full_esc.png", 2560)), ["Esc"])
        self.assertEqual(
            self._labels(self._recognize("full_bottom_left.png", 2560)),
            ["C", "Alt"],
        )
        self.assertEqual(
            self._labels(self._recognize("full_banner_mouse.png", 2560)),
            ["MOUSE_LEFT"],
        )
        prompts = self._recognize("full_bottom_right_mice.png", 2560)
        by_label = {p.label: p for p in prompts}
        self.assertEqual(set(by_label), {"MOUSE_LEFT", "MOUSE_RIGHT"})
        # 两个图标左右排列：左键图标在左、右键图标在右
        self.assertLess(by_label["MOUSE_LEFT"].x, by_label["MOUSE_RIGHT"].x)

    @staticmethod
    def _make_keycap(glyph_mask, pill_w=35, pill_h=27):
        """把真实字形的灰度图（高度 28px）画进原生同款深色圆角按键帽。"""
        from PIL import ImageDraw

        canvas = Image.new("RGB", (200, 80), (70, 110, 60))
        draw = ImageDraw.Draw(canvas)
        x0, y0 = 20, 20
        draw.rounded_rectangle((x0, y0, x0 + pill_w, y0 + pill_h), radius=6, fill=hud.PILL_FILL)
        mask = np.asarray(glyph_mask, dtype=np.float32)
        mh, mw = mask.shape
        arr = np.asarray(canvas).copy()
        base = np.asarray(hud.PILL_FILL, dtype=np.float32)
        ink = np.asarray(hud.PILL_TEXT, dtype=np.float32)
        off_x = x0 + (pill_w - mw) // 2
        for y in range(mh):
            for x in range(mw):
                value = float(mask[y, x])
                if value > 0.04 and 0 <= y < pill_h:
                    px, py = off_x + x, y0 + y
                    if x0 + 5 <= px <= x0 + pill_w - 5:
                        arr[py, px] = np.clip(base + (ink - base) * value, 0, 255).astype(np.uint8)
        return Image.fromarray(arr)

    def test_real_font_f_keycap_recognized_as_f_not_e(self):
        """回归：字形相近的 [F] 曾因阈值过低被认成 E（于是显示成 X），实际应识别为 F。"""
        from gamepad.hud_templates import load_templates

        template = load_templates()["F"][1]
        canvas = self._make_keycap(template)
        prompts = self.rec.recognize(np.asarray(canvas), reference_width=1920)
        self.assertEqual([p.label for p in prompts], ["F"])
        glyphs = hud.native_label_glyphs(dict(DEFAULT_BINDINGS), PROFILE_XBOX)
        self.assertEqual(glyphs[prompts[0].label], "A")

    def test_unknown_lookalike_keycaps_are_not_covered(self):
        """未内置字模的键帽与其它数字（B / O / P / T / 0 / 5~9 等）宁可不覆盖，也不能误认成已有按键。"""
        from PIL import ImageDraw, ImageFont

        font_file = Path("C:/Windows/Fonts/arialbd.ttf")
        if not font_file.is_file():
            self.skipTest("Arial Bold unavailable")
        font = ImageFont.truetype(str(font_file), 22)
        for label in ("B", "O", "P", "T", "0", "5", "6", "7", "8", "9"):
            canvas = Image.new("RGB", (200, 80), (70, 110, 60))
            draw = ImageDraw.Draw(canvas)
            bbox = font.getbbox(label)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            pill_w = max(35, tw + 24)
            draw.rounded_rectangle((20, 20, 20 + pill_w, 20 + 27), radius=6, fill=hud.PILL_FILL)
            draw.text(
                (20 + (pill_w - tw) / 2 - bbox[0], 20 + (27 - th) / 2 - bbox[1]),
                label, font=font, fill=hud.PILL_TEXT,
            )
            prompts = self.rec.recognize(np.asarray(canvas), reference_width=1920)
            self.assertEqual(prompts, [], f"{label} 不应被误识别/覆盖")

    def test_label_cache_uses_content_signature(self):
        """同位置尺寸但键名不同的按键帽不能误用缓存（模拟 F1/F2 大小相同）。"""
        image = Image.open(FIXTURES / "live_top.png").convert("RGB")
        rgb = np.asarray(image, dtype=np.uint8)
        first = self._labels(self.rec.recognize(rgb, reference_width=1920))
        self.assertIn("F1", first)
        # 把 F1 的按键帽替换成 F3 的像素（两者位置不同但尺寸一致）
        img_arr = rgb.copy()
        # live_top 中 F1 位于 x=16..63, F2=124..171, F3=231..278（y=14..42）
        f1 = img_arr[14:42, 16:63].copy()
        f3 = img_arr[14:42, 231:278].copy()
        img_arr[14:42, 16:63] = f3
        img_arr[14:42, 231:278] = f1
        swapped = {
            p.label: p.x for p in self.rec.recognize(img_arr, reference_width=1920)
            if p.label.startswith("F")
        }
        self.assertEqual(swapped, {"F3": 16, "F2": 124, "F1": 231})


@unittest.skipUnless(hud.hud_available(), "HUD 需要 Windows + Pillow + numpy")
class HudLayoutAndRenderTests(unittest.TestCase):
    def setUp(self):
        self.glyphs = hud.native_label_glyphs(dict(DEFAULT_BINDINGS), PROFILE_XBOX)

    def test_plan_chips_covers_native_prompt_and_skips_unbound(self):
        prompts = [
            hud.Prompt("E", 100, 100, 33, 28),
            hud.Prompt("F1", 200, 100, 47, 28),
            hud.Prompt("Tab", 300, 100, 61, 27),
        ]
        chips = hud.plan_chips(prompts, self.glyphs)
        self.assertEqual([c.glyph for c in chips], ["X", "LT"])
        e_chip, tab_chip = chips
        for chip, prompt in zip(chips, (prompts[0], prompts[2])):
            self.assertLessEqual(chip.x, prompt.x)
            self.assertLessEqual(chip.y, prompt.y)
            self.assertGreaterEqual(chip.x + chip.w, prompt.x + prompt.w)
            self.assertGreaterEqual(chip.y + chip.h, prompt.y + prompt.h)

    def test_compact_badge_chips_cap_growth(self):
        """工具栏数字角标与图标下小键帽的覆盖帽限制加宽，长组合键缩字号而不是盖住相邻图标。"""
        effective = hud.effective_bindings_map(
            dict(DEFAULT_BINDINGS), dict(DEFAULT_BUILD_OVERRIDES), build_mode=True, tool_group=0
        )
        build0 = hud.native_label_glyphs(effective, PROFILE_XBOX, build_mode=True)
        prompts = [
            hud.Prompt("1", 98, 2, 36, 30),
            hud.Prompt("4", 441, 4, 34, 28),
            hud.Prompt("Space", 51, 125, 63, 26),
        ]
        chips = hud.plan_chips(prompts, {**self.glyphs, "4": build0["4"]})
        self.assertEqual([c.glyph for c in chips], ["LB+X", "LB+↑", "A"])
        chip1, chip4, chip_space = chips
        self.assertLessEqual(chip1.w, round((36 + 6) * hud.COMPACT_CHIP_MAX_GROWTH))
        self.assertLessEqual(chip4.w, round((34 + 6) * hud.COMPACT_CHIP_MAX_GROWTH))
        space_pad = max(2, int(round(26 * hud.KEYCAP_PAD_RATIO)))
        self.assertEqual(chip_space.w, 63 + 2 * space_pad)  # 空格长键帽保持原生宽度
        self.assertGreater(chip1.text_height, 12)  # 缩字号后仍可读

    def test_mouse_chip_stays_compact_inside_sentence(self):
        prompts = [hud.Prompt("MOUSE_LEFT", 34, 16, 30, 38)]
        chips = hud.plan_chips(prompts, self.glyphs)
        self.assertEqual(len(chips), 1)
        chip = chips[0]
        self.assertEqual(chip.glyph, "RT")
        pad = max(2, int(round(38 * hud.MOUSE_PAD_RATIO)))
        self.assertLessEqual(chip.w, 30 + 2 * pad)
        self.assertGreaterEqual(chip.w, 30)
        # 字号为宽度让路而收缩，仍保持可读
        self.assertGreater(chip.text_height, 10)
        self.assertLess(chip.text_height, 38 * hud.MOUSE_TEXT_RATIO)

    def test_render_frame_draws_opaque_pill_text_and_transparency(self):
        chips = hud.plan_chips([hud.Prompt("E", 100, 100, 33, 28)], self.glyphs)
        chip = chips[0]
        frame = hud.render_hud_frame((400, 200), chips, opacity=1.0)
        self.assertEqual(frame.size, (400, 200))
        self.assertEqual(frame.mode, "RGBA")
        px = frame.load()
        # 画布其它区域完全透明
        self.assertEqual(px[5, 5][3], 0)
        self.assertEqual(px[395, 195][3], 0)
        # 按键帽中线上存在不透明的深色填充与米白文字
        ys = range(chip.y, chip.y + chip.h)
        colors = [px[chip.x + chip.w // 2, y] for y in ys]
        self.assertTrue(any(c[:3] == hud.PILL_FILL and c[3] == 255 for c in colors))
        textish = [
            px[x, y] for x in range(chip.x, chip.x + chip.w) for y in range(chip.y, chip.y + chip.h)
            if px[x, y][:3] == hud.PILL_TEXT
        ]
        self.assertTrue(textish, "应绘制米白色手柄字符")
        # 原按键帽区域被完全不透明的覆盖帽填满（不会透出原生字）
        for y in range(104, 125):
            self.assertEqual(px[chip.x + chip.w // 2, y][3], 255)
        # 半透明时 alpha 按比例降低
        frame_half = hud.render_hud_frame((400, 200), chips, opacity=0.5)
        alphas = {
            frame_half.load()[x, y][3]
            for x in range(chip.x, chip.x + chip.w)
            for y in range(chip.y, chip.y + chip.h)
        }
        self.assertTrue(any(100 <= a <= 155 for a in alphas), alphas)


if __name__ == "__main__":
    unittest.main()
