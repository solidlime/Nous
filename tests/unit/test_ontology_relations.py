"""#402/#403: 型付き関係オントロジー・閉包・有効期間の単体テスト。"""

from __future__ import annotations

import pytest

from nous.domain.ontology import models
from nous.domain.ontology.models import (
    MAX_ENTITY_LEN,
    MAX_EVIDENCE_ITEMS,
    MAX_EVIDENCE_LEN,
    normalize_entity_id,
    normalize_evidence,
    normalize_predicate,
    normalize_timestamp,
)
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.sqlite import relation_repo as relation_repo_module
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.migrations import (
    MIGRATIONS,
    _migrate_add_relation_evidence_v20,
    run_migrations,
)
from nous.infrastructure.sqlite.relation_repo import SQLiteRelationRepository


def _repo(sqlite_conn: SQLiteConnection) -> SQLiteRelationRepository:
    return SQLiteRelationRepository(sqlite_conn)


def _declare_type(repo: SQLiteRelationRepository, name: str, **kwargs):
    res = repo.declare_relation_type(name, **kwargs)
    assert isinstance(res, Success), res
    return res.value


def _declare(repo: SQLiteRelationRepository, s: str, p: str, o: str, **kwargs):
    return repo.declare_relation(s, p, o, **kwargs)


def _facts(repo: SQLiteRelationRepository, **kwargs) -> list[dict]:
    res = repo.query_relations(**kwargs)
    assert isinstance(res, Success), res
    return res.value["facts"]


# ---------------------------------------------------------------------------
# 正規化
# ---------------------------------------------------------------------------


def test_normalize_predicate_and_entity_id():
    assert normalize_predicate("  Created_By  ") == "created_by"
    assert normalize_predicate("a") == "a"
    assert normalize_predicate("a" + "1" * 63) == "a" + "1" * 63
    for bad in ["", "1abc", "has space", "has-dash", "A" * 65, "日本語"]:
        with pytest.raises(ValueError):
            normalize_predicate(bad)
    assert normalize_entity_id("  Alice  ") == "alice"
    assert normalize_entity_id("x" * MAX_ENTITY_LEN) == "x" * MAX_ENTITY_LEN
    with pytest.raises(ValueError):
        normalize_entity_id("   ")
    with pytest.raises(ValueError):
        normalize_entity_id("x" * (MAX_ENTITY_LEN + 1))


def test_normalize_timestamp_jst_rules():
    assert normalize_timestamp("2025-01-01T00:00:00Z") == "2025-01-01T09:00:00+09:00"
    assert normalize_timestamp("2025-01-01T00:00:00+00:00") == "2025-01-01T09:00:00+09:00"
    assert normalize_timestamp("2025-01-01T09:00:00") == "2025-01-01T09:00:00+09:00"
    assert normalize_timestamp("2025-01-01") == "2025-01-01T00:00:00+09:00"
    with pytest.raises(ValueError):
        normalize_timestamp("not-a-date")
    with pytest.raises(ValueError):
        normalize_timestamp("")


# ---------------------------------------------------------------------------
# 型宣言
# ---------------------------------------------------------------------------


def test_declare_relation_type_normal_and_idempotent(sqlite_conn):
    repo = _repo(sqlite_conn)
    first = repo.declare_relation_type("Created_By", transitive=False, domain_type="person", range_type="doc")
    assert isinstance(first, Success)
    assert first.value["name"] == "created_by"
    assert first.value["domain_type"] == "person"
    assert first.value["range_type"] == "doc"
    assert first.value["symmetric"] is False
    assert first.value["created_at"]
    again = repo.declare_relation_type("created_by", transitive=False, domain_type="person", range_type="doc")
    assert isinstance(again, Success)
    assert again.value == first.value
    listed = repo.list_relation_types()
    assert isinstance(listed, Success)
    assert [t["name"] for t in listed.value] == ["created_by"]


def test_declare_relation_type_conflict_and_inverse_rules(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "parent")
    diff = repo.declare_relation_type("parent", transitive=True)
    assert isinstance(diff, Failure)

    missing = repo.declare_relation_type("child", inverse_of="nope")
    assert isinstance(missing, Failure)

    ok = repo.declare_relation_type("child", inverse_of="parent")
    assert isinstance(ok, Success)
    assert ok.value["inverse_of"] == "parent"

    # parent already points to child -> child's inverse=parent is consistent.
    # Another type pointing at child is contradictory because child says parent.
    contradiction = repo.declare_relation_type("grandchild", inverse_of="child")
    assert isinstance(contradiction, Failure)


def test_declare_relation_type_limit(sqlite_conn, monkeypatch):
    repo = _repo(sqlite_conn)
    monkeypatch.setattr(relation_repo_module, "MAX_RELATION_TYPES", 1)
    _declare_type(repo, "first")
    over = repo.declare_relation_type("second")
    assert isinstance(over, Failure)


