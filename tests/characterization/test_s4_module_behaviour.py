"""特性テスト（characterization tests）— S4 の分割前に、現行の**振る舞い**を固定する。

既存の `tests/unit` は「こう設計した」を検証している。それ自体は正しいが、
S4 で 800 行超のモジュールを分割するとき、守るべきなのは設計ではなく
**外から見た振る舞い**。分割で関数が別ファイルへ移っても、ここが緑なら
意味は変わっていない。

対象は S4 が実際に割る4モジュール（計画書 フェーズ1 / #206）。行数は分割**前**:
  - `nous/domain/search/engine.py`（1371 → 738）
  - `nous/application/workers/wiki_worker.py`（1073 → 527）
  - `nous/application/wiki/journal.py`（1071 → 696）
  - `nous/services/sandbox_manager.py`（1042 → 702）

書き方の規約:
  - 純関数を直に叩く。DB・LLM・ネットワークを使わない。
  - **なぜその値になるか**を1行で書く。理由が書けないなら、
    それは仕様ではなく実装の偶然なので固定しない。
  - 値を変えたくなったら、まずこのテストを直す。それが「振る舞いを変えた」
    という宣言になる。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

# --- journal -------------------------------------------------------------


def test_journal_day_rolls_back_by_run_hour():
    """日記は定刻に「その日」を書く。サイクルが日付を跨いでも同じ日に行き着く（#158）。"""
    from nous.application.wiki.journal import _journal_day

    # 00:30 に走っても 23 時間戻せば前日 = 12/2。now.date() だと 12/3 になる。
    assert _journal_day(datetime(2026, 12, 3, 0, 30), 23) == date(2026, 12, 2)
    # 23:30 なら同じ日。
    assert _journal_day(datetime(2026, 12, 3, 23, 30), 23) == date(2026, 12, 3)


def test_journal_day_uses_calendar_day_for_interval_mode():
    """run_at_hour < 0 は interval 方式。定刻が無いので暦日で数える。"""
    from nous.application.wiki.journal import _journal_day

    assert _journal_day(datetime(2026, 12, 3, 0, 30), -1) == date(2026, 12, 3)


@pytest.mark.parametrize(
    "raw",
    [
        "23:00-07:00",  # dict でない
        {"from": "23:00"},  # to が無い
        {"from": "25:00", "to": "07:00"},  # 時が範囲外
        {"from": "23:60", "to": "07:00"},  # 分が範囲外
        {"from": "1:00", "to": "1:00"},  # 同じ時刻
        {"from": "abc", "to": "07:00"},  # 形式違い
        None,
    ],
)
def test_parse_sleep_window_rejects_bad_llm_output(raw):
    """LLM の出力は信用しない。1つでも不正なら None（静穏時間を設定しない）。"""
    from nous.application.wiki.journal import _parse_sleep_window

    assert _parse_sleep_window(raw) is None


def test_parse_sleep_window_normalizes_to_two_digits():
    """返すのはゼロ詰めの "HH:MM"。設定ファイルに書く値なので表記を揺らさない。"""
    from nous.application.wiki.journal import _parse_sleep_window

    assert _parse_sleep_window({"from": "9:5", "to": "7:00"}) is None  # 分が1桁は不可
    assert _parse_sleep_window({"from": "23:00", "to": "7:00"}) == ("23:00", "07:00")


def test_plan_tomorrow_dedupes_against_existing_and_itself():
    """同じ本文は1回だけ。既存の予定（existing）とも突き合わせる。"""
    from nous.application.wiki.journal import _plan_tomorrow

    now = datetime(2026, 12, 3, 23, 0)
    items = [
        {"when": "9:00", "prompt": "  a   b  "},
        {"when": "9:00", "prompt": "a b"},  # 正規化すると同じ
        {"when": "10:00", "prompt": "existing"},  # 既にある
    ]
    out = _plan_tomorrow(items, {"existing"}, now, 5)
    assert [text for _due, text in out] == ["a b"]


def test_plan_tomorrow_rolls_past_time_to_next_day():
    """過ぎた時刻は翌日送り。日記は前日ぶんを書くので、当日の朝は既に過ぎている。"""
    from nous.application.wiki.journal import _plan_tomorrow

    now = datetime(2026, 12, 3, 23, 0)
    _due, _text = _plan_tomorrow([{"when": "9:00", "prompt": "x"}], set(), now, 5)[0]
    assert _due == datetime(2026, 12, 4, 9, 0)


def test_plan_tomorrow_respects_limit():
    """limit は暴走の歯止め。LLM が20件返しても上限で切る。"""
    from nous.application.wiki.journal import _plan_tomorrow

    now = datetime(2026, 12, 3, 23, 0)
    items = [{"when": "1:00", "prompt": f"t{i}"} for i in range(10)]
    assert len(_plan_tomorrow(items, set(), now, 3)) == 3


