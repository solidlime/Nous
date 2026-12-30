"""runtime DB（kanban / orchestrator）の接続・初期化・トランザクション。"""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import threading
    from collections.abc import Iterator
    from pathlib import Path


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_schema(path: str | Path, schema: str, lock: threading.Lock) -> None:
    with lock, closing(connect(path)) as conn:
        conn.executescript(schema)


@contextmanager
def transaction(path: str | Path, lock: threading.Lock) -> Iterator[sqlite3.Connection]:
    """書き込みを1トランザクションに閉じる。例外は型を変えずに投げ直す。"""
    conn = connect(path)
    try:
        with lock:
            yield conn
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
