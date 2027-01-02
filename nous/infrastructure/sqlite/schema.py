"""DDL schema definitions for SQLite databases.

All CREATE TABLE / INDEX / FTS5 statements are centralised here so that
:py:mod:`~nous.infrastructure.sqlite.connection` can focus on connection
management only.
"""

_MEMORY_SCHEMA = """\
CREATE TABLE IF NOT EXISTS memories (
    key TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    tags TEXT DEFAULT '[]',
    importance REAL DEFAULT 0.5,
    emotion TEXT DEFAULT 'neutral',
    emotion_intensity REAL DEFAULT 0.0,
    physical_state TEXT,
    mental_state TEXT,
    environment TEXT,
    relationship_status TEXT,
    action_tag TEXT,
    source_context TEXT,
    related_keys TEXT DEFAULT '[]',
    summary_ref TEXT,
    equipped_items TEXT,
    access_count INTEGER DEFAULT 0,
    last_accessed TEXT,
    privacy_level TEXT DEFAULT 'internal',
    body_state TEXT,
    state_snapped_at TEXT,
    lifecycle_status TEXT DEFAULT 'active',
    last_consumed_at TEXT,
    kind TEXT DEFAULT 'semantic',
    episodic_time TEXT,
    episodic_place TEXT,
    episodic_people TEXT,
    source_type TEXT DEFAULT 'user_stated',
    confidence REAL DEFAULT 1.0,
    derived_from TEXT,
    valid_from TEXT,
    valid_until TEXT,
    superseded_by TEXT
);

CREATE TABLE IF NOT EXISTS memory_strength (
    memory_key TEXT PRIMARY KEY,
    strength REAL DEFAULT 1.0,
    stability REAL DEFAULT 1.0,
    last_decay TEXT, -- 廃止: 書き手は legacy_importer のみ
    recall_count INTEGER DEFAULT 0,
    last_recall TEXT,
    last_utility TEXT, -- 未使用注入の負フィードバック時刻（record_unused_injection の間隔ゲート用）
    interference_count INTEGER DEFAULT 0,
    link_count INTEGER DEFAULT 0, -- 廃止: 書き手も読み手も居ない
    emotion_peak REAL DEFAULT 0.0, -- 廃止: 感情は検索時 salience のみ。列は履歴として残す（DROP は v5）
    is_ltm INTEGER DEFAULT 0, -- 廃止: v13 の除外条件だけが読む
    valence REAL DEFAULT 0.0, -- 廃止: 書き手が居ない。ranker は Memory 属性を見ており常に 0
    FOREIGN KEY (memory_key) REFERENCES memories(key)
);

CREATE TABLE IF NOT EXISTS context_state (
    persona TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    valid_from TEXT NOT NULL,
    valid_until TEXT,
    change_source TEXT,
    author_note TEXT,
    author_note_frequency TEXT DEFAULT 'always',
    -- 楽観ロック用。(persona, key) ごとに単調増加。全体の通し番号ではない。
    -- 既存行は DEFAULT 0 で埋まるので backfill 不要（migration v16）。
    revision INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (persona, key, valid_from)
);

CREATE TABLE IF NOT EXISTS emotion_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    emotion_type TEXT NOT NULL,
    intensity REAL DEFAULT 0.5,
    timestamp TEXT NOT NULL,
    trigger_memory_key TEXT,
    context TEXT,
    persona TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS user_info (
    persona TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (persona, key)
);

CREATE TABLE IF NOT EXISTS persona_info (
    persona TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (persona, key)
);

CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL DEFAULT 'unknown',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    mention_count INTEGER DEFAULT 1,
    metadata TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type);

CREATE TABLE IF NOT EXISTS entity_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_entity TEXT NOT NULL REFERENCES entities(id),
    target_entity TEXT NOT NULL REFERENCES entities(id),
    relation_type TEXT NOT NULL,
    memory_key TEXT,
    confidence REAL DEFAULT 1.0,
    created_at TEXT NOT NULL,
    UNIQUE(source_entity, target_entity, relation_type, memory_key)
);
CREATE INDEX IF NOT EXISTS idx_relations_source ON entity_relations(source_entity);
CREATE INDEX IF NOT EXISTS idx_relations_target ON entity_relations(target_entity);

CREATE TABLE IF NOT EXISTS memory_entities (
    memory_key TEXT NOT NULL,
    entity_id TEXT NOT NULL REFERENCES entities(id),
    role TEXT DEFAULT 'mentioned',
    PRIMARY KEY (memory_key, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_entities_entity ON memory_entities(entity_id);

CREATE TABLE IF NOT EXISTS memory_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_key TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    content TEXT NOT NULL,
    metadata TEXT,
    changed_by TEXT DEFAULT 'user',
    change_type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(memory_key, version)
);
CREATE INDEX IF NOT EXISTS idx_memory_versions_key ON memory_versions(memory_key);

CREATE TABLE IF NOT EXISTS search_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    mode TEXT DEFAULT 'hybrid',
    result_count INTEGER DEFAULT 0,
    searched_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_search_log_time ON search_log(searched_at DESC);
CREATE TABLE IF NOT EXISTS memory_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    query TEXT,
    key TEXT,
    kind TEXT NOT NULL CHECK(kind IN ('useful','stale','duplicate','missing','zero_hit')),
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_feedback_created_at ON memory_feedback(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_memory_feedback_kind ON memory_feedback(kind);
CREATE INDEX IF NOT EXISTS idx_memories_updated_at ON memories(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_created_at ON memories(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_memory_strength_strength ON memory_strength(strength);
-- idx_emotion_history_persona はここでは作らない: v5 以前の DB には persona 列が無く、
-- この CREATE INDEX が失敗すると executescript が途中で止まり残りのテーブルが全部作られなかった (kanban #80)。
-- 索引は列を足す migration v5 が作る。
CREATE INDEX IF NOT EXISTS idx_emotion_history_timestamp ON emotion_history(timestamp DESC);

CREATE TABLE IF NOT EXISTS body_state_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT NOT NULL,
    fatigue REAL,
    warmth REAL,
    arousal REAL,
    heart_rate REAL,
    pain REAL,
    timestamp TEXT NOT NULL DEFAULT (datetime('now')),
    context TEXT
);
CREATE INDEX IF NOT EXISTS idx_body_state_history_persona ON body_state_history(persona_id, timestamp DESC);

CREATE TABLE IF NOT EXISTS session_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    persona TEXT NOT NULL,
    event_type TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    summary TEXT NOT NULL,
    detail TEXT,
    metadata_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_session_events_session ON session_events(session_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_session_events_persona ON session_events(persona, timestamp);
CREATE INDEX IF NOT EXISTS idx_session_events_type ON session_events(event_type, timestamp);

CREATE TABLE IF NOT EXISTS memory_links (
    source_key TEXT NOT NULL,
    target_key TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0.5,
    link_type TEXT NOT NULL DEFAULT 'semantic',
    co_activation_count INTEGER DEFAULT 0,
    last_activated TEXT,
    PRIMARY KEY (source_key, target_key, link_type)
);
CREATE INDEX IF NOT EXISTS idx_links_source ON memory_links(source_key);
CREATE INDEX IF NOT EXISTS idx_links_target ON memory_links(target_key);

-- 12.5.7: 会話の相手ごとの関係。ペルソナ全体で1本の relationship_status では
-- 相手が複数いる場面（S7-5）で誰への感情か混ざる。owner_id が本人、向きは片方向。
-- trust/affinity は 0..100 の整数（ママ）。CHECK は SQLite でも効く。
CREATE TABLE IF NOT EXISTS relationships (
    owner_id         TEXT NOT NULL,
    peer_id          TEXT NOT NULL,
    trust            INTEGER NOT NULL DEFAULT 50 CHECK (trust BETWEEN 0 AND 100),
    affinity         INTEGER NOT NULL DEFAULT 50 CHECK (affinity BETWEEN 0 AND 100),
    status           TEXT NOT NULL DEFAULT '',
    evidence_episode TEXT,
    source_event_id  TEXT,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (owner_id, peer_id)
);
CREATE INDEX IF NOT EXISTS idx_relationships_owner ON relationships(owner_id, updated_at DESC);

-- #394: 宣言的エイリアス。サーバーは抽出も推論もせず、クライアント宣言のみを保存する。
CREATE TABLE IF NOT EXISTS entity_alias (
    persona TEXT NOT NULL,
    canonical TEXT NOT NULL,
    alias TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (persona, canonical, alias)
);
CREATE INDEX IF NOT EXISTS idx_entity_alias_persona ON entity_alias(persona);

-- #402/#403: クライアント宣言の型付き関係オントロジーと有効期間。
-- 既存の entity_relations は legacy・読み取り専用のまま触らない。
CREATE TABLE IF NOT EXISTS relation_types (
    name          TEXT PRIMARY KEY,
    inverse_of    TEXT,
    transitive    INTEGER NOT NULL DEFAULT 0 CHECK (transitive IN (0, 1)),
    functional    INTEGER NOT NULL DEFAULT 0 CHECK (functional IN (0, 1)),
    symmetric     INTEGER NOT NULL DEFAULT 0 CHECK (symmetric IN (0, 1)),
    domain_type   TEXT,
    range_type    TEXT,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relation_facts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    subject     TEXT NOT NULL,
    predicate   TEXT NOT NULL REFERENCES relation_types(name),
    object      TEXT NOT NULL,
    valid_from  TEXT NOT NULL,
    valid_to    TEXT,
    recorded_at TEXT NOT NULL,
    evidence    TEXT NOT NULL DEFAULT '[]',
    UNIQUE (subject, predicate, object, valid_from),
    CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE INDEX IF NOT EXISTS idx_relation_facts_subject ON relation_facts(subject);
CREATE INDEX IF NOT EXISTS idx_relation_facts_object ON relation_facts(object);
CREATE INDEX IF NOT EXISTS idx_relation_facts_predicate ON relation_facts(predicate);
-- #407: wiki 等のソースごとの抽出済み content_hash（再処理スキップ用）。
CREATE TABLE IF NOT EXISTS relation_extraction_state (
    source       TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    facts_added  INTEGER NOT NULL DEFAULT 0
);
"""

_INVENTORY_SCHEMA = """\
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    category TEXT,
    description TEXT,
    visual_desc TEXT,
    quantity INTEGER DEFAULT 1,
    tags TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS equipment_slots (
    slot TEXT PRIMARY KEY,
    item_name TEXT,
    equipped_at TEXT
);

CREATE TABLE IF NOT EXISTS equipment_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    slot TEXT,
    item_name TEXT,
    timestamp TEXT NOT NULL,
    details TEXT
);
"""


_CHAT_SESSIONS_SCHEMA = """\
CREATE TABLE IF NOT EXISTS chat_sessions (
    persona     TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    messages    TEXT NOT NULL DEFAULT '[]',
    timestamps  TEXT NOT NULL DEFAULT '[]',
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (persona, session_id)
);
"""
