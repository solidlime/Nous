"""tests/fixtures/herta-avatar-pack が生成スクリプトの出力と一致することを確認する。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "tests/fixtures/herta-avatar-pack"
SCRIPT = ROOT / "scripts/make_herta_avatar_pack.py"

EXPECTED_IDS = {
    "chair",
    "hat_back",
    "hair_back_core",
    "hair_back_sheen",
    "skirt_pleated",
    "body_base",
    "neck_shadow",
    "brooch_gem",
    "leg_L",
    "leg_R",
    "skirt_frill",
    "waist_ribbon",
    "skirt_ribbon_R",
    "hair_side_R",
    "hair_side_L",
    "arm_R",
    "arm_L",
    "face_base",
    "blush_R",
    "blush_L",
    "mouth_closed",
    "mouth_closed_smirk",
    "mouth_closed_frown",
    "mouth_closed_o",
    "mouth_pout",
    "mouth_tongue_out",
    "mouth_vowel_a",
    "mouth_vowel_e",
    "mouth_vowel_i",
    "mouth_vowel_o",
    "mouth_vowel_u",
    "mouth_cavity",
    "mouth_tongue",
    "mouth_teeth",
    "eye_R_sclera",
    "eye_R_iris",
    "eye_R_highlight_main",
    "eye_R_starry",
    "eye_R_lashes_lower",
    "eye_R_lashes_upper",
    "eye_R_crease",
    "eye_R_closed",
    "eye_R_closed_smile",
    "eye_R_half",
    "eye_L_sclera",
    "eye_L_iris",
    "eye_L_highlight_main",
    "eye_L_starry",
    "eye_L_lashes_lower",
    "eye_L_lashes_upper",
    "eye_L_crease",
    "eye_L_closed",
    "eye_L_closed_smile",
    "eye_L_half",
    "face_blush_lines",
    "face_tears",
    "hair_bangs",
    "hair_side_L_ribbon",
    "brow_L",
    "brow_R",
    "brow_L_raised",
    "brow_R_raised",
    "brow_L_angry",
    "brow_R_angry",
    "brow_L_worried",
    "brow_R_worried",
    "hat_front",
    "hat_flower",
    "face_sweat",
    "face_anger",
}

HIDDEN = {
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


def _load_generator():
    spec = importlib.util.spec_from_file_location("make_herta_avatar_pack", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rig():
    return json.loads((PACK / "rig.json").read_text(encoding="utf-8"))


def test_rig_schema():
    rig = _rig()
    assert rig["schema"] == 2
    assert rig["modelName"] == "nous-herta-1shot"
    assert rig["version"] == "2.0.0"
    assert (rig["canvasWidth"], rig["canvasHeight"]) == (985, 1232)
    assert rig["headPivot"] == [492, 420]
    assert rig["neckPivot"] == [554, 505]
    assert rig["bust"] is False
    ids = {p["id"] for p in rig["parts"]}
    assert len(rig["parts"]) == 70
    assert ids == EXPECTED_IDS
    visible = {p["id"]: p["visible"] for p in rig["parts"]}
    for pid, vis in visible.items():
        assert vis is (pid not in HIDDEN), pid
    for part in rig["parts"]:
        assert (PACK / part["src"]).is_file(), part["src"]
        b = part["bounds"]
        assert b["x"] >= 0 and b["y"] >= 0
        assert b["x"] + b["w"] <= rig["canvasWidth"] and b["y"] + b["h"] <= rig["canvasHeight"]
        assert b["w"] < rig["canvasWidth"] and b["h"] < rig["canvasHeight"], part["id"]
    # 目・口の中心と傾きは sclera / mouth_closed の bbox 中心から決まる
    parts = {p["id"]: p for p in rig["parts"]}
    for pid, key in (
        ("eye_L_sclera", "eyeLCenter"),
        ("eye_R_sclera", "eyeRCenter"),
        ("mouth_closed", "mouthCenter"),
    ):
        b = parts[pid]["bounds"]
        assert rig[key] == [b["x"] + b["w"] // 2, b["y"] + b["h"] // 2], key
    assert rig["expressionAxes"]["openMouth"] == rig["expressionAxes"]["closedMouth"]
    assert rig["expressionAxes"]["openMouth"] < 0
    assert Image.open(ROOT / "prototype/webui-mock/assets/char-herta.png").size == (985, 1232)


@pytest.mark.timeout(300)
def test_regeneration_is_deterministic(tmp_path):
    mod = _load_generator()
    mod._build(mod.SRC_PARTS, tmp_path)
    for f in sorted(PACK.rglob("*")):
        if not f.is_file() or f.name == "README.md":
            continue
        rel = f.relative_to(PACK)
        assert (tmp_path / rel).read_bytes() == f.read_bytes(), rel


def test_parts_pivots_and_opacity():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    expected = {
        "chair": [492, 616],
        "hat_back": [492, 400],
        "hair_back_core": [492, 350],
        "hair_back_sheen": [492, 350],
        "skirt_pleated": [492, 780],
        "body_base": [492, 660],
        "neck_shadow": [492, 660],
        "brooch_gem": [544, 536],
        "leg_L": [455, 739],
        "leg_R": [446, 743],
        "skirt_frill": [492, 760],
        "waist_ribbon": [630, 680],
        "skirt_ribbon_R": [200, 880],
        "hair_side_R": [380, 350],
        "hair_side_L": [610, 350],
        "arm_R": [400, 580],
        "arm_L": [680, 570],
        "face_base": [492, 420],
        "blush_R": [492, 420],
        "blush_L": [492, 420],
        "mouth_closed": [492, 420],
        "face_blush_lines": [492, 420],
        "face_tears": [492, 420],
        "hair_bangs": [492, 280],
        "hair_side_L_ribbon": [610, 350],
        "brow_L": [492, 420],
        "brow_R": [492, 420],
        "hat_front": [492, 400],
        "hat_flower": [340, 240],
        "face_sweat": [492, 420],
        "face_anger": [350, 320],
    }
    for pid, piv in expected.items():
        assert parts[pid]["pivot"] == piv, pid
    for pid in parts:
        if pid.startswith("eye_R_"):
            assert parts[pid]["pivot"] == [472, 416], pid
        elif pid.startswith("eye_L_"):
            assert parts[pid]["pivot"] == [584, 416], pid
    for pid in parts:
        if pid.startswith("brow_") and pid not in ("brow_L", "brow_R"):
            assert parts[pid]["pivot"] == [492, 420], pid
        if pid.startswith("mouth_") and pid != "mouth_closed":
            assert parts[pid]["pivot"] == [492, 420], pid
    for pid, part in parts.items():
        if pid.startswith("brow_"):
            assert part["opacity"] == 0.82, pid
        elif pid == "face_blush_lines":
            assert part["opacity"] == 0.92
        elif pid == "face_tears":
            assert part["opacity"] == 0.95
        else:
            assert part["opacity"] == 1.0, pid


def test_parts_zorder():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    z = {pid: parts[pid]["zIndex"] for pid in parts}
    assert z["chair"] < z["hat_back"] < z["hair_back_core"] < z["hair_back_sheen"] < z["skirt_pleated"] < z["body_base"]
    assert z["body_base"] < z["neck_shadow"] < z["brooch_gem"] < z["leg_L"]
    assert z["leg_L"] < z["leg_R"] < z["skirt_frill"] < z["waist_ribbon"]
    assert z["waist_ribbon"] < z["skirt_ribbon_R"] < z["hair_side_R"] < z["hair_side_L"]
    assert z["hair_side_L"] < z["arm_R"] < z["arm_L"] < z["face_base"]
    assert z["face_base"] < z["blush_R"] < z["blush_L"] < z["mouth_closed"]
    assert z["mouth_closed"] < z["mouth_cavity"] < z["mouth_tongue"] < z["mouth_teeth"]
    assert (
        z["mouth_closed_smirk"]
        == z["mouth_closed_frown"]
        == z["mouth_closed_o"]
        == z["mouth_pout"]
        == z["mouth_tongue_out"]
        == z["mouth_vowel_a"]
        == z["mouth_vowel_e"]
        == z["mouth_vowel_i"]
        == z["mouth_vowel_o"]
        == z["mouth_vowel_u"]
    )
    assert z["mouth_teeth"] < z["eye_R_sclera"] < z["eye_R_iris"] < z["eye_R_highlight_main"]
    assert z["eye_R_highlight_main"] < z["eye_R_starry"] < z["eye_R_lashes_lower"]
    assert z["eye_R_lashes_lower"] < z["eye_R_lashes_upper"] < z["eye_R_crease"]
    assert z["eye_R_crease"] < z["eye_R_closed"] == z["eye_R_closed_smile"] < z["eye_R_half"]
    assert z["eye_R_half"] < z["eye_L_sclera"] < z["eye_L_iris"] < z["eye_L_highlight_main"]
    assert z["eye_L_highlight_main"] < z["eye_L_starry"] < z["eye_L_lashes_lower"]
    assert z["eye_L_lashes_lower"] < z["eye_L_lashes_upper"] < z["eye_L_crease"]
    assert z["eye_L_crease"] < z["eye_L_closed"] == z["eye_L_closed_smile"] < z["eye_L_half"]
    assert z["eye_L_half"] < z["face_blush_lines"] < z["face_tears"] < z["hair_bangs"]
    assert z["hair_bangs"] < z["hair_side_L_ribbon"] < z["brow_L"] == z["brow_R"]
    assert z["brow_L_raised"] == z["brow_R_raised"] == z["brow_L_angry"] == z["brow_R_angry"] == 45
    assert z["brow_L_worried"] == z["brow_R_worried"] == 45
    assert z["brow_L"] < z["hat_front"] < z["hat_flower"] < z["face_sweat"] < z["face_anger"]


def test_clip_by():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    expected = {
        "eye_L_iris": "eye_L_sclera",
        "eye_R_iris": "eye_R_sclera",
        "mouth_tongue": "mouth_cavity",
        "mouth_teeth": "mouth_cavity",
    }
    for pid, part in parts.items():
        if pid in expected:
            assert part["clipBy"] == expected[pid], pid
        else:
            assert "clipBy" not in part, pid


def test_mouth_cavity_is_not_baked():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    mod = _load_generator()
    src = mod._load(mod.SRC_PARTS / "07_mouth/mouth_cavity.png")
    x0, y0, x1, y1 = mod._bbox(src)
    part = parts["mouth_cavity"]
    assert part["bounds"] == {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
    img = np.array(Image.open(PACK / part["src"]).convert("RGBA"))
    assert np.array_equal(img, src[y0:y1, x0:x1])


@pytest.mark.timeout(300)
def test_char_herta_regeneration_is_deterministic(tmp_path, monkeypatch):
    mod = _load_generator()
    monkeypatch.setattr(mod, "DEFAULT_OUT", tmp_path / "pack")
    monkeypatch.setattr(mod, "CHAR_HERTA", tmp_path / "char-herta.png")
    mod._build(mod.SRC_PARTS, tmp_path / "pack")
    first = (tmp_path / "char-herta.png").read_bytes()
    mod._build(mod.SRC_PARTS, tmp_path / "pack")
    second = (tmp_path / "char-herta.png").read_bytes()
    assert first == second
    assert first == (ROOT / "prototype/webui-mock/assets/char-herta.png").read_bytes()


def test_apply_transform_rotation_direction_matches_tuner():
    """チューナー（canvas）の scale(-1,1) → rotate(-angle) と同じ向きに回ること。

    9x9 の上端中央に印を置き、angle=90 で回す:
    flip なし → 左端中央、flip あり → 右端中央（実測で canvas と一致）。
    """
    mod = _load_generator()
    arr = np.zeros((9, 9, 4), dtype=np.uint8)
    arr[0, 4] = (255, 255, 255, 255)
    for flip, expect in ((False, (0, 4)), (True, (8, 4))):
        out, x0, y0 = mod._apply_transform(arr, 0, 0, {"angle": 90, "flip": flip, "dx": 0, "dy": 0})
        ys, xs = np.nonzero(out[..., 3])
        assert (int(x0 + xs[0]), int(y0 + ys[0])) == expect, flip


def test_transform_point_matches_apply_transform():
    """_transform_point（pivot 用）が _apply_transform（画像用）と同じ位置に写す。"""
    mod = _load_generator()
    arr = np.zeros((9, 9, 4), dtype=np.uint8)
    arr[0, 4] = (255, 255, 255, 255)
    cx, cy = 4.5, 4.5
    for tf in (
        {"angle": 45, "flip": False, "dx": 3, "dy": -2},
        {"angle": 45, "flip": True, "dx": -4, "dy": 6},
        {"angle": 120, "flip": False, "dx": 0, "dy": 0},
        {"angle": -30, "flip": True, "dx": 5, "dy": 5},
    ):
        out, x0, y0 = mod._apply_transform(arr, 0, 0, tf)
        ys, xs = np.nonzero(out[..., 3])
        px, py = x0 + xs.mean() + 0.5, y0 + ys.mean() + 0.5
        qx, qy = mod._transform_point(4.5, 0.5, cx, cy, tf)
        assert abs(px - qx) <= 1.5 and abs(py - qy) <= 1.5, (tf, (px, py), (qx, qy))


@pytest.mark.timeout(300)
def test_transforms_shift_centers_and_pivots(tmp_path, monkeypatch):
    """TRANSFORMS が非空のとき、表情中心・pivot・headPivot が追随する。"""
    mod = _load_generator()
    monkeypatch.setattr(
        mod,
        "TRANSFORMS",
        {
            "eye_L_sclera": {"dx": 10, "dy": 5, "angle": 0, "flip": False},
            "face_base": {"dx": 0, "dy": 20, "angle": 0, "flip": False},
        },
    )
    mod._build(mod.SRC_PARTS, tmp_path)
    base = _rig()
    rig = json.loads((tmp_path / "rig.json").read_text(encoding="utf-8"))
    assert rig["eyeLCenter"] == [base["eyeLCenter"][0] + 10, base["eyeLCenter"][1] + 5]
    assert rig["headPivot"] == [base["headPivot"][0], base["headPivot"][1] + 20]
    assert rig["neckPivot"] == [base["neckPivot"][0], base["neckPivot"][1] + 20]
    p = {x["id"]: x for x in rig["parts"]}
    b = {x["id"]: x for x in base["parts"]}
    assert p["eye_L_sclera"]["pivot"] == [b["eye_L_sclera"]["pivot"][0] + 10, b["eye_L_sclera"]["pivot"][1] + 5]
    assert p["eye_L_sclera"]["bounds"]["x"] == b["eye_L_sclera"]["bounds"]["x"] + 10
