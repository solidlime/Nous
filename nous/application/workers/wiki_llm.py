"""編纂用 LLM 呼び出し（provider 解決・再試行・応答パース）。

wiki_worker から切り出した。_ask_text は日記側（JournalMixin）も使うので、
WikiWorker はこの mixin を JournalMixin より前に継承する。
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from nous.application.wiki.journal import _parse_json_object
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from datetime import datetime

    from nous.config.settings import Settings, WikiConfig
    from nous.domain.memory.entities import Memory
    from nous.infrastructure.llm.base import LLMProvider
    from nous.infrastructure.wiki.store import WikiPage

logger = get_logger(__name__)

#: truncate 検出時・再試行時の予算倍率（指数にせず一律この倍率）。
_truncation_retry_multiplier = 5
#: 途切れを示す finish_reason（大小文字無視）。
_TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})


def _is_truncated_finish_reason(finish_reason: str | None) -> bool:
    return (finish_reason or "").strip().lower() in _TRUNCATED_FINISH_REASONS


class WikiLLMMixin:
    """LLM 呼び出しと応答パース（WikiWorker の mixin）。"""

    if TYPE_CHECKING:
        _cfg: WikiConfig
        _settings: Settings
        _chat_config: object | None
        _last_llm: dict | None
        _llm_attempts: int
        _max_tokens: int

        def _build_prompt(self, topic: str, memories: list[Memory], pages: list[WikiPage], now: datetime) -> str: ...

    _ask_llm_for_test: str | None = None
    _ask_llm_raise: Exception | None = None
    #: 矛盾判定の provider 差し替え（テスト用。未設定なら factory から作る）。
    _provider_for_test: object | None = None

    def _ask_and_parse(
        self, topic: str, memories: list[Memory], pages: list[WikiPage], now: datetime
    ) -> tuple[dict[str, list[dict]] | None, str, int]:
        """LLM 呼び出し + パース。空応答/切れ JSON は 1 回だけ予算を倍にして再試行。

        reasoning モデルは思考トークンも max_tokens を食うため、長い応答が途中で切れて
        JSON が閉じないことがある（2026-11-09 の本番障害: char 4153 で Unterminated）。
        成功時は (pages, "", 成功した attempt 番号)、失敗時は (None, 監査用メッセージ, 最後の attempt)。
        """
        error = ""
        for attempt in range(self._llm_attempts):
            raw = self._ask_llm(topic, memories, pages, now, boost=attempt)
            last = self._last_llm or {}
            if last.get("truncated"):
                error = (
                    f"llm response truncated for {topic} "
                    f"(finish_reason={last.get('finish_reason', '')}, attempt {attempt + 1})"
                )
                logger.warning("WikiWorker: %s", error)
            elif raw is None:
                # collect_text は ErrorEvent で None、本文が無ければ "" を返す（区別できる）。
                error = f"llm stream error for {topic} (attempt {attempt + 1})"
            elif not raw:
                error = f"llm returned no text for {topic} (attempt {attempt + 1})"
            else:
                try:
                    return self._parse_response(raw), "", attempt
                except Exception as e:
                    error = f"invalid llm response for {topic}: {e} (attempt {attempt + 1})"
                    logger.warning("WikiWorker: %s", error)
            if attempt + 1 < self._llm_attempts:
                logger.warning("WikiWorker: retrying %s with a larger budget", topic)
            else:
                return None, error, attempt
        return None, error, self._llm_attempts - 1

    def _ask_llm(
        self, topic: str, memories: list[Memory], pages: list[WikiPage], now: datetime, boost: int = 0
    ) -> str | None:
        return self._ask_text(self._build_prompt(topic, memories, pages, now), boost)

    def _ask_text(self, prompt: str, boost: int = 0) -> str | None:
        """プロンプト 1 本を LLM に渡す（テストフックはここで受ける）。"""
        # 前の呼び出しの計器を引き継がない。topic A の成功値が topic B の失敗イベントに載ると、
        # 監査ログから max_tokens 不足か stream error かを読み分けられない（kanban #88 B9）。
        self._last_llm = None
        if self._ask_llm_raise is not None:
            raise self._ask_llm_raise
        if self._ask_llm_for_test is not None:
            return self._ask_llm_for_test

        from nous.application.wiki.llm_target import resolve_llm

        provider_name, model, api_key, base_url = resolve_llm(self._cfg, self._settings, self._chat_config)
        if not api_key:
            raise RuntimeError("wiki LLM api_key is not configured")

        from nous.infrastructure.llm.base import LLMMessage
        from nous.infrastructure.llm.factory import get_provider
        from nous.infrastructure.llm.text_utils import collect_text_with_usage

        provider: LLMProvider = get_provider(provider_name, api_key, model, base_url)
        max_tokens = self._max_tokens * (_truncation_retry_multiplier if boost > 0 else 1)
        collected = asyncio.run(
            collect_text_with_usage(
                provider,
                messages=[LLMMessage(role="user", content=prompt)],
                system="",
                tools=None,
                temperature=0.0,
                max_tokens=max_tokens,
            )
        )
        finish_reason = collected.finish_reason or ""
        truncated = _is_truncated_finish_reason(finish_reason)
        text = collected.text
        stream_error = text is None and not finish_reason
        # 監査用の計器（attempt / 実際の予算 / 返ってきた本文長 / stream エラーか / 途切れか）。
        self._last_llm = {
            "max_tokens": max_tokens,
            "text_len": len(text or ""),
            "stream_error": stream_error,
            "finish_reason": finish_reason,
            "truncated": truncated,
        }
        if truncated:
            return None
        if stream_error:
            return None
        return text or ""

    def _parse_response(self, text: str) -> dict[str, list[dict]]:
        """LLM 応答 → ``{"pages": [...], "conflicts": [...], "questions": [...]}``。

        コードフェンス・前後説明文は ``_parse_json_object`` が吸収する。呼び出し側
        （_compile_topic）が ValueError/JSONDecodeError を捕捉して監査に error 行を
        書きファイルを変えない契約。ここで握り潰さない。

        ``conflicts`` / ``questions`` は後方互換のため欠落を空リストとして扱う（§3.3）。
        """
        data = _parse_json_object(text)
        pages = data.get("pages")
        if not isinstance(pages, list):
            raise ValueError("missing 'pages' array")
        return {
            "pages": [p for p in pages if isinstance(p, dict)],
            "conflicts": [c for c in data.get("conflicts") or [] if isinstance(c, dict)],
            "questions": [q for q in data.get("questions") or [] if isinstance(q, dict)],
        }
