"""ツール契約レジストリ — MCP / 組込(chat) / HTTP の 3 面契約の単一情報源.

背景（監査 C1）: MCP 面（``nous/api/mcp/tools.py``）・組込面
（``nous/application/chat/tools/definitions.py``）・HTTP 面
（``nous/api/http/routers/chat/chat_management.py``）は同じツール群を
それぞれ手書きで宣言しており、片方だけ変更すると契約が静かに乖離する。

本モジュールは **宣言であって実行ディスパッチャではない**
（実行は ``nous/application/chat/tools/registry.py`` の ``ToolRegistry`` が担う）。
面の宣言と実スキーマの突合は ``tests/parity/test_tool_contract_registry.py`` が
常設で強制する（生成コードは使わない — #003 の設計判定 (b)）。

``surfaces`` が 2 面以上で、かつ面ごとにパラメータ契約が異なる場合は
``divergence`` に理由を必ず書く（テストが空文字を許さない）。
これは「意図的な非対称」と「事故によるドリフト」を区別するための装置である。

domain 層の規約に従い stdlib 以外に依存しない。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

# 面の識別子
MCP: Final[str] = "mcp"
BUILTIN: Final[str] = "builtin"
HTTP: Final[str] = "http"

VALID_SURFACES: Final[frozenset[str]] = frozenset({MCP, BUILTIN, HTTP})


@dataclass(frozen=True, slots=True)
class ToolParam:
    """1 つのツール引数の契約（面ごとに宣言する）。"""

    name: str
    type: str
    required: bool
    description: str = ""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """1 ツールの契約。``params`` は面 -> 引数タプル。"""

    name: str
    summary: str
    surfaces: frozenset[str]
    params: dict[str, tuple[ToolParam, ...]]
    divergence: str = ""

    def params_for(self, surface: str) -> tuple[ToolParam, ...]:
        """``surface`` の引数契約を返す（未宣言なら KeyError）。"""
        return self.params[surface]

    def param_names(self, surface: str) -> frozenset[str]:
        return frozenset(p.name for p in self.params_for(surface))

    def required_names(self, surface: str) -> frozenset[str]:
        return frozenset(p.name for p in self.params_for(surface) if p.required)


TOOL_SPECS: Final[dict[str, ToolSpec]] = {
    "invoke_skill": ToolSpec(
        name="invoke_skill",
        summary="スキルを発動し、本文をセッションに常駐させる",
        surfaces=frozenset({BUILTIN, HTTP}),
        params={
            BUILTIN: (
                ToolParam("name", "string", required=True),
                ToolParam("task", "string", required=False),
                ToolParam("action", "string", required=False),
            ),
            HTTP: (
                ToolParam("name", "string", required=True),
                ToolParam("task", "string", required=False),
                ToolParam("action", "string", required=False),
            ),
        },
    ),
    "item_add": ToolSpec(
        name="item_add",
        summary="所持アイテムを追加する",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("item_name", "string", required=False),
                ToolParam("category", "string|null", required=False),
                ToolParam("description", "string|null", required=False),
                ToolParam("quantity", "integer", required=False),
                ToolParam("tags", "array<string>|null", required=False),
            ),
            BUILTIN: (
                ToolParam("item_name", "string", required=True),
                ToolParam("category", "string", required=False),
                ToolParam("description", "string", required=False),
                ToolParam("quantity", "integer", required=False),
                ToolParam("tags", "array", required=False),
            ),
            HTTP: (
                ToolParam("item_name", "string", required=True),
                ToolParam("category", "string", required=False),
                ToolParam("description", "string", required=False),
                ToolParam("quantity", "integer", required=False),
                ToolParam("tags", "array", required=False),
            ),
        },
        divergence="builtin 面は item_name を必須にして LLM に明示させる。MCP 面は既定 '' で、ツール内部のバリデーションに委ねる。",
    ),
    "item_equip": ToolSpec(
        name="item_equip",
        summary="アイテムを装備する（外見を再計算する）",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("equipment", "object|null", required=False),
                ToolParam("auto_add", "boolean", required=False),
            ),
            BUILTIN: (
                ToolParam("equipment", "object", required=True),
                ToolParam("auto_add", "boolean", required=False),
            ),
            HTTP: (
                ToolParam("equipment", "object", required=True),
                ToolParam("auto_add", "boolean", required=False),
            ),
        },
        divergence="builtin 面は equipment を必須にして LLM に明示させる。MCP 面は既定 None。",
    ),
    "item_search": ToolSpec(
        name="item_search",
        summary="所持アイテムを検索する",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("query", "string|null", required=False),
                ToolParam("category", "string|null", required=False),
            ),
            BUILTIN: (
                ToolParam("query", "string", required=False),
                ToolParam("category", "string", required=False),
            ),
            HTTP: (
                ToolParam("query", "string", required=False),
                ToolParam("category", "string", required=False),
            ),
        },
        divergence="",
    ),
    "item_unequip": ToolSpec(
        name="item_unequip",
        summary="指定スロットの装備を外す",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("slots", "array<string>", required=True),),
        },
    ),
    "list_skills": ToolSpec(
        name="list_skills",
        summary="利用可能なスキルの一覧を返す",
        surfaces=frozenset({BUILTIN, HTTP}),
        params={
            BUILTIN: (),
            HTTP: (),
        },
    ),
    "memory_create": ToolSpec(
        name="memory_create",
        summary="永続記憶を作成する",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("content", "string", required=False),
                ToolParam("importance", "number|null", required=False),
                ToolParam("tags", "array<string>|null", required=False),
                ToolParam("privacy_level", "string", required=False),
                ToolParam("source_context", "string|null", required=False),
                ToolParam("kind", "string", required=False),
                ToolParam("defer_vector", "boolean", required=False),
                ToolParam("skip_duplicate_check", "boolean", required=False),
                ToolParam("project", "string|null", required=False),
            ),
            BUILTIN: (
                ToolParam("content", "string", required=True),
                ToolParam("importance", "number", required=False),
                ToolParam("tags", "array", required=False),
                ToolParam("skip_duplicate_check", "boolean", required=False),
            ),
            HTTP: (
                ToolParam("content", "string", required=True),
                ToolParam("importance", "number", required=False),
                ToolParam("tags", "array", required=False),
                ToolParam("skip_duplicate_check", "boolean", required=False),
            ),
        },
        divergence="builtin 面は content 必須の LLM 向け DSL。MCP 面は v3.x 互換のため content 既定 '' で、defer_vector / kind / privacy_level / source_context / project を追加で持つ。",
    ),
    "memory_delete": ToolSpec(
        name="memory_delete",
        summary="記憶を key またはクエリで削除する",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("memory_key", "string|null", required=False),
                ToolParam("query", "string|null", required=False),
                ToolParam("key", "string|null", required=False),
            ),
        },
    ),
    "memory_read_many": ToolSpec(
        name="memory_read_many",
        summary="複数の記憶を key 指定でまとめて読む（最大50件、入力順、missing も返す）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("keys", "array<string>", required=True),),
        },
    ),
    "memory_changes": ToolSpec(
        name="memory_changes",
        summary="since（ISO-8601）以降に更新/作成された記憶・wiki・未解決問いの差分フィード（tombstone 含む）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("since", "string", required=True),
                ToolParam("project", "string|null", required=False),
                ToolParam("kinds", "array<string>|null", required=False),
                ToolParam("limit", "integer", required=False),
                ToolParam("cursor", "string|null", required=False),
            ),
        },
    ),
    "memory_feedback": ToolSpec(
        name="memory_feedback",
        summary="検索フィードバックを記録する（useful/stale/duplicate/missing/zero_hit）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("query", "string|null", required=False),
                ToolParam("key", "string|null", required=False),
                ToolParam("kind", "string", required=False),
                ToolParam("note", "string|null", required=False),
            ),
        },
    ),
    "recall": ToolSpec(
        name="recall",
        summary="記憶・wiki・関係・未解決問いを横断検索する（budget_chars 予算でページング）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("query", "string", required=True),
                ToolParam("project", "string|null", required=False),
                ToolParam("budget_chars", "integer", required=False),
                ToolParam("sources", "array<string>|null", required=False),
                ToolParam("top_k", "integer", required=False),
                ToolParam("offset", "integer", required=False),
            ),
        },
    ),
    "memory_read": ToolSpec(
        name="memory_read",
        summary="記憶を key 指定または一覧で読む",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("memory_key", "string|null", required=False),
                ToolParam("limit", "integer", required=False),
                ToolParam("offset", "integer", required=False),
                ToolParam("key", "string|null", required=False),
            ),
        },
    ),
    "memory_search": ToolSpec(
        name="memory_search",
        summary="記憶（事実・発話単位）をハイブリッド検索する（意味検索 + キーワード検索）。編集済みトピックは wiki_ls/wiki_read/wiki_grep 側の責務。",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("query", "string", required=True),
                ToolParam("top_k", "integer", required=False),
                ToolParam("tags", "array<string>|null", required=False),
                ToolParam("date_range", "string|null", required=False),
                ToolParam("min_importance", "number|null", required=False),
                ToolParam("emotion", "string|null", required=False),
                ToolParam("profile", "string|null", required=False),
                ToolParam("importance_weight", "number", required=False),
                ToolParam("recency_weight", "number", required=False),
                ToolParam("vector_weight", "number", required=False),
                ToolParam("keyword_weight", "number", required=False),
                ToolParam("kind", "string|null", required=False),
                ToolParam("sort", "string|null", required=False),
                ToolParam("decision", "boolean|null", required=False),
                ToolParam("hops", "integer|null", required=False),
                ToolParam("request_id", "string|null", required=False),
                ToolParam("trace", "boolean", required=False),
                ToolParam("snippet_chars", "integer|null", required=False),
                ToolParam("related_to_key", "string|null", required=False),
                ToolParam("entity", "string|null", required=False),
                ToolParam("why", "boolean", required=False),
            ),
            BUILTIN: (
                ToolParam("query", "string", required=True),
                ToolParam("top_k", "integer", required=False),
                ToolParam("tags", "array", required=False),
                ToolParam("date_range", "string", required=False),
                ToolParam("min_importance", "number", required=False),
                ToolParam("emotion", "string", required=False),
                ToolParam("vector_weight", "number", required=False),
                ToolParam("keyword_weight", "number", required=False),
                ToolParam("sort", "string", required=False),
            ),
            HTTP: (
                ToolParam("query", "string", required=True),
                ToolParam("top_k", "integer", required=False),
                ToolParam("tags", "array", required=False),
                ToolParam("date_range", "string", required=False),
                ToolParam("min_importance", "number", required=False),
                ToolParam("emotion", "string", required=False),
                ToolParam("vector_weight", "number", required=False),
                ToolParam("keyword_weight", "number", required=False),
                ToolParam("sort", "string", required=False),
            ),
        },
        divergence="MCP 面のみ importance_weight / recency_weight / profile / kind / decision / hops / request_id を持つ（検索スコア調整と Jev 判定ゲートの制御は API 利用者向けで、組込 LLM には露出させない）。",
    ),
    "memory_declare_alias": ToolSpec(
        name="memory_declare_alias",
        summary="クライアント宣言の別名を登録する（サーバーは抽出も推論もしない）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("entity", "string", required=True),
                ToolParam("aliases", "array<string>", required=True),
            ),
        },
    ),
    "memory_list_aliases": ToolSpec(
        name="memory_list_aliases",
        summary="宣言済みの別名を一覧する",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("entity", "string|null", required=False),),
        },
    ),
    "memory_delete_alias": ToolSpec(
        name="memory_delete_alias",
        summary="宣言済みの別名を削除する",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("entity", "string", required=True),
                ToolParam("alias", "string|null", required=False),
            ),
        },
    ),
    "memory_declare_relation_type": ToolSpec(
        name="memory_declare_relation_type",
        summary="クライアント宣言の関係型を登録する",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("name", "string", required=True),
                ToolParam("inverse_of", "string|null", required=False),
                ToolParam("transitive", "boolean", required=False),
                ToolParam("functional", "boolean", required=False),
                ToolParam("symmetric", "boolean", required=False),
                ToolParam("domain_type", "string|null", required=False),
                ToolParam("range_type", "string|null", required=False),
            ),
        },
    ),
    "memory_list_relation_types": ToolSpec(
        name="memory_list_relation_types",
        summary="宣言済みの関係型を一覧する",
        surfaces=frozenset({MCP}),
        params={MCP: ()},
    ),
    "memory_declare_relation": ToolSpec(
        name="memory_declare_relation",
        summary="有効期間付きの関係事実を宣言する",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("subject", "string", required=True),
                ToolParam("predicate", "string", required=True),
                ToolParam("object", "string", required=True),
                ToolParam("valid_from", "string|null", required=False),
                ToolParam("valid_to", "string|null", required=False),
            ),
        },
    ),
    "memory_query_relations": ToolSpec(
        name="memory_query_relations",
        summary="時点指定つきで関係を検索する",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("entity", "string|null", required=False),
                ToolParam("predicate", "string|null", required=False),
                ToolParam("as_of", "string|null", required=False),
                ToolParam("recorded_as_of", "string|null", required=False),
                ToolParam("depth", "integer", required=False),
            ),
        },
    ),
    "memory_stats": ToolSpec(
        name="memory_stats",
        summary="記憶ストアの統計を返す",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("top_n", "integer", required=False),),
        },
    ),
    "memory_update": ToolSpec(
        name="memory_update",
        summary="既存の記憶を更新する",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("memory_key", "string", required=False),
                ToolParam("content", "string|null", required=False),
                ToolParam("importance", "number|null", required=False),
                ToolParam("emotion", "string|null", required=False),
                ToolParam("emotion_intensity", "number|null", required=False),
                ToolParam("tags", "array<string>|null", required=False),
                ToolParam("privacy_level", "string|null", required=False),
                ToolParam("key", "string", required=False),
                ToolParam("resolved", "boolean", required=False),
            ),
            BUILTIN: (
                ToolParam("query", "string", required=True),
                ToolParam("new_content", "string", required=True),
                ToolParam("importance", "number", required=False),
            ),
            HTTP: (
                ToolParam("query", "string", required=True),
                ToolParam("new_content", "string", required=True),
                ToolParam("importance", "number", required=False),
            ),
        },
        divergence="builtin 面は query + new_content の LLM 向け DSL。MCP 面は memory_key / key / content と感情・プライバシー項目を持つ API 形状。",
    ),
    "move": ToolSpec(
        name="move",
        summary="現在地を移動し、移動の生理コストを身体状態に反映する",
        surfaces=frozenset({BUILTIN, HTTP}),
        params={
            BUILTIN: (
                ToolParam("place", "string", required=True),
                ToolParam("reason", "string", required=False),
            ),
            HTTP: (
                ToolParam("place", "string", required=True),
                ToolParam("reason", "string", required=False),
            ),
        },
    ),
    "search_tools": ToolSpec(
        name="search_tools",
        summary="遅延ロードされたツールを検索して発見する",
        surfaces=frozenset({BUILTIN}),
        params={
            BUILTIN: (
                ToolParam("query", "string", required=True),
                ToolParam("top_k", "integer", required=False),
            ),
        },
    ),
    "fetch_content": ToolSpec(
        name="fetch_content",
        summary="URL を 1 本取得し、本文テキストに落として返す（#48）",
        surfaces=frozenset({BUILTIN, HTTP}),
        params={
            BUILTIN: (
                ToolParam("url", "string", required=True),
                ToolParam("max_chars", "integer", required=False),
            ),
            HTTP: (
                ToolParam("url", "string", required=True),
                ToolParam("max_chars", "integer", required=False),
            ),
        },
    ),
    "session_begin": ToolSpec(
        name="session_begin",
        summary="セッション開始時にペルソナ状態・記憶の概観を返す",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("project", "string|null", required=False),),
        },
    ),
    "web_search": ToolSpec(
        name="web_search",
        summary="Wikipedia（ja/en）の全文検索で候補を返す（#48）",
        surfaces=frozenset({BUILTIN, HTTP}),
        params={
            BUILTIN: (
                ToolParam("query", "string", required=True),
                ToolParam("limit", "integer", required=False),
            ),
            HTTP: (
                ToolParam("query", "string", required=True),
                ToolParam("limit", "integer", required=False),
            ),
        },
    ),
    "update_context": ToolSpec(
        name="update_context",
        summary="ペルソナの感情・体調・関係性などのコンテキストを更新する",
        surfaces=frozenset({MCP, BUILTIN, HTTP}),
        params={
            MCP: (
                ToolParam("emotion", "string|null", required=False),
                ToolParam("emotion_intensity", "number|null", required=False),
                ToolParam("valence", "number|null", required=False),
                ToolParam("arousal", "number|null", required=False),
                ToolParam("physical_state", "string|null", required=False),
                ToolParam("mental_state", "string|null", required=False),
                ToolParam("environment", "string|null", required=False),
                ToolParam("relationship_status", "string|null", required=False),
                ToolParam("body_state", "object|null", required=False),
                ToolParam("context_note", "string|null", required=False),
                ToolParam("user_info", "object|null", required=False),
                ToolParam("persona_info", "object|null", required=False),
                ToolParam("nickname", "string|null", required=False),
                ToolParam("relationship_type", "string|null", required=False),
                ToolParam("appearance", "string|null", required=False),
            ),
            BUILTIN: (
                ToolParam("emotion", "string", required=False),
                ToolParam("emotion_intensity", "number", required=False),
                ToolParam("physical_state", "string", required=False),
                ToolParam("mental_state", "string", required=False),
                ToolParam("environment", "string", required=False),
                ToolParam("body_state", "object", required=False),
                ToolParam("relationship_status", "string", required=False),
                ToolParam("relationship_type", "string", required=False),
                ToolParam("context_note", "string", required=False),
                ToolParam("user_info", "object", required=False),
                ToolParam("persona_info", "object", required=False),
                ToolParam("nickname", "string", required=False),
            ),
            HTTP: (
                ToolParam("emotion", "string", required=False),
                ToolParam("emotion_intensity", "number", required=False),
                ToolParam("physical_state", "string", required=False),
                ToolParam("mental_state", "string", required=False),
                ToolParam("environment", "string", required=False),
                ToolParam("body_state", "object", required=False),
                ToolParam("relationship_status", "string", required=False),
                ToolParam("relationship_type", "string", required=False),
                ToolParam("context_note", "string", required=False),
                ToolParam("user_info", "object", required=False),
                ToolParam("persona_info", "object", required=False),
                ToolParam("nickname", "string", required=False),
            ),
        },
        divergence="MCP 面のみ valence / arousal / appearance を持つ（v3.x 互換フィールド）。",
    ),
    "wiki_ls": ToolSpec(
        name="wiki_ls",
        summary="まとめ wiki のページ一覧（slug/title/project/tags/category/更新日時）を返す。tag=journal または category=journal で日記一覧。記憶単位の検索は memory_search。",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("project", "string|null", required=False),
                ToolParam("tag", "string|null", required=False),
                ToolParam("category", "string|null", required=False),
                ToolParam("limit", "integer", required=False),
            ),
        },
    ),
    "wiki_read": ToolSpec(
        name="wiki_read",
        summary="まとめ wiki のページを slug で読む（本文 + title/project/links/backlinks。section 指定で見出しセクションだけ）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("slug", "string", required=True),
                ToolParam("section", "string|null", required=False),
            ),
        },
    ),
    "wiki_outline": ToolSpec(
        name="wiki_outline",
        summary="まとめ wiki のページの見出し一覧（level/text/anchor/chars）と総文字数を返す",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("slug", "string", required=True),),
        },
    ),
    "wiki_search": ToolSpec(
        name="wiki_search",
        summary="まとめ wiki のページを検索する（title/heading/body ヒットと一致見出しを返す）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("query", "string", required=True),
                ToolParam("project", "string|null", required=False),
                ToolParam("limit", "integer", required=False),
            ),
        },
    ),
    "wiki_write": ToolSpec(
        name="wiki_write",
        summary="まとめ wiki のページを書く（slug 規約: project-<slug>-<topic> / <persona>-<topic>）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("slug", "string", required=True),
                ToolParam("title", "string", required=True),
                ToolParam("body", "string", required=True),
                ToolParam("project", "string|null", required=False),
                ToolParam("sources", "array<string>|null", required=False),
            ),
        },
    ),
    "wiki_grep": ToolSpec(
        name="wiki_grep",
        summary="まとめ wiki の本文を行単位の正規表現で grep する（意味検索で取り逃す字面一致の照合用。意味検索は memory_search）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (
                ToolParam("pattern", "string", required=True),
                ToolParam("limit", "integer", required=False),
            ),
        },
    ),
    "wiki_delete": ToolSpec(
        name="wiki_delete",
        summary="まとめ wiki のページを削除する（取り消せない。index と検索索引も落とす。削除より更新で済むなら wiki_write を使う）",
        surfaces=frozenset({MCP}),
        params={
            MCP: (ToolParam("slug", "string", required=True),),
        },
    ),
}


@dataclass(frozen=True, slots=True)
class InternalOnly:
    # 外部 MCP 面に出さないツールの宣言。reason は必須（テストが空文字を許さない）。
    # dispatch は TOOL_DISPATCH（内部経路の実装表）に実体を残すか。
    # False は「実装は別名（session_begin 等）から呼ばれるだけ」を意味する。

    reason: str
    dispatch: bool = True


# 外部 MCP クライアントに見せない道具（#307）。宣言外の dispatch-only は drift として落ちる。
INTERNAL_ONLY: Final[dict[str, InternalOnly]] = {
    "get_context": InternalOnly(
        reason="session_begin が内包する旧互換 API。外部公開も dispatch もやめた（#307）",
        dispatch=False,
    ),
}


def specs_for_surface(surface: str) -> tuple[ToolSpec, ...]:
    """``surface`` に現れるツールスペック（名前順）。"""
    if surface not in VALID_SURFACES:
        raise ValueError(f"unknown surface: {surface!r}")
    return tuple(TOOL_SPECS[k] for k in sorted(TOOL_SPECS) if surface in TOOL_SPECS[k].surfaces)


def tool_names(surface: str) -> frozenset[str]:
    """``surface`` のツール名集合。"""
    return frozenset(spec.name for spec in specs_for_surface(surface))
