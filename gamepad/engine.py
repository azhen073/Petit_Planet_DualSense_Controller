"""把原始手柄状态归一化为「意图」，处理死区、扳机阈值、灵敏度与按键边沿。

这一层只关心手柄本身：左摇杆是移动、右摇杆是视角、面键是动作。
支持在界面中实时微调死区、视角灵敏度、Y 轴反转与任天堂确认键习惯。
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import sys
import tempfile
from pathlib import Path

from .model import Button, Kind, Reading
from .storage_paths import persistent_path

DEADZONE_LEFT = 0.18
DEADZONE_RIGHT = 0.12
SPRINT_THRESHOLD = 0.88
TRIGGER_THRESHOLD = 0.35
# 扳机松开阈值：低于按下阈值形成迟滞窗口。飞智沙漠狐等线性扳机在按到一半时
# 回报值会在 0.35 附近抖动，单一阈值会让 L2/R2 被反复按下/松开，hold 型动作
# （工具环 Tab）随之快速开关循环。松手要跌到更低的值才算，window 内保持原状态。
TRIGGER_RELEASE = 0.20
# 扳机按下后的最小保持时间（秒）：期间即使回报值掉到松开阈值以下也不放开，
# 过滤接触抖动 / 回报瞬时丢帧造成的假松开。
TRIGGER_MIN_HOLD = 0.08
# 迟滞窗口最小间隔与松开阈值下限：按下阈值最低只能调到 TRIGGER_MIN_THRESHOLD，
# 保证「松开阈值 = min(阈值-间隔, ...)」仍落在自身下限之上。若允许阈值低到
# 0.10，联动结果会被压成 0.0，而线性扳机松手后普遍残留 0.00x 的底噪，
# value <= 0.0 永不成立，扳机就会粘死在按下态（工具环无法关闭）。
HYSTERESIS_GAP = 0.10
TRIGGER_MIN_THRESHOLD = 0.12
TRIGGER_RELEASE_FLOOR = 0.02
TRIGGER_RELEASE_CEIL = 0.80


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _num(value, current: float, lo: float, hi: float) -> float:
    """数值型配置项钳制：非数字（手改 config.json / 异常请求体）保持原值绝不上抛。

    ConfigStore.load 与 /api/config 共用这条路径。早先只包住了 json.loads，
    一旦文件里写着 {"trigger_threshold": "abc"} 或 null，float() 抛出的
    ValueError / TypeError 会穿透到 Daemon.__init__，整个程序启动即崩。
    """
    try:
        return _clamp(value, lo, hi)
    except (TypeError, ValueError):
        return float(current)


def _cap_trigger_release(release: float, threshold: float) -> float:
    """把松开阈值压进「按下阈值 - 迟滞间隔」以内，同时守住自身下限。

    没有下限那一步时，按下阈值调到最低 0.12 会让松开阈值被算成 0.02，再往低
    就会被 bypass 成 0.0；线性扳机松手后的微弱底噪（约 0.00x）永远不满足
    value <= 0.0，扳机就粘死在按下态、工具环关不掉。
    """
    capped = round(min(float(release), round(float(threshold) - HYSTERESIS_GAP, 2)), 2)
    return max(TRIGGER_RELEASE_FLOOR, min(TRIGGER_RELEASE_CEIL, capped))


@dataclass
class EngineConfig:
    """可在工作台实时调节的手柄手感与目标窗口参数。"""

    deadzone_left: float = DEADZONE_LEFT
    deadzone_right: float = DEADZONE_RIGHT
    sprint_threshold: float = SPRINT_THRESHOLD
    trigger_threshold: float = TRIGGER_THRESHOLD
    trigger_release: float = TRIGGER_RELEASE
    trigger_min_hold: float = TRIGGER_MIN_HOLD
    look_sensitivity: float = 1.0
    # 右摇杆非线性响应曲线指数：1.0=线性，1.8=轻推细腻、满推快速转身。
    look_curve: float = 1.8
    # 右摇杆一阶指数平滑系数（0.0=关闭，0.35≈14ms 低延迟平滑，滤除蓝牙拍频抖动）。
    look_smoothing: float = 0.35
    # R3 全局鼠标模式下的光标速度倍率（与 3D 转视角独立调节，移动光标更精准）。
    mouse_mode_sensitivity: float = 0.75
    # 右上角场景按钮的屏幕比例无关锚点（以客户区右边缘/上边缘按高度 H 归一化，适配 16:9/16:10/21:9）。
    context_button_right_h: float = 0.6048
    context_button_top_h: float = 0.035
    invert_y: bool = False
    nintendo_confirm_east: bool = False
    target_any_window: bool = False
    touchpad_sensitivity: float = 1.0
    # 切到触控板鼠标模式时自动按住 Alt 显现游戏内光标（默认开启）。
    # 游戏平时隐藏鼠标光标：不显现则触控板滑动看不到指针、轻点也点不中 UI。
    # 仅对 DualSense 生效（见 Daemon._auto_show_mouse_hold），开关保留可手动关闭。
    auto_alt_mouse_mode: bool = True
    # 手持工具（RT/R2 按住）时，抑制 A/× 的「确认点击」鼠标左键点击。
    # 游戏里鼠标左键 = 使用工具；手持工具时按 A 本意是跳跃/翻越/交互，
    # 但叠加的确认点击会被游戏判定成「使用工具」，导致拿着鱼竿/锄头无法跳跃。
    # 捕虫网/赶海钳本身允许持有跳跃，抑制左键点击对它们无副作用（工具使用走 RT）。
    # 关掉此开关可恢复旧行为（手持工具时按 A 也会抛竿/使用工具）。
    suppress_click_while_tool: bool = True
    menu_navigation: bool = False
    # 游戏内手柄按键提示 HUD：只在游戏窗口前台时把原生键盘按键帽覆盖成手柄提示。
    hud_enabled: bool = True
    # HUD 整体不透明度：100% 完全盖住原生提示；调低会半透明透出底下的原提示。
    hud_opacity: float = 1.0

    def update(self, patch: dict) -> dict:
        # 所有数值项都走 _num：坏 config.json 或异常请求体里的非数字值只会保留
        # 原值，绝不把 ValueError / TypeError 抛给调用方（启动即崩的根因）。
        if "deadzone_left" in patch:
            self.deadzone_left = round(_num(patch["deadzone_left"], self.deadzone_left, 0.04, 0.45), 2)
        if "deadzone_right" in patch:
            self.deadzone_right = round(_num(patch["deadzone_right"], self.deadzone_right, 0.04, 0.45), 2)
        if "sprint_threshold" in patch:
            self.sprint_threshold = round(_num(patch["sprint_threshold"], self.sprint_threshold, 0.60, 0.99), 2)
        if "trigger_threshold" in patch:
            self.trigger_threshold = round(
                _num(patch["trigger_threshold"], self.trigger_threshold,
                     TRIGGER_MIN_THRESHOLD, 0.85),
                2,
            )
            # 松开阈值始终低于按下阈值，留足迟滞窗口（至少 HYSTERESIS_GAP），
            # 防止用户把两个阈值调成一样又回到抖动问题。
            self.trigger_release = _cap_trigger_release(self.trigger_release, self.trigger_threshold)
        if "trigger_release" in patch:
            self.trigger_release = _cap_trigger_release(
                _num(patch["trigger_release"], self.trigger_release,
                     TRIGGER_RELEASE_FLOOR, TRIGGER_RELEASE_CEIL),
                self.trigger_threshold,
            )
        if "trigger_min_hold" in patch:
            self.trigger_min_hold = round(_num(patch["trigger_min_hold"], self.trigger_min_hold, 0.0, 0.50), 2)
        if "look_sensitivity" in patch:
            self.look_sensitivity = round(_num(patch["look_sensitivity"], self.look_sensitivity, 0.30, 2.50), 2)
        if "look_curve" in patch:
            self.look_curve = round(_num(patch["look_curve"], self.look_curve, 1.00, 2.80), 2)
        if "look_smoothing" in patch:
            self.look_smoothing = round(_num(patch["look_smoothing"], self.look_smoothing, 0.00, 0.85), 2)
        if "mouse_mode_sensitivity" in patch:
            self.mouse_mode_sensitivity = round(_num(patch["mouse_mode_sensitivity"], self.mouse_mode_sensitivity, 0.20, 2.50), 2)
        if "context_button_right_h" in patch:
            self.context_button_right_h = round(_num(patch["context_button_right_h"], self.context_button_right_h, 0.02, 1.50), 4)
        if "context_button_top_h" in patch:
            self.context_button_top_h = round(_num(patch["context_button_top_h"], self.context_button_top_h, 0.01, 0.50), 4)
        if "touchpad_sensitivity" in patch:
            self.touchpad_sensitivity = round(
                _num(patch["touchpad_sensitivity"], self.touchpad_sensitivity, 0.30, 2.50),
                2,
            )
        if "invert_y" in patch:
            self.invert_y = bool(patch["invert_y"])
        if "nintendo_confirm_east" in patch:
            self.nintendo_confirm_east = bool(patch["nintendo_confirm_east"])
        if "target_any_window" in patch:
            self.target_any_window = bool(patch["target_any_window"])
        if "auto_alt_mouse_mode" in patch:
            self.auto_alt_mouse_mode = bool(patch["auto_alt_mouse_mode"])
        if "suppress_click_while_tool" in patch:
            self.suppress_click_while_tool = bool(patch["suppress_click_while_tool"])
        if "menu_navigation" in patch:
            self.menu_navigation = patch["menu_navigation"] is True
        if "hud_enabled" in patch:
            self.hud_enabled = patch["hud_enabled"] is True
        if "hud_opacity" in patch:
            self.hud_opacity = round(_num(patch["hud_opacity"], self.hud_opacity, 0.50, 1.0), 2)
        return self.as_dict()

    def as_dict(self) -> dict:
        return {
            "deadzone_left": self.deadzone_left,
            "deadzone_right": self.deadzone_right,
            "sprint_threshold": self.sprint_threshold,
            "trigger_threshold": self.trigger_threshold,
            "trigger_release": self.trigger_release,
            "trigger_min_hold": self.trigger_min_hold,
            "look_sensitivity": self.look_sensitivity,
            "look_curve": self.look_curve,
            "look_smoothing": self.look_smoothing,
            "mouse_mode_sensitivity": self.mouse_mode_sensitivity,
            "context_button_right_h": self.context_button_right_h,
            "context_button_top_h": self.context_button_top_h,
            "touchpad_sensitivity": self.touchpad_sensitivity,
            "invert_y": self.invert_y,
            "nintendo_confirm_east": self.nintendo_confirm_east,
            "target_any_window": self.target_any_window,
            "auto_alt_mouse_mode": self.auto_alt_mouse_mode,
            "suppress_click_while_tool": self.suppress_click_while_tool,
            "menu_navigation": self.menu_navigation,
            "hud_enabled": self.hud_enabled,
            "hud_opacity": self.hud_opacity,
        }


DEFAULT_CONFIG_PATH = persistent_path("config.json")

class ConfigStore:
    """手感配置的 JSON 持久化：原子写入，坏文件回退默认值。

    与 BindingStore / HapticStore 同款策略：打包后写入 exe 同目录，源码模式
    写入项目根。任何读写异常都吞掉（配置丢失只退回默认值，绝不影响手柄映射）。
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_CONFIG_PATH

    def load(self, config: EngineConfig) -> EngineConfig:
        if not self.path or not self.path.is_file():
            return config
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
            return config
        if not isinstance(raw, dict):
            return config
        # 复用 update() 的钳制与迟滞间隔保护，避免手改 JSON 写入越界值。
        # update() 内部已逐字段吞掉非法值，这里再兜一层：任何意外都整份回退默认，
        # 绝不让坏 config.json 变成启动崩溃。
        try:
            config.update(raw)
        except (TypeError, ValueError, AttributeError):
            return EngineConfig()
        return config

    def save(self, config: EngineConfig) -> None:
        if not self.path:
            return
        encoded = json.dumps(config.as_dict(), ensure_ascii=False, indent=2)
        tmp_path: str | None = None
        try:
            # 自定义路径可能指向尚不存在的子目录，先确保父目录存在，
            # 否则 NamedTemporaryFile 抛 FileNotFoundError 会让配置永远存不下来。
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as fh:
                tmp_path = fh.name
                fh.write(encoded)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
            tmp_path = None
        except OSError:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


