#!/usr/bin/env python3
"""全ルートを実際に叩いて 5xx が出ないことを確かめる（#203 の削除検証用）。

なぜテストではなくこれが必要か: 旧画面の削除では、その画面を叩いていた
テストも一緒に消える。消えたテストは二度と守ってくれないので、
`/dashboard/{persona}` が関数内 import で 500 になっていても pytest は緑だった
（実際に踏んだ）。ここでは**登録されているルートそのもの**を列挙して叩くので、
テストが何本残っていようと関係ない。

    python scripts/smoke_http.py              # 叩く
    python scripts/smoke_http.py --list       # 何を叩くか見るだけ

期待する状態コードは緩く見る（401/403/404 は「ルートは生きているが入れない」で
正常扱い）。**5xx だけを異常とする**。消し残しの import は必ず 500 になるため。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 5xx が出たら異常。ただし「まだ実装していない」を明示的に 501 で返している
# ルートは除く（今は無いが、増えたときに理由を書く場所として残す）。
ALLOW_5XX: set[tuple[str, str]] = set()


def _route_paths(app) -> list[str]:
    """Starlette のルート定義から、叩ける GET の経路を集める。"""
    out: list[str] = []
    for r in app.routes:
        path = getattr(r, "path", None)
        methods = getattr(r, "methods", None) or set()
        if not path or "GET" not in methods:
            continue
        # {persona} などは実在する名前で埋める。無い persona は 404 で正常。
        out.append(path.replace("{persona}", "herta").replace("{project}", "nous").replace("{slug}", "nous"))
    return sorted(set(out))


async def _run(paths: list[str]) -> int:
    import httpx

    from nous.main import create_app

    app_mcp = create_app()
    app = app_mcp.streamable_http_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    bad: list[tuple[str, str]] = []
    async with httpx.AsyncClient(transport=transport, base_url="http://smoke") as ac:
        for p in paths:
            try:
                r = await ac.get(p)
            except Exception as exc:  # noqa: BLE001 - 失敗自体を報告したい
                bad.append((p, f"EXC {type(exc).__name__}: {exc}"))
                continue
            if r.status_code >= 500 and ("GET", p) not in ALLOW_5XX:
                body = r.text[:200].replace("\n", " ")
                bad.append((p, f"{r.status_code} {body}"))
    if bad:
        print("NG: 5xx を返すルートがある（消し残った import の典型）:")
        for p, why in bad:
            print(f"  {p} -> {why}")
        return 1
    print(f"OK: {len(paths)} 本の GET ルートが 5xx を返さない")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="叩く経路を出すだけ")
    args = ap.parse_args()

    # 本物のデータを汚さないよう、使い捨ての root で起動する。
    tmp = tempfile.mkdtemp(prefix="smoke-http-")
    env = {
        "NOUS_DATA_ROOT": tmp,
        "NOUS_SERVER__HOST": "127.0.0.1",
        "NOUS_SERVER__PORT": "19998",
        "NOUS_QDRANT__URL": "http://127.0.0.1:1",  # 届かない前提でよい
        "NOUS_LOG_LEVEL": "ERROR",
        "NOUS_IMPORT_DIR": "",
    }
    os.environ.update(env)
    sys.path.insert(0, str(ROOT))

    if args.list:
        from nous.main import create_app

        for p in _route_paths(create_app().streamable_http_app()):
            print(p)
        return 0

    from nous.main import create_app

    paths = _route_paths(create_app().streamable_http_app())
    return asyncio.run(_run(paths))


if __name__ == "__main__":
    raise SystemExit(main())
