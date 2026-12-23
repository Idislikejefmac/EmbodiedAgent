"""The person registry (card P3-01): who the brain may recognise, their consent, their templates, and the delete path.

One encrypted file, `data/identity/registry.vault`. Inside it is an SQLite database (schema: brain/identity/schema.py)
that lives only in memory while the registry is open (DEC-017): it is read with `Connection.deserialize` and written
with `Connection.serialize`, sealed by the shared vault (brain/vault.py: scrypt then AES-256-GCM, DEC-022) and saved
atomically (a new file, then a replace). No SQLite file, journal or temp file is ever written, and SQLite's own temp
store is held in memory. The key is derived from a passphrase typed at the laptop console when the registry is
opened; neither the passphrase nor the key is ever written anywhere.

Rules enforced here, in code (docs/privacy.md says them in plain words):
- Consent gate (DEC-001): a face or voice template is added only for an enrolled person whose current consent says
  yes for that kind; anything else raises ConsentRequired or Refused. Consent is recorded only with
  `channel=Channel.CONSOLE`. Every template write goes through `_add_template`, the only INSERT into a template table
  in the project (a test checks).
- Guest rule (plan step 7): no method takes an embedding without the person_id of an enrolled, consented person, so
  an unknown face or voice can never be written here; its embedding lives only in the caller's memory.
- Pause (DEC-004): anyone may pause their own recognition, from any channel; `templates_for_matching` skips them.
  Resuming is console only.
- Staged delete, restore and purge (DEC-003; delete is console only, DEC-004): a staged delete hides the person and
  their templates from matching and can be restored for QUARANTINE_DAYS; from day QUARANTINE_DAYS + 1 the next
  opening purges them for good, unless the date jumped forward more than CLOCK_JUMP_MAX_DAYS since the last save,
  when it asks the console first. A purge deletes every row of the person, vacuums (secure_delete is on), saves,
  and keeps only a keyed hash of the id in the deletion record.
- Withdrawing consent for a kind deletes that kind's templates at once.
- An older layout is upgraded in memory on open (schema.py UPGRADES), then saved, with one copy of the old file
  beside it (`registry.vault.bak`, sealed under the same passphrase). That copy still holds everyone who was in it, so
  a purge or a withdrawn consent deletes it first; if it cannot be deleted, nothing is purged and the console is told.

Every limit is in brain/limits.py (section A.9).
"""

from __future__ import annotations

import hashlib
import math
import os
import secrets
import sqlite3
import stat
import struct
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from ..agent.tools import Channel
from ..body.types import PersonName
from ..limits import (CLOCK_JUMP_MAX_DAYS, CONSENT_FIELD_MAX_CHARS, DELETION_RECORDS_MAX, IDENTITY_STORE_MAX_BYTES,
                      PASSPHRASE_MIN_CHARS, PERSONS_MAX, QUARANTINE_DAYS, SCRYPT_LOG_N, TEMPLATE_DIM_MAX,
                      TEMPLATE_FIELD_MAX_CHARS, TEMPLATES_PER_PERSON_MAX, TOMBSTONES_MAX_BYTES)
from ..vault import Sealer, VaultError
from .schema import HOW_GIVEN, KINDS, QUESTION_STATES, SCHEMA_SQL, SCHEMA_VERSION, UPGRADES

MAGIC = b"EAREG1"
STORE_NAME = "registry.vault"
BACKUP_NAME = STORE_NAME + ".bak"  # the file as it was before the last layout upgrade; at most one
LOCK_NAME = "registry.lock"  # held (an OS lock on an open handle) for the life of an open registry
TOMBSTONES_NAME = "deletions.keyed"  # keyed hashes of purged person_ids, outside the vault; a migration restore
#   merges this file instead of replacing it (tools/migrate.py), so an older vault cannot bring a purged person back
TOMBSTONES_HEADER = "# keyed hashes of purged person ids (card P3-01); no names, no ids. Do not edit.\n"
SQLITE_MAGIC = b"SQLite format 3\x00"
Clock = Callable[[], datetime]
Confirm = Callable[[str], bool]


class RegistryError(ValueError):
    """The registry refused: a clear message, nothing changed."""


class ConsentRequired(RegistryError):
    """A template was offered for a person whose current consent does not cover that kind."""


