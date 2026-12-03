"""HTTP スモークの検査。

#203 の削除検証で使う。**5xx だけを異常**とし、401/403/404 は正常扱い
（ルートは生きているが入れない、は正常）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("smoke_http", ROOT / "scripts" / "smoke_http.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


smoke = _load()


class TestRoutePaths:
    def _app(self, routes):
        from types import SimpleNamespace

        return SimpleNamespace(routes=[SimpleNamespace(path=p, methods=m) for p, m in routes])

    def test_only_get_routes(self):
        app = self._app([("/a", {"GET"}), ("/b", {"POST"}), ("/c", {"GET", "POST"})])
        assert smoke._route_paths(app) == ["/a", "/c"]

    def test_path_params_are_filled(self):
        # 埋めないと Starlette 側で解決できず、全件 404 になって
        # 「5xx が無い」という無意味な緑になる。
        app = self._app([("/next/{persona}", {"GET"})])
        assert smoke._route_paths(app) == ["/next/herta"]

    def test_sorted_and_unique(self):
        app = self._app([("/b", {"GET"}), ("/a", {"GET"}), ("/a", {"GET"})])
        assert smoke._route_paths(app) == ["/a", "/b"]

    def test_routes_without_path_are_skipped(self):
        from types import SimpleNamespace

        assert smoke._route_paths(SimpleNamespace(routes=[SimpleNamespace(path=None, methods={"GET"})])) == []


class TestRealApp:
    def test_registered_routes_include_the_new_screen(self):
        # 0 人でも開ける入口が登録されていること（#221 の退行検出）。
        from nous.main import create_app

        paths = smoke._route_paths(create_app().streamable_http_app())
        assert "/" in paths
        assert "/next" in paths
        assert "/next/herta" in paths
