"""MemoryLLM extractor: LLM calls, JSON parsing, and result application."""

from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING, Any

from nous.application.memory.extraction.prompts import (
    _CONTEXT_LLM_PROMPT,
    _ITEM_LLM_PROMPT,
)
from nous.domain.language import LanguageResolver
from nous.domain.memory.entities import VALID_KINDS, is_state_marker
from nous.domain.memory.felt import felt_tag
from nous.domain.persona.places import find_place
from nous.domain.search.engine import SearchQuery
from nous.domain.shared.result import Failure, Success
from nous.domain.shared.text_utils import strip_code_fence
from nous.domain.shared.time_utils import get_now
from nous.domain.value_objects import normalize_emotion
from nous.domain.value_objects import normalize_importance as _vo_normalize_importance
from nous.infrastructure.llm.base import LLMMessage
from nous.infrastructure.llm.factory import get_provider
from nous.infrastructure.llm.text_utils import collect_text
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig

logger = get_logger(__name__)

EXTRACT_FALLBACK_IMPORTANCE = 0.6
EXTRACT_FALLBACK_TAGS = ["auto_extract"]


def normalize_importance(v: object) -> float:
    """LLM産のimportanceを[0.0, 1.0]に正規化。非数値・範囲外・boolは0.6。"""
    if isinstance(v, bool):
        return EXTRACT_FALLBACK_IMPORTANCE
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return EXTRACT_FALLBACK_IMPORTANCE
    return f if 0.0 <= f <= 1.0 else EXTRACT_FALLBACK_IMPORTANCE


def normalize_tags(v: object) -> list[str]:
    """LLM産のtagsをlist[str]に正規化。文字列混入はsubstring誤爆防止で破棄→["auto_extract"]。"""
    if not isinstance(v, list):
        return list(EXTRACT_FALLBACK_TAGS)
    cleaned = [t.strip() for t in v if isinstance(t, str) and t.strip()]
    return cleaned or list(EXTRACT_FALLBACK_TAGS)


