"""型付き関係オントロジーのドメインモデル。"""

from __future__ import annotations

from nous.domain.ontology.models import (
    DEFAULT_QUERY_DEPTH,
    MAX_DERIVATION_WORK,
    MAX_ENTITY_LEN,
    MAX_QUERY_DEPTH,
    MAX_QUERY_ROWS,
    MAX_RELATION_FACTS,
    MAX_RELATION_TYPES,
    normalize_entity_id,
    normalize_predicate,
    normalize_timestamp,
)

__all__ = [
    "DEFAULT_QUERY_DEPTH",
    "MAX_DERIVATION_WORK",
    "MAX_ENTITY_LEN",
    "MAX_QUERY_DEPTH",
    "MAX_QUERY_ROWS",
    "MAX_RELATION_FACTS",
    "MAX_RELATION_TYPES",
    "normalize_entity_id",
    "normalize_predicate",
    "normalize_timestamp",
]
