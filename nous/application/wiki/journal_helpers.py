"""日記（journal）の補助関数（時刻・文字列・予定登録）。`journal.py` から移設しただけ。"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING

from nous.application.wiki.journal_prompts import (
    _CARRY_TAG,
    _DECISION_REASON_CHARS,
    _JOURNAL_DECISIONS,
    _LIFE_LINE_CHARS,
    _TASK_PROMPT_MAX,
)
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.domain.memory.entities import Memory

#: 移設前と同じ logger 名（ログの出所表示を変えない）。
logger = get_logger("nous.application.wiki.journal")


def _journal_day(now: datetime, run_at_hour: int) -> date:
    """日記の対象日。直近の定刻で閉じた日＝``now`` から ``run_at_hour`` 時間だけ戻した日付。

    日記は定刻（既定 23:00）に「その日」を書く。サイクルが失敗して再試行が日付を跨ぐと
    ``now.date()`` では翌日の空っぽい日記を作ってしまう（#158）。定刻ぶん戻して数えれば、
    同じ夜の再試行は同じ日に行き着く。``run_at_hour < 0``（interval 方式）は暦日。
    """
    if run_at_hour < 0:
        return now.date()
    return (now - timedelta(hours=run_at_hour)).date()


def _parse_sleep_window(raw: object) -> tuple[str, str] | None:
    """LLM の sleep 候補を検証して ("HH:MM", "HH:MM") を返す。不正なら None。"""
    if not isinstance(raw, dict):
        return None
    hhmm = re.compile(r"\d{1,2}:\d{2}")
    parts = []
    for key in ("from", "to"):
        value = raw.get(key)
        if not isinstance(value, str) or not hhmm.fullmatch(value):
            return None
        hour, minute = (int(x) for x in value.split(":"))
        if hour > 23 or minute > 59:
            return None
        parts.append(f"{hour:02d}:{minute:02d}")
    if parts[0] == parts[1]:
        return None
    from nous.domain.config.session_config import parse_quiet_hours

    if parse_quiet_hours(f"{parts[0]}-{parts[1]}") is None:
        return None
    return parts[0], parts[1]


def _apply_quiet_hours(persona: str, window: tuple[str, str], data_root: str) -> str | None:
    """persona の config.json の autonomy_quiet_hours を更新する。変更したら新値を返す。"""
    # chat_config は pydantic 一式を引くため、循環を避けて遅延 import（既存の流儀）。
    from nous.domain.config.chat_config import ChatConfigFileRepository

    value = f"{window[0]}-{window[1]}"
    repo = ChatConfigFileRepository(data_root)
    cfg = repo.get(persona)
    if cfg.autonomy_quiet_hours == value:
        return None
    cfg.autonomy_quiet_hours = value
    repo.save(cfg)
    return value


def _plan_tomorrow(items: object, existing: set[str], now: datetime, limit: int) -> list[tuple[datetime, str]]:
    """LLM が返した tasks を検証し、(due, 本文) を返す。時刻は HH:MM のみ受け付け、過期は翌日送り。"""
    if not isinstance(items, list):
        return []
    out: list[tuple[datetime, str]] = []
    seen: set[str] = set()
    for item in items:
        if len(out) >= limit:
            break
        if not isinstance(item, dict):
            continue
        when, prompt = item.get("when"), item.get("prompt")
        if not isinstance(when, str) or not re.fullmatch(r"\d{1,2}:\d{2}", when):
            continue
        hour, minute = (int(v) for v in when.split(":"))
        if hour > 23 or minute > 59 or not isinstance(prompt, str):
            continue
        text = " ".join(prompt.split())
        if len(text) > _TASK_PROMPT_MAX:
            continue
        key = _normalize_task(text)
        if not key or key in existing or key in seen:
            continue
        seen.add(key)
        # 日記は前日ぶん。当日内の時刻は「今日」、過ぎていれば翌日にする。
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        out.append((due, text))
    return out


def _normalize_task(text: str) -> str:
    """本文の照合キー（登録側・既存側で同じ関数を使う）。先頭 60 文字で比べる。"""
    return " ".join(text.split())[:60]


def _is_pending_task(memory: Memory) -> bool:
    """未実行の予定（``agent:task``）か。消化対象から外し、発火前の物理削除を防ぐ。"""
    from nous.application.chat.tools.schedule import AGENT_TASK_TAG

    return AGENT_TASK_TAG in memory.tags


def _section_lines(body: str, heading: str) -> list[str]:
    """Markdown の節（## heading）の箇条書きを 1 行 1 項目で返す（次の見出しで終わる）。"""
    out: list[str] = []
    inside = False
    for line in body.splitlines():
        text = line.strip()
        if text.startswith("## "):
            inside = text[3:].strip() == heading
            continue
        item = " ".join(text.lstrip("-*・ ").split())
        if inside and item and item != "なし":
            out.append(item)
    return out


