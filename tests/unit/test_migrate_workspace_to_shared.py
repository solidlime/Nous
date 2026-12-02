"""scripts/migrate_workspace_to_shared.py の unit テスト（docker も実データも使わない）。

移行の5段階のうち ②apply ③verify ⑤rollback を中心に見る。①backup は
``backup_restore.py`` を呼ぶだけなので、呼び出しの組み立てと失敗時の伝播だけ。
④retire は docker を直接叩くので、``_docker`` を差し替えて「消さずに止める」ことだけ確かめる。
"""

from __future__ import annotations

import importlib.util
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

_SCRIPT = __file__.rsplit("tests/unit/", 1)[0] + "scripts/migrate_workspace_to_shared.py"


@pytest.fixture(scope="module")
def mig():
    spec = importlib.util.spec_from_file_location("migrate_workspace_to_shared", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["migrate_workspace_to_shared"] = module
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_data_root(tmp_path: Path) -> Path:
    """herta と doll01 の旧 workspace を作る。"""
    root = tmp_path / "data"
    _write(root / "persona" / "herta" / "workspace" / "demo" / "README.md", "herta demo\n")
    _write(root / "persona" / "herta" / "workspace" / "demo" / ".git" / "HEAD", "ref: main\n")
    _write(root / "persona" / "doll01" / "workspace" / "blog" / "index.md", "doll blog\n")
    return root


def _apply(mig, root: Path, **kw) -> int:
    return mig.cmd_apply(_Ns(data_root=root, persona=[], dry_run=False, **kw))


class _Ns:
    """argparse の代役（テストで要る項目だけ）。"""

    def __init__(self, **kw: object) -> None:
        self.persona = []
        self.dry_run = False
        self.skip_source_check = False
        self.out = None
        self.__dict__.update(kw)


# --------------------------------------------------------------------- ② apply


def test_apply_copies_including_dotfiles(mig, tmp_path):
    """``.git`` を落とさない。隠しファイルを飛ばすと「件数は合うが中身が別物」になる。"""
    root = _make_data_root(tmp_path)
    assert _apply(mig, root) == 0

    dest = root / "shared" / "workspace" / "projects"
    assert (dest / "demo" / "README.md").read_text(encoding="utf-8") == "herta demo\n"
    assert (dest / "demo" / ".git" / "HEAD").read_text(encoding="utf-8") == "ref: main\n"
    assert (dest / "blog" / "index.md").is_file()


def test_apply_does_not_delete_source(mig, tmp_path):
    """rollback の前提: 写すだけで元を消さない。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    assert (root / "persona" / "herta" / "workspace" / "demo" / "README.md").is_file()


def test_apply_is_idempotent(mig, tmp_path):
    """2回目は中身同一なので飛ばす（journal も増えない）。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    journal = mig.load_journal(root)
    before = len(journal["entries"])

    _apply(mig, root)
    assert len(mig.load_journal(root)["entries"]) == before


def test_apply_prefixes_on_collision(mig, tmp_path):
    """同名で中身が違えば ``<persona>-`` prefix で退避する（計画書 17.3）。"""
    root = _make_data_root(tmp_path)
    # 先に herta 側を移す
    _write(root / "persona" / "herta" / "workspace" / "shared-name" / "f.txt", "herta\n")
    _apply(mig, root)
    # doll01 が同じ名前で違う中身を持つ
    _write(root / "persona" / "doll01" / "workspace" / "shared-name" / "f.txt", "doll\n")
    _apply(mig, root)

    dest = root / "shared" / "workspace" / "projects"
    assert (dest / "shared-name" / "f.txt").read_text(encoding="utf-8") == "herta\n"
    assert (dest / "doll01-shared-name" / "f.txt").read_text(encoding="utf-8") == "doll\n"


def test_apply_dry_run_writes_nothing(mig, tmp_path):
    root = _make_data_root(tmp_path)
    mig.cmd_apply(_Ns(data_root=root, dry_run=True))
    assert not (root / "shared").exists()


# --------------------------------------------------------------------- ③ verify


def test_verify_passes_right_after_apply(mig, tmp_path, capsys):
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    capsys.readouterr()
    assert mig.cmd_verify(_Ns(data_root=root)) == 0
    assert "0 件が不一致" in capsys.readouterr().out


def test_verify_detects_content_change(mig, tmp_path, capsys):
    """1バイトでも変われば落ちる（hash 比較であって件数比較ではない）。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    target = root / "shared" / "workspace" / "projects" / "demo" / "README.md"
    target.write_text("herta DEMO\n", encoding="utf-8")
    capsys.readouterr()

    assert mig.cmd_verify(_Ns(data_root=root)) == 1
    out = capsys.readouterr().out
    assert "changed: 1" in out


def test_verify_detects_deleted_file(mig, tmp_path):
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    (root / "shared" / "workspace" / "projects" / "demo" / "README.md").unlink()
    assert mig.cmd_verify(_Ns(data_root=root, skip_source_check=False)) == 1


def test_verify_reports_missing_source(mig, tmp_path, capsys):
    """移行元が消えていれば rollback できないので落とす。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    (root / "persona" / "herta" / "workspace" / "demo").rename(root / "persona" / "herta" / "workspace" / "demo-gone")
    capsys.readouterr()

    assert mig.cmd_verify(_Ns(data_root=root)) == 1
    assert "移行元が消えている" in capsys.readouterr().out


def test_verify_empty_journal_is_an_error(mig, tmp_path):
    root = _make_data_root(tmp_path)
    with pytest.raises(SystemExit):
        mig.cmd_verify(_Ns(data_root=root))


# --------------------------------------------------------------------- ⑤ rollback


def test_rollback_removes_only_what_apply_created(mig, tmp_path):
    """移行で作ったものだけを消す。移行前から在ったものは残す。"""
    root = _make_data_root(tmp_path)
    dest = root / "shared" / "workspace" / "projects"
    _write(dest / "preexisting" / "keep.txt", "keep\n")

    _apply(mig, root)
    assert (dest / "demo").is_dir()

    assert mig.cmd_rollback(_Ns(data_root=root)) == 0
    assert not (dest / "demo").exists()
    assert not (dest / "blog").exists()
    assert (dest / "preexisting" / "keep.txt").is_file()


def test_rollback_leaves_source_intact(mig, tmp_path):
    """元を消していないので、rollback 後に旧 workspace がそのまま在る。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    mig.cmd_rollback(_Ns(data_root=root))
    assert (root / "persona" / "herta" / "workspace" / "demo" / "README.md").is_file()


def test_rollback_skips_when_content_was_edited_by_hand(mig, tmp_path, capsys):
    """journal と中身が違う宛先は消さない（手で書いたものを巻き込まない）。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    target = root / "shared" / "workspace" / "projects" / "demo" / "README.md"
    target.write_text("手で編集した\n", encoding="utf-8")
    capsys.readouterr()

    mig.cmd_rollback(_Ns(data_root=root))
    assert target.read_text(encoding="utf-8") == "手で編集した\n"
    assert "中身が journal と違う" in capsys.readouterr().out


def test_rollback_dry_run_changes_nothing(mig, tmp_path):
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    mig.cmd_rollback(_Ns(data_root=root, dry_run=True))
    assert (root / "shared" / "workspace" / "projects" / "demo").is_dir()


def test_rollback_empty_journal_is_an_error(mig, tmp_path):
    root = _make_data_root(tmp_path)
    with pytest.raises(SystemExit):
        mig.cmd_rollback(_Ns(data_root=root))


def test_apply_then_verify_then_rollback_then_reapply(mig, tmp_path):
    """5段階の往復。rollback 後に同じ移行をもう一度通せる（journal がリセットされる）。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    assert mig.cmd_verify(_Ns(data_root=root)) == 0
    mig.cmd_rollback(_Ns(data_root=root))
    assert mig.load_journal(root)["entries"] == []

    _apply(mig, root)
    assert mig.cmd_verify(_Ns(data_root=root)) == 0


# --------------------------------------------------------------------- ④ retire


def test_retire_stops_but_never_removes(mig, tmp_path, monkeypatch):
    """旧コンテナは消さない。``docker rm`` を一度も呼ばないことを固定する。"""
    root = _make_data_root(tmp_path)
    _apply(mig, root)

    calls: list[tuple[str, ...]] = []

    class _Ok:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_docker(*args: str, timeout: float = 60.0) -> object:
        del timeout
        calls.append(args)
        return _Ok()

    monkeypatch.setattr(mig, "_docker", fake_docker)
    assert mig.cmd_retire(_Ns(data_root=root)) == 0

    assert ("stop", "doll01-sandbox") in calls
    assert ("stop", "herta-sandbox") in calls
    assert not [c for c in calls if c and c[0] == "rm"], "retire はコンテナを消してはいけない"


def test_retire_dry_run_calls_no_docker(mig, tmp_path, monkeypatch):
    root = _make_data_root(tmp_path)
    _apply(mig, root)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(mig, "_docker", lambda *a, **k: calls.append(a))  # type: ignore[func-returns-value]
    mig.cmd_retire(_Ns(data_root=root, dry_run=True))
    assert calls == []


# --------------------------------------------------------------------- ① backup


def test_backup_delegates_to_backup_restore(mig, tmp_path, monkeypatch):
    """自前で書き直さず、既存スクリプトを呼ぶ（計画書 12.5.3 の「再利用」）。"""
    seen: list[list[str]] = []

    class _Ok:
        returncode = 0

    def fake_run(cmd: list[str], check: bool = False) -> object:
        del check
        seen.append(cmd)
        return _Ok()

    monkeypatch.setattr(mig.subprocess, "run", fake_run)
    out = tmp_path / "backups"
    assert mig.cmd_backup(_Ns(data_root=tmp_path, out=out)) == 0

    assert seen and seen[0][1].endswith("backup_restore.py")
    assert "backup" in seen[0]
    assert str(out) in seen[0]


def test_backup_propagates_failure(mig, tmp_path, monkeypatch):
    class _Bad:
        returncode = 2

    monkeypatch.setattr(mig.subprocess, "run", lambda cmd, check=False: _Bad())
    with pytest.raises(SystemExit):
        mig.cmd_backup(_Ns(data_root=tmp_path, out=tmp_path / "backups"))


# --------------------------------------------------------------------- helpers


def test_tree_manifest_detects_one_byte_change(mig, tmp_path):
    root = tmp_path / "t"
    _write(root / "a.txt", "abc\n")
    before = mig.tree_manifest(root)
    (root / "a.txt").write_text("abd\n", encoding="utf-8")
    assert mig.compare(before, mig.tree_manifest(root))["changed"] == ["a.txt"]
