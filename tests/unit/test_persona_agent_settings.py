"""GET/PUT /api/agents/{persona}/settings — agent.yaml の読み書き API。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import yaml

import nous.api.http.routers.persona.persona_agent_settings as persona_agent_settings
from nous.domain.config.agent_yaml import AgentDefinition, agent_yaml_path, save_agent_yaml

if TYPE_CHECKING:
    from pathlib import Path


class _Req:
    """ハンドラが触る範囲だけを持つ Request 代用（path_params / query_params / headers / json）。"""

    def __init__(self, persona: str, body: Any = None) -> None:
        self.path_params = {"persona": persona}
        self.query_params: dict[str, str] = {}
        self.headers: dict[str, str] = {}
        self._body = body

    async def json(self) -> Any:
        return self._body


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
