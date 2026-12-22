#!/usr/bin/env python3
"""ヘルタのパーツ分解画像（prototype/webui-mock/assets/herta_fullset_v3/）から
Live2D 風アバターパック（rig.json schema 2 + パーツ PNG）を生成する。

- 元絵は透過 PNG 一式（985x1232、全パーツ同じキャンバス・位置合わせ済み）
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
SRC_PARTS = ROOT / "prototype/webui-mock/assets/herta_fullset_v3"
CHAR_HERTA = ROOT / "prototype/webui-mock/assets/char-herta.png"
DEFAULT_OUT = ROOT / "tests/fixtures/herta-avatar-pack"

CANVAS_W, CANVAS_H = 985, 1232
HEAD_PIVOT = (492, 420)  # 頭の回転中心（layer_order.json の face_base）
NECK_PIVOT = (554, 505)  # 体の傾きの支点（首の付け根）

# (パーツID, 素材stem, group, zIndex, meshCols, meshRows)
PARTS = (
    ("chair", "chair_stool_complete", "body", -4, 4, 4),
    ("hat_back", "hat_back", "face", -3, 8, 4),
    ("hair_back_core", "hair_back_core", "hair", -2, 8, 8),
    ("hair_back_sheen", "hair_back_sheen", "hair", -1, 8, 8),
    ("skirt_pleated", "skirt_pleated", "body", 0, 8, 6),
    ("body_base", "body_base", "body", 1, 8, 12),
    ("neck_shadow", "neck_shadow", "body", 2, 4, 2),
    ("brooch_gem", "acc_chest_gem", "body", 3, 4, 4),
    ("leg_L", "leg_L", "body", 4, 4, 6),
    ("shoe_L", "shoe_L", "body", 5, 4, 4),
    ("leg_R", "leg_R", "body", 6, 4, 6),
    ("shoe_R", "shoe_R", "body", 7, 4, 4),
    ("skirt_frill", "skirt_frill", "body", 8, 8, 6),
    ("waist_ribbon", "waist_ribbon", "body", 9, 4, 8),
    ("skirt_ribbon_R", "acc_skirt_ribbon_R", "body", 10, 4, 4),
    ("hair_side_R", "hair_side_R", "hair", 11, 6, 12),
    ("hair_side_L", "hair_side_L", "hair", 12, 6, 12),
    ("arm_R", "arm_R", "body", 13, 4, 4),
    ("arm_L", "arm_L", "body", 14, 4, 4),
    ("face_base", "face_base", "face", 15, 8, 8),
    ("blush_R", "blush_R", "face", 16, 4, 4),
    ("blush_L", "blush_L", "face", 17, 4, 4),
    ("mouth_closed", "mouth_closed", "face", 18, 4, 2),
    ("mouth_closed_smirk", "mouth_closed_smirk", "face", 19, 4, 2),
    ("mouth_closed_frown", "mouth_closed_frown", "face", 19, 4, 2),
    ("mouth_closed_o", "mouth_closed_o", "face", 19, 4, 2),
    ("mouth_pout", "mouth_pout", "face", 19, 4, 2),
    ("mouth_tongue_out", "mouth_tongue_out", "face", 19, 4, 2),
    ("mouth_vowel_a", "mouth_vowel_a", "face", 19, 4, 2),
    ("mouth_vowel_e", "mouth_vowel_e", "face", 19, 4, 2),
    ("mouth_vowel_i", "mouth_vowel_i", "face", 19, 4, 2),
    ("mouth_vowel_o", "mouth_vowel_o", "face", 19, 4, 2),
    ("mouth_vowel_u", "mouth_vowel_u", "face", 19, 4, 2),
    ("mouth_cavity", "mouth_cavity", "face", 20, 4, 2),
    ("mouth_tongue", "mouth_tongue", "face", 21, 4, 2),
    ("mouth_teeth", "mouth_teeth", "face", 22, 4, 2),
    ("eye_R_sclera", "eye_R_sclera", "face", 23, 4, 2),
    ("eye_R_iris", "eye_R_iris", "face", 24, 4, 2),
    ("eye_R_highlight_main", "eye_R_highlight_main", "face", 25, 4, 2),
    ("eye_R_starry", "eye_R_starry", "face", 26, 4, 2),
    ("eye_R_lashes_lower", "eye_R_lashes_lower", "face", 27, 4, 2),
    ("eye_R_lashes_upper", "eye_R_lashes_upper", "face", 28, 4, 2),
    ("eye_R_crease", "eye_R_crease", "face", 29, 4, 2),
    ("eye_R_closed", "eye_R_closed", "face", 30, 4, 2),
    ("eye_R_closed_smile", "eye_R_closed_smile", "face", 30, 4, 2),
    ("eye_R_half", "eye_R_half", "face", 31, 4, 2),
    ("eye_L_sclera", "eye_L_sclera", "face", 32, 4, 2),
    ("eye_L_iris", "eye_L_iris", "face", 33, 4, 2),
    ("eye_L_highlight_main", "eye_L_highlight_main", "face", 34, 4, 2),
    ("eye_L_starry", "eye_L_starry", "face", 35, 4, 2),
    ("eye_L_lashes_lower", "eye_L_lashes_lower", "face", 36, 4, 2),
    ("eye_L_lashes_upper", "eye_L_lashes_upper", "face", 37, 4, 2),
    ("eye_L_crease", "eye_L_crease", "face", 38, 4, 2),
    ("eye_L_closed", "eye_L_closed", "face", 39, 4, 2),
    ("eye_L_closed_smile", "eye_L_closed_smile", "face", 39, 4, 2),
    ("eye_L_half", "eye_L_half", "face", 40, 4, 2),
    ("face_blush_lines", "prop_blush_lines", "face", 41, 4, 4),
    ("face_tears", "prop_tears", "face", 42, 4, 4),
    ("hair_bangs", "hair_bangs", "hair", 43, 8, 8),
    ("hair_side_L_ribbon", "hair_side_L_ribbon", "hair", 44, 4, 4),
    ("brow_L", "brow_L", "face", 45, 4, 2),
    ("brow_R", "brow_R", "face", 45, 4, 2),
    ("brow_L_raised", "brow_L_raised", "face", 45, 4, 2),
    ("brow_R_raised", "brow_R_raised", "face", 45, 4, 2),
    ("brow_L_angry", "brow_L_angry", "face", 45, 4, 2),
    ("brow_R_angry", "brow_R_angry", "face", 45, 4, 2),
    ("brow_L_worried", "brow_L_worried", "face", 45, 4, 2),
    ("brow_R_worried", "brow_R_worried", "face", 45, 4, 2),
    ("hat_front", "hat_front", "face", 46, 8, 4),
    ("hat_flower", "acc_hat_flower", "face", 47, 4, 4),
    ("face_sweat", "prop_sweat", "face", 48, 4, 4),
    ("face_anger", "prop_anger", "face", 49, 4, 4),
)

# 虹彩は sclera でステンシルクリップする（まばたきで目が閉じても目頭に残らないように）。
CLIP_BY = {
    "eye_L_iris": "eye_L_sclera",
    "eye_R_iris": "eye_R_sclera",
    "mouth_tongue": "mouth_cavity",
    "mouth_teeth": "mouth_cavity",
}

# 位置・角度の手調整（scripts/make_herta_part_tuner.py が出す dict をそのまま貼る）。
# dx/dy はキャンバス px、angle は度（画面上で反時計回り）、flip は左右反転。
# パーツの bbox 中心を基準に回転・移動する。
TRANSFORMS: dict[str, dict[str, float | bool]] = {}

DEFAULT_HIDDEN = {
    "blush_R",
    "blush_L",
    "mouth_closed_smirk",
    "mouth_closed_frown",
    "mouth_closed_o",
    "mouth_tongue_out",
    "mouth_vowel_a",
    "mouth_vowel_e",
    "mouth_vowel_i",
    "mouth_vowel_o",
    "mouth_vowel_u",
    "eye_R_closed_smile",
    "eye_L_closed_smile",
    "eye_R_half",
    "eye_L_half",
    "face_blush_lines",
    "face_tears",
    "brow_L_raised",
    "brow_R_raised",
    "brow_L_angry",
    "brow_R_angry",
    "brow_L_worried",
    "brow_R_worried",
    "face_sweat",
    "face_anger",
}


def _opacity(part_id: str) -> float:
    if part_id.startswith("brow_"):
        return 0.82
    if part_id == "face_blush_lines":
        return 0.92
    if part_id == "face_tears":
        return 0.95
    return 1.0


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


def _over(dst: np.ndarray, src: np.ndarray, opacity: float = 1.0) -> None:
    sa = src[..., 3:4].astype(np.float32) / 255.0 * opacity
    da = dst[..., 3:4].astype(np.float32) / 255.0
    out_a = sa + da * (1 - sa)
    safe = np.where(out_a > 0, out_a, 1.0)
    rgb = (src[..., :3].astype(np.float32) * sa + dst[..., :3].astype(np.float32) * da * (1 - sa)) / safe
    dst[..., :3] = np.where(out_a > 0, np.rint(rgb), 0).clip(0, 255)
    dst[..., 3:4] = np.rint(out_a * 255).clip(0, 255)


def _apply_transform(
    crop: np.ndarray, x0: int, y0: int, tf: dict[str, float | bool]
) -> tuple[np.ndarray, int, int]:
    """bbox で切り出したパーツに dx/dy/angle/flip を適用し、新しい crop と左上座標を返す。

    チューナー（canvas）の `scale(-1,1)` → `rotate(-angle)` → `translate` と同じ結果になる順序。
    PIL の rotate 正は反時計回り、canvas の rotate 正は時計回りなので、flip の有無で符号が変わる。
    """
    flip = bool(tf.get("flip"))
    if flip:
        crop = np.ascontiguousarray(crop[:, ::-1])
    angle = float(tf.get("angle", 0.0))
    dx = float(tf.get("dx", 0.0))
    dy = float(tf.get("dy", 0.0))
    if angle:
        h0, w0 = crop.shape[:2]
        cx = x0 + w0 / 2 + dx
        cy = y0 + h0 / 2 + dy
        rot = np.array(
            Image.fromarray(crop, "RGBA").rotate(
                -angle if flip else angle,
                resample=Image.Resampling.BICUBIC,
                expand=True,
            )
        )
        rx0, ry0, rx1, ry1 = _bbox(rot)
        h2, w2 = rot.shape[:2]
        rot = rot[ry0:ry1, rx0:rx1]
        x0 = int(round(cx - w2 / 2 + rx0))
        y0 = int(round(cy - h2 / 2 + ry0))
        crop = rot
    else:
        x0 = int(round(x0 + dx))
        y0 = int(round(y0 + dy))
    return crop, x0, y0


def _transform_point(
    px: float, py: float, cx: float, cy: float, tf: dict[str, float | bool]
) -> tuple[int, int]:
    """パーツ内の点（pivot など）を _apply_transform と同じ変換で移動する。"""
    u, v = px - cx, py - cy
    t = math.radians(-float(tf.get("angle", 0.0)))
    x = u * math.cos(t) - v * math.sin(t)
    y = u * math.sin(t) + v * math.cos(t)
    if tf.get("flip"):
        x = -x
    return (
        int(round(cx + x + float(tf.get("dx", 0.0)))),
        int(round(cy + y + float(tf.get("dy", 0.0)))),
    )


def _bbox(arr: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if not len(xs):
        raise RuntimeError("empty part")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _layer_pivots(parts_dir: Path) -> dict[str, tuple[int, int]]:
    try:
        data = json.loads((parts_dir / "layer_order.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"cannot read layer_order.json in {parts_dir}") from exc
    pivots: dict[str, tuple[int, int]] = {}
    for layer in data["layers_bottom_to_top"]:
        stem = Path(layer["path"]).stem
        pivots[stem] = (int(layer["pivot"][0]), int(layer["pivot"][1]))
    return pivots


def _pivot(part_id: str, src_id: str, layer_pivots: dict[str, tuple[int, int]]) -> tuple[int, int]:
    for key in (src_id, part_id):
        if key in layer_pivots:
            return layer_pivots[key]
    for side in ("R", "L"):
        if part_id.startswith(f"eye_{side}_"):
            return layer_pivots[f"eye_{side}_*"]
    if part_id.startswith(("brow_", "mouth_")):
        return HEAD_PIVOT
    if part_id in ("face_blush_lines", "face_tears", "face_sweat"):
        return (492, 420)
    if part_id == "face_anger":
        return (350, 320)
    if part_id in ("blush_L", "blush_R"):
        return (492, 420)
    raise KeyError(part_id)


def _build(parts_dir: Path, out_dir: Path) -> None:
    index = {p.stem: p for p in sorted(parts_dir.rglob("*.png"))}
    needed = {src_id for _, src_id, *_ in PARTS}
    src = {stem: _load(index[stem]) for stem in needed}
    h, w = src["body_base"].shape[:2]
    assert (w, h) == (CANVAS_W, CANVAS_H), f"unexpected canvas size {w}x{h}"

    layer_pivots = _layer_pivots(parts_dir)

    parts_dir_out = out_dir / "parts"
    parts_dir_out.mkdir(parents=True, exist_ok=True)
    for stale in parts_dir_out.glob("*.png"):
        stale.unlink()
    parts = []
    placed = []
    crops: dict[str, tuple[int, int, np.ndarray]] = {}
    src_centers: dict[str, tuple[float, float]] = {}
    for order, (part_id, src_id, group, z, cols, rows) in enumerate(PARTS):
        arr = src[src_id]
        x0, y0, x1, y1 = _bbox(arr)
        crop = arr[y0:y1, x0:x1]
        src_center = (x0 + (x1 - x0) / 2, y0 + (y1 - y0) / 2)
        src_centers[part_id] = src_center
        if part_id in TRANSFORMS:
            crop, x0, y0 = _apply_transform(crop, x0, y0, TRANSFORMS[part_id])
            x1, y1 = x0 + crop.shape[1], y0 + crop.shape[0]
        crops[part_id] = (x0, y0, crop)
        rel = f"parts/{part_id}.png"
        Image.fromarray(crop, "RGBA").save(out_dir / rel)
        pivot = _pivot(part_id, src_id, layer_pivots)
        if part_id in TRANSFORMS:
            pivot = _transform_point(pivot[0], pivot[1], src_center[0], src_center[1], TRANSFORMS[part_id])
        opacity = _opacity(part_id)
        visible = part_id not in DEFAULT_HIDDEN
        if visible:
            placed.append((z, order, part_id, opacity))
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
                "opacity": opacity,
            }
        )
        if part_id in CLIP_BY:
            parts[-1]["clipBy"] = CLIP_BY[part_id]

    # 表情変形の基準点と顔の傾きは、TRANSFORMS 適用後の bounds から求める。
    bounds_by_id = {p["id"]: p["bounds"] for p in parts}

    def _center_after(part_id: str) -> tuple[int, int]:
        b = bounds_by_id[part_id]
        return (b["x"] + b["w"] // 2, b["y"] + b["h"] // 2)

    eye_l = _center_after("eye_L_sclera")
    eye_r = _center_after("eye_R_sclera")
    mouth = _center_after("mouth_closed")
    theta = round(math.degrees(math.atan2(eye_l[1] - eye_r[1], eye_l[0] - eye_r[0])), 1)

    # 頭・首の回転中心も face_base の変換に追随させる。
    head_pivot = HEAD_PIVOT
    neck_pivot = NECK_PIVOT
    if "face_base" in TRANSFORMS:
        sc = src_centers["face_base"]
        tf = TRANSFORMS["face_base"]
        head_pivot = _transform_point(HEAD_PIVOT[0], HEAD_PIVOT[1], sc[0], sc[1], tf)
        neck_pivot = _transform_point(NECK_PIVOT[0], NECK_PIVOT[1], sc[0], sc[1], tf)

    rig = {
        "schema": 2,
        "modelName": "nous-herta-1shot",
        "version": "2.0.0",
        "canvasWidth": w,
        "canvasHeight": h,
        "headPivot": list(head_pivot),
        "neckPivot": list(neck_pivot),
        "eyeLCenter": [eye_l[0], eye_l[1]],
        "eyeRCenter": [eye_r[0], eye_r[1]],
        "mouthCenter": [mouth[0], mouth[1]],
        # パーツは元絵の位置・傾きのまま切り出しているので source 軸 = face 軸（theta）。
        # エンジンは face - source の回転を掛けるので、両方 theta なら追加回転は 0 になる。
        # 口パーツは face と同じ傾きで切り出している前提（TRANSFORMS で口だけ回すと
        # 変形軸がずれるので、口を回すなら口のローカル軸を別途指定する必要がある）。
        "expressionAxes": {"openMouth": theta, "closedMouth": theta},
        "bust": False,
        "parts": parts,
    }
    (out_dir / "rig.json").write_text(json.dumps(rig, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_dir} ({len(parts)} parts)")

    # WebUI のモック用参照画像も同じパーツから合成して揃える。
    if out_dir == DEFAULT_OUT:
        comp = np.zeros((h, w, 4), dtype=np.uint8)
        for _, _, part_id, opacity in sorted(placed):
            x0, y0, crop = crops[part_id]
            layer = crop
            clip = CLIP_BY.get(part_id)
            if clip:
                mx0, my0, mask = crops[clip]
                layer = crop.copy()
                a = np.zeros((h, w), dtype=np.float32)
                a[my0 : my0 + mask.shape[0], mx0 : mx0 + mask.shape[1]] = mask[..., 3] / 255.0
                layer[..., 3] = np.rint(layer[..., 3] * a[y0 : y0 + crop.shape[0], x0 : x0 + crop.shape[1]])
            region = comp[y0 : y0 + layer.shape[0], x0 : x0 + layer.shape[1]]
            _over(region, layer, opacity)
        Image.fromarray(comp, "RGBA").save(CHAR_HERTA)
        print(f"wrote {CHAR_HERTA}")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    _build(SRC_PARTS, out)


if __name__ == "__main__":
    main()
