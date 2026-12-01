"""jj を正本にしたときの dev_worker（カード #190 / plans/2026-12-01-s6-4-jj-adoption.md）。

jj が無い環境（開発機・CI の大半）では skip する。既存の test_dev_worker.py が git 経路を
担保しているので、ここは「jj がある環境で VCS を差し替えても承認機構の契約が崩れない」
ことだけを見る。

本物の jj を使う。偽装しない——``jj diff`` の木と git 配管の木が一致するかは、
偽装したら確かめようがない（それがこの層の唯一の前提だから）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from nous.services import dev_worker as dw
from nous.services import shared_sandbox as ss
from nous.services.orchestrator import OrchestratorLedger


def _git_version() -> tuple[int, ...]:
    """git の版。jj 0.46+ の ``workspace add`` は 2.42 以上の git を要求する。"""
    try:
        raw = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return (0,)
    digits = "".join(ch if ch.isdigit() or ch == "." else " " for ch in raw).split()
    for token in digits:
        if token and token[0].isdigit():
            return tuple(int(part) for part in token.split(".") if part.isdigit())
    return (0,)


_JJ_MIN_GIT = (2, 42, 0)


pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(shutil.which("git") is None, reason="git が無い環境では実行しない"),
    pytest.mark.skipif(shutil.which("jj") is None, reason="jj が無い環境では実行しない"),
    pytest.mark.skipif(
        _git_version() < _JJ_MIN_GIT,
        reason=f"jj workspace add は git >= 2.42 を要求する（実測: {_git_version()}）",
    ),
]

PERSONA = "herta"
PROJECT = "demo"


def _sh(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", f"safe.directory={cwd}", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _jj(cwd: Path, *args: str) -> str:
    return dw._jj(*args, cwd=cwd).strip()


class Env:
    def __init__(self) -> None:
        self.repo = dw.project_dir(PROJECT)
        self.ledger = OrchestratorLedger(dw.shared_root().parent / "runtime" / "orchestrator.sqlite")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    root = tmp_path / "data"
    monkeypatch.setenv("NOUS_DATA_ROOT", str(root))
    monkeypatch.setenv("SANDBOX_SHARED_GID", "2000")
    ss._ensure_layout()
    state = Env()
    monkeypatch.setattr(dw, "get_ledger", lambda: state.ledger)
    state.repo.mkdir(parents=True)
    _sh(state.repo, "init", "-b", "main")
    (state.repo / "README.md").write_text("initial\n", encoding="utf-8")
    _sh(state.repo, "add", "-A")
    _sh(
        state.repo,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "init",
    )
    return state


def _worktree(job_id: str) -> Path:
    return dw.worktree_dir(job_id.rsplit(":", 1)[-1], PERSONA)


def test_start_task_colocates_and_creates_jj_workspace(env: Env) -> None:
    out = dw.start_task(PERSONA, PROJECT, "README に1行足す")

    assert (env.repo / ".jj").is_dir(), "正本 repo が colocate になっていない"
    worktree = _worktree(out["job_id"])
    assert (worktree / ".jj").is_dir(), "workspace に .jj が無い"
    # jj workspace add は git worktree も張る（colocate）。ワーカーが git を叩いても壊れない。
    assert (worktree / ".git").exists()
    assert (worktree / "README.md").is_file()

    state = dw._read_state(out["job_id"])
    assert state["use_jj"] is True
    # base は @- （土台の親）。git の HEAD ではない。
    assert state["base_commit"] == _jj(env.repo, "log", "--no-graph", "-r", "@-", "-T", "commit_id")


def test_collect_diff_uses_jj_and_restores(env: Env) -> None:
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    worktree = _worktree(out["job_id"])
    (worktree / "new.txt").write_text("hello\n", encoding="utf-8")
    (worktree / "README.md").write_text("changed\n", encoding="utf-8")

    diff = dw.collect_diff(out["job_id"])

    assert "new.txt" in diff["summary"]
    patch = (dw.artifacts_root() / diff["patch_ref"]).read_text(encoding="utf-8")
    assert "diff --git" in patch
    assert "+hello" in patch

    # tree_hash は jj の @ の木。jj は index を持たないので git の write-tree では取れない。
    assert _sh(worktree, "cat-file", "-t", diff["tree_hash"]) == "tree"

    # jj restore は新規ファイルも消す（git の reset+clean 相当が 1 語で済む）。
    assert not (worktree / "new.txt").exists()
    assert (worktree / "README.md").read_text(encoding="utf-8") == "initial\n"
    assert _jj(worktree, "log", "--no-graph", "-r", "@", "-T", "empty").strip() == "true"


def test_collect_diff_restores_after_worker_commits(env: Env) -> None:
    """ワーカーが ``jj new`` / ``jj commit`` した後でも土台へ戻ること。

    戻しを「引数なしの restore（@ を @- へ）」で書いていたとき、ワーカーが作業コミットを
    切っていると "Nothing changed." のまま作業が残り、**次のタスクが前のタスクの
    作業を引き継いでしまう**。実機で踏んだ。
    """
    out = dw.start_task(PERSONA, PROJECT, "コミットしてしまうワーカー")
    worktree = _worktree(out["job_id"])
    (worktree / "new.txt").write_text("hello\n", encoding="utf-8")
    _jj(worktree, "commit", "-m", "worker did commit")
    assert _jj(worktree, "log", "--no-graph", "-r", "@", "-T", "empty").strip() == "true"

    diff = dw.collect_diff(out["job_id"])

    # コミット済みの作業も diff に入る（--from base --to @）。
    assert "new.txt" in diff["summary"]
    # 作業コピーは土台の内容へ戻る（コミットごと捨てる）。
    assert not (worktree / "new.txt").exists()
    assert (worktree / "README.md").read_text(encoding="utf-8") == "initial\n"
    assert _jj(worktree, "diff", "--from", diff["base_commit"], "--to", "@") == ""


def test_tree_hash_matches_git_plumbing(env: Env) -> None:
    """jj の diff を git 配管で当てた木が、jj の @ の木と一致すること。

    これが崩れたら承認機構の二重照合（diff_hash + tree_hash）が嘘になる。
    """
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    worktree = _worktree(out["job_id"])
    (worktree / "new.txt").write_text("hello\n", encoding="utf-8")
    (worktree / "sub").mkdir()
    (worktree / "sub" / "deep.txt").write_text("deep\n", encoding="utf-8")

    diff = dw.collect_diff(out["job_id"])
    patch_path = dw.artifacts_root() / diff["patch_ref"]

    # 正本 repo の index を汚さずに、base へ当てた木を作る（merge と同じ手順）。
    import tempfile

    with tempfile.TemporaryDirectory(prefix="nous-check-") as tmp:
        index_file = str(Path(tmp) / "index")
        envvars = {"GIT_INDEX_FILE": index_file}
        dw._git("read-tree", diff["base_commit"], cwd=env.repo, env=envvars)
        dw._git("apply", "--cached", str(patch_path), cwd=env.repo, env=envvars)
        tree = dw._git("write-tree", cwd=env.repo, env=envvars).strip()

    assert tree == diff["tree_hash"], "jj の木と git 配管の木がずれた（二重照合が壊れる）"


def test_merge_lands_and_jj_follows(env: Env) -> None:
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    worktree = _worktree(out["job_id"])
    (worktree / "new.txt").write_text("hello\n", encoding="utf-8")
    diff = dw.collect_diff(out["job_id"])
    approval = {"approval_id": "ap-1", "job_id": out["job_id"], "project": PROJECT, **diff}

    result = dw.merge(approval, diff["diff_hash"])

    # 着地した commit が正本の HEAD で、ファイルが実際に現れている。
    assert _sh(env.repo, "rev-parse", "HEAD") == result["commit"]
    assert (env.repo / "new.txt").read_text(encoding="utf-8") == "hello\n"
    # jj は git の ref 移動を import して追従する（作業コピーは汚れない）。
    assert _jj(env.repo, "log", "--no-graph", "-r", "@-", "-T", "commit_id") == result["commit"]
    assert _jj(env.repo, "log", "--no-graph", "-r", "@", "-T", "empty").strip() == "true"


def test_merge_rejects_moved_base_on_jj(env: Env) -> None:
    """base が動いたら拒否する。jj の作業コピーが HEAD を進めただけでは拒否しない。"""
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    worktree = _worktree(out["job_id"])
    (worktree / "new.txt").write_text("hello\n", encoding="utf-8")
    diff = dw.collect_diff(out["job_id"])
    approval = {"approval_id": "ap-1", "job_id": out["job_id"], "project": PROJECT, **diff}

    # 正本の土台を進める（別のタスクが着地した状況）。
    _sh(env.repo, "checkout", "-f", "main")
    (env.repo / "other.txt").write_text("other\n", encoding="utf-8")
    _sh(env.repo, "add", "-A")
    _sh(
        env.repo,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "other task",
    )

    with pytest.raises(dw.GitFailed, match="base moved"):
        dw.merge(approval, diff["diff_hash"])


def test_merge_rejects_wrong_hash_on_jj(env: Env) -> None:
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    worktree = _worktree(out["job_id"])
    (worktree / "new.txt").write_text("hello\n", encoding="utf-8")
    diff = dw.collect_diff(out["job_id"])
    approval = {"approval_id": "ap-1", "job_id": out["job_id"], "project": PROJECT, **diff}

    with pytest.raises(dw.GitFailed, match="hash mismatch"):
        dw.merge(approval, "0" * 64)
