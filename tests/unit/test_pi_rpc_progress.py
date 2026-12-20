"""Pi 経路の「進捗と費用」を画面の形に写像する層のテスト（#220）。

旧パイプラインは `tool_call` / `tool_result` / `done.usage` を出していたが、
Pi は `tool_execution_*` と `message_end` を出す。画面は旧経路の形しか
知らないので、橋が写像する。ここが壊れると**ツールカードが出ず、費用が
0 のまま**になる（どちらも無言で起きるので、形を固定しておく）。
"""

from __future__ import annotations

import asyncio
import json

from nous.application.chat.pi_rpc_bridge import (
    PiRpcBridge,
    PiRpcConfig,
    _Session,
    _ToolBudget,
    _usage_from_pi,
)
from nous.application.chat.service import _sum_usage


def _sess() -> _Session:
    sess = object.__new__(_Session)
    sess.dialogs = {}
    sess.settled = asyncio.Event()
    sess.exited = False
    return sess


def _handle(evt: dict, **kwargs) -> list[str]:
    bridge = PiRpcBridge(PiRpcConfig())
    return asyncio.run(bridge._handle_event("herta", _sess(), evt, None, **kwargs))


def _decode(sse: str) -> tuple[str, dict]:
    """SSE 文字列から (type, data) を取り出す。

    `_sse_encode` は `{"type": ..., ...}` を `data:` 1 行に詰める形で、
    `event:` 行は使わない。
    """
    for line in sse.splitlines():
        if line.startswith("data: "):
            data = json.loads(line[len("data: ") :])
            return str(data.pop("type")), data
    raise AssertionError(f"SSE の形が違う: {sse!r}")


class TestToolBudget:
    """旧経路 `inference.py:218` の道具予算を Pi 経路に写したもの（#203）。

    Pi には回数の上限が無いので、数えないと失敗する同じ道具を延々と回して
    費用だけが積まれる。ここが壊れると**無言で青天井**になる。
    """

    def test_zero_means_unlimited(self):
        b = _ToolBudget(0)
        assert [b.exceeded() for _ in range(100)] == [False] * 100

    def test_stops_one_past_the_limit(self):
        b = _ToolBudget(3)
        assert [b.exceeded() for _ in range(5)] == [False, False, False, True, True]

    def test_non_int_falls_back_to_unlimited(self):
        # 設定は JSON 由来。旧経路と同じく int 以外は黙って既定（無制限）へ。
        for bad in (None, "5", 3.5, True):
            assert _ToolBudget(bad).max == 0, f"{bad!r} を上限として解釈した"
            assert _ToolBudget(0, bad).max_rounds == 0, f"{bad!r} をラウンド上限として解釈した"

    def test_rounds_are_counted_independently(self):
        b = _ToolBudget(2, 3)
        assert [b.round_exceeded() for _ in range(4)] == [False, False, False, True]
        # 呼び出し数はラウンドを数えても動かない（別の軸）。
        assert b.count == 0

    def test_negative_is_unlimited(self):
        assert _ToolBudget(-1).max == 0


