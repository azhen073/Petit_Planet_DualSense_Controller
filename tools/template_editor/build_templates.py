"""Developer tool: crop keyboard prompt templates from captured Petit Planet screenshots and update manifest.json.

Usage:
    python tools/template_editor/build_templates.py add \
        --image captured_frames/exploration_001.png \
        --key F --bbox 1120,640,34,34 \
        --id prompt_f_interact --scene EXPLORATION
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gamepad.hud_recognition import user_templates_root


def _load_manifest(path: Path) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("templates"), list):
                return data
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return {"version": 1, "templates": []}


def add_template(
    *,
    image_path: Path,
    key_token: str,
    bbox: tuple[int, int, int, int],
    template_id: str,
    out_dir: Path,
    min_confidence: float = 0.85,
    scene_hint: str = "",
    scales: tuple[float, ...] = (0.85, 1.0, 1.15),
) -> Path:
    img = Image.open(image_path).convert("RGB")
    x, y, w, h = bbox
    if w < 8 or h < 8 or x < 0 or y < 0 or x + w > img.width or y + h > img.height:
        raise ValueError(f"裁剪框越界或过小: bbox={bbox}, image={img.size}")

    crop = img.crop((x, y, x + w, y + h))
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_id = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in template_id)
    rel_img = f"{safe_id}.png"
    crop_path = out_dir / rel_img
    crop.save(crop_path)

    manifest_path = out_dir / "manifest.json"
    manifest = _load_manifest(manifest_path)
    entries = [e for e in manifest["templates"] if e.get("id") != safe_id]
    entries.append(
        {
            "id": safe_id,
            "key": key_token.strip().upper(),
            "image": rel_img,
            "base_resolution": [img.width, img.height],
            "scales": [round(float(s), 3) for s in scales],
            "min_confidence": round(max(0.5, min(0.99, float(min_confidence))), 2),
            "scene_hint": scene_hint.strip().upper(),
        }
    )
    manifest["templates"] = entries
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return crop_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build & inspect PetitPad HUD keyboard UI templates")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add", help="Crop a keyboard prompt icon from a screenshot and register in manifest.json")
    p_add.add_argument("--image", type=Path, required=True, help="Captured PNG screenshot path")
    p_add.add_argument("--key", type=str, required=True, help="Keyboard/mouse token, e.g. F, TAB, E, SPACE, 1, MOUSE_LEFT")
    p_add.add_argument("--bbox", type=str, required=True, help="x,y,width,height in pixels")
    p_add.add_argument("--id", type=str, required=True, help="Unique template id")
    p_add.add_argument("--out-dir", type=Path, default=user_templates_root(), help="Target template directory")
    p_add.add_argument("--min-confidence", type=float, default=0.85, help="Minimum ZNCC threshold")
    p_add.add_argument("--scene", type=str, default="", help="Optional scene hint (e.g. BUILDING, FISHING)")

    p_list = sub.add_parser("list", help="List templates in a manifest directory")
    p_list.add_argument("--dir", type=Path, default=user_templates_root(), help="Template directory")

    args = parser.parse_args(argv)
    if args.cmd == "add":
        parts = [int(p.strip()) for p in args.bbox.split(",")]
        if len(parts) != 4:
            parser.error("--bbox must be x,y,width,height")
        saved = add_template(
            image_path=args.image,
            key_token=args.key,
            bbox=(parts[0], parts[1], parts[2], parts[3]),
            template_id=args.id,
            out_dir=args.out_dir,
            min_confidence=args.min_confidence,
            scene_hint=args.scene,
        )
        print(f"[template_editor] Saved template {args.id} ({args.key}) -> {saved}")
        return 0

    manifest = _load_manifest(args.dir / "manifest.json")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
