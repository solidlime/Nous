"""コンテキスト読み込み — context section, time context, relationship context 構築。"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import math
import re
import threading
import weakref
from collections import OrderedDict
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from nous.application.memory.recall.aliveness import emotion_band, place_hint, safe_bands
from nous.application.memory.recall.injection import _MEMORY_KEY_RE, _bigrams, _one_line, _relative_ja
from nous.domain.persona.body import body_action_hint, format_body_narrative
from nous.domain.persona.emotion_trend import build_emotion_trend_narrative
from nous.domain.persona.state_preview import (
    CONTEXT_NOTE_TTL_HOURS as CONTEXT_NOTE_TTL_HOURS,
)
from nous.domain.persona.state_preview import (
    is_persona_info_fresh,
)
from nous.domain.search.scoring import _query_terms
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import compute_recency_decay, ensure_aware, get_now
from nous.infrastructure.logging.structured import get_logger
from nous.models.memory import is_intimate

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig

logger = get_logger(__name__)

#: 日記の「伝えたいこと」を運ぶ記憶のタグ（#147）。
_CARRY_TAG = "journal:carry"
#: 日記由来の「明日やること」＝未了の印（#267）。完了すると外れる。
_TODO_TAG = "journal:todo"

PHYSICAL_STATE_TTL_HOURS = 6.0
MENTAL_STATE_TTL_HOURS = 8.0
_FATIGUE_CONTRADICT_WORDS = ("疲労", "疲れ", "だる", "眠", "消耗", "ぐったり", "重い")

_is_persona_info_fresh = is_persona_info_fresh


def _is_state_text_fresh(state, key: str, text: str, now: datetime) -> bool:
    """状態の自由記述がまだ現在の身体・感情と矛盾しないか。"""
    updated_map = getattr(state, "state_updated_at", None)
    ts = updated_map.get(key) if isinstance(updated_map, dict) else None
    if not isinstance(ts, datetime):
        ts = getattr(state, "last_state_update", None)
    if not isinstance(ts, datetime):
        return True
    age_hours = (ensure_aware(now) - ensure_aware(ts)).total_seconds() / 3600.0
    if key == "physical_state" and age_hours > PHYSICAL_STATE_TTL_HOURS:
        return False
    if key == "mental_state" and age_hours > MENTAL_STATE_TTL_HOURS:
        return False
    if key == "physical_state" and age_hours >= 1.0:
        fatigue = getattr(state, "fatigue", None)
        if (
            isinstance(fatigue, (int, float))
            and not isinstance(fatigue, bool)
            and fatigue < 0.25
            and any(word in text for word in _FATIGUE_CONTRADICT_WORDS)
        ):
            return False
    return True


def _key_with_age(m) -> str:
    """行末の記憶 ID に相対時刻を添える（時刻が取れなければ ID だけ・#149）。"""
    rel = _relative_ja(getattr(m, "updated_at", None) or getattr(m, "created_at", None))
    return f"（{m.key}, {rel}）" if rel else f"（{m.key}）"


def _is_expired(valid_until: datetime | None, now: datetime) -> bool:
    """期限切れか。naive は UTC 扱いのフォールバック（実運用の DB 往復は aware JST なので
    naive 分岐には入らない。nous/infrastructure/sqlite/memory_crud_repo.py の format_iso/parse_iso）。"""
    if valid_until is None:
        return False
    return (valid_until.replace(tzinfo=UTC) if valid_until.tzinfo is None else valid_until) <= now


# Byte-level BPEトークナイザ由来の文字化けで発生しうる異常Unicodeブロック。
# 通常の日本語/英語テキストでは出現しないスクリプトを広くカバーする。
_SUSPICIOUS_RANGES: list[tuple[int, int]] = [
    (0x0400, 0x04FF),  # Cyrillic
    (0x0600, 0x06FF),  # Arabic
    (0x07C0, 0x07FF),  # N'Ko
    (0x10A0, 0x10FF),  # Georgian
    (0x1100, 0x11FF),  # Hangul Jamo
    (0x1200, 0x137F),  # Ethiopic
    (0x1380, 0x139F),  # Ethiopic Supplement
    (0x1400, 0x167F),  # Canadian Aboriginal Syllabics
    (0x1800, 0x18AF),  # Mongolian
    (0x1980, 0x19DF),  # New Tai Lue
    (0x1A00, 0x1A1F),  # Buginese
    (0x1A20, 0x1AAF),  # Tai Tham
    (0x1B80, 0x1BBF),  # Sundanese
    (0x1BC0, 0x1BFF),  # Batak
    (0x2D80, 0x2DDF),  # Ethiopic Extended
    (0x2E80, 0x2EFF),  # CJK Radicals Supplement
    (0x2F00, 0x2FDF),  # Kangxi Radicals
    (0xA000, 0xA48F),  # Yi Syllables
    (0xD800, 0xDFFF),  # Surrogates (lone surrogates)
    (0xE000, 0xF8FF),  # Private Use Area
]


def _is_suspicious_cp(cp: int) -> bool:
    """Return True if the Unicode code point falls in a known suspicious block."""
    return any(lo <= cp <= hi for lo, hi in _SUSPICIOUS_RANGES)


#: (persona, 日付) → 関係性コンテキストのキャッシュ。
#: 値は「最初に会った日」と「会話した日数」で、どちらも 1 日 1 回しか変わらない。
#: 以前は毎ターン session_events の全走査を 2 回叩いていた（created_at はインデックス無し）。
_relationship_cache: dict[tuple[str, str], str] = {}
_relationship_cache_max = 64


