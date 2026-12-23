"""The person at this computer decides about each picture before it may go to the model (card P1-02; Jeff, 13 Dec 2026:
"look: ask me each time", "people: my approval is enough"). docs/agent_loop.md "Pictures".

`ConsoleApproval` is the agent's `approve_picture`: given a picture it writes exactly those bytes to a temporary file,
opens it on this screen, asks at the console and deletes the file, whatever the answer. The agent sends the bytes it
asked about. Only a typed "y" with this picture's number approves, so an answer meant for an earlier picture never
approves this one; silence, "n", a command, an interrupt, a picture that cannot be written or shown, and a console with
nobody at it all withhold it. Nothing said to the body can answer.

The files are `<data dir>/look/picture-<number>_<run id>.jpg`. One that cannot be deleted (a viewer may hold it) is
tried again every PICTURE_DELETE_RETRY_S and at the end; whatever a crash left is deleted at the next start of any
command (`sweep_leftovers`, called by brain/__main__.py). While a run may have a picture on disk it holds an OS lock on
`look/run-<run id>.lock`, so another command started meanwhile (a second brain that is then refused the port, a viewer)
leaves that run's pictures alone; the system drops the lock if the run dies.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .. import obs
from ..body.types import Image
from ..limits import PICTURE_APPROVAL_TIMEOUT_S, PICTURE_DELETE_RETRY_S, PICTURE_KEEP_S

log = logging.getLogger("brain.vision.approval")

LOOK_DIR = "look"
Show = Callable[[Path], bool]  # opens a picture on this screen; False: it could not


class Asker(Protocol):
    """The console (brain/companion.py)."""

    @property
    def listening(self) -> bool: ...

    async def confirm_numbered(self, question: str, number: int, *, timeout_s: float) -> bool | None: ...


class _RunLock:
    """An exclusive OS lock on `look/run-<run id>.lock` (msvcrt on Windows, flock elsewhere): "this run is alive and
    its pictures are its own". Raises OSError if another holder has it."""

    def __init__(self, folder: Path, run_id: str) -> None:
        self.path = folder / f"run-{run_id}.lock"
        self._f = open(self.path, "a+b")  # noqa: SIM115 (held open until release)
        try:
            if os.name == "nt":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]
        except OSError:
            self._f.close()
            raise

    def release(self) -> None:
        """Drop the lock (closing the handle does) and remove the file."""
        self._f.close()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:  # swallowed: an empty leftover lock file is removed by a later sweep
            pass


def sweep_leftovers(data_dir: Path) -> None:
    """Delete the temporary pictures a dead run left in `<data dir>/look/`. A living run's are kept (its lock)."""
    folder = Path(data_dir) / LOOK_DIR
    try:
        pictures = list(folder.glob("picture-*.jpg"))
        locks = list(folder.glob("run-*.lock"))
    except OSError:  # swallowed: an unreadable folder also fails, visibly, when a picture is written
        return
    runs = {p.stem.partition("_")[2] for p in pictures} | {p.stem.removeprefix("run-") for p in locks}
    for run_id in runs:
        try:
            lock = _RunLock(folder, run_id)
        except OSError:  # swallowed: that run is alive (or the folder refuses a lock): its pictures are left to it
            continue
        for path in pictures:
            if path.stem.partition("_")[2] == run_id:
                try:
                    path.unlink(missing_ok=True)
                except OSError as e:
                    obs.emit("picture.file_kept", "a temporary picture could not be deleted yet; tried again",
                             reason=type(e).__name__)
        lock.release()


class ConsoleApproval:
    def __init__(self, data_dir: Path, console: Asker, show: Show, *, live: bool, run_id: str,
                 on_ask: Callable[[], None] | None = None):
        self.folder = Path(data_dir) / LOOK_DIR
        self.console = console
        self.show = show
        self.live = live
        self.run_id = run_id
        self.on_ask = on_ask  # called once the question is about to be shown (the body says that it is asking)
        self._numbers = itertools.count(1)
        self._lock = asyncio.Lock()
        self._undeleted: set[Path] = set()
        self._timer: asyncio.TimerHandle | None = None
        self._run_lock: _RunLock | None = None
        self._on_disk: set[Path] = set()  # written or being written; the lock is held while there are any

    async def __call__(self, image: Image) -> bool:
        """True only if the person at the console approved this picture."""
        async with self._lock:  # one picture on the screen at a time
            number = next(self._numbers)
            t0 = time.monotonic()
            outcome = "withdrawn"  # what a cancellation leaves
            try:
                outcome = await self._ask(image, number)
            finally:
                obs.emit("picture.approval", f"picture {number}: {outcome}", image_id=image.image_id, number=number,
                         outcome=outcome, waited_ms=round((time.monotonic() - t0) * 1000), size_bytes=len(image.data),
                         width_px=image.width_px, height_px=image.height_px)
            return outcome == "approved"

    async def _ask(self, image: Image, number: int) -> str:
        if not self.console.listening:
            return "nobody_to_ask"
        if image.encoding != "jpeg":
            return "not_shown"  # the camera tool offers only JPEG copies
        path = self.folder / f"picture-{number}_{self.run_id}.jpg"
        try:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if self._run_lock is None:  # before the file exists, so no other command ever takes it for a leftover
                    self._run_lock = _RunLock(self.folder, self.run_id)
                self._on_disk.add(path)
                with open(path, "xb") as f:
                    f.write(image.data)
            except OSError as e:
                log.warning("a picture could not be written for approval (%s)", e.strerror or type(e).__name__)
                return "not_shown"
            if not await asyncio.to_thread(self.show, path):
                return "not_shown"
            if self.on_ask is not None:
                self.on_ask()
            where = ("It goes to Claude (Anthropic) only if you approve it" if self.live else
                     "A stand-in is answering: nothing leaves this computer either way")
            kept = (f"An approved picture stays in the conversation and is sent again with your later questions for up to "
                    f"{PICTURE_KEEP_S / 60:g} minutes")
            answer = await self.console.confirm_numbered(
                f"The agent wants to see picture {number}. It is open on this screen as picture-{number} "
                f"({image.width_px}x{image.height_px}). {where}. {kept}.", number, timeout_s=PICTURE_APPROVAL_TIMEOUT_S)
            return "no_answer" if answer is None else "approved" if answer is True else "refused"
        finally:
            self._delete(path)

    # ---- the temporary files -----------------------------------------------------------------------------------

    def _delete(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
            self._undeleted.discard(path)
            self._on_disk.discard(path)
            if not self._on_disk:
                self._unlock()
        except OSError as e:
            if path not in self._undeleted:
                self._undeleted.add(path)
                obs.emit("picture.file_kept", "a temporary picture could not be deleted yet; tried again",
                         reason=type(e).__name__)
            self._retry_later()

    def _retry_later(self) -> None:
        if self._timer is None:
            try:
                self._timer = asyncio.get_running_loop().call_later(PICTURE_DELETE_RETRY_S, self._retry)
            except RuntimeError:  # swallowed: no event loop (the end of the run); the next start sweeps the folder
                pass

    def _retry(self) -> None:
        self._timer = None
        for path in list(self._undeleted):
            self._delete(path)

    def _unlock(self) -> None:
        if self._run_lock is not None:
            self._run_lock.release()
            self._run_lock = None

    def close(self) -> list[Path]:
        """The session's end: last try. Returns the files that are still there."""
        self._retry()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._unlock()  # what could not be deleted is now any later command's to sweep
        return sorted(self._undeleted)


__all__ = ["LOOK_DIR", "Asker", "ConsoleApproval", "Show", "sweep_leftovers"]
