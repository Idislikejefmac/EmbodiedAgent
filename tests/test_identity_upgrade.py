"""The 23 Dec forward audit, N2: an older registry layout is upgraded, keeping everyone, and templates say how good
they are and whether they are held out for testing. The version 1 layout is frozen in tests/fakes/registry_v1.sql.
Synthetic people and random vectors in tmp_path only."""

from __future__ import annotations

import hashlib
import sqlite3
from argparse import Namespace
from datetime import timedelta
from pathlib import Path

import pytest

from brain.identity import console, registry, schema
from brain.identity.registry import BACKUP_NAME, STORE_NAME, Registry, RegistryError
from brain.limits import QUARANTINE_DAYS
from tests.test_identity_registry import (CONSOLE, NAME, PW, TEST_LOG_N, Clock, add_face, consented, make, reopen, vec)

V1 = (Path(__file__).parent / "fakes" / "registry_v1.sql").read_text(encoding="utf-8")
OLD_COLUMNS = {t: "template_id, person_id, vector, dim, model_name, model_version, conditions, source, captured"
               for t in ("face_template", "voice_template")}


def tables(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                      "ORDER BY name")]


def v1_file(folder: Path, clock: Clock, *, staged: bool = False) -> tuple[str, bytes]:
    """A version 1 registry file with one consented person, a face and a voice. Returns the person id and the bytes."""
    reg = make(folder, clock)
    pid = consented(reg)
    add_face(reg, pid)
    reg.add_voice_template(pid, vec(2, 192), model_name="ecapa", model_version="1", conditions="synthetic", source="test")
    if staged:
        reg.stage_delete(pid, channel=CONSOLE)
    old = sqlite3.connect(":memory:")
    old.executescript(V1)
    for t in tables(old):
        cols = OLD_COLUMNS.get(t, "*")
        for row in reg._con.execute(f"SELECT {cols} FROM {t}"):
            old.execute(f"INSERT INTO {t} VALUES ({', '.join('?' * len(row))})", row)
    old.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
    old.commit()
    blob = reg._sealer.seal(old.serialize())
    reg.close()
    (folder / STORE_NAME).write_bytes(blob)
    return pid, blob


def layout(con: sqlite3.Connection) -> dict[str, list]:
    return {t: con.execute(f"PRAGMA table_info({t})").fetchall() for t in tables(con)}


def test_a_version_1_registry_is_upgraded_and_keeps_everyone(tmp_path):
    clock = Clock()
    pid, blob = v1_file(tmp_path, clock)
    reg = reopen(tmp_path, clock)
    assert reg.upgraded_from == 1 and reg.get(pid).display_name == NAME and reg.consent(pid).face
    assert reg.template_counts(pid) == (1, 1)
    assert reg.templates_for_matching("face")[0][0] == pid and reg.templates_held_out("face") == []
    assert (tmp_path / BACKUP_NAME).read_bytes() == blob  # the old file, still encrypted, byte for byte
    fresh = make(tmp_path / "new")
    assert layout(reg._con) == layout(fresh._con)
    assert reg._con.execute("SELECT quality, held_out FROM face_template").fetchall() == [(None, 0)]
    reg.close()
    fresh.close()
    again = reopen(tmp_path, clock)  # saved: upgraded once only
    assert again.upgraded_from is None and again.template_counts(pid) == (1, 1)
    again.close()


def test_every_version_has_its_upgrade():
    assert len(schema.UPGRADES) == schema.SCHEMA_VERSION - 1


@pytest.mark.parametrize("version", ["3", "0", "-1", "1.0", "", "one", "٢", None])
def test_a_newer_or_unreadable_version_is_refused_and_left_alone(tmp_path, version):
    clock = Clock()
    reg = make(tmp_path, clock)
    if version is None:
        reg._con.execute("DELETE FROM meta WHERE key = 'schema_version'")
    else:
        reg._con.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (version,))
    reg.save()
    reg.close()
    before = (tmp_path / STORE_NAME).read_bytes()
    with pytest.raises(RegistryError, match="schema version"):
        reopen(tmp_path, clock)
    assert (tmp_path / STORE_NAME).read_bytes() == before and not (tmp_path / BACKUP_NAME).exists()


def test_a_step_that_fails_changes_nothing(tmp_path, monkeypatch):
    clock = Clock()
    pid, blob = v1_file(tmp_path, clock)
    with monkeypatch.context() as m:
        m.setattr(registry, "UPGRADES", ((*schema.UPGRADES[0], "ALTER TABLE nowhere ADD COLUMN x"),))
        with pytest.raises(RegistryError, match="could not be upgraded.*not changed"):
            reopen(tmp_path, clock)
    assert (tmp_path / STORE_NAME).read_bytes() == blob and not (tmp_path / BACKUP_NAME).exists()
    reg = reopen(tmp_path, clock)
    assert reg.upgraded_from == 1 and reg.get(pid)
    reg.close()