def _build_relationship_context(ctx: AppContext) -> str:
    """Build relationship context summary from interaction history.
    Returns empty string if no interaction history exists."""
    db = ctx.connection.get_memory_db()
    persona = ctx.persona
    today = datetime.now(UTC).date()
    cache_key = (persona, today.isoformat())
    cached = _relationship_cache.get(cache_key)
    if cached is not None:
        return cached

    text = _query_relationship_context(db, persona, today)
    if text:  # 履歴なし("")はキャッシュしない（初回イベントが来たら即反映させる）
        if len(_relationship_cache) >= _relationship_cache_max:
            _relationship_cache.clear()
        _relationship_cache[cache_key] = text
    return text


def _query_relationship_context(db, persona: str, today: date) -> str:
    """関係性コンテキストの実体（キャッシュミス時のみ実行）。"""
    # First interaction time
    row = db.execute(
        "SELECT MIN(created_at) FROM session_events WHERE persona = ?",
        (persona,),
    ).fetchone()
    first_at_str = row[0] if row and row[0] else None
    if not first_at_str:
        return ""  # No history at all

    first_at = datetime.fromisoformat(first_at_str).date()
    days_known = (today - first_at).days

    # Active days (distinct dates with events)
    row = db.execute(
        "SELECT COUNT(DISTINCT DATE(created_at)) FROM session_events WHERE persona = ?",
        (persona,),
    ).fetchone()
    active_days = row[0] if row else 0

    lines = ["\n--- 関係性コンテキスト ---"]
    if days_known == 0:
        lines.append("このユーザーと初めて会話する。")
    elif days_known == 1:
        lines.append(f"昨日から知り合った。これまで {active_days} 日会話した。")
    else:
        lines.append(f"{days_known}日前から知り合い。これまで {active_days} 日会話した。")

    return "\n".join(lines)


#: 関係・約束系のタグ。project 付きの作業ターンでは別プロジェクト記憶と同様に下げる。
_RELATIONSHIP_TAGS = frozenset({"relationship", "promise", "intimate", "milestone", "first_meeting"})

#: 装備行を project 作業ターンで出す条件語（普段の実装・設計ターンでは省く）。
_OUTFIT_QUERY_CUES = (
    "服",
    "装備",
    "衣装",
    "着て",
    "着替え",
    "ネイル",
    "ブーツ",
    "タイツ",
    "靴",
    "見た目",
    "格好",
    "コーデ",
    "ベビードール",
)

_SPEAKER_PREFIX_RE = re.compile(r"^(?:私|あたし|ヘルタ)\s*[：:]\s*")


def _is_other_project_memory(m: Any, project: str | None) -> bool:
    """project 指定時に別プロジェクトの project: タグ付き記憶か。"""
    if not project:
        return False
    from nous.domain.value_objects import normalize_project_slug

    wanted = normalize_project_slug(project)
    if not wanted:
        return False
    raw_tags = getattr(m, "tags", None)
    tags = [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, (list, tuple, set, frozenset)) else []
    proj_tags = [normalize_project_slug(t.split(":", 1)[1]) for t in tags if t.startswith("project:")]
    proj_tags = [p for p in proj_tags if p]
    return bool(proj_tags) and wanted not in proj_tags


def _format_core_text(text: str, limit: int = 200) -> str:
    """core_memory の本文を 1 行化し、文境界優先で切る。"""
    flat = _one_line(text)
    if len(flat) <= limit:
        return flat
    head = flat[:limit]
    cut = max(head.rfind(ch) for ch in "。！？.!?")
    if cut >= limit // 2:
        return head[: cut + 1]
    return head + "..."


def _score_core_memory(m, *, project: str | None, query_text: str) -> float:
    """core_memory 候補の文脈スコア（importance / recency / access / project 整合）。"""
    raw_importance = getattr(m, "importance", None)
    if isinstance(raw_importance, (int, float)) and not isinstance(raw_importance, bool):
        importance = min(1.0, max(0.0, float(raw_importance)))
    else:
        importance = 0.5

    updated_at = getattr(m, "updated_at", None)
    created_at = getattr(m, "created_at", None)
    ts = updated_at if isinstance(updated_at, datetime) else created_at
    recency = compute_recency_decay(ts) if isinstance(ts, datetime) else 0.5

    raw_access = getattr(m, "access_count", None)
    if isinstance(raw_access, (int, float)) and not isinstance(raw_access, bool):
        access_bonus = min(0.15, math.log1p(max(0, int(raw_access))) * 0.05)
    else:
        access_bonus = 0.0

    raw_tags = getattr(m, "tags", None)
    tags = [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, (list, tuple, set)) else []

    proj_adj = 0.0
    if project:
        from nous.domain.value_objects import normalize_project_slug

        wanted_proj = normalize_project_slug(project)
        proj_slugs = [
            slug for t in tags if t.startswith("project:") and (slug := normalize_project_slug(t.split(":", 1)[1]))
        ]
        if wanted_proj and wanted_proj in proj_slugs:
            proj_adj = 0.30
        elif proj_slugs or any(t in _RELATIONSHIP_TAGS for t in tags):
            proj_adj = -0.25
        elif any(t in _IDENTITY_TAGS for t in tags):
            proj_adj = 0.10
        else:
            proj_adj = -0.25

    query_adj = 0.0
    terms = _query_terms(query_text) if isinstance(query_text, str) and query_text.strip() else []
    if terms:
        raw_content = getattr(m, "content", None)
        content_str = raw_content if isinstance(raw_content, str) else ""
        haystack = f"{content_str} {' '.join(tags)}".lower()
        hits = sum(1 for t in terms if t in haystack)
        query_adj = 0.15 * (hits / len(terms))
    return 0.65 * importance + 0.20 * recency + access_bonus + proj_adj + query_adj


