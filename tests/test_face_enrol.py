"""Card P3-03: face enrolment (brain/identity/enrol.py). Synthetic vectors, synthetic pictures, FakeBackend and SimBody
only, in temporary folders; no real person's data is read. Scrypt runs at a reduced cost (LOG_N)."""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from brain.agent.tools import Channel
from brain.body.sim import SimBody
from brain.config import as_config
from brain.identity import enrol
from brain.identity.registry import NewTemplate, Refused, Registry, RegistryError
from brain.limits import (BODY_CHECK_WAIT_DEFAULT_S, ENROL_CROSS_MARGIN, ENROL_DUPLICATE_COSINE, ENROL_HELD_OUT_MAX,
                          ENROL_HELD_OUT_SHARE, ENROL_LIVE_KEEP_MIN, ENROL_LIVE_STILLS_DEFAULT, ENROL_LIVE_STILLS_MAX,
                          ENROL_LIVE_STILLS_MIN, ENROL_LIVE_TRIES_PER_POSE, ENROL_MAX_EDGE_PX, ENROL_NOTE_MAX_CHARS,
                          ENROL_OUTLIER_COSINE_MIN, ENROL_PROMPT_SETTLE_S, ENROL_REASON_MAX_CHARS, ENROL_RETRY_S,
                          ENROL_SEED_KEEP_MAX, ENROL_SEED_KEEP_MIN, ENROL_SEED_MODEL_PART_MAX_CHARS,
                          ENROL_SPREAD_ROUNDS, ENROL_STALE_DAYS, FACE_MATCH_COSINE_MIN, TEMPLATES_PER_PERSON_MAX)
from brain.vision.faceservice import FaceBox, FaceDetection, FaceService, FaceServiceError, FakeBackend, frontal_landmarks

cv2 = pytest.importorskip("cv2")

PW = "test passphrase one"
LOG_N = 10
A, B = "Ada Synthetic", "Bo Synthetic"


def unit(v: np.ndarray) -> np.ndarray:
    return np.asarray(v / np.linalg.norm(v, axis=-1, keepdims=True), dtype=np.float32)


def centre(seed: int) -> np.ndarray:
    return unit(np.random.default_rng(seed).standard_normal(128))


def cluster(seed: int, n: int, noise: float = 0.6, draw: int = 0) -> np.ndarray:
    """`n` unit vectors round centre(seed); noise 0.6 gives a cosine of about 0.85 to it."""
    rng = np.random.default_rng([seed, draw, 1])
    return unit(centre(seed) + noise * unit(rng.standard_normal((n, 128))))


def at(base: np.ndarray, cosine: float, seed: int = 50) -> np.ndarray:
    """A unit vector with exactly this cosine to `base`."""
    side = centre(seed) - base * float(centre(seed) @ base)
    return unit(cosine * base + (1 - cosine**2) ** 0.5 * unit(side))


def sitting(base: np.ndarray, n: int = 6, seed: int = 60) -> np.ndarray:
    """One sitting's stills: about 0.95 to each other's middle, as stills taken a few seconds apart are."""
    return unit(base + 0.3 * unit(np.random.default_rng(seed).standard_normal((n, 128))))


# ---- choosing -----------------------------------------------------------------------------------------------------

def test_choose_seed_drops_strays_copies_and_the_other_person_and_holds_a_share_back() -> None:
    mine, other = cluster(1, 200), cluster(2, 50)
    strays = unit(np.random.default_rng(9).standard_normal((5, 128)))
    mixed = np.concatenate([mine, other[:4], strays, mine[:7]])
    choice = enrol.choose_seed(mixed, [enrol.reference(other)])
    assert (choice.given, choice.copies, choice.other, choice.outliers) == (216, 7, 4, 5)
    assert ENROL_SEED_KEEP_MIN <= len(choice.matching) <= ENROL_SEED_KEEP_MAX
    assert len(choice.held_out) == min(int(200 * ENROL_HELD_OUT_SHARE), ENROL_HELD_OUT_MAX)
    assert (choice.matching @ centre(1)).min() > 0.6 and (choice.held_out @ centre(1)).min() > 0.6
    assert float((choice.matching @ choice.held_out.T).max()) < 0.9999  # no template is in both sets
    again = enrol.choose_seed(mixed, [enrol.reference(other)])
    assert np.array_equal(choice.matching, again.matching) and np.array_equal(choice.held_out, again.held_out)


