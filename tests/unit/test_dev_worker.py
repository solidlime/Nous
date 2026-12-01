"""nous.services.dev_worker の unit テスト（本物の git を使う。docker は触らない）。

git を偽装しない: update-ref / write-tree / worktree add の挙動差は偽装した git では
見えない（契約 plans/2026-12-01-s6-4-dev-worker-approval.md の D1〜D4）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from nous.services import dev_worker as dw
from nous.services import shared_sandbox as ss
from nous.services.orchestrator import OrchestratorLedger

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(shutil.which("git") is None, reason="git が無い環境では実行しない"),
]

PERSONA = "herta"
PROJECT = "demo"


class Env:
    """一時 DATA_ROOT に本物のリポジトリ・台帳・共有領域を用意した状態。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = dw.project_dir(PROJECT)
        self.ledger = OrchestratorLedger(root / "runtime" / "orchestrator.sqlite")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    root = tmp_path / "data"
    monkeypatch.setenv("NOUS_DATA_ROOT", str(root))
    monkeypatch.setenv("SANDBOX_SHARED_GID", "2000")
    ss._ensure_layout()
    state = Env(root)
    # start_task は設定の data_root ではなく一時台帳を見る。
    monkeypatch.setattr(dw, "get_ledger", lambda: state.ledger)
    state.repo.mkdir(parents=True)
    _git(state.repo, "init", "-b", "main")
    (state.repo / "README.md").write_text("initial\\n", encoding="utf-8")
    _git(state.repo, "add", "-A")
    _commit(state.repo, "init")
    return state


