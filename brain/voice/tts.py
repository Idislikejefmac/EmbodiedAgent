"""Text to speech with sentence streaming (card P2-05; docs/tts.md).

Goal: a reply starts playing on the body while the model is still writing it. The model's text arrives in
small pieces (`on_text`, brain/agent/model.py); this module cuts it into sentences and hands each one to the
body as soon as it is complete, queued behind the one before (never interrupting it).

- `speakable(text)`: what is left of a piece of model text once everything that cannot be spoken is removed
  (markdown, list bullets, links, emoji and other symbols, control characters). A code-side guard: the system
  prompt asks for plain words, and this holds even when the model ignores it.
- `SentenceSplitter`: cuts a stream of text into sentences. It knows abbreviations ("Mr.", "e.g."), decimals
  ("3.5"), initials ("J. Smith"), numbered list items ("1."), ellipses followed by more of the same sentence, and
  cuts a sentence that has no end in sight at TTS_SENTENCE_MAX_CHARS (at the last comma or space before it).
- `TtsEngine`: the interface (start, feed_text, flush, finish, cancel), so that a laptop or cloud voice can be
  added later behind the same calls. The first and only engine, `SentenceSpeech`, speaks through the body's own
  voice (`Body.speak_text`, or the agent's `speak` tool, which calls it): Jeff, 6 Dec 2026, "voice: phone".

**Playback events.** A body that reports `playback_started` and `playback_finished` events (protocol/v0.md
section 4.10; data `utterance_id` and, when finished, `outcome`) lets this module measure what the card asks for:
first audio after the first complete sentence, the gap between sentences, and the time from a cancel to silence.
Each becomes a `speech.playback` or `speech.reply_end` event (docs/observability.md) and, when `on_line` is set,
a printed line. A body that reports nothing still speaks; only the measurements are missing.

**Backpressure.** At most TTS_BODY_QUEUE_MAX sentences are on the body and not yet finished; the rest wait here,
where a cancel drops them at once. Sentences that are waiting when the body has room are joined (up to
TTS_MERGE_MAX_CHARS) into one request. A sentence whose `playback_finished` never comes gives up its place after
its estimated playing time (TTS_EST_S_PER_CHAR per character plus TTS_EST_SLACK_S). Pacing starts with the first
sentence, so a body that acks at once never gets the whole reply in one go. A playback event for an id the engine does
not know yet (the body answered before `say` returned) is kept briefly (TTS_EARLY_EVENTS_KEPT, TTS_EARLY_EVENT_KEEP_S)
and replayed when the sentence is registered.

**Cancel** (`cancel()`): the sentence queue is dropped, a request in flight is abandoned, and the body is told to
stop its speaker (`Body.stop(motion=False, audio=True)`). Only what was on the body when the cancel came is affected.
The agent's `interrupt()` also stops the model stream and a running tool call.

**End of a reply**: `end_text()` marks the text complete without waiting; `finish()` also waits until every sentence
is handed to the body. What lies inside a ``` code block is not spoken.

Body-agnostic: it uses only the Body interface and event names; nothing here knows what kind of body speaks.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import unicodedata
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .. import obs
from ..body.base import Body
from ..body.streams import BodyStream
from ..body.types import IDENTIFIER, BodyEvent
from ..limits import (TTS_BODY_QUEUE_MAX, TTS_EARLY_EVENT_KEEP_S, TTS_EARLY_EVENTS_KEPT, TTS_EST_S_PER_CHAR,
                      TTS_EST_SLACK_S, TTS_FIRST_AUDIO_TARGET_MS, TTS_GAP_TARGET_MS, TTS_GONE_KEPT, TTS_MERGE_MAX_CHARS,
                      TTS_RECENT_REPLIES_KEPT, TTS_SENTENCE_MAX_CHARS, TTS_SILENCE_TARGET_MS, UTTERANCE_ID_MAX_CHARS)
from ..transport.protocol import now_us

log = logging.getLogger("brain.voice.tts")

PLAYBACK_STARTED = "playback_started"
PLAYBACK_FINISHED = "playback_finished"
OUTCOMES = frozenset({"done", "stopped", "error", "cut_off"})  # a `playback_finished` outcome; anything else: "unknown"

Say = Callable[[str, str], Awaitable[str | None]]  # (text, suggested utterance id) -> the id used, or None if not said
Stop = Callable[[], Awaitable[None]]

# ---- what can be spoken ------------------------------------------------------------------------------------------

_LINK = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_MD_LINK = re.compile(r"\[([^\]\n]{0,200})\]\([^)\n]{0,500}\)")
_CODE_FENCE = re.compile(r"```[^\n]*")
_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9]{0,15}(?:\s[^<>\n]{0,100})?/?>")
_BULLET = re.compile(r"^\s*(?:[-*+•●▪–—]|\d{1,3}[.)]|#{1,6})\s+")
_BULLET_NOT_NUMBERED = re.compile(r"^\s*(?:[-*+•●▪–—]|#{1,6})\s+")  # mid-line: "42. " is a number, not a list item
_DEGREES = re.compile(r"°\s*([CF])\b")
_TIMES = re.compile(r"(?<=\d)\s*[*×]\s*(?=\d)")
_POWER = re.compile(r"(?<=\d)\s*\^\s*(?=\d)")
_COMPARE = re.compile(r"(?<=[\w)%])\s*(>=|<=|>|<)\s*(?=[\w(+$£€−-])")
_COMPARE_WORDS = {">": " greater than ", "<": " less than ", ">=": " at least ", "<=": " at most "}
_MARKUP = re.compile(r"[*_`#|\\~<>\[\]{}^]+")
_SPACES = re.compile(r"\s+")
_LONE_DASH = re.compile(r"(?<!\S)-+(?!\S)")
_KEEP_SYMBOLS = frozenset("+=%$£€")  # read aloud sensibly by a voice
_SAY_SYMBOLS = {"×": " times ", "÷": " divided by ", "−": " minus ", "±": " plus or minus ", "≥": " at least ",
                "≤": " at most ", "≠": " not equal to ", "≈": " about ", "°": " degrees "}  # every other symbol is dropped


def speakable(text: str, *, line_start: bool = True) -> str:
    """`text` with everything a voice should not read removed; white space collapsed. "" if nothing is left that
    has a letter or a digit. Symbols that carry meaning become words ("5 > 3" is "5 greater than 3", "−5" is "minus
    5", "20°C" is "20 degrees C"); a leading list number ("2. ") is dropped only when `line_start` (the sentence
    began a line), so "42." in the middle of a line is still said. Combining marks left by a removed character (an
    emoji's variation selector or keycap) go with it."""
    if not isinstance(text, str):
        return ""
    t = _MD_LINK.sub(r"\1", text)
    t = _LINK.sub(" ", t)
    t = _CODE_FENCE.sub(" ", t)
    t = _HTML_TAG.sub(" ", t)
    t = (_BULLET if line_start else _BULLET_NOT_NUMBERED).sub("", t)
    t = _DEGREES.sub(r" degrees \1", t)
    t = _TIMES.sub(" times ", t)
    t = _POWER.sub(" to the power of ", t)
    t = _COMPARE.sub(lambda m: _COMPARE_WORDS[m.group(1)], t)
    kept = []
    dropped = False  # the character before was removed: combining marks that follow it go too
    for c in t:
        cat = unicodedata.category(c)
        if c in _SAY_SYMBOLS:
            kept.append(_SAY_SYMBOLS[c])
            dropped = False
        elif c in "\n\r\t":
            kept.append(" ")
            dropped = False
        elif cat == "Me" or "\ufe00" <= c <= "\ufe0f" or (cat == "Mn" and dropped):
            continue  # a keycap, a variation selector, or a mark on a removed character
        elif cat in ("Cc", "Cf", "Cs", "Co", "Cn", "So", "Sk", "Zl", "Zp") or (cat == "Sm" and c not in _KEEP_SYMBOLS):
            kept.append(" ")
            dropped = True
        else:
            kept.append(c)
            dropped = False
    t = _MARKUP.sub(" ", "".join(kept))
    t = _LONE_DASH.sub(" ", t)  # a dash on its own ("a - b", "--") is not a word
    t = _SPACES.sub(" ", t).strip()
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)  # "word ." left by a removed symbol
    return t if any(c.isalnum() for c in t) else ""


