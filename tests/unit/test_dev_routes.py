"""承認キューの HTTP 口（S6-4 / kanban #190、契約は plans/2026-12-01-s6-4-dev-worker-approval.md）。

``dev_worker``（git を叩く層）は別担当が同時に書いているので、ここでは必ず差し替える。
ルーターが**関数内 import** であることが、そのまま「dev_worker が無くてもアプリが起動する」の検査になる。
"""

from __future__ import annotations

import ast
import json
import pathlib
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from nous.api.http.routers import dev
from nous.services.approvals import ApprovalService
from nous.services.orchestrator import OrchestratorLedger, reset_ledger_cache

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from collections.abc import Iterator


class _WorkerBusy(Exception):  # noqa: N818 — dev_worker 側の契約名に合わせる
    pass


class _VerificationFailed(Exception):  # noqa: N818 — dev_worker 側の契約名に合わせる
    pass


class _GitFailed(Exception):  # noqa: N818 — dev_worker 側の契約名に合わせる
    pass


class _FakeMCP:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Any] = {}

    def custom_route(self, path: str, methods: list[str]):
        def deco(fn):
            for method in methods:
                self.routes[(method, path)] = fn
            return fn

        return deco


def _request(
    body: dict[str, Any] | None = None,
    *,
    path_params: dict[str, str] | None = None,
    query: str = "",
) -> Any:
    from starlette.requests import Request

    payload = json.dumps(body or {}).encode()
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": payload, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/dev",
        "path_params": path_params or {},
        "headers": [],
        "query_string": query.encode(),
    }
    return Request(scope, receive)


@pytest.fixture
def routes() -> dict[tuple[str, str], Any]:
    mcp = _FakeMCP()
    dev.register_dev_routes(mcp)
    return mcp.routes


@pytest.fixture
def ledger(tmp_path, monkeypatch) -> Iterator[OrchestratorLedger]:
    led = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    monkeypatch.setattr("nous.services.orchestrator.get_ledger", lambda *a, **k: led)
    reset_ledger_cache()
    yield led
    reset_ledger_cache()


@pytest.fixture
def worker(monkeypatch) -> SimpleNamespace:
    """``dev_worker`` の代役。署名だけ契約に合わせる（中身は別担当）。"""
    module = SimpleNamespace(
        WorkerBusy=_WorkerBusy,
        VerificationFailed=_VerificationFailed,
        GitFailed=_GitFailed,
        start_task=lambda persona, project, instruction: {
            "job_id": "job-1",
            "worktree": "/workspace/worktrees/job-1",
            "lease_resource": "worker:dev",
        },
        merge=lambda approval, diff_hash: {"commit": "c" * 40},
        list_projects=lambda: [{"project": "nous", "path": "/p/nous"}],
        init_project=lambda name: {"project": name, "created": True},
    )
    monkeypatch.setattr("nous.services.dev_worker", module, raising=False)
    return module


def _approved(ledger: OrchestratorLedger, diff_hash: str = "d" * 64) -> str:
    service = ApprovalService(ledger)
    approval_id = service.request(
        "job-1",
        "nous",
        "a" * 40,
        diff_hash,
        "t" * 40,
        "artifacts/job-1.diff",
        "1行の変更",
    )
    service.decide(approval_id, "allow", "madam")
    return approval_id


def _status(ledger: OrchestratorLedger, approval_id: str) -> str:
    row = ApprovalService(ledger).get(approval_id)
    assert row is not None
    return str(row["status"])


async def test_task_returns_202_with_worktree(routes, ledger, worker):
    resp = await routes[("POST", "/api/dev/task")](
        _request({"persona": "herta", "project": "nous", "instruction": "1行直す"})
    )

    assert resp.status_code == 202
    assert json.loads(bytes(resp.body))["job_id"] == "job-1"


