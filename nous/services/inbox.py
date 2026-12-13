"""Inbox — 相互通信。``runtime/orchestrator.sqlite`` の ``inbox_messages``（S6-3 / kanban #189）。

持つのは計画書 第6章「相互相談と招集」と 16.3・16.5 の規則だけ。本文の正本は ``body_json``
（私的記憶を自動転記しない）。送信の検査は「自分宛 → 宛先上限 → 同格 task → 宛先実在 → 祖先 → 深さ →
畳み込み → consults_sent」の順で行い、拒否は :class:`InboxRejected`。

送出し（task の起動）はここではやらない。行を書くだけで、``jobs`` を積むのは Orchestrator。
"""

from __future__ import annotations

import json
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    import sqlite3

    from nous.services.orchestrator import OrchestratorLedger

logger = get_logger(__name__)

#: 招集1回の宛先上限（第6章・16.7）。一斉送信の常態化を防ぐ。
MAX_RECIPIENTS = 3
#: 相談の許可世代。起点 depth=0 なので 0・1・2 が通り、depth=3 の書込を拒否（16.7）。
MAX_DEPTH = 3
#: 起床（consult / chat）の1日上限。宛先行数で数える（3人招集=3件。16.7）。
#: 予算は「相談の数」ではなく**相手を起こす回数**の枠なので、chat も同じ枠を食う
#: （数えないと、本文を変えた雑談だけで起床を無限に積める）。列名 consults_sent は
#: 当時のままで据え置く（スキーマ変更は範囲外）。
MAX_CONSULTS_PER_DAY = 20
#: consult の応答期限（16.7）。他の種別は expires_at を持たない。
CONSULT_TTL_SECONDS = 86400.0
#: 同一 (sender, recipient, body_digest) を1行に畳む窓（16.7）。全期間で畳むと正当な再相談まで消える。
DEDUP_WINDOW = 50
#: 配送失敗の上限。3回で failed（16.7 の consult attempts 上限と同じ値）。
MAX_ATTEMPTS = 3
#: poll が行を握る時間。ack されないまま同じ行を何度も返さないための短い lease。
POLL_LEASE_SECONDS = 900.0
#: fail 後の再配送までの間隔（attempts 倍で後ろへずらす）。
RETRY_DELAY_SECONDS = 30.0
#: unreplied が「期限切れ間近」とみなす手前の幅。
UNREPLIED_HORIZON_SECONDS = 3600.0

#: 状態の語彙（16.5）。expired は終状態で、pending には戻さない。
STATUS_PENDING, STATUS_ACKED, STATUS_EXPIRED, STATUS_FAILED = "pending", "acked", "expired", "failed"

#: 送れる種別の語彙（16.3）。同格から出せるのは consult / reply / report だけ。
#: ``follow-up`` は語彙には残すが send() は**誰からも**受け取らない（queue_continuations
#: が SQL で直に積む内部種別）。
KINDS = frozenset({"task", "consult", "reply", "report", "steer", "follow-up", "possess", "chat"})

#: 依頼元の継続行の種別（既存の語彙）。返信を起床対象にしない代わりの「合図」。
FOLLOWUP_KIND = "follow-up"
#: 継続行の本文（返答全文を貼る）の上限文字数。
_CONTINUATION_MAX_CHARS = 4000
#: 継続行の送信者。actor ではないので、reply の宛先縛りも予算も受けない。
FOLLOWUP_SENDER = "system"
#: 受信者を起こす種別（起床の材料）。chat は雑談の声かけ、follow-up は
#: 「相談の返答が揃った」合図（依頼元を1回だけ再開させる）。
#: task を入れないのは ``sender_is_authority=True`` を渡す呼び元がどこにも無いから
#: ——権限を判定する分岐を起床経路にだけ開けて、誰も通らない道を作らない。
WAKE_KINDS = ("consult", "chat", FOLLOWUP_KIND)
#: 起床予算を食う種別。継続行は system 名義の自動生成なので数えない
#: （数えると、招集の数だけで依頼元の起床枠が消える）。
BUDGET_KINDS = ("consult", "chat")