class MemoryLLM:
    """T35: ターン終了後に facts・context_update・inventory_update を一括抽出する。"""

    async def process(
        self,
        config: ChatConfig,
        user_message: str,
        assistant_response: str,
        *,
        context: str = "",
        inventory: str = "",
        persona_name: str = "assistant",
        persona_identity: str = "",
        mode: str = "context",
    ) -> dict:
        # mode: "context" = facts/context_update, "item" = inventory_update
        # (spec F で 1 呼び出しを 2 プロンプトに分割。逐次実行は run_memory_llm 側)。
        extract_model = config.extract_model.strip() or config.get_effective_model()
        if mode == "item" and getattr(config, "item_llm_dedicated", False):
            item_model = getattr(config, "item_llm_model", "").strip()
            model = item_model or extract_model
            provider_name = getattr(config, "item_llm_provider", "").strip() or config.provider
            item_key = getattr(config, "item_llm_api_key", "").strip()
            item_base = getattr(config, "item_llm_base_url", "").strip()
            if provider_name != config.provider:
                # 別 provider: chat の鍵/base_url/model を混ぜない (no-key-mixing)。
                # brain_llm_* と同じ規約 — item_llm_* 側で完結できないなら抽出しない。
                if not item_model:
                    logger.warning(
                        "MemoryLLM: item_llm_provider '%s' != chat provider '%s' but no item_llm_model; "
                        "item extraction disabled",
                        provider_name,
                        config.provider,
                    )
                    return {}
                if not item_key:
                    logger.warning(
                        "MemoryLLM: item_llm_provider '%s' != chat provider '%s' but no item_llm_api_key; "
                        "item extraction disabled",
                        provider_name,
                        config.provider,
                    )
                    return {}
                if not item_base:
                    logger.warning(
                        "MemoryLLM: item_llm_provider '%s' != chat provider '%s' but no item_llm_base_url; "
                        "item extraction disabled",
                        provider_name,
                        config.provider,
                    )
                    return {}
                api_key, base_url = item_key, item_base
            else:
                api_key = item_key or config.get_effective_api_key()
                base_url = item_base or config.get_effective_base_url()
        else:
            model = extract_model
            api_key = config.get_effective_api_key()
            base_url = config.get_effective_base_url()
            provider_name = config.provider
        if not api_key or not model:
            # 無言の {} は hook_extraction 側で "empty result" としか見えず原因が追えない。
            logger.warning(
                "MemoryLLM: no api_key/model for provider '%s' (mode=%s); extraction skipped",
                provider_name,
                mode,
            )
            return {}

        try:
            provider = get_provider(provider_name, api_key, model, base_url)
        except Exception as e:
            logger.warning("MemoryLLM: provider init failed: %s", e)
            return {}

        language_resolver = LanguageResolver(config)
        lang = language_resolver.resolve(user_message=user_message)
        prompt_template = _ITEM_LLM_PROMPT if mode == "item" else _CONTEXT_LLM_PROMPT
        prompt = prompt_template.format(
            language=LanguageResolver.display_name(lang),
            persona_name=persona_name,
            persona_identity=persona_identity.strip() or f"あなたは{persona_name}です。",
            context=context.strip() or "(情報なし)",
            inventory=inventory.strip() or "(なし)",
            user_message=user_message[:500],
            assistant_response=assistant_response[:500],
            # audit M2 — cue_time の相対表現（「明日」等）を絶対日時に解決させる基準時刻
            current_time=get_now().strftime("%Y-%m-%dT%H:%M"),
        )

        try:
            text = await collect_text(
                provider,
                messages=[LLMMessage(role="user", content=prompt)],
                system="",
                tools=[],
                temperature=0.0,
                max_tokens=config.extract_max_tokens,
            )
        except Exception as e:
            logger.warning("MemoryLLM: LLM call failed: %s", e)
            return {}

        return _parse_memory_llm_result(text or "")


def _parse_memory_llm_result(text: str) -> dict:
    """MemoryLLM出力のJSONをパースする。"""
    text = strip_code_fence(text)
    try:
        result = json.loads(text)
        if isinstance(result, dict):
            if "facts" not in result:
                result["facts"] = []
            result["facts"] = [f for f in result["facts"] if isinstance(f, dict) and "content" in f]
            if "context_update" not in result:
                result["context_update"] = {}
            if "inventory_update" not in result:
                result["inventory_update"] = {}
            return result
        # 後方互換: 古いファクト配列形式
        if isinstance(result, list):
            return {
                "facts": [f for f in result if isinstance(f, dict) and "content" in f],
                "context_update": {},
                "inventory_update": {},
            }
    except Exception as _e:
        logger.warning("MemoryLLM: failed to parse LLM output: %s", _e)
    return {}


def _current_place(ctx: AppContext, persona: str) -> str | None:
    """作成時の現在地（``PersonaState.environment``）を記憶に残す場所名にする。

    カタログにあれば正規化済みの名前（同じ場所が表記ゆれで別扱いにならないように）、
    無ければ生の文字列をそのまま使う。
    """
    try:
        state = ctx.persona_service.get_context(persona)
    except Exception as _e:
        logger.debug("MemoryLLM: failed to read current place: %s", _e)
        return None
    env = getattr(getattr(state, "value", None), "environment", None) if isinstance(state, Success) else None
    if not isinstance(env, str) or not env.strip():
        return None
    found = find_place(env)
    return found.name if found else env.strip()