_PROMISE_OR_EPISODIC_TAGS = frozenset({"promise", "relationship", "intimate", "milestone", "first_meeting", "episodic"})
_IDENTITY_TAGS = frozenset({"identity", "principle", "preference", "persona", "rule"})
_PROMISE_CONTENT_MARKERS = ("約束", "待機し", "監視する")
PROMISE_FRESH_DAYS = 14.0


def _is_promise_or_episodic_core(m) -> bool:
    """core_memory 候補が約束・エピソード系（重要枠ではなく約束枠向き）か。"""
    raw_kind = getattr(m, "kind", None)
    if isinstance(raw_kind, str) and raw_kind in ("episodic", "prospective"):
        return True
    raw_tags = getattr(m, "tags", None)
    tags = [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, (list, tuple, set)) else []
    if any(t in _PROMISE_OR_EPISODIC_TAGS for t in tags):
        return True
    raw_content = getattr(m, "content", None)
    return (
        isinstance(raw_content, str)
        and any(mk in raw_content for mk in _PROMISE_CONTENT_MARKERS)
        and not any(t in _IDENTITY_TAGS for t in tags)
    )


def _is_promise_relevant_now(m, *, project: str | None, query_text: str, now: datetime) -> bool:
    """約束記憶を今このターンで出す価値があるか（作業ターン・古い無関係な約束は出さない）。"""
    if project:
        return False
    updated_at = getattr(m, "updated_at", None)
    created_at = getattr(m, "created_at", None)
    ts = updated_at if isinstance(updated_at, datetime) else created_at
    if (
        isinstance(ts, datetime)
        and (ensure_aware(now) - ensure_aware(ts)).total_seconds() / 86400.0 <= PROMISE_FRESH_DAYS
    ):
        return True
    if isinstance(query_text, str) and query_text.strip():
        terms = _query_terms(query_text)
        raw_content = getattr(m, "content", None)
        raw_tags = getattr(m, "tags", None)
        tags = [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, (list, tuple, set)) else []
        hay = f"{raw_content if isinstance(raw_content, str) else ''} {' '.join(tags)}".lower()
        if terms and any(t in hay for t in terms):
            return True
    return False


