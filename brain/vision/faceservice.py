"""The face service (card P3-02, docs/faces.md "The face service"): an image in, and for each face a box, five landmarks,
a quality score and (only when the face is big and clear enough) a unit-length embedding out.

    FaceBackend      the interface a detector plus recogniser implements: detect(image), embed(image, face)
    FaceService      checks a backend's output, scores quality, applies the floors, never raises for a bad face
    FakeBackend      a scripted backend for tests (no model)
    FaceResult       one face: status "ok", "too_small", "low_quality" or "error", and the embedding only for "ok"

Images are numpy arrays, height x width x 3, uint8, in BGR order (OpenCV's own order; every decoder here gives that).
The service knows nothing about where an image came from, so it is body-agnostic. It writes nothing, logs no pixel or
vector and uses no network. A backend's numbers are untrusted: boxes and landmarks are checked, embeddings must be
finite and not empty, and are made unit length here. A face the floors refuse never gets an embedding (R-ID-12).
Landmark order is YuNet's: the subject's right eye (left in the picture), left eye, nose tip, right and left mouth corner.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import numpy as np

from ..limits import (FACE_BLUR_MIN, FACE_BRIGHTNESS_MAX, FACE_BRIGHTNESS_MIN, FACE_EMBED_NORM_MIN, FACE_FRONTAL_MIN,
                      FACE_LANDMARK_MARGIN, FACE_MIN_WIDTH_PX, FACE_QUALITY_CROP_PX, FACE_YAW_OFFSET_MAX_RATIO,
                      FACES_PER_IMAGE_MAX)

OK = "ok"
TOO_SMALL = "too_small"
LOW_QUALITY = "low_quality"
ERROR = "error"
LANDMARKS = 5


class FaceServiceError(ValueError):
    """The service cannot run or was given a bad image. `str(e)` is the one line to show; it never holds pixels."""


@dataclass(frozen=True)
class FaceBox:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class FaceDetection:
    """What a backend's detector found for one face. `native` is the backend's own record, handed back to `embed`."""

    box: FaceBox
    landmarks: tuple[tuple[float, float], ...]  # five (x, y) points, image pixels
    score: float  # the detector's confidence, 0 to 1
    native: Any = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class FaceQuality:
    width_px: int
    blur: float  # noise-corrected Laplacian variance (blur_measure); low is blurred
    brightness: float  # mean grey level, 0 to 255
    frontal: float  # 0 (turned away) to 1 (facing the camera)
    score: float  # 0 to 1, the weakest of the four, each scaled so that its floor is 0.5 (more is better)


@dataclass(frozen=True)
class FaceResult:
    box: FaceBox
    landmarks: tuple[tuple[float, float], ...]
    detect_score: float
    quality: FaceQuality
    status: str  # OK, TOO_SMALL, LOW_QUALITY or ERROR
    reason: str  # "" for OK; otherwise a short plain reason
    embedding: np.ndarray | None = field(default=None, repr=False)  # unit length, float32; only when status is OK


@dataclass(frozen=True)
class FaceAnalysis:
    faces: list[FaceResult]
    extra: int  # faces found beyond FACES_PER_IMAGE_MAX (counted, not analysed)
    invalid: int  # detections the backend gave that failed the checks and were dropped


@runtime_checkable
class FaceBackend(Protocol):
    name: str
    embed_dim: int

    def detect(self, image: np.ndarray) -> list[FaceDetection]: ...

    def embed(self, image: np.ndarray, face: FaceDetection) -> np.ndarray: ...


# ---- image and detection checks -----------------------------------------------------------------------------------

def check_image(image: object) -> np.ndarray:
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3
            or image.shape[0] < 1 or image.shape[1] < 1):
        raise FaceServiceError("the image must be a height x width x 3 uint8 array")
    return image


def valid_detection(det: FaceDetection, width: int, height: int) -> bool:
    """Box inside the image with a size, five finite landmarks near the box, a score from 0 to 1."""
    b = det.box
    if not isinstance(b, FaceBox) or b.w <= 0 or b.h <= 0 or b.x < 0 or b.y < 0 or b.x + b.w > width or b.y + b.h > height:
        return False
    if not isinstance(det.score, float | int) or not math.isfinite(det.score) or not 0.0 <= det.score <= 1.0:
        return False
    if len(det.landmarks) != LANDMARKS:
        return False
    mx, my = b.w * FACE_LANDMARK_MARGIN, b.h * FACE_LANDMARK_MARGIN
    for p in det.landmarks:
        if len(p) != 2 or not all(isinstance(v, float | int) and math.isfinite(v) for v in p):
            return False
        if not (b.x - mx <= p[0] <= b.x + b.w + mx and b.y - my <= p[1] <= b.y + b.h + my):
            return False
    return True


# ---- quality ------------------------------------------------------------------------------------------------------

def _grey(image: np.ndarray) -> np.ndarray:
    b, g, r = (image[..., i].astype(np.float32) for i in range(3))
    return np.asarray(0.114 * b + 0.587 * g + 0.299 * r, dtype=np.float32)


def _resize_square(a: np.ndarray, side: int) -> np.ndarray:
    """Resize a 2-D float array to side x side, numpy only: area averaging along an axis that shrinks (so sensor noise
    in a large face is averaged away, not sampled), bilinear along one that grows."""
    for axis in (0, 1):
        a = np.moveaxis(a, axis, 0)
        n = a.shape[0]
        if n > side:
            total = np.concatenate([np.zeros((1, a.shape[1])), np.cumsum(a, axis=0, dtype=np.float64)])
            edges = np.arange(side + 1) * (n / side)
            lo = np.minimum(edges.astype(np.intp), n - 1)
            at = total[lo] + (edges - lo)[:, None] * (total[lo + 1] - total[lo])
            a = np.diff(at, axis=0) / (n / side)
        else:
            pos = np.clip((np.arange(side) + 0.5) * (n / side) - 0.5, 0, n - 1)
            lo = pos.astype(np.intp)
            frac = (pos - lo)[:, None]
            a = a[lo] * (1 - frac) + a[np.minimum(lo + 1, n - 1)] * frac
        a = np.moveaxis(a, 0, axis)
    return np.asarray(a, dtype=np.float32)


def laplacian_variance(grey: np.ndarray) -> float:
    """Variance of the 4-neighbour Laplacian of a 2-D array; low for a blurred or flat picture."""
    if grey.shape[0] < 3 or grey.shape[1] < 3:
        return 0.0
    c = grey[1:-1, 1:-1]
    lap = grey[:-2, 1:-1] + grey[2:, 1:-1] + grey[1:-1, :-2] + grey[1:-1, 2:] - 4.0 * c
    return float(lap.var())


def noise_sigma(grey: np.ndarray) -> float:
    """The noise level of a 2-D array, from the median size of a filter that cancels smooth shading and straight edges
    (Immerkaer's mask); the median keeps the few textured pixels from counting as noise."""
    if grey.shape[0] < 3 or grey.shape[1] < 3:
        return 0.0
    rows = grey[:-2] - 2.0 * grey[1:-1] + grey[2:]
    mask = rows[:, :-2] - 2.0 * rows[:, 1:-1] + rows[:, 2:]
    return float(np.median(np.abs(mask))) / (6.0 * 0.6745)


_NOISE_PROBE_MAX_PX = 8 * FACE_QUALITY_CROP_PX  # a longer axis is probed at this length and the result scaled


def _sharpness(grey: np.ndarray) -> float:
    """Laplacian variance after resampling to FACE_QUALITY_CROP_PX and smoothing 3x3."""
    small = _resize_square(grey, FACE_QUALITY_CROP_PX)
    rows = (small[:-2] + 2.0 * small[1:-1] + small[2:]) / 4.0
    return laplacian_variance((rows[:, :-2] + 2.0 * rows[:, 1:-1] + rows[:, 2:]) / 4.0)


def _noise_gain(shape: tuple[int, ...]) -> float:
    """What white noise of variance 1 in a crop of `shape` adds to `_sharpness`, found by running it on such noise
    (a fixed seed, so the same crop size always gives the same number)."""
    h, w = (min(n, _NOISE_PROBE_MAX_PX) for n in shape)
    probe = np.random.default_rng(0).standard_normal((h, w), dtype=np.float32)
    return _sharpness(probe) * (h / shape[0]) * (w / shape[1])  # area averaging: variance falls as 1 / length


def blur_measure(grey: np.ndarray) -> float:
    """Sharpness of a grey face crop, low when blurred, with noise taken out: the noise level is estimated on the crop's
    own pixels, and what that much noise alone would give is subtracted."""
    if grey.shape[0] < 3 or grey.shape[1] < 3:
        return 0.0
    return max(0.0, _sharpness(grey) - _noise_gain(grey.shape) * noise_sigma(grey) ** 2)


def frontalness(landmarks: tuple[tuple[float, float], ...]) -> float:
    """0 to 1 from the landmarks: how centred the nose and mouth are between the eyes (turned heads score low);
    upside down or with the eyes on top of each other scores 0."""
    (rx, ry), (lx, ly), (nx, ny), (mrx, mry), (mlx, mly) = landmarks
    eye_dx = abs(lx - rx)
    mid_x, mid_y = (lx + rx) / 2, (ly + ry) / 2
    if eye_dx < 1e-6 or ny <= mid_y or (mry + mly) / 2 <= ny:
        return 0.0
    nose_off = abs(nx - mid_x) / eye_dx
    mouth_off = abs((mrx + mlx) / 2 - mid_x) / eye_dx
    return float(max(0.0, 1.0 - ((nose_off + mouth_off) / 2) / FACE_YAW_OFFSET_MAX_RATIO))


def measure_quality(image: np.ndarray, det: FaceDetection) -> FaceQuality:
    b = det.box
    grey = _grey(image[b.y:b.y + b.h, b.x:b.x + b.w])
    blur = blur_measure(grey)
    brightness = float(grey.mean())
    frontal = frontalness(det.landmarks)
    size_s = min(1.0, b.w / (2 * FACE_MIN_WIDTH_PX))
    blur_s = min(1.0, blur / (2 * FACE_BLUR_MIN))
    bright_s = max(0.0, min(1.0, brightness / (2 * FACE_BRIGHTNESS_MIN), (255.0 - brightness) / (2 * (255.0 - FACE_BRIGHTNESS_MAX))))
    frontal_s = min(1.0, frontal / (2 * FACE_FRONTAL_MIN))
    return FaceQuality(b.w, blur, brightness, frontal, float(min(size_s, blur_s, bright_s, frontal_s)))


def refusal(q: FaceQuality) -> tuple[str, str]:
    """(status, reason) for a measured face: "too_small" and "low_quality" refuse an embedding."""
    if q.width_px < FACE_MIN_WIDTH_PX:
        return TOO_SMALL, f"{q.width_px} px wide; at least {FACE_MIN_WIDTH_PX} needed"
    if q.brightness < FACE_BRIGHTNESS_MIN:
        return LOW_QUALITY, "too dark"
    if q.brightness > FACE_BRIGHTNESS_MAX:
        return LOW_QUALITY, "too bright"
    if q.blur < FACE_BLUR_MIN:  # after the light: a dim face has little contrast, and "too dark" says why
        return LOW_QUALITY, "blurred"
    if q.frontal < FACE_FRONTAL_MIN:
        return LOW_QUALITY, "turned away"
    return OK, ""


def clean_embedding(raw: object, dim: int) -> np.ndarray:
    """A backend's vector as a unit-length float32 array of `dim` values; ValueError if it is not one."""
    try:
        v = np.asarray(raw, dtype=np.float64).reshape(-1)
    except (TypeError, ValueError):
        raise ValueError("embedding is not numbers") from None
    if v.shape[0] != dim:
        raise ValueError(f"embedding has {v.shape[0]} values, expected {dim}")
    if not np.all(np.isfinite(v)):
        raise ValueError("embedding has values that are not finite")
    n = float(np.linalg.norm(v))
    if n < FACE_EMBED_NORM_MIN:
        raise ValueError("embedding is empty")
    return np.asarray(v / n, dtype=np.float32)


# ---- the service --------------------------------------------------------------------------------------------------

class FaceService:
    def __init__(self, backend: FaceBackend) -> None:
        self.backend = backend

    def analyse(self, image: np.ndarray) -> FaceAnalysis:
        """Find the faces in `image` (most confident first), score each, and embed only the ones that pass the floors.
        A bad face never raises: it carries a status and a reason. A bad image raises FaceServiceError."""
        check_image(image)
        height, width = image.shape[:2]
        try:
            found = list(self.backend.detect(image))
        except FaceServiceError:
            raise
        except Exception as e:  # broad-except: a backend failure is one line for the caller, not a crash
            raise FaceServiceError(f"the face detector failed ({type(e).__name__})") from None
        good = [d for d in found if valid_detection(d, width, height)]
        invalid = len(found) - len(good)
        good.sort(key=lambda d: d.score, reverse=True)
        extra = max(0, len(good) - FACES_PER_IMAGE_MAX)
        faces: list[FaceResult] = []
        for det in good[:FACES_PER_IMAGE_MAX]:
            q = measure_quality(image, det)
            status, reason = refusal(q)
            vector: np.ndarray | None = None
            if status == OK:
                try:
                    vector = clean_embedding(self.backend.embed(image, det), self.backend.embed_dim)
                except ValueError as e:
                    status, reason = ERROR, str(e)[:100]
                except Exception as e:  # broad-except: a model failure on one face leaves that face without a vector
                    status, reason = ERROR, f"the face embedder failed ({type(e).__name__})"
            faces.append(FaceResult(det.box, det.landmarks, float(det.score), q, status, reason, vector))
        return FaceAnalysis(faces, extra, invalid)


# ---- a fake backend for tests -------------------------------------------------------------------------------------

class FakeBackend:
    """Returns the detections it was given, and for `embed` a vector from `vectors` (or a fixed unit vector)."""

    name = "fake"

    def __init__(self, detections: list[FaceDetection] | None = None, *, embed_dim: int = 128,
                 vectors: list[Any] | None = None) -> None:
        self.embed_dim = embed_dim
        self.detections = list(detections or [])
        self.vectors = list(vectors or [])
        self.detect_calls = 0
        self.embed_calls = 0

    def detect(self, image: np.ndarray) -> list[FaceDetection]:
        self.detect_calls += 1
        return list(self.detections)

    def embed(self, image: np.ndarray, face: FaceDetection) -> np.ndarray:
        self.embed_calls += 1
        if self.vectors:
            return np.asarray(self.vectors[(self.embed_calls - 1) % len(self.vectors)])
        v = np.zeros(self.embed_dim, dtype=np.float32)
        v[0] = 1.0
        return v


def frontal_landmarks(x: int, y: int, w: int, h: int) -> tuple[tuple[float, float], ...]:
    """Five landmarks of a facing-the-camera face in box (x, y, w, h), YuNet's order; for tests and the fake."""
    return ((x + 0.30 * w, y + 0.38 * h), (x + 0.70 * w, y + 0.38 * h), (x + 0.50 * w, y + 0.58 * h),
            (x + 0.34 * w, y + 0.78 * h), (x + 0.66 * w, y + 0.78 * h))
