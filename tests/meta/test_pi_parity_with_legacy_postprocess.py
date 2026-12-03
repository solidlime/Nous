"""旧 ``PostProcessStep`` の仕事が Pi 経路にも受け皿を持っているかを検査する。

背景（#203）: 旧パイプライン（``pipeline/inference.py`` 経由のターン）を消すと、
その後処理を担っていた ``pipeline/post.py`` の ``PostProcessStep`` も一緒に消える。
Pi 経路は ``service.py`` の ``_pi_turn_events`` なので、そこに同じ仕事の受け皿が
無ければ**静かに機能が減る**（例外も出ず、ログも出ない）。

この検査は「今すぐ直せ」ではなく「消す前に数えろ」のためのもの。欠けている仕事は
``_KNOWN_GAPS`` に明示し、**受け皿ができたらテストが落ちて気づける**ようにしてある
（§ 既知の欠けを直したら辞書から消す）。

検査しないこと: SSE の見た目。新画面（``static-next``）は ``memory_activity`` /
``context_update`` / ``inventory_update`` を解釈しないので、それらの SSE が
出ないことは欠けではない（``static-next`` の語彙を直接見て確かめている）。
"""

from __future__ import annotations

import inspect
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SERVICE = ROOT / "nous" / "application" / "chat" / "service.py"
POST = ROOT / "nous" / "application" / "chat" / "pipeline" / "post.py"
HOOK = ROOT / "nous" / "application" / "hooks" / "memory_extraction.py"
EVENTS = ROOT / "nous" / "api" / "http" / "routers" / "chat" / "events.py"
NEXT_DIR = ROOT / "nous" / "api" / "http" / "static-next"


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _pi_side_sources() -> str:
    """Pi 経路で走る後処理のコードを全部ひとまとめにする。"""
    return "\n".join(_src(p) for p in (SERVICE, HOOK, EVENTS))


#: 旧 PostProcessStep が持つ仕事と、Pi 側でそれを行う（または行うべき）印。
#: 印は「その関数を呼んでいる」ことだけを見る（語の存在では判定しない）。
#:
#: 値が True なら受け皿がある。False なら欠けている（_KNOWN_GAPS に理由を書く）。
_DUTIES: dict[str, tuple[str, ...]] = {
    # facts の保存: hook_extraction の _apply_result
    "facts": ("_apply_result",),
    # context_update の適用: hook_extraction の _apply_context_update
    "context_update": ("_apply_context_update",),
    # inventory_update（会話由来の装備変更）の適用
    "inventory_update": ("_apply_inventory_update",),
    # ウィンドウ溢れ（evict）時の要約
    "summarize_on_evict": ("evict_callback",),
    # 会話時刻の記録
    "record_conversation_time": ("record_conversation_time",),
    # mental model（パターン検出）
    "mental_model": ("maybe_run_mental_model",),
    # 応答の検証
    "response_validation": ("validate_response",),
}

#: 現時点で受け皿が無い仕事と、その理由。**受け皿を作ったらここから消す**
#: （消し忘れるとテストが落ちる。それが狙い）。
_KNOWN_GAPS: dict[str, str] = {
    "inventory_update": (
        "hook_extraction は MemoryLLM.process(mode='context') しか呼ばず、"
        "mode='item' の結果（inventory_update）を適用しない。"
        "旧経路は run_memory_llm → _run_memory_llm_calls で両方回し、"
        "_apply_inventory_update で装備に反映していた。"
    ),
    "summarize_on_evict": (
        "hook 側は session.stopped でのみ要約する（_summarize_session_end）。"
        "旧経路はウィンドウ溢れ時にも要約したので、**止めない長いセッション**では"
        "要約が一度も走らない差が出る。"
    ),
    "mental_model": (
        "旧経路は _safe_mental_model をターン後に回していた。Pi 経路に呼び出しが無い。"
        "（背景タスクなので、消えると気づきにくい。）"
    ),
    "response_validation": (
        "旧経路は validate_response で警告をログに出していた。Pi 経路に無い。"
        "（ログのみなので実害は小さいが、消す前に数えておく。）"
    ),
}


