-- The registry's layout version 1, as released on 13 Dec 2026. Frozen: tests/test_identity_upgrade.py upgrades it.
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE person (
    person_id      TEXT PRIMARY KEY,
    display_name   TEXT NOT NULL,
    spoken_name    TEXT,
    relationship   TEXT,
    status         TEXT NOT NULL CHECK (status IN ('enrolled', 'provisional')),
    created        TEXT NOT NULL,             -- ISO 8601, UTC
    paused         INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    paused_at      TEXT,
    quarantined_at TEXT                       -- NULL unless a staged delete is waiting
);

CREATE TABLE personal_questions (
    person_id   TEXT PRIMARY KEY REFERENCES person(person_id) ON DELETE CASCADE,
    state       TEXT NOT NULL CHECK (state IN ('not_asked', 'granted', 'declined', 'withdrawn')),
    date        TEXT NOT NULL,
    next_ask_at TEXT
);

CREATE TABLE consent (
    consent_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id   TEXT NOT NULL REFERENCES person(person_id) ON DELETE CASCADE,
    face        INTEGER NOT NULL CHECK (face IN (0, 1)),
    voice       INTEGER NOT NULL CHECK (voice IN (0, 1)),
    date        TEXT NOT NULL,
    how_given   TEXT NOT NULL CHECK (how_given IN ('said_yes_in_person', 'wrote_yes_in_person')),
    recorded_by TEXT NOT NULL,               -- who typed it at the console
    witness     TEXT                         -- who else was present, if anyone
);

CREATE TABLE face_template (
    template_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id     TEXT NOT NULL REFERENCES person(person_id) ON DELETE CASCADE,
    vector        BLOB NOT NULL,             -- float32, little-endian
    dim           INTEGER NOT NULL,
    model_name    TEXT NOT NULL,
    model_version TEXT NOT NULL,
    conditions    TEXT NOT NULL,             -- capture conditions, e.g. "front camera, indoor, 1 m"
    source        TEXT NOT NULL,             -- e.g. "live", "digikam_seed"
    captured      TEXT NOT NULL
);

CREATE TABLE voice_template (
    template_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id     TEXT NOT NULL REFERENCES person(person_id) ON DELETE CASCADE,
    vector        BLOB NOT NULL,
    dim           INTEGER NOT NULL,
    model_name    TEXT NOT NULL,
    model_version TEXT NOT NULL,
    conditions    TEXT NOT NULL,
    source        TEXT NOT NULL,
    captured      TEXT NOT NULL
);

CREATE TABLE deletion_record (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    date       TEXT NOT NULL,
    id_hash    TEXT NOT NULL,                -- keyed hash of the purged person_id (brain/vault.py keyed_hash)
    faces      INTEGER NOT NULL,
    voices     INTEGER NOT NULL,
    reason     TEXT NOT NULL CHECK (reason IN ('console_purge', 'quarantine_expired', 'consent_withdrawn', 'reapplied_after_restore')),
    channel    TEXT NOT NULL
);

CREATE INDEX face_template_person ON face_template(person_id);
CREATE INDEX voice_template_person ON voice_template(person_id);
CREATE INDEX consent_person ON consent(person_id);
