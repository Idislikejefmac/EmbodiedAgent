"""One-time, safe fetch of the face models (docs/faces.md). Run it OUTSIDE the brain:

    python tools/fetch_face_models.py            # use the project's .venv python
    python tools/fetch_face_models.py --force    # replace models that are already installed
    python tools/fetch_face_models.py --list     # are they installed and do they match their pins?

Fetches the OpenCV Zoo's YuNet (face detection) and SFace (face recognition) ONNX files and their licences. The brain
never touches the network for them; this is the only program that does (like tools/fetch_vad_model.py, it is a
development tool, not the brain, so `[egress]` does not apply). Downloaded files are untrusted data:

 1. each file is fetched over HTTPS into a NEW, EMPTY temporary folder, capped at its pinned size + 1 byte;
 2. its size and SHA-256 must equal the pin in brain/vision/facemodel.py, or it is refused;
 3. the folder is moved into data/models/face/ and lock.json records what was installed. Nothing is run or
    unpickled. An installed, verified set is never replaced without --force.

Exit code 0: done; 1: the fetch or a check failed (nothing is installed); 2: bad arguments.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from brain.vision.facemodel import (FOLDER, PINNED, FaceModelError, check_pinned, source_url,  # noqa: E402
                                    verify_folder, write_lock)

DEFAULT_ROOT = REPO / "data" / "models"
FETCH_TIMEOUT_S = 120  # the network wait for one file (a connect or a read)

Downloader = Callable[[str, int], bytes]  # (url, most bytes to accept) -> body


def http_download(url: str, cap: int) -> bytes:
    if not url.startswith("https://"):
        raise FaceModelError("only https downloads are allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "embodied-agent-fetch"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as r:  # noqa: S310 (https checked above)
        data: bytes = r.read(cap + 1)
    if len(data) > cap:
        raise FaceModelError("the download is larger than its pinned size; refusing")
    return data


def fetch(root: Path, *, force: bool, download: Downloader = http_download,
          out: Callable[[str], None] = print) -> str:
    """Install the pinned files in root/face. Returns 'installed' or 'already installed'. Raises FaceModelError."""
    root.mkdir(parents=True, exist_ok=True)
    target = root / FOLDER
    if target.exists() or target.is_symlink():
        try:
            verify_folder(target)
            if not force:
                out(f"{FOLDER}: already installed and verified (use --force to fetch again)")
                return "already installed"
        except FaceModelError as e:
            if not force:
                raise FaceModelError(f"an existing install failed its check ({e}); nothing was changed. "
                                     "Use --force to replace it") from None
    staged = Path(tempfile.mkdtemp(prefix=".incoming-face-", dir=root))  # NEW, EMPTY; same disk as the target
    old: Path | None = None
    try:
        for name, (_p, size, _d, _l) in PINNED.items():
            out(f"downloading {name} ...")
            body = download(source_url(name), size)
            check_pinned(name, body)
            (staged / name).write_bytes(body)
            out(f"  {name:42s} {size:>11,d} bytes  matches its pinned SHA-256")
        write_lock(staged)
        if target.exists() or target.is_symlink():
            old = root / f".old-{FOLDER}-{os.getpid()}"
            if old.exists():
                shutil.rmtree(old, ignore_errors=True)
            os.replace(target, old)
        try:
            os.replace(staged, target)
        except OSError:
            if old is not None:
                os.replace(old, target)
                old = None
            raise
        verify_folder(target)
        out(f"installed in {target}")
        return "installed"
    except OSError as e:
        raise FaceModelError(f"a file or network operation failed ({e.strerror or type(e).__name__}); "
                             "nothing was installed") from None
    finally:
        shutil.rmtree(staged, ignore_errors=True)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="One-time, verified download of the YuNet and SFace face models.")
    p.add_argument("--force", action="store_true", help="replace models that are already installed")
    p.add_argument("--list", action="store_true", help="check what is installed; download nothing")
    p.add_argument("--dest", type=Path, default=DEFAULT_ROOT, help="the models folder (default: data/models)")
    args = p.parse_args(argv)
    if args.list:
        try:
            verify_folder(args.dest / FOLDER)
        except FaceModelError as e:
            print(f"{FOLDER}: {e}")
            return 1
        print(f"{FOLDER}: installed and every pinned hash matches")
        for name, (_p, size, digest, lic) in PINNED.items():
            print(f"  {name:42s} {size:>11,d} bytes  {lic:10s} {digest}")
        return 0
    try:
        fetch(args.dest, force=args.force)
    except FaceModelError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # broad-except: a network failure ends the run with one line, no traceback
        print(f"FAILED: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
