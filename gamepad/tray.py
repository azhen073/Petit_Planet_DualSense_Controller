"""Windows 系统托盘图标：左键打开工作台，右键菜单可「退出 PetitPad」。

设计目标：让「关掉浏览器窗口后台还在」的用户能用一个明确的入口彻底退出
守护进程。纯 ctypes 实现（shell32 / user32），不引入 pystray 等第三方依赖；
非 Windows 或 DLL 不可用时静默降级，不影响主程序。

托盘图标在独立后台线程里跑消息循环（Windows 窗口有线程亲和性），主流程
只需 start() / stop()。所有对外回调都在托盘线程执行，调用方须保证线程安全
（本项目退出走 threading.Event.set()，打开界面走 Popen，均安全）。
"""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable

# ---- Win32 常量 ----
NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_STATE = 0x00000008
NIS_HIDDEN = 0x00000001

WM_USER = 0x0400
TRAY_CALLBACK = WM_USER + 1      # 托盘图标 -> 隐藏窗口
TRAY_QUIT = WM_USER + 2          # 通知托盘线程退出
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_NULL = 0x0000

IDM_OPEN = 1                     # 右键菜单：打开工作台
IDM_EXIT = 2                     # 右键菜单：退出
IDM_HUD = 3                      # 右键菜单：游戏内按键提示 HUD 开关

MF_STRING = 0x0000
MF_CHECKED = 0x0008
MF_SEPARATOR = 0x0800
TPM_LEFTALIGN = 0x0000
TPM_RIGHTBUTTON = 0x0002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0008
IDI_APPLICATION = 32512

HWND_MESSAGE = wintypes.HWND(-3)  # 仅消息窗口，永不显示

# wintypes 没有 LRESULT；指针宽度有符号整数，32/64 位都正确。
LRESULT = ctypes.c_ssize_t


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", wintypes.INT),
        ("cbWndExtra", wintypes.INT),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),  # wintypes 无 HCURSOR，句柄同宽
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


def _load_libraries():
    """加载 user32 / shell32 并配置函数签名；非 Windows 返回 (None, None)。"""
    if sys.platform != "win32":
        return None, None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # GetModuleHandleW 属于 kernel32，挂到 user32 上供各处统一调用。
        user32.GetModuleHandleW = kernel32.GetModuleHandleW

        user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            wintypes.INT, wintypes.INT, wintypes.INT, wintypes.INT,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DefWindowProcW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        ]
        user32.DefWindowProcW.restype = LRESULT
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
        ]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.PostMessageW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        ]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadIconW.restype = wintypes.HICON
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            wintypes.INT, wintypes.INT, wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HICON
        user32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        user32.GetModuleHandleW.restype = wintypes.HINSTANCE
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [
            wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR
        ]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, wintypes.INT, wintypes.INT,
            wintypes.INT, wintypes.HWND, ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL

        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        return user32, shell32
    except Exception:
        return None, None


def _makeintresource(value: int):
    return ctypes.cast(ctypes.c_void_p(value), wintypes.LPCWSTR)


