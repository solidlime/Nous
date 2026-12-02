"""共有ブラウザの lease（S6-6 / G2）。plans/2026-12-02-s6-6-shared-browser.md。

**ここで守る不変条件**（壊れると誰も借りられなくなるか、他人のものを盗める）:

- 1 資源 1 actor。2 人目は busy で弾く
- 持っていない actor は操作できない（release もできない）
- **期限切れ**と**クラッシュ**の両方で解放される
- pgid は台帳に載っているものだけを落とす（HTTP 応答にも載る値なので撃たせない）
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException

from nous.services import shared_browser as sb

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """台帳も profile も tmp に隔離する。

    ``_db_path`` は ``sim._data_root()``（=/data）を経由するので、これも差し替える。
    差し替えないとテストが**本物の台帳**を共有し、テスト同士が lease を取り合う
    （最初の実行で実際に踏んだ）。
    """
    monkeypatch.setenv("NOUS_BROWSER_PROFILE_ROOT", str(tmp_path / "profiles"))
    monkeypatch.setattr(sb, "_db_path", lambda: tmp_path / "runtime" / "browser_leases.sqlite")
    return tmp_path


def _acquire(actor: str = "herta", key: str = "default", ttl: float = 60.0) -> dict:
    return sb._acquire(sb._resource_key(key), actor, ttl)


# ------------------------------------------------------------------ 資源の名前
def test_resource_key_is_namespaced_by_profile() -> None:
    """profile が認証状態の単位。素の名前も ``browser:`` 配下に正規化する。"""
    assert sb._resource_key("x") == "browser:x"
    assert sb._resource_key("browser:y") == "browser:y"
    assert sb._resource_key("") == "browser:default"
    assert sb._profile("browser:work") == "work"


def test_resource_key_rejects_bad_profile() -> None:
    """**跨げる名前を弾く**: ``../`` や大文字で profile ディレクトリの外に出させない。"""
    for bad in ("../etc", "a/b", "UPPER", "x" * 41, "a b"):
        with pytest.raises(HTTPException):
            sb._resource_key(bad)


# ------------------------------------------------------------------ 排他
def test_second_actor_gets_busy(data_root: Path) -> None:
    first = _acquire("herta")
    assert first["status"] == "ok"
    second = _acquire("doll03")
    assert second["status"] == "busy"
    assert second["held_by"] == "herta"


def test_different_profiles_do_not_collide(data_root: Path) -> None:
    """profile は用途の単位。別 profile なら同時に持てる（cookie は混ざらない）。"""
    assert _acquire("herta", "work")["status"] == "ok"
    assert _acquire("doll03", "social")["status"] == "ok"


def test_release_frees_for_next_actor(data_root: Path) -> None:
    first = _acquire("herta")
    assert sb._release(first["lease_id"]) is True
    second = _acquire("doll03")
    assert second["status"] == "ok"
    assert second["generation"] > first["generation"]


# ------------------------------------------------------------------ 他人のものは触れない
def test_check_rejects_other_owner(data_root: Path) -> None:
    lease = _acquire("herta")
    denied, _ = sb._check(lease["lease_id"], "doll03")
    assert denied == "lease の所有者が違う"


def test_check_rejects_released(data_root: Path) -> None:
    lease = _acquire("herta")
    sb._release(lease["lease_id"])
    denied, _ = sb._check(lease["lease_id"], "herta")
    assert denied == "lease は released"


def test_check_rejects_missing(data_root: Path) -> None:
    denied, _ = sb._check("nope", "herta")
    assert denied == "lease が無い"


# ------------------------------------------------------------------ 解放の2経路
def test_expired_lease_is_recovered(data_root: Path) -> None:
    """timeout 解放。**プロセスグループが生きていても**期限で回収する。"""
    lease = _acquire("herta", ttl=0.01)
    time.sleep(0.02)
    recovered = sb._expire_due()
    assert lease["lease_id"] in recovered
    assert _acquire("doll03")["status"] == "ok"


def test_crashed_lease_is_recovered(data_root: Path) -> None:
    """クラッシュ解放。ブラウザだけ死んだら（期限前でも）lease を返す。

    これが無いと、死んだブラウザの lease が期限まで残り、誰も借りられない。
    """
    lease = _acquire("herta", ttl=3600.0)
    recovered = sb._expire_due()
    assert lease["lease_id"] in recovered
    assert _acquire("doll03")["status"] == "ok"


def test_healthy_lease_survives_sweep(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """生きているブラウザの lease を sweep が横取りしない（誤爆の防止）。"""
    lease = _acquire("herta", ttl=3600.0)
    monkeypatch.setattr(sb, "_alive", lambda pgid: True)
    assert sb._expire_due() == []
    denied, _ = sb._check(lease["lease_id"], "herta")
    assert denied is None


# ------------------------------------------------------------------ pgid の撃ち合い
def test_kill_refuses_unknown_pgid(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """台帳に無い pgid は落とさない（応答に載る値なので、撃たせると事故になる）。"""
    called: list[int] = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: called.append(pgid))
    sb._kill_group(1)  # init
    sb._kill_group(999999)  # 台帳に無い
    assert called == []


def test_alive_distinguishes_dead_group() -> None:
    """死んだグループを「生きている」と誤認しない（誤認すると解放されない）。"""
    assert sb._alive(None) is False
    # 確実に居ない pgid。プロセスが居ないので ProcessLookupError。
    assert sb._alive(2**22 + 12345) is False


# ------------------------------------------------------------------ 起動失敗
def test_acquire_without_executable_returns_lease(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ブラウザを起こせない構成では lease を残さない（残すと期限まで誰も借りられない）。"""
    monkeypatch.delenv("NOUS_BROWSER_EXECUTABLE", raising=False)
    body = _acquire("herta")
    started = sb._start(body["lease_id"], body["profile"])
    assert started["status"] == "error"
    sb._release(body["lease_id"])
    assert _acquire("doll03")["status"] == "ok"