# ---- sentences ---------------------------------------------------------------------------------------------------

ABBREVIATIONS = frozenset({"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "mt", "vs", "fig", "approx",
                           "dept", "est", "inc", "ltd", "co", "eg", "ie", "cf", "al"})
# Words that start a sentence far more often than they follow an initial: "Plan A. Then..." ends after "A.".
SENTENCE_STARTERS = frozenset({"the", "then", "this", "that", "these", "those", "there", "it", "its", "we", "you",
                               "he", "she", "they", "so", "but", "and", "now", "next", "done", "yes", "no", "ok",
                               "okay", "after", "when", "if", "what", "why", "how", "my", "our", "your", "please",
                               "also", "let", "here"})
_TERMINATORS = ".!?…"
_CLOSERS = "\"')]”’"
_SOFT_BREAKS = ",;:–—"


class SentenceSplitter:
    """Cuts streamed text into sentences. `feed()` returns the sentences that became complete; `flush()` the rest.
    `feed_marked()` and `flush_marked()` give each sentence with whether it began a line (a list number is only a
    list number there).

    A sentence end is a run of . ! ? or an ellipsis, then optional closing quotes or brackets, then white space and
    the next character, which must have arrived (so a decision waits one piece of the stream at most; after a single
    capital it waits for the whole next word). A new line also ends one. Not an end: a known abbreviation ("No." only
    before a digit), a single capital initial (after a capitalised word or at the start, and not before a common
    sentence opener such as "Then"), a number on its own at the start of a line (a list item), a full stop or
    ellipsis followed by a lower-case letter. A sentence longer than `max_chars`, with or without an end, is cut at
    the last comma (or similar) or space in its last two thirds, else at `max_chars`."""

    def __init__(self, max_chars: int = TTS_SENTENCE_MAX_CHARS):
        if max_chars < 10:
            raise ValueError("max_chars must be at least 10")
        self.max_chars = max_chars
        self._buf = ""
        self._line_start = True  # the buffer begins a line
        self.cuts = 0  # sentences cut at the cap

    def reset(self) -> None:
        self._buf = ""
        self._line_start = True

    @property
    def pending(self) -> str:
        return self._buf

    def feed(self, piece: str) -> list[str]:
        return [s for s, _ in self.feed_marked(piece)]

    def flush(self) -> list[str]:
        return [s for s, _ in self.flush_marked()]

    def feed_marked(self, piece: str) -> list[tuple[str, bool]]:
        if not isinstance(piece, str) or not piece:
            return []
        self._buf += piece
        out: list[tuple[str, bool]] = []
        while True:
            cut = self._end(self._buf)
            soft = False
            if cut is None:
                if len(self._buf) <= self.max_chars:
                    return out
                cut, soft = self._soft_cut(self._buf), True
                self.cuts += 1
            sentence, rest = self._buf[:cut], self._buf[cut:]
            began_line = self._line_start or "\n" in sentence[: len(sentence) - len(sentence.lstrip())]
            self._buf = rest.lstrip()
            gap = rest[: len(rest) - len(self._buf)]
            self._line_start = not soft and (sentence.endswith("\n") or "\n" in gap)
            for n, part in enumerate(self._cap(sentence.strip())):
                out.append((part, began_line and n == 0))

    def flush_marked(self) -> list[tuple[str, bool]]:
        raw, self._buf = self._buf, ""
        began_line = self._line_start or "\n" in raw[: len(raw) - len(raw.lstrip())]
        self._line_start = True
        return [(part, began_line and n == 0) for n, part in enumerate(self._cap(raw.strip()))]

    def _cap(self, sentence: str) -> list[str]:
        """`sentence` as pieces of at most `max_chars` (soft cuts), empty pieces left out."""
        out: list[str] = []
        rest = sentence
        while len(rest) > self.max_chars:
            cut = self._soft_cut(rest)
            out.append(rest[:cut].strip())
            rest = rest[cut:].strip()
            self.cuts += 1
        out.append(rest)
        return [s for s in out if s]

    def _soft_cut(self, buf: str) -> int:
        head = buf[: self.max_chars]
        low = self.max_chars // 3
        for chars in (_SOFT_BREAKS, " "):
            at = max(head.rfind(c) for c in chars)
            if at >= low:
                return at + 1
        return self.max_chars

    def _end(self, buf: str) -> int | None:
        """Where the first complete sentence in `buf` ends (the index after it), or None if none is complete yet."""
        n = len(buf)
        i = 0
        while i < n:
            c = buf[i]
            if c == "\n":
                if buf[:i].strip():
                    return i + 1
                i += 1
                continue
            if c not in _TERMINATORS:
                i += 1
                continue
            j = i
            while j < n and buf[j] in _TERMINATORS:
                j += 1
            run = buf[i:j]
            while j < n and buf[j] in _CLOSERS:
                j += 1
            if j >= n:
                return None  # what follows has not arrived yet
            if not buf[j].isspace():
                i = j  # "3.5", "e.g.x", "U.S.A": not an end
                continue
            k = j
            while k < n and buf[k].isspace() and buf[k] != "\n":
                k += 1
            if k >= n:
                return None  # the next word has not arrived yet
            nxt = buf[k]
            if run == ".":
                verdict = self._not_an_end(buf[:i], nxt, buf[k:])
                if verdict is None:
                    return None  # an initial: wait for the whole next word
                if verdict:
                    i = j
                    continue
            if (run.startswith("..") or run == "…") and nxt.islower():
                i = j
                continue
            return j
        return None

    def _not_an_end(self, before: str, nxt: str, after: str) -> bool | None:
        """Is the full stop at the end of `before` not a sentence end? None: cannot tell until more text arrives."""
        m = re.search(r"([A-Za-z0-9.]+)$", before)
        word = m.group(1) if m else ""
        bare = word.replace(".", "").lower()
        if bare == "no":
            return nxt.isdigit()  # "No. 5" but "No. That is wrong."
        if bare in ABBREVIATIONS:
            return True
        if len(word) == 1 and word.isalpha() and word.isupper() and m is not None:
            following = re.match(r"[A-Za-z']+", after)
            if following is not None and following.end() >= len(after):
                return None
            if following is not None and following.group(0).lower() in SENTENCE_STARTERS:
                return False  # "Plan A. Then plan B."
            earlier = re.findall(r"[A-Za-z0-9']+", before[: m.start()])
            return not earlier or earlier[-1][0].isupper()  # "J. Smith", "John F. Kennedy"; not "plan B. Done"
        if word.isdigit() and before.strip() == word and (self._line_start or "\n" in before):
            return True  # a numbered list item at the start of a line: "1. "
        return nxt.islower()  # "etc. and so on", "e.g. this"


