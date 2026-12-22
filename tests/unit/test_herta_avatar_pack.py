"""tests/fixtures/herta-avatar-pack が生成スクリプトの出力と一致することを確認する。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "tests/fixtures/herta-avatar-pack"
SCRIPT = ROOT / "scripts/make_herta_avatar_pack.py"

EXPECTED_IDS = {
    "chair",
    "hair_back_core",
    "hair_side_L_ribbon",
    "hair_side_R_ribbon",
    "hat_back",
    "skirt_pleated",
    "leg_L",
    "leg_R",
    "skirt_ribbon_R",
    "neck_shadow",
    "body_base",
    "brooch_gem",
    "arm_L",
    "waist_ribbon",
    "arm_R",
    "face_base",
    "eye_L_half",
    "eye_R_half",
    "eye_R_closed",
    "eye_L_closed",
    "eye_R_sclera",
    "eye_L_sclera",
    "eye_R_iris",
    "eye_L_iris",
    "eye_R_lashes_lower",
    "eye_L_lashes_lower",
    "eye_R_lashes_upper",
    "eye_L_lashes_upper",
    "mouth_cavity",
    "mouth_closed_smirk",
    "mouth_closed_frown",
    "mouth_closed_o",
    "brow_L",
    "brow_R",
    "brow_L_raised",
    "brow_R_raised",
    "brow_L_angry",
    "brow_R_angry",
    "brow_L_worried",
    "brow_R_worried",
    "hair_side_L",
    "hair_side_R",
    "hair_bangs",
    "hat_front",
    "hat_flower",
    "face_anger",
    "face_sweat",
    "blush_L",
    "blush_R",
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
    assert (rig["canvasWidth"], rig["canvasHeight"]) == (895, 1108)
    assert rig["headPivot"] == [500, 370]
    assert rig["neckPivot"] == [505, 465]
    assert rig["bust"] is False
    ids = {p["id"] for p in rig["parts"]}
    assert len(rig["parts"]) == 49
    assert expected_ids_match(ids)
    visible = {p["id"]: p["visible"] for p in rig["parts"]}
    hidden = {
        "brow_L_raised",
        "brow_R_raised",
        "brow_L_angry",
        "brow_R_angry",
        "brow_L_worried",
        "brow_R_worried",
        "mouth_closed_frown",
        "mouth_closed_o",
        "face_anger",
        "face_sweat",
        "eye_L_half",
        "eye_R_half",
    }
    for pid, vis in visible.items():
        assert vis is (pid not in hidden), pid
    for part in rig["parts"]:
        assert (PACK / part["src"]).is_file(), part["src"]
        b = part["bounds"]
        assert b["x"] >= 0 and b["y"] >= 0
        assert b["x"] + b["w"] <= rig["canvasWidth"] and b["y"] + b["h"] <= rig["canvasHeight"]
        assert b["w"] < rig["canvasWidth"] and b["h"] < rig["canvasHeight"], part["id"]
    # 目・口の中心と傾きは sclera / smirk の bbox 中心から決まる
    parts = {p["id"]: p for p in rig["parts"]}
    for pid, key in (
        ("eye_L_sclera", "eyeLCenter"),
        ("eye_R_sclera", "eyeRCenter"),
        ("mouth_closed_smirk", "mouthCenter"),
    ):
        b = parts[pid]["bounds"]
        assert rig[key] == [b["x"] + b["w"] // 2, b["y"] + b["h"] // 2], key
    assert rig["expressionAxes"]["openMouth"] == rig["expressionAxes"]["closedMouth"]
    assert rig["expressionAxes"]["openMouth"] < 0


def expected_ids_match(ids):
    return ids == EXPECTED_IDS


def test_regeneration_is_deterministic(tmp_path):
    mod = _load_generator()
    mod._build(mod.SRC_PARTS, tmp_path)
    for f in sorted(PACK.rglob("*")):
        if not f.is_file() or f.name == "README.md":
            continue
        rel = f.relative_to(PACK)
        assert (tmp_path / rel).read_bytes() == f.read_bytes(), rel


def test_parts_tight_bounds_and_pivots():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    brows = (
        "brow_L",
        "brow_R",
        "brow_L_raised",
        "brow_R_raised",
        "brow_L_angry",
        "brow_R_angry",
        "brow_L_worried",
        "brow_R_worried",
    )
    for pid in brows:
        assert parts[pid]["zIndex"] == 46, pid
        b = parts[pid]["bounds"]
        assert b["w"] <= 90 and b["h"] <= 60, (pid, b)
    for pid in ("mouth_closed_frown", "mouth_closed_smirk", "mouth_closed_o"):
        b = parts[pid]["bounds"]
        assert b["w"] <= 50 and b["h"] <= 50, (pid, b)
    for pid in ("face_anger", "face_sweat"):
        b = parts[pid]["bounds"]
        assert b["w"] <= 100 and b["h"] <= 100, (pid, b)
    for pid in ("blush_L", "blush_R"):
        b = parts[pid]["bounds"]
        assert b["w"] <= 80 and b["h"] <= 60, (pid, b)
    # sclera は x>=470 が L、x<470 が R に分かれる
    bl = parts["eye_L_sclera"]["bounds"]
    br = parts["eye_R_sclera"]["bounds"]
    assert bl["x"] >= 470
    assert br["x"] + br["w"] <= 470
    # hat は等倍・元キャンバス位置のまま
    assert parts["hat_back"]["bounds"]["x"] == 15 and parts["hat_back"]["bounds"]["y"] == 4
    assert parts["hat_front"]["bounds"]["x"] == 14 and parts["hat_front"]["bounds"]["y"] == 5
    # pivot ルール
    for pid in ("face_base", "hair_bangs", "hat_back", "hat_front", "hat_flower"):
        assert parts[pid]["pivot"] == [500, 370], pid
    assert parts["body_base"]["pivot"] == [505, 465]
    for pid in (
        "arm_L",
        "arm_R",
        "waist_ribbon",
        "hair_side_L",
        "hair_side_R",
        "hair_side_L_ribbon",
        "hair_side_R_ribbon",
        "skirt_ribbon_R",
    ):
        b = parts[pid]["bounds"]
        assert parts[pid]["pivot"] == [b["x"] + b["w"] // 2, b["y"]], pid
    b = parts["leg_L"]["bounds"]
    assert parts["leg_L"]["pivot"] == [b["x"] + b["w"] // 2, b["y"] + b["h"] // 2]


def test_parts_zorder():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    z = {pid: parts[pid]["zIndex"] for pid in parts}
    # 椅子 → 後ろ髪 → リボン → 帽子裏 → スカート → 脚 → 胴体 → 顔 → 目 → 口 → 横髪 → 前髪 → 帽子表 → 飾り → エフェクト
    assert z["chair"] < z["hair_back_core"] < z["hair_side_L_ribbon"] == z["hair_side_R_ribbon"]
    assert z["hair_side_R_ribbon"] < z["hat_back"] < z["skirt_pleated"] < z["leg_L"] < z["leg_R"]
    assert z["leg_R"] < z["body_base"] < z["face_base"]
    assert z["face_base"] < z["eye_L_closed"] < z["eye_L_sclera"]
    assert z["eye_L_sclera"] < z["eye_L_iris"] < z["eye_L_lashes_lower"] < z["eye_L_lashes_upper"]
    # half 目は目全体を置き換える絵なので、まつ毛より上・眉より下に重ねる
    assert z["eye_L_lashes_upper"] < z["eye_L_half"] == z["eye_R_half"] < z["brow_L"]
    assert z["mouth_cavity"] < z["mouth_closed_smirk"]
    assert z["mouth_closed_smirk"] == z["mouth_closed_frown"] == z["mouth_closed_o"]
    # 眉は素材 README では前髪の下だが、下に置くと前髪に完全に隠れて表情の眉が出ない。
    # 帽子・花飾りとは alpha の重なりが 0 なので、意図的に前髪・横髪・帽子の上（z=46）へ重ねる。
    assert z["hair_bangs"] < z["hat_front"] < z["hat_flower"] < z["brow_L"] == z["brow_R"]
    assert z["hair_side_L"] == z["hair_side_R"] < z["hair_bangs"]
    assert z["hat_flower"] < z["face_anger"] == z["face_sweat"] == z["blush_L"]
    for pid in (
        "hair_back_core",
        "hair_side_L",
        "hair_side_R",
        "leg_L",
        "leg_R",
        "skirt_pleated",
        "waist_ribbon",
        "hair_side_L_ribbon",
        "hair_side_R_ribbon",
    ):
        assert parts[pid]["visible"] is True, pid


def test_iris_is_clipped_by_sclera():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    assert parts["eye_L_iris"]["clipBy"] == "eye_L_sclera"
    assert parts["eye_R_iris"]["clipBy"] == "eye_R_sclera"
    for pid, part in parts.items():
        if pid in ("eye_L_iris", "eye_R_iris"):
            continue
        assert "clipBy" not in part, pid


def test_mouth_cavity_has_teeth_baked_in():
    rig = _rig()
    parts = {p["id"]: p for p in rig["parts"]}
    assert "mouth_tongue" not in parts and "mouth_teeth" not in parts
    part = parts["mouth_cavity"]
    img = np.array(Image.open(PACK / part["src"]).convert("RGBA"))
    white = (img[..., 3] > 200) & (img[..., 0] > 200) & (img[..., 1] > 200) & (img[..., 2] > 200)
    assert int(white.sum()) >= 10
    # 舌（ピンク）も焼き込まれている
    pink = (img[..., 3] > 200) & (img[..., 0] > 200) & (img[..., 1] < 200) & (img[..., 2] > 120)
    assert int(pink.sum()) >= 10
    # 口腔の alpha 外へは漏れていない（クリップ）
    b = part["bounds"]
    src = np.array(
        Image.open(ROOT / "prototype/webui-mock/assets/herta_fullset_v2/mouth_open_cavity.png").convert("RGBA")
    )
    cavity = src[b["y"] : b["y"] + b["h"], b["x"] : b["x"] + b["w"]]
    assert img.shape == cavity.shape
    assert int(img[..., 3][cavity[..., 3] == 0].max(initial=0)) == 0