async def _build_memory_llm_context(ctx: AppContext) -> tuple[str, str]:
    """MemoryLLM に渡すコンテキスト・インベントリ文字列を構築する。

    Returns:
        (context_str, inventory_str)
    """
    lines: list[str] = []
    persona = ctx.persona

    state_result = ctx.persona_service.get_context(persona)
    if isinstance(state_result, Success):
        state = state_result.value
        user_info = getattr(state, "user_info", {}) or {}
        user_name = user_info.get("name") or user_info.get("nickname") or ""
        if user_name:
            lines.append(f"ユーザー名: {user_name}")
        emotion = getattr(state, "emotion", "")
        if emotion:
            intensity = getattr(state, "emotion_intensity", None)
            lines.append(f"感情: {emotion}" + (f" (強度={intensity:.1f})" if intensity else ""))
        for field in ("mental_state", "physical_state", "environment"):
            val = getattr(state, field, "")
            if val:
                lines.append(f"{field}: {val}")

    # 装備品（context に含める）
    equip_result = ctx.equipment_service.get_equipment()
    if isinstance(equip_result, Success) and equip_result.value:
        equipped = {k: v for k, v in equip_result.value.items() if v}
        if equipped:
            equip_str = ", ".join(f"{k}={v}" for k, v in equipped.items())
            lines.append(f"装備: {equip_str}")

    # 所持品リスト
    inv_lines: list[str] = []
    try:
        items_result = ctx.equipment_service.search_items()
        if isinstance(items_result, Success) and items_result.value:
            for item in items_result.value[:10]:
                desc = f" ({item.description})" if getattr(item, "description", None) else ""
                inv_lines.append(f"  - {item.name}{desc}")
    except Exception as _e:
        logger.debug("MemoryLLM: failed to build context inventory: %s", _e)
    inventory_str = "\n".join(inv_lines)

    return "\n".join(lines), inventory_str


def _body_delta_state(
    ctx: AppContext, persona: str, ctx_update: dict, *, skip_body: bool
) -> tuple[dict[str, float], dict[str, int]]:
    """LLM の絶対値 fatigue/warmth/arousal を現在値からの delta（±0.2 clamp）変換する。

    - float 化できない値は drop
    - |applied - current| < 0.01 は書き込まない
    絶対値の直接書き込みは禁止。この経路のみ update_physical_state へ渡す。

    Returns:
        ``(updates, expected_revisions)``。後者は **値を読む前に** 取った revision
        で、そのまま ``update_physical_state(expected_revisions=…)`` に渡す（#217）。
        「読む → 差分を考える → 書く」の間隙で他の書き手が入っていれば衝突として
        落ちる。**値より先に revision を読む**のが要点（逆順だと新しい revision と
        古い値が揃ってガードがすり抜ける）。
    """
    if skip_body:
        return {}, {}

    body_keys = ("fatigue", "warmth", "arousal")
    raw_revisions = ctx.persona_service.get_state_revisions(persona, list(body_keys))

    current: dict[str, float] = {}
    state_result = ctx.persona_service.get_context(persona)
    if isinstance(state_result, Success):
        state = state_result.value
        for key in body_keys:
            raw = getattr(state, key, None)
            try:
                current[key] = float(raw) if raw is not None else 0.0
            except (TypeError, ValueError):
                current[key] = 0.0

    updates: dict[str, float] = {}
    revisions: dict[str, int] = {}
    for key in body_keys:
        val = ctx_update.get(key)
        if val is None:
            continue
        try:
            llm_value = float(val)
        except (TypeError, ValueError):
            logger.debug("MemoryLLM: dropping non-numeric %s: %r", key, val)
            continue
        cur = current.get(key, 0.0)
        new = max(0.0, min(1.0, llm_value))
        delta = max(-0.2, min(0.2, new - cur))
        applied = max(0.0, min(1.0, cur + delta))
        if abs(applied - cur) >= 0.01:
            updates[key] = applied
            # まだ書いていない key は revision 0（repo の INSERT 側と同じ規約）
            revisions[key] = raw_revisions.get(key) or 0
    return updates, revisions


_STATE_TEXT_KEYS = {
    "mental_state",
    "physical_state",
    "environment",
    "relationship_status",
}
# 注: skip はキー単位ではなくフラグ単位。relationship_status だけを書いたターンでも
# environment/physical_state/mental_state の抽出側適用が丸ごと skip される（安全側に倒している）。


