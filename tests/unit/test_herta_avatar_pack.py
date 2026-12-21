"""tests/fixtures/herta-avatar-pack が生成スクリプトの出力と一致することを確認する。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "tests/fixtures/herta-avatar-pack"
SCRIPT = ROOT / "scripts/make_herta_avatar_pack.py"


def _load_generator():
    spec = importlib.util.spec_from_file_location("make_herta_avatar_pack", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rig_schema():
    rig = json.loads((PACK / "rig.json").read_text(encoding="utf-8"))
    assert rig["schema"] == 2
    assert rig["modelName"] == "nous-herta-1shot"
    assert (rig["canvasWidth"], rig["canvasHeight"]) == (895, 1108)
    ids = {p["id"] for p in rig["parts"]}
    expected = {
        "body_base",
        "arm_R",
        "arm_L",
        "head",
        "hair_bangs",
        "hat",
        "eye_R_sclera",
        "eye_L_sclera",
        "eye_R_closed",
        "eye_L_closed",
        "eye_R_starry",
        "eye_L_starry",
        "mouth_closed",
        "mouth_closed_frown",
        "mouth_closed_smirk",
        "mouth_closed_o",
        "mouth_cavity",
        "mouth_pout",
        "blush_L",
        "blush_R",
        "blush_lines_L",
        "blush_lines_R",
        "brow_L",
        "brow_R",
        "brow_L_raised",
        "brow_R_raised",
        "brow_L_angry",
        "brow_R_angry",
        "brow_L_worried",
        "brow_R_worried",
        "face_anger",
        "face_sweat",
        "hair_back_core",
        "hair_side_L",
        "hair_side_R",
        "hair_side_L_ribbon",
        "hair_side_R_ribbon",
        "leg_L",
        "leg_R",
        "skirt_pleated",
        "waist_ribbon",
    }
    assert expected == ids
    visible = {p["id"]: p["visible"] for p in rig["parts"]}
    assert visible["brow_L"] is True
    assert visible["brow_L_angry"] is False
    assert visible["face_anger"] is False
    assert visible["blush_lines_L"] is True
    for part in rig["parts"]:
        assert (PACK / part["src"]).is_file(), part["src"]
        b = part["bounds"]
        assert b["x"] >= 0 and b["y"] >= 0
        assert b["x"] + b["w"] <= rig["canvasWidth"] and b["y"] + b["h"] <= rig["canvasHeight"]
        assert b["w"] < rig["canvasWidth"] and b["h"] < rig["canvasHeight"], part["id"]


def test_regeneration_is_deterministic(tmp_path):
    mod = _load_generator()
    mod._build(mod.SRC_PARTS, tmp_path)
    for f in sorted(PACK.rglob("*")):
        if not f.is_file() or f.name == "README.md":
            continue
        rel = f.relative_to(PACK)
        assert (tmp_path / rel).read_bytes() == f.read_bytes(), rel


def test_new_parts_tight_bounds_and_brow_zindex():
    rig = json.loads((PACK / "rig.json").read_text(encoding="utf-8"))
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
        assert parts[pid]["zIndex"] == 45, pid
        b = parts[pid]["bounds"]
        assert b["w"] <= 90 and b["h"] <= 60, (pid, b)
    for pid in ("mouth_closed_frown", "mouth_closed_smirk", "mouth_closed_o"):
        b = parts[pid]["bounds"]
        assert b["w"] <= 50 and b["h"] <= 50, (pid, b)
    for pid in ("face_anger", "face_sweat"):
        b = parts[pid]["bounds"]
        assert b["w"] <= 100 and b["h"] <= 100, (pid, b)
    for pid in ("blush_lines_L", "blush_lines_R"):
        b = parts[pid]["bounds"]
        assert b["w"] <= 80 and b["h"] <= 40, (pid, b)
    hat = parts["hat"]
    assert hat["zIndex"] == 44 and hat["visible"] is True
    assert parts["hair_bangs"]["zIndex"] < hat["zIndex"] < parts["brow_L"]["zIndex"]
    assert (hat["bounds"]["x"], hat["bounds"]["y"]) == (43, 13)


def test_remaining_parts_zorder():
    rig = json.loads((PACK / "rig.json").read_text(encoding="utf-8"))
    parts = {p["id"]: p for p in rig["parts"]}
    z = {pid: parts[pid]["zIndex"] for pid in parts}
    # 体の後ろ→脚→頭→スカート→横髪→腰リボン→前髪→帽子→リボン
    assert z["hair_back_core"] < z["body_base"] < z["leg_L"] == z["leg_R"]
    assert z["body_base"] < z["skirt_pleated"] < z["hair_side_L"] == z["hair_side_R"]
    assert z["hair_side_L"] < z["waist_ribbon"] < z["hair_bangs"]
    assert z["hat"] < z["hair_side_L_ribbon"] == z["hair_side_R_ribbon"]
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
    # HAIR_SIDE / WAIST_RIBBON は回転根が上端（bbox 中心だと揺れで上端が浮く）
    for pid in ("hair_side_L", "hair_side_R", "hair_side_L_ribbon", "hair_side_R_ribbon", "waist_ribbon"):
        b = parts[pid]["bounds"]
        assert parts[pid]["pivot"] == [b["x"] + b["w"] // 2, b["y"]], pid