class TrayIcon:
    """Windows 托盘图标。start() 非阻塞；stop() 会移除图标并结束线程。"""

    def __init__(
        self,
        on_open: Callable[[], None] | None = None,
        on_exit: Callable[[], None] | None = None,
        tip: str = "PetitPad · 星布谷地手柄映射\n左键打开工作台 / 右键退出",
        *,
        user32=None,
        shell32=None,
        icon_path: str | Path | None = None,
        on_toggle_hud: Callable[[], None] | None = None,
        hud_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self.on_open = on_open
        self.on_exit = on_exit
        self.on_toggle_hud = on_toggle_hud
        self.hud_enabled = hud_enabled
        self.tip = tip
        self._user32 = user32
        self._shell32 = shell32
        self._icon_path = icon_path
        self._thread: threading.Thread | None = None
        self._hwnd: wintypes.HWND | None = None
        self._hicon: wintypes.HICON | None = None
        self._class_registered = False
        self._started = threading.Event()
        self._lock = threading.Lock()
        # WndProc 必须保持强引用，否则 ctypes 回调对象被 GC 后会崩溃。
        self._wndproc_ref = WNDPROC(self._wnd_proc)
        self._class_name = "PetitPadTrayWnd"

    @property
    def available(self) -> bool:
        """当前平台/依赖是否支持托盘。"""
        u, s = self._dlls()
        return u is not None and s is not None

    def _dlls(self):
        if self._user32 is None or self._shell32 is None:
            self._user32, self._shell32 = _load_libraries()
        return self._user32, self._shell32

    def _load_icon(self, user32):
        """冻结态优先用 exe 内嵌图标，源码态用 assets 文件，最后退回系统图标。"""
        hicon = None
        if getattr(sys, "frozen", False):
            try:
                hmod = user32.GetModuleHandleW(None)
                hicon = user32.LoadIconW(hmod, _makeintresource(1))
            except Exception:
                hicon = None
        if not hicon and self._icon_path:
            try:
                path = str(self._icon_path)
                hicon = user32.LoadImageW(
                    None, path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE
                )
            except Exception:
                hicon = None
        if not hicon:
            try:
                hicon = user32.LoadIconW(None, _makeintresource(IDI_APPLICATION))
            except Exception:
                hicon = None
        return hicon

    def start(self) -> bool:
        """启动托盘线程；不支持或失败返回 False（静默降级）。"""
        user32, shell32 = self._dlls()
        if user32 is None or shell32 is None:
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._started.clear()
            self._thread = threading.Thread(
                target=self._thread_main, name="petitpad-tray", daemon=True
            )
            self._thread.start()
        self._started.wait(timeout=2.0)
        return self._hwnd is not None

    def stop(self) -> None:
        """移除托盘图标并结束线程（幂等）。"""
        thread = self._thread
        hwnd = self._hwnd
        if thread is not None and hwnd is not None:
            try:
                user32, _ = self._dlls()
                user32.PostMessageW(hwnd, TRAY_QUIT, 0, 0)
            except Exception:
                pass
            if thread is not threading.current_thread():
                thread.join(timeout=2.0)
        with self._lock:
            self._thread = None
            self._hwnd = None

    # ---- 托盘线程内部 ----

    def _thread_main(self) -> None:
        user32, shell32 = self._dlls()
        try:
            hinst = user32.GetModuleHandleW(None)
            wnd_class = WNDCLASSW()
            wnd_class.style = 0
            wnd_class.lpfnWndProc = self._wndproc_ref
            wnd_class.hInstance = hinst
            wnd_class.lpszClassName = self._class_name
            if not user32.RegisterClassW(ctypes.byref(wnd_class)):
                # 类已注册（重复启动）时继续，只要能创建窗口。
                pass
            self._class_registered = True

            hwnd = user32.CreateWindowExW(
                0, self._class_name, "", 0, 0, 0, 0, 0,
                HWND_MESSAGE, None, hinst, None,
            )
            if not hwnd:
                self._started.set()
                return
            self._hwnd = hwnd

            hicon = self._load_icon(user32)
            self._hicon = hicon
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = TRAY_CALLBACK
            nid.hIcon = hicon
            nid.szTip = self.tip[:127]
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
            self._started.set()

            msg = wintypes.MSG()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            # 托盘失败绝不能影响手柄映射主流程。
            self._started.set()
        finally:
            self._cleanup()

    def _cleanup(self) -> None:
        """线程退出时移除图标、销毁窗口。"""
        user32, shell32 = self._dlls()
        hwnd = self._hwnd
        if hwnd and shell32 is not None:
            try:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
        if hwnd and user32 is not None:
            try:
                user32.DestroyWindow(hwnd)
            except Exception:
                pass
        self._hwnd = None
        self._hicon = None

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        user32, _ = self._dlls()
        if msg == TRAY_CALLBACK:
            mouse_msg = int(lparam) & 0xFFFF
            if mouse_msg == WM_LBUTTONUP:
                self._safe_callback(self.on_open)
            elif mouse_msg == WM_RBUTTONUP:
                self._show_menu(hwnd)
            return 0
        if msg == WM_COMMAND:
            cmd = int(wparam) & 0xFFFF
            if cmd == IDM_OPEN:
                self._safe_callback(self.on_open)
            elif cmd == IDM_EXIT:
                self._safe_callback(self.on_exit)
            elif cmd == IDM_HUD:
                self._safe_callback(self.on_toggle_hud)
            return 0
        if msg == TRAY_QUIT:
            user32.PostMessageW(hwnd, WM_DESTROY, 0, 0)
            return 0
        if msg == WM_DESTROY:
            self._cleanup()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_menu(self, hwnd) -> None:
        user32, _ = self._dlls()
        try:
            hmenu = user32.CreatePopupMenu()
            user32.AppendMenuW(hmenu, MF_STRING, IDM_OPEN, "打开工作台")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            if self.on_toggle_hud is not None:
                enabled = False
                if self.hud_enabled is not None:
                    try:
                        enabled = bool(self.hud_enabled())
                    except Exception:
                        enabled = False
                flags = MF_STRING | (MF_CHECKED if enabled else 0)
                user32.AppendMenuW(hmenu, flags, IDM_HUD, "游戏内按键提示 HUD")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, IDM_EXIT, "退出 PetitPad")
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            user32.TrackPopupMenu(
                hmenu, TPM_LEFTALIGN | TPM_RIGHTBUTTON,
                pt.x, pt.y, 0, hwnd, None,
            )
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
            user32.DestroyMenu(hmenu)
        except Exception:
            pass

    @staticmethod
    def _safe_callback(callback: Callable[[], None] | None) -> None:
        if callback is None:
            return
        try:
            callback()
        except Exception:
            # 回调异常不能杀死托盘消息循环。
            pass


def default_icon_path() -> Path:
    """源码模式下的图标路径；冻结模式返回 exe 同目录（一般不用）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "assets" / "petitpad.ico"
    return Path(__file__).resolve().parent.parent / "assets" / "petitpad.ico"
