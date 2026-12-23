"""`python -m brain enrol ...`: face enrolment at the laptop console only (card P3-03; docs/faces.md "Enrolment").

    enrol seed PERSON_ID [--seed-name NAME]    from the digiKam vectors in data/faces/digikam_seed/ (no photograph)
    enrol live PERSON_ID [--stills N] [--light TEXT] [--body KIND] [--wait S]
    enrol list [PERSON_ID] [--all]             dates, source, model version and quality; never a vector

Rules (Jeff, 6 and 13 Dec 2026): numbers only, no photograph is written or kept; consent is recorded only with
`people consent`, and this command checks it before it reads a seed file or asks the body for a still. Anything refused
(wrong passphrase, no consent, too few good vectors, a failed run) writes no template. No agent tool does this, no model
is called, and no event is emitted by this module, so no name reaches the log files.

The choosing rules (thresholds in brain/limits.py, "face enrolment"):
- a person's own reference is the component-wise median of their vectors, made unit length;
- "possibly the other person": the cosine to another person's median is FACE_MATCH_COSINE_MIN or more, however well the
  vector fits the own reference (stills from one sitting always fit each other); in a seed also when it is within
  ENROL_CROSS_MARGIN of the cosine to the own reference, or above it;
- the whole run or seed is refused when its median cosine to another person's reference is FACE_MATCH_COSINE_MIN or
  more: that face is already enrolled under another id. Paused people count here (docs/privacy.md "Pausing");
- "outlier": the cosine to the own reference is under the floor;
- the spread: spherical k-means into ENROL_SEED_KEEP_MAX clusters, one vector (nearest the centre) from each.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from .. import obs
from ..agent.tools import Channel
from ..body import BODY_KINDS, Body, BodyError, Capability, create_body
from ..config import Config
from ..limits import (BODY_CHECK_WAIT_DEFAULT_S, BODY_CHECK_WAIT_MAX_S, ENROL_CROSS_MARGIN, ENROL_DUPLICATE_COSINE,
                      ENROL_HELD_OUT_MAX, ENROL_HELD_OUT_SHARE, ENROL_LIVE_KEEP_MIN, ENROL_LIVE_STILLS_DEFAULT,
                      ENROL_LIVE_STILLS_MAX, ENROL_LIVE_STILLS_MIN, ENROL_LIVE_TRIES_PER_POSE,
                      ENROL_MAX_EDGE_PX, ENROL_NOTE_MAX_CHARS, ENROL_OUTLIER_COSINE_MIN, ENROL_PROMPT_SETTLE_S, ENROL_REASON_MAX_CHARS, ENROL_RETRY_S,
                      ENROL_SEED_KEEP_MAX, ENROL_SEED_KEEP_MIN, ENROL_SEED_MODEL_PART_MAX_CHARS,
                      ENROL_SPREAD_ROUNDS, ENROL_STALE_DAYS, FACE_MATCH_COSINE_MIN, SCRYPT_LOG_N)
from ..vision import facecheck
from ..vision.facemodel import RECOGNIZER_FILE
from ..vision.faceservice import OK, FaceService, FaceServiceError
from ..vision.opencvface import decode_image, load_service
from .console import read_passphrase
from .registry import ConsentRequired, NewTemplate, Person, Refused, Registry, RegistryError

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
SEED_SOURCE = "digikam_seed"
LIVE_SOURCE = "live"
SEED_CONDITIONS = "digiKam photo library, conditions not recorded"
Ask = Callable[[str], str]
Decode = Callable[..., np.ndarray]
Sleep = Callable[[float], Awaitable[None]]
TokenLoader = Callable[[Config], tuple[bytes | None, str]]

POSES: tuple[tuple[str, str], ...] = (
    ("straight", "Look straight at the camera."),
    ("left", "Turn your head a little to your left."),
    ("right", "Turn your head a little to your right."),
    ("up", "Lift your chin a little."),
    ("down", "Lower your chin a little."),
    ("straight again", "Look straight at the camera again."),
    ("closer", "Come a little closer and look at the camera."),
    ("further", "Move a little further back and look at the camera."),
)


# ---- choosing -----------------------------------------------------------------------------------------------------

def reference(vectors: np.ndarray) -> np.ndarray:
    """A person's reference: the component-wise median of their unit vectors, made unit length."""
    m = np.median(vectors, axis=0)
    n = float(np.linalg.norm(m))
    return np.asarray(m / n if n > 0 else m, dtype=np.float32)