class TestToolExecution:
    def test_start_becomes_tool_call(self):
        evts = _handle(
            {
                "type": "tool_execution_start",
                "toolCallId": "call_1",
                "toolName": "bash",
                "args": {"command": "ls"},
            }
        )
        assert len(evts) == 1
        name, data = _decode(evts[0])
        assert name == "tool_call"
        assert data == {"name": "bash", "input": {"command": "ls"}, "id": "call_1"}

    def test_start_with_bad_args_falls_back_to_empty(self):
        # args が dict でない場合に画面側で Object.keys(null) が落ちないように
        evts = _handle({"type": "tool_execution_start", "toolCallId": "c", "toolName": "x", "args": None})
        assert _decode(evts[0])[1]["input"] == {}

    def test_end_truncates_to_max_chars(self):
        """大きな道具出力を切り捨てる（旧経路 `inference.py:503` と同じ）。

        切らないと、`service.py` の `_collect_segment` が出力をそのまま
        `segments` に保存し、履歴の再読込で毎回全量が返る。例外は出ない。
        """
        big = "x" * 10000
        evts = _handle(
            {
                "type": "tool_execution_end",
                "toolCallId": "c",
                "toolName": "bash",
                "result": {"content": [{"type": "text", "text": big}]},
            },
            tool_result_max_chars=4000,
        )
        body = _decode(evts[0])[1]["result"]["content"]
        assert len(body) < len(big), "切っていない"
        assert body.endswith("chars remaining]"), "切り詰めた印が無い"
        assert body.startswith("x" * 4000), "先頭が失われている"

    def test_end_keeps_short_result_intact(self):
        """上限以下は改変しない（余計な接尾辞を付けない）。"""
        evts = _handle(
            {
                "type": "tool_execution_end",
                "toolCallId": "c",
                "toolName": "bash",
                "result": {"content": [{"type": "text", "text": "short"}]},
            },
            tool_result_max_chars=4000,
        )
        assert _decode(evts[0])[1]["result"] == {"content": "short"}

    def test_end_becomes_tool_result_with_text(self):
        evts = _handle(
            {
                "type": "tool_execution_end",
                "toolCallId": "call_1",
                "toolName": "bash",
                "result": {"content": [{"type": "text", "text": "a\nb"}]},
                "isError": False,
            }
        )
        name, data = _decode(evts[0])
        assert name == "tool_result"
        assert data == {"name": "bash", "result": {"content": "a\nb"}, "id": "call_1"}

    def test_end_error_marks_failure(self):
        """失敗は `result.error` で伝える。画面はこれで赤くする（dev.js の settle）。"""
        evts = _handle(
            {
                "type": "tool_execution_end",
                "toolCallId": "c",
                "toolName": "bash",
                "result": {"content": [{"type": "text", "text": "boom"}]},
                "isError": True,
            }
        )
        assert _decode(evts[0])[1]["result"] == {"error": "boom"}

    def test_toolcall_delta_is_not_a_tool_call(self):
        """`message_update` の `toolcall_*` は引数の組み立て途中で、実行の開始ではない。

        両方を tool_call にすると同じ呼び出しが二重に並ぶ（実測）。
        """
        evts = _handle(
            {
                "type": "message_update",
                "assistantMessageEvent": {"type": "toolcall_start", "toolCallId": "c"},
            }
        )
        assert evts == []


