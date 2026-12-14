"""MCPサーバー共有カタログ。{data_root}/config/mcp_servers.json が正本。

ペルソナ別わりあては ChatConfig.tools.mcp_enabled（id列）。legacy の
per-persona mcp_servers は初回ロード時に一度だけカタログへ移行し、
以後は読まない（フィールドは保存互換のため残置）。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from nous.domain.config.chat_config import ChatConfig, ChatConfigFileRepository
from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_PERSONA_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def slugify_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:63].strip("-")
    return slug or "server"


def catalog_path(data_root: str) -> str:
    return os.path.join(data_root, "config", "mcp_servers.json")


def list_personas(data_root: str) -> list[str]:
    base = os.path.join(data_root, "persona")
    if not os.path.isdir(base):
        return []
    out = []
    for entry in sorted(os.listdir(base)):
        if _PERSONA_RE.fullmatch(entry) and os.path.isfile(os.path.join(base, entry, "config.json")):
            out.append(entry)
    return out


def _normalize(entry: dict, sid: str) -> dict[str, Any]:
    url = str(entry.get("url") or "")
    transport = str(entry.get("transport") or ("http" if url else "stdio"))
    return {
        "id": sid,
        "name": str(entry.get("name") or sid),
        "transport": transport,
        "url": url,
        "command": str(entry.get("command") or ""),
        "args": [str(a) for a in (entry.get("args") or [])],
        "headers": {str(k): str(v) for k, v in (entry.get("headers") or {}).items()},
        "enabled": bool(entry.get("enabled", True)),
    }


def _unique_id(base_id: str, taken: set[str]) -> str:
    sid, n = base_id, 2
    while sid in taken:
        sid = f"{base_id}-{n}"
        n += 1
    return sid


def load_catalog(data_root: str) -> dict[str, Any]:
    """カタログを読む。無ければ legacy から一度だけ移行する（冪等）。"""
    path = catalog_path(data_root)
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("servers"), list):
                return data
        except (OSError, json.JSONDecodeError):
            # 破損した正本は退避してから空で扱う（次回書き込みで黙って全消ししない）。
            corrupt = path + ".corrupt"
            if os.path.exists(corrupt):
                corrupt = f"{corrupt}.{uuid.uuid4().hex[:8]}"
            try:
                os.replace(path, corrupt)
            except OSError:
                logger.warning("mcp catalog corrupt and cannot quarantine path=%s", path, exc_info=True)
                return {"version": 1, "servers": []}
            logger.warning("mcp catalog corrupt, quarantined to %s", corrupt)
            # 退避後はパスが消えるので legacy から再構築する（空で上書き確定にしない）。
            return ensure_mcp_catalog_migrated(data_root)
        return {"version": 1, "servers": []}
    return ensure_mcp_catalog_migrated(data_root)


def save_catalog(data_root: str, catalog: dict[str, Any]) -> None:
    path = catalog_path(data_root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2, ensure_ascii=False)
    if os.path.exists(path):
        try:
            with open(path, "rb") as src, open(path + ".bak", "wb") as dst:
                dst.write(src.read())
        except OSError:
            logger.warning("mcp catalog backup failed path=%s", path, exc_info=True)
    os.replace(tmp, path)


def ensure_mcp_catalog_migrated(data_root: str) -> dict[str, Any]:
    """legacy per-persona mcp_servers をカタログへ昇格する。カタログがあれば何もしない。"""
    path = catalog_path(data_root)
    if os.path.exists(path):
        return load_catalog(data_root)
    repo = ChatConfigFileRepository(data_root)
    servers: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}
    taken: set[str] = set()
    assignments: dict[str, list[str]] = {}
    for persona in list_personas(data_root):
        try:
            config = repo.get(persona)
        except Exception:
            logger.warning("mcp migration: config unreadable persona=%s", persona, exc_info=True)
            continue
        ids: list[str] = []
        for entry in config.mcp_servers or []:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            name = str(entry["name"])
            existing = by_name.get(name)
            if existing is None:
                sid = _unique_id(slugify_id(name), taken)
                taken.add(sid)
                existing = _normalize(entry, sid)
                by_name[name] = existing
                servers.append(existing)
            elif entry.get("headers"):
                # 同名マージ: 実値ヘッダーは後勝ちで実鍵を守る
                existing["headers"].update({str(k): str(v) for k, v in entry["headers"].items()})
            ids.append(existing["id"])
        assignments[persona] = ids
    # わりあて書き込みを先に。失敗したらカタログを保存せず、次回ロードで再試行させる
    # （片道にしない）。既に mcp_enabled が入っているペルソナは上書きしない
    # （カタログファイルだけ消えた場合に legacy で現行わりあてを潰さないため）。
    failed = False
    for persona, ids in assignments.items():
        if not ids:
            continue
        try:
            config = repo.get(persona)
            if config.mcp_enabled:
                continue
            config.mcp_enabled = ids
            repo.save(config)
        except Exception:
            failed = True
            logger.warning("mcp migration: assignment write failed persona=%s", persona, exc_info=True)
    if failed:
        logger.warning("mcp migration incomplete; catalog not saved, will retry on next load")
        return {"version": 1, "servers": servers}
    catalog = {
        "version": 1,
        "servers": servers,
        "migrated_at": datetime.now(timezone.utc).isoformat(),
    }
    save_catalog(data_root, catalog)
    logger.info("mcp catalog migrated servers=%d personas=%d", len(servers), len(assignments))
    return catalog


def mask_server(entry: dict[str, Any]) -> dict[str, Any]:
    out = dict(entry)
    headers = entry.get("headers")
    if isinstance(headers, dict):
        out["headers"] = {
            hk: (
                ChatConfig._mask_secret_str(hv)
                if isinstance(hv, str) and hv and ChatConfig.is_secret_header_name(str(hk))
                else hv
            )
            for hk, hv in headers.items()
        }
    return out


def effective_mcp_servers(data_root: str, config: ChatConfig) -> list[dict[str, Any]]:
    """わりあて順にカタログを解決した実効MCP定義（実値ヘッダー込み）。

    カタログ未移行の既存マシンでは load_catalog が移行を済ませてから解決するため、
    呼び出し側は legacy を意識しなくてよい。
    """
    catalog = load_catalog(data_root)
    by_id = {s["id"]: s for s in catalog.get("servers", []) if isinstance(s, dict) and s.get("id")}
    out = []
    for sid in config.mcp_enabled or []:
        entry = by_id.get(sid)
        if entry is not None:
            out.append({k: v for k, v in entry.items() if k != "id"})
    return out


def all_assignments(data_root: str) -> dict[str, list[str]]:
    repo = ChatConfigFileRepository(data_root)
    out: dict[str, list[str]] = {}
    for persona in list_personas(data_root):
        try:
            out[persona] = list(repo.get(persona).mcp_enabled or [])
        except Exception:
            out[persona] = []
    return out