class Refused(RegistryError):
    """A request the registry does not allow (wrong channel, provisional person, quarantined, over a limit)."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Person:
    person_id: str
    display_name: str
    spoken_name: str | None
    relationship: str | None
    status: str
    created: str
    paused: bool
    quarantined_at: str | None


@dataclass(frozen=True)
class Consent:
    face: bool
    voice: bool
    date: str
    how_given: str
    recorded_by: str
    witness: str | None


@dataclass(frozen=True)
class NewTemplate:
    """One template to be written. `quality`: 0 to 1, None if not measured. `held_out`: kept to test the matcher
    with, never matched against."""

    vector: Sequence[float]
    model_name: str
    model_version: str
    conditions: str
    source: str
    captured: datetime | None = None
    quality: float | None = None
    held_out: bool = False


@dataclass(frozen=True)
class TemplateInfo:
    """What is recorded about a stored template, without its numbers."""

    template_id: int
    kind: str
    model_name: str
    model_version: str
    conditions: str
    source: str
    captured: str
    quality: float | None
    held_out: bool


@dataclass(frozen=True)
class Quarantined:
    person: Person
    days_left: int  # days a restore is still possible (0: the last day); below 0, due for purge


@dataclass(frozen=True)
class DeletionRecord:
    seq: int
    date: str
    id_hash: str
    faces: int
    voices: int
    reason: str
    channel: str


def store_path(folder: Path) -> Path:
    return folder / STORE_NAME


def _name(value: object, what: str) -> str:
    try:
        return str(PersonName(value))
    except ValueError as e:
        raise RegistryError(f"{what}: {e}") from None


def _text(value: object, what: str, limit: int) -> str:
    """A short printable field (model name, conditions): no control, format or line characters."""
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        raise RegistryError(f"{what} must be 1 to {limit} characters")
    if any(unicodedata.category(c)[0] in "CZ" and c != " " for c in value) or value != value.strip():
        raise RegistryError(f"{what} may not hold control or line characters, or spaces at its ends")
    return value


def _channel(channel: object) -> Channel:
    try:
        return Channel(channel)
    except ValueError:
        raise Refused(f"unknown channel {channel!r:.40}") from None


def _console_only(channel: object, what: str) -> None:
    if _channel(channel) is not Channel.CONSOLE:
        raise Refused(f"{what} is console only")


def _pack(vector: Sequence[float]) -> tuple[bytes, int]:
    try:
        values = [float(v) for v in vector]
    except (TypeError, ValueError):
        raise RegistryError("a template must be a sequence of numbers") from None
    if not 0 < len(values) <= TEMPLATE_DIM_MAX:
        raise RegistryError(f"a template must hold 1 to {TEMPLATE_DIM_MAX} numbers, got {len(values)}")
    try:
        blob = struct.pack(f"<{len(values)}f", *values)
    except OverflowError:
        raise RegistryError("a template value is out of float32 range") from None
    if not all(math.isfinite(v) for v in struct.unpack(f"<{len(values)}f", blob)):
        raise RegistryError("a template must hold finite numbers only")
    return blob, len(values)


def _unpack(blob: bytes, dim: int) -> tuple[float, ...]:
    return struct.unpack(f"<{dim}f", blob)


def _read_store(path: Path) -> bytes:
    """The sealed registry, refusing a link, a non-file or one over IDENTITY_STORE_MAX_BYTES before reading it."""
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise RegistryError(f"{path} is not a plain file; refusing to open it")
    if st.st_size > IDENTITY_STORE_MAX_BYTES:
        raise RegistryError(f"{path} is {st.st_size} bytes, larger than the {IDENTITY_STORE_MAX_BYTES} accepted")
    with open(path, "rb") as f:
        blob = f.read(st.st_size + 1)
    if len(blob) > st.st_size:
        raise RegistryError(f"{path} grew while it was being read")
    return blob


def _write_store(path: Path, blob: bytes) -> None:
    """Atomic: write a new file beside it, flush it to disk, then replace. A crash leaves the old file or the new."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class _Lock:
    """An exclusive OS lock on `registry.lock` (msvcrt on Windows, flock elsewhere). The OS drops it if the process
    dies, so a crash never leaves a stale lock behind."""

    def __init__(self, folder: Path) -> None:
        path = folder / LOCK_NAME
        self._f = open(path, "a+b")  # noqa: SIM115 (held open for the life of the registry)
        try:
            if os.name == "nt":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._f.close()
            raise RegistryError("the registry is open in another command; finish that one first") from None

    def release(self) -> None:
        if self._f.closed:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:  # swallowed: closing the handle below drops the lock anyway
            pass
        self._f.close()