class TestUsage:
    def test_pi_usage_maps_to_legacy_keys(self):
        usage = _usage_from_pi(
            {
                "input": 22784,
                "output": 450,
                "totalTokens": 33346,
                "cost": {"total": 0.003717936},
            }
        )
        assert usage == {
            "prompt_tokens": 22784,
            "completion_tokens": 450,
            "total_tokens": 33346,
            "cost_usd": 0.003718,
        }

    def test_cost_is_taken_from_pi_not_recomputed(self):
        """Pi の `cost.total` は既に USD。単価が未設定でも金額が出る。"""
        usage = _usage_from_pi({"input": 1, "output": 1, "cost": {"total": 0.5}})
        assert usage is not None
        assert usage["cost_usd"] == 0.5

    def test_zero_cost_is_omitted(self):
        """0 を入れると「無料で走った」と読めるが、実際は「分からない」（#213 A）。"""
        usage = _usage_from_pi({"input": 5, "output": 0})
        assert usage is not None
        assert "cost_usd" not in usage

    def test_empty_usage_is_none(self):
        assert _usage_from_pi({}) is None
        assert _usage_from_pi(None) is None
        assert _usage_from_pi({"input": 0, "output": 0}) is None

    def test_cache_read_and_write_are_mapped(self):
        usage = _usage_from_pi({"input": 10, "output": 2, "cacheRead": 121000, "cacheWrite": 300})
        assert usage == {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "cache_read_tokens": 121000,
            "cache_write_tokens": 300,
        }

    def test_zero_cache_is_omitted(self):
        usage = _usage_from_pi({"input": 5, "output": 1, "cacheRead": 0, "cacheWrite": 0})
        assert usage is not None
        assert "cache_read_tokens" not in usage
        assert "cache_write_tokens" not in usage

    def test_message_end_feeds_usage_sink(self):
        sink: list[dict] = []
        evts = _handle(
            {
                "type": "message_end",
                "message": {"role": "assistant", "usage": {"input": 10, "output": 2, "cost": {"total": 0.01}}},
            },
            usage_sink=sink,
        )
        assert evts == []
        assert sink == [{"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12, "cost_usd": 0.01}]

    def test_user_message_end_does_not_feed_usage(self):
        sink: list[dict] = []
        _handle({"type": "message_end", "message": {"role": "user", "usage": {"input": 5}}}, usage_sink=sink)
        assert sink == []


class TestSumUsage:
    def test_sums_across_assistant_messages(self):
        """1 ターンに assistant は複数来る（ツールの前後）。合算しないと安く出る。"""
        got = _sum_usage(
            [
                {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12, "cost_usd": 0.001},
                {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6, "cost_usd": 0.002},
            ]
        )
        assert got == {
            "prompt_tokens": 15,
            "completion_tokens": 3,
            "total_tokens": 18,
            "cost_usd": 0.003,
        }

    def test_no_cost_key_when_all_zero(self):
        got = _sum_usage([{"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}])
        assert got is not None
        assert "cost_usd" not in got

    def test_sums_cache_tokens(self):
        got = _sum_usage(
            [
                {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "total_tokens": 12,
                    "cache_read_tokens": 100,
                    "cache_write_tokens": 10,
                },
                {
                    "prompt_tokens": 5,
                    "completion_tokens": 1,
                    "total_tokens": 6,
                    "cache_read_tokens": 50,
                    "cache_write_tokens": 5,
                },
            ]
        )
        assert got is not None
        assert got["cache_read_tokens"] == 150
        assert got["cache_write_tokens"] == 15

    def test_cache_keys_omitted_when_zero(self):
        got = _sum_usage([{"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}])
        assert got is not None
        assert "cache_read_tokens" not in got
        assert "cache_write_tokens" not in got

    def test_empty_is_none(self):
        assert _sum_usage([]) is None


class _FakeStdin:
    """`_write` が要求する write/drain だけを持つ。送ったものを記録する。"""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def write(self, raw: bytes) -> None:
        self.sent.append(json.loads(raw.decode("utf-8")))

    async def drain(self) -> None:
        return None


class _FakeProc:
    """`stream_turn` が触る stdout/stdin だけを持つ偽プロセス。"""

    def __init__(self, lines: list[str]) -> None:
        self.stdin = _FakeStdin()
        self._lines = [ln.encode("utf-8") + b"\n" for ln in lines]
        self.stdout = self

    async def readline(self) -> bytes:
        return self._lines.pop(0) if self._lines else b""


def _events(n_calls: int) -> list[str]:
    """`tool_execution_start` を n 回出してから終端する JSONL 列。"""
    out = []
    for i in range(n_calls):
        out.append(json.dumps({"type": "tool_execution_start", "toolCallId": f"c{i}", "toolName": "bash", "args": {}}))
    out.append(json.dumps({"type": "agent_settled"}))
    return out


def _run_with_budget(n_calls: int, max_tool_calls: int) -> tuple[list[str], _FakeProc]:
    bridge = PiRpcBridge(PiRpcConfig())
    proc = _FakeProc(_events(n_calls))
    sess = _Session(proc=proc)  # type: ignore[arg-type]
    bridge._sessions["herta"] = sess

    async def go() -> list[str]:
        return [sse async for sse in bridge.stream_turn("herta", "hi", max_tool_calls=max_tool_calls)]

    return asyncio.run(go()), proc


class TestBudgetAbortsTheTurn:
    """上限を超えたら**実際に `abort` を送って**ターンを終える（#203）。

    数えるだけで送らないと、モデルは同じ道具を回し続け費用だけ積む。
    """

    def test_abort_is_sent_when_over_budget(self):
        out, proc = _run_with_budget(n_calls=5, max_tool_calls=2)
        aborts = [p for p in proc.stdin.sent if p.get("type") == "abort"]
        assert len(aborts) == 1, f"abort を送っていない: {proc.stdin.sent}"
        errors = [d for t, d in (_decode(s) for s in out) if t == "error"]
        assert errors and "上限" in errors[0]["message"]

    def test_turn_stops_at_the_limit(self):
        """3 回目以降の `tool_execution_start` は転送されない（打ち切る）。"""
        out, _ = _run_with_budget(n_calls=5, max_tool_calls=2)
        calls = [d for t, d in (_decode(s) for s in out) if t == "tool_call"]
        assert len(calls) == 3, f"打ち切りが効いていない: {len(calls)} 件転送された"

    def test_no_abort_when_under_budget(self):
        out, proc = _run_with_budget(n_calls=2, max_tool_calls=2)
        assert not [p for p in proc.stdin.sent if p.get("type") == "abort"]
        assert not [d for t, d in (_decode(s) for s in out) if t == "error"]

    def test_zero_budget_never_aborts(self):
        out, proc = _run_with_budget(n_calls=8, max_tool_calls=0)
        assert not [p for p in proc.stdin.sent if p.get("type") == "abort"]
        assert len([d for t, d in (_decode(s) for s in out) if t == "tool_call"]) == 8


def _round_events(n_rounds: int) -> list[str]:
    """`turn_start` を n 回出す列（1 ラウンド = Pi のモデル呼び出し 1 回）。"""
    out = [json.dumps({"type": "turn_start"}) for _ in range(n_rounds)]
    out.append(json.dumps({"type": "agent_settled"}))
    return out


def _run_with_rounds(n_rounds: int, max_tool_rounds: int) -> tuple[list[str], _FakeProc]:
    bridge = PiRpcBridge(PiRpcConfig())
    proc = _FakeProc(_round_events(n_rounds))
    bridge._sessions["herta"] = _Session(proc=proc)  # type: ignore[arg-type]

    async def go() -> list[str]:
        return [sse async for sse in bridge.stream_turn("herta", "hi", max_tool_rounds=max_tool_rounds)]

    return asyncio.run(go()), proc


class TestRoundBudgetAbortsTheTurn:
    """旧経路のラウンド上限（`inference.py:102`）を Pi へ写したもの（#203）。

    呼び出し数の上限だけでは足りない: 1 ラウンドに 1 回だけ道具を呼ぶモデルは
    呼び出し予算の範囲で回り続け、**モデル呼び出しの費用**が積み上がる。
    ここが壊れると無言で青天井に戻る。
    """

    def test_abort_is_sent_when_over_rounds(self):
        out, proc = _run_with_rounds(n_rounds=5, max_tool_rounds=2)
        aborts = [p for p in proc.stdin.sent if p.get("type") == "abort"]
        assert len(aborts) == 1, f"abort を送っていない: {proc.stdin.sent}"
        errors = [d for t, d in (_decode(s) for s in out) if t == "error"]
        assert errors and "ラウンド" in errors[0]["message"]

    def test_no_abort_when_under_rounds(self):
        out, proc = _run_with_rounds(n_rounds=2, max_tool_rounds=2)
        assert not [p for p in proc.stdin.sent if p.get("type") == "abort"]
        assert not [d for t, d in (_decode(s) for s in out) if t == "error"]

    def test_zero_rounds_means_unlimited(self):
        out, proc = _run_with_rounds(n_rounds=8, max_tool_rounds=0)
        assert not [p for p in proc.stdin.sent if p.get("type") == "abort"]
        assert not [d for t, d in (_decode(s) for s in out) if t == "error"]
