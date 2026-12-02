"""S6-4 開発ワーカーの git 操作層（カード #190）。契約は plans/2026-12-01-s6-4-dev-worker-approval.md の D1〜D4。

git を叩くのはここだけ。ワーカー（Pi）は自分の worktree を編集するだけで、add / diff の
固定 / merge は manager 側（このモジュール）が行う（D2）。正本の書き換えは merge の 1 箇所
だけで、そこは diff_hash と tree_hash の二重照合を通る（D3）。

lease は共有 sandbox のもの（worker:dev は同時1）を使う。新しい予算機構・lease 機構は
作らない（D5）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nous.infrastructure.logging.structured import get_logger
from nous.services import sandbox_manager as sm
from nous.services import shared_sandbox as ss
from nous.services.orchestrator import get_ledger

if TYPE_CHECKING:
    from collections.abc import Sequence

    from nous.application.chat.pi_rpc_bridge import PiRpcConfig

logger = get_logger(__name__)

#: 開発ワーカーは同時1（計画書 12.5.3 の初期値）。lease はこのキーで直列化する。
WORKER_RESOURCE = "worker:dev"
LEASE_TTL_SECONDS = 1800.0
VERIFY_SCRIPT = ".nous/verify.sh"
GIT_TIMEOUT_SECONDS = 120.0
VERIFY_TIMEOUT_SECONDS = 600.0
#: commit の作者。リポジトリ設定に依存させない（正本の config を書き換えない）。
_COMMITTER = ("-c", "user.name=nous-manager", "-c", "user.email=nous@localhost")


class WorkerBusy(RuntimeError):  # noqa: N818 — 名前は実装契約が正本
    """worker:dev（または worktree）の lease が取れない。"""


class VerificationFailed(RuntimeError):  # noqa: N818 — 同上
    """merge 前の検証（.nous/verify.sh）が非0。"""


class GitFailed(RuntimeError):  # noqa: N818 — 同上
    """git コマンドが期待外の終了をした（base が動いた・hash 不一致を含む）。"""


# ---------------------------------------------------------------- 場所
def shared_root() -> Path:
    """共有 sandbox の共有領域。nous からは bind mount 越しに同じパスで見える。"""
    return ss._layout_root() / "shared"


def artifacts_root() -> Path:
    return shared_root() / "artifacts"


def project_dir(project: str) -> Path:
    return shared_root() / "workspace" / "projects" / project


def worktree_dir(task: str, actor: str) -> Path:
    """worktrees はプロジェクト横断の置き場（<task>-<actor> で一意）。"""
    return shared_root() / "workspace" / "worktrees" / f"{task}-{actor}"


# ---------------------------------------------------------------- 公開
def projects_root() -> Path:
    return shared_root() / "workspace" / "projects"


def list_projects() -> list[dict[str, Any]]:
    """正本のリポジトリを並べる。ワーカーは「既に git repo の project」しか扱えない。"""
    root = projects_root()
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(root.iterdir()):
        if not (path / ".git").exists():
            continue
        try:
            head = _git("rev-parse", "HEAD", cwd=path).strip()
        except GitFailed:
            head = ""  # commit がまだ無い（git init 直後）
        out.append({"project": path.name, "path": str(path), "head": head, "jj": (path / ".jj").is_dir()})
    return out


def init_project(project: str) -> dict[str, Any]:
    """正本の repo を 1 本作る（既にあればそのまま返す）。

    ``git worktree add`` も ``jj workspace add`` も commit のある repo を要求するので、
    空の repo を作らずに README 1 行の初回 commit まで済ませる（利用者が最初の1歩で
    詰まらないように）。作者は ``_COMMITTER`` で固定する。
    """
    project = _project(project)
    repo = project_dir(project)
    if (repo / ".git").exists():
        return {"project": project, "path": str(repo), "created": False}
    repo.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", "-b", "main", cwd=repo)
    (repo / "README.md").write_text(f"# {project}\n", encoding="utf-8")
    _git("add", "-A", cwd=repo)
    # 作者を固定する。イメージには git の global 設定が無く、素の commit は
    # "Author identity unknown" で必ず落ちる（実機で踏んだ）。
    _git(*_COMMITTER, "commit", "-q", "-m", "init", cwd=repo)
    return {"project": project, "path": str(repo), "created": True}


def start_task(persona: str, project: str, instruction: str) -> dict[str, Any]:
    """依頼から worktree を作り、kind="dev" のジョブを積む（D2 の前半）。

    worktree の作成は **nous（manager 側）の権限で行う**。projects/<p>/.git はワーカーに
    は書けない（2750）ので、actor 権限では git worktree add が通らない。作成後に
    worktree だけを actor の所有へ渡し、以降の編集はワーカーが行う。
    """
    actor = _actor(persona)
    project = _project(project)
    repo = project_dir(project)
    if not (repo / ".git").exists():
        raise GitFailed(f"git リポジトリではない: {repo}")
    if not instruction.strip():
        raise ValueError("instruction が空")

    # worktrees/ が無いと ``jj workspace add`` は「Cannot access …: No such file or
    # directory」で落ちる。layout を作るのは sandbox コンテナを起こしたときだけなので、
    # 一度も sandbox を踏んでいないデータ root ではここが空のままだった（実 HTTP で発見）。
    # ``_ensure_layout`` は冪等で契約の mode（worktrees は 2775 = setgid）を揃える。
    ss._ensure_layout()

    held: list[dict[str, Any]] = []
    try:
        held.append(_lease(WORKER_RESOURCE, actor))
        task = uuid.uuid4().hex[:12]
        job_id = f"dev:{project}:{task}"
        held.append(_lease(f"worktree:{task}", actor))
        use_jj = ensure_jj(repo)
        worktree = worktree_dir(task, actor)
        # base は正本 repo の HEAD。jj の colocate workspace は正本の HEAD を
        # 動かさない（実測: workspace add 後も作業後も同じ）。だから git の HEAD が
        # そのまま「土台」になる。
        base_commit = _git("rev-parse", "HEAD", cwd=repo).strip()
        if use_jj:
            # jj は workspace を repo の操作ログに載せる。git の worktree も同時に張られる
            # （colocate）ので、ワーカーが git を叩いても壊れない（実測）。
            _jj(
                "workspace",
                "add",
                str(worktree),
                "--name",
                f"{task}-{actor}",
                cwd=repo,
            )
        else:
            _git("worktree", "add", str(worktree), "-b", f"task/{task}", cwd=repo)
        _hand_to_actor(worktree, actor)
    except BaseException:
        for item in held:
            _release(item)
        raise

    # 状態ファイルとジョブは lease が揃ってから書く（積んでから失敗すると、指示の無い
    # ジョブが台帳に残って永久に拾えない）。
    _write_state(
        job_id,
        {
            "job_id": job_id,
            "project": project,
            "task": task,
            "persona": actor,
            "worktree": str(worktree),
            "base_commit": base_commit,
            "use_jj": use_jj,
            "instruction": instruction,
            "leases": [str(item["lease_id"]) for item in held],
        },
    )
    get_ledger().add_job(job_id, "dev", actor, target_ref=str(worktree), next_run_at=_now())
    return {"job_id": job_id, "worktree": str(worktree), "lease_resource": WORKER_RESOURCE, "use_jj": use_jj}


def collect_diff(job_id: str) -> dict[str, Any]:
    """作業コピーの変更を固定した unified diff にする（D2 の後半）。

    patch を取ったら作業コピーを土台へ戻す（次のタスクが同じ worktree を使わないように。
    worktree 自体は残す）。

    jj のときは ``jj diff`` で取り、``jj restore`` で戻す。**diff の木は git 配管で
    組み立てた木と完全一致する**ことを実測済みなので、``tree_hash`` の二重照合はそのまま
    成立する（plans/2026-12-01-s6-4-jj-adoption.md）。
    """
    state = _read_state(job_id)
    worktree = Path(str(state["worktree"]))
    base_commit = str(state["base_commit"])
    use_jj = bool(state.get("use_jj"))
    if use_jj:
        # diff を先に取る。--from base --to @ なら、ワーカーが ``jj new`` を身に
        # 作業コミットを切っていても両方入る（実測）。
        patch = _jj_raw(("diff", "--from", base_commit, "--to", "@", "--git"), worktree)
        summary = _jj("diff", "--from", base_commit, "--to", "@", "--stat", cwd=worktree).strip()
        # 木は @ から直接取る（jj は index を持たない）。
        at = _jj("log", "--no-graph", "-r", "@", "-T", "commit_id", cwd=worktree).strip()
        tree_hash = _git("rev-parse", f"{at}^{{tree}}", cwd=worktree).strip()
        # 戻し先は base を明示する。引数なしの restore は「@ を @- へ」なので、
        # ワーカーが ``jj new`` で作業コミットを切っていると何も戻らない（実測:
        # "Nothing changed." のまま diff が残った）。
        _jj("restore", "--from", base_commit, "--to", "@", cwd=worktree)
    else:
        _git("add", "-A", cwd=worktree)
        summary = _git("diff", "--cached", "--stat", cwd=worktree).strip()
        patch = _git_raw("diff", "--cached", "--no-color", "--no-ext-diff", cwd=worktree)
        tree_hash = _git("write-tree", cwd=worktree).strip()
        # reset --hard だけでは add した新規ファイルが untracked で残る（元に戻らない）。
        _git("reset", "--hard", base_commit, cwd=worktree)
        _git("clean", "-fd", cwd=worktree)
    diff_hash = hashlib.sha256(patch).hexdigest()
    patch_ref = f"approvals/{job_id}.patch"
    _write_bytes(artifacts_root() / patch_ref, patch)
    return {
        "base_commit": base_commit,
        "diff_hash": diff_hash,
        "tree_hash": tree_hash,
        "patch_ref": patch_ref,
        "summary": summary[:2000],
    }


def merge(approval: dict[str, Any], diff_hash: str) -> dict[str, Any]:
    """承認済みの diff を正本へ着地させる（D3）。戻り値は {"commit": <sha>}。

    base が動いていたら rebase せずに拒否する（人間に返す）。hash は呼び出し側でも
    検査するが、ここでも止める（二重の防波堤）。
    """
    repo = project_dir(_project(str(approval["project"])))
    base_commit = str(approval["base_commit"])
    # 正本 repo の HEAD が土台。jj の colocate でも workspace の作業は正本の HEAD を
    # 動かさない（実測）ので、git と jj で同じ判定が使える。
    if _git("rev-parse", "HEAD", cwd=repo).strip() != base_commit:
        raise GitFailed("base moved")
    if str(approval["diff_hash"]) != diff_hash:
        raise GitFailed("hash mismatch")
    patch_path = _patch_path(str(approval["patch_ref"]))
    branch = _git("symbolic-ref", "--short", "HEAD", cwd=repo).strip()

    with tempfile.TemporaryDirectory(prefix="nous-index-") as tmp:
        index_env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _git("read-tree", base_commit, cwd=repo, env=index_env)
        _git("apply", "--cached", str(patch_path), cwd=repo, env=index_env)
        tree = _git("write-tree", cwd=repo, env=index_env).strip()
    if tree != str(approval["tree_hash"]):
        # 「承認後に中身が変われば失効」の 2 つ目の判定（D3 の 3）。
        raise GitFailed("tree mismatch")

    commit = _git(
        *_COMMITTER,
        "commit-tree",
        tree,
        "-p",
        base_commit,
        "-m",
        _commit_message(approval),
        cwd=repo,
    ).strip()
    _verify(repo, commit)
    # ここまで ref は動かさない。検証が落ちたら HEAD は base のまま（D4）。
    _git("update-ref", f"refs/heads/{branch}", commit, base_commit, cwd=repo)
    _git("checkout", "-f", branch, cwd=repo)
    return {"commit": commit}


def run_worker(job: dict[str, Any]) -> dict[str, Any]:
    """kind="dev" の1回。Pi を1ターン走らせ、diff を固定して承認キューへ積む。

    lease は例外が出ても finally で必ず解放する（解放漏れは同時1の枠を永久に塞ぐ）。
    """
    job_id = str(job["job_id"])
    state = _read_state(job_id)
    try:
        _ensure_leases(state)
        turn = _run_turn(state, str(job.get("owner_id") or state["persona"]))
        if turn["error"]:
            return {"action": "worker_failed", "error": turn["error"][:500]}
        diff = collect_diff(job_id)
        if not diff["summary"]:
            return {"action": "no_diff", "job_id": job_id}
        approval_id = _request_approval(state, diff)
        if approval_id is None:
            return {"action": "approval_failed", "job_id": job_id}
        return {
            "action": "diff_ready",
            "job_id": job_id,
            "approval_id": approval_id,
            "diff_hash": diff["diff_hash"],
        }
    finally:
        for lease_id in state.get("leases") or []:
            _release({"lease_id": lease_id})


def _ensure_leases(state: dict[str, Any]) -> None:
    """走る前に lease を確かめ、失効・解放済みなら取り直す。

    1周目が失敗すると finally が lease を返す。再試行の2周目を lease 無しで走らせると
    同時1（計画書 12.5.3）が黙って破れるので、ここで取り直す。取れなければ WorkerBusy。
    """
    actor = str(state["persona"])
    held = [str(item) for item in state.get("leases") or []]
    if held and all(ss._active_lease(lease_id, actor)[0] is None for lease_id in held):
        return
    for lease_id in held:
        _release({"lease_id": lease_id})
    fresh: list[str] = []
    try:
        fresh.append(str(_lease(WORKER_RESOURCE, actor)["lease_id"]))
        fresh.append(str(_lease(f"worktree:{state['task']}", actor)["lease_id"]))
    except BaseException:
        for lease_id in fresh:
            _release({"lease_id": lease_id})
        raise
    state["leases"] = fresh
    _write_state(str(state["job_id"]), state)


# ---------------------------------------------------------------- git
def _run(
    args: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    merged = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if env:
        merged.update(env)
    # worktree は actor の所有（_hand_to_actor）なので、root で走る manager の git は
    # dubious ownership で止まる。信頼するのは**この cwd だけ**（* で全体を緩めない）。
    trusted = ["-c", f"safe.directory={cwd}"]
    try:
        return subprocess.run(
            ["git", *trusted, *args],
            cwd=str(cwd),
            env=merged,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitFailed(f"git {args[0]}: {exc}") from exc


def _git(*args: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    return _checked(args, cwd, env).decode("utf-8", "replace")


def _git_raw(*args: str, cwd: Path, env: dict[str, str] | None = None) -> bytes:
    return _checked(args, cwd, env)


def _checked(args: Sequence[str], cwd: Path, env: dict[str, str] | None) -> bytes:
    proc = _run(args, cwd, env)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()[:500]
        raise GitFailed(f"git {args[0]}: {detail}")
    return proc.stdout


# ---------------------------------------------------------------- jj（VCS の正本）
def jj_available() -> bool:
    """jj が使えるか。無い環境（開発機・CI）では git 経路へ退避する。

    **git の版も見る**。jj 0.47 は git >= 2.42 を要求し、古いと ``jj workspace add`` が
    ``Git does not recognize required option: orphan`` で落ちる。jj だけ入っていて git が
    古い開発機（ホストは git 2.39.5）で全タスクが失敗するのを実測したので、両方を満たす
    ときだけ jj を使う。
    """
    if shutil.which("jj") is None:
        return False
    try:
        out = _checked(("--version",), Path.cwd(), None).decode("utf-8", "replace")
    except (GitFailed, OSError):
        return False
    m = re.search(r"(\d+)\.(\d+)", out)
    if m is None:
        return False
    return (int(m.group(1)), int(m.group(2))) >= JJ_MIN_GIT


JJ_MIN_GIT = (2, 42)


def _jj_env(cwd: Path) -> dict[str, str]:
    """manager が叩くときの jj 環境。

    正本の config を書き換えないため、``JJ_CONFIG`` を一時ファイルへ向け、作者を固定
    する（git 側の ``_COMMITTER`` と同じ思想）。``JJ_OP_HOSTNAME``/``JJ_OP_USERNAME``
    も固定する——操作ログにコンテナのホスト名が混ざると、監査のときに意味が変わる。

    ``git safe.directory`` は渡さない。actor 所有の worktree を root で触る場面を
    実測したが、jj は ``.git`` を自前で読むので git の dubious ownership 判定に当たら
    ない（jj が git を起こすのは ``git init``/``git worktree add`` で、どちらも
    正本 repo の中＝manager の所有）。jj の config に無い鍵を渡しても無言で無視される
    ため、効かない保険を書くと「守っている」という嘘だけが残る。
    """
    cfg = Path(tempfile.gettempdir()) / "nous-jj-config.toml"
    if not cfg.exists():
        cfg.write_text(
            'user.name = "nous-manager"\nuser.email = "nous@localhost"\n',
            encoding="utf-8",
        )
    merged = {
        "JJ_CONFIG": str(cfg),
        "JJ_OP_HOSTNAME": "nous-manager",
        "JJ_OP_USERNAME": "nous-manager",
    }
    return merged


def _jj(*args: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    return _jj_raw(args, cwd, env).decode("utf-8", "replace")


def _jj_raw(args: Sequence[str], cwd: Path, env: dict[str, str] | None = None) -> bytes:
    merged = dict(os.environ, **_jj_env(cwd))
    if env:
        merged.update(env)
    # cwd で repo を決める（``--repository`` は付けない）。付けると ``jj git init`` が
    # 「jj repo が無い」で落ちる——init の対象はまだ jj repo ではないから。
    try:
        proc = subprocess.run(
            ["jj", *args],
            cwd=str(cwd),
            env=merged,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitFailed(f"jj {args[0]}: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()[:500]
        raise GitFailed(f"jj {args[0]}: {detail}")
    return proc.stdout


def ensure_jj(repo: Path) -> bool:
    """正本 repo を jj の colocate にする（幂等）。戻り値は「jj が使える状態か」。

    既存の repo を壊さないことを最優先する。``.jj`` が既にあれば何もしない。jj 自体が
    無い環境では False を返し、呼び元は git 経路へ退避する（開発機と CI を壊さない）。
    """
    if not jj_available():
        return False
    if (repo / ".jj").is_dir():
        return True
    _jj("git", "init", "--colocate", cwd=repo)
    return True


def _patch_path(patch_ref: str) -> Path:
    """patch_ref を解決する。artifacts からの相対（既定）と絶対の両方を受ける。"""
    path = Path(patch_ref)
    if not path.is_absolute():
        path = artifacts_root() / path
    if not path.is_file():
        raise GitFailed(f"patch が無い: {path}")
    return path


def _verify(repo: Path, commit: str) -> None:
    """.nous/verify.sh があれば、**着地させる木**で実行する（D4）。

    ワーカーの worktree ではなく commit を detach した一時 worktree で回すので、検証に
    落ちたら ref は動かない。スクリプトが無ければ何もしない（プロジェクト次第で pytest
    を勝手に叩くと、時間だけ食って意味の無い赤が出る）。
    """
    if not (repo / VERIFY_SCRIPT).is_file():
        return
    tmp = Path(tempfile.mkdtemp(prefix="nous-verify-"))
    tree = tmp / "wt"
    try:
        _git("worktree", "add", "--detach", str(tree), commit, cwd=repo)
        try:
            proc = subprocess.run(
                ["sh", str(tree / VERIFY_SCRIPT)],
                cwd=str(tree),
                capture_output=True,
                text=True,
                timeout=VERIFY_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise VerificationFailed(f"verify を実行できない: {exc}") from exc
        if proc.returncode != 0:
            raise VerificationFailed(f"verify exit={proc.returncode}: {proc.stderr.strip()[:500]}")
    finally:
        if tree.exists():
            _run(("worktree", "remove", "--force", str(tree)), repo)
        shutil.rmtree(tmp, ignore_errors=True)


def _commit_message(approval: dict[str, Any]) -> str:
    label = approval.get("approval_id") or approval.get("job_id") or "unknown"
    summary = str(approval.get("summary") or "").strip().splitlines()
    head = summary[0][:100] if summary else "dev worker patch"
    return f"{label}: {head}"


# ---------------------------------------------------------------- lease / 状態
def _actor(raw: str) -> str:
    if not sm.PERSONA_RE.fullmatch(raw or ""):
        raise ValueError(f"invalid actor: {raw!r}")
    return raw


def _project(raw: str) -> str:
    if not sm.PERSONA_RE.fullmatch(raw or ""):
        raise ValueError(f"invalid project: {raw!r}")
    return raw


def _lease(resource_key: str, actor: str) -> dict[str, Any]:
    held = ss._acquire(resource_key, actor, LEASE_TTL_SECONDS)
    if held.get("status") != "ok":
        raise WorkerBusy(f"{resource_key} is held by {held.get('held_by')} until {held.get('expires_at')}")
    return held


def _release(lease: dict[str, Any] | None) -> None:
    lease_id = str((lease or {}).get("lease_id") or "")
    if lease_id:
        ss._release(lease_id)


def _state_path(job_id: str) -> Path:
    return artifacts_root() / "dev" / f"{job_id}.json"


def _read_state(job_id: str) -> dict[str, Any]:
    """artifacts/dev/<job_id>.json。lease・指示本文・base_commit を1ファイルに持つ。

    台帳の列を増やさない（jobs は全 kind 共有で、dev 専用の列を足すと嘘になる）。
    """
    path = _state_path(job_id)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GitFailed(f"dev の状態ファイルが読めない: {path}: {exc}") from exc
    if not isinstance(raw, dict) or not raw.get("worktree"):
        raise GitFailed(f"dev の状態ファイルが壊れている: {path}")
    return raw


def _write_state(job_id: str, state: dict[str, Any]) -> None:
    _write_bytes(_state_path(job_id), (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _write_bytes(path: Path, data: bytes) -> None:
    """tmp + replace で書く（途中で落ちても半端な patch を承認させない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