def refuse_someone_else(vectors: np.ndarray, others: Sequence[np.ndarray]) -> None:
    """Raise Refused if these faces, taken together, match a person held under another id. Who is not said: that
    person may have paused recognition."""
    if any(float(np.median(vectors @ ref)) >= FACE_MATCH_COSINE_MIN for ref in others):
        raise Refused("these faces look like someone already held under another id. Nothing was saved")


def screen(vectors: np.ndarray, own: np.ndarray, others: Sequence[np.ndarray], *, floor: float,
           margin_min: float = FACE_MATCH_COSINE_MIN) -> tuple[np.ndarray, np.ndarray]:
    """(possibly-another-person mask, outlier mask) over `vectors`; a vector is in at most one. A cosine to another
    person of FACE_MATCH_COSINE_MIN or more always counts; from `margin_min` up it counts when it is also within
    ENROL_CROSS_MARGIN of the vector's cosine to `own`."""
    mine = vectors @ own
    other = np.zeros(len(vectors), dtype=bool)
    for ref in others:
        theirs = vectors @ ref
        other |= (theirs >= FACE_MATCH_COSINE_MIN) | ((theirs >= mine - ENROL_CROSS_MARGIN) & (theirs >= margin_min))
    return other, ~other & (mine < floor)


def distinct(vectors: np.ndarray) -> np.ndarray:
    """The vectors without near-exact copies (the first of each is kept, order unchanged)."""
    sims = vectors @ vectors.T
    keep: list[int] = []
    for i in range(len(vectors)):
        if not keep or float(sims[i, keep].max()) < ENROL_DUPLICATE_COSINE:
            keep.append(i)
    return vectors[keep]


def spread(vectors: np.ndarray, count: int) -> list[int]:
    """Indices of at most `count` vectors that cover the variety: cluster (spherical k-means, started farthest-point
    from the most typical vector), then take the vector nearest each cluster's centre. The same input, the same answer."""
    if len(vectors) <= count:
        return list(range(len(vectors)))
    first = int(np.argmax(vectors @ reference(vectors)))
    starts = [first]
    nearest = vectors @ vectors[first]
    while len(starts) < count:
        nearest[starts] = 2.0  # never chosen twice
        i = int(np.argmin(nearest))
        starts.append(i)
        nearest = np.maximum(nearest, vectors @ vectors[i])
    centres = vectors[starts].copy()
    labels = np.full(len(vectors), -1)
    for _ in range(ENROL_SPREAD_ROUNDS):
        new = np.argmax(vectors @ centres.T, axis=1)
        if np.array_equal(new, labels):
            break
        labels = new
        for c in range(count):
            total = vectors[labels == c].sum(axis=0)
            n = float(np.linalg.norm(total))
            if n > 0:
                centres[c] = total / n
    chosen: list[int] = []
    for c in range(count):
        members = np.flatnonzero(labels == c)
        if len(members):
            chosen.append(int(members[np.argmax(vectors[members] @ centres[c])]))
    return sorted(set(chosen))


@dataclass
class SeedChoice:
    matching: np.ndarray  # the vectors to match against
    held_out: np.ndarray  # the test set
    given: int
    copies: int
    other: int
    outliers: int


def choose_seed(vectors: np.ndarray, others: Sequence[np.ndarray]) -> SeedChoice:
    """Outliers and possible other people out, a test share held back (a fixed shuffle), a spread from the rest.
    Raises Refused when the set matches another person, or fewer than ENROL_SEED_KEEP_MIN are usable."""
    unique = distinct(vectors)
    refuse_someone_else(unique, others)
    other, outlier = screen(unique, reference(unique), others, floor=ENROL_OUTLIER_COSINE_MIN,
                            margin_min=ENROL_OUTLIER_COSINE_MIN - ENROL_CROSS_MARGIN)  # a stray like nobody: outlier
    usable = unique[~other & ~outlier]
    if len(usable) < ENROL_SEED_KEEP_MIN:
        raise Refused(f"only {len(usable)} of {len(vectors)} seed vectors are usable ({int(outlier.sum())} outliers, "
                      f"{int(other.sum())} possibly another person); at least {ENROL_SEED_KEEP_MIN} are needed")
    held = max(0, min(int(len(usable) * ENROL_HELD_OUT_SHARE), ENROL_HELD_OUT_MAX, len(usable) - ENROL_SEED_KEEP_MIN))
    order = np.random.default_rng(0).permutation(len(usable))
    test, pool = usable[np.sort(order[:held])], usable[np.sort(order[held:])]
    matching = pool[spread(pool, ENROL_SEED_KEEP_MAX)]
    if len(matching) < ENROL_SEED_KEEP_MIN:  # empty clusters (very many near-equal vectors): take the whole spread room
        matching = pool[:ENROL_SEED_KEEP_MAX]
    return SeedChoice(matching, test, len(vectors), len(vectors) - len(unique), int(other.sum()), int(outlier.sum()))


