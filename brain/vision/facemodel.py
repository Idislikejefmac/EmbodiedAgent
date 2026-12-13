"""The face model store (docs/faces.md): the pinned OpenCV Zoo files YuNet (detection) and SFace (recognition).

    data/models/face/face_detection_yunet_2023mar.onnx      YuNet, 233 KB
    data/models/face/face_recognition_sface_2021dec.onnx    SFace, 38.7 MB; outputs 128 floats per face
    data/models/face/LICENSE.yunet, LICENSE.sface           each model's licence file from the Zoo
    data/models/face/lock.json                              {"schema": 1, "source", "revision", "fetched", "files": {...}}

Same pattern as brain/voice/vadmodel.py: the pins below are the authority (size and SHA-256 checked before every
use); lock.json is the human-readable record written by tools/fetch_face_models.py. The brain never downloads.
There is no inference code here. Never executes or unpickles anything. Raises FaceModelError (a ValueError).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

from ..limits import FACE_LOCK_MAX_BYTES, FACE_MODEL_MAX_BYTES
from ..voice.modelstore import is_link

SOURCE = "https://github.com/opencv/opencv_zoo"
FOLDER = "face"
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
LOCK_NAME = "lock.json"
LOCK_SCHEMA = 1
EMBEDDING_LENGTH = 128  # SFace's output, as in the digiKam vectors
# file -> (path inside the Zoo repo, size in bytes, SHA-256, licence)
PINNED: dict[str, tuple[str, int, str, str]] = {
    DETECTOR_FILE: ("models/face_detection_yunet/face_detection_yunet_2023mar.onnx", 232_589,
                    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", "MIT"),
    RECOGNIZER_FILE: ("models/face_recognition_sface/face_recognition_sface_2021dec.onnx", 38_696_353,
                      "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", "Apache-2.0"),
    "LICENSE.yunet": ("models/face_detection_yunet/LICENSE", 1_085,
                      "c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958", "MIT"),
    "LICENSE.sface": ("models/face_recognition_sface/LICENSE", 11_358,
                      "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30", "Apache-2.0"),
}
FETCH_HINT = "python tools/fetch_face_models.py"


class FaceModelError(ValueError):
    """The face models cannot be used. `str(e)` is the one message to show."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_url(name: str) -> str:
    """The raw URL of a pinned file; the .onnx files are Git LFS objects, served from the media host."""
    host = "media" if name.endswith(".onnx") else "raw"
    prefix = "media/" if host == "media" else ""
    return f"https://{host}.githubusercontent.com/{prefix}opencv/opencv_zoo/main/{PINNED[name][0]}"


def check_pinned(name: str, data: bytes) -> None:
    """Refuse bytes that are not exactly the pinned file `name`."""
    _path, size, digest, _lic = PINNED[name]
    if len(data) != size:
        raise FaceModelError(f"{name} is {len(data)} bytes but the pin says {size}; the file was changed or is "
                             f"incomplete (fetch it again: {FETCH_HINT} --force)")
    if sha256(data) != digest:
        raise FaceModelError(f"{name} does not match its pinned SHA-256; the file was changed "
                             f"(fetch it again: {FETCH_HINT} --force)")


def _read_capped(path: Path, cap: int, what: str) -> bytes:
    try:
        st = os.lstat(path)
    except OSError:
        raise FaceModelError(f"{what} is missing: {path.name}") from None
    if is_link(st) or not stat.S_ISREG(st.st_mode):
        raise FaceModelError(f"{what} {path.name} is a link or not a regular file; refusing")
    if st.st_size > cap:
        raise FaceModelError(f"{what} {path.name} is {st.st_size} bytes; more than {cap} is refused")
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except OSError as e:
        raise FaceModelError(f"{what} cannot be read ({e.strerror or type(e).__name__})") from None
    if len(data) > cap:
        raise FaceModelError(f"{what} grew past {cap} bytes while it was read; refusing")
    return data


def lock_record(now: str | None = None) -> dict[str, Any]:
    fetched = now or datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": LOCK_SCHEMA, "source": SOURCE, "fetched": fetched,
            "files": {n: {"size": size, "sha256": digest, "licence": lic} for n, (_p, size, digest, lic) in PINNED.items()}}


def write_lock(folder: Path, now: str | None = None) -> None:
    """Write lock.json into `folder`, atomically."""
    tmp = folder / f".{LOCK_NAME}.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(lock_record(now), indent=1) + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, folder / LOCK_NAME)
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:  # swallowed: the temporary file is already unusable; the lock error below is the news
            pass
        raise FaceModelError(f"{LOCK_NAME} cannot be written ({e.strerror or type(e).__name__})") from None


def read_lock(folder: Path) -> dict[str, Any]:
    data = _read_capped(folder / LOCK_NAME, FACE_LOCK_MAX_BYTES, LOCK_NAME)
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise FaceModelError(f"{LOCK_NAME} is not valid JSON") from None
    if not isinstance(raw, dict) or raw.get("schema") != LOCK_SCHEMA or raw.get("source") != SOURCE:
        raise FaceModelError(f"{LOCK_NAME} is not a schema {LOCK_SCHEMA} lock for {SOURCE}")
    want = {n: {"size": size, "sha256": digest, "licence": lic} for n, (_p, size, digest, lic) in PINNED.items()}
    if raw.get("files") != want:
        raise FaceModelError(f"{LOCK_NAME} lists other files or hashes than the pins; refusing")
    return raw


def verify_folder(folder: Path) -> dict[str, bytes]:
    """Check the folder, the lock and every pinned file; return {name: bytes}. Call before every load."""
    try:
        st = os.lstat(folder)
    except OSError:
        raise FaceModelError(f"the face models are not installed ({folder}); fetch them once with: "
                             f"{FETCH_HINT}") from None
    if is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise FaceModelError(f"{folder} is not a plain folder (a link or a file); refusing")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        raise FaceModelError(f"{folder} cannot be listed") from None
    if names != sorted([*PINNED, LOCK_NAME]):
        raise FaceModelError(f"the face model folder must hold exactly {', '.join(sorted([*PINNED, LOCK_NAME]))}; "
                             f"it holds {', '.join(n[:40] for n in names[:8]) or 'nothing'}")
    read_lock(folder)
    out: dict[str, bytes] = {}
    for name in PINNED:
        data = _read_capped(folder / name, FACE_MODEL_MAX_BYTES, name)
        check_pinned(name, data)
        out[name] = data
    return out
