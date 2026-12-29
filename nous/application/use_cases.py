from __future__ import annotations

import contextlib
import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from nous.application.context.event_handlers import EventHandlersMixin
from nous.application.context.lifecycle import LifecycleMixin
from nous.application.context.vector_stack import VectorStackMixin
from nous.domain.equipment.service import EquipmentService
from nous.domain.memory.service import MemoryService
from nous.domain.persona.service import PersonaService
from nous.domain.shared.errors import (
    PersonaBusyError,
    PersonaNotFoundError,
    PersonaValidationError,
    SearchError,
)
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.qdrant.adapter import QdrantVectorStore as QdrantVectorStore  # noqa: TC001

# 後方互換 re-export: vector_stack.py は実行時に use_cases 経由で解決する
# （既存テストが nous.application.use_cases 名前空間を patch して差し替える）。
from nous.infrastructure.qdrant.client import QdrantClientManager  # noqa: F401
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.entity_repo import SQLiteEntityRepository
from nous.infrastructure.sqlite.equipment_repo import SQLiteEquipmentRepository
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.sqlite.persona_repo import SQLitePersonaRepository

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from nous.config.settings import Settings
    from nous.domain.config.chat_config import ChatConfig
    from nous.domain.memory.entities import Memory


class SQLiteKeywordSearch:
    """Adapter: SQLiteMemoryRepository -> KeywordSearchStrategy Protocol."""

    def __init__(self, repo: SQLiteMemoryRepository) -> None:
        self.repo = repo

    def search(self, query: str, limit: int = 10, date_from=None, date_to=None, tags=None, extra_terms=None):
        extra = {"extra_terms": extra_terms} if extra_terms else {}
        result = self.repo.search_keyword(
            query, limit, date_from=date_from, date_to=date_to, tags=tags, **extra
        )
        if isinstance(result, Success):
            return Success(result.value)
        return Failure(SearchError(str(result.error)))


class QdrantSemanticSearch:
    """Adapter: QdrantVectorStore -> SemanticSearchStrategy Protocol."""

    def __init__(self, vector_store: QdrantVectorStore, memory_repo: SQLiteMemoryRepository) -> None:
        self.vector_store = vector_store
        self.memory_repo = memory_repo
        self.persona: str = ""

    async def search(self, query: str, limit: int = 10, date_from=None, date_to=None):
        # Fetch extra results to compensate for date post-filtering
        fetch_limit = limit * 3 if (date_from or date_to) else limit
        result = await self.vector_store.search(self.persona, query, fetch_limit)
        if isinstance(result, Failure):
            return Failure(SearchError(str(result.error)))

        search_results: list[tuple] = []
        vector_hits = [(key, score) for key, score in result.value]
        # 1 クエリでまとめて読む（以前は hit ごとに find_by_key で N+1 になっていた）。
        batch = getattr(self.memory_repo, "find_by_keys", None)
        memory_map: dict[str, Memory] = {}
        if batch is not None:
            fetched = batch([key for key, _ in vector_hits])
            if getattr(fetched, "is_ok", False) is True and isinstance(getattr(fetched, "value", None), dict):
                memory_map = fetched.value
        if not memory_map:  # 旧 fake repos（find_by_keys 未実装）への後方互換
            for key, _ in vector_hits:
                single = self.memory_repo.find_by_key(key)
                if isinstance(single, Success) and single.value:
                    memory_map[key] = single.value

        for key, score in vector_hits:
            memory = memory_map.get(key)
            if memory is not None:
                # Exclude tombstoned memories (vector points may linger)
                if getattr(memory, "lifecycle_status", "active") == "tombstoned":
                    continue
                # Post-filter by date range
                if date_from or date_to:
                    created = memory.created_at
                    # Strip timezone from filter bounds for naive comparison.
                    # date_from/date_to from parse_date_range are JST-aware,
                    # but memory.created_at from SQLite is timezone-naive.
                    if date_from and created < date_from.replace(tzinfo=None):
                        continue
                    if date_to and created > date_to.replace(tzinfo=None):
                        continue
                search_results.append((memory, score))
                if len(search_results) >= limit:
                    break
        return Success(search_results)

    async def search_blocks(self, query: str, limit: int = 32, date_from=None, date_to=None):
        """block-level ベクトル検索（#395）。親 memory_key に集約して返す。

        Qdrant 側の limit は BLOCK_EXAMINED_CAP 以下に有界。block クエリ失敗は
        Failure を返し、呼び出し側（engine）が advisory を付けて通常検索を続ける。
        """
        from nous.domain.search.block_split import BLOCK_EXAMINED_CAP, aggregate_block_hits

        bounded = max(1, min(int(limit or 8), BLOCK_EXAMINED_CAP))
        result = await self.vector_store.search_blocks(self.persona, query, bounded)
        if isinstance(result, Failure):
            return Failure(SearchError(str(result.error)))
        aggregated = aggregate_block_hits(result.value, examined_cap=bounded)
        if not aggregated:
            return Success([])
        keys = [key for key, _ in aggregated]
        memory_map: dict[str, Memory] = {}
        batch = getattr(self.memory_repo, "find_by_keys", None)
        if batch is not None:
            fetched = batch(keys)
            if getattr(fetched, "is_ok", False) is True and isinstance(getattr(fetched, "value", None), dict):
                memory_map = fetched.value
        if not memory_map:
            for key in keys:
                single = self.memory_repo.find_by_key(key)
                if isinstance(single, Success) and single.value:
                    memory_map[key] = single.value
        search_results: list[tuple] = []
        for key, score in aggregated:
            memory = memory_map.get(key)
            if memory is None:
                continue
            if getattr(memory, "lifecycle_status", "active") == "tombstoned":
                continue
            if date_from or date_to:
                created = memory.created_at
                if date_from and created < date_from.replace(tzinfo=None):
                    continue
                if date_to and created > date_to.replace(tzinfo=None):
                    continue
            search_results.append((memory, score))
        return Success(search_results)


