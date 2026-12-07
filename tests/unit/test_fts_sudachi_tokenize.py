"""Tests for Sudachi-based FTS tokenization (morpheme-level Japanese FTS).

Hermetic: the Sudachi tokenizer is replaced by a deterministic fake
(char-split for CJK runs) so tests never depend on the 207MB dictionary.
The real-dictionary path is verified live (docs/archive/reviews/2026-09-19-full-feature-review.md §8).
"""

from __future__ import annotations

import re

import pytest

from nous.domain.memory.entities import Memory
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.sqlite import fts_tokenize
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.sqlite.migrations import run_migrations

PERSONA = "test_fts_sudachi"


def _fake_tokenize(text: str) -> str:
    """Deterministic fake: split CJK runs into single chars, keep latin runs."""
    parts: list[str] = []
    for run in re.findall(r"[^\s]+", text):
        buf = ""
        prev_cjk = False
        for ch in run:
            cjk = "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"
            if cjk:
                if buf and not prev_cjk:
                    parts.append(buf)
                    buf = ""
                parts.append(ch)
                prev_cjk = True
            else:
                if prev_cjk:
                    prev_cjk = False
                buf += ch
        if buf:
            parts.append(buf)
    return " ".join(parts)


@pytest.fixture()
def fake_sudachi(monkeypatch):
    monkeypatch.setattr(fts_tokenize, "_get_tokenizer", lambda: object())
    monkeypatch.setattr(fts_tokenize, "tokenize_for_fts", _fake_tokenize)
    # クエリ側（#260）も同じ分割に揃える。揃えないと索引とクエリの語がずれる。
    monkeypatch.setattr(fts_tokenize, "query_terms_for_fts", lambda text: _fake_tokenize(text).split())


@pytest.fixture()
def repo(tmp_path, fake_sudachi):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
    conn.initialize_schema()
    try:
        yield SQLiteMemoryRepository(conn)
    finally:
        conn.close()


def _mem(key: str, content: str) -> Memory:
    now = get_now()
    return Memory(key=key, content=content, created_at=now, updated_at=now)


class TestFTSMorphemeSearch:
    def test_morpheme_query_matches_saved_memory(self, repo):
        """CJK 連結クエリ（助詞なし）でも Sudachi 形態素で一致する。"""
        repo.save(_mem("m1", "itestは量子テレポーテーションの実験に成功した"))

        result = repo.search_fts("量子テレポーテーション実験", top_k=5)
        assert result.is_ok
        keys = [m.key for m, _ in result.value]
        assert keys == ["m1"]

    def test_update_retokenizes_index(self, repo):
        """content 更新時に FTS 行も再トークン化される。"""
        repo.save(_mem("m2", "古い内容についての記憶"))
        repo.update("m2", content="珊瑚礁の白化現象を調査した")

        new_hit = [m.key for m, _ in repo.search_fts("珊瑚礁 白化", top_k=5).value]
        old_hit = [m.key for m, _ in repo.search_fts("古い内容", top_k=5).value]
        assert new_hit == ["m2"]
        assert old_hit == []

    def test_query_sanitizer_segments_terms(self, repo, fake_sudachi):
        """_sanitize_fts_query がトークン単位の AND に展開する。"""
        q = SQLiteMemoryRepository._sanitize_fts_query("量子テレポーテーション実験")
        assert (
            q
            == '"量" AND "子" AND "テ" AND "レ" AND "ポ" AND "ー" AND "テ" AND "ー" AND "シ" AND "ョ" AND "ン" AND "実" AND "験"'
        )

    def test_fallback_keeps_raw_terms_without_tokenizer(self, repo, monkeypatch):
        """トークナイザー無しでは従来通りの引用 AND を返す（劣化フォールバック）。"""
        monkeypatch.setattr(fts_tokenize, "_get_tokenizer", lambda: None)
        repo.save(_mem("m3", "plain ascii content"))
        hit = [m.key for m, _ in repo.search_fts("ascii content", top_k=5).value]
        assert hit == ["m3"]


class TestFTSScoreMonotonicity:
    def test_score_is_monotonic_in_relevance(self, repo):
        """関連度が高い記憶ほど大きい score を返す（RRF の rank 順と一致）。

        回帰: 以前は ``1/(1+|bm25|)`` で逆転しており、ORDER BY rank の 1 位
        （最も関連度が高い）記憶が最小 score になっていた。
        """
        # filler を入れて "確" / "認" の idf を正にし、bm25 差を有意にする
        for i in range(6):
            repo.save(_mem(f"filler{i}", "ダミー残タスク"))
        repo.save(_mem("m_low", "確認"))
        repo.save(_mem("m_high", "確認 確認 確認 確認 確認 確認"))

        result = repo.search_fts("確認", top_k=5)
        assert result.is_ok
        scored = result.value
        assert len(scored) == 2
        scores = [s for _, s in scored]
        assert scores[0] > scores[-1], f"relevance order inverted: {scores}"
        assert all(a >= b for a, b in zip(scores, scores[1:], strict=False))
        assert scored[0][0].key == "m_high"
        assert all(0.0 <= s <= 1.0 for s in scores)


