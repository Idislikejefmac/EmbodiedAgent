"""`face-check`: a development test, before the face cards P3-01 to P3-04 (Jeff, 13 Dec 2026: "face test: yes").

Its question: do the SFace vectors digiKam stored for Jeff and Syd (data/faces/digikam_seed/, written by
tools/digikam_extract.py) match the vectors OpenCV computes from the body's stills? digiKam may crop and align faces
differently, so the scores may not carry over. It asks the body for a still every 1/rate seconds (through the Body
interface, like capture-check), finds faces with YuNet, embeds each with SFace (alignCrop, then feature), and compares
each face with every seeded person by cosine:

    max    the largest cosine to any one of the person's vectors (the rule that names the face)
    mean   the cosine to the person's mean vector (normalised)
    top5   the mean of the person's five largest cosines

A face whose best `max` is below the threshold (FACE_MATCH_COSINE_MIN, OpenCV's published 0.363) is "unknown". The
summary gives, for each rule, the best and the runner-up person's scores and the margin between them: the margin is
the evidence. `--seed-check` needs no camera: it measures how tight digiKam's own clusters are.

Privacy: each still is decoded in memory, measured and dropped; no picture, crop or live vector is written, logged or
sent anywhere, and no model is called. Only the people named in the seed manifest are ever named. Nothing here emits
an event. The seed folder is read only, never written.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
import os
import re
import stat
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from ..body.base import Body, BodyBusy, BodyError, BodyTimeout, BodyUnavailable
from ..limits import (FACE_CHECK_MAX_FACES, FACE_DETECT_SCORE_MIN, FACE_MIN_SIZE_PX, FACE_SEED_FILE_MAX_BYTES,
                      FACE_SEED_PEOPLE_MAX, FACE_SEED_VECTORS_MAX)
from ..voice.modelstore import is_link
from .capturecheck import percentile
from .facemodel import DETECTOR_FILE, EMBEDDING_LENGTH, RECOGNIZER_FILE, verify_folder

MANIFEST = "manifest.json"
TOP_K = 5  # the "top5" rule
NORM_MIN, NORM_MAX = 0.99, 1.01  # a seed vector must be about unit length (as the extractor checked)
YUNET_NMS = 0.3  # YuNet's non-maximum suppression threshold (the OpenCV Zoo default)
YUNET_TOP_K = 5000  # candidates YuNet keeps before suppression (the OpenCV Zoo default)
PROGRESS_EVERY_S = 10.0
RULES = ("max", "mean", "top5")
_SEED_FILE_RE = re.compile(r"^[a-z0-9_]{1,100}\.json$")
OPENCV_HINT = ("OpenCV is not installed; face-check needs the optional 'vision' extra "
               "(.\\.venv\\Scripts\\python -m pip install -e .[vision])")


class FaceCheckError(ValueError):
    """face-check cannot run. `str(e)` is the one line to show."""


# ---- the seeds ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Person:
    name: str
    vectors: np.ndarray  # (n, 128) float32, each unit length
    mean: np.ndarray  # (128,) the normalised mean


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if not math.isfinite(n) or n == 0.0:
        raise FaceCheckError("a vector has no length")
    return (v / n).astype(np.float32)


def _read_json(path: Path, what: str) -> Any:
    try:
        st = os.lstat(path)
    except OSError:
        raise FaceCheckError(f"{what} is missing: {path}") from None
    if is_link(st) or not stat.S_ISREG(st.st_mode):
        raise FaceCheckError(f"{what} {path.name} is a link or not a regular file; refusing")
    if st.st_size > FACE_SEED_FILE_MAX_BYTES:
        raise FaceCheckError(f"{what} {path.name} is {st.st_size} bytes; more than {FACE_SEED_FILE_MAX_BYTES} is refused")
    try:
        with open(path, "rb") as f:
            data = f.read(FACE_SEED_FILE_MAX_BYTES + 1)
    except OSError as e:
        raise FaceCheckError(f"{what} cannot be read ({e.strerror or type(e).__name__})") from None
    if len(data) > FACE_SEED_FILE_MAX_BYTES:
        raise FaceCheckError(f"{what} {path.name} grew while it was read; refusing")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise FaceCheckError(f"{what} {path.name} is not valid JSON") from None


def decode_vectors(raw: Any, who: str) -> np.ndarray:
    """The `embeddings` block of a seed file: base64 of 128 little-endian float32, each about unit length."""
    if not isinstance(raw, dict) or not isinstance(raw.get("vectors"), list):
        raise FaceCheckError(f"the seed for {who} has no embeddings list")
    items = raw["vectors"]
    if not items:
        raise FaceCheckError(f"the seed for {who} has no vectors")
    if len(items) > FACE_SEED_VECTORS_MAX:
        raise FaceCheckError(f"the seed for {who} has {len(items)} vectors; more than {FACE_SEED_VECTORS_MAX} is refused")
    out = np.empty((len(items), EMBEDDING_LENGTH), dtype=np.float32)
    for i, item in enumerate(items):
        try:
            blob = base64.b64decode(item, validate=True) if isinstance(item, str) else b""
        except (binascii.Error, ValueError):
            blob = b""
        if len(blob) != EMBEDDING_LENGTH * 4:
            raise FaceCheckError(f"vector {i} of {who} is not {EMBEDDING_LENGTH} float32 values")
        v = np.frombuffer(blob, dtype="<f4")
        norm = float(np.linalg.norm(v))
        if not np.all(np.isfinite(v)) or not NORM_MIN <= norm <= NORM_MAX:
            raise FaceCheckError(f"vector {i} of {who} is not a unit-length vector of finite numbers")
        out[i] = v / norm
    return out


def load_seeds(folder: Path) -> list[Person]:
    """Read the seed manifest and each person's file (read only). Refuses anything odd; never writes."""
    manifest = _read_json(folder / MANIFEST, "the seed manifest")
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list) or not files:
        raise FaceCheckError(f"the seed manifest in {folder} lists no people")
    if len(files) > FACE_SEED_PEOPLE_MAX:
        raise FaceCheckError(f"the seed manifest lists {len(files)} people; more than {FACE_SEED_PEOPLE_MAX} is refused")
    people: list[Person] = []
    for entry in files:
        name = entry.get("person") if isinstance(entry, dict) else None
        file = entry.get("file") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or not name.isprintable():
            raise FaceCheckError("the seed manifest has an entry without a usable person name")
        if not isinstance(file, str) or not _SEED_FILE_RE.match(file):
            raise FaceCheckError(f"the seed manifest names an unusable file for {name}")
        data = _read_json(folder / file, "the seed file")
        if not isinstance(data, dict) or data.get("person") != name:
            raise FaceCheckError(f"the seed file {file} is not the one for {name}")
        if any(p.name == name for p in people):
            raise FaceCheckError(f"{name} is in the seed manifest twice")
        vectors = decode_vectors(data.get("embeddings"), name)
        people.append(Person(name, vectors, _unit(vectors.mean(axis=0))))
    return people