# ---- the registry's side ------------------------------------------------------------------------------------------

def ready(reg: Registry, person_id: str) -> Person:
    """The person, if a face template may be written for them now; else RegistryError. Writes nothing."""
    person = reg.get(person_id)
    if person.quarantined_at is not None:
        raise Refused(f"{person_id} is staged for deletion")
    if person.status != "enrolled":
        raise Refused(f"{person_id} is provisional: a provisional person holds a name only")
    consent = reg.consent(person_id)
    if consent is None or not consent.face:
        raise ConsentRequired(f"no current face consent for {person_id}; record it first: people consent {person_id} "
                              "--face yes --voice yes|no --recorded-by NAME")
    return person


def references(reg: Registry, dim: int) -> dict[str, np.ndarray]:
    """person_id to reference, from each person's templates of this length: only to check an enrolment against. Paused
    people are included, so that their face cannot be stored under another id; those staged for deletion are not."""
    held: dict[str, list[tuple[float, ...]]] = {}
    for pid, vector in reg.templates_for_screening("face"):
        if len(vector) == dim:
            held.setdefault(pid, []).append(vector)
    return {pid: reference(np.asarray(v, dtype=np.float32)) for pid, v in held.items()}


# ---- seed import --------------------------------------------------------------------------------------------------

def _seed_model(folder: Path, name: str) -> str:
    """What made the seed vectors, as the extractor recorded it: digiKam's model, not this program's."""
    manifest = facecheck._read_json(folder / facecheck.MANIFEST, "the seed manifest")
    file = next((e["file"] for e in manifest["files"] if e.get("person") == name), None)
    data = facecheck._read_json(folder / str(file), "the seed file")
    source = data.get("source") if isinstance(data, dict) else None
    source = source if isinstance(source, dict) else {}

    def part(key: str) -> str:
        text = "".join(c for c in str(source.get(key) or "unknown") if c.isascii() and c.isprintable())
        return text.strip()[:ENROL_SEED_MODEL_PART_MAX_CHARS] or "unknown"

    return f"digiKam {part('digikam_version')}, {part('extractor_model')}, training {part('training_version')}"


def import_seed(reg: Registry, person_id: str, folder: Path, seed_name: str | None, ask: Ask,
                out: Callable[[str], None] = print) -> int:
    person = ready(reg, person_id)
    if any(t.source == SEED_SOURCE for t in reg.template_info(person_id)):
        raise Refused(f"{person_id} already has digiKam templates; nothing was added. To import again, withdraw face "
                      "consent (which deletes all face templates) and record it again")
    seeds = facecheck.load_seeds(folder)
    name = seed_name or person.display_name
    mine = next((s for s in seeds if s.name == name), None)
    if mine is None:
        raise Refused(f"the seed holds no {name!r}; it holds: {', '.join(s.name for s in seeds)} (use --seed-name)")
    if ask(f"Import the digiKam faces of {name!r} as {person.display_name} ({person_id})? [yes/no] ").strip().lower() \
            not in ("y", "yes"):
        out("enrol: nothing was imported")
        return EXIT_REFUSED
    held = references(reg, mine.vectors.shape[1])
    own_held = held.pop(person_id, None)
    if own_held is not None and float(reference(mine.vectors) @ own_held) < FACE_MATCH_COSINE_MIN:
        raise Refused(f"the digiKam faces of {name!r} do not look like the templates {person_id} already has; "
                      "nothing was imported")
    others = [reference(s.vectors) for s in seeds if s.name != name] + list(held.values())
    choice = choose_seed(mine.vectors, others)
    model = _seed_model(folder, name)
    rows = [NewTemplate(v.tolist(), "digiKam SFace", model, SEED_CONDITIONS, SEED_SOURCE, held_out=is_held)
            for group, is_held in ((choice.matching, False), (choice.held_out, True)) for v in group]
    reg.add_face_templates(person_id, rows)
    out(f"enrol: {person_id}: {choice.given} seed vectors: {choice.copies} copies, {choice.outliers} outliers and "
        f"{choice.other} possibly another person left out; saved {len(choice.matching)} to match with and "
        f"{len(choice.held_out)} held out as the test set (import date recorded)")
    return EXIT_OK


