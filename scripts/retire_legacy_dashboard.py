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
HTTP_DOC = ROOT / "docs" / "http_api_reference.md"
VITEST_CONFIG = ROOT / "vitest.config.js"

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
        "tests/unit/test_chat_service.py",
        [
            "test_chat_tab_buttons_use_panel_toggle_handlers",
            "test_chat_tab_renders_all_toggle_panels",
            "test_chat_tab_renders_memory_panel_support_sections",
            "test_chat_js_has_single_panel_toggle_definitions",
            # その4本が使うヘルパ。残すと参照先の静的ファイルが消えて落ちる。
            "_read_chat_js",
        ],
    ),
    (
        "tests/unit/test_wiki_router.py",
        [
            "test_dashboard_renders_wiki_tab",
            "test_dashboard_nav_wiring_is_complete",
            "test_dashboard_renders_delete_button",
            "test_dashboard_renders_search_box",
        ],
    ),
    (
        "tests/integration/test_http_routers.py",
        [
            # 旧画面自身（/dashboard/{persona} とその shell）を見るもの。
            "TestDashboardEndpoints",
            "TestDashboardStateRestoration",
            # /api/chat/{p}/layout は旧 chat.chunk.js 専用。
            "TestChatLayout",
            # /static/ の実ファイル前提（package.json を配信して確かめる）。
            "TestStaticServingSecurity",
        ],
    ),
    ("tests/integration/test_dashboard_e2e.py", ["test_dashboard_html_loads"]),
]

# 旧画面を指しているルート。ハンドラを残すと、呼ばれた瞬間に ImportError で
# 500 になる（関数内 import なので起動時には気づけない。試運転で実際に
# `/dashboard/herta` が 500 を返した）。
# (ハンドラのファイル, 消す名前のリスト, 登録側のファイル, 登録行に含まれる文字列)
DEAD_ROUTES = [
    (
        "nous/api/http/routers/chat/chat_management.py",
        ["get_chat_layout"],
        "nous/api/http/routers/chat/__init__.py",
        "/api/chat/{persona}/layout",
    ),
    (
        "nous/api/http/routers/persona/persona_dashboard.py",
        # `_render_old_dashboard` はこれを呼ぶだけのヘルパ。一緒に消さないと残骸になる。
        ["dashboard_page_persona", "_render_old_dashboard"],
        "nous/api/http/routers/persona/__init__.py",
        "/dashboard/{persona}",
    ),
]

# モジュール先頭で旧画面を import しているファイル。この1行を消さないと、
# そのファイルのテストが **全件 collect できなくなる**（試運転で 71 本が消えた）。
# (ファイル, その行に含まれる文字列)
DEAD_IMPORTS = [
    ("tests/unit/test_chat_service.py", "from nous.api.http.sections.chat import"),
]

# import を消したあとに宙に浮く定数。`NAME = (` から閉じ括弧までを消す。
DEAD_CONSTANTS = [
    ("tests/unit/test_chat_service.py", "_CHAT_JS_PATH"),
]

HOLD_DAYS = 7

# 消すルートの doc の節。「### `GET /path`」見出しから次の「### `」または
# 「---」までを落とす。残すと `check_docs_drift.py` が「文書にあるが実装に無い」
# の phantom として落ちる（削除した木が赤になる）。試運転で 2 件出た。
DOC_DROP_ENDPOINTS = [
    "/api/chat/{persona}/layout",
    "/dashboard/{persona}",
]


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


def _drop_trailing_blank(text: str) -> str:
    """関数を抜いた跡の空行を3行以上残さない。"""
    while "\n\n\n\n" in text:
        text = text.replace("\n\n\n\n", "\n\n\n")
    return text


def _drop_import_line(path: Path, needle: str) -> bool:
    """1行 import を消す。"""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [ln for ln in lines if needle not in ln]
    if len(kept) == len(lines):
        return False
    path.write_text("".join(kept), encoding="utf-8")
    return True