@pytest.mark.parametrize("failing", [BACKUP_NAME, STORE_NAME])
def test_a_disk_that_fails_keeps_the_old_file_and_the_next_opening_tries_again(tmp_path, monkeypatch, failing):
    clock = Clock()
    pid, blob = v1_file(tmp_path, clock)
    real = registry._write_store

    def write(path, data):
        if path.name == failing:
            raise OSError("disk full")
        real(path, data)

    with monkeypatch.context() as m:
        m.setattr(registry, "_write_store", write)
        with pytest.raises(RegistryError):
            reopen(tmp_path, clock)
    assert (tmp_path / STORE_NAME).read_bytes() == blob
    reg = reopen(tmp_path, clock)
    assert reg.upgraded_from == 1 and reg.get(pid) and (tmp_path / BACKUP_NAME).read_bytes() == blob
    reg.close()


def test_a_wrong_passphrase_makes_no_copy(tmp_path):
    clock = Clock()
    _, blob = v1_file(tmp_path, clock)
    with pytest.raises(RegistryError):
        Registry.open(tmp_path, "not the passphrase", log_n=TEST_LOG_N, now=clock)
    assert (tmp_path / STORE_NAME).read_bytes() == blob and not (tmp_path / BACKUP_NAME).exists()


def test_the_upgrade_does_not_hide_a_clock_jump(tmp_path):
    clock = Clock()
    pid, _ = v1_file(tmp_path, clock, staged=True)
    clock.now += timedelta(days=QUARANTINE_DAYS + 1)
    reg = reopen(tmp_path, clock)  # nobody to ask: the due purge waits, the new layout is saved all the same
    assert reg.clock_jump_skipped and reg.get(pid) and reg.upgraded_from == 1
    reg.close()
    asked = []
    reg = reopen(tmp_path, clock, confirm=lambda q: asked.append(q) is not None)
    assert reg.upgraded_from is None and len(asked) == 1 and reg.get(pid)
    reg.close()
    reg = reopen(tmp_path, clock, confirm=lambda q: True)
    assert reg.list_people() == [] and not (tmp_path / BACKUP_NAME).exists()  # purged: the old copy went too
    reg.close()


@pytest.mark.parametrize("how", ["purge", "withdraw"])
def test_deleting_a_person_for_good_deletes_the_old_copy_first(tmp_path, monkeypatch, how):
    clock = Clock()
    pid, _ = v1_file(tmp_path, clock)
    reg = reopen(tmp_path, clock)
    (tmp_path / (BACKUP_NAME + ".tmp")).write_bytes(b"half")
    if how == "purge":
        reg.stage_delete(pid, channel=CONSOLE)
    assert (tmp_path / BACKUP_NAME).exists()

    def delete():
        if how == "purge":
            reg.purge(pid, channel=CONSOLE)
        else:
            reg.record_consent(pid, face=False, voice=True, how_given="said_yes_in_person", recorded_by="T",
                               channel=CONSOLE)

    real = Path.unlink
    with monkeypatch.context() as m:
        def stuck(self, missing_ok=False):
            if self.name == BACKUP_NAME:
                raise PermissionError("in use")
            real(self, missing_ok=missing_ok)

        m.setattr(Path, "unlink", stuck)
        with pytest.raises(RegistryError, match="nothing was deleted"):
            delete()
    assert reg.template_counts(pid) == (1, 1)
    delete()
    assert not list(tmp_path.glob(BACKUP_NAME + "*"))
    reg.close()


def test_the_console_says_a_registry_was_upgraded(tmp_path, capsys):
    v1_file(tmp_path, Clock())
    args = Namespace(action="list")
    assert console.people(args, tmp_path, ask_secret=lambda _: PW, ask=lambda _: "no", log_n=TEST_LOG_N) == 0
    said = capsys.readouterr().out
    assert "upgraded from version 1" in said and BACKUP_NAME in said


# ---- quality and held_out -------------------------------------------------------------------------------------------


def test_a_held_out_template_is_kept_for_testing_and_never_matched(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)

    def add(seed, **kw):
        return reg.add_face_template(pid, vec(seed), model_name="sface", model_version="1", conditions="c", source="s", **kw)

    add(1, quality=0.75)
    add(2, quality=1, held_out=True)
    reg.close()
    reg = reopen(tmp_path)
    assert len(reg.templates_for_matching("face")) == 1 and len(reg.templates_held_out("face")) == 1
    assert reg.templates_for_matching("face") != reg.templates_held_out("face")
    assert reg.template_counts(pid) == (2, 0)
    assert reg._con.execute("SELECT quality, held_out FROM face_template ORDER BY template_id").fetchall() == [
        (0.75, 0), (1.0, 1)]
    reg.pause(pid)
    assert reg.templates_held_out("face") == []  # a pause stops testing with them too
    with pytest.raises(RegistryError):
        reg.templates_held_out("gait")
    reg.close()


@pytest.mark.parametrize("bad", [{"quality": -0.1}, {"quality": 1.1}, {"quality": float("nan")}, {"quality": True},
                                 {"quality": "0.5"}, {"held_out": 1}, {"held_out": None}])
def test_odd_quality_and_held_out_values_are_refused(tmp_path, bad):
    reg = make(tmp_path)
    pid = consented(reg)
    with pytest.raises(RegistryError):
        reg.add_face_template(pid, vec(1), model_name="m", model_version="1", conditions="c", source="s", **bad)
    assert reg.template_counts(pid) == (0, 0)
    reg.close()


def test_the_frozen_version_1_layout_is_never_edited():
    assert hashlib.sha256(V1.replace("\r\n", "\n").encode()).hexdigest() == "ac34b2a56453d84e54dbf4df7de36370f061e15daf3909dd80aa03bb716df7b6"