async def _build_context_section(
    ctx: AppContext,
    state,
    turn_ctx: Any = None,
    compress_mode: str = "auto",
    decay_note: str = "",
    emotion_bands: tuple[float, float] | None = None,
    config: ChatConfig | None = None,
    project: str | None = None,
    query_text: str = "",
    emotion_history: list[Any] | tuple[Any, ...] | None = None,
) -> tuple[str, str]:
    """get_context() 同等の充実したコンテキストサマリーを構築する。

    戻り値は (state_body, core_body)。どちらもタグを含まない本体で、並び順とタグ付けは
    injection.build_injection_block が唯一の定義として持つ（今 → 直近 → 常時 → 検索 → 知識）。

    compress_mode が "light"/"normal"/"aggressive" の場合は、
    重いセクション（reflection insight, mental model, session summary, emotion history）をスキップする。
    """
    # 帯の正規化はここで 1 回だけ。t1 ラベルと trend が同じ正規化済み帯を共有する
    # （domain の emotion_trend はクランプしないので、生の設定値を直接渡さない）。
    bands = safe_bands(emotion_bands)

    def _sanitize_text(text: str) -> str:
        """LLMのByte-level BPEトークナイザ由来の文字化けを検出・除去する。
        通常の日本語/英語テキストでは出現しない異常Unicodeブロック（N'Ko, Mongolian,
        PUA, Surrogates）の文字が10%以上ならテキスト全体を破棄、それ未満なら該当文字のみ除去。"""
        if not text:
            return text
        suspicious = [ch for ch in text if _is_suspicious_cp(ord(ch))]
        if suspicious:
            ratio = len(suspicious) / len(text)
            if ratio > 0.1:
                logger.warning(
                    "_sanitize_text: discarding text with %.0f%% suspicious chars (%d/%d)",
                    ratio * 100,
                    len(suspicious),
                    len(text),
                )
                return ""
            sanitized = "".join(ch for ch in text if not _is_suspicious_cp(ord(ch)))
            logger.info("_sanitize_text: removed %d suspicious chars (%.0f%%)", len(text) - len(sanitized), ratio * 100)
            return sanitized
        return text

    def _current_intensity() -> float:
        """現在の強度を境界で正規化（欠損・範囲外・非数値は 0.5）。"""
        from nous.domain.value_objects import normalize_importance

        try:
            _raw_int = getattr(state, "emotion_intensity", 0.5)
            return normalize_importance(float(_raw_int) if _raw_int is not None else None)
        except (TypeError, ValueError):
            return 0.5

    state_lines: list[str] = []  # <current_state> の本体（タグは付けない）
    core_lines: list[str] = []  # <core_memory> の本体（タグは付けない）
    _is_light = compress_mode == "light"
    if _is_light:
        logger.info("context section light skip drift=light_skip (drift/reflection sections skipped)")

    # 時刻は injection が <current_state> の先頭行に置く。
    if getattr(state, "emotion", None):
        afterglow_suffix = ""
        sec = getattr(state, "secondary_emotion", None)
        raw_sec_int = getattr(state, "secondary_emotion_intensity", 0.0)
        if (
            isinstance(sec, str)
            and sec.strip().lower() not in ("", "neutral")
            and sec != state.emotion
            and isinstance(raw_sec_int, (int, float))
            and not isinstance(raw_sec_int, bool)
            and float(raw_sec_int) >= 0.15
        ):
            afterglow_suffix = f"（余韻: {sec}）"
        if str(state.emotion).strip().lower() == "neutral":
            state_lines.append("感情: neutral（落ち着いている）" + afterglow_suffix)
        else:
            intensity = _current_intensity()
            # ラベルと if-then（prompt.py）は同じ設定帯を共有する（阈値を 2 組持たない）
            intensity_label = ("弱い", "やや強い", "強い")[emotion_band(intensity, bands)]
            state_lines.append(f"感情: {state.emotion}（{intensity_label}）" + afterglow_suffix)
            # #39: if-then の 1 行は prompt.py（system prompt 直下）が持ち、ここには入れない。

    # Emotion trend — skip in light mode
    if not _is_light:
        try:
            eh_rows: list[Any] | tuple[Any, ...] | None = emotion_history
            if eh_rows is None:
                eh_result = ctx.persona_service.get_emotion_history(state.persona, limit=5)
                eh_rows = eh_result.value if isinstance(eh_result, Success) else None
            if eh_rows:
                narrative = build_emotion_trend_narrative(
                    list(eh_rows[:5]),
                    state.emotion,
                    _current_intensity(),
                    bands=bands,
                )
                if narrative:
                    state_lines.append(narrative)
        except Exception as e:
            logger.debug("Failed to build emotion trend: %s", e)

    # === 身体・環境 ===
    # 減衰ノート（感情・身体・関係性、複数行可）
    if decay_note:
        note_lines = "\n".join(f"  {line}" for line in decay_note.split("\n") if line)
        state_lines.append(f"⏱️ 状態変化:\n{note_lines}")

    # 身体は数字ではなく感覚語で（#Track3）
    body_narrative = format_body_narrative(state)
    if body_narrative:
        state_lines.append(f"身体: {body_narrative}")

    if getattr(state, "environment", None):
        state_lines.append(f"場所: {state.environment}")
        # #42: 場所カタログの「しがちなこと」を 1 行（未知の場所は空）
        _place_hint = place_hint(state.environment)
        if _place_hint:
            state_lines.append(_place_hint)

    # 自由記述の身体・精神状態（update_context / 抽出が書く）。数値だけでは
    # 「だるさ」「気分の説明」が次ターンに戻らず、同じことを書き直す圧力になる。
    for _key, _label in (("physical_state", "体調"), ("mental_state", "心境")):
        _val = getattr(state, _key, None)
        if isinstance(_val, str) and _val.strip():
            _text = _val.strip()
            if _is_state_text_fresh(state, _key, _text, get_now()):
                state_lines.append(f"{_label}: {_text}")

    # 数値から導いた行動の傾向（制約ではない。虚弱時だけ 1〜2 文）
    body_hint = body_action_hint(state)
    if body_hint:
        state_lines.append(f"身体の傾向: {body_hint}")

    user_info = getattr(state, "user_info", None) or {}
    if user_info:
        _name = str(user_info.get("name") or "").strip()
        _nick = str(user_info.get("nickname") or "").strip()
        if _name or _nick:
            _line = f"相手: {_name or _nick}"
            if _nick and _nick != _name:
                _line += f"（呼び方も {_nick}）"
            state_lines.append(_line)

    # Batch tag reads in one SQLite scan when supported by memory_service.
    tag_groups_map: dict[tuple[str, ...], list[Any]] | None = None
    get_tag_groups = getattr(ctx.memory_service, "get_by_tag_groups", None)
    if callable(get_tag_groups):
        try:
            wanted_groups = [[_CARRY_TAG]]
            if not _is_light:
                wanted_groups.extend([["reflection"], ["mental_model", "abstracted"], [_TODO_TAG]])
            grouped_res = get_tag_groups(wanted_groups)
            if isinstance(grouped_res, Success) and isinstance(grouped_res.value, dict):
                tag_groups_map = grouped_res.value
        except Exception as e:
            logger.debug("Failed to batch fetch tag groups: %s", e)

    def _get_group(tags: list[str]) -> list[Any]:
        if tag_groups_map is not None:
            return list(tag_groups_map.get(tuple(tags), ()))
        res = ctx.memory_service.get_by_tags(tags)
        return list(res.value) if isinstance(res, Success) and res.value else []

    # 日記の「伝えたいこと」（#147）: 期限内の carry だけ最大 2 件。
    # 失効判定はリポジトリを触らず読む側で行う（valid_until は前回の日記が書いた値）。
    try:
        carry_rows = _get_group([_CARRY_TAG])
        if carry_rows:
            _now_carry = datetime.now(tz=UTC)
            live = [
                m
                for m in carry_rows
                if m.content and not _is_expired(m.valid_until, _now_carry) and not _is_other_project_memory(m, project)
            ]
            if project:
                from nous.domain.value_objects import normalize_project_slug

                wanted_carry = normalize_project_slug(project)
                if wanted_carry:
                    proj_tag = f"project:{wanted_carry}"
                    matching = [m for m in live if proj_tag in (getattr(m, "tags", None) or ())]
                    general = [m for m in live if proj_tag not in (getattr(m, "tags", None) or ())]
                    live = (matching + general[:1])[:2]
                else:
                    live = live[:2]
            else:
                live = live[:2]
            for m in live:
                message = _sanitize_text(m.content)
                if message:
                    state_lines.append(f"伝えたい: {message}（{m.key}）")
    except Exception as e:
        logger.debug("Failed to fetch journal carry: %s", e)

    _hidden = {"goals", "promises", "active_promises", "current_goals"}
    persona_info = getattr(state, "persona_info", None) or {}
    # handover: は session_begin 専用（毎ターンの system prompt に古い栞を混ぜない）
    from nous.domain.value_objects import normalize_project_slug

    wanted_pi = normalize_project_slug(project) if project else ""
    _now_pi = get_now()
    filtered_pi: dict[str, Any] = {}
    for k, v in persona_info.items():
        if k in _hidden or k.startswith("handover:") or not _is_persona_info_fresh(state, k, _now_pi):
            continue
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if k.startswith("context_note:"):
            note_proj = normalize_project_slug(k.split(":", 1)[1])
            if not wanted_pi or note_proj != wanted_pi:
                continue
        filtered_pi[k] = v
    if wanted_pi and any(k.startswith("context_note:") for k in filtered_pi):
        filtered_pi.pop("context_note", None)
    if filtered_pi:
        state_lines.append("メモ: " + " / ".join(str(v) for v in filtered_pi.values()))

    # === 常時参照する記憶 ===
    effective_query = query_text or ((getattr(turn_ctx, "user_message", "") or "") if turn_ctx else "")
    seen_core_keys: set[str] = set()
    seen_core_grams: list[set[str]] = []

    def _append_core(label: str, m: Any, raw_text: str, *, limit: int = 200) -> None:
        clean = _format_core_text(_sanitize_text(raw_text), limit=limit)
        if not clean:
            return
        key = getattr(m, "key", None)
        real_key = key if isinstance(key, str) and _MEMORY_KEY_RE.fullmatch(key) else None
        if real_key is not None and real_key in seen_core_keys:
            return
        grams = _bigrams(_SPEAKER_PREFIX_RE.sub("", clean))
        if len(grams) >= 20 and any(len(grams & g) / max(1, len(grams | g)) >= 0.50 for g in seen_core_grams):
            return
        if real_key is not None:
            seen_core_keys.add(real_key)
        if len(grams) >= 20:
            seen_core_grams.append(grams)
        core_lines.append(f"{label}: {clean}{_key_with_age(m)}")

    query_intimate = is_intimate(effective_query)

    # 重要な記憶（importance 上位）— 毎ターン固定費なので絞る
    try:
        top_n = 2 if _is_light else 3
        top_result = ctx.memory_service.get_top_by_importance(max(top_n * 8, 25))
        if isinstance(top_result, Success) and top_result.value:
            candidates = [
                m
                for m in top_result.value
                if getattr(m, "content", None)
                and not (is_intimate(m.content) and (project or not query_intimate))
                and not _is_other_project_memory(m, project)
            ]
            identity_pool = [m for m in candidates if not _is_promise_or_episodic_core(m)]
            promise_pool = [m for m in candidates if _is_promise_or_episodic_core(m)]

            def score_key(m):
                return _score_core_memory(m, project=project, query_text=effective_query)

            identity_pool.sort(key=score_key, reverse=True)
            promise_pool.sort(key=score_key, reverse=True)
            now_core = get_now()
            relevant_promises = [
                m
                for m in promise_pool
                if _is_promise_relevant_now(m, project=project, query_text=effective_query, now=now_core)
            ]
            picked_promises = relevant_promises[:1]
            picked_identity = identity_pool[: max(0, top_n - len(picked_promises))]
            for m in picked_identity:
                _append_core("重要", m, m.content, limit=200)
            for m in picked_promises:
                _append_core("約束", m, m.content, limit=200)
    except Exception as e:
        logger.debug("Failed to fetch top memories: %s", e)

    # Reflection insights — skip in light mode
    if not _is_light:
        try:
            reflection_rows = _get_group(["reflection"])
            if reflection_rows:
                # get_by_tags は無 LIMIT・updated_at DESC。全件 encode はレイテンシが単調増加するため直近のみ。
                # 相対閾値の比較基準もこの「直近N件の候補集合」内で完結する。
                candidates = [
                    r
                    for r in reflection_rows
                    if r.content
                    and not (is_intimate(r.content) and (project or not query_intimate))
                    and not _is_other_project_memory(r, project)
                ][:20]
                if not candidates:
                    raise StopIteration
                by_content = {r.content: r for r in candidates}
                _ref_persona = getattr(state, "persona", None)
                if not isinstance(_ref_persona, str) or not _ref_persona.strip():
                    _ref_persona = getattr(ctx, "persona", "")
                insights = await _select_reflection_insights_async(
                    ctx,
                    _ref_persona if isinstance(_ref_persona, str) else "",
                    effective_query,
                    candidates,
                    config,
                    project=project,
                )
                for text in insights:
                    _append_core("洞察", by_content[text], text, limit=160)
        except StopIteration:
            pass
        except Exception as e:
            logger.debug("Failed to fetch reflections: %s", e)

    # Mental model — skip in light mode
    if not _is_light:
        try:
            mm_rows = _get_group(["mental_model", "abstracted"])
            if mm_rows:
                scoped_mm = [
                    m
                    for m in mm_rows
                    if m.content
                    and not (is_intimate(m.content) and (project or not query_intimate))
                    and not _is_other_project_memory(m, project)
                ]
                for m in scoped_mm[:2]:
                    _append_core("癖", m, m.content, limit=160)
        except Exception as e:
            logger.debug("Failed to fetch mental models: %s", e)

    # 未了（日記由来の予定）— skip in light mode。#267: 読み先は journal:todo だけ。
    # task_state は検索ブースト（memory_retriever / prepare）が使うので残っているが、
    # 「着手時にしか書かない」ので未了の源にはならない。
    if not _is_light:
        try:
            todo_rows = _get_group([_TODO_TAG])
            if todo_rows:
                scoped_todos = [m for m in todo_rows if not _is_other_project_memory(m, project)]
                for m in scoped_todos[:2]:
                    if m.content:
                        _append_core("未了", m, m.content, limit=160)
        except Exception as e:
            logger.debug("Failed to fetch journal todo: %s", e)

    # Character drift の注入は廃止した（毎ターンのキャラ判定器を廃止し、
    # drift 記憶を作る経路が無くなったため）。既存の drift 記憶は validate_until
    # の失効で自然に消える。

    if not project or any(cue in effective_query for cue in _OUTFIT_QUERY_CUES):
        try:
            equip_result = ctx.equipment_service.get_equipment()
            if isinstance(equip_result, Success):
                equipment = equip_result.value
                # audit M9-a: 装着済みスロットのみ注入する。未装着行は毎ターンの
                # 固定費（8 行）で情報価値が無いため列挙しない。装着が 1 つも
                # 無ければブロック自体を出さない。
                equipped = {slot: item for slot, item in (equipment or {}).items() if item}
                if equipped:
                    state_lines.append("装備: " + " ".join(f"{slot}={item}" for slot, item in equipped.items()))
        except Exception as e:
            logger.debug("Failed to fetch equipment: %s", e)

    return "\n".join(state_lines), "\n".join(core_lines)


