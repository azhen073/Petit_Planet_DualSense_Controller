"""Fault-isolated HUD Engine service coordinating overlay, context, bindings, input mode & recognition."""
from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time
from typing import Any

from .bindings import BindingStore
from .context_manager import ContextManager, GameScene
from .controller_abstraction import BindingResolver, ControllerDetector, PhysicalButton, to_physical
from .event_bus import EventBus
from .glyph_provider import GlyphProvider
from .hud_capture import WindowCapturer
from .hud_config import HudConfigStore
from .hud_engine import HoldProgressTracker, build_hud_items, scene_title
from .hud_overlay import NativeOverlayRenderer, OverlayRenderFrame
from .hud_recognition import UiRecognizer
from .input_mode import InputModeDetector
from .model import Device, Kind, Reading
from .sink import game_window_metrics


def _process_resource_metrics() -> dict[str, Any]:
    """Read real process RSS memory (MB) via Windows GetProcessMemoryInfo (no fabricated metrics)."""
    if sys.platform != "win32":
        return {"memory_mb": None}
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        proc = kernel32.GetCurrentProcess()
        pmc = PROCESS_MEMORY_COUNTERS(cb=ctypes.sizeof(PROCESS_MEMORY_COUNTERS))
        if psapi.GetProcessMemoryInfo(proc, ctypes.byref(pmc), pmc.cb):
            return {"memory_mb": round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)}
    except Exception:
        pass
    return {"memory_mb": None}