# ---- the matcher --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Match:
    person: str
    max: float
    mean: float
    top5: float

    def score(self, rule: str) -> float:
        return float(getattr(self, rule))


def match_face(vector: np.ndarray, people: list[Person]) -> list[Match]:
    """Every person's three scores for one face vector (normalised here), the best `max` first."""
    v = _unit(np.asarray(vector, dtype=np.float32).reshape(-1))
    out = []
    for p in people:
        cos = p.vectors @ v
        k = min(TOP_K, len(cos))
        top = np.partition(cos, len(cos) - k)[len(cos) - k:]
        out.append(Match(p.name, float(cos.max()), float(p.mean @ v), float(top.mean())))
    return sorted(out, key=lambda m: m.max, reverse=True)


def name_for(matches: list[Match], threshold: float) -> str:
    """The best person by the `max` rule, or "unknown" below the threshold (or with no people)."""
    return matches[0].person if matches and matches[0].max >= threshold else "unknown"


# ---- the face engine (OpenCV) -------------------------------------------------------------------------------------

@dataclass
class Face:
    width_px: int
    height_px: int
    score: float
    vector: np.ndarray | None  # None: too small to match


@dataclass
class Detection:
    faces: list[Face]
    extra: int  # faces found beyond FACE_CHECK_MAX_FACES (counted, not matched)
    detect_ms: float
    embed_ms: list[float]


