#!/usr/bin/env python3
"""G2 の実機実測（S6-6）。**manager の外**から HTTP で観測する。

sweeper が本当に回っているかを見るのが目的なので、失効も回収も自分では呼ばない
（呼んだら何も測っていないのと同じ）。借りる・待つ・外から見る、だけをする。

    docker run --rm --network nous-s6test-net -e NOUS_SANDBOX_MANAGER_TOKEN=... \\
        ghcr.io/solidlime/nous:latest python /app/scripts/g2_shared_browser_probe.py

token は manager と同じ値。URL は service 名で解決する。
"""

from __future__ import annotations

import json
import os
import signal
import time
import urllib.error
import urllib.request

BASE = os.environ.get("NOUS_SANDBOX_MANAGER_URL", "http://sandbox-manager:8080").rstrip("/")
TOKEN = os.environ.get("NOUS_SANDBOX_MANAGER_TOKEN", "")
# ブラウザを起こすまでの猶予。初回は --no-sandbox 無しだと少し遅い。
START_TIMEOUT = 60.0
# sweeper の周期（manager 側 SWEEP_SECONDS=5）に対して十分な余裕。
SWEEP_WAIT = 20.0

RESULTS: list[tuple[str, bool, str]] = []


def _record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}\n      {detail}")


def _call(method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> tuple[int, dict]:
    """manager を叩く。4xx も「結果」なので例外にしない（busy を 409 として見たい）。"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)  # noqa: S310 — 固定のスキーム
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("X-Sandbox-Token", TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except ValueError:
            return exc.code, {"raw": raw.decode("utf-8", "replace")[:300]}


def _status_of(lease_id: str) -> dict:
    """借りられているか（/browser/status の active に居るか）で見る。"""
    code, body = _call("GET", "/browser/status")
    if code != 200:
        return {"error": f"status {code}: {body}"}
    for row in body.get("active", []):
        if row.get("lease_id") == lease_id:
            return row
    return {}


def _cdp(url: str) -> str:
    """ブラウザが本当に喋っているか（/json/version）。"""
    path = url.rstrip("/") + "/json/version"
    with urllib.request.urlopen(path, timeout=10) as resp:  # noqa: S310
        raw = resp.read()
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"CDP の /json/version が JSON ではない: {raw[:200]!r}") from exc
    return str(payload.get("Browser", "")) if isinstance(payload, dict) else ""


def _wait_gone(lease_id: str, seconds: float) -> tuple[bool, str]:
    """sweeper が拾うのを外から待つ。自分では失効させない。"""
    deadline = time.monotonic() + seconds
    last = ""
    while time.monotonic() < deadline:
        row = _status_of(lease_id)
        last = json.dumps(row, ensure_ascii=False)[:200]
        if not row:
            return True, "active から消えた"
        time.sleep(1.0)
    return False, f"{seconds}s 待っても active のまま: {last}"


def main() -> int:
    if not TOKEN:
        print("NOUS_SANDBOX_MANAGER_TOKEN が空。manager と同じ値を渡すこと。")
        return 2

    # ---------------------------------------------------------------- ① 取得
    code, lease = _call(
        "POST",
        "/browser/lease/acquire",
        {"actor": "herta", "resource_key": "probe"},
        timeout=START_TIMEOUT,
    )
    ok = code == 200 and bool(lease.get("cdp_url"))
    _record("① lease 取得 + ブラウザ起動", ok, json.dumps(lease, ensure_ascii=False)[:400])
    if not ok:
        return 1
    lease_id = str(lease.get("lease_id", ""))
    cdp_url = str(lease.get("cdp_url", ""))

    # ---------------------------------------------------------------- ② 操作
    try:
        browser = _cdp(cdp_url)
        _record("② CDP が応答する", bool(browser), browser or "空の応答")
    except Exception as exc:  # noqa: BLE001 — 実測なので何でも記録する
        _record("② CDP が応答する", False, f"{type(exc).__name__}: {exc}")

    # ---------------------------------------------------------------- ③ 排他
    code2, second = _call("POST", "/browser/lease/acquire", {"actor": "doll03", "resource_key": "probe"})
    _record(
        "③ 別 actor は 409 で弾かれる", code2 == 409, f"status={code2} {json.dumps(second, ensure_ascii=False)[:200]}"
    )

    # ---------------------------------------------------------------- ④ timeout 解放（sweeper）
    code3, short = _call(
        "POST",
        "/browser/lease/acquire",
        {"actor": "doll03", "resource_key": "probe-expire", "ttl_seconds": 5},
        timeout=START_TIMEOUT,
    )
    short_id = str(short.get("lease_id", ""))
    _record("④-a 短命 lease を取得", code3 == 200 and bool(short_id), json.dumps(short, ensure_ascii=False)[:300])
    if short_id:
        time.sleep(6.0)  # ttl を確実に過ぎさせる
        gone, why = _wait_gone(short_id, SWEEP_WAIT)
        _record("④-b sweeper が timeout で解放する", gone, why)

    # ---------------------------------------------------------------- ⑤ クラッシュ解放（sweeper）
    code4, crash = _call(
        "POST",
        "/browser/lease/acquire",
        {"actor": "doll03", "resource_key": "probe-crash"},
        timeout=START_TIMEOUT,
    )
    crash_id = str(crash.get("lease_id", ""))
    _record(
        "⑤-a クラッシュ用 lease を取得", code4 == 200 and bool(crash_id), json.dumps(crash, ensure_ascii=False)[:300]
    )
    if crash_id:
        # ブラウザのプロセスグループを外から殺す（manager の中では kill しない）。
        killed, why_kill = _kill_browser(crash_id)
        _record("⑤-b ブラウザを SIGKILL した", killed, why_kill)
        gone, why = _wait_gone(crash_id, SWEEP_WAIT * 2)
        _record("⑤-c sweeper がクラッシュで解放する", gone, why)

    # ---------------------------------------------------------------- ⑥ 解放後の再利用
    code5, after = _call(
        "POST",
        "/browser/lease/acquire",
        {"actor": "herta", "resource_key": "probe-expire"},
        timeout=START_TIMEOUT,
    )
    _record(
        "⑥ 解放後は同じ profile を借り直せる",
        code5 == 200,
        f"status={code5} {json.dumps(after, ensure_ascii=False)[:200]}",
    )
    if code5 == 200:
        _call("POST", "/browser/lease/release", {"lease_id": after.get("lease_id"), "actor": "herta"})

    # ---------------------------------------------------------------- ⑦ 後始末
    _call("POST", "/browser/lease/release", {"lease_id": lease_id, "actor": "herta"})
    code6, final = _call("GET", "/browser/status")
    _record(
        "⑦ 全部返したら active が 0",
        code6 == 200 and final.get("active") == [],
        json.dumps(final, ensure_ascii=False)[:300],
    )

    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    print(f"\n=== G2: {passed}/{len(RESULTS)} PASS ===")
    return 0 if passed == len(RESULTS) else 1


def _kill_browser(lease_id: str) -> tuple[bool, str]:
    """ブラウザのプロセスグループを SIGKILL する。

    manager コンテナの中で走る前提（ブラウザも同じ名前空間に居る）。
    pgid は ``/browser/status`` から取る——この probe は sweeper の外なので、
    殺す側が sweep の結果を見ることができる。
    """
    code, body = _call("GET", "/browser/status")
    if code != 200:
        return False, f"status が取れない: {code}"
    row = next((r for r in body.get("active", []) if r.get("lease_id") == lease_id), None)
    if row is None:
        return False, "active に居ない（先に失効した）"
    # status は pgid を返さない（内部値）ので、同じ DB を直接見る。manager と同一 PID
    # 名前空間なのでこれで正しい。manager の外から走らせたときは測れないと返す。
    pgid = _local_pgid(lease_id)
    if pgid is None:
        return False, "pgid が引けない（manager の外からは測れない。コンテナ内で実行すること）"
    try:
        os.killpg(int(pgid), signal.SIGKILL)
    except OSError as exc:
        return False, f"killpg({pgid}): {exc}"
    return True, f"pgid={pgid} を SIGKILL"


def _local_pgid(lease_id: str) -> int | None:
    """manager と同じ SQLite を直接読む（同じボリュームをマウントしている前提）。"""
    import sqlite3

    path = os.environ.get("NOUS_BROWSER_DB", "/data/runtime/browser_leases.sqlite")
    if not os.path.exists(path):
        return None
    with sqlite3.connect(path) as conn:
        row = conn.execute("SELECT pgid FROM browser_leases WHERE lease_id = ?", (lease_id,)).fetchone()
    try:
        return int(row[0]) if row and row[0] else None
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    raise SystemExit(main())
