"""游戏内手柄按键提示 HUD：把《星布谷地》原生键盘按键帽覆盖成手柄按键提示。

工作原理（不注入游戏、不改游戏文件，只做屏幕识别 + 独立置顶透明窗口）：

1. 后台线程只在「游戏窗口在前台」且「HUD 开关打开」时，低频（默认 4Hz）截取
   游戏客户区；
2. 识别画面里的原生深色圆角按键帽（Esc / E / Tab / C / Alt / Q / Enter / F / R /
   Z / Space / 1 / 2 / 3 / 4 / F1 / F2 / F3 / X / L / K / G 等，内置字模来自实机
   截图）和右下角 / 提示条里的鼠标按键图标（按高亮象限区分左键 / 右键）；
3. 读取用户当前改键（含建造模式覆盖层）与当前手柄布局，把原生键名换算成
   手柄按键标签（例：E→X、Tab→LT、Alt→RS、X→LB+↑，DualSense 自动换成 ○/□）；
4. 在原生提示的同一位置画一个略大一圈的同款深色按键帽（#53493B + 米白粗体），
   把原来的键盘提示完全盖住，换成手柄提示。未绑定手柄键的原生提示保持原样。

覆盖层是独立的 Win32 分层透明窗口（WS_EX_LAYERED | WS_EX_TRANSPARENT |
WS_EX_TOPMOST | WS_EX_NOACTIVATE），鼠标完全穿透、不抢焦点；并通过
SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) 把自身排除在截屏之外，
避免「盖住原生按键帽 → 下一帧识别不到 → 提示闪烁」的反馈循环。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from dataclasses import dataclass
from ctypes import wintypes
from pathlib import Path

from .bindings import ACTIONS_BY_ID, BUILD_TOOL_GROUPS, DEFAULT_BINDINGS, DEFAULT_BUILD_OVERRIDES
from .model import Button, Kind, Profile
from .profiles import PROFILE_XBOX, profile_for

try:  # 精简构建（无 Pillow / numpy）下仍可安全导入，仅 hud_available() 为 False。
    import numpy as _np
except Exception:  # pragma: no cover - 取决于运行环境
    _np = None

try:
    from PIL import Image, ImageDraw, ImageFont, ImageGrab
except Exception:  # pragma: no cover - 取决于运行环境
    Image = ImageDraw = ImageFont = ImageGrab = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# 可调参数与原生样式
# ---------------------------------------------------------------------------

# 原生按键帽（实机取样：填充 #53493B，文字米白 #EAE7D5）。
PILL_FILL = (83, 73, 59)
PILL_TEXT = (234, 231, 213)

# 覆盖时间距：比原生提示向外扩出一圈，盖住抗锯齿边缘。
KEYCAP_PAD_RATIO = 0.095
MOUSE_PAD_RATIO = 0.075
# 文字大写高度（以原生按键帽高度为基准，实测原生 0.59~0.62）。
KEYCAP_TEXT_RATIO = 0.60
MOUSE_TEXT_RATIO = 0.56
CHIP_CORNER_RATIO = 0.24
# 场景道具 / 工具图标上的小键帽与工具栏数字角标（Z / R / Space / 1~4）：它们紧挨
# 着相邻图标与槽位，覆盖帽最多只允许加宽到原生宽度的这个倍数，放不下时缩小
# 字号，避免长组合键（如 LB+X、View）盖住旁边的图标。
COMPACT_CHIP_LABELS = frozenset({"Z", "R", "Space", "1", "2", "3", "4"})
COMPACT_CHIP_MAX_GROWTH = 1.6

# 字模匹配阈值：同分辨率真实命中约 1.0，跨分辨率 0.85~0.99，次优项最高约 0.70。
# 阈值不能太低：场景里的 [F] 键帽与 E 字形相近（相关度约 0.67~0.76），
# 旧阈值 0.72 会把 F 认成 E 再盖成 X；现在 F 有独立字模并映射 A，阈值也提高
# 到 0.84，未内置字模的键帽（B / R / P / 空格等，相似度最高约 0.82）保持原生、
# 不会被误盖。
MATCH_THRESHOLD = 0.84
MATCH_MARGIN = 0.04

# 原生键名 → 优先尝试的手柄动作（按顺序取第一个已绑定的）。
NORMAL_LABEL_ACTIONS: dict[str, tuple[str, ...]] = {
    "Esc": ("phone", "context_exit", "close_ui"),
    "E": ("bag",),
    "Tab": ("tool_wheel",),
    "C": ("camera",),
    "Alt": ("show_mouse",),
    "G": ("guidebook",),
    "Q": ("emote",),
    "Enter": ("chat",),
    "F2": ("activity_center",),
    "F3": ("star_sea",),
    "X": ("starbay",),
    "L": ("lomi_trace",),
    "K": ("planet_build",),
    "F": ("interact",),
    "R": ("stow_tool",),
    "Z": ("meal",),
    "Space": ("vault",),  # 跳跃 / 翻越提示（原生键帽是长条空格键符号）
    "1": ("dig_soil",),   # 种植 / 建造工具栏的数字角标
    "2": ("sow_seed",),
    "3": ("water_crop",),
    "4": (),              # 普通模式没有对应动作，保留原生提示
    "F1": (),  # 游戏内暂无对应手柄动作，保留原生提示
    "MOUSE_LEFT": ("use_tool",),
    "MOUSE_RIGHT": ("sprint",),
}
# 建造模式下同一个原生键含义变化：E 变成旋转物体 / 旋转印花，R 变成回收物品，
# 数字角标 1/2/3/4 变成当前工具组的工具（effective bindings 只激活当前组，
# 因此 1/2/3 的多组候选里只有当前组的动作有绑定；4 号移动物品在三个工具组
# 下都常驻 LB+↑）。
BUILD_LABEL_ACTIONS: dict[str, tuple[str, ...]] = {
    "E": ("build_rotate",),
    "F": ("build_focus",),
    "R": ("build_reclaim",),
    "1": ("build_tool_1", "build_river_1", "build_hill_1"),
    "2": ("build_tool_2", "build_river_2", "build_hill_2"),
    "3": ("build_tool_3", "build_river_3", "build_hill_3"),
    "4": ("build_tool_4",),
}

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\arialbd.ttf",
)


def hud_available() -> bool:
    """当前平台 / 构建是否具备 HUD 能力（Windows + Pillow + numpy）。"""
    return sys.platform == "win32" and _np is not None and Image is not None and ImageGrab is not None


def _default_font_path() -> str | None:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# 纯逻辑：原生键名 → 手柄按键标签（单测友好，不依赖 Pillow / numpy / Win32）
# ---------------------------------------------------------------------------

def effective_bindings_map(
    bindings: dict[str, str] | None,
    build_overrides: dict[str, str] | None,
    build_mode: bool = False,
    tool_group: int = 0,
) -> dict[str, str]:
    """与 BindingStore.effective_bindings 一致：建造模式叠加覆盖层并只激活当前工具组。"""
    base = dict(bindings or {})
    if not build_mode:
        return base
    merged = {**base, **(build_overrides or {})}
    for group_index, action_ids in enumerate(BUILD_TOOL_GROUPS):
        if group_index == tool_group:
            continue
        for action_id in action_ids:
            merged[action_id] = ""
    return merged


def format_chord_glyph(chord: str, profile: Profile) -> str:
    """把绑定组合（如 'l1+dpad_up|r1+west'）渲染成当前手柄布局的按键标签。

    - 多别名时取渲染结果最短的一个（如背包 'west|r1+west' → 'X'，而非 'RB+X'）；
    - 未绑定 / 非法组合返回空串。
    """
    rendered: list[str] = []
    for raw_alias in str(chord or "").split("|"):
        parts = [part.strip().lower() for part in raw_alias.split("+") if part.strip()]
        labels: list[str] = []
        for part in parts:
            try:
                button = Button(part)
            except ValueError:
                labels = []
                break
            labels.append(profile.glyph(button).label or "?")
        if labels:
            rendered.append("+".join(labels))
    if not rendered:
        return ""
    order = {text: index for index, text in enumerate(rendered)}
    return min(rendered, key=lambda text: (len(text), order[text]))


def native_label_glyphs(
    effective_bindings: dict[str, str],
    profile: Profile,
    build_mode: bool = False,
) -> dict[str, str]:
    """为每个已识别到的原生键名给出当前手柄提示标签；未绑定的键不出现在结果里。"""
    result: dict[str, str] = {}
    for label, actions in NORMAL_LABEL_ACTIONS.items():
        chain = actions
        override = BUILD_LABEL_ACTIONS.get(label) if build_mode else None
        if override:
            chain = override + tuple(action for action in actions if action not in override)
        for action_id in chain:
            if action_id not in ACTIONS_BY_ID:
                continue
            glyph = format_chord_glyph(effective_bindings.get(action_id, ""), profile)
            if glyph:
                result[label] = glyph
                break
    return result


def glyph_map_from_snapshot(
    snapshot: dict,
    default_kind: Kind = Kind.XBOX,
) -> tuple[dict[str, str], Kind]:
    """从 Hub 状态快照计算当前提示映射表，并返回识别到的手柄家族（供下次回退）。"""
    kind = default_kind
    profile_data = snapshot.get("profile")
    if isinstance(profile_data, dict):
        try:
            kind = Kind(str(profile_data.get("kind", "")))
        except ValueError:
            pass
    profile = profile_for(kind)
    # 守护进程尚未发布首批状态（或伪造快照缺字段）时回退到默认键位，
    # 避免 HUD 启动瞬间把所有提示都当「未绑定」而不覆盖。
    bindings = snapshot.get("bindings") or DEFAULT_BINDINGS
    overrides = snapshot.get("build_overrides")
    if not isinstance(overrides, dict) or not overrides:
        overrides = DEFAULT_BUILD_OVERRIDES
    effective = effective_bindings_map(
        bindings,
        overrides,
        bool(snapshot.get("build_mode", False)),
        int(snapshot.get("build_tool_group", 0) or 0),
    )
    return native_label_glyphs(effective, profile, bool(snapshot.get("build_mode", False))), kind


# ---------------------------------------------------------------------------
# 屏幕识别：原生按键帽 + 鼠标按键图标
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Prompt:
    """画面上识别到的一个原生提示（客户区像素坐标）。"""

    label: str  # 'Esc' / 'E' / 'Tab' / ... / 'MOUSE_LEFT' / 'MOUSE_RIGHT'
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0


@dataclass(frozen=True)
class Chip:
    """覆盖层要画的一个手柄按键帽（客户区像素坐标）。"""

    glyph: str
    x: int
    y: int
    w: int
    h: int
    text_height: float  # 大写字母目标像素高度


def _connected_components(mask) -> list[tuple[int, int, int, int, int]]:
    """按行游程 + 并查集做连通域标记，返回 (x0, y0, x1, y1, area)，右/下边界为开区间。"""
    height, width = mask.shape
    parent: list[int] = []

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    prev_runs: list[tuple[int, int, int]] = []
    runs: list[tuple[int, int, int, int]] = []
    for y in range(height):
        row = mask[y]
        if not row.any():  # 空行占绝大多数（UI 提示外的画面）：直接跳过，省掉逐行 diff
            prev_runs = []
            continue
        padded = _np.empty(width + 2, dtype=_np.int8)
        padded[0] = 0
        padded[1:-1] = row
        padded[-1] = 0
        changes = _np.flatnonzero(padded[1:] != padded[:-1])
        starts = changes[0::2]
        ends = changes[1::2] + 1
        cur_runs: list[tuple[int, int, int]] = []
        for s_raw, e_raw in zip(starts.tolist(), ends.tolist()):
            rid = len(parent)
            parent.append(rid)
            cur_runs.append((s_raw, e_raw, rid))
            runs.append((y, s_raw, e_raw, rid))
            for ps, pe, pid in prev_runs:
                if ps < e_raw and s_raw < pe:
                    ra, rb = find(rid), find(pid)
                    if ra != rb:
                        parent[rb] = ra
        prev_runs = cur_runs
    groups: dict[int, list[int]] = {}
    for y, s, e, rid in runs:
        root = find(rid)
        group = groups.get(root)
        if group is None:
            groups[root] = [y, y, s, e, e - s]
        else:
            if y < group[0]:
                group[0] = y
            if y > group[1]:
                group[1] = y
            if s < group[2]:
                group[2] = s
            if e > group[3]:
                group[3] = e
            group[4] += e - s
    return [(g[2], g[0], g[3], g[1] + 1, g[4]) for g in groups.values()]


def _pill_mask(rgb) -> "object":
    """原生按键帽底色的二值掩码。

    主样式（#53493B 附近）用于绝大多数键帽；跳跃 / 翻越图标下方的长条空格
    键帽底色更深、偏橄榄色（#423C23 附近），单独补一段色域，否则扫不到它。
    """
    r = rgb[..., 0]
    g = rgb[..., 1]
    b = rgb[..., 2]
    main = (
        (r >= 75) & (r <= 91)
        & (g >= 65) & (g <= 81)
        & (b >= 46) & (b <= 68)
    )
    space = (
        (r >= 60) & (r <= 74)
        & (g >= 54) & (g <= 67)
        & (b >= 27) & (b <= 45)
        & (r - g >= 2) & (r - g <= 12)
    )
    return main | space


def _text_mask(crop) -> "object":
    """从按键帽裁片提取文字灰度图，裁掉圆角外的背景，避免干扰字模匹配。"""
    h, w = crop.shape[:2]
    white = crop.min(axis=2).astype(_np.float32)
    mask = _np.clip((white - 70.0) / (210.0 - 70.0), 0.0, 1.0)
    yy, xx = _np.mgrid[0:h, 0:w].astype(_np.float32) + 0.5
    radius = max(2.0, 0.22 * h)
    inset = 1.5
    x0, x1 = inset + radius, w - inset - radius
    y0, y1 = inset + radius, h - inset - radius
    dx = _np.maximum(_np.maximum(x0 - xx, xx - x1), 0.0)
    dy = _np.maximum(_np.maximum(y0 - yy, yy - y1), 0.0)
    inside = (dx * dx + dy * dy) <= (radius - inset) * (radius - inset)
    mask[~inside] = 0.0
    return mask


def _normalize_text(text_crop) -> "object | None":
    """按文字实际高度归一化到 28px（保留宽高比），返回 float32 0..1 数组。"""
    height, width = text_crop.shape
    target = 28
    new_width = max(2, int(round(width * target / height)))
    resized = Image.fromarray((text_crop * 255).astype(_np.uint8), mode="L").resize(
        (new_width, target), Image.LANCZOS
    )
    return _np.asarray(resized, dtype=_np.float32) / 255.0


def _template_score(candidate, template) -> tuple[float, float, float]:
    """候选字模与模板的归一化互相关（带 ±1px 微移与宽高比惩罚）。"""
    th, tw = template.shape
    resized = _np.asarray(
        Image.fromarray((candidate * 255).astype(_np.uint8)).resize((tw, th), Image.LANCZOS),
        dtype=_np.float32,
    ) / 255.0
    a = resized - resized.mean()
    b = template - template.mean()
    denom_b = float((b * b).sum())
    best = -1.0
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            shifted = _np.roll(_np.roll(a, dy, axis=0), dx, axis=1)
            denom = float(_np.sqrt((shifted * shifted).sum() * denom_b))
            if denom > 1e-6:
                best = max(best, float((shifted * b).sum() / denom))
    aspect_penalty = abs(float(_np.log((candidate.shape[1] / candidate.shape[0]) / (tw / th))))
    return best - 0.25 * aspect_penalty, best, aspect_penalty


class PromptRecognizer:
    """识别游戏客户区截图里的原生键盘按键帽与鼠标按键图标。"""

    def __init__(self, templates: dict | None = None) -> None:
        if _np is None or Image is None:
            raise RuntimeError("HUD recognition requires numpy and Pillow")
        if templates is None:
            from .hud_templates import load_templates

            templates = load_templates()
        self.templates = templates
        self._label_cache: dict[tuple[int, int, int, int], tuple[tuple, str | None]] = {}

    # ---- 原生按键帽 ----
    def recognize(self, rgb, reference_width: float | None = None) -> list[Prompt]:
        """rgb: H×W×3 uint8 数组（游戏客户区）。返回按位置排序的原生提示列表。

        reference_width 仅用于裁片单测：给出 UI 缩放基准宽度（如 1920 / 2560）；
        正常识别整块游戏客户区时省略即可（基准 = 客户区宽度）。
        """
        height, width = rgb.shape[:2]
        if height < 16 or width < 32:
            return []
        ref = float(reference_width or width)
        prompts = self._detect_keycaps(rgb, ref)
        prompts.extend(self._detect_mouse_icons(rgb, ref))
        prompts.sort(key=lambda p: (p.y, p.x))
        return prompts

    def _detect_keycaps(self, rgb, ref_width: float) -> list[Prompt]:
        mask = _pill_mask(rgb)
        found: list[Prompt] = []
        for x0, y0, x1, y1, area in _connected_components(mask):
            w, h = x1 - x0, y1 - y0
            if not (0.0085 * ref_width <= h <= 0.020 * ref_width):
                continue
            if not (0.012 * ref_width <= w <= 0.055 * ref_width):
                continue
            aspect = w / float(h)
            if not (0.95 <= aspect <= 4.6):
                continue
            if area < 0.52 * w * h:
                continue
            label = self._classify_keycap(rgb, x0, y0, w, h)
            if label:
                found.append(Prompt(label, x0, y0, w, h))
        return found

    def _classify_keycap(self, rgb, x0: int, y0: int, w: int, h: int) -> str | None:
        cache_key = (x0, y0, w, h)
        crop = rgb[y0:y0 + h, x0:x0 + w]
        mask = _text_mask(crop)
        rows = _np.flatnonzero(mask.max(axis=1) > 0.35)
        cols = _np.flatnonzero(mask.max(axis=0) > 0.35)
        if len(rows) == 0 or len(cols) == 0:
            return None
        # 内容指纹：位置尺寸相同但换了键名（如 F1→F3）时缓存不会误命中。
        thumb = Image.fromarray((mask * 255).astype(_np.uint8), mode="L").resize((12, 12), Image.BILINEAR)
        signature = tuple((_np.asarray(thumb, dtype=_np.uint8) // 24).ravel().tolist())
        cached = self._label_cache.get(cache_key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        r0, r1 = max(0, int(rows[0]) - 1), min(h, int(rows[-1]) + 2)
        c0, c1 = max(0, int(cols[0]) - 1), min(w, int(cols[-1]) + 2)
        normalized = _normalize_text(mask[r0:r1, c0:c1])
        label = self._best_label(normalized)
        if len(self._label_cache) > 256:
            self._label_cache.clear()
        self._label_cache[cache_key] = (signature, label)
        return label

    def _best_label(self, candidate) -> str | None:
        cand_aspect = candidate.shape[1] / float(candidate.shape[0])
        scored: list[tuple[float, str]] = []
        for name, variants in self.templates.items():
            best = -1.0
            for template in variants:
                tmpl_aspect = template.shape[1] / float(template.shape[0])
                if abs(float(_np.log(cand_aspect / tmpl_aspect))) > 0.35:
                    continue
                total, _corr, _penalty = _template_score(candidate, template)
                if total > best:
                    best = total
            if best > -1.0:
                scored.append((best, name))
        if not scored:
            return None
        scored.sort(reverse=True)
        best_score, best_name = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else -1.0
        if best_score >= MATCH_THRESHOLD and best_score - runner_up >= MATCH_MARGIN:
            return best_name
        return None

    # ---- 鼠标按键图标（左键 / 右键高亮象限）----
    def _detect_mouse_icons(self, rgb, ref_width: float) -> list[Prompt]:
        height, width = rgb.shape[:2]
        scale = ref_width / 1920.0
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        # 颜色范围放宽到覆盖缩放到较小窗口后的抗锯齿混合像素；用 r>=g>=b
        # 的暖色关系把蓝色 / 深绿游戏背景排除在鼠标轮廓之外。
        orange = (
            (r >= 198) & (r <= 250) & (g >= 155) & (g <= 200) & (b >= 45) & (b <= 95)
            & (r >= g) & (g >= b)
        )
        cream = (r >= 220) & (g >= 215) & (b >= 190) & (b <= 240)
        dark = (
            (r >= 45) & (r <= 92) & (g >= 36) & (g <= 84) & (b >= 15) & (b <= 68)
            & (r >= g) & (g >= b + 2)
        )
        found: list[Prompt] = []
        min_wedge = 18.0 * scale * scale
        max_wedge = 115.0 * scale * scale
        pad = int(round(28 * scale))
        min_cream = 30.0 * scale * scale
        min_dark = 25.0 * scale * scale
        for ox0, oy0, ox1, oy1, area in _connected_components(orange):
            if not (min_wedge <= area <= max_wedge):
                continue
            ow, oh = ox1 - ox0, oy1 - oy0
            if not (0.4 <= ow / float(max(1, oh)) <= 2.5):
                continue
            wedge_cx = (ox0 + ox1 - 1) / 2.0
            wedge_cy = (oy0 + oy1 - 1) / 2.0
            lx0, ly0 = max(0, int(wedge_cx) - pad), max(0, int(wedge_cy) - pad)
            lx1, ly1 = min(width, int(wedge_cx) + pad + 1), min(height, int(wedge_cy) + pad + 1)
            # 先看小窗口里有没有足量的米白鼠标身与深色轮廓：绝大多数世界里的
            # 橙色物件到此为止，不用逐候选跑局部连通域。
            if int(cream[ly0:ly1, lx0:lx1].sum()) < min_cream:
                continue
            if int(dark[ly0:ly1, lx0:lx1].sum()) < min_dark:
                continue
            local_dark = dark[ly0:ly1, lx0:lx1]
            best_ring: tuple[int, int, int, int, float] | None = None
            for dx0, dy0, dx1, dy1, darea in _connected_components(local_dark):
                rw, rh = dx1 - dx0, dy1 - dy0
                if not (0.010 * ref_width <= rw <= 0.021 * ref_width):
                    continue
                if not (0.012 * ref_width <= rh <= 0.023 * ref_width):
                    continue
                if not (0.5 <= rw / float(rh) <= 1.15):
                    continue
                # 鼠标图标是竖向椭圆环：高亮象限的质心必须落在环的外接框内。
                if not (dx0 - 1 <= wedge_cx - lx0 <= dx1 + 1 and dy0 - 1 <= wedge_cy - ly0 <= dy1 + 1):
                    continue
                cream_count = int(cream[ly0 + dy0:ly0 + dy1, lx0 + dx0:lx0 + dx1].sum())
                if cream_count < 0.15 * rw * rh:
                    continue
                if darea < 0.15 * rw * rh:
                    continue
                if best_ring is None or rw * rh > best_ring[2] * best_ring[3]:
                    best_ring = (dx0 + lx0, dy0 + ly0, rw, rh, darea)
            if best_ring is None:
                continue
            rx, ry, rw, rh, _ = best_ring
            ring_cx = rx + rw / 2.0
            label = "MOUSE_LEFT" if wedge_cx < ring_cx else "MOUSE_RIGHT"
            found.append(Prompt(label, int(rx), int(ry), int(rw), int(rh)))
        # 去重：同一图标（外接框几乎重合）只留一个。
        unique: list[Prompt] = []
        for prompt in found:
            if all(
                abs(prompt.x - other.x) > 4 * scale or abs(prompt.y - other.y) > 4 * scale
                for other in unique
            ):
                unique.append(prompt)
        return unique


# ---------------------------------------------------------------------------
# 覆盖层排版与绘制
# ---------------------------------------------------------------------------

def _fit_font(text_height: float, font_path: str | None, glyph: str | None = None):
    """返回使墨迹高度约等于 text_height 的字体对象。

    单字符按自身墨迹高度定尺寸：箭头 / □ / × 这类符号在字体里天然偏小，
    单独显示时放大到与字母相同高度，不会比旁边的 X / B 小一圈。
    """
    path = font_path or _default_font_path()
    if not path:
        return ImageFont.load_default()
    reference = ImageFont.truetype(path, 100)
    probe = glyph if glyph and len(glyph) == 1 else "E"
    bbox = reference.getbbox(probe)
    ink_ratio = max(0.1, (bbox[3] - bbox[1]) / 100.0)
    size = max(8, int(round(text_height / ink_ratio)))
    return ImageFont.truetype(path, size)


def plan_chips(prompts: list[Prompt], glyph_map: dict[str, str], font_path: str | None = None) -> list[Chip]:
    """把「原生提示 + 手柄标签」排成要绘制的覆盖按键帽（需要 Pillow）。"""
    if Image is None or ImageFont is None:
        raise RuntimeError("HUD rendering requires Pillow")
    chips: list[Chip] = []
    for prompt in prompts:
        glyph = glyph_map.get(prompt.label)
        if not glyph:
            continue
        is_mouse = prompt.label.startswith("MOUSE_")
        if is_mouse:
            # 鼠标图标嵌在提示句子里（「长按🖱，并移动鼠标…」），覆盖帽必须保持
            # 与图标相当的大小，字号按可用宽度收缩，避免盖住相邻标点 / 文字。
            pad = max(2, int(round(prompt.h * MOUSE_PAD_RATIO)))
            chip_h = prompt.h + 2 * pad
            chip_w = prompt.w + 2 * pad
            side_margin = max(2, int(round(chip_w * 0.10)))
            max_text_w = max(8, chip_w - 2 * side_margin)
            text_height = prompt.h * MOUSE_TEXT_RATIO
            for _ in range(3):
                font = _fit_font(text_height, font_path, glyph)
                tb = font.getbbox(glyph)
                text_w = max(1, tb[2] - tb[0])
                if text_w <= max_text_w:
                    break
                text_height *= max_text_w / float(text_w)
        else:
            pad = max(2, int(round(prompt.h * KEYCAP_PAD_RATIO)))
            chip_h = prompt.h + 2 * pad
            base_w = prompt.w + 2 * pad
            text_height = prompt.h * KEYCAP_TEXT_RATIO
            if prompt.label in COMPACT_CHIP_LABELS:
                margin = max(2, int(round(chip_h * 0.10)))
                max_chip_w = int(round(base_w * COMPACT_CHIP_MAX_GROWTH))
                max_text_w = max(8, max_chip_w - 2 * margin)
                for _ in range(3):
                    font = _fit_font(text_height, font_path, glyph)
                    tb = font.getbbox(glyph)
                    text_w = max(1, tb[2] - tb[0])
                    if text_w <= max_text_w:
                        break
                    text_height *= max_text_w / float(text_w)
                font = _fit_font(text_height, font_path, glyph)
                tb = font.getbbox(glyph)
                text_w = max(1, tb[2] - tb[0])
                chip_w = max(base_w, min(max_chip_w, text_w + 2 * margin))
            else:
                font = _fit_font(text_height, font_path, glyph)
                tb = font.getbbox(glyph)
                text_w = tb[2] - tb[0]
                side_pad = max(pad, int(round(chip_h * 0.36)))
                chip_w = max(base_w, text_w + 2 * side_pad)
        x = int(round(prompt.cx - chip_w / 2.0))
        y = int(round(prompt.cy - chip_h / 2.0))
        chips.append(Chip(glyph, x, y, int(chip_w), int(chip_h), float(text_height)))
    return chips


def render_hud_frame(
    size: tuple[int, int],
    chips: list[Chip],
    opacity: float = 1.0,
    font_path: str | None = None,
):
    """绘制一帧透明 RGBA 画布：每个按键帽 3× 超采样圆角 + 米白粗体手柄字符。"""
    if Image is None or ImageDraw is None or ImageFont is None:
        raise RuntimeError("HUD rendering requires Pillow")
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    supersample = 3
    alpha_factor = max(0.0, min(1.0, float(opacity)))
    for chip in chips:
        ss_font = _fit_font(chip.text_height * supersample, font_path, chip.glyph)
        bbox = ss_font.getbbox(chip.glyph)
        ink_w = bbox[2] - bbox[0]
        ink_h = bbox[3] - bbox[1]
        sw, sh = chip.w * supersample, chip.h * supersample
        tile = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        draw = ImageDraw.Draw(tile)
        radius = int(round(CHIP_CORNER_RATIO * chip.h * supersample))
        draw.rounded_rectangle((0, 0, sw - 1, sh - 1), radius=radius, fill=(*PILL_FILL, 255))
        tx = (sw - ink_w) / 2.0 - bbox[0]
        ty = (sh - ink_h) / 2.0 - bbox[1]
        draw.text((tx, ty), chip.glyph, font=ss_font, fill=(*PILL_TEXT, 255))
        tile = tile.resize((chip.w, chip.h), Image.LANCZOS)
        if alpha_factor < 0.999:
            alpha = tile.getchannel("A").point(lambda value: int(round(value * alpha_factor)))
            tile.putalpha(alpha)
        canvas.alpha_composite(tile, (chip.x, chip.y))
    return canvas


# ---------------------------------------------------------------------------
# Win32 分层覆盖窗口
# ---------------------------------------------------------------------------

_IS_WIN = sys.platform == "win32"

if _IS_WIN:
    _U32 = ctypes.WinDLL("user32", use_last_error=True)
    _G32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:  # pragma: no cover - 非 Windows 只保证可导入
    _U32 = _G32 = _K32 = None

_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WS_POPUP = 0x80000000
_ULW_ALPHA = 0x02
_AC_SRC_OVER = 0x00
_AC_SRC_ALPHA = 0x01
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_SW_SHOWNOACTIVATE = 4
_SW_HIDE = 0
_HWND_TOPMOST = -1
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040
_WM_DESTROY = 0x0002
_WM_NCHITTEST = 0x0084
_WM_MOUSEACTIVATE = 0x0021
_WM_ERASEBKGND = 0x0014
_HTTRANSPARENT = -1
_MA_NOACTIVATE = 3
_PM_REMOVE = 0x0001
_QS_ALLINPUT = 0x04FF


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


_OVERLAY_CLASS_NAME = "PetitPadHudOverlayWnd"
_OVERLAY_CLASS_ATOM = 0
_OVERLAY_WNDPROC: "object | None" = None


def _configure_win32() -> None:
    global _OVERLAY_WNDPROC
    if not _IS_WIN:
        return
    _K32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _K32.GetModuleHandleW.restype = wintypes.HMODULE
    _U32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _U32.DefWindowProcW.restype = _LRESULT
    _U32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _U32.RegisterClassExW.restype = wintypes.ATOM
    _U32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _U32.CreateWindowExW.restype = wintypes.HWND
    _U32.DestroyWindow.argtypes = [wintypes.HWND]
    _U32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _U32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    _U32.SetWindowPos.restype = wintypes.BOOL
    _U32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
        ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
    ]
    _U32.UpdateLayeredWindow.restype = wintypes.BOOL
    _U32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _U32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    _U32.GetDC.argtypes = [wintypes.HWND]
    _U32.GetDC.restype = wintypes.HDC
    _U32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _U32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    _U32.PeekMessageW.restype = wintypes.BOOL
    _U32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _U32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _U32.DispatchMessageW.restype = _LRESULT
    _U32.MsgWaitForMultipleObjects.argtypes = [
        wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD,
    ]
    _U32.MsgWaitForMultipleObjects.restype = wintypes.DWORD
    _G32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _G32.CreateCompatibleDC.restype = wintypes.HDC
    _G32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    _G32.CreateDIBSection.restype = wintypes.HBITMAP
    _G32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _G32.SelectObject.restype = wintypes.HGDIOBJ
    _G32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _G32.DeleteDC.argtypes = [wintypes.HDC]

    def _wnd_proc(hwnd, msg, wparam, lparam):
        if msg == _WM_NCHITTEST:
            return _HTTRANSPARENT
        if msg == _WM_MOUSEACTIVATE:
            return _MA_NOACTIVATE
        if msg == _WM_ERASEBKGND:
            return 1
        return _U32.DefWindowProcW(hwnd, msg, wparam, lparam)

    _OVERLAY_WNDPROC = _WNDPROC(_wnd_proc)


_configure_win32()


def _pump_messages() -> None:
    if not _IS_WIN:
        return
    msg = wintypes.MSG()
    while _U32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_REMOVE):
        _U32.TranslateMessage(ctypes.byref(msg))
        _U32.DispatchMessageW(ctypes.byref(msg))


def _wait_messages(milliseconds: int) -> None:
    """等待新消息或超时（不阻塞窗口消息处理，鼠标命中测试不会卡住）。"""
    if not _IS_WIN:
        time.sleep(milliseconds / 1000.0)
        return
    _U32.MsgWaitForMultipleObjects(0, None, False, int(milliseconds), _QS_ALLINPUT)
    _pump_messages()


def _ensure_overlay_class() -> bool:
    if not _IS_WIN:
        return False
    global _OVERLAY_CLASS_ATOM
    if _OVERLAY_CLASS_ATOM:
        return True
    wc = _WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
    wc.lpfnWndProc = _OVERLAY_WNDPROC
    wc.hInstance = _K32.GetModuleHandleW(None)
    wc.lpszClassName = _OVERLAY_CLASS_NAME
    atom = _U32.RegisterClassExW(ctypes.byref(wc))
    if not atom:
        # 1410 = 类已注册（同进程之前创建过控制器），复用即可。
        if ctypes.get_last_error() != 1410:
            return False
    _OVERLAY_CLASS_ATOM = atom or 1
    return True


class OverlayWindow:
    """点击穿透、置顶、不抢焦点的分层窗口；必须在将调用 _wait_messages 的线程里创建。"""

    def __init__(self) -> None:
        self.hwnd: int = 0
        self.excluded_from_capture = False
        self.visible = False
        self._memdc = None
        self._bitmap = None
        self._old_bitmap = None
        self._bits = ctypes.c_void_p()
        self._size = (0, 0)

    def create(self) -> bool:
        if not _IS_WIN or not _ensure_overlay_class():
            return False
        ex_style = (
            _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOPMOST
            | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
        )
        hwnd = _U32.CreateWindowExW(
            ex_style, _OVERLAY_CLASS_NAME, "PetitPadHUD", _WS_POPUP,
            0, 0, 1, 1, None, None, _K32.GetModuleHandleW(None), None,
        )
        if not hwnd:
            return False
        self.hwnd = int(hwnd)
        self.excluded_from_capture = bool(
            _U32.SetWindowDisplayAffinity(self.hwnd, _WDA_EXCLUDEFROMCAPTURE)
        )
        return True

    def destroy(self) -> None:
        if not _IS_WIN:
            return
        if self.hwnd:
            try:
                _U32.DestroyWindow(self.hwnd)
            except Exception:
                pass
            self.hwnd = 0
        if self._memdc:
            try:
                if self._old_bitmap:
                    _G32.SelectObject(self._memdc, self._old_bitmap)
                if self._bitmap:
                    _G32.DeleteObject(self._bitmap)
                _G32.DeleteDC(self._memdc)
            except Exception:
                pass
        self._memdc = None
        self._bitmap = None
        self._old_bitmap = None
        self._bits = ctypes.c_void_p()
        self._size = (0, 0)
        self.visible = False

    def _ensure_surface(self, width: int, height: int) -> bool:
        if self._size == (width, height) and self._memdc and self._bits.value:
            return True
        if self._memdc:
            if self._old_bitmap:
                _G32.SelectObject(self._memdc, self._old_bitmap)
            if self._bitmap:
                _G32.DeleteObject(self._bitmap)
            _G32.DeleteDC(self._memdc)
            self._memdc = self._bitmap = self._old_bitmap = None
            self._bits = ctypes.c_void_p()
            self._size = (0, 0)
        memdc = _G32.CreateCompatibleDC(None)
        if not memdc:
            return False
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        bitmap = _G32.CreateDIBSection(memdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            _G32.DeleteDC(memdc)
            return False
        old = _G32.SelectObject(memdc, bitmap)
        self._memdc, self._bitmap, self._old_bitmap, self._bits = memdc, bitmap, old, bits
        self._size = (width, height)
        return True

    def hide(self) -> None:
        if not _IS_WIN or not self.hwnd:
            return
        if self.visible:
            _U32.ShowWindow(self.hwnd, _SW_HIDE)
            self.visible = False

    def show_frame(self, x: int, y: int, width: int, height: int, frame_rgba) -> bool:
        """把 RGBA 画布（Pillow Image）贴到屏幕 (x, y) 并置顶显示。"""
        if not _IS_WIN or not self.hwnd or _np is None:
            return False
        if width <= 0 or height <= 0 or not self._ensure_surface(width, height):
            return False
        if frame_rgba.size != (width, height):
            frame_rgba = frame_rgba.resize((width, height))
        arr = _np.asarray(frame_rgba.convert("RGBA"), dtype=_np.uint8)
        alpha = arr[:, :, 3:4].astype(_np.float32) / 255.0
        premul = _np.empty((height, width, 4), dtype=_np.uint8)
        premul[:, :, 0] = _np.round(arr[:, :, 2].astype(_np.float32) * alpha[:, :, 0])
        premul[:, :, 1] = _np.round(arr[:, :, 1].astype(_np.float32) * alpha[:, :, 0])
        premul[:, :, 2] = _np.round(arr[:, :, 0].astype(_np.float32) * alpha[:, :, 0])
        premul[:, :, 3] = arr[:, :, 3]
        premul = _np.ascontiguousarray(premul)
        ctypes.memmove(self._bits.value, premul.ctypes.data, premul.nbytes)

        pt_dst = wintypes.POINT(int(x), int(y))
        size = wintypes.SIZE(int(width), int(height))
        pt_src = wintypes.POINT(0, 0)
        blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
        screen_dc = _U32.GetDC(None)
        try:
            ok = _U32.UpdateLayeredWindow(
                self.hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(size),
                self._memdc, ctypes.byref(pt_src), 0, ctypes.byref(blend), _ULW_ALPHA,
            )
        finally:
            _U32.ReleaseDC(None, screen_dc)
        if not ok:
            return False
        if not self.visible:
            _U32.ShowWindow(self.hwnd, _SW_SHOWNOACTIVATE)
            _U32.SetWindowPos(
                self.hwnd, wintypes.HWND(_HWND_TOPMOST), int(x), int(y), int(width), int(height),
                _SWP_NOACTIVATE | _SWP_SHOWWINDOW,
            )
            self.visible = True
        return True


# ---------------------------------------------------------------------------
# 游戏窗口前台判定（只认「进程名强命中」或「进程名读不到 + 标题命中」）
# ---------------------------------------------------------------------------

if _IS_WIN:
    _FG32 = ctypes.WinDLL("user32", use_last_error=True)
    _FG32.GetForegroundWindow.restype = wintypes.HWND
    _FG32.IsIconic.argtypes = [wintypes.HWND]
    _FG32.IsIconic.restype = wintypes.BOOL
    _FG32.IsWindowVisible.argtypes = [wintypes.HWND]
    _FG32.IsWindowVisible.restype = wintypes.BOOL
    _FG32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _FG32.GetClientRect.restype = wintypes.BOOL
    _FG32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _FG32.ClientToScreen.restype = wintypes.BOOL
else:  # pragma: no cover
    _FG32 = None


def game_client_bounds() -> tuple[int, int, int, int, int] | None:
    """前台是《星布谷地》游戏窗口时返回 (x, y, w, h, hwnd)（物理像素客户区）。"""
    if not _IS_WIN:
        return None
    from . import sink

    try:
        hwnd = int(_FG32.GetForegroundWindow() or 0)
    except Exception:
        return None
    if not hwnd:
        return None
    exe = sink._window_process_exe(hwnd)
    if exe:
        if not sink._exe_matches_game(exe):
            return None
    elif not sink._title_matches_game(sink._window_title(hwnd)):
        return None
    if _FG32.IsIconic(hwnd) or not _FG32.IsWindowVisible(hwnd):
        return None
    rect, origin = wintypes.RECT(), wintypes.POINT()
    if not _FG32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    if not _FG32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    width, height = int(rect.right - rect.left), int(rect.bottom - rect.top)
    if width < 320 or height < 240:
        return None
    return int(origin.x), int(origin.y), width, height, hwnd


# ---------------------------------------------------------------------------
# 后台控制器：截屏 → 识别 → 映射 → 渲染 → 覆盖窗口
# ---------------------------------------------------------------------------

CAPTURE_INTERVAL = 0.25


class HudController:
    """HUD 后台线程；由 __main__ 在守护进程启动时创建，退出时 stop()。"""

    def __init__(self, hub, *, interval: float = CAPTURE_INTERVAL, font_path: str | None = None) -> None:
        self.hub = hub
        self.interval = interval
        self.font_path = font_path
        self.last_error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_kind = Kind.XBOX

    def start(self) -> bool:
        if not hud_available():
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="PetitPadHud", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None

    # ---- 线程主体 ----
    def _run(self) -> None:
        overlay = OverlayWindow()
        if not overlay.create():
            return
        try:
            recognizer = PromptRecognizer()
            self._loop(overlay, recognizer)
        except Exception as exc:  # 任何异常都不能影响主守护进程
            self.last_error = f"{type(exc).__name__}: {exc}"
        finally:
            overlay.destroy()

    def _snapshot(self) -> dict:
        try:
            snap = self.hub.snapshot()
            return snap if isinstance(snap, dict) else {}
        except Exception:
            return {}

    def _loop(self, overlay: OverlayWindow, recognizer: PromptRecognizer) -> None:
        next_capture = 0.0
        last_chips_key: tuple | None = None
        last_opacity = -1.0
        last_bounds: tuple[int, int, int, int, int] | None = None

        while not self._stop.is_set():
            wait_ms = 40
            try:
                snap = self._snapshot()
                config = snap.get("config") or {}
                enabled = bool(config.get("hud_enabled", True))
                opacity = round(max(0.3, min(1.0, float(config.get("hud_opacity", 1.0) or 1.0))), 2)
                bounds = game_client_bounds() if enabled else None
                if bounds is None:
                    overlay.hide()
                    last_chips_key = None
                    last_bounds = None
                    last_opacity = -1.0
                else:
                    x, y, width, height, _hwnd = bounds
                    now = time.monotonic()
                    if bounds != last_bounds or now >= next_capture:
                        next_capture = now + self.interval
                        glyph_map, kind = glyph_map_from_snapshot(snap, self._last_kind)
                        self._last_kind = kind
                        hidden_for_capture = False
                        if not overlay.excluded_from_capture and overlay.visible:
                            # 极老系统不支持 WDA_EXCLUDEFROMCAPTURE：抓屏瞬间先藏起覆盖层。
                            overlay.hide()
                            hidden_for_capture = True
                        prompts: list[Prompt] = []
                        try:
                            shot = ImageGrab.grab(
                                bbox=(x, y, x + width, y + height), all_screens=True
                            )
                            rgb = _np.asarray(shot.convert("RGB"), dtype=_np.uint8)
                            prompts = recognizer.recognize(rgb)
                        except Exception as exc:
                            self.last_error = f"capture: {type(exc).__name__}: {exc}"
                            prompts = []
                        chips = plan_chips(prompts, glyph_map, self.font_path)
                        chips_key = tuple(
                            (c.glyph, c.x, c.y, c.w, c.h, round(c.text_height, 1)) for c in chips
                        )
                        if chips:
                            if (chips_key != last_chips_key or opacity != last_opacity
                                    or bounds != last_bounds or hidden_for_capture or not overlay.visible):
                                frame = render_hud_frame((width, height), chips, opacity, self.font_path)
                                overlay.show_frame(x, y, width, height, frame)
                                last_chips_key = chips_key
                                last_opacity = opacity
                        else:
                            overlay.hide()
                            last_chips_key = ()
                            last_opacity = opacity
                        last_bounds = bounds
                    elif overlay.visible:
                        # 位置不变时无需重绘；若游戏窗口恰好被遮挡或切换，下轮前台判定会隐藏。
                        pass
            except Exception as exc:
                self.last_error = f"loop: {type(exc).__name__}: {exc}"
                try:
                    overlay.hide()
                except Exception:
                    pass
                last_chips_key = None
                last_bounds = None
                wait_ms = 400
            _wait_messages(wait_ms)