def test_declare_relation_type_inverse_missing_and_self_symmetric(sqlite_conn):
    repo = _repo(sqlite_conn)
    missing = repo.declare_relation_type("enemy", inverse_of="friend")
    assert isinstance(missing, Failure)
    sym = _declare_type(repo, "friend", inverse_of="friend")
    assert sym["inverse_of"] == "friend"


def test_declare_relation_rejects_undeclared_predicate(sqlite_conn):
    repo = _repo(sqlite_conn)
    res = _declare(repo, "alice", "unknown_rel", "bob")
    assert isinstance(res, Failure)


# ---------------------------------------------------------------------------
# 閉包
# ---------------------------------------------------------------------------


def test_inverse_relation_is_derived(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "created")
    _declare_type(repo, "created_by", inverse_of="created")
    assert isinstance(_declare(repo, "doc1", "created_by", "alice", valid_from="2025-01-01"), Success)
    facts = _facts(repo, predicate="created", as_of="2025-06-01")
    assert [(f["subject"], f["predicate"], f["object"], f["derived"]) for f in facts] == [
        ("alice", "created", "doc1", True)
    ]
    assert facts[0]["id"] is None
    base = _facts(repo, predicate="created_by", as_of="2025-06-01")
    assert facts[0]["derived_from"] == [base[0]["id"]]
    assert base[0]["derived_from"] == []
    assert isinstance(base[0]["id"], int)
    assert [(f["subject"], f["predicate"], f["object"], f["derived"]) for f in base] == [
        ("doc1", "created_by", "alice", False)
    ]


def test_symmetric_relation_and_base_preference(sqlite_conn):
    repo = _repo(sqlite_conn)
    declared = _declare_type(repo, "friend", symmetric=True)
    assert declared["symmetric"] is True
    assert declared["inverse_of"] is None
    created = _declare(repo, "alice", "friend", "bob", valid_from="2025-01-01")
    assert isinstance(created, Success)
    facts = _facts(repo, predicate="friend", as_of="2025-06-01")
    pairs = {(f["subject"], f["object"], f["derived"]) for f in facts}
    assert ("alice", "bob", False) in pairs
    assert ("bob", "alice", True) in pairs
    derived = next(f for f in facts if f["derived"])
    assert derived["id"] is None
    assert derived["derived_from"] == [created.value["id"]]
    # Add the reverse explicitly; direct must win for that triple.
    assert isinstance(_declare(repo, "bob", "friend", "alice", valid_from="2025-01-01"), Success)
    facts2 = _facts(repo, predicate="friend", as_of="2025-06-01")
    flags = {(f["subject"], f["object"]): f["derived"] for f in facts2}
    assert flags[("bob", "alice")] is False
    assert flags[("alice", "bob")] is False


def test_symmetric_validation_and_inverse_conflicts(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "partner")
    bad = repo.declare_relation_type("friend", symmetric=True, inverse_of="partner")
    assert isinstance(bad, Failure)
    ok = _declare_type(repo, "friend", symmetric=True, inverse_of="friend")
    assert ok["symmetric"] is True

    _declare_type(repo, "parent")
    _declare_type(repo, "child", inverse_of="parent")
    assert isinstance(repo.declare_relation_type("grandchild", inverse_of="parent"), Failure)
    assert isinstance(repo.declare_relation_type("mentee", inverse_of="friend"), Failure)


def test_transitive_derived_from_chain(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "ancestor", transitive=True)
    ids = []
    for s, o in [("a", "b"), ("b", "c"), ("c", "d")]:
        res = _declare(repo, s, "ancestor", o, valid_from="2025-01-01")
        assert isinstance(res, Success)
        ids.append(res.value["id"])
    facts = _facts(repo, entity="a", depth=2, as_of="2025-06-01")
    by_object = {(f["subject"], f["object"]): f for f in facts}
    assert by_object[("a", "b")]["derived_from"] == []
    assert by_object[("a", "b")]["id"] == ids[0]
    assert by_object[("a", "c")]["derived"] is True
    assert by_object[("a", "c")]["id"] is None
    assert by_object[("a", "c")]["derived_from"] == [ids[0], ids[1]]
    assert by_object[("a", "d")]["derived_from"] == [ids[0], ids[1], ids[2]]