def _hand_to_actor(worktree: Path, actor: str) -> None:
    """worktree を actor だけのものにする（G7 / カード #196）。

    所有を渡すだけでは足りない。親が 2775（group 書込可）のままだと同じ group の
    別 actor が隣の worktree へ書けることを実測した（herta が doll03 の worktree に
    追記して成功、その逆も成功）。だから **mode も 0700 に固める**。

    worktree の外（worktrees/ 自体）は sticky にしてあり、他人の worktree を
    丸ごと消すのは防ぐ（``_LAYOUT`` を参照）。
    """
    try:
        uid, gid = ss._uid(actor), ss._gid()
        for path in (worktree, *worktree.rglob("*")):
            # symlink は辿らない。os.chown/os.chmod は既定でリンク先を変えるので、
            # 正本に入った symlink（/etc/shadow 等を指すもの）を actor の物にしてしまう。
            # リンク自体の所有者だけ変え、リンク先には触らない。
            if path.is_symlink():
                os.lchown(path, uid, gid)
                continue
            # chown は root でなければ失敗する（GitHub runner・開発機）。そこで抜けると
            # **chmod が巻き添えになり group 書込が残る**——非特権環境ほど穴が空く、
            # という最悪の形だった（CI が先に検知）。chmod は必ず通す。
            with contextlib.suppress(OSError):
                os.chown(path, uid, gid)
            # git の作業コピーはディレクトリもファイルも actor 以外に渡さない。
            # 実行ビットは元の値を保つ（.sh 等を殺さない）。
            mode = path.stat().st_mode & 0o777
            os.chmod(path, mode & ~0o077)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("worktree を actor に渡せない（root 以外で実行している）: %s", exc)


