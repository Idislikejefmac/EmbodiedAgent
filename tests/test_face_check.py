"""`face-check` (brain/vision/facecheck.py and the CLI command): the seed reader, the matcher maths, the run on the sim
body with the face engine replaced or its OpenCV calls stubbed, and its refusals. No network, no real seeds, no real
faces: seed files are made in tmp_path from hand-made vectors, and the two people are invented names."""

from __future__ import annotations

import base64
import dataclasses
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from brain import __main__ as cli
from brain.body.sim import SimBody
from brain.limits import (FACE_CHECK_MAX_FACES, FACE_CHECK_MAX_S, FACE_DETECT_SCORE_MIN, FACE_MATCH_COSINE_MIN,
                          FACE_MIN_SIZE_PX, FACE_SEED_FILE_MAX_BYTES, FACE_SEED_PEOPLE_MAX, FACE_SEED_VECTORS_MAX)
from brain.vision import facecheck as fc
from brain.vision.facemodel import FaceModelError
from tests.test_link_body import run

REPO = Path(__file__).resolve().parent.parent
DIM = 128


def unit(i: int, j: int | None = None, w: float = 0.0) -> np.ndarray:
    """A unit vector along axis i, tilted towards axis j by weight w."""
    v = np.zeros(DIM, dtype=np.float32)
    v[i] = 1.0
    if j is not None:
        v[j] = w
    return (v / np.linalg.norm(v)).astype(np.float32)


def b64(v: np.ndarray) -> str:
    return base64.b64encode(np.asarray(v, dtype="<f4").tobytes()).decode("ascii")


def write_seeds(folder: Path, people: dict[str, list[np.ndarray]]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for name, vectors in people.items():
        file = name.lower().replace(" ", "_") + ".json"
        (folder / file).write_text(json.dumps({"person": name, "embeddings": {"vectors": [b64(v) for v in vectors]}}),
                                   encoding="utf-8")
        files.append({"person": name, "file": file})
    (folder / fc.MANIFEST).write_text(json.dumps({"files": files}), encoding="utf-8")
    return folder


ANN = [unit(0), unit(0, 1, 0.5), unit(0, 2, 0.5)]
BOB = [unit(3), unit(3, 4, 0.3)]


def people() -> list[fc.Person]:
    return [fc.Person("Ann Example", np.stack(ANN), fc._unit(np.stack(ANN).mean(axis=0))),
            fc.Person("Bob Example", np.stack(BOB), fc._unit(np.stack(BOB).mean(axis=0)))]


# ---- limits -------------------------------------------------------------------------------------------------------

def test_the_face_check_limits_are_sane():
    assert FACE_MATCH_COSINE_MIN == 0.363  # OpenCV's published SFace cosine threshold
    assert 0.0 < FACE_DETECT_SCORE_MIN < 1.0
    assert FACE_MIN_SIZE_PX >= 1 and FACE_CHECK_MAX_FACES >= 1
    assert FACE_SEED_PEOPLE_MAX >= 2 and FACE_SEED_VECTORS_MAX >= 1_000
    assert FACE_SEED_FILE_MAX_BYTES >= 1024**2 and FACE_CHECK_MAX_S >= 300


# ---- the seeds ----------------------------------------------------------------------------------------------------

def test_seeds_are_read_and_normalised(tmp_path):
    folder = write_seeds(tmp_path / "seed", {"Ann Example": ANN, "Bob Example": BOB})
    got = fc.load_seeds(folder)
    assert [p.name for p in got] == ["Ann Example", "Bob Example"]
    assert got[0].vectors.shape == (3, DIM) and got[0].vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(got[0].vectors, axis=1), 1.0) and abs(np.linalg.norm(got[0].mean) - 1) < 1e-5