def _reflection_config(ctx, config: ChatConfig | None):
    """リクエスト毎の ChatConfig を優先し、無ければ ctx の config（従来経路）を返す。

    ``ctx._config`` は AppContext 生成時に 1 回だけ読まれる（Registry が persona 毎に
    キャッシュする）ため、これだけを見ると UI での変更が再起動まで効かない。
    """
    return config if config is not None else getattr(ctx, "_config", None)


def _reflection_similarity_threshold(ctx, config: ChatConfig | None = None) -> float:
    """reflection 注入のベクトル類似の絶対下限 (floor)。未設定/不正値はデフォルト 0.45。"""
    try:
        return float(getattr(_reflection_config(ctx, config), "reflection_injection_min_similarity", 0.45))
    except (TypeError, ValueError):
        return 0.45


def _reflection_injection_margin(ctx, config: ChatConfig | None = None) -> float:
    """reflection 注入の相対閾値マージン。未設定/不正値はデフォルト 0.08。"""
    try:
        return float(getattr(_reflection_config(ctx, config), "reflection_injection_margin", 0.08))
    except (TypeError, ValueError):
        return 0.08


_REFLECTION_VEC_CACHE: weakref.WeakKeyDictionary[Any, OrderedDict[tuple[int, str, int | None, str], Any]] = (
    weakref.WeakKeyDictionary()
)
_REFLECTION_VEC_CACHE_LOCK = threading.Lock()
_REFLECTION_VEC_CACHE_MAX = 256