async def test_task_returns_409_when_worker_busy(routes, ledger, worker, monkeypatch):
    def busy(*_a, **_k):
        raise _WorkerBusy("worker:dev は誰かが握っている")

    monkeypatch.setattr(worker, "start_task", busy)

    resp = await routes[("POST", "/api/dev/task")](
        _request({"persona": "herta", "project": "nous", "instruction": "1行直す"})
    )

    assert resp.status_code == 409
    assert "busy" in json.loads(bytes(resp.body))["detail"]


async def test_task_returns_400_without_instruction(routes, ledger, worker):
    resp = await routes[("POST", "/api/dev/task")](_request({"persona": "herta", "project": "nous"}))

    assert resp.status_code == 400


async def test_task_returns_503_when_dev_worker_is_missing(routes, ledger, monkeypatch):
    """dev_worker が未着地でもアプリは落ちない（ルートは 503 を返すだけ）。"""
    # 別担当のモジュールが未着地 = 遅延 import が ImportError で落ちる。

    def missing():
        raise ImportError("nous.services.dev_worker")

    monkeypatch.setattr(dev, "_worker", missing)

    resp = await routes[("POST", "/api/dev/task")](
        _request({"persona": "herta", "project": "nous", "instruction": "1行直す"})
    )

    assert resp.status_code == 503


async def test_approvals_lists_pending_and_crosses_with_all(routes, ledger, worker):
    service = ApprovalService(ledger)
    for job, project in (("job-a", "nous"), ("job-b", "other")):
        service.request(job, project, "a" * 40, "d" * 64, "t" * 40, f"artifacts/{job}.diff", "1行")

    mine = json.loads(bytes((await routes[("GET", "/api/dev/approvals")](_request(query="project=nous"))).body))
    every = json.loads(bytes((await routes[("GET", "/api/dev/approvals")](_request(query="project=__all__"))).body))

    assert [row["project"] for row in mine["approvals"]] == ["nous"]
    assert [row["project"] for row in every["approvals"]] == ["nous", "other"]


async def test_decide_allow_then_409(routes, ledger, worker):
    service = ApprovalService(ledger)
    approval_id = service.request("job-1", "nous", "a" * 40, "d" * 64, "t" * 40, "artifacts/x.diff", "1行")
    body = {"decision": "allow", "reviewer": "madam"}
    params = {"approval_id": approval_id}

    first = await routes[("POST", "/api/dev/approvals/{approval_id}/decide")](_request(body, path_params=params))
    second = await routes[("POST", "/api/dev/approvals/{approval_id}/decide")](_request(body, path_params=params))

    assert first.status_code == 200
    assert json.loads(bytes(first.body))["status"] == "approved"
    assert second.status_code == 409


async def test_decide_returns_404_and_410(routes, ledger, worker):
    service = ApprovalService(ledger)
    stale = service.request("job-old", "nous", "a" * 40, "d" * 64, "t" * 40, "artifacts/x.diff", "1行", 0)
    body = {"decision": "allow", "reviewer": "madam"}

    missing = await routes[("POST", "/api/dev/approvals/{approval_id}/decide")](
        _request(body, path_params={"approval_id": "nope"})
    )
    expired = await routes[("POST", "/api/dev/approvals/{approval_id}/decide")](
        _request(body, path_params={"approval_id": stale})
    )

    assert missing.status_code == 404
    assert expired.status_code == 410


async def test_merge_rejects_wrong_diff_hash_with_409(routes, ledger, worker):
    """完了条件の核心。偽の hash では着地しない。"""
    approval_id = _approved(ledger)

    resp = await routes[("POST", "/api/dev/approvals/{approval_id}/merge")](
        _request({"diff_hash": "f" * 64}, path_params={"approval_id": approval_id})
    )

    assert resp.status_code == 409
    assert json.loads(bytes(resp.body))["detail"] == "diff hash mismatch"
    assert _status(ledger, approval_id) == "approved"