def apply_deadzone(value: float, deadzone: float) -> float:
    """径向死区后重新拉伸到 0..1，避免摇杆边缘掉速。"""
    magnitude = abs(value)
    if magnitude <= deadzone:
        return 0.0
    scaled = (magnitude - deadzone) / (1.0 - deadzone)
    return scaled if value > 0 else -scaled


def apply_radial_deadzone(x: float, y: float, deadzone: float, curve: float = 1.0) -> tuple[float, float]:
    """真正的 2D 圆形径向死区 + 非线性响应曲线，彻底消除斜推摇杆时的十字轴吸附卡顿。"""
    mag = (x * x + y * y) ** 0.5
    if mag <= deadzone or mag <= 1e-6:
        return (0.0, 0.0)
    clamped = min(1.0, mag)
    norm = (clamped - deadzone) / max(1e-6, 1.0 - deadzone)
    shaped = norm ** max(1.0, float(curve))
    scale = shaped / mag
    return (x * scale, y * scale)


@dataclass(frozen=True)
class Command:
    move_x: float = 0.0
    move_y: float = 0.0
    look_x: float = 0.0
    look_y: float = 0.0
    sprint: bool = False
    pressed: frozenset[Button] = frozenset()
    just_pressed: frozenset[Button] = frozenset()
    just_released: frozenset[Button] = frozenset()


