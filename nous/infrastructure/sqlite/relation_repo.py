"""型付き関係オントロジーの SQLite リポジトリ（#402/#403）.

宣言された関係型と有効期間付き関係事実を保存し、読み取り時に Python で
逆関係・推移閉包を導出する。マテリアライズはしない。
"""

from __future__ import annotations

import json
from collections import deque
from typing import TYPE_CHECKING, Any

from nous.domain.ontology import models as _models
from nous.domain.ontology.models import (
    normalize_entity_id,
    normalize_evidence,
    normalize_predicate,
    normalize_timestamp,
)
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import format_iso, get_now
from nous.infrastructure.sqlite.base_repo import SQLiteRepository

if TYPE_CHECKING:
    import sqlite3

MAX_RELATION_TYPES = _models.MAX_RELATION_TYPES
MAX_RELATION_FACTS = _models.MAX_RELATION_FACTS
MAX_QUERY_ROWS = _models.MAX_QUERY_ROWS
MAX_QUERY_DEPTH = _models.MAX_QUERY_DEPTH
DEFAULT_QUERY_DEPTH = _models.DEFAULT_QUERY_DEPTH
MAX_DERIVATION_WORK = _models.MAX_DERIVATION_WORK
MAX_ENTITY_LEN = _models.MAX_ENTITY_LEN

_DEFAULT_LIMITS = {
    "MAX_RELATION_TYPES": MAX_RELATION_TYPES,
    "MAX_RELATION_FACTS": MAX_RELATION_FACTS,
    "MAX_QUERY_ROWS": MAX_QUERY_ROWS,
    "MAX_QUERY_DEPTH": MAX_QUERY_DEPTH,
    "MAX_DERIVATION_WORK": MAX_DERIVATION_WORK,
}


def _limit(name: str) -> int:
    """テストの monkeypatch が models / relation_repo のどちらに当たっても拾う。"""
    local = int(globals()[name])
    original = _DEFAULT_LIMITS[name]
    if local != original:
        return local
    model_value = int(getattr(_models, name))
    return model_value if model_value != original else local