def _is_item_write_tool(name: str, tool_input: dict | None = None) -> bool:
    """inventory を変化させる item_* ツールか（Web 直名と pi の mcp__<server>__item_* 両方）。
    item_search と item_manage(action=search) は read-only なので除外。
    pi 経路は action の値が来ないため、item_manage は安全側（write）に倒す。"""
    bare = name.split("__")[-1]
    if bare == "item_search":
        return False
    if (
        bare == "item_manage"
        and isinstance(tool_input, dict)
        and str(tool_input.get("action") or "").strip().lower() == "search"
    ):
        return False
    return bare.startswith("item_")


def _context_update_skips(tool_calls_log: list[dict] | None) -> tuple[bool, bool, bool, bool, bool]:
    """メインLLMが今ターン直接更新した領域を抽出LLMの適用から除外する (spec F)。

    戻り値: (skip_emotion, skip_body, skip_state_text, skip_user_info, skip_inventory)
    - update_context: 感情/身体/状態テキスト/user_* をスキップ
    - item_* (検索除く・item_search は read-only): inventory_update をスキップ
    """
    skip_emotion = skip_body = skip_state_text = skip_user_info = skip_inventory = False
    for entry in tool_calls_log or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("tool") or ""
        raw_input = entry.get("input")
        if isinstance(raw_input, dict):
            tool_input: dict = raw_input
        else:
            # pi 経路は引数値を送らない設計（nous-events.ts の privacy 不変条件）。
            # キー名だけで判定する（判定に値は不要）。
            arg_keys = entry.get("arg_keys")
            tool_input = {str(k): None for k in arg_keys} if isinstance(arg_keys, list) else {}
        if name == "update_context" or (isinstance(name, str) and name.endswith("__update_context")):
            if "emotion" in tool_input or "emotion_intensity" in tool_input:
                skip_emotion = True
            if {"body_state", "fatigue", "warmth", "arousal"} & tool_input.keys():
                skip_body = True
            if _STATE_TEXT_KEYS & tool_input.keys():
                skip_state_text = True
            if any(k.startswith("user_") for k in tool_input):
                skip_user_info = True
        elif isinstance(name, str) and _is_item_write_tool(name, tool_input):
            skip_inventory = True
    return skip_emotion, skip_body, skip_state_text, skip_user_info, skip_inventory


def item_tools_used(tool_calls_log: list[dict] | None) -> bool:
    """そのターンに inventory を変化させる item_* ツールが呼ばれたか（audit M9-c）。

    item_search は read-only なので除外する。True のターンは inventory がツールに
    よって決定的に更新済み（skip_inventory で LLM 出力は適用されない）なので、
    呼出元 (post.py) は item 抽出 LLM をスキップする判定に使う。
    """
    for entry in tool_calls_log or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("tool") or ""
        raw_input = entry.get("input")
        tool_input = raw_input if isinstance(raw_input, dict) else None
        if isinstance(name, str) and _is_item_write_tool(name, tool_input):
            return True
    return False