def test_transitive_closure_depth_and_multi_hop(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "ancestor", transitive=True)
    for s, o in [("a", "b"), ("b", "c"), ("c", "d")]:
        assert isinstance(_declare(repo, s, "ancestor", o, valid_from="2025-01-01"), Success)

    d1 = _facts(repo, entity="a", depth=1, as_of="2025-06-01")
    pairs1 = {(f["subject"], f["object"]) for f in d1}
    assert ("a", "b") in pairs1
    assert ("a", "c") in pairs1
    assert ("a", "d") not in pairs1
    derived_ac = next(f for f in d1 if f["subject"] == "a" and f["object"] == "c")
    assert derived_ac["derived"] is True

    d2 = _facts(repo, entity="a", depth=2, as_of="2025-06-01")
    pairs2 = {(f["subject"], f["object"]) for f in d2}
    assert ("a", "d") in pairs2


def test_transitive_interval_intersection(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "ancestor", transitive=True)
    assert isinstance(_declare(repo, "a", "ancestor", "b", valid_from="2025-01-01", valid_to="2025-04-01"), Success)
    assert isinstance(_declare(repo, "b", "ancestor", "c", valid_from="2025-02-01", valid_to="2025-05-01"), Success)
    facts = _facts(repo, entity="a", depth=1, as_of="2025-03-01")
    ac = [f for f in facts if f["subject"] == "a" and f["object"] == "c"]
    assert len(ac) == 1
    assert ac[0]["valid_from"] == "2025-02-01T00:00:00+09:00"
    assert ac[0]["valid_to"] == "2025-04-01T00:00:00+09:00"
    assert ac[0]["derived"] is True


def test_inverse_inherits_transitivity(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "ancestor", transitive=True)
    _declare_type(repo, "descendant", inverse_of="ancestor", transitive=False)
    assert isinstance(_declare(repo, "a", "ancestor", "b", valid_from="2025-01-01"), Success)
    assert isinstance(_declare(repo, "b", "ancestor", "c", valid_from="2025-01-01"), Success)
    facts = _facts(repo, entity="c", predicate="descendant", depth=1, as_of="2025-06-01")
    pairs = {(f["subject"], f["object"]) for f in facts}
    assert ("c", "b") in pairs
    assert ("c", "a") in pairs


def test_cycle_terminates_without_duplicates(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "linked", transitive=True)
    assert isinstance(_declare(repo, "a", "linked", "b", valid_from="2025-01-01"), Success)
    assert isinstance(_declare(repo, "b", "linked", "a", valid_from="2025-01-01"), Success)
    res = repo.query_relations(as_of="2025-06-01", depth=5)
    assert isinstance(res, Success)
    facts = res.value["facts"]
    keys = [(f["subject"], f["predicate"], f["object"], f["valid_from"], f["valid_to"]) for f in facts]
    assert len(keys) == len(set(keys))
    assert len(facts) < 20


def test_depth_out_of_range(sqlite_conn):
    # depth bounds are validated in query_relations
    repo = _repo(sqlite_conn)
    _declare_type(repo, "rel")
    for bad in [0, models.MAX_QUERY_DEPTH + 1]:
        res = repo.query_relations(depth=bad)
        assert isinstance(res, Failure)
    bad_type = repo.query_relations(depth="2")  # type: ignore[arg-type]
    assert isinstance(bad_type, Failure)


# ---------------------------------------------------------------------------
# 時間・有効期間
# ---------------------------------------------------------------------------