def _git(cwd: Path, *args: str) -> str:
    # worktree は actor 所有なので、root の git は safe.directory を要求する（本番と同じ）。
    proc = subprocess.run(["git", "-c", f"safe.directory={cwd}", *args], cwd=str(cwd), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _commit(cwd: Path, message: str) -> None:
    _git(cwd, "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", message)


def _head(cwd: Path) -> str:
    return _git(cwd, "rev-parse", "HEAD")


def _worktree(env: Env, job_id: str) -> Path:
    task = job_id.rsplit(":", 1)[-1]
    return env.root / "shared" / "workspace" / "worktrees" / f"{task}-{PERSONA}"


def test_start_task_creates_worktree_and_job(env: Env) -> None:
    out = dw.start_task(PERSONA, PROJECT, "README に1行足す")

    worktree = _worktree(env, out["job_id"])
    assert out["lease_resource"] == dw.WORKER_RESOURCE
    assert out["job_id"].startswith(f"dev:{PROJECT}:")
    assert out["worktree"] == str(worktree)
    assert (worktree / "README.md").is_file()
    # jj が使える環境では workspace の HEAD は detached（jj が管理する）ので、
    # task/ ブランチの検証は git 経路のときだけ。ここは jj の有無に依存させない。
    if not out["use_jj"]:
        assert _git(worktree, "rev-parse", "--abbrev-ref", "HEAD") == (f"task/{out['job_id'].rsplit(':', 1)[-1]}")

    job = env.ledger.job(out["job_id"])
    assert job is not None
    assert (job["kind"], job["status"], job["owner_id"]) == ("dev", "pending", PERSONA)
    assert job["target_ref"] == str(worktree)
    assert (dw.artifacts_root() / "dev" / f"{out['job_id']}.json").is_file()


def test_start_task_creates_the_layout_it_needs(env: Env) -> None:
    """一度も sandbox を起こしていないデータ root でも worktree を作れること。

    ``worktrees/`` を作るのは ``_ensure_layout`` で、以前は sandbox コンテナを
    起こすときしか呼ばれなかった。実 HTTP で依頼を投げたら ``jj workspace add`` が
    “Cannot access …: No such file or directory” で落ちたのがこれ。
    """
    worktrees = env.root / "shared" / "workspace" / "worktrees"
    shutil.rmtree(worktrees)
    assert not worktrees.exists()

    out = dw.start_task(PERSONA, PROJECT, "layout を作りながら worktree を張る")

    assert (worktrees / Path(out["worktree"]).name / "README.md").is_file()
    assert worktrees.is_dir()
    # 契約の mode（setgid）。ワーカーの group が揃わないと編集できない。
    assert worktrees.stat().st_mode & 0o2000, "setgid が落ちている"
    # sticky: 親への書込で他人の worktree を **削除** されないため（G7 / #196）。
    assert worktrees.stat().st_mode & 0o1000, "sticky が落ちている"


def test_worktree_is_not_writable_by_other_actors(env: Env) -> None:
    """作った worktree に group の書き込み権を残さない（G7 / #196 の実測穴）。

    2775 のままだと同じ group の別 actor が隣の worktree に追記できた（実測: 両方向とも成功）。
    親の setgid で group は揃うが、mode が 2775 なら group 書込が通る。
    """
    out = dw.start_task(PERSONA, PROJECT, "worktree の mode を測る")
    worktree = Path(out["worktree"])

    for path in (worktree, *worktree.rglob("*")):
        if path.is_symlink():
            continue
        assert not path.stat().st_mode & 0o070, f"group 書き込みが残っている: {path} ({oct(path.stat().st_mode)})"
    # 自分（actor）は読めること。全部 0600 に締めては作業ができない。
    assert worktree.stat().st_mode & 0o700 == 0o700


def test_worktree_symlink_does_not_chown_the_target(env: Env, tmp_path_factory: pytest.TempPathFactory) -> None:
    """正本に入った symlink を actors の物にしない（外のファイルを巻き込まない）。

    ``os.chown``/``os.chmod`` は既定でリンク先を変える。worktree を再帰的に actor へ
    渡すとき、``/etc/shadow`` を指すリンクがあるとリンク先の所有者が変わる。
    """
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"  # pytest が作る = root 所有
    outside.write_text("x", encoding="utf-8")
    before = outside.stat()

    (env.repo / "link").symlink_to(outside)
    _git(env.repo, "add", "-A")
    _commit(env.repo, "link")

    out = dw.start_task(PERSONA, PROJECT, "symlink を踏む")
    del out
    after = outside.stat()
    assert (after.st_uid, after.st_gid, after.st_mode) == (before.st_uid, before.st_gid, before.st_mode)


def test_start_task_is_busy_while_worker_lease_is_held(env: Env) -> None:
    dw.start_task(PERSONA, PROJECT, "1本目")
    with pytest.raises(dw.WorkerBusy):
        dw.start_task(PERSONA, PROJECT, "2本目")


def test_collect_diff_fixes_hashes_and_restores_worktree(env: Env) -> None:
    base = _head(env.repo)
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    worktree = _worktree(env, out["job_id"])
    (worktree / "new.txt").write_text("hello\\n", encoding="utf-8")
    (worktree / "README.md").write_text("changed\\n", encoding="utf-8")

    diff = dw.collect_diff(out["job_id"])

    assert diff["base_commit"] == base
    assert len(diff["diff_hash"]) == 64
    assert "new.txt" in diff["summary"]
    patch = dw.artifacts_root() / diff["patch_ref"]
    assert patch.is_file()
    assert "diff --git" in patch.read_text(encoding="utf-8")
    # tree_hash は本当に git の木であること（apply した木との照合は merge 側）。
    assert _git(env.repo, "cat-file", "-t", diff["tree_hash"]) == "tree"
    # worktree は元に戻っている（次のタスクに変更を漏らさない）。
    assert not (worktree / "new.txt").exists()
    assert (worktree / "README.md").read_text(encoding="utf-8") == "initial\\n"
    assert _git(worktree, "status", "--porcelain") == ""


def _approval(job_id: str, diff: dict) -> dict:
    return {"approval_id": f"ap-{job_id}", "job_id": job_id, "project": PROJECT, **diff}


def _diff_with_new_file(env: Env) -> tuple[str, dict]:
    out = dw.start_task(PERSONA, PROJECT, "ファイルを足す")
    (_worktree(env, out["job_id"]) / "new.txt").write_text("hello\\n", encoding="utf-8")
    return out["job_id"], dw.collect_diff(out["job_id"])


def test_merge_advances_branch(env: Env) -> None:
    base = _head(env.repo)
    job_id, diff = _diff_with_new_file(env)

    result = dw.merge(_approval(job_id, diff), diff["diff_hash"])

    assert result["commit"] != base
    assert _head(env.repo) == result["commit"]
    assert (env.repo / "new.txt").read_text(encoding="utf-8") == "hello\\n"
    assert _git(env.repo, "status", "--porcelain") == ""


def test_merge_rejects_mismatched_diff_hash(env: Env) -> None:
    job_id, diff = _diff_with_new_file(env)
    base = _head(env.repo)

    with pytest.raises(dw.GitFailed, match="hash mismatch"):
        dw.merge(_approval(job_id, diff), "0" * 64)
    assert _head(env.repo) == base
    assert not (env.repo / "new.txt").exists()


def test_merge_rejects_moved_base(env: Env) -> None:
    job_id, diff = _diff_with_new_file(env)
    # 承認待ちの間に正本が進んだ（rebase せず拒否する）。
    (env.repo / "README.md").write_text("moved on\\n", encoding="utf-8")
    _git(env.repo, "add", "-A")
    _commit(env.repo, "moved")
    moved = _head(env.repo)

    with pytest.raises(dw.GitFailed, match="base moved"):
        dw.merge(_approval(job_id, diff), diff["diff_hash"])
    assert _head(env.repo) == moved


def test_merge_stops_when_verify_fails(env: Env) -> None:
    (env.repo / ".nous").mkdir()
    (env.repo / ".nous" / "verify.sh").write_text("exit 1\\n", encoding="utf-8")
    _git(env.repo, "add", "-A")
    _commit(env.repo, "verify")
    base = _head(env.repo)
    job_id, diff = _diff_with_new_file(env)

    with pytest.raises(dw.VerificationFailed):
        dw.merge(_approval(job_id, diff), diff["diff_hash"])
    assert _head(env.repo) == base
    assert not (env.repo / "new.txt").exists()
    # 検証用の一時 worktree だけを片付ける（タスクの worktree は契約どおり残す）。
    listed = _git(env.repo, "worktree", "list", "--porcelain").splitlines()
    paths = [line.removeprefix("worktree ") for line in listed if line.startswith("worktree ")]
    assert sorted(paths) == sorted([str(env.repo), str(_worktree(env, job_id))])


def test_run_worker_releases_lease_on_failure(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    out = dw.start_task(PERSONA, PROJECT, "落ちるタスク")

    def boom(*_args: object, **_kwargs: object) -> dict:
        raise RuntimeError("pi が落ちた")

    monkeypatch.setattr(dw, "_run_turn", boom)
    with pytest.raises(RuntimeError):
        dw.run_worker({"job_id": out["job_id"], "owner_id": PERSONA})

    # lease が解放されているので次のタスクを受けられる（同時1の枠が開く）。
    second = dw.start_task(PERSONA, PROJECT, "次のタスク")
    assert second["job_id"] != out["job_id"]


def test_run_worker_reacquires_lease_on_retry(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """1周目が失敗して lease を解放したあとの2周目も、同時1を守ったまま走る。"""
    out = dw.start_task(PERSONA, PROJECT, "落ちるタスク")

    def boom(*_args: object, **_kwargs: object) -> dict:
        raise RuntimeError("pi が落ちた")

    monkeypatch.setattr(dw, "_run_turn", boom)
    with pytest.raises(RuntimeError):
        dw.run_worker({"job_id": out["job_id"], "owner_id": PERSONA})

    # 別のタスクが worker:dev を握った。再試行は黙って走らず WorkerBusy で止まる。
    other = dw.start_task(PERSONA, PROJECT, "別のタスク")
    with pytest.raises(dw.WorkerBusy):
        dw.run_worker({"job_id": out["job_id"], "owner_id": PERSONA})
    assert other["job_id"] != out["job_id"]


def test_init_project_creates_repo_with_initial_commit(env: Env) -> None:
    """空 repo を作らない。``git worktree add`` も ``jj workspace add`` も commit を
    要求するので、commit 無しで作ると start_task が必ず落ちる。"""
    out = dw.init_project("fresh")

    repo = env.root / "shared" / "workspace" / "projects" / "fresh"
    assert out == {"project": "fresh", "path": str(repo), "created": True}
    assert (repo / "README.md").is_file()
    assert len(_head(repo)) == 40

    # 冪等: 2回目は作らない（既存 repo を壊さない）。
    head = _head(repo)
    again = dw.init_project("fresh")
    assert again["created"] is False
    assert _head(repo) == head


def test_init_project_rejects_bad_name(env: Env) -> None:
    with pytest.raises(ValueError):
        dw.init_project("../escape")


def test_list_projects_shows_only_repos(env: Env) -> None:
    (env.root / "shared" / "workspace" / "projects" / "not-a-repo").mkdir(parents=True)

    names = [item["project"] for item in dw.list_projects()]

    assert PROJECT in names
    assert "not-a-repo" not in names
    item = next(i for i in dw.list_projects() if i["project"] == PROJECT)
    assert item["head"] == _head(env.repo)


def test_init_project_needs_no_global_git_identity(env: Env, monkeypatch) -> None:
    """イメージには git の global 設定が無い。作者を固定していないと
    ``Author identity unknown`` で init_project が必ず落ちる（実機で踏んだ）。"""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    out = dw.init_project("noidentity")

    assert out["created"] is True
    assert len(_head(env.root / "shared" / "workspace" / "projects" / "noidentity")) == 40
