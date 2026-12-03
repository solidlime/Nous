"""Orchestrator — 制御台帳 ``runtime/orchestrator.sqlite``（計画書 16.3、S6-2 / kanban #188）。

ここが持つのは **実行状態だけ**。エージェント定義（role・tools・上限値）の正本は
``config/agents/<id>/agent.yaml`` で、台帳に複製しない（16.3 の決定）。予算は
「何をどれだけ使ったか」、Scheduler は「どのジョブがいつ起きるか」、lease は
「今どの資源を誰が握っているか」——すべて実行時にしか決まらないもの。

テーブルは S6-2 で要る分だけ作る（jobs / agent_usage / resource_leases）。
inbox_messages / approvals / wiki_sync_state / chat_sessions は S6-3・S6-4 で足す。

日付の切り方は Asia/Tokyo のカレンダー日（16.3 の決定）。UTC やサーバー時刻で切らない。
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = get_logger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    source_event_id TEXT,
    inbox_message_id TEXT,
    target_ref TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    lease_until TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_run_at TEXT,
    result_ref TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (kind, owner_id, source_event_id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_due ON jobs (status, next_run_at);

CREATE TABLE IF NOT EXISTS agent_usage (
    agent_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    tokens INTEGER NOT NULL DEFAULT 0,
    wakeups INTEGER NOT NULL DEFAULT 0,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    consults_sent INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (agent_id, local_date)
);

-- ジョブ種別ごとの使用量（S6-8 / kanban #209、計画書 16.4）。
-- agent_usage は「財布」でキーが (agent_id, local_date) ——種別の次元が無い。
-- 種別ごとの集計と「同じ kind が短時間に何度も走る」検出は、追記専用の
-- この表から取る。集計を書き戻さないのは、走行履歴そのものが検出に要るから。
-- reported=0 は「ハンドラが usage を返さなかった」＝実額が台帳に載っていない行。
-- これを 0 と区別して数えないと、請求だけが増えて台帳が黙る（16.4 の穴）。
CREATE TABLE IF NOT EXISTS usage_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    kind TEXT NOT NULL,
    job_id TEXT,
    tokens INTEGER NOT NULL DEFAULT 0,
    wakeups INTEGER NOT NULL DEFAULT 0,
    reported INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_events_kind ON usage_events (agent_id, kind, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_events_day ON usage_events (agent_id, local_date);

CREATE TABLE IF NOT EXISTS resource_leases (
    lease_id TEXT PRIMARY KEY,
    resource_key TEXT NOT NULL,
    job_id TEXT,
    owner_id TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    expires_at TEXT,
    released_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lease_active ON resource_leases (resource_key) WHERE status = 'active';

-- 相互通信（S6-3 / 計画書 第6章・16.3）。依頼・報告・相談の正本。
-- body_json が本文の正本（payload_ref だけにしない）。生の私的記憶は載せない。
CREATE TABLE IF NOT EXISTS inbox_messages (
    message_id TEXT PRIMARY KEY,
    sender_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    in_reply_to TEXT,
    parent_message_id TEXT,
    depth INTEGER NOT NULL DEFAULT 0,
    body_json TEXT NOT NULL,
    body_digest TEXT NOT NULL,
    attachment_refs TEXT,
    idempotency_key TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    lease_until TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    available_at TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    UNIQUE (sender_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_inbox_due ON inbox_messages (status, available_at);
CREATE INDEX IF NOT EXISTS idx_inbox_thread ON inbox_messages (correlation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_inbox_dedup ON inbox_messages (sender_id, recipient_id, body_digest, created_at);

-- 承認キュー（S6-4 / 計画書 16.3）。行は不変で、差し替えは新しい行。
-- 部分一意索引が「同一 job の pending は1行」の正本（16.5）。
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    project TEXT NOT NULL,
    base_commit TEXT NOT NULL,
    diff_hash TEXT NOT NULL,
    tree_hash TEXT NOT NULL,
    patch_ref TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer TEXT,
    decided_at TEXT,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS approvals_pending_job ON approvals (job_id) WHERE status = 'pending';
"""

# 上限の既定値。YAML ではなく台帳側に置くのは「測った結果」ではなく「方針」だから。
#: claim の期限。これを過ぎても running のままなら死んだとみなして回収する。
CLAIM_TTL_SECONDS = 900.0