async def test_merge_returns_commit_on_success(routes, ledger, worker):
    approval_id = _approved(ledger)

    resp = await routes[("POST", "/api/dev/approvals/{approval_id}/merge")](
        _request({"diff_hash": "d" * 64}, path_params={"approval_id": approval_id})
    )

    assert resp.status_code == 200
    assert json.loads(bytes(resp.body)) == {"merged": True, "commit": "c" * 40}
    assert _status(ledger, approval_id) == "merged"


async def test_merge_rejects_unapproved_with_409(routes, ledger, worker):
    approval_id = ApprovalService(ledger).request(
        "job-1", "nous", "a" * 40, "d" * 64, "t" * 40, "artifacts/x.diff", "1行"
    )

    resp = await routes[("POST", "/api/dev/approvals/{approval_id}/merge")](
        _request({"diff_hash": "d" * 64}, path_params={"approval_id": approval_id})
    )

    assert resp.status_code == 409
    assert json.loads(bytes(resp.body))["detail"] == "not approved"


async def test_merge_returns_409_when_base_moved(routes, ledger, worker, monkeypatch):
    """D3: base が動いたら rebase せず拒否する（承認した diff を別の土台に載せない）。"""
    approval_id = _approved(ledger)

    def moved(*_a, **_k):
        raise _GitFailed("base moved")

    monkeypatch.setattr(worker, "merge", moved)

    resp = await routes[("POST", "/api/dev/approvals/{approval_id}/merge")](
        _request({"diff_hash": "d" * 64}, path_params={"approval_id": approval_id})
    )

    assert resp.status_code == 409
    assert json.loads(bytes(resp.body))["detail"] == "base moved"
    assert _status(ledger, approval_id) == "approved"


async def test_merge_returns_422_when_verification_fails(routes, ledger, worker, monkeypatch):
    approval_id = _approved(ledger)

    def broken(*_a, **_k):
        raise _VerificationFailed("pytest が落ちた")

    monkeypatch.setattr(worker, "merge", broken)

    resp = await routes[("POST", "/api/dev/approvals/{approval_id}/merge")](
        _request({"diff_hash": "d" * 64}, path_params={"approval_id": approval_id})
    )

    assert resp.status_code == 422
    assert json.loads(bytes(resp.body))["detail"] == "verification failed"
    assert _status(ledger, approval_id) == "approved"


def test_router_module_does_not_import_dev_worker_at_module_level():
    """``dev_worker`` は関数内 import。モジュール読み込みで引きずらない（起動が落ちない）。"""
    tree = ast.parse(pathlib.Path(dev.__file__).read_text())
    top_level = [node for node in tree.body if isinstance(node, ast.ImportFrom | ast.Import)]
    assert not [node for node in top_level if "dev_worker" in ast.unparse(node)]


async def test_projects_lists_repos(routes, ledger, worker):
    """GET: 正本の一覧。ワーカーは「git repo である project」しか受け付けないので、
    何が使えるかを人間が見る口が要る。"""
    resp = await routes[("GET", "/api/dev/projects")](_request())

    assert resp.status_code == 200
    assert json.loads(bytes(resp.body))["projects"][0]["project"] == "nous"


async def test_projects_post_creates_repo(routes, ledger, worker):
    resp = await routes[("POST", "/api/dev/projects")](_request({"project": "newproj"}))

    assert resp.status_code == 201
    assert json.loads(bytes(resp.body))["project"] == "newproj"


async def test_projects_post_rejects_invalid_name(routes, ledger, worker, monkeypatch):
    """名前検査の ValueError は 400。GitFailed だけ捕まえると 500 になって、
    呼び元は「サーバー障害」と区別できない。"""

    def bad(name):
        raise ValueError(f"invalid project: {name!r}")

    monkeypatch.setattr(worker, "init_project", bad)

    resp = await routes[("POST", "/api/dev/projects")](_request({"project": "../etc"}))

    assert resp.status_code == 400