def _drop_constant(path: Path, name: str) -> bool:
    """`NAME = (` から行頭の `)` までを消す（複行代入用）。

    1行で完結する `NAME = ...` なら、その1行だけ。
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    out: list[str] = []
    i = 0
    hit = False
    while i < len(lines):
        ln = lines[i]
        if not hit and ln.startswith(f"{name} ="):
            hit = True
            if ln.rstrip().endswith("("):
                i += 1
                while i < len(lines) and lines[i].strip() != ")":
                    i += 1
                i += 1  # `)` 自体
            else:
                i += 1
            continue
        out.append(ln)
        i += 1
    if not hit:
        return False
    path.write_text(_drop_trailing_blank("".join(out)), encoding="utf-8")
    return True


def _drop_defs(path: Path, names: list[str]) -> list[str]:
    """トップレベルの def / class を名前で消す。消せなかった名前を返す。

    ast で行範囲を取る。テキストのインデント推測だと、メソッドと同名の
    関数を取り違えてクラスの中身を削る事故が起きる（実際に起きた）。
    """
    import ast as _ast

    text = path.read_text(encoding="utf-8")
    tree = _ast.parse(text)
    spans: list[tuple[int, int]] = []
    found: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (_ast.ClassDef, _ast.FunctionDef, _ast.AsyncFunctionDef)):
            continue
        if node.name not in names:
            continue
        first = min([node.lineno] + [d.lineno for d in node.decorator_list])
        spans.append((first, node.end_lineno or node.lineno))
        found.add(node.name)

    if not spans:
        return list(names)

    lines = text.splitlines(keepends=True)
    drop: set[int] = set()
    for a, b in spans:
        # 1-indexed の行番号を 0-indexed に。直前の空行も1つ飲む。
        for ln in range(a - 1, b):
            drop.add(ln)
        if a - 2 >= 0 and not lines[a - 2].strip():
            drop.add(a - 2)

    kept = [ln for i, ln in enumerate(lines) if i not in drop]
    path.write_text(_drop_trailing_blank("".join(kept)), encoding="utf-8")
    return [n for n in names if n not in found]


def _drop_doc_endpoint(needle: str) -> bool:
    """`### GET /path` の節（次の見出しまで）を落とす。

    見出しは**完全一致**で探す。`/dashboard/{persona}` を部分一致にすると
    `/api/dashboard/{persona}` の節まで消し、実装に在るものが文書から
    消えて逆方向の drift になる。
    """
    lines = HTTP_DOC.read_text(encoding="utf-8").splitlines(keepends=True)
    head = f"### `GET {needle}`"
    start = next((i for i, ln in enumerate(lines) if ln.rstrip() == head), None)
    if start is None:
        return False
    end = len(lines)
    for i in range(start + 1, len(lines)):
        s = lines[i].rstrip()
        if s.startswith("### `") or s.startswith("## ") or s == "---":
            end = i
            break
    kept = lines[:start] + lines[end:]
    HTTP_DOC.write_text(_drop_trailing_blank("".join(kept)), encoding="utf-8")
    return True


def _drop_vitest_static_glob() -> bool:
    """vitest の include から旧 `static/` の glob を落とす。

    消えても vitest は落ちない（該当なしとして後回しされる）が、消えた
    ディレクトリを指したままだと、後から同じ名前で何か置いたときに
    黙って拾う。残骸を残さないために削る。
    """
    text = VITEST_CONFIG.read_text(encoding="utf-8")
    needle = "'nous/api/http/static/**/*.test.js', "
    if needle not in text:
        return False
    VITEST_CONFIG.write_text(text.replace(needle, ""), encoding="utf-8")
    return True


def _drop_route_registration(path: Path, needle: str) -> bool:
    """`mcp.custom_route("<needle>", ...)(handler)` の1行と、その handler の import 名を消す。

    needle は**経路全体**で照合する（`custom_route("<needle>"` の形で探す）。
    部分一致にすると `/dashboard/{persona}` が `/api/dashboard/{persona}` にも当たり、
    消してはいけないルートを静かに消す（実際にそうなった）。
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    target = f'custom_route("{needle}"'
    kept: list[str] = []
    handlers: list[str] = []
    for ln in lines:
        if target in ln:
            # `...)(get_chat_layout)` から名前を拾う。
            if ")(" in ln:
                handlers.append(ln.rsplit(")(", 1)[1].rstrip().rstrip(")").strip())
            continue
        kept.append(ln)
    if not handlers:
        return False
    # import 一覧からも外す（残すと F401 で ruff が落ちる）。
    drops = {f"{h}," for h in handlers}
    kept = [ln for ln in kept if ln.strip() not in drops]
    path.write_text("".join(kept), encoding="utf-8")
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
    for rel, needle in DEAD_IMPORTS:
        path = ROOT / rel
        if not path.exists():
            continue
        if not _drop_import_line(path, needle):
            print(f"  注意: {rel} に {needle!r} が無い（既に消えている？）")
    for rel, name in DEAD_CONSTANTS:
        path = ROOT / rel
        if not path.exists():
            continue
        if not _drop_constant(path, name):
            print(f"  注意: {rel} に {name} が無い（既に消えている？）")
    for rel, names in PARTIAL_TESTS:
        path = ROOT / rel
        if not path.exists():
            continue
        for name in names:
            missing = _drop_defs(path, [name])
            if missing:
                print(f"  注意: {rel} の {name} が見当たらない（既に無い？）")
    for handler_file, handler_names, route_file, needle in DEAD_ROUTES:
        rp = ROOT / route_file
        if not rp.exists():
            continue
        if not _drop_route_registration(rp, needle):
            print(f"  注意: {route_file} に {needle} の登録が無い")
        hp = ROOT / handler_file
        if hp.exists():
            missing = _drop_defs(hp, handler_names)
            for name in missing:
                print(f"  注意: {handler_file} に {name} が無い")

    # 消したルートの doc を落とす。残すと docs drift が「文書にあるが実装に無い」
    # で落ちる（削除後の状態が赤になる）。試運転で実際に 2 件残った。
    for needle in DOC_DROP_ENDPOINTS:
        if not _drop_doc_endpoint(needle):
            print(f"  注意: {HTTP_DOC.name} に {needle} の節が無い")
    if not _drop_vitest_static_glob():
        print(f"  注意: {VITEST_CONFIG.name} に旧 static の glob が無い")

    # 自ら検証する。壊れたツリーを「消した」と言って残さない。
    # まず機械的に直せるもの（消した import の残骸・並び順）を直す。
    # 消す前の repo は ruff クリーンなので、ここで変わるのは自分の編集の跡だけ。
    subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--fix", "-q", "nous", "tests", "scripts"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )

    print("\n検証中（collect / ruff / 全ルートの HTTP）…")
    problems: list[str] = []
    for suite in ("tests/unit", "tests/integration"):
        c = subprocess.run(
            [sys.executable, "-m", "pytest", suite, "--collect-only", "-q"],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        if c.returncode != 0:
            problems.append(f"{suite} が collect できない:\n" + (c.stdout or "")[-3000:])
    r2 = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "nous", "tests", "scripts"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r2.returncode != 0:
        problems.append("ruff が落ちる:\n" + (r2.stdout or "")[-2000:])

    # HTTP。`pytest` では足りない: 旧画面を叩いていたテストは旧画面と一緒に
    # 消えるので、消えたテストは二度と守ってくれない。登録されているルート
    # そのものを叩く。関数内 import の消し残しはここでしか見つからない
    # （実際に `/dashboard/{persona}` が 500 のまま pytest は緑だった）。
    s = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "smoke_http.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if s.returncode != 0:
        problems.append("HTTP が 5xx を返す:\n" + (s.stdout or "")[-2000:])

    if problems:
        print("\n消したが、まだ緑ではない:")
        for prob in problems:
            print(f"  - {prob}")
        print("\n（削除自体は済んでいる。上のエラーを直すこと）")
        return 1

    print("OK: collect も ruff も HTTP も通った。次にやること:")
    print("  .venv/bin/python -m pytest tests/unit -q")
    print("  .venv/bin/python -m pytest tests/integration -q")
    print("  ./node_modules/.bin/vitest run")
    print("  実ブラウザで / と 0 人環境を確認（tests/e2e/next-verify.mjs）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