@pytest.mark.parametrize("damage, words", [
    ("no manifest", "missing"),
    ("path in file name", "unusable file"),
    ("wrong person", "not the one for"),
    ("bad base64", "not 128 float32"),
    ("short vector", "not 128 float32"),
    ("not unit", "unit-length"),
    ("nan", "unit-length"),
    ("no vectors", "no vectors"),
    ("not json", "not valid JSON"),
    ("twice", "twice"),
])
def test_odd_seed_folders_are_refused_with_one_line(tmp_path, damage, words):
    folder = write_seeds(tmp_path / "seed", {"Ann Example": ANN})
    ann = folder / "ann_example.json"
    data = json.loads(ann.read_text(encoding="utf-8"))
    manifest = json.loads((folder / fc.MANIFEST).read_text(encoding="utf-8"))
    if damage == "no manifest":
        (folder / fc.MANIFEST).unlink()
    elif damage == "path in file name":
        manifest["files"][0]["file"] = "../ann_example.json"
    elif damage == "wrong person":
        data["person"] = "Somebody Else"
    elif damage == "bad base64":
        data["embeddings"]["vectors"][0] = "!!!"
    elif damage == "short vector":
        data["embeddings"]["vectors"][0] = b64(np.ones(10, dtype=np.float32))
    elif damage == "not unit":
        data["embeddings"]["vectors"][0] = b64(unit(0) * 2)
    elif damage == "nan":
        data["embeddings"]["vectors"][0] = b64(np.full(DIM, np.nan, dtype=np.float32))
    elif damage == "no vectors":
        data["embeddings"]["vectors"] = []
    elif damage == "not json":
        ann.write_text("{", encoding="utf-8")
    elif damage == "twice":
        manifest["files"].append(manifest["files"][0])
    if damage not in ("no manifest", "not json"):
        ann.write_text(json.dumps(data), encoding="utf-8")
    if damage != "no manifest":
        (folder / fc.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(fc.FaceCheckError, match=words):
        fc.load_seeds(folder)


def test_seed_caps_refuse_without_reading_further(tmp_path, monkeypatch):
    folder = write_seeds(tmp_path / "seed", {"Ann Example": ANN, "Bob Example": BOB})
    monkeypatch.setattr(fc, "FACE_SEED_VECTORS_MAX", 2)
    with pytest.raises(fc.FaceCheckError, match="more than 2"):
        fc.load_seeds(folder)
    monkeypatch.setattr(fc, "FACE_SEED_VECTORS_MAX", FACE_SEED_VECTORS_MAX)
    monkeypatch.setattr(fc, "FACE_SEED_PEOPLE_MAX", 1)
    with pytest.raises(fc.FaceCheckError, match="more than 1 is refused"):
        fc.load_seeds(folder)
    monkeypatch.setattr(fc, "FACE_SEED_PEOPLE_MAX", FACE_SEED_PEOPLE_MAX)
    monkeypatch.setattr(fc, "FACE_SEED_FILE_MAX_BYTES", 100)
    with pytest.raises(fc.FaceCheckError, match="refused"):
        fc.load_seeds(folder)


def test_reading_the_seeds_writes_nothing(tmp_path):
    folder = write_seeds(tmp_path / "seed", {"Ann Example": ANN})
    before = {p: p.stat().st_mtime_ns for p in folder.iterdir()}
    fc.load_seeds(folder)
    assert {p: p.stat().st_mtime_ns for p in folder.iterdir()} == before


# ---- the matcher --------------------------------------------------------------------------------------------------

def test_max_mean_and_top5_by_hand():
    q = unit(0, 1, 0.5)  # equal to Ann's second vector
    m = fc.match_face(q * 3.0, people())  # not unit length: normalised by the matcher
    assert [x.person for x in m] == ["Ann Example", "Bob Example"]
    ann_cos = np.stack(ANN) @ q
    assert m[0].max == pytest.approx(1.0, abs=1e-6)
    assert m[0].top5 == pytest.approx(float(ann_cos.mean()), abs=1e-6)  # fewer than five vectors: all of them
    assert m[0].mean == pytest.approx(float(people()[0].mean @ q), abs=1e-6)
    assert m[1].max == pytest.approx(0.0, abs=1e-6)


def test_top5_takes_the_five_largest():
    vecs = [unit(0, 1, w) for w in (0.0, 0.1, 0.2, 0.4, 0.8, 1.6, 3.2)]
    p = fc.Person("Ann Example", np.stack(vecs), fc._unit(np.stack(vecs).mean(axis=0)))
    q = unit(0)
    cos = sorted((np.stack(vecs) @ q).tolist(), reverse=True)
    assert fc.match_face(q, [p])[0].top5 == pytest.approx(sum(cos[:5]) / 5, abs=1e-6)


def test_names_below_the_threshold_are_unknown():
    m = [fc.Match("Ann Example", 0.5, 0.2, 0.4), fc.Match("Bob Example", 0.1, 0.0, 0.1)]
    assert fc.name_for(m, 0.5) == "Ann Example"  # at the threshold: named
    assert fc.name_for(m, 0.5001) == "unknown"
    assert fc.name_for([], FACE_MATCH_COSINE_MIN) == "unknown"


def test_the_report_keeps_best_runner_up_and_margin_per_rule():
    r = fc.FaceReport(0.3, ["Ann Example", "Bob Example"])
    r.add([fc.Match("Ann Example", 0.8, 0.5, 0.7), fc.Match("Bob Example", 0.2, 0.6, 0.1)])
    assert r.best["max"] == [0.8] and r.runner_up["max"] == [0.2] and r.margin["max"] == [pytest.approx(0.6)]
    assert r.best["mean"] == [0.6] and r.margin["mean"] == [pytest.approx(0.1)]
    assert r.names["Ann Example"] == 1 and r.rule_agrees == 0  # the mean rule picks Bob
    text = "\n".join(r.lines())
    assert "runner-up" in text and "margin" in text and "Ann Example 1" in text


# ---- the run, with a replaced engine ------------------------------------------------------------------------------

class FakeEngine:
    def __init__(self, faces: list[fc.Face] | None = None, fail: bool = False) -> None:
        self.faces = faces or []
        self.fail = fail
        self.seen: list[int] = []
        self.given: list[fc.Detection] = []

    def analyse(self, data: bytes) -> fc.Detection:
        self.seen.append(len(data))
        if self.fail:
            raise fc.FaceCheckError("the still could not be decoded")
        faces = [dataclasses.replace(f, vector=None if f.vector is None else f.vector.copy()) for f in self.faces]
        self.given.append(fc.Detection(faces, 0, 2.0, [1.0] * sum(f.vector is not None for f in faces)))
        return self.given[-1]


def go_run(engine: Any, seconds: float = 1.2) -> tuple[fc.FaceReport, list[str]]:
    lines: list[str] = []

    async def go() -> fc.FaceReport:
        async with SimBody() as body:
            return await fc.run_face_check(body, engine, people(), seconds=seconds, rate_hz=2.0, max_edge_px=160,
                                           threshold=FACE_MATCH_COSINE_MIN, out=lines.append)

    return run(go()), lines


def test_a_run_on_the_sim_body_names_matches_and_counts_the_rest():
    engine = FakeEngine([fc.Face(120, 150, 0.95, unit(0, 1, 0.4)), fc.Face(150, 150, 0.9, unit(5)),
                         fc.Face(20, 25, 0.8, None)])
    report, lines = go_run(engine)
    assert report.stills == report.asked >= 2 and len(engine.seen) == report.stills and min(engine.seen) > 0
    assert report.with_face == report.stills and report.faces == 3 * report.stills
    assert report.too_small == report.stills
    assert report.names == {"Ann Example": report.stills, "unknown": report.stills}
    assert "Ann Example" in lines[0] and "unknown" in lines[0] and "too small (20x25)" in lines[0]
    assert "next Bob Example" in lines[0] and "120x150" in lines[0]
    assert all(f.vector is None for d in engine.given for f in d.faces)  # every live vector was dropped after use
    assert report.detect_ms and len(report.embed_ms) == 2 * report.stills


def test_no_face_and_undecodable_stills_are_counted():
    report, lines = go_run(FakeEngine())
    assert report.stills >= 2 and report.with_face == 0 and all(line.endswith("no face") for line in lines)
    assert any("best none" in line for line in report.lines())
    report, _ = go_run(FakeEngine(fail=True))
    assert report.undecodable == report.stills >= 2 and "decoded" in "".join(report.reasons)


# ---- the OpenCV engine, with its cv2 calls stubbed ----------------------------------------------------------------

def stub_engine(rows: list[list[float]] | None, decodable: bool = True) -> tuple[fc.OpenCvEngine, dict[str, Any]]:
    calls: dict[str, Any] = {"aligned": 0, "size": None}
    fake_cv2 = SimpleNamespace(IMREAD_COLOR=1,
                               imdecode=lambda arr, flag: np.zeros((640, 480, 3), np.uint8) if decodable else None)
    det = SimpleNamespace(setInputSize=lambda size: calls.__setitem__("size", size),
                          detect=lambda img: (1, None if rows is None else np.array(rows, dtype=np.float32)))

    def align(img: Any, row: Any) -> Any:
        calls["aligned"] += 1
        return np.zeros((112, 112, 3), np.uint8)

    rec = SimpleNamespace(alignCrop=align, feature=lambda crop: (np.arange(DIM, dtype=np.float32) + 1).reshape(1, DIM))
    engine = object.__new__(fc.OpenCvEngine)
    engine._cv2, engine._det, engine._rec = fake_cv2, det, rec
    return engine, calls


def row(w: float, h: float, score: float) -> list[float]:
    return [10, 10, w, h, *([0.0] * 10), score]


def test_the_engine_sizes_the_detector_to_the_still_caps_faces_and_skips_small_ones():
    rows = [row(100, 120, 0.7), row(FACE_MIN_SIZE_PX - 1, 60, 0.99)]
    rows += [row(80, 80, 0.8)] * FACE_CHECK_MAX_FACES
    engine, calls = stub_engine(rows)
    d = engine.analyse(b"jpeg bytes")
    assert calls["size"] == (480, 640)  # width, height of the decoded still
    assert len(d.faces) == FACE_CHECK_MAX_FACES and d.extra == len(rows) - FACE_CHECK_MAX_FACES
    assert d.faces[0].score == pytest.approx(0.99) and d.faces[0].vector is None  # most confident first; too small
    assert calls["aligned"] == FACE_CHECK_MAX_FACES - 1 == len(d.embed_ms)
    assert d.faces[1].vector is not None and d.faces[1].vector.shape == (DIM,)


def test_the_engine_reports_no_face_and_refuses_an_undecodable_still():
    engine, _ = stub_engine(None)
    assert engine.analyse(b"x").faces == []
    engine, _ = stub_engine([], decodable=False)
    with pytest.raises(fc.FaceCheckError, match="decoded"):
        engine.analyse(b"x")


def test_models_that_fail_verification_are_refused(tmp_path):
    with pytest.raises(FaceModelError, match="not installed"):
        fc.load_engine(tmp_path / "models" / "face")
    (tmp_path / "face").mkdir()
    (tmp_path / "face" / "face_detection_yunet_2023mar.onnx").write_bytes(b"not the model")
    with pytest.raises(FaceModelError, match="exactly"):
        fc.load_engine(tmp_path / "face")


def test_a_missing_opencv_is_one_clear_line(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "cv2", None)  # import cv2 now raises ImportError
    with pytest.raises(fc.FaceCheckError, match="OpenCV is not installed"):
        fc.import_cv2()
    monkeypatch.setattr(fc, "verify_folder", lambda folder: {})
    with pytest.raises(fc.FaceCheckError, match="vision"):
        fc.OpenCvEngine(tmp_path)


MODELS = REPO / "data" / "models" / "face"


@pytest.mark.skipif(not MODELS.is_dir(), reason="the face models are not installed on this machine")
def test_the_real_models_find_no_face_in_a_sim_still():
    pytest.importorskip("cv2")
    report, lines = go_run(fc.load_engine(MODELS), seconds=0.6)
    assert report.stills >= 1 and report.faces == 0 and lines[0].endswith("no face")


# ---- seed-check and the CLI ---------------------------------------------------------------------------------------

def test_seed_check_reports_own_and_cross_clusters_and_leave_one_out():
    text = "\n".join(fc.seed_check_lines(people(), FACE_MATCH_COSINE_MIN))
    assert "Ann Example: 3 vectors; cosine to own mean" in text and "Ann Example vs Bob Example" in text
    assert "leave one out" in text and "5 of 5 right" in text


def cli_config(tmp_path: Path) -> Any:
    from brain.config import load_config

    cfg = load_config()
    return dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))


