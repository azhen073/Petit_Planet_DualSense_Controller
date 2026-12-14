"""手柄守护进程：热插拔识别多协议手柄、组合键解析、DualSense 触控板双模式与游戏输入送达。"""
from __future__ import annotations

import contextlib
import ctypes
import sys
from dataclasses import replace
import threading
import time

from .bindings import ACTION_CATALOG, ACTIONS_BY_ID, BindingStore, ChordResolver
from .context_manager import ContextManager
from .devices import GamepadManager, list_hid_pads
from .engine import Command, ConfigStore, Engine, EngineConfig
from .event_bus import EventBus
from .frame_input import (
    CLICK_SUPPRESS_WINDOW as CLICK_SUPPRESS_WINDOW,
    ClickSuppressor,
    filter_taps_while_tool_held as filter_taps_while_tool_held,
    plan_frame_input,
)
from .haptic_config import HapticStore
from .feedback_service import FeedbackService
from .haptic_runtime import HapticRuntime
from .hid_native import DUALSENSE_PIDS, SONY_VID
from .hud_config import HudConfigStore
from .hud_service import HudService
from .model import Button, Kind, Reading
from .menu_navigation import (
    AVAILABLE as MENU_NAV_AVAILABLE,
    CAPTURE_INTERVAL,
    MAX_FRAME_AGE,
    MENU_EXIT_GRACE,
    MenuCapture,
    MenuSelection,
)
from .profiles import profile_for
from .sink import (
    MOVE_THRESHOLD,
    USER32,
    VK,
    InputSink,
    cursor_pos,
    foreground_game_client,
    game_status,
    is_admin,
    resolve_output_vks,
)
from .touchpad import TouchpadProcessor
from .ui import build_fingerprint

TOGGLE_HOTKEY = 0x77  # F8
# 真实物理键盘/鼠标介入时，退出鼠标模式并短暂抑制 LALT 重新按住的保护时间（秒）。
PHYSICAL_KBM_ALT_SUPPRESS_SECONDS = 0.35
# 这些物理按键不视为「用户开始打字/聊天」，避免误触发退出鼠标模式：
# 0x00/0xFF 无效码、0x12/0xA4/0xA5 物理 Alt 自身、F8 启停热键、锁键与多媒体音量键。
_IGNORED_PHYSICAL_VKS = frozenset({
    0x00, 0xFF, 0x12, 0xA4, 0xA5, TOGGLE_HOTKEY,
    0x90, 0x91, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3,
})
# 每 0.65s 全量枚举 HID 会让蓝牙手柄句柄抖动、偶发「断连」。放宽到 1.2s，
# 热插拔仍由界面「重新扫描」按钮即时触发。
RESCAN_INTERVAL = 1.2
STATUS_INTERVAL = 0.35  # 前台窗口 / 权限诊断刷新间隔（P1-2 后由后台线程负责）
CAPTURE_TIMEOUT = 30.0
DISCONNECT_GRACE_FRAMES = 3  # 连续 3 帧读不到才松手，容忍蓝牙/USB 瞬时丢帧

# P1-1：单帧位移最多补 2 帧的时间。旧逻辑把 dt 裁到 50ms（约 6 帧），
# 一次长卡顿后满摇杆会一次性灌入 1500*0.05=75px，视角猛跳一下；
# 2 帧上限（默认约 16.7ms）既保留低帧率下的速度补偿，又把长卡顿的
# 单帧位移砍到约 25px。用 interval 的倍数而非绝对值，--fps 变化时仍成立。
MAX_DT_FRAMES = 2.0
BAG_DIRECTION_MAX_WAIT = 0.55
BAG_DIRECTIONS = frozenset({Button.DPAD_UP, Button.DPAD_DOWN, Button.DPAD_LEFT, Button.DPAD_RIGHT})


def _log_runtime_error(text: str) -> None:
    """把运行时异常落盘：windowed 模式没有控制台，用户只能靠日志反馈问题。

    与 __main__ 的 _log_startup_note 写入同一路径（LOCALAPPDATA/PetitPad/error.log），
    异常本身绝不外抛，避免「写日志失败」变成第二次崩溃。
    """
    try:
        import os
        import tempfile
        import traceback
        from pathlib import Path

        base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "PetitPad"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "error.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
            fh.write(traceback.format_exc())
    except Exception:
        pass


# winmm: timeBeginPeriod / timeEndPeriod 成功时返回 TIMERR_NOERROR(0)。
TIMERR_NOERROR = 0
HIGH_RES_TIMER_PERIOD_MS = 1


@contextlib.contextmanager
def _high_res_timer():
    """在 Windows 上把系统时钟分辨率临时提升到 1ms（P0-1 帧节拍修复）。

    Windows 默认计时器粒度约 15.6ms：主循环 1/120≈8.33ms 的 sleep 会被量化，
    实际退化成约 64Hz 且帧间隔忽长忽短。右摇杆是唯一的每帧连续量输入，
    帧间隔抖动会直接表现为「转动视角忽快忽慢 / 卡顿」。提升粒度后 sleep 能
    真正接近 8.33ms，帧间隔变稳定。

    只影响本进程的计时器粒度，不发送键鼠输入、不触碰实体设备、不产生震动；
    timeBeginPeriod / timeEndPeriod 严格成对调用，异常或失败时静默降级。
    与 P0-2 的绝对截止节拍叠加：粒度负责「睡得准」，截止节拍负责「不漂移」。
    """
    winmm = None
    enabled = False
    if sys.platform == "win32":
        try:
            winmm = ctypes.WinDLL("winmm")
            winmm.timeBeginPeriod.argtypes = [ctypes.c_uint]
            winmm.timeBeginPeriod.restype = ctypes.c_uint
            winmm.timeEndPeriod.argtypes = [ctypes.c_uint]
            winmm.timeEndPeriod.restype = ctypes.c_uint
            if winmm.timeBeginPeriod(HIGH_RES_TIMER_PERIOD_MS) == TIMERR_NOERROR:
                enabled = True
        except (OSError, AttributeError):
            winmm = None
    try:
        yield enabled
    finally:
        if enabled and winmm is not None:
            try:
                winmm.timeEndPeriod(HIGH_RES_TIMER_PERIOD_MS)
            except (OSError, AttributeError):
                pass