def _now():
    from nous.domain.shared.time_utils import get_now

    return get_now()


# ---------------------------------------------------------------- ワーカーの1ターン
def _run_turn(state: dict[str, Any], persona: str) -> dict[str, Any]:
    """Pi を worktree を cwd にして1ターン走らせる（D2 のワーカー側）。

    指示本文は状態ファイルから読む（jobs の列に本文を混ぜない）。

    **G7（カード #196）**: nous は root で動くが、ワーカーの pi は actor の uid へ
    降下させて起こす。降下しないとワーカーが root のまま正本 projects/<p> を
    書けてしまい、「ワーカーは正本に書けない」が権限で成立しない（実測）。
    """
    import asyncio

    from nous.application.chat.pi_rpc_bridge import PiRpcConfig
    from nous.services import worker_privilege as wp

    config = replace(
        PiRpcConfig.from_env(),
        cwd=str(state["worktree"]),
        # ワーカーに Nous の鍵を渡さない（計画書 11 章「開発ワーカーには Nous への経路も
        # 鍵も渡さない」）。_child_env は RCM から鍵を拾って無条件に入れるので、
        # env_extra で空に上書きする（env_extra は最後に適用される）。
        #
        # 承認ゲートは切る（#204）。ワーカーは人間と対話していないので、対話の
        # 承認が必ず timeout して全ツールが拒否される。このターンの危険は後段の
        # #190 の diff 承認キュー（人間が diff を見て許可する）が受ける。
        env_extra={
            "NOUS_API_KEY": "",
            "NOUS_PLUGIN__API_KEY": "",
            "NOUS_APPROVAL_GATE": "off",
        },
    )
    uid = wp.actor_uid(persona)
    if uid is not None and wp.drop_enabled():
        prepared = wp.prepare_actor_dir(persona, uid)
        if prepared is None:
            return {"text": "", "error": "ワーカーの権限降下を準備できなかった（HOME/鍵）"}
        home, agent_dir = prepared
        config = replace(
            config,
            agent_dir=agent_dir,
            env_extra={
                "NOUS_API_KEY": "",
                "NOUS_PLUGIN__API_KEY": "",
                "NOUS_APPROVAL_GATE": "off",
                "HOME": home,
                "PI_CODING_AGENT_DIR": agent_dir,
            },
            wrap_argv=lambda argv: wp.wrap_argv(uid, argv),
        )
    try:
        return asyncio.run(_turn_once(config, persona, str(state["instruction"])))
    finally:
        # 鍵の複製を残さない。直列実行なので次のターンで作り直せる。
        if uid is not None and wp.drop_enabled():
            wp.cleanup_actor_dir(persona)


