"""Versioned, validated, self-healing JSON persistence for PetitPad HUD settings & layouts."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any

from .storage_paths import persistent_path

HUD_CONFIG_VERSION = 1
DEFAULT_HUD_CONFIG_PATH = persistent_path("hud_config.json")

VALID_THEMES = ("auto", "playstation", "xbox", "switch")
VALID_STYLES = ("color", "mono", "light", "dark")
VALID_MODES = ("fixed", "cover", "context", "hybrid")
VALID_ANCHORS = (
    "bottom_right",
    "bottom_left",
    "top_right",
    "top_left",
    "bottom_center",
    "right_center",
    "left_center",
    "custom",
)
VALID_ORIENTATIONS = ("vertical", "horizontal")
VALID_INPUT_POLICIES = ("auto", "controller", "kbm")
VALID_COVER_STRATEGIES = ("auto", "opaque", "translucent", "adjacent")

SCENE_KEYS = (
    "exploration",
    "building",
    "farming",
    "fishing",
    "inventory",
    "dialogue",
    "tool_selection",
    "map",
    "settings",
)


def default_hud_config() -> dict[str, Any]:
    return {
        "version": HUD_CONFIG_VERSION,
        "hud": {
            "enabled": True,
            "theme": "auto",
            "style": "color",
            "mode": "hybrid",
            "opacity": 0.92,
            "scale": 1.0,
            "iconSize": 32,
            "animation": True,
            "showSceneBadge": True,
            "hideOnKeyboardMouse": True,
            "inputModePolicy": "auto",
            "hideWhenInactive": True,
            "autoHideSeconds": 0.0,
            "customPack": "",
            "layout": {
                "anchor": "bottom_right",
                "offsetX": -24,
                "offsetY": -24,
                "spacing": 8,
                "maxItems": 6,
                "orientation": "vertical",
                "hiddenActions": [],
                "customPrompts": [],
                "elementOverrides": {},
                "sceneLayouts": {},
            },
            "recognition": {
                "enabled": False,
                "confidenceThreshold": 0.85,
                "captureFps": 15,
                "roi": [0.0, 0.0, 1.0, 1.0],
                "coverStrategy": "auto",
            },
            "scenes": {key: {"enabled": True} for key in SCENE_KEYS},
        },
    }


def _clamp(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(value)
        if num != num:  # NaN
            return default
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return default


def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(round(float(value)))
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return default


def _sanitize_element_overrides(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, dict[str, Any]] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(val, dict):
            continue
        entry: dict[str, Any] = {}
        if "normX" in val:
            entry["normX"] = round(_clamp(val["normX"], 0.85, 0.01, 0.99), 4)
        if "normY" in val:
            entry["normY"] = round(_clamp(val["normY"], 0.85, 0.01, 0.99), 4)
        if "scale" in val:
            entry["scale"] = round(_clamp(val["scale"], 1.0, 0.5, 2.0), 2)
        if "opacity" in val:
            entry["opacity"] = round(_clamp(val["opacity"], 1.0, 0.1, 1.0), 2)
        if "hidden" in val:
            entry["hidden"] = bool(val["hidden"])
        if entry:
            clean[key[:64]] = entry
    return clean


def _sanitize_custom_prompts(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    for idx, item in enumerate(raw[:24]):
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or f"custom-{idx + 1}")[:48]
        label = str(item.get("label") or "").strip()[:48]
        action_id = str(item.get("actionId") or "").strip()[:48]
        raw_btns = item.get("buttons")
        buttons = [str(b).strip().upper()[:32] for b in raw_btns[:2]] if isinstance(raw_btns, list) else []
        if not label and not action_id:
            continue
        result.append(
            {
                "id": pid,
                "label": label or action_id,
                "actionId": action_id,
                "buttons": buttons,
                "scene": str(item.get("scene") or "ALL").upper()[:32],
                "normX": round(_clamp(item.get("normX"), 0.84, 0.02, 0.98), 4),
                "normY": round(_clamp(item.get("normY"), 0.72, 0.02, 0.98), 4),
                "scale": round(_clamp(item.get("scale"), 1.0, 0.5, 2.0), 2),
                "opacity": round(_clamp(item.get("opacity"), 1.0, 0.1, 1.0), 2),
                "visible": bool(item.get("visible", True)),
            }
        )
    return result


def _sanitize_layout_block(raw: Any, base: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    if not isinstance(raw, dict):
        return out
    if raw.get("anchor") in VALID_ANCHORS:
        out["anchor"] = raw["anchor"]
    if "offsetX" in raw:
        out["offsetX"] = _clamp_int(raw["offsetX"], out["offsetX"], -1000, 1000)
    if "offsetY" in raw:
        out["offsetY"] = _clamp_int(raw["offsetY"], out["offsetY"], -1000, 1000)
    if "spacing" in raw:
        out["spacing"] = _clamp_int(raw["spacing"], out["spacing"], 2, 36)
    if "maxItems" in raw:
        out["maxItems"] = _clamp_int(raw["maxItems"], out["maxItems"], 1, 16)
    if raw.get("orientation") in VALID_ORIENTATIONS:
        out["orientation"] = raw["orientation"]
    if isinstance(raw.get("hiddenActions"), list):
        out["hiddenActions"] = sorted({str(a).strip()[:64] for a in raw["hiddenActions"] if isinstance(a, str) and a.strip()})
    if "customPrompts" in raw:
        out["customPrompts"] = _sanitize_custom_prompts(raw["customPrompts"])
    if "elementOverrides" in raw:
        out["elementOverrides"] = _sanitize_element_overrides(raw["elementOverrides"])
    return out


def validate_hud_config(raw: Any, *, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and merge incoming HUD config patch onto base/defaults safely."""
    out = copy.deepcopy(base) if isinstance(base, dict) else default_hud_config()
    if not isinstance(raw, dict):
        return out

    # Support both top-level {"version": 1, "hud": {...}} and direct hud patch {"theme": "xbox", ...}
    src = raw.get("hud") if isinstance(raw.get("hud"), dict) else raw
    hud = out["hud"]

    if "enabled" in src:
        hud["enabled"] = bool(src["enabled"])
    if src.get("theme") in VALID_THEMES:
        hud["theme"] = src["theme"]
    if src.get("style") in VALID_STYLES:
        hud["style"] = src["style"]
    if src.get("mode") in VALID_MODES:
        hud["mode"] = src["mode"]
    if "opacity" in src:
        hud["opacity"] = round(_clamp(src["opacity"], hud["opacity"], 0.15, 1.0), 2)
    if "scale" in src:
        hud["scale"] = round(_clamp(src["scale"], hud["scale"], 0.6, 2.0), 2)
    if "iconSize" in src:
        hud["iconSize"] = _clamp_int(src["iconSize"], hud["iconSize"], 20, 56)
    if "animation" in src:
        hud["animation"] = bool(src["animation"])
    if "showSceneBadge" in src:
        hud["showSceneBadge"] = bool(src["showSceneBadge"])
    if "hideOnKeyboardMouse" in src:
        hud["hideOnKeyboardMouse"] = bool(src["hideOnKeyboardMouse"])
    if src.get("inputModePolicy") in VALID_INPUT_POLICIES:
        hud["inputModePolicy"] = src["inputModePolicy"]
    if "hideWhenInactive" in src:
        hud["hideWhenInactive"] = bool(src["hideWhenInactive"])
    if "autoHideSeconds" in src:
        hud["autoHideSeconds"] = round(_clamp(src["autoHideSeconds"], hud["autoHideSeconds"], 0.0, 60.0), 1)
    if isinstance(src.get("customPack"), str):
        pack = src["customPack"].strip()
        if ".." not in pack and "/" not in pack and "\\" not in pack:
            hud["customPack"] = pack[:64]

    if isinstance(src.get("layout"), dict):
        raw_layout = src["layout"]
        hud["layout"] = _sanitize_layout_block(raw_layout, hud["layout"])
        raw_scene_layouts = raw_layout.get("sceneLayouts")
        if isinstance(raw_scene_layouts, dict):
            cleaned_scenes: dict[str, dict[str, Any]] = dict(hud["layout"].get("sceneLayouts") or {})
            for skey, sblock in raw_scene_layouts.items():
                sk = str(skey).strip().lower()
                if sk in SCENE_KEYS and isinstance(sblock, dict):
                    base_sl = {
                        "anchor": hud["layout"]["anchor"],
                        "offsetX": hud["layout"]["offsetX"],
                        "offsetY": hud["layout"]["offsetY"],
                        "spacing": hud["layout"]["spacing"],
                        "maxItems": hud["layout"]["maxItems"],
                        "orientation": hud["layout"]["orientation"],
                        "hiddenActions": [],
                        "customPrompts": [],
                        "elementOverrides": {},
                    }
                    cleaned_scenes[sk] = _sanitize_layout_block(sblock, base_sl)
            hud["layout"]["sceneLayouts"] = cleaned_scenes

    if isinstance(src.get("recognition"), dict):
        rec = src["recognition"]
        dst = hud["recognition"]
        if "enabled" in rec:
            dst["enabled"] = bool(rec["enabled"])
        if "confidenceThreshold" in rec:
            dst["confidenceThreshold"] = round(_clamp(rec["confidenceThreshold"], dst["confidenceThreshold"], 0.50, 0.99), 2)
        if "captureFps" in rec:
            dst["captureFps"] = _clamp_int(rec["captureFps"], dst["captureFps"], 1, 30)
        if isinstance(rec.get("roi"), (list, tuple)) and len(rec["roi"]) == 4:
            rx = round(_clamp(rec["roi"][0], 0.0, 0.0, 0.95), 3)
            ry = round(_clamp(rec["roi"][1], 0.0, 0.0, 0.95), 3)
            rw = round(_clamp(rec["roi"][2], 1.0, 0.05, 1.0 - rx), 3)
            rh = round(_clamp(rec["roi"][3], 1.0, 0.05, 1.0 - ry), 3)
            dst["roi"] = [rx, ry, rw, rh]
        if rec.get("coverStrategy") in VALID_COVER_STRATEGIES:
            dst["coverStrategy"] = rec["coverStrategy"]

    if isinstance(src.get("scenes"), dict):
        for skey in SCENE_KEYS:
            incoming = src["scenes"].get(skey)
            if isinstance(incoming, dict) and "enabled" in incoming:
                hud["scenes"][skey] = {"enabled": bool(incoming["enabled"])}

    out["version"] = HUD_CONFIG_VERSION
    return out


