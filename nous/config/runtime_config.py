"""Runtime configuration manager with hot-reload support."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import typing
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

from pydantic import TypeAdapter, ValidationError

from nous.config.settings import Settings, get_settings
from nous.infrastructure.fs import write_json_atomic
from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)


# Settings metadata: which settings can be hot-reloaded
SETTINGS_META: dict[str, dict[str, dict]] = {
    "server": {
        "host": {"hot_reload": False, "description": "Server bind address"},
        "port": {"hot_reload": False, "description": "Server port"},
    },
    "mcp_security": {
        "allowed_hosts": {
            "hot_reload": False,
            "description": "Allowed Host headers for /mcp (comma-separated: exact, host:*, *.example.com:*, 192.168.50.*:*, CIDR 192.168.50.0/24:*). Restart to apply.",
        },
        "allowed_origins": {
            "hot_reload": False,
            "description": "Allowed Origin headers for /mcp (comma-separated: scheme:// prefix, same host patterns, scheme may be *). Restart to apply.",
        },
    },
    "embedding": {
        "model": {"hot_reload": True, "description": "Embedding model name", "reload_time": "10-60s"},
        "tokenizer": {"hot_reload": True, "description": "Tokenizer name (paired with model)", "reload_time": "10-60s"},
        "dimensions": {"hot_reload": True, "description": "MRL truncated dimensions", "reload_time": "10-60s"},
        "device": {"hot_reload": True, "description": "Device (cpu/cuda)", "reload_time": "10-60s"},
        "batch_size": {"hot_reload": True, "description": "Embedding batch size"},
    },
    "reranker": {
        "model": {"hot_reload": True, "description": "Reranker model name", "reload_time": "5-30s"},
        "enabled": {"hot_reload": True, "description": "Enable reranker"},
    },
    "qdrant": {
        "url": {"hot_reload": True, "description": "Qdrant server URL", "reload_time": "1-3s"},
        "api_key": {"hot_reload": True, "description": "Qdrant API key", "masked": True},
        "collection_prefix": {"hot_reload": True, "description": "Collection name prefix"},
    },
    "general": {
        "timezone": {"hot_reload": True, "description": "Timezone"},
        # setup_logging は起動時に1回だけ読む（oracle PLAN 審査 #5）— 再起動要。
        "log_level": {"hot_reload": False, "description": "Log level. Restart to apply."},
        "persona_dir": {"hot_reload": False, "description": "Persona data directory"},
        "api_key": {
            "hot_reload": True,
            "masked": True,
            "description": "HTTP Bearer credential (empty = dev pass-through, restart not required)",
        },
        # 旧名 silence_hours（ChatConfig の session_notes 静寂閾値とは別物）。
        # session_events.py がイベント処理時に動的 getattr で参照する。
        "session_silence_hours": {
            "hot_reload": True,
            "description": "Hours of no interaction before a session is considered ended",
        },
        "approval_timeout_seconds": {
            "hot_reload": True,
            "description": "Seconds to wait for user approval (sudo / agent confirmation)",
        },
    },
    # LLM provider API keys — Settings 直下フィールドは get_effective_api_key が直接
    # 読む。ここは RCM (hot-reload overrides) 経由の仮想カテゴリ（Phase 0 ガード対象）。
    "api_keys": {
        "anthropic_api_key": {"hot_reload": True, "masked": True, "description": "Anthropic API key"},
        "openai_api_key": {"hot_reload": True, "masked": True, "description": "OpenAI API key"},
        "openrouter_api_key": {"hot_reload": True, "masked": True, "description": "OpenRouter API key"},
        "google_api_key": {"hot_reload": True, "masked": True, "description": "Google API key"},
        "opencode_go_api_key": {"hot_reload": True, "masked": True, "description": "opencode.go API key"},
    },
    # 補助 LLM 接続（表示名 "LLM (補助)"）。AppContext 構築時の _init_brain_llm が
    # 焼き込むため再起動要。timeout/vision/extraction の4キーは呼び出し時参照。
    "memory_enrichment": {
        "enabled": {
            "hot_reload": False,
            "description": "Enable auxiliary LLM (memory extraction / brain). Restart to apply.",
        },
        "provider": {"hot_reload": False, "description": "LLM provider. Restart to apply."},
        "model": {"hot_reload": False, "description": "Model name. Restart to apply."},
        "base_url": {"hot_reload": False, "description": "Provider base URL. Restart to apply."},
        "api_key": {"hot_reload": False, "masked": True, "description": "Provider API key. Restart to apply."},
        "timeout_seconds": {"hot_reload": True, "description": "Request timeout for auxiliary LLM calls"},
        "vision_models": {
            "hot_reload": True,
            "description": "Model name prefixes that accept image input (JSON list)",
        },
        "non_vision_models": {
            "hot_reload": True,
            "description": "Model name prefixes that never accept image input (JSON list)",
        },
        "extraction_max_tokens": {
            "hot_reload": True,
            "description": "max_tokens for memory extraction LLM (cost driver)",
        },
    },
    "search": {
        "injection_max_bm25": {
            "hot_reload": True,
            "description": 'FTS OR-fallback bar per token kind (JSON, e.g. {"bigram": 2.0, "word": 2.0})',
        },
        "rerank_enabled": {
            "hot_reload": True,
            "description": "Enable cross-encoder rerank stage (partial rerank can reorder, see notes)",
        },
        "recency_lambda": {
            "hot_reload": True,
            "description": "Exponential decay lambda for memory recency boost (0.5 = half-life 1 day)",
        },
    },
    "wiki": {
        "enabled": {"hot_reload": True, "description": "Enable wiki worker", "reload_time": "next cycle"},
        "interval_seconds": {"hot_reload": True, "description": "Wiki compilation cycle (seconds)"},
        "run_at_hour": {"hot_reload": True, "description": "Hour of day to run (-1 = interval only)"},
        "run_at_tz": {"hot_reload": True, "description": "Timezone for run_at_hour"},
        "topics_per_cycle": {"hot_reload": True, "description": "Topics compiled per cycle"},
        "journal_enabled": {"hot_reload": True, "description": "Enable journal (diary) generation"},
        "journal_max_sources": {"hot_reload": True, "description": "Max sources per journal page"},
        "journal_activity_max_events": {
            "hot_reload": True,
            "description": "Max session events per type for activity material",
        },
        "journal_activity_chars": {"hot_reload": True, "description": "Max total chars for activity material"},
        "journal_apply_state": {"hot_reload": True, "description": "Reflect journal events to persona state"},
        "journal_include_activity": {"hot_reload": True, "description": "Include persona activities in journal"},
        "journal_tomorrow_tasks": {"hot_reload": True, "description": "Generate tomorrow's task list in journal"},
        "journal_tomorrow_max": {"hot_reload": True, "description": "Max tomorrow tasks"},
        "life_enabled": {"hot_reload": True, "description": "Enable persona life simulation (non-chat living)"},
        "life_events_per_day": {"hot_reload": True, "description": "Life events generated per day"},
        "conflict_check_enabled": {
            "hot_reload": True,
            "description": "Request conflicts/questions in compilation prompt",
        },
        "max_open_questions": {"hot_reload": True, "description": "Max unresolved open questions"},
        "research_enabled": {"hot_reload": True, "description": "Enable research during compilation"},
        "max_research_per_cycle": {"hot_reload": True, "description": "Questions researched per cycle"},
        "research_max_tool_calls": {"hot_reload": True, "description": "Max tool calls per research question"},
        "max_memories_per_topic": {"hot_reload": True, "description": "Max memories pulled per topic"},
        "max_sources_per_page": {"hot_reload": True, "description": "Max sources per wiki page (split if exceeded)"},
        "stale_days": {"hot_reload": True, "description": "Days before a page is forced for revision"},
        "max_page_bytes": {"hot_reload": True, "description": "Max page size in bytes"},
        "min_topic_memories": {"hot_reload": True, "description": "Min memories for a topic to be compiled"},
        "worker_retry_seconds": {"hot_reload": True, "description": "Wiki worker idle wait / retry (seconds)"},
        "worker_error_retry_seconds": {"hot_reload": True, "description": "Wiki worker error retry (seconds)"},
        "provider": {"hot_reload": True, "description": "Wiki compilation LLM provider"},
        "api_key": {"hot_reload": True, "masked": True, "description": "Wiki compilation LLM API key"},
        "model": {"hot_reload": True, "description": "Wiki compilation LLM model"},
        "base_url": {"hot_reload": True, "description": "Wiki compilation LLM base URL"},
    },
    # CORS は起動時ミドルウェア構築で焼き込まれる（restart 要）。
    # api_key 未設定時は read-only ガード（admin.py）。
    "cors": {
        "allowed_origins": {
            "hot_reload": False,
            "description": "Allowed CORS origins (comma-separated). Restart to apply.",
        },
        "allow_credentials": {
            "hot_reload": False,
            "description": "Allow credentials in CORS. Restart to apply.",
        },
        "allow_methods": {
            "hot_reload": False,
            "description": "Allowed HTTP methods (comma-separated). Restart to apply.",
        },
        "allow_headers": {
            "hot_reload": False,
            "description": "Allowed headers (comma-separated). Restart to apply.",
        },
    },
    "plugin": {
        "enabled": {"hot_reload": False, "description": "Enable plugin system. Restart to apply."},
        "api_key": {
            "hot_reload": False,
            "masked": True,
            "description": "Plugin API key (strong key required when enabled). Restart to apply.",
        },
    },
    # irodori TTS: ルートハンドラがリクエスト毎に IrodoriConfig を再構築する。
    # advanced は ChatConfig 側の同名設定と二重管理になるため出さない。
    "irodori": {
        "url": {"hot_reload": True, "description": "Irodori-TTS-Server base URL"},
        "voice": {"hot_reload": True, "description": "Default voice name"},
        "model": {"hot_reload": True, "description": "TTS model name"},
        "timeout_seconds": {"hot_reload": True, "description": "Speech generation timeout (seconds)"},
        "retry_count": {"hot_reload": True, "description": "Retries for failed speech generation"},
        "health_timeout_seconds": {
            "hot_reload": True,
            "description": "Health check (GET /v1/models) timeout in seconds",
        },
    },
    # 記憶ドメインのしきい値群。hooks 0.85 / write_service 0.75 を 0.85 に一本化。
    "memory": {
        "duplicate_threshold": {
            "hot_reload": True,
            "description": "Semantic threshold for write-duplicate detection (unified 0.85)",
        },
        "corroboration_min": {
            "hot_reload": True,
            "description": "Min similarity for corroboration (evolution service)",
        },
        "interference_min": {
            "hot_reload": True,
            "description": "Min similarity for interference (evolution service)",
        },
        "interference_max": {
            "hot_reload": True,
            "description": "Max similarity for interference (evolution service)",
        },
        "mot_confidence_threshold": {
            "hot_reload": True,
            "description": "Confidence threshold for mot (self-thought) creation",
        },
        "mot_top_k": {"hot_reload": True, "description": "Top-k memories for mot generation"},
        "mot_corrosion_per_hour": {
            "hot_reload": True,
            "description": "Hourly corrosion rate for mot confidence",
        },
        "mot_min_effective_confidence": {
            "hot_reload": True,
            "description": "Min effective confidence for mot to survive",
        },
        "mot_ttl_hours": {"hot_reload": True, "description": "TTL of mot entries (hours)"},
    },
    "mcp_client": {
        "request_timeout_seconds": {
            "hot_reload": True,
            "description": "MCP client request timeout (http / stdio)",
        },
    },
    # 常駐 Worker 周期。各 worker がループ内で動的読みする。
    "workers": {
        "proactive_interval_seconds": {
            "hot_reload": True,
            "description": "Proactive self-turn interval (seconds)",
        },
        "activity_interval_seconds": {
            "hot_reload": True,
            "description": "Persona life activity interval (seconds)",
        },
        "prospective_interval_seconds": {
            "hot_reload": True,
            "description": "Cue deadline monitoring interval (seconds)",
        },
        "prospective_min_wait_seconds": {
            "hot_reload": True,
            "description": "Min wait after cue deadline before firing (seconds)",
        },
    },
}


class ReloadStatus:
    """Track status of model/service reloads."""

    def __init__(self) -> None:
        self._statuses: dict[str, dict] = {}
        self._lock = threading.Lock()

    def set(self, key: str, status: str, progress: float | None = None, error: str | None = None) -> None:
        with self._lock:
            self._statuses[key] = {"status": status, "progress": progress, "error": error}

    def get(self, key: str) -> dict:
        with self._lock:
            return self._statuses.get(key, {"status": "ready", "progress": None, "error": None})

    def get_all(self) -> dict:
        with self._lock:
            return dict(self._statuses)


def _snapshot_contexts() -> list[tuple[str, Any]]:
    """Return a stable snapshot of live persona contexts.

    The registry dict can gain entries while a reload worker iterates
    (concurrent persona creation); iterating the live view raises
    ``RuntimeError: dictionary changed size during iteration``.
    """
    from nous.application.use_cases import AppContextRegistry

    return AppContextRegistry.snapshot()


class RuntimeConfigManager:
    """Singleton manager for runtime configuration with hot-reload."""

    _instance: RuntimeConfigManager | None = None
    _lock = threading.Lock()
    # クラス属性として宣言しないと mypy が __init__ 内の _initialized 参照の型を決定できない
    # （__new__ での生代入を mypy は辿れないため has-type エラーになる）
    _initialized: bool = False

    def __new__(cls) -> RuntimeConfigManager:
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        # __new__ と同じロックで二重初期化を防ぐ（provider_config/use_cases の
        # api_keys 解決が worker スレッドから RCM() を呼ぶため、create_app と
        # 交錯して部分初期化オブジェクトを返す競合があった）。
        # _initialized は完了後に立てる: 途中で例外が出ても次の呼び出しが
        # 初期化をやり直し、部分初期化を返し続けなくなる。
        with type(self)._lock:
            if self._initialized:
                return
            self._settings = get_settings()
            self._default_settings = Settings()
            self._overrides: dict[str, Any] = {}
            self._callbacks: dict[str, list[Callable]] = {}
            self._reload_status = ReloadStatus()
            self._overrides_path = Path(self._settings.config_dir) / "config_overrides.json"
            self._load_overrides()
            self._initialized = True

    def _load_overrides(self) -> None:
        """Load overrides from JSON file."""
        if self._overrides_path.exists():
            try:
                with open(self._overrides_path) as f:
                    self._overrides = json.load(f)
                logger.info("Loaded config overrides from %s", self._overrides_path)
            except Exception:
                logger.exception("Failed to load config overrides")
                self._overrides = {}
        self._drop_blank_api_key_override()

    def _drop_blank_api_key_override(self) -> None:
        """``general.api_key`` の空文字 override を落とす（kanban #214）。

        空鍵は dev pass-through（Bearer がペルソナ名として受理される）なので、
        override が env に勝って空に戻ると ``NOUS_API_KEY`` を必須にしても意味が無い。
        既存デプロイの ``{"general": {"api_key": ""}}`` を手作業なしで無効化するため、
        読み込みと保存の両方で落とす。api_key 以外は「意図的に空にする」用途が
        あるので触らない。
        """
        general = self._overrides.get("general")
        if isinstance(general, dict) and not str(general.get("api_key") or "").strip():
            general.pop("api_key", None)
            if not general:
                self._overrides.pop("general", None)

    def _save_overrides(self) -> None:
        """Persist overrides to JSON file (atomic tmp+replace)."""
        try:
            write_json_atomic(self._overrides_path, self._overrides, mkdir=True)
        except OSError:
            # 送出して呼び出し元 (_persist_override) にメモリ巻き戻しさせる。
            logger.exception("Failed to write config overrides to %s", self._overrides_path)
            raise
        logger.info("Saved config overrides to %s", self._overrides_path)

    def get_effective_value(self, category: str, key: str) -> tuple[Any, str]:
        """Get the effective value and its source for a setting.

        Returns: (value, source) where source is "override", "env", or "default"
        """
        # Check overrides first (WebUI takes priority over environment variables)
        override_val = self._overrides.get(category, {}).get(key)
        if override_val is not None:
            return (override_val, "override")

        # Check environment variable
        env_key = self._get_env_key(category, key)
        env_val = os.environ.get(env_key)
        if env_val is not None:
            return (env_val, "env")

        # Fall back to default from Settings
        return (self._get_settings_value(category, key), "default")

    def _get_env_key(self, category: str, key: str) -> str:
        """Construct environment variable name."""
        if category in ("general", "api_keys"):
            return f"NOUS_{key.upper()}"
        return f"NOUS_{category.upper()}__{key.upper()}"

    def _get_settings_value(self, category: str, key: str) -> Any:
        """Get value from current Settings instance."""
        if category == "general":
            return getattr(self._settings, key, None)
        sub = getattr(self._settings, category, None)
        if sub is not None:
            return getattr(sub, key, None)
        return None

    def _get_default_value(self, category: str, key: str) -> Any:
        """Get the default value for a setting from a clean Settings instance."""
        if category == "general":
            return getattr(self._default_settings, key, None)
        sub = getattr(self._default_settings, category, None)
        if sub is not None:
            return getattr(sub, key, None)
        return None

    def get_all(self) -> dict:
        """Get all settings with metadata for the dashboard."""
        result: dict[str, dict] = {}
        for category, keys in SETTINGS_META.items():
            result[category] = {}
            for key, meta in keys.items():
                value, source = self.get_effective_value(category, key)
                default_val = self._get_default_value(category, key)
                entry = {
                    "value": "***" if meta.get("masked") and value else value,
                    "default_value": default_val,
                    "source": source,
                    **meta,
                }
                result[category][key] = entry
        return {
            "settings": result,
            "reload_status": self._reload_status.get_all(),
        }

    def _persist_override(self, category: str, key: str, coerced: Any) -> dict | None:
        """override をメモリ+ディスクへ保存。失敗時はメモリを巻き戻し、エラー dict を返す。"""
        if category not in self._overrides:
            self._overrides[category] = {}
        previous = self._overrides[category].get(key)
        self._overrides[category][key] = coerced
        if category == "general" and key == "api_key":
            self._drop_blank_api_key_override()
        try:
            self._save_overrides()
        except OSError:
            # 永続化に失敗したらメモリも巻き戻す（メモリだけ更新されて
            # 再起動で設定が消える不一致を防ぐ）。
            if previous is None:
                self._overrides[category].pop(key, None)
            else:
                self._overrides[category][key] = previous
                # 巻き戻した値が空の api_key なら、それも落とす（#214）。
                self._drop_blank_api_key_override()
            return {"success": False, "error": f"Failed to save {category}.{key} to disk"}
        return None

    def update(self, category: str, key: str, value: Any) -> dict:
        """Update a setting. Returns status dict.

        UI は type=text 入力で全て文字列を送ってくるため、保存前に Settings 側の
        フィールド型へ coerce する（不正型は ValidationError → admin が 400 へ）。
        """
        # Validate category/key
        if category not in SETTINGS_META or key not in SETTINGS_META[category]:
            return {"success": False, "error": f"Unknown setting: {category}.{key}"}

        meta = SETTINGS_META[category][key]
        coerced = self._coerce_value(category, key, value)

        if not meta.get("hot_reload", False):
            # Save override to disk even if restart is needed
            error = self._persist_override(category, key, coerced)
            if error is not None:
                return error
            return {
                "success": True,
                "restart_required": True,
                "message": f"{category}.{key} saved. Server restart required to apply changes.",
            }

        # Save override
        error = self._persist_override(category, key, coerced)
        if error is not None:
            return error

        # Apply to in-memory settings
        self._apply_setting(category, key, coerced)

        # Fire callbacks
        self._fire_callbacks(category, key, coerced)

        logger.info("Updated setting %s.%s = %s", category, key, "***" if meta.get("masked") else coerced)
        return {"success": True, "category": category, "key": key, "value": coerced}

    def _coerce_value(self, category: str, key: str, value: Any) -> Any:
        """SETTINGS_META のキーを Settings 側フィールド型へ検証・変換する（oracle 審査 #2）。

        Settings 側に Field が無いキー（api_keys 仮想カテゴリ等）は既存の no-op
        挙動を維持し、値をそのまま返す。不正型は ValidationError を送出する。
        """
        if category == "general":
            fields = Settings.model_fields
        else:
            sub = getattr(self._settings, category, None)
            fields = type(sub).model_fields if sub is not None else {}
        field = fields.get(key)
        if field is None:
            return value
        annotation = field.annotation
        # UI（settings-form.js）は list[str] フィールドを「comma-separated」の
        # 単一テキストボックスで編集するため、文字列はカンマ分割して検証する。
        if typing.get_origin(annotation) is list and isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return TypeAdapter(annotation).validate_python(value)

    def _apply_setting(self, category: str, key: str, value: Any) -> None:
        """Apply setting change to the in-memory Settings object (value must be coerced)."""
        if category == "general":
            setattr(self._settings, key, value)
        else:
            sub = getattr(self._settings, category, None)
            if sub is not None:
                setattr(sub, key, value)

    def apply_overrides_to_settings(self) -> tuple[int, int]:
        """起動時に overrides ファイルの全値を Settings へ適用する（oracle 審査 #1/#2）。

        再起動後も非 hot キーの変更が Settings に反映される保証。型が合わない
        古い override は警告してスキップし、起動は落とさない。
        Returns: (applied, skipped)
        """
        applied = skipped = 0
        for category, keys in self._overrides.items():
            for key, value in keys.items():
                try:
                    coerced = self._coerce_value(category, key, value)
                    self._apply_setting(category, key, coerced)
                    applied += 1
                except ValidationError as exc:
                    skipped += 1
                    logger.warning("Skipped invalid config override %s.%s=%r: %s", category, key, value, exc)
        if applied or skipped:
            logger.info("Applied %d config override(s) to Settings (%d skipped)", applied, skipped)
        return applied, skipped

    def register_callback(self, category: str, callback: Callable[[str, Any], None]) -> None:
        """Register a callback for when a setting in the given category changes.

        Callback receives (key, new_value).
        """
        if category not in self._callbacks:
            self._callbacks[category] = []
        self._callbacks[category].append(callback)

    def _fire_callbacks(self, category: str, key: str, value: Any) -> None:
        """Fire registered callbacks for the category."""
        for cb in list(self._callbacks.get(category, [])):
            try:
                cb(key, value)
            except Exception:
                logger.exception("Callback failed for %s.%s", category, key)

    @property
    def reload_status(self) -> ReloadStatus:
        return self._reload_status

    @classmethod
    def reset(cls) -> None:
        """Reset singleton (for testing)."""
        global _model_reload_callbacks_registered
        with cls._lock:
            cls._instance = None
        _model_reload_callbacks_registered = False


_model_reload_callbacks_registered = False


def register_model_reload_callbacks(config_manager: RuntimeConfigManager) -> None:
    """embedding/reranker/qdrantのホットリロードコールバックを登録する。

    AppContextRegistryの全ペルソナのコンテキストに対してモデルリロードを実行する。
    RuntimeConfigManagerはシングルトンで_callbacksが永続するため、
    二重登録を冪等ガードで防止する。
    """
    global _model_reload_callbacks_registered

    if _model_reload_callbacks_registered:
        logger.debug("Model reload callbacks already registered; skipping")
        return
    _model_reload_callbacks_registered = True

    def on_embedding_change(key: str, new_value: Any) -> None:
        """Embeddingモデル設定変更時のコールバック。"""
        config_manager.reload_status.set("embedding", "loading")
        logger.info("Embedding config changed: %s = %s", key, new_value)

        def _reload_worker() -> None:
            results = []
            try:
                for persona, ctx in _snapshot_contexts():
                    if ctx._embedding is not None:
                        kwargs = {}
                        if key == "model":
                            kwargs["new_model_name"] = new_value
                        elif key == "device":
                            kwargs["new_device"] = new_value
                        result = ctx._embedding.reload_model(**kwargs)
                        results.append({"persona": persona, **result})
                        # search_engine をリセット（embedding変更で再構築が必要）
                        ctx._search_engine = None
            except Exception as exc:
                # 反復中の例外（例: 反復中のペルソナ生成 RuntimeError）でも
                # terminal status を必ず保証する
                logger.exception("Embedding reload worker failed")
                results.append({"persona": "?", "status": "error", "message": str(exc)})
            finally:
                status = "ready" if results and all(r.get("status") == "ready" for r in results) else "error"
                error_msg = "; ".join(r["message"] for r in results if r.get("status") == "error") or None
                config_manager.reload_status.set("embedding", status, error=error_msg)
                logger.info("Embedding reload complete: %s (%d contexts)", status, len(results))

        threading.Thread(target=_reload_worker, daemon=True).start()

    def on_reranker_change(key: str, new_value: Any) -> None:
        """Rerankerモデル設定変更時のコールバック。"""
        config_manager.reload_status.set("reranker", "loading")
        logger.info("Reranker config changed: %s = %s", key, new_value)

        def _reload_worker() -> None:
            results = []
            try:
                for persona, ctx in _snapshot_contexts():
                    if ctx._reranker is not None:
                        kwargs = {}
                        if key == "model":
                            kwargs["new_model_name"] = new_value
                        elif key == "enabled":
                            kwargs["new_enabled"] = new_value
                        result = ctx._reranker.reload_model(**kwargs)
                        results.append({"persona": persona, **result})
                        # search_engine をリセット（reranker変更で再構築が必要）
                        ctx._search_engine = None
            except Exception as exc:
                # 反復中の例外でも terminal status を必ず保証する
                logger.exception("Reranker reload worker failed")
                results.append({"persona": "?", "status": "error", "message": str(exc)})
            finally:
                status = (
                    "ready" if results and all(r.get("status") in ("ready", "disabled") for r in results) else "error"
                )
                error_msg = "; ".join(r["message"] for r in results if r.get("status") == "error") or None
                config_manager.reload_status.set("reranker", status, error=error_msg)
                logger.info("Reranker reload complete: %s (%d contexts)", status, len(results))

        threading.Thread(target=_reload_worker, daemon=True).start()

    def on_qdrant_change(key: str, new_value: Any) -> None:
        """Qdrant設定変更時のコールバック。

        呼び出し元がイベントループ内（async HTTP route）の場合があるため、
        専用スレッド + 独自イベントループで実行する（asyncio.run RuntimeError回避）。
        """

        def _worker() -> None:
            asyncio.run(_on_qdrant_change_async(key, new_value))

        threading.Thread(target=_worker, daemon=True, name="qdrant-reload").start()

    async def _on_qdrant_change_async(key: str, new_value: Any) -> None:
        """Async implementation of Qdrant change handler."""
        config_manager.reload_status.set("qdrant", "loading")
        logger.info("Qdrant config changed: %s = %s", key, new_value if key != "api_key" else "***")

        results = []
        try:
            for persona, ctx in _snapshot_contexts():
                if ctx._vector_store is not None:
                    kwargs = {}
                    if key == "url":
                        kwargs["new_url"] = new_value
                    elif key == "api_key":
                        kwargs["new_api_key"] = new_value
                    result = await ctx._vector_store.reconnect(**kwargs)
                    results.append({"persona": persona, **result})
                    # collection_prefix 変更時はvector_storeをリセット
                    if key == "collection_prefix":
                        ctx._vector_store.collection_prefix = new_value
                        await ctx._vector_store.ensure_collection(persona)
                    # search_engine をリセット
                    ctx._search_engine = None
        except Exception as exc:
            # 反復中の例外（例: 並行ペルソナ生成 RuntimeError）でも
            # terminal status を必ず保証する
            logger.exception("Qdrant reload worker failed")
            results.append({"persona": "?", "status": "error", "message": str(exc)})
        finally:
            status = "ready" if results and all(r.get("status") == "connected" for r in results) else "error"
            error_msg = "; ".join(r["message"] for r in results if r.get("status") == "error") or None
            config_manager.reload_status.set("qdrant", status, error=error_msg)
            logger.info("Qdrant reload complete: %s (%d contexts)", status, len(results))

    config_manager.register_callback("embedding", on_embedding_change)
    config_manager.register_callback("reranker", on_reranker_change)
    config_manager.register_callback("qdrant", on_qdrant_change)
    logger.info("Model reload callbacks registered")
