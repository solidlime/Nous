"""ActivityWorker — 予定が無い時の自発活動（kanban #47）のテスト。

既定オフ・idle 判定・日次上限・JSON 解釈・アクション振り分け・記録の 6 点。
感情/身体の更新経路には触れない（この worker は状態を読むだけ）。
"""

from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.application.workers import activity_worker
from nous.domain.config.session_config import SessionConfig
from nous.domain.memory.session_event import SessionEvent
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

PERSONA = "test"


def _insert(conn, event_type: str, minutes_ago: float, session_id: str = "main") -> None:
    SessionEventRepository(conn).insert(
        SessionEvent(
            session_id=session_id,
            persona=PERSONA,
            event_type=event_type,
            timestamp=get_now() - timedelta(minutes=minutes_ago),
            summary="x",
        )
    )


def _state(*, environment: str = "書斎", emotion: str = "curious", fatigue: float = 0.3):
    state = MagicMock()
    state.environment = environment
    state.emotion = emotion
    state.emotion_intensity = 0.6
    state.fatigue = fatigue
    state.warmth = 0.5
    state.arousal = 0.4
    state.physical_state = ""
    state.mental_state = ""
    return state


def _ctx(conn, **config) -> MagicMock:
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.connection = conn
    cfg = MagicMock()
    cfg.max_stored_messages = 200
    config.setdefault("autonomy_quiet_hours", "")
    cfg.session_config = SessionConfig(**config)
    ctx.config = cfg
    ctx.persona_service.get_context.return_value = Success(_state())
    recent = MagicMock()
    recent.content = "前に書いたメモ"
    ctx.memory_service.get_recent.return_value = Success([recent])
    ctx.memory_service.create_memory = AsyncMock(return_value=Success(MagicMock()))
    return ctx


@pytest.fixture
def chat(monkeypatch):
    """ChatService().chat の差し替え。LLM の返答を差し替える。"""
    state = {"text": json.dumps({"action": "nothing", "reason": "用がない"})}

    class _FakeChat:
        def turn_events(self, ctx, config, session_id, user_message, **_kw):
            from nous.application.chat.events import TextDeltaSSE

            state["session_id"] = session_id
            state["prompt"] = user_message
            text = state["text"]

            async def gen():
                if text:
                    yield TextDeltaSSE(content=text).to_sse()

            return gen()

    monkeypatch.setattr(activity_worker, "ChatService", _FakeChat)
    return state


@pytest.fixture
def tools(monkeypatch):
    """execute_tool の差し替え。呼ばれた (tool_name, tool_input) を記録する。"""
    import nous.application.chat.tools.builtin as builtin

    calls: list[tuple[str, dict]] = []

    async def _fake(ctx, config, tool_name, tool_input):
        calls.append((tool_name, tool_input))
        return {"status": "ok"}

    monkeypatch.setattr(builtin, "execute_tool", _fake)
    return calls


def _run(monkeypatch, ctx) -> activity_worker.ActivityWorker:
    from nous.application.use_cases import AppContextRegistry

    monkeypatch.setattr(AppContextRegistry, "all_personas", classmethod(lambda cls: [PERSONA]))
    monkeypatch.setattr(AppContextRegistry, "get", classmethod(lambda cls, persona: ctx))
    worker = activity_worker.ActivityWorker()
    worker.run_cycle()
    return worker


def _acted(conn) -> list[str]:
    return [e.event_type for e in SessionEventRepository(conn).get_by_persona(PERSONA, limit=20)]


class TestGating:
    def test_disabled_by_default(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn))
        assert tools == []

    def test_requires_idle(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 5)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert tools == []

    def test_idle_skip_leaves_reason_in_log(self, sqlite_conn, chat, tools, monkeypatch, caplog) -> None:
        """黙った理由をログに残す（無言だと tick が来ていないのと区別できない）。"""
        _insert(sqlite_conn, "chat.message", 5)
        with caplog.at_level("INFO"):
            _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert "activity: skip — idle" in caplog.text

    def test_never_spoken_to_stays_quiet(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert tools == []

    def test_daily_limit_stops_after_n(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        # 0 分前 = now。30 分前にすると深夜 0 時台に前日扱いになり落ちる（実際に落ちた）。
        for _ in range(2):
            _insert(sqlite_conn, activity_worker.ACTED_EVENT, 0)
        chat["text"] = json.dumps({"action": "move", "target": "書斎"})
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True, activity_daily_limit=2))
        assert tools == []