# ---- live enrolment -----------------------------------------------------------------------------------------------

@dataclass
class Shot:
    vector: np.ndarray
    quality: float
    pose: str
    camera: str


@dataclass
class Capture:
    shots: list[Shot] = field(default_factory=list)
    refused: Counter[str] = field(default_factory=Counter)


async def capture_poses(body: Body, service: FaceService, decode: Decode, stills: int,
                        out: Callable[[str], None] = print, sleep: Sleep = asyncio.sleep) -> Capture:
    """Prompt each pose and take stills until one holds exactly one face that is "ok". Each still is decoded, measured
    and dropped here; only the numbers leave."""
    result = Capture()
    spoke = True

    async def say(text: str, ident: str) -> None:
        nonlocal spoke
        out(f"  say: {text}")
        if spoke and body.supports(Capability.SPEAK_TEXT):
            try:
                await body.speak_text(text, utterance_id=ident, interrupt=True)
            except BodyError as e:
                spoke = False
                out(f"  (the body could not speak it: {e.code}; read the prompts here)")

    for i, (pose, prompt) in enumerate(POSES[:stills]):
        await say(prompt, f"{obs.LOG.run_id}-enrol-{i + 1}")
        await sleep(ENROL_PROMPT_SETTLE_S)
        for attempt in range(ENROL_LIVE_TRIES_PER_POSE):
            if attempt:
                await sleep(ENROL_RETRY_S)
            why = await _one_still(body, service, decode, pose, result)
            if why is None:
                out(f"  {pose}: good")
                break
            result.refused[why] += 1
            out(f"  {pose}: not used ({why})")
    await say("Thank you, that is all.", f"{obs.LOG.run_id}-enrol-end")
    return result


async def _one_still(body: Body, service: FaceService, decode: Decode, pose: str, result: Capture) -> str | None:
    """Add one Shot and return None, or return why this still was not used."""
    try:
        image = await body.capture_image(max_edge_px=ENROL_MAX_EDGE_PX)
    except BodyError as e:
        return f"no still: {e.code}"
    camera = "unknown" if image.camera is None else image.camera.value
    try:
        analysis = service.analyse(decode(image.data))
    except FaceServiceError as e:
        return str(e)[:ENROL_REASON_MAX_CHARS]
    finally:
        del image  # the picture is not kept
    in_view = len(analysis.faces) + analysis.extra + analysis.invalid
    if in_view != 1 or len(analysis.faces) != 1:
        return "no face" if in_view == 0 else "more than one face in view"
    face = analysis.faces[0]
    if face.status != OK or face.embedding is None:
        return face.reason or face.status
    result.shots.append(Shot(face.embedding, face.quality.score, pose, camera))
    return None


def choose_live(shots: list[Shot], own_held: np.ndarray | None,
                others: Sequence[np.ndarray]) -> tuple[list[Shot], int, int]:
    """(shots to save, outliers, possibly another person). Raises Refused if the run as a whole does not look like the
    templates the person already has, matches another person, or fewer than ENROL_LIVE_KEEP_MIN remain."""
    if len(shots) < ENROL_LIVE_KEEP_MIN:
        raise Refused(f"only {len(shots)} usable stills; at least {ENROL_LIVE_KEEP_MIN} are needed. Nothing was saved")
    vectors = np.asarray([s.vector for s in shots], dtype=np.float32)
    batch = reference(vectors)
    if own_held is not None and float(np.median(vectors @ own_held)) < FACE_MATCH_COSINE_MIN:
        raise Refused("these stills do not look like the templates this person already has (is someone else in front "
                      "of the camera?). Nothing was saved")
    refuse_someone_else(vectors, others)
    other, outlier = screen(vectors, batch, others, floor=FACE_MATCH_COSINE_MIN)
    keep = [s for s, o, x in zip(shots, other, outlier) if not o and not x]
    if len(keep) < ENROL_LIVE_KEEP_MIN:
        raise Refused(f"only {len(keep)} stills are usable ({int(outlier.sum())} unlike the rest, {int(other.sum())} "
                      f"possibly another person); at least {ENROL_LIVE_KEEP_MIN} are needed. Nothing was saved")
    return keep, int(outlier.sum()), int(other.sum())


