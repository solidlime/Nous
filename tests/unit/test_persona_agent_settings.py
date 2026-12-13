"""GET/PUT /api/agents/{persona}/settings — agent.yaml の読み書き API。"""

from __future__ import annotations

import asyncio
import json
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import yaml
from PIL import Image
from starlette.datastructures import UploadFile

import nous.api.http.routers.persona.persona_agent_settings as persona_agent_settings
from nous.domain.config.agent_yaml import AgentDefinition, agent_yaml_path, save_agent_yaml

if TYPE_CHECKING:
    from pathlib import Path


class _Req:
    """ハンドラが触る範囲だけを持つ Request 代用（path_params / query_params / headers / json）。"""

    def __init__(self, persona: str, body: Any = None, files: dict[str, Any] | None = None) -> None:
        self.path_params = {"persona": persona}
        self.query_params: dict[str, str] = {}
        self.headers: dict[str, str] = {}
        self._body = body
        self._files = files or {}

    async def json(self) -> Any:
        return self._body

    async def form(self) -> dict[str, Any]:
        return self._files


def _setup(tmp_path: Path, monkeypatch, personas: tuple[str, ...] = ("herta",)) -> Path:
    data_root = tmp_path / "data"
    for name in personas:
        db = data_root / "persona" / name / "db"
        db.mkdir(parents=True, exist_ok=True)
        (db / "memory.sqlite").write_bytes(b"")
    monkeypatch.setattr(
        persona_agent_settings,
        "get_settings",
        lambda: SimpleNamespace(data_root=str(data_root), persona_dir=str(data_root / "persona")),
    )
    return data_root


def _body(resp) -> dict:
    return json.loads(bytes(resp.body))


def _get(persona: str, monkeypatch, tmp_path: Path, personas=("herta",)) -> tuple[int, dict]:
    _setup(tmp_path, monkeypatch, personas)
    resp = asyncio.run(persona_agent_settings.get_agent_settings(cast("Any", _Req(persona))))
    return resp.status_code, _body(resp)


def _put(persona: str, body: Any, monkeypatch, tmp_path: Path, personas=("herta",)) -> tuple[int, dict]:
    _setup(tmp_path, monkeypatch, personas)
    resp = asyncio.run(persona_agent_settings.put_agent_settings(cast("Any", _Req(persona, body))))
    return resp.status_code, _body(resp)


def test_get_without_yaml_returns_defaults(monkeypatch, tmp_path):
    status, payload = _get("herta", monkeypatch, tmp_path)
    assert status == 200
    assert payload == {
        "id": "herta",
        "name": "",
        "role": "",
        "system_prompt": "",
        "model": "",
        "enabled_skills": [],
        "disabled_tools": [],
        "face": "",
    }


def test_get_returns_yaml_contents(monkeypatch, tmp_path):
    data_root = _setup(tmp_path, monkeypatch)
    save_agent_yaml(
        data_root,
        AgentDefinition(
            id="herta",
            name="Herta",
            role="観測者",
            system_prompt="sp",
            model="litellm/Fixer",
            enabled_skills=["wiki"],
            disabled_tools=["bash"],
        ),
    )
    status, payload = _get("herta", monkeypatch, tmp_path)
    assert status == 200
    assert payload["role"] == "観測者"
    assert payload["system_prompt"] == "sp"
    assert payload["model"] == "litellm/Fixer"
    assert payload["enabled_skills"] == ["wiki"]
    assert payload["disabled_tools"] == ["bash"]


def test_get_unknown_persona_is_404(monkeypatch, tmp_path):
    status, payload = _get("ghost", monkeypatch, tmp_path)
    assert status == 404
    assert payload["ok"] is False


