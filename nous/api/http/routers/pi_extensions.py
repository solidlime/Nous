"""pi 拡張機能のインストール/削除（バックエンド pi への委譲）。

実体は ``pi install`` / ``pi remove`` / ``pi list`` のサブプロセス。
Nous は対象ソースの運搬と結果の表示だけを担う（インストール先の解決は pi の仕事）。
反映には pi-web の再起動が要る場合があるため、応答にその旨を添える。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

_TIMEOUT_S = 300
# pi install が受け付けるソース形: npm:<pkg> / git:<locator> / https://... / ssh://... / git@... / 絶対パス
_SOURCE_RE = re.compile(
    r"^(npm:[\w./@-]+|git:[^\s]+|https://[^\s]+|ssh://[^\s]+|git@[^\s]+|~?/[\w./@ -]+)$"
)


def pi_binary() -> str | None:
    """pi バイナリの場所。PATH 優先、無ければ既知の配置場所を見る。"""
    found = shutil.which("pi")
    if found:
        return found
    for cand in ("/root/.npm-global/bin/pi",):
        if shutil.which(cand):
            return cand
    return None


def parse_pi_list(output: str) -> list[dict[str, str]]:
    """``pi list`` の出力から {source, path} を拾う。

    形:
        User packages:
          npm:pi-lens
            /root/.pi/agent/npm/node_modules/pi-lens
    """
    items: list[dict[str, str]] = []
    lines = output.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.endswith(":") or line[:1] not in (" ", "\t"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent >= 4:  # パス行
            if items and not items[-1].get("path"):
                items[-1]["path"] = stripped
            continue
        items.append({"source": stripped, "path": ""})
    return items


def _run_pi(args: list[str]) -> tuple[int, str, str]:
    binary = pi_binary()
    if not binary:
        return 127, "", "pi バイナリが見つからない"
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"pi {' '.join(args[:1])} がタイムアウト（{_TIMEOUT_S}秒）"
    except OSError as e:
        return 127, "", f"pi の起動に失敗した: {e}"
    return proc.returncode, proc.stdout, proc.stderr


def register_pi_extension_routes(mcp) -> None:

    @mcp.custom_route("/api/pi-extensions", methods=["GET"])
    async def list_pi_extensions(request: Request) -> JSONResponse:
        code, out, err = _run_pi(["list"])
        if code != 0:
            return JSONResponse({"detail": f"pi list 失敗: {(err or out).strip()[:300]}"}, status_code=502)
        return JSONResponse({"extensions": parse_pi_list(out)})

    @mcp.custom_route("/api/pi-extensions/install", methods=["POST"])
    async def install_pi_extension(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse({"detail": "JSON本文が必要"}, status_code=400)
        source = str((body or {}).get("source") or "").strip()
        if not _SOURCE_RE.fullmatch(source):
            return JSONResponse(
                {"detail": "source は npm:<pkg> / git:<locator> / https://... / 絶対パス の形にしてちょうだい"},
                status_code=400,
            )
        import os as _os

        code, out, err = _run_pi(["install", _os.path.expanduser(source)])
        if code != 0:
            return JSONResponse(
                {"detail": f"pi install 失敗: {(err or out).strip()[-500:]}", "source": source},
                status_code=502,
            )
        return JSONResponse(
            {
                "installed": source,
                "output": (out or "").strip()[-500:],
                "note": "反映には pi-web の再起動が要る場合がある。",
            },
            status_code=201,
        )

    @mcp.custom_route("/api/pi-extensions", methods=["DELETE"])
    async def remove_pi_extension(request: Request) -> JSONResponse:
        source = (request.query_params.get("source") or "").strip()
        if not _SOURCE_RE.fullmatch(source):
            return JSONResponse({"detail": "source が不正"}, status_code=400)
        if request.query_params.get("confirm") != "1":
            return JSONResponse({"detail": "confirm=1 が必要", "source": source}, status_code=409)
        import os as _os

        code, out, err = _run_pi(["remove", _os.path.expanduser(source)])
        if code != 0:
            return JSONResponse(
                {"detail": f"pi remove 失敗: {(err or out).strip()[-500:]}", "source": source},
                status_code=502,
            )
        return JSONResponse(
            {"removed": source, "note": "反映には pi-web の再起動が要る場合がある。"}
        )