async def _create_carry(service, lines: list[str], valid_until: datetime) -> int:
    """carry 記憶を登録し、成功件数を返す（失敗は warning・日記本体は成功扱い）。"""
    created = 0
    for line in lines:
        result = await service.create_memory(
            content=line,
            importance=0.6,
            emotion="neutral",
            tags=[_CARRY_TAG],
            kind="prospective",
            source_type="llm_inferred",
            confidence=0.7,
            skip_duplicate_check=True,
            valid_until=valid_until,
        )
        if getattr(result, "is_ok", False):
            created += 1
        else:
            logger.warning("WikiWorker: journal carry create failed: %s", getattr(result, "error", None))
    return created


async def _create_scheduled(service, planned: list[tuple[datetime, str, list[str]]]) -> list[tuple[datetime, str]]:
    """予定を 1 ループで登録し、成功した ``(期限, 本文)`` だけ返す（失敗は warning）。"""
    created: list[tuple[datetime, str]] = []
    for due, prompt, tags in planned:
        result = await service.create_memory(
            content=prompt,
            importance=0.7,
            emotion="neutral",
            tags=tags,
            skip_duplicate_check=True,
        )
        if getattr(result, "is_ok", False):
            created.append((due, prompt))
        else:
            logger.warning("WikiWorker: tomorrow task create failed: %s", getattr(result, "error", None))
    return created


def _clip(text: str, limit: int) -> str:
    """空白を潰して 1 行にする。``limit`` を超えたら末尾を切る（材料の膨張を防ぐ）。"""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: max(0, limit - 1)] + "…"


def _aware(ts: datetime, tz: tzinfo | None) -> datetime:
    """naive な timestamp にも tz を当てて比較可能にする。

    ``session_events.timestamp`` は hook が UTC の ``Z``、``nous/api/http/routers/events.py``
    がクライアント省略時に ``datetime.now()``（naive・ローカル）を書くため混在する。
    naive と aware を混ぜて ``sorted`` すると ``TypeError`` で日記が丸ごと落ちる。
    """
    if ts.tzinfo is None and tz is not None:
        return ts.replace(tzinfo=tz)
    return ts


def _activity_line(event, tz: tzinfo | None) -> str:
    """session_event 1 件を「HH:MM 何をしていたか」の 1 行にする（取れなければ空）。"""
    detail = event.detail
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = None
    if not isinstance(detail, dict):
        detail = {}
    ts = event.timestamp
    if ts is None:
        return ""
    clock = _aware(ts, tz).astimezone(tz).strftime("%H:%M") if tz is not None else ts.strftime("%H:%M")
    if event.event_type == "turn.completed":
        # 片側だけの発話行もあるので、話者が読めるラベルを付ける（user / assistant の順）。
        parts = []
        for key, label in (("user_text", "相手の発話"), ("assistant_text", "私の発話")):
            text = str(detail.get(key) or "").strip()
            if text:
                parts.append(f"{label}: {text}")
        body = " / ".join(parts)
        project = detail.get("project")
        if body and isinstance(project, str) and project.strip():
            body = f"[{project.strip()}] {body}"
    elif event.event_type == "place.moved":
        to = str(detail.get("to") or "").strip()
        body = f"{to} へ移動" if to else ""
    elif event.event_type == "activity.acted":
        body = str(event.summary or "").strip()
    else:
        name = str(detail.get("name") or "").strip()
        project = str(detail.get("project") or "").strip()
        if not name and not project:
            return ""  # 情報ゼロの行で営みの枠を埋めない
        body = "セッション開始" + f"（{name}{'/' + project if project else ''}）"
    return f"- {clock} {body}" if body else ""


