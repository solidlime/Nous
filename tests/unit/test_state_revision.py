"""状態更新の revision 方式（#217 / 設計: docs/ops/state-revision-design.md）。

`context_state` は bi-temporal 追記だが楽観ロックが無く、同じ key を2人が書くと
2行積まれて後勝ちになる。ここでは段階 A（列とマイグレーション）と B
（expected_revision による衝突検出）を固定する。
"""

from __future__ import annotations

from typing import Any

import pytest

from nous.domain.persona.service import PersonaService
from nous.domain.shared.errors import ConflictError
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.sqlite.persona_repo import SQLitePersonaRepository
from nous.models.persona import PersonaState

PERSONA = "test_persona"


def _unwrap(result: Any) -> Any:
    """Result の値を取り出す（テスト専用。pyright と mypy の両方が絞れる形で）。"""
    assert isinstance(result, Success), result
    return result.value


@pytest.fixture
def persona_repo(sqlite_conn):
    return SQLitePersonaRepository(sqlite_conn)


@pytest.fixture
def service(persona_repo):
    return PersonaService(persona_repo)


# ---------------------------------------------------------------------------
# 段階 A: revision 列とマイグレーション
# ---------------------------------------------------------------------------


class TestRevisionColumn:
    def test_schema_has_revision_column(self, persona_repo, sqlite_conn):
        """新規 DB の context_state に revision がある。"""
        cols = {row[1] for row in sqlite_conn.get_memory_db().execute("PRAGMA table_info(context_state)").fetchall()}
        assert "revision" in cols

    def test_existing_db_gets_revision_defaulting_to_zero(self, sqlite_conn):
        """既存行は migration で 0 が埋まる（backfill 不要）。

        `run_migrations` 全体ではなく v16 単体を当てる（他版本は前方の表を
        前提にしており、ここで見たいのは「列を足して既存行が 0 になるか」だけ）。
        """
        from nous.infrastructure.sqlite.migrations import _migrate_add_context_state_revision_v16

        db = sqlite_conn.get_memory_db()
        # revision 列を持たない旧 shape に付け替える
        db.execute("ALTER TABLE context_state RENAME TO context_state_new")
        db.execute(
            """
            CREATE TABLE context_state (
                persona TEXT NOT NULL, key TEXT NOT NULL, value TEXT,
                valid_from TEXT NOT NULL, valid_until TEXT,
                change_source TEXT, author_note TEXT,
                author_note_frequency TEXT DEFAULT 'always',
                PRIMARY KEY (persona, key, valid_from)
            )
            """
        )
        db.execute("DROP TABLE context_state_new")
        db.execute(
            "INSERT INTO context_state (persona, key, value, valid_from) VALUES (?, 'fatigue', '0.4', '2026-01-01T00:00:00+00:00')",
            (PERSONA,),
        )
        db.commit()

        _migrate_add_context_state_revision_v16(db, PERSONA)

        row = db.execute(
            "SELECT revision FROM context_state WHERE persona = ? AND key = 'fatigue'", (PERSONA,)
        ).fetchone()
        assert row is not None
        assert row["revision"] == 0

    def test_migration_is_idempotent(self, sqlite_conn):
        from nous.infrastructure.sqlite.migrations import _migrate_add_context_state_revision_v16

        db = sqlite_conn.get_memory_db()
        _migrate_add_context_state_revision_v16(db, PERSONA)  # 既に列がある
        _migrate_add_context_state_revision_v16(db, PERSONA)
        cols = [row[1] for row in db.execute("PRAGMA table_info(context_state)").fetchall()]
        assert cols.count("revision") == 1


# ---------------------------------------------------------------------------
# 段階 B: 楽観ロック
# ---------------------------------------------------------------------------


class TestRevisionIncrement:
    def test_first_write_starts_at_zero(self, persona_repo):
        assert persona_repo.update_state(PERSONA, "fatigue", "0.1").value == 0

    def test_revision_increments_per_key(self, persona_repo):
        persona_repo.update_state(PERSONA, "fatigue", "0.1")
        assert persona_repo.update_state(PERSONA, "fatigue", "0.2").value == 1
        assert persona_repo.update_state(PERSONA, "fatigue", "0.3").value == 2

    def test_revision_is_per_key_not_global(self, persona_repo):
        """key を跨いだ比較に意味は無い（それぞれ 0 から始まる）。"""
        assert persona_repo.update_state(PERSONA, "fatigue", "0.1").value == 0
        assert persona_repo.update_state(PERSONA, "warmth", "0.2").value == 0

    def test_revision_is_per_persona(self, persona_repo):
        assert persona_repo.update_state(PERSONA, "fatigue", "0.1").value == 0
        assert persona_repo.update_state("other", "fatigue", "0.9").value == 0

    def test_get_state_revision_returns_none_when_missing(self, persona_repo):
        assert persona_repo.get_state_revision(PERSONA, "never_written").value is None

    def test_get_state_revision_tracks_latest(self, persona_repo):
        persona_repo.update_state(PERSONA, "fatigue", "0.1")
        persona_repo.update_state(PERSONA, "fatigue", "0.2")
        assert persona_repo.get_state_revision(PERSONA, "fatigue").value == 1


