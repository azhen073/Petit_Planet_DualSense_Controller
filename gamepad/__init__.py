"""PetitPad：只做一件事——把主流手柄原生接进《星布谷地》。"""
from .model import Button, Device, Glyph, Kind, Profile, Reading
from .profiles import PROFILES, classify, profile_for

__all__ = [
    "Button",
    "Device",
    "Glyph",
    "Kind",
    "Profile",
    "Reading",
    "PROFILES",
    "classify",
    "profile_for",
]
__version__ = "1.5.0"
