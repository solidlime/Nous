from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from datetime import datetime

    from nous.domain.memory.entities import Memory
    from nous.domain.shared.errors import RepositoryError
    from nous.domain.shared.result import Result


@runtime_checkable
class MemoryRepository(Protocol):
    """Core repository interface for memory CRUD, keyword search, and consume."""

    def save(self, memory: Memory) -> Result[str, RepositoryError]: ...

    def find_by_key(self, key: str) -> Result[Memory | None, RepositoryError]: ...

    def find_by_content_exact(self, content: str) -> Result[Memory | None, RepositoryError]:
        """Find a memory by exact content match (case-insensitive, excludes tombstoned)."""
        ...

    def find_recent(self, limit: int = 10, offset: int = 0) -> Result[list[Memory], RepositoryError]: ...

    def update(self, key: str, **kwargs: Any) -> Result[Memory, RepositoryError]: ...

    def delete(self, key: str) -> Result[None, RepositoryError]: ...

    def count(self) -> Result[int, RepositoryError]: ...

    def find_all(self) -> Result[list[Memory], RepositoryError]: ...

    def search_keyword(
        self, query: str, limit: int = 10, date_from: datetime | None = None, date_to: datetime | None = None
    ) -> Result[list[tuple[Memory, float]], RepositoryError]: ...


class MemoryAuxiliaryRepository(Protocol):
    """Extended repository interface for versions, pagination, etc."""

    # Memory versions
    def save_version(
        self,
        memory_key: str,
        version: int,
        content: str,
        metadata: dict | None,
        changed_by: str,
        change_type: str,
    ) -> Result[None, RepositoryError]: ...

    def get_versions(self, memory_key: str) -> Result[list[dict], RepositoryError]: ...

    def get_version(self, memory_key: str, version: int) -> Result[dict | None, RepositoryError]: ...

    def get_latest_version_number(self, memory_key: str) -> Result[int, RepositoryError]: ...

    # Smart recent + Search log + Gap alert
    def find_smart_recent(self, limit: int = 8) -> Result[list[Memory], RepositoryError]: ...

    def log_search(self, query: str, mode: str, result_count: int) -> Result[None, RepositoryError]: ...

    def get_recent_searches(self, limit: int = 5) -> Result[list[dict], RepositoryError]: ...

    # Context Intelligence
    def get_memory_index(self) -> Result[dict, RepositoryError]: ...

    def find_relationship_highlights(self, limit: int = 5) -> Result[list, RepositoryError]: ...

    def find_top_by_importance(self, limit: int = 15) -> Result[list[Memory], RepositoryError]: ...

    # Temporal validity window
    def update_validity_window(
        self,
        memory_key: str,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
        superseded_by: str | None = None,
    ) -> Result[None, RepositoryError]: ...

    # Tag-based retrieval (agent:task reservations, reflection search)
    def get_by_tags(self, tags: list[str], include_consumed: bool = False) -> Result[list[Memory], RepositoryError]: ...

    def get_by_tag_groups(
        self, groups: list[list[str]], include_consumed: bool = False
    ) -> Result[dict[tuple[str, ...], list[Memory]], RepositoryError]: ...

    # Pagination + all tags
    def find_with_pagination(
        self,
        page: int = 1,
        per_page: int = 20,
        tag: str | None = None,
        query: str | None = None,
        sort_order: str = "desc",
        offset: int | None = None,
    ) -> Result[tuple[list[Memory], int], RepositoryError]: ...

    # Lifecycle (logical delete)
    def tombstone(self, key: str) -> Result[None, RepositoryError]: ...

    # FTS5 full-text search
    def search_fts(
        self,
        query: str,
        top_k: int = 10,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        valid_at: datetime | None = None,
        tags: list[str] | None = None,
        match_mode: str = "and",
    ) -> Result[list[tuple[Memory, float]], RepositoryError]: ...


class MemoryQueryRepository(MemoryRepository, MemoryAuxiliaryRepository, Protocol):
    """Combined read surface (core + auxiliary) — what MemoryQueryService actually receives."""