class TestQuietGate:
    def test_quiet_hours_blocks_before_llm(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True, autonomy_quiet_hours="00:00-23:59"))
        # LLM を呼ばない＝プロンプトが組み立てられていない
        assert "prompt" not in chat
        assert tools == []

    def test_high_fatigue_blocks(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        ctx.persona_service.get_context.return_value = Success(_state(fatigue=0.9))
        _run(monkeypatch, ctx)
        assert "prompt" not in chat


class TestQuestions:
    def _question(self, content: str):
        from nous.domain.memory.entities import Memory

        now = get_now()
        return Memory(
            key="q1",
            content=content,
            tags=["open-question"],
            source_context="open-question:q:abc",
            created_at=now,
            updated_at=now,
        )

    def test_open_questions_go_into_prompt(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        import nous.application.wiki.questions as questions_mod

        q = self._question("この問いは調べる価値がある")
        monkeypatch.setattr(questions_mod, "find_open_questions", lambda ctx: [q])
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert "## 気になっていること" in chat["prompt"]
        assert "この問いは調べる価値がある" in chat["prompt"]

    def test_resolves_closes_the_question(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        import nous.application.wiki.questions as questions_mod
        import nous.application.wiki.research as research_mod

        q = self._question("mcp-hub の設定 API は無認証か")
        closed: list[str] = []
        monkeypatch.setattr(questions_mod, "find_open_questions", lambda ctx: [q])
        monkeypatch.setattr(questions_mod, "close_open_questions", lambda ctx, persona, key: closed.append(key))

        async def _fake_research(ctx, persona, question, *, max_calls=3):
            return {"answer": "認証は未実装", "hits": [{"title": "x", "url": "https://e.x"}]}

        monkeypatch.setattr(research_mod, "research", _fake_research)
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "research", "question": "mcp-hub の設定 API は無認証か", "resolves": True})
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert closed == ["q:abc"]

    @pytest.mark.parametrize("resolves", ["false", "no", 1, "0", None])
    def test_truthy_json_resolves_does_not_close_the_question(
        self, sqlite_conn, chat, tools, monkeypatch, resolves
    ) -> None:
        """LLM の JSON は信頼境界。``true`` の bool 以外では問いを閉じない。"""
        import nous.application.wiki.questions as questions_mod
        import nous.application.wiki.research as research_mod

        q = self._question("mcp-hub の設定 API は無認証か")
        closed: list[str] = []
        monkeypatch.setattr(questions_mod, "find_open_questions", lambda ctx: [q])
        monkeypatch.setattr(questions_mod, "close_open_questions", lambda ctx, persona, key: closed.append(key))

        async def _fake_research(ctx, persona, question, *, max_calls=3):
            return {"answer": "認証は未実装", "hits": [{"title": "x", "url": "https://e.x"}]}

        monkeypatch.setattr(research_mod, "research", _fake_research)
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps(
            {"action": "research", "question": "mcp-hub の設定 API は無認証か", "resolves": resolves}
        )
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert closed == []

    def test_failed_research_keeps_the_question(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        import nous.application.wiki.questions as questions_mod
        import nous.application.wiki.research as research_mod

        q = self._question("mcp-hub の設定 API は無認証か")
        closed: list[str] = []
        monkeypatch.setattr(questions_mod, "find_open_questions", lambda ctx: [q])
        monkeypatch.setattr(questions_mod, "close_open_questions", lambda ctx, persona, key: closed.append(key))

        async def _fake_research(ctx, persona, question, *, max_calls=3):
            return {"reason": "no_url"}

        monkeypatch.setattr(research_mod, "research", _fake_research)
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "research", "question": "mcp-hub の設定 API は無認証か", "resolves": True})
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert closed == []


class TestActions:
    def test_move_dispatches_move_tool(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "move", "target": "書斎", "reason": "本を読みたい"})
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert tools == [("move", {"place": "書斎"})]

    def test_research_uses_web_research_not_bash(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        import nous.application.wiki.research as research_mod

        seen: list[str] = []

        async def _fake_research(ctx, persona, question, *, max_calls=3):
            seen.append(question)
            return {
                "answer": "調べた結果",
                "calls": 2,
                "tools": ["search"],
                "hits": [{"title": "t", "url": "https://e.x"}],
            }

        monkeypatch.setattr(research_mod, "research", _fake_research)
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "research", "question": "mcp-hub の認証は何か"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        _run(monkeypatch, ctx)

        assert seen == ["mcp-hub の認証は何か"]
        # bash は叩かない
        assert tools == []
        content = ctx.memory_service.create_memory.await_args.kwargs["content"]
        assert "調べた結果" in content

    def test_nothing_takes_no_action(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert tools == []

    def test_one_action_per_tick(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "move", "target": "書斎"})
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))
        assert len(tools) == 1


