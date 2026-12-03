#!/usr/bin/env python3
"""旧 /dashboard の削除（#203 / 計画書 8章）。

**不可逆**。使う前にゲートと保留期限を自分で確かめる。確認なしに消すことはできない。

    python scripts/retire_legacy_dashboard.py            # 何が消えるか見るだけ
    python scripts/retire_legacy_dashboard.py --check    # 前提を検証して終了
    python scripts/retire_legacy_dashboard.py --apply    # 実際に消す

前提（--apply が自分で確かめる。1つでも欠ければ何も消さない）:
1. 計器 `scripts/parity_dashboard.py` が全群 PASS
2. 最後の実測から 1 週間（計画書 8章の保留。`--measured YYYY-MM-DD` で渡す）
3. git の作業ツリーが清浄（消したものを戻せるように）

なぜ実測日を引数で渡すのか: 実測の日付は計画書に書かれている人間の記録で、
スクリプトが推測できる値ではない。推測して「保留を満たした」と主張したら、
このスクリプトは安全装置として意味を失う。
"""

from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "nous" / "api" / "http" / "static"
SECTIONS = ROOT / "nous" / "api" / "http" / "sections"
DASHBOARD_PY = ROOT / "nous" / "api" / "http" / "dashboard.py"

# 旧画面だけのテスト。本体と一緒に消える（残すと import で落ちる）。
ORPHAN_TESTS = [
    ROOT / "tests" / "unit" / "test_chat_layout_markup.py",
    ROOT / "tests" / "unit" / "test_lazy_manifest.py",
    ROOT / "tests" / "unit" / "test_tab_head_markup.py",
]
# 一部のケースだけが旧画面依存で、ファイルごとは消せないもの。
# (ファイル, 消すテスト名)
PARTIAL_TESTS = [
    ("tests/unit/test_next_dashboard.py", ["test_old_dashboard_still_served"]),
    (
        "tests/unit/test_wiki_router.py",
        [
            "test_dashboard_renders_wiki_tab",
            "test_dashboard_nav_wiring_is_complete",
            "test_dashboard_renders_delete_button",
            "test_dashboard_renders_search_box",
        ],
    ),
]

HOLD_DAYS = 7


def _fail(msg: str) -> NoReturn:
    print(f"NG: {msg}", file=sys.stderr)
    raise SystemExit(1)


def check_parity() -> None:
    """計器を実際に走らせて全群 PASS を確かめる。"""
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "parity_dashboard.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r.returncode != 0:
        tail = (r.stdout or "")[-2000:]
        _fail(f"parity ゲートが閉じている。削除できない。\n{tail}")
    print("OK: parity 全群 PASS")


def check_hold(measured: str | None, today: str | None) -> None:
    if not measured:
        _fail("--measured YYYY-MM-DD を渡すこと（計画書 8章の保留期限の起点）")
    try:
        m = dt.date.fromisoformat(measured)
    except ValueError:
        _fail(f"--measured が日付でない: {measured}")
    now = dt.date.fromisoformat(today) if today else dt.date.today()
    opens = m + dt.timedelta(days=HOLD_DAYS)
    if now < opens:
        _fail(f"保留中。実測 {m} + {HOLD_DAYS} 日 = {opens} まで削除できない（今日 {now}）")
    print(f"OK: 保留を満たした（実測 {m}, 解除 {opens}, 今日 {now}）")


def check_clean() -> None:
    r = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, cwd=ROOT)
    if r.returncode != 0:
        _fail("git が使えない")
    if r.stdout.strip():
        _fail(f"作業ツリーが清浄でない。先に commit すること。\n{r.stdout[:800]}")
    print("OK: 作業ツリーは清浄")


def _drop_test_fn(path: Path, name: str) -> bool:
    """`def name():` から次の def/class までを消す。"""
    text = path.read_text(encoding="utf-8")
    marker = f"def {name}("
    idx = text.find(marker)
    if idx == -1:
        return False
    # 行頭の `def` だけ拾う。メソッド（インデントあり）を切ると、
    # 別のクラスの中身を静かに削ることになる。
    # `text[line_start:idx].strip()` で判定してはいけない——
    # インデントは strip すると空文字になるので、メソッドが通ってしまう。
    if idx != 0 and text[idx - 1] != "\n":
        return False
    rest = text[idx:]
    cut = len(rest)
    for tok in ("\ndef ", "\nasync def ", "\nclass ", "\n# ─"):
        j = rest.find(tok, 1)
        if j != -1:
            cut = min(cut, j)
    path.write_text(text[:idx] + rest[cut:].lstrip("\n"), encoding="utf-8")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="旧 /dashboard を削除する（不可逆）")
    ap.add_argument("--check", action="store_true", help="前提だけ検証する")
    ap.add_argument("--apply", action="store_true", help="実際に削除する")
    ap.add_argument("--measured", help="最後の parity 実測日 YYYY-MM-DD")
    ap.add_argument("--today", help="今日の日付（テスト用）")
    args = ap.parse_args()

    targets = [p for p in (STATIC, SECTIONS, DASHBOARD_PY) if p.exists()]
    print("消すもの:")
    for p in targets:
        n = sum(1 for _ in p.rglob("*")) if p.is_dir() else 1
        print(f"  {p.relative_to(ROOT)}  ({n} エントリ)")
    for p in ORPHAN_TESTS:
        if p.exists():
            print(f"  {p.relative_to(ROOT)}")
    for rel, names in PARTIAL_TESTS:
        if (ROOT / rel).exists():
            print(f"  {rel}: {', '.join(names)}")

    if not args.apply:
        if args.check:
            check_parity()
            check_hold(args.measured, args.today)
            check_clean()
        print("\n--apply を付けると実行する（今は何もしていない）")
        return 0

    check_parity()
    check_hold(args.measured, args.today)
    check_clean()

    r = subprocess.run(
        ["git", "rm", "-r", "-q", "--ignore-unmatch", *[str(p.relative_to(ROOT)) for p in targets]],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r.returncode != 0:
        _fail(f"git rm が失敗した: {r.stderr[:800]}")

    for p in ORPHAN_TESTS:
        if p.exists():
            subprocess.run(["git", "rm", "-q", str(p.relative_to(ROOT))], cwd=ROOT, check=True)
    for rel, names in PARTIAL_TESTS:
        path = ROOT / rel
        if not path.exists():
            continue
        for name in names:
            if not _drop_test_fn(path, name):
                print(f"  注意: {rel} の {name} が見当たらない（既に無い？）")

    print("\n消した。次にやること:")
    print("  pytest tests/unit -q")
    print("  ./node_modules/.bin/vitest run  # static-next のテスト")
    print("  実ブラウザで / と 0 人環境を確認")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