class AppContext(VectorStackMixin, EventHandlersMixin, LifecycleMixin):
    """Dependency injection container for the application.

    Composition root の facade。責務の実装は nous/application/context/ に分割:
    - VectorStackMixin   : ベクトル検証スタック + ベクトル系イベント購読
    - EventHandlersMixin : tool.called 系ハンドラ + メモリ co-access 追跡
    - LifecycleMixin     : session_id / close 系
    公開属性・メソッド・プロパティ（config, session_id, vector_store,
    embedding_model, search_engine ほか）の名前と意味は不変（呼び出し側互換）。
    """

    def __init__(self, settings: Settings, persona: str, config: ChatConfig | None = None) -> None:
        self.settings = settings
        self.persona = persona
        self._config = config
        self._init_volatile_state()
        self._init_lifecycle_state()
        self._init_storage()
        self._init_brain_llm()
        self._init_services()
        self._init_vector()
        self._preload_background()

    # ------------------------------------------------------------------
    # config — AppContext 固有の状態（分割対象外）
    # ------------------------------------------------------------------

    @property
    def config(self) -> ChatConfig | None:
        """Per-request chat config (None if AppContext created without one)."""
        return self._config

    @config.setter
    def config(self, value: ChatConfig | None) -> None:
        self._config = value

    # ------------------------------------------------------------------
    # Private factory methods (called in order from __init__)
    # ------------------------------------------------------------------

    def _init_storage(self) -> None:
        """Initialize SQLite connection, repositories, and entity service.

        Must run first — downstream methods depend on connection and repos.
        """
        self.connection = SQLiteConnection(self.settings.persona_dir, self.persona)
        try:
            self.connection.initialize_schema()
        except Exception:
            logging.getLogger("nous").exception("Schema initialization failed for persona '%s'", self.persona)
            # Continue - migration will attempt repair, and if it also fails,
            # AppContext will still be created but functionality may be degraded

        # Repositories
        self.memory_repo = SQLiteMemoryRepository(self.connection)
        self.persona_repo = SQLitePersonaRepository(self.connection)
        self.equipment_repo = SQLiteEquipmentRepository(self.connection)
        self.entity_repo = SQLiteEntityRepository(self.connection)
        # 12.5.7: 相手ごとの関係。ペルソナ全体で1本の relationship_status とは別に持つ。
        from nous.infrastructure.sqlite.relationship_repo import RelationshipRepository

        self.relationship_repo = RelationshipRepository(self.connection)

        # Entity graph (optional — never blocks core memory operations)
        # Must be initialized before MemoryService so it can be injected
        from nous.domain.memory.graph import EntityService

        self.entity_service = EntityService(self.entity_repo)

    def _init_brain_llm(self) -> None:
        """Resolve the shared brain LLM → MemoryEnricher (矛盾判定).

        Resolution chain (single point for the brain-simulator LLM):
        - cfg is None (e.g. MCP-only startup): settings.memory_enrichment only
          (no chat config to reuse).
        - brain_llm_dedicated OFF: reuse the chat provider/model/base_url/api_key
          4-piece set verbatim (no mixed provider).
        - brain_llm_dedicated ON: brain_llm_* with the legacy fallback chain;
          the chat api_key is a final fallback ONLY when the brain provider
          matches the chat provider (no key mixing across providers).

        Depends on: _init_storage (self._config, self.settings).
        Best-effort; failure results in None (logged as debug).

        旧 _init_enricher。enrichment（importance/関係抽出）廃止 2026-11-08 後も
        矛盾判定用 enricher は同じ解決鎖を使う。内省エンジンは 2026-11-09
        (kanban #35) に削除済（パラメータ解決鎖だけ enricher と共有）。
        """
        enricher: MemoryEnricher | None = None
        cfg = self._config
        if self.settings.memory_enrichment.enabled:
            if cfg is None:
                provider = self.settings.memory_enrichment.provider
                model = self.settings.memory_enrichment.model
                base_url = self.settings.memory_enrichment.base_url
                api_key = self.settings.memory_enrichment.get_effective_api_key(self.settings)
            elif not cfg.brain_llm_dedicated:
                # OFF: chat 4-piece set.
                p = cfg.provider_config
                provider = p.provider
                model = p.get_effective_model()
                base_url = p.get_effective_base_url()
                api_key = p.get_effective_api_key()
            else:
                # ON: brain_llm_* + legacy fallback chain.
                me = self.settings.memory_enrichment
                provider = cfg.brain_llm_provider or me.provider
                model = cfg.brain_llm_model or me.model
                base_url = cfg.brain_llm_base_url or me.base_url
                api_key = cfg.brain_llm_api_key or self._provider_api_key(provider)
                if not api_key and provider == cfg.provider_config.provider:
                    api_key = cfg.provider_config.get_effective_api_key()
                if not api_key:
                    logger.debug("brain LLM: no api_key for provider '%s'; contradiction check disabled", provider)
            if api_key:
                from nous.application.chat.introspection import _resolve_brain_llm_params
                from nous.infrastructure.llm.memory_enricher import MemoryEnricher

                # params は脳側LLMパラメータ（max_tokens/temperature/reasoning_effort）の
                # 単一解決点（introspection._resolve_brain_llm_params）。None = 呼び出し先既定。
                params = _resolve_brain_llm_params(cfg)

                # OpenCode Go 用の脳側安定セッションID (persona ベース)。persona 未設定なら None
                # (provider 生成側のプロセス既定にフォールバック)。
                brain_session = f"nous-brain-{self.persona}" if getattr(self, "persona", "") else None

                # mypy は **spread の有無から型を窄められない（同一式内の2 spread でも最初の
                # int が無視される）。ponytail: 素直に kwargs 辞書を1つだけ作って渡す。
                brain_kwargs: dict[str, int | float] = {}
                if params.max_tokens is not None:
                    brain_kwargs["max_tokens"] = params.max_tokens
                if params.temperature is not None:
                    brain_kwargs["temperature"] = params.temperature
                enricher = MemoryEnricher(
                    provider=provider,
                    api_key=api_key,
                    model=model,
                    base_url=base_url,
                    reasoning_effort=params.reasoning_effort,
                    **brain_kwargs,  # type: ignore[arg-type]
                    session_id=brain_session,
                )
        else:
            logger.warning("memory_enrichment.enabled=false: 脳側 LLM を無効化（矛盾判定は動かない）")
        self._enricher = enricher

    def _provider_api_key(self, provider: str) -> str:
        """Legacy api_key chain for an arbitrary provider.

        settings.<provider>_api_key → RuntimeConfigManager → legacy env var.
        """
        settings_key = getattr(self.settings, f"{provider}_api_key", "")
        if settings_key:
            return str(settings_key)
        try:
            from nous.config.runtime_config import RuntimeConfigManager

            value, _ = RuntimeConfigManager().get_effective_value("api_keys", f"{provider}_api_key")
            if value:
                return str(value)
        except Exception:
            logger.debug("RuntimeConfigManager lookup failed for %s", provider, exc_info=True)
        legacy_env = {
            "anthropic": "ANTHROPIC_API_KEY",
            "openai": "OPENAI_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "google": "GEMINI_API_KEY",
            "opencode_go": "OPENCODE_GO_API_KEY",
        }.get(provider)
        if legacy_env:
            import os

            return os.environ.get(legacy_env, "")
        return ""

    def reload_brain_llm(self) -> None:
        """Re-resolve the brain LLM after a config save (chat settings route hook)."""
        self._init_brain_llm()

    def _init_services(self) -> None:
        """Create EventBus and all domain services.

        Depends on: _init_storage (repos, entity_service), _init_brain_llm (self._enricher).
        """
        # EventBus (must be created before services)
        from nous.application.event_bus import EventBus

        self.event_bus = EventBus()

        # Initialize SessionEventRepository before MemoryService so it can
        # be injected for Hebbian co-activation linking (D5/N6 fix).
        try:
            from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

            self._session_event_repo = SessionEventRepository(self.connection)
        except Exception as e:
            import logging as _logging

            _logging.getLogger("nous").warning("SessionEventRepository init failed: %s", e)
            self._session_event_repo = None

        # Services
        self.memory_service = MemoryService(
            self.memory_repo,
            entity_service=self.entity_service,
            enricher=self._enricher,
            link_repo=self.entity_repo,
            coaccess_tracker=self._coaccess_keys,
        )
        self.persona_service = PersonaService(
            self.persona_repo, event_bus=self.event_bus, memory_service=self.memory_service
        )
        self.equipment_service = EquipmentService(self.equipment_repo)

        # Vector store sync via event handlers (replaces direct calls from MCP tools)
        self.event_bus.subscribe("memory.created", self._on_memory_vector_upsert)
        self.event_bus.subscribe("memory.updated", self._on_memory_vector_upsert)
        self.event_bus.subscribe("memory.deleted", self._on_memory_vector_delete)

        # Invalidate the query cache on writes so new data is immediately searchable
        self.event_bus.subscribe("memory.created", self._on_memory_cache_invalidate)
        self.event_bus.subscribe("memory.updated", self._on_memory_cache_invalidate)
        self.event_bus.subscribe("memory.deleted", self._on_memory_cache_invalidate)

        # Initialize SessionEventRecorder (best-effort, don't fail startup)
        # Uses self._session_event_repo already created in _init_services above.
        try:
            from nous.application.session_event_recorder import SessionEventRecorder

            self._session_event_recorder = SessionEventRecorder(self.event_bus, self._session_event_repo)
            self._session_event_recorder.start()
        except Exception as e:
            import logging as _logging

            _logging.getLogger("nous").warning("SessionEventRecorder init failed: %s", e)
            self._session_event_repo = None
            self._session_event_recorder = None

        # tool.called を chat SSE hub へ転送（UI の live ツール表示用）
        try:
            self.event_bus.subscribe("tool.called", self._on_tool_called_to_hub)
        except Exception as e:
            import logging as _logging

            _logging.getLogger("nous").warning("tool.called→hub bridge init failed: %s", e)

        # config.updated / context.* も同名の SSE として hub へ流す。
        # フロント（core/sse.js）はハンドラを持っているのに、購読者が無くて捨てられていた（#81 W4）。
        for _event in ("config.updated", "context.updated", "context.emotion_changed", "context.body_state_changed"):
            try:
                self.event_bus.subscribe(_event, self._forward_to_hub)
            except Exception as e:
                import logging as _logging

                _logging.getLogger("nous").warning("%s→hub bridge init failed: %s", _event, e)

        # tool.called をユーザー由来の対話活動として last_conversation_time に記録
        try:
            self.event_bus.subscribe("tool.called", self._on_tool_called_record_conversation)
        except Exception as e:
            import logging as _logging

            _logging.getLogger("nous").warning("tool.called→conversation_time bridge init failed: %s", e)

    # ------------------------------------------------------------------
    # ベクトル検証スタック・ライフサイクル・イベント購読は
    # nous/application/context/ 配下の mixin（VectorStackMixin /
    # EventHandlersMixin / LifecycleMixin）が実装本体を担う。
    # AppContext は composition root として継承するのみ（委譲不要）。
    # ------------------------------------------------------------------


