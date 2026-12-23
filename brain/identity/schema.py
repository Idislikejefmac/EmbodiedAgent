"""The person registry's schema: the one reviewed place it is defined (card P3-01 step 2; docs/privacy.md).

The registry is an SQLite database kept in memory and saved as one encrypted file (DEC-017), so this schema never
exists as a plain file on disk. Every table hangs off `person.person_id`, with ON DELETE CASCADE, so deleting the
person row removes everything of theirs in one statement (the purge also vacuums, so no freed page keeps it).

Rules the schema enforces itself (the registry code enforces the rest, and tests/test_identity_registry.py checks):
- `person.status` is 'enrolled' or 'provisional'; a provisional person holds a name and claims only, never a
  template (the registry refuses; the plan, step 2).
- `consent` rows are history: the newest row for a person is their current consent. A row is recorded only from the
  console, with the person present and saying yes themselves (DEC-001); `how_given` says how, `witness` who else
  was there.
- `face_template` and `voice_template` hold embeddings as float32 bytes, never a photograph or a recording (Jeff's
  face rule, 6 Dec 2026), each with its model name and version, capture conditions and date.
- `person.paused` is the "stop recognising me" switch anyone may set for themselves (DEC-004); matching skips them.
- `person.quarantined_at` is set by a staged delete (DEC-003): the person and their templates are hidden from
  matching and restorable for QUARANTINE_DAYS, then purged for good.
- `deletion_record` remembers each purge by a keyed hash of the person_id, never the id or a name, so a purged
  id is never reused and the record holds nothing of the person.

- `quality` on a template is a score from 0 to 1 (NULL: not measured); `held_out` marks one kept only to test the
  matcher with (photographs may not be kept, so the test set is numbers too). Matching never uses a held-out one.

**Changing the layout** (so that people never have to enrol or give consent again): edit SCHEMA_SQL, raise
SCHEMA_VERSION by one, and append to UPGRADES the statements that turn the previous version into the new one. Never
edit an entry that has been released. `Registry.open` applies the missing steps in memory and keeps one copy of the
old file (`registry.vault.bak`); a registry NEWER than this build is refused and left alone. Add new columns at the end
of their table, as ALTER TABLE does; a test compares an upgraded registry with a new one.
"""

from __future__ import annotations

SCHEMA_VERSION = 2

# UPGRADES[n - 1] turns version n into version n + 1.
UPGRADES: tuple[tuple[str, ...], ...] = (
    (  # 1 to 2, 23 Dec 2026: what card P3-03's enrolment records about a template
        "ALTER TABLE face_template ADD COLUMN quality REAL CHECK (quality IS NULL OR quality BETWEEN 0 AND 1)",
        "ALTER TABLE face_template ADD COLUMN held_out INTEGER NOT NULL DEFAULT 0 CHECK (held_out IN (0, 1))",
        "ALTER TABLE voice_template ADD COLUMN quality REAL CHECK (quality IS NULL OR quality BETWEEN 0 AND 1)",
        "ALTER TABLE voice_template ADD COLUMN held_out INTEGER NOT NULL DEFAULT 0 CHECK (held_out IN (0, 1))",
    ),
)

STATUSES = ("enrolled", "provisional")
HOW_GIVEN = ("said_yes_in_person", "wrote_yes_in_person")  # DEC-001: the person present, their own yes
QUESTION_STATES = ("not_asked", "granted", "declined", "withdrawn")
KINDS = ("face", "voice")
DELETION_REASONS = ("console_purge", "quarantine_expired", "consent_withdrawn", "reapplied_after_restore")

SCHEMA_SQL = f"""
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE person (
    person_id      TEXT PRIMARY KEY,
    display_name   TEXT NOT NULL,
    spoken_name    TEXT,
    relationship   TEXT,
    status         TEXT NOT NULL CHECK (status IN {STATUSES!r}),
    created        TEXT NOT NULL,             -- ISO 8601, UTC
    paused         INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    paused_at      TEXT,
    quarantined_at TEXT                       -- NULL unless a staged delete is waiting
);

CREATE TABLE personal_questions (
    person_id   TEXT PRIMARY KEY REFERENCES person(person_id) ON DELETE CASCADE,
    state       TEXT NOT NULL CHECK (state IN {QUESTION_STATES!r}),
    date        TEXT NOT NULL,
    next_ask_at TEXT
);

CREATE TABLE consent (
    consent_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id   TEXT NOT NULL REFERENCES person(person_id) ON DELETE CASCADE,
    face        INTEGER NOT NULL CHECK (face IN (0, 1)),
    voice       INTEGER NOT NULL CHECK (voice IN (0, 1)),
    date        TEXT NOT NULL,
    how_given   TEXT NOT NULL CHECK (how_given IN {HOW_GIVEN!r}),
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
    captured      TEXT NOT NULL,
    quality       REAL CHECK (quality IS NULL OR quality BETWEEN 0 AND 1),
    held_out      INTEGER NOT NULL DEFAULT 0 CHECK (held_out IN (0, 1))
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
    captured      TEXT NOT NULL,
    quality       REAL CHECK (quality IS NULL OR quality BETWEEN 0 AND 1),
    held_out      INTEGER NOT NULL DEFAULT 0 CHECK (held_out IN (0, 1))
);

CREATE TABLE deletion_record (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    date       TEXT NOT NULL,
    id_hash    TEXT NOT NULL,                -- keyed hash of the purged person_id (brain/vault.py keyed_hash)
    faces      INTEGER NOT NULL,
    voices     INTEGER NOT NULL,
    reason     TEXT NOT NULL CHECK (reason IN {DELETION_REASONS!r}),
    channel    TEXT NOT NULL
);

CREATE INDEX face_template_person ON face_template(person_id);
CREATE INDEX voice_template_person ON voice_template(person_id);
CREATE INDEX consent_person ON consent(person_id);
"""
