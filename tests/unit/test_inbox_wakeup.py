"""相談起床の1ターン（``nous/main.py:_answer_consult``）の回帰網。

REVIEW 2巡目で「usage を拾っていない」「ack を先打ちしていて生成に失敗すると相談が
全レーダーから消える」を指摘された箇所。scheduler の run_cycle を通さず、1ターンの
契約と、``_run_inbox_job`` の一過性失敗の扱いだけを固定する。
"""

from __future__ import annotations

import json
import types
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from nous.application.workers.scheduler_worker import (
    JOB_PENDING,
    OwnerUnavailableError,
    QuietHoursError,
    SchedulerWorker,
)
from nous.main import _answer_consult, _run_inbox_job
from nous.services.inbox import InboxService
from nous.services.orchestrator import OrchestratorLedger

if TYPE_CHECKING:
    from pathlib import Path

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

_EVENTS: list[str] = []
_PROMPTS: list[str] = []


class _Hub:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.ended: list[str] = []

    def begin_background_turn(self, persona: str) -> bool:
        return self.allowed

    def end_background_turn(self, persona: str) -> None:
        self.ended.append(persona)


class _Chat:
    """``ChatService`` の差し替え。SSE の列をそのまま流すだけ。"""

    def turn_events(self, ctx, config, session_id, prompt, **_kw):
        _PROMPTS.append(prompt)
        events = list(_EVENTS)

        async def gen():
            for event in events:
                yield event

        return gen()


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@pytest.fixture()
def ledger(tmp_path: Path):
    return OrchestratorLedger(tmp_path / "orchestrator.sqlite")


@pytest.fixture()
def inbox(ledger):
    return InboxService(ledger)


@pytest.fixture()
def ctx():
    return types.SimpleNamespace(persona="b", config=types.SimpleNamespace(model="m"))


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    hub = _Hub()
    monkeypatch.setattr("nous.application.chat.service.ChatService", _Chat)
    monkeypatch.setattr("nous.application.chat.service.get_turn_hub", lambda: hub)
    _EVENTS.clear()
    _PROMPTS.clear()
    return hub


@pytest.fixture(autouse=True)
def _personas(personas):
    personas("a", "b")


def _row(inbox, sender="a", recipient="b"):
    message_id = inbox.send(sender, [recipient], "consult", {"text": "助言くれ"}, now=T0)[0]
    return next(r for r in inbox.pending_wakeups(limit=50) if r["message_id"] == message_id)


@pytest.mark.asyncio
async def test_answer_uses_usage_from_done(inbox, ctx, _patch):
    """``done`` の usage を拾う。拾わないと相談経路だけ予算が常に0になる。"""
    _EVENTS.extend(
        [
            _sse({"type": "text_delta", "content": "答えは"}),
            _sse({"type": "text_delta", "content": "5"}),
            _sse({"type": "done", "usage": {"total_tokens": 15}}),
        ]
    )
    row = _row(inbox)

    result = await _answer_consult(inbox, ctx, row)

    # 予算計上は `_tokens_of` が読む total_tokens。鍵が変わったらここで気づける。
    assert result["usage"] == {"total_tokens": 15}
    assert _PROMPTS and "a から相談が届いている" in _PROMPTS[0]
    # 返信はオーケストレータが送る。プロンプトでツール送信を指示しない（二重返信の防止）。
    assert 'inbox(op="send"' not in _PROMPTS[0]


@pytest.mark.asyncio
async def test_answer_keeps_pending_when_the_turn_emits_nothing(inbox, ctx, _patch):
    """本文が空なら ack しない（ack 済みの行は expire も unreplied も拾わない）。"""
    _EVENTS.extend([_sse({"type": "done", "usage": {}})])
    row = _row(inbox)

    with pytest.raises(RuntimeError):
        await _answer_consult(inbox, ctx, row)

    assert [r["message_id"] for r in inbox.pending_wakeups(limit=50)] == [row["message_id"]]
    assert _patch.ended == ["b"]


@pytest.mark.asyncio
async def test_answer_surfaces_stream_errors(inbox, ctx, _patch):
    """``error`` を無音で捨てない。捨てると空回答として握り潰される。"""
    _EVENTS.extend([_sse({"type": "error", "message": "boom"})])
    row = _row(inbox)

    with pytest.raises(RuntimeError, match="boom"):
        await _answer_consult(inbox, ctx, row)

    assert inbox.pending_wakeups(limit=50)