def test_choose_seed_spread_covers_two_looks() -> None:
    base = centre(3)
    side = unit(centre(4) - base * float(centre(4) @ base))
    looks = [unit(base + 0.5 * s * side + 0.1 * unit(np.random.default_rng(i).standard_normal((n, 128))))
             for i, (s, n) in enumerate(((1.0, 150), (-1.0, 12)))]
    chosen = enrol.spread(np.concatenate(looks), ENROL_SEED_KEEP_MAX)
    assert len(chosen) <= ENROL_SEED_KEEP_MAX and any(i >= 150 for i in chosen)


def test_choose_seed_refuses_too_few_and_small_sets_hold_nothing_back() -> None:
    with pytest.raises(Refused, match="usable"):
        enrol.choose_seed(cluster(1, ENROL_SEED_KEEP_MIN - 1), [])
    choice = enrol.choose_seed(cluster(1, ENROL_SEED_KEEP_MIN), [])
    assert (len(choice.matching), len(choice.held_out)) == (ENROL_SEED_KEEP_MIN, 0)


def test_outlier_floor_and_cross_margin_edges() -> None:
    own, other = centre(1), at(centre(1), 0.0)
    third = unit(centre(70) - own * float(centre(70) @ own) - other * float(centre(70) @ other))

    def vector(mine: float, theirs: float) -> np.ndarray:
        return unit(mine * own + theirs * other + (1 - mine**2 - theirs**2) ** 0.5 * third)[None]

    def judged(mine: float, theirs: float) -> tuple[bool, bool]:
        a, b = enrol.screen(vector(mine, theirs), own, [other], floor=ENROL_OUTLIER_COSINE_MIN,
                            margin_min=ENROL_OUTLIER_COSINE_MIN - ENROL_CROSS_MARGIN)
        return bool(a[0]), bool(b[0])

    e = 0.005
    assert judged(ENROL_OUTLIER_COSINE_MIN + e, 0.0) == (False, False)
    assert judged(ENROL_OUTLIER_COSINE_MIN - e, 0.0) == (False, True)
    assert judged(0.34 + ENROL_CROSS_MARGIN - e, 0.34) == (True, False)  # nearly as like the other person
    assert judged(0.34 + ENROL_CROSS_MARGIN + e, 0.34) == (False, False)
    assert judged(0.9, FACE_MATCH_COSINE_MIN + e) == (True, False)  # however well it fits its own
    assert judged(0.9, FACE_MATCH_COSINE_MIN - e) == (False, False)


def test_a_copy_is_told_from_a_very_like_vector() -> None:
    v, gap = centre(1), 1 - ENROL_DUPLICATE_COSINE
    assert len(enrol.distinct(np.stack([v, at(v, 1 - gap / 2)]))) == 1
    assert len(enrol.distinct(np.stack([v, at(v, 1 - gap * 2)]))) == 2


def test_the_spread_search_stops_after_its_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    rounds: list[int] = []
    monkeypatch.setattr(enrol.np, "array_equal", lambda *_: bool(rounds.append(1)))  # as if it never settled
    chosen = enrol.spread(cluster(1, 100), ENROL_SEED_KEEP_MAX)
    monkeypatch.undo()
    assert len(rounds) == ENROL_SPREAD_ROUNDS and 0 < len(chosen) <= ENROL_SEED_KEEP_MAX


def shots(vectors: np.ndarray) -> list[enrol.Shot]:
    return [enrol.Shot(v, 0.9, "straight", "front") for v in vectors]


def test_live_needs_its_least_number_of_stills() -> None:
    vectors = sitting(centre(1), ENROL_LIVE_KEEP_MIN)
    assert len(enrol.choose_live(shots(vectors), None, [])[0]) == ENROL_LIVE_KEEP_MIN
    with pytest.raises(Refused, match="usable stills"):
        enrol.choose_live(shots(vectors[1:]), None, [])
    mixed = np.concatenate([vectors[1:], at(centre(1), 0.0)[None]])  # enough taken, too few alike
    with pytest.raises(Refused, match="unlike the rest"):
        enrol.choose_live(shots(mixed), None, [])


