"""Unified ContextManager shared by Input Engine, Haptic Engine, and HUD Engine.

Guarantees:
- Single authoritative source of game scene state (no conflicting state machines).
- Visual detection NEVER silently mutates user input bindings; authoritative manual/input
  modes win on conflict and disagreements are logged transparently.
- Supports confirmation frames, debounce, TTL expiration, and safe fallback.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import threading
import time
from typing import Any

from .event_bus import EventBus


class GameScene(str, Enum):
    """Canonical Petit Planet game scenes shared across all engines."""

    UNKNOWN = "UNKNOWN"
    EXPLORATION = "EXPLORATION"
    MAIN_MENU = "MAIN_MENU"
    INVENTORY = "INVENTORY"
    DIALOGUE = "DIALOGUE"
    TOOL_SELECTION = "TOOL_SELECTION"
    FARMING = "FARMING"
    BUILDING = "BUILDING"
    FISHING = "FISHING"
    MAP = "MAP"
    SETTINGS = "SETTINGS"
    LOADING = "LOADING"


SCENE_LABELS: dict[str, str] = {
    GameScene.UNKNOWN.value: "未识别 / 待机",
    GameScene.EXPLORATION.value: "自由探索",
    GameScene.MAIN_MENU.value: "主菜单",
    GameScene.INVENTORY.value: "背包界面",
    GameScene.DIALOGUE.value: "对话界面",
    GameScene.TOOL_SELECTION.value: "工具选择",
    GameScene.FARMING.value: "种植模式",
    GameScene.BUILDING.value: "建造模式",
    GameScene.FISHING.value: "钓鱼模式",
    GameScene.MAP.value: "地图界面",
    GameScene.SETTINGS.value: "设置界面",
    GameScene.LOADING.value: "加载中",
}

VALID_SCENES: frozenset[str] = frozenset(scene.value for scene in GameScene)


@dataclass(frozen=True)
class SceneSnapshot:
    scene: GameScene
    confidence: float
    source: tuple[str, ...]
    updated_at: float
    authoritative: bool = True
    build_tool_group: int = 0
    substate: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "scene": self.scene.value,
            "label": SCENE_LABELS.get(self.scene.value, self.scene.value),
            "confidence": round(float(self.confidence), 3),
            "source": list(self.source),
            "updatedAt": round(float(self.updated_at), 3),
            "authoritative": self.authoritative,
            "build_tool_group": int(self.build_tool_group),
            "substate": dict(self.substate),
        }


class ContextManager:
    """Reconciles input modes, window state, menu detection, visual recognition, and audio events."""

    VISUAL_CONFIRM_FRAMES = 2
    VISUAL_MIN_CONFIDENCE = 0.72
    VISUAL_TTL_SECONDS = 2.5
    FARMING_TIMEOUT_SECONDS = 12.0
    MAP_TIMEOUT_SECONDS = 8.0
    FISHING_TIMEOUT_SECONDS = 15.0
    SCENE_DEBOUNCE_SECONDS = 0.14

    def __init__(self, bus: EventBus | None = None) -> None:
        self._lock = threading.RLock()
        self._bus = bus
        self._snapshot = SceneSnapshot(
            scene=GameScene.UNKNOWN,
            confidence=0.0,
            source=("init",),
            updated_at=time.time(),
        )
        # Input / explicit signals (authoritative)
        self._game_running = False
        self._game_foreground = False
        self._build_mode = False
        self._build_tool_group = 0
        self._tool_wheel_held = False
        self._menu_kind = ""  # "", "bag", "bag_item", "dialog", "dialog_continue"
        self._mouse_mode = False
        self._farming_until = 0.0
        self._map_until = 0.0
        self._fishing_until = 0.0
        self._active_tool = ""

        # Optional user/preview manual scene override (explicitly marked)
        self._manual_override: GameScene | None = None

        # Visual scene detector candidate state (requires consecutive confirmation)
        self._visual_candidate: GameScene | None = None
        self._visual_streak = 0
        self._visual_confirmed: GameScene | None = None
        self._visual_confidence = 0.0
        self._visual_confirmed_at = 0.0

        # Audio / haptic events from FeedbackService
        self._recent_audio_events: deque[dict[str, Any]] = deque(maxlen=24)

        # Recorded conflicts between authoritative modes and visual proposals
        self._conflicts: deque[dict[str, Any]] = deque(maxlen=32)
        self._last_scene_change_mono = 0.0

    def set_manual_override(self, scene: str | GameScene | None, *, now: float | None = None) -> SceneSnapshot:
        """Explicitly pin a scene (or pass None/'' to return to automatic resolution)."""
        with self._lock:
            if scene is None or scene == "":
                self._manual_override = None
            else:
                self._manual_override = GameScene(scene.value if isinstance(scene, GameScene) else str(scene).upper())
            return self._recompute_locked(now=now, force=True)

    def update_window_state(
        self,
        *,
        game_running: bool,
        foreground: bool,
        now: float | None = None,
    ) -> SceneSnapshot:
        with self._lock:
            self._game_running = bool(game_running)
            self._game_foreground = bool(foreground)
            if not self._game_running:
                self._visual_confirmed = None
                self._visual_candidate = None
                self._visual_streak = 0
                self._menu_kind = ""
            return self._recompute_locked(now=now)

    def update_input_state(
        self,
        *,
        build_mode: bool,
        build_tool_group: int = 0,
        held_actions: frozenset[str] | set[str] = frozenset(),
        tapped_actions: frozenset[str] | set[str] = frozenset(),
        menu_kind: str = "",
        mouse_mode: bool = False,
        active_tool: str = "",
        now: float | None = None,
    ) -> SceneSnapshot:
        """Ingest live authoritative signals from Input Engine (called from 120 Hz daemon)."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._build_mode = bool(build_mode)
            self._build_tool_group = int(build_tool_group) % 3
            self._tool_wheel_held = "tool_wheel" in held_actions
            self._menu_kind = str(menu_kind or "")
            self._mouse_mode = bool(mouse_mode)
            if active_tool:
                self._active_tool = str(active_tool)

            # Contextual action hints (non-binding-mutating)
            all_actions = set(held_actions) | set(tapped_actions)
            if all_actions & {"precision_plant", "dig_soil", "sow_seed", "water_crop"}:
                self._farming_until = ts + self.FARMING_TIMEOUT_SECONDS
            if "map" in tapped_actions:
                self._map_until = ts + self.MAP_TIMEOUT_SECONDS
            if "close_ui" in tapped_actions or "context_exit" in tapped_actions:
                self._map_until = 0.0
            if "use_tool" in held_actions and self._active_tool == "fish" and not self._build_mode:
                self._fishing_until = ts + 4.0

            return self._recompute_locked(now=ts)

    def submit_visual_scene(
        self,
        scene: str | GameScene,
        confidence: float,
        *,
        source_tag: str = "visual_detection",
        now: float | None = None,
    ) -> SceneSnapshot:
        """Ingest a visual scene proposal with multi-frame confirmation and conflict protection."""
        ts = time.monotonic() if now is None else float(now)
        try:
            target = GameScene(scene.value if isinstance(scene, GameScene) else str(scene).upper())
        except ValueError:
            return self.snapshot()

        conf = max(0.0, min(1.0, float(confidence)))
        with self._lock:
            if conf < self.VISUAL_MIN_CONFIDENCE or target == GameScene.UNKNOWN:
                self._visual_streak = 0
                self._visual_candidate = None
                return self._recompute_locked(now=ts)

            if self._visual_candidate == target:
                self._visual_streak += 1
            else:
                self._visual_candidate = target
                self._visual_streak = 1

            if self._visual_streak >= self.VISUAL_CONFIRM_FRAMES:
                self._visual_confirmed = target
                self._visual_confidence = conf
                self._visual_confirmed_at = ts

                # Check conflict against authoritative input modes (never override them!)
                auth_scene = self._authoritative_scene_locked()
                if auth_scene is not None and auth_scene != target:
                    self._conflicts.append(
                        {
                            "time": time.time(),
                            "authoritative": auth_scene.value,
                            "proposed": target.value,
                            "confidence": round(conf, 3),
                            "source": source_tag,
                            "resolution": "kept_authoritative",
                        }
                    )
                    if self._bus is not None:
                        self._bus.publish(
                            "context.conflict",
                            self._conflicts[-1],
                            source="context_manager",
                        )
            return self._recompute_locked(now=ts)

    def submit_audio_event(
        self,
        event_name: str,
        confidence: float = 1.0,
        *,
        now: float | None = None,
    ) -> SceneSnapshot:
        """Ingest confirmed audio/haptic game events (e.g. FishingBite / FishingPull / Planting)."""
        ts = time.monotonic() if now is None else float(now)
        name = str(event_name or "").strip()
        if not name:
            return self.snapshot()
        with self._lock:
            record = {
                "event": name,
                "confidence": round(max(0.0, min(1.0, float(confidence))), 3),
                "time": time.time(),
            }
            self._recent_audio_events.append(record)
            if name in ("FishingBite", "FishingPull"):
                self._fishing_until = ts + self.FISHING_TIMEOUT_SECONDS
            elif name in ("Watering", "Planting"):
                self._farming_until = ts + self.FARMING_TIMEOUT_SECONDS
            if self._bus is not None:
                self._bus.publish("game.audio_event", record, source="feedback")
            return self._recompute_locked(now=ts)

    def invalidate_visual_cache(self) -> None:
        with self._lock:
            self._visual_candidate = None
            self._visual_streak = 0
            self._visual_confirmed = None
            self._visual_confidence = 0.0
            self._visual_confirmed_at = 0.0

    def _authoritative_scene_locked(self) -> GameScene | None:
        """Scenes backed by explicit user action or confirmed menu capture."""
        if self._manual_override is not None:
            return self._manual_override
        if self._menu_kind in ("dialog", "dialog_continue"):
            return GameScene.DIALOGUE
        if self._menu_kind in ("bag", "bag_item"):
            return GameScene.INVENTORY
        if self._tool_wheel_held:
            return GameScene.TOOL_SELECTION
        if self._build_mode:
            return GameScene.BUILDING
        return None

    def _recompute_locked(self, *, now: float | None = None, force: bool = False) -> SceneSnapshot:
        ts = time.monotonic() if now is None else float(now)
        wall = time.time()

        # Expire stale visual confirmation
        if self._visual_confirmed is not None and (ts - self._visual_confirmed_at) > self.VISUAL_TTL_SECONDS:
            self._visual_confirmed = None
            self._visual_confidence = 0.0

        sources: list[str] = []
        confidence = 0.0
        authoritative = True
        scene = GameScene.UNKNOWN

        if self._manual_override is not None:
            scene = self._manual_override
            confidence = 1.0
            sources = ["manual_override"]
        elif self._menu_kind in ("dialog", "dialog_continue"):
            scene = GameScene.DIALOGUE
            confidence = 0.98
            sources = ["menu_detection"]
        elif self._menu_kind in ("bag", "bag_item"):
            scene = GameScene.INVENTORY
            confidence = 0.98
            sources = ["menu_detection"]
        elif self._tool_wheel_held:
            scene = GameScene.TOOL_SELECTION
            confidence = 0.96
            sources = ["input_event"]
        elif self._build_mode:
            scene = GameScene.BUILDING
            confidence = 1.0
            sources = ["manual_mode"]
            if self._visual_confirmed == GameScene.BUILDING:
                sources.append("visual_detection")
        elif self._visual_confirmed is not None:
            scene = self._visual_confirmed
            confidence = self._visual_confidence
            sources = ["visual_detection"]
            authoritative = False
        elif ts < self._fishing_until:
            scene = GameScene.FISHING
            confidence = 0.88
            sources = ["audio_event" if any(e["event"] in ("FishingBite", "FishingPull") for e in self._recent_audio_events) else "input_mode"]
        elif ts < self._farming_until:
            scene = GameScene.FARMING
            confidence = 0.85
            sources = ["input_event"]
        elif ts < self._map_until:
            scene = GameScene.MAP
            confidence = 0.78
            sources = ["input_event"]
        elif self._game_running:
            scene = GameScene.EXPLORATION
            confidence = 0.9 if self._game_foreground else 0.75
            sources = ["window_state"]
        else:
            scene = GameScene.UNKNOWN
            confidence = 0.0
            sources = ["window_state"]

        # Debounce non-authoritative flapping while allowing authoritative transitions immediately
        if (
            not force
            and not authoritative
            and scene != self._snapshot.scene
            and (ts - self._last_scene_change_mono) < self.SCENE_DEBOUNCE_SECONDS
        ):
            return self._snapshot

        substate = {
            "build_mode": self._build_mode,
            "build_tool_group": self._build_tool_group,
            "menu_kind": self._menu_kind,
            "mouse_mode": self._mouse_mode,
            "game_running": self._game_running,
            "foreground": self._game_foreground,
            "manual_override": self._manual_override.value if self._manual_override else "",
            "recent_audio_event": self._recent_audio_events[-1]["event"] if self._recent_audio_events else "",
        }
        changed = (
            scene != self._snapshot.scene
            or tuple(sources) != self._snapshot.source
            or self._build_tool_group != self._snapshot.build_tool_group
            or substate != self._snapshot.substate
        )
        if not changed and not force:
            return self._snapshot

        if scene != self._snapshot.scene:
            self._last_scene_change_mono = ts

        prev_scene = self._snapshot.scene
        self._snapshot = SceneSnapshot(
            scene=scene,
            confidence=confidence,
            source=tuple(sources),
            updated_at=wall,
            authoritative=authoritative,
            build_tool_group=self._build_tool_group,
            substate=substate,
        )
        if self._bus is not None and (scene != prev_scene or force):
            self._bus.publish(
                "context.scene_changed",
                {
                    "previous": prev_scene.value,
                    **self._snapshot.as_dict(),
                },
                source="context_manager",
            )
        return self._snapshot

    def snapshot(self) -> SceneSnapshot:
        with self._lock:
            return self._snapshot

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._snapshot.as_dict(),
                "conflicts": list(self._conflicts)[-10:],
                "recent_audio_events": list(self._recent_audio_events)[-8:],
            }

    def conflicts(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._conflicts)