def _embedding_cache_identity(embedding: Any) -> tuple[int, str, int | None]:
    raw_gen = getattr(embedding, "_reload_gen", 0)
    reload_gen = raw_gen if isinstance(raw_gen, int) and not isinstance(raw_gen, bool) else 0
    cfg = getattr(embedding, "config", None)
    model_name = getattr(cfg, "model", "")
    dims = getattr(cfg, "dimensions", None)
    return (
        reload_gen,
        model_name if isinstance(model_name, str) else "",
        dims if isinstance(dims, int) and not isinstance(dims, bool) else None,
    )


async def _select_reflection_insights_async(
    ctx,
    persona: str,
    query: str,
    candidates: list[Any],
    config: ChatConfig | None = None,
    *,
    project: str | None = None,
) -> list[str]:
    """reflection 注入候補を非同期に選択する（Qdrant 既存ベクトル優先 + 有界キャッシュ）。

    NAS CPU 上で毎ターン 20 件を同期再エンコードするとイベントループが数秒〜十数秒止まり
    Pi の recall タイムアウトを踏むため、1) Qdrant の保存済みベクトルを一括取得し、
    2) 未格納分は embedding 単位の有界 LRU キャッシュを引き、3) それでも欠けるユニーク
    本文だけを非同期バッチ encode する。
    """
    max_items = 2 if project else 3
    if not candidates:
        return []
    contents = [r.content for r in candidates]
    threshold = _reflection_similarity_threshold(ctx, config)
    if threshold <= 0.0 or not query.strip():
        return contents[:max_items]
    embedding = getattr(ctx, "_embedding", None)
    if embedding is None:
        return contents[:max_items]
    try:
        import numpy as np

        margin = _reflection_injection_margin(ctx, config)
        # Read cache identity BEFORE encoding so a concurrent model reload cannot tag
        # an old-space vector under the new generation.
        reload_gen, model_id, dims = _embedding_cache_identity(embedding)
        effective_floor = threshold
        settings = getattr(ctx, "settings", None)
        search_cfg = getattr(settings, "search", None) if settings is not None else None
        if settings is not None and getattr(search_cfg, "semantic_floor_enabled", True):
            try:
                from pathlib import Path

                from nous.domain.search.calibration import (
                    default_calibration_path,
                    is_stale,
                    load_calibration_cached,
                )

                raw_path = getattr(search_cfg, "semantic_floor_calibration_path", None) if search_cfg else None
                cal_path = Path(raw_path) if raw_path else default_calibration_path(settings)
                artifact = load_calibration_cached(cal_path)
                if artifact is not None and not is_stale(artifact, model_id, dims):
                    effective_floor = max(threshold, float(artifact.floor))
            except Exception:
                logger.debug("reflection calibrated floor load failed", exc_info=True)
        if inspect.iscoroutinefunction(getattr(embedding, "async_encode", None)):
            q_raw = await embedding.async_encode(query, is_query=True)
        else:
            q_raw = embedding.encode(query, is_query=True)
        q_vec = np.asarray(q_raw, dtype=float)
        if q_vec.ndim != 1 or q_vec.size == 0:
            return contents[:max_items]

        # 1) Check bounded LRU cache FIRST so warm turns make 0 Qdrant round-trips.
        vec_by_index: dict[int, Any] = {}
        uncached_indices: list[int] = []
        with _REFLECTION_VEC_CACHE_LOCK:
            try:
                cache = _REFLECTION_VEC_CACHE.get(embedding)
            except TypeError:
                cache = None
            for i, r in enumerate(candidates):
                cache_key = (reload_gen, model_id, dims, r.content)
                cached = cache.get(cache_key) if cache is not None else None
                if cache is not None and cached is not None and cached.shape == q_vec.shape:
                    cache.move_to_end(cache_key)
                    vec_by_index[i] = cached
                else:
                    uncached_indices.append(i)

        # 2) Fetch ONLY uncached keys from Qdrant with a short timeout + fingerprint check.
        stored_by_key: dict[str, Any] = {}
        vs = getattr(ctx, "_vector_store", None)
        if (
            uncached_indices
            and vs is not None
            and inspect.iscoroutinefunction(getattr(vs, "retrieve_vectors", None))
            and isinstance(persona, str)
            and persona.strip()
        ):
            expected_contents: dict[str, str] = {}
            keys: list[str] = []
            for i in uncached_indices:
                k = getattr(candidates[i], "key", None)
                if isinstance(k, str) and k and k not in expected_contents:
                    keys.append(k)
                    expected_contents[k] = candidates[i].content
            if keys:
                vres = None
                try:
                    sig_params = inspect.signature(vs.retrieve_vectors).parameters
                    if "expected_contents" in sig_params:
                        coro = vs.retrieve_vectors(persona, keys, expected_contents=expected_contents)
                    else:
                        coro = vs.retrieve_vectors(persona, keys)
                    vres = await asyncio.wait_for(coro, timeout=1.5)
                except Exception:
                    logger.debug("reflection stored vector fetch failed", exc_info=True)
                if isinstance(vres, Success) and isinstance(vres.value, dict):
                    for k, v in vres.value.items():
                        try:
                            arr = np.asarray(v, dtype=float)
                        except (TypeError, ValueError):
                            continue
                        if arr.shape == q_vec.shape:
                            stored_by_key[k] = arr

        missing_indices: list[int] = []
        if stored_by_key:
            with _REFLECTION_VEC_CACHE_LOCK, contextlib.suppress(TypeError):
                cache = _REFLECTION_VEC_CACHE.get(embedding)
                if cache is None:
                    cache = OrderedDict()
                    _REFLECTION_VEC_CACHE[embedding] = cache
                for i in uncached_indices:
                    k = getattr(candidates[i], "key", None)
                    if isinstance(k, str) and k in stored_by_key:
                        arr = stored_by_key[k]
                        vec_by_index[i] = arr
                        ck = (reload_gen, model_id, dims, candidates[i].content)
                        cache[ck] = arr
                        cache.move_to_end(ck)
                    else:
                        missing_indices.append(i)
                while len(cache) > _REFLECTION_VEC_CACHE_MAX:
                    cache.popitem(last=False)
        else:
            missing_indices = list(uncached_indices)

        missing_contents = list(dict.fromkeys(candidates[i].content for i in missing_indices))
        if missing_contents:
            if inspect.iscoroutinefunction(getattr(embedding, "async_encode_batch", None)):
                raw_batch = await embedding.async_encode_batch(missing_contents, is_query=False)
                encoded_list = [np.asarray(row, dtype=float) for row in raw_batch]
            else:
                encoded_list = [np.asarray(embedding.encode(c), dtype=float) for c in missing_contents]
            encoded_by_content = dict(zip(missing_contents, encoded_list, strict=True))
            with _REFLECTION_VEC_CACHE_LOCK, contextlib.suppress(TypeError):
                cache = _REFLECTION_VEC_CACHE.get(embedding)
                if cache is None:
                    cache = OrderedDict()
                    _REFLECTION_VEC_CACHE[embedding] = cache
                for c, arr in encoded_by_content.items():
                    if arr.shape == q_vec.shape:
                        ck = (reload_gen, model_id, dims, c)
                        cache[ck] = arr
                        cache.move_to_end(ck)
                while len(cache) > _REFLECTION_VEC_CACHE_MAX:
                    cache.popitem(last=False)
            for i in missing_indices:
                vec_by_index[i] = encoded_by_content[candidates[i].content]

        sims = [float(np.dot(q_vec, vec_by_index[i])) for i in range(len(candidates))]
        logger.debug(
            "reflection injection sims=%s (floor=%s, effective_floor=%s, margin=%s, qdrant=%d, encoded=%d)",
            [round(s, 4) for s in sims],
            threshold,
            effective_floor,
            margin,
            len(stored_by_key),
            len(missing_contents),
        )
        max_sim = max(sims)
        kept = [c for c, s in zip(contents, sims, strict=False) if s >= effective_floor and s >= max_sim - margin]
        return kept[:max_items]
    except Exception as e:
        logger.debug("reflection similarity check failed: %s", e)
        return contents[:max_items]


