"""返答が揃った相談スレッドの依頼元を、scheduler 経由で1回だけ再開させる。

reply を起床対象にすると自動返信ループになる（`_answer_consult` が reply を返すため、
依頼元が起きてまた返信し…が止まらない）。そこで返信ではなく「その相関の consult が
全部終わった」事実だけを follow-up 行として1回積み、依頼元は**返信せず**に統合する。

ここで固定するのは到達性（`_drain_inbox` → job → `_run_inbox_job`）。テストコードが
第二ターンを直接呼ぶと、scheduler の配線が切れていても緑になる。
"""

from __future__ import annotations

import json
import types
from datetime import UTC, datetime, timedelta

import pytest

from nous.application.workers.scheduler_worker import SchedulerWorker
from nous.main import _drain_inbox, _run_inbox_job, _wire_inbox_jobs
from nous.services.inbox import InboxRejected, InboxService
from nous.services.orchestrator import OrchestratorLedger

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

#: persona ごとの台本。fake ChatService はこれだけを見る。
_SCRIPT: dict[str, str] = {}
_PROMPTS: list[tuple[str, str]] = []


class _Chat:
    """``ChatService`` の差し替え。台本の1行を流すだけ。"""

    def turn_events(self, ctx, config, session_id, prompt, **_kw):
        _PROMPTS.append((ctx.persona, prompt))
        text = _SCRIPT[ctx.persona]

        async def gen():
            yield _sse({"type": "text_delta", "content": text})
            yield _sse({"type": "done", "usage": {}})

        return gen()