class HudService:
    """Top-level HUD service with strict thread & exception isolation from Input and Haptic engines."""

    def __init__(
        self,
        *,
        binding_store: BindingStore,
        context_manager: ContextManager | None = None,
        event_bus: EventBus | None = None,
        config_store: HudConfigStore | None = None,
        glyph_provider: GlyphProvider | None = None,
        overlay: NativeOverlayRenderer | None = None,
        capturer: WindowCapturer | None = None,
        recognizer: UiRecognizer | None = None,
        allow_native: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self.event_bus = event_bus or EventBus()
        self.context = context_manager or ContextManager(self.event_bus)
        self.binding_store = binding_store
        self.resolver = BindingResolver(binding_store)
        self.config_store = config_store or HudConfigStore()
        self.glyphs = glyph_provider or GlyphProvider()
        self.detector = ControllerDetector()
        self.input_mode = InputModeDetector(self.event_bus, enable_raw_input=allow_native)
        self.hold_tracker = HoldProgressTracker()

        self._allow_native = bool(allow_native)
        self.overlay = overlay or NativeOverlayRenderer(allow_native=allow_native)
        self.capturer = capturer or WindowCapturer(allow_native=allow_native)
        self.recognizer = recognizer or UiRecognizer()

        self._apply_config_side_effects_locked()

        self._edit_mode = False
        self._running = False
        self._stop_event = threading.Event()
        self._sync_thread: threading.Thread | None = None
        self._vision_thread: threading.Thread | None = None

        # Live input snapshot pushed from 120 Hz Daemon (O(1), lock-light)
        self._last_input_mono = 0.0
        self._pressed_physical: frozenset[PhysicalButton] = frozenset()
        self._active_modifiers_physical: frozenset[PhysicalButton] = frozenset()
        self._active_actions: frozenset[str] = frozenset()
        self._build_mode = False
        self._build_tool_group = 0
        self._nintendo_confirm_east = False
        self._switch_swap_active = False
        self._window_metrics: dict[str, Any] = game_window_metrics(0)
        self._latest_items: list[dict[str, Any]] = []
        self._latest_covers: list[dict[str, Any]] = []
        self._latest_scene = GameScene.UNKNOWN.value
        self._errors: deque[dict[str, Any]] = deque(maxlen=24)

        # Invalidate visual target cache when scene changes
        self.event_bus.subscribe("context.scene_changed", self._on_scene_changed)

    def _on_scene_changed(self, _event) -> None:
        try:
            self.recognizer.invalidate()
        except Exception:
            pass

    def _record_error(self, stage: str, exc: BaseException | str) -> None:
        text = str(exc)
        with self._lock:
            entry = {"time": time.time(), "stage": stage, "error": text}
            if not self._errors or self._errors[-1]["error"] != text:
                self._errors.append(entry)
        self.event_bus.publish("hud.error", {"stage": stage, "error": text}, source="hud_service")

    def _apply_config_side_effects_locked(self) -> None:
        hud = self.config_store.data["hud"]
        self.detector.set_theme_preference(hud["theme"])
        self.input_mode.set_policy(hud["inputModePolicy"])

    def start(self, *, enable_native: bool | None = None) -> None:
        """Start background overlay, raw-input, and vision threads safely."""
        with self._lock:
            if self._running:
                return
            if enable_native is not None:
                self._allow_native = bool(enable_native)
                self.overlay._allow_native = self._allow_native
                self.input_mode._enable_raw_input = bool(self._allow_native and sys.platform == "win32")
                if hasattr(self.capturer, "set_allow_native"):
                    self.capturer.set_allow_native(self._allow_native)
            self._stop_event.clear()
            self._running = True

        try:
            self.input_mode.start()
        except Exception as exc:
            self._record_error("input_mode", exc)

        if self._allow_native:
            try:
                if not self.overlay.start() and self.overlay.error:
                    self._record_error("overlay_init", self.overlay.error)
            except Exception as exc:
                self._record_error("overlay_init", exc)

        self._sync_thread = threading.Thread(target=self._sync_loop, name="petitpad-hud-sync", daemon=True)
        self._sync_thread.start()
        self._vision_thread = threading.Thread(target=self._vision_loop, name="petitpad-hud-vision", daemon=True)
        self._vision_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._running = False
            self._edit_mode = False
        if self._sync_thread is not None and self._sync_thread.is_alive():
            self._sync_thread.join(timeout=1.5)
        if self._vision_thread is not None and self._vision_thread.is_alive():
            self._vision_thread.join(timeout=1.5)
        try:
            self.overlay.stop()
        except Exception:
            pass
        try:
            self.input_mode.stop()
        except Exception:
            pass

    def note_synthetic_output(self) -> None:
        """Called by InputSink._send() whenever PetitPad emits a synthetic SendInput event."""
        self.input_mode.note_synthetic_output()

    def clear_input(
        self,
        *,
        device: Device | None = None,
        all_devices: list[Device] | tuple[Device, ...] = (),
        game_hwnd: int = 0,
        game_running: bool = False,
        foreground: bool = False,
        now: float | None = None,
    ) -> None:
        """Clear live button highlights, active actions, and hold rings on pause/disconnect/capture."""
        try:
            ts = time.monotonic() if now is None else float(now)
            if device is not None or all_devices:
                self.detector.update(device, all_devices, None, now=ts)
            with self._lock:
                self._pressed_physical = frozenset()
                self._active_modifiers_physical = frozenset()
                self._active_actions = frozenset()
                self._switch_swap_active = False
                self.hold_tracker.reset()
                if not game_running:
                    self._window_metrics = {**self._window_metrics, "running": False, "foreground": False, "hwnd": 0}
                elif game_hwnd:
                    self._window_metrics = {**self._window_metrics, "running": True, "foreground": bool(foreground), "hwnd": int(game_hwnd)}
        except Exception as exc:
            self._record_error("clear_input", exc)

    def publish_input(
        self,
        *,
        device: Device | None,
        all_devices: list[Device] | tuple[Device, ...],
        reading: Reading | None,
        pressed_buttons: frozenset,
        active_actions: frozenset[str],
        active_modifiers: frozenset,
        build_mode: bool,
        build_tool_group: int,
        nintendo_confirm_east: bool,
        game_hwnd: int = 0,
        game_running: bool = False,
        foreground: bool = False,
        now: float | None = None,
    ) -> None:
        """Non-blocking O(1) ingestion hook called from Daemon.step(). Never raises."""
        try:
            ts = time.monotonic() if now is None else float(now)
            self.detector.update(device, all_devices, reading, now=ts)
            self.input_mode.note_controller_reading(reading, now=ts)

            phys_pressed = frozenset(p for b in pressed_buttons if (p := to_physical(b)) is not None)
            phys_mods = frozenset(p for b in active_modifiers if (p := to_physical(b)) is not None)
            stick_or_trigger_active = bool(
                reading is not None
                and reading.connected
                and getattr(reading, "data_ok", True)
                and (
                    abs(reading.left_x) > 0.25
                    or abs(reading.left_y) > 0.25
                    or abs(reading.right_x) > 0.25
                    or abs(reading.right_y) > 0.25
                    or reading.left_trigger > 0.20
                    or reading.right_trigger > 0.20
                    or getattr(reading, "touch_active", False)
                )
            )
            is_switch_dev = bool(
                (reading is not None and reading.kind == Kind.SWITCH)
                or (device is not None and device.kind == Kind.SWITCH)
            )
            with self._lock:
                if phys_pressed or stick_or_trigger_active:
                    self._last_input_mono = ts
                self._pressed_physical = phys_pressed
                self._active_modifiers_physical = phys_mods
                self._active_actions = frozenset(active_actions)
                self._build_mode = bool(build_mode)
                self._build_tool_group = int(build_tool_group) % 3
                self._nintendo_confirm_east = bool(nintendo_confirm_east)
                self._switch_swap_active = bool(nintendo_confirm_east and is_switch_dev)
                if not game_running:
                    self._window_metrics = {**self._window_metrics, "running": False, "foreground": False, "hwnd": 0}
                elif game_hwnd:
                    self._window_metrics = {**self._window_metrics, "running": True, "foreground": bool(foreground), "hwnd": int(game_hwnd)}
        except Exception as exc:
            self._record_error("publish_input", exc)

    def _sync_loop(self) -> None:
        """Tracks game window geometry (~30 Hz) and pushes resolved HUD items/covers to PetitHud.dll."""
        next_win_poll = 0.0
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            try:
                self._sync_once(t0, poll_window=(t0 >= next_win_poll))
                if t0 >= next_win_poll:
                    next_win_poll = t0 + 0.032  # ~31 Hz window follow (< 50ms target!)
            except Exception as exc:
                self._record_error("sync_loop", exc)
            elapsed = time.monotonic() - t0
            self._stop_event.wait(max(0.005, 0.016 - elapsed))

    def _sync_once(self, now: float, *, poll_window: bool = True) -> OverlayRenderFrame:
        hud_cfg = self.config_store.data["hud"]
        if poll_window:
            metrics = game_window_metrics()
            with self._lock:
                self._window_metrics = metrics
            self.context.update_window_state(
                game_running=bool(metrics["running"]),
                foreground=bool(metrics["foreground"]),
                now=now,
            )
        else:
            with self._lock:
                metrics = dict(self._window_metrics)

        # Consume native overlay edit-mode events through dedicated single-consumer API so
        # read-only /api/hud/state polling can never steal Esc exit or drag deltas.
        edit_ev = (
            self.overlay.consume_edit_events()
            if hasattr(self.overlay, "consume_edit_events")
            else self.overlay.stats()
        )
        if edit_ev.get("edit_exit_requested"):
            with self._lock:
                self._edit_mode = False
        drag_dx = float(edit_ev.get("drag_dx") or 0.0)
        drag_dy = float(edit_ev.get("drag_dy") or 0.0)
        if abs(drag_dx) > 0.5 or abs(drag_dy) > 0.5:
            scale = max(0.5, float(metrics.get("scale", 1.0)) * float(hud_cfg.get("scale", 1.0)))
            cur_layout = hud_cfg["layout"]
            self.config_store.update(
                {
                    "hud": {
                        "layout": {
                            "offsetX": round(cur_layout["offsetX"] + drag_dx / scale),
                            "offsetY": round(cur_layout["offsetY"] + drag_dy / scale),
                        }
                    }
                },
                persist=True,
            )
            hud_cfg = self.config_store.data["hud"]

        det_state = self.detector.state()
        ctx_snap = self.context.snapshot()
        with self._lock:
            pressed = self._pressed_physical
            active_actions = self._active_actions
            active_mods = self._active_modifiers_physical
            build_mode = self._build_mode
            tool_group = self._build_tool_group
            nintendo_east = self._nintendo_confirm_east
            switch_swap_active = self._switch_swap_active
            edit_mode = self._edit_mode
            last_input = self._last_input_mono

        theme = det_state["active_theme"]
        variant = det_state["active_variant"]
        if switch_swap_active and theme != "switch":
            # User forced a non-Switch glyph theme while playing with Nintendo confirm-east swap:
            # align pressed/modifier buttons to BindingResolver's logical face mapping to avoid double-highlight.
            def _swap_se(btns: frozenset[PhysicalButton]) -> frozenset[PhysicalButton]:
                if PhysicalButton.FACE_SOUTH not in btns and PhysicalButton.FACE_EAST not in btns:
                    return btns
                s = set(btns)
                has_s = PhysicalButton.FACE_SOUTH in s
                has_e = PhysicalButton.FACE_EAST in s
                s.discard(PhysicalButton.FACE_SOUTH)
                s.discard(PhysicalButton.FACE_EAST)
                if has_e:
                    s.add(PhysicalButton.FACE_SOUTH)
                if has_s:
                    s.add(PhysicalButton.FACE_EAST)
                return frozenset(s)

            pressed = _swap_se(pressed)
            active_mods = _swap_se(active_mods)

        hold_progress = self.hold_tracker.update(pressed, now)

        # Visibility decision
        enabled = bool(hud_cfg.get("enabled", True))
        win_ok = bool(metrics.get("running") and not metrics.get("minimized") and metrics.get("width", 0) >= 64)
        fg_ok = bool(metrics.get("foreground")) or not bool(hud_cfg.get("hideWhenInactive", True)) or edit_mode
        kbm_hidden = self.input_mode.should_hide_hud(hide_on_kbm=bool(hud_cfg.get("hideOnKeyboardMouse", True))) and not edit_mode
        auto_hide_s = float(hud_cfg.get("autoHideSeconds") or 0.0)
        idle_hidden = bool(auto_hide_s > 0.0 and last_input > 0.0 and (now - last_input) > auto_hide_s and not edit_mode)
        visible = bool(enabled and win_ok and fg_ok and not kbm_hidden and not idle_hidden)

        cw = max(320, int(metrics.get("width") or 1280))
        ch = max(200, int(metrics.get("height") or 720))
        dpi_scale = float(metrics.get("scale") or 1.0)

        items = build_hud_items(
            hud_cfg=hud_cfg,
            resolver=self.resolver,
            scene=ctx_snap.scene.value,
            build_mode=build_mode,
            build_tool_group=tool_group,
            theme=theme,
            variant=variant,
            nintendo_confirm_east=nintendo_east,
            client_width=cw,
            client_height=ch,
            dpi_scale=dpi_scale,
            pressed_buttons=pressed,
            hold_progress_by_button=hold_progress,
            active_actions=active_actions,
            active_modifiers=active_mods,
        )

        mode = str(hud_cfg.get("mode") or "hybrid")
        covers: list[dict[str, Any]] = []
        if mode in ("cover", "hybrid") and hud_cfg["recognition"].get("enabled"):
            targets = [t for t in self.recognizer.tracker.all_tracks() if t.confirmed]
            covers = self.recognizer.build_covers(
                targets,
                resolver=self.resolver,
                theme=theme,
                variant=variant,
                build_mode=build_mode,
                tool_group=tool_group,
                nintendo_confirm_east=nintendo_east,
                pressed_buttons=pressed,
                hold_progress_by_button=hold_progress,
            )

        frame = OverlayRenderFrame(
            visible=visible,
            edit_mode=edit_mode,
            x=int(metrics.get("left") or 0),
            y=int(metrics.get("top") or 0),
            width=cw,
            height=ch,
            dpi_scale=dpi_scale,
            global_opacity=float(hud_cfg.get("opacity") or 0.92),
            ui_scale=float(hud_cfg.get("scale") or 1.0),
            theme=theme,
            style=str(hud_cfg.get("style") or "color"),
            animate=bool(hud_cfg.get("animation", True)),
            scene_badge_visible=bool(hud_cfg.get("showSceneBadge", True)),
            scene_title=scene_title(ctx_snap.scene.value, tool_group),
            items=items,
            covers=covers,
        )

        with self._lock:
            self._latest_items = items
            self._latest_covers = covers
            self._latest_scene = ctx_snap.scene.value

        if self.overlay.available:
            self.overlay.submit(frame)
        return frame

    def _vision_loop(self) -> None:
        """Window-targeted capture + template matching loop decoupled from rendering and input."""
        while not self._stop_event.is_set():
            hud_cfg = self.config_store.data["hud"]
            rec = hud_cfg["recognition"]
            mode = str(hud_cfg.get("mode") or "hybrid")
            active = bool(
                hud_cfg.get("enabled")
                and rec.get("enabled")
                and mode in ("cover", "hybrid")
                and self.recognizer.templates
            )
            if not active:
                self._stop_event.wait(0.20)
                continue

            fps = max(1, min(30, int(rec.get("captureFps") or 15)))
            period = 1.0 / fps
            t0 = time.monotonic()
            try:
                with self._lock:
                    metrics = dict(self._window_metrics)
                if metrics.get("running") and metrics.get("foreground") and not metrics.get("minimized"):
                    roi = tuple(float(v) for v in rec.get("roi") or (0.0, 0.0, 1.0, 1.0))
                    frame = self.capturer.capture(int(metrics["hwnd"]), roi=roi)
                    if frame is not None:
                        confirmed = self.recognizer.detect_frame(
                            frame,
                            confidence_threshold=float(rec.get("confidenceThreshold") or 0.85),
                            preferred_strategy=str(rec.get("coverStrategy") or "auto"),
                            now=t0,
                        )
                        # Forward optional scene hint without ever overriding authoritative modes
                        for tr in confirmed:
                            for tpl in self.recognizer.templates:
                                if tpl.template_id == tr.template_id and tpl.scene_hint:
                                    self.context.submit_visual_scene(tpl.scene_hint, tr.confidence, now=t0)
                                    break
                else:
                    self.recognizer.invalidate()
            except Exception as exc:
                self._record_error("vision_loop", exc)

            elapsed = time.monotonic() - t0
            self._stop_event.wait(max(0.01, period - elapsed))

    # ---- Workbench & API Commands ----

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            updated = self.config_store.update(patch, persist=True)
            self._apply_config_side_effects_locked()
        self.event_bus.publish("hud.config_changed", updated["hud"], source="hud_service")
        return updated

    def reset_config(self) -> dict[str, Any]:
        with self._lock:
            updated = self.config_store.reset(persist=True)
            self._apply_config_side_effects_locked()
            self._edit_mode = False
        self.event_bus.publish("hud.config_changed", updated["hud"], source="hud_service")
        return updated

    def set_edit_mode(self, active: bool) -> bool:
        with self._lock:
            self._edit_mode = bool(active)
            return self._edit_mode

    def export_layout(self) -> dict[str, Any]:
        with self._lock:
            return self.config_store.export_layout()

    def import_layout(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            updated = self.config_store.import_layout(payload, persist=True)
            self._apply_config_side_effects_locked()
        self.event_bus.publish("hud.config_changed", updated["hud"], source="hud_service")
        return updated

    def reload_templates(self) -> int:
        return self.recognizer.reload_templates()

    def preview_frame(self, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """Generate a real-binding workbench preview frame, explicitly flagged as preview (not live game)."""
        opts = options or {}
        cfg = self.config_store.as_dict()["hud"]
        if opts.get("mode") in ("fixed", "cover", "context", "hybrid"):
            cfg["mode"] = opts["mode"]
        if "opacity" in opts:
            cfg["opacity"] = float(opts["opacity"])
        if "scale" in opts:
            cfg["scale"] = float(opts["scale"])
        if "iconSize" in opts:
            cfg["iconSize"] = int(opts["iconSize"])
        if "style" in opts:
            cfg["style"] = str(opts["style"])
        if isinstance(opts.get("layout"), dict):
            cfg["layout"] = {**cfg["layout"], **opts["layout"]}

        det = self.detector.state()
        req_theme = str(opts.get("theme") or cfg.get("theme") or "auto").lower()
        if req_theme == "auto":
            theme = det["active_theme"]
            variant = det["active_variant"]
        else:
            theme = req_theme if req_theme in ("playstation", "xbox", "switch") else "xbox"
            variant = str(opts.get("variant") or {
                "playstation": "dualsense",
                "xbox": "default",
                "switch": "pro_controller",
            }[theme])

        scene = str(opts.get("scene") or self.context.snapshot().scene.value or GameScene.EXPLORATION.value).upper()
        if scene == GameScene.UNKNOWN.value:
            scene = GameScene.EXPLORATION.value
        build_mode = scene == GameScene.BUILDING.value
        tool_group = int(opts.get("build_tool_group", self._build_tool_group)) % 3
        width = max(480, min(3840, int(opts.get("width", 1280))))
        height = max(270, min(2160, int(opts.get("height", 720))))
        dpi_scale = float(opts.get("dpi_scale", 1.0))

        # Optional preview interactive states (combo / hold / pressed demo)
        pressed_set: set[PhysicalButton] = set()
        hold_map: dict[PhysicalButton, float] = {}
        active_mods: set[PhysicalButton] = set()
        if opts.get("demo_pressed"):
            pb = to_physical(opts["demo_pressed"])
            if pb is not None:
                pressed_set.add(pb)
        if opts.get("demo_combo"):
            active_mods.add(PhysicalButton.LEFT_BUMPER)
            pressed_set.add(PhysicalButton.LEFT_BUMPER)
        if opts.get("demo_hold"):
            hold_val = max(0.0, min(1.0, float(opts.get("demo_hold_progress", 0.68))))
            for pb in (PhysicalButton.FACE_EAST, PhysicalButton.DPAD_UP, PhysicalButton.DPAD_LEFT, PhysicalButton.RIGHT_BUMPER):
                hold_map[pb] = hold_val

        items = build_hud_items(
            hud_cfg=cfg,
            resolver=self.resolver,
            scene=scene,
            build_mode=build_mode,
            build_tool_group=tool_group,
            theme=theme,
            variant=variant,
            nintendo_confirm_east=self._nintendo_confirm_east,
            client_width=width,
            client_height=height,
            dpi_scale=dpi_scale,
            pressed_buttons=frozenset(pressed_set),
            hold_progress_by_button=hold_map,
            active_modifiers=frozenset(active_mods),
        )
        return {
            "preview": True,
            "live_game": False,
            "theme": theme,
            "variant": variant,
            "style": cfg["style"],
            "mode": cfg["mode"],
            "scene": scene,
            "scene_title": scene_title(scene, tool_group),
            "width": width,
            "height": height,
            "opacity": cfg["opacity"],
            "scale": cfg["scale"],
            "items": items,
            "layout": cfg["layout"],
        }

    def state(self, *, full: bool = False) -> dict[str, Any]:
        """Return live telemetry & configuration snapshot for HUD Workbench & Developer Debug page."""
        with self._lock:
            metrics = dict(self._window_metrics)
            items = list(self._latest_items)
            covers = list(self._latest_covers)
            edit_mode = self._edit_mode
            errors = list(self._errors)[-12:]

        res = {
            "running": self._running,
            "edit_mode": edit_mode,
            "config_error": self.config_store.last_error,
            "window": metrics,
            "controller": self.detector.state(),
            "context": self.context.as_dict(),
            "input_mode": self.input_mode.state(),
            "overlay": self.overlay.stats(),
            "capture": self.capturer.stats(),
            "recognition": self.recognizer.stats(),
            "active_items": items,
            "active_covers": covers,
            "resources": _process_resource_metrics(),
            "event_bus": self.event_bus.stats(),
            "errors": errors,
        }
        if full:
            res["config"] = self.config_store.as_dict()
            res["glyph_manifest"] = self.glyphs.manifest()
            res["custom_packs"] = self.glyphs.list_custom_packs()
        return res