# ---- the engine interface --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Heard:
    """What the person has heard of one reply so far. `complete`: nothing of it is still playing or waiting."""

    text: str
    complete: bool


class TtsEngine(ABC):
    """A voice for streamed replies. One reply at a time: `start`, any number of `feed_text` (and `flush` before
    a pause such as a tool call), then `finish`, or `cancel` at any moment. `feed_text` and `flush` never block
    (they are called from the model stream's text callback); `finish` returns once everything is handed to the
    body (not when it has been heard)."""

    @abstractmethod
    def start(self, reply_id: str) -> None: ...

    @abstractmethod
    def feed_text(self, text: str) -> None: ...

    @abstractmethod
    def flush(self) -> None:
        """Whatever text is waiting is a sentence of its own now (the reply pauses, for example for a tool)."""

    @abstractmethod
    async def finish(self) -> None: ...

    @abstractmethod
    async def cancel(self) -> float | None:
        """Drop everything not yet heard and silence the body. Returns the ms until the body acknowledged, or None."""

    @property
    @abstractmethod
    def spoke(self) -> bool:
        """True if any sentence of the current reply was accepted by the body."""

    def end_text(self) -> None:
        """The reply's text is complete: whatever is waiting is a sentence of its own, and the hand-over to the body
        goes on in the engine's own time (the caller does not wait for it; `finish` does)."""
        self.flush()

    @property
    def pending(self) -> bool:
        """True while sentences of the current reply are still waiting to be handed to the body."""
        return False

    @property
    def busy(self) -> bool:
        """True while something may still be queued or playing (an engine that cannot tell says True)."""
        return True

    def heard(self, reply_id: str) -> Heard | None:
        """The sentences of a recent reply spoken so far, the one being spoken included; None if not known."""
        return None

    async def aclose(self) -> None:
        return None