class AppContextRegistry:
    """Registry managing per-persona AppContext instances."""

    _contexts: dict[str, AppContext] = {}
    _settings: Settings | None = None
    # 削除中の persona。rmtree が終わるまで get() を拒む（削除中の再構築を防ぐ）。
    _deleting: set[str] = set()
    _creating: set[str] = set()
    # RLock: get() は AppContext 構築中もロックを保持するので、構築中に
    # 同スレッドから personas()/snapshot() を呼ばれても再入で死なないようにする。
    _lock = threading.RLock()

    @classmethod
    def configure(cls, settings: Settings) -> None:
        cls._settings = settings

    @classmethod
    def get(
        cls,
        persona: str,
        config: ChatConfig | None = None,
        *,
        for_creation: bool = False,
    ) -> AppContext:
        ctx = cls._contexts.get(persona)
        if ctx is not None:
            return ctx

        with cls._lock:
            # ディレクトリが残っているうちに get() が来ると AppContext を作り直し、
            # 直後の rmtree で生きた接続の下の DB が消える。削除/作成区間中は作らせない。
            if persona in cls._deleting or (persona in cls._creating and not for_creation):
                raise PersonaNotFoundError(f"Persona '{persona}' is not available")

            # 二重チェック: ロック待ち間に他スレッドが生成した場合の重複生成を防ぐ
            ctx = cls._contexts.get(persona)
            if ctx is not None:
                return ctx

            if cls._settings is None:
                from nous.config.settings import get_settings

                cls._settings = get_settings()

            # パス分離子・親参照を含む persona はディレクトリ存在確認をすり抜けるため拒否
            if not persona or "/" in persona or "\\" in persona or persona in (".", ".."):
                raise PersonaValidationError(f"Invalid persona name: '{persona}'")

            persona_root = Path(cls._settings.persona_dir) / persona
            if not persona_root.is_dir():
                raise PersonaNotFoundError(f"Persona '{persona}' not found")

            # config 無し (HTTP 共有依存等が chat より先に ctx を作るケース) →
            # persona の永続 config.json を best-effort で読む。ファイルが無い
            # 場合は None のまま（settings 鎖の契約を維持）。
            if config is None:
                try:
                    import os

                    from nous.domain.config.chat_config import ChatConfigFileRepository

                    data_root = str(cls._settings.data_root)
                    if os.path.exists(os.path.join(data_root, "persona", persona, "config.json")):
                        config = ChatConfigFileRepository(data_root).get(persona)
                except Exception:
                    logger.debug("persona config load failed for '%s'", persona, exc_info=True)

            ctx = AppContext(cls._settings, persona, config=config)
            cls._contexts[persona] = ctx

        return ctx

    @classmethod
    def personas(cls) -> list[str]:
        """既に AppContext が生成済みの persona（遅延生成なので未アクセスは含まない）。"""
        with cls._lock:
            return list(cls._contexts)

    @classmethod
    def all_personas(cls) -> list[str]:
        """ディスク上の persona ディレクトリと生成済みコンテキストの和集合。

        レジストリは遅延生成なので、再起動後まだ誰も触っていない persona は
        ``personas()`` に出てこない。ワーカーの巡回対象を ``personas()`` にすると
        「毎朝9時の予定」が永久に発火しない (kanban #85)。
        ディスク列挙は best-effort（失敗しても生成済み分は返す）。
        """
        with cls._lock:
            names = set(cls._contexts)
            deleting = set(cls._deleting)
        if cls._settings is not None:
            try:
                for entry in Path(cls._settings.persona_dir).iterdir():
                    if entry.is_dir() and not entry.name.startswith("."):
                        names.add(entry.name)
            except OSError:
                logger.debug("persona_dir listing failed", exc_info=True)
        return sorted(names - deleting)

    @classmethod
    def snapshot(cls) -> list[tuple[str, AppContext]]:
        """live context の安定したスナップショット。

        registry は reload worker の反復中にもエントリが増える（並行 persona 作成）。
        live view を直接反復すると ``RuntimeError: dictionary changed size during iteration``
        になるため、ロック下で list に写す。
        """
        with cls._lock:
            return list(cls._contexts.items())

    @classmethod
    @contextlib.contextmanager
    def creating(cls, persona: str) -> Iterator[None]:
        """作成区間。``mkdir`` から後始末まで ``with`` で囲むこと。

        ``deleting()`` と相互排他（同じロックで判定と登録を行う）なので、区間中に
        同名の作成/削除は入らず、後始末の ``rmtree`` が他人のディレクトリを消すことはない。
        区間中に ``get()`` を通すのは作成経路だけ（``get(..., for_creation=True)``）。
        """
        with cls._lock:
            if persona in cls._deleting or persona in cls._creating:
                raise PersonaBusyError(f"Persona '{persona}' operation already in progress")
            cls._creating.add(persona)
        try:
            yield
        finally:
            with cls._lock:
                cls._creating.discard(persona)

    @classmethod
    @contextlib.contextmanager
    def deleting(cls, persona: str) -> Iterator[None]:
        """削除区間。``rmtree`` まで含めて ``with`` で囲むこと。

        区間中は ``get()`` が拒否され、同じ persona の ``AppContext`` が作り直されない。
        区間は ``finally`` で必ず閉じるので、``get()`` が恒久拒否になることはない。
        削除中・作成区間中なら ``PersonaBusyError``（判定と登録を同じロックで行う）。
        """
        with cls._lock:
            if persona in cls._deleting or persona in cls._creating:
                raise PersonaBusyError(f"Persona '{persona}' operation already in progress")
            cls._deleting.add(persona)
            ctx = cls._contexts.pop(persona, None)
        try:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:  # close 失敗で rmtree を止めない（消せない方が困る）
                    logger.warning("AppContext.close failed during delete: %s", persona, exc_info=True)
            yield
        finally:
            with cls._lock:
                cls._deleting.discard(persona)

    @classmethod
    def is_deleting(cls, persona: str) -> bool:
        """削除区間（``deleting()``）の最中か。"""
        with cls._lock:
            return persona in cls._deleting

    @classmethod
    def close_all(cls) -> None:
        # snapshot と clear を同じロック内で行う。別々にすると snapshot 後に作られた ctx が
        # registry から消えるのに閉じられない（宙に浮いた接続）。
        with cls._lock:
            items = list(cls._contexts.values())
            cls._contexts.clear()
        for ctx in items:
            ctx.close()

    @classmethod
    async def close_all_async(cls) -> None:
        """Async close: release Qdrant connections and SQLite connections for all contexts."""
        with cls._lock:
            items = list(cls._contexts.values())
            cls._contexts.clear()
        for ctx in items:
            await ctx.close_async()
