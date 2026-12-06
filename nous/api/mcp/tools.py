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
        # Legacy {"ok": bool, ...} dicts (get_context / update_context).
        extra = {k: v for k, v in result.items() if k not in ("ok", "result", "error")}
        if result.get("ok"):
            return tool_ok(result.get("result", ""), **extra)
        return tool_error(ToolErrorCode.INTERNAL, str(result.get("error", "unknown")), **extra)
    return tool_ok(str(result))


# =============================================================================
# Core tool implementations — shared between MCP and builtin
# =============================================================================


# ── Re-export core implementations from sub-modules ──
from nous.api.mcp._tools_approval import (  # noqa: E402, F401
    _tool_approval,
)
from nous.api.mcp._tools_dev import (  # noqa: E402, F401
    _tool_dev_workspace,
)
from nous.api.mcp._tools_helpers import (  # noqa: E402, F401
    _build_time_comment,
    _format_lightweight_response,
    _format_state_block,
    _format_state_diff,
    _parse_days_from_relative,
)
from nous.api.mcp._tools_inbox import (  # noqa: E402, F401
    _tool_inbox,
)
from nous.api.mcp._tools_item import (  # noqa: E402, F401
    _tool_item_add,
    _tool_item_equip,
    _tool_item_search,
    _tool_item_unequip,
)
from nous.api.mcp._tools_kanban import (  # noqa: E402, F401
    _tool_kanban_add,
    _tool_kanban_list,
    _tool_kanban_move,
    _tool_kanban_remove,
    _tool_kanban_update,
)
from nous.api.mcp._tools_media import (  # noqa: E402, F401
    _tool_image_generate,
)
from nous.api.mcp._tools_memory import (  # noqa: E402, F401
    MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT,
    _tool_memory_create,
    _tool_memory_delete,
    _tool_memory_read,
    _tool_memory_search,
    _tool_memory_stats,
    _tool_memory_update,
)
from nous.api.mcp._tools_persona import (  # noqa: E402, F401  # noqa: E402, F401
    _tool_get_context,
    _tool_schedule_task,
    _tool_session_begin,
    _tool_update_context,
)
from nous.api.mcp._tools_wiki import (  # noqa: E402, F401
    _tool_wiki_delete,
    _tool_wiki_grep,
    _tool_wiki_ls,
    _tool_wiki_read,
    _tool_wiki_write,
)

# =============================================================================
# Dispatch table — maps tool name → (core_function, docstring)
# =============================================================================

