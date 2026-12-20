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
        "eye_R_sclera",
        "eye_L_sclera",
        "eye_R_closed",
        "eye_L_closed",
        "eye_R_starry",
        "eye_L_starry",
        "mouth_closed",
        "mouth_cavity",
        "mouth_pout",
        "blush_L",
        "blush_R",
    }
    assert expected == ids
    for part in rig["parts"]:
        assert (PACK / part["src"]).is_file(), part["src"]
        b = part["bounds"]
        assert b["x"] >= 0 and b["y"] >= 0
        assert b["x"] + b["w"] <= rig["canvasWidth"] and b["y"] + b["h"] <= rig["canvasHeight"]


def test_regeneration_is_deterministic(tmp_path):
    mod = _load_generator()
    mod._build(mod.SRC_PARTS, tmp_path)
    for f in sorted(PACK.rglob("*")):
        if not f.is_file() or f.name == "README.md":
            continue
        rel = f.relative_to(PACK)
        assert (tmp_path / rel).read_bytes() == f.read_bytes(), rel
