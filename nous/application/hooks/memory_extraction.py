"""pi hook 経由の記憶抽出 pipeline（turn.completed → 記憶化）。

chat pipeline を通らない pi 対話ターンを nous 側で記憶化する経路。
`run_memory_llm` は ChatConfig を要求するため使わず、`MemoryLLM.process` を
`LLMConfig` 由来の薄い設定アダプタ経由で呼ぶ（既存 pipeline 無改変）。
プロンプト（`_CONTEXT_LLM_PROMPT`）・JSON パース・正規化ヘルパは memory_extractor を再利用する。
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from nous.application.memory.extraction.extractor import (
    MemoryLLM,
    _apply_inventory_update,
    _body_delta_state,
    _build_memory_llm_context,
    _context_update_skips,
    normalize_importance,
    normalize_tags,
)
from nous.domain.language import FALLBACK_LANGUAGE, SUPPORTED_LANGUAGES, detect_language
from nous.domain.memory.entities import VALID_KINDS
from nous.domain.memory.felt import felt_tag
from nous.domain.memory.session_event import SessionEvent
from nous.domain.persona.body_state import extract_body_metrics
from nous.domain.search.engine import SearchQuery
from nous.domain.shared.result import Failure, Success
from nous.domain.value_objects import ensure_project_tag, normalize_emotion, normalize_project_slug
from nous.domain.value_objects import normalize_importance as _clamp
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository
from nous.models.memory import is_state_marker

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.config.settings import Settings
    from nous.domain.config.chat_config import ChatConfig

logger = get_logger(__name__)

#: hook pipeline が拾う event 型（session.stopped は _summarize_session_end 専用）。
HOOK_EXTRACTION_EVENT_TYPES = frozenset({"turn.completed"})

FAILED_EVENT_TYPE = "hook_extraction.failed"


@dataclass(frozen=True)
class _HookLLMConfig:
    """`MemoryLLM.process` が ChatConfig に要求する最小面だけを写したアダプタ。"""

    provider: str
    model: str
    api_key: str
    base_url: str
    language: str = FALLBACK_LANGUAGE
    extract_model: str = ""
    # reasoning LLM は reasoning token も max_tokens に含むため、既定 512 では
    # content が空になる。hook 抽出は短文なので settings 既定の 8192 で十分。
    extract_max_tokens: int = 8192

    def get_effective_model(self) -> str:
        return self.model

    def get_effective_api_key(self) -> str:
        return self.api_key

    def get_effective_base_url(self) -> str:
        return self.base_url


def _llm_config(settings: Settings, user_text: str, chat_config: ChatConfig | None = None) -> _HookLLMConfig:
    """LLMConfig から抽出 LLM 設定を組み立てる（既存の鍵解決経路を流用、未設定時は persona chat 設定へ fallback）。"""
    enrich = settings.memory_enrichment
    provider = enrich.provider
    model = enrich.model
    base_url = enrich.base_url
    api_key = enrich.get_effective_api_key(settings)
    if not api_key and chat_config is not None:
        p = getattr(chat_config, "provider_config", None)
        chat_key = (
            p.get_effective_api_key()
            if p is not None and callable(getattr(p, "get_effective_api_key", None))
            else (
                chat_config.get_effective_api_key()
                if callable(getattr(chat_config, "get_effective_api_key", None))
                else str(getattr(chat_config, "api_key", "") or "")
            )
        )
        if chat_key:
            chat_provider = str(getattr(p, "provider", None) or getattr(chat_config, "provider", "") or "")
            chat_model = str(
                p.get_effective_model()
                if p is not None and callable(getattr(p, "get_effective_model", None))
                else getattr(chat_config, "model", "") or ""
            )
            chat_base_url = str(
                p.get_effective_base_url()
                if p is not None and callable(getattr(p, "get_effective_base_url", None))
                else getattr(chat_config, "base_url", "") or ""
            )
            if chat_provider and provider == chat_provider:
                model = model or chat_model
                base_url = base_url or chat_base_url
                api_key = chat_key
            elif chat_provider:
                provider, model, base_url, api_key = chat_provider, chat_model, chat_base_url, chat_key
    detected = detect_language(user_text) or ""
    return _HookLLMConfig(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        language=detected if detected in SUPPORTED_LANGUAGES else FALLBACK_LANGUAGE,
        extract_max_tokens=settings.memory_enrichment.extraction_max_tokens,
    )


def _project_tag(event: dict[str, Any]) -> str | None:
    """turn.completed detail の project slug を canonical slug に正規化（不備なら None）。

    正規化は normalize_project_slug に委譲（canonical 規約は write_service と共有）。
    AGENTS.md 由来の大文字・_ 混在 slug も lowercase 化で受理。"""
    raw = str(cast("dict", event.get("detail") or {}).get("project") or "").strip()
    return normalize_project_slug(raw) or None


def _with_project(tags: list[str], project_tag: str | None) -> list[str]:
    """ensure_project_tag への薄いラッパ（既存 project:* は尊重、新 list を返す）。"""
    if not project_tag:
        return tags
    return ensure_project_tag(tags, project_tag) or tags


async def run_hook_extraction(ctx: AppContext, persona: str, event: dict[str, Any], session_id: str) -> None:
    """turn.completed 1 件を抽出・保存する。fire-and-forget 前提で例外を外へ出さない。

    LLM 失敗時は no-op（logger.warning）＋ session_events に
    `hook_extraction.failed` を 1 行残す（dashboard 可視化用）。
    """
    raw_detail = event.get("detail")
    detail: dict[str, Any] = raw_detail if isinstance(raw_detail, dict) else {}
    user_text = str(detail.get("user_text") or "")
    assistant_text = str(detail.get("assistant_text") or "")
    if not user_text and not assistant_text:
        return

    try:
        context_str, inventory_str = await _build_memory_llm_context(ctx)
        config = cast("ChatConfig", _llm_config(ctx.settings, user_text, chat_config=getattr(ctx, "config", None)))
        common: dict[str, Any] = dict(
            user_message=user_text,
            assistant_response=assistant_text,
            context=context_str,
            inventory=inventory_str,
            persona_name=ctx.persona or persona,
        )
        result = await MemoryLLM().process(config, **common, mode="context")
        if not result:
            logger.warning("hook_extraction: empty LLM result persona=%s", persona)
            _record_failure(ctx, persona, session_id, "empty result")
            return

        n_facts, _n_insights = await _apply_result(ctx, persona, result, _project_tag(event))
        tool_calls_log = detail.get("tool_calls_log") or []
        if result.get("context_update"):
            _apply_context_update(ctx, persona, result["context_update"], tool_calls_log)
        # inventory_update は context とは別の LLM 呼び出し（mode="item"）でしか得られない。
        # 旧 pipeline の run_memory_llm は両方回していたが、この経路は context だけ
        # 呼んでいたので、会話由来の装備変更が静かに落ちていた（カード#203）。
        # item_* を直接呼んだターンは決定的に更新済みなので LLM を回さない
        # （_context_update_skips の skip_inventory が同じ判定）。
        _, _, _, _, skip_inventory = _context_update_skips(tool_calls_log)
        if not skip_inventory:
            item_result = await MemoryLLM().process(config, **common, mode="item")
            inv_update = (item_result or {}).get("inventory_update") or {}
            if inv_update:
                result["inventory_update"] = inv_update
                await _apply_inventory_update(ctx, persona, result, False)
        logger.info(
            "hook_extraction: %d facts saved persona=%s",
            n_facts,
            persona,
        )
        # 適用まで終わってから「見た」を残す。値が変わらなかった（no_change）場合でも
        # 進める——そうしないと「確認したが変化なし」と「未実行／失敗」が同じ見た目に
        # なる（計画書 12.5.6）。空結果と例外では呼ばない。それは「見ていない」。
        ctx.persona_service.mark_state_checked(persona)
    except Exception as e:
        logger.warning("hook_extraction failed: %s", e)
        _record_failure(ctx, persona, session_id, str(e))


def _safe_state_snapshot(ctx: AppContext, persona: str) -> tuple[str | None, dict[str, float] | None, datetime | None]:
    """best-effort で現在の場所・身体数値・スナップショット時刻を取る。"""
    try:
        res = ctx.persona_service.get_context(persona)
    except Exception:
        return None, None, None
    if not isinstance(res, Success) or res.value is None:
        return None, None, None
    state = res.value
    env = getattr(state, "environment", None)
    place = env.strip() if isinstance(env, str) and env.strip() else None
    raw_body = extract_body_metrics(state)
    numeric_body = {
        key: float(value)
        for key, value in (raw_body or {}).items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }
    snapped = getattr(state, "last_state_update", None)
    snapped_at = snapped if isinstance(snapped, datetime) else None
    return place, (numeric_body or None), snapped_at


async def _apply_result(ctx: AppContext, persona: str, result: dict, project_tag: str | None = None) -> tuple[int, int]:
    """LLM 抽出結果を保存し、(facts, insights) の保存件数を返す。

    pi-hook 経路が書き込むのは facts のみ。insights（reflection 記憶）は
    内省パイプラインの担域で、この経路では発生しないため常に 0。
    """
    n_facts = 0
    place, body_state, snapped_at = _safe_state_snapshot(ctx, persona)
    for fact in result.get("facts") or []:
        content = str(fact.get("content") or "").strip()
        if not content:
            continue
        if is_state_marker(content):
            logger.debug("hook_extraction: dropping state marker fact persona=%s: %s", persona, content[:60])
            continue
        tags = normalize_tags(fact.get("tags"))
        felt = felt_tag(fact.get("felt"))
        if felt and felt not in tags:
            tags.append(felt)
        raw_kind = str(fact.get("kind") or "").strip().lower()
        kind = raw_kind if raw_kind in VALID_KINDS else "semantic"
        emotion = normalize_emotion(str(fact.get("emotion") or "neutral").strip()) or "neutral"
        raw_intensity = fact.get("emotion_intensity")
        if raw_intensity is not None:
            emotion_intensity = _clamp_emotion_intensity(raw_intensity)
        else:
            emotion_intensity = 0.4 if emotion != "neutral" else 0.0
        raw_source = str(fact.get("source_type") or "").strip()
        source_type = raw_source if raw_source in {"user_stated", "user_implied", "llm_inferred"} else "user_stated"
        if await _create(
            ctx,
            persona,
            content,
            importance=normalize_importance(fact.get("importance")),
            tags=_with_project(tags, project_tag),
            emotion=emotion,
            emotion_intensity=emotion_intensity,
            kind=kind,
            source_type=source_type,
            place=place,
            body_state=body_state,
            state_snapped_at=snapped_at,
        ):
            n_facts += 1

    return n_facts, 0


async def _create(
    ctx: AppContext,
    persona: str,
    content: str,
    *,
    importance: float,
    tags: list[str],
    emotion: str = "neutral",
    emotion_intensity: float = 0.0,
    kind: str = "semantic",
    source_type: str = "user_stated",
    place: str | None = None,
    body_state: dict[str, float] | None = None,
    state_snapped_at: datetime | None = None,
    valid_until: datetime | None = None,
) -> bool:
    """重複（類似 ≥ settings.memory.duplicate_threshold）を skip して記憶を 1 件保存する。"""
    if await _is_duplicate(ctx, content):
        logger.debug("hook_extraction: skipping duplicate persona=%s: %s", persona, content[:60])
        return False
    mem_result = await ctx.memory_service.create_memory(
        content=content,
        importance=importance,
        tags=tags,
        emotion=emotion,
        emotion_intensity=emotion_intensity,
        kind=kind,
        source_type=source_type,
        place=place,
        body_state=body_state,
        state_snapped_at=state_snapped_at,
        valid_until=valid_until,
    )
    if not isinstance(mem_result, Success):
        logger.warning("hook_extraction: save failed persona=%s: %s", persona, content[:60])
        return False
    await _upsert_vector(ctx, persona, mem_result.value)
    return True


async def _is_duplicate(ctx: AppContext, content: str) -> bool:
    """意味検索の最上位スコアがしきい値を超えていれば重複とみなす。"""
    res = await ctx.search_engine.search(SearchQuery(text=content, top_k=3, mode="semantic"))
    if not isinstance(res, Success) or not res.value:
        return False
    return getattr(res.value[0], "score", 0.0) > ctx.settings.memory.duplicate_threshold


async def _upsert_vector(ctx: AppContext, persona: str, memory: Any) -> None:
    """ベクトルストアへの反映（失敗は非致命）。"""
    if ctx.vector_store is None:
        return
    with contextlib.suppress(Exception):
        await ctx.vector_store.upsert(persona, memory.key, memory.content)


def _apply_context_update(ctx: AppContext, persona: str, ctx_update: dict, tool_calls_log: list[dict] | None) -> None:
    """context_update を persona state に適用する（run_memory_llm と同一規約の薄い写し）。"""
    skip_emotion, skip_body, skip_state_text, skip_user_info, _ = _context_update_skips(tool_calls_log)

    emotion = ctx_update.get("emotion")
    if emotion and not skip_emotion:
        normalized = normalize_emotion(str(emotion).strip())
        if normalized and normalized != "neutral":
            ctx.persona_service.update_emotion(
                persona,
                normalized,
                _clamp_emotion_intensity(ctx_update.get("emotion_intensity")),
                context="llm_suggested",
            )
        elif normalized == "neutral":
            try:
                res = ctx.persona_service.get_context(persona)
            except Exception:
                res = None
            if isinstance(res, Success) and res.value is not None:
                cur_e = str(getattr(res.value, "emotion", "neutral") or "neutral")
                cur_i = float(getattr(res.value, "emotion_intensity", 0.0) or 0.0)
                raw_i = ctx_update.get("emotion_intensity")
                req_i = _clamp_emotion_intensity(raw_i) if raw_i is not None else None
                if (cur_e != "neutral" and (cur_i <= 0.35 or (req_i is not None and req_i <= 0.2))) or (
                    cur_e == "neutral" and cur_i > 0.2
                ):
                    ctx.persona_service.update_emotion(persona, "neutral", 0.0, context="llm_suggested")

    if not skip_state_text:
        state_fields: dict[str, object] = {
            key: val
            for key in ("physical_state", "mental_state")
            if isinstance(val := ctx_update.get(key), str) and val.strip()
        }
        body_updates, body_revisions = _body_delta_state(ctx, persona, ctx_update, skip_body=skip_body)
        state_fields.update(body_updates)
        if state_fields:
            # #217: delta 系だけ楽観ロック（
            # 「現在値を読んで差分を計算して書く」の間隙で別の書き手が入ると、
            # 加算ベースがずれたまま上書きする）。衝突したらこのターンの状態
            # 更新は捨てる（古い観測を後から書く方が有害）。
            applied = ctx.persona_service.update_physical_state(
                persona, expected_revisions=body_revisions, **state_fields
            )
            if isinstance(applied, Failure):
                logger.warning(
                    "hook_extraction: state update dropped (conflict) persona=%s keys=%s: %s",
                    persona,
                    sorted(body_revisions),
                    applied.error,
                )
        # relationship_status は空文字で Failure になるので strip 後の空は呼ばない
        rel = ctx_update.pop("relationship_status", None)
        if isinstance(rel, str) and rel.strip():
            ctx.persona_service.update_relationship(persona, rel.strip())
        # 場所は移動と同じ経路（生理コスト + ``place.moved``）。直接書くと滞在時間の
        # 起点が残らず、ダッシュボードが「新しい場所 + 古い到着時刻」を出す。
        env_raw = ctx_update.pop("environment", None)
        if isinstance(env_raw, str) and env_raw.strip():
            from nous.application.persona.movement import apply_move

            moved = apply_move(ctx, persona, env_raw, environment_text=env_raw, charge_if_unknown=False)
            if moved.ok:
                ctx_update["environment"] = env_raw
            else:
                logger.warning("hook_extraction: environment not applied: %s", moved.error)
    else:
        ctx_update.pop("environment", None)  # 適用されない値は SSE に流さない
        ctx_update.pop("relationship_status", None)

    if not skip_user_info:
        user_info = {
            key.removeprefix("user_"): str(val)
            for key, val in ctx_update.items()
            if key.startswith("user_") and val is not None
        }
        if user_info:
            ctx.persona_service.update_user_info(persona, user_info)

    context_note = ctx_update.get("context_note")
    if context_note:
        ctx.persona_service.update_persona_info(persona, {"context_note": context_note})


def _clamp_emotion_intensity(val: object) -> float:
    """感情強度を [0,1] に正規化（非数値は 0.5）。"""
    try:
        return _clamp(float(val) if val is not None else None)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.5


def _record_failure(ctx: AppContext, persona: str, session_id: str, reason: str) -> None:
    """抽出失敗を session_events に残す（dashboard 可視化用・失敗は非致命）。"""
    with contextlib.suppress(Exception):
        SessionEventRepository(ctx.connection).insert(
            SessionEvent(
                session_id=session_id,
                persona=persona,
                event_type=FAILED_EVENT_TYPE,
                summary=f"hook extraction failed: {reason}"[:500],
            )
        )
