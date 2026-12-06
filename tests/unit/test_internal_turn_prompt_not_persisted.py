"""内部ターン（activity:/proactive:/self:）の判断プロンプトをユーザーの履歴に出さない。

kanban #248 実測: 自発ターンのプロンプト文字列（「〜分ひとりでいる」「〜分話していない」）が
フィードとチャット履歴に延々と並んだ。原因は ``ChatService._pi_turn_events`` が
全ターン一律で ``chat.message`` を publish し、プロンプトを user メッセージとして
``chat_sessions`` に保存していたこと。内部の判断プロンプトはユーザーの発話ではない。

kanban #252 追記: 内部かどうかの判定は **呼び出し元**が ``internal=True`` で渡す。
セッション ID の接頭辞は保存可否に使わない（旧内部窓にユーザーが投稿したら普通に保存する）。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from nous.application.chat import service as service_module
from nous.application.chat.pi_rpc_bridge import INTERNAL_TURN_MARK
from nous.application.chat.service import ChatService

ACTIVITY_PROMPT = "今 2026-12-06 10:55、7443分ひとりでいる。\n今の自分: 場所=自室"
PROACTIVE_PROMPT = "今 2026-12-06 10:55。7442分話していない。自分から話しかけるなら1〜2文で書け。"
LEAK_MARKS = ("分ひとりでいる", "分話していない")
REPLY = "うん"


def _config(summarize: bool = False) -> MagicMock:
    config = MagicMock()
    config.max_stored_messages = 200
    config.session_summarize = summarize
    config.tool_result_max_chars = 4000
    config.max_tool_calls = 5
    config.max_tool_rounds = 5
    config.mental_model_enabled = False
    return config


class _Bridge:
    """本文を 1 つだけ流す偽の橋。pi へ実際に渡した message を記録する。"""

    dialog_timeout = 1.0
    sent: list[str] = []

    async def stream_turn(
        self,
        persona,
        message,
        on_dialog=None,
        text_sink=None,
        usage_sink=None,
        tool_result_max_chars=4000,
        max_tool_calls=0,
        max_tool_rounds=0,
    ):
        _Bridge.sent.append(message)
        if text_sink is not None:
            text_sink.append(REPLY)
        yield 'data: {"type": "text_delta", "content": "うん"}\n\n'

    async def shutdown(self):
        return None


class _Session:
    evict_callback = None

    def __init__(self, added: list[tuple]) -> None:
        self._added = added

    def add(self, role, content, now, **kwargs):
        self._added.append((role, content, kwargs))
        return f"{role}-1"

    def flush(self):
        return None


class _Run:
    """1 ターン走らせた結果の観測値。"""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict]] = []
        self.added: list[tuple] = []
        self.created: list[dict] = []
        self.sessions: list[_Session] = []


async def _run(session_id: str, prompt: str, *, internal: bool = False, summarize: bool = False) -> _Run:
    run = _Run()
    _Bridge.sent = []

    def _get_or_create(persona, sid, max_messages=200, db=None):
        run.created.append({"session_id": sid, "db": db})
        session = _Session(run.added)
        run.sessions.append(session)
        return session

    ctx = MagicMock()
    ctx.persona = "herta"
    ctx.connection.get_memory_db.return_value = object()

    async def _publish(event_type, payload):
        run.published.append((event_type, payload))

    ctx.event_bus.publish = _publish

    with (
        patch.object(service_module._session_manager, "get_or_create", side_effect=_get_or_create),
        patch("nous.application.chat.pi_rpc_bridge.get_bridge", return_value=_Bridge()),
    ):
        svc = ChatService()
        [c async for c in svc._pi_turn_events(ctx, _config(summarize), session_id, prompt, "t1", [], internal=internal)]
    return run


def _leaked(run: _Run) -> list[str]:
    """プロンプト文字列が残った場所の一覧。"""
    found: list[str] = []
    for event_type, payload in run.published:
        content = str(payload.get("content") or "")
        if any(mark in content for mark in LEAK_MARKS):
            found.append(f"event:{event_type}:{content[:40]}")
    for role, content, _kwargs in run.added:
        if any(mark in str(content) for mark in LEAK_MARKS):
            found.append(f"session:{role}:{str(content)[:40]}")
    return found


class TestInternalPromptIsNotRecorded:
    async def test_activity_prompt_never_reaches_feed_or_history(self) -> None:
        """activity の判断プロンプトは chat.message にも履歴にも出ない。"""
        r = await _run("activity:2026-12-06", ACTIVITY_PROMPT, internal=True)

        assert _leaked(r) == []
        assert [e for e, _ in r.published if e == "chat.message"] == []
        assert [m for m in r.added if m[0] == "user"] == [], "内部プロンプトが user メッセージとして残っている"
        # 表示用の履歴（chat_sessions）に書かない = セッション一覧にも出ない。
        assert r.created[0]["db"] is None
        assert [m for m in r.added if m[0] == "assistant"], "応答は窓に積む（表示しないだけ）"

    async def test_proactive_prompt_never_reaches_feed_or_history(self) -> None:
        r = await _run("proactive:2026-12-06", PROACTIVE_PROMPT, internal=True)

        assert _leaked(r) == []
        assert [e for e, _ in r.published if e == "chat.message"] == []
        assert r.created[0]["db"] is None

    async def test_main_turn_still_records_the_user_message(self) -> None:
        """ユーザーの本物の発言は従来どおり feed と履歴に残る（黙らせすぎない）。"""
        r = await _run("main", "おはよう")

        assert "chat.message" in [e for e, _ in r.published]
        assert r.created[0]["db"] is not None
        users = [m for m in r.added if m[0] == "user"]
        assert users and users[0][1] == "おはよう"


class TestInternalTurnPublishesNothingVisible:
    """内部ターンの応答もフィードに流さない（activity の判断 JSON・proactive の <silent>）。"""

    async def test_internal_response_is_not_published(self) -> None:
        r = await _run("activity:2026-12-06", ACTIVITY_PROMPT, internal=True)

        assert [e for e, _ in r.published if e == "chat.llm_response"] == []

    async def test_main_response_is_published(self) -> None:
        r = await _run("main", "おはよう")

        assert [e for e, _ in r.published if e == "chat.llm_response"] != []

    async def test_internal_turn_does_not_summarize(self) -> None:
        """内部窓のあふれで要約 LLM を呼ばない（session_summary の保存もしない）。"""
        r = await _run("activity:2026-12-06", ACTIVITY_PROMPT, internal=True, summarize=True)

        assert r.sessions[0].evict_callback is None

    async def test_main_turn_still_wires_the_evict_callback(self) -> None:
        r = await _run("main", "おはよう", summarize=True)

        assert r.sessions[0].evict_callback is not None


class TestInternalMarkReachesPi:
    """pi へ渡すターンに印を付ける（拡張が turn.completed に internal: true を載せる）。"""

    async def test_internal_turn_is_marked(self) -> None:
        await _run("activity:2026-12-06", ACTIVITY_PROMPT, internal=True)

        assert _Bridge.sent and _Bridge.sent[0].startswith(INTERNAL_TURN_MARK)

    async def test_user_turn_is_not_marked(self) -> None:
        await _run("main", "おはよう")

        assert _Bridge.sent and not _Bridge.sent[0].startswith(INTERNAL_TURN_MARK)


class TestLegacyInternalWindowIsNotSpecial:
    """旧内部窓（activity: 等）はただのセッション ID。ユーザーの投稿を捨てない。"""

    def test_cached_window_is_reconnected_to_the_db(self) -> None:
        """内部ターンが db=None で作った窓に後からユーザーが投稿しても保存される。"""
        import sqlite3

        from nous.application.chat.session_manager import SessionManager
        from nous.domain.shared.time_utils import get_now

        db = sqlite3.connect(":memory:")
        manager = SessionManager()
        manager.get_or_create("herta", "activity:2026-12-06")
        window = manager.get_or_create("herta", "activity:2026-12-06", db=db)
        window.add("user", "おはよう", get_now())
        window.flush()
        manager.clear("herta", "activity:2026-12-06")

        rows = SessionManager.get_messages(db, "herta", "activity:2026-12-06")
        assert rows and rows[-1]["content"] == "おはよう"

    async def test_user_post_into_legacy_internal_window_is_saved(self) -> None:
        r = await _run("activity:2026-12-06", "おはよう")

        assert r.created[0]["db"] is not None
        users = [m for m in r.added if m[0] == "user"]
        assert users and users[0][1] == "おはよう"
        assert "chat.message" in [e for e, _ in r.published]
