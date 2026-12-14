"""Card P3-01: the person registry, its encryption at rest, the consent gate, pause, staged delete, purge, the guest
rule, the network guard and the console commands. Synthetic people and random vectors only; never a real name's
biometric. Scrypt runs at a reduced cost (TEST_LOG_N) passed as a parameter; the production constant is untouched
and is the default (checked below). No test prompts: passphrases and answers are injected.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import random
import struct
from argparse import Namespace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from brain import vault
from brain.agent.tools import Channel
from brain.body.types import IDENTIFIER
from brain.identity import console, registry
from brain.identity.registry import (STORE_NAME, ConsentRequired, Refused, Registry, RegistryError)
from brain.limits import (CLOCK_JUMP_MAX_DAYS, CONSENT_FIELD_MAX_CHARS, DELETION_RECORDS_MAX, PASSPHRASE_MIN_CHARS,
                          PERSONS_MAX, QUARANTINE_DAYS, SCRYPT_LOG_N, TEMPLATE_DIM_MAX, TEMPLATE_FIELD_MAX_CHARS,
                          TEMPLATES_PER_PERSON_MAX, TOMBSTONES_MAX_BYTES)

ROOT = Path(__file__).resolve().parent.parent
BRAIN = ROOT / "brain"
TEST_LOG_N = 10  # tests only; production uses SCRYPT_LOG_N
PW = "test passphrase one"
NAME = "Zebulon Quixote"  # a synthetic person
CONSOLE = Channel.CONSOLE
APP = Channel.APP


class Clock:
    def __init__(self, start: datetime = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, days: float) -> None:
        self.now += timedelta(days=days)


def vec(seed: int, dim: int = 128) -> list[float]:
    rng = random.Random(seed)
    v = [rng.gauss(0, 1) for _ in range(dim)]
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


def make(tmp_path: Path, clock: Clock | None = None) -> Registry:
    return Registry.create(tmp_path, PW, log_n=TEST_LOG_N, now=clock or Clock())


def reopen(tmp_path: Path, clock: Clock | None = None, confirm=None) -> Registry:
    return Registry.open(tmp_path, PW, log_n=TEST_LOG_N, now=clock or Clock(), confirm=confirm)


def consented(reg: Registry, name: str = NAME, *, face: bool = True, voice: bool = True) -> str:
    pid = reg.create_person(name, channel=CONSOLE).person_id
    reg.record_consent(pid, face=face, voice=voice, how_given="said_yes_in_person", recorded_by="Test Recorder",
                       channel=CONSOLE)
    return pid


def add_face(reg: Registry, pid: str, seed: int = 1) -> int:
    return reg.add_face_template(pid, vec(seed), model_name="sface", model_version="2021dec",
                                 conditions="synthetic", source="test")


def files_under(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


# ---- create, read, list (T-P3-01-001, 002, 003) -------------------------------------------------------------------


def test_create_read_list_round_trip_through_the_encrypted_file(tmp_path):
    reg = make(tmp_path)
    p = reg.create_person(NAME, spoken_name="Zeb", relationship="friend", channel=CONSOLE)
    q = reg.create_person("Ann O'Neil-Smith", provisional=True, channel=CONSOLE)
    reg.close()
    reg = reopen(tmp_path)
    assert reg.get(p.person_id) == p
    assert [x.person_id for x in reg.list_people()] == [p.person_id, q.person_id]
    assert (p.display_name, p.spoken_name, p.relationship, p.status) == (NAME, "Zeb", "friend", "enrolled")
    assert reg.get(q.person_id).status == "provisional"
    assert IDENTIFIER.match(p.person_id) and p.person_id != q.person_id


def test_names_pass_the_person_name_gate(tmp_path):
    reg = make(tmp_path)
    for bad in ("", "x" * 41, "Robert'); DROP TABLE person;--", "a\nb", "[system]", "Jeff 2"):
        with pytest.raises(RegistryError):
            reg.create_person(bad, channel=CONSOLE)
    assert reg.list_people() == []


def test_the_registry_holds_at_most_persons_max(tmp_path):
    reg = make(tmp_path)
    letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOP"
    for i in range(PERSONS_MAX):
        reg.create_person(f"Person {letters[i]}", channel=CONSOLE)
    with pytest.raises(Refused):
        reg.create_person("One Too Many", channel=CONSOLE)


def test_a_purged_id_is_never_reused(tmp_path, monkeypatch):
    reg = make(tmp_path)
    pid = reg.create_person(NAME, channel=CONSOLE).person_id
    reg.stage_delete(pid, channel=CONSOLE)
    reg.purge(pid, channel=CONSOLE)
    tokens = iter([pid[2:], pid[2:], "0123456789abcdef"])
    monkeypatch.setattr(registry.secrets, "token_hex", lambda n: next(tokens))
    assert reg.create_person("Someone Else", channel=CONSOLE).person_id == "p_0123456789abcdef"


def test_a_provisional_person_never_holds_a_template(tmp_path):
    reg = make(tmp_path)
    pid = reg.create_person(NAME, provisional=True, channel=CONSOLE).person_id
    reg.record_consent(pid, face=True, voice=True, how_given="said_yes_in_person", recorded_by="Test Recorder",
                       channel=CONSOLE)
    with pytest.raises(Refused, match="provisional"):
        add_face(reg, pid)
    assert reg.template_counts(pid) == (0, 0)


def test_personal_questions_permission_round_trips(tmp_path):
    reg = make(tmp_path)
    pid = reg.create_person(NAME, channel=CONSOLE).person_id
    assert reg.personal_questions(pid) == ("not_asked", None)
    reg.set_personal_questions(pid, "declined", channel=CONSOLE, next_ask_at=datetime(2027, 1, 1).date())
    reg.close()
    assert reopen(tmp_path).personal_questions(pid) == ("declined", "2027-01-01")
    with pytest.raises(RegistryError):
        reopen(tmp_path).set_personal_questions(pid, "maybe", channel=CONSOLE)


# ---- consent gate (T-P3-01-010, 011) --------------------------------------------------------------------------------


def test_no_template_without_matching_consent(tmp_path):
    reg = make(tmp_path)
    pid = reg.create_person(NAME, channel=CONSOLE).person_id
    with pytest.raises(ConsentRequired):
        add_face(reg, pid)
    with pytest.raises(ConsentRequired):
        reg.add_voice_template(pid, vec(2, 192), model_name="m", model_version="1", conditions="c", source="s")
    reg.record_consent(pid, face=True, voice=False, how_given="said_yes_in_person", recorded_by="Test Recorder",
                       channel=CONSOLE)
    add_face(reg, pid)
    with pytest.raises(ConsentRequired, match="voice"):
        reg.add_voice_template(pid, vec(2, 192), model_name="m", model_version="1", conditions="c", source="s")
    assert reg.template_counts(pid) == (1, 0)


def test_consent_is_recorded_only_from_the_console(tmp_path):
    reg = make(tmp_path)
    pid = reg.create_person(NAME, channel=CONSOLE).person_id
    for channel in (APP, "app", "remote", None):
        with pytest.raises(Refused):
            reg.record_consent(pid, face=True, voice=True, how_given="said_yes_in_person",
                               recorded_by="Test Recorder", channel=channel)  # type: ignore[arg-type]
    with pytest.raises(RegistryError):
        reg.record_consent(pid, face=True, voice=True, how_given="phone_said_so", recorded_by="Test Recorder",
                           channel=CONSOLE)
    assert reg.consent(pid) is None
    assert CONSENT_FIELD_MAX_CHARS >= 40  # every PersonName (DISPLAY_NAME_MAX_CHARS) fits
    reg.record_consent(pid, face=True, voice=True, how_given="said_yes_in_person", recorded_by="R" * 40,
                       witness="W" * 40, channel=CONSOLE)


def test_the_deletion_record_keeps_at_most_deletion_records_max(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "DELETION_RECORDS_MAX", 2)
    assert DELETION_RECORDS_MAX >= 1000
    reg = make(tmp_path)
    for name in ("Person Aa", "Person Bb", "Person Cc"):
        pid = reg.create_person(name, channel=CONSOLE).person_id
        reg.stage_delete(pid, channel=CONSOLE)
        reg.purge(pid, channel=CONSOLE)
    assert [r.seq for r in reg.deletion_records()] == [2, 3]


def test_withdrawing_consent_deletes_that_kinds_templates_at_once(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    add_face(reg, pid)
    reg.add_voice_template(pid, vec(3, 192), model_name="m", model_version="1", conditions="c", source="s")
    reg.record_consent(pid, face=False, voice=True, how_given="said_yes_in_person", recorded_by="Test Recorder",
                       channel=CONSOLE)
    assert reg.template_counts(pid) == (0, 1)
    assert reg.templates_for_matching("face") == []
    assert reg.deletion_records()[-1].reason == "consent_withdrawn"


def test_only_the_registry_writes_template_tables():
    """T-P3-01-011: the one INSERT into a template table is `_add_template`."""
    hits = []
    for path in BRAIN.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "INSERT" in node.value.upper() \
                    and "_template" in node.value:
                hits.append(path.relative_to(BRAIN).as_posix())
            if isinstance(node, ast.JoinedStr) and "INSERT INTO" in ast.unparse(node) and "_template" in ast.unparse(node):
                hits.append(path.relative_to(BRAIN).as_posix())
    assert set(hits) == {"identity/registry.py"}
    src = (BRAIN / "identity" / "registry.py").read_text(encoding="utf-8")
    assert src.count("INSERT INTO {table}") == 1


def test_templates_are_checked(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    for bad in ([], [float("nan")] * 4, [float("inf")], [1e39], ["x"], [0.0] * (TEMPLATE_DIM_MAX + 1)):
        with pytest.raises(RegistryError):
            reg.add_face_template(pid, bad, model_name="m", model_version="1", conditions="c", source="s")
    with pytest.raises(RegistryError):
        reg.add_face_template(pid, vec(1), model_name="m\nx", model_version="1", conditions="c", source="s")
    with pytest.raises(RegistryError):  # TEMPLATE_FIELD_MAX_CHARS
        reg.add_face_template(pid, vec(1), model_name="m" * (TEMPLATE_FIELD_MAX_CHARS + 1), model_version="1",
                              conditions="c", source="s")
    reg.add_face_template(pid, vec(1), model_name="m" * TEMPLATE_FIELD_MAX_CHARS, model_version="1",
                          conditions="c", source="s")
    assert reg.template_counts(pid) == (1, 0)


def test_templates_per_person_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "TEMPLATES_PER_PERSON_MAX", 3)
    reg = make(tmp_path)
    pid = consented(reg)
    for i in range(3):
        add_face(reg, pid, i)
    with pytest.raises(Refused):
        add_face(reg, pid, 9)
    assert TEMPLATES_PER_PERSON_MAX >= 500  # holds the digiKam seed of one person


# ---- encryption at rest (T-P3-01-020, 023, 024, 025, 031) ---------------------------------------------------------


def test_the_file_at_rest_shows_no_names_vectors_or_database(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    v = vec(7)
    reg.add_face_template(pid, v, model_name="sface", model_version="2021dec", conditions="synthetic", source="test")
    reg.close()
    files = files_under(tmp_path)
    assert list(files) == [registry.LOCK_NAME, STORE_NAME]  # no journal, no temp file; the lock file is empty
    assert files[registry.LOCK_NAME] == b""
    blob = files[STORE_NAME]
    assert b"SQLite format 3" not in blob
    for text in (NAME, "Zebulon", pid, "Test Recorder", "sface"):
        assert text.encode("utf-8") not in blob and text.encode("utf-16-le") not in blob, text
    packed = struct.pack("<128f", *v)
    assert packed[:16] not in blob and struct.pack("<f", v[0]) + struct.pack("<f", v[1]) not in blob
    assert blob.startswith(registry.MAGIC)


def test_wrong_passphrase_or_any_changed_byte_refuses_and_leaves_the_file(tmp_path):
    make(tmp_path).close()
    path = tmp_path / STORE_NAME
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(RegistryError, match="wrong passphrase"):
        Registry.open(tmp_path, "not the passphrase", log_n=TEST_LOG_N)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    data = bytearray(path.read_bytes())
    for i in (len(registry.MAGIC) + 3, len(data) // 2, len(data) - 1):
        bad = bytearray(data)
        bad[i] ^= 0x01
        path.write_bytes(bytes(bad))
        with pytest.raises(RegistryError):
            reopen(tmp_path)
    path.write_bytes(bytes(data[:40]))
    with pytest.raises(RegistryError, match="truncated"):
        reopen(tmp_path)


def test_a_header_asking_another_key_cost_is_refused_before_scrypt(tmp_path, monkeypatch):
    make(tmp_path).close()
    path = tmp_path / STORE_NAME
    data = bytearray(path.read_bytes())
    data[len(registry.MAGIC)] = 30
    path.write_bytes(bytes(data))
    monkeypatch.setattr(vault, "derive_key", lambda *a: pytest.fail("scrypt ran"))
    with pytest.raises(RegistryError, match="key cost 30"):
        reopen(tmp_path)


def test_the_production_cost_is_the_default_and_unchanged():
    assert SCRYPT_LOG_N == 17
    for fn in (Registry.create, Registry.open, console.people, vault.Sealer.new, vault.Sealer.for_blob):
        assert inspect.signature(fn).parameters["log_n"].default == SCRYPT_LOG_N


def test_create_never_replaces_an_existing_registry_and_wants_a_long_passphrase(tmp_path):
    with pytest.raises(RegistryError):
        Registry.create(tmp_path, "x" * (PASSPHRASE_MIN_CHARS - 1), log_n=TEST_LOG_N)
    assert not (tmp_path / STORE_NAME).exists()
    make(tmp_path).close()
    with pytest.raises(RegistryError, match="already exists"):
        make(tmp_path)


def test_another_schema_version_is_refused(tmp_path):
    reg = make(tmp_path)
    reg._con.execute("UPDATE meta SET value = '99' WHERE key = 'schema_version'")
    reg.save()
    reg.close()
    with pytest.raises(RegistryError, match="schema version 99"):
        reopen(tmp_path)


def test_non_database_contents_are_refused(tmp_path):
    reg = make(tmp_path)
    reg.close()
    (tmp_path / STORE_NAME).write_bytes(reg._sealer.seal(b"not a database at all, just bytes" * 10))
    with pytest.raises(RegistryError, match="not a database"):
        reopen(tmp_path)


def test_an_oversized_store_is_refused_before_it_is_read(tmp_path, monkeypatch):
    make(tmp_path).close()
    monkeypatch.setattr(registry, "IDENTITY_STORE_MAX_BYTES", 10)
    with pytest.raises(RegistryError, match="larger than"):
        reopen(tmp_path)


# ---- matching view, pause (DEC-004) ---------------------------------------------------------------------------------


def test_pause_is_open_to_anyone_and_resume_is_console_only(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    add_face(reg, pid)
    assert [p for p, _ in reg.templates_for_matching("face")] == [pid]
    reg.pause(pid)
    assert reg.templates_for_matching("face") == [] and reg.get(pid).paused
    with pytest.raises(Refused):
        reg.resume(pid, channel=APP)
    reg.resume(pid, channel=CONSOLE)
    assert len(reg.templates_for_matching("face")) == 1


def test_matching_returns_the_stored_vectors(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    v = vec(11)
    add_face(reg, pid, 11)
    reg.close()
    [(who, got)] = reopen(tmp_path).templates_for_matching("face")
    assert who == pid and got == pytest.approx(v, abs=1e-6)


# ---- staged delete, restore, purge (DEC-003; T-P3-01-040, 042, 043, 044) --------------------------------------------


def test_staged_delete_hides_and_restore_brings_back(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    add_face(reg, pid)
    with pytest.raises(Refused):
        reg.stage_delete(pid, channel=APP)  # DEC-004: delete stays at the console
    reg.stage_delete(pid, channel=CONSOLE)
    assert reg.templates_for_matching("face") == []
    with pytest.raises(Refused):
        add_face(reg, pid, 2)
    with pytest.raises(Refused):
        reg.restore(pid, channel=APP)
    reg.restore(pid, channel=CONSOLE)
    assert len(reg.templates_for_matching("face")) == 1


def test_restore_ends_after_quarantine_days(tmp_path):
    clock = Clock()
    reg = make(tmp_path, clock)
    pid = consented(reg)
    reg.stage_delete(pid, channel=CONSOLE)
    clock.advance(QUARANTINE_DAYS)
    assert reg.quarantine()[0].days_left == 0
    clock.advance(1)
    with pytest.raises(Refused, match="no longer"):
        reg.restore(pid, channel=CONSOLE)


def test_purge_is_console_only_and_needs_a_staged_delete(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    with pytest.raises(Refused, match="not staged"):
        reg.purge(pid, channel=CONSOLE)
    reg.stage_delete(pid, channel=CONSOLE)
    with pytest.raises(Refused):
        reg.purge(pid, channel=APP)


def test_after_purge_nothing_of_the_person_remains_in_the_data_folder(tmp_path):
    """The card's acceptance test: enrol a test person, delete them, prove by search that nothing remains
    (on disk, and in the decrypted database too)."""
    data = tmp_path / "data"
    folder = data / "identity"
    reg = make(folder)
    keep = consented(reg, "Other Person")
    pid = consented(reg)
    v = vec(5)
    reg.add_face_template(pid, v, model_name="sface", model_version="2021dec", conditions="synthetic", source="test")
    add_face(reg, keep, 6)
    reg.stage_delete(pid, channel=CONSOLE)
    rec = reg.purge(pid, channel=CONSOLE)
    plain = reg._con.serialize()
    reg.close()
    for blob in [*files_under(data).values(), plain]:
        for needle in (pid.encode(), pid.encode("utf-16-le"), NAME.encode(), struct.pack("<4f", *v[:4])):
            assert needle not in blob
    assert rec.faces == 1 and rec.id_hash != pid and len(rec.id_hash) == 64
    reg = reopen(folder)
    assert [p.person_id for p in reg.list_people()] == [keep]
    with pytest.raises(RegistryError):
        reg.get(pid)
    with pytest.raises(RegistryError):
        add_face(reg, pid)


def test_purge_tools_are_not_in_the_agent_catalogue():
    names = {t["name"] for t in json.loads((BRAIN / "agent" / "tools.v0.json").read_text(encoding="utf-8"))["tools"]}
    assert not names & {"purge", "purge_person", "restore_person", "record_consent", "resume_recognition",
                        "list_quarantine"}


def test_day_31_purges_at_the_next_opening_with_a_record(tmp_path):
    clock = Clock()
    reg = make(tmp_path, clock)
    pid = consented(reg)
    add_face(reg, pid)
    reg.stage_delete(pid, channel=CONSOLE)
    reg.close()
    start = clock.now
    for day in range(CLOCK_JUMP_MAX_DAYS, QUARANTINE_DAYS, CLOCK_JUMP_MAX_DAYS):  # the laptop is used every week
        clock.now = start + timedelta(days=day)
        reopen(tmp_path, clock).close()
    clock.now = start + timedelta(days=QUARANTINE_DAYS)
    reg = reopen(tmp_path, clock)  # day 30: still there
    assert reg.purged_on_open == [] and reg.list_people()
    reg.close()
    clock.advance(1)
    reg = reopen(tmp_path, clock, confirm=lambda q: pytest.fail("no jump, no question"))
    assert reg.list_people() == [] and len(reg.purged_on_open) == 1
    assert reg.deletion_records()[-1].reason == "quarantine_expired"
    reg.close()
    assert pid.encode() not in (tmp_path / STORE_NAME).read_bytes()


def test_a_clock_jump_asks_the_console_before_purging(tmp_path):
    clock = Clock()
    reg = make(tmp_path, clock)
    pid = consented(reg)
    reg.stage_delete(pid, channel=CONSOLE)
    reg.close()
    clock.advance(QUARANTINE_DAYS + 1)  # one jump, longer than CLOCK_JUMP_MAX_DAYS
    asked: list[str] = []
    reg = reopen(tmp_path, clock, confirm=lambda q: asked.append(q) is not None)  # answers no
    assert len(asked) == 1 and "date" in asked[0] and reg.clock_jump_skipped and reg.get(pid)
    reg.close()
    reg = reopen(tmp_path, clock)  # no console answer: still waits (and this opening saved nothing)
    assert reg.get(pid)
    reg.close()
    reg = reopen(tmp_path, clock, confirm=lambda q: True)
    assert reg.list_people() == []


# ---- guest rule (T-P3-01-050) ---------------------------------------------------------------------------------------


def test_no_api_path_writes_an_unknown_persons_embedding(tmp_path):
    for name, fn in inspect.getmembers(Registry, inspect.isfunction):
        params = inspect.signature(fn).parameters
        if "vector" in params:
            assert "person_id" in params, name
    reg = make(tmp_path)
    consented(reg)
    reg.close()
    before = files_under(tmp_path)
    reg = reopen(tmp_path)
    rows = len(reg.list_people())
    stranger = vec(99)
    for pid in ("p_0000000000000000", "unknown", "", "guest"):
        with pytest.raises(RegistryError):
            reg.add_face_template(pid, stranger, model_name="m", model_version="1", conditions="c", source="s")
    assert len(reg.list_people()) == rows
    reg.close()
    assert files_under(tmp_path) == before  # opening and failing wrote nothing


# ---- network guard (step 8; T-P3-01-060) ----------------------------------------------------------------------------

DOWNLOADERS = {"huggingface_hub", "torch", "speechbrain", "modelscope", "gdown", "pooch", "wget"}


def _top_imports(source: str) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.add(node.module.split(".")[0])
    return out


def identity_network_problems(root: Path) -> list[str]:
    from test_egress import NETWORK_MODULES, PROCESS_MODULES, lint

    bad = lint(root, {})
    for path in sorted(root.rglob("*.py")):
        found = _top_imports(path.read_text(encoding="utf-8-sig")) & (DOWNLOADERS | NETWORK_MODULES | PROCESS_MODULES)
        bad += [f"{path.relative_to(root).as_posix()}: imports {m}" for m in sorted(found)]
    return sorted(set(bad))


def test_the_identity_package_and_the_vault_import_no_network_client(tmp_path):
    assert identity_network_problems(BRAIN / "identity") == []
    (tmp_path / "vault.py").write_text((BRAIN / "vault.py").read_text(encoding="utf-8"), encoding="utf-8")
    assert identity_network_problems(tmp_path) == []


@pytest.mark.parametrize("source", ["import requests\n", "from huggingface_hub import hf_hub_download\n",
                                    "import urllib.request\n", "import torch.hub\n", "import socket\n"])
def test_the_network_guard_catches_a_new_client(tmp_path, source):
    (tmp_path / "x.py").write_text(source, encoding="utf-8")
    assert identity_network_problems(tmp_path)


# ---- console commands -------------------------------------------------------------------------------------------


def run(folder: Path, action: str, *, secrets=(PW,), answers=(), **kw) -> tuple[int, str]:
    import contextlib
    import io

    s, a = iter(secrets), iter(answers)
    args = Namespace(action=action, **kw)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = console.people(args, folder, ask_secret=lambda _p: next(s), ask=lambda _p: next(a), log_n=TEST_LOG_N)
    return code, out.getvalue()


def test_console_flow_from_empty_to_purged(tmp_path):
    code, out = run(tmp_path, "list", secrets=(PW, "different one!"))
    assert code == 2 and "differ" in out and not (tmp_path / STORE_NAME).exists()
    code, out = run(tmp_path, "list", secrets=("short", "short"))
    assert code == 2 and not (tmp_path / STORE_NAME).exists()
    code, out = run(tmp_path, "add", secrets=(PW, PW), name=NAME, spoken=None, relationship="friend",
                    provisional=False)
    assert code == 0 and "made a new" in out
    pid = out.split("added ")[1].split()[0]
    cons = dict(person_id=pid, face="yes", voice="no", recorded_by="Test Recorder", witness=None, written=False)
    code, out = run(tmp_path, "consent", answers=("no",), **cons)
    assert code == 2 and "not recorded" in out
    code, out = run(tmp_path, "consent", answers=("yes",), **cons)
    assert code == 0
    code, out = run(tmp_path, "list")
    assert code == 0 and pid in out and "consent face yes, voice no" in out
    assert run(tmp_path, "pause", person_id=pid)[0] == 0
    assert run(tmp_path, "resume", person_id=pid)[0] == 0
    assert run(tmp_path, "delete", person_id=pid)[0] == 0
    code, out = run(tmp_path, "quarantine")
    assert f"{QUARANTINE_DAYS} days left" in out
    assert run(tmp_path, "restore", person_id=pid)[0] == 0
    assert run(tmp_path, "delete", person_id=pid)[0] == 0
    code, out = run(tmp_path, "purge", person_id=pid, answers=("wrong",))
    assert code == 2 and "not purged" in out
    code, out = run(tmp_path, "purge", person_id=pid, answers=(pid,))
    assert code == 0 and "purged" in out
    code, out = run(tmp_path, "list")
    assert "0 people" in out and pid not in out
    code, out = run(tmp_path, "list", secrets=("wrong passphrase!",))
    assert code == 2 and "wrong passphrase" in out


def test_the_people_command_is_wired_into_the_brain():
    from brain.__main__ import build_parser
    from brain.config import load_config

    args = build_parser(load_config()).parse_args(["people", "pause", "p_0123456789abcdef"])
    assert (args.cmd, args.action, args.person_id) == ("people", "pause", "p_0123456789abcdef")


# ---- documents (steps 1, 9, 10; T-P3-01-080) ------------------------------------------------------------------------


def test_privacy_licence_and_consent_documents_exist_and_are_dated():
    privacy = (ROOT / "docs" / "privacy.md").read_text(encoding="utf-8")
    licences = (ROOT / "docs" / "licences.md").read_text(encoding="utf-8")
    for needle in ("Arizona", "not legal advice", "Consent script", "withdraw", "2026", "people delete"):
        assert needle in privacy, needle
    for needle in ("YuNet", "MIT", "SFace", "Apache", "OpenCV", "not re-read", "2026"):
        assert needle in licences, needle
    from brain.vision import facemodel

    for digest in ("8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"):
        assert digest in licences and digest in Path(facemodel.__file__).read_text(encoding="utf-8")


# ---- review fixes (13 Dec 2026) --------------------------------------------------------------------------------------


def test_a_disputed_date_survives_later_saves_until_the_console_says_yes(tmp_path):
    """The reviewer's case: staged, +40 days, "no", then a pause of someone else saves; the next opening must still
    ask, not purge silently."""
    clock = Clock()
    reg = make(tmp_path, clock)
    pid = consented(reg)
    other = consented(reg, "Other Person")
    reg.stage_delete(pid, channel=CONSOLE)
    reg.close()
    clock.advance(40)
    asked: list[str] = []
    reg = reopen(tmp_path, clock, confirm=lambda q: asked.append(q) is not None)  # "no"
    assert reg.date_disputed and reg.get(pid)
    reg.pause(other)  # any save, from any channel
    reg.close()
    clock.advance(1)
    reg = reopen(tmp_path, clock, confirm=lambda q: asked.append(q) is not None)
    assert len(asked) == 2 and reg.get(pid) and reg.purged_on_open == []
    reg.close()
    reg = reopen(tmp_path, clock, confirm=lambda q: True)
    assert [p.person_id for p in reg.list_people()] == [other] and not reg.date_disputed
    reg.close()


def test_a_second_opener_is_refused_while_the_registry_is_open(tmp_path):
    reg = make(tmp_path)
    with pytest.raises(RegistryError, match="open in another command"):
        reopen(tmp_path)
    reg.close()
    reopen(tmp_path).close()  # released on close
    with pytest.raises(RegistryError):
        Registry.open(tmp_path, "not the passphrase", log_n=TEST_LOG_N)
    reopen(tmp_path).close()  # a failed open released it too


def test_a_file_changed_on_disk_since_opening_is_never_overwritten(tmp_path):
    reg = make(tmp_path)
    pid = consented(reg)
    path = tmp_path / STORE_NAME
    newer = path.read_bytes() + b""  # stand in for another writer: same bytes, then changed
    data = bytearray(newer)
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    with pytest.raises(RegistryError, match="changed on disk"):
        reg.pause(pid)
    assert path.read_bytes() == bytes(data)
    with pytest.raises(RegistryError, match="failed save"):
        reg.pause(pid)  # unusable from here
    reg.close()


def test_a_failed_save_raises_one_plain_error_and_stops_the_registry(tmp_path, monkeypatch):
    reg = make(tmp_path)
    pid = consented(reg)
    before = (tmp_path / STORE_NAME).read_bytes()

    def refuse(path, blob):
        raise PermissionError("denied")

    monkeypatch.setattr(registry, "_write_store", refuse)
    with pytest.raises(RegistryError, match="PermissionError"):
        reg.pause(pid)
    with pytest.raises(RegistryError, match="failed save"):
        reg.create_person("Someone Else", channel=CONSOLE)
    reg.close()
    monkeypatch.undo()
    assert (tmp_path / STORE_NAME).read_bytes() == before
    reg = reopen(tmp_path)
    assert not reg.get(pid).paused  # memory never wins over disk
    reg.close()


def test_the_console_reports_a_failed_save_in_one_line(tmp_path, monkeypatch):
    run(tmp_path, "add", secrets=(PW, PW), name=NAME, spoken=None, relationship=None, provisional=False)
    monkeypatch.setattr(registry, "_write_store", lambda *a: (_ for _ in ()).throw(PermissionError("denied")))
    code, out = run(tmp_path, "add", name="Other Person", spoken=None, relationship=None, provisional=False)
    assert code == 2 and out.count("\n") == 1 and "could not save" in out


def test_a_restored_older_registry_does_not_bring_a_purged_person_back(tmp_path):
    """T-P3-01-049 at registry level, then through tools/migrate.py."""
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import migrate

    root = tmp_path / "root"
    folder = root / "data" / "identity"
    reg = make(folder)
    pid = consented(reg)
    add_face(reg, pid)
    reg.close()
    old_vault = (folder / STORE_NAME).read_bytes()
    archive = tmp_path / "old.eamig"
    migrate.export_data(root, archive, "migration passphrase")
    reg = reopen(folder)
    reg.stage_delete(pid, channel=CONSOLE)
    reg.purge(pid, channel=CONSOLE)
    reg.close()
    tombstones = (folder / registry.TOMBSTONES_NAME).read_text(encoding="ascii")
    assert pid not in tombstones and NAME not in tombstones
    # 1. the old vault put back by hand
    (folder / STORE_NAME).write_bytes(old_vault)
    reg = reopen(folder)
    assert reg.list_people() == [] and len(reg.purged_on_open) == 1
    assert reg.deletion_records()[-1].reason == "reapplied_after_restore"
    reg.close()
    # 2. the old archive restored over the folder with --force: the tombstones are merged, not replaced
    migrate.restore_data(archive, root, "migration passphrase", force=True)
    assert (folder / registry.TOMBSTONES_NAME).read_text(encoding="ascii") == tombstones
    assert (folder / STORE_NAME).read_bytes() == old_vault
    reg = reopen(folder)
    assert reg.list_people() == []
    reg.close()
    assert pid.encode() not in b"".join(files_under(root / "data").values())


def test_adding_people_and_personal_questions_are_console_only(tmp_path):
    reg = make(tmp_path)
    with pytest.raises(Refused):
        reg.create_person(NAME, channel=APP)
    pid = reg.create_person(NAME, channel=CONSOLE).person_id
    with pytest.raises(Refused):
        reg.set_personal_questions(pid, "granted", channel=APP)
    assert reg.personal_questions(pid) == ("not_asked", None) and len(reg.list_people()) == 1


def test_the_passphrase_is_nfkc_normalised(tmp_path):
    composed, decomposed = "caf\u00e9 passphrase!", "cafe\u0301 passphrase!"
    Registry.create(tmp_path, composed, log_n=TEST_LOG_N).close()
    Registry.open(tmp_path, decomposed, log_n=TEST_LOG_N).close()


def test_the_console_refuses_without_a_terminal(tmp_path, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    code = console.people(Namespace(action="list"), tmp_path)
    assert code == 2 and not (tmp_path / STORE_NAME).exists()


def test_an_oversized_tombstone_file_is_refused(tmp_path, monkeypatch):
    make(tmp_path).close()
    (tmp_path / registry.TOMBSTONES_NAME).write_text("a" * 64 + "\n", encoding="ascii")
    monkeypatch.setattr(registry, "TOMBSTONES_MAX_BYTES", 10)
    with pytest.raises(RegistryError, match="at most 10 bytes"):
        reopen(tmp_path)
    assert TOMBSTONES_MAX_BYTES >= 65 * 10_000  # DELETION_RECORDS_MAX lines fit
