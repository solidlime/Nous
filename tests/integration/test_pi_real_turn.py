"""本物の `pi` サブプロセスで 1 ターン回す結合テスト（#220）。

これが無かったので、Pi 経路の欠落（ツール進捗が出ない・usage が常に None）が
緑のまま見過ごされた。部品ごとのモックテストは、部品が**繋がっているか**を
見ていない。

実行条件:
- `pi` が PATH にある（`shutil.which("pi")`）
- 認証が済んでいる（`~/.pi/agent/auth.json` など）

無ければ skip する。CI に pi も鍵も無いので、そこでは走らないのが正しい。
`NOUS_PI_E2E=1` を明示したときだけ走らせる——意図せず課金しないため。

**agentDir は本番と同じ経路を通す**。`PiRpcConfig` を直に作ると `agent_dir=None`
のままで、`NOUS_PI_AGENT_DIR` が無視される（テストが HOME の認証に黙って
フォールバックし、本番と違う経路を緑にしてしまう）。だから `from_env()` を使い、
認証は一時 agentDir へ複製する。
"""

from __future__ import annotations

import asyncio
import os
import shutil

import pytest

from nous.application.chat.pi_rpc_bridge import PiRpcBridge, PiRpcConfig

pytestmark = pytest.mark.skipif(
    os.environ.get("NOUS_PI_E2E") != "1" or shutil.which("pi") is None,
    reason="本物の pi と認証が要る（NOUS_PI_E2E=1 で有効）",
)

HOME_AGENT_DIR = os.path.expanduser("~/.pi/agent")


def _seed_agent_dir(tmp_path, monkeypatch) -> str:
    """認証と設定だけを持つ一時 agentDir を作り、本番と同じ経路で使わせる。

    `_persona_agent_dir()` が共有ファイルを symlink するので、ここに置いた
    auth.json は `<base>/<persona>/auth.json` から見える。
    """
    base = tmp_path / "agent"
    base.mkdir()
    for name in ("auth.json", "settings.json", "models.json"):
        src = os.path.join(HOME_AGENT_DIR, name)
        if os.path.exists(src):
            shutil.copy(src, base / name)
    if not (base / "auth.json").exists():
        pytest.skip("~/.pi/agent/auth.json が無いので 1 ターン回せない")
    monkeypatch.setenv("NOUS_PI_AGENT_DIR", str(base))
    return str(base)


async def _collect(
    persona: str,
    message: str,
    timeout: float,
    agent_dir: str,
    max_tool_calls: int = 0,
) -> tuple[list[str], list[dict], list[str]]:
    """1 ターンを回して (SSE, usage, 本文) を返す。"""
    cfg = PiRpcConfig(turn_timeout=timeout, dialog_default="cancel", agent_dir=agent_dir)
    bridge = PiRpcBridge(cfg)
    sse: list[str] = []
    usage: list[dict] = []
    text: list[str] = []
    try:
        async for chunk in bridge.stream_turn(
            persona,
            message,
            text_sink=text,
            usage_sink=usage,
            max_tool_calls=max_tool_calls,
        ):
            sse.append(chunk)
    finally:
        await bridge.shutdown()
    return sse, usage, text


def test_real_pi_turn_emits_text_and_usage(tmp_path, monkeypatch):
    """1 ターン完遂し、本文と usage が出る。"""
    agent_dir = _seed_agent_dir(tmp_path, monkeypatch)

    sse, usage, text = asyncio.run(
        _collect("e2e220", "1+1 は？数字だけ答えて", 180.0, agent_dir)
    )

    joined = "".join(sse)
    assert "text_delta" in joined, f"本文が出ていない: {joined[:400]}"
    assert "".join(text).strip(), "text_sink が空"
    assert usage, "usage が一度も来ていない（message_end を拾えていない）"
    # 実額が入っていること。0 や欠落だと予算台帳に載らない。
    assert any(u.get("cost_usd", 0) > 0 for u in usage), f"金額が出ていない: {usage}"
    assert all(u.get("total_tokens", 0) > 0 for u in usage), f"トークン数が無い: {usage}"
    # 本番と同じ経路を通ったこと。ここが崩れると HOME の認証で緑になる。
    assert os.path.isdir(os.path.join(agent_dir, "e2e220")), "persona ディレクトリが作られていない"
    assert os.path.islink(os.path.join(agent_dir, "e2e220", "auth.json")), (
        "auth.json が symlink されていない（persona 経路を通っていない）"
    )


