"""削除済みチャット・コーダー系モジュールの再導入防止メタテスト。

AST の import 文だけを見る（文字列・docstring の言及は対象外）。
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

REMOVED_MODULES = (
    "nous.application.chat",
    "nous.services",
    "nous.application.workers.activity",
    "nous.application.workers.proactive",
    "nous.application.workers.prospective",
    "nous.application.workers.scheduler",
    "nous.application.workers.announce",
    "nous.application.workers.autonomy",
    "nous.api.http.routers.chat",
    "nous.api.http.routers.dev",
    "nous.api.http.routers.dev_files",
    "nous.api.http.routers.inbox",
    "nous.api.http.routers.kanban",
    "nous.api.http.routers.orchestrator",
    "nous.api.http.routers.pi_extensions",
    "nous.api.http.routers.media",
    "nous.api.mcp._tools_dev",
    "nous.api.mcp._tools_approval",
    "nous.api.mcp._tools_skill",
)


def _is_removed(name: str) -> bool:
    return any(name == prefix or name.startswith(prefix + ".") for prefix in REMOVED_MODULES)


def _removed_imports(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_removed(alias.name):
                    found.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0 and _is_removed(node.module):
            found.append((node.lineno, node.module))
    return found


def test_no_removed_module_imports() -> None:
    files = sorted(
        p
        for root in ("nous", "tests", "scripts")
        for p in (REPO_ROOT / root).rglob("*.py")
        if "__pycache__" not in p.parts
    )
    assert len(files) > 100, f"走査対象が少なすぎる: {len(files)}"

    offenders: list[str] = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for lineno, name in _removed_imports(tree):
            rel = path.relative_to(REPO_ROOT).as_posix()
            offenders.append(f"{rel}:{lineno}  {name}")

    assert not offenders, "削除済みモジュールを import している:\n" + "\n".join(offenders)