def _read_tombstones(folder: Path) -> set[str]:
    path = folder / TOMBSTONES_NAME
    if not os.path.lexists(path):
        return set()
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_size > TOMBSTONES_MAX_BYTES:
        raise RegistryError(f"{path} is not a plain file of at most {TOMBSTONES_MAX_BYTES} bytes; refusing to open")
    with open(path, encoding="ascii", errors="replace") as f:
        lines = f.read(TOMBSTONES_MAX_BYTES + 1).splitlines()
    return {ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")}


def _append_tombstone(folder: Path, id_hash: str) -> None:
    """Written, and flushed to disk, BEFORE the purge is saved: a crash in between purges again at the next open."""
    path = folder / TOMBSTONES_NAME
    new = not os.path.lexists(path)
    with open(path, "a", encoding="ascii") as f:
        f.write((TOMBSTONES_HEADER if new else "") + id_hash + "\n")
        f.flush()
        os.fsync(f.fileno())


def _upgrade(con: sqlite3.Connection) -> int | None:
    """Bring the database in memory to SCHEMA_VERSION, all steps or none. Returns the version it had if it was older,
    None if it was current. A newer or unreadable version is refused. The file on disk is not touched here."""
    row = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    text = row[0] if row is not None else "none"
    found = int(text) if isinstance(text, str) and text.isascii() and text.isdigit() and len(text) < 6 else 0
    if not 1 <= found <= SCHEMA_VERSION:
        raise RegistryError(f"the registry has schema version {text!s:.20}; this build reads versions 1 to "
                            f"{SCHEMA_VERSION} and never rewrites another")
    if found == SCHEMA_VERSION:
        return None
    con.execute("BEGIN IMMEDIATE")
    try:
        for step in UPGRADES[found - 1:]:
            for statement in step:
                con.execute(statement)
        con.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))
        if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RegistryError("a row lost the person it belongs to")
    except (sqlite3.Error, RegistryError) as e:
        con.execute("ROLLBACK")
        raise RegistryError(f"the registry could not be upgraded from version {found} to {SCHEMA_VERSION} ({e}); its "
                            "file was not changed") from None
    con.execute("COMMIT")
    return found