def test_put_partial_update_keeps_other_keys_and_writes_backup(monkeypatch, tmp_path):
    data_root = _setup(tmp_path, monkeypatch)
    path = agent_yaml_path(data_root, "herta")
    path.parent.mkdir(parents=True)
    path.write_text(
        yaml.safe_dump({"id": "herta", "name": "Herta", "role": "old", "system_prompt": "keep me"}),
        encoding="utf-8",
    )
    status, payload = _put("herta", {"role": "new"}, monkeypatch, tmp_path)
    assert status == 200
    assert payload["saved"] is True
    assert payload["settings"]["role"] == "new"
    assert payload["settings"]["system_prompt"] == "keep me"
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["name"] == "Herta"
    assert saved["id"] == "herta"
    backup = path.with_name(path.name + ".bak")
    assert backup.exists()
    assert yaml.safe_load(backup.read_text(encoding="utf-8"))["role"] == "old"


def test_put_keeps_unknown_keys(monkeypatch, tmp_path):
    data_root = _setup(tmp_path, monkeypatch)
    path = agent_yaml_path(data_root, "herta")
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump({"id": "herta", "role": "old", "future_key": {"nested": 1}}), encoding="utf-8")
    status, _ = _put("herta", {"role": "new"}, monkeypatch, tmp_path)
    assert status == 200
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["future_key"] == {"nested": 1}
    assert saved["role"] == "new"


def test_put_creates_yaml_when_missing(monkeypatch, tmp_path):
    status, payload = _put("herta", {"system_prompt": "hello"}, monkeypatch, tmp_path)
    assert status == 200
    assert payload["settings"]["system_prompt"] == "hello"
    assert payload["settings"]["id"] == "herta"


def test_put_invalid_type_is_400_and_leaves_file_untouched(monkeypatch, tmp_path):
    data_root = _setup(tmp_path, monkeypatch)
    path = agent_yaml_path(data_root, "herta")
    path.parent.mkdir(parents=True)
    original = yaml.safe_dump({"id": "herta", "enabled_skills": ["wiki"]})
    path.write_text(original, encoding="utf-8")
    status, payload = _put("herta", {"enabled_skills": "wiki"}, monkeypatch, tmp_path)
    assert status == 400
    assert payload["ok"] is False
    assert path.read_text(encoding="utf-8") == original


def test_put_unknown_persona_is_404(monkeypatch, tmp_path):
    status, payload = _put("ghost", {"role": "x"}, monkeypatch, tmp_path)
    assert status == 404
    assert payload["ok"] is False


def test_put_face_is_saved_and_returned(monkeypatch, tmp_path):
    """キャラチップ（顔）は agent.yaml の列として保存され、GET で返る。"""
    data_root = _setup(tmp_path, monkeypatch)
    status, payload = _put("herta", {"face": "doll-011"}, monkeypatch, tmp_path)
    assert status == 200
    assert payload["settings"]["face"] == "doll-011"
    saved = yaml.safe_load(agent_yaml_path(data_root, "herta").read_text(encoding="utf-8"))
    assert saved["face"] == "doll-011"


def test_put_unknown_face_is_400_and_leaves_file_untouched(monkeypatch, tmp_path):
    """assets/char-*.webp に無い顔は 400（404 の画像を踏ませない）。"""
    data_root = _setup(tmp_path, monkeypatch)
    path = agent_yaml_path(data_root, "herta")
    status, payload = _put("herta", {"face": "no-such-face"}, monkeypatch, tmp_path)
    assert status == 400
    assert payload["ok"] is False
    assert not path.exists()


def test_put_empty_face_means_auto(monkeypatch, tmp_path):
    """空は「自動割り当て」。検証に落とさず、そのまま保存できる。"""
    status, payload = _put("herta", {"face": ""}, monkeypatch, tmp_path)
    assert status == 200
    assert payload["settings"]["face"] == ""


# ---- POST /api/agents/{persona}/face-upload ----


def _png(size: tuple[int, int] = (40, 20)) -> bytes:
    buf = BytesIO()
    Image.new("RGBA", size, (200, 30, 60, 128)).save(buf, format="PNG")
    return buf.getvalue()


