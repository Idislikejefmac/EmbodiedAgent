"""One-time, safe fetch of the voice-activity model (card P2-03, docs/vad.md). Run it OUTSIDE the brain:

    python tools/fetch_vad_model.py            # use the project's .venv python
    python tools/fetch_vad_model.py --force    # replace a model that is already installed
    python tools/fetch_vad_model.py --list     # is it installed and does it match its pins?

The brain never touches the network for voice activity; this is the only program that does, and only through
`pip download`. Downloaded files are untrusted data, so:

 1. `pip download --no-deps --only-binary=:all: silero-vad==6.3` puts the ONE pinned wheel into a NEW, EMPTY
    temporary folder (pip installs nothing and runs nothing from a wheel it only downloads);
 2. the wheel's SHA-256 must equal the pin in brain/voice/vadmodel.py, or it is refused;
 3. only two members are read out of it with zipfile, never extracted by name: silero_vad/data/silero_vad.onnx and
    the LICENSE (MIT), each checked against its own pinned size and SHA-256;
 4. they go into a new folder next to the destination, which is then moved into place, and data/models/vad/lock.json
    records what was installed. An installed, verified model is never replaced without --force.

silero-vad's Python code and the PyTorch it needs are never installed or imported. Exit code 0: done; 1: the fetch
or a check failed (nothing is installed); 2: bad arguments.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from brain.voice.vadmodel import (FOLDER, LICENCE, PACKAGE, VERSION, WHEEL_NAME, VadModelError,  # noqa: E402
                                  extract_from_wheel, load_verified_model, write_lock)

DEFAULT_ROOT = REPO / "data" / "models" / "vad"
PIP_TIMEOUT_S = 300  # one 7 MB download; pip's own retries included

Downloader = Callable[[Path], Path]  # into this empty folder; returns the wheel's path


def pip_download(folder: Path) -> Path:
    """Download the pinned wheel (no dependencies, binary only) into `folder`, which must be empty."""
    cmd = [sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:", "--no-input",
           "--disable-pip-version-check", "--dest", str(folder), f"{PACKAGE}=={VERSION}"]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=PIP_TIMEOUT_S, check=False)
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no output"]
        raise VadModelError(f"pip download failed: {tail[0][:200]}")
    names = sorted(os.listdir(folder))
    if names != [WHEEL_NAME]:
        raise VadModelError(f"pip download left {', '.join(n[:60] for n in names[:5]) or 'nothing'}, "
                            f"not exactly {WHEEL_NAME}; refusing")
    return folder / WHEEL_NAME


def fetch(root: Path, *, force: bool, download: Downloader = pip_download, out: Callable[[str], None] = print) -> str:
    """Install the pinned model under root. Returns 'installed' or 'already installed'. Raises VadModelError."""
    root.mkdir(parents=True, exist_ok=True)
    target = root / FOLDER
    if target.exists() or target.is_symlink():
        try:
            load_verified_model(root)
            if not force:
                out(f"{FOLDER}: already installed and verified (use --force to fetch it again)")
                return "already installed"
        except VadModelError as e:
            if not force:
                raise VadModelError(f"an existing install failed its check ({e}); nothing was changed. "
                                    "Use --force to replace it") from None
    incoming = Path(tempfile.mkdtemp(prefix=".incoming-wheel-", dir=root))  # NEW, EMPTY, for the download only
    staged = Path(tempfile.mkdtemp(prefix=".incoming-model-", dir=root))  # NEW, EMPTY; same disk as the target
    old: Path | None = None
    try:
        out(f"downloading {PACKAGE}=={VERSION} (the wheel only, no dependencies) ...")
        wheel = download(incoming)
        sizes = extract_from_wheel(wheel, staged)
        for name, size in sorted(sizes.items()):
            out(f"  {name:18s} {size:>10,d} bytes  matches its pinned SHA-256")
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
        write_lock(root)
        load_verified_model(root)
        out(f"installed in {target}; licence {LICENCE}")
        return "installed"
    except OSError as e:
        raise VadModelError(f"a file operation failed ({e.strerror or type(e).__name__}); nothing was installed") from None
    finally:
        shutil.rmtree(incoming, ignore_errors=True)
        shutil.rmtree(staged, ignore_errors=True)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="One-time, verified download of the Silero voice-activity model.")
    p.add_argument("--force", action="store_true", help="replace a model that is already installed")
    p.add_argument("--list", action="store_true", help="check what is installed; download nothing")
    p.add_argument("--dest", type=Path, default=DEFAULT_ROOT, help="the model folder (default: data/models/vad)")
    args = p.parse_args(argv)
    if args.list:
        try:
            load_verified_model(args.dest)
        except VadModelError as e:
            print(f"{FOLDER}: {e}")
            return 1
        print(f"{FOLDER}: installed and every pinned hash matches; licence {LICENCE}")
        return 0
    try:
        fetch(args.dest, force=args.force)
    except VadModelError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # broad-except: a network or pip failure ends the run with one line, no traceback
        print(f"FAILED: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