def _parse_evidence(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    try:
        return normalize_evidence(data)
    except ValueError:
        return []


def _dump_evidence(values: list[str]) -> str:
    return json.dumps(values, ensure_ascii=False)


def _merge_ids(first: list[int], second: list[int]) -> list[int]:
    merged = list(first)
    for fact_id in second:
        if fact_id not in merged:
            merged.append(fact_id)
    return merged


def _consider(best: dict[tuple[str, str, str, str, str | None], dict[str, Any]], cand: dict[str, Any]) -> None:
    key = (cand["subject"], cand["predicate"], cand["object"], cand["valid_from"], cand["valid_to"])
    cur = best.get(key)
    if cur is None:
        best[key] = cand
        return
    if not cur["derived"]:
        return
    if not cand["derived"]:
        best[key] = cand
        return
    cur_rank = (len(cur["derived_from"]), tuple(cur["derived_from"]))
    new_rank = (len(cand["derived_from"]), tuple(cand["derived_from"]))
    if new_rank < cur_rank:
        best[key] = cand


class SQLiteRelationRepository(SQLiteRepository):
    """relation_types / relation_facts の読み書きと閉包クエリ。"""

    @staticmethod
    def _type_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "name": row["name"],
            "inverse_of": row["inverse_of"],
            "transitive": bool(row["transitive"]),
            "functional": bool(row["functional"]),
            "symmetric": bool(row["symmetric"]),
            "domain_type": row["domain_type"],
            "range_type": row["range_type"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _fact_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "subject": row["subject"],
            "predicate": row["predicate"],
            "object": row["object"],
            "valid_from": row["valid_from"],
            "valid_to": row["valid_to"],
            "recorded_at": row["recorded_at"],
            "evidence": _parse_evidence(row["evidence"]),
        }

    def declare_relation_type(
        self,
        name: str,
        *,
        inverse_of: str | None = None,
        transitive: bool = False,
        functional: bool = False,
        symmetric: bool = False,
        domain_type: str | None = None,
        range_type: str | None = None,
    ) -> Result[dict[str, Any], RepositoryError]:
        try:
            norm_name = normalize_predicate(name)
            norm_inv = None if inverse_of is None else normalize_predicate(inverse_of)
            norm_dom = None if domain_type is None else normalize_predicate(domain_type)
            norm_rng = None if range_type is None else normalize_predicate(range_type)
            trans_v = 1 if transitive else 0
            func_v = 1 if functional else 0
            sym_v = 1 if symmetric else 0

            existing = self._db.execute(
                "SELECT name, inverse_of, transitive, functional, symmetric, domain_type, range_type, created_at "
                "FROM relation_types WHERE name = ?",
                (norm_name,),
            ).fetchone()
            if existing is not None:
                same = (
                    existing["inverse_of"] == norm_inv
                    and bool(existing["transitive"]) == bool(transitive)
                    and bool(existing["functional"]) == bool(functional)
                    and bool(existing["symmetric"]) == bool(symmetric)
                    and existing["domain_type"] == norm_dom
                    and existing["range_type"] == norm_rng
                )
                if same:
                    return Success(self._type_dict(existing))
                return Failure(RepositoryError(f"relation type '{norm_name}' already declared with different fields"))

            count = self._db.execute("SELECT COUNT(*) FROM relation_types").fetchone()[0]
            if count >= _limit("MAX_RELATION_TYPES"):
                return Failure(RepositoryError(f"relation_types limit reached (max {_limit('MAX_RELATION_TYPES')})"))

            if symmetric and norm_inv not in (None, norm_name):
                return Failure(
                    RepositoryError(f"symmetric relation type '{norm_name}' cannot have inverse_of '{norm_inv}'")
                )
            if functional and (symmetric or transitive or norm_inv is not None):
                return Failure(
                    RepositoryError("functional relation type cannot be symmetric, transitive, or have inverse_of")
                )

            rows = self._db.execute("SELECT name, inverse_of, symmetric, functional FROM relation_types").fetchall()
            eff = {row["name"]: (row["name"] if row["symmetric"] else row["inverse_of"]) for row in rows}
            by_name = {row["name"]: row for row in rows}

            if functional:
                for row in rows:
                    if row["name"] != norm_name and eff[row["name"]] == norm_name:
                        return Failure(
                            RepositoryError(f"functional relation type conflicts with existing inverse '{row['name']}'")
                        )

            if norm_inv is not None and norm_inv != norm_name:
                if norm_inv not in eff:
                    return Failure(RepositoryError(f"inverse_of target not declared: '{norm_inv}'"))
                if by_name[norm_inv]["functional"]:
                    return Failure(
                        RepositoryError(f"inverse_of target '{norm_inv}' is functional and cannot have an inverse")
                    )
                if eff[norm_inv] not in (None, norm_name):
                    return Failure(
                        RepositoryError(f"inverse_of contradiction: '{norm_inv}' already inverse of '{eff[norm_inv]}'")
                    )
                for row in rows:
                    other = row["name"]
                    if other in (norm_name, norm_inv):
                        continue
                    if eff[other] == norm_name:
                        return Failure(
                            RepositoryError(f"inverse_of conflict: '{other}' already inverse of '{norm_name}'")
                        )
                    if eff[other] == norm_inv:
                        return Failure(
                            RepositoryError(f"inverse_of conflict: '{norm_inv}' already has inverse '{other}'")
                        )
            else:
                for row in rows:
                    other = row["name"]
                    if other != norm_name and eff[other] == norm_name:
                        return Failure(
                            RepositoryError(f"inverse_of conflict: '{other}' already inverse of '{norm_name}'")
                        )

            created_at = format_iso(get_now())
            self._db.execute(
                "INSERT INTO relation_types "
                "(name, inverse_of, transitive, functional, symmetric, domain_type, range_type, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (norm_name, norm_inv, trans_v, func_v, sym_v, norm_dom, norm_rng, created_at),
            )
            row = self._db.execute(
                "SELECT name, inverse_of, transitive, functional, symmetric, domain_type, range_type, created_at "
                "FROM relation_types WHERE name = ?",
                (norm_name,),
            ).fetchone()
            return Success(self._type_dict(row))
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def list_relation_types(self) -> Result[list[dict[str, Any]], RepositoryError]:
        try:
            rows = self._db.execute(
                "SELECT name, inverse_of, transitive, functional, symmetric, domain_type, range_type, created_at "
                "FROM relation_types ORDER BY name"
            ).fetchall()
            return Success([self._type_dict(row) for row in rows])
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def declare_relation(
        self,
        subject: str,
        predicate: str,
        object: str,  # noqa: A002
        valid_from: str | None = None,
        valid_to: str | None = None,
        evidence: list[str] | None = None,
        merge_active: bool = False,
    ) -> Result[dict[str, Any], RepositoryError]:
        try:
            subj = normalize_entity_id(subject)
            obj = normalize_entity_id(object)
            pred = normalize_predicate(predicate)
            vf = format_iso(get_now()) if valid_from is None else normalize_timestamp(valid_from)
            vt = None if valid_to is None else normalize_timestamp(valid_to)
            ev = normalize_evidence(evidence)
            if vt is not None and vt <= vf:
                return Failure(RepositoryError("valid_to must be after valid_from"))

            rtype = self._db.execute("SELECT * FROM relation_types WHERE name = ?", (pred,)).fetchone()
            if rtype is None:
                return Failure(RepositoryError(f"relation type not declared: '{pred}'"))

            warnings: list[str] = []
            domain_type = rtype["domain_type"]
            if domain_type:
                ent = self._db.execute("SELECT entity_type FROM entities WHERE id = ?", (subj,)).fetchone()
                if ent is None:
                    warnings.append("subject entity unknown: domain_type check skipped")
                elif not (ent["entity_type"] or "").strip():
                    warnings.append("subject entity has no type: domain_type check skipped")
                elif ent["entity_type"] != domain_type:
                    return Failure(
                        RepositoryError(
                            f"subject entity type '{ent['entity_type']}' does not match domain_type '{domain_type}'"
                        )
                    )
            range_type = rtype["range_type"]
            if range_type:
                ent = self._db.execute("SELECT entity_type FROM entities WHERE id = ?", (obj,)).fetchone()
                if ent is None:
                    warnings.append("object entity unknown: range_type check skipped")
                elif not (ent["entity_type"] or "").strip():
                    warnings.append("object entity has no type: range_type check skipped")
                elif ent["entity_type"] != range_type:
                    return Failure(
                        RepositoryError(
                            f"object entity type '{ent['entity_type']}' does not match range_type '{range_type}'"
                        )
                    )

            if merge_active and vt is None:
                active = self._db.execute(
                    "SELECT * FROM relation_facts "
                    "WHERE subject = ? AND predicate = ? AND object = ? AND valid_to IS NULL",
                    (subj, pred, obj),
                ).fetchone()
                if active is not None:
                    active_ev = _parse_evidence(active["evidence"])
                    merged_ev = normalize_evidence([*active_ev, *ev])
                    row = active
                    if merged_ev != active_ev:
                        self._db.execute(
                            "UPDATE relation_facts SET evidence = ? WHERE id = ?",
                            (_dump_evidence(merged_ev), active["id"]),
                        )
                        row = self._db.execute(
                            "SELECT * FROM relation_facts WHERE id = ?", (active["id"],)
                        ).fetchone()
                    data = self._fact_dict(row)
                    data["warnings"] = warnings
                    return Success(data)

            existing = self._db.execute(
                "SELECT * FROM relation_facts WHERE subject = ? AND predicate = ? AND object = ? AND valid_from = ?",
                (subj, pred, obj, vf),
            ).fetchone()
            if existing is not None:
                if existing["valid_to"] == vt:
                    existing_ev = _parse_evidence(existing["evidence"])
                    merged_ev = normalize_evidence([*existing_ev, *ev])
                    row = existing
                    if merged_ev != existing_ev:
                        self._db.execute(
                            "UPDATE relation_facts SET evidence = ? WHERE id = ?",
                            (_dump_evidence(merged_ev), existing["id"]),
                        )
                        row = self._db.execute(
                            "SELECT * FROM relation_facts WHERE id = ?", (existing["id"],)
                        ).fetchone()
                    data = self._fact_dict(row)
                    data["warnings"] = warnings
                    return Success(data)
                return Failure(RepositoryError("relation fact already exists with different valid_to"))

            count = self._db.execute("SELECT COUNT(*) FROM relation_facts").fetchone()[0]
            if count >= _limit("MAX_RELATION_FACTS"):
                return Failure(RepositoryError(f"relation_facts limit reached (max {_limit('MAX_RELATION_FACTS')})"))

            if rtype["functional"]:
                others = self._db.execute(
                    "SELECT valid_from, valid_to FROM relation_facts WHERE subject = ? AND predicate = ?",
                    (subj, pred),
                ).fetchall()
                for row in others:
                    evf = row["valid_from"]
                    evt = row["valid_to"]
                    if (vt is None or evf < vt) and (evt is None or vf < evt):
                        return Failure(RepositoryError("functional relation conflict: interval overlaps existing fact"))

            recorded_at = format_iso(get_now())
            cursor = self._db.execute(
                "INSERT INTO relation_facts "
                "(subject, predicate, object, valid_from, valid_to, recorded_at, evidence) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (subj, pred, obj, vf, vt, recorded_at, _dump_evidence(ev)),
            )
            row = self._db.execute("SELECT * FROM relation_facts WHERE id = ?", (cursor.lastrowid,)).fetchone()
            data = self._fact_dict(row)
            data["warnings"] = warnings
            return Success(data)
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def query_relations(
        self,
        entity: str | None = None,
        predicate: str | None = None,
        as_of: str | None = None,
        depth: int = DEFAULT_QUERY_DEPTH,
        recorded_as_of: str | None = None,
    ) -> Result[dict[str, Any], RepositoryError]:
        try:
            if isinstance(depth, bool) or not isinstance(depth, int):
                return Failure(RepositoryError("depth must be an integer"))
            if depth < 1 or depth > _limit("MAX_QUERY_DEPTH"):
                return Failure(RepositoryError(f"depth must be between 1 and {_limit('MAX_QUERY_DEPTH')}"))
            norm_entity = None if entity is None else normalize_entity_id(entity)
            norm_pred = None if predicate is None else normalize_predicate(predicate)
            t = format_iso(get_now()) if as_of is None else normalize_timestamp(as_of)
            recorded_cutoff = None if recorded_as_of is None else normalize_timestamp(recorded_as_of)

            type_rows = self._db.execute(
                "SELECT name, inverse_of, transitive, symmetric FROM relation_types ORDER BY name"
            ).fetchall()
            inverse_map: dict[str, str] = {}
            for row in type_rows:
                name = row["name"]
                if row["symmetric"]:
                    inverse_map[name] = name
                elif row["inverse_of"] is not None:
                    inverse_map[name] = row["inverse_of"]
                    inverse_map.setdefault(row["inverse_of"], name)
            trans_names: set[str] = set()
            for row in type_rows:
                if row["transitive"]:
                    name = row["name"]
                    trans_names.add(name)
                    inv = inverse_map.get(name)
                    if inv is not None:
                        trans_names.add(inv)

            sql = (
                "SELECT id, subject, predicate, object, valid_from, valid_to, recorded_at, evidence "
                "FROM relation_facts WHERE valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)"
            )
            params: list[str] = [t, t]
            if recorded_cutoff is not None:
                sql += " AND recorded_at <= ?"
                params.append(recorded_cutoff)
            sql += " ORDER BY id"
            # pi-lens-ignore: python-sql-injection
            active_rows = self._db.execute(sql, params).fetchall()

            best: dict[tuple[str, str, str, str, str | None], dict[str, Any]] = {}
            direct_edges: list[dict[str, Any]] = []
            for row in active_rows:
                fact = {
                    "id": row["id"],
                    "subject": row["subject"],
                    "predicate": row["predicate"],
                    "object": row["object"],
                    "valid_from": row["valid_from"],
                    "valid_to": row["valid_to"],
                    "recorded_at": row["recorded_at"],
                    "evidence": _parse_evidence(row["evidence"]),
                    "derived": False,
                    "derived_from": [],
                }
                best[(fact["subject"], fact["predicate"], fact["object"], fact["valid_from"], fact["valid_to"])] = fact
                direct_edges.append(fact)

            budget = _limit("MAX_DERIVATION_WORK")
            work = 0
            budget_exceeded = False

            def spend() -> bool:
                nonlocal work, budget_exceeded
                if work >= budget:
                    budget_exceeded = True
                    return False
                work += 1
                return True

            edges: list[dict[str, Any]] = list(direct_edges)
            for edge in direct_edges:
                inv = inverse_map.get(edge["predicate"])
                if inv is None:
                    continue
                if not spend():
                    break
                cand = {
                    "id": None,
                    "subject": edge["object"],
                    "predicate": inv,
                    "object": edge["subject"],
                    "valid_from": edge["valid_from"],
                    "valid_to": edge["valid_to"],
                    "recorded_at": edge["recorded_at"],
                    "evidence": list(edge["evidence"]),
                    "derived": True,
                    "derived_from": list(edge["derived_from"]) if edge["derived"] else [edge["id"]],
                }
                _consider(best, cand)
                edges.append(cand)

            if not budget_exceeded and trans_names:
                adjacency: dict[tuple[str, str], list[dict[str, Any]]] = {}
                for edge in edges:
                    if edge["predicate"] in trans_names:
                        adjacency.setdefault((edge["predicate"], edge["subject"]), []).append(edge)

                queue: deque[tuple[str, str, str, str, str | None, list[int], str, frozenset[str], int, list[str]]] = (
                    deque()
                )
                for edge in edges:
                    if edge["predicate"] in trans_names:
                        queue.append(
                            (
                                edge["subject"],
                                edge["predicate"],
                                edge["object"],
                                edge["valid_from"],
                                edge["valid_to"],
                                list(edge["derived_from"]) if edge["derived"] else [edge["id"]],
                                edge["recorded_at"],
                                frozenset((edge["subject"], edge["object"])),
                                0,
                                list(edge["evidence"]),
                            )
                        )
                while queue and not budget_exceeded:
                    subj, pred, node, vf, vt, ids, rec, visited, hops, ev = queue.popleft()
                    if hops >= depth:
                        continue
                    for nxt in adjacency.get((pred, node), []):
                        if nxt["object"] in visited:
                            continue
                        if not spend():
                            break
                        nvf = vf if vf >= nxt["valid_from"] else nxt["valid_from"]
                        ends = [x for x in (vt, nxt["valid_to"]) if x is not None]
                        nvt = min(ends) if ends else None
                        if nvt is not None and nvf >= nvt:
                            continue
                        nxt_ids = list(nxt["derived_from"]) if nxt["derived"] else [nxt["id"]]
                        new_ids = _merge_ids(ids, nxt_ids)
                        new_ev = normalize_evidence([*ev, *nxt["evidence"]])
                        new_rec = rec if rec >= nxt["recorded_at"] else nxt["recorded_at"]
                        cand = {
                            "id": None,
                            "subject": subj,
                            "predicate": pred,
                            "object": nxt["object"],
                            "valid_from": nvf,
                            "valid_to": nvt,
                            "recorded_at": new_rec,
                            "evidence": new_ev,
                            "derived": True,
                            "derived_from": new_ids,
                        }
                        _consider(best, cand)
                        if hops + 1 < depth:
                            queue.append(
                                (
                                    subj,
                                    pred,
                                    nxt["object"],
                                    nvf,
                                    nvt,
                                    new_ids,
                                    new_rec,
                                    visited | {nxt["object"]},
                                    hops + 1,
                                    new_ev,
                                )
                            )

            facts = [
                fact
                for fact in best.values()
                if (norm_entity is None or fact["subject"] == norm_entity or fact["object"] == norm_entity)
                and (norm_pred is None or fact["predicate"] == norm_pred)
            ]
            facts.sort(
                key=lambda f: (
                    f["predicate"],
                    f["subject"],
                    f["object"],
                    f["valid_from"],
                    f["valid_to"] is not None,
                    f["valid_to"] or "",
                )
            )
            max_rows = _limit("MAX_QUERY_ROWS")
            truncated = budget_exceeded or len(facts) > max_rows
            if len(facts) > max_rows:
                facts = facts[:max_rows]
            return Success(
                {
                    "facts": facts,
                    "truncated": truncated,
                    "as_of": t,
                    "depth": depth,
                }
            )
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def get_extraction_hashes(self) -> Result[dict[str, str], RepositoryError]:
        """source -> content_hash の抽出済みハッシュ一覧を返す。"""
        try:
            rows = self._db.execute(
                "SELECT source, content_hash FROM relation_extraction_state ORDER BY source"
            ).fetchall()
            return Success({row["source"]: row["content_hash"] for row in rows})
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def mark_extraction(
        self,
        source: str,
        content_hash: str,
        facts_added: int = 0,
    ) -> Result[None, RepositoryError]:
        """抽出済み source の content_hash を UPSERT する。"""
        try:
            if not isinstance(source, str) or not source.strip():
                return Failure(RepositoryError("source must be a non-empty string"))
            if not isinstance(content_hash, str) or not content_hash:
                return Failure(RepositoryError("content_hash must be a non-empty string"))
            self._db.execute(
                "INSERT INTO relation_extraction_state (source, content_hash, extracted_at, facts_added) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(source) DO UPDATE SET content_hash = excluded.content_hash, "
                "extracted_at = excluded.extracted_at, facts_added = excluded.facts_added",
                (source, content_hash, format_iso(get_now()), int(facts_added)),
            )
            return Success(None)
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))