class FaceEngine(Protocol):
    def analyse(self, data: bytes) -> Detection: ...


def import_cv2() -> Any:
    """OpenCV, imported only when needed so the brain starts without it."""
    try:
        import cv2  # optional dependency: imported here, inside the function, so the brain starts without it
        return cv2
    except ImportError:
        raise FaceCheckError(OPENCV_HINT) from None


class OpenCvEngine:
    """YuNet and SFace, loaded from the bytes `verify_folder` just checked (never re-read from disk)."""

    def __init__(self, model_dir: Path, *, detect_score_min: float = FACE_DETECT_SCORE_MIN) -> None:
        files = verify_folder(model_dir)  # raises FaceModelError (a ValueError) with its one line
        cv2 = import_cv2()
        self._cv2 = cv2
        cv_log = getattr(getattr(cv2, "utils", None), "logging", None)
        set_level = getattr(cv_log, "setLogLevel", None)
        if callable(set_level):
            set_level(getattr(cv_log, "LOG_LEVEL_ERROR", 2))  # errors only: OpenCV's backend warnings are noise here
        empty = np.empty(0, dtype=np.uint8)
        self._det = cv2.FaceDetectorYN.create("onnx", np.frombuffer(files[DETECTOR_FILE], np.uint8), empty, (320, 320),
                                              detect_score_min, YUNET_NMS, YUNET_TOP_K)
        self._rec = cv2.FaceRecognizerSF.create("onnx", np.frombuffer(files[RECOGNIZER_FILE], np.uint8), empty)
        del files

    def analyse(self, data: bytes) -> Detection:
        cv2 = self._cv2
        t0 = time.perf_counter()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise FaceCheckError("the still could not be decoded")
        try:
            h, w = img.shape[:2]
            self._det.setInputSize((w, h))
            _, rows = self._det.detect(img)
            detect_ms = (time.perf_counter() - t0) * 1000
            rows = [] if rows is None else sorted(rows, key=lambda r: float(r[14]), reverse=True)
            faces: list[Face] = []
            embed_ms: list[float] = []
            for row in rows[:FACE_CHECK_MAX_FACES]:
                fw, fh = int(round(float(row[2]))), int(round(float(row[3])))
                vector = None
                if min(fw, fh) >= FACE_MIN_SIZE_PX:
                    t1 = time.perf_counter()
                    crop = self._rec.alignCrop(img, row)
                    vector = np.asarray(self._rec.feature(crop), dtype=np.float32).reshape(-1).copy()
                    del crop
                    embed_ms.append((time.perf_counter() - t1) * 1000)
                faces.append(Face(fw, fh, float(row[14]), vector))
            return Detection(faces, max(0, len(rows) - FACE_CHECK_MAX_FACES), detect_ms, embed_ms)
        finally:
            del img


def load_engine(model_dir: Path) -> FaceEngine:
    return OpenCvEngine(model_dir)


# ---- the run ------------------------------------------------------------------------------------------------------

def _dist(values: list[float]) -> str:
    if not values:
        return "none"
    return (f"median {percentile(values, 50):.3f}, p10 {percentile(values, 10):.3f}, p90 {percentile(values, 90):.3f} "
            f"(n {len(values)})")