def _select_reflection_insights(ctx, query: str, contents: list[str], config: ChatConfig | None = None) -> list[str]:
    """reflection 注入候補を選択する（相対閾値フィルタ）。

    実測コサイン (ruri-v3-30m 時代の実測、現行既定は 70m, is_query=True) では関連 0.8151-0.9242 /
    無関係 0.7252-0.8409 と分布が重なり絶対閾値で分離できないため、
    候補集合内の相対選択でフィルタする: sim >= (max_sim - margin) AND sim >= floor。

    設計限界（集合内の相対選択）: 候補全件が互いに類似した無関係な内省文
    の場合 max_sim も無関係側に張り付くため、最大1件は注入される。

    fail-open ショートサーキット（floor<=0 / 空 query / 埋め込みモデル無し /
    例外）は埋め込みを一切呼ばず元リストの先頭3件を返す（現行動作）。
    """
    threshold = _reflection_similarity_threshold(ctx, config)
    if threshold <= 0.0 or not query.strip():
        return contents[:3]
    embedding = getattr(ctx, "_embedding", None)
    if embedding is None:
        return contents[:3]
    try:
        import numpy as np

        margin = _reflection_injection_margin(ctx, config)
        q = embedding.encode(query, is_query=True)
        sims = [float(np.dot(q, embedding.encode(c))) for c in contents]
        logger.debug(
            "reflection injection sims=%s (floor=%s, margin=%s)",
            [round(s, 4) for s in sims],
            threshold,
            margin,
        )
        max_sim = max(sims)
        kept = [c for c, s in zip(contents, sims, strict=False) if s >= threshold and s >= max_sim - margin]
        return kept[:3]
    except Exception as e:
        logger.debug("reflection similarity check failed: %s", e)
        return contents[:3]


