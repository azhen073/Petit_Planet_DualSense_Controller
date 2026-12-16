"""把手柄动作与 DualSense 触控板事件落到《星布谷地》(PetitPlanet.exe) 的键鼠输入上。

不读写游戏进程、不注入 DLL；采用非阻塞帧计时点按脉冲（~48ms），
确保 120Hz 循环不卡顿，且 60fps Unity InputSystem 稳定捕获每一次点按与滑动手势。
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes

from .bindings import ACTIONS_BY_ID
from .engine import Command
from .input_mode import PETITPAD_EXTRA_INFO
from .model import Button

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
WHEEL_DELTA = 120

# 游戏窗口右上角第一个手机形/离开按钮的比例无关锚点（从 1920x1200 实机量取并改按右缘+高度 H 锚定）：
# 1920 * 0.622 = 1194.24 -> 距右边缘 725.76px -> 725.76 / 1200 = 0.6048 * H。
# 相比旧版 width * 0.622，按 right - H * right_h 锚定可自动适配 16:9 / 16:10 / 21:9 超宽屏与窗口化缩放。
CONTEXT_BUTTON_X = 0.622  # 保留常量向后兼容
CONTEXT_BUTTON_Y = 0.035
CONTEXT_BUTTON_RIGHT_H = 0.6048
CONTEXT_BUTTON_TOP_H = 0.035
# 3D 锁光标视角下，先按住 LALT 等待游戏放出自由光标再移动点击，避免视角抖动与光标重居中吞点击。
CONTEXT_ALT_WAIT_SECONDS = 0.055
CONTEXT_ALT_RELEASE_GRACE = 0.030
# 聊天 Enter 安全间隔：当 LALT 刚处于按下态时，必须先松开 LALT 并等待 ≥3 个 60fps 帧再发 Enter，
# 避免 Windows / Unity 把同帧内的 LALT UP + ENTER DOWN 识别成 Alt+Enter（切换全屏/窗口）。
ENTER_ALT_PRE_DELAY_SECONDS = 0.055
ENTER_ALT_POST_GRACE_SECONDS = 0.045


def resolve_context_button_pos(
    bounds: tuple[int, int, int, int],
    *,
    right_h: float = CONTEXT_BUTTON_RIGHT_H,
    top_h: float = CONTEXT_BUTTON_TOP_H,
) -> tuple[int, int]:
    """按游戏客户区右边缘 + 高度比例计算场景按钮物理像素坐标（适配 16:9 / 16:10 / 21:9）。"""
    left, top, right, bottom = bounds
    w = max(1, right - left)
    h = max(1, bottom - top)
    x = right - round(h * float(right_h))
    y = top + round(h * float(top_h))
    x = max(left + 4, min(right - 4, x))
    y = max(top + 4, min(bottom - 4, y))
    return (x, y)

# 虚拟桌面（可含多显示器）物理像素范围。
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20

GAME_EXE_NAMES = frozenset({"petitplanet.exe", "xingbugudi.exe", "petit planet.exe"})
GAME_TITLE_TOKENS = ("星布谷地", "petitplanet", "petit planet")
# Unity 默认窗口类，仅用于诊断展示（fg_class）。**不作为游戏身份判据**：
# 任何 Unity 游戏都可能是 UnityWndClass / UnityContainerWndClass，仅凭类名
# 会把无关 Unity 窗口误判为目标并向其注入键鼠（H1 缺陷）。身份只能由
# 进程名或窗口标题这类能区分具体游戏的信息确认。
GAME_CLASS_NAMES = frozenset({"unitywndclass", "unitycontainerwndclass"})

# 一旦通过强判据（进程名 / 标题）确认过游戏窗口，后续帧用句柄直接比较。
# 反作弊对进程名的拒绝是间歇性的，缓存可以避免映射在「读到 / 读不到」间抖动；
# 缓存命中时会复核身份，读到明确不匹配的进程/标题即失效（防句柄复用误投）。
_game_hwnd_cache: int = 0

# 《星布谷地》键鼠布局虚拟键码：24 项原生操作 + 7 项补充键位 + 方向键（保留兼容）。
# 补充键位来自实机截图与用户实机反馈（F2/F3/K/T/1/2/3），具体绑定由运行时 CDN 下发。
VK = {
    "W": 0x57, "A": 0x41, "S": 0x53, "D": 0x44,
    "F": 0x46, "SPACE": 0x20, "LCTRL": 0xA2, "SHIFT": 0xA0,
    "Z": 0x5A, "LALT": 0xA4, "R": 0x52, "ESC": 0x1B,
    "TAB": 0x09, "E": 0x45, "L": 0x4C, "X": 0x58,
    "C": 0x43, "M": 0x4D, "J": 0x4A, "Q": 0x51,
    "ENTER": 0x0D, "G": 0x47,
    # 7 项补充键位：F2/F3 功能键、K/T 字母键、1/2/3 数字键（种植模式）。
    "F2": 0x71, "F3": 0x72, "K": 0x4B, "T": 0x54,
    # 1/2/3 用于种植模式与建造工具；4 为建造模式「移动物品」（道路/印花工具）。
    "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    # 方向键虚拟键码：网格导航已改为鼠标跳格，此处保留供底层兼容与用户自定义改键。
    "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
}

# 旧版兼容映射
ACTION_KEYS = {
    Button.SOUTH: VK["F"],
    Button.EAST: VK["ESC"],
    Button.NORTH: VK["SPACE"],
    Button.WEST: VK["E"],
    Button.BACK: VK["M"],
    Button.START: VK["ESC"],
}

MOVE_THRESHOLD = 0.24
LOOK_SPEED = 1500.0
TAP_HOLD_SECONDS = 0.048
# 切换式 click 队列上限与连点最小释放间隔：120Hz 下两对 click 只隔 1 帧
# （约 8.3ms），60fps 游戏按渲染帧采样会把 up→down 看成一帧内的同一次按下，
# 连点次数丢失。留约 1.5 帧间隔让每次点击都跨越一个渲染帧。
CLICK_QUEUE_LIMIT = 8
CLICK_GAP_SECONDS = 0.025
# 键盘 tap 队列上限与最小释放间隔：撤销/重做快速连按时，每次必须是独立的
# down→up；旧实现用 max() 顺延脉冲截止时间，会把两次点按合并成一次长按。
KEY_PULSE_QUEUE_LIMIT = 8
KEY_PULSE_GAP_SECONDS = CLICK_GAP_SECONDS
# 滚轮按住时的重复间隔：聊天列表 / 种地工具栏连续滚动，又不至于 120Hz 每帧一格。
WHEEL_REPEAT_SECONDS = 0.09
# 方向键虚拟键码集合：_key 发送时带 KEYEVENTF_EXTENDEDKEY 的通用防护，
# 避免系统把方向键当成小键盘 8/4/6/2（网格导航已不再走键盘方向键）。
ARROW_VKS = frozenset({VK["UP"], VK["DOWN"], VK["LEFT"], VK["RIGHT"]})


def resolve_output_vks(output: str) -> tuple[int, ...]:
    """把动作 output 解析为要同时按下的虚拟键码序列。

    - 普通单键（"Z" / "LCTRL"）返回 1 个 VK；
    - 组合键（"LCTRL+Z" / "LCTRL+SHIFT+Z"）返回全部 VK，修饰键在前，
      供 tap 脉冲与 held 同步一并按住/释放，游戏侧识别为 Ctrl+Z 等快捷键；
    - 特殊输出（mouse_left / WHEEL_UP / CONTEXT_BUTTON 等）返回空元组，由调用方另作处理。
    """
    if not output or "+" not in output:
        return (VK[output],) if output in VK else ()
    parts = [p for p in output.split("+") if p]
    if not parts or any(p not in VK for p in parts):
        return ()
    return tuple(VK[p] for p in parts)

# P2：SendInput 的 MOUSEINPUT.dx/dy 只能是整数像素，低速微调右摇杆时每帧位移
# 可能不足 1px。旧逻辑用 int() 向零截断 + 余数累积，「攒满 1px 才发一次」会
# 形成固定间隔的一格一格阶梯感。用确定性低差异相位（黄金比例共轭）把不足
# 1px 的尾数在时间上打散；误差全部留在 carry 里，长期平均速率严格守恒。
_DITHER_STEP = 0.6180339887498949


def _quantize_axis(total: float, delta: float, phase: float) -> int:
    """把浮点累积位移量化成整像素，尾数做确定性时间抖动（P2）。

    * 整数部分照常发送；
    * 不足 1px 的尾数按逐帧推进的低差异相位提前凑成 1px，把规则阶梯
      打散成高频抖动；误差留在调用方的 carry 中，平均速率守恒；
    * 仅当本轴有新连续输入且方向一致时允许提前凑整 —— 否则玩家松手后
      残留尾数会自己把视角再推 1px，或产生反向脉冲。
    """
    if total == 0.0:
        return 0
    sign = 1 if total > 0 else -1
    magnitude = abs(total)
    whole = int(magnitude)
    frac = magnitude - whole
    if frac and delta != 0.0 and (total > 0) == (delta > 0) and frac >= phase:
        whole += 1
    return sign * whole


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


class CURSORINFO(ctypes.Structure):
    """GetCursorInfo 用的结构体；flags 第 0 位 CURSOR_SHOWING 表示系统光标可见。"""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", ctypes.c_void_p),
        ("ptScreenPos", wintypes.POINT),
    ]


def _user32():
    if sys.platform != "win32":
        return None
    dll = ctypes.WinDLL("user32", use_last_error=True)
    dll.GetForegroundWindow.restype = wintypes.HWND
    dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    dll.GetWindowThreadProcessId.restype = wintypes.DWORD
    return dll


USER32 = _user32()

_DPI_AWARENESS_READY = False


def enable_dpi_awareness() -> bool:
    """让本进程以物理像素读取光标 / 窗口 / 虚拟桌面坐标。

    跨电脑通用的关键：装有 125%/150% 缩放的机器，DPI-unaware 进程拿到的
    GetCursorPos / GetClientRect / GetSystemMetrics 全是「逻辑像素」，而参考
    截图与 SendInput 绝对定位用的是物理像素，两者混用会让格距差 1.25~1.5 倍。
    声明 per-monitor DPI aware 后所有 Win32 坐标统一为物理像素，与基准一致。
    进程已由 manifest 声明过时会返回失败，忽略即可（同样已是物理像素）。
    """
    global _DPI_AWARENESS_READY
    if _DPI_AWARENESS_READY or sys.platform != "win32":
        return _DPI_AWARENESS_READY
    # Win10 1703+：PER_MONITOR_AWARE_V2 = -4
    try:
        if ctypes.WinDLL("user32", use_last_error=True).SetProcessDpiAwarenessContext(-4):
            _DPI_AWARENESS_READY = True
            return True
    except (AttributeError, OSError):
        pass
    try:
        if ctypes.WinDLL("shcore", use_last_error=True).SetProcessDpiAwareness(2) == 0:
            _DPI_AWARENESS_READY = True
            return True
    except (AttributeError, OSError):
        pass
    try:
        if ctypes.WinDLL("user32", use_last_error=True).SetProcessDPIAware():
            _DPI_AWARENESS_READY = True
    except (AttributeError, OSError):
        pass
    return _DPI_AWARENESS_READY


enable_dpi_awareness()


def virtual_desktop() -> tuple[int, int, int, int]:
    """虚拟桌面 (left, top, width, height)，物理像素；多显示器也适用。"""
    if USER32 is None:
        return (0, 0, 1920, 1080)
    try:
        x = int(USER32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        y = int(USER32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        w = int(USER32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        h = int(USER32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if w > 0 and h > 0:
            return (x, y, w, h)
    except (AttributeError, OSError, ValueError):
        pass
    return (0, 0, 1920, 1080)


def cursor_pos() -> tuple[int, int]:
    """当前系统光标的物理像素坐标。"""
    if USER32 is None:
        return (960, 540)
    try:
        pt = wintypes.POINT()
        if USER32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except (AttributeError, OSError):
        pass
    x, y, w, h = virtual_desktop()
    return (x + w // 2, y + h // 2)


def is_admin() -> bool:
    """检查当前 PetitPad 进程是否具备管理员权限。"""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())
    except OSError:
        return False


def _window_title(hwnd: int) -> str:
    if USER32 is None or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    length = USER32.GetWindowTextW(wintypes.HWND(hwnd), buf, len(buf))
    return buf.value[:length].strip() if length > 0 else ""


def _window_process_exe(hwnd: int) -> str:
    if USER32 is None or not hwnd or sys.platform != "win32":
        return ""
    pid = wintypes.DWORD(0)
    USER32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    if not pid.value:
        return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not proc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value[: size.value]).lower()
        return ""
    finally:
        kernel32.CloseHandle(proc)


def is_window_elevated(hwnd: int) -> bool:
    if USER32 is None or not hwnd or sys.platform != "win32":
        return False
    pid = wintypes.DWORD(0)
    USER32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    if not pid.value:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not proc:
        return not is_admin()
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(proc, TOKEN_QUERY, ctypes.byref(token)):
            return not is_admin()
        try:
            elev = TOKEN_ELEVATION()
            ret_len = wintypes.DWORD(0)
            ok = advapi32.GetTokenInformation(
                token, TOKEN_ELEVATION_CLASS, ctypes.byref(elev),
                ctypes.sizeof(elev), ctypes.byref(ret_len),
            )
            return bool(ok and elev.TokenIsElevated)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(proc)


def _window_class(hwnd: int) -> str:
    if USER32 is None or not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        if USER32.GetClassNameW(wintypes.HWND(hwnd), buf, len(buf)):
            return buf.value.strip().lower()
    except (AttributeError, OSError):
        pass
    return ""


def _window_alive(hwnd: int) -> bool:
    if USER32 is None or not hwnd:
        return False
    try:
        return bool(USER32.IsWindow(wintypes.HWND(hwnd)))
    except (AttributeError, OSError):
        # 精简 user32 / 测试替身没有 IsWindow 时，退化为「句柄非零即有效」。
        return True


def _remember_game_window(hwnd: int) -> None:
    global _game_hwnd_cache
    if hwnd:
        _game_hwnd_cache = int(hwnd)


def _exe_matches_game(exe: str) -> bool:
    """进程名是否为目标游戏本体（不读窗口类，不猜宿主进程）。"""
    exe = (exe or "").lower()
    return bool(exe) and (
        exe in GAME_EXE_NAMES or "petitplanet" in exe or "xingbugudi" in exe
    )


def _title_matches_game(title: str) -> bool:
    """窗口标题是否含目标游戏标识。"""
    title = (title or "").lower()
    return bool(title) and any(tok in title for tok in GAME_TITLE_TOKENS)


def _matches_game(hwnd: int) -> bool:
    """综合进程名与窗口标题判定目标窗口，窗口类不作身份依据。

    只有能区分具体游戏的强证据（exe 命中或标题命中）才认定为《星布谷地》；
    身份无法确认时安全失败，绝不向未知窗口注入键鼠。进程名读不到（反作弊）
    时仍可用标题命中来兼容；两者都读不到则不予认定。
    """
    if not hwnd:
        return False
    exe = _window_process_exe(hwnd)
    if _exe_matches_game(exe):
        return True
    # 能读到明确的非游戏进程名时直接否决：PetitPad 工作台自己的窗口标题也含
    # 「星布谷地」（浏览器应用窗口），只看标题会把工作台误判成游戏前台。
    if exe:
        return False
    title = _window_title(hwnd)
    return _title_matches_game(title)


def _cached_window_valid(hwnd: int) -> bool:
    """复核缓存的游戏窗口是否仍可信任。

    缓存窗口此前已经过强判据确认。反作弊间歇拒绝时 exe/标题读不到 → 继续信任，
    避免映射抖动；但只要读到明确「非游戏」的进程名且标题也不命中，就判定句柄
    已被复用 / 游戏已退出，令缓存失效，防止误投递。
    """
    if not hwnd or not _window_alive(hwnd):
        return False
    exe = _window_process_exe(hwnd)
    title = _window_title(hwnd)
    if _exe_matches_game(exe) or _title_matches_game(title):
        return True
    # 读到明确「非游戏」的进程名或标题 → 句柄已被复用 / 游戏已退出，缓存失效。
    # 只有 exe 与标题都读不到（反作弊同时拒绝两类查询）时才沿用缓存，避免抖动。
    if (exe and not _exe_matches_game(exe)) or (title and not _title_matches_game(title)):
        return False
    return True


def find_game_window() -> int:
    if USER32 is None:
        return 0
    fg = int(USER32.GetForegroundWindow() or 0)
    if _matches_game(fg):
        _remember_game_window(fg)
        return fg

    # 缓存的窗口可能仍在后台（例如控制面板被点到前台），仍应报告「游戏已运行」。
    # 但句柄可能被系统复用给别的进程，命中前必须复核身份。
    cached = int(_game_hwnd_cache or 0)
    if cached and _cached_window_valid(cached):
        return cached

    for title in ("星布谷地", "PetitPlanet", "Petit Planet"):
        hwnd = int(USER32.FindWindowW(None, title) or 0)
        if hwnd and _matches_game(hwnd):
            _remember_game_window(hwnd)
            return hwnd

    found = [0]
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if USER32.IsWindowVisible(hwnd) and _matches_game(int(hwnd)):
            found[0] = int(hwnd)
            return False
        return True

    USER32.EnumWindows(WNDENUMPROC(_cb), 0)
    if found[0]:
        _remember_game_window(found[0])
    return found[0]


def is_game_foreground() -> bool:
    if USER32 is None:
        return False
    fg = int(USER32.GetForegroundWindow() or 0)
    if not fg:
        return False
    # 反作弊会间歇性拒绝进程名查询；只要前台仍是已确认过的那个窗口就继续注入。
    # 复核身份，避免窗口句柄被复用后继续向非游戏窗口投递输入。
    cached = int(_game_hwnd_cache or 0)
    if cached and fg == cached and _cached_window_valid(fg):
        return True
    if _matches_game(fg):
        _remember_game_window(fg)
        return True
    return False


def game_audio_pid(hwnd: int) -> int:
    if not hwnd or USER32 is None:
        return 0
    pid = wintypes.DWORD()
    USER32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    if _window_process_exe(hwnd) not in GAME_EXE_NAMES:
        return 0
    confirmed = wintypes.DWORD()
    USER32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(confirmed))
    return pid.value if confirmed.value == pid.value else 0


def game_status() -> dict:
    hwnd = find_game_window()
    admin = is_admin()
    fg = int(USER32.GetForegroundWindow() or 0) if USER32 is not None else 0
    fg_exe = _window_process_exe(fg)
    fg_title = _window_title(fg)
    fg_class = _window_class(fg)
    diag = {
        "fg_exe": fg_exe,
        "fg_title": fg_title,
        "fg_class": fg_class,
        "fg_matched": bool(fg and _matches_game(fg)),
    }
    if not hwnd:
        return {
            "game_running": False,
            "game_pid": 0,
            "game_hwnd": 0,
            "foreground": False,
            "game_title": "",
            "is_admin": admin,
            "game_elevated": False,
            "uipi_blocked": False,
            **diag,
        }
    fg = is_game_foreground()
    elevated = is_window_elevated(hwnd)
    return {
        "game_running": True,
        "game_pid": game_audio_pid(hwnd),
        "game_hwnd": int(hwnd),
        "foreground": fg,
        "game_title": _window_title(hwnd) or "PetitPlanet.exe",
        "is_admin": admin,
        "game_elevated": elevated,
        "uipi_blocked": bool(elevated and not admin),
        **diag,
    }


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def game_window_metrics(hwnd: int | None = None) -> dict:
    """Query non-injective Win32 geometry, DPI, minimize, and monitor bounds for the game window."""
    if USER32 is None:
        return {
            "running": False,
            "hwnd": 0,
            "pid": 0,
            "title": "",
            "foreground": False,
            "minimized": False,
            "visible": False,
            "left": 0,
            "top": 0,
            "right": 0,
            "bottom": 0,
            "width": 0,
            "height": 0,
            "dpi": 96,
            "scale": 1.0,
            "monitor": [0, 0, 1920, 1080],
        }
    target = int(hwnd) if hwnd else find_game_window()
    if not target or not _window_alive(target):
        return {
            "running": False,
            "hwnd": 0,
            "pid": 0,
            "title": "",
            "foreground": False,
            "minimized": False,
            "visible": False,
            "left": 0,
            "top": 0,
            "right": 0,
            "bottom": 0,
            "width": 0,
            "height": 0,
            "dpi": 96,
            "scale": 1.0,
            "monitor": list(virtual_desktop()),
        }

    h = wintypes.HWND(target)
    minimized = False
    visible = True
    try:
        minimized = bool(USER32.IsIconic(h))
    except (AttributeError, OSError):
        pass
    try:
        visible = bool(USER32.IsWindowVisible(h))
    except (AttributeError, OSError):
        pass

    rect = wintypes.RECT()
    origin = wintypes.POINT()
    left = top = right = bottom = width = height = 0
    if not minimized and USER32.GetClientRect(h, ctypes.byref(rect)):
        if USER32.ClientToScreen(h, ctypes.byref(origin)):
            width = max(0, int(rect.right - rect.left))
            height = max(0, int(rect.bottom - rect.top))
            left = int(origin.x)
            top = int(origin.y)
            right = left + width
            bottom = top + height

    dpi = 96
    try:
        if hasattr(USER32, "GetDpiForWindow"):
            USER32.GetDpiForWindow.argtypes = [wintypes.HWND]
            USER32.GetDpiForWindow.restype = wintypes.UINT
            got_dpi = int(USER32.GetDpiForWindow(h) or 0)
            if got_dpi >= 72:
                dpi = got_dpi
    except (AttributeError, OSError, ValueError):
        dpi = 96

    monitor = list(virtual_desktop())
    try:
        if hasattr(USER32, "MonitorFromWindow") and hasattr(USER32, "GetMonitorInfoW"):
            USER32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            USER32.MonitorFromWindow.restype = wintypes.HANDLE
            USER32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
            USER32.GetMonitorInfoW.restype = wintypes.BOOL
            hmon = USER32.MonitorFromWindow(h, 2)  # MONITOR_DEFAULTTONEAREST
            if hmon:
                minfo = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
                if USER32.GetMonitorInfoW(hmon, ctypes.byref(minfo)):
                    rm = minfo.rcMonitor
                    monitor = [int(rm.left), int(rm.top), int(rm.right - rm.left), int(rm.bottom - rm.top)]
    except (AttributeError, OSError, ValueError):
        pass

    return {
        "running": True,
        "hwnd": target,
        "pid": game_audio_pid(target),
        "title": _window_title(target) or "PetitPlanet.exe",
        "foreground": is_game_foreground(),
        "minimized": minimized,
        "visible": visible,
        "left": left,
        "top": top,
        "right": right,
        "bottom": bottom,
        "width": width,
        "height": height,
        "dpi": dpi,
        "scale": round(dpi / 96.0, 3),
        "monitor": monitor,
    }


def foreground_game_client() -> tuple[int, int, int, int] | None:
    """Return the physical screen bounds of the foreground game's client area."""
    if USER32 is None:
        return None
    hwnd = USER32.GetForegroundWindow()
    rect, origin = wintypes.RECT(), wintypes.POINT()
    if not hwnd or _window_process_exe(hwnd) not in GAME_EXE_NAMES:
        return None
    if not USER32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None
    if not USER32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(origin)):
        return None
    if USER32.GetForegroundWindow() != hwnd or rect.right <= 0 or rect.bottom <= 0:
        return None
    x, y, width, height = virtual_desktop()
    bounds = (origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom)
    return bounds if x <= bounds[0] < bounds[2] <= x+width and y <= bounds[1] < bounds[3] <= y+height else None