class HudConfigStore:
    """Atomic, version-checked HUD configuration persistence with corrupt-file backup recovery."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_HUD_CONFIG_PATH
        self.data: dict[str, Any] = default_hud_config()
        self.last_error: str = ""
        self.load()

    def load(self) -> dict[str, Any]:
        if not self.path or not self.path.is_file():
            return self.as_dict()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            self.last_error = f"HUD 配置文件损坏，已备份并恢复默认：{exc}"
            self._backup_corrupt()
            self.data = default_hud_config()
            return self.as_dict()

        if not isinstance(raw, dict):
            self.last_error = "HUD 配置格式异常，已恢复默认"
            self._backup_corrupt()
            self.data = default_hud_config()
            return self.as_dict()

        self.data = validate_hud_config(raw, base=default_hud_config())
        self.last_error = ""
        return self.as_dict()

    def _backup_corrupt(self) -> None:
        try:
            backup = self.path.with_suffix(f".corrupt-{int(time.time())}.bak")
            shutil.copy2(self.path, backup)
        except OSError:
            pass

    def update(self, patch: dict[str, Any], *, persist: bool = True) -> dict[str, Any]:
        self.data = validate_hud_config(patch, base=self.data)
        if persist:
            self.save()
        return self.as_dict()

    def reset(self, *, persist: bool = True) -> dict[str, Any]:
        self.data = default_hud_config()
        if persist:
            self.save()
        return self.as_dict()

    def export_layout(self) -> dict[str, Any]:
        return {
            "version": HUD_CONFIG_VERSION,
            "kind": "petitpad-hud-layout",
            "layout": copy.deepcopy(self.data["hud"]["layout"]),
            "scenes": copy.deepcopy(self.data["hud"]["scenes"]),
        }

    def import_layout(self, payload: dict[str, Any], *, persist: bool = True) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("导入的布局数据必须是 JSON 对象")
        layout = payload.get("layout") if isinstance(payload.get("layout"), dict) else payload
        patch: dict[str, Any] = {"layout": layout}
        if isinstance(payload.get("scenes"), dict):
            patch["scenes"] = payload["scenes"]
        return self.update({"hud": patch}, persist=persist)

    def save(self) -> None:
        if not self.path:
            return
        encoded = json.dumps(self.data, ensure_ascii=False, indent=2)
        tmp_path: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = fh.name
                fh.write(encoded)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
            tmp_path = None
        except OSError as exc:
            self.last_error = f"保存 HUD 配置失败：{exc}"
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.data)