@dataclass
class FaceReport:
    threshold: float
    people: list[str]
    asked: int = 0
    stills: int = 0
    with_face: int = 0
    faces: int = 0
    too_small: int = 0
    extra: int = 0
    undecodable: int = 0
    busy: int = 0
    failed: int = 0
    names: Counter[str] = field(default_factory=Counter)
    best: dict[str, list[float]] = field(default_factory=lambda: {r: [] for r in RULES})
    runner_up: dict[str, list[float]] = field(default_factory=lambda: {r: [] for r in RULES})
    margin: dict[str, list[float]] = field(default_factory=lambda: {r: [] for r in RULES})
    rule_agrees: int = 0  # faces where all three rules pick the same best person
    detect_ms: list[float] = field(default_factory=list)
    embed_ms: list[float] = field(default_factory=list)
    reasons: Counter[str] = field(default_factory=Counter)
    seconds: float = 0.0

    def add(self, matches: list[Match]) -> None:
        self.names[name_for(matches, self.threshold)] += 1
        picks = set()
        for rule in RULES:
            ranked = sorted((m.score(rule) for m in matches), reverse=True)
            picks.add(max(matches, key=lambda m: m.score(rule)).person)
            self.best[rule].append(ranked[0])
            if len(ranked) > 1:
                self.runner_up[rule].append(ranked[1])
                self.margin[rule].append(ranked[0] - ranked[1])
        self.rule_agrees += len(picks) == 1

    def lines(self) -> list[str]:
        def ms(v: list[float]) -> str:
            return "none" if not v else f"median {percentile(v, 50):.0f} ms, p95 {percentile(v, 95):.0f} ms"

        matched = sum(self.names.values())
        out = [f"{self.seconds:.0f} s: {self.asked} asked, {self.stills} stills, {self.with_face} with a face, "
               f"{self.busy} busy, {self.failed} failed, {self.undecodable} not decodable",
               f"faces: {self.faces} found, {matched} matched, {self.too_small} smaller than {FACE_MIN_SIZE_PX} px, "
               f"{self.extra} beyond {FACE_CHECK_MAX_FACES} a still",
               "named (max rule, threshold " + f"{self.threshold:.3f}): "
               + (", ".join(f"{k} {v}" for k, v in self.names.most_common()) or "none")]
        for rule in RULES:
            out.append(f"{rule:>4}: best {_dist(self.best[rule])}")
            out.append(f"      runner-up {_dist(self.runner_up[rule])}")
            out.append(f"      margin (best minus runner-up) {_dist(self.margin[rule])}")
        if matched:
            out.append(f"the three rules pick the same person for {self.rule_agrees} of {matched} faces")
        out.append(f"timing: detection {ms(self.detect_ms)}; embedding a face {ms(self.embed_ms)}")
        if self.reasons:
            out.append("refusals and failures: " + "; ".join(f"{k} x{v}" for k, v in self.reasons.most_common(8)))
        return out


def still_line(elapsed: float, detection: Detection, results: list[tuple[Face, list[Match] | None]],
               threshold: float) -> str:
    if not results:
        return f"{elapsed:6.1f} s: no face"
    parts = []
    for face, matches in results:
        size = f"{face.width_px}x{face.height_px}"
        if matches is None:
            parts.append(f"too small ({size})")
            continue
        best = matches[0]
        nxt = f"; next {matches[1].person} {matches[1].max:.2f}" if len(matches) > 1 else ""
        parts.append(f"{name_for(matches, threshold)} {best.max:.2f} (max {best.max:.2f} mean {best.mean:.2f} "
                     f"top5 {best.top5:.2f}{nxt}) {size}")
    extra = f" (+{detection.extra} more)" if detection.extra else ""
    return f"{elapsed:6.1f} s: {len(results)} face{'s' if len(results) != 1 else ''}{extra}: " + " | ".join(parts)