class TestTokenizeFallback:
    def test_tokenize_for_fts_returns_input_when_load_fails(self, monkeypatch):
        monkeypatch.setattr(fts_tokenize, "_tokenizer", None)
        monkeypatch.setattr(fts_tokenize, "_load_failed", True)
        assert fts_tokenize.tokenize_for_fts("そのまま返す") == "そのまま返す"


class TestMigrationV10Retokenize:
    def test_v10_retokenizes_existing_raw_rows(self, tmp_path, fake_sudachi):
        """既存 DB の raw FTS 行が v10 マイグレーションで再トークン化される。"""
        conn = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
        conn.initialize_schema()
        db = conn.get_memory_db()
        try:
            # まず 1 件保存（fake トークナイザで FTS 行が作られる）
            repo = SQLiteMemoryRepository(conn)
            now = get_now()
            repo.save(Memory(key="m10", content="珊瑚礁の白化現象", created_at=now, updated_at=now))
            # v9 適用済みの状態を作り、FTS 行を raw のまま差し戻す
            db.execute("DELETE FROM memories_fts")
            db.execute(
                "INSERT INTO memories_fts(rowid, content, memories_key) SELECT rowid, content, key FROM memories"
            )
            db.execute("DELETE FROM _migration_version WHERE version >= 10")
            db.commit()

            run_migrations(db, PERSONA)

            rows = db.execute("SELECT content FROM memories_fts").fetchall()
            assert rows, "FTS rows must survive the migration"
            for row in rows:
                assert " " in row["content"], "row must be re-tokenized (space-separated)"
        finally:
            conn.close()


class TestFTSNoGhostRows:
    """INSERT OR REPLACE の暗黙 DELETE でも FTS が同期されること（kanban #74）。

    REPLACE は接続既定（recursive_triggers=OFF）だと DELETE トリガを発火せず、
    同じ key の古い FTS 行が残って検索が重複する。
    """

    def _count(self, repo) -> int:
        row = repo._db.execute("SELECT COUNT(*) AS c FROM memories_fts").fetchone()
        return int(row["c"])

    def test_save_twice_leaves_one_index_row(self, repo):
        repo.save(_mem("m1", "一度目の内容"))
        repo.save(_mem("m1", "二度目の内容"))
        assert self._count(repo) == 1

    def test_resave_replaces_search_target(self, repo):
        repo.save(_mem("m1", "古い内容についての記憶"))
        repo.save(_mem("m1", "珊瑚礁の白化現象を調査した"))
        new_hit = [m.key for m, _ in repo.search_fts("珊瑚礁 白化", top_k=5).value]
        old_hit = [m.key for m, _ in repo.search_fts("古い内容", top_k=5).value]
        assert new_hit == ["m1"]
        assert old_hit == []

    def test_meta_update_keeps_sudachi_tokens(self, repo):
        # tags だけ更新しても au トリガが raw content を入れ直すので、
        # 再トークン化しないと分割済みの索引が生テキストに戻ってしまう。
        repo.save(_mem("m1", "量子テレポーテーションの実験に成功した"))
        repo.update("m1", tags=["量子"])

        row = repo._db.execute("SELECT content FROM memories_fts WHERE memories_key = 'm1'").fetchone()
        assert row["content"] == _fake_tokenize("量子テレポーテーションの実験に成功した")
        assert [m.key for m, _ in repo.search_fts("量子テレポーテーション実験", top_k=5).value] == ["m1"]

    def test_migration_prunes_ghost_rows(self, repo):
        # 旧バージョンが残した幽霊行を migration が掃除する。
        repo.save(_mem("m1", "生きている記憶"))
        repo._db.execute("INSERT INTO memories_fts(rowid, content, memories_key) VALUES (9999, 'ghost', 'm1')")
        assert self._count(repo) == 2

        from nous.infrastructure.sqlite.migrations import _migrate_fts_prune_ghosts_v14

        _migrate_fts_prune_ghosts_v14(repo._db, PERSONA)
        assert self._count(repo) == 1


@pytest.mark.skipif(
    fts_tokenize._get_tokenizer() is None, reason="Sudachi 辞書が無い環境では分割できない"
)
class TestQueryTermFiltering:
    """クエリ側は助詞・記号を落とす（#260）。索引側の分割は変えない。"""

    def test_particles_are_dropped(self):
        assert fts_tokenize.query_terms_for_fts("nous の検索精度") == ["nous", "検索", "精度"]

    def test_negative_auxiliary_is_kept(self):
        # 助動詞「ない」を落とすと「死んでないか」の否定が消えて意味が壊れる。
        terms = fts_tokenize.query_terms_for_fts("拡張が死んでないか")
        assert "ない" in terms or any("な" in t for t in terms)
        assert "が" not in terms

    def test_sanitize_expands_to_and_of_content_terms(self):
        q = SQLiteMemoryRepository._sanitize_fts_query("nous の検索精度")
        assert q == '"nous" AND "検索" AND "精度"'

    def test_sanitize_falls_back_to_raw_terms_when_all_particles(self):
        assert SQLiteMemoryRepository._sanitize_fts_query("の") == '"の"'

    def test_content_terms_mirrors_sanitize(self):
        assert SQLiteMemoryRepository.content_terms("nous の検索精度") == ["nous", "検索", "精度"]
