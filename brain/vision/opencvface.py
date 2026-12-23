"""The OpenCV face backend (card P3-02): YuNet detects, SFace embeds. Models come from the pinned, hash-checked folder
(brain/vision/facemodel.py) and are loaded from the checked bytes, never re-read from disk. The brain never downloads.

Alignment is SFace's own `alignCrop` on the five YuNet landmarks, the same path `face-check` used when live vectors were
shown to match the digiKam seed vectors (13 Dec 2026); it is not changed here. OpenCV is an optional dependency
(the `vision` extra): imported inside functions so the brain starts without it.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import numpy as np

from ..limits import (FACE_DETECT_COARSE_EDGE_LARGE_PX, FACE_DETECT_COARSE_EDGE_SMALL_PX, FACE_DETECT_ONE_PASS_EDGE_PX,
                      FACE_DETECT_SCORE_MIN, FACE_DETECT_TRUSTED_MAX_PX, FACE_IMAGE_FILE_MAX_BYTES, FACE_IMAGE_MAX_PIXELS,
                      FACE_MERGE_CONTAINED, FACE_MERGE_IOU, FACE_ROTATION_COS_MIN, FACE_ROTATION_TEST_DEG)
from .faceservice import FaceBackend, FaceBox, FaceDetection, FaceService, FaceServiceError, clean_embedding
from .facemodel import DETECTOR_FILE, EMBEDDING_LENGTH, RECOGNIZER_FILE, verify_folder

YUNET_NMS = 0.3  # YuNet's non-maximum suppression threshold (the OpenCV Zoo default)
YUNET_TOP_K = 5000  # candidates YuNet keeps before suppression (the OpenCV Zoo default)
OPENCV_HINT = ("OpenCV is not installed; the face service needs the optional 'vision' extra "
               "(.\\.venv\\Scripts\\python -m pip install -e .[vision])")
SUFFIXES = (".jpg", ".jpeg", ".png")


def import_cv2() -> Any:
    try:
        import cv2  # optional dependency: imported here, inside the function, so the brain starts without it
        return cv2
    except ImportError:
        raise FaceServiceError(OPENCV_HINT) from None


def header_size(data: bytes) -> tuple[int, int]:
    """(width, height) read from a JPEG or PNG header without decoding; FaceServiceError if neither or odd."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24 and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if data[:2] == b"\xff\xd8":
        i, n = 2, len(data)
        while i + 4 <= n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker == 0xFF:
                i += 1
                continue
            if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if marker in (0xD9, 0xDA):
                break
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2) and i + 9 <= n:
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return int(w), int(h)
            i += 2 + max(2, length)
    raise FaceServiceError("not a JPEG or PNG picture the service can size")


def decode_image(data: bytes) -> np.ndarray:
    """Bytes of a JPEG or PNG as a BGR uint8 array. The size is read from the header and capped before any decoding."""
    if len(data) > FACE_IMAGE_FILE_MAX_BYTES:
        raise FaceServiceError(f"{len(data)} bytes is over the {FACE_IMAGE_FILE_MAX_BYTES} byte limit")
    w, h = header_size(data)
    if w < 1 or h < 1 or w * h > FACE_IMAGE_MAX_PIXELS:
        raise FaceServiceError(f"{w}x{h} pixels is over the {FACE_IMAGE_MAX_PIXELS} pixel limit")
    cv2 = import_cv2()
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise FaceServiceError("the picture could not be decoded")
    return np.asarray(img, dtype=np.uint8)


def _same_face(a: np.ndarray, b: np.ndarray, b_trusted: bool) -> bool:
    """Whether rows `a` (already kept) and `b` (x, y, w, h first) are one face."""
    ix = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    iy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return False
    inter, area_a, area_b = ix * iy, a[2] * a[3], b[2] * b[3]
    if inter > FACE_MERGE_IOU * (area_a + area_b - inter):
        return True
    return not b_trusted and inter > FACE_MERGE_CONTAINED * min(area_a, area_b)  # a wrong box inside (or round) a face


def detect_rows(cv2: Any, detector: Any, image: np.ndarray) -> list[np.ndarray]:
    """YuNet's rows (box, five landmarks, score) in `image`'s own pixels. A picture over FACE_DETECT_ONE_PASS_EDGE_PX is
    also searched on shrunk copies (large faces), and the passes are merged: boxes YuNet can be trusted on first, then by
    score. A row with a number that is not finite is passed on from the full-size pass for the caller to refuse."""
    h, w = image.shape[:2]
    long_edge = max(h, w)
    coarse = (FACE_DETECT_COARSE_EDGE_LARGE_PX, FACE_DETECT_COARSE_EDGE_SMALL_PX)
    edges = [e for e in coarse if e < long_edge] if long_edge > FACE_DETECT_ONE_PASS_EDGE_PX else []
    detector.setInputSize((w, h))
    _, rows = detector.detect(image)
    full = [] if rows is None else list(rows)
    if not edges:
        return full
    found: list[tuple[bool, np.ndarray]] = []  # (trusted, row in original pixels)
    bad: list[np.ndarray] = []
    for edge in (long_edge, *edges):
        if edge == long_edge:
            sw, sh, pass_rows = w, h, full
        else:
            sw, sh = max(1, round(w * edge / long_edge)), max(1, round(h * edge / long_edge))
            detector.setInputSize((sw, sh))
            _, rows = detector.detect(cv2.resize(image, (sw, sh), interpolation=cv2.INTER_AREA))
            pass_rows = [] if rows is None else list(rows)
        scale = np.array([w / sw, h / sh] * 7 + [1.0], dtype=np.float32)
        for row in pass_rows:
            values = np.asarray(row[:15], dtype=np.float32)
            if not np.all(np.isfinite(values)):
                if edge == long_edge:
                    bad.append(values)
                continue
            found.append((bool(values[2] <= FACE_DETECT_TRUSTED_MAX_PX), values * scale))
    found.sort(key=lambda f: (f[0], float(f[1][14])), reverse=True)
    kept: list[np.ndarray] = []
    for trusted, row in found:
        if not any(_same_face(k, row, trusted) for k in kept):
            kept.append(row)
    return kept + bad