@pytest.mark.parametrize(
    "item",
    [
        "not a dict",
        {"prompt": "no when"},
        {"when": "9:00"},  # prompt が無い
        {"when": "25:00", "prompt": "x"},  # 時が範囲外
        {"when": "abc", "prompt": "x"},
    ],
)
def test_plan_tomorrow_skips_malformed_items(item):
    """壊れた1件は捨てて残りを活かす（全体を落とさない）。"""
    from nous.application.wiki.journal import _plan_tomorrow

    assert _plan_tomorrow([item], set(), datetime(2026, 12, 3, 23, 0), 5) == []


def test_normalize_task_is_the_shared_match_key():
    """登録側と既存側で同じ関数を使う。先頭60文字で比べる。"""
    from nous.application.wiki.journal import _normalize_task

    assert _normalize_task("  a   b  ") == "a b"
    assert len(_normalize_task("x" * 100)) == 60
    # 60文字より後ろの違いは同一視される（照合キーなので意図的）
    assert _normalize_task("a" * 60 + "tail") == _normalize_task("a" * 60 + "other")


def test_section_lines_stops_at_next_heading():
    """ほしい節の箇条書きだけを返す。次の見出しで終わる（本文の混入を防ぐ）。"""
    from nous.application.wiki.journal import _section_lines

    body = "## A\n- x\n- y\n## B\n- z"
    assert _section_lines(body, "A") == ["x", "y"]
    assert _section_lines(body, "B") == ["z"]
    assert _section_lines(body, "missing") == []


def test_clip_collapses_whitespace_and_ellipsizes():
    """1行に潰して上限で切る。末尾は … で「切った」ことを示す。"""
    from nous.application.wiki.journal import _clip

    assert _clip("  a   b  ", 10) == "a b"
    assert _clip("abcdefgh", 5) == "abcd…"
    assert len(_clip("x" * 100, 10)) == 10


# --- wiki_worker ---------------------------------------------------------


def test_local_day_treats_naive_as_already_local():
    """naive は tz 付きとみなす。ここを「UTC とみなす」に変えると日付が1日ずれる。"""
    from nous.application.workers.wiki_worker import _local_day

    assert _local_day(datetime(2026, 12, 3, 1, 0), None) == date(2026, 12, 3)


def test_local_day_converts_across_timezones():
    """同じ瞬間でも tz が違えば日付が変わる（日記の境界はここで決まる）。"""
    from nous.application.workers.wiki_worker import _local_day

    jst = timezone(timedelta(hours=9))
    utc = UTC
    # UTC 12/2 16:00 = JST 12/3 01:00
    assert _local_day(datetime(2026, 12, 2, 16, 0, tzinfo=utc), jst) == date(2026, 12, 3)
    assert _local_day(datetime(2026, 12, 2, 16, 0, tzinfo=utc), utc) == date(2026, 12, 2)


def test_day_of_prefers_updated_at_over_created_at():
    """LLM に新旧を判断させるヒント。更新があればそちらが「書かれた日」。"""
    from nous.application.workers.wiki_worker import _day_of
    from nous.domain.memory.entities import Memory

    m = Memory(
        key="k",
        content="c",
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 12, 3),
    )
    assert _day_of(m) == "2026-12-03"


def test_day_of_falls_back_to_created_at_and_handles_strings():
    """updated_at が無い/文字列でも壊れない。空は空で返す（例外を投げない）。

    型は datetime だが、**DB から読んだ値や旧行**は文字列・None が来得る。
    これは型違反を許すのではなく、実際に届く値への防御を固定している。
    """
    from nous.application.workers.wiki_worker import _day_of
    from nous.domain.memory.entities import Memory

    def make(**overrides: object) -> Memory:
        """型は datetime だが、DB から読んだ値・旧行は文字列や None が来得る。

        コンストラクタでは作れないので、作ってから上書きしてその状態を再現する。
        """
        m = Memory(
            key="k",
            content="c",
            created_at=datetime(2026, 1, 1),
            updated_at=datetime(2026, 1, 1),
        )
        for attr, value in overrides.items():
            object.__setattr__(m, attr, value)
        return m

    assert _day_of(make(updated_at=None)) == "2026-01-01"
    assert _day_of(make(created_at="2026-12-03T10:00:00+09:00", updated_at=None)) == "2026-12-03"
    assert _day_of(make(created_at=None, updated_at=None)) == ""


def test_topic_of_maps_project_tag_to_slug():
    """project:* タグ → project-<slug>。記号は - に潰し、小文字化する。"""
    from nous.application.workers.wiki_worker import _topic_of
    from nous.domain.memory.entities import Memory

    def mem(tags: list[str]) -> Memory:
        return Memory(
            key="k",
            content="c",
            created_at=datetime(2026, 1, 1),
            updated_at=datetime(2026, 1, 1),
            tags=tags,
        )

    assert _topic_of(mem(["project:Nous Web!"])) == "project-nous-web"
    assert _topic_of(mem([])) == "persona"
    # 記号だけのタグは slug が空になるので persona へ落ちる
    assert _topic_of(mem(["project:!!!"])) == "persona"