class Engine:
    """有状态的一帧处理器，负责计算按下/抬起边沿。"""

    def __init__(self, config: EngineConfig | None = None) -> None:
        self.config = config or EngineConfig()
        self._previous: frozenset[Button] = frozenset()
        # 扳机迟滞状态：线性扳机（如飞智沙漠狐）在阈值附近抖动时，不能让 L2/R2
        # 反复按下/松开，否则 hold 型动作（工具环 Tab）会快速开关循环。
        self._l2_down = False
        self._r2_down = False
        self._l2_age = 0.0
        self._r2_age = 0.0
        # 右摇杆低延迟速度平滑状态（仅在 dt > 0 的连续帧生效，松手快速归零不飘）。
        self._smooth_look_x = 0.0
        self._smooth_look_y = 0.0

    def reset(self) -> None:
        self._previous = frozenset()
        self._l2_down = False
        self._r2_down = False
        self._l2_age = 0.0
        self._r2_age = 0.0
        self._smooth_look_x = 0.0
        self._smooth_look_y = 0.0

    def _update_trigger(self, value: float, is_down: bool, age: float, dt: float) -> tuple[bool, float]:
        """双阈值迟滞判定扳机按下状态，返回 (是否按下, 已保持时长)。

        - 未按下：回报值升到 trigger_threshold 才按下。
        - 已按下：回报值要跌到更低的 trigger_release 才松开；介于两者之间的
          迟滞窗口内保持原状态，过滤半按抖动。
        - 刚按下后的 trigger_min_hold 秒内不松开，过滤瞬时尖峰 / 回报丢帧。

        迟滞本身不依赖 dt，始终生效；最小保持时间用 dt 累加，调用方未传
        dt 时按一个固定帧步长推进，保证无时间戳的测试/调用也有去抖效果。
        """
        cfg = self.config
        tick = dt if dt > 0.0 else 1.0 / 120.0
        if not is_down:
            if value >= cfg.trigger_threshold:
                return True, 0.0
            return False, 0.0
        age += tick
        if value <= cfg.trigger_release and age >= cfg.trigger_min_hold:
            return False, 0.0
        return True, age

    def step(self, reading: Reading, dt: float = 0.0) -> Command:
        if not reading.connected:
            released = self._previous
            self._previous = frozenset()
            self._l2_down = False
            self._r2_down = False
            self._l2_age = 0.0
            self._r2_age = 0.0
            return Command(just_released=released)

        cfg = self.config
        pressed = set(reading.pressed)
        self._l2_down, self._l2_age = self._update_trigger(
            reading.left_trigger, self._l2_down, self._l2_age, dt
        )
        self._r2_down, self._r2_age = self._update_trigger(
            reading.right_trigger, self._r2_down, self._r2_age, dt
        )
        if self._l2_down:
            pressed.add(Button.L2)
        if self._r2_down:
            pressed.add(Button.R2)

        # Switch 用户可选：将东侧 A 键作为确认、南侧 B 键作为取消
        if cfg.nintendo_confirm_east and reading.kind == Kind.SWITCH:
            has_south = Button.SOUTH in pressed
            has_east = Button.EAST in pressed
            pressed.discard(Button.SOUTH)
            pressed.discard(Button.EAST)
            if has_east:
                pressed.add(Button.SOUTH)
            if has_south:
                pressed.add(Button.EAST)

        current = frozenset(pressed)

        move_x = apply_deadzone(reading.left_x, cfg.deadzone_left)
        move_y = apply_deadzone(reading.left_y, cfg.deadzone_left)
        raw_lx, raw_ly = apply_radial_deadzone(
            reading.right_x, reading.right_y, cfg.deadzone_right, cfg.look_curve
        )
        target_lx = raw_lx * cfg.look_sensitivity
        target_ly = raw_ly * cfg.look_sensitivity
        if cfg.invert_y:
            target_ly = -target_ly

        if dt > 0.0 and cfg.look_smoothing > 0.0:
            # 摇杆回中时更快归零（防止松手后拖尾惯性），推动中用 τ=0.008..0.032s 一阶平滑滤除回报拍频。
            if target_lx == 0.0 and target_ly == 0.0:
                self._smooth_look_x = 0.0
                self._smooth_look_y = 0.0
            else:
                tau = 0.006 + cfg.look_smoothing * 0.028
                alpha = 1.0 - (2.718281828459045 ** (-dt / tau))
                self._smooth_look_x += (target_lx - self._smooth_look_x) * alpha
                self._smooth_look_y += (target_ly - self._smooth_look_y) * alpha
            look_x = self._smooth_look_x
            look_y = self._smooth_look_y
        else:
            self._smooth_look_x = target_lx
            self._smooth_look_y = target_ly
            look_x = target_lx
            look_y = target_ly

        magnitude = (move_x * move_x + move_y * move_y) ** 0.5
        sprint = magnitude >= cfg.sprint_threshold or Button.L3 in current

        command = Command(
            move_x=move_x,
            move_y=move_y,
            look_x=look_x,
            look_y=look_y,
            sprint=sprint,
            pressed=current,
            just_pressed=current - self._previous,
            just_released=self._previous - current,
        )
        self._previous = current
        return command