#: 失敗が連続したとき、failed で確定するまでの回数（計画書 14.4 の attempts 上限）。
#: 成功すると 0 に戻る。
MAX_ATTEMPTS = 3

DEFAULT_DAILY_TOKENS = 2_000_000
DEFAULT_DAILY_WAKEUPS = 24

#: 同じ kind がこの窓にこれ以上走ったら異常とみなす（S6-8 の無限ループ検出）。
#: 既定の最短周期は 60 秒なので、300 秒に 20 回は周期設定の誤りか再武装の暴走。
LOOP_WINDOW_SECONDS = 300.0
LOOP_MAX_RUNS = 20

#: 予算のこの割合を超えたら「近づいている」と見なす（S6-8 の通知、16.4）。
WARN_RATIO = 0.8

# 状態の語彙。唐突な文字列を散らかさない。
JOB_PENDING, JOB_RUNNING, JOB_DONE, JOB_FAILED, JOB_CANCELED = (
    "pending",
    "running",
    "done",
    "failed",
    "canceled",
)


_JST = ZoneInfo("Asia/Tokyo")


def today_jst(now: datetime | None = None) -> str:
    """Asia/Tokyo のカレンダー日（``YYYY-MM-DD``）。日替わりは JST 0時（16.3）。

    ``get_now()`` は **tz-aware な Asia/Tokyo** を返す。aware な値に +9h を足すと
    15時以降が翌日になる（実測で踏んだ）。naive は UTC とみなしてから変換する。
    """
    from nous.domain.shared.time_utils import get_now

    current = now or get_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(_JST).strftime("%Y-%m-%d")


class BudgetExceededError(RuntimeError):
    """予算・起床回数の上限に達した。呼び元は作業を始めずに寝る。"""