# ---- the body's own voice, a sentence at a time --------------------------------------------------------------


@dataclass
class _Reply:
    reply_id: str
    started_us: int
    first_ready_us: int | None = None  # when the first complete sentence was ready
    sentences: int = 0  # handed to the voice
    said: int = 0  # accepted by the body
    failed: int = 0
    open: int = 0  # on the body, not yet finished
    first_audio_us: int | None = None  # when the body started its first sentence (brain clock)
    first_audio_ms: float | None = None
    max_gap_ms: float | None = None  # between sentences that were already waiting on the body
    max_wait_ms: float | None = None  # between sentences where the body waited for the next one's text
    last_finished_us: int | None = None
    cancelled_us: int | None = None
    stop_ms: float | None = None
    silence_ms: float | None = None
    silence_measured: bool = False  # silence_ms came from a `stopped` report for a sentence that had started
    unconfirmed: int = 0  # sentences whose playback_finished never came
    late_starts: int = 0  # sentences that started playing after the cancel: a cancel that did not work
    text_done: bool = False
    reported: bool = False
    parts: list[_Sent] = field(default_factory=list)  # what the body accepted, in order


@dataclass
class _Sent:
    uid: str
    reply: _Reply
    index: int
    chars: int
    sent_us: int
    expected_end_us: int
    started_us: int | None = None
    sentences: tuple[str, ...] = ()
    est_start_us: int = 0
    ended_us: int | None = None
    outcome: str | None = None  # of its `playback_finished`; None: none came


@dataclass
class _Queued:
    reply: _Reply
    text: str
    ready_us: int
    cut: bool = False
    merged: list[str] = field(default_factory=list)


def body_say(body: Body) -> Say:
    """A `Say` straight to `Body.speak_text`, queued (never interrupting), under the suggested utterance id."""
    async def say(text: str, uid: str) -> str | None:
        await body.speak_text(text, utterance_id=uid, interrupt=False)
        return uid
    return say


def _ms(a_us: int, b_us: int) -> float:
    return round((b_us - a_us) / 1000, 1)


