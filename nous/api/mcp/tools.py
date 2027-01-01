from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer  # noqa: TC002
from mcp.shared.exceptions import MCPError
from pydantic import Field

from nous.api.mcp._envelope import ToolErrorCode, parse_envelope, tool_error, tool_ok
from nous.api.mcp.middleware import PersonaRequiredError, get_current_persona
from nous.application.use_cases import AppContextRegistry

logger = logging.getLogger(__name__)


def _envelope_wrap(result: object) -> str:
    """Convert legacy plain-text tool results into the common envelope (audit C1).

    Single funnel for the MCP surface: every tool return passes through here,
    so no plain text escapes unwrapped and the success signal is structural.
    """
    if parse_envelope(result) is not None:
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    if isinstance(result, str):
        if result.startswith("No memory"):
            return tool_error(ToolErrorCode.NOT_FOUND, result)
        if result.startswith("Ambiguous match"):
            return tool_error(ToolErrorCode.AMBIGUOUS_MATCH, result)
        if result.startswith("Error:"):
            return tool_error(ToolErrorCode.INTERNAL, result.removeprefix("Error: ").strip())
        return tool_ok(result)
    if isinstance(result, dict):
        # Legacy {"ok": bool, ...} dicts (update_context).
        extra = {k: v for k, v in result.items() if k not in ("ok", "result", "error")}
        if result.get("ok"):
            return tool_ok(result.get("result", ""), **extra)
        return tool_error(ToolErrorCode.INTERNAL, str(result.get("error", "unknown")), **extra)
    return tool_ok(str(result))


# =============================================================================
# Core tool implementations — shared between MCP and builtin
# =============================================================================


# ── Re-export core implementations from sub-modules ──
from nous.api.mcp._tools_alias import (  # noqa: E402, F401
    _tool_memory_declare_alias,
    _tool_memory_delete_alias,
    _tool_memory_list_aliases,
)
from nous.api.mcp._tools_helpers import (  # noqa: E402, F401
    _build_time_comment,
    _format_lightweight_response,
    _format_state_block,
    _format_state_diff,
    _parse_days_from_relative,
)
from nous.api.mcp._tools_item import (  # noqa: E402, F401
    _tool_item_add,
    _tool_item_equip,
    _tool_item_search,
    _tool_item_unequip,
)
from nous.api.mcp._tools_memory import (  # noqa: E402, F401
    MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT,
    _tool_memory_changes,
    _tool_memory_create,
    _tool_memory_delete,
    _tool_memory_feedback,
    _tool_memory_read,
    _tool_memory_read_many,
    _tool_memory_search,
    _tool_memory_stats,
    _tool_memory_update,
)
from nous.api.mcp._tools_persona import (  # noqa: E402, F401  # noqa: E402, F401
    _tool_session_begin,
    _tool_update_context,
)
from nous.api.mcp._tools_recall import _tool_recall  # noqa: E402, F401
from nous.api.mcp._tools_relations import (  # noqa: E402, F401
    _tool_memory_declare_relation,
    _tool_memory_declare_relation_type,
    _tool_memory_list_relation_types,
    _tool_memory_query_relations,
)
from nous.api.mcp._tools_wiki import (  # noqa: E402, F401
    _tool_wiki_delete,
    _tool_wiki_grep,
    _tool_wiki_ls,
    _tool_wiki_outline,
    _tool_wiki_read,
    _tool_wiki_search,
    _tool_wiki_write,
)

# =============================================================================
# Dispatch table — maps tool name → (core_function, docstring)
# =============================================================================

