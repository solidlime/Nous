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
_PI_BUILTIN_EQUIVALENTS: frozenset[str] = frozenset(
    {"web_search", "fetch_content"}
)

#: Pi 経路から届かない旧道具と、その理由。**届くようにしたらここから消す**
#: （消し忘れるとテストが落ちる。それが狙い）。
_KNOWN_GAPS: dict[str, str] = {
    "image_generate": (
        "builtin/http 面にしか無く MCP 面に無い。Pi から呼ぶには nous MCP に"
        "道具を足すか、画像生成を Pi 拡張にする必要がある"
    ),
    "invoke_skill": "builtin/http 面のみ。スキル機構は Pi 側に無い",
    "list_skills": "同上",
    "move": (
        "builtin/http 面のみ。ただし実体は update_context(environment=…) の"
        "薄いラッパなので、Pi は update_context で代替できる（意味は同じ）"
    ),
    "schedule_task": (
        "builtin/http 面のみ。かつ実装が `chat()`（旧経路）を直接呼ぶので、"
        "旧経路を消すと自発ターンが死ぬ（`tools/schedule.py:250`）"
    ),
    "search_tools": "builtin 面のみ。Pi 側の道具探索は Pi 自身の機構を使う",
}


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
    reachable = _mcp_tools_from_extension() | _PI_BUILTIN_EQUIVALENTS
    unreachable = _legacy_surface() - reachable
    unrecorded = unreachable - set(_KNOWN_GAPS)
    assert not unrecorded, (
        "旧 builtin 面にあるが Pi 経路から届かず、欠けとしても記録されていない: "
        f"{sorted(unrecorded)}"
    )


def test_known_gaps_are_still_gaps() -> None:
    """``_KNOWN_GAPS`` に書いた欠けが、実はもう届くようになっていないか。

    届くようになったら辞書から消す。残すと「まだ欠けている」という嘘になる。
    """
    reachable = _mcp_tools_from_extension() | _PI_BUILTIN_EQUIVALENTS
    stale = sorted(set(_KNOWN_GAPS) & reachable)
    assert not stale, f"もう Pi から届くので _KNOWN_GAPS から消すこと: {stale}"


def test_known_gaps_exist_in_legacy_surface() -> None:
    """欠けとして書いた名前が、そもそも旧 builtin 面に実在するか（消し残し検出）。"""
    gone = sorted(set(_KNOWN_GAPS) - _legacy_surface())
    assert not gone, f"旧 builtin 面から消えた道具が _KNOWN_GAPS に残っている: {gone}"