def test_a_whole_run_like_another_person_is_refused_at_the_match_threshold() -> None:
    bo = centre(2)
    for cosine, refused in ((FACE_MATCH_COSINE_MIN + 0.01, True), (FACE_MATCH_COSINE_MIN - 0.01, False), (0.31, False)):
        same = np.repeat(at(bo, cosine)[None], ENROL_SEED_KEEP_MIN, axis=0)
        for own in (None, same[0]):
            if refused:
                with pytest.raises(Refused, match="another id"):
                    enrol.choose_live(shots(same), own, [centre(3), bo])
            else:
                assert len(enrol.choose_live(shots(same), own, [centre(3), bo])[0]) == len(same)


def test_live_drops_single_stills_like_another_person() -> None:
    bo, ada = centre(2), at(centre(2), 0.2)
    side = unit(ada - bo * float(ada @ bo))
    vectors = np.concatenate([sitting(ada, 4), unit(0.45 * bo + (1 - 0.45**2) ** 0.5 * side)[None]])
    keep, outliers, others = enrol.choose_live(shots(vectors), None, [bo])
    assert float(vectors[4] @ ada) > 0.9 and (len(keep), outliers, others) == (4, 0, 1)


# ---- the command --------------------------------------------------------------------------------------------------

def config(tmp_path: Path) -> Any:
    cfg = as_config({})
    return dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))


def make_registry(tmp_path: Path, *, face: bool = True, names: tuple[str, ...] = (A, B)) -> list[str]:
    with Registry.create(tmp_path / "identity", PW, log_n=LOG_N) as reg:
        ids = []
        for name in names:
            pid = reg.create_person(name, channel=Channel.CONSOLE).person_id
            reg.record_consent(pid, face=face, voice=False, how_given="said_yes_in_person", recorded_by="Tester",
                               channel=Channel.CONSOLE)
            ids.append(pid)
        return ids