class _Hub:
    def begin_background_turn(self, persona: str) -> bool:
        return True

    def end_background_turn(self, persona: str) -> None:
        pass


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _ctx(persona: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(persona=persona, config=types.SimpleNamespace(model="m"))


@pytest.fixture()
def ledger(tmp_path):
    return OrchestratorLedger(tmp_path / "orchestrator.sqlite")


@pytest.fixture()
def inbox(ledger):
    return InboxService(ledger)


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    monkeypatch.setattr("nous.application.chat.service.ChatService", _Chat)
    monkeypatch.setattr("nous.application.chat.service.get_turn_hub", lambda: _Hub())
    monkeypatch.setattr("nous.main.AppContextRegistry.get", lambda owner: _ctx(str(owner)))
    _SCRIPT.clear()
    _PROMPTS.clear()


@pytest.fixture(autouse=True)
def _personas(personas):
    # 継続行の宛先は依頼元。nonexistent-owner-xyz は「名簿に在るが AppContext が無い」役。
    personas("aya", "b", "betty", "c", "d", "herta", "nonexistent-owner-xyz")


def _drain(ledger) -> list[dict]:
    """1巡回ぶん回して、積まれた inbox ジョブを返す。"""
    _drain_inbox(ledger)
    return [job for job in ledger.jobs() if job["kind"] == "inbox"]


def _inbox_jobs(ledger, owner: str) -> list[dict]:
    return [job for job in ledger.jobs(owner_id=owner) if job["kind"] == "inbox"]


def _rows(inbox) -> list[dict]:
    return [row for thread in inbox.recent_threads(limit=100) for row in thread]


def test_followup_row_is_queued_once_after_every_consult_is_terminal(inbox):
    """依頼元へ返るのは1回だけ。未回答が残っている間は積まない。"""
    inbox.send("herta", ["b", "c", "d"], "consult", {"text": "助言くれ"}, now=T0)
    consult_ids = [row["message_id"] for row in inbox.pending_wakeups()]
    assert len(consult_ids) == 3

    inbox.ack(consult_ids[0])
    assert inbox.queue_continuations() == [], "未回答が残っているのに継続行が積まれた"

    inbox.ack(consult_ids[1])
    inbox.ack(consult_ids[2])
    queued = inbox.queue_continuations()

    assert len(queued) == 1, f"継続行は1本だけ: {queued}"
    # 2巡目は積まない（同じ相関に2本目を作らない）。
    assert inbox.queue_continuations() == []

    row = next(r for r in inbox.pending_wakeups() if r["message_id"] == queued[0])
    assert row["kind"] == "follow-up"
    assert row["recipient_id"] == "herta", "依頼元ではなく他人を起こしている"
    assert row["depth"] == 0, "継続行は深さを増やさない"


def test_continuation_wakes_the_requester_once_and_never_replies(ledger, inbox):
    """scheduler 経由で1回だけ起き、その turn は返信を送らない。"""
    # 時刻は注入しない。過去の時刻で送ると _drain_inbox の expire が先に全部を
    # expired にしてしまい、起床の経路そのものを通らない。
    inbox.send("herta", ["b", "c", "d"], "consult", {"text": "助言くれ"})
    _SCRIPT.update({"b": "b の助言", "c": "c の助言", "d": "d の助言", "herta": "統合した"})

    jobs = _drain(ledger)
    assert len(jobs) == 3, f"consult の起床ジョブが3本ではない: {jobs}"

    for index, job in enumerate(jobs):
        _run_inbox_job(job, ledger)
        pending = [r for r in inbox.pending_wakeups() if r["kind"] == "consult"]
        followups = [j for j in _inbox_jobs(ledger, "herta")]
        if index < 2:
            assert pending, "返信しても consult 行が pending のままになっている"
            assert followups == [], f"未回答が残っているのに継続が積まれた: {followups}"
            _drain(ledger)
            continue

        # 最後の1件が返った時点で、依頼元に継続が1本だけ積まれる。
        _drain(ledger)
        followups = _inbox_jobs(ledger, "herta")
        assert len(followups) == 1, f"継続が1本ではない: {followups}"
        # 2巡目の巡回でも増えない。
        _drain(ledger)
        assert len(_inbox_jobs(ledger, "herta")) == 1

    followup = _inbox_jobs(ledger, "herta")[0]
    # 件数で比べる（ack は status を書き換えるので行の同一性では比べられない）。
    before = len(_rows(inbox))

    result = _run_inbox_job(followup, ledger)

    assert result["action"] == "absorbed"
    assert len(_rows(inbox)) == before, "継続 turn が返信を送っている（自動返信ループ）"
    assert inbox.pending_wakeups() == [], "継続行が ack されずに残っている"
    # 依頼元の台本に「返信は要らない」と伝えている（返信を書かせない）。
    assert any("返信は要らない" in prompt for persona, prompt in _PROMPTS if persona == "herta")
    # 返答の本文が入っている（依頼元は返答を読む口を持たなくても統合できる）。
    assert any("b の助言" in prompt for persona, prompt in _PROMPTS if persona == "herta")


def test_followup_cannot_be_forged_by_a_peer(inbox):
    """継続行は system だけが積める（同格に開けると予算を通らない起床を作れる）。"""
    with pytest.raises(InboxRejected):
        inbox.send("b", ["herta"], "follow-up", {"text": "偽の合図"}, now=T0)


def test_empty_absorb_turn_is_not_acked(ledger, inbox):
    """空回答の継続ターンは ack しない（黙って「統合済み」にしない）。

    配送が無いので取りこぼしは起きないが、統合が走らなかったことを記録に
    残さないと誰も気づけない。consult 側と同じく例外にして、再試行と
    attempts 上限（3 で failed）に乗せる。
    """
    inbox.send("herta", ["b"], "consult", {"text": "助言くれ"})
    _SCRIPT.update({"b": "b の助言", "herta": ""})

    _run_inbox_job(_drain(ledger)[0], ledger)
    _drain(ledger)
    followup = _inbox_jobs(ledger, "herta")[0]

    with pytest.raises(RuntimeError):
        _run_inbox_job(followup, ledger)

    assert [r["message_id"] for r in inbox.pending_wakeups()] == [followup["job_id"].rsplit(":", 1)[-1]], (
        "空回答なのに継続行が ack されている"
    )


def test_continuation_goes_to_the_root_consult_sender(inbox):
    """多段相談でも継続行は依頼元（根 consult の送信者）に返る。

    ``herta -> aya`` の相談に ``aya`` が ``in_reply_to`` 付きで ``betty`` へ再相談すると、
    同じ相関の sender は ``{herta, aya}`` になる。依頼元を ``MIN(sender_id)`` で選ぶと
    ``aya`` に返り、``herta`` は統合できない。
    """
    root = inbox.send("herta", ["aya"], "consult", {"text": "助言くれ"})[0]
    inbox.send("aya", ["betty"], "consult", {"text": "どう思う"}, in_reply_to=root)
    for row in inbox.pending_wakeups():
        inbox.ack(row["message_id"])

    queued = inbox.queue_continuations()

    assert len(queued) == 1, f"継続行は1本だけ: {queued}"
    followup = next(r for r in _rows(inbox) if r["kind"] == "follow-up")
    assert followup["recipient_id"] == "herta", "根の依頼元ではなく相関の途中の sender に返っている"


def test_continuation_uses_the_first_root_of_a_correlation(inbox):
    """根が複数ある異常時は最初の根（created_at, rowid 順）の送信者に返す。

    正常なフローでは相関の根は1本だが、``correlation_id`` を明示すれば2本目を作れる。
    どちらを依頼元と見るかを固定しないと、pick の実装が変わった時に宛先が黙って動く。
    """
    correlation = "corr-two-roots"
    inbox.send("herta", ["aya"], "consult", {"text": "先に聞いた"}, correlation_id=correlation)
    inbox.send("betty", ["aya"], "consult", {"text": "後から聞いた"}, correlation_id=correlation)
    for row in inbox.pending_wakeups():
        inbox.ack(row["message_id"])

    queued = inbox.queue_continuations()

    assert len(queued) == 1, f"継続行は1本だけ: {queued}"
    followup = next(r for r in _rows(inbox) if r["kind"] == "follow-up")
    assert followup["recipient_id"] == "herta", "最初の根ではなく後から来た根を依頼元にしている"


def test_wired_scheduler_drives_the_second_turn(ledger, inbox, monkeypatch):
    """``main`` の配線（``on("inbox")`` と ``on_cycle(_drain_inbox)``）が切れたら赤くなる。

    ``_drain_inbox`` / ``_run_inbox_job`` を直接呼ばず、``_wire_inbox_jobs`` で配線した
    ``SchedulerWorker.run_cycle`` だけで「consult 3本 → 3体が返信 → 継続1本 →
    依頼元が1回だけ起きて返信しない」まで通す。
    """
    clock = [datetime(2026, 1, 1, 12, 0, tzinfo=UTC)]
    # 静穏時間ではなく「実時刻に依存しない」ための固定。目的は配線の検証。
    monkeypatch.setattr("nous.domain.shared.time_utils.get_now", lambda tz=None: clock[0])
    monkeypatch.setattr("nous.application.workers.scheduler_worker.quiet_reason", lambda ctx, now: None)
    _SCRIPT.update({"b": "b の助言", "c": "c の助言", "d": "d の助言", "herta": "統合した"})
    inbox.send("herta", ["b", "c", "d"], "consult", {"text": "助言くれ"})

    scheduler = SchedulerWorker(ledger, daily_tokens=1_000_000, daily_wakeups=99)
    _wire_inbox_jobs(scheduler)

    def cycle() -> list[dict]:
        clock[0] += timedelta(seconds=60)
        return scheduler.run_cycle(clock[0])

    # 1周目: 巡回フック（_drain_inbox）が consult 3本の起床ジョブを積み、同じ巡回で起きる
    # （job の走査は hook の後。get_now と run_cycle の時刻が同じなので期限が来ている）。
    first = cycle()
    assert [e["status"] for e in first] == ["done"] * 3, f"consult が3本起きていない: {first}"
    assert len([r for r in _rows(inbox) if r["kind"] == "reply"]) == 3, "返信が3本揃っていない"

    # 2周目: 全部終端になったので、巡回フックが継続行を1本積み、依頼元が1回だけ起きる。
    # （1サイクルで進まないのは、継続行を積むのが run_cycle 冒頭の hook なので、
    #   積む判定がその巡回の返信より先に走るため。3周目以降は積む物が無い。）
    before = len(_rows(inbox))
    second = cycle()
    assert len(second) == 1 and second[0]["status"] == "done", f"継続で起きたのが1回ではない: {second}"
    assert len([r for r in _rows(inbox) if r["kind"] == "follow-up"]) == 1, "継続行が1本ではない"
    assert len(_rows(inbox)) == before + 1, "継続 turn が返信を送っている（自動返信ループ）"
    assert any("返信は要らない" in prompt for persona, prompt in _PROMPTS if persona == "herta")

    # 3周目: 2本目は積まない（依頼元は1回だけ）。
    assert cycle() == [], "継続が毎巡回で積まれている"


def test_inbox_for_missing_owner_fails_instead_of_deferring(ledger, inbox, monkeypatch):
    """owner が消えた inbox ジョブは毎巡回 defer されず failed で閉じる。"""
    from nous.domain.shared.errors import PersonaNotFoundError
    from nous.services.orchestrator import JOB_FAILED

    def _missing(owner):
        raise PersonaNotFoundError(f"Persona '{owner}' not found")

    monkeypatch.setattr("nous.main.AppContextRegistry.get", _missing)
    # 時刻は注入する（配線テストの流儀）。実時刻だと _drain の積み時刻が巡回開始時刻より遅れて同巡回に入らない。
    clock = [datetime(2026, 1, 1, 12, 0, tzinfo=UTC)]
    monkeypatch.setattr("nous.domain.shared.time_utils.get_now", lambda tz=None: clock[0])
    inbox.send("herta", ["nonexistent-owner-xyz"], "consult", {"text": "助言くれ"})

    scheduler = SchedulerWorker(ledger, daily_tokens=1_000_000, daily_wakeups=99)
    _wire_inbox_jobs(scheduler)
    clock[0] += timedelta(seconds=60)
    touched = scheduler.run_cycle(clock[0])

    assert [e["status"] for e in touched] == ["failed"]
    assert ledger.jobs(owner_id="nonexistent-owner-xyz")[0]["status"] == JOB_FAILED