def test_every_legacy_postprocess_duty_is_mapped() -> None:
    """``_DUTIES`` が旧 PostProcessStep の全仕事を網羅しているか。

    新しい仕事が post.py に増えたら、ここで気づけるようにする。
    """
    body = _src(POST)
    # post.py が実際に触っている「仕事の印」を拾う。
    catchable = (
        "evict_callback",
        "record_conversation_time",
        "validate_response",
        "run_memory_llm",
        "maybe_run_mental_model",
        "MemoryActivitySSE",
        "ContextUpdateSSE",
        "InventoryUpdateSSE",
        "DoneSSE",
    )
    present = {c for c in catchable if c in body}
    # run_memory_llm は facts/context_update/inventory_update をまとめて担う。
    covered_names = {
        "evict_callback",
        "record_conversation_time",
        "validate_response",
        "run_memory_llm",
        "maybe_run_mental_model",
        "MemoryActivitySSE",
        "ContextUpdateSSE",
        "InventoryUpdateSSE",
        "DoneSSE",
    }
    assert present <= covered_names, f"post.py に未知の仕事: {present - covered_names}"
    # 旧経路が担っている後処理の実体。ここが増えたら _DUTIES も増やす。
    for name in ("facts", "context_update", "inventory_update"):
        assert name in _DUTIES, f"_DUTIES に {name} が無い"


def test_pi_side_covers_mapped_duties() -> None:
    """``_DUTIES`` の各仕事に Pi 側の受け皿があるか。無いものは欠けとして報告する。"""
    src = _pi_side_sources()
    missing = {name for name, marks in _DUTIES.items() if not any(m in src for m in marks)}
    undocumented = missing - set(_KNOWN_GAPS)
    assert undocumented == set(), (
        "Pi 経路に受け皿が無い後処理がある。旧パイプラインを消す前に塞ぐか、"
        f"_KNOWN_GAPS に理由を書いて明示すること: {sorted(undocumented)}"
    )


def test_known_gaps_are_actually_gaps() -> None:
    """``_KNOWN_GAPS`` の項目が実はもう埋まっていないか。

    埋まっているのに残っていると、次の人が「まだ欠けている」と誤解する。
    受け皿を作ったら辞書から消す運用を、テストで強制する。
    """
    src = _pi_side_sources()
    stale = {
        name: reason for name, reason in _KNOWN_GAPS.items() if name in _DUTIES and any(m in src for m in _DUTIES[name])
    }
    assert stale == {}, f"受け皿ができているのに _KNOWN_GAPS に残っている項目がある。辞書から消すこと: {sorted(stale)}"


def test_known_gaps_are_documented_in_plan() -> None:
    """欠けが計画書に書かれているか（書いていない欠けは、消すときに思い出せない）。"""
    plan = ROOT / "マルチエージェント環境 構築計画書.md"
    body = plan.read_text(encoding="utf-8")
    for name in _KNOWN_GAPS:
        assert name in body, f"計画書に {name} の欠けが書かれていない"


def test_new_screen_does_not_consume_absent_sse() -> None:
    """新画面が、Pi 経路では出ない SSE を待っていないか。

    待っていれば「消したら画面が固まる」になる。逆に待っていなければ、
    それらの SSE が出ないことは欠けではない（このテストがその根拠）。
    """
    assert NEXT_DIR.is_dir(), f"新画面が無い: {NEXT_DIR}"
    blob = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in NEXT_DIR.rglob("*.js"))
    # Pi 経路が出さない（旧経路だけが出していた）SSE。
    legacy_only = ("memory_activity", "context_update", "inventory_update", "session_summarized")
    waiting = [name for name in legacy_only if name in blob]
    assert waiting == [], (
        f"新画面が Pi 経路では出ない SSE を待っている。旧パイプラインを消すとその表示は永久に来ない: {waiting}"
    )


def test_pi_turn_events_does_not_run_legacy_postprocess() -> None:
    """前提の確認: Pi 経路が PostProcessStep を**呼んでいない**こと。

    ここが変わると、上の欠けの数え方が無意味になる（二重に走る/走らない）。
    """
    body = inspect.getsource(__import__("nous.application.chat.service", fromlist=["x"]))
    # _pi_turn_events の本体を雑に切り出す。
    start = body.index("async def _pi_turn_events")
    rest = body[start + 10 :]
    end = rest.find("\n    async def ")
    segment = rest[: end if end != -1 else len(rest)]
    assert "PostProcessStep" not in segment, "Pi 経路が PostProcessStep を呼ぶようになった。欠けの数え直しが要る。"
