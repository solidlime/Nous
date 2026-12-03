from __future__ import annotations


class DomainError(Exception):
    """Base error for all domain errors."""


class MemoryNotFoundError(DomainError):
    """Memory entry not found."""


class MemoryValidationError(DomainError):
    """Memory validation failed."""


class PersonaNotFoundError(DomainError, ValueError):
    """Persona not found.

    Also a ``ValueError``: ``AppContextRegistry.get()`` raised a bare ValueError
    for this before the typed errors existed, and callers still catch that.
    """


class PersonaValidationError(DomainError, ValueError):
    """Persona validation failed (invalid name or structure). Also a ValueError, see above."""


class PersonaBusyError(DomainError):
    """同じ persona の作成/削除が別の要求で進行中（registry の区間）。"""


class ItemNotFoundError(DomainError):
    """Item not found."""


class ItemValidationError(DomainError):
    """Item validation failed."""


class SearchError(DomainError):
    """Search operation failed."""


class RepositoryError(DomainError):
    """Repository operation failed."""


class ConflictError(RepositoryError):
    """楽観ロックの衝突（``expected_revision`` が現在値と一致しなかった）。

    状態は単一値なのでマージのしようがない（fatigue が 0.3 と 0.5 で衝突したとき
    正しいのはどちらでもない）。**書き込みを捨てる方が安全**なので、呼び手は
    これを握り潰さずに「今回の更新を諦める」判断に使う。
    """

    def __init__(
        self,
        message: str,
        *,
        persona: str | None = None,
        key: str | None = None,
        expected: int | None = None,
        actual: int | None = None,
    ) -> None:
        self.persona = persona
        self.key = key
        self.expected = expected
        self.actual = actual
        super().__init__(message)


class MigrationError(DomainError):
    """Database migration failed."""


class ConfigError(DomainError):
    """Configuration error."""


class DuplicateMemoryError(DomainError):
    """Memory content duplicates an existing memory."""

    def __init__(
        self,
        message: str,
        duplicate_key: str | None = None,
        similar_to: list[dict] | None = None,
    ) -> None:
        self.duplicate_key = duplicate_key
        self.similar_to = similar_to
        super().__init__(message)


class VectorStoreError(DomainError):
    """Vector store operation failed."""
