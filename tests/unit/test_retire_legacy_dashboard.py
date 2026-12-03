"""旧画面の削除スクリプトの安全装置を固定する。

削除は不可逆なので、ここが壊れたら「消してはいけないときに消える」。
実際に削除する経路（--apply の git rm）はテストしない。**止まるべきとき止まること**だけを固定する。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "retire_legacy_dashboard", ROOT / "scripts" / "retire_legacy_dashboard.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


retire = _load()


class TestHold:
    def test_exactly_seven_days_later_is_allowed(self):
        # 実測 12-04 なら 12-11 に開く。「7日後はまだ」にすると1日損する。
        retire.check_hold("2026-12-04", "2026-12-11")

    def test_one_day_early_is_refused(self):
        with pytest.raises(SystemExit) as e:
            retire.check_hold("2026-12-04", "2026-12-10")
        assert e.value.code == 1

    def test_missing_measured_date_is_refused(self):
        # 推測で「保留を満たした」と言わないための入口。
        with pytest.raises(SystemExit) as e:
            retire.check_hold(None, "2027-01-01")
        assert e.value.code == 1

    def test_bad_date_format_is_refused(self):
        with pytest.raises(SystemExit) as e:
            retire.check_hold("2026/12/04", "2027-01-01")
        assert e.value.code == 1


class TestDropTestFunction:
    def test_removes_only_the_named_function(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "def keep_before():\n    return 1\n"
            "\n\n"
            "def drop_me():\n"
            "    from nous.api.http.dashboard import render_dashboard\n"
            "    return render_dashboard('x')\n"
            "\n\n"
            "def keep_after():\n    return 2\n",
            encoding="utf-8",
        )
        assert retire._drop_test_fn(p, "drop_me") is True
        text = p.read_text(encoding="utf-8")
        assert "drop_me" not in text
        assert "render_dashboard" not in text
        assert "keep_before" in text
        assert "keep_after" in text

    def test_missing_name_reports_false(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text("def other():\n    pass\n", encoding="utf-8")
        assert retire._drop_test_fn(p, "nope") is False

    def test_indented_same_name_is_not_cut(self, tmp_path):
        # メソッド（インデントあり）は触らない。部分一致で切り始めると
        # 別の関数の中身を削って、静かにテストを消すことになる。
        p = tmp_path / "t.py"
        p.write_text("class T:\n    def drop_me(self):\n        pass\n", encoding="utf-8")
        assert retire._drop_test_fn(p, "drop_me") is False
        assert "drop_me" in p.read_text(encoding="utf-8")


class TestDropConstant:
    def test_removes_multiline_assignment(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "import os\n\n"
            "_PATH = (\n"
            "    os.path / 'a'\n"
            "    / 'b'\n"
            ")\n"
            "\n\n"
            "def keep():\n    return os\n",
            encoding="utf-8",
        )
        assert retire._drop_constant(p, "_PATH") is True
        text = p.read_text(encoding="utf-8")
        assert "_PATH" not in text
        assert "def keep" in text

    def test_single_line_assignment(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text("X = 1\nY = 2\n", encoding="utf-8")
        assert retire._drop_constant(p, "X") is True
        text = p.read_text(encoding="utf-8")
        assert "X = 1" not in text
        assert "Y = 2" in text

    def test_prefix_name_is_not_matched(self, tmp_path):
        # `_PATH` を消すときに `_PATH_OLD` を巻き込まないこと。
        p = tmp_path / "t.py"
        p.write_text("_PATH_OLD = 1\n", encoding="utf-8")
        assert retire._drop_constant(p, "_PATH") is False
        assert "_PATH_OLD" in p.read_text(encoding="utf-8")


class TestDropImportLine:
    def test_removes_only_that_import(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "import os\nfrom nous.api.http.sections.chat import render_chat_tab\nimport sys\n",
            encoding="utf-8",
        )
        assert retire._drop_import_line(p, "from nous.api.http.sections.chat import") is True
        text = p.read_text(encoding="utf-8")
        assert "sections.chat" not in text
        assert "import os" in text
        assert "import sys" in text


class TestTargetsExist:
    """削除**前**の repo でだけ意味を持つ検査。

    削除後は対象が消えているのが正しいので、存在を要求してはいけない。
    実際にこれを間違えて、削除後のツリーで自分のテストが 2 本落ちた
    （「消すための道具が、消したあとに赤くなる」）。
    """

    def test_targets_point_at_the_old_screen(self):
        # 消す対象を取り違えると、新画面を消してしまう。パスの形だけは常に見る。
        assert retire.STATIC.name == "static"
        assert retire.SECTIONS.parent.name == "http"
        assert retire.DASHBOARD_PY.name == "dashboard.py"

    def test_every_partial_test_target_exists(self):
        if not retire.STATIC.exists():
            pytest.skip("削除済み。対象が無いのが正しい")
        # リネームで静かに no-op になると、消し残しを見逃す。
        for rel, names in retire.PARTIAL_TESTS:
            path = ROOT / rel
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            for name in names:
                assert f"def {name}(" in text, f"{rel}: {name} が無い"

    def test_dead_imports_and_constants_exist(self):
        if not retire.STATIC.exists():
            pytest.skip("削除済み。対象が無いのが正しい")
        for rel, needle in retire.DEAD_IMPORTS:
            path = ROOT / rel
            if path.exists():
                assert needle in path.read_text(encoding="utf-8"), f"{rel}: {needle} が無い"
        for rel, name in retire.DEAD_CONSTANTS:
            path = ROOT / rel
            if path.exists():
                assert (
                    f"{name} =" in path.read_text(encoding="utf-8")
                ), f"{rel}: {name} が無い"

    def test_parity_instrument_is_where_check_parity_expects(self):
        assert (ROOT / "scripts" / "parity_dashboard.py").exists()
