"""命令行与打包后桌面端入口：python -m gamepad [--port 8765] [--open] [--admin] [--no-ui]"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from . import __version__
from .daemon import Daemon, Hub
from .engine import ConfigStore, EngineConfig
from .hud import HudController
from .sink import is_admin
from .tray import TrayIcon, default_icon_path
from .ui import build_fingerprint, serve


def _project_root() -> str:
    """项目根目录（含 gamepad 包与 petitpad_entry.py）。"""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve().parent)
    return str(Path(__file__).resolve().parent.parent)


def _relaunch_as_admin() -> None:
    """使用 Windows UAC 以管理员权限重启 PetitPad，解决向高权限游戏窗口发键被 UIPI 拦截的问题。

    关键：UAC 提权会把新进程工作目录重置为 C:\\Windows\\System32，旧写法
    `python -m gamepad` 在那里找不到包，表现为黑窗口一闪而过 / 退出码 9009。
    改为传「入口脚本绝对路径」并显式指定工作目录，petitpad_entry.py 也会把
    自身目录加入 sys.path，双保险，跨机器不再依赖 PATH 与当前目录。
    """
    root = _project_root()
    passthrough = [a for a in sys.argv[1:] if a != "--admin"]
    if getattr(sys, "frozen", False):
        exe = sys.executable
        args = passthrough
    else:
        exe = sys.executable
        entry = str(Path(root) / "petitpad_entry.py")
        args = [entry, *passthrough]
    params = subprocess.list2cmdline(args)
    result = ctypes.WinDLL("shell32").ShellExecuteW(
        None, "runas", exe, params, root, 1
    )
    # ShellExecuteW 成功返回 >32 的句柄值；失败返回 <=32（用户取消 UAC = 5）。
    if result <= 32:
        _log_startup_note(f"UAC 提权重启失败，ShellExecuteW 返回 {result}")


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _log_startup_note(text: str) -> None:
    """windowed 模式下没有控制台，启动异常必须落盘用户才查得到。"""
    try:
        base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "PetitPad"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "error.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except Exception:
        pass


_LAST_PROBE_BUILD = ""


def _probe_petitpad(port: int, timeout: float = 0.6) -> bool:
    """确认端口上确实是一个「活着且能正常回包」的 PetitPad。

    过去只用 connect_ex 判断端口占用，结果任何程序（甚至僵死的旧实例）占住
    8765 都会让新进程直接开个窗口退出、守护进程根本不启动，表现为页面空响应、
    手柄断连、摇杆失灵。这里改为请求轻量探活端点，并顺带记录对端构建指纹。
    """
    global _LAST_PROBE_BUILD
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as resp:
            data = json.loads(resp.read(4096).decode("utf-8"))
        _LAST_PROBE_BUILD = str(data.get("build_id") or "")
        return bool(data.get("ok")) and data.get("service") == "petitpad"
    except Exception:
        _LAST_PROBE_BUILD = ""
        return False


def _open_app_window(url: str) -> None:
    """优先使用系统 Edge/Chrome 应用窗口模式打开（无标签页地址栏，体验接近原生桌面程序）。"""
    if sys.platform != "win32":
        return
    browser_candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for candidate in browser_candidates:
        if candidate.is_file():
            try:
                subprocess.Popen(
                    [str(candidate), f"--app={url}", "--window-size=1280,820"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                break
    if shutil.which("msedge"):
        try:
            subprocess.Popen(["msedge", f"--app={url}", "--window-size=1280,820"])
            return
        except OSError:
            pass
    os.startfile(url)  # noqa: S606


def main() -> None:
    frozen = bool(getattr(sys, "frozen", False))
    parser = argparse.ArgumentParser(prog="gamepad", description="PetitPad 星布谷地原生手柄适配")
    parser.add_argument("--port", type=int, default=8765, help="本地界面端口")
    parser.add_argument("--fps", type=int, default=120, help="采样频率")
    parser.add_argument("--no-ui", action="store_true", help="只运行适配，不启动界面")
    parser.add_argument("--no-browser", action="store_true", help="启动本地界面服务但不自动打开窗口")
    parser.add_argument("--open", action="store_true", help="启动后自动打开界面")
    parser.add_argument("--admin", action="store_true", help="以管理员权限重启（供高权限游戏窗口使用）")
    parser.add_argument("--build-info", type=Path, metavar="FILE", help="写入构建与菜单功能信息后退出")
    args = parser.parse_args()

    if args.build_info:
        status = Hub().snapshot()
        config = ConfigStore().load(EngineConfig())
        info = {
            "version": __version__,
            "build_id": status["build_id"],
            "menu_nav_available": status["menu_nav_available"],
            "menu_navigation": config.menu_navigation and status["menu_nav_available"],
            "hud_available": bool(status.get("hud_available")),
            "hud_enabled": bool(config.hud_enabled) and bool(status.get("hud_available")),
        }
        with args.build_info.open("x", encoding="utf-8") as output:
            json.dump(info, output, ensure_ascii=False, indent=2)
        return

    if args.admin and sys.platform == "win32" and not is_admin():
        _relaunch_as_admin()
        return

    hub = Hub()
    server = None
    url = f"http://127.0.0.1:{args.port}/"
    if not args.no_ui:
        # 单实例保护：只有确认端口上是一个活着、能回包的 PetitPad 才复用并退出，
        # 避免两份守护进程同时读同一手柄。
        if _probe_petitpad(args.port):
            if _LAST_PROBE_BUILD and _LAST_PROBE_BUILD != build_fingerprint():
                _log_startup_note(
                    f"端口 {args.port} 上运行的是旧版本 PetitPad ({_LAST_PROBE_BUILD})，"
                    f"当前程序为 {build_fingerprint()}。请结束旧进程后重新启动，"
                    "否则手柄映射仍由旧版本负责。"
                )
                url += "#old-build"
            _open_app_window(url)
            return
        # 端口被占用但不是 PetitPad（僵死旧实例 / 其它软件）：
        # 绝不退出。继续启动守护进程，由 serve() 自动向后找可用端口。
        try:
            server = serve(hub, args.port)
        except OSError as exc:
            # 极端情况：连续端口全被占用。仍要保证守护进程运行，手柄映射不能停。
            server = None
            note = f"界面端口 {args.port}..{args.port + 8} 均不可用，已以无界面模式运行：{exc}"
            _log_startup_note(note)
            if not frozen:
                print(note)
        if server is not None:
            actual_port = server.server_address[1]
            url = f"http://127.0.0.1:{actual_port}/"
            if actual_port != args.port:
                url += "#port-conflict"
                _log_startup_note(
                    f"端口 {args.port} 被其它程序占用，界面改用 {actual_port}；"
                    "若旧 PetitPad 仍驻留后台，请在任务管理器中结束它。"
                )
            if not frozen:
                print(f"界面: {url}")
            if not args.no_browser and (args.open or frozen):
                _open_app_window(url)

    if not frozen:
        role = "管理员模式（可控制高权限游戏窗口）" if is_admin() else "普通权限（若游戏以管理员运行，请用 --admin 或双击 PetitPad.exe）"
        print(f"权限: {role}")
        print(f"构建: {build_fingerprint()}")
        print("插上手柄即自动识别型号（支持 DualSense / Switch Pro / Xbox 与国产手柄）；F8 暂停 / 恢复，Ctrl+C 退出。")

    # 游戏内手柄按键提示 HUD：只在游戏窗口前台时把原生键盘按键帽覆盖成手柄
    # 提示。依赖缺失（精简构建 / 非 Windows）时 start() 静默返回 False，不影响映射。
    hud = HudController(hub)
    hud.start()

    def _toggle_hud() -> None:
        snap = hub.snapshot()
        current = bool((snap.get("config") or {}).get("hud_enabled", True))
        try:
            hub.update_config({"hud_enabled": not current})
        except Exception:
            pass

    def _hud_enabled() -> bool:
        snap = hub.snapshot()
        return bool((snap.get("config") or {}).get("hud_enabled", True))

    # 系统托盘：左键打开工作台，右键菜单可开关 HUD、「退出 PetitPad」直接结束守护进程。
    # 解决「关掉浏览器窗口后台仍在」的问题。托盘不可用（非 Windows / DLL 异常）
    # 时静默降级，不影响手柄映射。
    tray = TrayIcon(
        on_open=lambda: _open_app_window(url),
        on_exit=hub.request_shutdown,
        icon_path=default_icon_path(),
        on_toggle_hud=_toggle_hud,
        hud_enabled=_hud_enabled,
    )
    tray.start()

    try:
        Daemon(hub, fps=args.fps).run()
    finally:
        hud.stop()
        tray.stop()
        if server is not None:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
