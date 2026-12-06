"""TurnHub: persona 毎のターンイベント配信ハブ（E3 チャット分離）。

リリングバッファ（遅延接続のリプレイ用）＋クライアント毎 queue（drop-oldest）。
チャット delta は EventBus を通さずこのハブ専用（EventBus は低頻度用）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import uuid
from collections import deque


class TurnHub:
    """persona 毎のターンイベント配信。1 persona 同時 1 ターン。"""

    def __init__(self, buffer_size: int = 600, queue_size: int = 256) -> None:
        self._buffer_size = buffer_size
        self._queue_size = queue_size
        self._buffers: dict[str, deque[tuple[int, str]]] = {}
        self._seqs: dict[str, int] = {}
        # プロセス単位の id 基線。SSE id を "<epoch>:<seq>" とすることで、
        # サーバー再起動（seq が 1 に戻る）をクライアントが基線リセットと
        # して検出できる。再起動を跨いだ進行中 turn は即回復扱いにするため。
        self._epoch = "e" + uuid.uuid4().hex[:11]
        # "e" 接頭辞で必ず非数字開始にする。旧クライアント（epoch 未対応版）は
        # parseInt("<id>") で id を読むため、数字開始の epoch だと例えば "3ab…" が
        # 3 に化けて isFinite を通過し、旧基線の純数値ゲートで新イベントを捨て続ける
        # （deploy 混在期間の同一事故再発、10/16 の確率で発生）。
        # 非数字開始なら parseInt は NaN を返しゲートを素通りする。
        # (queue, 購読側のイベントループ)。worker スレッド（内省など）から
        # publish された場合に call_soon_threadsafe で安全に配送するため保持。
        self._subscribers: dict[str, list[tuple[asyncio.Queue, asyncio.AbstractEventLoop | None]]] = {}
        self._running: set[str] = set()
        # 走っているターンの id（停止 API が「同じターンか」を見るため）。
        self._turn_ids: dict[str, str] = {}
        # 自発ターン（proactive / prospective / activity）の占有。ユーザーターンとは
        # 別に持ち、ユーザーの 409 を自発ターンが誘発しないようにする (kanban #67)。
        self._background: set[str] = set()
        # 承認待ち: (persona, approval_id) -> 決定待ちの Event。
        # inference がターン内で待ち、POST /approval が set する。
        self._approvals: dict[str, dict[str, asyncio.Event]] = {}
        self._approval_decisions: dict[str, dict[str, str]] = {}
        # seq の read-modify-write と deque append/反復の競合を防ぐ
        # (publish は worker スレッドからも呼ばれ得る)。最小ロック。
        self._lock = threading.Lock()

    def begin_turn(self, persona: str) -> str | None:
        """turn_id 発行。実行中なら None（409 用）。"""
        turn_id = uuid.uuid4().hex
        with self._lock:
            if persona in self._running:
                return None
            self._running.add(persona)
            self._turn_ids[persona] = turn_id
        return turn_id

    def turn_id_for(self, persona: str) -> str | None:
        """走っているターンの id。走っていなければ None。"""
        with self._lock:
            return self._turn_ids.get(persona)

    def is_running(self, persona: str) -> bool:
        """このペルソナでターンが走っているか（削除の事前確認用）。"""
        with self._lock:
            return persona in self._running or persona in self._background

    @property
    def epoch(self) -> str:
        """プロセス単位のイベント id 基線（id: ``<epoch>:<seq>`` の左側）。"""
        return self._epoch

    def begin_background_turn(self, persona: str) -> bool:
        """自発ターンの排他。ユーザーターン中／別の自発ターン中なら False。

        自発側はブロック待ちしない（tick を飛ばす）。飛ばす判断は呼び出し側の
        ログに残すこと（無言で捨てない）。
        """
        with self._lock:
            if persona in self._running or persona in self._background:
                return False
            self._background.add(persona)
            return True

    def end_background_turn(self, persona: str) -> None:
        with self._lock:
            self._background.discard(persona)

    def end_turn(self, persona: str) -> None:
        """実行フラグ解除。バッファは残置（遅延接続のリプレイ用）。"""
        with self._lock:
            self._running.discard(persona)
            self._turn_ids.pop(persona, None)

    def publish(self, persona: str, sse_str: str) -> None:
        """SSE 文字列（evt.to_sse() の戻り値）をバッファ（seq 付与）＋全 subscriber queue へ。

        queue は put_nowait・満杯なら最古を drop（drop-oldest）。
        """
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        def _put(q: asyncio.Queue, it: tuple[int, str]) -> None:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(it)

        with self._lock:
            seq = self._seqs.get(persona, 0) + 1
            self._seqs[persona] = seq
            item = (seq, sse_str)
            self._buffers.setdefault(persona, deque(maxlen=self._buffer_size)).append(item)
            subscribers = list(self._subscribers.get(persona, []))

        for q, loop in subscribers:
            if loop is not None and loop is not current_loop:
                # 別スレッド/別ループから: queue のループへスレッドセーフに委譲
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(_put, q, item)
                continue
            _put(q, item)

    def publish_synthetic(self, persona: str, payload: dict) -> str:
        """{"type": "turn_started", ...} 等を合成発行し sse 文字列を返す。"""
        sse = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        self.publish(persona, sse)
        return sse

    def publish_event(self, persona: str, event_name: str, payload: dict) -> str:
        """名前付き SSE イベント（``event: <name>\\ndata: ...``）を発行する。

        受信側が ``addEventListener(name, ...)`` で登録している場合のみ届く
        （例: wiring-stream.js の ``wiring`` イベント）。EventSource 仕様上、
        名前付きイベントは ``message`` ハンドラには配信されないため、
        chat-events ストリーム（message 専用）で受けるイベントは
        publish_synthetic + ``type`` フィールドを使うこと。
        戻り値は sse 文字列。
        """
        sse = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
        self.publish(persona, sse)
        return sse

    def snapshot_after(self, persona: str, last_seq: int) -> list[tuple[int, str]]:
        """last_seq より新しい (seq, sse) を時系列順で返す。"""
        # publish の deque append と反復が競合しないようロック（RuntimeError 回避）。
        with self._lock:
            return [item for item in self._buffers.get(persona, ()) if item[0] > last_seq]

    def subscribe(self, persona: str) -> asyncio.Queue:
        """ライブ購読 queue を返す。要素は (seq, sse_str)。"""
        q: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        self._subscribers.setdefault(persona, []).append((q, loop))
        return q

    def unsubscribe(self, persona: str, queue: asyncio.Queue) -> None:
        subs = self._subscribers.get(persona)
        if subs:
            self._subscribers[persona] = [pair for pair in subs if pair[0] is not queue]

    # ── 承認 ──────────────────────────────────────────────

    async def request_approval(
        self,
        persona: str,
        approval_id: str,
        payload: dict,
        timeout: float = 120.0,
    ) -> str:
        """``approval_requested`` を流して決定を待つ。タイムアウトは deny。"""
        event = asyncio.Event()
        with self._lock:
            self._approvals.setdefault(persona, {})[approval_id] = event
            self._approval_decisions.setdefault(persona, {})[approval_id] = "deny"
        self.publish_synthetic(persona, {"approval_id": approval_id, **payload, "type": "approval_requested"})
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), timeout)
        with self._lock:
            decision = self._approval_decisions.get(persona, {}).pop(approval_id, "deny")
            self._approvals.get(persona, {}).pop(approval_id, None)
        return decision

    def resolve_approval(self, persona: str, approval_id: str, decision: str) -> bool:
        """承認待ちを解決する。該当が無ければ False。"""
        with self._lock:
            event = self._approvals.get(persona, {}).get(approval_id)
            if event is None:
                return False
            self._approval_decisions[persona][approval_id] = "allow" if decision == "allow" else "deny"
        event.set()
        return True