async def run_face_check(body: Body, engine: FaceEngine, people: list[Person], *, seconds: float, rate_hz: float,
                         max_edge_px: int, threshold: float, out: Callable[[str], None] = print,
                         clock: Callable[[], float] = time.monotonic) -> FaceReport:
    """One still every 1/rate_hz seconds for `seconds`; every face found is matched and printed, then dropped."""
    report = FaceReport(threshold, [p.name for p in people])
    period = 1.0 / rate_hz
    start = clock()
    next_at = start
    while True:
        now = clock()
        if now - start >= seconds:
            break
        if now < next_at:
            await asyncio.sleep(next_at - now)
        next_at = max(next_at + period, clock())
        report.asked += 1
        try:
            image = await body.capture_image(max_edge_px=max_edge_px)
        except BodyBusy as e:
            report.busy += 1
            report.reasons[f"busy: {str(e)[:80]}"] += 1
            continue
        except BodyTimeout:
            report.failed += 1
            report.reasons["timeout"] += 1
            continue
        except BodyUnavailable as e:
            report.failed += 1
            report.reasons[f"unavailable: {str(e)[:80]}"] += 1
            await asyncio.sleep(min(period, 1.0))
            continue
        except BodyError as e:
            report.failed += 1
            report.reasons[f"{e.code}: {str(e)[:80]}"] += 1
            continue
        report.stills += 1
        data = image.data
        del image  # only the bytes are needed, and only until they are decoded
        try:
            detection = engine.analyse(data)
        except FaceCheckError as e:
            report.undecodable += 1
            report.reasons[str(e)[:80]] += 1
            continue
        finally:
            del data
        report.detect_ms.append(detection.detect_ms)
        report.embed_ms.extend(detection.embed_ms)
        report.extra += detection.extra
        results: list[tuple[Face, list[Match] | None]] = []
        for face in detection.faces:
            report.faces += 1
            if face.vector is None:
                report.too_small += 1
                results.append((face, None))
                continue
            matches = match_face(face.vector, people)
            face.vector = None  # the live vector is not kept past its scores
            report.add(matches)
            results.append((face, matches))
        if detection.faces:
            report.with_face += 1
        out(still_line(clock() - start, detection, results, threshold))
        del detection, results
    report.seconds = clock() - start
    return report


# ---- seed-check ---------------------------------------------------------------------------------------------------

def seed_check_lines(people: list[Person], threshold: float) -> list[str]:
    """How tight digiKam's own clusters are: no camera, no model; numbers only."""
    out = []
    for p in people:
        own_mean = p.vectors @ p.mean
        gram = p.vectors @ p.vectors.T
        pairs = gram[np.triu_indices(len(p.vectors), k=1)].tolist()
        out.append(f"{p.name}: {len(p.vectors)} vectors; cosine to own mean {_dist(own_mean.tolist())}; "
                   f"pairwise {_dist(pairs)}")
    for i, a in enumerate(people):
        for b in people[i + 1:]:
            cross = (a.vectors @ b.vectors.T).ravel().tolist()
            out.append(f"{a.name} vs {b.name}: pairwise {_dist(cross)}, max {max(cross):.3f}; mean to mean "
                       f"{float(a.mean @ b.mean):.3f}")
            out.append(f"  {a.name}'s vectors to {b.name}'s mean {_dist((a.vectors @ b.mean).tolist())}")
            out.append(f"  {b.name}'s vectors to {a.name}'s mean {_dist((b.vectors @ a.mean).tolist())}")
    if len(people) > 1:  # leave one out: would each seed vector be named right by the max rule, the others as the seed?
        right = wrong = unknown = 0
        for i, p in enumerate(people):
            for j in range(len(p.vectors)):
                v = p.vectors[j]
                best_name, best = "", -2.0
                for q in people:
                    cos = q.vectors @ v
                    if q is p:
                        cos = np.delete(cos, j)
                    if len(cos) and float(cos.max()) > best:
                        best_name, best = q.name, float(cos.max())
                if best < threshold:
                    unknown += 1
                elif best_name == p.name:
                    right += 1
                else:
                    wrong += 1
        total = right + wrong + unknown
        out.append(f"leave one out (max rule, threshold {threshold:.3f}): {right} of {total} right, {wrong} wrong, "
                   f"{unknown} unknown")
    return out