@pytest.mark.asyncio
async def test_answer_acks_only_after_the_reply_lands(inbox, ctx, _patch, monkeypatch):
    """送信に失敗したら ack しない。"""
    _EVENTS.extend([_sse({"type": "text_delta", "content": "5"})])
    row = _row(inbox)

    def boom(*args, **kwargs):
        raise RuntimeError("send failed")

    monkeypatch.setattr(inbox, "send", boom)

    result = await _answer_consult(inbox, ctx, row)

    assert result["action"] == "reply_failed"
    assert [r["message_id"] for r in inbox.pending_wakeups(limit=50)] == [row["message_id"]]


def test_reply_failure_is_deferred_not_done(tmp_path, monkeypatch):
    """返信失敗は JOB_DONE で閉じない（``INSERT OR IGNORE`` で二度と起きなくなる）。"""
    ledger = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    inbox = InboxService(ledger)
    message_id = inbox.send("a", ["b"], "consult", {"text": "助言くれ"}, now=T0)[0]
    job = {"job_id": f"inbox:b:{message_id}", "kind": "inbox", "owner_id": "b"}

    class _Ctx:
        persona = "b"
        config = types.SimpleNamespace(model="m")

    monkeypatch.setattr("nous.main.AppContextRegistry.get", lambda _id: _Ctx())

    async def fake_answer(service, ctx, row, config):
        return {"action": "reply_failed"}

    monkeypatch.setattr("nous.main._answer_consult", fake_answer)

    with pytest.raises(QuietHoursError, match="reply_failed"):
        _run_inbox_job(job, ledger)


def test_unavailable_context_is_deferred(tmp_path, monkeypatch):
    """AppContext が引けないだけなら、その相談は諦めずに次の巡回へ回す。"""
    ledger = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    inbox = InboxService(ledger)
    message_id = inbox.send("a", ["b"], "consult", {"text": "助言くれ"}, now=T0)[0]
    job = {"job_id": f"inbox:b:{message_id}", "kind": "inbox", "owner_id": "b"}

    def boom(_id):
        raise KeyError("deleted persona")

    monkeypatch.setattr("nous.main.AppContextRegistry.get", boom)

    with pytest.raises(QuietHoursError, match="unavailable"):
        _run_inbox_job(job, ledger)

    # 行は pending のまま。次の巡回でまた積まれる。
    assert [r["message_id"] for r in inbox.pending_wakeups(limit=50)] == [message_id]


def test_persona_not_found_fails_the_message(tmp_path, monkeypatch):
    """宛先が消えている相談は failed で閉じ、ジョブは OwnerUnavailable で落とす。

    閉じないと pending のまま残り、``_drain_inbox`` が毎巡回で積み直す（無限 defer の残骸）。
    """
    from nous.domain.shared.errors import PersonaNotFoundError

    ledger = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    inbox = InboxService(ledger)
    message_id = inbox.send("a", ["b"], "consult", {"text": "助言くれ"}, correlation_id="c1", now=T0)[0]
    job = {"job_id": f"inbox:b:{message_id}", "kind": "inbox", "owner_id": "b"}

    def gone(_id):
        raise PersonaNotFoundError("Persona 'b' not found")

    monkeypatch.setattr("nous.main.AppContextRegistry.get", gone)

    with pytest.raises(OwnerUnavailableError, match="unavailable"):
        _run_inbox_job(job, ledger)

    assert [r["status"] for r in inbox.thread("c1")] == ["failed"]
    assert inbox.pending_wakeups(limit=50) == []


def test_quiet_label_records_the_cause(tmp_path, monkeypatch):
    """台帳のラベルに原因を刻む（全部 'quiet' だと寝てるのか壊れてるのか読めない）。"""
    # 静穏判定を通し、ハンドラ側から QuietHoursError を出す（inbox の deferred 経路）。
    monkeypatch.setattr(SchedulerWorker, "_assert_awake", lambda self, *a, **kw: None)
    ledger = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    ledger.add_job("inbox:b:x", "inbox", "b", next_run_at=T0)
    worker = SchedulerWorker(ledger)
    worker.on("inbox", _busy)

    worker.run_cycle(T0)

    row = ledger.job("inbox:b:x")
    assert row is not None
    assert row["status"] == JOB_PENDING
    assert row["result_ref"] == "quiet:busy: user turn in progress"


def _busy(_job):
    raise QuietHoursError("busy: user turn in progress")


