"""長文記憶のブロック分割と block reach の集約（純関数・決定論的, #395）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

MAX_BLOCK_CHARS = 739
MAX_BLOCKS_PER_RECORD = 512
BLOCK_MIN_CHARS = 739

# block 検索の有界パラメータ
BLOCK_PER_PARENT_CAP = 4
BLOCK_EXAMINED_CAP = 64
BLOCK_RESERVATION = 2

_OPEN_BRACKETS = "（「『([{【〈《"
_CLOSE_BRACKETS = "）」』)]}】〉》"
_SENTENCE_END = "。！？.!?"


def split_blocks(
    text: str,
    max_chars: int = MAX_BLOCK_CHARS,
    max_blocks: int = MAX_BLOCKS_PER_RECORD,
) -> tuple[list[str], bool]:
    """決定論的にブロックへ分割する。

    Returns (blocks, partial)。partial=True は MAX_BLOCKS_PER_RECORD を超えて
    残りを打ち切ったことを示す（advisory BLOCK_INDEX_PARTIAL の根拠）。
    境界は空行 > 改行 > 文末 の優先順。コードフェンス ```` と括弧の内側では
    可能な限り切らない。乱数・時刻は使わない。
    """
    if max_chars <= 0:
        max_chars = MAX_BLOCK_CHARS
    if max_blocks <= 0:
        return [], bool(text)
    src = text or ""
    n = len(src)
    if not src.strip():
        return [], False

    # (end_exclusive, priority) を 1 パスで収集。priority: 空行=3, 改行=2, 文末=1
    breaks: list[tuple[int, int]] = []
    in_fence = False
    depth = 0
    i = 0
    while i < n:
        if src.startswith("```", i):
            in_fence = not in_fence
            i += 3
            continue
        ch = src[i]
        if not in_fence:
            if ch in _OPEN_BRACKETS:
                depth += 1
            elif ch in _CLOSE_BRACKETS:
                depth = max(0, depth - 1)
            elif depth == 0:
                if ch == "\n":
                    prio = 3 if (i > 0 and src[i - 1] == "\n") else 2
                    breaks.append((i + 1, prio))
                elif ch in _SENTENCE_END:
                    breaks.append((i + 1, 1))
        i += 1
    breaks.sort()

    blocks: list[str] = []
    pos = 0
    bi = 0
    partial = False
    while pos < n:
        if n - pos <= max_chars:
            piece = src[pos:].strip()
            if piece:
                blocks.append(piece)
            break
        limit = pos + max_chars
        best_end = -1
        best_prio = -1
        while bi < len(breaks) and breaks[bi][0] <= pos:
            bi += 1
        j = bi
        while j < len(breaks) and breaks[j][0] <= limit:
            end, prio = breaks[j]
            if end > pos and (prio > best_prio or (prio == best_prio and end > best_end)):
                best_prio = prio
                best_end = end
            j += 1
        end = best_end if best_end > pos else limit
        piece = src[pos:end].strip()
        if piece:
            blocks.append(piece)
        pos = end
        if len(blocks) >= max_blocks and pos < n:
            partial = True
            break
    return blocks, partial


def aggregate_block_hits(
    hits: Iterable[tuple[str, float]],
    *,
    examined_cap: int = BLOCK_EXAMINED_CAP,
    per_parent_cap: int = BLOCK_PER_PARENT_CAP,
) -> list[tuple[str, float]]:
    """block hit を親 memory_key に集約する（同一親は最大スコア・寄与は有界）。

    examined_cap 件だけをスコア降順で走査し、親ごとに per_parent_cap 件まで
    採用してから最大スコアを代表値にする。結果はスコア降順。
    """
    ordered = sorted(
        [(str(key), float(score)) for key, score in hits if key],
        key=lambda kv: kv[1],
        reverse=True,
    )[: max(0, examined_cap)]
    counts: dict[str, int] = {}
    best: dict[str, float] = {}
    for key, score in ordered:
        if counts.get(key, 0) >= per_parent_cap:
            continue
        counts[key] = counts.get(key, 0) + 1
        if key not in best or score > best[key]:
            best[key] = score
    return sorted(best.items(), key=lambda kv: kv[1], reverse=True)
