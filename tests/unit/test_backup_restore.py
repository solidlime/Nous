"""scripts/backup_restore.py のバックアップ→検証→復元とポータブルエクスポート。

ネットワーク（Qdrant）は使わない。整合性の担保はファイル層と SQLite の
backup API / integrity_check で検証する。
"""

from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.wiki.store import WikiStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script():
    spec = importlib.util.spec_from_file_location("backup_restore", REPO_ROOT / "scripts" / "backup_restore.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def data_root(tmp_path) -> Path:
    root = tmp_path / "data"
    conn = SQLiteConnection(data_dir=str(root / "persona"), persona="herta")
    conn.initialize_schema()
    conn.get_memory_db().execute(
        "INSERT INTO memories (key, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
        ("k1", "hello", "2026-01-01T00:00:00+09:00", "2026-01-01T00:00:00+09:00"),
    )
    conn.close()
    WikiStore(root, "herta").write_page("topics/nous", "Nous 概要", "本文")
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "config_overrides.json").write_text(
        json.dumps({"general": {"api_key": "sk-secret", "log_level": "INFO"}}), encoding="utf-8"
    )
    return root


def test_backup_verify_restore_roundtrip(tmp_path, data_root):
    br = _load_script()
    out = tmp_path / "backups"
    assert br.main(["backup", "--data-root", str(data_root), "--out", str(out), "--no-qdrant"]) == 0
    backup = next(out.glob("nous-backup-*"))
    assert br.main(["verify", "--backup", str(backup)]) == 0

    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sqlite"]["herta/db/memory.sqlite"]["rows"]["memories"] == 1
    assert manifest["sqlite"]["herta/db/memory.sqlite"]["integrity"] == "ok"
    assert manifest["wiki"]["herta"]["pages"] == 1
    assert manifest["contains_secrets"] is True

    # 改竄すると verify は落ちる（復元側も止まる）
    (backup / "wiki" / "herta" / "topics" / "nous.md").write_text("tampered", encoding="utf-8")
    assert br.main(["verify", "--backup", str(backup)]) == 1

    # 元の内容に戻して復元
    br_main_backup = backup
    assert br.main(["backup", "--data-root", str(data_root), "--out", str(tmp_path / "b2"), "--no-qdrant"]) == 0
    fresh = next((tmp_path / "b2").glob("nous-backup-*"))
    assert br_main_backup != fresh

    target = tmp_path / "restored"
    (target / "persona" / "herta").mkdir(parents=True)
    assert br.main(["restore", "--backup", str(fresh), "--data-root", str(target)]) == 0

    conn = SQLiteConnection(data_dir=str(target / "persona"), persona="herta")
    try:
        rows = conn.get_memory_db().execute("SELECT content FROM memories").fetchall()
    finally:
        conn.close()
    assert [r[0] for r in rows] == ["hello"]
    assert (target / "persona" / "herta" / "wiki" / "topics" / "nous.md").is_file()

    # 既存データがある状態の復元は --force 無しでは拒否し、--force では退避する
    assert br.main(["restore", "--backup", str(fresh), "--data-root", str(target)]) == 1
    assert br.main(["restore", "--backup", str(fresh), "--data-root", str(target), "--force"]) == 0
    assert list((target / "persona" / "herta").glob("_pre_restore_*/db/memory.sqlite"))


def test_portable_export_redacts_secrets(tmp_path, data_root):
    br = _load_script()
    out = tmp_path / "portable.zip"
    assert br.main(["export", "--data-root", str(data_root), "--out", str(out)]) == 0

    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        config = json.loads(zf.read("config/config_overrides.redacted.json"))

    assert manifest["format"] == "nous-portable/1"
    assert manifest["personas"]["herta"]["wiki_pages"] == 1
    assert manifest["personas"]["herta"]["memories"] == 1
    assert "wiki/herta/topics/nous.md" in names
    assert "memories/herta.jsonl" in names
    assert not any(n.startswith("qdrant/") for n in names)
    assert config["general"]["api_key"] == "***redacted***"
    assert config["general"]["log_level"] == "INFO"


def _make_backup(br, data_root: Path, tmp_path: Path) -> Path:
    out = tmp_path / "backups"
    assert br.main(["backup", "--data-root", str(data_root), "--out", str(out), "--no-qdrant"]) == 0
    return next(out.glob("nous-backup-*"))


@pytest.mark.parametrize("mutation", ["abs_sqlite", "dotdot_sqlite", "bad_persona_wiki"])
def test_traversal_manifest_rejected(tmp_path, data_root, mutation):
    br = _load_script()
    backup = _make_backup(br, data_root, tmp_path)
    mpath = backup / "manifest.json"
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    if mutation == "abs_sqlite":
        manifest["sqlite"]["/etc/passwd"] = manifest["sqlite"].pop("herta/db/memory.sqlite")
    elif mutation == "dotdot_sqlite":
        manifest["sqlite"]["../escape/db/memory.sqlite"] = manifest["sqlite"].pop("herta/db/memory.sqlite")
    else:
        manifest["wiki"]["../evil"] = manifest["wiki"].pop("herta")
    mpath.write_text(json.dumps(manifest), encoding="utf-8")

    assert br.main(["verify", "--backup", str(backup)]) == 1
    target = tmp_path / f"restored-{mutation}"
    assert (
        br.main(["restore", "--backup", str(backup), "--data-root", str(target), "--force", "--allow-unverified"]) == 1
    )
    assert not (tmp_path / "escape").exists()
    assert not (tmp_path / "evil").exists()


def test_tampered_backup_needs_allow_unverified(tmp_path, data_root):
    br = _load_script()
    backup = _make_backup(br, data_root, tmp_path)
    target = tmp_path / "target"
    assert br.main(["restore", "--backup", str(backup), "--data-root", str(target)]) == 0

    (backup / "wiki" / "herta" / "topics" / "nous.md").write_text("tampered", encoding="utf-8")
    # --force は「既存データの上書き」専用。検証 NG のままでは強行しない
    assert br.main(["restore", "--backup", str(backup), "--data-root", str(target), "--force"]) == 1
    assert (
        br.main(["restore", "--backup", str(backup), "--data-root", str(target), "--force", "--allow-unverified"]) == 0
    )


def test_backup_dir_and_config_permissions(tmp_path, data_root):
    br = _load_script()
    backup = _make_backup(br, data_root, tmp_path)
    assert backup.stat().st_mode & 0o777 == 0o700
    cfg = backup / "config" / "config_overrides.json"
    assert cfg.stat().st_mode & 0o777 == 0o600

    target = tmp_path / "target-perm"
    assert br.main(["restore", "--backup", str(backup), "--data-root", str(target), "--with-config"]) == 0
    restored = target / "config" / "config_overrides.json"
    assert restored.stat().st_mode & 0o777 == 0o600


def test_redact_authorization_bearer_and_cookie():
    br = _load_script()
    payload = {
        "headers": {"Authorization": "Bearer sk-secret", "X-Trace": "Bearer sk-other"},
        "cookie": "session=abc",
        "list": ["Bearer sk-list"],
        "keep": "plain",
    }
    out = br.redact(payload)
    assert out["headers"]["Authorization"] == "***redacted***"
    assert out["headers"]["X-Trace"] == "***redacted***"
    assert out["cookie"] == "***redacted***"
    assert out["list"] == ["***redacted***"]
    assert out["keep"] == "plain"
