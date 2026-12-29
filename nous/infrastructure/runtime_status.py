"""プロセス内コンポーネント状態レジストリ。

埋め込みモデル・reranker・tokenizer・Qdrant の「今どうなっているか」を
プロセス内に記録し、``/health`` と recall advisory が同じ真実を見るための口。
値を読むだけでモデルをロードしない（cold load 防止）。
"""

from __future__ import annotations

import threading
import time
from typing import Any

_LOCK = threading.Lock()
_STATUS: dict[str, dict[str, Any]] = {}


def report(name: str, **fields: Any) -> None:
    """コンポーネント状態を更新する。None は無視（既存値を保つ）。"""
    with _LOCK:
        cur = _STATUS.setdefault(name, {})
        for key, value in fields.items():
            if value is not None:
                cur[key] = value
        cur["updated_at"] = time.time()


def get(name: str) -> dict[str, Any]:
    with _LOCK:
        return dict(_STATUS.get(name, {}))


def snapshot() -> dict[str, dict[str, Any]]:
    with _LOCK:
        return {name: dict(s) for name, s in _STATUS.items()}


def clear() -> None:
    """テスト用リセット。"""
    with _LOCK:
        _STATUS.clear()