async def run_memory_llm(
    ctx: AppContext,
    config: ChatConfig,
    payload: dict,
    tool_calls_log: list[dict] | None = None,
    item_tools_used: bool = True,
) -> dict:
    """T35: 遅延MemoryLLM処理。facts保存 + context/inventory更新を行う。結果dictを返す。

    item_tools_used: audit M9-c。True のとき（inventory を変化させる item_* ツール
    呼出があり inventory が決定的に更新済みのターン）item 抽出 LLM を呼ばず
    ``inventory_update`` を空 dict で返す。False のときは item 抽出 LLM を実行し
    会話由来の装備変更を拾う。既定 True は後方互換用（既存テスト・直接呼出しの
    意味を変えない）。呼出元 post.py は同一ターンの tool_calls_log から判定した値
    を明示的に渡す。
    """
    user_message = payload.get("user", "")
    assistant_response = payload.get("assistant", "")
    if not user_message and not assistant_response:
        return {}
    try:
        result = await _run_memory_llm_calls(
            ctx, config, payload, user_message, assistant_response, item_tools_used=item_tools_used
        )

        persona = ctx.persona

        # facts: スマートアップサート（類似度 > 0.85 ならスキップ）
        facts = result.get("facts", [])
        await _save_extracted_facts(ctx, persona, facts)

        # context_update: 感情・状態を更新
        ctx_update = result.get("context_update", {})
        (
            skip_emotion,
            skip_body,
            skip_state_text,
            skip_user_info,
            skip_inventory,
        ) = _context_update_skips(tool_calls_log)
        if ctx_update:
            await _apply_context_update(
                ctx, persona, ctx_update, skip_emotion, skip_body, skip_state_text, skip_user_info
            )

        # inventory_update: 装備変更 + アイテム追加/削除/更新
        await _apply_inventory_update(ctx, persona, result, skip_inventory)

        return result

    except Exception as e:
        logger.warning("run_memory_llm failed: %s", e)
        return {}


async def _run_memory_llm_calls(
    ctx: AppContext,
    config: ChatConfig,
    payload: dict,
    user_message: str,
    assistant_response: str,
    item_tools_used: bool = True,
) -> dict:
    """MemoryLLM を context → item の順に実行し、抽出結果 dict を返す。

    item_tools_used は「そのターンに inventory を変化させる item_* ツールが
    呼ばれ inventory が決定的に更新済みか」を表す。True なら item 抽出 LLM を
    呼ばず ``inventory_update`` を空 dict にし、False なら item 抽出 LLM を
    実行して会話由来の装備変更を拾う（audit M9-c）。
    """
    context_str, inventory_str = await _build_memory_llm_context(ctx)
    persona_name = ctx.persona or "assistant"
    persona_identity = (config.system_prompt or "").strip()
    from nous.application.memory.extraction.llm import MemoryLLM as _MemoryLLM

    llm = _MemoryLLM()
    common: dict = dict(
        user_message=user_message,
        assistant_response=assistant_response,
        context=context_str,
        inventory=inventory_str,
        persona_name=persona_name,
        persona_identity=persona_identity,
    )
    result = await llm.process(config, **common, mode="context")
    if not result:
        logger.warning("MemoryLLM: empty context result drift=empty_result persona=%s", persona_name)
        result = {"facts": [], "context_update": {}}
    # item 抽出は context の後に逐次実行し inventory_update のみ上書き (spec F・並列化しない)
    # audit M9-c: inventory を変化させる item_* ツールが呼ばれたターンは、
    # ツールが既に inventory を決定的に更新しており skip_inventory により LLM 出力も
    # 適用されない（＝呼べば純粋な無駄）。LLM 抽出は会話由来の装備変更を拾える唯一の
    # 経路なので、ツール未使用ターンにのみ実行する。
    if item_tools_used:
        result["inventory_update"] = {}
    else:
        item_result = await llm.process(config, **common, mode="item")
        result["inventory_update"] = (item_result or {}).get("inventory_update") or {}
        if not result.get("inventory_update"):
            logger.info("MemoryLLM: item extractor returned no inventory changes persona=%s", persona_name)
    return result


