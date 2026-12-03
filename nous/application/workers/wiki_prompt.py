"""編纂プロンプト（テンプレートと組み立て）。

``wiki_worker`` から切り出した。テンプレート本文はテストからも参照される
（test_wiki_conflicts）ので wiki_worker が再輸出している。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from nous.application.wiki.journal import _CONTENT_PREVIEW_CHARS, _JOURNAL_SLUG_PREFIX
from nous.application.workers.wiki_helpers import _day_of, _days_since, _topic_of_page

if TYPE_CHECKING:
    from datetime import datetime

    from nous.config.settings import WikiConfig
    from nous.domain.memory.entities import Memory
    from nous.infrastructure.wiki.store import WikiPage

#: 既存ページ目次で LLM に渡す本文プレビュー長（編纂対象外のページ）。
_PAGE_PREVIEW_CHARS = 400

_WIKI_PROMPT = """あなたは長期記憶を編纂する司書です。以下の記憶クラスタと既存 wiki ページを読み、
wiki ページ（Markdown 本文）を作成または改訂してください。

現在時刻: {now}
クラスタ: {topic}

編纂ルール:
- 記憶の**列挙ではなく統合**。同じ事柄の記憶は 1 段落にまとめ、矛盾する記憶は
  「以前は X、現在は Y」と経緯で書く（矛盾を消さない）。
- 見出し・箇条書きを使い、抽象度の高い要約にする（本文は {max_bytes} バイト以内）。
- 関連ページへは本文中で [[slug]] 形式の wikilink を張る（存在しない slug でもよい。
  参照先は作成され次第リンクになる）。
- slug は `{slug_prefix}` で始まる小文字英数とハイフンのみ。既存ページを改訂する場合は
  既存 slug をそのまま使う。新規トピックを分けたい場合のみ新しい slug を提案する。
- `days_since_update` が {stale_days} 以上のページは**今回必ず改訂する**（古いまま残さない）。
- 既存ページを改訂する場合は**``body`` の全文が渡されている**。古い記述を残したまま
  追記しない。記憶のほうが新しいのに現在形で残っている記述は書き直す。
- 「訂正の節を足す」だけの改訂はしない。食い違っている**その文自体**を書き換える
  （例: 手順の列挙に廃止済みの要素が混じっていたら、列挙から外す）。節を足すと
  同じページの中で現在形が 2 通りになり、どちらが今なのか読めなくなる。
- 記憶には ``when``（その記憶が書かれた日）が付いている。同じ事柄の記憶が複数あるときは
  ``when`` の新しいほうが現在の状態。
- **sources には必ず上記記憶リストの key だけを入れる**（存在しない key は捨てられる）。
- 旧ページを統合して不要になった場合のみ delete にその slug を入れる。
{conflict_instructions}

既存 wiki ページ:
{pages}

記憶リスト:
{memories}

以下の JSON のみを返してください（説明文は不要）:
{{"pages": [{{"slug": "...", "title": "...", "body": "Markdown本文", "sources": ["<memory key>", ...], "delete": ["<slug>", ...]}}],
 "conflicts": [{{"a": "<slug>", "b": "<slug>", "kind": "value|fact|scope", "detail": "何がどう食い違うか", "resolved": true}}],
 "questions": [{{"query": "外部で確かめたいこと", "why": "なぜ必要か", "topic": "<slug>"}}]}}
（conflicts / questions が無い場合は空配列）
"""


_CONFLICT_ON = """- 既存ページ同士で内容が食い違っている箇所を見つけたら conflicts に書く。
  本文で「以前は X、現在は Y」と経緯を書いて解消したものは resolved=true、
  決められなかったものは resolved=false（後で外部で確かめる候補になる）。
- 外部で確かめないと決められない事項は questions に書く（推測で埋めない）。"""

#: ``conflict_check_enabled=false`` のとき。schema は残す（JSON の形を変えない）。
_CONFLICT_OFF = """- conflicts / questions は今回使わない。どちらも空配列で返す。"""


class WikiPromptMixin:
    """編纂プロンプトの組み立て（WikiWorker の mixin）。"""

    if TYPE_CHECKING:
        _cfg: WikiConfig

    def _build_prompt(self, topic: str, memories: list[Memory], pages: list[WikiPage], now: datetime) -> str:
        page_lines = [
            json.dumps(
                {
                    "slug": p.slug,
                    "title": p.title,
                    "project": p.project,
                    "updated": p.updated,
                    "days_since_update": _days_since(p.updated, now),
                    "sources": list(p.sources),
                    **({"body": p.body} if _topic_of_page(p) == topic else {"preview": p.body[:_PAGE_PREVIEW_CHARS]}),
                },
                ensure_ascii=False,
            )
            for p in pages
            if p.slug != "index" and not p.slug.startswith(_JOURNAL_SLUG_PREFIX)
        ]
        memory_lines = [
            json.dumps(
                {
                    "key": m.key,
                    "when": _day_of(m),
                    "kind": getattr(m, "kind", "semantic"),
                    "importance": round(float(m.importance), 2),
                    "content": m.content[:_CONTENT_PREVIEW_CHARS],
                },
                ensure_ascii=False,
            )
            for m in memories
        ]
        return _WIKI_PROMPT.format(
            now=now.isoformat(),
            topic=topic,
            slug_prefix=f"{topic}-",
            max_bytes=self._cfg.max_page_bytes,
            stale_days=self._cfg.stale_days,
            conflict_instructions=_CONFLICT_ON if self._cfg.conflict_check_enabled else _CONFLICT_OFF,
            pages="\n".join(page_lines) or "(なし)",
            memories="\n".join(memory_lines),
        )
