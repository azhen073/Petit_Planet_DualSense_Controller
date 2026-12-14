"""Generate clean, original, CC0-compatible vector SVG glyph assets for PetitPad HUD.

Creates assets/glyphs/{playstation/{dualsense,dualshock},xbox,switch/{pro_controller,joycon},keyboard,mouse,common}/*.svg
with consistent visual geometry designed to sit naturally over Petit Planet without neon clutter.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GLYPHS_ROOT = ROOT / "assets" / "glyphs"


def _write(rel_path: str, svg: str) -> None:
    target = GLYPHS_ROOT / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(svg.strip() + "\n", encoding="utf-8")


def _circle_svg(inner: str, *, bg: str = "#1C2434", stroke: str = "#EBF2FF", accent: str = "") -> str:
    ring = f'<circle cx="32" cy="32" r="24" fill="none" stroke="{accent}" stroke-width="2.6" opacity="0.92"/>' if accent else ""
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <circle cx="32" cy="32" r="28" fill="{bg}" stroke="{stroke}" stroke-width="2.5"/>
  {ring}
  {inner}
</svg>'''


def _pill_svg(label: str, *, bg: str = "#1C2434", stroke: str = "#EBF2FF", fg: str = "#F7FAFF", font_size: int = 21, width: int = 84) -> str:
    cx = width / 2
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 48" width="{width}" height="48">
  <rect x="2.5" y="4" width="{width - 5}" height="40" rx="14" fill="{bg}" stroke="{stroke}" stroke-width="2.5"/>
  <text x="{cx:g}" y="31" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="{font_size}" font-weight="700" fill="{fg}">{label}</text>
</svg>'''


def _trigger_svg(label: str, *, side: str = "left", bg: str = "#1C2434", stroke: str = "#EBF2FF", fg: str = "#F7FAFF") -> str:
    # Subtle shoulder-trigger silhouette leaning left or right
    path = (
        "M12 10 Q12 4 22 4 L52 4 Q62 4 64 14 L68 46 Q68 56 56 56 L14 56 Q6 56 6 46 Z"
        if side == "left"
        else "M12 14 Q14 4 24 4 L54 4 Q64 4 64 10 L70 46 Q70 56 62 56 L20 56 Q8 56 8 46 Z"
    )
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 76 60" width="76" height="60">
  <path d="{path}" fill="{bg}" stroke="{stroke}" stroke-width="2.5"/>
  <text x="38" y="38" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="22" font-weight="700" fill="{fg}">{label}</text>
</svg>'''


def _dpad_svg(direction: str = "all", *, bg: str = "#1C2434", stroke: str = "#EBF2FF", active: str = "#4D9BFF", discrete: bool = False) -> str:
    if discrete:
        # Switch Joy-Con 4 discrete circular directional buttons
        c = {
            "up": active if direction == "up" else "#33415C",
            "down": active if direction == "down" else "#33415C",
            "left": active if direction == "left" else "#33415C",
            "right": active if direction == "right" else "#33415C",
        }
        return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <circle cx="32" cy="14" r="10" fill="{c['up']}" stroke="{stroke}" stroke-width="2"/>
  <circle cx="32" cy="50" r="10" fill="{c['down']}" stroke="{stroke}" stroke-width="2"/>
  <circle cx="14" cy="32" r="10" fill="{c['left']}" stroke="{stroke}" stroke-width="2"/>
  <circle cx="50" cy="32" r="10" fill="{c['right']}" stroke="{stroke}" stroke-width="2"/>
</svg>'''

    hi = ""
    if direction == "up":
        hi = f'<rect x="24" y="8" width="16" height="19" rx="3" fill="{active}"/>'
    elif direction == "down":
        hi = f'<rect x="24" y="37" width="16" height="19" rx="3" fill="{active}"/>'
    elif direction == "left":
        hi = f'<rect x="8" y="24" width="19" height="16" rx="3" fill="{active}"/>'
    elif direction == "right":
        hi = f'<rect x="37" y="24" width="19" height="16" rx="3" fill="{active}"/>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <path d="M23 6 H41 V23 H58 V41 H41 V58 H23 V41 H6 V23 H23 Z" fill="{bg}" stroke="{stroke}" stroke-width="2.5" stroke-linejoin="round"/>
  {hi}
  <circle cx="32" cy="32" r="4.5" fill="{stroke}" opacity="0.35"/>
</svg>'''


def _stick_svg(label: str, *, pressed: bool = False, direction: str = "", bg: str = "#1C2434", stroke: str = "#EBF2FF", accent: str = "#4D9BFF") -> str:
    press_ring = f'<circle cx="32" cy="32" r="27" fill="none" stroke="{accent}" stroke-width="3" stroke-dasharray="6 4"/>' if pressed else ""
    arrows = {
        "up": f'<polygon points="32,3 25,13 39,13" fill="{accent}"/>',
        "down": f'<polygon points="32,61 25,51 39,51" fill="{accent}"/>',
        "left": f'<polygon points="3,32 13,25 13,39" fill="{accent}"/>',
        "right": f'<polygon points="61,32 51,25 51,39" fill="{accent}"/>',
    }.get(direction, "")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  {press_ring}
  <circle cx="32" cy="32" r="22" fill="{bg}" stroke="{stroke}" stroke-width="2.5"/>
  <circle cx="32" cy="32" r="15" fill="none" stroke="{stroke}" stroke-width="1.6" opacity="0.45"/>
  {arrows}
  <text x="32" y="39" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="19" font-weight="700" fill="#F7FAFF">{label}</text>
</svg>'''


def _keycap_svg(label: str, *, width: int = 64, font_size: int = 24) -> str:
    cx = width / 2
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 64" width="{width}" height="64">
  <rect x="3" y="5" width="{width - 6}" height="54" rx="11" fill="#1E2636" stroke="#E8EFFA" stroke-width="2.5"/>
  <rect x="7" y="8" width="{width - 14}" height="44" rx="8" fill="#2A3448"/>
  <text x="{cx:g}" y="38" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="{font_size}" font-weight="700" fill="#F8FAFF">{label}</text>
</svg>'''


def _mouse_svg(part: str) -> str:
    left_fill = "#4D9BFF" if part == "mouse_left" else "#2B364C"
    right_fill = "#4D9BFF" if part == "mouse_right" else "#2B364C"
    wheel_fill = "#4D9BFF" if part in ("mouse_middle", "wheel_up", "wheel_down") else "#EBF2FF"
    arrow = ""
    if part == "wheel_up":
        arrow = '<polygon points="32,3 25,11 39,11" fill="#4D9BFF"/>'
    elif part == "wheel_down":
        arrow = '<polygon points="32,61 25,53 39,53" fill="#4D9BFF"/>'
    elif part == "mouse_move":
        arrow = '<path d="M32 4 L27 10 H37 Z M32 60 L27 54 H37 Z M8 32 L14 27 V37 Z M56 32 L50 27 V37 Z" fill="#4D9BFF"/>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <rect x="16" y="10" width="32" height="44" rx="16" fill="#1C2434" stroke="#EBF2FF" stroke-width="2.5"/>
  <path d="M17 26 V26 A15 15 0 0 1 32 11 V28 H17 Z" fill="{left_fill}"/>
  <path d="M47 26 V26 A15 15 0 0 0 32 11 V28 H47 Z" fill="{right_fill}"/>
  <line x1="17" y1="28" x2="47" y2="28" stroke="#EBF2FF" stroke-width="2"/>
  <line x1="32" y1="11" x2="32" y2="28" stroke="#EBF2FF" stroke-width="2"/>
  <rect x="29" y="15" width="6" height="10" rx="3" fill="{wheel_fill}"/>
  {arrow}
</svg>'''


def generate_all() -> int:
    count = 0

    def emit(rel: str, content: str) -> None:
        nonlocal count
        _write(rel, content)
        count += 1

    # ---- PlayStation: DualSense & DualShock ----
    ps_variants = (
        ("playstation/dualsense", ("#F4F7FC", "#F4F7FC", "#F4F7FC", "#F4F7FC"), "Create"),
        ("playstation/dualshock", ("#6BB6FF", "#FF6D6D", "#F08AD2", "#4BD7A6"), "Share"),
    )
    for folder, (c_cross, c_circle, c_square, c_triangle), view_label in ps_variants:
        emit(
            f"{folder}/FACE_SOUTH.svg",
            _circle_svg(
                f'<path d="M21 21 L43 43 M43 21 L21 43" stroke="{c_cross}" stroke-width="5.2" stroke-linecap="round"/>',
                accent=c_cross if folder.endswith("dualshock") else "",
            ),
        )
        emit(
            f"{folder}/FACE_EAST.svg",
            _circle_svg(
                f'<circle cx="32" cy="32" r="12.5" fill="none" stroke="{c_circle}" stroke-width="5"/>',
                accent=c_circle if folder.endswith("dualshock") else "",
            ),
        )
        emit(
            f"{folder}/FACE_WEST.svg",
            _circle_svg(
                f'<rect x="20.5" y="20.5" width="23" height="23" rx="2.5" fill="none" stroke="{c_square}" stroke-width="5"/>',
                accent=c_square if folder.endswith("dualshock") else "",
            ),
        )
        emit(
            f"{folder}/FACE_NORTH.svg",
            _circle_svg(
                f'<polygon points="32,17 46,42 18,42" fill="none" stroke="{c_triangle}" stroke-width="4.8" stroke-linejoin="round"/>',
                accent=c_triangle if folder.endswith("dualshock") else "",
            ),
        )
        emit(f"{folder}/LEFT_BUMPER.svg", _pill_svg("L1", width=74))
        emit(f"{folder}/RIGHT_BUMPER.svg", _pill_svg("R1", width=74))
        emit(f"{folder}/LEFT_TRIGGER.svg", _trigger_svg("L2", side="left"))
        emit(f"{folder}/RIGHT_TRIGGER.svg", _trigger_svg("R2", side="right"))
        emit(f"{folder}/LEFT_STICK.svg", _stick_svg("L"))
        emit(f"{folder}/RIGHT_STICK.svg", _stick_svg("R"))
        emit(f"{folder}/LEFT_STICK_PRESS.svg", _stick_svg("L3", pressed=True))
        emit(f"{folder}/RIGHT_STICK_PRESS.svg", _stick_svg("R3", pressed=True))
        for d in ("UP", "DOWN", "LEFT", "RIGHT"):
            emit(f"{folder}/LEFT_STICK_{d}.svg", _stick_svg("L", direction=d.lower()))
            emit(f"{folder}/RIGHT_STICK_{d}.svg", _stick_svg("R", direction=d.lower()))
            emit(f"{folder}/DPAD_{d}.svg", _dpad_svg(d.lower()))
        emit(f"{folder}/DPAD.svg", _dpad_svg("all"))
        emit(f"{folder}/MENU.svg", _pill_svg("Options", width=92, font_size=18))
        emit(f"{folder}/VIEW.svg", _pill_svg(view_label, width=88, font_size=18))
        emit(f"{folder}/HOME.svg", _circle_svg('<text x="32" y="39" text-anchor="middle" font-family="Segoe UI, Arial" font-size="21" font-weight="700" fill="#F7FAFF">PS</text>'))
        emit(f"{folder}/TOUCHPAD.svg", _pill_svg("Touchpad", width=108, font_size=16))
        emit(f"{folder}/TOUCHPAD_PRESS.svg", _pill_svg("Pad Press", width=108, font_size=16))
        emit(f"{folder}/CAPTURE.svg", _pill_svg(view_label, width=88, font_size=18))
        if folder.endswith("dualsense"):
            emit(f"{folder}/MICROPHONE_MUTE.svg", _pill_svg("Mute", width=78, font_size=18))

    # ---- Xbox (One / Series / compatible) ----
    xbox_faces = (
        ("FACE_SOUTH", "A", "#4CD964"),
        ("FACE_EAST", "B", "#FF5C5C"),
        ("FACE_WEST", "X", "#4DA3FF"),
        ("FACE_NORTH", "Y", "#F7C948"),
    )
    for key, letter, color in xbox_faces:
        emit(
            f"xbox/{key}.svg",
            _circle_svg(
                f'<text x="32" y="41" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="27" font-weight="800" fill="{color}">{letter}</text>',
                accent=color,
            ),
        )
    emit("xbox/LEFT_BUMPER.svg", _pill_svg("LB", width=76))
    emit("xbox/RIGHT_BUMPER.svg", _pill_svg("RB", width=76))
    emit("xbox/LEFT_TRIGGER.svg", _trigger_svg("LT", side="left"))
    emit("xbox/RIGHT_TRIGGER.svg", _trigger_svg("RT", side="right"))
    emit("xbox/LEFT_STICK.svg", _stick_svg("LS"))
    emit("xbox/RIGHT_STICK.svg", _stick_svg("RS"))
    emit("xbox/LEFT_STICK_PRESS.svg", _stick_svg("L3", pressed=True))
    emit("xbox/RIGHT_STICK_PRESS.svg", _stick_svg("R3", pressed=True))
    for d in ("UP", "DOWN", "LEFT", "RIGHT"):
        emit(f"xbox/LEFT_STICK_{d}.svg", _stick_svg("LS", direction=d.lower()))
        emit(f"xbox/RIGHT_STICK_{d}.svg", _stick_svg("RS", direction=d.lower()))
        emit(f"xbox/DPAD_{d}.svg", _dpad_svg(d.lower()))
    emit("xbox/DPAD.svg", _dpad_svg("all"))
    emit(
        "xbox/MENU.svg",
        _circle_svg('<path d="M21 24 H43 M21 32 H43 M21 40 H43" stroke="#F7FAFF" stroke-width="3.6" stroke-linecap="round"/>'),
    )
    emit(
        "xbox/VIEW.svg",
        _circle_svg('<rect x="20" y="21" width="15" height="14" rx="2" fill="none" stroke="#F7FAFF" stroke-width="2.8"/><rect x="29" y="29" width="15" height="14" rx="2" fill="#1C2434" stroke="#F7FAFF" stroke-width="2.8"/>'),
    )
    emit("xbox/HOME.svg", _circle_svg('<text x="32" y="40" text-anchor="middle" font-family="Segoe UI, Arial" font-size="23" font-weight="800" fill="#4CD964">X</text>', accent="#4CD964"))
    emit("xbox/CAPTURE.svg", _pill_svg("Share", width=84, font_size=18))

    # ---- Nintendo Switch: Pro Controller & Joy-Con (STRICT physical B/A/Y/X layout) ----
    sw_faces = (
        ("FACE_SOUTH", "B"),
        ("FACE_EAST", "A"),
        ("FACE_WEST", "Y"),
        ("FACE_NORTH", "X"),
    )
    for folder, discrete_dpad in (("switch/pro_controller", False), ("switch/joycon", True)):
        for key, letter in sw_faces:
            emit(
                f"{folder}/{key}.svg",
                _circle_svg(
                    f'<text x="32" y="41" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="27" font-weight="800" fill="#F7FAFF">{letter}</text>',
                ),
            )
        emit(f"{folder}/LEFT_BUMPER.svg", _pill_svg("L", width=68))
        emit(f"{folder}/RIGHT_BUMPER.svg", _pill_svg("R", width=68))
        emit(f"{folder}/LEFT_TRIGGER.svg", _trigger_svg("ZL", side="left"))
        emit(f"{folder}/RIGHT_TRIGGER.svg", _trigger_svg("ZR", side="right"))
        emit(f"{folder}/LEFT_STICK.svg", _stick_svg("L"))
        emit(f"{folder}/RIGHT_STICK.svg", _stick_svg("R"))
        emit(f"{folder}/LEFT_STICK_PRESS.svg", _stick_svg("LS", pressed=True))
        emit(f"{folder}/RIGHT_STICK_PRESS.svg", _stick_svg("RS", pressed=True))
        for d in ("UP", "DOWN", "LEFT", "RIGHT"):
            emit(f"{folder}/LEFT_STICK_{d}.svg", _stick_svg("L", direction=d.lower()))
            emit(f"{folder}/RIGHT_STICK_{d}.svg", _stick_svg("R", direction=d.lower()))
            emit(f"{folder}/DPAD_{d}.svg", _dpad_svg(d.lower(), discrete=discrete_dpad))
        emit(f"{folder}/DPAD.svg", _dpad_svg("all", discrete=discrete_dpad))
        emit(f"{folder}/MENU.svg", _circle_svg('<path d="M32 20 V44 M20 32 H44" stroke="#F7FAFF" stroke-width="5" stroke-linecap="round"/>'))
        emit(f"{folder}/VIEW.svg", _circle_svg('<path d="M20 32 H44" stroke="#F7FAFF" stroke-width="5" stroke-linecap="round"/>'))
        emit(f"{folder}/HOME.svg", _circle_svg('<path d="M20 33 L32 21 L44 33 V44 H36 V36 H28 V44 H20 Z" fill="#F7FAFF"/>'))
        emit(f"{folder}/CAPTURE.svg", _circle_svg('<rect x="20" y="20" width="24" height="24" rx="4" fill="none" stroke="#F7FAFF" stroke-width="3.2"/><circle cx="32" cy="32" r="5" fill="#F7FAFF"/>'))
        if folder.endswith("joycon"):
            emit(f"{folder}/SL.svg", _pill_svg("SL", width=68))
            emit(f"{folder}/SR.svg", _pill_svg("SR", width=68))

    # ---- Keyboard ----
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        emit(f"keyboard/{ch}.svg", _keycap_svg(ch, width=64, font_size=26))
    for key, label, w, fs in (
        ("ESC", "Esc", 76, 20),
        ("TAB", "Tab", 78, 20),
        ("SPACE", "Space", 104, 19),
        ("SHIFT", "Shift", 92, 19),
        ("LCTRL", "Ctrl", 80, 20),
        ("ALT", "Alt", 74, 20),
        ("ENTER", "Enter", 96, 19),
        ("F1", "F1", 68, 21),
        ("F2", "F2", 68, 21),
        ("F3", "F3", 68, 21),
        ("F4", "F4", 68, 21),
    ):
        emit(f"keyboard/{key}.svg", _keycap_svg(label, width=w, font_size=fs))

    # ---- Mouse ----
    for part in ("mouse_left", "mouse_right", "mouse_middle", "wheel_up", "wheel_down", "mouse_move"):
        emit(f"mouse/{part}.svg", _mouse_svg(part))

    # ---- Common HUD indicators ----
    emit(
        "common/combo_plus.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32">'
        '<path d="M16 7 V25 M7 16 H25" stroke="#EBF2FF" stroke-width="4" stroke-linecap="round"/></svg>',
    )
    emit(
        "common/hold_ring.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
        '<circle cx="32" cy="32" r="28" fill="none" stroke="#EBF2FF" stroke-width="4" opacity="0.28"/>'
        '<circle cx="32" cy="32" r="28" fill="none" stroke="#4D9BFF" stroke-width="4.5" stroke-dasharray="132 176" stroke-linecap="round" transform="rotate(-90 32 32)"/></svg>',
    )
    emit(
        "common/repeat_tap.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
        '<circle cx="32" cy="32" r="26" fill="none" stroke="#4D9BFF" stroke-width="3" stroke-dasharray="7 5"/>'
        '<circle cx="32" cy="32" r="18" fill="none" stroke="#EBF2FF" stroke-width="2.5"/></svg>',
    )
    return count


if __name__ == "__main__":
    total = generate_all()
    print(f"Generated {total} SVG glyph assets under {GLYPHS_ROOT}")
