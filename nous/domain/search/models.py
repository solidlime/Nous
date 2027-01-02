"""検索の公開データ型（``SearchQuery`` / ``SearchResult``）。

`models.py`（旧 `types.py`）— ``engine.py`` から切り出した純粋な移動。`types` は標準ライブラリと
同名でパッケージ内から解決が紛らわしいので `models` にした。呼び出し側の import 経路を変えないため、
``engine`` 側で同名を再輸出している（S4 #206）。
"""

from __future__ import annotations

from dataclasses import dataclass, field  # noqa: F401  (replace は engine が使う)
from typing import TYPE_CHECKING, Protocol

from nous.domain.search.diagnostics import SearchDiagnostics

if TYPE_CHECKING:
    from datetime import datetime

    import numpy as np

    from nous.domain.memory.entities import Memory
    from nous.domain.search.policy import RankPolicy


class ContentEncoder(Protocol):
    """ランクポリシー段が使う埋め込み器の最小契約（EmbeddingModel と構造互換）。"""

    async def async_encode_batch(self, texts: list[str], *, is_query: bool = False) -> np.ndarray: ...

    # 判定 meta の sim_model（どの encoder のベクトルで測った cosine か）に使う。
    # 偽 encoder / fail-open 経路では生えないので getattr で取る。
    model_name: str


class Reranker(Protocol):
    """rerank 段が使う cross-encoder の最小契約（RerankerModel と構造互換）。

    domain から infrastructure を型で参照しないための Protocol。
    """

    enabled: bool

    @property
    def is_loaded(self) -> bool: ...

    def rerank(
        self,
        query: str,
        results: list[tuple[str, float]],
        contents: dict[str, str],
        top_k: int = 5,
    ) -> list[tuple[str, float]]: ...


@dataclass
class SearchQuery:
    """Search query parameters."""

    text: str
    mode: str = "hybrid"
    top_k: int = 5
    tags: list[str] | None = None
    related_to_key: str | None = None  # graph filter: direct link/co-entity neighbors
    entity: str | None = None  # graph filter: memories linked to resolved entity
    date_range: str | None = None
    min_importance: float | None = None
    emotion: str | None = None
    importance_weight: float = 0.0
    # 0.05: RRFRanker の**相対乗数**（タイブレーク方式）の重み。関連度が近い候補間で
    # のみ新しさが順位を決める（multiplier 1.0..1.05）。HTTP/MCP 両経路で同一既定。
    # MCP 側の単一定数は nous/api/mcp/_tools_memory.py:MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT。
    recency_weight: float = 0.05
    lifecycle_status: str | None = "active"
    vector_weight: float = 1.0  # RRF weight for vector/semantic signal
    # RRF weight for keyword (FTS5 + plain) signal. 0.5→1.0 に引き上げ（欠陥B）:
    # semantic が 2 倍だと正解語がコーパスに存在しても keyword 候補が上位に来ない。
    keyword_weight: float = 1.0
    similarity_threshold: float = 0.85  # cosine similarity flag threshold
    valid_at: datetime | None = None  # Only return memories valid at this timestamp
    kind: str | None = None  # episodic / semantic / procedural / prospective
    sort: str | None = None  # "updated_at" 指定時は updated_at 降順
    # 真の recall 経路（chat）専用の最終スコア段。None なら従来の RRF/減衰段で完結。
    # frozen で hashable な RankPolicy をそのままキャッシュキー要素に使う。
    rank_policy: RankPolicy | None = None
    # Jev 型判定ゲート / multi-hop 検索 (#011)。decision_enabled=False のとき gate は
    # 完全 no-op（現行挙動を変えない）。rank_policy 同様 cache キー要素。request_id は
    # イベント相関専用でキャッシュキーには含めない。
    decision_enabled: bool = False
    decision_model: str | None = None
    decision_threshold: float = 0.55
    max_hops: int = 1
    request_id: str | None = None
    # 発話単位の相関 ID（連鎖の境界は kind ではなくこの変わり目）。request_id と同じく
    # イベント相関専用でキャッシュキーには含めない。
    turn_id: str | None = None
    # 判定ゲート通過後の並べ替えに掛ける時間減衰の重み（0.0 = 無効 = 既存挙動と完全一致）。
    # 採否（jev >= threshold）には混ぜない — 順位付けのみ。
    decision_time_weight: float = 0.0
    # クエリ時点の気分（スレッド安全な EmotionRecallBiasRanker 用）。
    mood_emotion: str | None = None
    mood_intensity: float = 0.0
    # Cross-encoder rerank のリクエスト単位上書き（rank_policy head-only 用。None = Settings.search.rerank_enabled）。
    rerank_override: bool | None = None
    # 診断バッグ（advisory / trace）。cache キーには含めない。
    diagnostics: SearchDiagnostics = field(default_factory=SearchDiagnostics)


@dataclass
class SearchResult:
    """A single search result with score and source info."""

    memory: Memory
    score: float
    source: str  # "semantic" | "keyword" | "fts" | "hybrid"
    similarity_flag: bool = False  # True when cosine_similarity >= threshold
    cosine: float | None = None  # rank_policy 適用時の生コサイン（clamp なし）
    graph_boost: float | None = None  # rank_policy 適用時の graph 寄与（entity + PPR/SA、debug 可視性）
    lexical_score: float | None = None  # rank_policy 適用時に使う 0-1 の語一致スコア。keyword/fts 由来のみ非 None
    jev: float | None = None  # 判定ゲートが使った judge 確率（生値併記用。ゲート前に参照したら None）
    time_weight: float | None = None  # gate 後ソートに使った時間重み（floor 適用後。無効時は None）
