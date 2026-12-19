#!/usr/bin/env python3
"""合成アバターの最小 Live2D パックを生成する。

第三者素材（LangCore の CC BY-NC-ND を含む）は一切使わず、Pillow の図形描画だけで
rig.json と parts/*.png を書き出す。再生成:

    uv run python scripts/make_avatar_fixture_pack.py
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "avatar-pack"
PARTS = OUT / "parts"
CANVAS = 480

# (id, group, zIndex, bounds(x,y,w,h), pivot, meshCols, meshRows, 描画色, 形)
SPECS = [
    ("body_base", "body", 0, (120, 260, 240, 180), (240, 280), 4, 4, (40, 44, 60, 255), "body"),
    ("face_base", "face", 10, (140, 80, 200, 200), (240, 180), 4, 4, (238, 210, 190, 255), "face"),
    ("eye_L_sclera", "face", 11, (170, 168, 48, 36), (194, 186), 2, 2, (250, 250, 250, 255), "eye"),
    ("eye_R_sclera", "face", 11, (262, 168, 48, 36), (286, 186), 2, 2, (250, 250, 250, 255), "eye"),
    ("mouth_closed", "face", 13, (212, 228, 56, 20), (240, 238), 2, 2, (150, 80, 80, 255), "line"),
    ("mouth_cavity", "face", 12, (212, 228, 56, 32), (240, 244), 2, 2, (120, 40, 50, 255), "mouth"),
]


def draw_part(kind: str, w: int, h: int, color: tuple[int, int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if kind == "body":
        d.rectangle((20, 0, w - 20, h - 1), fill=color)
        d.rectangle((0, 20, w - 1, 40), fill=color)
    elif kind == "face":
        d.ellipse((0, 0, w - 1, h - 1), fill=color)
    elif kind == "eye":
        d.ellipse((0, 0, w - 1, h - 1), fill=color)
        d.ellipse((w // 2 - 8, h // 2 - 8, w // 2 + 8, h // 2 + 8), fill=(30, 30, 60, 255))
    elif kind == "mouth":
        d.ellipse((0, 0, w - 1, h - 1), fill=color)
    else:
        d.rectangle((0, h // 2 - 2, w - 1, h // 2 + 2), fill=color)
    return img


def main() -> None:
    PARTS.mkdir(parents=True, exist_ok=True)
    parts = []
    for pid, group, z, (x, y, w, h), pivot, cols, rows, color, kind in SPECS:
        draw_part(kind, w, h, color).save(PARTS / f"{pid}.png")
        parts.append(
            {
                "id": pid,
                "name": pid,
                "group": group,
                "zIndex": z,
                "pivot": list(pivot),
                "meshCols": cols,
                "meshRows": rows,
                "src": f"parts/{pid}.png",
                "bounds": {"x": x, "y": y, "w": w, "h": h},
            }
        )
    rig = {
        "schema": 2,
        "modelName": "synthetic-fixture",
        "version": "1.0.0",
        "canvasWidth": CANVAS,
        "canvasHeight": CANVAS,
        "headPivot": [240, 100],
        "neckPivot": [240, 280],
        "eyeLCenter": [194, 186],
        "eyeRCenter": [286, 186],
        "mouthCenter": [240, 240],
        "parts": parts,
    }
    (OUT / "rig.json").write_text(json.dumps(rig, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT}/rig.json ({len(parts)} parts)")


if __name__ == "__main__":
    main()