class OrchestratorLedger:
    """``runtime/orchestrator.sqlite`` の薄い口。全 persona で1本を共有する。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    # --- 接続。persona DB と同じくスレッドごとに1本（check_same_thread の既定を壊さない）。
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            # 新規台帳なので1回で流す（connection.py の分割実行は既存 DB の
            # 部分適用を避けるためで、ここには当たらない）。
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

    # ---------------------------------------------------------------- 予算
    def usage(self, agent_id: str, local_date: str | None = None) -> dict[str, int]:
        day = local_date or today_jst()
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT tokens, wakeups, reserved_tokens, consults_sent FROM agent_usage "
                "WHERE agent_id = ? AND local_date = ?",
                (agent_id, day),
            ).fetchone()
        if row is None:
            return {"tokens": 0, "wakeups": 0, "reserved_tokens": 0, "consults_sent": 0}
        return {key: int(row[key]) for key in ("tokens", "wakeups", "reserved_tokens", "consults_sent")}

    def check_budget(
        self,
        agent_id: str,
        *,
        daily_tokens: int = DEFAULT_DAILY_TOKENS,
        daily_wakeups: int = DEFAULT_DAILY_WAKEUPS,
        local_date: str | None = None,
    ) -> None:
        """上限に達していたら :class:`BudgetExceededError`。作業を始める前に呼ぶ。"""
        used = self.usage(agent_id, local_date)
        spent = used["tokens"] + used["reserved_tokens"]
        if spent >= daily_tokens:
            raise BudgetExceededError(f"tokens {spent}/{daily_tokens}")
        if used["wakeups"] >= daily_wakeups:
            raise BudgetExceededError(f"wakeups {used['wakeups']}/{daily_wakeups}")

    def record_usage(
        self,
        agent_id: str,
        *,
        tokens: int | None = None,
        wakeups: int = 0,
        consults_sent: int = 0,
        kind: str | None = None,
        job_id: str | None = None,
        reported: bool = True,
        local_date: str | None = None,
    ) -> dict[str, int]:
        """使用量を加算する。``wakeups=1`` で起床1回、``consults_sent`` は宛先行数。

        ``consults_sent`` を数え漏らすと 16.7 の「相談20件/日」が効かず、同格の
        相談の体裁で相手の起床予算を使う抜け道になる（第6章）。

        ``kind`` を渡すと ``usage_events`` にも1行追記する（S6-8）。財布
        （``agent_usage``）は変えない——種別ごとの集計と反復検出は走行履歴から
        取るので、集計を書き戻すと履歴を失う。

        ``reported=False`` は「ハンドラが usage を返さなかった」の意。財布には 0 を
        積むが、履歴には reported=0 で残し、実額が載っていない行を数えられるように
        する（計画書 16.4 の穴）。
        """
        day = local_date or today_jst()
        amount = max(0, int(tokens or 0))
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO agent_usage (agent_id, local_date, tokens, wakeups, consults_sent) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(agent_id, local_date) DO UPDATE SET "
                "tokens = tokens + excluded.tokens, wakeups = wakeups + excluded.wakeups, "
                "consults_sent = consults_sent + excluded.consults_sent",
                (agent_id, day, amount, max(0, int(wakeups)), max(0, int(consults_sent))),
            )
            if kind is not None:
                conn.execute(
                    "INSERT INTO usage_events "
                    "(agent_id, local_date, kind, job_id, tokens, wakeups, reported, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (agent_id, day, kind, job_id, amount, max(0, int(wakeups)), int(reported), _now_iso()),
                )
        return self.usage(agent_id, day)

    def usage_by_kind(self, agent_id: str, local_date: str | None = None) -> dict[str, dict[str, int]]:
        """ジョブ種別ごとの当日使用量（S6-8）。

        ``reported=0`` の行も ``runs`` には数え、``unreported`` で見せる。0 トークンの
        ジョブ（偵察・確認だけ）と「usage を返さなかった」ジョブは別物で、後者だけが
        実額と台帳の差になる（計画書 16.4）。
        """
        day = local_date or today_jst()
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT kind, COUNT(*) AS runs, COALESCE(SUM(tokens), 0) AS tokens, "
                "COALESCE(SUM(wakeups), 0) AS wakeups, "
                "COALESCE(SUM(CASE WHEN reported = 0 THEN 1 ELSE 0 END), 0) AS unreported "
                "FROM usage_events WHERE agent_id = ? AND local_date = ? GROUP BY kind",
                (agent_id, day),
            ).fetchall()
        return {
            str(row["kind"]): {
                "runs": int(row["runs"]),
                "tokens": int(row["tokens"]),
                "wakeups": int(row["wakeups"]),
                "unreported": int(row["unreported"]),
            }
            for row in rows
        }

    def recent_runs(self, kind: str, window_seconds: float, now: datetime | None = None) -> int:
        """``kind`` が直近 ``window_seconds`` に走った回数（無限ループ検出、S6-8）。

        #189 で inbox ジョブが毎巡回で再武装し、同じ相談が永久に起床と予算を焼く
        型が見つかった。周期を短く設定した kind や、再武装を誤って張った kind を
        ここで止める。
        """
        moment = now or _now()
        since = (moment - timedelta(seconds=window_seconds)).isoformat()
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM usage_events WHERE kind = ? AND created_at >= ?",
                (kind, since),
            ).fetchone()
        return int(row["n"]) if row else 0

    def budget_report(
        self,
        agent_id: str,
        *,
        daily_tokens: int = DEFAULT_DAILY_TOKENS,
        daily_wakeups: int = DEFAULT_DAILY_WAKEUPS,
        local_date: str | None = None,
    ) -> dict[str, Any]:
        """可視化用の当日の予算状況（読むだけ）。"""
        day = local_date or today_jst()
        used = self.usage(agent_id, day)
        spent = used["tokens"] + used["reserved_tokens"]
        token_ratio = spent / daily_tokens if daily_tokens > 0 else 0.0
        wake_ratio = used["wakeups"] / daily_wakeups if daily_wakeups > 0 else 0.0
        by_kind = self.usage_by_kind(agent_id, day)
        exhausted = spent >= daily_tokens or used["wakeups"] >= daily_wakeups
        # 「近づいている」を数値だけでなく語で返す。見る側（画面・ログ）に
        # 閾値の解釈を二重に持たせない。
        if exhausted:
            level = "exhausted"
        elif max(token_ratio, wake_ratio) >= WARN_RATIO:
            level = "warn"
        else:
            level = "ok"
        return {
            "day": day,
            "agent_id": agent_id,
            "tokens": used["tokens"],
            "reserved_tokens": used["reserved_tokens"],
            "wakeups": used["wakeups"],
            "daily_tokens": daily_tokens,
            "daily_wakeups": daily_wakeups,
            "token_ratio": round(token_ratio, 4),
            "wake_ratio": round(wake_ratio, 4),
            "level": level,
            "exhausted": exhausted,
            # 実額が台帳に載っていない走行の数。0 でないなら LiteLLM の実額と
            # 差が出ている可能性がある（16.4）。
            "unreported_runs": sum(v["unreported"] for v in by_kind.values()),
            "by_kind": by_kind,
        }

    # ---------------------------------------------------------------- jobs
    def add_job(
        self,
        job_id: str,
        kind: str,
        owner_id: str,
        *,
        source_event_id: str | None = None,
        target_ref: str | None = None,
        next_run_at: datetime | None = None,
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO jobs "
                "(job_id, kind, owner_id, source_event_id, target_ref, status, next_run_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    kind,
                    owner_id,
                    source_event_id,
                    target_ref,
                    JOB_PENDING,
                    next_run_at.isoformat() if next_run_at else None,
                    _now_iso(),
                ),
            )

    def due_jobs(self, now: datetime | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """起きる時刻が来た pending ジョブ。Scheduler の入力。

        時刻は**文字列ではなく datetime で比べる**。保存は ``get_now()`` の
        ``+09:00`` 付き ISO だが、``now`` に別オフセット（UTC など）を渡すと
        ``"...+00:00" <= "...+09:00"`` が辞書順で嘘をつき、期限の来たジョブを
        見落とす（実測で踏んだ。本番はどちらも ``get_now()` なので隠れていた）。
        """
        moment = now or _now()
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status = ? AND next_run_at IS NOT NULL ORDER BY next_run_at",
                (JOB_PENDING,),
            ).fetchall()
        due: list[dict[str, Any]] = []
        for row in rows:
            try:
                when = datetime.fromisoformat(str(row["next_run_at"]))
            except ValueError:
                continue
            if when <= moment:
                due.append(dict(row))
                if len(due) >= limit:
                    break
        return due

    def claim_job(self, job_id: str, ttl_seconds: float = CLAIM_TTL_SECONDS) -> bool:
        """pending → running。他者に盗られたら False。

        ``lease_until`` に「この時刻までに終わらせる」を刻む。プロセスが死ぬと
        誰も finish しないので、``reap_stale_jobs`` がこれを見て回収する。
        """
        deadline = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
        with self._tx() as conn:
            # attempts は**失敗の連続回数**。claim で増やすと、予算切れや静穏時間の
            # defer まで失敗予算を食い、再帰 kind は数分で上限に達する（実測で踏んだ）。
            cursor = conn.execute(
                "UPDATE jobs SET status = ?, lease_until = ? WHERE job_id = ? AND status = ?",
                (JOB_RUNNING, deadline, job_id, JOB_PENDING),
            )
            return cursor.rowcount == 1

    def record_failure(self, job_id: str) -> int:
        """失敗を1つ数え、通算の失敗回数を返す。成功したら :meth:`reset_attempts`。"""
        with self._tx() as conn:
            conn.execute("UPDATE jobs SET attempts = attempts + 1 WHERE job_id = ?", (job_id,))
            row = conn.execute("SELECT attempts FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return int(row["attempts"]) if row else 0

    def reset_attempts(self, job_id: str) -> None:
        """成功したので失敗の連続を零に戻す（ここのリセットが無いと再試行機構が
        数分で枯れる——再帰 kind は毎周期 claim されるため）。"""
        with self._tx() as conn:
            conn.execute("UPDATE jobs SET attempts = 0 WHERE job_id = ?", (job_id,))

    def finish_job(self, job_id: str, status: str, result_ref: str | None = None) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, result_ref = ? WHERE job_id = ?",
                (status, result_ref, job_id),
            )

    def reap_stale_jobs(
        self,
        now: datetime | None = None,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> list[dict[str, Any]]:
        """claim 期限を過ぎた running を pending に戻す（プロセスが死んだ場合の回収）。

        ``expire_leases`` と対になる規則。これが無いと claim 直後に落ちたジョブは
        誰にも拾われず、その persona は二度と起きない。基準は ``lease_until``
        （claim 時刻）——``created_at`` はジョブ作成時刻なので 1 時間後に積んだ
        ジョブを誤って回収してしまう。
        """
        moment = now or _now()
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status = ? AND lease_until IS NOT NULL AND lease_until <= ?",
                (JOB_RUNNING, moment.isoformat()),
            ).fetchall()
            for row in rows:
                # 計画書 14.4: 期限切れは再 queue、上限に達していたら failed で確定。
                # 死んだプロセスを無限に再キューしない。
                terminal = int(row["attempts"] or 0) >= max_attempts
                conn.execute(
                    "UPDATE jobs SET status = ?, next_run_at = ?, lease_until = NULL WHERE job_id = ?",
                    (
                        JOB_FAILED if terminal else JOB_PENDING,
                        None if terminal else moment.isoformat(),
                        row["job_id"],
                    ),
                )
        return [dict(row) for row in rows]

    def schedule_job(self, job_id: str, next_run_at: datetime) -> None:
        """次に起きる時刻を入れ直す（延期）。状態は変えない。"""
        with self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET next_run_at = ? WHERE job_id = ?",
                (next_run_at.isoformat(), job_id),
            )

    def job(self, job_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def jobs(self, owner_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        clauses, params = [], []
        if owner_id:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self._connect()) as conn:
            # pi-lens-ignore: python-sql-injection — where は静的な節の連結で、値は params にバインド
            # nosec B608 — clauses はリテラル節だけを積み、値は params。
            # pi-lens-ignore: python-sql-injection — 同じ理由（where は静的な節のみ）。
            rows = conn.execute(f"SELECT * FROM jobs{where} ORDER BY created_at", params).fetchall()  # nosec B608
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- leases
    def acquire_lease(self, lease_id: str, resource_key: str, owner_id: str, ttl_seconds: float) -> bool:
        """資源を1つだけ握る。既に active があれば False（部分一意索引が正本）。"""
        expires = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
        try:
            with self._tx() as conn:
                generation = conn.execute(
                    "SELECT COALESCE(MAX(generation), -1) + 1 FROM resource_leases WHERE resource_key = ?",
                    (resource_key,),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO resource_leases (lease_id, resource_key, owner_id, generation, status, expires_at) "
                    "VALUES (?, ?, ?, ?, 'active', ?)",
                    (lease_id, resource_key, owner_id, int(generation), expires),
                )
            return True
        except sqlite3.IntegrityError:
            # UNIQUE (resource_key) WHERE status='active' — 誰かが握っている。
            return False

    def release_lease(self, lease_id: str, owner_id: str | None = None) -> bool:
        """active → released。owner_id を渡すと持ち主以外は解放できない。"""
        with self._tx() as conn:
            cursor = conn.execute(
                "UPDATE resource_leases SET status = 'released', released_at = ? "
                "WHERE lease_id = ? AND status = 'active' AND (? IS NULL OR owner_id = ?)",
                (_now_iso(), lease_id, owner_id, owner_id),
            )
            return cursor.rowcount == 1

    def expire_leases(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """期限切れの active を expired にする。返り値は失効させた行（後始末の入力）。"""
        moment = (now or _now()).isoformat()
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM resource_leases WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= ?",
                (moment,),
            ).fetchall()
            if rows:
                conn.executemany(
                    "UPDATE resource_leases SET status = 'expired', released_at = ? WHERE lease_id = ?",
                    [(moment, row["lease_id"]) for row in rows],
                )
        return [dict(row) for row in rows]

    def leases(self, status: str = "active") -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM resource_leases WHERE status = ? ORDER BY expires_at", (status,)
            ).fetchall()
        return [dict(row) for row in rows]


# ------------------------------------------------------------------ 場所と共有
_REGISTRY_LOCK = threading.Lock()
_LEDGERS: dict[str, OrchestratorLedger] = {}


def ledger_path() -> Path:
    """``{DATA_ROOT}/runtime/orchestrator.sqlite``。1プロセス1台帳。"""
    from nous.config.settings import get_settings

    root = get_settings().data_root
    return Path(root) / "runtime" / "orchestrator.sqlite"


def get_ledger(path: str | Path | None = None) -> OrchestratorLedger:
    """プロセス内で1つを使い回す（同じファイルを2つのスキーマ初期化で触らない）。"""
    key = str(path or ledger_path())
    with _REGISTRY_LOCK:
        ledger = _LEDGERS.get(key)
        if ledger is None:
            ledger = OrchestratorLedger(key)
            _LEDGERS[key] = ledger
        return ledger


def reset_ledger_cache() -> None:
    """テスト用。設定を差し替えたら次の get_ledger() に別ファイルを見させる。"""
    with _REGISTRY_LOCK:
        _LEDGERS.clear()


# ------------------------------------------------------------------ helpers
def _now() -> datetime:
    from nous.domain.shared.time_utils import get_now

    return get_now()


def _now_iso() -> str:
    return _now().isoformat()