async def _turn_once(config: PiRpcConfig, persona: str, instruction: str) -> dict[str, Any]:
    from nous.application.chat.pi_rpc_bridge import PiRpcBridge

    bridge = PiRpcBridge(config)
    sink: list[str] = []
    error: str | None = None
    try:
        async for sse in bridge.stream_turn(persona, instruction, text_sink=sink):
            payload = _sse_payload(sse)
            if payload.get("type") == "error":
                error = str(payload.get("message") or "worker error")
    finally:
        await bridge.stop(persona)
    return {"text": "".join(sink), "error": error}


def _sse_payload(sse: str) -> dict[str, Any]:
    if not sse.startswith("data: "):
        return {}
    try:
        payload = json.loads(sse.removeprefix("data: "))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _request_approval(state: dict[str, Any], diff: dict[str, Any]) -> str | None:
    """承認キューへ積む。approvals は並行実装なので、無くてもここで止まらない。"""
    # 静的な import にしない: 相手のモジュールが未着地の間、import 時点で落ちてしまう
    # （並行実装中の一時状態で nous 全体を壊さない）。
    try:
        import importlib

        service_cls = importlib.import_module("nous.services.approvals").ApprovalService
        approval_id = service_cls().request(
            job_id=str(state["job_id"]),
            project=str(state["project"]),
            base_commit=str(diff["base_commit"]),
            diff_hash=str(diff["diff_hash"]),
            tree_hash=str(diff["tree_hash"]),
            patch_ref=str(diff["patch_ref"]),
            summary=str(diff["summary"]),
        )
    except (ImportError, AttributeError):
        logger.warning("approvals 未実装のため承認キューへ積めない job=%s", state["job_id"])
        return None
    except TypeError:
        # 相手側の署名がまだ違う。取りこぼしは警告に残す（diff は artifacts に在る）。
        logger.warning("approvals.request の署名が違う job=%s", state["job_id"], exc_info=True)
        return None
    return str(approval_id) if approval_id else None
