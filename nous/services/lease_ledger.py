"""共有 lease 台帳の共通基盤（sandbox / browser）。"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

logger = get_logger(__name__)


def iso_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


@contextlib.contextmanager
def ledger_conn(
    path: Path,
    schema: str,
    *,
    timeout: float,
    isolation_level: Literal["DEFERRED", "EXCLUSIVE", "IMMEDIATE"] | None,
    chmod_fresh: int | None,
    migrate: Callable[[sqlite3.Connection], None] | None,
) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists()
    conn = sqlite3.connect(path, timeout=timeout, isolation_level=isolation_level)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(schema)
        if migrate is not None:
            migrate(conn)
        if fresh and chmod_fresh is not None:
            os.chmod(path, chmod_fresh)
        yield conn
    finally:
        conn.close()


class LeaseLedger:
    """テーブル名・列差分・停止処理だけを差し替えて使う台帳の骨格。"""

    def __init__(
        self,
        *,
        db_path: Callable[[], Path],
        schema: str,
        table: str,
        timeout: float,
        isolation_level: Literal["DEFERRED", "EXCLUSIVE", "IMMEDIATE"] | None = None,
        chmod_fresh: int | None = None,
        migrate: Callable[[sqlite3.Connection], None] | None = None,
        lock: Any = None,
        extra_insert: Callable[[str], dict[str, Any]] | None = None,
        result_extra: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        self._db_path = db_path
        self._schema = schema
        self.table = table
        self._timeout = timeout
        self._isolation_level: Literal["DEFERRED", "EXCLUSIVE", "IMMEDIATE"] | None = isolation_level
        self._chmod_fresh = chmod_fresh
        self._migrate = migrate
        self._lock = lock
        self._extra_insert = extra_insert
        self._result_extra = result_extra

    @contextlib.contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        with ledger_conn(
            self._db_path(),
            self._schema,
            timeout=self._timeout,
            isolation_level=self._isolation_level,
            chmod_fresh=self._chmod_fresh,
            migrate=self._migrate,
        ) as conn:
            yield conn

    def acquire(self, resource_key: str, actor: str, ttl: float) -> dict[str, Any]:
        now = time.time()
        expires_at = now + ttl
        extra = self._extra_insert(resource_key) if self._extra_insert else {}
        cols = ["lease_id", "resource_key", *extra, "owner_id", "generation", "status", "expires_at", "created_at"]
        guard = self._lock or contextlib.nullcontext()
        with guard, self.db() as conn:
            # 部分一意インデックスだけに頼らず、判定と挿入を 1 トランザクションで行う。
            conn.execute("BEGIN IMMEDIATE")
            held = conn.execute(
                f"SELECT owner_id, expires_at FROM {self.table} WHERE resource_key = ? AND status = 'active'",  # nosec B608 — table は内部定数、値はパラメータ化
                (resource_key,),
            ).fetchone()
            if held is not None:
                conn.execute("ROLLBACK")
                return {"status": "busy", "held_by": held[0], "expires_at": iso_ts(held[1])}
            generation = conn.execute(
                # pi-lens-ignore: python-sql-injection — table は内部定数、値はパラメータ化
                f"SELECT COALESCE(MAX(generation), 0) + 1 FROM {self.table} WHERE resource_key = ?",  # nosec B608
                (resource_key,),
            ).fetchone()[0]
            lease_id = secrets.token_hex(16)
            values = [lease_id, resource_key, *extra.values(), actor, generation, "active", expires_at, now]
            placeholders = ", ".join("?" for _ in cols)
            conn.execute(
                f"INSERT INTO {self.table} ({', '.join(cols)}) VALUES ({placeholders})",  # nosec B608
                values,
            )
            conn.execute("COMMIT")
        result: dict[str, Any] = {
            "status": "ok",
            "lease_id": lease_id,
            "generation": generation,
            "expires_at": iso_ts(expires_at),
        }
        if self._result_extra is not None:
            result.update(self._result_extra(resource_key))
        return result

    def check(self, lease_id: str, actor: str) -> tuple[str | None, float]:
        with self.db() as conn:
            row = conn.execute(
                # pi-lens-ignore: python-sql-injection — table は内部定数、値はパラメータ化
                f"SELECT owner_id, status, expires_at FROM {self.table} WHERE lease_id = ?",  # nosec B608
                (lease_id,),
            ).fetchone()
        if row is None:
            return "lease が無い", 0.0
        expires_at = float(row["expires_at"])
        if row["status"] != "active":
            return f"lease は {row['status']}", expires_at
        if row["owner_id"] != actor:
            return "lease の所有者が違う", expires_at
        if expires_at < time.time():
            return "lease が期限切れ", expires_at
        return None, expires_at

    def release(self, lease_id: str, stop: Callable[[sqlite3.Row], None]) -> bool:
        with self.db() as conn:
            row = conn.execute(
                # pi-lens-ignore: python-sql-injection — table は内部定数、値はパラメータ化
                f"SELECT * FROM {self.table} WHERE lease_id = ? AND status = 'active'",  # nosec B608
                (lease_id,),
            ).fetchone()
        if row is not None:
            stop(row)
        with self.db() as conn:
            cursor = conn.execute(
                f"UPDATE {self.table} SET status = 'released', released_at = ?"  # nosec B608
                " WHERE lease_id = ? AND status = 'active'",
                (time.time(), lease_id),
            )
            return cursor.rowcount > 0

    def finish(self, lease_id: str, status: str) -> None:
        with self.db() as conn:
            conn.execute(
                f"UPDATE {self.table} SET status = ?, released_at = ? WHERE lease_id = ? AND status = 'active'",  # nosec B608
                (status, time.time(), lease_id),
            )


class LeaseSweeper:
    def __init__(self, sweep: Callable[[], Any], interval: float | Callable[[], float], label: str) -> None:
        self._sweep = sweep
        self._interval = interval
        self._label = label
        self._task: asyncio.Task[None] | None = None

    def _seconds(self) -> float:
        return self._interval() if callable(self._interval) else self._interval

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._seconds())
            try:
                await asyncio.to_thread(self._sweep)
            except Exception:
                # 1 回の失敗で sweeper を止めない（止まると lease が永遠に解放されない）。
                logger.warning("%s lease sweep failed", self._label, exc_info=True)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