class TestOptimisticLock:
    def test_matching_revision_succeeds(self, persona_repo):
        persona_repo.update_state(PERSONA, "fatigue", "0.1")  # revision 0
        result = persona_repo.update_state(PERSONA, "fatigue", "0.2", expected_revision=0)
        assert result.is_ok
        assert result.value == 1

    def test_stale_revision_conflicts(self, persona_repo):
        persona_repo.update_state(PERSONA, "fatigue", "0.1")  # revision 0
        persona_repo.update_state(PERSONA, "fatigue", "0.2")  # revision 1
        result = persona_repo.update_state(PERSONA, "fatigue", "0.3", expected_revision=0)
        assert not result.is_ok
        assert isinstance(result.error, ConflictError)
        assert result.error.expected == 0
        assert result.error.actual == 1

    def test_conflict_writes_nothing(self, persona_repo):
        """衝突したら1行も積まない（捨てる方が安全）。"""
        persona_repo.update_state(PERSONA, "fatigue", "0.1")
        persona_repo.update_state(PERSONA, "fatigue", "0.2")
        persona_repo.update_state(PERSONA, "fatigue", "0.3", expected_revision=0)

        state = persona_repo.get_current_state(PERSONA).value
        assert state.fatigue == pytest.approx(0.2, abs=0.01)
        assert persona_repo.get_state_revision(PERSONA, "fatigue").value == 1

    def test_no_expected_revision_keeps_last_write_wins(self, persona_repo):
        """None は従来どおり（既存の呼び手を壊さない）。"""
        persona_repo.update_state(PERSONA, "fatigue", "0.1")
        persona_repo.update_state(PERSONA, "fatigue", "0.2")
        assert persona_repo.update_state(PERSONA, "fatigue", "0.3").is_ok
        assert persona_repo.get_current_state(PERSONA).value.fatigue == pytest.approx(0.3, abs=0.01)

    def test_fresh_key_with_expected_zero_succeeds(self, persona_repo):
        """未書き込み key は revision 0 扱い。"""
        assert persona_repo.update_state(PERSONA, "new_key", "v", expected_revision=0).is_ok

    def test_conflict_keeps_history_intact(self, persona_repo, sqlite_conn):
        """bi-temporal の履歴は壊さない（閉じた行も増えない）。"""
        db = sqlite_conn.get_memory_db()

        def rows() -> int:
            return db.execute(
                "SELECT COUNT(*) AS c FROM context_state WHERE persona = ? AND key = 'fatigue'", (PERSONA,)
            ).fetchone()["c"]

        persona_repo.update_state(PERSONA, "fatigue", "0.1")
        persona_repo.update_state(PERSONA, "fatigue", "0.2")
        before = rows()
        persona_repo.update_state(PERSONA, "fatigue", "0.3", expected_revision=0)
        assert rows() == before


# ---------------------------------------------------------------------------
# service 層
# ---------------------------------------------------------------------------


class TestServiceRevision:
    def test_update_state_surfaces_revision(self, service):
        assert service.update_state(PERSONA, "appearance", "黒いドレス").value == 0

    def test_update_physical_state_conflict_writes_nothing(self, service):
        service.update_physical_state(PERSONA, fatigue=0.1, warmth=0.2)
        revisions = {k: service.get_state_revision(PERSONA, k) for k in ("fatigue", "warmth")}

        # warmth だけ誰かに書かれた状況を作る
        service.update_physical_state(PERSONA, warmth=0.9)

        result = service.update_physical_state(
            PERSONA,
            expected_revisions={"fatigue": revisions["fatigue"], "warmth": revisions["warmth"]},
            fatigue=0.7,
            warmth=0.8,
        )
        assert not result.is_ok
        assert isinstance(result.error, ConflictError)
        # 部分適用しない: fatigue も書かれていない
        state = service.get_context(PERSONA).value
        assert state.fatigue == pytest.approx(0.1, abs=0.01)
        assert state.warmth == pytest.approx(0.9, abs=0.01)

    def test_update_physical_state_without_revisions_is_unconditional(self, service):
        service.update_physical_state(PERSONA, fatigue=0.1)
        assert service.update_physical_state(PERSONA, fatigue=0.5).is_ok
        assert service.get_context(PERSONA).value.fatigue == pytest.approx(0.5, abs=0.01)

    def test_relationship_still_returns_result_none(self, service):
        result = service.update_relationship(PERSONA, "親密")
        assert result.is_ok
        assert result.value is None


