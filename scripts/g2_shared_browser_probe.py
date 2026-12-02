#!/usr/bin/env python3
"""G2 の実機実測（S6-6）。テストスタックの nous コンテナ内で走らせる。

測るのは計画書 12.5.8 / G2 の「lease の取得→操作→timeout 解放→クラッシュ解放」。
ブラウザは nous と同じコンテナで、lease を取ったときに起こす（常駐させない）。

    docker exec nous-s6test python3 /app/scripts/g2_shared_browser_probe.py

前提: NOUS_SANDBOX_MANAGER_TOKEN が env にあり、sandbox-manager が同じ net に居ること。
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import time
import urllib.request

sys.path.insert(0, "/app")

from nous.application.chat.tools.shared_browser import SharedBrowser  # noqa: E402
from nous.domain.config.chat_config import ChatConfig  # noqa: E402
from nous.services import shared_browser as sb  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def _record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}\n      {detail}")


def _config() -> ChatConfig:
    cfg = ChatConfig()
    cfg.sandbox_manager_url = os.environ.get("NOUS_SANDBOX_MANAGER_URL", "http://sandbox-manager:8080")
    cfg.sandbox_manager_token = os.environ.get("NOUS_SANDBOX_MANAGER_TOKEN", "")
    return cfg


def _cdp_version(url: str) -> str:
    """CDP の /json/version を叩く（ブラウザが本当に喋っているか）。"""
    with urllib.request.urlopen(url.rstrip("/") + "/json/version", timeout=10) as resp:
        raw = resp.read()
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"CDP の /json/version が JSON ではない: {raw[:200]!r}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"CDP の応答が object ではない: {type(payload).__name__}")
    return str(payload.get("Browser", ""))


def _status_of(lease_id: str) -> str:
    for row in sb._expired_rows():
        if row["lease_id"] == lease_id:
            return str(row["status"])
    return "active"


def main() -> int:
    client = SharedBrowser(_config())

    # ① lease の取得（そのままブラウザが起動する）
    lease = asyncio.run(client.acquire("herta", "probe"))
    ok = lease.get("status") == "ok" and bool(lease.get("cdp_url"))
    _record("① lease 取得 + ブラウザ起動", ok, json.dumps(lease, ensure_ascii=False)[:400])
    if not ok:
        return 1
    lease_id = str(lease["lease_id"])
    cdp_url = str(lease["cdp_url"])

    # ② 操作できる（CDP が実際に応答する）
    try:
        browser = _cdp_version(cdp_url)
        _record("② CDP が応答する", bool(browser), browser)
    except Exception as exc:  # noqa: BLE001 — 実測なので何でも記録する
        _record("② CDP が応答する", False, f"{type(exc).__name__}: {exc}")

    # ③ 別 actor は借りられない（排他）
    second = asyncio.run(client.acquire("doll03", "probe"))
    busy = second.get("http_status") == 409 or second.get("status") == "busy"
    _record("③ 別 actor は busy で弾かれる", busy, json.dumps(second, ensure_ascii=False)[:300])

    # ④ timeout 解放: 短い ttl で取り直し、sweeper に回収させる
    short = asyncio.run(client.acquire("herta", "probe-expire", ttl_seconds=2))
    _record("④-a 短命 lease を取得", short.get("status") == "ok", json.dumps(short, ensure_ascii=False)[:300])
    short_id = str(short.get("lease_id", ""))
    time.sleep(2.5)
    recovered = sb._expire_due()
    status = _status_of(short_id)
    _record(
        "④-b timeout で解放される",
        short_id in recovered and status == "expired",
        f"recovered={len(recovered)} status={status}",
    )

    # ⑤ クラッシュ解放: ブラウザを kill -9 して、sweeper が lease を返すか
    crash = asyncio.run(client.acquire("herta", "probe-crash"))
    crash_id = str(crash.get("lease_id", ""))
    pgid = sb._pgid_of(crash_id)
    _record("⑤-a クラッシュ用 lease を取得", crash.get("status") == "ok", f"pgid={pgid}")
    killed = False
    if pgid:
        try:
            os.killpg(int(pgid), signal.SIGKILL)
            killed = True
        except OSError as exc:
            _record("⑤-b kill -9 できる", False, str(exc))
    time.sleep(1.0)
    recovered2 = sb._expire_due()
    status2 = _status_of(crash_id)
    _record(
        "⑤-b クラッシュで解放される",
        killed and crash_id in recovered2 and status2 == "crashed",
        f"killed={killed} recovered={len(recovered2)} status={status2}",
    )

    # ⑥ 解放後は次の actor が借りられる
    after = asyncio.run(client.acquire("doll03", "probe"))
    _record(
        "⑥ 解放後は次の actor が借りられる", after.get("status") == "ok", json.dumps(after, ensure_ascii=False)[:300]
    )
    if after.get("status") == "ok":
        asyncio.run(client.release(str(after["lease_id"]), "doll03"))

    # ⑦ 元の lease は最後に返す（漏らさない）
    asyncio.run(client.release(lease_id, "herta"))
    final = asyncio.run(client.leases())
    _record("⑦ 全部返したら active が 0", final.get("leases") == [], json.dumps(final, ensure_ascii=False)[:300])

    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    print(f"\n=== G2: {passed}/{len(RESULTS)} PASS ===")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