async def enrol_live(reg: Registry, person_id: str, body: Body, service: FaceService, decode: Decode, *, stills: int,
                     light: str, wait_s: float, out: Callable[[str], None] = print,
                     sleep: Sleep = asyncio.sleep) -> int:
    """The body is started and closed here. Consent is checked before the body is asked for anything."""
    ready(reg, person_id)
    async with body:
        out(f"body: {body.name}; waiting up to {wait_s:g} s for it to connect")
        if not await body.wait_connected(wait_s):
            out("enrol: the body did not connect; nothing was saved")
            return EXIT_FAILED
        if not body.supports(Capability.IMAGE):
            out("enrol: this body cannot take stills (open its Camera screen); nothing was saved")
            return EXIT_FAILED
        taken = await capture_poses(body, service, decode, stills, out, sleep)
    dim = service.backend.embed_dim
    held = references(reg, dim)
    keep, outliers, others = choose_live(taken.shots, held.pop(person_id, None), list(held.values()))
    name = service.backend.name
    model, version = ("SFace (OpenCV)", Path(RECOGNIZER_FILE).stem) if name == "opencv" else (name, "unversioned")
    reg.add_face_templates(person_id, [
        NewTemplate(s.vector.tolist(), model, version, f"{s.camera} camera; {s.pose}; {light}", LIVE_SOURCE,
                    quality=s.quality) for s in keep])
    out(f"enrol: {person_id}: saved {len(keep)} live templates ({outliers} unlike the rest and {others} possibly "
        "another person left out); no picture was kept")
    return EXIT_OK


# ---- the listing --------------------------------------------------------------------------------------------------

def listing(reg: Registry, person_id: str | None, every: bool, now: datetime | None = None) -> list[str]:
    people = [reg.get(person_id)] if person_id else reg.list_people()
    today = (now or datetime.now().astimezone()).date()
    out: list[str] = []
    for p in people:
        info = reg.template_info(p.person_id)
        usable = sum(not t.held_out for t in info)
        flags = "".join(f" [{w}]" for w, on in (("paused", p.paused), ("STAGED FOR DELETE", p.quarantined_at)) if on)
        out.append(f"{p.person_id}  {p.display_name}{flags}: {usable} face templates to match with, "
                   f"{len(info) - usable} held out")
        groups: dict[tuple[str, str, str, bool], list[tuple[str, float | None]]] = {}
        for t in info:
            groups.setdefault((t.source, t.model_name, t.model_version, t.held_out), []).append((t.captured, t.quality))
        for (source, model, version, held), rows in groups.items():
            dates = sorted(r[0][:10] for r in rows)
            scores = sorted(r[1] for r in rows if r[1] is not None)
            quality = "not measured" if not scores else (f"{scores[0]:.2f} to {scores[-1]:.2f}, median "
                                                         f"{float(np.median(scores)):.2f}")
            stale = (today - datetime.fromisoformat(dates[0]).date()).days > ENROL_STALE_DAYS
            out.append(f"    {source}{' (held out)' if held else ''}: {len(rows)}, {dates[0]} to {dates[-1]}, model "
                       f"{model} [{version}], quality {quality}{'  DUE FOR REFRESH' if stale else ''}")
        if every:
            for t in info:
                q = "not measured" if t.quality is None else f"{t.quality:.2f}"
                out.append(f"      #{t.template_id} {t.captured[:10]} {t.source} quality {q}; {t.conditions}"
                           f"{' (held out)' if t.held_out else ''}")
    return out


# ---- the command --------------------------------------------------------------------------------------------------

def _stills(text: str) -> int:
    if text in [str(n) for n in range(ENROL_LIVE_STILLS_MIN, ENROL_LIVE_STILLS_MAX + 1)]:
        return int(text)
    raise argparse.ArgumentTypeError(f"--stills must be {ENROL_LIVE_STILLS_MIN} to {ENROL_LIVE_STILLS_MAX}")