def test_real_pi_turn_emits_tool_events(tmp_path, monkeypatch):
    """ツールを 1 回使わせ、tool_call と tool_result が出ることを見る。

    ここが通らないと、ツール使用中は画面に何も出ないまま本文だけ流れる。
    """
    agent_dir = _seed_agent_dir(tmp_path, monkeypatch)

    sse, _usage, _text = asyncio.run(
        _collect("e2e220", "`echo hello` を1回だけ実行して", 240.0, agent_dir)
    )

    joined = "".join(sse)
    assert '"type": "tool_call"' in joined, f"tool_call が出ていない: {joined[:600]}"
    assert '"type": "tool_result"' in joined, f"tool_result が出ていない: {joined[:600]}"


def test_real_pi_aborts_when_tool_budget_is_exceeded(tmp_path, monkeypatch):
    """`max_tool_calls` を超えたら、本物の Pi が abort で**終わる**ことを見る。

    旧経路（`inference.py:218`）は超過分の呼び出しを拒否してモデルに締めさせた。
    Pi には拒否を差し込む口が無いので、こちらは `{"type": "abort"}` を送って
    ターンごと打ち切る。**送ることは単体テストで固定したが、本物の Pi が
    abort を受けて本当に終わるかは見ていなかった。** 終わらなければターンは
    `turn_timeout` まで固まり、画面は「考え中」のまま止まる。

    上限 1 で**依存した2手**を頼み、以下を確かめる:
    - エラーの SSE が 1 本出る（黙って切らない）
    - 打ち切り後もターンが終わる（timeout で落ちない）
    - 2 回目の道具呼び出しが**闇雲に続かない**（abort が効いている）

    依存した手順を使うのが要点: 「echo を3回」みたいな独立した用事は、モデルが
    `echo 1; echo 2; echo 3` と **1 回の bash にまとめてしまう**（実測でそうなった）。
    最初の結果を次が必要とする形にすると、呼び出しを分けるしかなくなる。
    """
    agent_dir = _seed_agent_dir(tmp_path, monkeypatch)

    sse, _usage, _text = asyncio.run(
        _collect(
            "e2e225",
            "まず `echo hunter2 > /tmp/nous_budget_probe.txt` でファイルを作り、"
            "**次に** そのファイルを `cat` で読んで中身を教えて。2つの手順を別々に実行して。",
            240.0,
            agent_dir,
            max_tool_calls=1,
        )
    )

    joined = "".join(sse)
    calls = joined.count('"type": "tool_call"')
    assert calls >= 1, f"道具呼び出しが1回も出ていない（前提が崩れた）: {joined[:600]}"
    assert "上限（1 回）" in joined, f"打ち切りのエラーが出ていない: {joined[:800]}"
    # 1 回目は通し、2 回目で打ち切る。3 回目まで走っていたら abort が効いていない。
    assert calls < 3, f"上限を超えても呼び続けた（abort が効いていない）: {calls} 回"


def test_real_pi_next_turn_is_clean_after_abort(tmp_path, monkeypatch):
    """打ち切った**次のターン**が汚染されないことを見る。

    予算超過で `abort` を送ったあと、こちらは即 `break` して読み取りを止める。
    そのとき Pi はまだ `agent_settled` や残りのイベントを吐いている可能性がある。
    次ターンは同じ `sess` を再利用し（`exited` を立てていない）、`read_events` を
    新しく起こすので、**前のターンの残骸を次ターンのキューで拾う**恐れがある。
    そうなると 2 ターン目が即 `agent_settled` で終わり、本文が空になる。
    """
    agent_dir = _seed_agent_dir(tmp_path, monkeypatch)
    persona = "e2e226"

    # 1 ターン目: 予算 1 で確実に打ち切る（依存した2手）。
    sse1, _u1, _t1 = asyncio.run(
        _collect(
            persona,
            "まず `echo a > /tmp/nous_probe1.txt` で作り、**次に** `cat /tmp/nous_probe1.txt` で読んで。別々に。",
            240.0,
            agent_dir,
            max_tool_calls=1,
        )
    )
    assert "上限（1 回）" in "".join(sse1), "1 ターン目が打ち切られていない（前提が崩れた）"

    # 2 ターン目: 道具を使わない簡単な問い。本文が返るはず。
    async def _second_turn() -> tuple[list[str], list[str]]:
        cfg = PiRpcConfig(turn_timeout=240.0, dialog_default="cancel", agent_dir=agent_dir)
        bridge = PiRpcBridge(cfg)
        sse: list[str] = []
        text: list[str] = []
        try:
            async for chunk in bridge.stream_turn(
                persona, "1+1 は？数字だけで答えて。", text_sink=text
            ):
                sse.append(chunk)
        finally:
            await bridge.shutdown()
        return sse, text

    sse2, text2 = asyncio.run(_second_turn())

    body = "".join(text2).strip()
    assert body, f"2 ターンの本文が空（前ターンの残骸を拾った）: {''.join(sse2)[:800]}"
    assert "上限（1 回）" not in "".join(sse2), "前ターンの打ち切りエラーが 2 ターン目に漏れた"
