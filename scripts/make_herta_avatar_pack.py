#!/usr/bin/env python3
"""ヘルタの 1 枚絵（prototype/webui-mock/assets/char-herta.png）から
Live2D 風アバターパック（rig.json schema 2 + パーツ PNG）を生成する。

- キャンバスは元絵の x=72..680, y=0..752 を切り出した 608x752
- body_base は元絵そのまま（目と口の部分だけ肌色で塗り潰す）
- 目は楕円で切り出した eye_R_sclera / eye_L_sclera、瞬き用の閉じ目を描き起こす
- 口は線画を切り出した mouth_closed と、描き起こした mouth_cavity

再生成: uv run python scripts/make_herta_avatar_pack.py [出力ディレクトリ]
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "prototype/webui-mock/assets/char-herta.png"
DEFAULT_OUT = ROOT / "tests/fixtures/herta-avatar-pack"

CROP = (72, 0, 680, 752)  # 752x752 の元絵から切り出す箱
CANVAS_W, CANVAS_H = 608, 752

# キャンバス座標の目ポリゴン（切り出し兼消去マスク）。元絵の座標から x-72 している
EYE_R_POLY = [
    (253, 275),
    (261, 265),
    (271, 258),
    (284, 251),
    (296, 247),
    (305, 248),
    (308, 255),
    (309, 265),
    (306, 274),
    (298, 280),
    (287, 283),
    (276, 281),
    (265, 278),
]  # 画面左の目（髪を含めない）
EYE_L_POLY = [
    (341, 231),
    (348, 223),
    (360, 216),
    (374, 212),
    (384, 211),
    (392, 214),
    (393, 222),
    (391, 232),
    (387, 240),
    (380, 245),
    (370, 248),
    (358, 248),
    (348, 244),
    (343, 238),
]  # 画面右の目（髪を含めない）
MOUTH_BOX = (318, 260, 360, 294)

HEAD_PIVOT = (332, 250)
NECK_PIVOT = (332, 345)
MOUTH_CENTER = (341, 277)

SKIN = (242, 232, 230)
LASH = (28, 10, 30, 255)
CAVITY = (104, 32, 50, 255)
CAVITY_LINE = (52, 14, 28, 255)
TONGUE = (198, 104, 120, 255)


def _poly_mask(size: tuple[int, int], poly: list[tuple[int, int]]) -> np.ndarray:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).polygon(poly, fill=255)
    return np.array(m) > 0


def _as_rgba(img: Image.Image) -> np.ndarray:
    return np.array(img.convert("RGBA"), dtype=np.uint8)


def _is_skin(arr: np.ndarray) -> np.ndarray:
    r, g, b = arr[..., 0].astype(int), arr[..., 1].astype(int), arr[..., 2].astype(int)
    return (arr[..., 3] > 200) & (r > 200) & (g > 180) & (b > 170) & (b - r < 24)


def _median_skin(arr: np.ndarray, region: np.ndarray, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    px = arr[region & _is_skin(arr)]
    if len(px) == 0:
        return fallback
    med = np.median(px[:, :3].astype(float), axis=0)
    return (int(med[0]), int(med[1]), int(med[2]))


def _stroke(
    draw: ImageDraw.ImageDraw, pts: list[tuple[float, float]], widths: list[float], color: tuple[int, int, int, int]
) -> None:
    for (x, y), w in zip(pts, widths, strict=True):
        r = w / 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _bezier(p0, p1, p2, n):
    out = []
    for i in range(n + 1):
        t = i / n
        x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0]
        y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]
        out.append((x, y))
    return out


def _draw_closed_eye(
    size: tuple[int, int], box: tuple[int, int, int, int], center: tuple[float, float], half: float, tilt_deg: float
) -> Image.Image:
    x0, y0, x1, y1 = box
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = center[0] - x0, center[1] - y0
    t = math.radians(tilt_deg)
    ux, uy = math.cos(t), math.sin(t)
    px_, py_ = -uy, ux  # 下向き法線（y 下向き座標なので +）
    if py_ < 0:
        px_, py_ = -px_, -py_
    p0 = (cx - half * ux, cy - half * uy)
    p2 = (cx + half * ux, cy + half * uy)
    bow = half * 0.22
    p1 = (cx + px_ * bow * 2, cy + py_ * bow * 2)
    pts = _bezier(p0, p1, p2, 60)
    widths = []
    for i in range(len(pts)):
        k = math.sin(math.pi * i / (len(pts) - 1))
        widths.append(2.2 + 1.8 * k)
    _stroke(draw, pts, widths, LASH)
    # 目尻側の小さな跳ね
    tip = pts[0]
    tick = [(tip[0] - ux * i * 1.6 + px_ * i * 0.5, tip[1] - uy * i * 1.6 + py_ * i * 0.5 + i * 0.6) for i in range(4)]
    _stroke(draw, tick, [2.0, 1.6, 1.2, 0.8], LASH)
    return img


def _build(src_path: Path, out_dir: Path) -> None:
    source = Image.open(src_path).convert("RGBA").crop(CROP)
    arr = _as_rgba(source)
    h, w = arr.shape[:2]
    assert (w, h) == (CANVAS_W, CANVAS_H), f"unexpected canvas size {w}x{h}"

    base = arr.copy()

    # --- 目 ----
    eye_parts = []
    for part_id, poly, tilt, iris in (
        ("eye_R", EYE_R_POLY, -24.6, (291, 265)),
        ("eye_L", EYE_L_POLY, -24.6, (368, 233)),
    ):
        mask = _poly_mask((w, h), poly)
        # 1px 広げて切り出す。境界の元絵ピクセルを目パーツ側に持たせ、
        # 下地の肌塗りとの間に 1px の継ぎ目が出ないようにする。
        mask = np.array(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))) > 0
        skin = _median_skin(arr, mask, SKIN)
        # 平坦な肌色で塗ると閉じ目のとき下地の陰影と段差が出るので、
        # 周囲の肌をぼかした色で埋める（まつ毛・髪は混ぜない）。
        ring = np.array(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(13))) > 0
        fill_src = arr.copy()
        fill_src[ring & ~_is_skin(arr)] = (*skin, 255)
        fill_src[mask] = (*skin, 255)
        soft = np.array(Image.fromarray(fill_src, "RGBA").filter(ImageFilter.GaussianBlur(5)))
        base[mask] = soft[mask]

        ys, xs = np.nonzero(mask)
        x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
        box = (x0, y0, x1, y1)
        crop = arr[y0:y1, x0:x1].copy()
        crop[~mask[y0:y1, x0:x1]] = 0
        open_img = Image.fromarray(crop, "RGBA")

        half = (x1 - x0) * 0.40
        closed_img = _draw_closed_eye((x1 - x0, y1 - y0), box, iris, half, tilt)
        eye_parts.append((part_id, box, open_img, closed_img, (iris[0], iris[1])))

    # --- 口 ----
    mx0, my0, mx1, my1 = MOUTH_BOX
    mbox = arr[my0:my1, mx0:mx1].astype(int)
    redness = mbox[..., 0] - mbox[..., 1]
    mouth_mask = (redness > 14) & (mbox[..., 0] > 120) & (mbox[..., 3] > 200)
    # 肌を求めてから、口の線を薄く広げた範囲を塗る
    skin_m = _median_skin(arr, np.ones((h, w), dtype=bool), SKIN)
    dil = np.array(Image.fromarray((mouth_mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))) > 0
    base_view = base[my0:my1, mx0:mx1]
    base_view[dil] = (*skin_m, 255)

    alpha = np.clip((redness - 6) / 60.0, 0.0, 1.0)
    alpha[~mouth_mask] = 0
    skin_vec = np.array(skin_m, dtype=float)
    obs = mbox[..., :3].astype(float)
    a_safe = np.clip(alpha, 0.2, 1.0)[..., None]
    unblend = skin_vec + (obs - skin_vec) / a_safe
    mouth_rgba = np.zeros((my1 - my0, mx1 - mx0, 4), dtype=np.uint8)
    mouth_rgba[..., :3] = np.clip(unblend, 0, 255).astype(np.uint8)
    mouth_rgba[..., 3] = (alpha * 255).astype(np.uint8)
    ys, xs = np.nonzero(mouth_rgba[..., 3] > 0)
    if len(xs):
        bx0, bx1, by0, by1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    else:
        raise RuntimeError("mouth not found")
    mouth_closed_img = Image.fromarray(mouth_rgba[by0:by1, bx0:bx1], "RGBA")
    mouth_closed_bounds = (mx0 + int(bx0), my0 + int(by0), mx0 + int(bx1), my0 + int(by1))

    # 口を開けたときの cavity（描き起こし）
    cav_box = (MOUTH_CENTER[0] - 19, MOUTH_CENTER[1] - 16, MOUTH_CENTER[0] + 19, MOUTH_CENTER[1] + 15)
    cw, ch = cav_box[2] - cav_box[0], cav_box[3] - cav_box[1]
    cav = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cav)
    cd.ellipse((5, 7, cw - 5, ch - 3), fill=CAVITY, outline=CAVITY_LINE, width=2)
    cd.ellipse((cw * 0.34, ch * 0.58, cw * 0.66, ch * 0.82), fill=TONGUE)
    cav = cav.filter(ImageFilter.GaussianBlur(0.4))

    # --- パーツ書き出し ----
    parts_dir = out_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    parts = []

    def add_part(
        part_id: str,
        group: str,
        z: int,
        img: Image.Image,
        box: tuple[int, int, int, int],
        pivot,
        cols: int,
        rows: int,
        visible: bool = True,
        opacity: float = 1.0,
    ):
        rel = f"parts/{part_id}.png"
        img.save(out_dir / rel)
        parts.append(
            {
                "id": part_id,
                "name": part_id,
                "group": group,
                "zIndex": z,
                "pivot": [pivot[0], pivot[1]],
                "meshCols": cols,
                "meshRows": rows,
                "src": rel,
                "bounds": {"x": box[0], "y": box[1], "w": box[2] - box[0], "h": box[3] - box[1]},
                "visible": visible,
                "opacity": opacity,
            }
        )

    base_img = Image.fromarray(base, "RGBA")
    add_part("body_base", "body", 0, base_img, (0, 0, w, h), NECK_PIVOT, 8, 12)

    for part_id, box, open_img, _closed, center in eye_parts:
        add_part(f"{part_id}_sclera", "face", 20 if part_id == "eye_R" else 21, open_img, box, center, 4, 2)
    for part_id, box, _open, closed_img, center in eye_parts:
        add_part(f"{part_id}_closed", "face", 30 if part_id == "eye_R" else 31, closed_img, box, center, 4, 2)

    add_part("mouth_cavity", "face", 38, cav, cav_box, MOUTH_CENTER, 4, 2)
    add_part("mouth_closed", "face", 40, mouth_closed_img, mouth_closed_bounds, MOUTH_CENTER, 4, 2)

    eye_r_center = [eye_parts[0][4][0], eye_parts[0][4][1]]
    eye_l_center = [eye_parts[1][4][0], eye_parts[1][4][1]]
    theta = round(math.degrees(math.atan2(eye_l_center[1] - eye_r_center[1], eye_l_center[0] - eye_r_center[0])), 1)
    rig = {
        "schema": 2,
        "modelName": "nous-herta-1shot",
        "version": "1.0.0",
        "canvasWidth": w,
        "canvasHeight": h,
        "headPivot": list(HEAD_PIVOT),
        "neckPivot": list(NECK_PIVOT),
        "eyeLCenter": eye_l_center,
        "eyeRCenter": eye_r_center,
        "mouthCenter": list(MOUTH_CENTER),
        # mouth_cavity は画像座標で軸に沿って描いた楕円なので openMouth は 0。
        # 顔の傾き（theta）はエンジンが mouthCenter まわりに回してくれる。
        # mouth_closed は元絵の線画を切り出したもので、すでに theta 傾いている。
        "expressionAxes": {"openMouth": 0, "closedMouth": theta},
        "bust": False,
        "parts": parts,
    }
    (out_dir / "rig.json").write_text(json.dumps(rig, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_dir} ({len(parts)} parts)")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    _build(SRC, out)


if __name__ == "__main__":
    main()
