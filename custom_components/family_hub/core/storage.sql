-- First real storage version. The product repository SQL was a design reference,
-- not an installed schema; it must not be mistaken for a database to migrate.
BEGIN IMMEDIATE;
CREATE TABLE metadata (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    instance_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE children (
    id TEXT PRIMARY KEY NOT NULL,
    display_name TEXT NOT NULL,
    time_zone TEXT NOT NULL
);
CREATE TABLE source_scopes (
    id TEXT PRIMARY KEY NOT NULL,
    child_id TEXT NOT NULL REFERENCES children(id),
    system TEXT NOT NULL CHECK (system IN ('sparx', 'edulink')),
    connection_id TEXT NOT NULL,
    learner_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    last_read_at TEXT NOT NULL,
    last_source_observed_at TEXT,
    envelope_json TEXT NOT NULL CHECK (json_valid(envelope_json)),
    UNIQUE (system, connection_id, learner_id),
    UNIQUE (id, child_id)
);
CREATE TABLE assignments (
    id TEXT PRIMARY KEY NOT NULL,
    child_id TEXT NOT NULL REFERENCES children(id),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    projection_json TEXT NOT NULL CHECK (json_valid(projection_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, child_id)
);
CREATE TABLE teachers (
    id TEXT PRIMARY KEY NOT NULL,
    scope_id TEXT NOT NULL REFERENCES source_scopes(id),
    display_name TEXT NOT NULL,
    identity_basis TEXT NOT NULL CHECK (identity_basis = 'source_scoped_name'),
    UNIQUE (scope_id, display_name)
);
CREATE TABLE source_records (
    source_key TEXT PRIMARY KEY NOT NULL,
    scope_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    latest_json TEXT NOT NULL CHECK (json_valid(latest_json)),
    retained_json TEXT NOT NULL CHECK (json_valid(retained_json)),
    facts_fingerprint TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    last_read_at TEXT NOT NULL,
    source_observed_at TEXT,
    last_incomplete_observed_at TEXT,
    first_complete_observed_at TEXT,
    FOREIGN KEY (scope_id, child_id) REFERENCES source_scopes(id, child_id),
    FOREIGN KEY (assignment_id, child_id) REFERENCES assignments(id, child_id),
    UNIQUE (source_key, child_id)
);
CREATE TABLE family_additions (
    assignment_id TEXT PRIMARY KEY NOT NULL,
    child_id TEXT NOT NULL,
    values_json TEXT NOT NULL CHECK (json_valid(values_json)),
    updated_at TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    FOREIGN KEY (assignment_id, child_id) REFERENCES assignments(id, child_id)
);
CREATE TABLE subject_snapshots (
    scope_id TEXT NOT NULL REFERENCES source_scopes(id),
    subject_id TEXT NOT NULL,
    snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
    fingerprint TEXT NOT NULL,
    last_read_at TEXT NOT NULL,
    source_observed_at TEXT,
    PRIMARY KEY (scope_id, subject_id)
);
CREATE TABLE book_metadata (
    id TEXT PRIMARY KEY NOT NULL,
    scope_id TEXT NOT NULL REFERENCES source_scopes(id),
    subject_id TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    description TEXT,
    identity_basis TEXT NOT NULL CHECK (identity_basis = 'source_title_author'),
    UNIQUE (scope_id, subject_id, title, author)
);
CREATE TABLE history_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_id TEXT NOT NULL REFERENCES children(id),
    scope_id TEXT,
    assignment_id TEXT,
    kind TEXT NOT NULL,
    source_observed_at TEXT,
    read_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    actor_id TEXT,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    FOREIGN KEY (scope_id, child_id) REFERENCES source_scopes(id, child_id),
    FOREIGN KEY (assignment_id, child_id) REFERENCES assignments(id, child_id)
);
CREATE TABLE quarantine (
    scope_id TEXT NOT NULL REFERENCES source_scopes(id),
    fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL,
    record_json TEXT NOT NULL CHECK (json_valid(record_json)),
    first_read_at TEXT NOT NULL,
    last_read_at TEXT NOT NULL,
    PRIMARY KEY (scope_id, fingerprint)
);
CREATE INDEX idx_assignments_child ON assignments(child_id, id);
CREATE INDEX idx_source_records_scope ON source_records(scope_id);
CREATE INDEX idx_history_child ON history_events(child_id, id);
CREATE INDEX idx_history_assignment ON history_events(assignment_id, id);
PRAGMA user_version = 1;
-- The caller inserts metadata and commits in this same transaction.