def _parse_life(text: str, limit: int) -> list[str]:
    """LLM が返した暮らしの行から ``- HH:MM 本文`` だけ採用して時刻順に整える。

    壊れた行・範囲外の時刻・空の本文は捨てる（日記の材料を汚さない）。
    """
    rows: list[tuple[str, str]] = []
    for line in text.splitlines():
        m = re.match(r"^\s*[-・]\s*(\d{1,2}):(\d{2})\s+(.+)$", line)
        if not m:
            continue
        hour, minute, body = int(m.group(1)), int(m.group(2)), " ".join(m.group(3).split())
        if hour > 23 or minute > 59 or not body:
            continue
        rows.append((f"{hour:02d}:{minute:02d}", body[:_LIFE_LINE_CHARS]))
    rows.sort()
    out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for clock, body in rows:
        if (clock, body) in seen:
            continue
        seen.add((clock, body))
        out.append(f"- {clock} {body}")
        if len(out) >= limit:
            break
    return out


def _merge_activity(*chunks: str) -> str:
    """営みの行を時刻昇順に統合する（実ログと生成した暮らしを混ぜる）。

    時刻が読めない行は末尾に回す（捨てない）。
    """
    rows: list[tuple[str, str]] = []
    for line in (part for chunk in chunks for part in chunk.splitlines() if part.strip()):
        m = re.match(r"^\s*-\s*(\d{1,2}):(\d{2})", line)
        clock = f"{int(m.group(1)):02d}:{m.group(2)}" if m else "99:99"
        rows.append((clock, line.strip()))
    rows.sort(key=lambda r: (r[0], r[1]))
    return "\n".join(line for _clock, line in rows)


def _parse_json_object(text: str) -> dict:
    """LLM 応答から最初の JSON オブジェクトを取り出す（コードフェンス・前後説明文を許容）。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        # フェンスだけを外す。strip("`") は本文末尾のバッククォートまで剥ぐ（kanban #88）。
        stripped = stripped[3:]
        if stripped.startswith("json"):
            stripped = stripped[4:]
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    start, end = stripped.find("{"), stripped.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found in response")
    try:
        data = json.loads(stripped[start : end + 1])
    except ValueError as e:
        raise ValueError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("response is not a JSON object")
    return data


def _parse_journal_decision(raw: str) -> tuple[str, str]:
    """判断の応答から ``(decision, reason)``。読めない・未知の値は write に倒す。"""
    try:
        data = _parse_json_object(raw)
    except ValueError:
        return "write", ""
    decision = data.get("decision")
    value = decision.strip().lower() if isinstance(decision, str) else ""
    if value not in _JOURNAL_DECISIONS:
        return "write", ""
    reason = data.get("reason")
    return value, (" ".join(reason.split())[:_DECISION_REASON_CHARS] if isinstance(reason, str) else "")


def _strip_code_fence(text: str) -> str:
    """LLM 本文のコードフェンス（markdown の 3 連バックティック）を剥がす。

    閉じフェンスより後ろ（説明文など）は捨てる。閉じフェンスが無ければ全部本文。
    """
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()[1:]
    for i, line in enumerate(lines):
        if line.strip() == "```":
            lines = lines[:i]
            break
    return "\n".join(lines).strip()


def _frontmatter_bytes(slug: str, title: str, sources: tuple[str, ...], tag: str) -> int:
    """frontmatter の実測バイト数（本文予算 = max_page_bytes - これ）。"""
    from nous.infrastructure.wiki.store import WikiPage, render_page

    page = WikiPage(
        slug=slug,
        title=title,
        body="",
        project=None,
        sources=tuple(sources),
        tags=("journal", tag),
        updated="",
        links=(),
    )
    return len(render_page(page).encode("utf-8"))


def _hash_of(title: str, body: str) -> str:
    from nous.infrastructure.wiki.store import page_hash

    return page_hash(title, body)
