"""G6① の「中断/再開」を実プロセスで固定する（#203）。

計画書の G6 は 2026-11-30 に「②記憶/所持品が未達」で不合格になり、そのまま
止まっている。② は翌日 #181 が達成したが、**G6 を再判定した人はいない**。
再判定できないのは、① の「中断/再開」に自動の証拠が無いからだ——11-30 の
実測は手作業の `kill -9` で、記録は文章にしか残っていない。

ここで固定するのは「プロセスが死んだら、次のターンは新しいプロセスを起こす」。
Pi 本体は要らない。本物の Python をスタブとして起動し、stdout EOF で死なせ、
2ターン目が**別の PID** で走ることを見る。
"""

from __future__ import annotations

import sys
import textwrap

import pytest

from nous.application.chat.pi_rpc_bridge import PiRpcBridge, PiRpcConfig

# 1 プロンプト受けたら自分の PID を 1 行喋って自分から落ちるスタブ。
# 「死ぬ」ことを EOF で観測させるため、agent_settled を出さずに終了する。
STUB = textwrap.dedent(
    '''
    import json, os, sys
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    req = json.loads(line)
    print(json.dumps({
        "type": "message_update",
        "assistantMessageEvent": {"type": "text_delta", "delta": f"pid={os.getpid()}"},
    }), flush=True)
    # agent_settled を出さずに死ぬ = ターン途中で落ちたのと同じ形
    sys.exit(0)
    '''
)


def _write_stub(tmp_path) -> str:
    path = tmp_path / "stub_pi.py"
    path.write_text(STUB, encoding="utf-8")
    return str(path)


async def _run_turn(bridge: PiRpcBridge, persona: str) -> tuple[str, int | None]:
    """1 ターン回して (本文, そのときの PID) を返す。"""
    text: list[str] = []
    async for _sse in bridge.stream_turn(persona, "ping", text_sink=text):
        pass
    sess = bridge._sessions.get(persona)
    return "".join(text), (sess.proc.pid if sess is not None else None)


@pytest.mark.asyncio
async def test_dead_process_is_replaced_on_next_turn(tmp_path) -> None:
    stub = _write_stub(tmp_path)
    bridge = PiRpcBridge(
        PiRpcConfig(
            command=(sys.executable, "-u", stub),
            turn_timeout=10.0,
            dialog_default="cancel",
        )
    )
    try:
        # 1 ターン目: スタブが喋って即死ぬ
        text1: list[str] = []
        async for _sse in bridge.stream_turn("p1", "one", text_sink=text1):
            pass
        pid1 = bridge._sessions["p1"].proc.pid

        # stdout EOF を読み切るのを待つ（exited が立つ）
        sess1 = bridge._sessions["p1"]
        if sess1.reader_task is not None:
            await sess1.reader_task
        assert sess1.exited is True, "死んだのに exited が立っていない"

        # 2 ターン目: 新しいプロセスが起きるはず
        text2: list[str] = []
        async for _sse in bridge.stream_turn("p1", "two", text_sink=text2):
            pass
        pid2 = bridge._sessions["p1"].proc.pid

        assert pid2 != pid1, f"死んだプロセスを使い回した（pid={pid1}）"
        assert text2, "2 ターン目の応答が空（再生成に失敗している）"
    finally:
        await bridge.stop("p1")


@pytest.mark.asyncio
async def test_live_process_is_reused(tmp_path) -> None:
    """死んでいないプロセスは使い回す（毎ターン起こすと起動費が乗る）。"""
    # 落ちずに待ち続けるスタブ
    stub = tmp_path / "stub_alive.py"
    stub.write_text(
        textwrap.dedent(
            '''
            import json, sys
            while True:
                line = sys.stdin.readline()
                if not line:
                    break
                json.loads(line)
                print(json.dumps({
                    "type": "message_update",
                    "assistantMessageEvent": {"type": "text_delta", "delta": "ok"},
                }), flush=True)
                print(json.dumps({"type": "agent_settled"}), flush=True)
            '''
        ),
        encoding="utf-8",
    )
    bridge = PiRpcBridge(
        PiRpcConfig(
            command=(sys.executable, "-u", str(stub)),
            turn_timeout=10.0,
            dialog_default="cancel",
        )
    )
    try:
        text1: list[str] = []
        async for _sse in bridge.stream_turn("p1", "one", text_sink=text1):
            pass
        pid1 = bridge._sessions["p1"].proc.pid

        text2: list[str] = []
        async for _sse in bridge.stream_turn("p1", "two", text_sink=text2):
            pass
        pid2 = bridge._sessions["p1"].proc.pid

        assert pid1 == pid2, f"生きているのに起こし直した（{pid1} → {pid2}）"
        assert "ok" in "".join(text1)
        assert "ok" in "".join(text2)
    finally:
        await bridge.stop("p1")
