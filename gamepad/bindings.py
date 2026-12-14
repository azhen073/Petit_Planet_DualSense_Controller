"""《星布谷地》全功能键位档案、组合键解析器（支持修饰键防误触）与自定义配置持久化。

覆盖游戏内键鼠布局与实机补充键位（动作档案共 30 项）：
- 移动 (WASD) 由左摇杆驱动，视角由右摇杆驱动；
- 其余基础操作、菜单快捷键与补充键位全部支持单键或双键组合（如 LB/L1 + 方向键），
  支持用户点击功能后直接在手柄上按按键/组合键录制并保存到 bindings.json；
- DualSense 触控板四向滑动（上/下/左/右）独立绑定功能，默认对应 地图/相机/络米足迹/备忘录；
- 同一物理键支持短按 / 长按两用（十字键↑ 短按地图、长按表情），阈值 LONG_PRESS_SECONDS。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .model import Button
from .storage_paths import persistent_path


class BindingValidationError(ValueError):
    """改键配置存在不兼容冲突（例如把按住操作键同时作为组合键修饰键）。"""


class BindingSaveError(OSError):
    """改键配置写入磁盘失败。"""


DEFAULT_STORE_PATH = persistent_path("bindings.json")

# 键位存档格式版本：
# v2 起 B 键拆成短按/长按两用；
# v3 补清旧版 v2 存档中残留的三重重叠；
# v4 反转 B 键为更符合手柄直觉且防误挥工具的语义：短按 B = Esc（关闭界面/返回/手机），
# 长按 B = 右上角场景按钮（星海回家/拜访离开），phone 留空作为独立可绑定 Esc。
BINDINGS_SCHEMA_VERSION = 4

# 长按判定阈值（秒）：同一物理键上「短按 tap」与「长按 long」的分界。
# 游戏本体也有「长按触发阈值(秒)」配置（global-metadata.dat 明文），但本地读不到具体值，
# 取 0.35s 作为手柄侧默认值；改这里即可整体调整手感。
LONG_PRESS_SECONDS = 0.35

VALID_BUTTON_NAMES: frozenset[str] = frozenset(b.value for b in Button)


@dataclass(frozen=True)
class ActionSpec:
    """一个可绑定的游戏内功能。"""

    id: str
    name: str
    group: str          # "core" | "menu"
    output: str         # "mouse_left" | "mouse_right" | 键盘键名（对应 sink.VK）
    key_label: str      # 展示给用户的游戏内原键鼠标签
    mode: str           # "hold"（按住生效） | "tap"（点按触发） | "long"（长按阈值后持续生效）
    default_chord: str  # 默认手柄触发，如 "r2"、"l1+dpad_up"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "output": self.output,
            "key_label": self.key_label,
            "mode": self.mode,
            "default_chord": self.default_chord,
        }


# 游戏内设置截图的 20 个可绑定操作（+ 左摇杆 WASD 共 24 项）、滚轮扩展 2 项，
# 再加实机截图与用户补充的 7 项键位（F2/F3/K/T/1/2/3），共 30 项动作。
ACTION_CATALOG: tuple[ActionSpec, ...] = (
    # ---- 基础操作 ----
    ActionSpec("use_tool", "使用手持工具", "core", "mouse_left", "鼠标左键", "hold", "r2"),
    ActionSpec("sprint", "冲刺 / 取消冲刺", "core", "mouse_right", "鼠标右键", "tap", "l1"),
    ActionSpec("interact", "交互 / 拾取", "core", "F", "F", "hold", "south"),
    # 确认点击与交互(F)、跳跃(Space) 共用 A(south)：按一下 A 同时发 F + Space + 一次鼠标左键点击。
    # 注意：鼠标左键在游戏世界里就是「使用工具 / 抛竿」，与 use_tool(RT) 输出重合，
    # 装备鱼竿时按 A 和按 RT 都会抛竿。按用户最终决定，确认点击仍绑回 A。
    ActionSpec("confirm_click", "确认点击", "core", "mouse_left", "鼠标左键", "tap", "south"),
    # 跳跃/翻越归到 A 键：与交互(F)、确认点击(鼠标左键) 同键。
    ActionSpec("vault", "翻越 / 跳跃", "core", "SPACE", "Space", "hold", "south"),
    # B(○) 长短按两用（v4）：
    # - 短按松开 = Esc（关闭当前界面 / 取消 / 呼出手机 / 退出建造），绝不发鼠标左键、绝不误挥工具；
    # - 长按（≥0.35s）= 单次点击右上角场景按钮（星海=回家、拜访星球=离开）。
    # phone 保留为独立可绑定 Esc 动作，默认不与 B 重叠。
    ActionSpec("close_ui", "关闭当前界面 / 返回 / 手机", "core", "ESC", "Esc", "tap", "east"),
    ActionSpec("context_exit", "场景按钮（长按 B）", "core", "CONTEXT_BUTTON", "右上角按钮", "long", "east"),
    # 慢走按住 RB(R1)：RB 一键三态 —— 短按松开=星海唤舟(F3)、按住超过
    # LONG_PRESS_SECONDS=慢走(LCTRL)、RB+十字键=滚轮。复用与「十字键↑ 短按地图 /
    # 长按表情」相同的短按/长按两用机制：慢走为 long、F3 为 tap，组合键触发时
    # 由 _modifier_used 抑制两者，三者互不冲突。
    ActionSpec("slow_walk", "慢走", "core", "LCTRL", "LeftCtrl", "long", "r1"),
    # 十字键↓ 绑回 Z（按用户决定）。Z 在游戏里按时长区分两个功能：短按=便携餐食，
    # 长按=在背包里加餐，因此必须是 hold（按住期间持续发 Z），否则长按无法生效。
    ActionSpec("meal", "便携餐食", "core", "Z", "Z", "hold", "dpad_down"),
    # R3 改为切换全局鼠标模式：右摇杆继续输出相对鼠标位移，Alt 由鼠标模式
    # 统一按住以显现光标；不再把 R3 本身当作 LALT hold。
    ActionSpec("show_mouse", "鼠标模式", "core", "", "鼠标", "tap", "r3"),
    ActionSpec("stow_tool", "快速收起工具", "core", "R", "R", "tap", "back"),
    # ---- 菜单快捷键 ----
    ActionSpec("tool_wheel", "工具环", "menu", "TAB", "Tab", "hold", "l2"),
    # 背包/种植底部快捷栏由游戏 E 键切换；X/□ 直按即可发 E。精准种植时
    # LB+X 被挖土占用，追加 RB+X 作为不冲突的等价键，方便按住 LB 连续种植时
    # 仍能切出底部背包（滚轮只管推拉远近，不会滚动这个快捷栏）。
    ActionSpec("bag", "背包", "menu", "E", "E", "tap", "west|r1+west"),
    ActionSpec("phone", "手机（独立 Esc）", "menu", "ESC", "Esc", "long", ""),
    # 十字键↑ 一键两用：短按=地图(M)、长按=表情动作(Q)。两者共用同一物理键，
    # 由 ChordResolver 按 LONG_PRESS_SECONDS 区分；短按 map 改在松开帧触发，
    # 长按 emote 达到阈值后作为 hold 持续发 Q，且不再补发地图。
    ActionSpec("map", "地图", "menu", "M", "M", "tap", "dpad_up"),
    ActionSpec("camera", "相机", "menu", "C", "C", "tap", "dpad_right"),
    ActionSpec("emote", "表情动作", "menu", "Q", "Q", "long", "dpad_up"),
    ActionSpec("starbay", "星湾", "menu", "X", "X", "tap", "l1+dpad_up"),
    ActionSpec("guidebook", "生活指南", "menu", "G", "G", "tap", "l1+dpad_down"),
    ActionSpec("lomi_trace", "络米足迹", "menu", "L", "L", "tap", "l1+dpad_left"),
    ActionSpec("memo", "备忘录", "menu", "J", "J", "tap", "l1+dpad_right"),
    ActionSpec("chat", "聊天打字", "menu", "ENTER", "Enter", "tap", "l1+north"),
    # 一个功能允许多个等价组合键，用 '|' 分隔（见 normalize_chord / parse_chords）。
    # 滚轮 = RB + 十字键：↑ 向上滚，↓ 向下滚（推拉远近）。
    # RB 本身不再单键冲刺（冲刺改到 LB），因此 RB 专用于滚轮与组合修饰。
    ActionSpec("wheel_up", "滚轮上", "core", "WHEEL_UP", "滚轮↑", "hold", "r1+dpad_up"),
    ActionSpec("wheel_down", "滚轮下", "core", "WHEEL_DOWN", "滚轮↓", "hold", "r1+dpad_down"),
    # ---- 实机补充 7 项（用户指定的单键 / 叠加方案，不含 Menu/Back 组合键）----
    # 四个面板全部落在单键上：Y/△=K、Menu=F2、RB 单键=F3、十字键←=T。
    # phone 已叠加到 B(○) 并腾出 Menu；RB 单键 tap 与 RB 修饰层共存：
    # 短按 RB 松开时触发 F3，按住 RB 参与滚轮/组合时由 _modifier_used 抑制。
    # 十字键↓ 已按用户要求让回便携餐食(Z)，T 从 ↓ 移到腾出来的 ←。
    ActionSpec("activity_center", "活动中心", "menu", "F2", "F2", "tap", "start"),
    ActionSpec("star_sea", "星海唤舟", "menu", "F3", "F3", "tap", "r1"),
    ActionSpec("planet_build", "星球建设", "menu", "K", "K", "tap", "north"),
    ActionSpec("precision_plant", "精准种植 / 种植模式切换", "menu", "T", "T", "tap", "dpad_left"),
    # 种植三动作走 LB(L1) + X/A/B（PS: □/×/○）；三个面键的单键语义由 ChordResolver
    # 的 _consumed_keys 抑制，按 LB+A 不会同时发出 F / Space / 鼠标左键。
    ActionSpec("dig_soil", "挖土（种植模式）", "core", "1", "1", "tap", "l1+west"),
    ActionSpec("sow_seed", "撒种（种植模式）", "core", "2", "2", "tap", "l1+south"),
    ActionSpec("water_crop", "浇水（种植模式）", "core", "3", "3", "tap", "l1+east"),
    # ---- 建造模式专属动作（group=build）----
    # 长按十字键← 切换进/出建造模式（复用与十字键↑相同的 long/tap 两用机制：
    # 普通模式短按←=精准种植 T，长按←=进入建造；建造模式短按←=回收物品 R，
    # 长按←=退出建造）。build_toggle 的 output 为空串，仅切换上下文，不向游戏发键。
    ActionSpec("build_toggle", "切换建造模式（长按←）", "build", "", "", "long", "dpad_left"),
    # 物品工具栏：E 旋转物体 / 旋转印花、F 找角度回到物体、R 回收物品。
    # 旋转印花改为「长按↑」——与工具 1（短按↑）共用同键，short/long 两用由
    # ChordResolver 的 long_keys 机制区分；回收物品改到 X/□。
    ActionSpec("build_rotate", "旋转物体 / 旋转印花（长按↑）", "build", "E", "E", "long", ""),
    ActionSpec("build_focus", "找角度回到物体", "build", "F", "F", "tap", ""),
    ActionSpec("build_reclaim", "回收物品 / 捡取掉落物", "build", "R", "R", "tap", ""),
    # 三组工具（道路/印花、河流、山体）统一用十字键点按 ↑=1 / ↓=2 / →=3，
    # 靠点按 RB 循环切换的 build_tool_group 决定当前激活哪一组（见 effective_bindings）。
    # output 都是游戏内的 1/2/3——游戏按当前所选工具解释。
    ActionSpec("build_tool_1", "工具 1（铺路 / 布置 / 加高）", "build", "1", "1", "tap", ""),
    ActionSpec("build_tool_2", "工具 2（清除 / 删除 / 降低）", "build", "2", "2", "tap", ""),
    ActionSpec("build_tool_3", "工具 3（修整边缘）", "build", "3", "3", "tap", ""),
    ActionSpec("build_tool_4", "工具 4（移动物品）", "build", "4", "4", "tap", ""),
    ActionSpec("build_river_1", "河流·布置（池塘 / 河流）", "build", "1", "1", "tap", ""),
    ActionSpec("build_river_2", "河流·删除（移除水体）", "build", "2", "2", "tap", ""),
    ActionSpec("build_river_3", "河流·修整边缘", "build", "3", "3", "tap", ""),
    ActionSpec("build_hill_1", "山体·布置（加高地形）", "build", "1", "1", "tap", ""),
    ActionSpec("build_hill_2", "山体·删除（降低地形）", "build", "2", "2", "tap", ""),
    ActionSpec("build_hill_3", "山体·修整边缘", "build", "3", "3", "tap", ""),
    # 点按 RB 循环工具组（道路/印花 → 河流 → 山体），松开帧触发，仅切换手柄侧上下文状态，
    # output 为空不发键；作为 r1 修饰键的短按，与 RB+LT/RB+RT 组合键由 _modifier_used 隔离。
    ActionSpec("build_tool_cycle", "切换工具组（点按 RB）", "build", "", "", "tap", ""),
    # 撤销 / 重做：游戏内为 Ctrl+Z / Ctrl+Shift+Z，output 用 '+' 分隔，
    # sink.resolve_output_vks() 会同时按住并释放整组键。
    ActionSpec("build_undo", "撤销（RB+LT）", "build", "LCTRL+Z", "Ctrl+Z", "tap", ""),
    ActionSpec("build_redo", "重做（RB+RT）", "build", "LCTRL+SHIFT+Z", "Ctrl+Shift+Z", "tap", ""),
)

ACTIONS_BY_ID: dict[str, ActionSpec] = {spec.id: spec for spec in ACTION_CATALOG}

DEFAULT_BINDINGS: dict[str, str] = {spec.id: spec.default_chord for spec in ACTION_CATALOG}

# 建造模式的键位覆盖层：只记录与普通方案「不同」的动作。
# 运行时 effective = 普通 bindings 叠加本表，因此普通改键（如 RT 使用工具）自动继承，
# 建造专属键只在建造模式生效。空串表示在建造模式屏蔽该动作——因为十字键的
# 上/下/右/左与面键在建造模式下被工具/旋转/回收占用，需让普通动作让位。
DEFAULT_BUILD_OVERRIDES: dict[str, str] = {
    "build_toggle": "dpad_left",     # 长按← 退出建造（普通方案里已绑定，这里确保不被改键弄丢）
    "build_rotate": "dpad_up",       # 长按↑ → E 旋转物体 / 旋转印花（短按↑仍是工具 1）
    "build_focus": "north",          # Y/△ → F 找角度回到物体
    "build_reclaim": "west",         # X/□ → R 回收物品 / 捡取掉落物
    # 三组工具统一十字键点按 ↑=1 / ↓=2 / →=3，靠 build_tool_group 只激活当前组。
    "build_tool_1": "dpad_up",       # ↑ → 1 铺路 / 布置 / 加高
    "build_tool_2": "dpad_down",     # ↓ → 2 清除 / 删除 / 降低
    "build_tool_3": "dpad_right",    # → → 3 修整边缘
    "build_tool_4": "l1+dpad_up",    # LB+↑ → 4 移动物品（仅道路/印花组）
    "build_river_1": "dpad_up",      # ↑ → 河流布置 1
    "build_river_2": "dpad_down",    # ↓ → 河流删除 2
    "build_river_3": "dpad_right",   # → → 河流修整 3
    "build_hill_1": "dpad_up",       # ↑ → 山体加高 1
    "build_hill_2": "dpad_down",     # ↓ → 山体降低 2
    "build_hill_3": "dpad_right",    # → → 山体修整 3
    # RB 上的三个语义：点按=切工具组、RB+LT=撤销、RB+RT=重做。
    "build_tool_cycle": "r1",        # 点按 RB 循环工具组
    "build_undo": "r1+l2",           # RB+LT → Ctrl+Z
    "build_redo": "r1+r2",           # RB+RT → Ctrl+Shift+Z
    # 滚轮在建造模式恢复：RB+↑ 上滚（推拉拉近）、RB+↓ 下滚（推拉拉远）。
    "wheel_up": "r1+dpad_up",
    "wheel_down": "r1+dpad_down",
    # 让位：这些键在建造模式改作工具/回收/撤销，屏蔽其普通功能，避免同帧误触发。
    "bag": "",                       # 原 west → 回收物品
    "planet_build": "",              # 原 north → 找角度
    "precision_plant": "",           # 原 dpad_left 短按 → 让位（回收已移到 X）
    "map": "",                       # 原 dpad_up 短按 → 工具 1
    "emote": "",                     # 原 dpad_up 长按 → 旋转印花
    "meal": "",                      # 原 dpad_down → 工具 2
    "camera": "",                    # 原 dpad_right → 工具 3
    "starbay": "",                   # 原 l1+dpad_up → 工具 4
    "dig_soil": "",                  # 原 LB+X → 让位（河流工具已改十字键，此让位保留避免误触）
    "sow_seed": "",
    "water_crop": "",
    # RB 单键点按与切工具组共用同键：F3 让位，避免同帧触发两个 tap。
    "star_sea": "",
    # 建造中屏蔽短按 B 的场景按钮，防止误触「回家 / 离开」；长按 B 仍可开手机。
    "context_exit": "",
    # 慢走与 RB 共用同键让位，避免长按 RB 触发慢走。
    "slow_walk": "",
}

# 三组工具的动作 id，索引与 build_tool_group（0/1/2）对应：
# 0=道路/印花、1=河流、2=山体。三组共用 ↑/↓/→，effective_bindings 据此只激活当前组；
# build_tool_4（LB+↑ → 4 移动物品）不与 ↑/↓/→ 冲突，在所有工具组下保持常驻可用。
BUILD_TOOL_GROUPS: tuple[tuple[str, ...], ...] = (
    ("build_tool_1", "build_tool_2", "build_tool_3"),
    ("build_river_1", "build_river_2", "build_river_3"),
    ("build_hill_1", "build_hill_2", "build_hill_3"),
)

# DualSense 触控板四向滑动默认绑定（对马岛之魂式快捷手势）
DEFAULT_TOUCHPAD_SWIPES: dict[str, str] = {
    "up": "map",          # 上滑 -> 地图 (M)
    "down": "camera",     # 下滑 -> 相机 (C)
    "left": "lomi_trace", # 左滑 -> 络米足迹 (L)
    "right": "memo",      # 右滑 -> 备忘录 (J)
}


def normalize_chord(chord: str) -> str:
    """规范化触发键字符串（支持单键 'south'、双键组合 'l1+dpad_up'，空串表示未绑定）。

    一个动作可绑定多个等价组合，用 '|' 分隔（如 'r1+dpad_up|r1+dpad_left'）。
    当前滚轮只用单组合（r1+dpad_up / r1+dpad_down），'←/→' 已不再作为滚轮别名。
    每个别名独立规范化，去重后仍以 '|' 拼接。
    """
    if not chord:
        return ""
    aliases: list[str] = []
    for raw_alias in str(chord).split("|"):
        parts = [p.strip().lower() for p in raw_alias.split("+") if p.strip()]
        clean: list[str] = []
        for p in parts:
            if p in VALID_BUTTON_NAMES and p not in clean:
                clean.append(p)
            if len(clean) == 2:
                break
        normalized = "+".join(clean)
        if normalized and normalized not in aliases:
            aliases.append(normalized)
    return "|".join(aliases)


def migrate_legacy_bindings(raw: dict) -> dict:
    """把 v1/v2/v3 键位存档平滑迁到 v4 语义（短按 B=Esc，长按 B=场景按钮，保留所有自定义改键）。

    仅识别旧版默认 B 键签名：
    - v1 默认：close_ui=east, phone=east, context_exit 为空或 east
    - v2/v3 默认：close_ui=""(或缺失), context_exit=east, phone=east
    迁移为 v4 默认：close_ui=east (tap), context_exit=east (long), phone=""。
    用户自定义到其它键（如 close_ui=start、phone=back）或显式清空项一律保留。
    """
    if not isinstance(raw, dict):
        return raw
    try:
        schema = int(raw.get("schema", 1) or 1)
    except (TypeError, ValueError):
        schema = 1
    if schema >= BINDINGS_SCHEMA_VERSION:
        return raw
    bindings = raw.get("bindings")
    if not isinstance(bindings, dict):
        return {**raw, "schema": BINDINGS_SCHEMA_VERSION}
    east = normalize_chord("east")
    cur_close = bindings.get("close_ui")
    cur_phone = bindings.get("phone")
    cur_ctx = bindings.get("context_exit")

    is_v1_default = (
        cur_close == east
        and cur_phone == east
        and cur_ctx in (None, "", east)
    )
    is_v2_v3_default = (
        cur_close in (None, "")
        and cur_ctx == east
        and cur_phone == east
    )
    if is_v1_default or is_v2_v3_default:
        bindings = dict(bindings)
        bindings["close_ui"] = east
        bindings["context_exit"] = east
        bindings["phone"] = ""
    return {**raw, "bindings": bindings, "schema": BINDINGS_SCHEMA_VERSION}


def chord_aliases(chord: str) -> frozenset[str]:
    """返回一条绑定覆盖的所有等价组合（用于检测多别名之间的占用冲突）。"""
    return frozenset(part for part in normalize_chord(chord).split("|") if part)


def chords_overlap(left: str, right: str) -> bool:
    """两条绑定是否包含同一个具体组合键。"""
    return bool(chord_aliases(left) & chord_aliases(right))


def parse_chord(chord: str) -> tuple[Button | None, Button] | None:
    """取第一个别名解析：'l1+dpad_up|r1+dpad_up' -> (L1, DPAD_UP)。

    保留旧调用约定（单一组合）；需要全部别名时用 parse_chords。
    """
    norms = [part for part in normalize_chord(chord).split("|") if part]
    if not norms:
        return None
    parts = norms[0].split("+")
    if len(parts) == 1:
        return (None, Button(parts[0]))
    return (Button(parts[0]), Button(parts[1]))


def parse_chords(chord: str) -> tuple[tuple[Button | None, Button], ...]:
    """解析全部等价组合键；未绑定时返回空元组。"""
    result: list[tuple[Button | None, Button]] = []
    for norm in (part for part in normalize_chord(chord).split("|") if part):
        parts = norm.split("+")
        if len(parts) == 1:
            result.append((None, Button(parts[0])))
        else:
            result.append((Button(parts[0]), Button(parts[1])))
    return tuple(result)


def validate_bindings(bindings: dict[str, str]) -> str | None:
    """校验改键映射：自由叠加（搭积木），默认方案只是出厂预设。

    任何功能都可以绑到任意单键或组合键，且多个功能可以共用同一个键 / 组合键
    同时触发——这正是「叠加」（如 A 键同时是交互/跳跃/确认、B 键同时是手机/
    取消）的语义。因此这里不再以「占用冲突」为由拒绝任何绑定：

    - 单键多动作叠加（south = 交互 + 跳跃 + 确认）始终合法；
    - hold/long 单键兼作组合修饰键（LB = 短按冲刺，又是 LB+↑ 星湾的修饰键）
      由 ChordResolver 的 _modifier_used 隔离，合法；
    - 两个动作绑到同一组合键也合法（同帧一起触发，由用户自行决定）。

    保留此函数是为了调用方与历史兼容；类型合法性（绑定值必须为字符串）在
    BindingStore.update() 中检查。无语义冲突时返回 None。
    """
    return None


def sanitize_incompatible_bindings(bindings: dict[str, str]) -> list[str]:
    """自由叠加（搭积木）：加载存档时不清理任何绑定，返回空列表。

    旧版本会在加载时把「同一组合键被多个动作占用」的动作静默清空成未绑定，
    这与叠加语义冲突，也是用户反馈「用着用着变未绑定 / 无法重录」的根因之一。
    ChordResolver 已用 _modifier_used / _consumed_keys 把修饰键、组合键、单键
    叠加三种情形完整隔离，多个功能共用一键可安全同时触发，无需清理。

    保留此函数是为了调用方与历史兼容（load() 仍调用它），但不改动任何绑定。
    """
    return []


class BindingStore:
    """管理用户自定义按键与触控板手势绑定，自动读写 JSON 文件。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_STORE_PATH
        self.bindings: dict[str, str] = dict(DEFAULT_BINDINGS)
        self.build_overrides: dict[str, str] = dict(DEFAULT_BUILD_OVERRIDES)
        self.touchpad_swipes: dict[str, str] = dict(DEFAULT_TOUCHPAD_SWIPES)
        self.load()

    def load(self) -> None:
        if not self.path or not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
            return
        if not isinstance(raw, dict):
            return
        raw = migrate_legacy_bindings(raw)
        raw_bindings = raw.get("bindings")
        if isinstance(raw_bindings, dict):
            for action_id, chord in raw_bindings.items():
                if isinstance(action_id, str) and action_id in ACTIONS_BY_ID and isinstance(chord, str):
                    self.bindings[action_id] = normalize_chord(chord)
        raw_swipes = raw.get("touchpad_swipes")
        if isinstance(raw_swipes, dict):
            for direction in ("up", "down", "left", "right"):
                target = raw_swipes.get(direction)
                if isinstance(target, str) and (target == "" or target in ACTIONS_BY_ID):
                    self.touchpad_swipes[direction] = target
        # 建造模式覆盖层：接受默认表里登记过的键。表中既含 build 组专属动作，
        # 也含「让位」用的普通动作（如 bag/map），后者必须一并读回，否则重载后
        # 建造模式的让位屏蔽会丢失，导致同键误触发普通功能。
        raw_build = raw.get("build_overrides")
        if isinstance(raw_build, dict):
            for action_id, chord in raw_build.items():
                if (
                    isinstance(action_id, str)
                    and action_id in DEFAULT_BUILD_OVERRIDES
                    and isinstance(chord, str)
                ):
                    self.build_overrides[action_id] = normalize_chord(chord)
        sanitize_incompatible_bindings(self.bindings)

    def _write_atomic(
        self,
        bindings: dict[str, str],
        touchpad_swipes: dict[str, str],
        build_overrides: dict[str, str],
    ) -> None:
        if not self.path:
            return
        payload = {
            "schema": BINDINGS_SCHEMA_VERSION,
            "bindings": bindings,
            "build_overrides": build_overrides,
            "touchpad_swipes": touchpad_swipes,
        }
        encoded = json.dumps(payload, ensure_ascii=False, indent=2)
        tmp_path: str | None = None
        try:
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
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise BindingSaveError(str(exc)) from exc

    def save(self) -> None:
        self._write_atomic(self.bindings, self.touchpad_swipes, self.build_overrides)

    def effective_bindings(self, build_mode: bool, tool_group: int = 0) -> dict[str, str]:
        """建造模式返回「普通绑定 + 建造覆盖层」，否则返回普通绑定。

        覆盖层只含差异项：未列出的动作从普通方案继承，故普通改键自动带进建造模式。
        三组工具共用 ↑/↓/→，这里按 tool_group 只激活当前组、其余组置空，
        避免同帧解析出三组动作（output 都是 1/2/3，会导致游戏收到多次按键）。
        """
        if not build_mode:
            return dict(self.bindings)
        merged = dict(self.bindings)
        merged.update(self.build_overrides)
        for group_index, action_ids in enumerate(BUILD_TOOL_GROUPS):
            if group_index == tool_group:
                continue
            for action_id in action_ids:
                merged[action_id] = ""
        return merged

    def update(
        self,
        bindings_patch: dict[str, str] | None = None,
        touchpad_swipes_patch: dict[str, str] | None = None,
        build_overrides_patch: dict[str, str] | None = None,
        *,
        persist: bool = True,
    ) -> dict:
        next_bindings = dict(self.bindings)
        next_swipes = dict(self.touchpad_swipes)
        next_build = dict(self.build_overrides)

        if bindings_patch:
            for action_id, chord in bindings_patch.items():
                if action_id not in ACTIONS_BY_ID:
                    continue
                if not isinstance(chord, str):
                    raise BindingValidationError(f"按键绑定「{action_id}」必须为字符串")
                norm = normalize_chord(chord)
                # 自由叠加（搭积木）：一个键可被任意多个功能共用，重录某个功能
                # 绝不触碰其他功能的绑定。默认方案只是出厂预设，用户可任意重组。
                # 旧逻辑会在此自动清空占用同键的其他动作，导致默认叠加在 A 键的
                # 「交互/跳跃/确认」被重录一个后其余变未绑定且无法录回——已移除。
                next_bindings[action_id] = norm

        err = validate_bindings(next_bindings)
        if err is not None:
            raise BindingValidationError(err)

        if build_overrides_patch:
            for action_id, chord in build_overrides_patch.items():
                # 与 load() 保持一致：只接受覆盖表里登记过的键（建造动作 + 让位屏蔽）。
                # 这里改的是「建造模式下的值」，不会动普通方案 bindings。
                if action_id not in DEFAULT_BUILD_OVERRIDES:
                    continue
                if not isinstance(chord, str):
                    raise BindingValidationError(f"建造键位「{action_id}」必须为字符串")
                next_build[action_id] = normalize_chord(chord)

        if touchpad_swipes_patch:
            for direction, action_id in touchpad_swipes_patch.items():
                if direction in ("up", "down", "left", "right"):
                    if isinstance(action_id, str) and (action_id == "" or action_id in ACTIONS_BY_ID):
                        next_swipes[direction] = action_id

        if persist:
            self._write_atomic(next_bindings, next_swipes, next_build)

        self.bindings = next_bindings
        self.touchpad_swipes = next_swipes
        self.build_overrides = next_build
        return self.as_dict()

    def reset(self, *, persist: bool = True) -> dict:
        next_bindings = dict(DEFAULT_BINDINGS)
        next_swipes = dict(DEFAULT_TOUCHPAD_SWIPES)
        next_build = dict(DEFAULT_BUILD_OVERRIDES)
        if persist:
            self._write_atomic(next_bindings, next_swipes, next_build)
        self.bindings = next_bindings
        self.touchpad_swipes = next_swipes
        self.build_overrides = next_build
        return self.as_dict()

    def as_dict(self) -> dict:
        return {
            "bindings": dict(self.bindings),
            "build_overrides": dict(self.build_overrides),
            "touchpad_swipes": dict(self.touchpad_swipes),
        }


