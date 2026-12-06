"""The voice-activity model store (card P2-03, docs/vad.md): the pinned Silero VAD ONNX file and its checks.

    data/models/vad/silero_vad-6.3/    silero_vad.onnx, LICENSE (MIT, Silero Team)
    data/models/vad/lock.json          {"schema": 1, "package", "version", "wheel_sha256", "fetched", "files": {...}}

The model comes from ONE pinned wheel, silero-vad 6.3 from PyPI, whose SHA-256 is fixed below. Only two members of
that wheel are ever taken out of it: the ONNX model and the licence. The rest of the package (and the PyTorch it
needs) is never installed or imported; the brain runs the model with onnxruntime alone.

The pins in this file are the authority: the model's size and SHA-256 are checked against them **before every
load** (the 2.2 MB file is hashed each time; it takes a few milliseconds), and the bytes that were hashed are the
bytes handed to onnxruntime, so the file cannot change between check and use. lock.json is the human-readable
record written by tools/fetch_vad_model.py; it must agree with the pins too.

Never executes or unpickles anything: reads sizes, bytes and JSON, and a zip's directory. Raises VadModelError
(a ValueError) with ONE message.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import stat
import zipfile
from pathlib import Path
from typing import Any

from ..limits import VAD_LOCK_MAX_BYTES, VAD_MODEL_MAX_BYTES, VAD_WHEEL_MAX_BYTES
from .modelstore import is_link

PACKAGE = "silero-vad"
VERSION = "6.3"
WHEEL_NAME = "silero_vad-6.3-py3-none-any.whl"
WHEEL_SHA256 = "4ac390372ab796e13051684f3f61bb87e2ee49ed947626285f4d55a19e6a3b90"
FOLDER = "silero_vad-6.3"
MODEL_FILE = "silero_vad.onnx"
LICENCE_FILE = "LICENSE"
LICENCE = "MIT (Copyright (c) 2020-present Silero Team)"
# file in the model folder -> (member of the wheel, size in bytes, SHA-256)
PINNED: dict[str, tuple[str, int, str]] = {
    MODEL_FILE: ("silero_vad/data/silero_vad.onnx", 2_204_103,
                 "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"),
    LICENCE_FILE: ("silero_vad-6.3.dist-info/licenses/LICENSE", 1_075,
                   "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b"),
}
LOCK_NAME = "lock.json"
LOCK_SCHEMA = 1


class VadModelError(ValueError):
    """The voice-activity model cannot be used. `str(e)` is the one message to show."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _plain_file(path: Path, what: str, cap: int) -> int:
    """The size of `path`, refusing a missing file, a link or junction, a non-file and an over-cap file."""
    try:
        st = os.lstat(path)
    except OSError:
        raise VadModelError(f"{what} is missing: {path.name}") from None
    if is_link(st) or not stat.S_ISREG(st.st_mode):
        raise VadModelError(f"{what} {path.name} is a link or not a regular file; refusing")
    if st.st_size > cap:
        raise VadModelError(f"{what} {path.name} is {st.st_size} bytes; more than {cap} is refused")
    return st.st_size


def _read_capped(path: Path, cap: int, what: str) -> bytes:
    _plain_file(path, what, cap)
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except OSError as e:
        raise VadModelError(f"{what} cannot be read ({e.strerror or type(e).__name__})") from None
    if len(data) > cap:
        raise VadModelError(f"{what} grew past {cap} bytes while it was read; refusing")
    return data


def _check_pinned(name: str, data: bytes) -> None:
    """Refuse bytes that are not exactly the pinned file `name`."""
    _member, size, sha = PINNED[name]
    if len(data) != size:
        raise VadModelError(f"{name} is {len(data)} bytes but the pin says {size}; the file was changed or is "
                            "incomplete (fetch it again: python tools/fetch_vad_model.py --force)")
    if _sha256(data) != sha:
        raise VadModelError(f"{name} does not match its pinned SHA-256; the file was changed "
                            "(fetch it again: python tools/fetch_vad_model.py --force)")


