"""オントロジー関係抽出のプロンプトと応答パース（純関数中心）.

wiki ページ（見出し＋本文）から LLM に (subject, predicate, object) を抽出させ、
シードの関係型へ正規化する。``WikiWorker`` の relation 抽出ミックスイン
(:mod:`nous.application.workers.wiki_relations`) から使う。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.application.wiki.journal_helpers import _parse_json_object

if TYPE_CHECKING:
    from nous.infrastructure.wiki.store import WikiPage

#: 正規方向の許可述語（抽出に使う 6 種）。説明はプロンプトに載せる。
ALLOWED_PREDICATES: dict[str, str] = {
    "related_to": "関連する",
    "part_of": "〜の一部",
    "uses": "使う/利用する",
    "depends_on": "依存する",
    "member_of": "所属する",
    "located_in": "所在する",
}

#: 既定で宣言する関係型。逆方向の plain 型を先に並べる（inverse_of 先が未宣言だと失敗するため）。
SEED_RELATION_TYPES: tuple[dict[str, object], ...] = (
    {"name": "has_part"},
    {"name": "used_by"},
    {"name": "depended_on_by"},
    {"name": "has_member"},
    {"name": "contains"},
    {"name": "related_to", "symmetric": True},
    {"name": "part_of", "transitive": True, "inverse_of": "has_part"},
    {"name": "uses", "inverse_of": "used_by"},
    {"name": "depends_on", "inverse_of": "depended_on_by"},
    {"name": "member_of", "inverse_of": "has_member"},
    {"name": "located_in", "transitive": True, "inverse_of": "contains"},
)

_PAGE_BODY_CHARS = 6000
_ENTITY_CHARS = 80
_MAX_FACTS = 12

_RULES = """あなたは wiki ページからオントロジー関係を抽出する係です。
以下のルールを厳守し、JSON だけを返してください。

【関係の向き】
subject（主語） → predicate（述語） → object（目的語）の順に書く。

【許可述語（この 6 種のみ）】
- related_to: 関連する
- part_of: 〜の一部
- uses: 使う/利用する
- depends_on: 依存する
- member_of: 所属する
- located_in: 所在する

【subject / object の規則】
- ページに明示された名詞句のみ使う。
- 代名詞（「私」「彼」「彼女」「これ」「それ」「あれ」など）は禁止。
- 各 1〜60 文字。文や説明文にしない（短い名詞句にする）。
- subject と object は同じにしない。

【事実の選び方】
- ページに根拠がある確実な事実のみ。推測しない。
- 最大 12 件。重複なし。無ければ空配列。

【出力形式】
```json
{"facts":[{"subject":"...","predicate":"...","object":"..."}]}
```
コードフェンスなしの JSON 1 個でもよい。余計な文章を書かない。
"""


def build_relation_prompt(page: WikiPage) -> str:
    """ページ内容を末尾に置いた抽出プロンプト（共有前置きでプレフィックスキャッシュを効かせる）。"""
    body = page.body[:_PAGE_BODY_CHARS]
    return f"{_RULES}\n# 抽出対象ページ\n見出し: {page.title}\n本文:\n{body}\n"


def _normalize_entity(value: str) -> str:
    return " ".join(value.split()).strip()[:_ENTITY_CHARS]


def parse_relation_response(text: str, max_facts: int = _MAX_FACTS) -> list[tuple[str, str, str]]:
    """LLM 応答から (subject, predicate, object) のリストを取り出す。

    ``{"facts": [...]}`` が読めない・facts が list でない場合は ValueError。
    個別の不正要素（非 dict・空文字・未知述語・subject==object・重複）はスキップする。
    """
    data = _parse_json_object(text)
    raw_facts = data.get("facts")
    if not isinstance(raw_facts, list):
        raise ValueError("missing 'facts' array")
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in raw_facts:
        if len(out) >= max_facts:
            break
        if not isinstance(item, dict):
            continue
        subject = item.get("subject")
        predicate = item.get("predicate")
        object_ = item.get("object")
        if not isinstance(subject, str) or not isinstance(object_, str) or not isinstance(predicate, str):
            continue
        subj = _normalize_entity(subject)
        obj = _normalize_entity(object_)
        pred = predicate.strip().lower()
        if not subj or not obj or subj == obj:
            continue
        if pred not in ALLOWED_PREDICATES:
            continue
        key = (subj, pred, obj)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out