class InputSink:
    """维护按下状态与非阻塞点按脉冲队列，失焦或退出时保证全部释放。"""

    def __init__(self) -> None:
        self._keys: set[int] = set()
        self._left = False
        self._right = False
        self._middle = False
        self._key_pulse_until: dict[int, float] = {}
        # 待发键盘脉冲：每组 (vk 元组, 到期时刻)。当前脉冲到期并真正松手后才
        # 发下一组，保证快速连按的撤销 / 重做每次都是独立快捷键。
        self._key_pulse_queue: list[tuple[tuple[int, ...], float]] = []
        self._key_pulse_released_at = 0.0
        self._left_pulse_until = 0.0
        self._right_pulse_until = 0.0
        # 切换式点击（冲刺开/关）的待发队列：每次 tap 累加一个完整 click，
        # 由 _sync_mouse_clicks 逐帧发出独立的 down→up，防止连点被合并成长按。
        self._left_clicks_pending = 0
        self._right_clicks_pending = 0
        # 上一次 click 松开时刻：连点之间强制最小释放间隔，见 _sync_mouse_clicks。
        self._left_click_released_at = 0.0
        self._right_click_released_at = 0.0
        # 聊天 Enter 安全状态机：若触发前 LALT 正按下（或刚松开不足安全间隔），
        # 先松开 LALT 并等待 ENTER_ALT_PRE_DELAY_SECONDS 后再入队发送 ENTER，
        # 且在 ENTER 排队/按下/松开后宽限期内一律禁止重新按住 LALT。
        self._enter_alt_suppress_until = 0.0
        self._lalt_released_at = -1.0
        self._pending_enter_job: dict | None = None
        self._carry_x = 0.0
        self._carry_y = 0.0
        self._dither_phase = 0.0  # P2 量化抖动的确定性低差异相位
        self._last_delta_x = 0.0  # 上一帧连续输入方向，用于识别真正的换向
        self._last_delta_y = 0.0
        # 场景按钮点击的待核验目标：真正按下左键前再核对前台窗口与光标位置。
        self._context_click_target: tuple[tuple[int, int, int, int], int, int] | None = None
        # 3D 锁光标场景按钮状态机：None 或 {"phase": "alt_wait"|"click_hold", "until": float, "bounds": ..., "x": int, "y": int}
        self._context_alt_job: dict | None = None
        self._wheel_next_at = 0.0  # 滚轮 hold 重复节流的下一次可发送时刻
        # 滚轮发送计数：界面可实时看到事件是否真的送达系统，区分「没触发」与「游戏不响应」。
        self.wheel_up_sent = 0
        self.wheel_down_sent = 0
        self.last_wheel_at = 0.0
        self.active = False
        self.last_send_ok = True
        self.last_error = 0
        self.on_synthetic_output = None

    def foreground_client_size(self) -> tuple[int, int]:
        """前台窗口客户区 (宽, 高)，物理像素（本进程已 DPI aware）。

        用于把基准 1917×1198 的格距分别等比换算到当前窗口 / 分辨率。
        只查询 Win32 窗口句柄，不读取游戏进程内存、不注入、不截图。
        """
        if USER32 is None:
            return (0, 0)
        try:
            hwnd = int(USER32.GetForegroundWindow() or 0)
            if not hwnd:
                return (0, 0)
            rect = wintypes.RECT()
            if not USER32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
                return (0, 0)
            return (max(0, int(rect.right - rect.left)), max(0, int(rect.bottom - rect.top)))
        except Exception:
            return (0, 0)

    def foreground_client_width(self) -> int:
        """兼容旧调用：只返回客户区宽度。"""
        return self.foreground_client_size()[0]

    def cursor_visible(self) -> bool:
        """系统鼠标光标是否可见：游戏菜单里通常显示光标，自由行走时隐藏。

        这是系统级 Win32 查询（GetCursorInfo），不读游戏进程、不做屏幕截图识别。
        带内核反作弊或自绘光标的游戏可能不准，故只作为辅助信号并可在工作台关闭。
        """
        if USER32 is None:
            return False
        try:
            info = CURSORINFO()
            info.cbSize = ctypes.sizeof(CURSORINFO)
            if not USER32.GetCursorInfo(ctypes.byref(info)):
                return False
            return bool(info.flags & 0x00000001)  # CURSOR_SHOWING
        except Exception:
            return False

    def _send(self, item: INPUT) -> bool:
        if USER32 is None:
            return False
        ctypes.set_last_error(0)
        sent = USER32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT))
        if sent != 1:
            self.last_send_ok = False
            self.last_error = ctypes.get_last_error()
            return False
        self.last_send_ok = True
        self.last_error = 0
        cb = self.on_synthetic_output
        if cb is not None:
            try:
                cb()
            except Exception:
                pass
        return True

    def _key(self, vk: int, down: bool) -> bool:
        """发送一次按键/松键事件，返回 SendInput 是否成功（H3）。

        调用方据此决定是否提交内部状态：失败时不得把「按下/释放」记为已完成，
        否则下一帧不会重试（按下丢失）或内部已清空但游戏仍认为键按着（松手卡键）。
        """
        scan = int(USER32.MapVirtualKeyW(vk, 0)) if USER32 else 0
        flags = KEYEVENTF_SCANCODE | (0 if down else KEYEVENTF_KEYUP)
        # 方向键带扩展键标志，且 wVk 必须给虚拟键码（不能为 0），
        # 否则 Unity InputSystem 读不到 / 当成小键盘数字。
        if vk in ARROW_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        item = INPUT(type=INPUT_KEYBOARD)
        item.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=PETITPAD_EXTRA_INFO)
        return self._send(item)

    def _mouse_button(self, which: str, down: bool) -> bool:
        """发送鼠标按键事件，返回 SendInput 是否成功（H3）。"""
        if which == "left":
            flags = MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP
        elif which == "right":
            flags = MOUSEEVENTF_RIGHTDOWN if down else MOUSEEVENTF_RIGHTUP
        else:
            flags = MOUSEEVENTF_MIDDLEDOWN if down else MOUSEEVENTF_MIDDLEUP
        item = INPUT(type=INPUT_MOUSE)
        item.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=PETITPAD_EXTRA_INFO)
        return self._send(item)

    def _queue_mouse_click(self, which: str) -> None:
        """登记一次完整独立的鼠标 click（专供切换式动作：冲刺开/关）。

        普通 tap 用 max(pulse_until, ts+HOLD) 延长按下时间，适用于「点一下产生
        一次效果」的动作。但切换式动作（右键冲刺：点一下开、再点一下关）依赖
        click 的**次数**：旧实现用 max() 合并脉冲，若两次点按间隔小于 48ms，就
        被并成一次长按，游戏只看到「开」、丢掉「关」，卡在持续冲刺且方向锁定。

        修复：把每次 tap 累加为待发送 click 数（_right_clicks_pending）。同步
        阶段用状态机逐个发出完整 down→up：正在按时到点就 up 并递减队列，队列
        非空则下一帧再 down。这样 N 次点按 = N 对完整 click，次数与真实一致。
        队列带上限（CLICK_QUEUE_LIMIT），防止异常高频触发造成无界堆积。
        """
        if which == "right":
            self._right_clicks_pending = min(self._right_clicks_pending + 1, CLICK_QUEUE_LIMIT)
        else:
            self._left_clicks_pending = min(self._left_clicks_pending + 1, CLICK_QUEUE_LIMIT)

    def _context_click_still_valid(self) -> bool:
        """发送前复核场景按钮目标；无论结果如何都消费一次性目标记录。"""
        target = self._context_click_target
        self._context_click_target = None
        if target is None:
            return True
        bounds, x, y = target
        if foreground_game_client() != bounds:
            return False
        try:
            cx, cy = cursor_pos()
        except (OSError, ValueError, TypeError):
            return False
        # 运行期允许 2px 的取整 / DPI 误差；明显位移则宁可取消也不点错。
        return abs(cx - x) <= 2 and abs(cy - y) <= 2

    def _sync_mouse_clicks(self, which: str, ts: float, held_down: bool) -> None:
        """消费切换式 click 队列：保证每次点击都有独立的 down 与 up。

        held_down 表示该鼠标键同时被某个 hold 动作按住（如鼠标左键的「使用工具」），
        此时不发送 click 脉冲并**丢弃积压**：hold 的持续按住优先，积压的切换点击
        在按住状态下发出只会与 hold 打架（等效一次无效点击），保留反而会在松手
        后突然补发。
        """
        attr = "_right" if which == "right" else "_left"
        qattr = "_right_clicks_pending" if which == "right" else "_left_clicks_pending"
        until_attr = "_right_pulse_until" if which == "right" else "_left_pulse_until"
        released_attr = "_right_click_released_at" if which == "right" else "_left_click_released_at"
        is_down = getattr(self, attr)

        if held_down:
            # hold 动作（如「使用工具」按住左键）优先：持续按住，丢弃积压 click。
            self._context_click_target = None
            setattr(self, qattr, 0)
            setattr(self, until_attr, 0.0)
            if not is_down and self._mouse_button(which, True):
                setattr(self, attr, True)
            return

        pending = getattr(self, qattr)
        if is_down:
            # 正在按下：脉冲到期就松开，完成这一 click。
            if ts >= getattr(self, until_attr):
                if self._mouse_button(which, False):
                    setattr(self, attr, False)
                    setattr(self, released_attr, ts)
        elif pending > 0:
            # 空闲且有待发 click：距上一次松开至少间隔 CLICK_GAP_SECONDS 才再按下。
            # 60fps 游戏按渲染帧采样，上一对的 up 与这一对的 down 若挤在同一帧内
            # 会被合并成「没有松开」，连点次数就丢了。
            if ts - getattr(self, released_attr) >= CLICK_GAP_SECONDS:
                if which == "left" and self._context_click_target is not None \
                        and not self._context_click_still_valid():
                    # 排队期间窗口切换 / 移动或光标被挪走：取消这次场景点击，
                    # 绝不在错误位置盲点。
                    setattr(self, qattr, pending - 1)
                    return
                if self._mouse_button(which, True):
                    setattr(self, attr, True)
                    setattr(self, until_attr, ts + TAP_HOLD_SECONDS)
                    setattr(self, qattr, pending - 1)

    def _move(self, dx: int, dy: int) -> bool:
        """相对位移：仅用于行走态右摇杆转视角 / 触控板手势。

        注意：相对位移会被 Windows「提高指针精确度」与指针速度放大 1~2 倍且
        非线性，视角转动与触控板鼠标因此用确定性抖动量化补偿。
        """
        if not dx and not dy:
            return False
        item = INPUT(type=INPUT_MOUSE)
        item.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=PETITPAD_EXTRA_INFO)
        return self._send(item)

    def _move_absolute(self, x: int, y: int) -> bool:
        """把光标移动到虚拟桌面上的物理坐标（SendInput 归一化到 0..65535）。"""
        vx, vy, vw, vh = virtual_desktop()
        nx = round((x - vx) * 65535 / max(1, vw - 1))
        ny = round((y - vy) * 65535 / max(1, vh - 1))
        nx = max(0, min(65535, nx))
        ny = max(0, min(65535, ny))
        item = INPUT(type=INPUT_MOUSE)
        item.mi = MOUSEINPUT(
            dx=nx, dy=ny, mouseData=0,
            dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            time=0, dwExtraInfo=PETITPAD_EXTRA_INFO,
        )
        return self._send(item)

    def _click_context_button(
        self,
        *,
        ts: float | None = None,
        right_h: float = CONTEXT_BUTTON_RIGHT_H,
        top_h: float = CONTEXT_BUTTON_TOP_H,
    ) -> None:
        """点游戏右上角手机形/离开按钮：星海=回家、拜访星球=离开、普通场景=手机。

        3D 锁光标探索态下（cursor_visible()==False）会先按住 LALT 等待游戏放出光标，
        再移动光标并点击、最后松开 LALT，彻底避免「视角抖一下、鼠标闪一下就消失、点击被取消」。
        2D 菜单界面光标已可见时直接移动点击，无多余 Alt 闪烁。
        """
        bounds = foreground_game_client()
        if bounds is None:
            return
        x, y = resolve_context_button_pos(bounds, right_h=right_h, top_h=top_h)
        # 仅在真实 Win32 环境下检测到光标隐藏（3D 锁视角）且带时间戳时启用 Alt 解锁状态机；
        # 2D 界面光标已显示或无 USER32 的单测直发移动+点击。
        if USER32 is not None and ts is not None and not self.cursor_visible():
            self._context_alt_job = {
                "phase": "alt_wait",
                "until": float(ts) + CONTEXT_ALT_WAIT_SECONDS,
                "bounds": bounds,
                "x": x,
                "y": y,
            }
            return
        if self._move_absolute(x, y):
            self._context_click_target = (bounds, x, y)
            self._queue_mouse_click("left")

    def _advance_context_alt_job(self, ts: float) -> bool:
        """推进 3D 锁光标场景按钮状态机，返回本帧是否需要保持按住 LALT。"""
        job = self._context_alt_job
        if job is None:
            return False
        if foreground_game_client() != job["bounds"]:
            self._context_alt_job = None
            self._context_click_target = None
            return False
        if job["phase"] == "alt_wait":
            if ts >= job["until"]:
                x, y = job["x"], job["y"]
                if self._move_absolute(x, y):
                    self._context_click_target = (job["bounds"], x, y)
                    self._queue_mouse_click("left")
                    job["phase"] = "click_hold"
                    job["until"] = ts + TAP_HOLD_SECONDS + CONTEXT_ALT_RELEASE_GRACE
                else:
                    self._context_alt_job = None
                    return False
            return True
        if job["phase"] == "click_hold":
            if ts >= job["until"] and not self._left and self._left_clicks_pending == 0:
                self._context_alt_job = None
                return False
            return True
        self._context_alt_job = None
        return False

    def _wheel(self, direction: int) -> bool:
        """发送一格鼠标滚轮（direction>0 向上，<0 向下）。

        mouseData 用 WHEEL_DELTA 的正负补码表示滚动方向与格数；不触碰键盘、
        不做全局光标隐藏，只是一次标准 SendInput 滚轮事件。
        """
        delta = WHEEL_DELTA if direction > 0 else -WHEEL_DELTA
        item = INPUT(type=INPUT_MOUSE)
        item.mi = MOUSEINPUT(
            dx=0, dy=0,
            mouseData=delta & 0xFFFFFFFF,
            dwFlags=MOUSEEVENTF_WHEEL,
            time=0, dwExtraInfo=PETITPAD_EXTRA_INFO,
        )
        ok = self._send(item)
        if ok:
            if direction > 0:
                self.wheel_up_sent += 1
            else:
                self.wheel_down_sent += 1
            self.last_wheel_at = time.monotonic()
        return ok

    def wheel_test(self, direction: int = 1, count: int = 3) -> bool:
        """界面「滚轮测试」：绕过前台判断连发数格，用于确认注入链路本身是否可用。

        只用于诊断；不影响正常节流状态。返回是否每一格都发送成功。
        """
        ok = True
        steps = max(1, min(10, int(count)))
        for i in range(steps):
            if not self._wheel(direction):
                ok = False
            if i + 1 < steps:
                time.sleep(0.04)
        return ok

    def wheel_stats(self) -> dict:
        return {
            "wheel_up_sent": self.wheel_up_sent,
            "wheel_down_sent": self.wheel_down_sent,
            "last_wheel_at": self.last_wheel_at,
        }

    def has_pending_release(self) -> bool:
        """是否仍有未确认送达的松键 / 松鼠标事件。"""
        return bool(self._keys or self._left or self._right or self._middle)

    def has_pending_jobs(self) -> bool:
        """是否有待执行的延迟/排队任务（两阶段聊天 Enter、场景点击、脉冲或连点队列）。"""
        return bool(
            self._pending_enter_job is not None
            or self._context_alt_job is not None
            or self._context_click_target is not None
            or self._key_pulse_until
            or self._key_pulse_queue
            or self._left_clicks_pending > 0
            or self._right_clicks_pending > 0
        )

    def release_all_bounded(self, attempts: int = 3) -> bool:
        """退出时的有界松键尝试；返回是否全部释放成功。"""
        for _ in range(max(1, attempts)):
            self.release_all()
            if not self.has_pending_release():
                return True
        return False

    def _queue_key_pulse(self, vks: tuple[int, ...], until: float) -> None:
        if not vks:
            return
        if len(self._key_pulse_queue) >= KEY_PULSE_QUEUE_LIMIT:
            self._key_pulse_queue.pop(0)
        self._key_pulse_queue.append((vks, until))

    def _enter_is_pending_or_active(self) -> bool:
        """当前是否有待发送或正在按住的 ENTER 脉冲（含两阶段前置等待）。"""
        enter_vk = VK["ENTER"]
        if self._pending_enter_job is not None:
            return True
        if enter_vk in self._key_pulse_until:
            return True
        return any(enter_vk in vks for vks, _until in self._key_pulse_queue)

    def _schedule_enter_pulse(self, vks: tuple[int, ...], ts: float, *, alt_requested: bool) -> None:
        """安排包含 ENTER 的按键脉冲，确保与 LALT 释放之间有足够帧间隔，杜绝 Alt+Enter 变视窗。"""
        # 聊天优先于 3D 场景按钮的临时 Alt 解锁任务，立刻取消后者避免争抢 LALT。
        self._context_alt_job = None
        self._context_click_target = None
        alt_down_now = VK["LALT"] in self._keys
        alt_recent = (
            self._lalt_released_at >= 0.0
            and 0.0 <= (ts - self._lalt_released_at) < ENTER_ALT_PRE_DELAY_SECONDS
        )
        if alt_down_now or alt_requested or alt_recent:
            ready_at = (
                ts + ENTER_ALT_PRE_DELAY_SECONDS
                if (alt_down_now or alt_requested)
                else self._lalt_released_at + ENTER_ALT_PRE_DELAY_SECONDS
            )
            self._pending_enter_job = {"vks": vks, "ready_at": ready_at}
            self._enter_alt_suppress_until = max(
                self._enter_alt_suppress_until,
                ready_at + TAP_HOLD_SECONDS + ENTER_ALT_POST_GRACE_SECONDS,
            )
            return
        self._enter_alt_suppress_until = max(
            self._enter_alt_suppress_until,
            ts + TAP_HOLD_SECONDS + ENTER_ALT_POST_GRACE_SECONDS,
        )
        self._queue_key_pulse(vks, ts + TAP_HOLD_SECONDS)

    def _advance_pending_enter(self, ts: float) -> None:
        """推进两阶段聊天 Enter：必须等 LALT 确认抬起且满安全间隔后才真正入队按下 ENTER。"""
        job = self._pending_enter_job
        if job is None:
            return
        if VK["LALT"] in self._keys:
            # LALT 尚未成功抬起（例如上帧 SendInput 失败），继续顺延等待，绝不带 Alt 发 Enter。
            job["ready_at"] = ts + ENTER_ALT_PRE_DELAY_SECONDS
            return
        if ts < job["ready_at"]:
            return
        vks = job["vks"]
        self._pending_enter_job = None
        self._queue_key_pulse(vks, ts + TAP_HOLD_SECONDS)
        self._enter_alt_suppress_until = max(
            self._enter_alt_suppress_until,
            ts + TAP_HOLD_SECONDS + ENTER_ALT_POST_GRACE_SECONDS,
        )

    def release_alt(self, *, now: float | None = None, suppress_seconds: float = 0.0) -> bool:
        """立即释放 LALT（并取消 3D 场景按钮的临时 Alt 持有），供物理键盘打字/退出鼠标模式调用。"""
        ts = time.monotonic() if now is None else float(now)
        self._context_alt_job = None
        self._context_click_target = None
        if suppress_seconds > 0.0:
            self._enter_alt_suppress_until = max(self._enter_alt_suppress_until, ts + float(suppress_seconds))
        if VK["LALT"] not in self._keys:
            return True
        if self._key(VK["LALT"], False):
            self._keys.discard(VK["LALT"])
            self._lalt_released_at = ts
            return True
        return False

    def _advance_key_pulses(self, ts: float) -> None:
        """把到期的当前脉冲释放，再按最小间隔启动下一组独立脉冲。"""
        if self._key_pulse_until and ts >= max(self._key_pulse_until.values()):
            had_enter = VK["ENTER"] in self._key_pulse_until
            self._key_pulse_until.clear()
            self._key_pulse_released_at = ts
            if had_enter:
                self._enter_alt_suppress_until = max(
                    self._enter_alt_suppress_until,
                    ts + ENTER_ALT_POST_GRACE_SECONDS,
                )
        if self._key_pulse_until or not self._key_pulse_queue:
            return
        if ts - self._key_pulse_released_at < KEY_PULSE_GAP_SECONDS:
            return
        vks, _queued_until = self._key_pulse_queue.pop(0)
        # 延迟发出时重新开始完整按下时长，不能沿用排队时算好的截止时间，
        # 否则队列稍一积压新脉冲会在启动的同一帧立刻过期。
        self._key_pulse_until = {vk: ts + TAP_HOLD_SECONDS for vk in vks}
        if VK["ENTER"] in vks:
            self._enter_alt_suppress_until = max(
                self._enter_alt_suppress_until,
                ts + TAP_HOLD_SECONDS + ENTER_ALT_POST_GRACE_SECONDS,
            )

    def _sync_keys(self, wanted: set[int], *, ts: float | None = None) -> None:
        """把内部按键状态同步到系统，只有发送成功的事件才提交状态（H3）。

        - 按下失败：不加入 self._keys，下一帧会重新尝试按下（避免首次失败后永久丢失）。
        - 释放失败：保留在 self._keys，下一帧继续尝试释放（避免卡键）。
        - 释放优先于按下：同一帧里先松开不再需要的键，降低卡键风险。
        迭代用快照，避免在集合上边遍历边改。
        """
        for vk in list(self._keys - wanted):
            if self._key(vk, False):
                self._keys.discard(vk)
                if vk == VK["LALT"]:
                    self._lalt_released_at = time.monotonic() if ts is None else float(ts)
        for vk in list(wanted - self._keys):
            if self._key(vk, True):
                self._keys.add(vk)

    def apply_actions(
        self,
        *,
        move_x: float,
        move_y: float,
        look_x: float,
        look_y: float,
        held_actions: frozenset[str],
        tapped_actions: frozenset[str],
        touch_mouse_dx: float = 0.0,
        touch_mouse_dy: float = 0.0,
        touch_left_tap: bool = False,
        touch_right_tap: bool = False,
        hold_alt_override: bool = False,
        context_button_right_h: float = CONTEXT_BUTTON_RIGHT_H,
        context_button_top_h: float = CONTEXT_BUTTON_TOP_H,
        dt: float = 0.0,
        allow_any_window: bool = False,
        now: float | None = None,
    ) -> bool:
        """把解析后的游戏动作与触控板鼠标事件同步到前景窗口。"""
        if not allow_any_window and not is_game_foreground():
            # 失焦时：
            # 1) 取消所有待发送任务（如两阶段延迟 Enter、场景按钮 Alt 等待、脉冲/点击队列），
            #    避免几秒后切回游戏时突然补发旧回车或旧点击；
            # 2) 若仍有未确认送达的松键/松鼠标（has_pending_release），继续每帧重试直至释放干净。
            if self.has_pending_release() or self.has_pending_jobs() or self.active:
                self.release_all()
            return False
        self.active = True
        ts = time.monotonic() if now is None else now

        # 1) 登记本帧新触发的一次性点按脉冲（非阻塞）
        for act_id in tapped_actions:
            spec = ACTIONS_BY_ID.get(act_id)
            if spec is None:
                continue
            if spec.output == "CONTEXT_BUTTON":
                self._click_context_button(
                    ts=ts,
                    right_h=context_button_right_h,
                    top_h=context_button_top_h,
                )
                continue
            if spec.output in ("WHEEL_UP", "WHEEL_DOWN"):
                # 点按也按节流发送一格，避免同一组合键的多个别名在同帧重复滚动。
                if ts >= self._wheel_next_at:
                    if self._wheel(1 if spec.output == "WHEEL_UP" else -1) is not False:
                        self._wheel_next_at = ts + WHEEL_REPEAT_SECONDS
                continue
            if spec.output == "mouse_left":
                self._queue_mouse_click("left")
            elif spec.output == "mouse_right":
                # 冲刺是切换式（点一下开、再点一下关）：每次按下 LB 都必须产生
                # 一个完整独立的右键 click（down→up），绝不能用 max() 把两次
                # 点击合并成一次长按——否则「取消冲刺」那次点击会丢失，游戏
                # 卡在持续冲刺、方向被锁定。
                self._queue_mouse_click("right")
            else:
                # 单键或组合键（Ctrl+Z / Ctrl+Shift+Z）：组合里所有 VK 同时
                # 进入脉冲窗口，_sync_keys 一并按住再一并释放。进队列而不是
                # 直接顺延旧脉冲，保证两次快速连按是两次完整快捷键。
                vks = resolve_output_vks(spec.output)
                if vks:
                    if VK["ENTER"] in vks:
                        self._schedule_enter_pulse(
                            vks,
                            ts,
                            alt_requested=bool(hold_alt_override or self._context_alt_job is not None),
                        )
                    else:
                        self._queue_key_pulse(vks, ts + TAP_HOLD_SECONDS)

        if touch_left_tap:
            self._queue_mouse_click("left")
        if touch_right_tap:
            self._queue_mouse_click("right")

        # 2) 汇总本帧需要按住的所有键盘键
        wanted: set[int] = set()
        if move_y > MOVE_THRESHOLD:
            wanted.add(VK["W"])
        if move_y < -MOVE_THRESHOLD:
            wanted.add(VK["S"])
        if move_x < -MOVE_THRESHOLD:
            wanted.add(VK["A"])
        if move_x > MOVE_THRESHOLD:
            wanted.add(VK["D"])

        held_left = False
        held_right = False
        for act_id in held_actions:
            spec = ACTIONS_BY_ID.get(act_id)
            if spec is None:
                continue
            if spec.output in ("WHEEL_UP", "WHEEL_DOWN"):
                # 按住 R1+十字键持续滚动；节流到每 90ms 一格，SendInput 失败不推进时间戳，下一帧重试。
                if ts >= self._wheel_next_at:
                    if self._wheel(1 if spec.output == "WHEEL_UP" else -1) is not False:
                        self._wheel_next_at = ts + WHEEL_REPEAT_SECONDS
                continue
            if spec.output == "mouse_left":
                held_left = True
            elif spec.output == "mouse_right":
                held_right = True
            else:
                wanted.update(resolve_output_vks(spec.output))

        # 3D 锁光标场景按钮状态机：期间保持 LALT 按住，等点击释放后再自动松开。
        context_alt_hold = self._advance_context_alt_job(ts)
        # 推进两阶段聊天 Enter：只有在 LALT 已确认松开且跨过安全帧间隔后才会入队 ENTER。
        self._advance_pending_enter(ts)
        # 仅触控板鼠标模式（DualSense）与 R3 鼠标模式自动按住 Alt 显现游戏内光标。
        if hold_alt_override or context_alt_hold:
            wanted.add(VK["LALT"])
        if ts < self._enter_alt_suppress_until or self._enter_is_pending_or_active():
            # 聊天 Enter 的前置等待、排队、按下→松开及后置宽限窗口内 Alt 必须全程保持抬起，
            # 否则系统会把它当成 Alt+Enter（游戏全屏/窗口切换），聊天输入框收不到回车。
            wanted.discard(VK["LALT"])

        # 先推进点按脉冲队列：到期的一组松手后，下一组才独立按下。
        self._advance_key_pulses(ts)

        # 合并尚未到期的点按脉冲键，顺手清理已过期项
        for vk, until in list(self._key_pulse_until.items()):
            if ts < until:
                wanted.add(vk)
            else:
                if vk == VK["ENTER"]:
                    self._enter_alt_suppress_until = max(
                        self._enter_alt_suppress_until,
                        ts + ENTER_ALT_POST_GRACE_SECONDS,
                    )
                del self._key_pulse_until[vk]

        # 最终强不变量：同一帧绝不允许 LALT 与 ENTER 同时进入按下态。
        if VK["ENTER"] in wanted:
            wanted.discard(VK["LALT"])

        self._sync_keys(wanted, ts=ts)

        # 3) 鼠标左右键同步：hold 持续按住 + 切换式 click 队列统一由状态机处理。
        # 每次 tap 生成一对独立的 down→up，连点次数与真实点按一致（冲刺开关不丢帧）。
        self._sync_mouse_clicks("left", ts, held_left)
        self._sync_mouse_clicks("right", ts, held_right)

        # 4) 右摇杆 / 触控板鼠标：右摇杆转视角（相对位移，LOOK_SPEED × look_sensitivity），
        # 触控板鼠标事件在鼠标模式下叠加到同一相对位移上。
        look_dx = look_x * LOOK_SPEED * dt if dt > 0 else 0.0
        look_dy = -look_y * LOOK_SPEED * dt if dt > 0 else 0.0
        delta_x = look_dx + touch_mouse_dx
        delta_y = look_dy + touch_mouse_dy

        # 仅在输入方向真正翻转时丢弃不足 1px 的残余（累加前判定），消除
        # 「推了半天才转」的换向迟滞。不能看 carry 的符号：抖动会让 carry
        # 短暂变成与输入相反的「欠债」，那是必须保留的量化误差，清掉就会
        # 破坏平均速率守恒。静止帧不清尾 —— _quantize_axis 对 delta==0
        # 不抖动，残余本来就不会被发出。
        if abs(self._carry_x) < 1.0 and self._last_delta_x * delta_x < 0.0:
            self._carry_x = 0.0
        if abs(self._carry_y) < 1.0 and self._last_delta_y * delta_y < 0.0:
            self._carry_y = 0.0
        self._last_delta_x = delta_x
        self._last_delta_y = delta_y
        self._carry_x += delta_x
        self._carry_y += delta_y

        # x / y 用相差半周期的相位，避免两轴同时凑整形成对角 1px 跳。
        self._dither_phase = (self._dither_phase + _DITHER_STEP) % 1.0
        dx = _quantize_axis(self._carry_x, delta_x, self._dither_phase)
        dy = _quantize_axis(self._carry_y, delta_y, (self._dither_phase + 0.5) % 1.0)
        if dx or dy:
            self._carry_x -= dx
            self._carry_y -= dy
            self._move(dx, dy)
        return True

    def apply(self, command: Command, dt: float = 0.0, *, allow_any_window: bool = False) -> bool:
        """旧版接口兼容包装。"""
        held: set[str] = set()
        tapped: set[str] = set()
        if Button.R2 in command.pressed:
            held.add("use_tool")
        if Button.R1 in command.just_pressed:
            tapped.add("sprint")
        if Button.L2 in command.pressed:
            held.add("tool_wheel")
        if Button.SOUTH in command.pressed:
            held.add("interact")
        if Button.NORTH in command.pressed:
            held.add("vault")
        if Button.EAST in command.just_pressed:
            tapped.add("close_ui")
        if Button.WEST in command.just_pressed:
            tapped.add("bag")
        return self.apply_actions(
            move_x=command.move_x,
            move_y=command.move_y,
            look_x=command.look_x,
            look_y=command.look_y,
            held_actions=frozenset(held),
            tapped_actions=frozenset(tapped),
            dt=dt,
            allow_any_window=allow_any_window,
        )

    def release_all(self) -> None:
        """释放所有当前按下的键鼠；发送失败的保留状态，供后续帧重试（H3）。

        脉冲计时一律清空（避免过期脉冲继续注入），但实际按键/鼠标只有确认
        松键事件发送成功才从状态中移除，防止「内部已清空但系统仍按着」卡键。
        """
        now_ts = time.monotonic()
        for vk in list(self._keys):
            if self._key(vk, False):
                self._keys.discard(vk)
                if vk == VK["LALT"]:
                    self._lalt_released_at = now_ts
        self._key_pulse_until.clear()
        self._key_pulse_queue.clear()
        self._key_pulse_released_at = 0.0
        self._pending_enter_job = None
        self._left_pulse_until = 0.0
        self._right_pulse_until = 0.0
        self._left_clicks_pending = 0
        self._right_clicks_pending = 0
        self._left_click_released_at = 0.0
        self._right_click_released_at = 0.0
        if self._left and self._mouse_button("left", False):
            self._left = False
        if self._right and self._mouse_button("right", False):
            self._right = False
        if self._middle and self._mouse_button("middle", False):
            self._middle = False
        self._carry_x = 0.0
        self._carry_y = 0.0
        self._dither_phase = 0.0
        self._last_delta_x = 0.0
        self._last_delta_y = 0.0
        self._enter_alt_suppress_until = 0.0
        self._context_click_target = None
        self._context_alt_job = None
        self._wheel_next_at = 0.0  # 暂停 / 失焦后解除节流，恢复时第一帧即可滚动
        self.active = False

    def pulse(self, vk: int, seconds: float = 0.06) -> None:
        self._key(vk, True)
        time.sleep(seconds)
        self._key(vk, False)