def write_seed(tmp_path: Path, people: dict[str, np.ndarray], *, version: str = "9.1.0") -> None:
    folder = tmp_path / "faces" / "digikam_seed"
    folder.mkdir(parents=True)
    files = []
    for i, (name, vectors) in enumerate(people.items()):
        data = {"person": name, "source": {"digikam_version": version, "extractor_model": "sface",
                                           "training_version": "3"},
                "embeddings": {"vectors": [base64.b64encode(v.astype("<f4").tobytes()).decode() for v in vectors]}}
        (folder / f"p{i}.json").write_text(json.dumps(data), encoding="utf-8")
        files.append({"person": name, "file": f"p{i}.json"})
    (folder / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")


async def no_sleep(_: float) -> None:
    return None


def run(tmp_path: Path, argv: list[str], *, passphrase: str = PW, answer: str = "yes", sleep: Any = no_sleep,
        **kw: Any) -> int:
    parser = argparse.ArgumentParser()
    enrol.add_parser(parser.add_subparsers(dest="cmd"))
    args = parser.parse_args(["enrol", *argv])
    return enrol.command(args, config(tmp_path), lambda _c: (None, "no token"), ask_secret=lambda _p: passphrase,
                         ask=lambda _p: answer, log_n=LOG_N, sleep=sleep, **kw)


def vault(tmp_path: Path) -> bytes:
    return (tmp_path / "identity" / "registry.vault").read_bytes()


def opened(tmp_path: Path) -> Registry:
    return Registry.open(tmp_path / "identity", PW, log_n=LOG_N)


def test_seed_import_saves_matching_and_held_out_with_digikams_model(tmp_path: Path, capsys: Any) -> None:
    a, b = make_registry(tmp_path)
    write_seed(tmp_path, {A: cluster(1, 100), B: cluster(2, 100)})
    assert run(tmp_path, ["seed", a]) == 0
    with opened(tmp_path) as reg:
        info = reg.template_info(a)
        assert {t.source for t in info} == {"digikam_seed"} and {t.model_name for t in info} == {"digiKam SFace"}
        assert info[0].model_version == "digiKam 9.1.0, sface, training 3" and info[0].quality is None
        assert sum(t.held_out for t in info) == 20
        assert len(reg.templates_held_out("face")) == 20
        assert len(reg.templates_for_matching("face")) == len(info) - 20 <= ENROL_SEED_KEEP_MAX
        assert reg.template_counts(b) == (0, 0)
    before = vault(tmp_path)
    assert run(tmp_path, ["seed", a]) == 2 and "already has digiKam templates" in capsys.readouterr().out
    assert vault(tmp_path) == before
    assert run(tmp_path, ["list", a, "--all"]) == 0
    out = capsys.readouterr().out
    assert "digikam_seed (held out): 20" in out and "digiKam 9.1.0" in out and "not measured" in out
    assert datetime.now().astimezone().strftime("%Y") in out


@pytest.mark.parametrize("case", ["passphrase", "consent", "answer", "name", "few"])
def test_a_refused_seed_import_leaves_the_vault_untouched(tmp_path: Path, case: str) -> None:
    a, _ = make_registry(tmp_path, face=case != "consent")
    write_seed(tmp_path, {A: cluster(1, 10 if case == "few" else 50), B: cluster(2, 50)})
    before = vault(tmp_path)
    argv = ["seed", a] + (["--seed-name", "Nobody Here"] if case == "name" else [])
    code = run(tmp_path, argv, passphrase="wrong passphrase!!" if case == "passphrase" else PW,
               answer="no" if case == "answer" else "yes")
    assert code == 2 and vault(tmp_path) == before


def test_a_long_model_note_in_the_seed_is_cut(tmp_path: Path) -> None:
    a, _ = make_registry(tmp_path)
    write_seed(tmp_path, {A: cluster(1, 20)}, version="9" * 200)
    assert run(tmp_path, ["seed", a]) == 0
    with opened(tmp_path) as reg:
        cut = "9" * ENROL_SEED_MODEL_PART_MAX_CHARS
        assert reg.template_info(a)[0].model_version == f"digiKam {cut}, sface, training 3"


@pytest.mark.parametrize("paused", [False, True])
def test_a_seed_of_someone_held_under_another_id_is_refused_and_not_named(tmp_path: Path, capsys: Any,
                                                                          paused: bool) -> None:
    a, b = make_registry(tmp_path)
    with opened(tmp_path) as reg:
        reg.add_face_templates(b, [NewTemplate(v.tolist(), "m", "1", "c", "live") for v in cluster(2, 6)])
        if paused:
            reg.pause(b)
    write_seed(tmp_path, {A: cluster(2, 50, draw=1)})  # Bo's faces under Ada's name
    before = vault(tmp_path)
    assert run(tmp_path, ["seed", a]) == 2 and vault(tmp_path) == before
    out = capsys.readouterr().out
    assert "another id" in out and B not in out and b not in out


def test_screening_sees_the_paused_and_never_the_staged(tmp_path: Path) -> None:
    a, b = make_registry(tmp_path)
    with opened(tmp_path) as reg:
        for pid, seed in ((a, 1), (b, 2)):
            reg.add_face_templates(pid, [NewTemplate(v.tolist(), "m", "1", "c", "s", held_out=i == 0)
                                         for i, v in enumerate(cluster(seed, 3))])
        reg.pause(b)
        assert set(enrol.references(reg, 128)) == {a, b} and len(reg.templates_for_screening("face")) == 6
        assert {p for p, _ in [*reg.templates_for_matching("face"), *reg.templates_held_out("face")]} == {a}
        reg.stage_delete(b, channel=Channel.CONSOLE)
        assert set(enrol.references(reg, 128)) == {a}


def test_add_face_templates_is_all_or_none(tmp_path: Path) -> None:
    a, _ = make_registry(tmp_path)
    good = NewTemplate([1.0, 0.0], "m", "1", "c", "s")
    with opened(tmp_path) as reg:
        with pytest.raises(RegistryError):
            reg.add_face_templates(a, [good, NewTemplate([float("nan")], "m", "1", "c", "s")])
        with pytest.raises(Refused, match="more than"):
            reg.add_face_templates(a, [good] * (TEMPLATES_PER_PERSON_MAX + 1))
        assert reg.template_counts(a) == (0, 0)
        assert len(reg.add_face_templates(a, [good, good])) == 2


# ---- live ---------------------------------------------------------------------------------------------------------

BOX = FaceBox(160, 80, 320, 320)


def detection(box: FaceBox = BOX) -> FaceDetection:
    return FaceDetection(box, frontal_landmarks(box.x, box.y, box.w, box.h), 0.9)


def sim(tmp_path: Path) -> SimBody:
    folder = tmp_path / "pictures"
    folder.mkdir(exist_ok=True)
    yy, xx = np.mgrid[0:480, 0:640]
    grey = np.where(((yy // 16) + (xx // 16)) % 2, 180, 70).astype(np.uint8)
    cv2.imwrite(str(folder / "board.png"), np.dstack([grey] * 3))
    return SimBody(image_dir=folder, camera="front")


def live(tmp_path: Path, pid: str, vectors: np.ndarray, *, faces: list[FaceDetection] | None = None,
         body: SimBody | None = None, **kw: Any) -> tuple[int, SimBody, FakeBackend]:
    body = body or sim(tmp_path)
    backend = FakeBackend([detection()] if faces is None else faces, vectors=list(vectors))
    code = run(tmp_path, ["live", pid, "--light", "evening lamp"], body=body, service=FaceService(backend), **kw)
    return code, body, backend


def test_live_enrolment_speaks_prompts_and_keeps_numbers_only(tmp_path: Path, capsys: Any) -> None:
    a, _ = make_registry(tmp_path)
    code, body, backend = live(tmp_path, a, cluster(1, 6))
    assert code == 0, capsys.readouterr().out
    assert backend.embed_calls == 6 and len(body.spoken) == 7 and "left" in body.spoken[1][1]
    assert not any(A in text for _, text, _ in body.spoken)
    with opened(tmp_path) as reg:
        info = reg.template_info(a)
    assert len(info) == 6 and {t.source for t in info} == {"live"} and all(t.quality is not None for t in info)
    assert info[1].conditions == "front camera; left; evening lamp" and not any(t.held_out for t in info)
    written = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert written == ["identity/registry.lock", "identity/registry.vault", "pictures/board.png"]
    assert run(tmp_path, ["list"]) == 0
    assert "live: 6," in capsys.readouterr().out


@pytest.mark.parametrize("faces", [[], [detection(), detection(FaceBox(0, 0, 40, 40))],
                                   [detection(FaceBox(0, 0, 50, 50))]])
def test_live_takes_only_a_lone_ok_face(tmp_path: Path, faces: list[FaceDetection]) -> None:
    a, _ = make_registry(tmp_path)
    before = vault(tmp_path)
    code, _, backend = live(tmp_path, a, cluster(1, 6), faces=faces)
    assert code == 2 and backend.embed_calls <= 18 * len(faces) and vault(tmp_path) == before


def test_live_refuses_another_enrolled_person_and_a_stranger_to_the_held_templates(tmp_path: Path, capsys: Any) -> None:
    a, b = make_registry(tmp_path)
    assert live(tmp_path, b, cluster(2, 6))[0] == 0
    before = vault(tmp_path)
    assert live(tmp_path, a, cluster(2, 6, draw=1))[0] == 2  # Bo sits down while Ada is being enrolled
    assert "another id" in capsys.readouterr().out and vault(tmp_path) == before
    assert live(tmp_path, b, cluster(7, 6))[0] == 2  # not who Bo's templates show
    assert "do not look like" in capsys.readouterr().out and vault(tmp_path) == before


@pytest.mark.parametrize("paused", [False, True])
def test_live_refuses_a_face_enrolled_under_another_id_on_another_day(tmp_path: Path, capsys: Any, paused: bool) -> None:
    """The review's M1: today's stills of Bo fit each other far better than they fit Bo's templates of another day."""
    a, b = make_registry(tmp_path)
    assert live(tmp_path, b, sitting(centre(2)))[0] == 0
    if paused:
        with opened(tmp_path) as reg:
            reg.pause(b)
    today = sitting(at(centre(2), 0.65), seed=61)
    to_bo, to_own = today @ enrol.reference(sitting(centre(2))), today @ enrol.reference(today)
    assert 0.5 < np.median(to_bo) < 0.72 and (to_own - to_bo).min() > ENROL_CROSS_MARGIN  # a margin alone misses it
    before = vault(tmp_path)
    capsys.readouterr()
    assert live(tmp_path, a, today)[0] == 2 and vault(tmp_path) == before
    out = capsys.readouterr().out
    assert "another id" in out and B not in out and b not in out
    assert live(tmp_path, b, today)[0] == 0  # under Bo's own id they are welcome


def test_live_accepts_two_different_people(tmp_path: Path) -> None:
    a, b = make_registry(tmp_path)
    assert live(tmp_path, b, sitting(centre(2)))[0] == 0
    assert live(tmp_path, a, sitting(at(centre(2), 0.31), seed=61))[0] == 0  # the highest seen between two people


def test_live_waits_retries_and_asks_for_small_stills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, _ = make_registry(tmp_path)
    body = sim(tmp_path)
    edges: list[int] = []
    waits: list[float] = []
    real = body.capture_image

    async def capture(*, max_edge_px: int) -> Any:
        edges.append(max_edge_px)
        return await real(max_edge_px=max_edge_px)

    async def sleep(s: float) -> None:
        waits.append(s)

    monkeypatch.setattr(body, "capture_image", capture)
    assert live(tmp_path, a, cluster(1, 6), faces=[], body=body, sleep=sleep)[0] == 2
    assert edges == [ENROL_MAX_EDGE_PX] * (ENROL_LIVE_STILLS_DEFAULT * ENROL_LIVE_TRIES_PER_POSE)
    assert waits == ([ENROL_PROMPT_SETTLE_S] + [ENROL_RETRY_S] * (ENROL_LIVE_TRIES_PER_POSE - 1)) * ENROL_LIVE_STILLS_DEFAULT


def test_a_long_reason_for_not_using_a_still_is_cut(tmp_path: Path, capsys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    a, _ = make_registry(tmp_path)

    def broken(*_: Any, **__: Any) -> Any:
        raise FaceServiceError("x" * 500)

    monkeypatch.setattr(FaceService, "analyse", broken)
    assert live(tmp_path, a, cluster(1, 6))[0] == 2
    out = capsys.readouterr().out
    assert f"not used ({'x' * ENROL_REASON_MAX_CHARS})" in out


def test_live_drops_the_odd_one_out(tmp_path: Path) -> None:
    a, _ = make_registry(tmp_path)
    vectors = cluster(1, 6)
    vectors[2] = centre(30)
    assert live(tmp_path, a, vectors)[0] == 0
    with opened(tmp_path) as reg:
        assert reg.template_counts(a) == (5, 0)


@pytest.mark.parametrize("case", ["passphrase", "consent", "answer"])
def test_live_asks_the_body_for_nothing_when_refused(tmp_path: Path, case: str) -> None:
    a, _ = make_registry(tmp_path, face=case != "consent")
    before = vault(tmp_path)
    code, body, backend = live(tmp_path, a, cluster(1, 6),
                               passphrase="wrong passphrase!!" if case == "passphrase" else PW,
                               answer="no" if case == "answer" else "yes")
    assert code == 2 and not body.spoken and backend.detect_calls == 0 and vault(tmp_path) == before


def test_without_a_registry_nothing_is_made(tmp_path: Path) -> None:
    assert run(tmp_path, ["list"]) == 2 and not (tmp_path / "identity").exists()


@pytest.mark.parametrize("argv", [["live", "p", "--stills", str(ENROL_LIVE_STILLS_MIN - 1)],
                                  ["live", "p", "--stills", str(ENROL_LIVE_STILLS_MAX + 1)], ["live", "p", "--stills", "x"],
                                  ["live", "p", "--wait", "nan"], ["live", "p", "--light", "x" * (ENROL_NOTE_MAX_CHARS + 1)]])
def test_bad_arguments_are_refused(tmp_path: Path, argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        run(tmp_path, argv)


def test_arguments_at_their_limits_are_accepted() -> None:
    parser = argparse.ArgumentParser()
    enrol.add_parser(parser.add_subparsers(dest="cmd"))
    plain = parser.parse_args(["enrol", "live", "p"])
    assert (plain.stills, plain.wait) == (ENROL_LIVE_STILLS_DEFAULT, BODY_CHECK_WAIT_DEFAULT_S)
    for n in (ENROL_LIVE_STILLS_MIN, ENROL_LIVE_STILLS_MAX):
        args = parser.parse_args(["enrol", "live", "p", "--stills", str(n), "--light", "x" * ENROL_NOTE_MAX_CHARS])
        assert args.stills == n <= len(enrol.POSES) and len(args.light) == ENROL_NOTE_MAX_CHARS


def test_listing_flags_an_old_template(tmp_path: Path) -> None:
    a, _ = make_registry(tmp_path)
    with opened(tmp_path) as reg:
        reg.add_face_templates(a, [NewTemplate([1.0], "m", "1", "c", "live", quality=0.7)])
        taken = datetime.fromisoformat(reg.template_info(a)[0].captured[:10] + "T12:00:00").astimezone()
        for days, due in ((0, False), (ENROL_STALE_DAYS, False), (ENROL_STALE_DAYS + 1, True)):
            lines = enrol.listing(reg, a, False, taken + timedelta(days=days))
            assert any("DUE FOR REFRESH" in line for line in lines) is due, days