def test_topic_of_page_uses_the_same_mapping_as_topic_of():
    """ページ側と記憶側で同じ写像。片方だけ変えるとクラスタが噛み合わなくなる。"""
    from nous.application.workers.wiki_worker import _topic_of_page
    from nous.infrastructure.wiki.store import WikiPage

    def page(project: str | None) -> WikiPage:
        return WikiPage(
            slug="s",
            title="t",
            body="",
            project=project,
            sources=(),
            tags=(),
            updated="",
            links=(),
        )

    assert _topic_of_page(page("nous-web")) == "project-nous-web"
    assert _topic_of_page(page(None)) == "persona"


# --- search engine -------------------------------------------------------


def test_query_terms_keeps_alnum_runs_of_two_or_more():
    """日本語は空白で切れないので、記号区切りの塊だけで評価する（無理な分解はしない）。"""
    from nous.domain.search.engine import _query_terms

    assert _query_terms("Herta space station 記憶の想起 Herta") == [
        "herta",
        "space",
        "station",
        "記憶の想起",
    ]


def test_query_terms_drops_single_chars_and_lowercases():
    """1文字は捨てる（被覆率の分母を汚す）。大文字小文字は同一視。"""
    from nous.domain.search.engine import _query_terms

    assert _query_terms("a Herta HERTA bb") == ["herta", "bb"]


def test_query_terms_respects_limit():
    """limit は被覆率項の上限。既定8。"""
    from nous.domain.search.engine import _query_terms

    assert _query_terms("a bb cc dd ee", limit=2) == ["bb", "cc"]
    assert len(_query_terms(" ".join(f"w{i}" for i in range(20)))) == 8


def test_final_rank_key_is_score_times_time_weight():
    """順位式はここ一箇所。time_weight が無いときは等倍（0 ではない）。"""
    from nous.domain.search.engine import final_rank_key

    assert final_rank_key(2.0, None) == 2.0
    assert final_rank_key(2.0, 0.5) == 1.0


def test_final_rank_key_treats_zero_weight_as_unity():
    """``time_weight or 1.0`` — 0.0 は falsy なので等倍に落ちる。

    これは意図というより実装の帰結だが、**順位が変わる**ので固定しておく。
    0除算や全順位ゼロを避ける側に倒れている。
    """
    from nous.domain.search.engine import final_rank_key

    assert final_rank_key(2.0, 0.0) == 2.0


def test_dedupe_keep_best_keeps_high_score_and_merges_lexical():
    """keyword と fts が同じ key を別結果で持ち得る。高スコアを残し lexical は最大値。"""
    from nous.domain.memory.entities import Memory
    from nous.domain.search.engine import SearchResult, _dedupe_keep_best

    def mem(key: str) -> Memory:
        return Memory(
            key=key,
            content=f"c-{key}",
            created_at=datetime(2026, 1, 1),
            updated_at=datetime(2026, 1, 1),
        )

    low = SearchResult(memory=mem("k"), score=0.5, source="fts", lexical_score=0.9)
    high = SearchResult(memory=mem("k"), score=0.9, source="keyword", lexical_score=0.2)
    other = SearchResult(memory=mem("j"), score=0.7, source="fts")

    out = _dedupe_keep_best([low, other, high])
    assert [r.memory.key for r in out] == ["k", "j"]  # スコア降順
    assert out[0].score == 0.9  # 高い方が生き残る
    assert out[0].lexical_score == 0.9  # lexical は最大値が統合される


# --- 合流点（S4/S7 が割る前に固定しておく配線） -------------------------


def test_hook_extraction_has_two_entry_points_by_design():
    """``turn.completed`` の抽出には入口が2つある。ただし**二重には走らない**。

    - `nous/api/http/routers/chat/events.py:346` — Web チャットのターン（pi 拡張が投稿）
    - `nous/main.py:274` — inbox 相談の内側ターン（プロセス内ループで HTTP 投稿を通らない）

    この2つが同じターンで両方発火すると状態を二重に書く。今は経路が排他なので
    起きないが、**配線を動かすと静かに壊れる**。入口の存在をここで記録する。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    events = (root / "nous/api/http/routers/events_ingest.py").read_text(encoding="utf-8")
    main = (root / "nous/main.py").read_text(encoding="utf-8")

    assert "run_hook_extraction(ctx, persona, ev, session_id)" in events
    assert "run_hook_extraction(" in main
    # 内側ターンは HTTP 投稿を通らない、という前提がコメントで残っていること
    assert "turn.completed" in main


def test_context_state_is_bitemporal_not_last_write_wins():
    """状態は上書きではなく bi-temporal 追記（valid_from がバージョンの役割）。

    revision 方式を設計するときの前提。行が積まれるので過去は消えないが、
    **楽観ロックは無い**（同 key を2つの書き手が書くと後勝ちで2段積まれる）。
    """
    from pathlib import Path

    schema = (Path(__file__).resolve().parents[2] / "nous/infrastructure/sqlite/schema.py").read_text(encoding="utf-8")
    assert "valid_from" in schema
    assert "valid_until" in schema