_JST = ZoneInfo("Asia/Tokyo")


def local_date(now: datetime | None = None) -> str:
    """Asia/Tokyo のカレンダー日。aware な値に +9h して日付を跨がない（16.3）。"""
    return _aware(now).astimezone(_JST).strftime("%Y-%m-%d")


def _aware(now: datetime | None) -> datetime:
    """naive は UTC とみなす（台帳側の today_jst と同じ扱い）。"""
    from nous.domain.shared.time_utils import get_now

    current = now or get_now()
    return current.replace(tzinfo=UTC) if current.tzinfo is None else current


def _iso(now: datetime | None) -> str:
    """JST に揃えた ISO 文字列。SQL の文字列比較で時刻順が崩れないようにする。"""
    return _aware(now).astimezone(_JST).isoformat()


def _digest(body: dict[str, Any]) -> str:
    return sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _recipient_exists(name: str) -> bool:
    """宛先が実在の persona か（``persona_dir`` 直下のディレクトリ）。

    区切り・親参照は**判定の前**に弾く。``Path(persona_dir) / "/"`` は persona_dir を
    捨てて必ず実在になるので、ディレクトリ走査の入口にしない。

    ``AppContextRegistry.all_personas()`` は application 層で、こちらは services 層。
    参照を逆流させないためディスクを直に見る（``get_settings`` の遅延 import は既存流儀）。
    """
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return False
    from nous.config.settings import get_settings

    return (Path(get_settings().persona_dir) / name).is_dir()


class InboxRejected(RuntimeError):  # noqa: N818 — 名前は計画書 第6章の語（Rejected で確定）
    """送信の前提を満たさない。理由は日本語で持ち、呼び元は本文を直して送り直す。"""