async def _save_extracted_facts(ctx: AppContext, persona: str, facts: list) -> None:
    """facts をスマートアップサート（類似度 > 0.85 ならスキップ）で保存する。"""
    place = _current_place(ctx, persona)
    for fact in facts:
        content = fact.get("content", "")
        if not content:
            logger.warning("MemoryLLM: skipping empty fact drift=empty_fact_skip persona=%s", persona)
            fact["_saved"] = False
            continue
        dup_check = await ctx.search_engine.search(SearchQuery(text=content, top_k=3, mode="semantic"))
        if isinstance(dup_check, Success) and dup_check.value:
            top_hit = dup_check.value[0]
            hit_score = top_hit.score if hasattr(top_hit, "score") else 0.0
            if hit_score > 0.85:
                logger.warning(
                    "MemoryLLM: skipping duplicate fact drift=duplicate_skip score=%.2f persona=%s: %s",
                    hit_score,
                    persona,
                    content[:60],
                )
                fact["_saved"] = False
                continue
        tags = normalize_tags(fact.get("tags"))
        # #40: 体験記憶に「その時の感情1語」を残す（検索の felt_boost が拾う）
        felt = felt_tag(fact.get("felt"))
        if felt:
            tags.append(felt)
        # 瞬間の状態は記憶にしない（#215）。LLM が ``mental_state: 眠い`` のような
        # fact を返すと状態が記憶表に戻り、ベクトル近傍を占めて実記憶を押し出す。
        # 状態は persona_state の欄にあり、context_loader が別経路で注入する。
        if is_state_marker(content):
            logger.debug("MemoryLLM: dropping state marker fact persona=%s: %s", persona, content[:60])
            fact["_saved"] = False
            continue
        save_kwargs: dict = {}
        # audit L3: honor the extractor's kind instead of always defaulting to semantic
        raw_kind = str(fact.get("kind") or "").strip().lower()
        if raw_kind in VALID_KINDS:
            save_kwargs["kind"] = raw_kind
        mem_result = await ctx.memory_service.create_memory(
            content=content,
            importance=normalize_importance(fact.get("importance")),
            tags=tags,
            emotion=fact.get("emotion", "neutral"),
            place=place,
            **save_kwargs,
        )
        if isinstance(mem_result, Success) and ctx.vector_store is not None:
            with contextlib.suppress(Exception):
                await ctx.vector_store.upsert(persona, mem_result.value.key, mem_result.value.content)
        if isinstance(mem_result, Success):
            fact["memory_key"] = mem_result.value.key
            fact["_saved"] = True
        else:
            logger.warning("MemoryLLM: fact save failed drift=save_failed persona=%s: %s", persona, content[:60])
            fact["_saved"] = False
    if facts:
        logger.info("MemoryLLM: processed %d facts for persona=%s", len(facts), persona)