TOOL_DISPATCH: dict[str, Any] = {
    "session_begin": _tool_session_begin,
    "memory_create": _tool_memory_create,
    "memory_read": _tool_memory_read,
    "memory_update": _tool_memory_update,
    "memory_delete": _tool_memory_delete,
    "memory_search": _tool_memory_search,
    "memory_read_many": _tool_memory_read_many,
    "memory_changes": _tool_memory_changes,
    "memory_feedback": _tool_memory_feedback,
    "recall": _tool_recall,
    "memory_stats": _tool_memory_stats,
    "memory_declare_alias": _tool_memory_declare_alias,
    "memory_list_aliases": _tool_memory_list_aliases,
    "memory_delete_alias": _tool_memory_delete_alias,
    "memory_declare_relation_type": _tool_memory_declare_relation_type,
    "memory_list_relation_types": _tool_memory_list_relation_types,
    "memory_declare_relation": _tool_memory_declare_relation,
    "memory_query_relations": _tool_memory_query_relations,
    "update_context": _tool_update_context,
    "item_add": _tool_item_add,
    "item_equip": _tool_item_equip,
    "item_search": _tool_item_search,
    "item_unequip": _tool_item_unequip,
    "wiki_read": _tool_wiki_read,
    "wiki_write": _tool_wiki_write,
    "wiki_ls": _tool_wiki_ls,
    "wiki_grep": _tool_wiki_grep,
    "wiki_delete": _tool_wiki_delete,
    "wiki_outline": _tool_wiki_outline,
    "wiki_search": _tool_wiki_search,
}


# MCP registration — thin wrappers around core implementations
# =============================================================================


def _parse_description_overrides() -> dict[str, str]:
    """Parse NOUS_TOOL_DESCRIPTION_OVERRIDE env var.
    Format: tool_name=new_description,tool_name2=desc2
    Comma-separated, name=value pairs."""
    import os

    raw = os.environ.get("NOUS_TOOL_DESCRIPTION_OVERRIDE", "")
    if not raw.strip():
        return {}
    overrides: dict[str, str] = {}
    for part in raw.split(","):
        part = part.strip()
        if "=" in part:
            name, desc = part.split("=", 1)
            overrides[name.strip()] = desc.strip()
    return overrides