# ---------------------------------------------------------------------------
# 段階 C: 書き手への配線（revision を渡しているか）
# ---------------------------------------------------------------------------


class _StubPersonaService:
    """`_apply_context_update` が実際に何を渡すかだけを見る薄い代役。"""

    def __init__(self, revisions: dict[str, int | None], context: Any = None):
        self._revisions = revisions
        self._context = context
        self.calls: list[dict] = []

    def get_context(self, persona):  # noqa: ANN001, ARG002
        return Success(self._context)

    def get_state_revisions(self, persona, keys):  # noqa: ANN001, ARG002
        return {k: self._revisions.get(k) for k in keys}

    def update_physical_state(self, persona, **kwargs):  # noqa: ANN001, ARG002
        self.calls.append(kwargs)
        return Success(None)

    def update_relationship(self, persona, value):  # noqa: ANN001, ARG002
        return Success(None)


def _ctx_with(service) -> Any:
    from unittest.mock import MagicMock

    ctx = MagicMock()
    ctx.persona_service = service
    ctx.relationship_repo = None
    return ctx


class TestChatExtractionWiring:
    """ターン後抽出（memory_extractor）が楽観ロックを渡すか。"""

    @pytest.mark.asyncio
    async def test_body_update_passes_current_revision(self):
        from nous.application.memory.extraction.extractor import _apply_context_update

        service = _StubPersonaService(
            {"fatigue": 7},
            PersonaState(persona=PERSONA, fatigue=0.2, warmth=0.5, arousal=0.5),
        )
        ctx = _ctx_with(service)

        await _apply_context_update(ctx, PERSONA, {"fatigue": 0.7}, False, False, False, False)

        body_calls = [c for c in service.calls if "fatigue" in c]
        assert body_calls, "fatigue の書き込みが無い"
        assert body_calls[0]["expected_revisions"] == {"fatigue": 7}

    @pytest.mark.asyncio
    async def test_conflict_is_logged_and_swallowed(self, caplog):
        """衝突してもターンは落とさない（状態更新だけが捨てられる）。"""
        from nous.application.memory.extraction.extractor import _apply_context_update

        class _Conflicting(_StubPersonaService):
            def update_physical_state(self, persona, **kwargs) -> Any:  # noqa: ANN001, ARG002
                self.calls.append(kwargs)
                return Failure(ConflictError("stale"))

        service = _Conflicting(
            {"fatigue": 1},
            PersonaState(persona=PERSONA, fatigue=0.2, warmth=0.5, arousal=0.5),
        )
        ctx = _ctx_with(service)

        with caplog.at_level("WARNING"):
            await _apply_context_update(ctx, PERSONA, {"fatigue": 0.9}, False, False, False, False)

        assert any("conflict" in r.message.lower() for r in caplog.records)

    @pytest.mark.asyncio
    async def test_skipped_body_writes_carry_no_revisions(self):
        """``skip_body`` のターンは状態を書かない（revision の取り違えも起きない）。"""
        from nous.application.memory.extraction.extractor import _apply_context_update

        service = _StubPersonaService({"fatigue": 3})
        ctx = _ctx_with(service)

        await _apply_context_update(ctx, PERSONA, {"fatigue": 0.9}, False, True, False, False)

        assert not [c for c in service.calls if "fatigue" in c]


class TestHookExtractionWiring:
    """hook 経由の抽出も同じ配線を通るか。"""

    @pytest.mark.asyncio
    async def test_hook_passes_current_revision(self):
        from nous.application.hooks.memory_extraction import _apply_context_update as hook_apply

        service = _StubPersonaService(
            {"fatigue": 4},
            PersonaState(persona=PERSONA, fatigue=0.3, warmth=0.5, arousal=0.5),
        )
        ctx = _ctx_with(service)

        hook_apply(ctx, PERSONA, {"fatigue": 0.6}, [])

        body_calls = [c for c in service.calls if "fatigue" in c]
        assert body_calls, "hook 経由の fatigue 書き込みが無い"
        assert body_calls[0]["expected_revisions"] == {"fatigue": 4}


# ---------------------------------------------------------------------------
# 段階 E: 実際に衝突が起きるか（実 SQLite・2接続で再現する）
# ---------------------------------------------------------------------------