def _upload(
    persona: str, raw: bytes, monkeypatch, tmp_path: Path, filename: str = "chip.png"
) -> tuple[int, dict, Path]:
    """アップロード先は tmp。実 assets を汚さずに書ける/書けないを切り替える。"""
    _setup(tmp_path, monkeypatch)
    assets = tmp_path / "assets"
    monkeypatch.setattr(persona_agent_settings, "_ASSETS_DIR", assets)
    req = _Req(persona, files={"file": UploadFile(filename=filename, file=BytesIO(raw))})
    resp = asyncio.run(persona_agent_settings.upload_face(cast("Any", req)))
    return resp.status_code, _body(resp), assets


def test_face_upload_saves_webp_and_sets_face(monkeypatch, tmp_path):
    data_root = tmp_path / "data"
    monkeypatch.setattr(
        persona_agent_settings,
        "get_settings",
        lambda: SimpleNamespace(data_root=str(data_root), persona_dir=str(data_root / "persona")),
    )
    (data_root / "persona" / "herta" / "db").mkdir(parents=True)
    (data_root / "persona" / "herta" / "db" / "memory.sqlite").write_bytes(b"")
    assets = tmp_path / "assets"
    monkeypatch.setattr(persona_agent_settings, "_ASSETS_DIR", assets)
    resp = asyncio.run(
        persona_agent_settings.upload_face(
            cast("Any", _Req("herta", files={"file": UploadFile(filename="chip.png", file=BytesIO(_png()))}))
        )
    )
    assert resp.status_code == 200
    payload = _body(resp)
    face = payload["face"]
    assert face.startswith("up-herta-")
    assert payload["settings"]["face"] == face
    written = assets / f"char-{face}.webp"
    assert written.is_file()
    with Image.open(written) as img:
        assert img.format == "WEBP"
        assert max(img.size) <= 512
    saved = yaml.safe_load(agent_yaml_path(data_root, "herta").read_text(encoding="utf-8"))
    assert saved["face"] == face


def test_face_upload_shrinks_to_512(monkeypatch, tmp_path):
    """長辺 512px を超える画像は縮む（レイアウトを崩さない）。"""
    status, payload, assets = _upload("herta", _png((1024, 700)), monkeypatch, tmp_path)
    assert status == 200
    with Image.open(assets / f"char-{payload['face']}.webp") as img:
        assert img.size == (512, 350)


def test_face_upload_broken_bytes_is_415(monkeypatch, tmp_path):
    status, payload, assets = _upload("herta", b"not an image", monkeypatch, tmp_path)
    assert status == 415
    assert payload["ok"] is False
    assert not assets.exists() or not list(assets.glob("*.webp"))


def test_face_upload_empty_is_400(monkeypatch, tmp_path):
    status, payload, _ = _upload("herta", b"", monkeypatch, tmp_path)
    assert status == 400
    assert payload["ok"] is False


def test_face_upload_too_large_is_413(monkeypatch, tmp_path):
    status, payload, _ = _upload("herta", b"x" * (5 * 1024 * 1024 + 1), monkeypatch, tmp_path)
    assert status == 413
    assert payload["ok"] is False


def test_face_upload_unknown_persona_is_404(monkeypatch, tmp_path):
    status, payload, _ = _upload("ghost", _png(), monkeypatch, tmp_path)
    assert status == 404
    assert payload["ok"] is False


def test_face_upload_unwritable_assets_is_500(monkeypatch, tmp_path):
    """書けない環境は黙って成功にしない（理由を返す）。"""
    _setup(tmp_path, monkeypatch)
    blocker = tmp_path / "blocked"
    blocker.write_text("not a dir", encoding="utf-8")
    monkeypatch.setattr(persona_agent_settings, "_ASSETS_DIR", blocker / "assets")
    resp = asyncio.run(
        persona_agent_settings.upload_face(
            cast("Any", _Req("herta", files={"file": UploadFile(filename="chip.png", file=BytesIO(_png()))}))
        )
    )
    assert resp.status_code == 500
    assert _body(resp)["ok"] is False