def _peer_id(ctx: AppContext, persona: str) -> str:
    """関係の相手（``relationships.peer_id``）を現在の user_info から取る。

    ``injection.relationship_lines`` と同じ解決順（name → nickname）に揃える。
    違う順で取ると、書いた行を読む側が引けずに無言で空になる。
    """
    try:
        res = ctx.persona_service.get_context(persona)
        state = getattr(res, "value", None) if isinstance(res, Success) else None
        user_info = getattr(state, "user_info", None) or {}
        return str(user_info.get("name") or user_info.get("nickname") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


async def _apply_context_update(
    ctx: AppContext,
    persona: str,
    ctx_update: dict,
    skip_emotion: bool,
    skip_body: bool,
    skip_state_text: bool,
    skip_user_info: bool,
) -> None:
    """context_update の感情・状態・user_info・context_note を適用する。"""
    emotion = ctx_update.get("emotion")
    intensity = ctx_update.get("emotion_intensity")
    # 不変条件: ctx_update は「適用された値」のみを保持する。
    # post.py がこの dict を ContextUpdateSSE にそのまま流すため、
    # 適用しなかった感情フィールドは捨てる（非正典ラベルが捨てられ、
    # メインLLMが書いた感情と二重書きになるのを防ぐ）。
    normalized = normalize_emotion(str(emotion).strip()) if emotion else ""
    if normalized and normalized != "neutral" and not skip_emotion:
        ctx_update["emotion"] = normalized
        # f2: 非数値・範囲外を境界で正規化、失敗時は欠損扱い
        try:
            _norm_int = _vo_normalize_importance(float(intensity) if intensity is not None else None)
        except (TypeError, ValueError):
            _norm_int = 0.5
            ctx_update.pop("emotion_intensity", None)
        else:
            if intensity is not None:
                ctx_update["emotion_intensity"] = _norm_int
        ctx.persona_service.update_emotion(
            persona,
            normalized,
            _norm_int,
            context="llm_suggested",
        )
    else:
        if emotion:
            logger.debug("MemoryLLM: not applying emotion label: %r", emotion)
        ctx_update.pop("emotion", None)
        ctx_update.pop("emotion_intensity", None)

    state_fields: dict[str, Any] = {}
    env_val: str | None = None
    rel_val: str | None = None
    # physical_state/mental_state → persona state（恒久メモリを汚さず
    # state フィールドとして永続化する）。値は SSE に流さない（従来契約）
    if skip_state_text:
        for key in ("physical_state", "mental_state", "environment", "relationship_status"):
            ctx_update.pop(key, None)
    else:
        for key in ("physical_state", "mental_state"):
            val = ctx_update.get(key)
            if val is not None and str(val).strip():
                state_fields[key] = val
            ctx_update.pop(key, None)
        env_raw = ctx_update.pop("environment", None)  # 非 str は適用されない → SSE にも流さない
        if isinstance(env_raw, str) and env_raw.strip():
            env_val = env_raw
        # relationship_status は空文字で Failure になるので strip 後の空は呼ばない
        rel_raw = ctx_update.get("relationship_status")
        if isinstance(rel_raw, str) and rel_raw.strip():
            rel_val = rel_raw
        ctx_update.pop("relationship_status", None)
    body_applied, body_revisions = _body_delta_state(ctx, persona, ctx_update, skip_body=skip_body)
    state_fields.update(body_applied)
    # 適用値（delta 変換後）で生の絶対値を置換 — post.py の ContextUpdateSSE が
    # state 実値と一致するようにする（5.2 がそのまま流れる事故を防ぐ）
    for key in ("fatigue", "warmth", "arousal"):
        if ctx_update.get(key) is not None:
            if key in body_applied:
                ctx_update[key] = body_applied[key]
            else:
                ctx_update.pop(key, None)
    if state_fields:
        # #217: delta 系だけ楽観ロックする。「現在値を読んで差分を計算して書く」の
        # 間隙で別の書き手（別セッション・hook・MCP）が入ると、加算ベースが
        # ずれたまま上書きしてしまう。衝突したらこのターンの状態更新は捨てる
        # （古い観測を後から書く方が有害。自動マージはしない）。
        applied = ctx.persona_service.update_physical_state(
            persona,
            expected_revisions=body_revisions,
            **state_fields,
        )
        if isinstance(applied, Failure):
            logger.warning(
                "MemoryLLM: state update dropped (conflict) persona=%s keys=%s: %s",
                persona,
                sorted(body_revisions),
                applied.error,
            )
    if rel_val is not None:
        ctx.persona_service.update_relationship(persona, rel_val.strip())
        # ペルソナ全体の1本だけでなく、相手ごとにも残す（#215）。
        # ``relationships`` は読む道（injection.relationship_lines）だけがあり、書く側が
        # 一人も居なかったので常に空だった。関係を尋ねられても想起からは何も出ず、
        # 注入の <relationships> も空のままになる（実測で「関係の記憶が実在しない」）。
        # 相手は user_info.name（注入側と同じ解決順）、無ければ書かない。
        _peer = _peer_id(ctx, persona)
        _repo = getattr(ctx, "relationship_repo", None)
        if _peer and _repo is not None:
            try:
                _repo.upsert(persona, _peer, status=rel_val.strip())
            except Exception:  # noqa: BLE001 — 関係の記録で turn を落とさない
                logger.debug("relationship upsert failed", exc_info=True)
    if env_val is not None:
        # 場所は移動と同じ経路（生理コスト + ``place.moved``）。ここで直接 state に
        # 書くと滞在時間の起点が残らず、ダッシュボードが「新しい場所 + 古い到着時刻」を出す。
        from nous.application.persona.movement import apply_move

        moved = apply_move(ctx, persona, env_val, environment_text=env_val, charge_if_unknown=False)
        if moved.ok:
            ctx_update["environment"] = env_val
            # SSE に流す身体値は移動後の実値に揃える（移動前の値を出すと嘘になる）。
            if ctx_update.get("fatigue") is not None and moved.fatigue is not None:
                ctx_update["fatigue"] = moved.fatigue
            if ctx_update.get("arousal") is not None and moved.arousal is not None:
                ctx_update["arousal"] = moved.arousal
        else:
            logger.warning("MemoryLLM: environment not applied: %s", moved.error)

    # user_info fields → update_user_info
    # 不変条件: ctx_update は適用値のみ保持（post.py の ContextUpdateSSE が
    # そのまま流す）。適用/スキップに関わらず user_* は必ず取り除く。
    user_info_map = {}
    for key in [k for k in ctx_update if k.startswith("user_")]:
        val = ctx_update.pop(key)
        if val is not None and not skip_user_info:
            user_info_map[key.replace("user_", "")] = str(val)
    if user_info_map:
        ctx.persona_service.update_user_info(persona, user_info_map)

    # context_note → persona_info（session continuity）
    context_note = ctx_update.get("context_note")
    if context_note:
        ctx.persona_service.update_persona_info(persona, {"context_note": context_note})


async def _apply_inventory_update(ctx: AppContext, persona: str, result: dict, skip_inventory: bool) -> None:
    """inventory_update（装備変更 + アイテム追加/削除/更新）を適用する。"""
    inv_update = result.get("inventory_update", {})
    if skip_inventory:
        # メインLLMが item_* を直接呼んだターンは抽出結果を適用しない
        # (InventoryUpdateSSE にも流さない)。
        inv_update = {}
        result["inventory_update"] = {}
    equip_map = inv_update.get("equip", {})
    unequip_list = inv_update.get("unequip", [])
    remove_items = inv_update.get("remove_items", [])
    add_items = inv_update.get("add_items", [])
    update_items = inv_update.get("update_items", [])

    for item_name in remove_items:
        if isinstance(item_name, str) and item_name.strip():
            ctx.equipment_service.remove_item(item_name.strip())

    for item_data in add_items:
        if isinstance(item_data, dict):
            name = item_data.get("name", "").strip()
            if name:
                ctx.equipment_service.add_item(
                    name,
                    category=item_data.get("category"),
                    description=item_data.get("description"),
                )

    for item_data in update_items:
        if isinstance(item_data, dict):
            name = item_data.get("name", "").strip()
            if name:
                # Allowlist LLM-provided keys: they become SQL column names
                # downstream (equipment_repo UPDATE SET clause).
                allowed = {"item_name", "category", "description", "visual_desc", "quantity", "tags"}
                updates = {k: v for k, v in item_data.items() if k in allowed and v is not None}
                if updates:
                    ctx.equipment_service.update_item(name, **updates)

    if equip_map and isinstance(equip_map, dict):
        # audit M9 — auto_add is explicit here, and deliberately True: the extraction
        # path runs on free-form conversation, so the persona may mention wearing
        # something that has no inventory row yet. ``EquipmentService.equip`` does not
        # validate item existence, so ``auto_add=False`` would leave a dangling
        # equipment_slots row instead of a usable item — the *tool* path
        # (``item_equip``) stays at False and is therefore the one that must not
        # invent items.
        equip_result = ctx.equipment_service.equip(equip_map, auto_add=True)
        if isinstance(equip_result, Success):
            # audit:C2 — appearance parity: chat extractor equip must update persona state
            ctx.equipment_service.recompute_appearance(ctx.persona_service, persona)
    if unequip_list and isinstance(unequip_list, list):
        for slot in unequip_list:
            ctx.equipment_service.unequip([slot])
        # audit:C2 — unequip must recompute appearance too (was equip-only)
        ctx.equipment_service.recompute_appearance(ctx.persona_service, persona)
