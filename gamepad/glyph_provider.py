"""Independent GlyphProvider for PlayStation, Xbox, Switch, Keyboard & Mouse HUD assets.

Supports:
- Built-in vector SVGs under assets/glyphs/{playstation/{dualsense,dualshock},xbox,switch/{pro_controller,joycon},keyboard,mouse,common}
- Color styles: "color" | "mono" | "light" | "dark"
- Interactive states: "normal" | "pressed" | "disabled" | "selected"
- Custom user icon packs under %LOCALAPPDATA%/PetitPad/hud_packs/<pack>/ (SVG or PNG)
- In-memory caching to avoid repeated disk I/O during HUD rendering and workbench previews
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
import sys
from typing import Any

from .controller_abstraction import PhysicalButton
from .storage_paths import user_data_dir


def default_glyphs_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "assets" / "glyphs"
    return Path(__file__).resolve().parent.parent / "assets" / "glyphs"


def custom_packs_root() -> Path:
    return user_data_dir() / "hud_packs"


VALID_THEMES = ("playstation", "xbox", "switch", "keyboard", "mouse", "common")
VALID_STYLES = ("color", "mono", "light", "dark")
VALID_STATES = ("normal", "pressed", "disabled", "selected")


class GlyphProvider:
    """Resolves, styles, and caches controller/keyboard/mouse HUD icons."""

    def __init__(
        self,
        root: Path | None = None,
        packs_root: Path | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else default_glyphs_root()
        self.packs_root = Path(packs_root) if packs_root is not None else custom_packs_root()
        self._cache: dict[tuple[str, str, str, str, str, str], tuple[bytes, str]] = {}

    def clear_cache(self) -> None:
        self._cache.clear()

    def list_custom_packs(self) -> list[str]:
        if not self.packs_root.is_dir():
            return []
        return sorted(p.name for p in self.packs_root.iterdir() if p.is_dir() and not p.name.startswith("."))

    def resolve_path(
        self,
        theme: str,
        button: PhysicalButton | str,
        *,
        variant: str = "",
        custom_pack: str = "",
    ) -> Path | None:
        norm_theme = str(theme or "xbox").strip().lower()
        key = button.value if isinstance(button, PhysicalButton) else str(button or "").strip()
        if not key or ".." in key or "/" in key or "\\" in key:
            return None

        sub_candidates: list[Path] = []
        if norm_theme == "playstation":
            v = variant if variant in ("dualsense", "dualshock") else "dualsense"
            sub_candidates.extend([Path("playstation") / v, Path("playstation") / "dualsense"])
        elif norm_theme == "switch":
            v = variant if variant in ("pro_controller", "joycon") else "pro_controller"
            sub_candidates.extend([Path("switch") / v, Path("switch") / "pro_controller"])
        elif norm_theme in ("xbox", "keyboard", "mouse", "common"):
            sub_candidates.append(Path(norm_theme))
        else:
            sub_candidates.append(Path("xbox"))

        # Check custom user pack first (supports .svg and .png overrides)
        if custom_pack and ".." not in custom_pack and "/" not in custom_pack and "\\" not in custom_pack:
            pack_dir = self.packs_root / custom_pack
            if pack_dir.is_dir():
                for sub in sub_candidates:
                    for ext in (".svg", ".png"):
                        for name in (key, key.lower(), key.upper()):
                            cand = pack_dir / sub / f"{name}{ext}"
                            if cand.is_file():
                                return cand

        for sub in sub_candidates:
            for ext in (".svg", ".png"):
                for name in (key, key.lower(), key.upper()):
                    cand = self.root / sub / f"{name}{ext}"
                    if cand.is_file():
                        return cand
        return None

    def _style_svg(self, svg_text: str, *, style: str, state: str) -> str:
        text = svg_text
        if style == "light":
            # High-contrast light porcelain badge for dark game scenes
            text = text.replace("#1C2434", "#F4F8FF").replace("#1E2636", "#F4F8FF").replace("#2A3448", "#E5EEF9")
            text = text.replace("#EBF2FF", "#1660D6").replace("#E8EFFA", "#1660D6")
            text = text.replace("#F7FAFF", "#0F2342").replace("#F4F7FC", "#0F2342").replace("#F8FAFF", "#0F2342")
        elif style == "mono":
            # Neutral monochrome high-readability white-on-slate
            for accent in ("#4CD964", "#FF5C5C", "#4DA3FF", "#F7C948", "#6BB6FF", "#FF6D6D", "#F08AD2", "#4BD7A6"):
                text = text.replace(accent, "#F4F7FC")
        elif style == "dark":
            # Deep charcoal badge for bright outdoor scenes
            text = text.replace("#1C2434", "#101724").replace("#1E2636", "#101724")

        if state == "pressed":
            text = re.sub(
                r"<svg\b",
                '<svg style="filter:brightness(1.18) drop-shadow(0 0 4px rgba(43,130,255,0.65))"',
                text,
                count=1,
            )
            text = text.replace('stroke="#EBF2FF"', 'stroke="#2B82FF"')
        elif state == "selected":
            text = text.replace('stroke="#EBF2FF"', 'stroke="#4D9BFF"')
        elif state == "disabled":
            text = re.sub(r"<svg\b", '<svg opacity="0.42"', text, count=1)
        return text

    def get_asset(
        self,
        theme: str,
        button: PhysicalButton | str,
        *,
        variant: str = "",
        style: str = "color",
        state: str = "normal",
        custom_pack: str = "",
    ) -> tuple[bytes, str] | None:
        norm_style = style if style in VALID_STYLES else "color"
        norm_state = state if state in VALID_STATES else "normal"
        key = button.value if isinstance(button, PhysicalButton) else str(button or "").strip()
        cache_key = (str(theme).lower(), key, str(variant), norm_style, norm_state, str(custom_pack))
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        path = self.resolve_path(theme, key, variant=variant, custom_pack=custom_pack)
        if path is None:
            return None

        if path.suffix.lower() == ".png":
            result = (path.read_bytes(), "image/png")
        else:
            raw = path.read_text(encoding="utf-8")
            styled = self._style_svg(raw, style=norm_style, state=norm_state)
            result = (styled.encode("utf-8"), "image/svg+xml; charset=utf-8")

        if len(self._cache) < 512:
            self._cache[cache_key] = result
        return result

    def manifest(self) -> dict[str, Any]:
        """Inventory of available glyph files by theme/variant for diagnostics & UI."""
        inventory: dict[str, list[str]] = {}
        if self.root.is_dir():
            for svg in sorted(self.root.rglob("*.svg")):
                rel = svg.relative_to(self.root)
                group = "/".join(rel.parts[:-1])
                inventory.setdefault(group, []).append(svg.stem)
        return {
            "root": str(self.root),
            "custom_packs_root": str(self.packs_root),
            "custom_packs": self.list_custom_packs(),
            "groups": {k: len(v) for k, v in inventory.items()},
            "total_assets": sum(len(v) for v in inventory.values()),
        }