def test_as_of_default_and_half_open_boundaries(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    created = _declare(
        repo, "alice", "knows", "bob", valid_from="2025-01-01T00:00:00+09:00", valid_to="2025-02-01T00:00:00+09:00"
    )
    assert isinstance(created, Success)
    facts = _facts(repo, as_of="2025-01-01T00:00:00")
    assert facts == [
        {
            "id": created.value["id"],
            "subject": "alice",
            "predicate": "knows",
            "object": "bob",
            "valid_from": "2025-01-01T00:00:00+09:00",
            "valid_to": "2025-02-01T00:00:00+09:00",
            "recorded_at": created.value["recorded_at"],
            "evidence": [],
            "derived": False,
            "derived_from": [],
        }
    ]
    assert _facts(repo, as_of="2025-01-31T23:59:59+09:00")
    assert _facts(repo, as_of="2025-02-01T00:00:00+09:00") == []


def test_recorded_at_and_recorded_as_of_filter(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    first = _declare(repo, "alice", "knows", "bob", valid_from="2025-01-01")
    second = _declare(repo, "alice", "knows", "carol", valid_from="2025-01-01")
    assert isinstance(first, Success) and isinstance(second, Success)
    db = sqlite_conn.get_memory_db()
    db.execute(
        "UPDATE relation_facts SET recorded_at = ? WHERE id = ?",
        ("2025-01-10T00:00:00+09:00", first.value["id"]),
    )
    db.execute(
        "UPDATE relation_facts SET recorded_at = ? WHERE id = ?",
        ("2025-03-10T00:00:00+09:00", second.value["id"]),
    )
    both = _facts(repo, as_of="2025-06-01")
    assert {f["recorded_at"] for f in both} == {"2025-01-10T00:00:00+09:00", "2025-03-10T00:00:00+09:00"}
    early = _facts(repo, as_of="2025-06-01", recorded_as_of="2025-02-01")
    assert [f["object"] for f in early] == ["bob"]
    late = _facts(repo, as_of="2025-06-01", recorded_as_of="2025-04-01")
    assert {f["object"] for f in late} == {"bob", "carol"}
    bad = repo.query_relations(recorded_as_of="not-a-date")
    assert isinstance(bad, Failure)


def test_as_of_omitted_uses_now(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    assert isinstance(_declare(repo, "old", "knows", "x", valid_from="2020-01-01"), Success)
    assert isinstance(_declare(repo, "future", "knows", "y", valid_from="2999-01-01"), Success)
    facts = _facts(repo)
    assert {f["subject"] for f in facts} == {"old"}
    res = repo.query_relations()
    assert isinstance(res, Success)
    assert res.value["as_of"].endswith("+09:00")


def test_valid_to_must_be_after_valid_from(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    assert isinstance(_declare(repo, "a", "knows", "b", valid_from="2025-01-01", valid_to="2025-01-01"), Failure)
    assert isinstance(_declare(repo, "a", "knows", "b", valid_from="2025-01-02", valid_to="2025-01-01"), Failure)


# ---------------------------------------------------------------------------
# functional
# ---------------------------------------------------------------------------


def test_functional_rejects_overlap_and_accepts_adjacent_closed(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "works_at", functional=True)
    assert isinstance(
        _declare(repo, "alice", "works_at", "acme", valid_from="2025-01-01", valid_to="2025-03-01"), Success
    )
    adjacent = _declare(repo, "alice", "works_at", "beta", valid_from="2025-03-01")
    assert isinstance(adjacent, Success)
    before = _facts(repo, entity="alice", as_of="2025-02-01")
    assert [(f["object"], f["valid_to"]) for f in before] == [("acme", "2025-03-01T00:00:00+09:00")]
    after = _facts(repo, entity="alice", as_of="2025-03-01")
    assert [(f["object"], f["valid_to"]) for f in after] == [("beta", None)]
    overlap_closed = _declare(repo, "alice", "works_at", "gamma", valid_from="2025-02-01", valid_to="2025-04-01")
    assert isinstance(overlap_closed, Failure)
    overlap_open = _declare(repo, "alice", "works_at", "delta", valid_from="2025-02-01")
    assert isinstance(overlap_open, Failure)
    # open 行は自動 close されない
    acme = [f for f in _facts(repo, entity="alice", as_of="2025-02-01") if f["object"] == "acme"]
    assert acme[0]["valid_to"] == "2025-03-01T00:00:00+09:00"


def test_functional_declaration_combination_constraints(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "base")
    assert isinstance(repo.declare_relation_type("bad_sym", functional=True, symmetric=True), Failure)
    assert isinstance(repo.declare_relation_type("bad_trans", functional=True, transitive=True), Failure)
    assert isinstance(repo.declare_relation_type("bad_inv", functional=True, inverse_of="base"), Failure)
    ok = _declare_type(repo, "works_at", functional=True)
    assert ok["functional"] is True
    assert isinstance(repo.declare_relation_type("reports_to", inverse_of="works_at"), Failure)


def test_functional_target_rejects_inverse_and_existing_inverse(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "parent", functional=True)
    assert isinstance(repo.declare_relation_type("child", inverse_of="parent"), Failure)

    _declare_type(repo, "mentor")
    _declare_type(repo, "mentee", inverse_of="mentor")
    assert isinstance(repo.declare_relation_type("mentor", functional=True), Failure)


def test_functional_open_interval_is_not_auto_closed(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "works_at", functional=True)
    first = _declare(repo, "alice", "works_at", "acme", valid_from="2025-01-01")
    assert isinstance(first, Success)
    second = _declare(repo, "alice", "works_at", "beta", valid_from="2025-03-01")
    assert isinstance(second, Failure)
    facts = _facts(repo, entity="alice", as_of="2025-06-01")
    assert [(f["object"], f["valid_to"]) for f in facts] == [("acme", None)]


def test_non_functional_allows_multiple_open_intervals(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "likes", functional=False)
    assert isinstance(_declare(repo, "alice", "likes", "tea", valid_from="2025-01-01"), Success)
    assert isinstance(_declare(repo, "alice", "likes", "coffee", valid_from="2025-02-01"), Success)
    facts = _facts(repo, entity="alice", predicate="likes", as_of="2025-06-01")
    assert {f["object"] for f in facts} == {"tea", "coffee"}
    assert all(f["valid_to"] is None for f in facts)


def test_declare_relation_merge_active_false_keeps_distinct_valid_from(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    first = _declare(repo, "a", "knows", "b", valid_from="2025-01-01", evidence=["e1"])
    second = _declare(repo, "a", "knows", "b", valid_from="2025-02-01", evidence=["e2"])
    assert isinstance(first, Success) and isinstance(second, Success)
    assert second.value["id"] != first.value["id"]
    facts = _facts(repo, entity="a", predicate="knows", as_of="2025-06-01")
    assert len(facts) == 2


def test_declare_relation_merge_active_true_unions_evidence(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    first = _declare(repo, "a", "knows", "b", valid_from="2025-01-01", evidence=["e1"])
    assert isinstance(first, Success)
    merged = _declare(
        repo, "a", "knows", "b", valid_from="2025-03-01", evidence=["e2", "e1"], merge_active=True
    )
    assert isinstance(merged, Success)
    assert merged.value["id"] == first.value["id"]
    assert merged.value["valid_from"] == first.value["valid_from"]
    assert merged.value["evidence"] == ["e1", "e2"]
    facts = _facts(repo, entity="a", predicate="knows", as_of="2025-06-01")
    assert len(facts) == 1
    assert facts[0]["evidence"] == ["e1", "e2"]


def test_declare_relation_merge_active_ignores_when_valid_to_given(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    first = _declare(repo, "a", "knows", "b", valid_from="2025-01-01", evidence=["e1"])
    assert isinstance(first, Success)
    closed = _declare(
        repo,
        "a",
        "knows",
        "b",
        valid_from="2025-03-01",
        valid_to="2025-04-01",
        evidence=["e2"],
        merge_active=True,
    )
    assert isinstance(closed, Success)
    assert closed.value["id"] != first.value["id"]
    assert closed.value["valid_to"] == "2025-04-01T00:00:00+09:00"
    rows = sqlite_conn.get_memory_db().execute(
        "SELECT id, valid_to, evidence FROM relation_facts ORDER BY id"
    ).fetchall()
    assert len(rows) == 2
    assert rows[0]["id"] == first.value["id"]
    assert rows[0]["valid_to"] is None
    assert rows[0]["evidence"] == '["e1"]'
    assert rows[1]["evidence"] == '["e2"]'


def test_declare_relation_merge_active_true_ignores_closed_rows(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    closed = _declare(repo, "a", "knows", "b", valid_from="2025-01-01", valid_to="2025-02-01", evidence=["e1"])
    assert isinstance(closed, Success)
    fresh = _declare(
        repo, "a", "knows", "b", valid_from="2025-03-01", evidence=["e2"], merge_active=True
    )
    assert isinstance(fresh, Success)
    assert fresh.value["id"] != closed.value["id"]
    assert fresh.value["valid_to"] is None
    facts = _facts(repo, entity="a", predicate="knows", as_of="2025-06-01")
    assert [f["evidence"] for f in facts] == [["e2"]]


def test_declare_relation_idempotent_and_valid_to_conflict(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    first = _declare(repo, "a", "knows", "b", valid_from="2025-01-01")
    assert isinstance(first, Success)
    again = _declare(repo, "A", "knows", "B", valid_from="2025-01-01")
    assert isinstance(again, Success)
    assert again.value["id"] == first.value["id"]
    conflict = _declare(repo, "a", "knows", "b", valid_from="2025-01-01", valid_to="2025-02-01")
    assert isinstance(conflict, Failure)


# ---------------------------------------------------------------------------
# domain / range
# ---------------------------------------------------------------------------


def _seed_entity(conn: SQLiteConnection, eid: str, etype: str, mentions: int = 1) -> None:
    conn.get_memory_db().execute(
        "INSERT INTO entities (id, entity_type, first_seen, last_seen, mention_count, metadata) "
        "VALUES (?, ?, '2025-01-01', '2025-01-01', ?, '{}')",
        (eid, etype, mentions),
    )


def test_domain_range_validation_and_unknown_warnings(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "works_at", domain_type="person", range_type="org")
    _seed_entity(sqlite_conn, "alice", "person", mentions=2)
    _seed_entity(sqlite_conn, "acme", "org", mentions=3)
    _seed_entity(sqlite_conn, "empty_typed", "", mentions=4)
    _seed_entity(sqlite_conn, "bob", "place", mentions=5)

    ok = _declare(repo, "alice", "works_at", "acme")
    assert isinstance(ok, Success)
    assert ok.value["warnings"] == []

    bad_subject = _declare(repo, "acme", "works_at", "acme")
    assert isinstance(bad_subject, Failure)
    bad_object = _declare(repo, "alice", "works_at", "bob")
    assert isinstance(bad_object, Failure)

    db = sqlite_conn.get_memory_db()
    count_before = db.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    mentions_before = {
        row["id"]: row["mention_count"] for row in db.execute("SELECT id, mention_count FROM entities").fetchall()
    }

    unknown = _declare(repo, "ghost", "works_at", "nowhere")
    assert isinstance(unknown, Success)
    assert any("domain_type check skipped" in w for w in unknown.value["warnings"])
    assert any("range_type check skipped" in w for w in unknown.value["warnings"])

    empty = _declare(repo, "empty_typed", "works_at", "acme")
    assert isinstance(empty, Success)
    assert any("domain_type check skipped" in w for w in empty.value["warnings"])

    count_after = db.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    mentions_after = {
        row["id"]: row["mention_count"] for row in db.execute("SELECT id, mention_count FROM entities").fetchall()
    }
    assert count_after == count_before
    assert mentions_after == mentions_before


# ---------------------------------------------------------------------------
# 上限・truncated
# ---------------------------------------------------------------------------


def test_relation_facts_limit(sqlite_conn, monkeypatch):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    monkeypatch.setattr(relation_repo_module, "MAX_RELATION_FACTS", 1)
    assert isinstance(_declare(repo, "a", "knows", "b", valid_from="2025-01-01"), Success)
    over = _declare(repo, "a", "knows", "c", valid_from="2025-01-01")
    assert isinstance(over, Failure)
    assert "limit" in str(over.error)


def test_derivation_work_budget_truncates_with_bounded_rows(sqlite_conn, monkeypatch):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "ancestor", transitive=True)
    for s, o in [("a", "b"), ("b", "c"), ("c", "d"), ("d", "e")]:
        assert isinstance(_declare(repo, s, "ancestor", o, valid_from="2025-01-01"), Success)
    monkeypatch.setattr(relation_repo_module, "MAX_DERIVATION_WORK", 1)
    res = repo.query_relations(entity="a", depth=3, as_of="2025-06-01")
    assert isinstance(res, Success)
    assert res.value["truncated"] is True
    assert 0 < len(res.value["facts"]) <= models.MAX_QUERY_ROWS
    direct = [f for f in res.value["facts"] if not f["derived"]]
    assert direct


def test_query_truncated(sqlite_conn, monkeypatch):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    for i in range(4):
        assert isinstance(_declare(repo, f"a{i}", "knows", f"b{i}", valid_from="2025-01-01"), Success)
    monkeypatch.setattr(relation_repo_module, "MAX_QUERY_ROWS", 2)
    res = repo.query_relations(as_of="2025-06-01")
    assert isinstance(res, Success)
    assert res.value["truncated"] is True
    assert len(res.value["facts"]) == 2
    res_all = repo.query_relations(as_of="2025-06-01")
    assert isinstance(res_all, Success)
    assert res_all.value["truncated"] is True

    monkeypatch.setattr(relation_repo_module, "MAX_QUERY_ROWS", 10)
    res_ok = repo.query_relations(as_of="2025-06-01")
    assert isinstance(res_ok, Success)
    assert res_ok.value["truncated"] is False
    assert len(res_ok.value["facts"]) == 4


# ---------------------------------------------------------------------------
# スキーマ・マイグレーション
# ---------------------------------------------------------------------------


def test_schema_has_ontology_tables_and_is_idempotent(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="p")
    try:
        conn.initialize_schema()
        db = conn.get_memory_db()
        names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        assert {"relation_types", "relation_facts"} <= names
        conn.initialize_schema()
        n_types = db.execute("SELECT COUNT(*) FROM relation_types").fetchone()[0]
        assert n_types == 0
        versions = db.execute("SELECT version FROM _migration_version WHERE version = 18").fetchall()
        assert len(versions) == 1
        cols = {r["name"] for r in db.execute("PRAGMA table_info(relation_types)").fetchall()}
        assert "symmetric" in cols
    finally:
        conn.close()


def test_migration_v18_runs_on_v17_database(tmp_path):
    assert any(v == 18 for v, _, _ in MIGRATIONS)
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="p")
    try:
        conn.initialize_schema()
        db = conn.get_memory_db()
        db.execute("DROP TABLE relation_facts")
        db.execute("DROP TABLE relation_types")
        db.execute("DELETE FROM _migration_version WHERE version = 18")
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'relation_types'").fetchone() is None
        run_migrations(db, "p")
        names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        assert {"relation_types", "relation_facts"} <= names
        version = db.execute("SELECT version FROM _migration_version WHERE version = 18").fetchone()
        assert version is not None
        cols = {r["name"] for r in db.execute("PRAGMA table_info(relation_types)").fetchall()}
        assert "symmetric" in cols
        # re-running is a no-op and keeps data
        db.execute(
            "INSERT INTO relation_types (name, inverse_of, transitive, functional, domain_type, range_type, created_at) "
            "VALUES ('x', NULL, 0, 0, NULL, NULL, '2025-01-01')"
        )
        run_migrations(db, "p")
        assert db.execute("SELECT COUNT(*) FROM relation_types").fetchone()[0] == 1
    finally:
        conn.close()


def test_migration_v19_adds_symmetric_to_recorded_v18_database(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="legacy_v18")
    try:
        conn.initialize_schema()
        db = conn.get_memory_db()
        db.execute("DROP TABLE relation_facts")
        db.execute("DROP TABLE relation_types")
        db.execute(
            """
            CREATE TABLE relation_types (
                name          TEXT PRIMARY KEY,
                inverse_of    TEXT,
                transitive    INTEGER NOT NULL DEFAULT 0 CHECK (transitive IN (0, 1)),
                functional    INTEGER NOT NULL DEFAULT 0 CHECK (functional IN (0, 1)),
                domain_type   TEXT,
                range_type    TEXT,
                created_at    TEXT NOT NULL
            )
            """
        )
        db.execute("DELETE FROM _migration_version WHERE version >= 18")
        db.commit()

        conn.initialize_schema()
        cols = {r["name"] for r in db.execute("PRAGMA table_info(relation_types)").fetchall()}
        assert "symmetric" in cols
        assert db.execute("SELECT version FROM _migration_version WHERE version = 19").fetchone() is not None

        repo = _repo(conn)
        declared = _declare_type(repo, "friend", symmetric=True)
        assert declared["symmetric"] is True
        assert isinstance(_declare(repo, "alice", "friend", "bob", valid_from="2025-01-01"), Success)
        facts = _facts(repo, predicate="friend", as_of="2025-06-01")
        assert {f["subject"] for f in facts} == {"alice", "bob"}
    finally:
        conn.close()


def test_migration_v19_is_idempotent_on_new_database(tmp_path):
    from nous.infrastructure.sqlite.migrations import _migrate_add_relation_type_symmetric_v19

    conn = SQLiteConnection(data_dir=str(tmp_path), persona="new_db")
    try:
        conn.initialize_schema()
        db = conn.get_memory_db()
        assert db.execute("SELECT version FROM _migration_version WHERE version = 19").fetchone() is not None
        _migrate_add_relation_type_symmetric_v19(db, "new_db")
        _migrate_add_relation_type_symmetric_v19(db, "new_db")
        cols = {r["name"] for r in db.execute("PRAGMA table_info(relation_types)").fetchall()}
        assert "symmetric" in cols
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #407: evidence / 抽出状態
# ---------------------------------------------------------------------------


def test_normalize_evidence_strips_dedupes_and_caps():
    assert normalize_evidence(None) == []
    assert normalize_evidence([]) == []
    assert normalize_evidence([" wiki:a ", "", "  ", "memory:k", "wiki:a"]) == ["wiki:a", "memory:k"]
    long_item = "x" * (MAX_EVIDENCE_LEN + 50)
    assert normalize_evidence([long_item]) == ["x" * MAX_EVIDENCE_LEN]
    many = [f"wiki:{i}" for i in range(MAX_EVIDENCE_ITEMS + 5)]
    assert normalize_evidence(many) == many[:MAX_EVIDENCE_ITEMS]
    with pytest.raises(ValueError):
        normalize_evidence([123])  # type: ignore[list-item]


def test_evidence_saved_and_merged_on_duplicate(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "knows")
    first = _declare(repo, "alice", "knows", "bob", valid_from="2025-01-01", evidence=[" wiki:a ", "", "wiki:a"])
    assert isinstance(first, Success)
    assert first.value["evidence"] == ["wiki:a"]

    dup = _declare(repo, "alice", "knows", "bob", valid_from="2025-01-01", evidence=["memory:k", "wiki:a"])
    assert isinstance(dup, Success)
    assert dup.value["evidence"] == ["wiki:a", "memory:k"]

    no_ev = _declare(repo, "alice", "knows", "bob", valid_from="2025-01-01")
    assert isinstance(no_ev, Success)
    assert no_ev.value["evidence"] == ["wiki:a", "memory:k"]

    different_valid_to = _declare(repo, "alice", "knows", "bob", valid_from="2025-01-01", valid_to="2025-06-01")
    assert isinstance(different_valid_to, Failure)

    facts = _facts(repo, as_of="2025-06-01")
    assert len(facts) == 1
    assert facts[0]["evidence"] == ["wiki:a", "memory:k"]


def test_derived_inverse_and_transitive_propagate_evidence(sqlite_conn):
    repo = _repo(sqlite_conn)
    _declare_type(repo, "child")
    _declare_type(repo, "parent", transitive=True, inverse_of="child")
    _declare(repo, "a", "parent", "b", valid_from="2025-01-01", evidence=["wiki:a"])
    _declare(repo, "b", "parent", "c", valid_from="2025-01-01", evidence=["wiki:b", "wiki:c"])

    facts = _facts(repo, as_of="2025-06-01")
    by_key = {(f["subject"], f["predicate"], f["object"]): f for f in facts}
    assert by_key[("a", "parent", "b")]["evidence"] == ["wiki:a"]
    assert by_key[("b", "child", "a")]["evidence"] == ["wiki:a"]
    derived = by_key[("a", "parent", "c")]
    assert derived["derived"] is True
    assert set(derived["evidence"]) == {"wiki:a", "wiki:b", "wiki:c"}
    inv_derived = by_key[("c", "child", "a")]
    assert inv_derived["derived"] is True
    assert set(inv_derived["evidence"]) == {"wiki:a", "wiki:b", "wiki:c"}


def test_extraction_state_upsert(sqlite_conn):
    repo = _repo(sqlite_conn)
    res = repo.get_extraction_hashes()
    assert isinstance(res, Success)
    assert res.value == {}

    assert isinstance(repo.mark_extraction("wiki:a", "hash1", 2), Success)
    assert isinstance(repo.mark_extraction("wiki:b", "hash2"), Success)
    first = repo.get_extraction_hashes()
    assert isinstance(first, Success)
    assert first.value == {"wiki:a": "hash1", "wiki:b": "hash2"}

    assert isinstance(repo.mark_extraction("wiki:a", "hash1b", 5), Success)
    db = sqlite_conn.get_memory_db()
    rows = db.execute(
        "SELECT source, content_hash, extracted_at, facts_added FROM relation_extraction_state"
    ).fetchall()
    by_source = {r["source"]: r for r in rows}
    assert len(rows) == 2
    assert by_source["wiki:a"]["content_hash"] == "hash1b"
    assert by_source["wiki:a"]["facts_added"] == 5
    assert by_source["wiki:a"]["extracted_at"].endswith("+09:00")
    assert by_source["wiki:b"]["facts_added"] == 0

    bad = repo.mark_extraction("", "hash")
    assert isinstance(bad, Failure)


def test_schema_has_evidence_and_extraction_state(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="p407")
    try:
        conn.initialize_schema()
        db = conn.get_memory_db()
        cols = {r["name"] for r in db.execute("PRAGMA table_info(relation_facts)").fetchall()}
        assert "evidence" in cols
        names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        assert "relation_extraction_state" in names
        versions = db.execute("SELECT version FROM _migration_version WHERE version = 20").fetchall()
        assert len(versions) == 1
    finally:
        conn.close()


def test_migration_v20_upgrades_v19_database(tmp_path):
    assert any(v == 20 for v, _, _ in MIGRATIONS)
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="legacy_v19")
    try:
        conn.initialize_schema()
        db = conn.get_memory_db()
        db.execute("DROP TABLE relation_facts")
        db.execute("DROP TABLE relation_extraction_state")
        db.execute(
            """
            CREATE TABLE relation_facts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                subject     TEXT NOT NULL,
                predicate   TEXT NOT NULL REFERENCES relation_types(name),
                object      TEXT NOT NULL,
                valid_from  TEXT NOT NULL,
                valid_to    TEXT,
                recorded_at TEXT NOT NULL,
                UNIQUE (subject, predicate, object, valid_from),
                CHECK (valid_to IS NULL OR valid_to > valid_from)
            )
            """
        )
        db.execute(
            "INSERT INTO relation_types (name, inverse_of, transitive, functional, symmetric, created_at) "
            "VALUES ('knows', NULL, 0, 0, 0, '2025-01-01T00:00:00+09:00')"
        )
        db.execute(
            "INSERT INTO relation_facts (subject, predicate, object, valid_from, recorded_at) "
            "VALUES ('a', 'knows', 'b', '2025-01-01T00:00:00+09:00', '2025-01-01T00:00:00+09:00')"
        )
        db.execute("DELETE FROM _migration_version WHERE version >= 20")
        db.commit()

        conn.initialize_schema()
        cols = {r["name"] for r in db.execute("PRAGMA table_info(relation_facts)").fetchall()}
        assert "evidence" in cols
        names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        assert "relation_extraction_state" in names
        assert db.execute("SELECT version FROM _migration_version WHERE version = 20").fetchone() is not None
        row = db.execute("SELECT evidence FROM relation_facts WHERE subject = 'a'").fetchone()
        assert row["evidence"] == "[]"

        # idempotent
        _migrate_add_relation_evidence_v20(db, "legacy_v19")
        _migrate_add_relation_evidence_v20(db, "legacy_v19")
        assert db.execute("SELECT COUNT(*) FROM relation_facts").fetchone()[0] == 1
    finally:
        conn.close()
