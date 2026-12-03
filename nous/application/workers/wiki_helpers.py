"""wiki 編纂で使う小さな日付・topic 変換ヘルパー。

``wiki_worker`` から切り出した純関数だけを置く（状態を持たない）。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import tzinfo

    from nous.domain.memory.entities import Memory
    from nous.infrastructure.wiki.store import WikiPage

_EVENT_KEY_SAMPLE = 50  # 監査イベントに載せるキーの見本数（全件は DB を膨らませる）


def _local_day(ts: datetime, tz: tzinfo | None) -> date:
    """datetime を ``tz`` の日付にする（naive は tz 付きとみなす）。"""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=tz)
    if tz is None:
        return ts.date()
    return ts.astimezone(tz).date()


def _by_recency(memories: list[Memory]) -> list[Memory]:
    """新しい順（``updated_at`` 優先、無ければ ``created_at``）。"""

    def _ts(m: Memory):
        return getattr(m, "updated_at", None) or m.created_at

    return sorted(memories, key=_ts, reverse=True)


def _days_since(page_updated: str | None, now: datetime) -> int | None:
    """``updated`` からの経過日数（パース不能なら None）。放置ページを名指しするため。"""
    if not page_updated:
        return None
    try:
        stamp = datetime.fromisoformat(page_updated.replace("Z", "+00:00"))
    except ValueError:
        return None
    try:
        return max(0, (now - stamp).days)
    except TypeError:
        return None


def _day_of(memory: Memory) -> str:
    """記憶が書かれた日（``YYYY-MM-DD``）。LLM に新旧を判断させるための最小のヒント。"""
    stamp = getattr(memory, "updated_at", None) or memory.created_at
    if isinstance(stamp, datetime):
        return stamp.strftime("%Y-%m-%d")
    if isinstance(stamp, str) and len(stamp) >= 10:
        return stamp[:10]
    return ""


def _topic_of(memory: Memory) -> str:
    """記憶 → クラスタ slug（project:* タグ優先、無ければ persona の固定 slug）。"""
    tags = getattr(memory, "tags", None) or []
    for tag in tags:
        if isinstance(tag, str) and tag.startswith("project:"):
            slug = tag.split(":", 1)[1]
            slug = re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")
            if slug:
                return f"project-{slug}"
    return "persona"


def _topic_of_page(page: WikiPage) -> str:
    """wiki ページ → クラスタ slug（``_topic_of`` と同じ写像）。"""
    return f"project-{page.project}" if page.project else "persona"


def _project_of(page: dict, topic: str) -> str | None:
    """ページの project 値（topic が project-<slug> なら slug を返す）。"""
    value = page.get("project")
    if isinstance(value, str) and value:
        return value
    if topic.startswith("project-"):
        return topic[len("project-") :]
    return None
