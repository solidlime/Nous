"""身体の数値から「行動の傾向」を 1〜2 文にする（助言専用・強制はしない）。

身体の数値（``fatigue`` 等）はそのまま状態ブロックに出ているが、LLM は数字を
読んでも行動に結びつけないことがある。閾値をまたいだ時だけ**短い助言**を添える。
制約ではないので、本人が無視しても何も起きない（移動を拒否したりはしない）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nous.domain.persona.entities import PersonaState

# (属性, 比較, 閾値, 助言) — 上から順に最大 2 件だけ採る（注入を膨らませない）
_RULES: tuple[tuple[str, str, float, str], ...] = (
    ("fatigue", ">=", 0.75, "強い疲労がある（長い移動や連続作業は重い）"),
    ("pain", ">=", 0.50, "痛みがある"),
    ("warmth", "<=", 0.30, "身体が冷えている"),
    ("arousal", ">=", 0.80, "覚醒が高く落ち着かない"),
    ("fatigue", ">=", 0.55, "疲れが溜まっている"),
)

_MAX_HINTS = 2


def body_action_hint(state: PersonaState | None) -> str | None:
    """閾値を超えた項目の助言を 1 行にまとめる。該当なしは ``None``。"""
    if state is None:
        return None
    hints: list[str] = []
    for key, op, threshold, text in _RULES:
        if len(hints) >= _MAX_HINTS:
            break
        try:
            value = getattr(state, key, None)
            if value is None:
                continue
            number = float(value)
        except (TypeError, ValueError):
            continue
        if (op == ">=" and number >= threshold) or (op == "<=" and number <= threshold):
            hints.append(text)
    return " / ".join(hints) if hints else None


#: (op, 閾値, 感覚語) — 各メトリクス内は上から順に最初に当たった 1 句だけ採る。
_NARRATIVE_RULES: dict[str, tuple[tuple[str, float, str], ...]] = {
    "pain": (
        (">=", 0.60, "強い痛みがある"),
        (">=", 0.30, "少し痛みがある"),
        (">=", 0.10, "かすかな違和感がある"),
    ),
    "fatigue": (
        (">=", 0.75, "かなり疲れて体が重い"),
        (">=", 0.55, "少し疲れが溜まっている"),
        (">=", 0.35, "うっすら疲れがある"),
    ),
    "warmth": (
        ("<=", 0.25, "手先が冷えている"),
        ("<=", 0.35, "少し肌寒い"),
        (">=", 0.75, "体が火照っている"),
        (">=", 0.65, "体が暖かい"),
    ),
    "arousal": (
        (">=", 0.75, "気が立って落ち着かない"),
        (">=", 0.45, "やや高ぶっている"),
    ),
    "heart_rate": (
        (">=", 0.75, "脈が速い"),
        (">=", 0.65, "少し鼓動が早い"),
        ("<=", 0.25, "脈が静かで緩やか"),
    ),
}

_NARRATIVE_ORDER: tuple[str, ...] = ("pain", "fatigue", "warmth", "arousal", "heart_rate")
_MAX_NARRATIVE_PHRASES = 3


def _numeric(value: object) -> float | None:
    """int/float のみ数値として扱う（bool・None・MagicMock は除外）。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def format_body_narrative(state: PersonaState | None) -> str:
    """身体の数値を短い日本語の感覚叙述に落とす（数字を読ませない）。"""
    if state is None:
        return ""
    metrics = {key: num for key in _NARRATIVE_ORDER if (num := _numeric(getattr(state, key, None))) is not None}
    if not metrics:
        return ""
    phrases: list[str] = []
    for key in _NARRATIVE_ORDER:
        if key not in metrics:
            continue
        number = metrics[key]
        for op, threshold, phrase in _NARRATIVE_RULES[key]:
            if (op == ">=" and number >= threshold) or (op == "<=" and number <= threshold):
                phrases.append(phrase)
                break
    if phrases:
        return "、".join(phrases[:_MAX_NARRATIVE_PHRASES])
    return "落ち着いている"
