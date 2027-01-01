"""旧パイプラインの道具が Pi 経路にも届くかを数える（#203 の削除前に）。

背景: 旧ターン（``pipeline/inference.py``）を消すと、そこでモデルに渡していた
道具も一緒に消える。Pi 経路の道具は**別の経路**で届く:

- ``pi/extensions/nous-events.ts`` が ``registerMcpServer("nous", ...)`` で
  nous の MCP を登録し、``MCP_TOOLS`` の8本を direct 公開する
- 残りは Pi 自身の組み込み（read / bash / edit / write / web_search /
  fetch_content など）

つまり「消してよいか」は **道具の集合の差分**で決まる。ここではレジストリの
builtin 面（旧パイプラインが ``registry.get_visible_tools()`` で渡していた面）を
正とし、Pi 経路から届かないものを ``_KNOWN_GAPS`` に列挙する。

検査しないこと: 実際にモデルが呼べたか（それは ``verify_deploy.py`` が
セッション JSONL を見て確かめる）。ここは静的な集合の比較だけ。
"""

from __future__ import annotations

import re
from pathlib import Path

from nous.domain.tools.registry import tool_names

ROOT = Path(__file__).resolve().parents[2]
NOUS_EVENTS = ROOT / "pi" / "extensions" / "nous-events.ts"

#: Pi 自身の組み込み道具のうち、旧パイプラインの同名道具を置き換えられるもの。
#: 実測（2026-12-04）: `pi -p` に道具名を挙げさせて確認。
_PI_BUILTIN_EQUIVALENTS: frozenset[str] = frozenset({"web_search", "fetch_content"})

#: 旧 builtin ツールを、Pi 経路で公開している統合 MCP ツールが担う対応表。
_COVERED_BY_MCP_ACTION: dict[str, str] = {
    "item_add": "item_manage",
    "item_equip": "item_manage",
    "item_search": "item_manage",
}

#: Pi が**道具以外の機構**で担うもの。値はその機構の説明。
_COVERED_BY_PI_MECHANISM: dict[str, str] = {
    # Pi は agentDir/skills と cwd/.pi/skills の SKILL.md を読み、name と
    # description をシステムプロンプトに載せる（dist/core/skills.d.ts）。nous の
    # スキルは同じ形式なので変換は不要。本文は Pi の `read` で開ける。
    # 実体は `pi_rpc_bridge.py` の `_link_skills()`。
    "invoke_skill": "Pi のネイティブスキル機構（agentDir/skills → プロンプト注入 + read）",
    "list_skills": "同上（プロンプトに name/description が並ぶ）",
    # move は apply_move の薄いラッパで、同じ `apply_move` を update_context
    # (environment=…) が呼んでいる（`_tools_persona.py:332`）。
    "move": "update_context(environment=…) が同じ apply_move を呼ぶ",
    # search_tools は旧経路の遅延読み込み用。Pi は MCP_TOOLS を direct 公開
    # するので探索の口が要らない（`nous-events.ts:246`）。
    "search_tools": "Pi は道具を direct 公開するので探索無用",
}

#: Pi 経路から**どの手段でも**届かない旧道具と、その理由。
#: 届くようにしたらここから消す（消し忘れるとテストが落ちる。それが狙い）。
_KNOWN_GAPS: dict[str, str] = {}


#: 旧ターン経路専用の道具。旧経路を消すときに一緒に消える（移植しない）。
#: 「届かない」ではなく「要らなくなる」もの。
_DIES_WITH_LEGACY_PIPELINE: frozenset[str] = frozenset()


def _mcp_tools_from_extension() -> set[str]:
    """``nous-events.ts`` の ``MCP_TOOLS`` を読む（正本はコード）。"""
    src = NOUS_EVENTS.read_text(encoding="utf-8")
    match = re.search(r"export const MCP_TOOLS = \[(.*?)\] as const;", src, re.S)
    assert match, "MCP_TOOLS が nous-events.ts から読めない（形が変わった？）"
    return set(re.findall(r'"([a-z_]+)"', match.group(1)))


def _legacy_surface() -> set[str]:
    return set(tool_names("builtin"))


def test_registered_mcp_tools_are_real_tools() -> None:
    """拡張が direct 公開している名前が、nous の MCP 面に実在するか。

    typo や改名があると、モデルには「あるはずの道具」が見えて呼ぶと落ちる。
    """
    mcp_surface = set(tool_names("mcp"))
    declared = _mcp_tools_from_extension()
    unknown = declared - mcp_surface
    assert not unknown, f"nous-events.ts が MCP 面に無い道具を公開している: {sorted(unknown)}"


def test_every_legacy_tool_reaches_pi_or_is_a_known_gap() -> None:
    """旧 builtin 面の全道具が、Pi 経路から届くか欠けとして記録されているか。

    新しい道具を builtin 面に足したのに Pi 側を追いかけなかったら、ここで落ちる。
    """
    reachable = (
        _mcp_tools_from_extension()
        | _PI_BUILTIN_EQUIVALENTS
        | set(_COVERED_BY_MCP_ACTION)
        | set(_COVERED_BY_PI_MECHANISM)
        | _DIES_WITH_LEGACY_PIPELINE
    )
    unreachable = _legacy_surface() - reachable
    unrecorded = unreachable - set(_KNOWN_GAPS)
    assert not unrecorded, (
        f"旧 builtin 面にあるが Pi 経路から届かず、欠けとしても記録されていない: {sorted(unrecorded)}"
    )


def test_covered_by_pi_mechanism_are_not_also_mcp_tools() -> None:
    """別機構で担うと書いたものを、二重に MCP へ載せていないか。

    両方あるとモデルに同じ能力が2つ見え、どちらを選ぶかが不安定になる。
    """
    doubled = sorted(set(_COVERED_BY_PI_MECHANISM) & _mcp_tools_from_extension())
    assert not doubled, f"別機構で担うのに MCP にも載っている（どちらかを消す）: {doubled}"


def test_covered_by_mcp_action_targets_are_exposed() -> None:
    """統合先として書いた MCP ツールが、実際に Pi 経路で公開されているか。"""
    missing = sorted(set(_COVERED_BY_MCP_ACTION.values()) - _mcp_tools_from_extension())
    assert not missing, f"対応表の統合先が MCP_TOOLS に無い: {missing}"


def test_known_gaps_are_still_gaps() -> None:
    """``_KNOWN_GAPS`` に書いた欠けが、実はもう届くようになっていないか。

    届くようになったら辞書から消す。残すと「まだ欠けている」という嘘になる。
    """
    reachable = (
        _mcp_tools_from_extension()
        | _PI_BUILTIN_EQUIVALENTS
        | set(_COVERED_BY_MCP_ACTION)
        | set(_COVERED_BY_PI_MECHANISM)
        | _DIES_WITH_LEGACY_PIPELINE
    )
    stale = sorted(set(_KNOWN_GAPS) & reachable)
    assert not stale, f"もう Pi から届くので _KNOWN_GAPS から消すこと: {stale}"


def test_known_gaps_exist_in_legacy_surface() -> None:
    """欠けとして書いた名前が、そもそも旧 builtin 面に実在するか（消し残し検出）。"""
    gone = sorted(set(_KNOWN_GAPS) - _legacy_surface())
    assert not gone, f"旧 builtin 面から消えた道具が _KNOWN_GAPS に残っている: {gone}"