def read_lock(root: Path) -> dict[str, Any]:
    """lock.json as a dict, checked against the pins. Raises VadModelError when it is missing or disagrees."""
    data = _read_capped(root / LOCK_NAME, VAD_LOCK_MAX_BYTES, LOCK_NAME)
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise VadModelError(f"{LOCK_NAME} is not valid JSON") from None
    if not isinstance(raw, dict) or raw.get("schema") != LOCK_SCHEMA:
        raise VadModelError(f"{LOCK_NAME} is not a schema {LOCK_SCHEMA} lock file")
    if raw.get("package") != PACKAGE or raw.get("version") != VERSION or raw.get("wheel_sha256") != WHEEL_SHA256:
        raise VadModelError(f"{LOCK_NAME} names a different package, version or wheel than this brain pins "
                            f"({PACKAGE} {VERSION}); fetch again with tools/fetch_vad_model.py --force")
    files = raw.get("files")
    want = {n: {"size": size, "sha256": sha} for n, (_m, size, sha) in PINNED.items()}
    if files != want:
        raise VadModelError(f"{LOCK_NAME} lists other files or hashes than the pins; refusing")
    return raw


def lock_record(now: str | None = None) -> dict[str, Any]:
    """The lock.json content for the pinned model."""
    fetched = now or datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": LOCK_SCHEMA, "package": PACKAGE, "version": VERSION, "wheel": WHEEL_NAME,
            "wheel_sha256": WHEEL_SHA256, "licence": LICENCE, "fetched": fetched,
            "files": {n: {"size": size, "sha256": sha} for n, (_m, size, sha) in PINNED.items()}}


def write_lock(root: Path, now: str | None = None) -> None:
    """Write lock.json for the pinned model, atomically (a temporary file in the same folder, then os.replace)."""
    record = lock_record(now)
    tmp = root / f".{LOCK_NAME}.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, root / LOCK_NAME)
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:  # swallowed: the temporary file is already unusable; the lock error below is the news
            pass
        raise VadModelError(f"{LOCK_NAME} cannot be written ({e.strerror or type(e).__name__})") from None


def extract_from_wheel(wheel: Path, dest: Path) -> dict[str, int]:
    """Check `wheel` against WHEEL_SHA256 and copy ONLY the pinned members into the new, empty folder `dest`,
    each checked against its own pin. Returns {file name: size}. Nothing in the wheel is run or imported, and
    member names are never used as paths (the destination names are this module's own)."""
    data = _read_capped(wheel, VAD_WHEEL_MAX_BYTES, "the wheel")
    if _sha256(data) != WHEEL_SHA256:
        raise VadModelError(f"the wheel's SHA-256 is not the pinned one for {PACKAGE} {VERSION}; refusing it")
    try:
        if any(dest.iterdir()):
            raise VadModelError("the destination folder is not empty; refusing")
    except OSError:
        raise VadModelError("the destination folder cannot be listed") from None
    out: dict[str, int] = {}
    try:
        with zipfile.ZipFile(wheel) as zf:
            for name, (member, size, _sha) in PINNED.items():
                try:
                    info = zf.getinfo(member)
                except KeyError:
                    raise VadModelError(f"the wheel has no {member}") from None
                if info.file_size != size:
                    raise VadModelError(f"{member} is {info.file_size} bytes in the wheel; the pin says {size}")
                with zf.open(info) as f:
                    body = f.read(size + 1)
                _check_pinned(name, body)
                (dest / name).write_bytes(body)
                out[name] = size
    except (zipfile.BadZipFile, OSError) as e:
        raise VadModelError(f"the wheel cannot be read as a zip ({type(e).__name__})") from None
    return out


def model_folder(root: Path) -> Path:
    return root / FOLDER


def load_verified_model(root: Path) -> bytes:
    """The model's bytes, after checking the folder, the lock and the pinned size and SHA-256. Call before every
    load: the returned bytes are what onnxruntime gets."""
    folder = model_folder(root)
    try:
        st = os.lstat(folder)
    except OSError:
        raise VadModelError(f"the voice-activity model is not installed ({folder}); fetch it once with: "
                            "python tools/fetch_vad_model.py") from None
    if is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise VadModelError(f"{folder} is not a plain folder (a link or a file); refusing")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        raise VadModelError(f"{folder} cannot be listed") from None
    if names != sorted(PINNED):
        raise VadModelError(f"the model folder must hold exactly {', '.join(sorted(PINNED))}; it holds "
                            f"{', '.join(n[:40] for n in names[:8]) or 'nothing'}")
    read_lock(root)
    licence = _read_capped(folder / LICENCE_FILE, VAD_MODEL_MAX_BYTES, "the licence")
    _check_pinned(LICENCE_FILE, licence)
    data = _read_capped(folder / MODEL_FILE, VAD_MODEL_MAX_BYTES, "the model")
    _check_pinned(MODEL_FILE, data)
    return data