TOOL_DISPATCH: dict[str, Any] = {
    "get_context": _tool_get_context,
    "session_begin": _tool_session_begin,
    "memory_create": _tool_memory_create,
    "memory_read": _tool_memory_read,
    "memory_update": _tool_memory_update,
    "memory_delete": _tool_memory_delete,
    "memory_search": _tool_memory_search,
    "memory_stats": _tool_memory_stats,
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
    "dev_workspace": _tool_dev_workspace,
    "inbox": _tool_inbox,
    "approval": _tool_approval,
    "image_generate": _tool_image_generate,
    "schedule_task": _tool_schedule_task,
    "kanban_list": _tool_kanban_list,
    "kanban_add": _tool_kanban_add,
    "kanban_update": _tool_kanban_update,
    "kanban_move": _tool_kanban_move,
    "kanban_remove": _tool_kanban_remove,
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

    # get_context (v4.x compat — deprecated in favor of session_begin, audit M8)
    @_tool("get_context")
    async def get_context(project: str | None = None) -> str:
        """Get persona state and memory overview. Lightweight: active commitments + essential story + body/emotion state (~500-800 tokens).
        DEPRECATED: performs session side effects (conversation-time record, one-shot consumption) for v4.x compat — prefer session_begin.
        project: 任意。project:<slug> タグ付き記憶を PROJECT MEMORIES 節で表示する。"""
        p = _resolve_persona()
        r = await _tool_get_context(AppContextRegistry.get(p), p, project=project)
        return _envelope_wrap(r)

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
    ) -> str:
        """ハイブリッド検索で記憶を検索。会話が過去の出来事に言及したとき、またはあなたやユーザーについての文脈が必要なときに使用せよ。
        返るのは記憶（事実・発話単位）だけ。編集済みトピック（まとめ wiki）は wiki_ls / wiki_read / wiki_grep を使い分けよ。
        date_range: "7d","30d","昨日"。
        profile: 重みプリセット — "recent"（最新優先）/ "deep"（関連度優先）。指定時は個別重みを上書き（監査 M7）。
        importance_weight/recency_weight: RRF スコアリングのブースト値 (0.0-1.0)。通常は指定せず profile を使え。
        vector_weight/keyword_weight: セマンティック/キーワード信号の RRF ソース重み。
        kind: 記憶の種類でフィルタ — episodic（具体的な出来事）/ semantic（一般的事実）/ procedural（手順・パターン）/ prospective（将来の予定・意図）。
        sort: "updated_at" 指定で更新日時降順（最新優先）。
        decision: Jev 型判定ゲートの ON/OFF（未指定なら persona 設定）。hops: multi-hop 最大ホップ数（1-5）。request_id: 可視化イベント相関用ID。"""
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
            )
        )

    # memory_stats
    @_tool("memory_stats")
    async def memory_stats(top_n: int = 20) -> str:
        """Get memory statistics: total count, tag/emotion distributions (top_n entries each)."""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_memory_stats(AppContextRegistry.get(p), p, top_n=top_n))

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
    async def wiki_read(slug: str) -> str:
        """wiki ページを slug で読む（本文 + title/project/links）。記憶の整理先のまとめ wiki。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_wiki_read(AppContextRegistry.get(p), p, slug=slug))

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

    # dev_workspace (S6-1: actor/lease 付きの共有 sandbox)
    @_tool("dev_workspace")
    async def dev_workspace(
        op: str,
        resource_key: str = "",
        command: str = "",
        cwd: str = "",
        lease_id: str = "",
        ttl_seconds: float = 0.0,
    ) -> str:
        """共有 sandbox（他ペルソナと共有の開発領域）を lease 付きで使う。自分だけが actor になれる。
        op: lease=取得（resource_key 例 worktree:demo） / release / exec / run / status / list。
        exec/run は lease_id 必須。cwd 既定 /workspace。同じ resource_key は同時に1人だけ（409 = 誰かが使用中）。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_dev_workspace(
                AppContextRegistry.get(p), p, op, resource_key, command, cwd, lease_id, ttl_seconds
            )
        )

    # inbox (S6-3 / 第6章)
    @_tool("inbox")
    async def inbox(
        op: str,
        recipient_ids: list[str] | None = None,
        kind: str = "consult",
        body: dict[str, Any] | None = None,
        message_id: str = "",
        in_reply_to: str = "",
        correlation_id: str = "",
        peeking: bool = False,
    ) -> str:
        """他のエージェントと相互通信する（相談・雑談・返答・報告）。actor は自分固定。
        op: send / poll / ack / thread / unreplied。
        send: recipient_ids は最大3。kind は consult|chat|reply|report のみ（task は人間・親だけ）。
        分担が必要な依頼は自分で抱えず consult で配る（雑談は chat）。
        連鎖は2世代で止まり（深さ3の書込は拒否）、同じ本文の連投は畳まれる。
        返答は待たない —— 相手が寝ていれば期限切れになり、こちらは助言なしで進む。
        poll は行を握る（ack するまで再配送しない）。見るだけなら peeking=true。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_inbox(
                AppContextRegistry.get(p),
                p,
                op,
                recipient_ids=recipient_ids,
                kind=kind,
                body=body,
                message_id=message_id,
                in_reply_to=in_reply_to,
                correlation_id=correlation_id,
                peeking=peeking,
            )
        )

    # approval (S6-4 / 12.5.9: モデル面は request だけ。decide/merge は管理側)
    @_tool("approval")
    async def approval(
        op: str,
        job_id: str = "",
        project: str = "",
        base_commit: str = "",
        diff_hash: str = "",
        tree_hash: str = "",
        patch_ref: str = "",
        summary: str = "",
        approval_id: str = "",
        decision: str = "",
    ) -> str:
        """承認キューに自分の作業を出す（モデル面で使えるのは request だけ）。
        request: diff_hash（固定した unified diff の sha256）・tree_hash・patch_ref・summary を渡す。
        同一 job_id の pending があれば既存の approval_id が返る（行は増えない）。
        decide / merge は管理側（HTTP /api/dev/approvals/{id}）の口で、ここからは呼べない。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_approval(
                AppContextRegistry.get(p),
                p,
                op,
                job_id=job_id,
                project=project,
                base_commit=base_commit,
                diff_hash=diff_hash,
                tree_hash=tree_hash,
                patch_ref=patch_ref,
                summary=summary,
                approval_id=approval_id,
                decision=decision,
            )
        )

    # wiki_delete
    @_tool("wiki_delete")
    async def wiki_delete(slug: str) -> str:
        """wiki ページを削除する（``index`` は拒否、検索索引からも落とす）。取り消せない。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_wiki_delete(AppContextRegistry.get(p), p, slug=slug))

    # image_generate（#225: 旧ターン経路の削除に備えて MCP 面へ移す）
    @_tool("image_generate")
    async def image_generate(
        prompt: str,
        preset: str | None = None,
        n: int | None = None,
        self_portrait: bool = False,
        mode: str | None = None,
    ) -> str:
        """ComfyUI で画像を生成する。戻り値の images[].filename を read で開けば見られる。
        preset は config の image_gen_presets のキー。n は 1〜4。
        self_portrait=true で自分の姿を描く（mode で full_body / upper_body / face などを選ぶ）。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_image_generate(
                AppContextRegistry.get(p),
                p,
                prompt,
                preset=preset,
                n=n,
                self_portrait=self_portrait,
                mode=mode,
            )
        )

    # schedule_task（#225: 旧ターン経路の削除に備えて MCP 面へ移す）
    @_tool("schedule_task")
    async def schedule_task(when: str, prompt: str, recur: str = "") -> str:
        """自分で決めた予定を記憶に置く（``when`` は「明日の9時」「30分後」など）。
        ``recur`` を渡すと繰り返す（毎日 / 毎週 / 毎月）。期限が来ると自走ターンで話しかける。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_schedule_task(AppContextRegistry.get(p), p, when, prompt, recur or None))

    # ── kanban（#251: 開発タブのカンバンを MCP 面からも触る） ──

    @_tool("kanban_list")
    async def kanban_list(project: str) -> str:
        """カンバンのカードを列ごとに返す（todo / doing / done の3列。空の列も含む）。
        project: ボードのキー（[a-z0-9._-]+。foo_bar と foo-bar は別ボード）。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_kanban_list(AppContextRegistry.get(p), p, project))

    @_tool("kanban_add")
    async def kanban_add(project: str, body: str, col: str = "todo", priority: int = 0, labels: str = "") -> str:
        """カンバンにカードを1枚足す。body が空なら VALIDATION_ERROR。
        col は todo / doing / done の3つだけ（語彙外は VALIDATION_ERROR）。
        priority は大きいほど上に出る（既定 0）。labels はカンマ区切りの自由文字列。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_kanban_add(
                AppContextRegistry.get(p), p, project, body, col=col, priority=priority, labels=labels
            )
        )

    @_tool("kanban_update")
    async def kanban_update(
        project: str,
        card_id: int,
        body: str | None = None,
        priority: int | None = None,
        labels: str | None = None,
    ) -> str:
        """カンバンのカードを部分更新する（渡した項目だけ変わる）。列の移動は kanban_move。
        card_id が無ければ NOT_FOUND。body を空文字にすると VALIDATION_ERROR。"""
        p = _resolve_persona()
        return _envelope_wrap(
            await _tool_kanban_update(
                AppContextRegistry.get(p), p, project, card_id, body=body, priority=priority, labels=labels
            )
        )

    @_tool("kanban_move")
    async def kanban_move(project: str, card_id: int, col: str) -> str:
        """カードを別の列へ移す。col は todo / doing / done の3つだけ。
        card_id が無ければ NOT_FOUND、語彙外の col は VALIDATION_ERROR。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_kanban_move(AppContextRegistry.get(p), p, project, card_id, col))

    @_tool("kanban_remove")
    async def kanban_remove(project: str, card_id: int) -> str:
        """カードを1枚消す（取り消せない）。無い card_id は NOT_FOUND。"""
        p = _resolve_persona()
        return _envelope_wrap(await _tool_kanban_remove(AppContextRegistry.get(p), p, project, card_id))


def _resolve_persona() -> str:
    try:
        return get_current_persona()
    except PersonaRequiredError:
        raise MCPError(-32000, "PERSONA_REQUIRED") from None
