"""橋はイベントループごとに 1 つ（カード #226）。

本番で自発ターンが 7 日間 pi に一度も届いていなかった原因がこれ。ワーカーの
スレッドは 1 ティックごとに `asyncio.run()` で**新しいループ**を作る。橋は
プロセス全体で 1 つだったので、2 ティック目からは前のループのパイプと
Future を掴んだままになり、reader が
`got Future attached to a different loop` で死ぬ。しかも `exited` が
立たなかったため、壊れたセッションを使い回して**以後ずっと同じ失敗**を
繰り返した（ログ上は `reader failed` が延々と出るだけ）。

ここで固定するのは2点:
- ループが変わったら別の橋になり、前のループの子プロセスは回収される
- reader が例外で死んだら `exited` が立ち、次ターンは新しいプロセスになる
"""

from __future__ import annotations

import asyncio
import gc
import os
import sys
import textwrap
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from nous.application.chat import pi_rpc_bridge
from nous.application.chat.pi_rpc_bridge import PiRpcBridge

if TYPE_CHECKING:
    from collections.abc import Iterator

# 落ちずに待ち続けるスタブ。殺されたことを観測できるよう生き残る必要がある。
ALIVE_STUB = textwrap.dedent(
    """
    import json, os, sys
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        json.loads(line)
        print(json.dumps({
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_delta", "delta": f"pid={os.getpid()}"},
        }), flush=True)
        print(json.dumps({"type": "agent_settled"}), flush=True)
    """
)


# ループを捨てる経路（run_tick を通さない）は、transport の後始末を
# await できない。その GC で「Event loop is closed」が出るのは避けられない。
# 本番のティックは run_tick を使うので、この警告は出ない
# （`test_run_tick_*` がその対照）。
pytestmark = pytest.mark.filterwarnings(
    "ignore::pytest.PytestUnraisableExceptionWarning",
    "ignore:Event loop is closed",
)


@pytest.fixture
def stub_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """`get_bridge()` が env から読むコマンドをスタブに向ける。"""
    stub = tmp_path / "stub_pi.py"
    stub.write_text(ALIVE_STUB, encoding="utf-8")
    monkeypatch.setenv("NOUS_PI_RPC_COMMAND", f"{sys.executable} -u {stub}")
    monkeypatch.setenv("NOUS_PI_TURN_TIMEOUT", "10")
    yield f"{sys.executable} -u {stub}"
    # 残留した橋を畳む（モジュール変数はテスト間で共有される）。
    asyncio.run(pi_rpc_bridge.shutdown_bridge())


def _dead(pid: int, timeout: float = 5.0) -> bool:
    """プロセスが消えたか（ゾンビも「死んだ」とみなす）。

    ループを閉じた子は asyncio に回収されないので、SIGKILL 後も
    ゾンビとして残りうる。`os.kill(pid, 0)` はゾンビにも成功するため、
    /proc の状態まで見る。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        try:
            state = Path(f"/proc/{pid}/stat").read_text().split()[2]
        except (FileNotFoundError, IndexError):
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


async def _one_tick(persona: str) -> tuple[int, int, str]:
    """1 ティック分: 橋を取り、1 ターン回して (bridge_id, pid, 本文) を返す。"""
    bridge = pi_rpc_bridge.get_bridge()
    text: list[str] = []
    async for _sse in bridge.stream_turn(persona, "ping", text_sink=text):
        pass
    sess = bridge._sessions[persona]
    return id(bridge), sess.proc.pid, "".join(text)


def test_second_loop_gets_a_new_bridge_and_reaps_the_old_process(stub_command: str) -> None:
    """`asyncio.run()` を 2 回 = ワーカーの 2 ティック。2 回目が死なないこと。

    ここは**安全網**の経路（run_tick を通さずループを捨てる）を直に踏む。
    """
    bridge1, pid1, text1 = asyncio.run(_one_tick("p1"))
    assert text1 == f"pid={pid1}", "1 ティック目が応答していない（足場の誤り）"

    # 1 回目のループは asyncio.run の終了で閉じている。
    bridge2, pid2, text2 = asyncio.run(_one_tick("p1"))

    assert bridge2 != bridge1, "閉じたループの橋を使い回した"
    assert text2 == f"pid={pid2}", "2 ティック目が応答していない（ループ跨ぎで死んでいる）"
    assert pid2 != pid1, "前のループのプロセスを使い回した"
    assert _dead(pid1), f"前のループの子プロセスが残っている（pid={pid1}）"
    # 捨てたループの transport はここで回収する。セッション終盤の GC まで
    # 残すと、テストのフィルタの外で unraisable になる（モジュール先頭の注記）。
    gc.collect()


def test_run_tick_closes_the_bridge_with_its_loop(stub_command: str) -> None:
    """本番のティック経路。ループを閉じる前に橋を畳むので、

    アイドルの `pi` が次のティックまで残らない。
    """
    bridge_id, pid, text = pi_rpc_bridge.run_tick(_one_tick("p1"))

    assert text == f"pid={pid}", "run_tick 経由でターンが回っていない"
    assert _dead(pid), f"ティック終了時に子プロセスが残った（pid={pid}）"
    assert pi_rpc_bridge._bridges == {}, "橋が残っている"


def test_same_loop_reuses_one_bridge(stub_command: str) -> None:
    """同じループの中では 1 つ（毎ターン起こすと起動費が乗る）。"""

    async def two_turns() -> tuple[int, int]:
        first = pi_rpc_bridge.get_bridge()
        text: list[str] = []
        async for _sse in first.stream_turn("p1", "one", text_sink=text):
            pass
        second = pi_rpc_bridge.get_bridge()
        return id(first), id(second)

    assert len(set(asyncio.run(two_turns()))) == 1


def test_shutdown_from_another_loop_kills_all(stub_command: str) -> None:
    """`main._shutdown()` は新しいループから畳む。await できなくても殺すこと。"""
    _bridge, pid, _text = asyncio.run(_one_tick("p1"))

    asyncio.run(pi_rpc_bridge.shutdown_bridge())  # 例外を出さない

    assert _dead(pid), f"停止時に子プロセスが残った（pid={pid}）"
    assert pi_rpc_bridge._bridges == {}, "橋が残っている"


@pytest.mark.asyncio
async def test_reader_death_marks_session_exited() -> None:
    """reader が例外で死んだら `exited` を立てる。

    これが無いと、壊れたセッションを掴み続けて毎ターン同じ失敗を繰り返す
    （本番の 7 日間がこれ）。`stream_turn` を本物の経路で通す。
    """
    bridge = PiRpcBridge()

    class _Stdin:
        def write(self, _data: bytes) -> None:
            return None

        async def drain(self) -> None:
            return None

    class _Stdout:
        async def readline(self) -> bytes:
            raise RuntimeError("got Future attached to a different loop")

    class _Proc:
        pid = 1
        stdin = _Stdin()
        stdout = _Stdout()

    # 本物の Process ではないので、属性を差して最小のセッションを作る。
    sess = object.__new__(pi_rpc_bridge._Session)
    sess.proc = cast("asyncio.subprocess.Process", _Proc())
    sess.stderr_task = None
    sess.reader_task = None
    sess.dialogs = {}
    sess.settled = asyncio.Event()
    sess.exited = False

    async def _fake_ensure(_persona: str) -> pi_rpc_bridge._Session:
        return sess

    bridge._ensure_session = _fake_ensure  # type: ignore[method-assign]
    bridge._sessions["p1"] = sess

    async for _sse in bridge.stream_turn("p1", "ping"):
        pass

    assert sess.exited is True, "reader が死んだのに exited が立っていない"