class SentenceSpeech(TtsEngine):
    """See the module docstring. `say` speaks one request and returns the body's utterance id (None if it could not
    be said); `body` is used for the playback events and `stop`. `on_line`, if set, gets one human-readable line
    per measurement (mic-check --reply and tts-check print them). `on_cancel`, if set, is called with the cancel's
    time once the body has acknowledged the stop (a SpeakingGate's `note_cancel`: sentences dropped on the body never
    report, so the gate would otherwise hold them to their estimates). `on_reply_end`, if set, is called once per reply
    when its speech has ended, with the reply id, when its first sentence was ready and when its first audio started
    (brain clock; None if that never happened or was not reported)."""

    def __init__(self, body: Body, say: Say | None = None, *, on_line: Callable[[str], None] | None = None,
                 max_chars: int = TTS_SENTENCE_MAX_CHARS, queue_max: int = TTS_BODY_QUEUE_MAX,
                 on_cancel: Callable[[int], None] | None = None,
                 on_reply_end: Callable[[str, int | None, int | None], None] | None = None):
        self.body = body
        self.say: Say = say or body_say(body)
        self.on_line = on_line
        self.on_cancel = on_cancel
        self.on_reply_end = on_reply_end
        self.on_first_sent: Callable[[str, int], None] | None = None  # (reply id, when), for the latency marks (P2-06)
        self.queue_max = queue_max
        self._splitter = SentenceSplitter(max_chars)
        self._reply: _Reply | None = None
        self._recent: deque[_Reply] = deque(maxlen=TTS_RECENT_REPLIES_KEPT)
        self._sending: _Reply | None = None  # the reply whose sentence is on its way to the body right now
        self._pending: deque[_Queued] = deque()
        self._open: dict[str, _Sent] = {}
        self._wake = asyncio.Event()
        self._room = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self._sender: asyncio.Task[None] | None = None
        self._watcher: asyncio.Task[None] | None = None
        self._stream: BodyStream[BodyEvent] | None = None
        self._count = 0
        self._gone: dict[str, _Sent] = {}  # sentences dropped by a cancel before their start was heard (bounded)
        self._early: dict[str, list[tuple[int, BodyEvent]]] = {}  # events for ids `say` has not returned yet (bounded)
        self._in_code = False  # inside a ``` code block of the current reply: not spoken
        self._last_expected_end_us = 0
        self.reports_playback = False  # set by the first playback event: only then is the body's queue paced
        self.replies: list[_Reply] = []  # finished replies, newest last (bounded)

    # ---- the interface ---------------------------------------------------------------------------------------

    @property
    def spoke(self) -> bool:
        return self._reply is not None and self._reply.said > 0

    @property
    def pending(self) -> bool:
        r = self._reply
        return r is not None and (any(q.reply is r for q in self._pending) or not self._drained.is_set())

    @property
    def busy(self) -> bool:
        self._expire()
        return bool(self._pending) or bool(self._open) or not self._drained.is_set()

    @property
    def current(self) -> _Reply | None:
        return self._reply

    def start(self, reply_id: str) -> None:
        old = self._reply
        if old is not None and not old.text_done:
            old.text_done = True
            self._maybe_report(old)
        self._splitter.reset()
        self._in_code = False
        self._expire()
        self._reply = _Reply(str(reply_id)[:UTTERANCE_ID_MAX_CHARS], now_us())
        self._recent.append(self._reply)
        self._ensure_watcher()

    def feed_text(self, text: str) -> None:
        r = self._reply
        if r is None or r.text_done or not isinstance(text, str):
            return
        cuts = self._splitter.cuts
        sentences = self._splitter.feed_marked(text)
        for n, (s, began_line) in enumerate(sentences):
            self._enqueue(r, s, cut=self._splitter.cuts > cuts and n == len(sentences) - 1, line_start=began_line)

    def flush(self) -> None:
        r = self._reply
        if r is None or r.text_done:
            return
        for s, began_line in self._splitter.flush_marked():
            self._enqueue(r, s, line_start=began_line)

    def end_text(self) -> None:
        r = self._reply
        if r is None:
            return
        self.flush()
        r.text_done = True
        self._maybe_report(r)

    async def finish(self) -> None:
        r = self._reply
        if r is None:
            return
        self.end_text()
        await self._drained.wait()
        self._expire()
        self._maybe_report(r)

    async def cancel(self) -> float | None:
        t0 = now_us()
        r = self._reply
        dropped = len(self._pending)
        self._pending.clear()
        self._splitter.reset()
        self._in_code = False
        if r is not None:
            if r.cancelled_us is None:  # a second cancel of the same reply keeps the first one's time
                r.cancelled_us = t0
            r.text_done = True
        sender, self._sender = self._sender, None
        if sender is not None and not sender.done():
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender
        self._drained.set()
        # Only what was on the body when the cancel came is this cancel's business: a new reply may start while the
        # body is still being told to stop, and its sentences are left alone.
        snapshot = list(self._open.items())
        for _, s in snapshot:
            if s.reply.cancelled_us is None:
                s.reply.cancelled_us = t0
        stop_ms: float | None = None
        try:
            await self.body.stop(motion=False, audio=True)
            stop_ms = _ms(t0, now_us())
        except Exception as e:  # broad-except: a body that cannot stop must not break the caller's cancel
            log.info("cancel: the body could not be told to stop (%s)", type(e).__name__)
        if stop_ms is not None and self.on_cancel is not None:
            try:
                self.on_cancel(t0)  # what was on the body when the cancel came is stopped
            except Exception as e:  # broad-except: a listener must not break the cancel
                log.info("cancel: on_cancel failed (%s)", type(e).__name__)
        # Sentences queued on the body that had not started (as far as the brain knows) are dropped there and never
        # report; one whose start was still on its way reports a start stamped before the cancel and then `stopped`.
        # One that starts AFTER the cancel is a cancel that did not work (`late_starts`).
        playing = any(s.started_us is not None for _, s in snapshot)
        for uid, s in snapshot:
            if s.started_us is None and self._open.get(uid) is s:
                self._close(uid, unconfirmed=False)
                self._gone[uid] = s
        while len(self._gone) > TTS_GONE_KEPT:
            self._gone.pop(next(iter(self._gone)))
        if r is not None:
            if r.stop_ms is None:
                r.stop_ms = stop_ms
            if not playing and r.silence_ms is None:
                r.silence_ms = 0.0  # nothing was known to be playing (a start still on its way reopens this)
        obs.emit("speech.reply_cancelled", "a reply was cancelled", reply_id=r.reply_id if r else None,
                 dropped=dropped, stop_ms=stop_ms, still_playing=sum(1 for uid, _ in snapshot if uid in self._open))
        self._line(f"cancel: {dropped} waiting sentence(s) dropped; the body acknowledged the stop "
                   + (f"in {stop_ms:.0f} ms" if stop_ms is not None else "NOT (it could not be told)"))
        if r is not None:
            self._maybe_report(r)
        return stop_ms

    def heard(self, reply_id: str) -> Heard | None:
        """See TtsEngine.heard. Call it before `cancel`. A sentence counts once the body reported its start (for a body
        that reports nothing: once its estimated start has passed). Of sentences joined into one request, those not yet
        reached at TTS_EST_S_PER_CHAR, a slow pace, are left out, so this errs towards less than was heard."""
        self._expire()
        r = next((x for x in reversed(self._recent) if x.reply_id == reply_id), None)
        if r is None:
            return None
        t = now_us()
        said = [text for s in r.parts for text in self._heard_of(s, t)]
        live = not r.text_done or r.open > 0 or self._sending is r or any(q.reply is r for q in self._pending)
        return Heard(" ".join(said), not live and r.cancelled_us is None)

    def _heard_of(self, s: _Sent, t: int) -> list[str]:
        if s.outcome == "done":
            return list(s.sentences)
        start = s.started_us if s.started_us is not None else None if self.reports_playback else s.est_start_us
        if start is None:
            return []
        elapsed_us = (t if s.ended_us is None else min(t, s.ended_us)) - start
        out: list[str] = []
        before = 0  # characters before this sentence
        for text in s.sentences:
            if before * TTS_EST_S_PER_CHAR * 1e6 > elapsed_us:
                break
            out.append(text)
            before += len(text) + 1
        return out

    async def aclose(self) -> None:
        for task in (self._sender, self._watcher):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._sender = self._watcher = None
        if self._stream is not None:
            await self._stream.aclose()
            self._stream = None

    async def wait_quiet(self, timeout_s: float) -> bool:
        """Wait until nothing is queued or playing (for checks and tests). True if it went quiet in time. For a body
        that reports no playback, "playing" cannot be known: this waits only until everything is handed over."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout_s
        while self._pending or (self._open and self.reports_playback) or not self._drained.is_set():
            left = end - loop.time()
            if left <= 0:
                return False
            self._room.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._room.wait(), min(left, 0.05))
            self._expire()
        return True

    # ---- queue and sender ------------------------------------------------------------------------------------

    def _outside_code(self, sentence: str) -> str:
        """`sentence` without what lies inside a ``` code block (the block's state carries across sentences)."""
        if "```" not in sentence:
            return "" if self._in_code else sentence
        kept = []
        for n, part in enumerate(sentence.split("```")):
            if n:
                self._in_code = not self._in_code
            if not self._in_code:
                kept.append(part)
        return " ".join(kept)

    def _enqueue(self, r: _Reply, sentence: str, *, cut: bool = False, line_start: bool = True) -> None:
        words = speakable(self._outside_code(sentence), line_start=line_start)
        if not words:
            return
        t = now_us()
        if r.first_ready_us is None:
            r.first_ready_us = t
        self._pending.append(_Queued(r, words, t, cut))
        self._drained.clear()
        self._wake.set()
        if self._sender is None or self._sender.done():
            self._sender = asyncio.get_running_loop().create_task(self._send_loop())

    async def _send_loop(self) -> None:
        while True:
            if not self._pending:
                self._drained.set()
                self._wake.clear()
                await self._wake.wait()
                continue
            await self._wait_for_room()
            if not self._pending:
                continue
            item = self._pending.popleft()
            sentences = [item.text]
            text = item.text
            while self._pending and self._pending[0].reply is item.reply and \
                    len(text) + 1 + len(self._pending[0].text) <= TTS_MERGE_MAX_CHARS:
                sentences.append(self._pending.popleft().text)
                text += " " + sentences[-1]
            self._sending = item.reply
            try:
                with obs.correlate(turn=item.reply.reply_id):
                    await self._send(item, text, tuple(sentences))
            finally:
                self._sending = None

    async def _send(self, item: _Queued, text: str, sentences: tuple[str, ...]) -> None:
        r = item.reply
        index = r.sentences
        r.sentences += 1
        self._count += 1
        suggested = f"{r.reply_id}-s{index}"[:UTTERANCE_ID_MAX_CHARS]
        if not IDENTIFIER.match(suggested):
            suggested = f"tts-{self._count}"
        t_send = now_us()
        try:
            uid = await self.say(text, suggested)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # broad-except: one sentence the body would not take must not end the reply
            log.info("a sentence could not be spoken (%s)", type(e).__name__)
            uid = None
        if uid is None:
            r.failed += 1
            obs.emit("speech.sentence", "a sentence could not be spoken", reply_id=r.reply_id, index=index,
                     chars=len(text), ok=False, level="WARNING")
            return
        r.said += 1
        if r.said == 1 and self.on_first_sent is not None:
            try:
                self.on_first_sent(r.reply_id, t_send)
            except Exception as e:  # broad-except: a listener must never break speech
                log.info("on_first_sent failed (%s)", type(e).__name__)
        start_est = max(t_send, self._last_expected_end_us)
        expected = start_est + int((TTS_EST_SLACK_S + TTS_EST_S_PER_CHAR * len(text)) * 1e6)
        self._last_expected_end_us = expected
        sent = self._open[uid] = _Sent(uid, r, index, len(text), t_send, expected, sentences=sentences,
                                            est_start_us=start_est)
        r.parts.append(sent)
        r.open += 1
        obs.emit("speech.sentence", "a sentence went to the body", reply_id=r.reply_id, utterance_id=uid,
                 index=index, chars=len(text), cut=item.cut, ready_ms=_ms(r.started_us, item.ready_us),
                 wait_ms=_ms(item.ready_us, t_send), ack_ms=_ms(t_send, now_us()), ok=True)
        # The body may report playback before `say` returns (it acks a request when it starts playing, and the
        # answer can take longer to come back through the tool registry than the event): replay what came early.
        for _, ev in self._early.pop(uid, []):
            if self._open.get(uid) is sent:
                with obs.correlate(turn=r.reply_id):
                    self._on_playback(ev, uid, sent)

    async def _wait_for_room(self) -> None:
        # Paced from the first sentence, by each one's estimated end until the body's own reports arrive: a body
        # that acks at once never gets the whole reply in one go. For a body that reports nothing the estimate is
        # generous, so its queue never runs dry; waiting sentences are joined when room comes.
        while True:
            self._expire()
            if len(self._open) < self.queue_max:
                return
            soonest = min(s.expected_end_us for s in self._open.values())
            wait_s = max(0.0, (soonest - now_us()) / 1e6) + 0.01
            self._room.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._room.wait(), wait_s)

    def _expire(self) -> None:
        t = now_us()
        for uid, s in list(self._open.items()):
            if s.expected_end_us <= t:
                self._close(uid, unconfirmed=True)

    def _close(self, uid: str, *, unconfirmed: bool) -> _Sent | None:
        s = self._open.pop(uid, None)
        if s is None:
            return None
        s.reply.open -= 1
        if unconfirmed:
            s.reply.unconfirmed += 1
        self._room.set()
        self._maybe_report(s.reply)
        return s

    # ---- playback events from the body ---------------------------------------------------------------------

    def _ensure_watcher(self) -> None:
        if self._watcher is not None and not self._watcher.done():
            return
        try:
            stream = self.body.events()
        except Exception as e:  # broad-except: without events the voice still speaks; only measurements are lost
            log.info("no body events for playback timing (%s)", type(e).__name__)
            return
        self._stream = stream
        self._watcher = asyncio.get_running_loop().create_task(self._watch(stream))

    async def _watch(self, stream: BodyStream[BodyEvent]) -> None:
        try:
            async for ev in stream:
                if ev.name in (PLAYBACK_STARTED, PLAYBACK_FINISHED) and ev.source != "adapter":
                    self.on_playback(ev)
        finally:
            await stream.aclose()

    def on_playback(self, ev: BodyEvent) -> None:
        """One `playback_started` or `playback_finished` event (its data is untrusted: checked here)."""
        uid = ev.data.get("utterance_id") if isinstance(ev.data, dict) else None
        if not isinstance(uid, str):
            return
        self.reports_playback = True
        s = self._open.get(uid)
        if s is None:
            g = self._gone.get(uid)
            if g is not None:
                with obs.correlate(turn=g.reply.reply_id):
                    self._after_cancel(ev, uid, g)
            elif self._reply is not None:
                self._keep_early(uid, ev)  # perhaps one `say` has not returned yet; otherwise not one of ours
            return
        with obs.correlate(turn=s.reply.reply_id):
            self._on_playback(ev, uid, s)

    def _keep_early(self, uid: str, ev: BodyEvent) -> None:
        t = now_us()
        oldest = t - int(TTS_EARLY_EVENT_KEEP_S * 1e6)
        for k in [k for k, v in self._early.items() if v[0][0] < oldest]:
            del self._early[k]
        kept = self._early.pop(uid, [])
        if len(kept) < 2:  # a start and a finish at most
            kept.append((t, ev))
        self._early[uid] = kept  # newest last
        while len(self._early) > TTS_EARLY_EVENTS_KEPT:
            self._early.pop(next(iter(self._early)))

    def _after_cancel(self, ev: BodyEvent, uid: str, g: _Sent) -> None:
        """A playback event for a sentence dropped by a cancel before the brain heard that it had started."""
        r = g.reply
        cancelled = r.cancelled_us
        if cancelled is None:
            return
        if ev.name == PLAYBACK_STARTED:
            if g.started_us is not None:
                return
            g.started_us = ev.t_us
            if ev.t_us <= cancelled:
                r.silence_ms = None  # it was playing at the cancel after all: its `stopped` gives the time
                return
            r.late_starts += 1
            obs.emit("speech.playback", "a sentence started after the cancel", reply_id=r.reply_id, utterance_id=uid,
                     index=g.index, state="started_after_cancel", level="WARNING")
            self._line(f"{r.reply_id}: a sentence STARTED {_ms(cancelled, ev.t_us):.0f} ms after the cancel")
            return
        outcome = ev.data.get("outcome")
        if outcome == "stopped" and g.started_us is not None and g.started_us <= cancelled:
            r.silence_ms = _ms(cancelled, ev.t_us)
            r.silence_measured = True
            self._line(f"{r.reply_id}: silent {r.silence_ms:.0f} ms after the cancel (target {TTS_SILENCE_TARGET_MS} ms)")
        self._gone.pop(uid, None)

    def _on_playback(self, ev: BodyEvent, uid: str, s: _Sent) -> None:
        r = s.reply
        t = ev.t_us
        if ev.name == PLAYBACK_STARTED:
            if s.started_us is not None:
                return
            s.started_us = t
            fields: dict[str, Any] = {"send_to_start_ms": _ms(s.sent_us, t)}
            if s.index == 0 and r.first_ready_us is not None:
                r.first_audio_us = t
                r.first_audio_ms = _ms(r.first_ready_us, t)
                fields["first_audio_ms"] = r.first_audio_ms
                self._line(f"{r.reply_id}: first audio {r.first_audio_ms:.0f} ms after the first sentence was "
                           f"complete (target {TTS_FIRST_AUDIO_TARGET_MS} ms)")
            elif r.last_finished_us is not None:
                gap = _ms(r.last_finished_us, t)
                queued = s.sent_us <= r.last_finished_us
                fields["gap_ms"], fields["was_waiting"] = gap, queued
                if queued:
                    r.max_gap_ms = gap if r.max_gap_ms is None else max(r.max_gap_ms, gap)
                else:
                    r.max_wait_ms = gap if r.max_wait_ms is None else max(r.max_wait_ms, gap)
                self._line(f"{r.reply_id}: sentence {s.index + 1} started {gap:.0f} ms after the one before ended"
                           + ("" if queued else " (it was still being written)"))
            obs.emit("speech.playback", "the body started playing a sentence", reply_id=r.reply_id, utterance_id=uid,
                     index=s.index, state="started", **fields)
            return
        outcome = ev.data.get("outcome")
        outcome = outcome if isinstance(outcome, str) and outcome in OUTCOMES else "unknown"
        r.last_finished_us = max(t, r.last_finished_us or 0)
        s.ended_us, s.outcome = t, outcome
        done: dict[str, Any] = {"outcome": outcome}
        if s.started_us is not None:
            done["played_ms"] = _ms(s.started_us, t)
        if outcome == "stopped" and r.cancelled_us is not None:
            r.silence_ms = _ms(r.cancelled_us, t)
            r.silence_measured = True
            done["silence_ms"] = r.silence_ms
            self._line(f"{r.reply_id}: silent {r.silence_ms:.0f} ms after the cancel (target {TTS_SILENCE_TARGET_MS} ms)")
        obs.emit("speech.playback", "the body finished a sentence", reply_id=r.reply_id, utterance_id=uid,
                 index=s.index, state="finished", **done)
        self._close(uid, unconfirmed=False)

    # ---- the reply summary ----------------------------------------------------------------------------------

    def _maybe_report(self, r: _Reply) -> None:
        if r.reported or not r.text_done or r.open > 0 or any(q.reply is r for q in self._pending):
            return
        if self._sender is not None and not self._drained.is_set() and r is self._reply:
            return
        r.reported = True
        first_ok = r.first_audio_ms is None or r.first_audio_ms <= TTS_FIRST_AUDIO_TARGET_MS
        gap_ok = r.max_gap_ms is None or r.max_gap_ms <= TTS_GAP_TARGET_MS
        silence_ok = (r.silence_ms is None or r.silence_ms <= TTS_SILENCE_TARGET_MS) and r.late_starts == 0
        obs.emit("speech.reply_end", "a reply's speech ended", reply_id=r.reply_id, sentences=r.sentences, said=r.said,
                 failed=r.failed, first_audio_ms=r.first_audio_ms, max_gap_ms=r.max_gap_ms, max_wait_ms=r.max_wait_ms,
                 cancelled=r.cancelled_us is not None, stop_ms=r.stop_ms, silence_ms=r.silence_ms,
                 silence_measured=r.silence_measured,
                 unconfirmed=r.unconfirmed, late_starts=r.late_starts, within_targets=first_ok and gap_ok and silence_ok)
        if r.sentences:
            self._line(f"{r.reply_id}: {r.said} of {r.sentences} sentence(s) spoken; first audio "
                       f"{_show(r.first_audio_ms)}, longest gap {_show(r.max_gap_ms)}"
                       + (f", silent {_show(r.silence_ms)} after cancel" if r.cancelled_us is not None else "")
                       + (f"; {r.unconfirmed} never reported finished" if r.unconfirmed else ""))
        if self.on_reply_end is not None:
            try:
                self.on_reply_end(r.reply_id, r.first_ready_us, r.first_audio_us)
            except Exception as e:  # broad-except: a listener must never break speech
                log.info("on_reply_end failed (%s)", type(e).__name__)
        self.replies.append(r)
        del self.replies[:-20]

    def _line(self, text: str) -> None:
        if self.on_line is not None:
            try:
                self.on_line(text)
            except Exception:  # broad-except: a display callback must never break speech
                log.debug("the speech line callback failed")


def _show(ms: float | None) -> str:
    return "not measured" if ms is None else f"{ms:.0f} ms"


__all__ = ["Heard", "OUTCOMES", "PLAYBACK_FINISHED", "PLAYBACK_STARTED", "SentenceSpeech", "SentenceSplitter", "TtsEngine",
           "body_say", "speakable"]
