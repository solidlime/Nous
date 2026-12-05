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

    def test_hold_can_be_waived_only_with_a_reason(self, capsys):
        # 保留を外す判断は人間ができるが、理由無しには外せない。
        # 「理由を残さずに開けられた」が今回の不自の型なので、そこを門にする。
        retire.check_hold("2026-12-04", "2026-12-05", "user decision")
        out = capsys.readouterr().out
        assert "保留を解除した" in out
        assert "user decision" in out

    def test_empty_reason_does_not_waive(self):
        with pytest.raises(SystemExit) as e:
            retire.check_hold("2026-12-04", "2026-12-05", "")
        assert e.value.code == 1


class TestDropConstant:
    def test_removes_multiline_assignment(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "import os\n\n_PATH = (\n    os.path / 'a'\n    / 'b'\n)\n\n\ndef keep():\n    return os\n",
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


class TestDropDefs:
    def test_removes_top_level_function(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "def keep_before():\n    return 1\n\n\ndef drop_me():\n    return 2\n\n\ndef keep_after():\n    return 3\n",
            encoding="utf-8",
        )
        assert retire._drop_defs(p, ["drop_me"]) == []
        text = p.read_text(encoding="utf-8")
        assert "drop_me" not in text
        assert "keep_before" in text and "keep_after" in text

    def test_removes_class_with_decorator(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "import pytest\n\n\n"
            "@pytest.mark.integration\n"
            "class DropMe:\n"
            "    def test_a(self):\n        pass\n\n\n"
            "class Keep:\n    pass\n",
            encoding="utf-8",
        )
        assert retire._drop_defs(p, ["DropMe"]) == []
        text = p.read_text(encoding="utf-8")
        assert "DropMe" not in text
        assert "class Keep" in text
        assert "pytest.mark.integration" not in text
        assert "import pytest" in text

    def test_removes_async_function(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text(
            "async def drop_me():\n    return 1\n\n\nclass Keep:\n    pass\n",
            encoding="utf-8",
        )
        assert retire._drop_defs(p, ["drop_me"]) == []
        assert "drop_me" not in p.read_text(encoding="utf-8")

    def test_indented_same_name_is_not_cut(self, tmp_path):
        # メソッドはトップレベルではないので消さない。
        p = tmp_path / "t.py"
        p.write_text("class T:\n    def drop_me(self):\n        pass\n", encoding="utf-8")
        assert retire._drop_defs(p, ["drop_me"]) == ["drop_me"]
        assert "drop_me" in p.read_text(encoding="utf-8")

    def test_multiple_names(self, tmp_path):
        p = tmp_path / "t.py"
        p.write_text("def a():\n    pass\n\n\ndef b():\n    pass\n\n\ndef c():\n    pass\n", encoding="utf-8")
        assert retire._drop_defs(p, ["a", "c"]) == []
        text = p.read_text(encoding="utf-8")
        assert "def b" in text
        assert "def a" not in text and "def c" not in text


class TestDropRouteRegistration:
    def test_drops_route_and_import(self, tmp_path):
        p = tmp_path / "r.py"
        p.write_text(
            "from x import (\n    get_chat_layout,\n    other,\n)\n"
            "\n"
            "def register(mcp):\n"
            '    mcp.custom_route("/api/chat/{persona}/layout", methods=["GET"])(get_chat_layout)\n'
            '    mcp.custom_route("/api/chat/{persona}/ok", methods=["GET"])(other)\n',
            encoding="utf-8",
        )
        assert retire._drop_route_registration(p, "/api/chat/{persona}/layout") is True
        text = p.read_text(encoding="utf-8")
        assert "/layout" not in text
        assert "get_chat_layout," not in text
        assert "other" in text
        assert "/ok" in text

    def test_prefix_collision_does_not_drop_neighbour(self, tmp_path):
        # `/dashboard/{persona}` は `/api/dashboard/{persona}` の部分文字列。
        # 部分一致で探すと、消してはいけない API ルートを静かに消す。
        p = tmp_path / "r.py"
        p.write_text(
            "def register(mcp):\n"
            '    mcp.custom_route("/dashboard/{persona}", methods=["GET"])(old_page)\n'
            '    mcp.custom_route("/api/dashboard/{persona}", methods=["GET"])(dashboard_data)\n',
            encoding="utf-8",
        )
        assert retire._drop_route_registration(p, "/dashboard/{persona}") is True
        text = p.read_text(encoding="utf-8")
        assert 'custom_route("/dashboard/{persona}"' not in text
        assert 'custom_route("/api/dashboard/{persona}"' in text
        assert "dashboard_data" in text

    def test_removes_every_matching_registration(self, tmp_path):
        # 同じ経路を2箇所で登録している場合も両方消す。
        p = tmp_path / "r.py"
        p.write_text(
            'a = custom_route("/x", m=[])(h1)\nb = custom_route("/x", m=[])(h2)\nc = custom_route("/y", m=[])(h3)\n',
            encoding="utf-8",
        )
        assert retire._drop_route_registration(p, "/x") is True
        text = p.read_text(encoding="utf-8")
        assert 'custom_route("/x"' not in text
        assert 'custom_route("/y"' in text

    def test_missing_route_reports_false(self, tmp_path):
        p = tmp_path / "r.py"
        p.write_text('custom_route("/y", m=[])(h3)\n', encoding="utf-8")
        assert retire._drop_route_registration(p, "/x") is False


class TestDropDocEndpoint:
    def _doc(self, tmp_path, monkeypatch, body):
        p = tmp_path / "http.md"
        p.write_text(body, encoding="utf-8")
        monkeypatch.setattr(retire, "HTTP_DOC", p)
        return p

    def test_drops_section_until_next_heading(self, tmp_path, monkeypatch):
        p = self._doc(
            tmp_path,
            monkeypatch,
            "### `GET /a`\n\nold body\n\n### `GET /b`\n\nkeep\n",
        )
        assert retire._drop_doc_endpoint("/a") is True
        text = p.read_text(encoding="utf-8")
        assert "/a" not in text
        assert "old body" not in text
        assert "### `GET /b`" in text
        assert "keep" in text

    def test_stops_at_horizontal_rule(self, tmp_path, monkeypatch):
        p = self._doc(
            tmp_path,
            monkeypatch,
            "### `GET /a`\n\nold\n\n---\n\n## Next\n",
        )
        assert retire._drop_doc_endpoint("/a") is True
        text = p.read_text(encoding="utf-8")
        assert "old" not in text
        assert "---" in text
        assert "## Next" in text

    def test_prefix_collision_does_not_drop_neighbour(self, tmp_path, monkeypatch):
        # `/dashboard/{persona}` は `### `GET /api/dashboard/{persona}`` の
        # 部分文字列。完全一致で探さないと実装にある節まで消える。
        p = self._doc(
            tmp_path,
            monkeypatch,
            "### `GET /dashboard/{persona}`\n\nold\n\n### `GET /api/dashboard/{persona}`\n\nkeep\n",
        )
        assert retire._drop_doc_endpoint("/dashboard/{persona}") is True
        text = p.read_text(encoding="utf-8")
        assert "### `GET /dashboard/{persona}`" not in text
        assert "### `GET /api/dashboard/{persona}`" in text
        assert "keep" in text

    def test_absent_returns_false(self, tmp_path, monkeypatch):
        p = self._doc(tmp_path, monkeypatch, "### `GET /b`\n\nkeep\n")
        assert retire._drop_doc_endpoint("/nope") is False
        assert "keep" in p.read_text(encoding="utf-8")


class TestDropVitestStaticGlob:
    def _cfg(self, tmp_path, monkeypatch, body):
        p = tmp_path / "vitest.config.js"
        p.write_text(body, encoding="utf-8")
        monkeypatch.setattr(retire, "VITEST_CONFIG", p)
        return p

    def test_drops_static_glob_only(self, tmp_path, monkeypatch):
        p = self._cfg(
            tmp_path,
            monkeypatch,
            "include: ['nous/api/http/static/**/*.test.js', "
            "'nous/api/http/static-next/**/*.test.js', 'extensions/**/*.test.ts'],\n",
        )
        assert retire._drop_vitest_static_glob() is True
        text = p.read_text(encoding="utf-8")
        assert "http/static/**" not in text
        # static-next は前方一致で static を含むので、巻き込んでいないことを見る。
        assert "nous/api/http/static-next/**/*.test.js" in text
        assert "extensions/**/*.test.ts" in text

    def test_absent_returns_false(self, tmp_path, monkeypatch):
        p = self._cfg(tmp_path, monkeypatch, "include: ['x/**/*.test.js'],\n")
        assert retire._drop_vitest_static_glob() is False
        assert "x/**/*.test.js" in p.read_text(encoding="utf-8")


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
                assert f"def {name}(" in text or f"class {name}:" in text, f"{rel}: {name} が無い"

    def test_dead_routes_exist(self):
        if not retire.STATIC.exists():
            pytest.skip("削除済み。対象が無いのが正しい")
        for handler_file, handler_names, route_file, needle in retire.DEAD_ROUTES:
            hp = ROOT / handler_file
            if hp.exists():
                text = hp.read_text(encoding="utf-8")
                for name in handler_names:
                    assert f"def {name}(" in text, f"{handler_file}: {name}"
            rp = ROOT / route_file
            if rp.exists():
                assert needle in rp.read_text(encoding="utf-8"), route_file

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
                assert f"{name} =" in path.read_text(encoding="utf-8"), f"{rel}: {name} が無い"

    def test_parity_instrument_is_where_check_parity_expects(self):
        assert (ROOT / "scripts" / "parity_dashboard.py").exists()


class TestDeadEndpoints:
    """旧画面を消した後に、呼び元の無い EP を数える。

    カード #203 には「旧専用ルーター約78EP」と書かれていたが、実測すると
    「旧画面だけが呼ぶ」ものは 4 件だった。人の手で数えた数は前提として
    信用できない。だから数える側を固定する。
    """

    def _tree(self, tmp_path, *, legacy: str = "", live: str = "", routes: str = ""):
        pkg = tmp_path / "nous"
        router = pkg / "api" / "router.py"
        router.parent.mkdir(parents=True)
        router.write_text(routes, encoding="utf-8")
        for d in ("nous/api/http/static", "nous/api/http/static-next", "pi", "scripts"):
            (tmp_path / d).mkdir(parents=True)
        if legacy:
            (tmp_path / "nous" / "api" / "http" / "static" / "a.js").write_text(legacy, encoding="utf-8")
        if live:
            (tmp_path / "nous" / "api" / "http" / "static-next" / "b.js").write_text(live, encoding="utf-8")
        return pkg

    def test_reports_endpoint_only_the_old_screen_called(self, tmp_path, monkeypatch):
        pkg = self._tree(
            tmp_path,
            legacy="fetch('/api/ghost'); fetch('/api/live')",
            live="fetch('/api/live')",
            routes='mcp.custom_route("/api/ghost", methods=["GET"])(h)\nmcp.custom_route("/api/live", methods=["GET"])(h)\n',
        )
        monkeypatch.setattr(retire, "ROOT", tmp_path)
        monkeypatch.setattr(retire, "PKG", pkg)
        assert [d.split()[0] for d in retire.check_dead_endpoints()] == ["/api/ghost"]

    def test_endpoints_no_screen_ever_called_are_not_reported(self, tmp_path, monkeypatch):
        """`/api/orchestrator/tick` のような運用用 EP を巻き込まない。

        旧画面が呼んでいたものだけが「今回の削除の残骸」。
        """
        pkg = self._tree(
            tmp_path,
            legacy="fetch('/api/live')",
            live="fetch('/api/live')",
            routes='mcp.custom_route("/api/orchestrator/tick", methods=["POST"])(h)\n'
            'mcp.custom_route("/api/live", methods=["GET"])(h)\n',
        )
        monkeypatch.setattr(retire, "ROOT", tmp_path)
        monkeypatch.setattr(retire, "PKG", pkg)
        assert retire.check_dead_endpoints() == []

    def test_test_files_do_not_count_as_callers(self, tmp_path, monkeypatch):
        """テストだけが叩いている EP を「生きている」と数えたら、番人が黙る。"""
        pkg = self._tree(
            tmp_path,
            legacy="fetch('/api/ghost')",
            live="",
            routes='mcp.custom_route("/api/ghost", methods=["GET"])(h)\n',
        )
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "t.py").write_text('"/api/ghost"', encoding="utf-8")
        monkeypatch.setattr(retire, "ROOT", tmp_path)
        monkeypatch.setattr(retire, "PKG", pkg)
        assert [d.split()[0] for d in retire.check_dead_endpoints()] == ["/api/ghost"]

    def test_path_params_are_wildcards(self, tmp_path, monkeypatch):
        """`{persona}` を固定文字列で探すと、実在する呼び元を見落とす。"""
        pkg = self._tree(
            tmp_path,
            legacy="get(`/api/memories/${p}/${k}`)",
            live="get(`/api/memories/${p}/${k}`)",
            routes='mcp.custom_route("/api/memories/{persona}/{key}", methods=["GET"])(h)\n',
        )
        monkeypatch.setattr(retire, "ROOT", tmp_path)
        monkeypatch.setattr(retire, "PKG", pkg)
        assert retire.check_dead_endpoints() == []

    def test_kept_endpoints_need_a_reason(self):
        """理由の無い EP を黙って残せない。

        判断を飛ばすと「消し忘れ」と「意図して残した」が見分けられなくなり、
        来年もう一度同じ調査をすることになる。
        """
        for path, reason in retire.KEPT_ENDPOINTS.items():
            assert reason.strip(), f"{path} に理由が無い"
            assert len(reason) > 8, f"{path} の理由が短すぎる: {reason}"

    def test_no_dead_endpoint_is_left_undecided(self):
        """実リポジトリで、判断待ちの EP がゼロであること。"""
        left = [d for d in retire.check_dead_endpoints() if d.split()[0] not in retire.KEPT_ENDPOINTS]
        assert left == [], f"消すか KEPT_ENDPOINTS に理由を書くこと: {left}"

    def test_guard_sees_the_post_deletion_state(self):
        """番人は「消す前のスナップショット」と「消した後の登録状態」を突き合わせる。

        これを削除前のコーパスで判定すると、`static/` が消えた後は全部
        「呼ばれていない」になり、**必ず通る門番**になる。実際にそうなっていた。
        """
        snapshot = ["/api/ghost  (r.py)", "/api/kept  (r.py)"]
        still = {"/api/ghost", "/api/kept"}
        kept = {"/api/kept": "理由"}
        assert retire.undecided_endpoints(snapshot, still, kept) == ["/api/ghost  (r.py)"]

    def test_guard_accepts_a_deleted_endpoint(self):
        snapshot = ["/api/ghost  (r.py)"]
        assert retire.undecided_endpoints(snapshot, set(), {}) == []

    def test_guard_reports_nothing_when_every_survivor_has_a_reason(self):
        snapshot = ["/api/a  (r.py)", "/api/b  (r.py)"]
        kept = {"/api/a": "理由1", "/api/b": "理由2"}
        assert retire.undecided_endpoints(snapshot, {"/api/a", "/api/b"}, kept) == []