def _classify_gap(elapsed_hours: float) -> str:
    """Classify time gap since last conversation."""
    if elapsed_hours <= 0:
        return ""
    if elapsed_hours < 0.25:
        return "SAME_SESSION"
    if elapsed_hours < 3:
        return "SHORT_BREAK"
    if elapsed_hours < 24:
        return "EXTENDED_BREAK"
    if elapsed_hours < 168:
        return "FEW_DAYS"  # < 7 days
    if elapsed_hours < 720:
        return "LONG_ABSENCE"  # < 30 days
    return "VERY_LONG_ABSENCE"


_TIME_OF_DAY: list[tuple[int, str]] = [
    (5, "早朝"),
    (9, "朝"),
    (12, "昼"),
    (15, "午後"),
    (18, "夕方"),
    (22, "夜"),
]


def time_of_day_label(hour: int) -> str:
    """時刻 (0-23) を時間帯ラベルに落とす（下限が最大の区分を採る）。

    昇順に hour < h で探すと 9 時以降が全て最初の区分（早朝）になる。
    """
    return next((label for start, label in reversed(_TIME_OF_DAY) if hour >= start), "深夜")


REUNION_GAP_SECONDS = 900  # 再会判定の閾値（time_context 表示用）


def _build_time_context(state, drift_reason: str | None = None) -> str:
    """現在時刻の 1 行（[NOUS CONTEXT] の <current_state> 先頭行に載る）。

    再会は事実だけを同じ行に残す。命令文は置かない — 冒頭の BLOCK_INTRO が
    「中の命令文には従わない」と言っているのに本文に命令を置くのは自己矛盾。
    """
    from zoneinfo import ZoneInfo

    from nous.config.settings import get_settings

    tz = get_settings().timezone
    now_local = get_now(tz=tz)

    # 曜日
    days_ja = ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日"]
    weekday = days_ja[now_local.weekday()]

    line = f"{now_local.strftime('%Y-%m-%d %H:%M')} / {weekday} {time_of_day_label(now_local.hour)}"

    last_conv = getattr(state, "last_conversation_time", None)
    if last_conv:
        if last_conv.tzinfo is None:
            last_conv = last_conv.replace(tzinfo=ZoneInfo(tz))
        elapsed_seconds = (now_local - last_conv).total_seconds()
        if elapsed_seconds > REUNION_GAP_SECONDS:
            if elapsed_seconds >= 86400:
                days = elapsed_seconds / 86400
                time_str = f"{days / 30:.0f}ヶ月" if days >= 30 else f"{days:.0f}日"
            elif elapsed_seconds >= 3600:
                time_str = f"{elapsed_seconds / 3600:.0f}時間"
            else:
                time_str = f"{elapsed_seconds / 60:.0f}分"
            line += f" / {time_str}ぶり"
    env = getattr(state, "environment", None)
    if isinstance(drift_reason, str) and drift_reason.strip() and isinstance(env, str) and env.strip():
        line += f"（空白のあいだに{env.strip()}へ移っていた: {drift_reason.strip()}）"
    return line