@pytest.mark.asyncio
async def test_answer_extracts_memory_from_the_inner_turn(inbox, ctx, _patch, monkeypatch):
    """相談の内側ターンも記憶化される。

    Web チャットは pi 拡張が ``turn.completed`` を HTTP で投稿し、``routers/chat/events.py``
    の hook が拾う。相談経路はループをプロセス内で回すのでその投稿を通らない。ここで
    直接 hook を呼ばないと、人形が答えた思考が記憶に残らない（S7-1 の実測で発見）。
    """
    seen: list[dict] = []

    async def _spy(ctx_, persona, event, session_id):
        seen.append({"persona": persona, "event": event, "session_id": session_id})

    monkeypatch.setattr("nous.application.hooks.memory_extraction.run_hook_extraction", _spy)
    _EVENTS.extend([_sse({"type": "text_delta", "content": "2"}), _sse({"type": "done", "usage": {}})])
    row = _row(inbox)

    await _answer_consult(inbox, ctx, row)

    assert len(seen) == 1, "相談1件につき抽出は1回"
    assert seen[0]["persona"] == "b"
    assert seen[0]["event"]["type"] == "turn.completed"
    assert seen[0]["event"]["detail"]["assistant_text"] == "2"
    assert "助言くれ" in seen[0]["event"]["detail"]["user_text"]
    assert seen[0]["session_id"].startswith("activity:")


@pytest.mark.asyncio
async def test_answer_still_replies_when_extraction_fails(inbox, ctx, _patch, monkeypatch):
    """抽出が落ちても返信は届ける（記憶より配送を優先）。"""

    async def _boom(*_a, **_kw):
        raise RuntimeError("extraction down")

    monkeypatch.setattr("nous.application.hooks.memory_extraction.run_hook_extraction", _boom)
    _EVENTS.extend([_sse({"type": "text_delta", "content": "2"}), _sse({"type": "done", "usage": {}})])
    row = _row(inbox)

    result = await _answer_consult(inbox, ctx, row)

    assert result["action"] == "replied"
    replies = [r for r in inbox.thread(row["correlation_id"]) if r["kind"] == "reply"]
    assert replies and replies[0]["sender_id"] == "b"
    assert json.loads(replies[0]["body_json"])["text"] == "2"


@pytest.mark.asyncio
async def test_chat_gets_the_small_talk_prompt_and_still_replies(inbox, ctx, _patch):
    """chat（雑談の声かけ）を consult の文言で起こさない。返信は同じ経路で返る。"""
    _EVENTS.extend([_sse({"type": "text_delta", "content": "元気だ"})])
    message_id = inbox.send("a", ["b"], "chat", {"text": "元気か"}, now=T0)[0]
    row = next(r for r in inbox.pending_wakeups(limit=50) if r["message_id"] == message_id)

    result = await _answer_consult(inbox, ctx, row)

    assert result["action"] == "replied"
    assert _PROMPTS and "a から雑談の声かけが届いている" in _PROMPTS[0]
    assert "相談" not in _PROMPTS[0]
    replies = [r for r in inbox.thread(row["correlation_id"]) if r["kind"] == "reply"]
    assert replies and json.loads(replies[0]["body_json"])["text"] == "元気だ"


def test_no_config_persona_still_gets_consulted(tmp_path, monkeypatch):
    """config.json を持たない取り込んだ人形にも相談を届ける（カード #268）。

    本番の実測: import した人形は config.json が無く（WebUI の保存でしか作られない）、
    ``no config`` で毎巡回 defer していた。相談が届く相手が「設定済みの persona」だけに
    なるので、既定値で回す。
    """
    ledger = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    inbox = InboxService(ledger)
    message_id = inbox.send("a", ["b"], "consult", {"text": "助言くれ"}, now=T0)[0]
    job = {"job_id": f"inbox:b:{message_id}", "kind": "inbox", "owner_id": "b"}

    class _Ctx:
        persona = "b"
        config = None

    monkeypatch.setattr("nous.main.AppContextRegistry.get", lambda _id: _Ctx())
    seen: dict[str, object] = {}

    async def fake_answer(service, ctx, row, config):
        seen["config"] = config
        return {"action": "replied", "usage": {}}

    monkeypatch.setattr("nous.main._answer_consult", fake_answer)

    assert _run_inbox_job(job, ledger)["action"] == "replied"
    assert seen["config"] is not None
