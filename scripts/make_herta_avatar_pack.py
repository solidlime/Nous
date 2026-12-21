#!/usr/bin/env python3
"""ヘルタのパーツ分解画像（prototype/webui-mock/assets/herta_parts/）から
Live2D 風アバターパック（rig.json schema 2 + パーツ PNG）を生成する。

- 元絵は nanobanana で分解した透過 PNG 一式（895x1108、全パーツ同じキャンバス）
- head は目・口・頬が焼き込まれているので、体のパーツの「空っぽの顔」を
  重ねた head_blank を下地として書き出す（表情パーツで上書きできるように）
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
SRC_PARTS = ROOT / "prototype/webui-mock/assets/herta_parts"
CHAR_HERTA = ROOT / "prototype/webui-mock/assets/char-herta.png"
DEFAULT_OUT = ROOT / "tests/fixtures/herta-avatar-pack"

CANVAS_W, CANVAS_H = 895, 1108
HEAD_PIVOT = (500, 370)  # 頭の回転中心（顔の中央あたり）
NECK_PIVOT = (505, 465)  # 体の傾きの支点（首の付け根）
FACE_BOX = (360, 280, 640, 450)  # 目・口・頬が入る顔の範囲

# 表情パーツ。head_blank の下地から消す範囲もこの一覧から決める
OVERLAY_IDS = (
    "blush_L",
    "blush_R",
    "mouth_closed",
    "mouth_cavity",
    "mouth_pout",
    "eye_L_sclera",
    "eye_R_sclera",
    "eye_L_closed",
    "eye_R_closed",
    "eye_L_starry",
    "eye_R_starry",
)

# (パーツID, 素材ID, group, zIndex, meshCols, meshRows)
PARTS = (
    # エンジンの partRole は id 前方一致で役割を決める（hair_back_core=後ろ髪, skirt_pleated=スカート, leg_*=脚）
    ("hair_back_core", "hair_back", "hair", -1, 8, 8),
    ("body_base", "body", "body", 0, 8, 12),
    ("leg_L", "leg_L", "body", 2, 4, 6),
    ("leg_R", "leg_R", "body", 2, 4, 6),
    ("arm_R", "arm_R", "body", 4, 4, 4),
    ("arm_L", "arm_L", "body", 6, 4, 4),
    ("head", "head_blank", "head", 10, 8, 12),
    ("skirt_pleated", "skirt", "body", 11, 8, 6),
    ("hair_side_L", "hair_side_L", "hair", 12, 6, 12),
    ("hair_side_R", "hair_side_R", "hair", 12, 6, 12),
    ("waist_ribbon", "waist_ribbon", "body", 13, 4, 8),
    ("blush_L", "blush_L", "face", 14, 4, 2),
    ("blush_R", "blush_R", "face", 14, 4, 2),
    ("blush_lines_L", "prop_blush_lines", "face", 15, 2, 2),
    ("blush_lines_R", "prop_blush_lines", "face", 15, 2, 2),
    ("mouth_cavity", "mouth_cavity", "face", 20, 4, 2),
    ("mouth_closed", "mouth_closed", "face", 21, 4, 2),
    ("mouth_closed_frown", "mouth_frown", "face", 21, 4, 2),
    ("mouth_closed_smirk", "mouth_smirk", "face", 21, 4, 2),
    ("mouth_pout", "mouth_pout", "face", 22, 4, 2),
    ("mouth_closed_o", "mouth_o", "face", 23, 4, 2),
    ("brow_L", "brow_L", "face", 45, 4, 2),
    ("brow_R", "brow_R", "face", 45, 4, 2),
    ("brow_L_raised", "brow_L_raised", "face", 45, 4, 2),
    ("brow_R_raised", "brow_R_raised", "face", 45, 4, 2),
    ("brow_L_angry", "brow_L_angry", "face", 45, 4, 2),
    ("brow_R_angry", "brow_R_angry", "face", 45, 4, 2),
    ("brow_L_worried", "brow_L_worried", "face", 45, 4, 2),
    ("brow_R_worried", "brow_R_worried", "face", 45, 4, 2),
    ("eye_R_closed", "eye_R_closed", "face", 30, 4, 2),
    ("eye_L_closed", "eye_L_closed", "face", 30, 4, 2),
    ("eye_R_sclera", "eye_R_sclera", "face", 32, 4, 2),
    ("eye_L_sclera", "eye_L_sclera", "face", 32, 4, 2),
    ("eye_R_starry", "eye_R_starry", "face", 34, 4, 2),
    ("eye_L_starry", "eye_L_starry", "face", 34, 4, 2),
    ("hair_bangs", "hair_bangs", "hair", 40, 8, 8),
    ("hat", "hat", "face", 44, 8, 4),
    # ribbon_* だと RIBBON role（体所属・非追従）なので HAIR_SIDE になる id にする
    ("hair_side_L_ribbon", "ribbon_L", "hair", 46, 4, 4),
    ("hair_side_R_ribbon", "ribbon_R", "hair", 46, 4, 4),
    ("face_anger", "prop_anger", "face", 50, 4, 4),
    ("face_sweat", "prop_sweat", "face", 50, 4, 4),
)

# 素材はキャンバス中央に大きめに描かれている。bbox 切り出し後に縮小・配置・反転する。
# (scale, 置き位置 x, y, 左右反転)
# hat は 横方向のみ 0.94 倍: 帽子の穴（髪が通る切れ目）が髪の輪郭より広く、
# 等倍のままだと左を詰めると右、右を詰めると左に隙間が出る。横縮小＋位置で両側を閉じる。
PLACEMENT = {
    "face_anger": (0.45, 591, 187, False),
    "face_sweat": (0.45, 645, 255, False),
    "blush_lines_L": (0.5, 524, 359, False),
    "blush_lines_R": (0.5, 409, 413, False),
    "hat": (2.10, 61, 13, False),
}
# 横方向だけの倍率（scale に乗算）。
XSCALE = {"hat": 0.94}
# 頬染め線の回転（度・PIL 正値 = 反時計回り = 画面上で左回り）。中心固定。
# 左右とも同じ向き（らうらうがチューナーで決めた値: L 30.5° / R 30°）。鏡像にはしない。
ROTATE = {"blush_lines_L": 30.5, "blush_lines_R": 30}

DEFAULT_HIDDEN = {
    "brow_L_raised",
    "brow_R_raised",
    "brow_L_angry",
    "brow_R_angry",
    "brow_L_worried",
    "brow_R_worried",
    "mouth_closed_frown",
    "mouth_closed_smirk",
    "mouth_closed_o",
    "face_sweat",
    "face_anger",
}


def _load(path: Path) -> np.ndarray:
    arr = np.array(Image.open(path).convert("RGBA"))
    # nanobanana 由来パーツの全面 alpha<16 ノイズを落として bbox 切り出しを効かせる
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


def _bbox(arr: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if not len(xs):
        raise RuntimeError("empty part")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _make_head_blank(head: np.ndarray, body: np.ndarray, full: np.ndarray, overlays: list[np.ndarray]) -> np.ndarray:
    """head の目・口・頬を body 側の空っぽの顔で塗り替える。"""
    diff = np.abs(full[..., :3].astype(int) - body[..., :3].astype(int)).max(-1) > 6
    face = np.zeros(full.shape[:2], dtype=bool)
    face[FACE_BOX[1] : FACE_BOX[3], FACE_BOX[0] : FACE_BOX[2]] = True
    mask = diff & face
    for ov in overlays:
        mask |= ov[..., 3] > 4
    mask = np.array(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5))) > 0
    mask &= body[..., 3] > 200
    out = head.copy()
    out[mask] = body[mask]
    return out


def _build(parts_dir: Path, out_dir: Path) -> None:
    src = {p.stem: _load(p) for p in sorted(parts_dir.glob("*.png"))}
    w, h = src["body"].shape[1], src["body"].shape[0]
    assert (w, h) == (CANVAS_W, CANVAS_H), f"unexpected canvas size {w}x{h}"

    full = np.zeros_like(src["body"])
    for name in ("body", "arm_R", "arm_L", "head_browless"):
        _over(full, src[name])
    src["head_blank"] = _make_head_blank(src["head_browless"], src["body_base"], full, [src[i] for i in OVERLAY_IDS])

    centers = {}
    for pid in OVERLAY_IDS:
        b = _bbox(src[pid])
        centers[pid] = ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
    eye_r = centers["eye_R_sclera"]
    eye_l = centers["eye_L_sclera"]
    mouth = centers["mouth_closed"]
    theta = round(math.degrees(math.atan2(eye_l[1] - eye_r[1], eye_l[0] - eye_r[0])), 1)

    parts_dir_out = out_dir / "parts"
    parts_dir_out.mkdir(parents=True, exist_ok=True)
    parts = []
    for part_id, src_id, group, z, cols, rows in PARTS:
        arr = src[src_id]
        x0, y0, x1, y1 = _bbox(arr)
        crop = arr[y0:y1, x0:x1]
        if part_id in PLACEMENT:
            scale, left, top, flip = PLACEMENT[part_id]
            im = Image.fromarray(crop, "RGBA")
            nw = max(1, round(im.width * scale * XSCALE.get(part_id, 1.0)))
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
        if part_id in ("head",):
            pivot = HEAD_PIVOT
        elif part_id == "body_base":
            pivot = NECK_PIVOT
        elif part_id == "hair_bangs":
            pivot = HEAD_PIVOT
        elif part_id.startswith("arm_"):
            pivot = ((x0 + x1) // 2, y0)
        elif part_id == "waist_ribbon" or part_id.startswith("hair_side_"):
            # HAIR_SIDE の回転根（sideParentRootY）と WAIST_RIBBON の根は上端。中心だと上端が浮く
            pivot = ((x0 + x1) // 2, y0)
        else:
            pivot = ((x0 + x1) // 2, (y0 + y1) // 2)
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
                "visible": part_id not in DEFAULT_HIDDEN,
                "opacity": 1.0,
            }
        )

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
        # パーツは元絵の位置・傾きのまま切り出しているので、source 軸 = face 軸（theta）。
        # エンジンは face - source の回転を掛けるので、両方 theta なら追加回転は 0 になる。
        # （旧パックは口を水平に描いていたので openMouth だけ 0 にしていた）
        "expressionAxes": {"openMouth": theta, "closedMouth": theta},
        "bust": False,
        "parts": parts,
    }
    (out_dir / "rig.json").write_text(json.dumps(rig, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_dir} ({len(parts)} parts)")

    # WebUI のモック用参照画像も同じパーツから合成して揃える。
    comp = np.zeros_like(src["body"])
    for name in ("body", "arm_R", "arm_L", "head"):
        _over(comp, src[name])
    Image.fromarray(comp, "RGBA").save(CHAR_HERTA)
    print(f"wrote {CHAR_HERTA}")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    _build(SRC_PARTS, out)


if __name__ == "__main__":
    main()