class InboxService:
    """``inbox_messages`` の薄い口。台帳（``OrchestratorLedger``）と同じ DB を共有する。"""

    def __init__(self, ledger: OrchestratorLedger | None = None) -> None:
        # 省略時はプロセスの台帳（get_ledger）を見る。HTTP の口は台帳を組み立てない。
        if ledger is None:
            from nous.services.orchestrator import get_ledger

            ledger = get_ledger()
        self.ledger = ledger

    # ---------------------------------------------------------------- 送信
    def send(
        self,
        sender_id: str,
        recipient_ids: list[str],
        kind: str,
        body: dict[str, Any],
        *,
        correlation_id: str | None = None,
        in_reply_to: str | None = None,
        parent_message_id: str | None = None,
        ttl_seconds: float | None = None,
        idempotency_key: str | None = None,
        sender_is_authority: bool = False,
        now: datetime | None = None,
    ) -> list[str]:
        """宛先ごとに1行を書き、``message_id`` を宛先順で返す。

        畳まれた行・冪等な再送は既存の ``message_id`` を返す（新規行を作らない）。

        ``task`` は権限ある送信元だけが積める。``follow-up`` は**誰も**積めない——
        依頼元を起こす合図は queue_continuations だけが作る。ここに口を開けると、
        権限を持つ呼び元（HTTP の口は常に sender_is_authority=True）が起床予算を通らずに
        起床行を作れる。
        """
        moment = _aware(now)
        # 重複宛先は1つに畳む（宛先上限は人数で数える）。
        recipients = list(dict.fromkeys(recipient_ids))
        if not recipients:
            raise InboxRejected("宛先が空")
        if sender_id in recipients:
            raise InboxRejected(f"自分自身へは送れない: {sender_id}")
        if len(recipients) > MAX_RECIPIENTS:
            raise InboxRejected(f"宛先は最大{MAX_RECIPIENTS}件（{len(recipients)}件）")
        if kind not in KINDS:
            raise InboxRejected(f"未知の種別: {kind}")
        if kind == "task" and not sender_is_authority:
            raise InboxRejected("task は人間・親・Orchestrator だけが発行できる")
        if kind == FOLLOWUP_KIND:
            # 継続行は system が queue_continuations で積むもの。sender_is_authority で
            # 分岐させない——HTTP の口は常に authority なので、分岐を残すと
            # BUDGET_KINDS を通らない起床行を投稿だけで作れる（REVIEW 指摘）。
            raise InboxRejected("follow-up は system（queue_continuations）だけが積める")

        # 宛先は実在の persona だけ。一過性のセッションIDを積むと、配達で必ず
        # PersonaNotFound になって台帳に滞留する（入口で断る）。reply は宛先が
        # 元の送信者（人間やセッション）に戻る経路なので、実在判定の対象外。
        if kind != "reply":
            for recipient in recipients:
                if not _recipient_exists(recipient):
                    raise InboxRejected(f"宛先の persona が実在しない: {recipient}")

        seed = idempotency_key or uuid.uuid4().hex
        body_json = json.dumps(body, sort_keys=True, ensure_ascii=False)
        digest = _digest(body)
        created = _iso(moment)
        day = local_date(moment)
        expires = (
            _iso(moment + timedelta(seconds=CONSULT_TTL_SECONDS if ttl_seconds is None else ttl_seconds))
            if kind == "consult"
            else None
        )

        ids: list[str] = []
        depth = 0
        with self.ledger._tx() as conn:
            parent = self._fetch(conn, in_reply_to)
            if in_reply_to and parent is None:
                raise InboxRejected(f"返信先のメッセージが無い: {in_reply_to}")

            recruited = self._recruited(conn, parent)
            if parent is not None:
                if kind == "consult":
                    self._reject_ancestors(conn, parent, recipients, recruited)
                elif kind == "reply":
                    # 祖先判定を consult に限った代わりに、返信の宛先を型で縛る。
                    # reply を装って祖先へリレーする経路を作らせないため。
                    stranger = [r for r in recipients if r != str(parent["sender_id"])]
                    if stranger:
                        raise InboxRejected(
                            f"reply は親の送信元にだけ返せる（親={parent['sender_id']}）: {', '.join(stranger)}"
                        )

            # 連鎖の引き継ぎ（計画書 第6章）: 返信は**親の相関を継ぐ**。
            # 継がないと、1つの相談が返信のたびに別スレッドへ割れて木にならない（実測で踏んだ）。
            # 親が解決できたら**親の相関が正**。引数で上書きさせると、自分が直した
            # 「返信が別スレッドへ割れる」バグをパラメタで再開できてしまう。
            if parent is not None:
                parent_correlation = str(parent["correlation_id"])
                if correlation_id and correlation_id != parent_correlation:
                    raise InboxRejected(f"相関が親と違う（親={parent_correlation[:8]} 引数={correlation_id[:8]}）")
                correlation = parent_correlation
            else:
                correlation = correlation_id or uuid.uuid4().hex

            depth = self._depth(parent, kind, recipients, recruited)
            # 拒否は consult だけ（16.7）。reply/report にも掛けると、相談に追い質が
            # 1回入っただけで会話スレッドが4発目で死ぬ（実測で踏んだ）。
            if kind == "consult" and depth >= MAX_DEPTH:
                raise InboxRejected(f"深さ{depth}の consult は拒否（起点0から{MAX_DEPTH - 1}世代まで）")

            # 冪等鍵は受信者行ごとに発行する（1鍵で複数宛先を書くと2行目が UNIQUE 違反になる）。
            fresh: list[tuple[str, str]] = []
            for recipient in recipients:
                key = f"{seed}:{recipient}"
                existing = conn.execute(
                    "SELECT message_id FROM inbox_messages WHERE sender_id = ? AND idempotency_key = ?",
                    (sender_id, key),
                ).fetchone()
                if existing is not None:
                    ids.append(existing["message_id"])
                    continue
                folded = self._folded(conn, sender_id, recipient, digest)
                if folded is not None:
                    ids.append(folded)
                    continue
                fresh.append((recipient, key))

            # 予算は「起こす回数」の枠。chat を数えないと、本文を変えた雑談だけで
            # 相手の1日の起床を使い切れてしまう。
            wakeups = len(fresh) if kind in BUDGET_KINDS else 0
            if wakeups:
                used_row = conn.execute(
                    "SELECT consults_sent FROM agent_usage WHERE agent_id = ? AND local_date = ?",
                    (sender_id, day),
                ).fetchone()
                used = int(used_row["consults_sent"]) if used_row is not None else 0
                if used + wakeups > MAX_CONSULTS_PER_DAY:
                    raise InboxRejected(
                        f"起床（consult/chat）の1日上限 {MAX_CONSULTS_PER_DAY} を超える（使用 {used}、今回 {wakeups}）"
                    )

            lineage = parent_message_id or (parent["message_id"] if parent is not None else None)
            for recipient, key in fresh:
                message_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO inbox_messages (message_id, sender_id, recipient_id, kind, in_reply_to, "
                    "parent_message_id, depth, body_json, body_digest, idempotency_key, correlation_id, "
                    "status, attempts, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                    (
                        message_id,
                        sender_id,
                        recipient,
                        kind,
                        in_reply_to,
                        lineage,
                        depth,
                        body_json,
                        digest,
                        key,
                        correlation,
                        STATUS_PENDING,
                        created,
                        expires,
                    ),
                )
                ids.append(message_id)
            if wakeups:
                conn.execute(
                    "INSERT INTO agent_usage (agent_id, local_date, consults_sent) VALUES (?, ?, ?) "
                    "ON CONFLICT(agent_id, local_date) DO UPDATE SET "
                    "consults_sent = consults_sent + excluded.consults_sent",
                    (sender_id, day, wakeups),
                )

        if fresh:
            logger.debug("inbox 送信 sender=%s kind=%s 行数=%d depth=%d", sender_id, kind, len(fresh), depth)
        return ids

    # ---------------------------------------------------------------- 受信
    def poll(self, recipient_id: str, limit: int = 20, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """未読の pending を古い順に取り、短い lease を握る（ack は呼び出し側の責務）。

        lease を握るので、ack されないまま同じ行を何度も返して相手のターンを止めない。
        """
        moment = _aware(now)
        moment_iso = _iso(moment)
        lease = _iso(moment + timedelta(seconds=POLL_LEASE_SECONDS))
        with self.ledger._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM inbox_messages WHERE recipient_id = ? AND status = ? "
                "AND (available_at IS NULL OR available_at <= ?) "
                "AND (lease_until IS NULL OR lease_until <= ?) "
                "ORDER BY created_at, rowid LIMIT ?",
                (recipient_id, STATUS_PENDING, moment_iso, moment_iso, limit),
            ).fetchall()
            if rows:
                conn.executemany(
                    "UPDATE inbox_messages SET lease_until = ? WHERE message_id = ?",
                    [(lease, row["message_id"]) for row in rows],
                )
        return [dict(row) for row in rows]

    def peek(self, recipient_id: str, limit: int = 20, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """未読の pending を**lease を取らずに**読む（画面表示用）。

        ``poll`` は行を握るので、観測口から呼ぶと画面を開いただけで相手の行が
        ``POLL_LEASE_SECONDS`` のあいだ配送されなくなる。読むだけの口はこちらを使う。
        """
        moment_iso = _iso(_aware(now))
        with closing(self.ledger._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM inbox_messages WHERE recipient_id = ? AND status = ? "
                "AND (available_at IS NULL OR available_at <= ?) "
                "ORDER BY created_at, rowid LIMIT ?",
                (recipient_id, STATUS_PENDING, moment_iso, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def pending_wakeups(self, limit: int = 50) -> list[dict[str, Any]]:
        """未処理の起床材料（``WAKE_KINDS`` = consult / chat）。Scheduler が宛先ごとにジョブを積む。

        ``poll`` と違い **lease を取らない**。起床ジョブを積むだけで、実際に
        読むのは起きたセッション自身（同じ行を二重に握らせない）。
        """
        placeholders = ", ".join("?" * len(WAKE_KINDS))
        with closing(self.ledger._connect()) as conn:
            rows = conn.execute(
                # placeholders は定数タプル WAKE_KINDS の長さだけ。値は全て param で束縛。
                f"SELECT * FROM inbox_messages WHERE kind IN ({placeholders}) AND status = ? "  # nosec B608
                "ORDER BY created_at, rowid LIMIT ?",
                (*WAKE_KINDS, STATUS_PENDING, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def queue_continuations(self, limit: int = 50, *, now: datetime | None = None) -> list[str]:
        """返答が揃った相関の依頼元へ、継続行を1回だけ積む（``FOLLOWUP_KIND``）。

        reply を起床対象にすると、依頼元が起きてまた返信する自動返信ループになる。
        そこで起床の理由を「返信が来た」ではなく「その相談が全部終わった」に変える。
        pending の consult が1つでも残っていれば積まない（早期完了を起こさない）。
        二重起動の防止は ``UNIQUE (sender_id, idempotency_key)`` が担う。
        """
        created = _iso(_aware(now))
        queued: list[str] = []
        with self.ledger._tx() as conn:
            rows = conn.execute(
                "SELECT r.correlation_id AS correlation_id, "
                # 依頼元は**根 consult（in_reply_to IS NULL）の送信者**。相関内の sender を
                # MIN で選ぶと、herta -> aya の相談に aya が in_reply_to 付きで第三者へ
                # 再相談しただけで sender が {herta, aya} になり、aya に返って herta に届かない。
                # 根が複数ある異常時は created_at, rowid の先頭（最初に積まれた根）を採る。
                "(SELECT root.sender_id FROM inbox_messages root "
                "WHERE root.correlation_id = r.correlation_id AND root.kind = 'consult' "
                "AND root.in_reply_to IS NULL "
                "ORDER BY root.created_at, root.rowid LIMIT 1) AS requester, "
                "MIN(r.depth) AS depth, "
                "(SELECT COUNT(*) FROM inbox_messages x WHERE x.correlation_id = r.correlation_id "
                "AND x.kind = 'reply') AS replies "
                "FROM inbox_messages r WHERE r.kind = 'consult' "
                "AND NOT EXISTS (SELECT 1 FROM inbox_messages p WHERE p.correlation_id = r.correlation_id "
                "AND p.kind = 'consult' AND p.status = :pending) "
                "AND NOT EXISTS (SELECT 1 FROM inbox_messages f WHERE f.correlation_id = r.correlation_id "
                "AND f.kind = :followup) "
                "GROUP BY r.correlation_id ORDER BY MIN(r.created_at), MIN(r.rowid) LIMIT :limit",
                {"pending": STATUS_PENDING, "followup": FOLLOWUP_KIND, "limit": limit},
            ).fetchall()
            for row in rows:
                if row["requester"] is None:
                    # 根の consult が無い相関（chat 起点など）は依頼元が決まらない。
                    # MIN(sender_id) で埋めると宛先が実装依存で動くので、積まない。
                    continue
                correlation = str(row["correlation_id"])
                body = {"text": self._continuation_text(conn, correlation, int(row["replies"]))}
                message_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT OR IGNORE INTO inbox_messages (message_id, sender_id, recipient_id, kind, "
                    "in_reply_to, parent_message_id, depth, body_json, body_digest, idempotency_key, "
                    "correlation_id, status, attempts, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, 0, ?, NULL)",
                    (
                        message_id,
                        FOLLOWUP_SENDER,
                        str(row["requester"]),
                        FOLLOWUP_KIND,
                        int(row["depth"]),
                        json.dumps(body, sort_keys=True, ensure_ascii=False),
                        _digest(body),
                        f"{FOLLOWUP_KIND}:{correlation}",
                        correlation,
                        STATUS_PENDING,
                        created,
                    ),
                )
                queued.append(message_id)
        return queued

    @staticmethod
    def _continuation_text(conn: Any, correlation: str, replies: int) -> str:
        """継続行の本文。**返答の本文を入れる**。

        件数だけだと、起きた依頼元は返答を読む口（inbox poll）を持たない前提で
        統合できず、「揃った」と言われただけで何も統合しない。
        """
        rows = conn.execute(
            "SELECT sender_id, body_json FROM inbox_messages WHERE correlation_id = ? "
            "AND kind = 'reply' ORDER BY created_at, rowid",
            (correlation,),
        ).fetchall()
        lines = [f"相談 {correlation[:8]} に返答が {replies} 件揃った。"]
        for reply in rows:
            try:
                decoded = json.loads(reply["body_json"])
            except (TypeError, ValueError):
                continue
            text = str(decoded.get("text") or "").strip() if isinstance(decoded, dict) else ""
            if text:
                lines.append(f"- {reply['sender_id']}: {text}")
        # ターン全文が入るので、プロンプトを食い潰さないよう上限を切る。
        return "\n".join(lines)[:_CONTINUATION_MAX_CHARS]

    def recent_threads(self, limit: int = 50) -> list[list[dict[str, Any]]]:
        """新しい相関から順に、相関単位でまとめて返す（タイムラインの入口）。"""
        with closing(self.ledger._connect()) as conn:
            ids = conn.execute(
                "SELECT correlation_id, MAX(created_at) AS last FROM inbox_messages "
                "GROUP BY correlation_id ORDER BY last DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self.thread(str(row["correlation_id"])) for row in ids]

    def ack(self, message_id: str, *, recipient: str | None = None) -> bool:
        """pending → acked。既に acked（または終状態）なら False。

        ``recipient`` を渡すと**受信者本人でなければ ack できない**（16.3）。絞らないと、
        thread で知った他人宛の message_id を ack して配信を消せる（REVIEW 指摘 #7）。
        """
        with self.ledger._tx() as conn:
            if recipient is None:
                cursor = conn.execute(
                    "UPDATE inbox_messages SET status = ?, lease_until = NULL WHERE message_id = ? AND status = ?",
                    (STATUS_ACKED, message_id, STATUS_PENDING),
                )
            else:
                cursor = conn.execute(
                    "UPDATE inbox_messages SET status = ?, lease_until = NULL "
                    "WHERE message_id = ? AND status = ? AND recipient_id = ?",
                    (STATUS_ACKED, message_id, STATUS_PENDING, recipient),
                )
            return cursor.rowcount == 1

    def expire(self, now: datetime | None = None) -> list[str]:
        """TTL を過ぎた未終了 consult を expired で確定させる（pending に戻さない。16.5）。"""
        with self.ledger._tx() as conn:
            rows = conn.execute(
                "SELECT message_id FROM inbox_messages WHERE kind = 'consult' AND status = ? "
                "AND expires_at IS NOT NULL AND expires_at <= ?",
                (STATUS_PENDING, _iso(now)),
            ).fetchall()
            ids = [row["message_id"] for row in rows]
            if ids:
                conn.executemany(
                    "UPDATE inbox_messages SET status = ?, lease_until = NULL WHERE message_id = ?",
                    [(STATUS_EXPIRED, message_id) for message_id in ids],
                )
        return ids

    def fail(self, message_id: str, *, now: datetime | None = None) -> bool:
        """配送失敗を1つ数える。上限未満は pending に戻して後ろへずらし、上限で failed。"""
        moment = _aware(now)
        with self.ledger._tx() as conn:
            row = conn.execute(
                "SELECT attempts FROM inbox_messages WHERE message_id = ? AND status = ?",
                (message_id, STATUS_PENDING),
            ).fetchone()
            if row is None:
                return False
            attempts = int(row["attempts"]) + 1
            if attempts >= MAX_ATTEMPTS:
                conn.execute(
                    "UPDATE inbox_messages SET attempts = ?, status = ?, lease_until = NULL WHERE message_id = ?",
                    (attempts, STATUS_FAILED, message_id),
                )
            else:
                available = _iso(moment + timedelta(seconds=RETRY_DELAY_SECONDS * attempts))
                conn.execute(
                    "UPDATE inbox_messages SET attempts = ?, status = ?, available_at = ?, lease_until = NULL "
                    "WHERE message_id = ?",
                    (attempts, STATUS_PENDING, available, message_id),
                )
        return True

    def fail_now(self, message_id: str) -> bool:
        """再試行しても届かない行を即 failed で閉じる（宛先の削除など、待っても直らない失敗）。

        ``fail`` は配送失敗を1つ数えて pending に戻すので、宛先が消えた行をそれで
        閉じると ``_drain_inbox`` が毎巡回でジョブを積み直し続ける。attempts は上限で埋める。
        """
        with self.ledger._tx() as conn:
            cursor = conn.execute(
                "UPDATE inbox_messages SET status = ?, attempts = ?, lease_until = NULL "
                "WHERE message_id = ? AND status = ?",
                (STATUS_FAILED, MAX_ATTEMPTS, message_id, STATUS_PENDING),
            )
            return cursor.rowcount > 0

    def thread(self, correlation_id: str, *, viewer: str | None = None) -> list[dict[str, Any]]:
        """相関単位の木を古い順で。``parent_message_id`` を含むので UI がツリーを組める。

        ``viewer`` を渡すと、その actor が **送った行と宛てられた行だけ** に絞る（16.3
        「読めるのは sender / recipient / 管理 UI」）。絞らないと、A が B・C を招集した
        相関で B が C の返答本文まで読める（REVIEW 指摘 #7）。管理 UI は ``viewer=None``
        で全景を見る。
        """
        with closing(self.ledger._connect()) as conn:
            if viewer is None:
                rows = conn.execute(
                    "SELECT * FROM inbox_messages WHERE correlation_id = ? ORDER BY created_at, rowid",
                    (correlation_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM inbox_messages WHERE correlation_id = ? "
                    "AND (sender_id = ? OR recipient_id = ?) ORDER BY created_at, rowid",
                    (correlation_id, viewer, viewer),
                ).fetchall()
        return [dict(row) for row in rows]

    def unreplied(self, now: datetime | None = None, *, sender_id: str | None = None) -> list[dict[str, Any]]:
        """期限切れ間近（既定1時間以内）の未回答 consult。依頼元が返答待ちで止まらないために見る。

        ``sender_id`` を渡すと自分の送った行だけに絞る（依頼元のレーダーなので、
        他人が誰に何を相談したかは見せない。16.3 の受信境界）。
        """
        horizon = _iso(_aware(now) + timedelta(seconds=UNREPLIED_HORIZON_SECONDS))
        with closing(self.ledger._connect()) as conn:
            if sender_id is None:
                rows = conn.execute(
                    "SELECT * FROM inbox_messages WHERE kind = 'consult' AND status = ? "
                    "AND expires_at IS NOT NULL AND expires_at <= ? ORDER BY expires_at",
                    (STATUS_PENDING, horizon),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM inbox_messages WHERE kind = 'consult' AND status = ? "
                    "AND expires_at IS NOT NULL AND expires_at <= ? AND sender_id = ? ORDER BY expires_at",
                    (STATUS_PENDING, horizon, sender_id),
                ).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _fetch(conn: sqlite3.Connection, message_id: str | None) -> sqlite3.Row | None:
        if not message_id:
            return None
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM inbox_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
        return row

    @staticmethod
    def _depth(parent: sqlite3.Row | None, kind: str, recipients: list[str], recruited: set[str]) -> int:
        """新しい行の深さを決める（計画書 第6章・16.3）。

        - 起点（親なし）は 0
        - **追問**（未終了 consult への追加発話）は増やさず親と同値
        - それ以外（返答・報告・新しい相手への相談）は親 depth+1

        追問と言えるのは **宛先が親の対か、根から招集済みの参加者** のときだけ。
        「親が未終了の consult なら据え置き」だけでは、A→B の未終了相談に対して
        B が C へ新規 consult を送るだけで depth 0 を継承でき、**純 consult の
        リレーが永久に depth 0 で伸びる**（実測で確認）。新規宛先は必ず次の世代。
        """
        if parent is None:
            return 0
        same_thread = {str(parent["sender_id"]), str(parent["recipient_id"])}
        chasing = (
            kind == "consult"
            and parent["kind"] == "consult"
            and parent["status"] == STATUS_PENDING
            and all(recipient in same_thread or recipient in recruited for recipient in recipients)
        )
        if chasing:
            return int(parent["depth"])
        return int(parent["depth"]) + 1

    def _recruited(self, conn: sqlite3.Connection, parent: sqlite3.Row | None) -> set[str]:
        """根（``in_reply_to IS NULL``）から招集済みの参加者。同一相関の追問で許される集合。"""
        if parent is None:
            return set()
        return {
            str(row["recipient_id"])
            for row in conn.execute(
                "SELECT DISTINCT recipient_id FROM inbox_messages WHERE correlation_id = ? AND in_reply_to IS NULL",
                (parent["correlation_id"],),
            ).fetchall()
        }

    def _reject_ancestors(
        self,
        conn: sqlite3.Connection,
        parent: sqlite3.Row,
        recipients: list[str],
        recruited: set[str],
    ) -> None:
        """依頼元の連鎖（祖先）へのお返しを拒否する。根から招集済みの参加者への追問は通す。

        祖先は ``in_reply_to`` より**上**の送信者だけを見る（直接の返信先に返すのは正常）。
        """
        ancestors: set[str] = set()
        cursor = self._fetch(conn, parent["parent_message_id"])
        while cursor is not None and len(ancestors) < 1000:
            ancestors.add(str(cursor["sender_id"]))
            cursor = self._fetch(conn, cursor["parent_message_id"])
        if not ancestors:
            return
        blocked = [recipient for recipient in recipients if recipient in ancestors and recipient not in recruited]
        if blocked:
            raise InboxRejected(f"依頼元の連鎖（祖先）には送れない: {', '.join(blocked)}")

    @staticmethod
    def _folded(conn: sqlite3.Connection, sender_id: str, recipient_id: str, digest: str) -> str | None:
        """直近 ``DEDUP_WINDOW`` 行の窓に同一本文の**未処理**行があれば、その id を返す。

        ``status = 'pending'`` に絞るのは必須（実測で踏んだ）。expired/acked の行に
        畳むと、TTL で失敗した相談を同じ本文で再送したときに新行が作られず、
        「成功」の返事とともに宛先へ永遠に届かない — 計画書 16.5 が再招集の正規
        経路として定めた操作そのものが黙って消える。
        """
        rows = conn.execute(
            "SELECT message_id, body_digest FROM inbox_messages "
            "WHERE sender_id = ? AND recipient_id = ? AND status = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (sender_id, recipient_id, STATUS_PENDING, DEDUP_WINDOW),
        ).fetchall()
        return next((row["message_id"] for row in rows if row["body_digest"] == digest), None)
