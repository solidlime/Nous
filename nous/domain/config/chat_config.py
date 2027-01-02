"""ChatConfig — 全設定を集約するFacade Pydanticモデル。

ProviderConfig / SessionConfig / CompressionConfig / ToolConfig の4つの
サブ設定を内包し、後方互換のため全フィールドに直接アクセスできる。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import typing
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from nous.domain.config.agent_yaml import load_agent_yaml, migrate_system_prompt
from nous.domain.config.compression_config import CompressionConfig

# Sub-config imports
from nous.domain.config.provider_config import ProviderConfig
from nous.domain.config.session_config import SessionConfig
from nous.domain.config.tool_config import ToolConfig
from nous.domain.shared.time_utils import format_iso, get_now
from nous.infrastructure.fs import write_json_atomic

if TYPE_CHECKING:
    from pydantic.fields import FieldInfo

logger = logging.getLogger(__name__)

# 後方互換のため定数は残すが内容は空（各 persona 個別生成）
DEFAULT_MCP_SERVERS: list[dict] = []


def _get_base_type(annotation: object) -> type:
    """Extract base Python type from a type annotation (handling Optional, Union, generics)."""
    if annotation is type(None):
        return type(None)
    origin = typing.get_origin(annotation)
    if origin is not None:
        if origin is typing.Union:
            non_none = [a for a in typing.get_args(annotation) if a is not type(None)]
            if non_none:
                return _get_base_type(non_none[0])
            return type(None)
        if origin is list:
            return list
        if origin is dict:
            return dict
        return cast("type", origin)
    return cast("type", annotation)


# 内部既定に固定するサンプリング系フィールド（構築経路で必ず落とす）
_INTERNAL_SAMPLING_KEYS: frozenset[str] = frozenset({"temperature", "max_tokens"})

# Sub-config field name → class mapping
_SUB_CONFIG_MAP: dict[str, type[BaseModel]] = {
    "provider_config": ProviderConfig,
    "session_config": SessionConfig,
    "compression_config": CompressionConfig,
    "tool_config": ToolConfig,
}


# ──────────────────────────────────────────────
# Facade
# ──────────────────────────────────────────────


class ChatConfig(BaseModel):
    """全設定を集約するFacade。

    内部で ProviderConfig / SessionConfig / CompressionConfig / ToolConfig の
    4つのサブ設定を保持。後方互換のため、サブ設定の全フィールドに
    直接アクセスできる (``ChatConfig().api_key`` / ``ChatConfig().model`` 等)。
    シリアライズ時は自動的にフラット化される。
    """

    persona: str | None = None
    updated_at: str | None = None
    # 表示用メタデータ（第8章のロール表示）。正本は agent.yaml。
    role: str = Field(default="", description="このエージェントの立ち位置（例: 観測者）。正本は agent.yaml。")
    emotion_hint_low: float = Field(
        default=0.35, ge=0.0, le=1.0, description="感情 if-then の下側境界。これ未満が弱い。"
    )
    emotion_hint_high: float = Field(default=0.7, ge=0.0, le=1.0, description="感情 if-then の上側境界。超えると強い。")
    emotion_hint_texts: dict[str, list[str]] = Field(
        default_factory=dict, description="感情ラベル→[弱い,中,強い] の文言上書き。空なら既定表。"
    )
    memory_min_score: float = Field(
        default=0.35, description="想起結果を注入する最低スコア。これ未満の記憶は文脈に入れない。"
    )  # 0.35: 複合スコア（recency/importance/relevance）の下位ノイズを切る実測閾値
    memory_relative_min_score: float = Field(
        default=0.92,
        ge=0.0,
        le=1.0,
        description="注入時、上位スコアに対する相対閾値。0で無効。",
    )
    max_attachment_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1024 * 1024,
        le=100 * 1024 * 1024,
        description="添付ファイル1伴の上限バイト（10MB=10485760）。",
    )
    provider_config: ProviderConfig = Field(default_factory=ProviderConfig)
    session_config: SessionConfig = Field(default_factory=SessionConfig)
    compression_config: CompressionConfig = Field(default_factory=CompressionConfig)
    tool_config: ToolConfig = Field(default_factory=ToolConfig)

    # ── コンストラクタ ──────────────────────────

    def __init__(self, /, **data: Any) -> None:
        # Pydantic v2 は __init__ で model_validator(mode="before") を呼ぶので、
        # フラットキーワードは validator で自動分配される。
        super().__init__(**data)

    # ── model_validator: フラットキーワードをサブ設定に分配 ──

    @model_validator(mode="before")
    @classmethod
    def _distribute_flat_fields(cls, data: Any) -> Any:
        """Accept flat field names (api_key, model, ...) AND nested configs."""
        if not isinstance(data, dict):
            return data

        # temperature / max_tokens は内部既定に固定（保存値・旧UI入力で上書きさせない）。
        # 単一のチョークポイント: フラット/ネスト両形態から落とす。
        data = {k: v for k, v in data.items() if k not in _INTERNAL_SAMPLING_KEYS}
        for cfg_name in _SUB_CONFIG_MAP:
            sub = data.get(cfg_name)
            if isinstance(sub, dict):
                data[cfg_name] = {k: v for k, v in sub.items() if k not in _INTERNAL_SAMPLING_KEYS}
            elif isinstance(sub, BaseModel):
                data[cfg_name] = {
                    k: getattr(sub, k) for k in type(sub).model_fields if k not in _INTERNAL_SAMPLING_KEYS
                }

        # サブ設定の全フィールド名セット
        all_sub_keys: set[str] = set()
        for sub_cls in _SUB_CONFIG_MAP.values():
            all_sub_keys.update(sub_cls.model_fields)

        # フラットキーが1つでもあるか？
        if not any(k in all_sub_keys for k in data):
            return data  # そのまま通過（既にネスト形式）

        # フラットキーを対応するサブ設定 dict に振り分け
        result: dict[str, Any] = {}
        for k, v in data.items():
            placed = False
            for cfg_name, sub_cls in _SUB_CONFIG_MAP.items():
                if k in sub_cls.model_fields:
                    existing = result.get(cfg_name)
                    if existing is None:
                        result[cfg_name] = {k: v}
                    elif isinstance(existing, dict):
                        existing[k] = v
                    elif isinstance(existing, BaseModel):
                        # model instance → dict 変換してマージ
                        merged = existing.model_dump()
                        merged[k] = v
                        result[cfg_name] = merged
                    placed = True
                    break
            if not placed:
                result[k] = v
        return result

    # ── __getattr__: 後方互換のためのフィールド委譲 ──

    def __getattr__(self, name: str) -> Any:
        for sub in (
            self.provider_config,
            self.session_config,
            self.compression_config,
            self.tool_config,
        ):
            if hasattr(sub, name):
                return getattr(sub, name)
        msg = f"'{type(self).__name__}' has no attribute '{name}'"
        raise AttributeError(msg)

    def __setattr__(self, name: str, value: Any) -> None:
        for sub in (
            self.provider_config,
            self.session_config,
            self.compression_config,
            self.tool_config,
        ):
            if name in type(sub).model_fields:
                setattr(sub, name, value)
                return
        super().__setattr__(name, value)

    # ── シリアライズ: フラット化 ──

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        d = super().model_dump(**kwargs)
        # サブ設定をフラットに展開
        for cfg_field in (
            "provider_config",
            "session_config",
            "compression_config",
            "tool_config",
        ):
            sub = d.pop(cfg_field, None)
            if isinstance(sub, dict):
                d.update(sub)
        return d

    # ── 全フラットフィールド一覧（Repository で使用） ──

    @classmethod
    def _all_flat_fields(cls) -> dict[str, FieldInfo]:
        """Return all fields including sub-config fields flattened."""
        fields: dict[str, FieldInfo] = {}
        for name, info in cls.model_fields.items():
            sub_cls = _SUB_CONFIG_MAP.get(name)
            if sub_cls is not None:
                for sub_name, sub_info in sub_cls.model_fields.items():
                    fields[sub_name] = sub_info
            else:
                fields[name] = info
        return fields

    # ── 後方互換ヘルパーメソッド（ProviderConfig に委譲） ──

    def get_effective_api_key(self) -> str:
        return self.provider_config.get_effective_api_key()

    def get_effective_model(self) -> str:
        return self.provider_config.get_effective_model()

    def get_effective_base_url(self) -> str:
        return self.provider_config.get_effective_base_url()

    def is_configured(self) -> bool:
        return self.provider_config.is_configured()

    @staticmethod
    def is_secret_field(name: str) -> bool:
        """Return True if *name* is an API key field that must be masked."""
        return name == "api_key" or name.endswith("_api_key")

    @staticmethod
    def is_secret_header_name(header_name: str) -> bool:
        """Return True if *header_name* carries a credential in ``mcp_servers[].headers``."""
        low = header_name.lower()
        return low in ("authorization", "proxy-authorization", "x-api-key", "cookie", "set-cookie") or any(
            tok in low for tok in ("api-key", "api_key", "apikey", "token", "secret", "auth", "credential")
        )

    @staticmethod
    def _mask_secret_str(value: str) -> str:
        if not value:
            return value
        visible = value[:4] if len(value) > 4 else ""
        return visible + "****"

    def to_safe_dict(self) -> dict:
        """Return config as dict with all API keys and MCP credential headers masked."""
        d = self.model_dump()
        for key, value in list(d.items()):
            if self.is_secret_field(key) and isinstance(value, str) and value:
                d[key] = self._mask_secret_str(value)
        if isinstance(d.get("mcp_servers"), list):
            masked_servers: list[dict] = []
            for srv in d["mcp_servers"]:
                if isinstance(srv, dict) and isinstance(srv.get("headers"), dict):
                    srv_copy = dict(srv)
                    srv_copy["headers"] = {
                        hk: (
                            self._mask_secret_str(hv)
                            if isinstance(hv, str) and hv and self.is_secret_header_name(str(hk))
                            else hv
                        )
                        for hk, hv in srv["headers"].items()
                    }
                    masked_servers.append(srv_copy)
                else:
                    masked_servers.append(srv)
            d["mcp_servers"] = masked_servers
        d["is_configured"] = self.is_configured()
        d["effective_model"] = self.get_effective_model()
        d["effective_base_url"] = self.get_effective_base_url()
        return d


# ──────────────────────────────────────────────
# File-based repository (replaces SQLite chat_settings table)
# ──────────────────────────────────────────────


_CHAT_CONFIG_CACHE_LOCK = threading.Lock()
_CHAT_CONFIG_CACHE: dict[
    tuple[str, str],
    tuple[tuple[int, int] | None, tuple[int, int] | None, ChatConfig],
] = {}


def _stat_stamp(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def clear_chat_config_cache() -> None:
    """Clear the process-local ChatConfig mtime cache (for tests)."""
    with _CHAT_CONFIG_CACHE_LOCK:
        _CHAT_CONFIG_CACHE.clear()


class ChatConfigFileRepository:
    """JSON file-based CRUD for ChatConfig, stored per persona as config.json."""

    def __init__(self, data_root: str) -> None:
        self._data_root = data_root

    def _config_path(self, persona: str) -> str:
        return os.path.join(self._data_root, "persona", persona, "config.json")

    def _agent_yaml_path(self, persona: str) -> str:
        return os.path.join(self._data_root, "persona", persona, "agent.yaml")

    def _cache_key(self, persona: str) -> tuple[str, str]:
        return (os.path.abspath(self._data_root), persona)

    def _migrate_from_sqlite(self, persona: str) -> dict | None:
        """既存の memory.sqlite から chat_settings を読んで dict として返す。失敗時は None。"""
        import sqlite3 as _sqlite3

        db_path = os.path.join(self._data_root, "persona", persona, "db", "memory.sqlite")
        if not os.path.exists(db_path):
            return None
        try:
            conn = _sqlite3.connect(db_path)
            conn.row_factory = _sqlite3.Row
            cursor = conn.execute("SELECT * FROM chat_settings WHERE persona = ?", (persona,))
            row = cursor.fetchone()
            conn.close()
            if row is None:
                return None
            columns = [d[0] for d in cursor.description]
            data = dict(zip(columns, row, strict=False))
            # JSON フィールドのパース
            for jf in ("mcp_servers", "enabled_skills", "disabled_tools", "image_gen_presets"):
                if data.get(jf) is not None and isinstance(data.get(jf), str):
                    try:
                        data[jf] = json.loads(data[jf])
                    except json.JSONDecodeError:
                        data[jf] = []
            # bool→int の逆変換 (SQLite は bool を INTEGER で保存している)
            all_fields = ChatConfig._all_flat_fields()
            bool_fields = {k for k, fi in all_fields.items() if _get_base_type(fi.annotation) is bool}
            for bf in bool_fields:
                if bf in data and data[bf] is not None:
                    data[bf] = bool(data[bf])
            # 不要なキーを除去、None でないキーのみ
            nullable = {"updated_at", "context_max_tokens"}
            result = {k: v for k, v in data.items() if k in all_fields and (v is not None or k in nullable)}
            return result
        except Exception:
            logger.warning("Migration from SQLite failed for persona '%s'", persona, exc_info=True)
            return None

    def get(self, persona: str) -> ChatConfig:
        """config.json を読んで agent.yaml を重ねる。不在ならSQLiteから移行、それもなければデフォルト値。"""
        ck = self._cache_key(persona)
        cfg_stamp_before = _stat_stamp(self._config_path(persona))
        yaml_stamp_before = _stat_stamp(self._agent_yaml_path(persona))
        if cfg_stamp_before is not None:
            with _CHAT_CONFIG_CACHE_LOCK:
                cached = _CHAT_CONFIG_CACHE.get(ck)
                if cached is not None and cached[0] == cfg_stamp_before and cached[1] == yaml_stamp_before:
                    return cached[2].model_copy(deep=True)
        # 旧形式の system_prompt は初回に agent.yaml へ畳む（二重正本を作らない）
        migrate_system_prompt(self._data_root, persona)
        result = self._apply_agent_yaml(persona, self._load(persona))
        if cfg_stamp_before is not None:
            cfg_stamp_after = _stat_stamp(self._config_path(persona))
            yaml_stamp_after = _stat_stamp(self._agent_yaml_path(persona))
            # Only cache when stamps did not change mid-read (prevents TOCTOU stale caching).
            if cfg_stamp_after == cfg_stamp_before and yaml_stamp_after == yaml_stamp_before:
                with _CHAT_CONFIG_CACHE_LOCK:
                    _CHAT_CONFIG_CACHE[ck] = (cfg_stamp_before, yaml_stamp_before, result.model_copy(deep=True))
        return result

    def _apply_agent_yaml(self, persona: str, config: ChatConfig) -> ChatConfig:
        """agent.yaml に書かれているキーだけ上書きする（YAML が正本）。"""
        agent = load_agent_yaml(self._data_root, persona)
        if agent is None:
            return config
        for field in ("role", "system_prompt", "model", "enabled_skills", "disabled_tools"):
            if field in agent.model_fields_set:
                setattr(config, field, getattr(agent, field))
        return config

    def _load(self, persona: str) -> ChatConfig:
        path = self._config_path(persona)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                return ChatConfig(**data)
            except (json.JSONDecodeError, ValidationError, OSError) as e:
                logger.warning("Corrupted config.json for '%s': %s, falling back", persona, e)

        # マイグレーション試行
        migrated = self._migrate_from_sqlite(persona)
        if migrated:
            try:
                config = ChatConfig(**migrated)
                self.save(config)
                logger.info("Migrated chat_settings from SQLite to config.json for persona '%s'", persona)
                return config
            except ValidationError:
                logger.warning("Migrated data invalid for '%s', using defaults", persona)

        # デフォルト
        config = ChatConfig(persona=persona)
        self.save(config)
        return config

    def save(self, config: ChatConfig) -> None:
        """config.json にアトミック書き込み (write-temp → rename)。"""
        if not config.persona:
            raise ValueError("ChatConfig.persona is required to save")
        path = self._config_path(config.persona)
        # 書込失敗は呼び出し側が扱う契約。ここで握ると設定が消えたのに成功扱いになる
        os.makedirs(os.path.dirname(path), exist_ok=True)  # pi-lens-ignore: ast-grep:unchecked-throwing-call-python
        data = config.model_dump(mode="json")
        # agent.yaml が持つキーは config.json に書かない。get() は YAML を重ねるので、
        # 書き戻すと次回の get() で古い config.json の値が…ではなく、YAML を消した瞬間に
        # 幽霊値が復活する（二重正本の再発）。ここで落として正本を1つに保つ。
        agent = load_agent_yaml(self._data_root, config.persona)
        for field in agent.model_fields_set if agent else ():
            data.pop(field, None)
        if agent is not None:
            # 人格プロンプトとロールは YAML が唯一の正本。YAML があるなら空でも
            # config.json に残さない——YAML を消した瞬間に空文字が「設定値」として蘇る。
            # YAML が無いときは従来通り config.json を読む(移行前のデータを落とさない)。
            data.pop("system_prompt", None)
            data.pop("role", None)
        data["updated_at"] = format_iso(get_now())
        write_json_atomic(path, data, mkdir=True)
        with _CHAT_CONFIG_CACHE_LOCK:
            _CHAT_CONFIG_CACHE.pop(self._cache_key(config.persona), None)


def resolve_persona_chat_config(repo: object) -> ChatConfig | None:
    """repo._conn から per-persona の ChatConfig を取得する。

    _conn が無ければ None。ChatConfigFileRepository.get() は不在・破損時に
    デフォルトを返すため通常は None にならない。例外は呼び出し側が握る。
    """
    conn = getattr(repo, "_conn", None)
    if conn is None:
        return None
    return ChatConfigFileRepository(conn.data_dir).get(conn.persona)


# ──────────────────────────────────────────────
# ImageAttachment (チャットに添付された画像)
# ──────────────────────────────────────────────


class ImageAttachment(BaseModel):
    """チャットに添付された画像。base64_data は data: URL プレフィックスなしの生Base64。"""

    filename: str
    mime_type: str  # e.g. "image/png", "image/jpeg"
    base64_data: str  # raw base64 (without data: URL prefix)

    @field_validator("base64_data")
    @classmethod
    def _validate_size(cls, v: str) -> str:
        """10MB上限チェック。Base64長さ×3/4 ≒ デコード後サイズ。"""
        max_bytes = 10 * 1024 * 1024  # 10MB
        # 余裕をもって判定: パディング除去後の有効長
        decoded_estimate = len(v) * 3 // 4
        if decoded_estimate > max_bytes:
            raise ValueError(f"Image data exceeds 10MB limit (estimated {decoded_estimate} bytes > {max_bytes} bytes)")
        return v