class OpenCvBackend:
    name = "opencv"
    embed_dim = EMBEDDING_LENGTH

    def __init__(self, model_dir: Path, *, detect_score_min: float = FACE_DETECT_SCORE_MIN) -> None:
        try:
            files = verify_folder(model_dir)  # FaceModelError (a ValueError) with its one line
        except ValueError as e:
            raise FaceServiceError(str(e)) from None
        cv2 = import_cv2()
        self._cv2 = cv2
        cv_log = getattr(getattr(cv2, "utils", None), "logging", None)
        set_level = getattr(cv_log, "setLogLevel", None)
        if callable(set_level):
            set_level(getattr(cv_log, "LOG_LEVEL_ERROR", 2))
        empty = np.empty(0, dtype=np.uint8)
        self._det = cv2.FaceDetectorYN.create("onnx", np.frombuffer(files[DETECTOR_FILE], np.uint8), empty, (320, 320),
                                              detect_score_min, YUNET_NMS, YUNET_TOP_K)
        self._rec = cv2.FaceRecognizerSF.create("onnx", np.frombuffer(files[RECOGNIZER_FILE], np.uint8), empty)
        del files

    def detect(self, image: np.ndarray) -> list[FaceDetection]:
        h, w = image.shape[:2]
        out: list[FaceDetection] = []
        for row in detect_rows(self._cv2, self._det, image):
            vals = [float(v) for v in row[:15]]
            if not np.all(np.isfinite(vals)):
                out.append(FaceDetection(FaceBox(0, 0, 0, 0), (), 0.0))  # the service drops it and counts it
                continue
            x, y, bw, bh = (int(round(v)) for v in vals[:4])
            x0, y0 = max(0, x), max(0, y)  # YuNet boxes may poke a pixel or two outside the picture
            x1, y1 = min(w, x + bw), min(h, y + bh)
            marks = tuple((vals[4 + 2 * i], vals[5 + 2 * i]) for i in range(5))
            out.append(FaceDetection(FaceBox(x0, y0, x1 - x0, y1 - y0), marks, min(1.0, max(0.0, vals[14])),
                                     native=np.asarray(row[:15], dtype=np.float32).copy()))
        return out

    def embed(self, image: np.ndarray, face: FaceDetection) -> np.ndarray:
        crop = self._rec.alignCrop(image, face.native)  # SFace's own alignment from the five landmarks
        return np.asarray(self._rec.feature(crop), dtype=np.float32).reshape(-1).copy()


def load_backend(name: str, model_dir: Path) -> FaceBackend:
    """The backend `[faces] backend` names. Only "opencv" exists; anything else is refused (InsightFace is deferred)."""
    if name != "opencv":
        raise FaceServiceError(f"unknown face backend {name[:40]!r}; only 'opencv' is available")
    return OpenCvBackend(model_dir)


def load_service(name: str, model_dir: Path) -> FaceService:
    return FaceService(load_backend(name, model_dir))


def rotation_cosine(backend: FaceBackend, image: np.ndarray, face: FaceDetection, degrees: float = FACE_ROTATION_TEST_DEG) -> float:
    """Cosine between the embedding of `face` and of the same picture turned by `degrees` about the face's middle, with
    its five landmarks turned the same way. Alignment from the landmarks should take the turn out (card P3-02 step 3).
    Needs OpenCV; a development check, not part of the live path."""
    cv2 = import_cv2()
    h, w = image.shape[:2]
    b = face.box
    m = cv2.getRotationMatrix2D((b.x + b.w / 2.0, b.y + b.h / 2.0), degrees, 1.0)
    turned = cv2.warpAffine(image, m, (w, h))
    marks = tuple((float(m[0, 0] * x + m[0, 1] * y + m[0, 2]), float(m[1, 0] * x + m[1, 1] * y + m[1, 2]))
                  for x, y in face.landmarks)
    row = np.array([b.x, b.y, b.w, b.h, *[v for p in marks for v in p], face.score], dtype=np.float32)
    a = clean_embedding(backend.embed(image, face), backend.embed_dim)
    c = clean_embedding(backend.embed(turned, FaceDetection(b, marks, face.score, row)), backend.embed_dim)
    return float(a @ c)


def rotation_ok(cosine: float) -> bool:
    return cosine >= FACE_ROTATION_COS_MIN
