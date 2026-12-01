"""実機の拡張UI往復を1本で確かめる。

SSE 購読 → ターン投入 → `dialog_request` を受ける → POST /dialog で答える → `done` まで見る。
デプロイ済みインスタンスに対して、`NOUS_PROBE_DIALOG=1` で立てた Pi の
`extension_ui_request` が WebUI まで届き、回答でターンが再開することを確認する。

使い方:
    python scripts/probe_dialog_roundtrip.py --url http://nas:26262 --persona herta

終了コード: 0 = 往復成立 / 1 = 失敗（どこで切れたかを stderr に出す）。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request


def _fail(msg: str) -> int:
    print(f"FAIL {msg}", file=sys.stderr)
    return 1


class SseWatcher:
    """GET /api/chat/{persona}/events を読み続け、必要なイベントだけ拾う。"""

    def __init__(self, url: str, persona: str, headers: dict[str, str]) -> None:
        self.url = f"{url.rstrip('/')}/api/chat/{persona}/events"
        self.headers = headers
        self.events: list[dict] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._resp: object | None = None
        self.error = ""

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        request = urllib.request.Request(self.url, headers=self.headers)
        try:
            with urllib.request.urlopen(request, timeout=600) as resp:
                self._resp = resp
                for raw in resp:
                    if self._stop.is_set():
                        return
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        evt = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    with self._lock:
                        self.events.append(evt)
        except Exception as exc:  # 切断も記録して抜ける
            self.error = f"{type(exc).__name__}: {exc}"

    def count(self) -> int:
        with self._lock:
            return len(self.events)

    def index_of(self, kind: str, after: int) -> int:
        with self._lock:
            for i, evt in enumerate(self.events):
                if i >= after and evt.get("type") == kind:
                    return i
        return -1

    def wait_for(self, kind: str, timeout: float, after: int = 0) -> dict | None:
        """`after` 以降に届いた kind の最初のイベント。

        SSE は購読時に履歴を全量再生する（hub.snapshot_after）。`after` を
        購読前の件数で固定しないと、前ターンの dialog_request を掴んで
        応答済み id に答えてしまい 404 になる。
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                for evt in self.events[after:]:
                    if evt.get("type") == kind:
                        return evt
            time.sleep(0.2)
        return None

    def stop(self) -> None:
        self._stop.set()
        try:
            if self._resp is not None:
                self._resp.close()  # type: ignore[attr-defined]
        except Exception:
            pass


def post_json(url: str, payload: dict, headers: dict[str, str], timeout: float = 30.0) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={**headers, "content-type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = resp.read().decode()
            return int(resp.status), (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()
        try:
            return exc.code, json.loads(body) if body else {}
        except json.JSONDecodeError:
            return exc.code, {"raw": body}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:26262")
    parser.add_argument("--persona", default="herta")
    parser.add_argument("--session-id", default="probe-dialog")
    parser.add_argument("--method", default="select")
    parser.add_argument("--answer", default="B: 人形")
    parser.add_argument("--dialog-timeout", type=float, default=180.0)
    parser.add_argument("--turn-timeout", type=float, default=300.0)
    args = parser.parse_args()

    base = args.url.rstrip("/")
    headers: dict[str, str] = {}
    api_key = __import__("os").environ.get("NOUS_API_KEY", "").strip()
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"

    watcher = SseWatcher(base, args.persona, headers)
    watcher.start()
    time.sleep(1.0)  # 購読を張ってから撃つ（取りこぼすと原因が見えなくなる）
    # 購読直後は履歴の全量再生が流れ込む。ここより前のイベントは過去のもの。
    replay = watcher.count()

    message = (
        f"probe_dialog を method={args.method} で1回だけ呼び、返ってきた値を"
        "そのまま1行で報告せよ。道具が無ければ NOTOOL とだけ答えよ。"
    )
    status, body = post_json(
        f"{base}/api/chat/{args.persona}", {"message": message, "session_id": args.session_id}, headers
    )
    if status not in (200, 202):
        watcher.stop()
        return _fail(f"ターン投入が {status}: {body}")
    print(f"OK ターン投入 ({status}) turn_id={body.get('turn_id', '?')}")

    started = watcher.wait_for("turn_started", args.dialog_timeout, after=replay)
    if started is None:
        watcher.stop()
        return _fail("turn_started が来ない（ターンがそもそも走っていない）")
    fresh = watcher.count() - 1

    dialog = watcher.wait_for("dialog_request", args.dialog_timeout, after=fresh)
    if dialog is None:
        watcher.stop()
        seen = sorted({str(e.get("type")) for e in watcher.events[fresh:]})
        return _fail(f"dialog_request が来ない（観測: {seen} / sse error: {watcher.error or 'なし'}）")
    dialog_id = str(dialog.get("id") or "")
    print(f"OK dialog_request id={dialog_id} method={dialog.get('method')} title={dialog.get('title')}")
    if dialog.get("method") != args.method:
        print(f"WARN method が {args.method} でない: {dialog.get('method')}")

    status, body = post_json(
        f"{base}/api/chat/{args.persona}/dialog",
        {"id": dialog_id, "value": args.answer},
        headers,
    )
    if status != 200 or not body.get("resolved"):
        watcher.stop()
        return _fail(f"dialog への回答が効かない: {status} {body}")
    print(f"OK 回答を受理 resolved={body.get('resolved')}")

    done = watcher.wait_for("done", args.turn_timeout, after=watcher.index_of("dialog_request", fresh))
    if done is None:
        watcher.stop()
        return _fail("done が来ない（回答後にターンが再開していない）")
    text = "".join(
        str(e.get("content") or "")
        for e in watcher.events[watcher.index_of("dialog_request", fresh) :]
        if e.get("type") == "text_delta"
    )
    print(f"OK done user_msg_id={done.get('user_msg_id')} assistant_msg_id={done.get('assistant_msg_id')}")
    print(f"--- 応答本文 ---\n{text.strip()[:800]}")
    if args.answer not in text:
        print(
            "WARN 回答値が本文に現れない（モデルが値を落とした可能性）。"
            "dialog 往復自体は成立しているので合否にはしない",
            file=sys.stderr,
        )
    watcher.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
