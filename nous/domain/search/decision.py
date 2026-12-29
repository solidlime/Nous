"""判定ゲート（Jev）と wiring イベントの発火（``SearchEngine`` の mixin）。

``engine.py`` から切り出した純粋な移動。``self._decision_judge`` / ``self._bypass_warned``
などのインスタンス状態に深く絡むので、mixin にして ``self`` を保つ（S4 #206）。

**ロガー名は engine のものを使い続ける**。``tests/unit/test_chat_decision_activation.py``
が ``logger="nous.domain.search.engine"`` で ``caplog`` を絞っており、
``get_logger(__name__)`` にすると黙って何も捕捉しなくなる（テストは緑のまま
検証が空になる型）。意図的に固定している。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.domain.memory import wiring_events
from nous.domain.search.scoring import _effective_time_weight
from nous.domain.shared.time_utils import get_now  # noqa: F401
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    import threading
    from collections import OrderedDict
    from collections.abc import Callable

    from nous.domain.search.judge import DecisionJudge
    from nous.domain.search.models import ContentEncoder, SearchQuery, SearchResult
    from nous.domain.search.strategies import SemanticSearchStrategy

# 意図的に engine の名前。上記の理由で変えないこと。
logger = get_logger("nous.domain.search.engine")

# decision_bypass の warn 集約で覚えておく相関 ID の上限（LRU）。
_BYPASS_WARN_MAX = 256


class DecisionMixin:
    """判定ゲートと emit 群。

    ``self`` に要求する属性をここで宣言する。``SearchEngine`` が ``__init__`` で
    設定するもので、mixin 単体では初期化されない（型検査のためだけの宣言）。
    """

    # SearchEngine.__init__ が設定する（mixin では初期化しない）
    _decision_judge: DecisionJudge | None
    _bypass_warned: OrderedDict[str, int]
    _bypass_warn_lock: threading.Lock
    _embedding_provider: Callable[[], ContentEncoder | None] | None
    _semantic: SemanticSearchStrategy | None

    async def _apply_decision_gate(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        hop: int = 1,
    ) -> tuple[list[SearchResult], float]:
        """Jev 型判定ゲート: judge の確率 >= threshold の候補のみ残す。

        judge 不在 / 失敗（None）は全採用で続行（fail-open、never blocks the
        caller）。decision_pass / decision_reject を emit（try/except 折り）。
        """

        def _trace_gate(**fields: object) -> None:
            if query.diagnostics.trace_enabled:
                query.diagnostics.record("gate", enabled=True, threshold=query.decision_threshold, **fields)

        if not candidates:
            self._emit_decision_bypass("no_candidates", query, hop)
            _trace_gate(passed=len(candidates), dropped=[], bypass="no_candidates")
            return candidates, 1.0
        if self._decision_judge is None:
            self._emit_decision_bypass("judge_unavailable", query, hop)
            _trace_gate(passed=len(candidates), dropped=[], bypass="judge_unavailable")
            return candidates, 1.0
        payload = [{"key": r.memory.key, "content": r.memory.content or ""} for r in candidates]
        verdict = await self._decision_judge.judge(query.text, payload, model=query.decision_model)
        if verdict is None:
            self._emit_decision_bypass("parse_failed", query, hop)
            _trace_gate(passed=len(candidates), dropped=[], bypass="parse_failed")
            return candidates, 1.0
        kept: list[SearchResult] = []
        dropped: list[dict] = []
        for r in candidates:
            prob = verdict.probability(r.memory.key)
            # 観測 carry は gate 内で可（ルアン・メェイ裁定 10b で許容）。gate 内で許されるのは
            # (1) 観測値 carry (2) emit 呼び出し の 2 種のみ。kept の選別基準・しきい値比較・
            # fail-open 分岐には触らない。削除すると生値併記が消えるので残すこと。
            r.jev = prob  # 生値併記用（表示のみ。採否は prob >= threshold で決まる）
            self._emit_decision(prob >= query.decision_threshold, r.memory.key, prob, query, hop, result=r)
            if prob >= query.decision_threshold:
                kept.append(r)
            elif query.diagnostics.trace_enabled and len(dropped) < 20:
                dropped.append({"key": r.memory.key, "score": round(float(r.score), 4), "jev": round(float(prob), 4)})
        _trace_gate(passed=len(kept), dropped=dropped)
        return kept, verdict.sufficiency

    def _emit_decision_bypass(self, reason: str, query: SearchQuery, hop: int) -> None:
        """fail-open で judge を通さなかった事実を残す（沈黙する事故の防止）。

        warn は相関 ID 単位で初回のみ。並行 2 クエリ（同一 turn）の 2 本目以降は
        debug に降格する。相関 ID が無い ad-hoc 経路は従来どおり毎回 warning する。
        """
        correlation = query.turn_id or query.request_id
        count = 0
        if correlation:
            with self._bypass_warn_lock:
                count = self._bypass_warned.get(correlation, 0) + 1
                self._bypass_warned[correlation] = count
                self._bypass_warned.move_to_end(correlation)
                while len(self._bypass_warned) > _BYPASS_WARN_MAX:
                    self._bypass_warned.popitem(last=False)
        if count <= 1:
            logger.warning("decision gate bypassed (%s): %s", reason, query.text[:80])
        else:
            logger.debug("decision gate bypassed (%s, count=%d): %s", reason, count, query.text[:80])
        try:
            wiring_events.emit(
                "decision_bypass",
                meta={
                    "persona": self._persona_name(),
                    "reason": reason,
                    "hop": hop,
                    "request_id": query.request_id,
                    "turn_id": query.turn_id,
                    "bypass_count": count,
                },
            )
        except Exception:
            logger.debug("wiring decision bypass emit failed", exc_info=True)

    def _emit_decision(
        self,
        passed: bool,
        key: str,
        prob: float,
        query: SearchQuery,
        hop: int,
        result: SearchResult | None = None,
    ) -> None:
        try:
            meta: dict[str, object] = {
                "persona": self._persona_name(),
                "hop": hop,
                "request_id": query.request_id,
                "turn_id": query.turn_id,
                "threshold": query.decision_threshold,
                # 生値併記: 積だけでは「なぜ差が出たか」を復元できない。
                "jev": prob,
            }
            if result is not None:
                # keyword/fts 由来の cosine は None（未計測）。0 と混同させない。
                meta["cosine"] = result.cosine
                # cosine は Qdrant の Distance.COSINE。保証できるのはクエリ側 encoder 名だけ
                # （移行中に stored vector が旧 encoder なら真の作成モデルは混合）。
                enc = self._embedding_provider() if self._embedding_provider is not None else None
                meta["sim_model"] = getattr(enc, "model_name", None)
                if query.decision_time_weight > 0.0:
                    # UI の time xN は「score に掛かった倍率」なので floor 後の実効値を出す。
                    meta["time_weight"] = _effective_time_weight(result.memory.created_at)
            wiring_events.emit(
                "decision_pass" if passed else "decision_reject",
                source=key,
                weight=prob,
                meta=meta,
            )
        except Exception:
            logger.debug("wiring decision emit failed", exc_info=True)

    def _emit_hop(
        self, kind: str, hop: int, query: SearchQuery, *, reason: str | None = None, weight: float = 0.0
    ) -> None:
        try:
            meta: dict[str, object] = {
                "persona": self._persona_name(),
                "hop": hop,
                "request_id": query.request_id,
                "turn_id": query.turn_id,
            }
            if reason is not None:
                meta["reason"] = reason
            wiring_events.emit(kind, weight=weight, meta=meta)
        except Exception:
            logger.debug("wiring hop emit failed", exc_info=True)

    def _emit_propagate(
        self,
        new_keys: list[str],
        accumulated: dict[str, SearchResult],
        clues: list[SearchResult],
        query: SearchQuery,
        hop: int,
    ) -> None:
        """リンク伝搬ではなくクエリ媒介の拡散: 前 hop の採用記憶を手がかりにした新規獲得。

        新規キー 1 件につき 1 件だけ emit（ペア全数は出さない）。source は
        手がかり記憶（タグ重複最大、同点なら top-1）、根拠を via に残す。
        """
        if not clues:
            return
        top = clues[0].memory.key
        for key in new_keys:
            target = accumulated.get(key)
            if target is None:
                continue
            tags = set(target.memory.tags or [])
            source = top
            best_overlap = -1
            for clue in clues:
                overlap = len(tags & set(clue.memory.tags or []))
                if overlap > best_overlap:
                    best_overlap = overlap
                    source = clue.memory.key
            try:
                wiring_events.emit(
                    "propagate",
                    source=source,
                    target=key,
                    weight=target.score,
                    meta={
                        "persona": self._persona_name(),
                        "hop": hop,
                        "request_id": query.request_id,
                        "turn_id": query.turn_id,
                        "via": [source],
                    },
                )
            except Exception:
                logger.debug("wiring propagate emit failed", exc_info=True)

    def _emit_converge(self, final: list[SearchResult], query: SearchQuery, *, hop: int, reason: str) -> None:
        """探索の終端で「出力への確定」を 1 件ずつ emit（source = 各出力キー、target = 主座）。

        reason は hop_stop と同じ語彙（sufficiency / max_hops / no_progress / no_candidates）。
        """
        if not final:
            return
        hub = final[0].memory.key
        for r in final:
            try:
                wiring_events.emit(
                    "converge",
                    source=r.memory.key,
                    target=hub,
                    weight=r.score,
                    meta={
                        "persona": self._persona_name(),
                        "hop": hop,
                        "request_id": query.request_id,
                        "turn_id": query.turn_id,
                        "reason": reason,
                    },
                )
            except Exception:
                logger.debug("wiring converge emit failed", exc_info=True)

    def _persona_name(self) -> str:
        return self._semantic.persona if self._semantic is not None else "default"

    @staticmethod
    def _synth_next_query(query: SearchQuery, kept: list[SearchResult]) -> str:
        """採用候補（上位3件）の tags + content 抜粋から次 hop のクエリを合成する。

        追加の LLM 呼び出しはしない（Jev 方式の multi-hop 近似）。
        """
        fragments = [query.text]
        for r in kept[:3]:
            if r.memory.content:
                fragments.append(r.memory.content[:100])
            if r.memory.tags:
                fragments.append(" ".join(r.memory.tags[:5]))
        return "\n".join(f for f in fragments if f.strip())
