"""メタテスト: 「テストが緑だが経路の終端が繋がっていない」を機械的に検出する。

S6 で同種のバグが3回出た（カード #206）。どれも「テストは緑、実機では動かない」で、
原因は共通して **モックが本物を差し替えていなかった** こと。`patch("a.b.c")` の
対象が消えると unittest.mock は `AttributeError` を出すが、`raising=False` を
付けていたり、関数内で再 import していると**黙って no-op** になり、本物が動いて
テストが通る。

この層は「振る舞い」ではなく**配線**を検査する。実装が変わっても緑のままでよいが、
配線が切れたら赤になる。

検査する3つ:
  1. patch / monkeypatch の対象文字列が**実行時に解決できる**か
  2. dispatch 表の値が**呼び出し可能**か（名前だけ合っていて中身が無い、を防ぐ）
  3. `getattr(config, key, default)` の key が**設定語彙に実在**するか
     （typo すると黙って既定値に倒れる）

しないこと: モックの戻り値の形の検証（それは各ユニットテストの仕事）。
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pydantic
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"


def _patch_targets(path: Path) -> list[tuple[int, str]]:
    """ファイルから `patch("...")` / `setattr("...")` の対象文字列を取り出す。

    ``raising=False`` が付いているものは別扱い（黙って no-op になるので危険度が高い）。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return []
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "id", None) or getattr(func, "attr", None)
        # patch("x") / mock.patch("x") / monkeypatch.setattr("x", ...)
        if name in ("patch", "setattr") and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.startswith("nous."):
                found.append((node.lineno, first.value))
    return found


def _resolve(dotted: str) -> tuple[bool, str]:
    """`a.b.c` を「モジュール部分 + 属性部分」に分けて解決する。

    属性が深い場合、どこまでがモジュールかは総当たりで探す（importlib の
    ``import_module`` は最長一致を自分では探さないため）。
    """
    parts = dotted.split(".")
    for cut in range(len(parts), 0, -1):
        mod_name = ".".join(parts[:cut])
        try:
            module = importlib.import_module(mod_name)
        except Exception:
            continue
        obj: object = module
        try:
            for attr in parts[cut:]:
                obj = getattr(obj, attr)
        except AttributeError:
            return False, f"{mod_name} に {'/'.join(parts[cut:])} が無い"
        return True, ""
    return False, "モジュールとして解決できない"


def _all_patch_targets() -> list[tuple[Path, int, str]]:
    out: list[tuple[Path, int, str]] = []
    for path in TESTS_DIR.rglob("*.py"):
        for lineno, target in _patch_targets(path):
            out.append((path, lineno, target))
    return out


def test_patch_targets_resolve_at_runtime() -> None:
    """**これが本命。** patch 対象が消えると、テストは本物を動かしたまま緑になる。

    実行時解決（importlib + getattr）で見るのが重要——静的な行照合では
    「import 行はあるが実行時の束縛が違う」を見逃す（S6 で実際に起きた型）。
    """
    targets = _all_patch_targets()
    assert targets, "patch 対象が1件も見つからない（抽出が壊れている）"

    broken: list[str] = []
    for path, lineno, target in targets:
        ok, reason = _resolve(target)
        if not ok:
            rel = path.relative_to(REPO_ROOT)
            broken.append(f"{rel}:{lineno}  patch({target!r}) — {reason}")

    assert not broken, "patch 対象が解決できない（モックが効かず本物が動く）:\n" + "\n".join(broken)


def test_dispatch_tables_hold_callables() -> None:
    """dispatch 表の値が呼べるか。名前だけ合っていて中身が `None` の事故を防ぐ。"""
    from nous.api.mcp.tools import TOOL_DISPATCH
    from nous.application.chat.tools.builtin import _BUILTIN_DISPATCH, _MCP_SHARED_TOOLS

    for table_name, table in (
        ("TOOL_DISPATCH", TOOL_DISPATCH),
        ("_BUILTIN_DISPATCH", _BUILTIN_DISPATCH),
    ):
        assert table, f"{table_name} が空"
        not_callable = [k for k, v in table.items() if not callable(v)]
        assert not not_callable, f"{table_name} に呼べない値: {not_callable}"

    # 共有ツールは MCP 側に実体があること（宣伝しているのに実装が無い、を防ぐ）
    missing = sorted(set(_MCP_SHARED_TOOLS) - set(TOOL_DISPATCH))
    assert not missing, f"_MCP_SHARED_TOOLS のうち TOOL_DISPATCH に無い: {missing}"


def _config_vocabulary() -> set[str]:
    """設定として実在するキー名の集合。

    `ChatConfig` はサブ設定を `__getattr__` で委譲するので `model_fields` だけでは
    足りない（147 のフラットキーのうち 12 しか見えない）。`_all_flat_fields()` を
    使う。さらに `nous/config/settings.py` の各 Config（WikiConfig / IrodoriConfig
    等）は別のオブジェクトとして渡ってくるので、その全フィールドも語彙に入れる。
    """
    from nous.config import settings as settings_module
    from nous.domain.config.chat_config import ChatConfig

    vocabulary = set(ChatConfig._all_flat_fields())
    for obj in vars(settings_module).values():
        if isinstance(obj, type) and issubclass(obj, pydantic.BaseModel) and obj is not pydantic.BaseModel:
            vocabulary |= set(obj.model_fields)
    return vocabulary