class TestRealRace:
    """2つの接続が同じ revision を読んでから書き合う、という実際の並びを再現する。

    実データ（本番 herta、21,676 行）では change_source が全行 NULL で、誰が
    書いたか復元できなかった。同じ key が 1 秒以内に2回書かれた例は fatigue で
    13 対あり、すべて等步長の連続 tick（同一書き手の逐次）で、値の重複は 0 件。
    つまり「衝突した証拠」は履歴からは取れない（ガードが無いので静かに上書き
    される）。ここでは履歴ではなく、**同じ手順を2接続で踏んで** 衝突が検出
    できることを直接示す。
    """

    def test_two_connections_racing_lose_one_update_without_guard(self, tmp_path):
        """ガード無し（従来）: 後勝ち。片方の delta が消える。"""
        from nous.infrastructure.sqlite.connection import SQLiteConnection

        a = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
        b = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
        try:
            a.initialize_schema()
            repo_a = SQLitePersonaRepository(a)
            repo_b = SQLitePersonaRepository(b)

            repo_a.update_state(PERSONA, "fatigue", "0.1000")
            # 2人が同じ 0.1 を読んで、それぞれ +0.01 と +0.02 を足す
            repo_a.update_state(PERSONA, "fatigue", "0.1100")
            repo_b.update_state(PERSONA, "fatigue", "0.1200")

            # 本当なら 0.13 になるはずが、0.12 で終わる = 片方の加算が消えた
            final = _unwrap(repo_a.get_current_state(PERSONA)).fatigue
            assert final == pytest.approx(0.12, abs=1e-6)
        finally:
            a.close()
            b.close()

    def test_two_connections_racing_detects_conflict_with_guard(self, tmp_path):
        """ガード有り: 後から書いた方が ConflictError で落ちる（静かに消えない）。"""
        from nous.infrastructure.sqlite.connection import SQLiteConnection

        a = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
        b = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
        try:
            a.initialize_schema()
            repo_a = SQLitePersonaRepository(a)
            repo_b = SQLitePersonaRepository(b)

            repo_a.update_state(PERSONA, "fatigue", "0.1000")
            seen_a = _unwrap(repo_a.get_state_revision(PERSONA, "fatigue"))
            seen_b = _unwrap(repo_b.get_state_revision(PERSONA, "fatigue"))
            assert seen_a == seen_b == 0, "2人とも同じ revision を見ている前提"

            assert repo_a.update_state(PERSONA, "fatigue", "0.1100", expected_revision=seen_a).is_ok

            lost = repo_b.update_state(PERSONA, "fatigue", "0.1200", expected_revision=seen_b)
            assert isinstance(lost, Failure)
            assert isinstance(lost.error, ConflictError)
            assert lost.error.expected == 0
            assert lost.error.actual == 1
        finally:
            a.close()
            b.close()

    def test_bulk_revision_read_matches_single_reads(self, persona_repo):
        """複数 key の一括読みが単体読みと一致する（配線の前提）。"""
        persona_repo.update_state(PERSONA, "fatigue", "0.1")
        persona_repo.update_state(PERSONA, "fatigue", "0.2")
        persona_repo.update_state(PERSONA, "warmth", "0.5")

        bulk = _unwrap(persona_repo.get_state_revisions(PERSONA, ["fatigue", "warmth", "arousal"]))
        assert bulk["fatigue"] == 1
        assert bulk["warmth"] == 0
        assert bulk["arousal"] is None, "未書き込み key は None（repo は 0 に丸めない）"


# ---------------------------------------------------------------------------
# 12.5.6: 「確認したが変化なし」と「実行していない」を区別する
# ---------------------------------------------------------------------------


class TestStateChecked:
    """``last_checked_at``（見た時刻）は ``last_state_update``（値が変わった時刻）と別。

    計画書 12.5.6 の要求: 抽出が成功して空を返したときに値が動かないのは正常だが、
    それと「抽出が走っていない」が同じ見た目になってはいけない。
    """

    def test_mark_state_checked_sets_last_checked_at(self, service):
        service.mark_state_checked(PERSONA)
        state = _unwrap(service.get_context(PERSONA))
        assert state.last_checked_at is not None

    def test_mark_state_checked_does_not_touch_last_state_update(self, service):
        """「見た」だけで「変わった」にはしない（値の捏造を避ける）。"""
        service.mark_state_checked(PERSONA)
        state = _unwrap(service.get_context(PERSONA))
        assert state.last_state_update is None

    def test_value_change_still_moves_last_state_update(self, service):
        """従来の意味は保つ: 値を書けば last_state_update が進む。"""
        service.update_physical_state(PERSONA, fatigue=0.3)
        state = _unwrap(service.get_context(PERSONA))
        assert state.last_state_update is not None

    def test_already_applied_check_is_independent_of_never_checked(self, service):
        """変化なし（見たが値は同じ）と未実行（一度も見ていない）が区別できる。"""
        never = _unwrap(service.get_context(PERSONA))
        assert never.last_checked_at is None and never.last_state_update is None

        service.mark_state_checked(PERSONA)
        unchanged = _unwrap(service.get_context(PERSONA))
        assert unchanged.last_checked_at is not None
        assert unchanged.last_state_update is None, "値は変わっていないので進まない"
