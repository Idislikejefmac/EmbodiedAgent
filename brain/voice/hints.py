"""Vocabulary hints for speech to text (card P2-04 step 7): names and places the engine should spell right.

A hint is data, never an instruction: a short run of letters (with an inner apostrophe, hyphen or space), nothing else.
The list comes from the person's own file `<data dir>/stt_hints.txt` (one hint per line, `#` starts a comment line), so
it lives in the profile's git-ignored `data/` and never in committed config. A bad hint refuses the whole list (a
`ValueError` naming the rule); nothing is trimmed or guessed. Body-agnostic; no network.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path

from ..limits import (STT_HINT_MAX_CHARS, STT_HINT_MAX_WORDS, STT_HINTS_FILE_MAX_BYTES, STT_HINTS_JOINED_MAX_BYTES,
                      STT_HINTS_MAX)

HINTS_FILE = "stt_hints.txt"
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")  # letters, with an inner apostrophe or hyphen


def clean_hints(raw: Iterable[str]) -> tuple[str, ...]:
    """Check a hint list and return it normalised (NFC, single spaces, duplicates dropped, order kept).
    Raises ValueError for a non-text hint, an empty one, a control character, anything but letters, a hint over
    STT_HINT_MAX_CHARS or STT_HINT_MAX_WORDS, a list over STT_HINTS_MAX, or hints that joined are longer than
    STT_HINTS_JOINED_MAX_BYTES (what the engine takes whole)."""
    if isinstance(raw, (str, bytes)):
        raise ValueError("hints must be a list of names, not one text")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("a hint must be text")
        if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") for c in item):
            raise ValueError("a hint must not contain control or invisible characters")
        text = unicodedata.normalize("NFC", " ".join(item.split()))
        if not text:
            raise ValueError("a hint must not be empty")
        if len(text) > STT_HINT_MAX_CHARS:
            raise ValueError(f"a hint is at most {STT_HINT_MAX_CHARS} characters")
        words = text.split(" ")
        if len(words) > STT_HINT_MAX_WORDS or not all(_WORD.fullmatch(w) for w in words):
            raise ValueError(f"a hint is one to {STT_HINT_MAX_WORDS} words of letters (an inner ' or - is allowed): "
                             "no digits, punctuation or symbols")
        if text.casefold() not in seen:
            seen.add(text.casefold())
            out.append(text)
        if len(out) > STT_HINTS_MAX:
            raise ValueError(f"at most {STT_HINTS_MAX} hints")
    if len(" ".join(out).encode("utf-8")) > STT_HINTS_JOINED_MAX_BYTES:  # the engine would cut the rest off silently
        raise ValueError(f"the hints together are at most {STT_HINTS_JOINED_MAX_BYTES} bytes of text (about that many "
                         "letters): fewer or shorter names")
    return tuple(out)


def load_hints(data_dir: Path) -> tuple[str, ...]:
    """The hints in `<data_dir>/stt_hints.txt`; none when the file is absent. ValueError when it is too large,
    not UTF-8, or holds a bad hint (the message says which line)."""
    path = Path(data_dir) / HINTS_FILE
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return ()
    if size > STT_HINTS_FILE_MAX_BYTES:
        raise ValueError(f"{HINTS_FILE} is larger than {STT_HINTS_FILE_MAX_BYTES} bytes")
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{HINTS_FILE} is not UTF-8 text") from None
    lines = [(n, s.strip()) for n, s in enumerate(text.splitlines(), 1)]
    kept = [(n, s) for n, s in lines if s and not s.startswith("#")]
    try:
        clean_hints([s for _, s in kept])
    except ValueError as e:
        for n, s in kept:  # name the first bad line
            try:
                clean_hints([s])
            except ValueError:
                raise ValueError(f"{HINTS_FILE} line {n}: {e}") from None
        raise ValueError(f"{HINTS_FILE}: {e}") from None
    return clean_hints([s for _, s in kept])
