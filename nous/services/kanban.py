"""Nous 独自カンバン（#251、``plans/2026-12-06-nous-kanban.md``）。

保存は **全ペルソナ共通の1ファイル** ``{DATA_ROOT}/runtime/kanban.sqlite``。persona 別 DB
（``SQLiteConnection``）は使わない —— ボードはペルソナを跨いで共有する前提なので、
作りは ``services/orchestrator.py`` の台帳と同じ（スレッドごとの接続 + WAL + busy_timeout）。

ボード表は作らない。``project`` 文字列がボードの不変キーで、列は todo / doing / done の3つ固定。
"""

from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Iterator

#: 列は3つ固定。増やすならデータを保持する migration を入れる（計画書 決定4）。
COLUMNS = ("todo", "doing", "done")
_COLUMN_SET = frozenset(COLUMNS)

#: project は ``foo_bar`` と ``foo-bar`` を別物として扱う（正規化は strip + 小文字化だけ）。
_PROJECT_RE = re.compile(r"[a-z0-9._-]+")

#: 並べ替えもこの口から行う（MCP の ``kanban_move`` は update(col=...) を呼ぶだけ）。
_SCHEMA = """
CREATE TABLE IF NOT EXISTS kanban_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    body TEXT NOT NULL,
    col TEXT NOT NULL CHECK (col IN ('todo','doing','done')),
    priority INTEGER NOT NULL DEFAULT 0,
    labels TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kanban_board ON kanban_cards (project, col, priority DESC, id);
"""


class KanbanCard(TypedDict):
    """カード1枚。``col`` は :data:`COLUMNS` のいずれか。"""

    id: int
    body: str
    col: str
    priority: int
    labels: str
    created_at: str
    updated_at: str


#: ``KanbanBoard.list`` が組になるので、組み込み ``list`` を隠さないよう別名で持つ。
CardList = list[KanbanCard]
Columns = dict[str, CardList]


def normalize_project(slug: str) -> str:
    """ボードのキーに正規化する。HTTP も MCP も必ずこれを通す（計画書 決定3）。"""
    key = str(slug or "").strip().lower()
    if _PROJECT_RE.fullmatch(key) is None:
        raise ValueError(f"project は [a-z0-9._-]+ のみ: {slug!r}")
    return key


def kanban_path() -> Path:
    """``{DATA_ROOT}/runtime/kanban.sqlite``。1プロセス1ボード。"""
    from nous.config.settings import get_settings

    root = get_settings().data_root
    return Path(root) / "runtime" / "kanban.sqlite"


def get_board(path: str | Path | None = None) -> KanbanBoard:
    """プロセス内で1つを使い回す（同じファイルを2つのスキーマ初期化で触らない）。"""
    key = str(path or kanban_path())
    with _REGISTRY_LOCK:
        board = _BOARDS.get(key)
        if board is None:
            board = KanbanBoard(key)
            _BOARDS[key] = board
        return board


def reset_board_cache() -> None:
    """テスト用。設定を差し替えたら次の get_board() に別ファイルを見させる。"""
    with _REGISTRY_LOCK:
        _BOARDS.clear()


def _now_iso() -> str:
    from nous.domain.shared.time_utils import get_now

    return get_now().isoformat()


def _require_body(body: object) -> str:
    text = str(body if body is not None else "")
    if not text.strip():
        raise ValueError("body は空にできない")
    return text


def _require_column(col: object) -> str:
    name = str(col).strip().lower()
    if name not in _COLUMN_SET:
        raise ValueError(f"col は {' / '.join(COLUMNS)} のいずれか: {col!r}")
    return name


def _card(row: sqlite3.Row) -> KanbanCard:
    return {
        "id": int(row["id"]),
        "body": str(row["body"]),
        "col": str(row["col"]),
        "priority": int(row["priority"]),
        "labels": str(row["labels"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


class KanbanBoard:
    """``runtime/kanban.sqlite`` の薄い口。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    # --- 接続。persona DB と同じく呼び出しごとに1本（check_same_thread の既定を壊さない）。
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """書き込みを1トランザクションに閉じる。例外は型を変えずに投げ直す。"""
        conn = self._connect()
        try:
            with self._lock:
                yield conn
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def list(self, project: str) -> Columns:
        """3列ぶんを返す。空の列もキーとして必ず含める。"""
        key = normalize_project(project)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM kanban_cards WHERE project = ? ORDER BY priority DESC, id",
                (key,),
            ).fetchall()
        columns: Columns = {col: [] for col in COLUMNS}
        for row in rows:
            card = _card(row)
            columns[card["col"]].append(card)
        return columns

    def add(self, project: str, body: str, col: str = "todo", priority: int = 0, labels: str = "") -> KanbanCard:
        key = normalize_project(project)
        text = _require_body(body)
        column = _require_column(col)
        now = _now_iso()
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO kanban_cards (project, body, col, priority, labels, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, text, column, int(priority), str(labels), now, now),
            )
            row = conn.execute("SELECT * FROM kanban_cards WHERE id = ?", (cursor.lastrowid,)).fetchone()
        if row is None:
            raise RuntimeError("kanban card disappeared after insert")
        return _card(row)

    def update(
        self,
        project: str,
        card_id: int,
        *,
        body: str | None = None,
        col: str | None = None,
        priority: int | None = None,
        labels: str | None = None,
    ) -> KanbanCard:
        """部分更新と移動を同じ関数で行う（計画書 決定6）。無い行は :class:`KeyError`。"""
        key = normalize_project(project)
        fields: list[str] = []
        values: list[object] = []
        if body is not None:
            fields.append("body = ?")
            values.append(_require_body(body))
        if col is not None:
            fields.append("col = ?")
            values.append(_require_column(col))
        if priority is not None:
            fields.append("priority = ?")
            values.append(int(priority))
        if labels is not None:
            fields.append("labels = ?")
            values.append(str(labels))
        with self._tx() as conn:
            if fields:
                # fields は下で列挙した固定の列名＋プレースホルダのみ（値は必ず ? で渡す）
                cursor = conn.execute(
                    f"UPDATE kanban_cards SET {', '.join(fields)}, updated_at = ? WHERE project = ? AND id = ?",  # nosec B608
                    (*values, _now_iso(), key, int(card_id)),
                )
                if cursor.rowcount == 0:
                    raise KeyError(card_id)
            row = conn.execute(
                "SELECT * FROM kanban_cards WHERE project = ? AND id = ?", (key, int(card_id))
            ).fetchone()
        if row is None:
            raise KeyError(card_id)
        return _card(row)

    def projects(self) -> list[str]:
        """カードがあるボードのキー一覧（開発タブの project select 用。空のボードは出ない）。"""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT DISTINCT project FROM kanban_cards ORDER BY project").fetchall()
        return [str(row["project"]) for row in rows]

    def remove(self, project: str, card_id: int) -> bool:
        """消せたら True。無ければ False（呼び元が 404 を返す）。"""
        key = normalize_project(project)
        with self._tx() as conn:
            cursor = conn.execute("DELETE FROM kanban_cards WHERE project = ? AND id = ?", (key, int(card_id)))
        return cursor.rowcount == 1

    def close(self) -> None:
        """接続は呼び出しごとに閉じるのでここでやることは無い（対称性のため残す）。"""


# ------------------------------------------------------------------ 場所と共有
_REGISTRY_LOCK = threading.Lock()
_BOARDS: dict[str, KanbanBoard] = {}