class TestChat:
    """chat は雑談の声かけ（kanban #212）。1通だけ送り、失敗しても worker を止めない。"""

    def _run_with_peer(self, monkeypatch, ctx, inbox_cls, peers=("peer",)) -> None:
        import nous.services.inbox as inbox_mod
        from nous.application.use_cases import AppContextRegistry

        monkeypatch.setattr(inbox_mod, "InboxService", inbox_cls)
        monkeypatch.setattr(AppContextRegistry, "all_personas", classmethod(lambda cls: [PERSONA, *peers]))
        monkeypatch.setattr(AppContextRegistry, "get", classmethod(lambda cls, persona: ctx))
        activity_worker.ActivityWorker().run_cycle()

    def test_chat_sends_exactly_one_peer_message(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        sent: list[tuple] = []

        class _FakeInbox:
            def send(self, sender, recipients, kind, body, **_kw):
                sent.append((sender, recipients, kind, body))
                return ["m1"]

        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "chat", "target": "peer", "content": "最近どう？"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        self._run_with_peer(monkeypatch, ctx, _FakeInbox)

        assert len(sent) == 1
        sender, recipients, kind, body = sent[0]
        assert sender == PERSONA
        assert recipients == ["peer"]
        assert kind == "chat"
        assert body == {"text": "最近どう？"}

    def test_prompt_lists_peer_candidates(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        """同格の名前をプロンプトに渡す。無いとモデルは実在名を書けず先頭へ偏る。"""

        class _FakeInbox:
            def send(self, *_a, **_kw):
                return ["m1"]

        _insert(sqlite_conn, "chat.message", 300)
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        self._run_with_peer(monkeypatch, ctx, _FakeInbox, peers=("aya", "betty"))

        assert "aya" in chat["prompt"]
        assert "betty" in chat["prompt"]

    def test_unknown_target_falls_back_to_first_peer(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        """モデルが実在しない名前を返しても壊れない。先頭の同格に落とす。"""
        sent: list[tuple] = []

        class _FakeInbox:
            def send(self, sender, recipients, kind, body, **_kw):
                sent.append((sender, recipients, kind, body))
                return ["m1"]

        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "chat", "target": "ghost", "content": "やあ"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        self._run_with_peer(monkeypatch, ctx, _FakeInbox, peers=("aya", "betty"))

        assert sent[0][1] == ["aya"]

    def test_chat_failure_is_contained(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        """予算切れ・宛先不明でも worker を落とさず、活動ログには失敗として残す。"""

        class _BrokenInbox:
            def send(self, *_a, **_kw):
                raise RuntimeError("起床の1日上限 20 を超える")

        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "chat", "target": "peer", "content": "やあ"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        self._run_with_peer(monkeypatch, ctx, _BrokenInbox)

        content = ctx.memory_service.create_memory.await_args.kwargs["content"]
        assert "(failed)" in content
        assert activity_worker.ACTED_EVENT in _acted(sqlite_conn)


class TestRecording:
    def test_creates_memory_and_event(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "move", "target": "書斎", "reason": "本を読みたい"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        _run(monkeypatch, ctx)

        ctx.memory_service.create_memory.assert_awaited_once()
        content = ctx.memory_service.create_memory.await_args.kwargs["content"]
        assert "move" in content
        assert activity_worker.ACTED_EVENT in _acted(sqlite_conn)

    def test_does_not_touch_emotion_flow(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "move", "target": "書斎"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        _run(monkeypatch, ctx)
        # 状態は読むだけ。更新系のサービスは呼ばない。
        ctx.persona_service.get_context.assert_called()
        assert not ctx.persona_service.update_context.called


def _activity_memory(content: str, minutes_ago: float):
    from nous.domain.memory.entities import Memory

    now = get_now()
    stamp = now - timedelta(minutes=minutes_ago)
    return Memory(key="m-self", content=content, created_at=stamp, updated_at=stamp)


class TestRecordShape:
    """reason（独り言）は記憶に載せない。連投は時間窓で畳む（kanban #266）。"""

    def test_reason_is_not_stored(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        reason = "眠気が強いから長丁場は避けて、これ一点に絞るよ"
        chat["text"] = json.dumps({"action": "move", "target": "書斎", "reason": reason})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        _run(monkeypatch, ctx)

        content = ctx.memory_service.create_memory.await_args.kwargs["content"]
        assert reason not in content
        assert content.startswith("自発活動: move (ok) 書斎")

    def test_same_action_and_subject_within_window_is_written_once(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "research", "question": "xukmi の research"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        ctx.memory_service.get_by_tags.return_value = Success(
            [_activity_memory("自発活動: research (ok) xukmi の research", 60)]
        )
        _run(monkeypatch, ctx)

        ctx.memory_service.create_memory.assert_not_awaited()

    def test_subject_outside_window_is_written_again(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "research", "question": "xukmi の research"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        ctx.memory_service.get_by_tags.return_value = Success(
            [_activity_memory("自発活動: research (ok) xukmi の research", 240)]
        )
        _run(monkeypatch, ctx)

        ctx.memory_service.create_memory.assert_awaited_once()

    def test_dedupe_lookup_failure_keeps_recording(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = json.dumps({"action": "move", "target": "書斎"})
        ctx = _ctx(sqlite_conn, autonomy_enabled=True)
        ctx.memory_service.get_by_tags.side_effect = RuntimeError("db down")
        _run(monkeypatch, ctx)

        ctx.memory_service.create_memory.assert_awaited_once()
        assert activity_worker.ACTED_EVENT in _acted(sqlite_conn)


class TestParse:
    def test_tolerates_prose_and_fences(self) -> None:
        text = 'はい。\n```json\n{"action": "nothing", "reason": "x"}\n```\n以上。'
        assert activity_worker.ActivityWorker._parse(text) == {"action": "nothing", "reason": "x"}

    def test_returns_none_without_json(self) -> None:
        assert activity_worker.ActivityWorker._parse("何もしない") is None

    def test_returns_none_on_broken_json(self) -> None:
        assert activity_worker.ActivityWorker._parse("{action: nothing}") is None


class TestStateText:
    def test_includes_place_and_emotion(self, sqlite_conn) -> None:
        ctx = _ctx(sqlite_conn)
        text = activity_worker.ActivityWorker()._state_text(ctx)
        assert "場所=書斎" in text
        assert "感情=curious" in text

    def test_empty_when_state_fails(self, sqlite_conn) -> None:
        from nous.domain.shared.result import Failure

        ctx = _ctx(sqlite_conn)
        ctx.persona_service.get_context.return_value = Failure(MagicMock())
        assert activity_worker.ActivityWorker()._state_text(ctx) == ""


class TestFailureDoesNotFreezeOrLoseLimits:
    """判断失敗で間隔を進めない・イベント記録失敗でも日次上限を守る（kanban #82 B3/B6）。"""

    def test_llm_failure_does_not_advance_check(self, sqlite_conn, chat, tools, monkeypatch) -> None:
        _insert(sqlite_conn, "chat.message", 300)
        chat["text"] = ""  # LLM 失敗／パース不能

        worker = _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True, activity_idle_minutes=120))

        assert worker._last_check == {}
        assert tools == []

    def test_unrecorded_action_counts_toward_daily_limit(self, sqlite_conn) -> None:
        now = get_now()
        worker = activity_worker.ActivityWorker()
        worker._acted_fallback[(PERSONA, now.date().isoformat())] = 2
        ctx = _ctx(sqlite_conn)

        assert worker._acted_today(ctx, now) == 2

    async def test_record_falls_back_when_event_insert_fails(self, sqlite_conn, monkeypatch) -> None:
        worker = activity_worker.ActivityWorker()
        ctx = _ctx(sqlite_conn)

        class _BrokenRepo:
            def __init__(self, *_a, **_kw) -> None:
                pass

            def insert(self, *_a, **_kw) -> None:
                raise RuntimeError("db down")

        monkeypatch.setattr(activity_worker, "SessionEventRepository", _BrokenRepo)

        assert await worker._record(ctx, "move", {"reason": "散歩"}, {"status": "ok"}) is False
        key = (PERSONA, get_now().date().isoformat())
        assert worker._acted_fallback[key] == 1


class TestChooseFailureIsLogged:
    """_choose の None 経路は黙って終わらない（無音失敗の計装、kanban #156）。"""

    def _patch_chat(self, monkeypatch, sse_lines: list[str]) -> None:
        class _FakeChat:
            def turn_events(self, *a, **kw):
                async def gen():
                    for line in sse_lines:
                        yield line

                return gen()

        monkeypatch.setattr(activity_worker, "ChatService", _FakeChat)

    def test_llm_error_sse_is_warned(self, sqlite_conn, tools, monkeypatch, caplog) -> None:
        from nous.application.chat.events import ErrorSSE

        self._patch_chat(monkeypatch, [ErrorSSE(message="upstream 502").to_sse()])
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))

        assert "choose failed" in caplog.text
        assert "upstream 502" in caplog.text

    def test_unparsable_reply_is_warned(self, sqlite_conn, tools, monkeypatch, caplog) -> None:
        from nous.application.chat.events import TextDeltaSSE

        self._patch_chat(monkeypatch, [TextDeltaSSE(content="何もしない").to_sse()])
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))

        assert "choose failed" in caplog.text
        assert "何もしない" in caplog.text

    def test_empty_reply_is_warned(self, sqlite_conn, tools, monkeypatch, caplog) -> None:
        self._patch_chat(monkeypatch, [])
        _insert(sqlite_conn, "chat.message", 300)
        _run(monkeypatch, _ctx(sqlite_conn, autonomy_enabled=True))

        assert "choose failed" in caplog.text
        assert "empty" in caplog.text
