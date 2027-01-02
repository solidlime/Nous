"""ダッシュボードのデータ組み立て（表示形式に依存しない部分）。

旧 `/dashboard` の HTML 描画（`persona_dashboard.py`）と、新画面の v2 API
（`persona_dashboard_v2.py`）が同じ数字を作るので、ここに1本化してある。
片方の画面を消しても、もう片方の数字が変わらないようにするための分離。

`_place_since` は現在地の滞在開始時刻で、`test_move_tool.py` が直接呼ぶ。
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from nous.api.http.deps import _memory_to_dict
from nous.config.settings import get_settings
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.persona_layout import persona_media_dir

logger = get_logger(__name__)


def _place_since(ctx, persona: str, environment: str | None) -> str | None:
    """現在地に着いた時刻（直近の ``place.moved``）を ISO で返す。無ければ None。

    直近イベントの行き先が現在の ``environment`` と一致しないなら None
    （「3 日前からこの場所にいる」という嘘を出さない）。移動は
    :func:`nous.application.persona.movement.apply_move` に集約済みなので通常は一致するが、
    この防波堤は (a) 集約前の本番 DB に残る食い違う行、(b) ``place.moved`` の記録に
    失敗した移動（例外を握り潰す設計）、のために残す。
    """
    try:
        from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

        events = SessionEventRepository(ctx.connection).get_by_persona(persona, event_type="place.moved", limit=1)
    except Exception:
        logger.debug("_place_since: lookup failed", exc_info=True)
        return None
    if not events or events[0].timestamp is None:
        return None
    detail = events[0].detail
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = None
    to = str(detail.get("to") or "") if isinstance(detail, dict) else ""
    from nous.domain.persona.places import same_place

    if not same_place(to, environment):
        return None
    return events[0].timestamp.isoformat()


def _build_stats_context(persona: str, ctx) -> tuple[dict, dict]:
    """KPI 用 stats と persona コンテキスト（v1/v2 共通）。"""
    stats_result = ctx.memory_service.get_stats()
    stats = stats_result.value if stats_result.is_ok else {}

    context_result = ctx.persona_service.get_context(persona)
    context = asdict(context_result.value) if context_result.is_ok else {}
    for _dt_key in ("last_conversation_time", "last_state_update", "last_checked_at"):
        if _dt_key in context and context[_dt_key] is not None:
            context[_dt_key] = context[_dt_key].isoformat()
    for _map_key in ("state_updated_at", "persona_info_updated_at"):
        raw_map = context.get(_map_key)
        if isinstance(raw_map, dict):
            context[_map_key] = {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in raw_map.items()}

    for _f in (
        "environment",
        "fatigue",
        "warmth",
        "arousal",
        "heart_rate",
        "pain",
    ):
        stats[_f] = context.get(_f)

    # 現在地の滞在時間 — 直近の place.moved から（履歴が無ければ None を返さない）。
    stats["place_since"] = _place_since(ctx, persona, stats.get("environment"))

    try:
        total_count = stats.get("total_count", 0)
        if total_count > 0:
            linked_result = ctx.entity_repo.count_linked_memory_keys()
            if linked_result.is_ok:
                stats["linked_ratio"] = min(linked_result.value / total_count, 1.0)
    except Exception:
        logger.exception("dashboard_data: linked_ratio calculation failed")
        # 非致命的、ダッシュボードはリンク比率なしで表示継続
    return stats, context


def _build_recent(ctx, limit: int) -> list[dict]:
    recent_result = ctx.memory_service.get_recent(limit=limit)
    return [_memory_to_dict(m) for m in recent_result.value] if recent_result.is_ok else []


def _build_equipment(ctx) -> dict:
    equip_result = ctx.equipment_service.get_equipment()
    return equip_result.value if equip_result.is_ok else {}


def _build_items(ctx) -> list[dict]:
    items_result = ctx.equipment_service.search_items()
    items_raw = items_result.value if items_result.is_ok else []
    items = []
    for it in items_raw:
        d = asdict(it)
        for k in ("created_at", "updated_at"):
            if k in d and d[k] is not None:
                d[k] = d[k].isoformat()
        items.append(d)
    return items


def _build_relationship_highlights(ctx) -> list[dict]:
    """Relationship highlights from memory tags."""
    rel_highlights: list[dict] = []
    try:
        rel_result = ctx.memory_repo.find_relationship_highlights(limit=10)
        if rel_result.is_ok and rel_result.value:
            rel_highlights = [
                {
                    "content": m.content,
                    "key": m.key,
                    "importance": m.importance,
                    "tags": m.tags or [],
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in rel_result.value
            ]
    except Exception:
        logger.exception("dashboard_data: relationship highlights failed")
        # 非致命的、ハイライトなしで表示継続
    return rel_highlights


def _build_state_memories(ctx) -> dict:
    """State memories (speech/physical/mental) -- newest per tag for WebUI."""
    state_memories: dict[str, dict] = {}
    for tag in ["physical_state", "mental_state"]:
        try:
            mems_result = ctx.memory_service.get_by_tags([tag], include_consumed=True)
            if mems_result.is_ok and mems_result.value:
                latest = max(mems_result.value, key=lambda m: m.created_at or datetime.min)
                prefix = f"{tag}: "
                content = latest.content
                if content.startswith(prefix):
                    content = content[len(prefix) :]
                state_memories[tag] = {
                    "content": content,
                    "created_at": latest.created_at.isoformat() if latest.created_at else None,
                }
        except Exception:
            logger.exception("dashboard_data: state memories failed")
            # 非致命的、状態メモリなしで表示継続
    return state_memories


def _latest_self_portrait(persona: str) -> str | None:
    """最新の自画像 URL。無ければ None。"""
    latest_self_portrait: str | None = None
    try:
        images_dir = Path(persona_media_dir(get_settings().data_root, persona)) / "images"
        if images_dir.is_dir():
            self_files = sorted(images_dir.glob("self_*.png"))
            if self_files:
                latest = self_files[-1]  # sorted alphabetically = chronological
                latest_self_portrait = f"/api/personas/{persona}/persona/images/{latest.name}"
    except Exception:
        logger.exception("dashboard_data: self portrait lookup failed")
        # 非致命的、ポートレートなしで表示継続
    return latest_self_portrait


def _scan_generated_images(persona: str) -> list[dict]:
    """生成画像の履歴（最新 20 件・新しい順）。prompt enrichment 前。"""
    generated_images: list[dict] = []
    try:
        images_dir = Path(persona_media_dir(get_settings().data_root, persona)) / "images"
        if images_dir.is_dir():
            all_images = sorted(images_dir.glob("*.png"), key=lambda f: f.stat().st_mtime, reverse=True)
            for img_file in all_images[:20]:
                generated_images.append(
                    {
                        "url": f"/api/personas/{persona}/persona/images/{img_file.name}",
                        "filename": img_file.name,
                        "created_at": datetime.fromtimestamp(img_file.stat().st_mtime).isoformat(),
                        # f1: フラグ名統一 — 新旧両キー（self_portrait正典）
                        "self_portrait": img_file.name.startswith("self_"),
                        "is_self_portrait": img_file.name.startswith("self_"),
                    }
                )
    except Exception:
        logger.exception("dashboard_data: generated images lookup failed")
        # 非致命的、画像履歴なしで表示継続
    return generated_images


def _enrich_image_prompts(ctx, images: list[dict]) -> None:
    """images に message metadata の prompt を足す（in place）。

    走査は一覧に載っている filename（最大 20 件）に限定する。全 messages 走査は
    履歴が伸びるほど重くなるため。meta の型フィルタと filename 重複の後勝ちは
    v1 と同一。
    """
    if not images:
        return
    names = [img.get("filename", "") for img in images if img.get("filename")]
    try:
        db = ctx.connection.get_memory_db()
        try:
            marks = ",".join("?" * len(names))
            # shortcut: JSON1 前提の絞り込み。古い sqlite / 壊れた JSON 行では
            # json_extract が落ちるので v1 と同じ全走査へ退避する
            rows = db.execute(
                # marks は ? の並びだけ。filename は params で束縛する
                "SELECT metadata FROM messages WHERE metadata LIKE '%image_generation%' "
                f"AND json_extract(metadata, '$.filename') IN ({marks}) ORDER BY rowid",  # nosec B608
                names,
            ).fetchall()
        except Exception:
            rows = db.execute("SELECT metadata FROM messages WHERE metadata LIKE '%image_generation%'").fetchall()
        prompt_lookup: dict[str, dict[str, str]] = {}
        for (meta_str,) in rows:
            try:
                meta = json.loads(meta_str)
                if meta.get("type") == "image_generation" and meta.get("filename"):
                    prompt_lookup[meta["filename"]] = {
                        "revised_prompt": meta.get("prompt", ""),
                        "negative_prompt": meta.get("negative_prompt", ""),
                    }
            except (json.JSONDecodeError, TypeError):
                continue
        for img in images:
            info = prompt_lookup.get(img.get("filename", ""), {})
            img["revised_prompt"] = info.get("revised_prompt", "")
            img["negative_prompt"] = info.get("negative_prompt", "")
    except Exception:
        logger.debug("dashboard_data: prompt enrichment skipped")


def _build_generated_images(persona: str, ctx) -> list[dict]:
    images = _scan_generated_images(persona)
    _enrich_image_prompts(ctx, images)
    return images
