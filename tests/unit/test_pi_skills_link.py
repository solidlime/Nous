"""#225: nous のスキルを Pi のネイティブ機構に渡す。

Pi は ``agentDir/skills`` と ``cwd/.pi/skills`` の ``SKILL.md`` を読み、
``name`` と ``description`` をシステムプロンプトに載せる
（``pi-coding-agent/dist/core/skills.d.ts`` の ``loadSkills``）。nous の
スキルは同じ形式なので、変換せずディレクトリを指すだけでよい。

ここでは「指せているか」だけを見る。実際に読めるかは別（実測で確認済み:
7本がプロンプトに載った）。
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from nous.application.chat.pi_rpc_bridge import PiRpcBridge, PiRpcConfig


@pytest.fixture
def bridge(tmp_path):
    return PiRpcBridge(PiRpcConfig(agent_dir=str(tmp_path / "agent")))


def test_links_global_skills_when_persona_has_none(bridge, tmp_path) -> None:
    """ペルソナ固有が無ければグローバルを見せる。"""
    data_root = tmp_path / "data"
    (data_root / "skills" / "alpha").mkdir(parents=True)
    (data_root / "skills" / "alpha" / "SKILL.md").write_text("---\nname: alpha\n---\n本文\n")
    settings = type("S", (), {"data_root": str(data_root), "skills_dir": str(data_root / "skills")})()

    with patch("nous.config.settings.get_settings", return_value=settings):
        agent_dir = bridge._persona_agent_dir("herta")

    link = os.path.join(agent_dir, "skills")
    assert os.path.islink(link), "skills がリンクになっていない"
    assert os.path.realpath(link) == os.path.realpath(data_root / "skills")
    assert os.path.isfile(os.path.join(link, "alpha", "SKILL.md"))


def test_persona_skills_win_over_global(bridge, tmp_path) -> None:
    """ペルソナ固有があればそちら（nous の検索順と同じ）。"""
    data_root = tmp_path / "data"
    (data_root / "skills" / "global_one").mkdir(parents=True)
    persona_skills = data_root / "persona" / "herta" / "skills"
    (persona_skills / "own").mkdir(parents=True)
    settings = type("S", (), {"data_root": str(data_root), "skills_dir": str(data_root / "skills")})()

    with patch("nous.config.settings.get_settings", return_value=settings):
        agent_dir = bridge._persona_agent_dir("herta")

    assert os.path.realpath(os.path.join(agent_dir, "skills")) == os.path.realpath(persona_skills)


def test_relinks_when_the_target_moves(bridge, tmp_path) -> None:
    """データ根が変わったら張り直す（古いリンクを掴んだままにしない）。"""
    old = tmp_path / "old_skills"
    old.mkdir()
    new = tmp_path / "new_skills"
    new.mkdir()

    per_persona = tmp_path / "agent" / "herta"
    per_persona.mkdir(parents=True)
    os.symlink(old, per_persona / "skills", target_is_directory=True)

    settings = type("S", (), {"data_root": str(tmp_path), "skills_dir": str(new)})()
    with patch("nous.config.settings.get_settings", return_value=settings):
        bridge._link_skills(str(per_persona), "herta")

    assert os.path.realpath(per_persona / "skills") == os.path.realpath(new)


def test_does_not_replace_a_real_directory(bridge, tmp_path) -> None:
    """人が置いた実体ディレクトリは消さない（リンクだけを張り直す）。"""
    real = tmp_path / "agent" / "herta" / "skills"
    real.mkdir(parents=True)
    (real / "keep.txt").write_text("x")

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    settings = type("S", (), {"data_root": str(tmp_path), "skills_dir": str(skills_dir)})()

    with patch("nous.config.settings.get_settings", return_value=settings):
        bridge._link_skills(str(tmp_path / "agent" / "herta"), "herta")

    assert not os.path.islink(real)
    assert (real / "keep.txt").exists()


def test_missing_skills_dir_is_not_fatal(bridge, tmp_path) -> None:
    """スキルが無くても人格と道具の設定は壊さない（ただし無言にしない）。"""
    settings = type("S", (), {"data_root": str(tmp_path), "skills_dir": str(tmp_path / "nope")})()
    with patch("nous.config.settings.get_settings", return_value=settings):
        bridge._link_skills(str(tmp_path), "herta")
    assert not os.path.lexists(os.path.join(str(tmp_path), "skills"))