class Hub:
    """线程安全的最新状态，供界面轮询与控制。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self._state: dict = {
            "enabled": True,
            "device": None,
            "devices": [],
            "profile": None,
            "reading": Reading().as_dict(),
            "config": EngineConfig().as_dict(),
            "actions": [a.as_dict() for a in ACTION_CATALOG],
            "bindings": {},
            "build_overrides": {},
            "build_mode": False,
            "build_tool_group": 0,
            "touchpad_swipes": {},
            "touchpad": {"mode": "gesture", "last_event": "", "last_event_at": 0.0},
            "active_actions": [],
            "active_modifiers": [],
            "capture_active": False,
            "mouse_mode": False,
            "fps": 120,
            # 空壳打包（scripts/build_clean.ps1 顶替 menu_navigation）时该标志为
            # False，界面据此把「对话和背包导航」开关置灰并说明原因，避免用户
            # 勾了一个没有任何效果的开关。
            "menu_nav_available": MENU_NAV_AVAILABLE,
            "game_running": False,
            "foreground": False,
            "game_title": "",
            "is_admin": is_admin(),
            "game_elevated": False,
            "uipi_blocked": False,
            "send_ok": True,
            "updated": 0.0,
            # 设备数据帧诊断：connected 与「真的读到输入」是两回事。
            "data_ok": True,
            "frames": 0,
            "last_report_id": "",
            "activity": 0,
            "report_mode": "",
            "build_id": build_fingerprint(),
            "notice": "",
            "notice_at": 0.0,
            # 前台窗口识别诊断，便于定位「游戏没被认出来」。
            "fg_exe": "",
            "fg_title": "",
            "fg_class": "",
            "fg_matched": False,
        }
        self.owner = None

    def publish(self, **changes) -> None:
        with self._lock:
            self._state.update(changes)
            self._state["updated"] = time.time()

    def snapshot(self) -> dict:
        with self._lock:
            snap = dict(self._state)
        # 滚轮发送统计直接从 InputSink 读取，界面可区分「组合键没触发」和「游戏没响应」。
        owner = self.owner
        sink = getattr(owner, "sink", None) if owner is not None else None
        if sink is not None:
            try:
                snap.update(sink.wheel_stats())
            except Exception:  # 状态读取异常不能让 /api/state 变成零字节空响应
                snap.update({"wheel_up_sent": 0, "wheel_down_sent": 0, "last_wheel_at": 0.0})
        return snap

    def set_enabled(self, enabled: bool) -> bool:
        owner = self.owner
        if owner is not None:
            owner.set_enabled(enabled)
        return bool(enabled)

    def update_config(self, patch: dict) -> dict:
        owner = self.owner
        if owner is not None:
            return owner.update_config(patch)
        with self._lock:
            cfg = EngineConfig()
            cfg.update(self._state.get("config") or {})
            updated = cfg.update(patch)
            self._state["config"] = updated
            return updated

    def update_bindings(
        self,
        bindings_patch: dict | None = None,
        touchpad_swipes_patch: dict | None = None,
        build_overrides_patch: dict | None = None,
    ) -> dict:
        owner = self.owner
        if owner is not None:
            return owner.update_bindings(bindings_patch, touchpad_swipes_patch, build_overrides_patch)
        return {}

    def reset_bindings(self) -> dict:
        owner = self.owner
        if owner is not None:
            return owner.reset_bindings()
        return {}

    def set_touchpad_mode(self, mode: str) -> str:
        owner = self.owner
        if owner is not None:
            return owner.set_touchpad_mode(mode)
        return mode

    def set_capture(self, active: bool) -> bool:
        owner = self.owner
        if owner is not None:
            return owner.set_capture(active)
        return False

    def select_device(self, device_id: str) -> bool:
        owner = self.owner
        if owner is not None:
            return owner.select_device(device_id)
        return False

    def rescan(self) -> list[dict]:
        owner = self.owner
        if owner is not None:
            return owner.force_rescan()
        return []

    def rumble(self, strength: float = 0.45, duration: float = 0.22) -> bool:
        owner = self.owner
        if owner is not None:
            return owner.rumble(strength, duration)
        return False

    def haptics(self) -> dict:
        owner = self.owner
        return owner.haptic_store.as_dict() if owner is not None else {}

    def set_haptics(self, patch: dict) -> dict:
        owner = self.owner
        return owner.haptic_store.update(patch) if owner is not None else {}

    def reset_haptics(self) -> dict:
        owner = self.owner
        return owner.haptic_store.reset() if owner is not None else {}

    def test_haptics(self) -> bool:
        owner = self.owner
        return owner.test_haptics() if owner is not None else False

    def set_haptic_game_events(self, events: dict) -> dict:
        """由游戏状态检测器注入：tool/fish_signal/nibble/hooked/line_tension。"""
        owner = self.owner
        return owner.set_haptic_game_events(events) if owner is not None else {}

    def test_wheel(self, direction: int = 1, count: int = 3) -> bool:
        owner = self.owner
        return owner.test_wheel(direction, count) if owner is not None else False

    def request_shutdown(self) -> None:
        self.stop_event.set()


class Daemon:
    def __init__(
        self,
        hub: Hub | None = None,
        fps: int = 120,
        index: int = 0,
        store: BindingStore | None = None,
        haptic_store: HapticStore | None = None,
        config_store: ConfigStore | None = None,
        hud_config_store: HudConfigStore | None = None,
    ) -> None:
        self.hub = hub or Hub()
        self.hub.owner = self
        self.manager = GamepadManager()
        self.backend = self.manager.xinput
        self.config_store = config_store or ConfigStore()
        self.engine = Engine(self.config_store.load(EngineConfig()))
        self.store = store or BindingStore()
        self.haptic_store = haptic_store or HapticStore()
        self.haptic_runtime = HapticRuntime()
        self.event_bus = EventBus()
        self.context_manager = ContextManager(self.event_bus)
        self.hud = HudService(
            binding_store=self.store,
            context_manager=self.context_manager,
            event_bus=self.event_bus,
            config_store=hud_config_store,
            allow_native=False,
        )
        self.hud_error = ""
        self.feedback = None
        self.feedback_error = ""
        # 真实游戏事件注入点；没有检测器时保持为空，触觉层绝不凭 A 键猜钓鱼事件。
        self.haptic_game_events: dict = {}
        self.resolver = ChordResolver()
        self.click_suppressor = ClickSuppressor()
        self.menu_capture = MenuCapture()
        self.menu_selection = MenuSelection()
        self._menu_consuming = False
        self._menu_armed = False
        self._bag_direction: tuple[float, frozenset[Button]] | None = None
        self._last_menu_at = 0.0
        # 建造模式：长按十字键←切换。latched 防止一次长按连续翻转多次。
        self._build_mode = False
        self._build_toggle_latched = False
        # 建造工具组：点按 RB 在 道路/印花 → 河流 → 山体 间循环。
        self._build_tool_group = 0
        self._tool_cycle_latched = False
        self.touchpad = TouchpadProcessor()
        self.sink = InputSink()
        self.sink.on_synthetic_output = self.hud.note_synthetic_output
        self.hud.input_mode.on_physical_input = self._on_physical_kbm_input
        self.devices = []
        self.index = index
        self._selected_device_id = ""
        self._op_lock = threading.RLock()
        self.fps = max(30, fps)
        self.enabled = True
        self.interval = 1.0 / self.fps
        self._rescan_at = 0.0
        self._disconnect_frames = 0
        self._status_at = 0.0
        self._capture_until = 0.0
        self._was_capturing = False
        # R3 切换的全局鼠标模式：所有手柄通用，右摇杆继续输出相对鼠标位移，
        # 鼠标模式下自动按住 Alt 显现游戏光标；再按一次鼠标模式键（或触控板/打开聊天/物理打字）统一退出。
        self._mouse_mode = False
        self._pending_mouse_mode_exit = False
        self._was_game_sent = False
        # 长按型单次触发动作（context_exit 场景按钮 / phone Esc）的边沿锁存，
        # 避免按住超过 0.35s 后每帧连发或持续按死 Esc。
        self._context_exit_latched = False
        self._phone_latched = False
        # 物理按住但已被作废的键：HID 超时 / 断连 / 录键结束后，必须等真正
        # 松开再按一次才允许重新触发，避免旧按住状态在恢复时被当成新按下。
        self._last_pressed: frozenset[Button] = frozenset()
        self._stale_pressed: set[Button] = set()
        self._menu_b_exit_latched = False
        self._last_toggle = 0.0
        self._auto_switch_at = 0.0
        # 逐帧异常隔离：单帧异常不再杀死整个主循环（否则表现为「用几分钟突然
        # 不能操控，只能重启」）。连续异常时松手防卡键、节流写日志、超过阈值
        # 尝试重置读取管线，给偶发 ctypes/HID 错误自愈机会。
        self._frame_error_streak = 0
        self._frame_error_logged = 0
        self._profile_cache: dict = {}
        self._last_hub_publish_at = 0.0
        self._last_hub_sig: tuple | None = None
        self._cached_game_status: dict = game_status()
        # P1-2：后台低频监控线程是否接管了慢速枚举 / 窗口状态刷新。
        self._bg_monitor_active = False
        self.hub.publish(
            config=self.engine.config.as_dict(),
            actions=[a.as_dict() for a in ACTION_CATALOG],
            bindings=self.store.bindings,
            build_overrides=self.store.build_overrides,
            build_mode=self._build_mode,
            build_tool_group=self._build_tool_group,
            touchpad_swipes=self.store.touchpad_swipes,
            touchpad=self.touchpad.status_dict(),
            fps=self.fps,
            **self._cached_game_status,
        )

    def _reset_pipeline_locked(self) -> None:
        """重置输入管线状态（不含松键与清反馈），供断连 / 暂停 / 自愈复用。

        必须与 _clear_input_state_locked 保持一致的字段集合：漏掉菜单状态会让
        上一会话的 _menu_consuming 残留，菜单结束后继续吞掉移动 / 视角输入。
        """
        self.engine.reset()
        self.resolver.reset()
        self.click_suppressor.reset()
        self.touchpad.reset()
        if self.touchpad.mode == "mouse":
            self.touchpad.set_mode("gesture")
        self.menu_selection.reset()
        self._menu_consuming = False
        self._menu_armed = False
        self._mouse_mode = False
        self._pending_mouse_mode_exit = False
        self._was_game_sent = False
        self._context_exit_latched = False
        self._phone_latched = False
        self._bag_direction = None
        self._last_menu_at = 0.0

    def _exit_mouse_mode_locked(
        self,
        *,
        release_all: bool = False,
        release_alt: bool = False,
        suppress_seconds: float = 0.0,
        now: float | None = None,
    ) -> bool:
        """统一退出 R3 全局鼠标模式与 DualSense 触控板鼠标模式，彻底杜绝双源互锁卡住 LALT。"""
        was_mouse = self._mouse_mode or (self.touchpad.mode == "mouse")
        self._mouse_mode = False
        tp_reset = False
        if self.touchpad.mode == "mouse":
            self.touchpad.set_mode("gesture")
            tp_reset = True
        if release_all:
            self.sink.release_all()
        elif release_alt:
            rel_alt = getattr(self.sink, "release_alt", None)
            if callable(rel_alt):
                rel_alt(now=now, suppress_seconds=suppress_seconds)
            else:
                self.sink.release_all()
        if was_mouse or tp_reset:
            self.hub.publish(mouse_mode=False, touchpad=self.touchpad.status_dict())
        return was_mouse

    def _on_physical_kbm_input(self, kind: str, vkey: int = 0) -> None:
        """收到真实物理键盘/鼠标硬件事件时立即退出鼠标模式并释放 LALT。

        仅响应 Win32 Raw Input 中 hDevice != NULL 且非 PETITPAD_EXTRA_INFO 的真实硬件事件，
        绝不会被手柄自身映射出的 WASD / 鼠标位移误触发；带短超时加锁，防止退出阶段死锁。
        """
        if kind == "keyboard" and int(vkey) in _IGNORED_PHYSICAL_VKS:
            return
        sink_keys = getattr(self.sink, "_keys", ())
        lalt_down = isinstance(sink_keys, (set, frozenset)) and (VK["LALT"] in sink_keys)
        if not (self._mouse_mode or self.touchpad.mode == "mouse" or lalt_down):
            return
        acquired = self._op_lock.acquire(timeout=0.02)
        if not acquired:
            self._pending_mouse_mode_exit = True
            return
        try:
            self._pending_mouse_mode_exit = False
            self._exit_mouse_mode_locked(
                release_alt=True,
                suppress_seconds=PHYSICAL_KBM_ALT_SUPPRESS_SECONDS,
            )
        finally:
            self._op_lock.release()

    @staticmethod
    def _unswap_nintendo_buttons(buttons: frozenset[Button]) -> frozenset[Button]:
        """把 Switch 东侧确认模式下的逻辑 SOUTH/EAST 还原为真实物理键位供 HUD 高亮。"""
        if Button.SOUTH not in buttons and Button.EAST not in buttons:
            return buttons
        out = set(buttons)
        has_south = Button.SOUTH in out
        has_east = Button.EAST in out
        out.discard(Button.SOUTH)
        out.discard(Button.EAST)
        if has_east:
            out.add(Button.SOUTH)
        if has_south:
            out.add(Button.EAST)
        return frozenset(out)

    def _clear_hud_input_locked(self, device, gstat: dict | None = None, now: float | None = None) -> None:
        """在暂停/断连/数据过期/录键时清空 HUD 的实时按键高亮与活动动作（故障隔离）。"""
        try:
            gs = gstat if isinstance(gstat, dict) else self._cached_game_status
            self.hud.clear_input(
                device=device,
                all_devices=self.devices,
                game_hwnd=int(gs.get("game_hwnd", 0) or 0),
                game_running=bool(gs.get("game_running")),
                foreground=bool(gs.get("foreground")),
                now=now,
            )
        except Exception:
            pass

    def _clear_input_state_locked(self) -> None:
        """在锁内统一释放输出并重置引擎、组合键和触控板状态。"""
        self.sink.release_all()
        self._reset_pipeline_locked()
        self.haptic_runtime.reset()
        self._clear_hud_input_locked(self._device())
        if self.feedback is not None:
            self.feedback.invalidate()
        if not self._is_dualsense(self._device()):
            self.manager.clear_feedback(self._device())

    def _invalidate_held_keys_locked(self) -> None:
        """作废旧按住序列：释放输出并记住当前物理按键，等松开后才重新触发。"""
        if self._last_pressed:
            self._stale_pressed.update(self._last_pressed)
        self._clear_input_state_locked()

    def _release_outputs_locked(self) -> None:
        """失焦 / 暂停 / 断连路径：有未确认松键就继续尝试，不受 active 标志限制。"""
        if self.sink.has_pending_release():
            self.sink.release_all()

    def _filtered_reading(self, reading: Reading) -> Reading:
        """过滤仍在物理按住但已被作废的键，直到它们真正松开。"""
        if not self._stale_pressed:
            return reading
        physical = frozenset(reading.pressed)
        self._stale_pressed.intersection_update(physical)
        if not self._stale_pressed:
            return reading
        return replace(
            reading,
            pressed=frozenset(p for p in physical if p not in self._stale_pressed),
        )

    def set_enabled(self, enabled: bool) -> None:
        with self._op_lock:
            self.enabled = bool(enabled)
            if not self.enabled:
                self._clear_input_state_locked()
            self.hub.publish(
                enabled=self.enabled,
                active_actions=[] if not self.enabled else self.hub.snapshot().get("active_actions", []),
                active_modifiers=[] if not self.enabled else self.hub.snapshot().get("active_modifiers", []),
            )

    @staticmethod
    def _is_dualsense(device) -> bool:
        """只对原生 HID 直连的 DualSense 成立。

        XInput 虚拟设备、DS4、Switch Pro、国产手柄一律排除，避免自动显现
        鼠标光标的特殊优化外溢到其它手柄的键位与组合键上。
        """
        if device is None:
            return False
        return (
            bool(getattr(device, "native_hid", False))
            and device.kind == Kind.PLAYSTATION
            and int(getattr(device, "vid", 0) or 0) == SONY_VID
            and int(getattr(device, "pid", 0) or 0) in DUALSENSE_PIDS
        )

    def _auto_show_mouse_hold(self, device, mode: str) -> bool:
        """DualSense 专用：切到触控板鼠标模式时自动按住 Alt 显现游戏内光标。

        全局开关 auto_alt_mouse_mode 默认开启且仍可手动关闭；RS/R3 的
        show_mouse(Alt) 手动显现键位保持不变。其它手柄一律不自动发送 Alt。
        """
        return bool(
            mode == "mouse"
            and self.engine.config.auto_alt_mouse_mode
            and self._is_dualsense(device)
        )

    def update_config(self, patch: dict) -> dict:
        with self._op_lock:
            updated = self.engine.config.update(patch)
            self.config_store.save(self.engine.config)
            self.hub.publish(config=updated)
            return updated

    def update_bindings(
        self,
        bindings_patch: dict | None = None,
        touchpad_swipes_patch: dict | None = None,
        build_overrides_patch: dict | None = None,
    ) -> dict:
        with self._op_lock:
            data = self.store.update(bindings_patch, touchpad_swipes_patch, build_overrides_patch)
            self.resolver.reset()
            self.hub.publish(
                bindings=data["bindings"],
                build_overrides=data["build_overrides"],
                touchpad_swipes=data["touchpad_swipes"],
            )
            self.event_bus.publish("bindings.changed", {"source": "update"}, source="daemon")
            return data

    def reset_bindings(self) -> dict:
        with self._op_lock:
            data = self.store.reset()
            self.resolver.reset()
            self._build_mode = False
            self._build_toggle_latched = False
            self._build_tool_group = 0
            self._tool_cycle_latched = False
            self.hub.publish(
                bindings=data["bindings"],
                build_overrides=data["build_overrides"],
                touchpad_swipes=data["touchpad_swipes"],
                build_mode=False,
                build_tool_group=0,
            )
            self.event_bus.publish("bindings.changed", {"source": "reset"}, source="daemon")
            return data

    def set_touchpad_mode(self, mode: str) -> str:
        with self._op_lock:
            m = self.touchpad.set_mode(mode)
            self.hub.publish(touchpad=self.touchpad.status_dict())
            return m

    def set_capture(self, active: bool) -> bool:
        with self._op_lock:
            target = bool(active)
            if target:
                self._capture_until = time.monotonic() + CAPTURE_TIMEOUT
                self._invalidate_held_keys_locked()
            else:
                self._capture_until = 0.0
                # 保存 / 取消录键时按住的键不能立刻打进游戏；松开并再次按下才生效。
                self._invalidate_held_keys_locked()
            self.hub.publish(
                capture_active=target,
                active_actions=[] if target else self.hub.snapshot().get("active_actions", []),
                active_modifiers=[] if target else self.hub.snapshot().get("active_modifiers", []),
            )
            return target

    def select_device(self, device_id: str) -> bool:
        with self._op_lock:
            for i, dev in enumerate(self.devices):
                if dev.device_id == device_id:
                    changed = (self._selected_device_id != dev.device_id) or (self.index != i)
                    self.index = i
                    self._selected_device_id = dev.device_id
                    self._invalidate_held_keys_locked()
                    self.hub.publish(
                        device=dev.as_dict(),
                        devices=[d.as_dict() for d in self.devices],
                        profile=self._profile(dev.kind).as_dict(),
                        reading=Reading().as_dict() if changed else self.hub.snapshot().get("reading", Reading().as_dict()),
                        active_actions=[],
                        active_modifiers=[],
                    )
                    return True
            return False

    def force_rescan(self) -> list[dict]:
        with self._op_lock:
            self._rescan_at = 0.0
            self._rescan(time.monotonic())
            device = self._device()
            payload = [d.as_dict() for d in self.devices]
            self.hub.publish(
                device=device.as_dict() if device is not None else None,
                devices=payload,
                profile=self._profile(device.kind).as_dict() if device is not None else None,
            )
            return payload

    def rumble(self, strength: float = 0.45, duration: float = 0.22) -> bool:
        with self._op_lock:
            if self._is_dualsense(self._device()):
                if not self.feedback:
                    return False
                try:
                    self.feedback.command("rumble", dict(strength=strength, duration=duration))
                    return True
                except ValueError:
                    return False
            return self.manager.rumble(self._device(), strength=strength, duration=duration)

    def set_haptic_game_events(self, events: dict) -> dict:
        with self._op_lock:
            self.haptic_game_events = dict(events) if isinstance(events, dict) else {}
            return dict(self.haptic_game_events)

    def test_haptics(self) -> bool:
        return self.rumble()

    def test_wheel(self, direction: int = 1, count: int = 3) -> bool:
        """界面诊断用：直接向系统发滚轮事件，不要求游戏前台。"""
        return self.sink.wheel_test(direction, count)

    def _hotkey(self) -> None:
        if USER32 is None:
            return
        pressed = bool(USER32.GetAsyncKeyState(TOGGLE_HOTKEY) & 0x0001)
        if pressed and time.monotonic() - self._last_toggle > 0.4:
            self._last_toggle = time.monotonic()
            self.set_enabled(not self.enabled)

    def _rescan(self, now: float, pads: list[dict] | None = None) -> bool:
        """同步重扫：界面「重新扫描」与后台线程缺席时的兜底。

        pads 由后台监控线程在锁外预枚举后传入，此时 scan() 跳过 SetupAPI
        全量枚举，锁内只做 discover、reader 管理与 WinMM 独立探测。
        """
        with self._op_lock:
            if now < self._rescan_at:
                return False
            self._rescan_at = now + RESCAN_INTERVAL
            devices = self.manager.scan(pads=pads) if pads is not None else self.manager.scan()
            return self._apply_scanned_devices_locked(devices)

    def _apply_scanned_devices_locked(self, devices: list) -> bool:
        """在 _op_lock 内应用一次扫描结果；不触碰 SetupAPI 枚举。"""
        prev_device = self._device()
        prev_id = prev_device.device_id if prev_device is not None else ""
        changed = [(d.device_id, d.kind) for d in devices] != [(d.device_id, d.kind) for d in self.devices]
        self.devices = devices

        if not self.devices:
            self.index = 0
            new_id = ""
        else:
            target_id = self._selected_device_id or prev_id
            matched_idx = None
            if target_id:
                for idx, dev in enumerate(self.devices):
                    if dev.device_id == target_id:
                        matched_idx = idx
                        break
            if matched_idx is not None:
                self.index = matched_idx
            elif self.index >= len(self.devices):
                self.index = 0
            active = self.devices[self.index]
            self._selected_device_id = active.device_id
            new_id = active.device_id

        if prev_id != new_id:
            self._clear_input_state_locked()
        return changed

    def _refresh_game_status(self, now: float) -> dict:
        """前台状态只由后台低频线程刷新；主循环直接读缓存，绝不在这里调 game_status()。"""
        if self._bg_monitor_active:
            return self._cached_game_status
        if now >= self._status_at:
            self._status_at = now + STATUS_INTERVAL
            self._cached_game_status = game_status()
        return self._cached_game_status

    def _background_monitor(self, stop: threading.Event) -> None:
        """P1-2 后台低频线程：锁外做耗时的 HID 枚举与游戏窗口检查。

        - list_hid_pads() 是模块级纯枚举，不持有 _op_lock / manager._lock，
          不触碰 reader 生命周期；即使被慢速 SetupAPI 卡住，主循环仍按 120Hz 推进；
        - scan(pads=...) 仍保留 WinMM 独立发现链，绝不退回「设备列表为空才探测」；
        - game_status() 同样在锁外计算，只把结果在锁内写入 _cached_game_status。
        """
        next_rescan = 0.0
        next_status = 0.0
        try:
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_rescan:
                    next_rescan = now + RESCAN_INTERVAL
                    try:
                        pads = list_hid_pads()  # 锁外：慢速 SetupAPI 枚举
                    except Exception:
                        pads = None  # 枚举失败时跳过本次，保持上次设备列表
                    if stop.is_set():
                        break
                    if pads is not None:
                        with self._op_lock:
                            self._rescan_at = time.monotonic() + RESCAN_INTERVAL
                            self._apply_scanned_devices_locked(self.manager.scan(pads=pads))
                if now >= next_status:
                    next_status = now + STATUS_INTERVAL
                    try:
                        gstat = game_status()
                    except Exception:
                        # 中性降级：窗口枚举失败不推断为驱动 / 权限问题，沿用上次结果。
                        gstat = None
                    if gstat is not None and not stop.is_set():
                        with self._op_lock:
                            self._cached_game_status = gstat
                stop.wait(timeout=0.10)
        finally:
            # 线程异常退出时让主循环恢复同步兜底，避免设备永远不再重扫。
            self._bg_monitor_active = False

    def _menu_monitor(self, stop: threading.Event) -> None:
        # 与 _background_monitor 同样兜底：sample() 只认 ImportError/OSError/
        # ValueError，Pillow 与 ctypes 偶发的 RuntimeError / IndexError /
        # MemoryError 会直接杀死 petitpad-menu 线程，表现为菜单导航悄悄失效。
        # 这里隔离单轮异常、节流写日志并继续循环，绝不静默退出。
        logged = 0
        while not stop.is_set():
            now = time.monotonic()
            try:
                self.menu_capture.sample(
                    MENU_NAV_AVAILABLE
                    and self.engine.config.menu_navigation and self.enabled and now >= self._capture_until,
                    self.menu_selection.scroll_reference,
                )
            except Exception:
                logged += 1
                if logged in (1, 30) or logged % 300 == 0:
                    _log_runtime_error(
                        f"菜单导航采样连续异常 {logged} 次，已跳过本轮并保持线程运行"
                    )
                # 只解除菜单消费态：菜单识别不上了就立刻把输入还给玩家。
                # 不做整管线 reset，避免误松玩家正按着的移动键。
                with self._op_lock:
                    self.menu_selection.reset()
                    self._menu_armed = False
                    self._menu_consuming = False
            stop.wait(max(0, CAPTURE_INTERVAL - (time.monotonic()-now)))

    def _device(self):
        if not self.devices:
            return None
        if self._selected_device_id:
            for dev in self.devices:
                if dev.device_id == self._selected_device_id:
                    return dev
        return self.devices[min(self.index, len(self.devices) - 1)]

    def _maybe_switch_xinput_slot(self, now: float, current, reading) -> bool:
        """当前 XInput 槽位从未有过状态变化、而另一个槽位在动时自动切过去。

        Steam Input / reWASD / DS4Windows 会创建虚拟 XInput 设备并占住 slot 0，
        真实手柄被挤到后面的槽位；此时界面照样显示「已连接」，但读数永远全零。
        """
        if current is None or current.native_hid or current.transport != "xinput":
            return False
        if int(getattr(reading, "activity", 0) or 0) > 0:
            return False
        if now - self._auto_switch_at < 1.5:
            return False
        backend = getattr(self.manager, "xinput", None)
        activity = getattr(backend, "activity", None)
        if not callable(activity):
            return False
        best_id, best_score = "", 0
        for dev in self.devices:
            if dev.native_hid or dev.transport != "xinput" or dev.device_id == current.device_id:
                continue
            score = int(activity(dev.index))
            if score > best_score:
                best_id, best_score = dev.device_id, score
        if not best_id or best_score <= 0:
            return False
        self._auto_switch_at = now
        if self.select_device(best_id):
            self.hub.publish(
                notice="当前手柄槽位一直没有输入，已自动切换到有数据的槽位。",
                notice_at=time.time(),
            )
            return True
        return False

    def _profile(self, kind: Kind):
        profile = self._profile_cache.get(kind)
        if profile is None:
            profile = profile_for(kind)
            self._profile_cache[kind] = profile
        return profile

    def calibrate_context_button(self) -> dict:
        """把当前系统光标在前景《星布谷地》客户区里的相对位置保存为右上角场景按钮坐标。"""
        bounds = foreground_game_client()
        if bounds is None:
            raise ValueError("请先将《星布谷地》切到前台并把鼠标悬停在右上角按钮上")
        left, top, right, bottom = bounds
        h = max(1, bottom - top)
        cx, cy = cursor_pos()
        if not (left <= cx <= right and top <= cy <= bottom):
            raise ValueError("当前鼠标光标不在游戏画面客户区内")
        right_h = round(max(0.02, min(1.50, (right - cx) / float(h))), 4)
        top_h = round(max(0.01, min(0.50, (cy - top) / float(h))), 4)
        updated = self.update_config(
            {"context_button_right_h": right_h, "context_button_top_h": top_h}
        )
        return {
            "right_h": right_h,
            "top_h": top_h,
            "cursor": [cx, cy],
            "bounds": list(bounds),
            "config": updated,
        }

    def _sync_build_mode_locked(
        self,
        *,
        toggling: bool,
        cycling: bool,
        held: set[str] | frozenset[str],
        tapped: set[str] | frozenset[str],
        delivered: bool,
        menu: bool = False,
    ) -> None:
        """仅在菜单过滤之后、确认输入真实送达前台游戏时同步建造模式与工具组。"""
        opened_build = (not menu) and ("planet_build" in tapped)
        exiting_build = self._build_mode and ("phone" in held or "phone" in tapped or "close_ui" in tapped)

        if toggling:
            if delivered and not menu and not self._build_toggle_latched:
                self._build_toggle_latched = True
                self._build_mode = not self._build_mode
                self.hub.publish(build_mode=self._build_mode)
        else:
            self._build_toggle_latched = False
            if delivered:
                if opened_build and not self._build_mode:
                    self._build_mode = True
                    self.hub.publish(build_mode=True)
                elif exiting_build:
                    self._build_mode = False
                    self.hub.publish(build_mode=False)

        if cycling:
            if delivered and not menu and not self._tool_cycle_latched:
                self._tool_cycle_latched = True
                self._build_tool_group = (self._build_tool_group + 1) % 3
                self.hub.publish(build_tool_group=self._build_tool_group)
        else:
            self._tool_cycle_latched = False

    def _apply_build_toggle(
        self,
        held: set[str],
        tapped: set[str],
        *,
        delivered: bool = True,
        menu: bool = False,
    ) -> None:
        """兼容直调接口：剥离建造切换动作并同步建造模式与工具组。"""
        toggling = "build_toggle" in held or "build_toggle" in tapped
        cycling = "build_tool_cycle" in held or "build_tool_cycle" in tapped
        held.discard("build_toggle")
        tapped.discard("build_toggle")
        held.discard("build_tool_cycle")
        tapped.discard("build_tool_cycle")
        self._sync_build_mode_locked(
            toggling=toggling,
            cycling=cycling,
            held=held,
            tapped=tapped,
            delivered=delivered,
            menu=menu,
        )

    def _route_menu_input(
        self, cmd: Command, tapped: set[str], held: set[str], now: float,
    ) -> tuple[set[str], bool]:
        """Route menus and apply cursor moves only while the captured window is foreground."""
        menu_frame = self.menu_capture.latest
        menu_active = bool(
            self.engine.config.menu_navigation and menu_frame
            and (menu_frame.layout.rows or menu_frame.layout.kind in ("dialog", "bag_item"))
            and now-menu_frame.captured_at <= MAX_FRAME_AGE
        )
        bag_seen = self.menu_capture.bag_seen
        bag_visible = self.engine.config.menu_navigation and bag_seen is not None
        menu_click = False
        if "phone" not in held:
            self._menu_b_exit_latched = False
        if menu_active or bag_visible:
            if not self._menu_consuming:
                self.sink.release_all()
                self.click_suppressor.reset()
            if not cmd.pressed:
                self._menu_armed = True
            self._menu_consuming = True
            self._last_menu_at = now if menu_active else max(self._last_menu_at, bag_seen.captured_at)
            # 菜单退出：短按 B(close_ui) 直接发一次 Esc 退出；若用户另行绑定了长按 phone 也兼容。
            long_b_exit = (
                self._menu_armed
                and not self._menu_b_exit_latched
                and "phone" in held
            )
            close_menu = self._menu_armed and ("close_ui" in tapped or long_b_exit)
            if long_b_exit:
                self._menu_b_exit_latched = True
            if close_menu:
                # 玩家主动关闭界面：当帧立即退出消费态。等宽限期会让移动、
                # 视角和按键在菜单关掉后继续被吞掉，表现为「退出后卡一下」。
                self.menu_selection.reset()
                self._menu_armed = False
                self._menu_consuming = False
                self._bag_direction = None
                return {"close_ui"}, False

            confirm = self._menu_armed and "confirm_click" in tapped
            edges = cmd.just_pressed if self._menu_armed else frozenset()
            tapped = set()
            fast_scroll = self.menu_capture.scroll_preview
            if not confirm and fast_scroll is not None and now - fast_scroll.captured_at <= MAX_FRAME_AGE:
                preview = self.menu_selection.preview_scroll_position(fast_scroll, now, fast=True)
                if (preview is not None and USER32 is not None
                        and foreground_game_client() == fast_scroll.bounds):
                    USER32.SetCursorPos(*preview)
            if menu_active:
                digits = frozenset()
                if (menu_frame.layout.kind == "bag_item" and USER32 is not None
                        and foreground_game_client() == menu_frame.bounds):
                    digits = frozenset(
                        number for number in range(1, 10)
                        if (USER32.GetAsyncKeyState(0x30+number) | USER32.GetAsyncKeyState(0x60+number)) & 0x8000
                    )
                queued = self._bag_direction
                self._bag_direction = None
                if (queued and bag_visible and menu_frame.layout.kind in ("bag", "bag_item")
                        and not (edges or confirm or digits) and now - queued[0] <= BAG_DIRECTION_MAX_WAIT):
                    edges = queued[1]
                sync_cursor = menu_frame.layout.kind in ("bag", "bag_item") and (bool(edges) or confirm or bool(digits))
                needs_cursor = sync_cursor or self.menu_selection.kind != menu_frame.layout.kind
                point, click, scroll = self.menu_selection.step(
                    menu_frame, edges, confirm, now, cursor_pos() if needs_cursor else (0, 0),
                    digits=digits, sync_cursor=sync_cursor,
                )
                if (point is not None and USER32 is not None and foreground_game_client() == menu_frame.bounds
                        and USER32.SetCursorPos(*point)):
                    menu_click = click
                    if scroll:
                        tapped.add("wheel_up" if scroll > 0 else "wheel_down")
            else:
                # Keep gameplay mappings suppressed while scrolling invalidates
                # the target coordinates. A pending click cannot cross this gap.
                self.menu_selection.cancel_confirm()
                if bag_seen is not None and now - bag_seen.captured_at <= MAX_FRAME_AGE:
                    preview = self.menu_selection.preview_scroll_position(bag_seen, now)
                    if (preview is not None and USER32 is not None
                            and foreground_game_client() == bag_seen.bounds):
                        USER32.SetCursorPos(*preview)
                if confirm:
                    self._bag_direction = None
                elif edges & BAG_DIRECTIONS:
                    self._bag_direction = (now, edges & BAG_DIRECTIONS)
        elif (not self.engine.config.menu_navigation
                or now-self._last_menu_at >= MENU_EXIT_GRACE):
            # 菜单帧消失：只保留极短的防闪烁宽限，宽限过后无条件恢复输入。
            # 原实现按 CONFIRM_TIMEOUT（0.65s）判定，且仍要求「没有按键按住」
            # 才解除，玩家推着摇杆关掉背包时会长时间无法移动。
            self.menu_selection.reset()
            self._menu_armed = False
            self._menu_consuming = False
            self._bag_direction = None
        if self._menu_consuming:
            held.clear()
            if not menu_active:
                tapped.clear()
        return tapped, menu_click

    def step(self, dt: float) -> None:
        with self._op_lock:
            now = time.monotonic()
            gstat = self._refresh_game_status(now)
            diag = {
                "data_ok": False,
                "frames": 0,
                "last_report_id": "",
                "activity": 0,
                "report_mode": "",
            }
            capturing = now < self._capture_until
            if self._was_capturing and not capturing:
                # 录键超时自然结束：当前按住的键同样是"录制期间的旧键"。
                self._invalidate_held_keys_locked()
            self._was_capturing = capturing
            device = self._device()
            if device is None or not self.enabled:
                self._invalidate_held_keys_locked()
                self._release_outputs_locked()
                self._clear_hud_input_locked(device, gstat, now)
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict() if device is not None else None,
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict() if device is not None else None,
                    reading=Reading().as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    mouse_mode=self._mouse_mode,
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=capturing,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return

            reading = self.manager.read(device)
            if not reading.connected:
                if self.feedback is not None:
                    self.feedback.invalidate()
                # 蓝牙/USB 偶尔只丢一帧，立刻松手会让玩家感觉「断连」和按键卡住。
                self._disconnect_frames += 1
                if self._disconnect_frames >= DISCONNECT_GRACE_FRAMES:
                    self._invalidate_held_keys_locked()
                else:
                    self._release_outputs_locked()
                self._reset_pipeline_locked()
                self._clear_hud_input_locked(device, gstat, now)
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    mouse_mode=self._mouse_mode,
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=capturing,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return

            self._disconnect_frames = 0
            diag.update(
                data_ok=bool(getattr(reading, "data_ok", True)),
                frames=int(getattr(reading, "frames", 0) or 0),
                last_report_id=str(getattr(reading, "last_report_id", "") or ""),
                activity=int(getattr(reading, "activity", 0) or 0),
                report_mode=str(getattr(reading, "report_mode", "") or "")
                or str(getattr(device, "report_mode", "") or ""),
            )
            if not diag["data_ok"]:
                # HID 数据过期不是"没有任何键按下"：取消本次序列、释放已输出的
                # 键鼠、清待发点击与组合键状态；旧按住键记录为 stale，恢复后
                # 必须先松开再按下才重新触发。
                self._invalidate_held_keys_locked()
                self._clear_hud_input_locked(device, gstat, now)
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    mouse_mode=self._mouse_mode,
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=capturing,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return
            # Steam Input 等虚拟设备占住 slot 0 时，自动切到真正在动的槽位。
            if self._maybe_switch_xinput_slot(now, device, reading):
                return
            self._last_pressed = frozenset(reading.pressed)
            reading = self._filtered_reading(reading)
            cmd = self.engine.step(reading, dt)

            # 录制按键模式下只向界面回传实时按键，不向游戏发送控制事件
            if capturing:
                if self.feedback is not None:
                    self.feedback.invalidate()
                if self.sink.active:
                    self.sink.release_all()
                self._clear_hud_input_locked(device, gstat, now)
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    build_overrides=self.store.build_overrides,
                    build_mode=self._build_mode,
                    build_tool_group=self._build_tool_group,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    mouse_mode=self._mouse_mode,
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=True,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return

            if self._pending_mouse_mode_exit:
                self._pending_mouse_mode_exit = False
                self._exit_mouse_mode_locked(
                    release_alt=True,
                    suppress_seconds=PHYSICAL_KBM_ALT_SUPPRESS_SECONDS,
                    now=now,
                )

            mouse_active_before = self._mouse_mode or (self.touchpad.mode == "mouse")
            # 建造模式用「普通绑定 + 建造覆盖层」；先解析动作，再按实际绑定处理 show_mouse
            # （不再写死 Button.R3，用户在工作台改绑鼠标模式也能立即生效）。
            act_frame = self.resolver.step(
                cmd.pressed,
                self.store.effective_bindings(self._build_mode, self._build_tool_group),
                now=now,
            )

            tapped = set(act_frame.tapped_actions)
            held = set(act_frame.held_actions)

            show_mouse_toggled = "show_mouse" in tapped
            tapped.discard("show_mouse")
            held.discard("show_mouse")
            if show_mouse_toggled:
                # 统一鼠标模式出口：只要全局鼠标模式或 DualSense 触控板鼠标模式任一开启，
                # 再次触发鼠标模式一律彻底退出两者并立即释放 LALT，杜绝双源互锁「鼠标收不回」。
                if mouse_active_before:
                    self._exit_mouse_mode_locked(release_all=True, now=now)
                else:
                    self._mouse_mode = True
                    self.hub.publish(mouse_mode=True)

            tp_event = self.touchpad.step(
                reading,
                sensitivity=self.engine.config.touchpad_sensitivity,
                now=now,
            )
            if tp_event.mode_changed:
                if tp_event.mode == "gesture" or (mouse_active_before and not show_mouse_toggled):
                    # 玩家点击触控板退出鼠标模式（或在全局鼠标模式已开启时点击触控板想收回鼠标）：
                    # 同步退出两个鼠标模式源并立即松开 LALT。
                    self._exit_mouse_mode_locked(release_all=True, now=now)
                    tp_event = replace(tp_event, mode="gesture")

            tapped, menu_click = self._route_menu_input(cmd, tapped, held, now)
            # 在菜单过滤后再提取手动建造切换/切组，且把状态翻转推迟到 sink.apply_actions
            # 确认前台送达之后，避免对话菜单内按 Y 或游戏在后台时误切建造模式。
            build_toggling = "build_toggle" in held or "build_toggle" in tapped
            build_cycling = "build_tool_cycle" in held or "build_tool_cycle" in tapped
            held.discard("build_toggle")
            tapped.discard("build_toggle")
            held.discard("build_tool_cycle")
            tapped.discard("build_tool_cycle")

            # 长按 B(context_exit) 与自定义长按 phone(Esc) 转为单次边沿触发，
            # 避免按住超过 0.35s 后每帧连点右上角或持续按死 Esc 连退两层菜单。
            if "context_exit" in held:
                held.discard("context_exit")
                if not self._context_exit_latched:
                    self._context_exit_latched = True
                    tapped.add("context_exit")
            else:
                self._context_exit_latched = False

            if "phone" in held:
                held.discard("phone")
                if not self._phone_latched:
                    self._phone_latched = True
                    tapped.add("phone")
            else:
                self._phone_latched = False

            # 鼠标模式下启用干净的 UI 鼠标操作层：
            # - A/× 只做纯鼠标左键确认（屏蔽 F/Space 且不被 ClickSuppressor 拦截）；
            # - 短按 B/○ 发 Esc 返回，屏蔽长按场景按钮防止把瞄好的光标甩飞；
            # - 屏蔽左摇杆 WASD 防止点菜单时角色乱走。
            menu = self._menu_consuming
            mouse_ui_active = (not menu) and (
                self._mouse_mode or self._auto_show_mouse_hold(device, tp_event.mode)
            )
            if mouse_ui_active:
                held.discard("interact")
                held.discard("vault")
                tapped.discard("interact")
                tapped.discard("vault")
                tapped.discard("context_exit")

            # 2D 界面光标已可见时（抽卡/商店/活动/弹窗/设置，且未按住 RT 使用工具）：
            # 放行 A 键确认点击，不再因为同键 interact 被 ClickSuppressor 永久拦截；
            # 3D 锁光标探索态保持 F+Space 不拆开，同时继续拦截多余左键防手持工具打架。
            ui_cursor_visible = (
                not menu
                and not mouse_ui_active
                and isinstance(self.sink, InputSink)
                and USER32 is not None
                and self.sink.cursor_visible()
                and ("use_tool" not in held)
            )
            tapped = self.click_suppressor.submit(
                tapped, held, self.engine.config.suppress_click_while_tool, now,
                bypass=bool(menu or mouse_ui_active or ui_cursor_visible),
            )
            # 仅 DualSense 特殊优化：切到触控板鼠标模式时自动按住 Alt 显现游戏光标。
            frame_input = plan_frame_input(
                cmd, tp_event, held, tapped, self.store.touchpad_swipes,
                menu_consuming=menu,
                menu_click=menu_click,
                hold_alt=not menu and (
                    self._mouse_mode or self._auto_show_mouse_hold(device, tp_event.mode)
                ),
                allow_any_window=self.engine.config.target_any_window,
            )
            if mouse_ui_active:
                frame_input["move_x"] = 0.0
                frame_input["move_y"] = 0.0
            has_enter_tap = any(
                (spec := ACTIONS_BY_ID.get(act_id)) is not None
                and VK["ENTER"] in resolve_output_vks(spec.output)
                for act_id in frame_input["tapped_actions"]
            )
            if has_enter_tap:
                # 触发聊天 Enter（如 L1+△ 或触控板滑动绑定聊天）：立刻退出鼠标模式，
                # 让 InputSink 先松开 LALT 并等待安全帧间隔后再发干净 Enter，之后也不再
                # 自动按回 LALT，确保玩家顺畅打字且打完字直接恢复右摇杆转视角。
                self._exit_mouse_mode_locked(release_all=False, release_alt=False, now=now)
                frame_input["hold_alt_override"] = False
            if self._mouse_mode or self._auto_show_mouse_hold(device, self.touchpad.mode):
                # 鼠标模式下使用独立的指针速度倍率，与 3D 视角灵敏度解耦。
                ms = float(self.engine.config.mouse_mode_sensitivity)
                frame_input["look_x"] = frame_input["look_x"] * ms
                frame_input["look_y"] = frame_input["look_y"] * ms
            sent = self.sink.apply_actions(
                **frame_input,
                context_button_right_h=self.engine.config.context_button_right_h,
                context_button_top_h=self.engine.config.context_button_top_h,
                dt=dt,
                now=now,
            )
            delivered = bool(sent and self.sink.last_send_ok)
            self._sync_build_mode_locked(
                toggling=build_toggling,
                cycling=build_cycling,
                held=held,
                tapped=frame_input["tapped_actions"],
                delivered=delivered,
                menu=menu,
            )
            if not frame_input["allow_any_window"]:
                if not sent and self._was_game_sent:
                    # 游戏窗口失去前台（切屏 / 窗口模式切换等）：sink 已松键，这里同步
                    # 复位鼠标模式，避免切回游戏 8ms 后又自动按住 LALT 导致鼠标收不回。
                    self._exit_mouse_mode_locked(release_all=False, release_alt=False, now=now)
                self._was_game_sent = bool(sent)

            if self.feedback is not None and self._is_dualsense(device):
                reader = self.manager.feedback_reader(device)
                actions = frozenset(held | frame_input["tapped_actions"]) if sent and self.sink.last_send_ok else frozenset()
                moving = max(abs(frame_input["move_x"]), abs(frame_input["move_y"])) > MOVE_THRESHOLD
                self.feedback.publish(reader, gstat, actions, moving and sent and self.sink.last_send_ok,
                                      self._build_mode, menu)
            elif self.feedback is not None:
                self.feedback.invalidate()

            # Shared Perception/Context & fault-isolated HUD publication
            try:
                menu_frame = self.menu_capture.latest
                menu_kind = menu_frame.layout.kind if (menu and menu_frame is not None) else ""
                self.context_manager.update_window_state(
                    game_running=bool(gstat.get("game_running")),
                    foreground=bool(gstat.get("foreground")),
                    now=now,
                )
                self.context_manager.update_input_state(
                    build_mode=self._build_mode,
                    build_tool_group=self._build_tool_group,
                    held_actions=held,
                    tapped_actions=frame_input["tapped_actions"],
                    menu_kind=menu_kind,
                    mouse_mode=self._mouse_mode,
                    active_tool=str(self.haptic_store.config.get("active_tool", "")),
                    now=now,
                )
                switch_swapped = bool(self.engine.config.nintendo_confirm_east and reading.kind == Kind.SWITCH)
                hud_pressed = self._unswap_nintendo_buttons(cmd.pressed) if switch_swapped else cmd.pressed
                hud_mods = self._unswap_nintendo_buttons(act_frame.active_modifiers) if switch_swapped else act_frame.active_modifiers
                self.hud.publish_input(
                    device=device,
                    all_devices=self.devices,
                    reading=reading,
                    pressed_buttons=hud_pressed,
                    active_actions=frozenset(held | frame_input["tapped_actions"]),
                    active_modifiers=hud_mods,
                    build_mode=self._build_mode,
                    build_tool_group=self._build_tool_group,
                    nintendo_confirm_east=self.engine.config.nintendo_confirm_east,
                    game_hwnd=int(gstat.get("game_hwnd", 0) or 0),
                    game_running=bool(gstat.get("game_running")),
                    foreground=bool(gstat.get("foreground")),
                    now=now,
                )
            except Exception:
                # HUD / context errors MUST NEVER interrupt controller input or haptics
                pass

            active_actions = sorted(held | frame_input["tapped_actions"])
            if menu_click and sent and self.sink.last_send_ok:
                active_actions.append("confirm_click")
            uipi = bool(gstat.get("uipi_blocked") or (not self.sink.last_send_ok and self.sink.last_error == 5))
            # 120Hz 热路径减压：仅在按键/动作/模式发生变化或距上次发布 ≥16ms（~60Hz）时重构 UI 快照，
            # 降低 _op_lock 竞争与 Python GC 抖动，让右摇杆视角连续帧更丝滑。
            hub_sig = (
                device.device_id,
                cmd.pressed,
                tuple(active_actions),
                act_frame.active_modifiers,
                self._build_mode,
                self._build_tool_group,
                self._mouse_mode,
                bool(gstat.get("foreground")),
                self.sink.last_send_ok,
            )
            if hub_sig != self._last_hub_sig or (now - self._last_hub_publish_at) >= 0.016:
                self._last_hub_sig = hub_sig
                self._last_hub_publish_at = now
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    build_overrides=self.store.build_overrides,
                    build_mode=self._build_mode,
                    build_tool_group=self._build_tool_group,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    mouse_mode=self._mouse_mode,
                    active_actions=active_actions,
                    active_modifiers=sorted(m.value for m in act_frame.active_modifiers),
                    capture_active=False,
                    send_ok=self.sink.last_send_ok,
                    **{**gstat, "uipi_blocked": uipi},
                    **diag,
                )

    def _on_feedback_game_event(self, event_name: str, confidence: float = 1.0) -> None:
        try:
            self.context_manager.submit_audio_event(event_name, confidence)
        except Exception:
            pass

    def run(self, stop: threading.Event | None = None) -> None:
        """120Hz 主循环：只做热键、读手柄、算动作、发输入，不做慢速枚举。

        P0-1：timeBeginPeriod(1) 高精度计时器，消除 15.6ms 粒度量化；
        P0-2：绝对截止时间节拍，补偿每帧处理耗时，避免逐帧漂移；
        P1-1：单帧 dt 上限收紧到 2 帧，长卡顿后不再一次灌入 50ms 位移；
        P1-2：SetupAPI HID 枚举与 game_status() 全部移到 _background_monitor。
        """
        stop = stop or self.hub.stop_event
        bg_stop = threading.Event()
        bg_thread: threading.Thread | None = None
        menu_thread: threading.Thread | None = None
        if not stop.is_set():
            try:
                self.feedback = FeedbackService(on_game_event=self._on_feedback_game_event)
                self.feedback.start()
            except Exception as exc:
                self.feedback_error = str(exc)
                self.feedback = None
            try:
                self.hud.start(enable_native=True)
            except Exception as exc:
                self.hud_error = str(exc)
            self._bg_monitor_active = True
            bg_thread = threading.Thread(
                target=self._background_monitor,
                args=(bg_stop,),
                name="petitpad-monitor",
                daemon=True,
            )
            bg_thread.start()
            menu_thread = threading.Thread(
                target=self._menu_monitor, args=(bg_stop,), name="petitpad-menu", daemon=True,
            )
            menu_thread.start()

        with _high_res_timer():
            next_tick = time.monotonic()
            last = next_tick
            try:
                while not stop.is_set():
                    now = time.monotonic()
                    # P1-1：正常帧保留真实间隔（低帧率下速度仍正确），但长卡顿
                    # 最多只补 2 帧，超出部分丢弃；max(0.0) 防时钟回拨产生负 dt。
                    dt = min(self.interval * MAX_DT_FRAMES, max(0.0, now - last))
                    last = now
                    try:
                        self._hotkey()
                        # 后台线程缺席（异常退出 / 单测）时才在主循环兜底重扫。
                        if not self._bg_monitor_active:
                            self._rescan(now)
                        self.step(dt)
                        # 一帧成功即清零连续错误计数。
                        self._frame_error_streak = 0
                    except Exception:
                        # 单帧异常绝不能终止主循环——这是「跑几分钟后手柄失灵、
                        # 只能重启」的高发根因。松手避免卡键，连续异常达到阈值
                        # 时重置读取/解析状态并落盘日志（节流，避免刷屏）。
                        self._frame_error_streak += 1
                        try:
                            with self._op_lock:
                                self.sink.release_all()
                        except Exception:
                            pass
                        if self._frame_error_streak in (1, 30, 300) or (
                            self._frame_error_streak % 3000 == 0
                        ):
                            self._frame_error_logged += 1
                            _log_runtime_error(
                                f"主循环第 {self._frame_error_streak} 帧连续异常 "
                                f"(累计记录 {self._frame_error_logged} 次)，已隔离并松手"
                            )
                        if self._frame_error_streak >= 600:
                            # 连续约 5s 都失败：尝试让读取/解析状态机回到干净态，
                            # 配合后台重扫争取自愈；计数保留以便下次阈值仍能触发。
                            # 走统一重置，与断连分支保持同一份字段集合（含
                            # click_suppressor 与菜单状态，否则卡住的点击与菜单
                            # 消费态会跟着残留）。
                            try:
                                with self._op_lock:
                                    self._reset_pipeline_locked()
                            except Exception:
                                pass

                    # P0-2：按绝对截止时间补眠，处理耗时不再叠加到帧周期上。
                    next_tick += self.interval
                    sleep_for = next_tick - time.monotonic()
                    if sleep_for > 0.0015:
                        time.sleep(sleep_for - 0.0005)
                    after = time.monotonic()
                    # 落后超过两帧时重置截止时间，避免一次长卡顿后疯狂追帧。
                    if after - next_tick > self.interval * 2.0:
                        next_tick = after
            finally:
                bg_stop.set()
                self._bg_monitor_active = False
                if bg_thread is not None and bg_thread.is_alive():
                    bg_thread.join(timeout=1.5)
                if menu_thread is not None:
                    menu_thread.join(timeout=1.0)
                with self._op_lock:
                    # 退出时对仍待释放的键鼠做有界重试，避免一次 SendInput 失败
                    # 就把按键留在系统按下状态。
                    self.sink.release_all_bounded(3)
                    self._reset_pipeline_locked()
                    self.haptic_runtime.reset()
                    if self.feedback is not None:
                        self.feedback.close()
                    try:
                        self.hud.stop()
                    except Exception:
                        pass
                    if not self._is_dualsense(self._device()):
                        self.manager.clear_feedback(self._device())
                    self.manager.close()
                    self.hub.publish(active_actions=[], active_modifiers=[])
