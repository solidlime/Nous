"""開発タブのファイルツリー（kanban #252）。読み取り専用。

共有 sandbox の ``/workspace`` は manager が ``{DATA_ROOT}/shared/workspace`` を
bind mount したもの（``nous/services/shared_sandbox.py`` の ``_MOUNTS``）。nous と
manager は同じ ``/data`` を見ているので、ツリーは manager に往復せずホスト側の
同じディレクトリを直接読む —— 読むためだけに lease を取らせない。

**正本はここでは持たない**（コンテナの中身が正本）。だから書き込み・削除の口は
置かない。``path`` は必ずワークスペース根の内側に解決する。
"""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.errors import api_error
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: 1回に返すエントリ数（暴走の歯止め。画面はディレクトリ単位で遅延展開する）。
_MAX_ENTRIES = 500

#: 画面に出す本文の上限。超えたら切らずに断る（切った本文を「全部」と誤解させない）。
_MAX_READ = 200_000

#: 名前検索（``?q=``）で返す上限。部分一致は外れが多いので、掘り切らずに打ち切る。
_MAX_SEARCH = 500


def _root() -> Path:
    from nous.config.settings import get_settings

    return Path(str(get_settings().data_root)) / "shared" / "workspace"


def _safe(path: str) -> Path:
    """``path`` を根の内側に解決する。外に出るものは ValueError。

    根そのものは返さない（ツリーの起点は空文字で表す）。``resolve()`` を通すので、
    ``..`` も、根の外を指す symlink も同じ所で弾かれる。
    """
    root = _root().resolve()
    raw = str(path or "").strip().lstrip("/")
    if not raw:
        return root
    target = (root / raw).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"ワークスペースの外は読めない: {path!r}")
    return target


def _rel(target: Path) -> str:
    root = _root().resolve()
    return "" if target == root else str(target.relative_to(root))


def _entries(target: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for child in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
        try:
            stat = child.stat()  # 消えた・権限が無い子は落とさず飛ばす
        except OSError:
            continue
        is_dir = child.is_dir()
        items.append(
            {
                "name": child.name,
                "type": "dir" if is_dir else "file",
                "size": 0 if is_dir else stat.st_size,
                "mtime": int(stat.st_mtime),
            }
        )
        if len(items) >= _MAX_ENTRIES:
            break
    return items


def _search(root: Path, query: str) -> tuple[list[dict[str, Any]], bool]:
    """``root`` 配下のファイル名を部分一致（大小無視）で掘る。打ち切ったら True。

    symlink は名前が一致していても辿らない・出さない —— 根の外を指すものを通すと
    ``_safe`` の前提（読むものは全部根の内側）が崩れる。読めない子は飛ばす（``_entries`` と同じ）。
    """
    needle = query.lower()
    found: list[dict[str, Any]] = []
    queue = deque([root])
    while queue:
        current = queue.popleft()
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for child in children:
            if child.is_symlink():
                continue
            try:
                stat = child.stat()
            except OSError:
                continue
            if child.is_dir():
                queue.append(child)
                continue
            if needle not in child.name.lower():
                continue
            found.append(
                {
                    "name": child.name,
                    "path": _rel(child),
                    "type": "file",
                    "size": stat.st_size,
                    "mtime": int(stat.st_mtime),
                }
            )
            if len(found) >= _MAX_SEARCH:
                return found, True
    return found, False


def register_dev_files_routes(mcp) -> None:
    @mcp.custom_route("/api/dev/files", methods=["GET"])
    async def dev_files(request: Request) -> JSONResponse:
        """``?path=`` （根からの相対）の1階層。``?q=`` があれば名前で根を再帰検索する。"""
        raw = request.query_params.get("path", "")
        query = request.query_params.get("q", "").strip()
        if query:
            entries, truncated = _search(_root().resolve(), query)
            return JSONResponse({"path": "", "query": query, "entries": entries, "truncated": truncated})
        try:
            target = _safe(raw)
        except ValueError as exc:
            return api_error(400, str(exc))
        if not target.is_dir():
            # 根は manager が最初の利用時に作る（まだ dev_workspace を一度も使っていないだけ）。
            # これを 404 にすると画面は「壊れている」と読む。空＋理由で返す。
            if target == _root().resolve() and not target.exists():
                return JSONResponse({"path": "", "entries": [], "missing": True})
            return api_error(404, f"ディレクトリが無い: {raw!r}")
        try:
            entries = _entries(target)
        except PermissionError:
            return api_error(403, f"読む権限が無い: {raw!r}")
        except OSError as exc:
            logger.exception("dev_files failed: %s", exc)
            return api_error(500, f"読めない: {raw!r}")
        return JSONResponse({"path": _rel(target), "entries": entries})

    @mcp.custom_route("/api/dev/file", methods=["GET"])
    async def dev_file(request: Request) -> JSONResponse:
        """``?path=`` の本文を返す。バイナリと大きすぎるものは断る。"""
        raw = request.query_params.get("path", "")
        try:
            target = _safe(raw)
        except ValueError as exc:
            return api_error(400, str(exc))
        if not target.is_file():
            return api_error(404, f"ファイルが無い: {raw!r}")
        size = target.stat().st_size
        if size > _MAX_READ:
            return api_error(413, f"大きすぎる（{size} > {_MAX_READ}）: {raw!r}")
        try:
            data = target.read_bytes()
        except PermissionError:
            return api_error(403, f"読む権限が無い: {raw!r}")
        if b"\0" in data:
            return api_error(415, f"バイナリは本文に出さない（{size} bytes）: {raw!r}")
        return JSONResponse(
            {
                "path": _rel(target),
                "size": size,
                "text": data.decode("utf-8", errors="replace"),
            }
        )


__all__ = ["register_dev_files_routes"]