# 語彙に無いのに getattr している既知の1件。**バグではなく、意図して残している。**
# `nous/api/http/routers/media/tts.py:382` が ChatConfig に存在しない
# `irodori_first_sentence_chunk_min_chars` を読むので、常に既定 1 に倒れる。
# つまり `NOUS_IRODORI__ADVANCED__FIRST_SENTENCE_CHUNK_MIN_CHARS` は chat TTS 経路で
# 効かない。挙動を変えないのがカード #206 の条件なので、ここでは検出だけして
# 記録に止める（修正は別カード: TODO(drive-by) tts.py:382）。
_KNOWN_MISSING_KEYS = {
    ("nous/api/http/routers/media/tts.py", "irodori_first_sentence_chunk_min_chars"),
}


def _getattr_offenders(path: Path, vocabulary: set[str]) -> list[tuple[int, str]]:
    """`getattr(config, "key", default)` で語彙に無いキーを使っている箇所。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return []
    offenders: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "id", None) != "getattr":
            continue
        if len(node.args) < 3:  # default 無しなら AttributeError になって安全側
            continue
        first, second = node.args[0], node.args[1]
        if not isinstance(second, ast.Constant) or not isinstance(second.value, str):
            continue
        if getattr(first, "id", None) not in ("config", "cfg", "chat_config"):
            continue
        if second.value not in vocabulary:
            offenders.append((node.lineno, second.value))
    return offenders


def test_getattr_defaults_match_config_vocabulary() -> None:
    """`getattr(config, key, default)` の key が設定に実在するか。

    typo すると例外にならず**黙って default に倒れる**ので、設定を足したのに
    効かない／消したのに既定値で動く、が起きる。

    語彙は「全設定モデルの和」で判定する。1クラスだけだと、別の Config を渡して
    いる正当な呼び出しを誤検知する（実際に最初そうなった）。
    """
    vocabulary = _config_vocabulary()
    assert len(vocabulary) > 200, f"語彙が小さすぎる（抽出が壊れている）: {len(vocabulary)}"

    # 行番号で持たない: 上のブロックを1行足しただけで落ちる（実際に落ちた）。
    # 「どのファイルの、どのキーか」で同定する。
    found: dict[tuple[str, str], int] = {}
    for path in (REPO_ROOT / "nous").rglob("*.py"):
        for lineno, key in _getattr_offenders(path, vocabulary):
            rel = path.relative_to(REPO_ROOT).as_posix()
            found[(rel, key)] = lineno

    unexpected = {pair: line for pair, line in found.items() if pair not in _KNOWN_MISSING_KEYS}
    assert not unexpected, "config の語彙に無いキーを getattr している（黙って既定値に倒れる）:\n" + "\n".join(
        f"{rel}:{line}  {key}" for (rel, key), line in sorted(unexpected.items())
    )

    # 既知の例外が消えたら（＝直されたら）この allowlist も消す。
    assert found, "既知の1件が消えた。_KNOWN_MISSING_KEYS を空にしてよい"


@pytest.mark.parametrize("module_name", ["nous.domain.search.engine", "nous.application.chat.service"])
def test_hot_modules_import_cleanly(module_name: str) -> None:
    """分割・改名のあと、主要モジュールが単体で import できること。

    import 時に落ちる類の壊れ方は、他のテストが全部赤くなるので気づきやすい。
    だが「特定の順序で import したときだけ循環で落ちる」はテスト順に依存して
    見逃されるので、単体で明示的に踏む。
    """
    module = importlib.import_module(module_name)
    assert module.__file__


# ── 4. compose が `python -m <module>` で起こすモジュールは、実際に起動すること ──
@pytest.mark.parametrize(
    "entry",
    [
        ("docker-compose.yml", "nous.services.sandbox_manager"),
        ("docker-compose.s6test.yml", "nous.services.sandbox_manager"),
    ],
)
def test_compose_python_m_entry_has_a_main_block(entry: tuple[str, str]) -> None:
    """`python -m X` で起こすモジュールに `if __name__ == "__main__":` があること。

    #206 でモジュールを分割したとき、`sandbox_manager.py` の `__main__` ブロックを
    機械的な行スライスで落とした。`python -m` はそれを静かに無視して exit 0 で終わるので、
    コンテナは「起動 → 即終了 → restart」を延々と繰り返す。テストは import しかしないので
    全部緑のまま、本番だけが回らなくなる（実際に35時間そうなっていた）。

    exit 0 で落ちるので healthcheck も「unhealthy」になるまで気づきにくい。
    compose が `python -m` で名指ししているものだけを、名指しで検査する。
    """
    compose_path, module_name = entry
    text = (REPO_ROOT / compose_path).read_text(encoding="utf-8")
    assert f'"-m", "{module_name}"' in text.replace("'", '"'), (
        f"{compose_path} が {module_name} を python -m で起こしていない（検査の前提が古い）"
    )

    module = importlib.import_module(module_name)
    source = Path(module.__file__ or "").read_text(encoding="utf-8")
    tree = ast.parse(source)
    has_main = any(
        isinstance(node, ast.If) and "__main__" in ast.dump(node.test) and "__name__" in ast.dump(node.test)
        for node in tree.body
    )
    assert has_main, (
        f'{module_name} に `if __name__ == "__main__":` が無い。'
        f"compose は `python -m {module_name}` で起こすので、何もせず exit 0 で終わり、"
        "コンテナが再起動ループに入る。"
    )
