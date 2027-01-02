from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

from nous.domain.persona.body_state import extract_body_metrics
from nous.domain.persona.coupling import (
    apply_body_to_emotion_modulation,
    compute_emotion_body_coupling,
)
from nous.domain.persona.entities import (
    BodyStateRecord,
    EmotionRecord,
    PersonaState,
)
from nous.domain.shared.errors import ConflictError, DomainError, PersonaValidationError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import get_now
from nous.domain.value_objects import normalize_emotion, normalize_importance

if TYPE_CHECKING:
    from datetime import datetime

    from nous.application.event_bus import EventBus
    from nous.domain.memory.service import MemoryService
    from nous.domain.persona.repository import PersonaRepository

_logger = logging.getLogger("nous")


class PersonaService:
    """Domain service for persona state management."""

    def __init__(
        self,
        repo: PersonaRepository,
        event_bus: EventBus | None = None,
        memory_service: MemoryService | None = None,
    ) -> None:
        self._repo = repo
        self._event_bus = event_bus
        self._memory_service = memory_service

    def get_context(self, persona: str) -> Result[PersonaState, DomainError]:
        """Get current persona state."""
        return self._repo.get_current_state(persona)

    def _fire_event(self, event_type: str, data: dict) -> None:
        """Fire-and-forget event publication from sync context."""
        if self._event_bus is None:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._event_bus.publish(event_type, data))
        except RuntimeError:
            _logger.debug("No running event loop; dropped %s event", event_type)

    def update_emotion(
        self,
        persona: str,
        emotion: str,
        intensity: float,
        trigger_key: str | None = None,
        context: str | None = None,
    ) -> Result[None, DomainError]:
        """Update persona emotion and record in history."""
        prev_res = self._repo.get_current_state(persona)
        prev_state = prev_res.value if isinstance(prev_res, Success) else None

        normalized_name = normalize_emotion(emotion)
        clamped = normalize_importance(float(intensity))
        if context != "time_decay" and prev_state is not None:
            clamped = normalize_importance(apply_body_to_emotion_modulation(normalized_name, clamped, prev_state))
        if normalized_name == "neutral":
            clamped = min(clamped, 0.2)

        result = self._repo.update_state(persona, "emotion", normalized_name)
        if isinstance(result, Failure):
            return Failure(result.error)

        result = self._repo.update_state(persona, "emotion_intensity", str(clamped))
        if isinstance(result, Failure):
            return Failure(result.error)

        # Record last state update timestamp (for memory auto-snapshot)
        now = get_now()
        self._repo.update_state(persona, "last_state_update", now.isoformat())

        # Record history
        record = EmotionRecord(
            emotion=normalized_name,
            intensity=clamped,
            timestamp=now,
            trigger_memory_key=trigger_key,
            context=context,
        )
        record_result = self._repo.add_emotion_record(persona, record)
        if isinstance(record_result, Failure):
            return Failure(record_result.error)

        if context != "time_decay" and prev_state is not None:
            if (
                normalized_name != "neutral"
                and prev_state.emotion != "neutral"
                and prev_state.emotion != normalized_name
                and prev_state.emotion_intensity >= 0.30
            ):
                self._repo.update_state(persona, "secondary_emotion", prev_state.emotion)
                self._repo.update_state(
                    persona,
                    "secondary_emotion_intensity",
                    str(round(prev_state.emotion_intensity * 0.65, 4)),
                )
            elif prev_state.secondary_emotion == normalized_name:
                self._repo.update_state(persona, "secondary_emotion", "")
                self._repo.update_state(persona, "secondary_emotion_intensity", "0.0")

            coupled = compute_emotion_body_coupling(normalized_name, clamped, prev_state)
            if coupled:
                try:
                    coupled_kwargs: dict[str, Any] = coupled
                    self.update_physical_state(persona, **coupled_kwargs)
                except Exception:  # noqa: BLE001 - coupling is best-effort
                    _logger.debug("emotion->body coupling failed", exc_info=True)

        self._fire_event(
            "context.emotion_changed",
            {
                "persona": persona,
                "emotion": normalized_name,
                "emotion_intensity": clamped,
                "trigger_key": trigger_key,
                "context": context,
            },
        )
        # audit H5 (v4.0): emotion propagation to recent memories was
        # removed. It used to overwrite the emotion field of memories
        # created in the last 30 minutes, destroying the creation-time
        # snapshot. Memories keep the emotion captured at creation;
        # the persona's current emotion lives in PersonaState only.
        return Success(None)

    def update_physical_state(
        self,
        persona: str,
        *,
        expected_revisions: dict[str, int] | None = None,
        **states: object,
    ) -> Result[None, DomainError]:
        """Update physical/mental/environmental state fields.

        Accepts: environment, fatigue, warmth, arousal, heart_rate, pain,
        mental_state, physical_state.
        mental_state/physical_state are persisted as state fields (str(value),
        no clamping) — not as memories.
        Updates only non-None values.

        ``expected_revisions`` を渡すと楽観ロックになる（#217）: 指定した key は
        「読んだ時点の revision」と一致しなければならず、1つでも食い違えば
        **なにも書かずに** :class:`ConflictError` を返す（部分適用を避ける）。
        含まれない key は従来どおり無条件（後勝ち）。
        """
        allowed_keys = {
            "environment",
            "fatigue",
            "warmth",
            "arousal",
            "heart_rate",
            "pain",
            "mental_state",
            "physical_state",
        }
        clamped_keys = {"fatigue", "warmth", "arousal", "heart_rate", "pain"}
        pending: dict[str, str] = {}
        applied: dict[str, object] = {}
        for key, value in states.items():
            if key not in allowed_keys:
                continue
            if value is None:
                continue
            if key in clamped_keys and isinstance(value, (int, float, str)):
                try:
                    value = max(0.0, min(1.0, float(value)))
                except (TypeError, ValueError):
                    _logger.debug("update_physical_state: non-numeric %s=%r stored as-is", key, value)
            pending[key] = str(value)
            applied[key] = value

        # 先に全部の revision を確かめる。1つでも食い違えば何も書かない
        # （fatigue だけ通って warmth が落ちる、という中途半端な状態を作らない）。
        for key, expected in (expected_revisions or {}).items():
            if key not in pending:
                continue
            actual = self.get_state_revision(persona, key)
            # 行が無い = revision 0（repo の INSERT 側と同じ規約）
            actual_norm = actual if actual is not None else 0
            if expected != actual_norm:
                _logger.warning(
                    "State conflict: persona=%s key=%s expected=%s actual=%s",
                    persona,
                    key,
                    expected,
                    actual_norm,
                )
                return Failure(
                    ConflictError(
                        f"state revision conflict: {persona}/{key} expected {expected}, actual {actual_norm}",
                        persona=persona,
                        key=key,
                        expected=expected,
                        actual=actual_norm,
                    )
                )

        for key, value in pending.items():
            expected_rev = (expected_revisions or {}).get(key)
            written = self._repo.update_state(persona, key, value, expected_revision=expected_rev)
            if isinstance(written, Failure):
                return Failure(written.error)
        if pending:
            self._repo.update_state(persona, "last_state_update", get_now().isoformat())
            self._fire_event(
                "context.body_state_changed",
                {
                    "persona": persona,
                    "states": applied,
                },
            )
        return Success(None)

    def update_relationship(self, persona: str, status: str) -> Result[None, DomainError]:
        """Update relationship status."""
        if not status or not status.strip():
            return Failure(PersonaValidationError("Relationship status must not be empty"))
        result = self._repo.update_state(persona, "relationship_status", status.strip())
        if isinstance(result, Failure):
            return Failure(result.error)
        self._touch_last_state_update(persona)
        return Success(None)

    def update_user_info(self, persona: str, user_info: dict) -> Result[None, DomainError]:
        """Merge updates into user info."""
        if not user_info:
            return Success(None)
        for key, value in user_info.items():
            result = self._repo.set_user_info(persona, str(key), str(value))
            if isinstance(result, Failure):
                return Failure(result.error)
        self._touch_last_state_update(persona)
        return Success(None)

    def update_persona_info(self, persona: str, persona_info: dict) -> Result[None, DomainError]:
        """Merge updates into persona info."""
        if not persona_info:
            return Success(None)

        # 旧 DB の persona_info に残る goals/promises 行の生保存を防ぐ防御（履歴互換）
        skip_keys = {"goals", "promises", "active_promises", "current_goals"}
        for key, value in persona_info.items():
            if key in skip_keys:
                continue
            serialized = json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else str(value)
            result = self._repo.set_persona_info(persona, str(key), serialized)
            if isinstance(result, Failure):
                return Failure(result.error)
            # appearance は PersonaState の専用フィールドにも反映
            if key == "appearance" and value is not None:
                self._repo.update_state(persona, "appearance", str(value))
        self._touch_last_state_update(persona)
        return Success(None)

    def get_emotion_history(self, persona: str, limit: int = 20) -> Result[list[EmotionRecord], DomainError]:
        """Get recent emotion change history."""
        return self._repo.get_emotion_history(persona, limit)

    def record_body_state(
        self,
        persona: str,
        body_state_dict: dict[str, float | None],
        context: str | None = None,
    ) -> Result[None, DomainError]:
        """Record body state snapshot into history."""
        return self._repo.add_body_state_record(persona, body_state_dict, context)

    def get_body_state_history(self, persona: str, limit: int = 20) -> Result[list[BodyStateRecord], DomainError]:
        """Get recent body state history (latest first)."""
        return self._repo.get_body_state_history(persona, limit)

    def get_body_state_history_by_days(self, persona: str, days: int = 7) -> Result[list[BodyStateRecord], DomainError]:
        """Get body state history for last N days (oldest first)."""
        return self._repo.get_body_state_history_by_days(persona, days)

    def update_state(
        self,
        persona: str,
        key: str,
        value: str,
        expected_revision: int | None = None,
        source: str | None = None,
    ) -> Result[int, DomainError]:
        """Update an arbitrary persona state key-value pair.

        Low-level access for fields not covered by dedicated methods.
        副作用: 成功時は ``last_state_update`` を前進させる（``key`` が ``last_state_update`` 自身のときを除く）。
        ``environment`` はここではなく :func:`nous.application.persona.movement.apply_move` を通すこと
        （通さないと ``place.moved`` が残らず、滞在時間が嘘になる）。

        ``expected_revision`` を渡すと楽観ロックになる（#217）。渡さなければ従来どおり後勝ち。
        Returns: 成功時は書き込んだ新しい revision。
        """
        result = self._repo.update_state(persona, key, value, source=source, expected_revision=expected_revision)
        if result.is_ok and key != "last_state_update":
            self._touch_last_state_update(persona)
        return result

    def get_state_revision(self, persona: str, key: str) -> int | None:
        """現在値の revision（行が無ければ None）。"""
        result = self._repo.get_state_revision(persona, key)
        return None if isinstance(result, Failure) else result.value

    def get_state_revisions(self, persona: str, keys: list[str]) -> dict[str, int | None]:
        """複数 key の revision。**値を読むより先に呼ぶこと**（fail-closed）。

        逆順（値 → revision）だと、間に他の書き手が入ったとき古い値と新しい
        revision が揃ってガードがすり抜ける。
        """
        result = self._repo.get_state_revisions(persona, keys)
        return {} if isinstance(result, Failure) else result.value

    def _touch_last_state_update(self, persona: str) -> None:
        """best-effort: 失敗（例外と Result の Failure 両方）は無視する。戻り値なし。"""
        try:
            self._repo.update_state(persona, "last_state_update", get_now().isoformat())
        except Exception:  # noqa: BLE001 - best-effort（Result の Failure も同様に捨てる）
            _logger.debug("last_state_update touch failed", exc_info=True)

    def mark_state_checked(self, persona: str) -> None:
        """抽出が状態を見たことを記録する（値の変更とは独立。計画書 12.5.6）。

        ``last_state_update`` は値が変わったときしか進まないので、それだけでは
        「確認したが変化なし」と「抽出が実行されていない／失敗した」が同じ見た目に
        なる。抽出が**成功して空を返した**場合（``no_change``）はこちらだけ進める。
        LLM の失敗・timeout では呼ばない——それは「見ていない」だから。

        best-effort（失敗しても抽出結果の保存は妨げない）。
        """
        try:
            self._repo.update_state(persona, "last_checked_at", get_now().isoformat())
        except Exception:  # noqa: BLE001 - best-effort
            _logger.debug("last_checked_at touch failed", exc_info=True)

    def record_conversation_time(self, persona: str) -> Result[None, DomainError]:
        """Record current time as last conversation time."""
        now = get_now()
        result = self._repo.update_state(persona, "last_conversation_time", now.isoformat())
        if isinstance(result, Failure):
            return Failure(result.error)
        return Success(None)

    def _propagate_emotion_to_memories(
        self,
        persona: str,
        emotion: str,
        intensity: float,
        recent_minutes: int = 30,
    ) -> None:
        """Deprecated no-op (audit H5, v4.0).

        Emotion propagation to recent memories was removed: memories must
        keep the emotion captured at creation time. Kept as a no-op for
        external callers; will be deleted in v5.
        """
        return

    @staticmethod
    def build_body_state_dict(state: PersonaState) -> dict[str, float | None]:
        """Extract body state numeric values from a PersonaState as a dict.

        Returns None for values that are None (never set).
        Delegates to extract_body_metrics for shared implementation.
        """
        return extract_body_metrics(state)

    def get_state_snapshot(self, persona: str) -> tuple[str, float, dict[str, float] | None, datetime | None]:
        """Get (emotion_name, emotion_intensity, body_state, snapped_at) for memory auto-snapshot.

        Returns:
            emotion: str (e.g. "joy", "neutral")
            emotion_intensity: float (0.0-1.0)
            body_state: 5-dim dict or None if never set
            snapped_at: timestamp of last state update or None
        """
        state_result = self.get_context(persona)
        if isinstance(state_result, Failure):
            return "neutral", 0.0, None, None
        state = state_result.value

        emotion = state.emotion or "neutral"
        intensity = state.emotion_intensity or 0.0

        body_state_raw = self.build_body_state_dict(state)
        body_state: dict[str, float] | None = None
        if body_state_raw:
            numeric = {k: v for k, v in body_state_raw.items() if v is not None}
            if numeric:
                body_state = numeric

        return emotion, intensity, body_state, state.last_state_update
