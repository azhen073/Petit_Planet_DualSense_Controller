"""Block-oriented ABI. ctypes releases the GIL for native calls."""
from __future__ import annotations

import ctypes as c
import hashlib
from pathlib import Path
import sys

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
DLL = ROOT / "PetitAudio.dll" if getattr(sys, "frozen", False) else ROOT / "build/haptics/PetitAudio.dll"
F = c.c_float
Block = F * 960
PCM = c.c_short * 960
Stats = c.c_uint * 5
Ptr = c.c_void_p


def checked(hr):
    if hr < 0:
        code = hr & 0xffffffff
        messages = {0x80070490: "找不到 HID 设备实例", 0x8007048F: "未找到同一手柄的音频端点",
                    0x88890008: "端点未支持 48 kHz 四声道格式", 0x88890004: "音频设备已断开",
                    0x80070034: "匹配到多个端点", 0x800705B4: "音频激活超时",
                    0x80070005: "访问被拒绝或无法确认设备归属"}
        raise OSError(f"{messages.get(code, 'WASAPI 调用失败')} (0x{code:08X})")
    return hr


class Audio:
    def __init__(self):
        lib = self.lib = c.CDLL(str(DLL))
        lib.pp_open.restype = Ptr
        for name, args in {
            "close": [], "stop_render": [], "stop_capture": [], "capture": [c.c_uint],
            "endpoint": [c.c_wchar_p, c.c_wchar_p, Stats, c.c_int],
            "read": [PCM, Stats], "write": [Block],
        }.items():
            fn = getattr(lib, "pp_" + name)
            fn.argtypes = [Ptr, *args]
            if name in ("close", "stop_render", "stop_capture"):
                fn.restype = None
        self.ctx = lib.pp_open()
        if not self.ctx:
            raise OSError("音频线程 COM 初始化失败")
        self.stats, self.pcm = Stats(), PCM()

    def endpoint(self, path, start=False):
        buf, fmt = c.create_unicode_buffer(512), Stats()
        hr = self.lib.pp_endpoint(self.ctx, path, buf, fmt, start)
        label = f"{fmt[0]} Hz · {fmt[1]} ch · {fmt[2]} bit {'float' if fmt[4] else 'PCM'} · mask {fmt[3]:#x}"
        try:
            checked(hr)
        except OSError as exc:
            raise OSError(f"{exc} {label if fmt[0] else ''}") from exc
        return {"id": buf.value, "format": label, "key": hashlib.sha256(
            (path + buf.value + label).encode()).hexdigest()}

    def capture(self, pid):
        checked(self.lib.pp_capture(self.ctx, pid))

    def read(self):
        checked(self.lib.pp_read(self.ctx, self.pcm, self.stats))
        return self.pcm

    def write(self, block):
        return checked(self.lib.pp_write(self.ctx, block)) == 0

    def stop_render(self):
        self.lib.pp_stop_render(self.ctx)

    def stop_capture(self):
        self.lib.pp_stop_capture(self.ctx)

    def close(self):
        if self.ctx:
            self.lib.pp_close(self.ctx)
            self.ctx = None