def _wait(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not 0.0 <= value <= BODY_CHECK_WAIT_MAX_S:  # false for NaN too
        raise argparse.ArgumentTypeError(f"--wait must be 0 to {BODY_CHECK_WAIT_MAX_S:g}")
    return value


def _light(text: str) -> str:
    if 0 < len(text) <= ENROL_NOTE_MAX_CHARS and text.isprintable() and text == text.strip():
        return text
    raise argparse.ArgumentTypeError(f"--light must be 1 to {ENROL_NOTE_MAX_CHARS} plain characters")


def add_parser(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ep = sub.add_parser("enrol", help="face enrolment (console only): seed, live, list; numbers only, no photographs")
    es = ep.add_subparsers(dest="action", required=True)
    s = es.add_parser("seed", help="import a spread of the digiKam face vectors, with a held-out test share")
    s.add_argument("person_id")
    s.add_argument("--seed-name", default=None, help="the name in digiKam, if not the registry's display name")
    v = es.add_parser("live", help="prompts spoken by the body, a few stills, numbers kept, pictures dropped")
    v.add_argument("person_id")
    v.add_argument("--stills", type=_stills, default=ENROL_LIVE_STILLS_DEFAULT,
                   help=f"poses, {ENROL_LIVE_STILLS_MIN} to {ENROL_LIVE_STILLS_MAX}")
    v.add_argument("--light", type=_light, default="light not noted", help="a lighting note, e.g. \"evening lamp\"")
    v.add_argument("--body", choices=BODY_KINDS, default=None, help="default: config.toml [body] kind")
    v.add_argument("--wait", type=_wait, default=BODY_CHECK_WAIT_DEFAULT_S, help="seconds to wait for the body to connect")
    ls = es.add_parser("list", help="templates per person: dates, source, model version, quality")
    ls.add_argument("person_id", nargs="?", default=None)
    ls.add_argument("--all", action="store_true", help="one line per template")


def command(args: argparse.Namespace, config: Config, load_token: TokenLoader, *, ask_secret: Ask = getpass.getpass,
            ask: Ask = input, log_n: int = SCRYPT_LOG_N, body: Body | None = None, service: FaceService | None = None,
            decode: Decode = decode_image, sleep: Sleep = asyncio.sleep) -> int:
    """One `enrol` action. `body`, `service`, `decode`, `sleep` and `log_n` are replaced only by tests."""
    data = config.paths.data_dir
    folder = data / "identity"
    if ask_secret is getpass.getpass and not sys.stdin.isatty():
        print("enrol: this needs the laptop's console (a terminal) to read the passphrase without echoing it; "
              "nothing was done")
        return EXIT_REFUSED
    if not Registry.exists(folder):
        print("enrol: there is no person registry yet; add the person (people add) and record consent first")
        return EXIT_REFUSED
    try:
        if args.action == "live" and service is None:
            service = load_service(config.faces.backend, data / "models" / "face")
        passphrase = read_passphrase(folder, ask_secret)
        if passphrase is None:
            return EXIT_REFUSED
        with Registry.open(folder, passphrase, log_n=log_n,
                           confirm=lambda q: ask(q + " [yes/no] ").strip().lower() in ("y", "yes")) as reg:
            if args.action == "list":
                for line in listing(reg, args.person_id, args.all):
                    print(line)
                return EXIT_OK
            if args.action == "seed":
                return import_seed(reg, args.person_id, data / "faces" / "digikam_seed", args.seed_name, ask)
            person = ready(reg, args.person_id)
            if service is None:  # loaded above for `live`
                raise FaceServiceError("the face service is not loaded")
            if body is None:
                kind = args.body or config.body.kind
                token = None
                if kind != "sim":
                    token, problem = load_token(config)
                    if token is None:
                        print(problem)
                        return EXIT_REFUSED
                body = create_body(kind, config, token=token)
            if ask(f"Is {person.display_name} in front of the camera now, alone, and ready? [yes/no] ").strip().lower() \
                    not in ("y", "yes"):
                print("enrol: nothing was done")
                return EXIT_REFUSED
            return asyncio.run(enrol_live(reg, args.person_id, body, service, decode, stills=args.stills,
                                          light=args.light, wait_s=args.wait, sleep=sleep))
    except (RegistryError, FaceServiceError, facecheck.FaceCheckError) as e:
        print(f"enrol: {e}")
        return EXIT_REFUSED
    except ValueError as e:  # create_body, or the model folder's own refusal
        print(f"enrol: {e}")
        return EXIT_REFUSED
    except OSError as e:
        print(f"enrol: could not read or write a file ({type(e).__name__}); nothing was saved")
        return EXIT_REFUSED
