"""Recall の診断情報（degraded advisory + recall trace）。

``SearchQuery.diagnostics`` に載せ、``SearchEngine.search()`` が各ステージで書き込む。
trace は ``trace_enabled=True`` のときだけ記録する（既定 off = 追加コストなし）。
advisory は軽量なので常時収集し、呼び出し側が非空を応答に載せる。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# advisory code の定数（呼び出し側・テストは文字列でなくこれを使う）
EMBEDDING_UNAVAILABLE = "embedding_unavailable"
EMBEDDING_ERROR = "embedding_error"
SEMANTIC_FALLBACK = "semantic_fallback"
QDRANT_UNAVAILABLE = "qdrant_unavailable"
RERANKER_FAILED = "reranker_failed"
TOKENIZER_UNAVAILABLE = "tokenizer_unavailable"
CALIBRATION_MISSING = "calibration_missing"
CALIBRATION_STALE = "calibration_stale"
BLOCK_INDEX_PARTIAL = "block_index_partial"
GRAPH_FILTER_UNAVAILABLE = "graph_filter_unavailable"
GRAPH_FILTER_TRUNCATED = "graph_filter_truncated"


@dataclass(frozen=True)
class Advisory:
    """検索品質が劣化していることを機械可読に宣言する1行。"""

    code: str
    message: str = ""
    severity: str = "warn"  # "warn" | "info"

    def to_dict(self) -> dict[str, str]:
        out: dict[str, str] = {"code": self.code}
        if self.message:
            out["message"] = self.message
        if self.severity != "warn":
            out["severity"] = self.severity
        return out


@dataclass
class SearchDiagnostics:
    """1 回の search() 呼び出しに付随する診断バッグ。

    SearchQuery と一緒に持ち回り、エンジンが stage ごとに record() する。
    cache キーには含めない（``_query_cache_key`` は明示列挙のみ）。
    """

    trace_enabled: bool = False
    trace: list[dict[str, Any]] = field(default_factory=list)
    advisories: list[Advisory] = field(default_factory=list)

    def add_advisory(self, code: str, message: str = "", severity: str = "warn") -> None:
        if any(a.code == code for a in self.advisories):
            return
        self.advisories.append(Advisory(code=code, message=message, severity=severity))

    def record(self, stage: str, **data: Any) -> None:
        if self.trace_enabled:
            self.trace.append({"stage": stage, **data})

    def to_dict(self) -> dict[str, Any]:
        return {
            "advisories": [a.to_dict() for a in self.advisories],
            "trace": list(self.trace) if self.trace_enabled else [],
        }
