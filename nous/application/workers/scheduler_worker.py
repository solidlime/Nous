"""Scheduler — 自律起床と予算上限（計画書 5章・フェーズ3、kanban #188）。

棲み分け（**二重起動しないための線引き**）:

| Worker | 何を決めるか | 自前の時計 |
| --- | --- | --- |
| ``ProspectiveWorker`` | 期限の近い約束を照合して監査ログに残す | 持つ（変更しない） |
| ``ProactiveWorker`` | idle な persona が「今話すか」を LLM に1回聞く | 持つ（変更しない） |
| ``ActivityWorker`` | 起こされた時に「何をするか」を1つ決めて実行 | **Scheduler 有効時は持たない** |
| ``SchedulerWorker``（ここ） | **誰を・いつ・何のために起こすか**と**財布** | 持つ（唯一の時計） |

つまり Scheduler は判断をしない。判断は起こされた側がやる。Scheduler が持つのは
起床の予定表と予算だけ —— これが無いと ``activity_daily_limit`` が persona ごとの
自己申告になり、請求の暴走を止める主体が居なくなる（計画書 5章の上限）。

Scheduler 有効時（``NOUS_WORKERS__SCHEDULER_ENABLED=true``）は main.py が
``ActivityWorker.start()`` を呼ばない。ActivityWorker は ``run_persona`` を
ハンドラとして Scheduler から駆動されるだけになる。時計が1つなので二重に走らない。

予算が尽きた時の振る舞い: ジョブは ``pending`` に戻して ``next_run_at`` を翌日へ送る。
捨てると日付が変わっても二度と起きない。起床回数も同じ扱い。

並行性: ``run_cycle`` は単一スレッド前提（常駐 Scheduler は1本）。``/api/orchestrator/tick``
を常駐と並走させると ``check_budget`` と ``record_usage`` の間で TOCTOU があり、
上限を ±1 超えうる。実害は「1回多く起きる」なので許容する。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from nous.application.workers.autonomy import quiet_reason, restrict_wakeup_owners
from nous.domain.shared.errors import PersonaNotFoundError
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.logging.structured import get_logger
from nous.services.orchestrator import (
    DEFAULT_DAILY_TOKENS,
    DEFAULT_DAILY_WAKEUPS,
    JOB_DONE,
    JOB_FAILED,
    JOB_PENDING,
    LOOP_MAX_RUNS,
    LOOP_WINDOW_SECONDS,
    MAX_ATTEMPTS,
    BudgetExceededError,
    OrchestratorLedger,
    get_ledger,
    today_jst,
)

if TYPE_CHECKING:
    from datetime import datetime

logger = get_logger(__name__)

#: Scheduler が回すジョブ種別。``activity`` は ActivityWorker の担当（ハンドラで渡す）。
OWN_KINDS = frozenset({"wakeup", "activity"})

#: 設定 allow-list を適用する種別（自己起床だけ）。inbox の相談配達と dev の人間の依頼は
#: 対象外——ここで閉じると依頼が黙って消える。
POLICY_KINDS = OWN_KINDS

DEFAULT_INTERVAL_SECONDS = 60

#: Inbox の相談配達ジョブ。周期（``recur``）を張らないので1回で閉じる。
#: 予算切れでも DONE にせず翌日へ送る（job_id に日付が入らず、閉じると二度と積まれない）。
INBOX_JOB_KIND = "inbox"

#: 開発ワーカーの依頼ジョブ。**人間が明示的に積んだ仕事**なので、自発活動の設定
#: （``autonomy_enabled``）にも静穏時間にも従わせない。従わせると、依頼したのに
#: 永久に走らない（自律が無効な persona では実際にそうなっていた）。
DEV_JOB_KIND = "dev"


#: ジョブの実行内容。``(job) -> 結果`` の同期関数。例外は失敗として台帳に残す。
Handler = Callable[[dict[str, Any]], Any]


class QuietHoursError(RuntimeError):
    """今回は起こさなかった（失敗ではなく一過性）。run_cycle が pending に戻し、
    ``_defer`` ではなく ``_period_of(kind)`` の間隔で次の巡回に再試行する。

    静穏時間だけでなく「ユーザーターン中」「設定未読」「返信失敗」にも使う。名前は
    静穏時間由来だが、意味は「失敗ではなく後回し」。
    """


class OwnerUnavailableError(RuntimeError):
    """owner の persona が存在しない（または削除中）。後回しではなく失敗で閉じる。

    QuietHoursError に潰すと翌巡回へ送り直され、persona が永遠に見つからなくても
    無限に defer される（ループガードは handler 実行回数ベースなので trip しない）。
    """


class SchedulerWorker:
    """台帳のジョブを見て、期限の来たものを予算の範囲で起こす。"""

    def __init__(
        self,
        ledger: OrchestratorLedger | None = None,
        *,
        daily_tokens: int | None = None,
        daily_wakeups: int | None = None,
    ) -> None:
        self._ledger = ledger
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._daily_tokens = daily_tokens
        self._daily_wakeups = daily_wakeups
        self._handlers: dict[str, Handler] = {}
        #: kind → 次に起こすまでの間隔。**これが「指定頻度で起床」の実体**。
        self._periods: dict[str, timedelta] = {}
        #: 毎巡回の前に呼ぶ（新しく作られた persona のジョブを積むため）。
        self._cycle_hooks: list[Callable[[], Any]] = []
        #: 外部（既存 worker）が実行する kind。ここに居る kind のジョブは起こさない。
        self._external_owners: dict[str, str] = {}
        #: owner 単位の許可関数。False のジョブは予算も再武装もせずに閉じる。
        self._owner_policy: Callable[[str], bool] | None = None
        #: owner policy を適用する kind（自己起床のみ。inbox / dev は対象外）。
        self._policy_kinds: frozenset[str] = POLICY_KINDS
        #: 起きた記録（テストと観測用。正本は台帳）。
        self.woken: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ 構成
    def on(self, kind: str, handler: Handler) -> None:
        """``kind`` のジョブを ``handler`` で実行する。"""
        self._handlers[kind] = handler

    def on_cycle(self, hook: Callable[[], Any]) -> None:
        """巡回のたびに ``hook`` を呼ぶ（persona は起動後に増えるので差分登録が要る）。"""
        self._cycle_hooks.append(hook)

    def recur(self, kind: str, period: timedelta) -> None:
        """``kind`` を1回終えるたびに ``period`` 後へ再武装する。"""
        self._periods[kind] = period

    def set_external_owner(self, kind: str, owner: str) -> None:
        """``kind`` は外部 worker が回すと宣言する（二重起動の防止）。"""
        self._external_owners[kind] = owner

    def set_owner_policy(self, allowed: Callable[[str], bool], kinds: frozenset[str] = POLICY_KINDS) -> None:
        """owner 単位の起床許可を差し込む（設定の allow-list）。

        登録時の絞り込みだけでは足りない——登録より前に積まれたジョブは台帳に
        残っていて、claim も予算消費も再武装もされる（register は INSERT OR IGNORE）。

        ``kinds`` で自己起床の種別だけに限る。inbox（他人からの相談）と dev
        （人間の依頼）を DONE で閉じると依頼が黙って消える。
        """
        self._owner_policy = allowed
        self._policy_kinds = kinds

    @property
    def ledger(self) -> OrchestratorLedger:
        if self._ledger is None:
            self._ledger = get_ledger()
        return self._ledger

    def _interval(self) -> float:
        """1 tick の間隔（秒）。設定を毎サイクル読み直す（hot reload を次サイクルに効かせる）。"""
        from nous.config.settings import get_settings

        raw = getattr(get_settings().workers, "scheduler_interval_seconds", DEFAULT_INTERVAL_SECONDS)
        try:
            return float(raw)
        except (TypeError, ValueError):
            return float(DEFAULT_INTERVAL_SECONDS)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="scheduler-worker")
        self._thread.start()
        logger.info("SchedulerWorker started (interval=%ss)", self._interval())

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        logger.info("SchedulerWorker stopped")

    def _run(self) -> None:
        while not self._stop_event.wait(self._interval()):
            try:
                self.run_cycle()
            except Exception:
                logger.exception("SchedulerWorker cycle failed")

    # ------------------------------------------------------------------ 1サイクル
    def run_cycle(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """期限の来たジョブを1巡する。返り値は触ったジョブ（テスト用）。"""
        moment = now or get_now()
        # 期限切れ lease を先に落とす。ここが遅れると次の起床が「誰かが握っている」で
        # 永久に空振りする（shared_sandbox と同じ規則）。
        for row in self.ledger.expire_leases(moment):
            logger.warning("scheduler: lease expired resource=%s owner=%s", row["resource_key"], row["owner_id"])
        # claim したまま死んだプロセスのジョブを戻す。無いとその persona は二度と起きない。
        for row in self.ledger.reap_stale_jobs(now=moment):
            logger.warning("scheduler: reclaimed stale job=%s owner=%s", row["job_id"], row["owner_id"])

        for hook in self._cycle_hooks:
            try:
                hook()
            except Exception:
                logger.exception("scheduler: cycle hook failed")

        touched: list[dict[str, Any]] = []
        for job in self.ledger.due_jobs(moment):
            kind = str(job["kind"])
            if kind in self._external_owners:
                continue  # 既存 worker の担当。ここで起こすと二重に走る
            handler = self._handlers.get(kind)
            if handler is None:
                logger.info(
                    "scheduler: no handler for kind=%r (job=%s) — skipping without consuming budget",
                    kind,
                    job["job_id"],
                )
                continue
            if (
                self._owner_policy is not None
                and kind in self._policy_kinds
                and not self._owner_policy(str(job["owner_id"]))
            ):
                # 対象外 owner。claim も予算消費もせずに閉じる（周期ジョブでも再武装しない）。
                self.ledger.finish_job(job["job_id"], JOB_DONE, result_ref="skipped:not_in_wakeup_personas")
                touched.append(
                    {
                        "job_id": job["job_id"],
                        "status": "skipped",
                        "reason": "not_in_wakeup_personas",
                        "owner": job["owner_id"],
                    }
                )
                continue
            if not self.ledger.claim_job(job["job_id"]):
                continue  # 他者が先に掴んだ

            # 同じ kind が短時間に何度も走っているなら、周期設定か再武装の誤り。
            # 走らせずに failed で止める——走らせると予算だけが消える（S6-8）。
            runs = self.ledger.recent_runs(kind, LOOP_WINDOW_SECONDS, moment)
            if runs >= LOOP_MAX_RUNS:
                logger.error(
                    "scheduler: kind=%r ran %s times in %ss — stopping job=%s (loop guard)",
                    kind,
                    runs,
                    int(LOOP_WINDOW_SECONDS),
                    job["job_id"],
                )
                self.ledger.finish_job(job["job_id"], JOB_FAILED, result_ref=f"loop:{runs}")
                touched.append({"job_id": job["job_id"], "status": "failed", "reason": f"loop:{runs}"})
                continue

            try:
                self.ledger.check_budget(
                    str(job["owner_id"]),
                    daily_tokens=self._daily_tokens or DEFAULT_DAILY_TOKENS,
                    daily_wakeups=self._daily_wakeups or DEFAULT_DAILY_WAKEUPS,
                )
                # inbox の配達は自律設定に従わせない。宛先が自分の意志で
                # 起きた回数と、他人からの相談を1件届けることは別の話。
                # dev は人間の依頼なので起こしてよいかの判定を丸ごと飛ばす（上の定数の説明）。
                if kind != DEV_JOB_KIND:
                    self._assert_awake(str(job["owner_id"]), moment, respect_autonomy=kind != INBOX_JOB_KIND)
                result = handler(job)
            except BudgetExceededError as exc:
                # 予算切れ。その日は諦めて done で閉じる。翌日は on_cycle が
                # job_id に日付を含む新しいジョブを積むので、ここで翌日送りに
                # する必要は無い。送ると旧ジョブが新しい日の分と起床を奪い合い、
                # jobs 表が1日1行/人ずつ永久に増える（実測で踏んだ）。
                #
                # ただし inbox だけは例外。job_id に日付が入らないので、DONE で
                # 閉じると ``_drain_inbox`` の INSERT OR IGNORE が既存行に当たり、
                # その相談は二度と起こされない。翌日へ送って落とさない。
                # dev も落とさない。job_id は依頼ごとに一意で、DONE にすると依頼が
                # 黙って消える（人間は「走った」と思ったまま待ち続ける）。
                if kind in (INBOX_JOB_KIND, DEV_JOB_KIND):
                    self._defer(job, moment, exc)
                    touched.append({"job_id": job["job_id"], "status": "deferred", "reason": str(exc)})
                    continue
                logger.warning("scheduler: budget exceeded owner=%s (%s) — closed for today", job["owner_id"], exc)
                self.ledger.finish_job(job["job_id"], JOB_DONE, result_ref="budget")
                touched.append({"job_id": job["job_id"], "status": "deferred", "reason": str(exc)})
                continue
            except OwnerUnavailableError as exc:
                # owner が消えている。pending に戻すと毎巡回 defer され続ける（実測で踏んだ）。
                # 起こす相手が居ないので、失敗で閉じる。persona が戻れば on_cycle が積み直す。
                logger.warning(
                    "scheduler: owner unavailable owner=%s (%s) — closing job=%s",
                    job["owner_id"],
                    exc,
                    job["job_id"],
                )
                self.ledger.finish_job(job["job_id"], JOB_FAILED, result_ref=f"owner-unavailable:{str(exc)[:150]}")
                touched.append({"job_id": job["job_id"], "status": "failed", "reason": str(exc)[:200]})
                continue
            except QuietHoursError as exc:
                # 静かな時間。失敗でも予算切れでもない。翌日 00:05 へ送ると
                # 静穏時間帯（例 23:00-08:00）と重なって毎日 livelock する。
                # 次の巡回（周期ぶん先）へ送れば、静穏が明けた最初の巡回で起きる。
                logger.info("scheduler: quiet hours owner=%s (%s) — deferring", job["owner_id"], exc)
                self.ledger.finish_job(job["job_id"], JOB_PENDING, result_ref=f"quiet:{str(exc)[:150]}")
                self.ledger.schedule_job(job["job_id"], moment + self._period_of(str(job["kind"])))
                touched.append({"job_id": job["job_id"], "status": "deferred", "reason": str(exc)})
                continue
            except Exception as exc:
                # 一時エラー（レート制限など）でジョブを捨てると、日付が変わっても
                # 二度と起きない。上限回までは pending に戻して翌日へ送る。
                # attempts は「連続失敗回数」で、成功すると 0 に戻る（orchestrator.py 参照）。
                attempts = self.ledger.record_failure(str(job["job_id"]))
                if attempts < MAX_ATTEMPTS:
                    # traceback を残す（_defer は翌日に回すので、原因はここでしか読めない）。
                    logger.warning(
                        "scheduler: job %s failed (attempt %s) — retrying",
                        job["job_id"],
                        attempts,
                        exc_info=exc,
                    )
                    self._defer(job, moment, exc)
                    touched.append({"job_id": job["job_id"], "status": "deferred", "reason": str(exc)[:200]})
                else:
                    logger.exception("scheduler: job %s failed permanently", job["job_id"])
                    self.ledger.finish_job(job["job_id"], JOB_FAILED, result_ref=str(exc)[:500])
                    touched.append({"job_id": job["job_id"], "status": "failed", "reason": str(exc)[:200]})
                continue

            tokens = _tokens_of(result)
            try:
                self.ledger.record_usage(
                    str(job["owner_id"]),
                    tokens=tokens,
                    wakeups=1,
                    # 種別と reported を渡さないと、種別ごとの集計も
                    # 「実額が載っていない走行」の検出もできない（S6-8）。
                    kind=kind,
                    job_id=str(job["job_id"]),
                    reported=tokens is not None,
                )
                self.ledger.reset_attempts(str(job["job_id"]))
                self._rearm_or_finish(job, moment, result)
            except Exception:
                # ここで落ちるとジョブは running のまま残り、二度と起きない（重複起動は
                # 一度きりなので許す。止まるより安い）。
                logger.exception("scheduler: post-run bookkeeping failed job=%s", job["job_id"])
                self._defer(job, moment, RuntimeError("bookkeeping failed"))
                touched.append({"job_id": job["job_id"], "status": "deferred", "reason": "bookkeeping failed"})
                continue
            self.woken.append({"job_id": job["job_id"], "owner": job["owner_id"], "at": moment.isoformat()})
            logger.info(
                "scheduler: woke owner=%s kind=%s job=%s tokens=%s",
                job["owner_id"],
                kind,
                job["job_id"],
                tokens,
            )
            touched.append({"job_id": job["job_id"], "status": "done", "tokens": tokens or 0})
        return touched

    # ------------------------------------------------------------------ 内部
    def _period_of(self, kind: str) -> timedelta:
        """``kind`` の周期（未設定なら既定の巡回間隔）。"""
        return self._periods.get(kind) or timedelta(seconds=DEFAULT_INTERVAL_SECONDS)

    def _rearm_or_finish(self, job: dict[str, Any], now: datetime, result: Any) -> None:
        """周期が決まっていれば次の回へ送り、無ければ done で閉じる。"""
        period = self._periods.get(str(job["kind"]))
        if period is None:
            self.ledger.finish_job(job["job_id"], JOB_DONE, result_ref=_ref_of(result))
            return
        self.ledger.finish_job(job["job_id"], JOB_PENDING, result_ref=_ref_of(result))
        self.ledger.schedule_job(job["job_id"], now + period)

    def _assert_awake(self, owner: str, now: datetime, *, respect_autonomy: bool = True) -> None:
        """静かな時間・自律無効なら起こさない。ここで止めれば予算は減らない。

        ``respect_autonomy=False`` は inbox 専用。他人からの相談の配達は、宛先の
        自発活動の設定（``autonomy_enabled``）に従わせない。静穏時間は inbox でも
        守る（深夜3時に他人の相談で叩き起こすのは流儀に反する）。
        """
        from nous.application.use_cases import AppContextRegistry

        try:
            ctx = AppContextRegistry.get(owner)
        except PersonaNotFoundError as exc:
            raise OwnerUnavailableError(f"unavailable: {exc}") from exc
        except Exception as exc:  # 削除中の persona など（一時的な失敗かもしれない）
            raise QuietHoursError(f"unavailable: {exc}") from exc
        if respect_autonomy and ctx.config is not None and not ctx.config.session_config.autonomy_enabled:
            raise QuietHoursError("autonomy disabled")
        reason = quiet_reason(ctx, now)
        if reason is not None:
            raise QuietHoursError(reason)

    def _defer(self, job: dict[str, Any], now: datetime, exc: Exception, *, quiet: bool = False) -> None:
        # 原因を result_ref に残す。全部「deferred」だと、予算切れなのか一過性の
        # 失敗なのかが台帳から読めず、運用で「なぜ起きないか」を追えない。
        reason = "quiet" if quiet else ("error" if not isinstance(exc, BudgetExceededError) else "budget")
        self.ledger.finish_job(job["job_id"], JOB_PENDING, result_ref=f"deferred:{reason}")
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        self.ledger.schedule_job(job["job_id"], tomorrow)
        logger.log(
            logging.INFO if quiet else logging.WARNING,
            "scheduler: %s owner=%s job=%s (%s) — deferred to tomorrow",
            "quiet hours" if quiet else "budget exceeded",
            job["owner_id"],
            job["job_id"],
            exc,
        )


def _tokens_of(result: Any) -> int | None:
    """ハンドラの戻り値からトークン数を拾う。

    **返さないハンドラは 0 ではなく None**。0 に倒すと「偵察だけで終わった 0 トークン」
    と「usage を返し忘れた実額不明」が同じ顔になり、LiteLLM の実額と台帳の差が
    見えなくなる（計画書 16.4 の穴）。None は ``reported=False`` として履歴に残す。
    """
    if not isinstance(result, dict):
        return None
    usage = result.get("usage")
    raw = usage.get("total_tokens") if isinstance(usage, dict) else None
    if raw is None:
        raw = result.get("tokens")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _ref_of(result: Any) -> str:
    if isinstance(result, dict):
        action = result.get("action")
        return f"{action}" if action else ""
    return str(result or "")[:200]


def register_scheduler_jobs(
    ledger: OrchestratorLedger,
    owners: list[str],
    now: datetime | None = None,
    kind: str = "wakeup",
) -> int:
    """``owners`` の起床ジョブを今すぐ積む。既にあれば積まない（返り値は新規件数）。"""
    moment = now or get_now()
    day = today_jst(moment)
    added = 0
    for owner in owners:
        job_id = f"{kind}:{owner}:{day}"
        if ledger.job(job_id) is not None:
            continue
        ledger.add_job(job_id, kind, owner, target_ref=f"activity:{day}", next_run_at=moment)
        added += 1
    return added


def run_once(
    owners: list[str] | None = None,
    *,
    ledger: OrchestratorLedger | None = None,
    now: datetime | None = None,
    kind: str = "wakeup",
    daily_tokens: int | None = None,
    daily_wakeups: int | None = None,
    period: timedelta | None = None,
    max_ticks: int = 64,
    handler: Handler | None = None,
) -> dict[str, Any]:
    """同期実行の1回版（CLI・テスト・実機確認の入口）。

    予算が尽きるまで起こし、尽きたら止まる——これがフェーズ3の完了条件。
    """
    from nous.application.use_cases import AppContextRegistry
    from nous.config.settings import get_settings

    target = ledger or get_ledger()
    moment = now or get_now()
    # 遅延生成の registry ではなくディスクも見る（起動直後は personas() が空）。
    # 明示指定 ``owners`` はそのまま使う（CLI・テストの刺し込み用）。
    names = owners or restrict_wakeup_owners(AppContextRegistry.all_personas(), get_settings().workers.wakeup_personas)
    period = period or timedelta(seconds=DEFAULT_INTERVAL_SECONDS)
    register_scheduler_jobs(target, names, moment, kind=kind)
    worker = SchedulerWorker(target, daily_tokens=daily_tokens, daily_wakeups=daily_wakeups)
    # 自動列挙のときだけ allow-list を効かせる（登録前に積まれた対象外ジョブも止まる）。
    # 明示 ``owners`` は手動起床なので通す。inbox / dev は POLICY_KINDS 外で無関係。
    if owners is None:
        allow = set(get_settings().workers.wakeup_personas)
        worker.set_owner_policy(lambda owner: not allow or owner in allow)
    # ハンドラが無い kind は起こせないので、既定は「記録だけして終わる」起床。
    worker.on(kind, handler or (lambda job: {"action": "wakeup"}))
    # 1 tick 進めるたびに同じジョブが再武装されるので、上限に当たるまで回せる。
    worker.recur(kind, period)
    events: list[dict[str, Any]] = []
    for tick in range(max_ticks):
        batch = worker.run_cycle(moment + period * tick)
        events.extend(batch)
        if any(e["status"] in ("deferred", "failed") for e in batch) or not batch:
            break
    return {
        "jobs": events,
        "usage": {name: target.usage(name) for name in names},
        "day": today_jst(moment),
    }


__all__ = [
    "OwnerUnavailableError",
    "QuietHoursError",
    "SchedulerWorker",
    "register_scheduler_jobs",
    "restrict_wakeup_owners",
    "run_once",
]
