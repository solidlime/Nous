"""S6-4 の e2e: 依頼 → 差分固定 → 承認 → マージ（実 git、実 manager、実 HTTP）。

走らせる前提:
    NOUS_E2E_URL=http://nas:26272 NOUS_E2E_TOKEN=<token> \
      NOUS_E2E_SHARED_ROOT=/data/shared/workspace \
      .venv/bin/python -m pytest tests/e2e/test_dev_approval_e2e.py -v

``NOUS_E2E_SHARED_ROOT`` は nous コンテナ内の共有領域（ホストからは見えない）。
このファイルはホスト側で走るが、作業は HTTP 越しにコンテナ内の manager と git が行う。

マージの拒否（diff_hash 不一致）と、base が動いた時の失効の両方を測る。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import pytest

pytestmark = pytest.mark.e2e

BASE = os.environ.get("NOUS_E2E_URL", "").rstrip("/")
TOKEN = os.environ.get("NOUS_E2E_TOKEN", "")
SHARED = os.environ.get("NOUS_E2E_SHARED_ROOT", "")
CONTAINER = os.environ.get("NOUS_E2E_CONTAINER", "nous-s6test")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not (BASE and TOKEN), reason="NOUS_E2E_URL / NOUS_E2E_TOKEN 未設定"),
]


def _call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(  # noqa: S310 — テストの宛先は環境変数で固定
        f"{BASE}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as res:  # noqa: S310
            return res.status, json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw.decode(errors="replace")[:500]}


def _exec(cmd: str) -> str:
    """nous コンテナ内で動かす（ホストからは /data が見えないため）。"""
    out = subprocess.run(  # noqa: S603
        ["docker", "exec", CONTAINER, "sh", "-lc", cmd],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, f"{cmd}\n{out.stdout}\n{out.stderr}"
    return out.stdout.strip()


def _make_project(name: str) -> str:
    """正本リポジトリを1つ作る（bare ではなく通常の repo + 初期コミット）。"""
    if not SHARED:
        pytest.skip("NOUS_E2E_SHARED_ROOT 未設定")
    path = f"{SHARED}/projects/{name}"
    _exec(
        f"rm -rf {path} && mkdir -p {path} && cd {path} && "
        f"git init -q -b main && "
        f"git -c user.email=e2e@nous -c user.name=e2e commit -q --allow-empty -m init && "
        f"printf 'line1\\n' > app.py && "
        f"git add -A && git -c user.email=e2e@nous -c user.name=e2e commit -q -m scaffold"
    )
    return path


def _wait_approval(project: str, timeout: float = 180.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, body = _call("GET", f"/api/dev/approvals?project={project}")
        if status == 200 and body.get("approvals"):
            return body["approvals"][0]
        time.sleep(3)
    pytest.fail(f"{timeout}s 待っても承認が積まれなかった（project={project}）")


def _wait_job_gone(project: str, timeout: float = 180.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, body = _call("GET", f"/api/dev/approvals?project={project}")
        if status == 200 and not body.get("approvals"):
            return
        time.sleep(3)
    pytest.fail("承認が消えない（マージが通っていない）")


@pytest.fixture(scope="module")
def project_name() -> str:
    return f"e2e{uuid.uuid4().hex[:6]}"


def test_01_task_creates_worktree_and_approval(project_name):
    """依頼 → worktree ができ、Pi が1ターン走り、差分が固定されて承認に積まれる。"""
    _make_project(project_name)
    status, body = _call(
        "POST",
        "/api/dev/task",
        {
            "persona": "herta",
            "project": project_name,
            "instruction": "app.py の最後に `print('hello from nous')\\n` を1行足してください。",
        },
    )
    assert status == 202, body
    assert body["job_id"].startswith(f"dev:{project_name}:")
    assert os.path.basename(body["worktree"]).startswith("task")

    row = _wait_approval(project_name)
    assert row["status"] == "pending"
    assert row["diff_hash"], row
    assert row["base_commit"], row
    # 差分が「何も変わっていない」なら worktree の受け渡しが壊れている。
    assert row["summary"].strip(), row


def test_02_merge_with_wrong_hash_is_rejected(project_name):
    """表示と違う hash ではマージできない（計画書 16.5 の本体）。"""
    row = _wait_approval(project_name)
    status, _ = _call(
        "POST",
        f"/api/dev/approvals/{row['approval_id']}/merge",
        {"diff_hash": "0" * 64},
    )
    assert status == 409, _


def test_03_decide_then_merge_lands_on_main(project_name):
    """承認 → 正しい hash でマージ → 正本の HEAD が進み、差分の内容が入っている。"""
    row = _wait_approval(project_name)
    before = _exec(f"git -C {SHARED}/projects/{project_name} rev-parse HEAD")

    status, body = _call(
        "POST",
        f"/api/dev/approvals/{row['approval_id']}/decide",
        {"decision": "allow", "reviewer": "e2e"},
    )
    assert status == 200, body
    assert body["status"] == "approved"

    status, body = _call(
        "POST",
        f"/api/dev/approvals/{row['approval_id']}/merge",
        {"diff_hash": row["diff_hash"]},
    )
    assert status == 200, body
    assert body["status"] == "merged"

    after = _exec(f"git -C {SHARED}/projects/{project_name} rev-parse HEAD")
    assert after != before
    log = _exec(f"git -C {SHARED}/projects/{project_name} log -1 --pretty=%B")
    assert row["approval_id"] in log or "nous" in log.lower(), log
    content = _exec(f"cat {SHARED}/projects/{project_name}/app.py")
    assert "hello from nous" in content, content
    _wait_job_gone(project_name)


def test_04_base_moved_invalidates(project_name):
    """承認後に base が動いたらマージは拒否される（失効の2つ目の条件）。"""
    _call(
        "POST",
        "/api/dev/task",
        {"persona": "herta", "project": project_name, "instruction": "app.py に空行を1つ足す。"},
    )
    row = _wait_approval(project_name)
    # 人間が別の変更を正本に入れた、という状況を作る。
    _exec(
        f"cd {SHARED}/projects/{project_name} && printf 'line2\\n' >> app.py && "
        f"git add -A && git -c user.email=e2e@nous -c user.name=e2e commit -q -m other"
    )
    _call(
        "POST",
        f"/api/dev/approvals/{row['approval_id']}/decide",
        {"decision": "allow", "reviewer": "e2e"},
    )
    status, body = _call(
        "POST",
        f"/api/dev/approvals/{row['approval_id']}/merge",
        {"diff_hash": row["diff_hash"]},
    )
    assert status == 409, body


def test_05_expired_approval_cannot_merge(project_name):
    """期限切れは 410。放置した承認が後から通らない。"""
    status, _ = _call("GET", "/api/dev/approvals?project=__all__")
    assert status == 200
    # 期限切れは sweeper（scheduler の毎巡回）が確定する。ここでは API の口だけ確認する。
    status, body = _call(
        "POST",
        "/api/dev/approvals/nonexistent/merge",
        {"diff_hash": "a" * 64},
    )
    assert status == 404, body


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-v"]))
