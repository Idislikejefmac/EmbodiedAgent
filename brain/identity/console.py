"""`python -m brain people ...`: the person registry from the laptop console only (card P3-01; docs/privacy.md).

    people list                               everyone, with consent, template counts, paused and staged state
    people add NAME [--spoken NAME] [--relationship WORD] [--provisional]
    people consent ID --face yes|no --voice yes|no --recorded-by NAME [--witness NAME] [--written]
    people pause ID | resume ID
    people delete ID                          staged delete: hidden from matching, restorable for QUARANTINE_DAYS
    people restore ID
    people quarantine                         what is staged, and the days left
    people purge ID                           for good; asks you to type the id again

The passphrase is read with getpass at this console (DEC-022): asked twice when the registry is first made, once
after; never stored, never echoed, never taken from the body. Consent asks you to confirm the person is here and said
yes themselves (DEC-001). Every function takes its prompts as arguments so tests never prompt.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable
from pathlib import Path

from ..agent.tools import Channel
from ..limits import PASSPHRASE_MIN_CHARS, QUARANTINE_DAYS, SCRYPT_LOG_N
from .registry import BACKUP_NAME, Registry, RegistryError, normalise_passphrase

EXIT_OK = 0
EXIT_REFUSED = 2
Ask = Callable[[str], str]


def add_parser(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    pp = sub.add_parser("people", help="the person registry (console only): list, add, consent, pause, resume, "
                                       "delete, restore, quarantine, purge")
    ps = pp.add_subparsers(dest="action", required=True)
    ps.add_parser("list", help="everyone, with consent, templates, paused and staged state")
    a = ps.add_parser("add", help="add a person (enrolled unless --provisional)")
    a.add_argument("name")
    a.add_argument("--spoken", default=None, help="the name as it is said, if different")
    a.add_argument("--relationship", default=None, help="for example wife, son, friend")
    a.add_argument("--provisional", action="store_true", help="a name only: never holds a face or voice template")
    c = ps.add_parser("consent", help="record (or withdraw) consent; the person must be here and say yes themselves")
    c.add_argument("person_id")
    c.add_argument("--face", choices=("yes", "no"), required=True)
    c.add_argument("--voice", choices=("yes", "no"), required=True)
    c.add_argument("--recorded-by", required=True, help="who is typing this (you)")
    c.add_argument("--witness", default=None, help="anyone else present")
    c.add_argument("--written", action="store_true", help="they wrote their yes rather than said it")
    for name, text in (("pause", "stop recognising this person (anyone may ask for themselves)"),
                       ("resume", "recognise this person again"),
                       ("delete", f"staged delete: hidden from matching, restorable for {QUARANTINE_DAYS} days"),
                       ("restore", "bring back a staged delete"),
                       ("purge", "delete a staged person for good (asks you to type the id again)")):
        ps.add_parser(name, help=text).add_argument("person_id")
    ps.add_parser("quarantine", help="staged deletes and the days left to restore them")


def read_passphrase(folder: Path, ask_secret: Ask) -> str | None:
    """The passphrase: twice for a new registry (and at least PASSPHRASE_MIN_CHARS), once for an existing one."""
    if Registry.exists(folder):
        return ask_secret("Registry passphrase: ")
    print(f"No person registry yet in {folder}. Choose a passphrase of at least {PASSPHRASE_MIN_CHARS} characters.")
    print("It is never stored: if it is lost, the registry cannot be opened and people must be enrolled again.")
    first = ask_secret("New registry passphrase: ")
    if len(normalise_passphrase(first)) < PASSPHRASE_MIN_CHARS:
        print(f"people: the passphrase must be at least {PASSPHRASE_MIN_CHARS} characters; nothing was made")
        return None
    if ask_secret("Again: ") != first:
        print("people: the two passphrases differ; nothing was made")
        return None
    return first


def _yes(answer: str) -> bool:
    return answer.strip().lower() in ("y", "yes")


def _line(reg: Registry, pid: str) -> str:
    p = reg.get(pid)
    consent = reg.consent(pid)
    faces, voices = reg.template_counts(pid)
    flags = [p.status] + (["paused"] if p.paused else []) + (["STAGED FOR DELETE"] if p.quarantined_at else [])
    said = "no consent" if consent is None else \
        f"consent face {'yes' if consent.face else 'no'}, voice {'yes' if consent.voice else 'no'} ({consent.date[:10]})"
    extra = f", {p.relationship}" if p.relationship else ""
    return f"{p.person_id}  {p.display_name}{extra}  [{', '.join(flags)}]  {said}; templates: {faces} face, {voices} voice"


def people(args: argparse.Namespace, folder: Path, *, ask_secret: Ask = getpass.getpass, ask: Ask = input,
           log_n: int = SCRYPT_LOG_N) -> int:
    """Run one `people` action against the registry in `folder`. `log_n` is lowered only by tests."""
    if ask_secret is getpass.getpass and not sys.stdin.isatty():
        print("people: this needs the laptop's console (a terminal) to read the passphrase without echoing it; "
              "nothing was done")
        return EXIT_REFUSED
    passphrase = read_passphrase(folder, ask_secret)
    if passphrase is None:
        return EXIT_REFUSED
    try:
        if Registry.exists(folder):
            reg = Registry.open(folder, passphrase, log_n=log_n, confirm=lambda q: _yes(ask(q + " [yes/no] ")))
        else:
            reg = Registry.create(folder, passphrase, log_n=log_n)
            print(f"people: made a new, empty registry in {folder}")
        with reg:
            if reg.upgraded_from is not None:
                print(f"people: the registry's layout was upgraded from version {reg.upgraded_from}")
                if (folder / BACKUP_NAME).exists():
                    print(f"people: the file as it was is kept as {BACKUP_NAME}; it is deleted when someone is purged or "
                          "withdraws consent")
            if reg.purged_on_open:
                print(f"people: purged {len(reg.purged_on_open)} staged delete(s) older than {QUARANTINE_DAYS} days")
            if reg.clock_jump_skipped:
                print("people: staged deletes that look due were NOT purged (the date jumped); they wait")
            return _action(args, reg, ask)
    except RegistryError as e:
        print(f"people: {e}")
        return EXIT_REFUSED
    except OSError as e:
        print(f"people: could not use {folder} ({type(e).__name__}); nothing was changed")
        return EXIT_REFUSED


def _action(args: argparse.Namespace, reg: Registry, ask: Ask) -> int:
    act = args.action
    if act == "list":
        people_ = reg.list_people()
        for p in people_:
            print(_line(reg, p.person_id))
        print(f"{len(people_)} people")
        return EXIT_OK
    if act == "add":
        p = reg.create_person(args.name, channel=Channel.CONSOLE, spoken_name=args.spoken,
                              relationship=args.relationship, provisional=args.provisional)
        print(f"added {p.person_id} ({p.display_name}, {p.status}); record consent before any template")
        return EXIT_OK
    if act == "quarantine":
        staged = reg.quarantine()
        for q in staged:
            when = f"{q.days_left} days left to restore" if q.days_left >= 0 else "due for purge"
            print(f"{q.person.person_id}  {q.person.display_name}  staged {q.person.quarantined_at[:10] if q.person.quarantined_at else ''}; {when}")
        print(f"{len(staged)} staged")
        return EXIT_OK
    pid = args.person_id
    if act == "consent":
        p = reg.get(pid)
        if not _yes(ask(f"Is {p.display_name} here with you now, and did they say yes themselves, freely? [yes/no] ")):
            print("people: consent not recorded (the person must be present and give their own yes)")
            return EXIT_REFUSED
        c = reg.record_consent(pid, face=args.face == "yes", voice=args.voice == "yes",
                               how_given="wrote_yes_in_person" if args.written else "said_yes_in_person",
                               recorded_by=args.recorded_by, witness=args.witness, channel=Channel.CONSOLE)
        print(f"consent recorded for {pid}: face {'yes' if c.face else 'no'}, voice {'yes' if c.voice else 'no'}")
        return EXIT_OK
    if act == "pause":
        reg.pause(pid)
        print(f"{pid}: recognition paused")
    elif act == "resume":
        reg.resume(pid, channel=Channel.CONSOLE)
        print(f"{pid}: recognition resumed")
    elif act == "delete":
        reg.stage_delete(pid, channel=Channel.CONSOLE)
        print(f"{pid}: staged for deletion; restorable for {QUARANTINE_DAYS} days (people restore {pid}), purged "
              "for good after that")
    elif act == "restore":
        reg.restore(pid, channel=Channel.CONSOLE)
        print(f"{pid}: restored")
    elif act == "purge":
        reg.get(pid)
        if ask(f"Purge {pid} for good? This cannot be undone. Type the id again: ").strip() != pid:
            print("people: not purged")
            return EXIT_REFUSED
        rec = reg.purge(pid, channel=Channel.CONSOLE)
        print(f"{pid}: purged ({rec.faces} face and {rec.voices} voice templates); the record keeps a keyed hash only")
    return EXIT_OK
