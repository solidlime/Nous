#!/usr/bin/env python3
"""旧 /dashboard の削除ゲートを実測する（計画書 8章 改訂23）。

5群の各操作について「新画面（`static-next`）がその API を呼んでいるか」を静的に調べる。
計画書の判定基準はこれで、テストが緑かどうかでは判定しない。

    python scripts/parity_dashboard.py

1群でも欠ければ「残す」が正しい答え。出力の最後にその判定を出す。

限界（これは計器であって証明ではない）:
- 経路の**参照**しか見ない。呼んだ結果が画面に出るかは見ない。
- ただし「絵が本体」の操作には `Operation.draws` で描画の証拠を要求できる。
  関係グラフがこれで、canvas 描画と wiring 購読の語を要求する。これが無かった
  ために「API は呼ぶがグラフを描かない」を 4/4 と誤判定した（#223）。
- 描画の検査も**語の有無**であって、実際に絵が出るかは見ない。
- メソッドは経路の直前 240 文字から推定する。取り違えれば誤検出しうる。
- 「サーバーが要求を出すか」（1群の pi 経路）は別の検査で、ここでは
  承認の語彙が pi 経路にあるかだけを見る。
  pi 経路の承認点は橋（`pi_rpc_bridge.py`）ではなく Pi の `tool_call` フック
  （`pi/extensions/approval-gate.ts`, #204）に置かれている。橋に語が無いことを
  もって「承認点が無い」と判定すると偽の閉ゲートになる。
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEXT = ROOT / "nous" / "api" / "http" / "static-next"
LEGACY_PIPELINE = ROOT / "nous" / "application" / "chat" / "pipeline" / "inference.py"
PI_BRIDGE = ROOT / "nous" / "application" / "chat" / "pi_rpc_bridge.py"
PI_APPROVAL_GATE = ROOT / "pi" / "extensions" / "approval-gate.ts"

# 呼び出しのヘルパ名（core.js の get/post/put/del/upload）
_CALL_RE = re.compile(r"\b(get|post|put|del|upload)\s*\(\s*$")
_PATH_RE = re.compile(r"[\"'`](/api/[^\"'`]*)")
# `href: path` / `href="..."` はブラウザがそのまま GET する。コールバックを経ないので
# 上のヘルパ推定では拾えない（メディアのアバター取得がこれで偽陰性になった）。
_LINK_RE = re.compile(r"\bhref\s*[:=]\s*\S*$")
_LOOKBACK = 240


@dataclass(frozen=True)
class Operation:
    """1つの操作。`path` はルート宣言の雛形。

    `draws` は「この操作は絵を伴う」と宣言する欄。指定すると、呼び出し元の
    ファイル（と相対 import 先）にその文字列が**全部**無ければ MISS にする。
    これが無いと「API を呼んでいるが描いていない」を見逃す。実際に
    関係グラフで見逃した（#223）: 旧計器は `GET /api/graph` の参照だけを見て
    4/4 と判定したが、画面は辺の本数を並べるだけでグラフを描いていなかった。
    """

    group: str
    name: str
    method: str
    path: str
    note: str = ""
    draws: tuple[str, ...] = ()


REQUIRED: tuple[Operation, ...] = (
    # 1群 承認キュー。UI は #194 で入った。サーバー側（pi 経路）は別検査。
    Operation("1 承認キュー", "承認への応答", "POST", "/api/chat/{persona}/approval"),
    # 2群 記憶の運用
    Operation("2 記憶の運用", "一覧", "GET", "/api/memories/{persona}"),
    Operation("2 記憶の運用", "新規", "POST", "/api/memories/{persona}"),
    Operation("2 記憶の運用", "編集", "PUT", "/api/memories/{persona}/{key}"),
    Operation("2 記憶の運用", "削除", "DELETE", "/api/memories/{persona}/{key}"),
    Operation("2 記憶の運用", "高度検索", "GET", "/api/search/{persona}"),
    Operation("2 記憶の運用", "観測の一覧", "GET", "/api/observations/{persona}"),
    # 関係グラフは「絵」が本体。canvas に描いて初めて操作が成立するので、
    # 呼び出しだけでなく描画と発火の購読までを検査する（#223 の穴）。
    Operation(
        "2 記憶の運用",
        "関係グラフ",
        "GET",
        "/api/graph/{persona}",
        draws=("getContext", ".arc(", "requestAnimationFrame", "/api/memory/wiring/stream"),
    ),
    # 3群 セッションの修復
    Operation("3 セッションの修復", "履歴", "GET", "/api/chat/{persona}/sessions/{session_id}"),
    Operation("3 セッションの修復", "削除", "DELETE", "/api/chat/{persona}/sessions/{session_id}"),
    Operation("3 セッションの修復", "名前の変更", "PUT", "/api/chat/{persona}/sessions/{session_id}/title"),
    Operation("3 セッションの修復", "ロールバック", "POST", "/api/chat/{persona}/sessions/{session_id}/rollback"),
    Operation(
        "3 セッションの修復",
        "メッセージ編集",
        "PUT",
        "/api/chat/{persona}/sessions/{session_id}/messages/{msg_id}",
    ),
    # 4群 設定の書き込み
    Operation("4 設定の書き込み", "設定の保存", "PUT", "/api/settings"),
    Operation("4 設定の書き込み", "診断", "GET", "/api/settings/diagnostics"),
    Operation("4 設定の書き込み", "状態", "GET", "/api/settings/status"),
    Operation("4 設定の書き込み", "ペルソナ別チャット設定", "POST", "/api/chat/{persona}/config"),
    # 5群 可観測性
    Operation("5 可観測性", "活動フィード", "GET", "/api/inbox/timeline"),
    Operation("5 可観測性", "使用量メトリクス", "GET", "/api/metrics/{persona}"),
    Operation("5 可観測性", "関係グラフ", "GET", "/api/v2/relationships/{persona}"),
    Operation("5 可観測性", "プロジェクト文脈", "GET", "/api/project/{persona}/{slug}/context"),
    # 6群 装備（改訂23 の 43 操作に入っているのに、上の5群に入っていなかった）
    Operation("6 装備", "所持品の一覧", "GET", "/api/v2/items/{persona}"),
    Operation("6 装備", "所持品の追加", "POST", "/api/items/{persona}"),
    Operation("6 装備", "装備する", "POST", "/api/items/{persona}/equip"),
    Operation("6 装備", "外す", "POST", "/api/items/{persona}/unequip"),
    Operation("6 装備", "所持品の編集", "PUT", "/api/items/{persona}/{item_name}"),
    Operation("6 装備", "所持品の削除", "DELETE", "/api/items/{persona}/{item_name}"),
    # 7群 ペルソナ管理
    Operation("7 ペルソナ管理", "作成", "POST", "/api/personas"),
    Operation("7 ペルソナ管理", "削除", "DELETE", "/api/personas/{persona}"),
    # 8群 メディア（TTS・添付・アバター）
    Operation("8 メディア", "添付の送信", "POST", "/api/chat/{persona}/attachment/upload"),
    Operation("8 メディア", "読み上げ", "POST", "/api/tts/{persona}"),
    # M1-B で Live2D manifest 取得の Operation を追加し、tests/unit/test_parity_dashboard.py の 31/2 を 32/3 に戻す
)

GROUP_ORDER = (
    "1 承認キュー",
    "2 記憶の運用",
    "3 セッションの修復",
    "4 設定の書き込み",
    "5 可観測性",
    "6 装備",
    "7 ペルソナ管理",
    "8 メディア",
)


def _segments(path: str) -> list[str]:
    """経路をセグメントに割り、パラメータを `*` に潰す。

    `${encodeURIComponent(x)}` と `{persona}` を同じ記号に寄せるのが目的。
    """
    path = path.split("?")[0].strip()
    path = re.sub(r"\$\{[^}]*\}", "*", path)
    path = re.sub(r"\{[^}]*\}", "*", path)
    return [s for s in path.split("/") if s != ""]


def _compatible(a: list[str], b: list[str]) -> bool:
    return len(a) == len(b) and all(x == y or x == "*" or y == "*" for x, y in zip(a, b, strict=True))


def _calls() -> list[tuple[str, str, str, int]]:
    """`static-next` の API 呼び出しを (method, path, file, line) で返す。"""
    found: list[tuple[str, str, str, int]] = []
    for f in sorted(NEXT.rglob("*.js")):
        if f.name.endswith(".test.js"):
            continue
        text = f.read_text(encoding="utf-8")
        for m in _PATH_RE.finditer(text):
            before = text[max(0, m.start() - _LOOKBACK) : m.start()]
            helper = _CALL_RE.search(before)
            if helper:
                method = {
                    "get": "GET",
                    "post": "POST",
                    "put": "PUT",
                    "del": "DELETE",
                    "upload": "POST",
                }[helper.group(1)]
            elif _LINK_RE.search(before):
                method = "GET"
            else:
                method = "?"
            line = text.count("\n", 0, m.start()) + 1
            found.append((method, m.group(1), str(f.relative_to(ROOT)), line))
    return found


def _server_side_approval() -> tuple[bool, str]:
    """1群のサーバー側: pi 経路に危険なツール実行を止める承認点があるか。

    判定は「`tool_call` を block する拡張が在るか」。語の有無だけを見ると、
    実装の置き場所が変わったときに偽陰性になる（#204 で実際に踏んだ）。
    """
    gate = PI_APPROVAL_GATE.read_text(encoding="utf-8") if PI_APPROVAL_GATE.exists() else ""
    if 'pi.on("tool_call"' in gate and "block: true" in gate:
        return True, "pi 経路に承認点がある（approval-gate.ts の tool_call フック）"
    legacy = LEGACY_PIPELINE.read_text(encoding="utf-8") if LEGACY_PIPELINE.exists() else ""
    if "request_approval" in legacy:
        return False, "旧経路(pipeline/inference.py)だけが request_approval を呼ぶ"
    return False, "pi 経路に承認点が無い"


def _draws_ok(hit: tuple[str, str, str, int], needles: tuple[str, ...]) -> tuple[bool, str]:
    """呼び出し元のファイル（と相対 import 先）に、描画の証拠が全部あるか。

    import 先まで見るのは、実装が `tabs/` から `lib/` へ出るのが普通だから。
    見るのは1段だけ（追いかけると計器が重くなり、循環 import で止まる）。
    """
    if not needles:
        return True, ""
    rel, line = hit[2], hit[3]
    path = ROOT / rel
    text = path.read_text(encoding="utf-8")
    # 相対 import の1段
    for m in re.finditer(r"from\s+[\"'](\.{1,2}/[^\"']+)[\"']", text):
        dep = (path.parent / m.group(1)).resolve()
        if dep.is_file():
            text += "\n" + dep.read_text(encoding="utf-8")
    missing = [n for n in needles if n not in text]
    if missing:
        return False, f"{rel}:{line} は API を呼ぶが描かない（欠け: {', '.join(missing)}）"
    return True, f"{rel}:{line}"


def evaluate(calls: list[tuple[str, str, str, int]]) -> list[tuple[Operation, bool, str]]:
    """各操作の合否を返す。**判定はここだけ**（写経すると検査を足したときに
    test 側だけ古いままで、緑のまま穴が残る。実際に draws で踏んだ）。
    """
    out: list[tuple[Operation, bool, str]] = []
    for op in REQUIRED:
        want = _segments(op.path)
        hits = [c for c in calls if _compatible(_segments(c[1]), want)]
        exact = [c for c in hits if c[0] == op.method]
        ok = bool(exact)
        where = f"{exact[0][2]}:{exact[0][3]}" if exact else ""
        if ok and op.draws:
            ok, why = _draws_ok(exact[0], op.draws)
            where = why if not ok else f"{where} + 描画"
        if not ok and hits and not op.draws:
            where = f"経路は在るが method 違い: {hits[0][0]} {hits[0][2]}:{hits[0][3]}"
        out.append((op, ok, where))
    return out


def main() -> int:
    calls = _calls()
    print(f"新画面（static-next）の API 呼び出し: {len(calls)} 件\n")

    verdict: dict[str, list[bool]] = {g: [] for g in GROUP_ORDER}
    for op, ok, where in evaluate(calls):
        verdict[op.group].append(ok)
        mark = "OK  " if ok else "MISS"
        print(f"  {mark} [{op.group}] {op.name:16s} {op.method:6s} {op.path}  {where}")

    ok, why = _server_side_approval()
    verdict["1 承認キュー"].append(ok)
    print(f"  {'OK  ' if ok else 'MISS'} [1 承認キュー] サーバー側の承認要求  — {why}")

    print("\n群ごとの判定:")
    complete = 0
    for g in GROUP_ORDER:
        results = verdict[g]
        done = sum(results)
        total = len(results)
        if done == total:
            complete += 1
        print(f"  {'PASS' if done == total else 'FAIL'} {g}: {done}/{total}")

    print()
    if complete == len(GROUP_ORDER):
        print(f"全{len(GROUP_ORDER)}群が揃った。削除ゲートは開く（最後の実測から1週間の保留を置く）。")
        return 0
    print(f"{complete}/{len(GROUP_ORDER)} 群しか揃っていない。計画書の規定どおり旧画面は残す。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