def test_the_cli_refuses_bad_flags_missing_seeds_and_missing_models(tmp_path, capsys):
    cfg = cli_config(tmp_path)
    parser = cli.build_parser(cfg)
    for bad in (["--seconds", str(FACE_CHECK_MAX_S + 1)], ["--rate", "2.5"], ["--threshold", "1.5"],
                ["--body", "toaster"], ["--max-edge", "63"]):
        with pytest.raises(SystemExit):
            parser.parse_args(["face-check", *bad])
    args = parser.parse_args(["face-check", "--body", "sim", "--seconds", "1"])
    assert cli.face_check(args, cfg) == cli.EXIT_REFUSED
    assert "seed manifest is missing" in capsys.readouterr().out
    write_seeds(tmp_path / "faces" / "digikam_seed", {"Ann Example": ANN, "Bob Example": BOB})
    assert cli.face_check(args, cfg) == cli.EXIT_REFUSED
    assert "face models are not installed" in capsys.readouterr().out


def test_the_cli_seed_check_and_a_sim_run_write_nothing(tmp_path, capsys, monkeypatch):
    cfg = cli_config(tmp_path)
    write_seeds(tmp_path / "faces" / "digikam_seed", {"Ann Example": ANN, "Bob Example": BOB})
    before = sorted(p for p in tmp_path.rglob("*"))
    parser = cli.build_parser(cfg)
    assert cli.face_check(parser.parse_args(["face-check", "--seed-check"]), cfg) == 0
    out = capsys.readouterr().out
    assert "Ann Example (3 vectors)" in out and "leave one out" in out
    monkeypatch.setattr(fc, "load_engine", lambda folder: FakeEngine([fc.Face(100, 100, 0.9, unit(3))]))
    args = parser.parse_args(["face-check", "--body", "sim", "--seconds", "1", "--rate", "2", "--threshold", "0.5"])
    assert cli.face_check(args, cfg) == 0
    out = capsys.readouterr().out
    assert "nothing is saved" in out and "Bob Example 1.00" in out and "threshold 0.500" in out
    assert sorted(p for p in tmp_path.rglob("*")) == before  # no still, crop or vector was written
