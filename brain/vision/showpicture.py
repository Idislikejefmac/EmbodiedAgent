"""Open one picture in this computer's own viewer, for the person at the console (card P1-02).

The only place in the brain that opens a file with another program (tests/test_egress.py lists it). It takes only an
existing .jpg file that the picture approval has just written; no tool, model text or body content can reach it.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("brain.vision.showpicture")


def open_picture(path: Path) -> bool:
    """True if the system accepted the request to show it. Blocking for a moment: call it in a thread."""
    if path.suffix != ".jpg" or path.is_symlink() or not path.is_file():
        return False
    try:
        os.startfile(path.resolve())
    except (AttributeError, OSError) as e:  # AttributeError: not Windows
        log.warning("the picture could not be opened on this screen (%s)", type(e).__name__)
        return False
    return True