def register_tools(mcp: MCPServer) -> None:
    """Register flat-named MCP tools."""
    _desc_overrides = _parse_description_overrides()

    def _tool(name: str):
        """Return @mcp.tool() decorator with optional description override."""
        desc = _desc_overrides.get(name)
        if desc:
            return mcp.tool(description=desc)
        return mcp.tool()

    # session_begin (audit M8: canonical session-start entry, owns side effects)
    @_tool("session_begin")
    async def session_begin(project: str | None = None) -> str:
        """Call FIRST at session start. Returns persona state + memory overview (~500-800 tokens)
        and records session side effects: conversation time and one-shot body/mental state consumption.
        project: 任意。project:<slug> タグ付き記憶を PROJECT MEMORIES 節で表示する。"""
        p = _resolve_persona()
        r = await _tool_session_begin(AppContextRegistry.get(p), p, project=project)
        return _envelope_wrap(r)

    # memory_create
    @_tool("memory_create")
    async def memory_create(
        content: str = "",
        importance: float | None = None,
        tags: list[str] | None = None,
        privacy_level: str = "internal",
        source_context: str | None = None,
        kind: str = "semantic",
        defer_vector: bool = False,
        skip_duplicate_check: bool = False,
        project: str | None = None,
    ) -> str:
        """記憶を作成する。あなたやユーザーに関する重要な事実・好み・出来事を記録せよ。
        content は必須（空文字列は拒否される）。importance は None かつエンリッチメント有効時に LLM が自動評価。
        tags: 分類タグ。project: 現在のプロジェクトの project:<slug> タグ（例: "nous" —
        AGENTS.md の project: 行と同じ値）。指定時は tags に project:<slug> を必ず含めて保存する
        （セッション開始時に project を把握しているなら、あなたに常時付けて記録せよ）。
        なお 50 字超・記法違反の slug はタグ化されず、内容だけ保存される。
        kind: 記憶の種類 — episodic（具体的な出来事）、
        semantic（一般的事実）、procedural（手順・パターン）、prospective（将来の予定・意図）。
        defer_vector: 即時ベクターインデックスをスキップ。
        skip_duplicate_check: 意味的重複チェックをスキップ（既定 False = 重複チェック有効、監査 M5）。

        **Important**: Call context_update/update_context *before* memory_create
        if your emotional or physical state has changed. The system automatically
        snapshots your current persona state (emotions + body_state) at memory creation time —
        this enables searching memories by the emotional/physical context in which they were created.
        When emotion is omitted, the current persona emotion is automatically attached
        (indicated by auto_emotion: true in response)."""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_create(
                AppContextRegistry.get(p),
                p,
                content=content,
                importance=importance,
                tags=tags,
                privacy_level=privacy_level,
                source_context=source_context,
                kind=kind,
                defer_vector=defer_vector,
                skip_duplicate_check=skip_duplicate_check,
                project=project,
            )
        )

    # memory_read
    @_tool("memory_read")
    async def memory_read(
        memory_key: str | None = None,
        limit: int = 10,
        offset: int = 0,
        key: str | None = None,
    ) -> str:
        """Read a memory by key, or list most recent if key omitted. Use limit/offset for pagination.
        key は memory_key のエイリアス。"""
        if key and not memory_key:
            memory_key = key
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_read(AppContextRegistry.get(p), p, memory_key=memory_key, limit=limit, offset=offset)
        )

    # memory_update
    @_tool("memory_update")
    async def memory_update(
        memory_key: str = "",
        content: str | None = None,
        importance: float | None = None,
        emotion: str | None = None,
        emotion_intensity: float | None = None,
        tags: list[str] | None = None,
        privacy_level: str | None = None,
        key: str = "",
        resolved: bool = False,
    ) -> str:
        """Update a memory. Only provided fields are changed.
        importance must be 0.0-1.0. Invalid emotion silently falls back to neutral.
        key は memory_key のエイリアス。
        resolved: その記憶が未解決の問い（open-question）なら「解消済み」として閉じる
        （同じ問いの重複も一緒に消える。閉じる = 削除なので内容は戻らない）。"""
        if key and not memory_key:
            memory_key = key
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_update(
                AppContextRegistry.get(p),
                p,
                memory_key=memory_key,
                content=content,
                importance=importance,
                emotion=emotion,
                emotion_intensity=emotion_intensity,
                tags=tags,
                privacy_level=privacy_level,
                resolved=resolved,
            )
        )

    # memory_delete
    @_tool("memory_delete")
    async def memory_delete(
        memory_key: str | None = None,
        query: str | None = None,
        key: str | None = None,
    ) -> str:
        """Delete (tombstone) a memory by key or query. Returns key and content snippet of deleted memory.
        key は memory_key のエイリアス。"""
        if key and not memory_key:
            memory_key = key
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_delete(AppContextRegistry.get(p), p, memory_key=memory_key, query=query)
        )

    # memory_search
    @_tool("memory_search")
    async def memory_search(
        query: str,
        top_k: int = 5,
        tags: list[str] | None = None,
        date_range: str | None = None,
        min_importance: float | None = None,
        emotion: str | None = None,
        profile: str | None = None,
        importance_weight: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0,
        recency_weight: Annotated[float, Field(ge=0.0, le=1.0)] = MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT,
        vector_weight: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0,
        keyword_weight: Annotated[float, Field(ge=0.0, le=1.0)] = 1.0,
        kind: str | None = None,
        sort: str | None = None,
        decision: bool | None = None,
        hops: int | None = None,
        request_id: str | None = None,
        trace: bool = False,
        snippet_chars: int | None = None,
        related_to_key: str | None = None,
        entity: str | None = None,
        why: bool = False,
    ) -> str:
        """ハイブリッド検索で記憶を検索。会話が過去の出来事に言及したとき、またはあなたやユーザーについての文脈が必要なときに使用せよ。
        返るのは記憶（事実・発話単位）だけ。編集済みトピック（まとめ wiki）は wiki_ls / wiki_read / wiki_grep を使い分けよ。
        date_range: "7d","30d","昨日"。
        profile: 重みプリセット — "recent"（最新優先）/ "deep"（関連度優先）。指定時は個別重みを上書き（監査 M7）。
        importance_weight/recency_weight: RRF スコアリングのブースト値 (0.0-1.0)。通常は指定せず profile を使え。
        vector_weight/keyword_weight: セマンティック/キーワード信号の RRF ソース重み。
        kind: 記憶の種類でフィルタ — episodic（具体的な出来事）/ semantic（一般的事実）/ procedural（手順・パターン）/ prospective（将来の予定・意図）。
        sort: "updated_at" 指定で更新日時降順（最新優先）。
        decision: Jev 型判定ゲートの ON/OFF（未指定なら persona 設定）。hops: multi-hop 最大ホップ数（1-5）。request_id: 可視化イベント相関用ID。trace: true で検索各ステージの recall trace を data.trace に返す。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_search(
                AppContextRegistry.get(p),
                p,
                query=query,
                top_k=top_k,
                tags=tags,
                date_range=date_range,
                min_importance=min_importance,
                emotion=emotion,
                profile=profile,
                importance_weight=importance_weight,
                recency_weight=recency_weight,
                vector_weight=vector_weight,
                keyword_weight=keyword_weight,
                kind=kind,
                sort=sort,
                decision=decision,
                hops=hops,
                request_id=request_id,
                trace=trace,
                snippet_chars=snippet_chars,
                related_to_key=related_to_key,
                entity=entity,
                why=why,
            )
        )

    # memory_read_many (#413)
    @_tool("memory_read_many")
    async def memory_read_many(keys: list[str]) -> str:
        """複数の記憶を key 指定でまとめて読む（最大50件、入力順、missing も返す）。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_memory_read_many(AppContextRegistry.get(p), p, keys=keys))

    # memory_changes (#415)
    @_tool("memory_changes")
    async def memory_changes(
        since: str,
        project: str | None = None,
        kinds: list[str] | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> str:
        """since（ISO-8601）以降に更新/作成された記憶・wiki・未解決問いの差分フィード。tombstone も含む。
        cursor: 前ページの next_cursor を渡すと重複・欠落なく継続できる。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_changes(
                AppContextRegistry.get(p),
                p,
                since=since,
                project=project,
                kinds=kinds,
                limit=limit,
                cursor=cursor,
            )
        )

    # memory_feedback (#416)
    @_tool("memory_feedback")
    async def memory_feedback(
        query: str | None = None,
        key: str | None = None,
        kind: str = "useful",
        note: str | None = None,
    ) -> str:
        """検索フィードバックを記録する。kind: useful/stale/duplicate/missing/zero_hit。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_feedback(AppContextRegistry.get(p), p, query=query, key=key, kind=kind, note=note)
        )

    # recall (#412)
    @_tool("recall")
    async def recall(
        query: str,
        project: str | None = None,
        budget_chars: int = 2000,
        sources: list[str] | None = None,
        top_k: int = 5,
        offset: int = 0,
    ) -> str:
        """記憶・wiki・関係・未解決問いを横断検索する（budget_chars 予算でページング）。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_recall(
                AppContextRegistry.get(p),
                p,
                query=query,
                project=project,
                budget_chars=budget_chars,
                sources=sources,
                top_k=top_k,
                offset=offset,
            )
        )

    # memory_stats
    @_tool("memory_stats")
    async def memory_stats(top_n: int = 20) -> str:
        """Get memory statistics: total count, tag/emotion distributions (top_n entries each)."""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_memory_stats(AppContextRegistry.get(p), p, top_n=top_n))

    # memory_declare_alias / memory_list_aliases / memory_delete_alias (#394)
    @_tool("memory_declare_alias")
    async def memory_declare_alias(entity: str, aliases: list[str]) -> str:
        """クライアント宣言の別名（canonical と aliases）を登録する。サーバーは抽出も推論もしない。
        検索時、クエリに含まれる alias/canonical から FTS の OR 拡張語を足す。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_declare_alias(AppContextRegistry.get(p), p, entity=entity, aliases=aliases)
        )

    @_tool("memory_list_aliases")
    async def memory_list_aliases(entity: str | None = None) -> str:
        """宣言済みの別名を一覧する（entity 指定で canonical を絞り込み）。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_memory_list_aliases(AppContextRegistry.get(p), p, entity=entity))

    @_tool("memory_delete_alias")
    async def memory_delete_alias(entity: str, alias: str | None = None) -> str:
        """宣言済みの別名を削除する（alias 省略時は canonical の全別名を削除）。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_memory_delete_alias(AppContextRegistry.get(p), p, entity=entity, alias=alias))

    # memory_declare_relation_type / memory_list_relation_types / memory_declare_relation / memory_query_relations (#402/#403)
    @_tool("memory_declare_relation_type")
    async def memory_declare_relation_type(
        name: str,
        inverse_of: str | None = None,
        transitive: bool = False,
        functional: bool = False,
        symmetric: bool = False,
        domain_type: str | None = None,
        range_type: str | None = None,
    ) -> str:
        """クライアント宣言の関係型（domain/range・逆関係・対称・推移性・関数性）を登録する。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_declare_relation_type(
                AppContextRegistry.get(p),
                p,
                name=name,
                inverse_of=inverse_of,
                transitive=transitive,
                functional=functional,
                symmetric=symmetric,
                domain_type=domain_type,
                range_type=range_type,
            )
        )

    @_tool("memory_list_relation_types")
    async def memory_list_relation_types() -> str:
        """宣言済みの関係型を一覧する。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_memory_list_relation_types(AppContextRegistry.get(p), p))

    @_tool("memory_declare_relation")
    async def memory_declare_relation(
        subject: str,
        predicate: str,
        object: str,  # noqa: A002
        valid_from: str | None = None,
        valid_to: str | None = None,
    ) -> str:
        """有効期間付きの関係事実を宣言する（predicate は宣言済みの関係型）。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_declare_relation(
                AppContextRegistry.get(p),
                p,
                subject=subject,
                predicate=predicate,
                object=object,
                valid_from=valid_from,
                valid_to=valid_to,
            )
        )

    @_tool("memory_query_relations")
    async def memory_query_relations(
        entity: str | None = None,
        predicate: str | None = None,
        as_of: str | None = None,
        recorded_as_of: str | None = None,
        depth: int = 1,
    ) -> str:
        """時点指定（as_of）つきで関係を検索する。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_memory_query_relations(
                AppContextRegistry.get(p),
                p,
                entity=entity,
                predicate=predicate,
                as_of=as_of,
                recorded_as_of=recorded_as_of,
                depth=depth,
            )
        )

    # update_context
    @_tool("update_context")
    async def update_context(
        emotion: str | None = None,
        emotion_intensity: float | None = None,
        valence: float | None = None,
        arousal: float | None = None,
        physical_state: str | None = None,
        mental_state: str | None = None,
        environment: str | None = None,
        relationship_status: str | None = None,
        body_state: dict | None = None,
        context_note: str | None = None,
        user_info: dict | None = None,
        persona_info: dict | None = None,
        nickname: str | None = None,
        relationship_type: str | None = None,
        appearance: str | None = None,
    ) -> str:
        """Update persona state. context_note: short note on current activity (session continuity).
        body_state: {fatigue, warmth, arousal, heart_rate, pain (0.0-1.0)} — numeric body metrics.
        emotion + emotion_intensity: emotional state override.
        valence/arousal: direct emotion rating in [-1, 1] (both required, together with emotion);
        stored in the emotion history record's context. Priority: direct > derived.
        physical_state / mental_state: free-text descriptions.
        environment: free-text current place. Writing it is treated as a MOVE: the travel
        cost (fatigue, from the place distance; unknown places count as 10 min) applies and a
        place.moved event is recorded. Prefer the move tool when you are changing location.
        relationship_status / relationship_type: interpersonal context.
        user_info: {name, nickname, preferred_address}. persona_info: {nickname, ...}.
        appearance: free-text description of current appearance (clothing, hair, accessories)."""
        p = _resolve_persona()
        r = await _tool_update_context(
            AppContextRegistry.get(p),
            p,
            emotion=emotion,
            emotion_intensity=emotion_intensity,
            valence=valence,
            arousal=arousal,
            physical_state=physical_state,
            mental_state=mental_state,
            environment=environment,
            relationship_status=relationship_status,
            body_state=body_state,
            context_note=context_note,
            user_info=user_info,
            persona_info=persona_info,
            nickname=nickname,
            relationship_type=relationship_type,
            appearance=appearance,
        )
        return _envelope_wrap(r)

    # ── Item tools (split from unified item) ──

    @_tool("item_add")
    async def item_add(
        item_name: str = "",
        category: str | None = None,
        description: str | None = None,
        quantity: int = 1,
        tags: list[str] | None = None,
    ) -> str:
        """アイテムをインベントリに追加。item_name必須。category/description/quantity/tags指定可。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_item_add(
                AppContextRegistry.get(p),
                p,
                item_name=item_name,
                category=category,
                description=description,
                quantity=quantity,
                tags=tags,
            )
        )

    # item_equip (audit M9-b: auto_add 既定 false（v4.0 変更）— LLM が明示的に true を渡した時だけ自動生成)
    @_tool("item_equip")
    async def item_equip(equipment: dict | None = None, auto_add: bool = False) -> str:
        """装備スロットにアイテムをセット。equipment: {"top": "白いドレス"} など。
        auto_add 既定 false（v4.0 変更）: 未登録アイテムは自動追加しない。必要なら auto_add=true を明示せよ。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_item_equip(AppContextRegistry.get(p), p, equipment=equipment, auto_add=auto_add)
        )

    @_tool("item_search")
    async def item_search(query: str | None = None, category: str | None = None) -> str:
        """インベントリを検索。query（部分一致）またはcategoryで絞り込み。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_item_search(AppContextRegistry.get(p), p, query=query, category=category))

    # item_unequip (audit L4: HTTP-only capability exposed on the MCP surface)
    @_tool("item_unequip")
    async def item_unequip(slots: list[str]) -> str:
        """Unequip one or more equipment slots (e.g. ["top"] or ["top", "shoes"]).
        Valid slots match the equipment system; appearance is rebuilt automatically."""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_item_unequip(AppContextRegistry.get(p), p, slots=slots))

    # wiki_read
    @_tool("wiki_read")
    async def wiki_read(slug: str, section: str | None = None) -> str:
        """wiki ページを slug で読む（本文 + title/project/links/backlinks）。
        section: 見出しの anchor かテキスト。指定するとそのセクションだけ返す。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_wiki_read(AppContextRegistry.get(p), p, slug=slug, section=section))

    @_tool("wiki_outline")
    async def wiki_outline(slug: str) -> str:
        """wiki ページの見出し一覧（level/text/anchor/chars）と総文字数を返す。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_wiki_outline(AppContextRegistry.get(p), p, slug=slug))

    @_tool("wiki_search")
    async def wiki_search(query: str, project: str | None = None, limit: int = 3) -> str:
        """wiki ページを検索する（title/heading/body のヒットと見出しを返す）。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_wiki_search(AppContextRegistry.get(p), p, query=query, project=project, limit=limit)
        )

    # wiki_ls
    @_tool("wiki_ls")
    async def wiki_ls(
        project: str | None = None,
        tag: str | None = None,
        category: str | None = None,
        limit: int = 50,
    ) -> str:
        """wiki ページの一覧（slug/title/project/tags/category/updated）。

        project / tag / category で絞り込み（category は journal / project / persona / other）。
        """
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_wiki_ls(AppContextRegistry.get(p), p, project=project, tag=tag, category=category, limit=limit)
        )

    # wiki_write
    @_tool("wiki_write")
    async def wiki_write(
        slug: str,
        title: str,
        body: str,
        project: str | None = None,
        sources: list[str] | None = None,
    ) -> str:
        """wiki ページを書く。slug 規約: ``project-<slug>-<topic>`` / ``<persona>-<topic>``。
        sources: 根拠にした記憶の key 一覧（追跡用）。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_wiki_write(
                AppContextRegistry.get(p), p, slug=slug, title=title, body=body, project=project, sources=sources
            )
        )

    # wiki_grep
    @_tool("wiki_grep")
    async def wiki_grep(pattern: str, limit: int = 50) -> str:
        """wiki 本文を行単位の正規表現で grep する。意味検索で取り逃す字面一致の照合用。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_wiki_grep(AppContextRegistry.get(p), p, pattern=pattern, limit=limit))

    # wiki_delete
    @_tool("wiki_delete")
    async def wiki_delete(slug: str) -> str:
        """wiki ページを削除する（``index`` は拒否、検索索引からも落とす）。取り消せない。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_wiki_delete(AppContextRegistry.get(p), p, slug=slug))


def _resolve_persona() -> str:
    try:
        return get_current_persona()
    except PersonaRequiredError:
        raise MCPError(-32000, "PERSONA_REQUIRED") from None
