"""wiki ページ検索 — Qdrant 索引（collection ``wiki_<persona>``）+ ファイル TF フォールバック。

計画書 ``docs/archive/superpowers/plans/2026-11-07-wiki-dreaming.md`` §4.4:
既存の memory 検索結果（``results[]`` / ``memories``）は一切変えない。wiki は別枠の
``wiki[]`` として返す（既存ハーネスが ``memory.key`` 前提で読むため、混ぜると壊れる）。

Qdrant 未起動・索引未作成でもファイル層が正なので、TF 走査にフォールバックする。
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from nous.application.wiki.agent import build_outline
from nous.domain.shared.result import Success
from nous.domain.value_objects import normalize_project_slug
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

logger = get_logger(__name__)

#: 応答に含める本文抜粋の長さ。
EXCERPT_CHARS = 200

#: これ未満のページ数ならベクトル索引を使わない。ファイル TF が全ページを走査するので
#: 結果は同一のまま、検索 1 回ごとの追加 embedding + Qdrant 往復（実測 100-250ms）を削れる。
_VECTOR_MIN_PAGES = 8

#: project 一致ページへの加算ブースト（0-1 尺度）。ruri-v3 の有効コサイン幅（~0.18）に
#: 対して 0.3 は過大で無関係ページまで 1.0 に張り付いていたため 0.08 に適正化。
PROJECT_PAGE_BOOST = 0.08

#: pure vector ヒット（語彙・見出し一致ゼロ）に適用する下限スコア（較正不在時の既定）。
WIKI_VECTOR_MIN_SCORE = 0.72

#: journal-* ページへの減点（日付一致・タイトル一致時を除く）。
WIKI_JOURNAL_PENALTY = 0.08

#: ベクトル検索稼働時、body 部分一致だけで vec_floor をバイパスしないための語彙一致率下限。
WIKI_STRONG_TF_MIN = 0.5

#: ベクトル検索稼働時の TF 単独フォールバック下限（1 語だけの偶然一致を落とす）。
WIKI_TF_FALLBACK_MIN = 0.5

#: ベクトル検索稼働時、日付不一致の journal-* が TF 単独フォールバックで通る下限。
WIKI_JOURNAL_TF_FALLBACK_MIN = 0.6

_JOURNAL_DATE_RE = re.compile(r"^journal-(\d{4}-\d{2}-\d{2})$")

_WORD_RE = re.compile(r"[a-z0-9]+")


def _journal_matches_query_date(slug: str, query: str, time_cue: Any) -> bool:
    """``journal-YYYY-MM-DD`` がクエリ内の明示日付または高信頼の狭い time_cue 窓に一致するか。"""
    m = _JOURNAL_DATE_RE.match(slug)
    if not m:
        return False
    date_str = m.group(1)
    try:
        page_date = date.fromisoformat(date_str)
    except ValueError:
        return False
    y, mo, d = page_date.year, page_date.month, page_date.day
    # 数字境界でアンカーし、11/2 と 11/20 や分数 1/2 などの誤一致を防ぐ（ゼロ埋めは許容）。
    date_pat = rf"(?<!\d)(?:{y:04d}-0?{mo}-0?{d}|{y:04d}/0?{mo}/0?{d}|0?{mo}月0?{d}日)(?!\d)"
    if re.search(date_pat, query):
        return True
    if time_cue is not None and getattr(time_cue, "confidence", None) == "high":
        start = getattr(time_cue, "start", None)
        end = getattr(time_cue, "end", None)
        if start is not None and end is not None:
            start_d = start.date()
            end_d = (end - timedelta(microseconds=1)).date()
            if (end_d - start_d).days <= 31 and start_d <= page_date <= end_d:
                return True
    return False


def _resolve_wiki_vector_floor(ctx: Any) -> float:
    """較正済み artifact があればその floor、無ければ既定 ``WIKI_VECTOR_MIN_SCORE``。"""
    try:
        settings = getattr(ctx, "settings", None)
        emb = getattr(settings, "embedding", None)
        if settings is None or emb is None:
            return WIKI_VECTOR_MIN_SCORE
        from nous.domain.search.calibration import default_calibration_path, is_stale, load_calibration_cached

        search_cfg = getattr(settings, "search", None)
        if search_cfg is not None and not getattr(search_cfg, "semantic_floor_enabled", True):
            return WIKI_VECTOR_MIN_SCORE
        raw_path = getattr(search_cfg, "semantic_floor_calibration_path", None) if search_cfg is not None else None
        path = raw_path if raw_path else default_calibration_path(settings)
        artifact = load_calibration_cached(path)
        if artifact is not None and not is_stale(artifact, emb.model, emb.dimensions):
            return float(artifact.floor)
    except Exception:  # noqa: BLE001 — floor 解決失敗時は安全側の既定値
        pass
    return WIKI_VECTOR_MIN_SCORE


async def search_wiki_pages(
    ctx: AppContext, persona: str, query: str, limit: int = 3, project: str | None = None
) -> list[dict[str, Any]]:
    """wiki ページを検索し ``[{slug, title, project, excerpt, score}]`` を返す。

    スコアは Qdrant cosine（0-1 相当）を優先し、索引ミス／未作成分は
    ファイル TF（クエリ語の出現率）を 0-1 に正規化して使う。
    ``project`` を渡すと、そのプロジェクトのページに ``PROJECT_PAGE_BOOST`` を加算する
    （プロジェクト作業中の recall で他プロジェクトのページが先頭に来るのを抑える）。
    """
    if not query.strip() or limit < 1:
        return []

    pages_by_slug: dict[str, Any] = {}
    try:
        from nous.infrastructure.wiki.store import WikiStore

        store = WikiStore(ctx.settings.data_root, persona)
        pages_by_slug = {p.slug: p for p in store.list_pages()}
    except Exception as e:
        logger.debug("wiki store unavailable for %s: %s", persona, e)
        return []

    vec_scores: dict[str, float] = {}
    # 1) ベクトル索引（ミラー）。小規模 wiki はどのみち TF が全ページを見るので
    #    省略する（検索 1 回ごとの追加 embedding + Qdrant 往復を削る）。失敗は TF が吸収する。
    if pages_by_slug and len(pages_by_slug) >= _VECTOR_MIN_PAGES:
        try:
            from nous.application import use_cases

            vector_store = getattr(ctx, "vector_store", None)
            if vector_store is not None:
                wiki_vs = use_cases.QdrantVectorStore(vector_store.client_manager, vector_store.embedding, "wiki_")
                result = await wiki_vs.search(persona, query, limit=max(limit * 6, 20))
                if isinstance(result, Success):
                    for slug, score in result.value:
                        if slug in pages_by_slug:
                            vec_scores[slug] = max(vec_scores.get(slug, 0.0), float(score))
        except Exception as e:
            logger.debug("wiki vector search failed for %s: %s", persona, e)

    # 2) ハイブリッド統合（ベクトル + 語彙 TF + タイトル/見出し位置ボーナス + 日記減点 + 足切り）
    terms = _query_terms(query)
    vector_active = bool(vec_scores)
    vec_floor = _resolve_wiki_vector_floor(ctx) if vector_active else WIKI_VECTOR_MIN_SCORE
    time_cue = None
    if any(s.startswith("journal-") for s in pages_by_slug):
        try:
            from nous.domain.search.time_cue import extract_time_cue  # noqa: PLC0415

            time_cue = extract_time_cue(query)
        except Exception:  # noqa: BLE001
            time_cue = None
    scores: dict[str, float] = {}
    meta_by_slug: dict[str, dict[str, Any]] = {}
    for slug, page in pages_by_slug.items():
        tf = _tf_score(page.title, page.body, query, terms)
        is_journal = slug.startswith("journal-")
        journal_date_match = is_journal and _journal_matches_query_date(slug, query, time_cue)
        if slug in vec_scores:
            meta = _match_meta(page, query, terms)
            meta_by_slug[slug] = meta
            matched_in = meta.get("matched_in")
            is_unrelated_journal = is_journal and not journal_date_match and matched_in != "title"
            loc_bonus = (
                0.12
                if matched_in == "title"
                else (0.06 if matched_in == "heading" and not is_unrelated_journal else 0.0)
            )
            lex_bonus = 0.15 * tf + loc_bonus
            journal_pen = WIKI_JOURNAL_PENALTY if is_unrelated_journal else 0.0
            base_vec = vec_scores[slug] - journal_pen
            combined = base_vec + lex_bonus
            strong_lexical = (
                matched_in == "title"
                or tf >= WIKI_STRONG_TF_MIN
                or (matched_in == "heading" and not is_unrelated_journal)
            )
            if not strong_lexical and combined < vec_floor:
                continue
            scores[slug] = combined
        elif tf > 0.0:
            if vector_active:
                meta = _match_meta(page, query, terms)
                meta_by_slug[slug] = meta
                matched_in = meta.get("matched_in")
                if matched_in != "title":
                    min_tf = (
                        WIKI_JOURNAL_TF_FALLBACK_MIN
                        if (is_journal and not journal_date_match)
                        else WIKI_TF_FALLBACK_MIN
                    )
                    if tf < min_tf:
                        continue
            scores[slug] = tf

    if project:
        # 並べ替えの前にブーストする（表示だけでなく順位に効かせる）。上限は掛けない —
        # TF フォールバックは完全一致で 1.0 に飽和するので、上限を掛けると同点のまま並ばない。
        # 表示値は下で 0-1 に丸める。
        # ページ側も canonical に正規化して比べる（frontmatter が `project: Nous` でも拾う）。
        for slug, page in pages_by_slug.items():
            if slug in scores and normalize_project_slug(page.project) == project:
                scores[slug] += PROJECT_PAGE_BOOST

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:limit]
    results: list[dict[str, Any]] = []
    for slug, score in ranked:
        page = pages_by_slug[slug]
        item: dict[str, Any] = {
            "slug": slug,
            "title": page.title,
            "project": page.project,
            "excerpt": _excerpt(page.body),
            "score": round(min(1.0, max(0.0, score)), 4),
        }
        item.update(meta_by_slug.get(slug) or _match_meta(page, query, terms))
        results.append(item)
    return results


def _match_meta(page: Any, query: str, terms: list[str]) -> dict[str, Any]:
    """ヒット位置（title / heading / body）と一致見出しを返す。"""
    q = query.strip().casefold()
    if q and q in page.title.casefold():
        return {"matched_in": "title"}
    for heading in build_outline(page.body):
        text = heading["text"].casefold()
        if q in text or any(term in text for term in terms):
            return {"matched_in": "heading", "heading": heading["text"]}
    return {"matched_in": "body"}


def _query_terms(query: str) -> list[str]:
    """クエリの照合語（Sudachi 実質語 + 英数トークン + 空白区切り断片）。"""
    lowered = query.lower()
    terms = set(_WORD_RE.findall(lowered))
    terms.update(part for part in re.split(r"\s+", lowered) if len(part) >= 2)
    try:
        from nous.infrastructure.sqlite import fts_tokenize  # noqa: PLC0415 — lazy Sudachi

        if fts_tokenize._get_tokenizer() is not None:
            skip_aux: frozenset[str] = fts_tokenize._KEEP_AUX_LEMMAS
            for tok in fts_tokenize.query_terms_for_fts(query):
                t = tok.strip().lower()
                if t in skip_aux:
                    continue
                if len(t) >= 2 or (len(t) == 1 and "\u4e00" <= t <= "\u9fff"):
                    terms.add(t)
    except Exception:  # noqa: BLE001 — Sudachi 異常時は既存語彙のみ
        pass
    return sorted(terms)


def _tf_score(title: str, body: str, query: str, terms: list[str]) -> float:
    """単純 TF: クエリ全体の一致 + 語毎の一致率を 0-1 に正規化。"""
    haystack = f"{title}\n{body}".lower()
    if query.strip().lower() in haystack:
        return 1.0
    if not terms:
        return 0.0
    hit = sum(1 for term in terms if term in haystack)
    return hit / len(terms)


def _excerpt(body: str) -> str:
    """本文の先頭を 1 行に潰して抜粋にする（見出し記号は落とす）。"""
    flat = re.sub(r"^#+\s*", "", body, flags=re.MULTILINE)
    flat = re.sub(r"\s+", " ", flat).strip()
    if len(flat) <= EXCERPT_CHARS:
        return flat
    head = flat[:EXCERPT_CHARS]
    cut = max(head.rfind(ch) for ch in "。！？.!?")
    if cut >= EXCERPT_CHARS // 2:
        return head[: cut + 1]
    cut = head.rfind(" ")
    if cut >= EXCERPT_CHARS // 2:
        return head[:cut].rstrip() + "…"
    return head[: EXCERPT_CHARS - 1].rstrip() + "…"
