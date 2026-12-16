from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.errors import api_error
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

# パストラバーサル防止。persona 名はディレクトリ名になる。
_PERSONA_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
# スキル名も同じ形に制限する（ディレクトリ名になるため）。
_NAME_RE = _PERSONA_RE
_GIT_RE = re.compile(r"^(https://[\w.-]+(?::\d+)?/[\w./-]+?(?:\.git)?|git@[\w.-]+:[\w./-]+?(?:\.git)?)$")


def _skill_dirs(root: Path) -> list[Path]:
    """root 自体がスキルなら [root]、直下のスキルディレクトリ群ならそれら。"""
    if (root / "SKILL.md").is_file():
        return [root]
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())


def register_skills_routes(mcp) -> None:

    def _merged(persona: str | None) -> list[dict[str, Any]]:
        """グローバル → ペルソナの順に読み、同名はペルソナで上書きする。"""
        from nous.config.settings import get_settings
        from nous.domain.skill import SkillRepository

        settings = get_settings()
        repo = SkillRepository()
        merged: dict[str, Any] = {}
        for skill in repo.load_from_dir(settings.skills_dir, persist=False):
            merged[skill.name] = {**skill.model_dump(), "scope": "global"}
        if persona and _PERSONA_RE.fullmatch(persona):
            persona_dir = os.path.join(settings.persona_dir, persona, "skills")
            if os.path.isdir(persona_dir):
                for skill in repo.load_from_dir(persona_dir, persist=False):
                    merged[skill.name] = {**skill.model_dump(), "scope": "persona"}
        return list(merged.values())

    @mcp.custom_route("/api/skills", methods=["GET"])
    async def list_skills(request: Request) -> JSONResponse:
        return JSONResponse(_merged(None))

    @mcp.custom_route("/api/skills/{persona}", methods=["GET"])
    async def list_persona_skills(request: Request) -> JSONResponse:
        """ペルソナ専用スキルをグローバルに重ねた一覧（sandbox 内の見え方と同じ）。"""
        return JSONResponse(_merged(request.path_params["persona"]))

    @mcp.custom_route("/api/skills/install", methods=["POST"])
    async def install_skills(request: Request) -> JSONResponse:
        """ローカルパス or git URL からスキルをグローバルへ取り込む。

        入口ディレクトリ自体がスキルなら1件、直下に SKILL.md を持つ
        サブディレクトリ群ならまとめて入れる。既存名は 409（overwrite=true で上書き）。
        """
        from nous.config.settings import get_settings

        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return api_error(400, "JSON本文が必要")
        source = str((body or {}).get("source") or "").strip()
        overwrite = bool((body or {}).get("overwrite"))
        if not source:
            return api_error(400, "source（ローカルパス or git URL）が必要")

        tmpdir: str | None = None
        try:
            if _GIT_RE.fullmatch(source):
                tmpdir = tempfile.mkdtemp(prefix="nous-skill-")
                proc = subprocess.run(
                    ["git", "clone", "--depth", "1", source, tmpdir],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if proc.returncode != 0:
                    return api_error(400, f"git clone 失敗: {proc.stderr.strip()[:300]}")
                src_root = Path(tmpdir)
            elif os.path.isabs(source) and os.path.isdir(source):
                src_root = Path(source)
            else:
                return api_error(400, "source は絶対パス（ディレクトリ）か git URL（https / git@）にしてちょうだい")
            found = _skill_dirs(src_root)
            if not found:
                return api_error(400, "SKILL.md を持つスキルが見つからなかった")
            dest_root = Path(get_settings().skills_dir)
            dest_root.mkdir(parents=True, exist_ok=True)
            # 全部そろうまでコピーしない（途中409で半端に残さない）。
            # シンボリックリンクを含むスキルは拒否する（リンク先を複製しない）。
            for d in found:
                if not _NAME_RE.fullmatch(d.name):
                    return api_error(400, f"スキル名 '{d.name}' が不正な形")
                if d.is_symlink() or any(p.is_symlink() for p in d.rglob("*")):
                    return api_error(400, f"'{d.name}' にシンボリックリンクが含まれている")
                if (dest_root / d.name).exists() and not overwrite:
                    return api_error(409, f"'{d.name}' は既にインストール済み", name=d.name)
            installed: list[str] = []
            for d in found:
                name = d.name
                dest = dest_root / name
                try:
                    if dest.is_symlink() or dest.is_file():
                        dest.unlink()
                    elif dest.exists():
                        shutil.rmtree(dest)
                    shutil.copytree(d, dest)
                except OSError as e:
                    return api_error(500, f"'{name}' のコピーに失敗した: {e}")
                installed.append(name)
            return JSONResponse({"installed": installed}, status_code=201)
        except subprocess.TimeoutExpired:
            return api_error(504, "git clone がタイムアウト（120秒）した")
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)

    @mcp.custom_route("/api/skills/{name}", methods=["DELETE"])
    async def delete_skill(request: Request) -> JSONResponse:
        """スキルを削除する。?persona= でペルソナ専用を、無ければグローバルを対象。

        確認なしの1発目は 409 を返す（破壊的操作の二段構え）。
        """
        from nous.config.settings import get_settings

        name = request.path_params.get("name", "")
        if not _NAME_RE.fullmatch(name or ""):
            return api_error(400, "スキル名が不正")
        persona = request.query_params.get("persona") or None
        if persona and not _PERSONA_RE.fullmatch(persona):
            return api_error(400, "persona が不正")
        settings = get_settings()
        base = Path(settings.persona_dir) / persona / "skills" if persona else Path(settings.skills_dir)
        target = base / name
        exists = target.is_symlink() or target.is_dir()
        if not exists:
            return api_error(404, f"スキル '{name}' が無い")
        if request.query_params.get("confirm") != "1":
            return api_error(409, "confirm=1 が必要", name=name, scope="persona" if persona else "global")
        try:
            if target.is_symlink() or target.is_file():
                target.unlink()
            else:
                shutil.rmtree(target)
        except OSError as e:
            return api_error(500, f"削除に失敗した: {e}")
        return JSONResponse({"deleted": name, "scope": "persona" if persona else "global"})
