#!/usr/bin/env python3
"""ヘルタのパーツ分解画像（prototype/webui-mock/assets/herta_fullset_v2/）から
Live2D 風アバターパック（rig.json schema 2 + パーツ PNG）を生成する。

- 元絵は透過 PNG 一式（895x1108、全パーツ同じキャンバス）
- パーツは alpha の bbox で切り出し、bounds はキャンバス座標で記録する
- 目・口の中心と顔の傾き（expressionAxes）はパーツの bbox から計算する

再生成: uv run python scripts/make_herta_avatar_pack.py [出力ディレクトリ]
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SRC_PARTS = ROOT / "prototype/webui-mock/assets/herta_fullset_v2"
CHAR_HERTA = ROOT / "prototype/webui-mock/assets/char-herta.png"
DEFAULT_OUT = ROOT / "tests/fixtures/herta-avatar-pack"

CANVAS_W, CANVAS_H = 895, 1108
HEAD_PIVOT = (500, 370)  # 頭の回転中心（顔の中央あたり）
NECK_PIVOT = (505, 465)  # 体の傾きの支点（首の付け根）

# (パーツID, 素材名, group, zIndex, meshCols, meshRows)
PARTS = (
    ("chair", "chair_stool_complete", "body", -3, 4, 4),
    ("hair_back_core", "hair_back_complete", "hair", -2, 8, 8),
    ("hair_side_L_ribbon", "ribbon_L", "hair", 0, 4, 4),
    ("hair_side_R_ribbon", "ribbon_R", "hair", 0, 4, 4),
    ("hat_back", "hat_complete", "face", 1, 8, 4),
    ("skirt_pleated", "skirt_complete", "body", 2, 8, 6),
    ("leg_L", "leg_L", "body", 3, 4, 6),
    ("leg_R", "leg_R", "body", 4, 4, 6),
    ("skirt_ribbon_R", "acc_skirt_ribbon_R", "body", 5, 4, 4),
    ("neck_shadow", "neck_shadow", "body", 6, 4, 2),
    ("body_base", "torso_body_complete", "body", 7, 8, 12),
    ("brooch_gem", "acc_chest_gem", "body", 8, 4, 4),
    ("arm_L", "arm_L_sleeve", "body", 9, 4, 4),
    ("waist_ribbon", "waist_ribbon", "body", 10, 4, 8),
    ("arm_R", "arm_R_chin", "body", 11, 4, 4),
    ("face_base", "face_base_clean", "face", 12, 8, 8),
    ("eye_L_half", "eye_L_half", "face", 37, 4, 2),
    ("eye_R_half", "eye_R_half", "face", 37, 4, 2),
    ("eye_R_closed", "eye_R_closed", "face", 30, 4, 2),
    ("eye_L_closed", "eye_L_closed", "face", 30, 4, 2),
    ("eye_R_sclera", "eye_R_sclera", "face", 32, 4, 2),
    ("eye_L_sclera", "eye_L_sclera", "face", 32, 4, 2),
    ("eye_R_iris", "eye_R_iris", "face", 33, 4, 2),
    ("eye_L_iris", "eye_L_iris", "face", 33, 4, 2),
    ("eye_R_lashes_lower", "eye_R_lashes_lower", "face", 34, 4, 2),
    ("eye_L_lashes_lower", "eye_L_lashes_lower", "face", 34, 4, 2),
    ("eye_R_lashes_upper", "eye_R_lashes_upper", "face", 35, 4, 2),
    ("eye_L_lashes_upper", "eye_L_lashes_upper", "face", 35, 4, 2),
    ("mouth_cavity", "mouth_open_cavity", "face", 20, 4, 2),
    ("mouth_closed_smirk", "mouth_smirk", "face", 23, 4, 2),
    ("mouth_closed_frown", "mouth_frown", "face", 23, 4, 2),
    ("mouth_closed_o", "mouth_o", "face", 23, 4, 2),
    ("brow_L", "brow_L", "face", 46, 4, 2),
    ("brow_R", "brow_R", "face", 46, 4, 2),
    ("brow_L_raised", "brow_L_raised", "face", 46, 4, 2),
    ("brow_R_raised", "brow_R_raised", "face", 46, 4, 2),
    ("brow_L_angry", "brow_L_angry", "face", 46, 4, 2),
    ("brow_R_angry", "brow_R_angry", "face", 46, 4, 2),
    ("brow_L_worried", "brow_L_worried", "face", 46, 4, 2),
    ("brow_R_worried", "brow_R_worried", "face", 46, 4, 2),
    ("hair_side_L", "hair_side_L", "hair", 40, 6, 12),
    ("hair_side_R", "hair_side_R", "hair", 40, 6, 12),
    ("hair_bangs", "hair_bangs_front", "hair", 42, 8, 8),
    ("hat_front", "hat_cutout", "face", 44, 8, 4),
    ("hat_flower", "acc_hat_flower", "face", 45, 4, 4),
    ("face_anger", "prop_anger", "face", 50, 4, 4),
    ("face_sweat", "prop_sweat", "face", 50, 4, 4),
    ("blush_L", "prop_blush_lines", "face", 50, 2, 2),
    ("blush_R", "prop_blush_lines", "face", 50, 2, 2),
)

# 素材はキャンバス中央に大きめに描かれている。bbox 切り出し後に縮小・配置・反転する。
# (scale, 置き位置 x, y, 左右反転)
PLACEMENT = {
    "face_anger": (0.45, 591, 187, False),
    "face_sweat": (0.45, 645, 255, False),
    "blush_L": (0.5, 524, 359, False),
    "blush_R": (0.5, 409, 413, False),
}
# 頬染め線の回転（度・PIL 正値 = 反時計回り = 画面上で左回り）。中心固定。
# 左右とも同じ向き（らうらうがチューナーで決めた値: L 30.5° / R 30°）。鏡像にはしない。
ROTATE = {"blush_L": 30.5, "blush_R": 30}
# 虹彩は sclera でステンシルクリップする（まばたきで目が閉じても目頭に残らないように）。
CLIP_BY = {"eye_L_iris": "eye_L_sclera", "eye_R_iris": "eye_R_sclera"}

DEFAULT_HIDDEN = {
    "brow_L_raised",
    "brow_R_raised",
    "brow_L_angry",
    "brow_R_angry",
    "brow_L_worried",
    "brow_R_worried",
    "mouth_closed_frown",
    "mouth_closed_o",
    "face_sweat",
    "face_anger",
    "eye_L_half",
    "eye_R_half",
}

HEAD_PIVOT_IDS = {"face_base", "hair_bangs", "hat_back", "hat_front", "hat_flower"}
TOP_PIVOT_IDS = {
    "waist_ribbon",
    "hair_side_L",
    "hair_side_R",
    "hair_side_L_ribbon",
    "hair_side_R_ribbon",
    "skirt_ribbon_R",
}


def _load(path: Path) -> np.ndarray:
    arr = np.array(Image.open(path).convert("RGBA"))
    # 全面 alpha<16 ノイズを落として bbox 切り出しを効かせる
    arr[arr[..., 3] < 16] = 0
    return _trim_fringe(arr)


def _trim_fringe(arr: np.ndarray) -> np.ndarray:
    """外周 1〜2px のマゼンタ残り（背景抜きのゴミ）だけを削る。

    シルエット全体を侵食しないよう、透過に接する（2px 以内の）マゼンタ系画素だけを落とす。
    """
    solid = arr[..., 3] > 0
    r = arr[..., 0].astype(np.int32)
    g = arr[..., 1].astype(np.int32)
    b = arr[..., 2].astype(np.int32)
    magenta = (r > 140) & (b > 130) & (g < 150) & ((r + b) > 2 * g + 80)
    bg = Image.fromarray(((~solid) * 255).astype(np.uint8))
    for _ in range(2):
        bg = bg.filter(ImageFilter.MaxFilter(3))
    out = arr.copy()
    out[solid & magenta & (np.array(bg) > 0), 3] = 0
    return out


def _over(dst: np.ndarray, src: np.ndarray) -> None:
    a = src[..., 3:4].astype(np.float32) / 255.0
    dst[..., :3] = dst[..., :3] * (1 - a) + src[..., :3] * a
    dst[..., 3:4] = dst[..., 3:4] * (1 - a) + src[..., 3:4]


def _composite_mouth(cavity: np.ndarray, tongue: np.ndarray, teeth: np.ndarray) -> np.ndarray:
    """舌・歯を口腔の alpha>0 の範囲にクリップして順に alpha 合成する。"""
    out = cavity.copy()
    mask = cavity[..., 3] > 0
    for layer in (tongue, teeth):
        clipped = layer.copy()
        clipped[~mask] = 0
        _over(out, clipped)
    return out.astype(np.uint8)


def _bbox(arr: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if not len(xs):
        raise RuntimeError("empty part")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _split_sclera(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """eye_sclera_both を x>=470 で eye_L、x<470 で eye_R に分ける。"""
    left = np.zeros_like(arr)
    right = np.zeros_like(arr)
    left[:, 470:] = arr[:, 470:]
    right[:, :470] = arr[:, :470]
    return left, right


def _pivot(part_id: str, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int]:
    if part_id in HEAD_PIVOT_IDS:
        return HEAD_PIVOT
    if part_id == "body_base":
        return NECK_PIVOT
    if part_id.startswith("arm_") or part_id in TOP_PIVOT_IDS:
        return ((x0 + x1) // 2, y0)
    return ((x0 + x1) // 2, (y0 + y1) // 2)


def _build(parts_dir: Path, out_dir: Path) -> None:
    src = {p.stem: _load(p) for p in sorted(parts_dir.glob("*.png"))}
    src["mouth_open_cavity"] = _composite_mouth(
        src["mouth_open_cavity"], src["mouth_tongue"], src["mouth_teeth"]
    )
    w, h = src["torso_body_complete"].shape[1], src["torso_body_complete"].shape[0]
    assert (w, h) == (CANVAS_W, CANVAS_H), f"unexpected canvas size {w}x{h}"

    src["eye_L_sclera"], src["eye_R_sclera"] = _split_sclera(src["eye_sclera_both"])

    def _center(key: str) -> tuple[int, int]:
        b = _bbox(src[key])
        return ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)

    eye_l = _center("eye_L_sclera")
    eye_r = _center("eye_R_sclera")
    mouth = _center("mouth_smirk")
    theta = round(math.degrees(math.atan2(eye_l[1] - eye_r[1], eye_l[0] - eye_r[0])), 1)

    parts_dir_out = out_dir / "parts"
    parts_dir_out.mkdir(parents=True, exist_ok=True)
    for stale in parts_dir_out.glob("*.png"):
        stale.unlink()
    parts = []
    placed = []
    for order, (part_id, src_id, group, z, cols, rows) in enumerate(PARTS):
        arr = src[src_id]
        x0, y0, x1, y1 = _bbox(arr)
        crop = arr[y0:y1, x0:x1]
        if part_id in PLACEMENT:
            scale, left, top, flip = PLACEMENT[part_id]
            im = Image.fromarray(crop, "RGBA")
            nw = max(1, round(im.width * scale))
            nh = max(1, round(im.height * scale))
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
            angle = ROTATE.get(part_id, 0)
            if angle:
                im = im.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
                left = round(left + nw / 2 - im.width / 2)
                top = round(top + nh / 2 - im.height / 2)
                nw, nh = im.size
            if flip:
                im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            crop = np.array(im)
            x0, y0, x1, y1 = left, top, left + nw, top + nh
        rel = f"parts/{part_id}.png"
        Image.fromarray(crop, "RGBA").save(out_dir / rel)
        pivot = _pivot(part_id, x0, y0, x1, y1)
        visible = part_id not in DEFAULT_HIDDEN
        if visible:
            placed.append((z, order, x0, y0, crop))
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
                "bounds": {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0},
                "visible": visible,
                "opacity": 1.0,
            }
        )
        if part_id in CLIP_BY:
            parts[-1]["clipBy"] = CLIP_BY[part_id]

    rig = {
        "schema": 2,
        "modelName": "nous-herta-1shot",
        "version": "2.0.0",
        "canvasWidth": w,
        "canvasHeight": h,
        "headPivot": list(HEAD_PIVOT),
        "neckPivot": list(NECK_PIVOT),
        "eyeLCenter": [eye_l[0], eye_l[1]],
        "eyeRCenter": [eye_r[0], eye_r[1]],
        "mouthCenter": [mouth[0], mouth[1]],
        # パーツは元絵の位置・傾きのまま切り出しているので source 軸 = face 軸（theta）。
        # エンジンは face - source の回転を掛けるので、両方 theta なら追加回転は 0 になる。
        "expressionAxes": {"openMouth": theta, "closedMouth": theta},
        "bust": False,
        "parts": parts,
    }
    (out_dir / "rig.json").write_text(json.dumps(rig, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_dir} ({len(parts)} parts)")

    # WebUI のモック用参照画像も同じパーツから合成して揃える。
    comp = np.zeros((h, w, 4), dtype=np.uint8)
    for _, _, x0, y0, crop in sorted(placed):
        region = comp[y0 : y0 + crop.shape[0], x0 : x0 + crop.shape[1]]
        _over(region, crop)
    Image.fromarray(comp, "RGBA").save(CHAR_HERTA)
    print(f"wrote {CHAR_HERTA}")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    _build(SRC_PARTS, out)


if __name__ == "__main__":
    main()