class Registry:
    """The open registry. Make one with `Registry.create` or `Registry.open`; every change is saved at once."""

    def __init__(self, folder: Path, sealer: Sealer, con: sqlite3.Connection, now: Clock, lock: _Lock,
                 disk_hash: str | None) -> None:
        self.folder, self._sealer, self._con, self._now, self._lock = folder, sealer, con, now, lock
        self._disk_hash = disk_hash  # SHA-256 of the file as this registry last read or wrote it
        self._broken: str | None = None  # set when a save failed: memory and disk may differ, so no more use
        self.purged_on_open: list[str] = []  # keyed hashes purged by the day-31 rule when this registry was opened
        self.upgraded_from: int | None = None  # the layout version the file had, if this opening upgraded it
        self.clock_jump_skipped = False  # due purges waited because the date jumped and the console said no

    # ---- opening and saving ----------------------------------------------------------------------------------

    @staticmethod
    def exists(folder: Path) -> bool:
        return os.path.lexists(store_path(folder))

    @classmethod
    def create(cls, folder: Path, passphrase: str, *, log_n: int = SCRYPT_LOG_N, now: Clock = _utcnow) -> Registry:
        """A new, empty registry. Refuses if one exists (never overwrites) or the passphrase is too short."""
        if not isinstance(passphrase, str) or len(normalise_passphrase(passphrase)) < PASSPHRASE_MIN_CHARS:
            raise RegistryError(f"the passphrase must be at least {PASSPHRASE_MIN_CHARS} characters")
        if cls.exists(folder):
            raise RegistryError(f"a registry already exists in {folder}; it is never replaced by a new one")
        folder.mkdir(parents=True, exist_ok=True)
        lock = _Lock(folder)
        if cls.exists(folder):  # made by another command between the check above and the lock
            lock.release()
            raise RegistryError(f"a registry already exists in {folder}; it is never replaced by a new one")
        con = cls._connect()
        con.executescript(SCHEMA_SQL)
        con.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        con.execute("INSERT INTO meta VALUES ('last_saved', ?)", (now().isoformat(),))
        reg = cls(folder, Sealer.new(MAGIC, normalise_passphrase(passphrase), log_n=log_n), con, now, lock, None)
        try:
            reg.save()
        except BaseException:  # broad-except: never keep the lock of a registry that was not made, then re-raise
            reg.close()
            raise
        return reg

    @classmethod
    def open(cls, folder: Path, passphrase: str, *, log_n: int = SCRYPT_LOG_N, now: Clock = _utcnow,
             confirm: Confirm | None = None) -> Registry:
        """Open the registry, then apply the day-31 rule (DEC-003). A wrong passphrase, a damaged file or a
        newer layout refuses with RegistryError and leaves the file untouched; an older layout is upgraded and
        saved. `confirm` answers the clock-jump question at the console; without it, due purges wait when the date jumped."""
        if not cls.exists(folder):
            raise RegistryError(f"no registry in {folder}")
        lock = _Lock(folder)
        try:
            return cls._open_locked(folder, passphrase, log_n, now, confirm, lock)
        except BaseException:  # broad-except: release the lock of a registry that did not open, then re-raise
            lock.release()
            raise

    @classmethod
    def _open_locked(cls, folder: Path, passphrase: str, log_n: int, now: Clock, confirm: Confirm | None,
                     lock: _Lock) -> Registry:
        try:
            blob = _read_store(store_path(folder))
        except OSError as e:
            raise RegistryError(f"cannot read the registry ({type(e).__name__})") from None
        tombstones = _read_tombstones(folder)
        try:
            sealer, plain = Sealer.for_blob(MAGIC, blob, normalise_passphrase(passphrase), log_n=log_n)
        except VaultError as e:
            raise RegistryError(f"cannot open the registry: {e}") from None
        if not plain.startswith(SQLITE_MAGIC):
            raise RegistryError("cannot open the registry: its contents are not a database")
        con = cls._connect()
        try:
            con.deserialize(plain)
            cls._configure(con)
            if con.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RegistryError("cannot open the registry: the database inside failed its integrity check")
            upgraded_from = _upgrade(con)
        except sqlite3.DatabaseError as e:
            raise RegistryError(f"cannot open the registry: the database inside is damaged ({e})") from None
        old_hash = hashlib.sha256(blob).hexdigest()
        reg = cls(folder, sealer, con, now, lock, old_hash)
        reg.upgraded_from = upgraded_from
        if upgraded_from is not None:  # the copy is on disk before anything below may save the new layout
            try:
                _write_store(folder / BACKUP_NAME, blob)
            except OSError as e:
                raise RegistryError(f"could not keep a copy of the registry before upgrading it ({type(e).__name__}); "
                                    "its file was not changed") from None
        reg._reapply_tombstones(tombstones)
        reg._expire_quarantine(confirm)
        last = con.execute("SELECT value FROM meta WHERE key = 'last_saved'").fetchone()
        if not reg.date_disputed and (last is None or last[0][:10] != now().date().isoformat()):
            reg.save()  # at most once a day: `last_saved` is what the clock-jump check compares with
        elif upgraded_from is not None and reg._disk_hash == old_hash:
            reg.save()  # after the clock-jump check, never before it: a save moves `last_saved`
        return reg

    @staticmethod
    def _connect() -> sqlite3.Connection:
        con = sqlite3.connect(":memory:", isolation_level=None)  # autocommit; `_tx` opens transactions
        Registry._configure(con)
        return con

    @staticmethod
    def _configure(con: sqlite3.Connection) -> None:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA secure_delete = ON")  # freed pages are zeroed, so a purged row leaves nothing behind
        con.execute("PRAGMA temp_store = MEMORY")  # never a temp file on disk

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One transaction, then a save. On any error the change is rolled back and nothing is written."""
        self._usable()
        self._con.execute("BEGIN IMMEDIATE")
        try:
            yield self._con
        except BaseException:  # broad-except: roll the transaction back on any error, then re-raise it
            self._con.execute("ROLLBACK")
            raise
        self._con.execute("COMMIT")
        self.save()

    def _usable(self) -> None:
        if self._broken is not None:
            raise RegistryError(f"the registry stopped after a failed save ({self._broken}); nothing after the last "
                                "good save was kept. Open it again")

    @property
    def date_disputed(self) -> bool:
        """True while the console has not confirmed a forward jump of the date (DEC-003). While it is, `last_saved`
        does not move, so no later save can make the jumped date look normal."""
        return self._con.execute("SELECT 1 FROM meta WHERE key = 'date_disputed'").fetchone() is not None

    def save(self) -> None:
        """Vacuum, serialize, seal and write atomically, refusing if the file changed on disk since this registry
        read or wrote it. Any failure leaves the registry unusable (memory and disk may differ) and raises
        RegistryError."""
        self._usable()
        path = store_path(self.folder)
        try:
            if not self.date_disputed:
                self._con.execute("INSERT OR REPLACE INTO meta VALUES ('last_saved', ?)", (self._now().isoformat(),))
            self._con.execute("VACUUM")
            blob = self._sealer.seal(self._con.serialize())
            on_disk = hashlib.sha256(_read_store(path)).hexdigest() if os.path.lexists(path) else None
            if on_disk != self._disk_hash:
                raise RegistryError("the registry file changed on disk since it was opened; not overwriting it")
            _write_store(path, blob)
            self._disk_hash = hashlib.sha256(blob).hexdigest()
        except (OSError, sqlite3.Error, RegistryError) as e:
            self._broken = str(e)[:120] if isinstance(e, RegistryError) else type(e).__name__
            raise RegistryError(f"could not save the registry ({self._broken}); the change was not kept. "
                                "Open it again") from None

    def close(self) -> None:
        self._con.close()
        self._lock.release()

    def __enter__(self) -> Registry:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- people -------------------------------------------------------------------------------------------------

    def _new_person_id(self) -> str:
        used = {r[0] for r in self._con.execute("SELECT id_hash FROM deletion_record")}
        while True:
            pid = "p_" + secrets.token_hex(8)
            if self._con.execute("SELECT 1 FROM person WHERE person_id = ?", (pid,)).fetchone() is None \
                    and self._sealer.keyed_hash(pid) not in used:
                return pid

    def create_person(self, display_name: str, *, channel: Channel | str, spoken_name: str | None = None,
                      relationship: str | None = None, provisional: bool = False) -> Person:
        _console_only(channel, "adding a person")
        name = _name(display_name, "display name")
        spoken = None if spoken_name is None else _name(spoken_name, "spoken name")
        rel = None if relationship is None else _name(relationship, "relationship")
        count = self._con.execute("SELECT COUNT(*) FROM person").fetchone()[0]
        if count >= PERSONS_MAX:
            raise Refused(f"the registry holds {PERSONS_MAX} people already (quarantined ones count)")
        pid = self._new_person_id()
        with self._tx() as con:
            con.execute("INSERT INTO person (person_id, display_name, spoken_name, relationship, status, created) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (pid, name, spoken, rel, "provisional" if provisional else "enrolled", self._now().isoformat()))
        return self.get(pid)

    def get(self, person_id: str) -> Person:
        row = self._con.execute("SELECT person_id, display_name, spoken_name, relationship, status, created, paused, "
                                "quarantined_at FROM person WHERE person_id = ?", (person_id,)).fetchone()
        if row is None:
            raise RegistryError(f"no person {person_id!r:.70} in the registry")
        return Person(row[0], row[1], row[2], row[3], row[4], row[5], bool(row[6]), row[7])

    def list_people(self, *, include_quarantined: bool = True) -> list[Person]:
        ids = [r[0] for r in self._con.execute("SELECT person_id FROM person ORDER BY created, rowid")]
        people = [self.get(i) for i in ids]
        return people if include_quarantined else [p for p in people if p.quarantined_at is None]

    def _active(self, person_id: str) -> Person:
        person = self.get(person_id)
        if person.quarantined_at is not None:
            raise Refused(f"{person_id} is staged for deletion; restore them first (console)")
        return person

    # ---- consent ------------------------------------------------------------------------------------------------

    def record_consent(self, person_id: str, *, face: bool, voice: bool, how_given: str, recorded_by: str,
                       channel: Channel | str, witness: str | None = None) -> Consent:
        """Record a person's consent (DEC-001): console only, the person present and saying yes themselves.
        A new row is history; withdrawing a kind deletes that kind's templates at once."""
        _console_only(channel, "recording consent")
        if not isinstance(face, bool) or not isinstance(voice, bool):
            raise RegistryError("face and voice must be True or False")
        if how_given not in HOW_GIVEN:
            raise RegistryError(f"how_given must be one of {', '.join(HOW_GIVEN)}")
        by = _name(recorded_by, "recorded by")
        wit = None if witness is None else _name(witness, "witness")
        if len(by) > CONSENT_FIELD_MAX_CHARS or (wit is not None and len(wit) > CONSENT_FIELD_MAX_CHARS):
            raise RegistryError(f"recorded by and witness are at most {CONSENT_FIELD_MAX_CHARS} characters")
        self._active(person_id)
        held = self.template_counts(person_id)
        if (held[0] and not face) or (held[1] and not voice):
            self._drop_backup()
        with self._tx() as con:
            con.execute("INSERT INTO consent (person_id, face, voice, date, how_given, recorded_by, witness) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (person_id, int(face), int(voice), self._now().isoformat(), how_given, by, wit))
            faces = 0 if face else con.execute("DELETE FROM face_template WHERE person_id = ?", (person_id,)).rowcount
            voices = 0 if voice else con.execute("DELETE FROM voice_template WHERE person_id = ?",
                                                 (person_id,)).rowcount
            if faces or voices:
                self._record_deletion(con, person_id, faces, voices, "consent_withdrawn", Channel.CONSOLE)
        current = self.consent(person_id)
        if current is None:
            raise RegistryError("the consent row was not saved")
        return current

    def consent(self, person_id: str) -> Consent | None:
        row = self._con.execute("SELECT face, voice, date, how_given, recorded_by, witness FROM consent "
                                "WHERE person_id = ? ORDER BY consent_id DESC LIMIT 1", (person_id,)).fetchone()
        return None if row is None else Consent(bool(row[0]), bool(row[1]), row[2], row[3], row[4], row[5])

    def set_personal_questions(self, person_id: str, state: str, *, channel: Channel | str,
                               next_ask_at: date | None = None) -> None:
        _console_only(channel, "setting the personal-questions permission")
        if state not in QUESTION_STATES:
            raise RegistryError(f"state must be one of {', '.join(QUESTION_STATES)}")
        self._active(person_id)
        with self._tx() as con:
            con.execute("INSERT OR REPLACE INTO personal_questions VALUES (?, ?, ?, ?)",
                        (person_id, state, self._now().isoformat(),
                         None if next_ask_at is None else next_ask_at.isoformat()))

    def personal_questions(self, person_id: str) -> tuple[str, str | None]:
        row = self._con.execute("SELECT state, next_ask_at FROM personal_questions WHERE person_id = ?",
                                (person_id,)).fetchone()
        return ("not_asked", None) if row is None else (row[0], row[1])

    # ---- templates (the consent gate) ----------------------------------------------------------------------

    def add_face_template(self, person_id: str, vector: Sequence[float], *, model_name: str, model_version: str,
                          conditions: str, source: str, captured: datetime | None = None,
                          quality: float | None = None, held_out: bool = False) -> int:
        """`quality`: 0 to 1, None if not measured. `held_out`: kept to test the matcher with, never matched against."""
        return self._add_template("face", person_id, [NewTemplate(vector, model_name, model_version, conditions,
                                                                  source, captured, quality, held_out)])[0]

    def add_face_templates(self, person_id: str, templates: Sequence[NewTemplate]) -> list[int]:
        """Several at once, all or none: one transaction and one save."""
        return self._add_template("face", person_id, templates)

    def add_voice_template(self, person_id: str, vector: Sequence[float], *, model_name: str, model_version: str,
                           conditions: str, source: str, captured: datetime | None = None,
                           quality: float | None = None, held_out: bool = False) -> int:
        return self._add_template("voice", person_id, [NewTemplate(vector, model_name, model_version, conditions,
                                                                   source, captured, quality, held_out)])[0]

    def _add_template(self, kind: str, person_id: str, templates: Sequence[NewTemplate]) -> list[int]:
        """The only write into a template table. Checks, in order: the person exists, is not staged for deletion,
        is enrolled (not provisional), has current consent for this kind, and stays within the per-person cap. Every
        template is checked before any is written."""
        if kind not in KINDS:
            raise RegistryError(f"unknown template kind {kind!r:.20}")
        person = self._active(person_id)
        if person.status != "enrolled":
            raise Refused(f"{person_id} is provisional: a provisional person holds a name only, never a template")
        consent = self.consent(person_id)
        if consent is None or not (consent.face if kind == "face" else consent.voice):
            raise ConsentRequired(f"no current {kind} consent for {person_id}; record it at the console first")
        rows = [self._row(person_id, t) for t in templates]
        table = f"{kind}_template"
        count = self._con.execute(f"SELECT COUNT(*) FROM {table} WHERE person_id = ?", (person_id,)).fetchone()[0]
        if count + len(rows) > TEMPLATES_PER_PERSON_MAX:
            raise Refused(f"{person_id} would have more than {TEMPLATES_PER_PERSON_MAX} {kind} templates "
                          f"({count} held, {len(rows)} more)")
        if not rows:
            return []
        ids: list[int] = []
        with self._tx() as con:
            for row in rows:
                cur = con.execute(f"INSERT INTO {table} (person_id, vector, dim, model_name, model_version, conditions, "
                                  "source, captured, quality, held_out) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
                if cur.lastrowid is None:
                    raise RegistryError("the template was not saved")
                ids.append(cur.lastrowid)
        return ids

    def _row(self, person_id: str, t: NewTemplate) -> tuple[str, bytes, int, str, str, str, str, str, float | None, int]:
        if not isinstance(t.held_out, bool):
            raise RegistryError("held_out must be True or False")
        quality = t.quality
        if quality is not None and (isinstance(quality, bool) or not isinstance(quality, (int, float))
                                    or not 0 <= quality <= 1):
            raise RegistryError("quality must be a number from 0 to 1, or None")
        blob, dim = _pack(t.vector)
        name, version, conditions, source = (
            _text(v, w, TEMPLATE_FIELD_MAX_CHARS) for v, w in ((t.model_name, "model name"),
            (t.model_version, "model version"), (t.conditions, "capture conditions"), (t.source, "source")))
        return (person_id, blob, dim, name, version, conditions, source, (t.captured or self._now()).isoformat(),
                quality, int(t.held_out))

    def template_info(self, person_id: str, kind: str = "face") -> list[TemplateInfo]:
        """What is recorded about each stored template of a person (never the numbers), oldest first."""
        if kind not in KINDS:
            raise RegistryError(f"unknown template kind {kind!r:.20}")
        self.get(person_id)
        rows = self._con.execute(f"SELECT template_id, model_name, model_version, conditions, source, captured, quality, "
                                 f"held_out FROM {kind}_template WHERE person_id = ? ORDER BY template_id", (person_id,))
        return [TemplateInfo(r[0], kind, r[1], r[2], r[3], r[4], r[5], r[6], bool(r[7])) for r in rows]

    def template_counts(self, person_id: str) -> tuple[int, int]:
        return (self._con.execute("SELECT COUNT(*) FROM face_template WHERE person_id = ?", (person_id,)).fetchone()[0],
                self._con.execute("SELECT COUNT(*) FROM voice_template WHERE person_id = ?", (person_id,)).fetchone()[0])

    def templates_for_matching(self, kind: str) -> list[tuple[str, tuple[float, ...]]]:
        """(person_id, vector) for every template a matcher may use: enrolled, not paused, not staged for deletion,
        with current consent for this kind, and not held out."""
        return self._usable_templates(kind, held_out=False)

    def templates_held_out(self, kind: str) -> list[tuple[str, tuple[float, ...]]]:
        """The held-out test set, under the same rules: for measuring a matcher, never for matching."""
        return self._usable_templates(kind, held_out=True)

    def templates_for_screening(self, kind: str) -> list[tuple[str, tuple[float, ...]]]:
        """Both sets, paused people included: only for refusing to enrol a face already held under another id. Never
        for matching, and a caller must not say whose template it was (docs/privacy.md "Pausing and deleting")."""
        return [t for held_out in (False, True)
                for t in self._usable_templates(kind, held_out=held_out, include_paused=True)]

    def _usable_templates(self, kind: str, *, held_out: bool,
                          include_paused: bool = False) -> list[tuple[str, tuple[float, ...]]]:
        if kind not in KINDS:
            raise RegistryError(f"unknown template kind {kind!r:.20}")
        out: list[tuple[str, tuple[float, ...]]] = []
        for p in self.list_people(include_quarantined=False):
            consent = self.consent(p.person_id)
            if (p.paused and not include_paused) or p.status != "enrolled" or consent is None or not getattr(consent, kind):
                continue
            rows = self._con.execute(f"SELECT vector, dim FROM {kind}_template WHERE person_id = ? AND held_out = ? "
                                     "ORDER BY template_id", (p.person_id, int(held_out)))
            out.extend((p.person_id, _unpack(blob, dim)) for blob, dim in rows)
        return out

    # ---- pause (DEC-004) -------------------------------------------------------------------------------------

    def pause(self, person_id: str) -> None:
        """Stop recognising this person. Anyone may ask for themselves, without proof (DEC-004)."""
        self.get(person_id)
        with self._tx() as con:
            con.execute("UPDATE person SET paused = 1, paused_at = ? WHERE person_id = ?",
                        (self._now().isoformat(), person_id))

    def resume(self, person_id: str, *, channel: Channel | str) -> None:
        _console_only(channel, "resuming recognition")
        self.get(person_id)
        with self._tx() as con:
            con.execute("UPDATE person SET paused = 0, paused_at = NULL WHERE person_id = ?", (person_id,))

    # ---- staged delete, restore, purge (DEC-003) ------------------------------------------------------------

    def stage_delete(self, person_id: str, *, channel: Channel | str) -> Person:
        """Set the person aside for deletion: hidden from matching, restorable for QUARANTINE_DAYS. Console only
        (DEC-004: delete stays at the console)."""
        _console_only(channel, "deleting a person")
        person = self.get(person_id)
        if person.quarantined_at is None:
            with self._tx() as con:
                con.execute("UPDATE person SET quarantined_at = ? WHERE person_id = ?",
                            (self._now().isoformat(), person_id))
        return self.get(person_id)

    def _days_since(self, iso: str) -> int:
        return (self._now().date() - datetime.fromisoformat(iso).date()).days

    def quarantine(self) -> list[Quarantined]:
        out = []
        for p in self.list_people():
            if p.quarantined_at is not None:
                out.append(Quarantined(p, QUARANTINE_DAYS - self._days_since(p.quarantined_at)))
        return out

    def restore(self, person_id: str, *, channel: Channel | str) -> Person:
        _console_only(channel, "restoring a person")
        person = self.get(person_id)
        if person.quarantined_at is None:
            raise RegistryError(f"{person_id} is not staged for deletion")
        if self._days_since(person.quarantined_at) > QUARANTINE_DAYS:
            raise Refused(f"{person_id} was staged more than {QUARANTINE_DAYS} days ago and can no longer be restored")
        with self._tx() as con:
            con.execute("UPDATE person SET quarantined_at = NULL WHERE person_id = ?", (person_id,))
        return self.get(person_id)

    def purge(self, person_id: str, *, channel: Channel | str) -> DeletionRecord:
        """Delete everything of this person for good. Console only; the person must be staged first."""
        _console_only(channel, "purging a person")
        person = self.get(person_id)
        if person.quarantined_at is None:
            raise Refused(f"{person_id} is not staged for deletion; stage them first (people delete)")
        return self._purge(person_id, "console_purge")

    def _purge(self, person_id: str, reason: str) -> DeletionRecord:
        self._usable()
        self._drop_backup()
        faces, voices = self.template_counts(person_id)
        id_hash = self._sealer.keyed_hash(person_id)
        if id_hash not in _read_tombstones(self.folder):
            try:
                _append_tombstone(self.folder, id_hash)
            except OSError as e:
                raise RegistryError(f"could not write the deletion record ({type(e).__name__}); nothing was purged") \
                    from None
        with self._tx() as con:
            con.execute("DELETE FROM person WHERE person_id = ?", (person_id,))  # cascades to every other table
            self._record_deletion(con, person_id, faces, voices, reason, Channel.CONSOLE)
        return self.deletion_records()[-1]

    def _drop_backup(self) -> None:
        """Delete the pre-upgrade copy (and a half-written one) before anything of a person is deleted for good: it
        would still hold them."""
        for name in (BACKUP_NAME, BACKUP_NAME + ".tmp"):
            try:
                (self.folder / name).unlink(missing_ok=True)
            except OSError as e:
                raise RegistryError(f"could not delete the old copy {name} ({type(e).__name__}), which still holds "
                                    "this person; nothing was deleted") from None

    def _record_deletion(self, con: sqlite3.Connection, person_id: str, faces: int, voices: int, reason: str,
                         channel: Channel) -> None:
        con.execute("INSERT INTO deletion_record (date, id_hash, faces, voices, reason, channel) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (self._now().isoformat(), self._sealer.keyed_hash(person_id), faces, voices, reason, channel.value))
        con.execute("DELETE FROM deletion_record WHERE seq <= (SELECT MAX(seq) FROM deletion_record) - ?",
                    (DELETION_RECORDS_MAX,))

    def deletion_records(self) -> list[DeletionRecord]:
        return [DeletionRecord(*r) for r in self._con.execute(
            "SELECT seq, date, id_hash, faces, voices, reason, channel FROM deletion_record ORDER BY seq")]

    def _expire_quarantine(self, confirm: Confirm | None) -> None:
        """Day QUARANTINE_DAYS + 1 and later: purge for good (DEC-003). If the wall date moved forward more than
        CLOCK_JUMP_MAX_DAYS since the last save, ask the console first; no answer or "no" means wait."""
        due = [q.person.person_id for q in self.quarantine() if q.days_left < 0]
        if not due:
            return
        row = self._con.execute("SELECT value FROM meta WHERE key = 'last_saved'").fetchone()
        jumped = self.date_disputed or (row is not None and self._days_since(row[0]) > CLOCK_JUMP_MAX_DAYS)
        if jumped and row is not None:
            question = (f"The date is {self._now().date().isoformat()}, more than {CLOCK_JUMP_MAX_DAYS} days after "
                        f"the registry was last saved ({row[0][:10]}). {len(due)} staged delete(s) look due for "
                        "permanent purge. Is today's date right, and may they be purged now?")
            if confirm is None or not confirm(question):
                self.clock_jump_skipped = True
                if not self.date_disputed:  # held until the console says yes; `save` stops moving last_saved
                    with self._tx() as con:
                        con.execute("INSERT INTO meta VALUES ('date_disputed', ?)", (self._now().isoformat(),))
                return
            with self._tx() as con:  # the console confirmed the date: it is normal again from here
                con.execute("DELETE FROM meta WHERE key = 'date_disputed'")
        for pid in due:
            self.purged_on_open.append(self._purge(pid, "quarantine_expired").id_hash)

    def _reapply_tombstones(self, tombstones: set[str]) -> None:
        """Purge anyone the separate deletion file says was purged: an older registry file brought back by a
        migration restore must not bring them back too (the restore merges that file, never replaces it)."""
        if not tombstones:
            return
        for p in self.list_people():
            if self._sealer.keyed_hash(p.person_id) in tombstones:
                self.purged_on_open.append(self._purge(p.person_id, "reapplied_after_restore").id_hash)


def normalise_passphrase(passphrase: str) -> str:
    """NFKC, so the same passphrase typed on another keyboard or system gives the same key."""
    return unicodedata.normalize("NFKC", passphrase)
