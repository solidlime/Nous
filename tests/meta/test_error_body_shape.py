"""メタテスト: HTTP のエラー body が1つの形であることを機械的に守る。

形は `{"ok": false, "data": null, "error": {"code", "message"}, "detail"}`（カード #218）。
`detail` は v5 までの移行用ミラー。手書きの `{"detail": ...}` / `{"error": "..."}` が
混ざると、クライアントが読むキーを間違えて「動くが何も表示されない」になる。

この層は**書き方**を検査する。振る舞いではなく、`nous/api/http/` の中で
エラー応答を手で組んでいないかを見る。正規の構築子は `nous/api/http/errors.py`。

検査する2つ:
  1. `JSONResponse(...)` に 4xx/5xx を渡している箇所が無い（errors.py を除く）
  2. `{"detail": ...}` / `{"error": ...}` を直接書いた dict が無い

しないこと: 正常応答の形（それは各ルータの契約）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HTTP_DIR = REPO_ROOT / "nous" / "api" / "http"
# errors.py だけがエラー body を組んでよい。
ALLOWED = {HTTP_DIR / "errors.py"}


def _py_files() -> list[Path]:
    return sorted(p for p in HTTP_DIR.rglob("*.py") if p not in ALLOWED)


def _is_error_status(node: ast.expr) -> bool:
    """`status_code=4xx` / `status_code=5xx` か、どちらかの分岐が 4xx/5xx の三項演算子か。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return 400 <= node.value < 600
    if isinstance(node, ast.IfExp):
        return _is_error_status(node.body) or _is_error_status(node.orelse)
    return False


def _hand_built_error_bodies(path: Path) -> list[tuple[int, str]]:
    """``JSONResponse(...)`` でエラー用の body を手で組んでいる箇所を (行, 説明) で返す。

    内部の ``_do_*`` が ``api_result()`` に渡すために返す dict は対象外。
    それは HTTP body ではなく、``api_result`` が正規の形に変換する中間値。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:  # pragma: no cover - 壊れたファイルは他で落ちる
        return []
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name != "JSONResponse":
            continue

        # 4xx/5xx を直接渡している
        for kw in node.keywords:
            if kw.arg == "status_code" and _is_error_status(kw.value):
                found.append((node.lineno, "JSONResponse with 4xx/5xx status"))
                break

        # body に detail / error を直接書いている
        for arg in node.args:
            keys = _error_keys(arg)
            if keys:
                found.append((node.lineno, f"JSONResponse body with keys {keys}"))
                break
    return found


def _error_keys(node: ast.expr) -> list[str]:
    """dict リテラル / `dict(...)` がエラー用のキーを持つならそのキー一覧。"""
    keys: list[str] = []
    if isinstance(node, ast.Dict):
        for k in node.keys:
            if isinstance(k, ast.Constant) and isinstance(k.value, str):
                keys.append(k.value)
    elif isinstance(node, ast.Call):
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name == "dict":
            keys = [kw.arg for kw in node.keywords if kw.arg]
    return [k for k in keys if k in ("detail", "error")]


@pytest.mark.parametrize("path", _py_files(), ids=lambda p: str(p.relative_to(HTTP_DIR)))
def test_no_hand_built_error_bodies(path: Path) -> None:
    """エラー応答は `nous/api/http/errors.py` の構築子だけで組む（カード #218）。"""
    offenders = _hand_built_error_bodies(path)
    assert not offenders, "\n".join(
        f"{path.relative_to(REPO_ROOT)}:{line} — {what}\n"
        f"  → api_error(status, message, **extra) / api_result(result) を使う"
        for line, what in offenders
    )


def test_detector_is_not_vacuous(tmp_path: Path) -> None:
    """検出器が本当に発火すること。0件が「探していない」だけではないと示す。"""
    bad = tmp_path / "bad.py"
    bad.write_text(
        "from starlette.responses import JSONResponse\n"
        "def a():\n"
        "    return JSONResponse({'detail': 'nope'}, status_code=400)\n"
        "def b():\n"
        "    return JSONResponse(dict(error='nope'))\n"
        "def c():\n"
        "    return JSONResponse({'detail': 'no'}, status_code=200 if False else 404)\n"
        "def ok():\n"
        "    return JSONResponse({'sessions': []})\n",
        encoding="utf-8",
    )
    lines = [line for line, _ in _hand_built_error_bodies(bad)]
    assert lines == [3, 3, 5, 7, 7], f"検出できていない: {lines}"


def test_errors_module_exposes_the_builders() -> None:
    """正規の入口が消えていないこと（無いと上のテストが空振りする）。"""
    from nous.api.http import errors

    for name in ("api_error", "error_body", "api_result", "error_from_result"):
        assert callable(getattr(errors, name, None)), f"errors.{name} が無い"
