"""HUD layout, contextual prompt catalog, anchor computation, and hold/combo state engine.

All prompts resolve dynamically through BindingResolver from live BindingStore user bindings.
Never hardcodes Confirm/Cancel/Jump buttons.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .bindings import LONG_PRESS_SECONDS
from .context_manager import GameScene, SCENE_LABELS
from .controller_abstraction import BindingResolver, PhysicalButton, ResolvedPrompt, to_physical
from .hud_overlay import button_visual_kind
from .model import Button

# Scene -> ordered candidate Petit Planet action IDs (all dynamically bound via BindingResolver!)
SCENE_ACTIONS: dict[str, tuple[str, ...]] = {
    GameScene.UNKNOWN.value: ("interact", "vault", "use_tool", "tool_wheel", "bag", "context_exit"),
    GameScene.EXPLORATION.value: ("interact", "vault", "use_tool", "sprint", "tool_wheel", "bag", "map", "context_exit", "phone"),
    GameScene.TOOL_SELECTION.value: ("tool_wheel", "show_mouse", "confirm_click", "stow_tool", "context_exit"),
    GameScene.FARMING.value: ("precision_plant", "dig_soil", "sow_seed", "water_crop", "bag", "use_tool"),
    GameScene.FISHING.value: ("use_tool", "interact", "stow_tool", "context_exit", "phone"),
    GameScene.INVENTORY.value: ("confirm_click", "bag", "wheel_up", "wheel_down", "phone", "close_ui"),
    GameScene.DIALOGUE.value: ("confirm_click", "phone", "close_ui"),
    GameScene.MAP.value: ("map", "wheel_up", "wheel_down", "show_mouse", "context_exit"),
    GameScene.SETTINGS.value: ("confirm_click", "phone", "close_ui", "show_mouse"),
    GameScene.MAIN_MENU.value: ("confirm_click", "phone", "close_ui"),
    GameScene.LOADING.value: (),
}

# Building mode sub-groups match bindings.BUILD_TOOL_GROUPS (0: 道路/印花, 1: 河流, 2: 山体)
BUILD_GROUP_TITLES = ("道路 / 印花", "河流", "山体")
BUILD_GROUP_ACTIONS: tuple[tuple[str, ...], ...] = (
    ("build_tool_1", "build_tool_2", "build_tool_3", "build_tool_4", "build_rotate", "build_reclaim", "build_tool_cycle", "build_undo", "build_redo", "build_toggle"),
    ("build_river_1", "build_river_2", "build_river_3", "build_rotate", "build_reclaim", "build_tool_cycle", "build_undo", "build_redo", "build_toggle"),
    ("build_hill_1", "build_hill_2", "build_hill_3", "build_rotate", "build_reclaim", "build_tool_cycle", "build_undo", "build_redo", "build_toggle"),
)

# Concise HUD display names (cleaner than verbose workbench tooltips, still accurate)
HUD_ACTION_SHORT_LABELS: dict[str, str] = {
    "interact": "交互",
    "vault": "跳跃",
    "use_tool": "使用工具",
    "sprint": "冲刺",
    "confirm_click": "确认",
    "close_ui": "返回 / 关闭",
    "context_exit": "场景 / 返回",
    "phone": "长按手机",
    "slow_walk": "长按慢走",
    "meal": "便携餐食",
    "show_mouse": "鼠标模式",
    "stow_tool": "收起工具",
    "tool_wheel": "工具环",
    "bag": "背包",
    "map": "地图",
    "camera": "相机",
    "emote": "长按表情",
    "starbay": "星湾",
    "guidebook": "生活指南",
    "lomi_trace": "络米足迹",
    "memo": "备忘录",
    "chat": "聊天",
    "wheel_up": "拉近视角",
    "wheel_down": "拉远视角",
    "activity_center": "活动中心",
    "star_sea": "星海唤舟",
    "planet_build": "星球建设",
    "precision_plant": "精准种植",
    "dig_soil": "挖土",
    "sow_seed": "撒种",
    "water_crop": "浇水",
    "build_toggle": "长按退出建造",
    "build_rotate": "长按旋转",
    "build_focus": "回到物体",
    "build_reclaim": "回收",
    "build_tool_1": "铺路",
    "build_tool_2": "清除",
    "build_tool_3": "修整边缘",
    "build_tool_4": "移动物品",
    "build_river_1": "布置河流",
    "build_river_2": "删除水体",
    "build_river_3": "修整边缘",
    "build_hill_1": "加高地形",
    "build_hill_2": "降低地形",
    "build_hill_3": "修整边缘",
    "build_tool_cycle": "切换工具组",
    "build_undo": "撤销",
    "build_redo": "重做",
}


class HoldProgressTracker:
    """Tracks button hold durations to drive smooth circular long-press progress rings."""

    def __init__(self, threshold_seconds: float = LONG_PRESS_SECONDS) -> None:
        self.threshold = max(0.05, float(threshold_seconds))
        self._started: dict[PhysicalButton, float] = {}

    def update(self, pressed_buttons: frozenset[PhysicalButton] | set[PhysicalButton], now: float) -> dict[PhysicalButton, float]:
        for btn in list(self._started):
            if btn not in pressed_buttons:
                del self._started[btn]
        progress: dict[PhysicalButton, float] = {}
        for btn in pressed_buttons:
            started = self._started.setdefault(btn, now)
            progress[btn] = max(0.0, min(1.0, (now - started) / self.threshold))
        return progress

    def reset(self) -> None:
        self._started.clear()


def scene_title(scene: str, build_tool_group: int = 0) -> str:
    base = SCENE_LABELS.get(scene, scene)
    if scene == GameScene.BUILDING.value:
        grp = BUILD_GROUP_TITLES[int(build_tool_group) % len(BUILD_GROUP_TITLES)]
        return f"{base} · {grp}"
    return base


def _resolve_scene_layout(hud_cfg: dict[str, Any], scene: str) -> dict[str, Any]:
    layout = hud_cfg.get("layout") or {}
    scene_layouts = layout.get("sceneLayouts") or {}
    scene_key = str(scene or "").lower()
    if scene_key in scene_layouts and isinstance(scene_layouts[scene_key], dict):
        merged = dict(layout)
        merged.update(scene_layouts[scene_key])
        return merged
    return dict(layout)


def _scene_enabled(hud_cfg: dict[str, Any], scene: str) -> bool:
    scenes = hud_cfg.get("scenes") or {}
    key = str(scene or "").lower()
    entry = scenes.get(key)
    if isinstance(entry, dict) and "enabled" in entry:
        return bool(entry["enabled"])
    return True


def _estimate_item_width(prompt: ResolvedPrompt, label: str, icon_px: float, scale: float) -> float:
    glyph_w = icon_px * (1.28 if len(prompt.short_glyphs[0]) >= 3 else 1.0)
    if len(prompt.short_glyphs) >= 2:
        glyph_w += 14.0 * scale + icon_px * (1.28 if len(prompt.short_glyphs[1]) >= 3 else 1.0)
    # Approximate CJK vs ASCII text width safely
    text_units = sum(1.05 if ord(ch) > 127 else 0.58 for ch in label)
    text_w = max(40.0 * scale, text_units * 14.8 * scale)
    return round(18.0 * scale + glyph_w + 10.0 * scale + text_w + 14.0 * scale, 1)


def build_hud_items(
    *,
    hud_cfg: dict[str, Any],
    resolver: BindingResolver,
    scene: str,
    build_mode: bool,
    build_tool_group: int,
    theme: str,
    variant: str,
    nintendo_confirm_east: bool,
    client_width: int,
    client_height: int,
    dpi_scale: float,
    pressed_buttons: frozenset[PhysicalButton] = frozenset(),
    hold_progress_by_button: dict[PhysicalButton, float] | None = None,
    active_actions: frozenset[str] = frozenset(),
    active_modifiers: frozenset[PhysicalButton] = frozenset(),
) -> list[dict[str, Any]]:
    """Build positioned, DPI-scaled HUD prompt items for Mode A (Fixed) / Mode C (Context) / Hybrid."""
    mode = str(hud_cfg.get("mode") or "hybrid")
    if mode == "cover":
        # Pure Mode B renders only in-place visual covers unless custom prompts are configured
        return []
    if mode in ("context", "hybrid") and not _scene_enabled(hud_cfg, scene):
        return []

    layout = _resolve_scene_layout(hud_cfg, scene)
    hidden = set(layout.get("hiddenActions") or ())
    overrides: dict[str, dict[str, Any]] = layout.get("elementOverrides") or {}
    max_items = max(1, int(layout.get("maxItems") or 6))

    # Choose action set: Mode A uses fixed core exploration prompts; Mode C/Hybrid follows ContextManager scene
    if mode == "fixed":
        effective_scene = GameScene.BUILDING.value if build_mode else GameScene.EXPLORATION.value
    else:
        effective_scene = scene

    if effective_scene == GameScene.BUILDING.value or build_mode:
        action_ids = BUILD_GROUP_ACTIONS[int(build_tool_group) % len(BUILD_GROUP_ACTIONS)]
    else:
        action_ids = SCENE_ACTIONS.get(effective_scene, SCENE_ACTIONS[GameScene.EXPLORATION.value])

    resolved_list: list[ResolvedPrompt] = []
    for aid in action_ids:
        if aid in hidden:
            continue
        ov = overrides.get(aid) or {}
        if ov.get("hidden"):
            continue
        item = resolver.resolve_action(
            aid,
            theme=theme,
            variant=variant,
            build_mode=build_mode or effective_scene == GameScene.BUILDING.value,
            tool_group=build_tool_group,
            nintendo_confirm_east=nintendo_confirm_east,
        )
        if item is not None:
            resolved_list.append(item)
        if len(resolved_list) >= max_items:
            break

    ui_scale = float(hud_cfg.get("scale") or 1.0)
    eff_scale = max(0.55, min(3.0, float(dpi_scale) * ui_scale))
    icon_base = float(hud_cfg.get("iconSize") or 32)
    icon_px = icon_base * eff_scale
    item_h = max(32.0 * eff_scale, icon_px + 10.0 * eff_scale)
    spacing = float(layout.get("spacing") or 8) * eff_scale
    orientation = str(layout.get("orientation") or "vertical")
    anchor = str(layout.get("anchor") or "bottom_right")
    offset_x = float(layout.get("offsetX") or -24) * eff_scale
    offset_y = float(layout.get("offsetY") or -24) * eff_scale

    hold_map = hold_progress_by_button or {}
    raw_items: list[dict[str, Any]] = []
    for prompt in resolved_list:
        short_label = HUD_ACTION_SHORT_LABELS.get(prompt.action_id, prompt.action_name)
        ov = overrides.get(prompt.action_id) or {}
        local_scale = float(ov.get("scale", 1.0))
        local_opacity = float(ov.get("opacity", 1.0))
        w = _estimate_item_width(prompt, short_label, icon_px * local_scale, eff_scale * local_scale)
        h = round(item_h * local_scale, 1)

        btns = [
            {
                "physical": pb.value,
                "kind": button_visual_kind(pb, theme),
                "label": glyph,
                "full_label": full_lbl,
            }
            for pb, glyph, full_lbl in zip(prompt.physical_buttons, prompt.short_glyphs, prompt.display_labels)
        ]

        is_pressed = (
            prompt.action_id in active_actions
            or (bool(prompt.physical_buttons) and all(pb in pressed_buttons for pb in prompt.physical_buttons))
        )
        is_emphasized = bool(
            len(prompt.physical_buttons) >= 2 and prompt.physical_buttons[0] in active_modifiers
        )
        hold_prog = 0.0
        if prompt.mode == "long" and prompt.physical_buttons:
            trigger_btn = prompt.physical_buttons[-1]
            if len(prompt.physical_buttons) == 1 or prompt.physical_buttons[0] in pressed_buttons:
                hold_prog = float(hold_map.get(trigger_btn, 0.0))

        raw_items.append(
            {
                "id": prompt.action_id,
                "action_id": prompt.action_id,
                "label": short_label,
                "full_name": prompt.action_name,
                "key_label": prompt.key_label,
                "mode": prompt.mode,
                "buttons": btns,
                "width": w,
                "height": h,
                "pressed": is_pressed,
                "emphasized": is_emphasized,
                "hold_progress": round(hold_prog, 3),
                "opacity": local_opacity,
                "override": ov,
            }
        )

    # Append user custom prompts for current scene (or ALL)
    for cp in layout.get("customPrompts") or ():
        if not cp.get("visible", True):
            continue
        cscene = str(cp.get("scene") or "ALL").upper()
        if cscene not in ("ALL", effective_scene):
            continue
        btns: list[dict[str, Any]] = []
        if cp.get("actionId"):
            rp = resolver.resolve_action(
                cp["actionId"],
                theme=theme,
                variant=variant,
                build_mode=build_mode,
                tool_group=build_tool_group,
                nintendo_confirm_east=nintendo_confirm_east,
            )
            if rp is not None:
                btns = [
                    {
                        "physical": pb.value,
                        "kind": button_visual_kind(pb, theme),
                        "label": g,
                        "full_label": fl,
                    }
                    for pb, g, fl in zip(rp.physical_buttons, rp.short_glyphs, rp.display_labels)
                ]
        if not btns:
            for raw_b in cp.get("buttons") or ("FACE_SOUTH",):
                pb = to_physical(raw_b) or PhysicalButton.FACE_SOUTH
                btns.append(
                    {
                        "physical": pb.value,
                        "kind": button_visual_kind(pb, theme),
                        "label": resolver.label_for(pb, theme, short=True, variant=variant),
                        "full_label": resolver.label_for(pb, theme, short=False, variant=variant),
                    }
                )
        label = str(cp.get("label") or "自定义提示")
        local_scale = float(cp.get("scale", 1.0))
        w = round((96.0 + len(label) * 14.0) * eff_scale * local_scale, 1)
        h = round(item_h * local_scale, 1)
        raw_items.append(
            {
                "id": str(cp.get("id") or "custom"),
                "action_id": str(cp.get("actionId") or ""),
                "label": label,
                "full_name": label,
                "key_label": "",
                "mode": "tap",
                "buttons": btns,
                "width": w,
                "height": h,
                "pressed": False,
                "emphasized": False,
                "hold_progress": 0.0,
                "opacity": float(cp.get("opacity", 1.0)),
                "override": {"normX": cp.get("normX", 0.84), "normY": cp.get("normY", 0.72)},
                "custom": True,
            }
        )

    if not raw_items:
        return []

    # Separate anchored flow items vs individually positioned override items
    flow_items = [it for it in raw_items if "normX" not in it["override"] and "normY" not in it["override"]]
    free_items = [it for it in raw_items if "normX" in it["override"] or "normY" in it["override"]]

    cw = max(320, int(client_width))
    ch = max(200, int(client_height))
    margin = 12.0 * eff_scale

    # Compute total bounding box of anchored flow group
    if flow_items:
        if orientation == "horizontal":
            total_w = sum(it["width"] for it in flow_items) + spacing * max(0, len(flow_items) - 1)
            total_h = max(it["height"] for it in flow_items)
        else:
            max_w = max(it["width"] for it in flow_items)
            for it in flow_items:
                it["width"] = max_w  # Uniform card column looks crisp and cohesive
            total_w = max_w
            total_h = sum(it["height"] for it in flow_items) + spacing * max(0, len(flow_items) - 1)

        if anchor == "top_left":
            gx, gy = margin + offset_x, margin + offset_y
        elif anchor == "top_right":
            gx, gy = cw - total_w - margin + offset_x, margin + offset_y
        elif anchor == "bottom_left":
            gx, gy = margin + offset_x, ch - total_h - margin + offset_y
        elif anchor == "bottom_center":
            gx, gy = (cw - total_w) * 0.5 + offset_x, ch - total_h - margin + offset_y
        elif anchor == "right_center":
            gx, gy = cw - total_w - margin + offset_x, (ch - total_h) * 0.5 + offset_y
        elif anchor == "left_center":
            gx, gy = margin + offset_x, (ch - total_h) * 0.5 + offset_y
        else:  # bottom_right (default) or custom fallback
            gx, gy = cw - total_w - margin + offset_x, ch - total_h - margin + offset_y

        gx = max(margin, min(cw - total_w - margin, gx))
        gy = max(margin, min(ch - total_h - margin, gy))

        cur_x, cur_y = gx, gy
        for it in flow_items:
            it["px_x"] = round(cur_x, 1)
            it["px_y"] = round(cur_y, 1)
            it["norm_x"] = round(cur_x / cw, 4)
            it["norm_y"] = round(cur_y / ch, 4)
            if orientation == "horizontal":
                cur_x += it["width"] + spacing
            else:
                cur_y += it["height"] + spacing

    for it in free_items:
        ov = it["override"]
        nx = float(ov.get("normX", 0.85))
        ny = float(ov.get("normY", 0.80))
        px = max(margin, min(cw - it["width"] - margin, nx * cw - it["width"] * 0.5))
        py = max(margin, min(ch - it["height"] - margin, ny * ch - it["height"] * 0.5))
        it["px_x"] = round(px, 1)
        it["px_y"] = round(py, 1)
        it["norm_x"] = round((px + it["width"] * 0.5) / cw, 4)
        it["norm_y"] = round((py + it["height"] * 0.5) / ch, 4)

    for it in raw_items:
        it.pop("override", None)
    return raw_items