@dataclass(frozen=True)
class ActionFrame:
    """单帧解析出的可执行游戏动作集合。"""

    held_actions: frozenset[str]
    tapped_actions: frozenset[str]
    active_modifiers: frozenset[Button]


class ChordResolver:
    """支持修饰键 + 组合键 + 防误触的按键解析器。

    核心防误触保证：
    1. 任何作为组合键前缀出现的键（默认 LB/L1，或用户自定义的任意修饰键）自动进入修饰键集合；
    2. 按住修饰键再按触发键 -> 仅触发组合功能，屏蔽该触发键的单键功能，且标记修饰键已用于组合；
    3. 松开修饰键时：若按住期间未触发过任何组合键，才触发修饰键自己的单键功能（如短按 LB 收起工具 R）；
    4. 若先松开修饰键、后松开触发键，触发键在彻底抬起前保持被消费状态，绝不误触发单键功能；
    5. 同一物理键可同时绑定 tap 与 long：短按松开触发 tap，按住超过 LONG_PRESS_SECONDS
       后 long 动作作为 hold 持续生效，且不再补发 tap（十字键↑ = 短按地图 / 长按表情）。
    """

    def __init__(self) -> None:
        self._previous: frozenset[Button] = frozenset()
        self._modifier_used: set[Button] = set()
        self._consumed_keys: set[Button] = set()
        self._active_chords: set[str] = set()
        self._active_chord_keys: set[tuple[str, Button, Button]] = set()
        self._pressed_at: dict[Button, float] = {}
        self._long_active: set[Button] = set()
        # 已在按下帧触发过单键 tap 的物理键：若按住期间因模式切换（如退出建造）
        # 该键变为 long_keys 成员，松开帧不得重复补发第二次 tap。
        self._press_tapped_keys: set[Button] = set()
        # 组合键作为完整逻辑输入的长按计时（M2）：key 为 (action_id, mod, key)，
        # 记录组合「全部成员都按下」的时刻，避免刚按下就误触发长按/点按。
        self._chord_started_at: dict[tuple[str, Button, Button], float] = {}
        self._chord_long_done: set[tuple[str, Button, Button]] = set()

    def reset(self) -> None:
        self._previous = frozenset()
        self._modifier_used.clear()
        self._consumed_keys.clear()
        self._active_chords.clear()
        self._active_chord_keys.clear()
        self._pressed_at.clear()
        self._long_active.clear()
        self._press_tapped_keys.clear()
        self._chord_started_at.clear()
        self._chord_long_done.clear()

    def step(
        self,
        pressed: frozenset[Button],
        bindings: dict[str, str],
        now: float | None = None,
    ) -> ActionFrame:
        ts = time.monotonic() if now is None else now
        just_pressed = pressed - self._previous
        just_released = self._previous - pressed

        # 松开帧之前的快照：用于抑制「松开时补发单键 tap」。
        # 组合键消费标记与长按标记都必须保留到本帧判定结束后再清理。
        consumed_snapshot = set(self._consumed_keys)
        long_active_snapshot = set(self._long_active)
        press_tapped_snapshot = set(self._press_tapped_keys)

        self._consumed_keys -= just_released
        self._press_tapped_keys -= just_released
        for btn in just_pressed:
            self._pressed_at[btn] = ts
        for btn in just_released:
            self._pressed_at.pop(btn, None)

        chords: list[tuple[str, Button, Button]] = []
        singles: list[tuple[str, Button]] = []
        modifiers: set[Button] = set()

        for action_id, raw_chord in bindings.items():
            if action_id not in ACTIONS_BY_ID:
                continue
            for mod, key in parse_chords(raw_chord):
                if mod is not None:
                    chords.append((action_id, mod, key))
                    modifiers.add(mod)
                else:
                    singles.append((action_id, key))

        # 与 long 动作共用同一物理键的 tap 动作，改到「短按松开」时才触发。
        long_keys: set[Button] = {
            key for action_id, key in singles
            if ACTIONS_BY_ID[action_id].mode == "long"
        }

        held_actions: set[str] = set()
        tapped_actions: set[str] = set()
        next_active_chords: set[str] = set()

        # 1) 先匹配双键组合（高优先级）
        # 组合键是完整逻辑输入：从「所有成员都按下」那帧起算时长，而不是
        # 某个成员单独按下的时刻。这样先按 LB 再按 A、或先按 A 再按 LB，
        # 计时起点一致（M2）。long 模式组合必须达到阈值才触发，短按在松开时
        # 补一次点按；绝不在刚按下的第一帧就错误触发点按或长按。
        chord_down_now: set[tuple[str, Button, Button]] = set()
        for action_id, mod, key in chords:
            spec = ACTIONS_BY_ID[action_id]
            ck = (action_id, mod, key)
            both_down = (mod in pressed) and (key in pressed)
            # 精准种植：LB+X 挖土；若同时按住 RB，X 归 RB+X 背包(E)，
            # 不再触发挖土。其它组合不受影响。
            if both_down and action_id == "dig_soil" and Button.R1 in pressed:
                continue
            if both_down:
                chord_down_now.add(ck)
                self._modifier_used.add(mod)
                self._consumed_keys.add(key)
                next_active_chords.add(action_id)
                if ck not in self._chord_started_at:
                    # 组合刚成立（成员此前未全部按下）：以本帧为计时起点
                    self._chord_started_at[ck] = ts
                    self._chord_long_done.discard(ck)
                started = self._chord_started_at[ck]
                if spec.mode == "hold":
                    held_actions.add(action_id)
                elif spec.mode == "long":
                    if ts - started >= LONG_PRESS_SECONDS:
                        held_actions.add(action_id)
                        self._chord_long_done.add(ck)
                    # 未达阈值：既不点按也不长按，等松开帧补点按
                else:  # tap：组合按下即触发一次（保持既有语义）
                    if ck not in self._active_chord_keys:
                        tapped_actions.add(action_id)
            else:
                # 组合已释放：long 组合若曾成立但未达长按阈值，按短按补一次点按。
                if ck in self._chord_started_at:
                    if (
                        spec.mode == "long"
                        and ck not in self._chord_long_done
                        and any(m in just_released for m in (mod, key))
                    ):
                        tapped_actions.add(action_id)
                    self._chord_started_at.pop(ck, None)
                    self._chord_long_done.discard(ck)

        # 记录本帧实际按住的组合键身份，供下一帧 tap 组合判断「是否刚成立」
        self._active_chord_keys = chord_down_now
        self._active_chords = next_active_chords

        # 2) 再处理单键绑定
        for action_id, key in singles:
            spec = ACTIONS_BY_ID[action_id]

            if spec.mode == "long":
                # 长按达到阈值后作为 hold 持续生效，直到松开；期间该键若被用作
                # 组合键修饰键（如 RB+十字键滚轮）则让位给组合键，不触发长按。
                started = self._pressed_at.get(key)
                if (
                    started is not None
                    and key in pressed
                    and key not in self._consumed_keys
                    and key not in self._modifier_used
                    and ts - started >= LONG_PRESS_SECONDS
                ):
                    held_actions.add(action_id)
                    self._long_active.add(key)
                continue

            if spec.mode == "tap" and key in long_keys:
                # 短按松开且本次按住期间未触发过长按 / 未被组合键消费 / 未在按下帧已触发，才补发 tap。
                if (
                    key in just_released
                    and key not in long_active_snapshot
                    and key not in consumed_snapshot
                    and key not in press_tapped_snapshot
                    and key not in self._consumed_keys
                    and key not in self._modifier_used
                ):
                    tapped_actions.add(action_id)
                continue

            if key in modifiers:
                if spec.mode == "hold":
                    # 按住动作绝不转为松手点按；未参与组合键时按住期间保持 held
                    if key in pressed and key not in self._modifier_used:
                        held_actions.add(action_id)
                else:
                    # 作为修饰键的短按动作：单独短按后在松开时触发（期间未参与组合才触发）
                    if key in just_released and key not in self._modifier_used:
                        tapped_actions.add(action_id)
                continue

            if key in self._consumed_keys:
                continue

            if spec.mode == "hold":
                if key in pressed:
                    held_actions.add(action_id)
            else:
                if key in just_pressed:
                    tapped_actions.add(action_id)
                    self._press_tapped_keys.add(key)

        # 修饰键 / 长按标记在抬起后重置（须放在单键判定之后）
        self._modifier_used -= just_released
        self._long_active -= just_released
        self._previous = pressed

        return ActionFrame(
            held_actions=frozenset(held_actions),
            tapped_actions=frozenset(tapped_actions),
            active_modifiers=frozenset(m for m in modifiers if m in pressed),
        )
