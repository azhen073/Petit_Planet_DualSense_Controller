"""Verify the capabilities of a freshly built PetitPad EXE without starting it."""
from __future__ import annotations

import argparse
import dis
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("variant", choices=("full", "lite"))
    args = parser.parse_args()
    expected = args.variant == "full"

    archive = CArchiveReader(str(args.exe))
    required_assets = {"ui/index.html", "ui/workbench.css", "ui/workbench-api.js", "ui/workbench.js"}
    required_assets.update({
        "ui/feedback.css", "ui/feedback.js", "PetitAudio.dll",
        "assets/haptics/movement/Footstep.json",
        "assets/haptics/impact/JumpTakeoff.json",
        "assets/haptics/impact/Landing.json",
        "assets/haptics/collection/TreeChop.json",
        "assets/haptics/collection/MiningHit.json",
        "assets/haptics/fishing/FishingBite.json",
        "assets/haptics/fishing/FishingPull.json",
        "assets/haptics/interface/UIConfirm.json",
    })
    repo_root = Path(__file__).resolve().parent.parent
    haptics_dir = repo_root / "assets" / "haptics"
    if haptics_dir.is_dir():
        for item in haptics_dir.glob("*/*.json"):
            required_assets.add(item.relative_to(repo_root).as_posix())
    missing = required_assets - {name.replace("\\", "/") for name in archive.toc}
    if missing:
        parser.error(f"missing workbench assets: {', '.join(sorted(missing))}")
    pyz = archive.open_embedded_archive("PYZ.pyz")
    code = pyz.extract("gamepad.menu_navigation")
    if code is None:
        parser.error("the menu navigation module is missing")
    instructions = list(dis.get_instructions(code))
    availability = [
        previous.argval
        for previous, current in zip(instructions, instructions[1:])
        if current.opname == "STORE_NAME" and current.argval == "AVAILABLE"
        and previous.opname == "LOAD_CONST"
    ]
    if len(availability) != 1 or availability[0] is not expected:
        parser.error(f"unexpected menu navigation flag for the {args.variant} bundle")
    if ("PIL.ImageGrab" in pyz.toc) != expected:
        parser.error(f"unexpected screenshot dependency for the {args.variant} bundle")
    has_numpy = any(name == "numpy" or name.startswith("numpy.") for name in pyz.toc)
    if has_numpy != expected:
        parser.error(f"unexpected numpy dependency for the {args.variant} bundle")

    print(
        f"[PetitPad] Verified {args.variant} bundle: "
        f"menu_nav_available={str(expected).lower()}, hud_available={str(expected).lower()}"
    )


if __name__ == "__main__":
    main()
