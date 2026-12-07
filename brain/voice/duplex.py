"""Echo handling: half-duplex gating, push-to-talk barge-in and the own-voice guard (card P2-07 steps 1 to 4; docs/vad.md).

Built ahead of P2-06 with Jeff's go on 6 Dec 2026. Open-mic barge-in, a wake word and conversation modes (steps 5 to
8) are not built.

- `SpeakingGate` knows when the body is speaking, on the brain's clock. Speech is "on" from the moment a line is sent
  (`note_sent`, or a `Say` wrapped by `wrap_say`) until the body reports its `playback_finished`, or, for a body that
  reports nothing, until the line's estimated playing time has passed (TTS_EST_S_PER_CHAR a character plus
  TTS_EST_SLACK_S, counted from when the line before it should have ended). A `playback_started` for a line the gate
  was not told about (for example "I didn't catch that.") also turns it on, until its finish or
  GATE_UNSENT_PLAYBACK_MAX_S. A line whose start (or start and finish) the body reported before `say` returned its
  id is matched up when it is renamed, so its span still ends at its finish. Every span is followed by ECHO_TAIL_MS
  for the room's echo. At most GATE_UNSENT_PLAYBACK_KEPT unsent lines are held (the oldest is ended first). A cancel
  (`note_cancel(t)`) ends every span that began at or before `t` (the tail still follows); a line sent after `t` is
  left alone. `SentenceSpeech(on_cancel=gate.note_cancel)` tells the gate of every cancel of the streamed speech.
- **Half-duplex** (the default): `VoicePipeline` drops every hands-free (VAD) utterance whose speech (from its first
  speech frame to its last, not the padded window with the pre-roll and the end silence) overlaps a speaking span,
  tail included, before it reaches speech to text. It is counted and logged (`speech.gated`). A push-to-talk
  utterance is never dropped: the button is a person's deliberate act.
- **Push-to-talk barge-in**: while the button is held, the body's speech is cut off: at the press, and again whenever
  speech begins while it is still held (a line sent, or a `playback_started`, for example the reply to an earlier
  utterance that was still being prepared). Each calls the pipeline's `interrupt` (the agent's `interrupt()`: model
  stream, sentence queue and the body's speech) and, if it returned without an error, ends the speaking spans; the
  press's own speech is then transcribed as normal. Logged as `speech.barge_in` with the outcome. When a press takes
  over a hands-free utterance that the body's speech had opened, the audio before the press (less the pre-roll) is
  cut off, so the body's words are not transcribed with the person's.
- **Own-voice guard**: the text the body said is kept for OWN_VOICE_WINDOW_S after it finished (in memory only). A
  hands-free transcript of at least OWN_VOICE_MIN_WORDS words is dropped (`speech.own_voice`) when at least
  OWN_VOICE_MATCH_THRESHOLD of its letters lie in runs of OWN_VOICE_MIN_RUN_CHARS or more characters that also occur,
  in order, in what was said before its speech ended and within the window before its speech began (`echo_score`). A
  shorter transcript is never dropped (a genuine short reply often repeats the agent's words), nor a push-to-talk one
  (a person may quote the agent on purpose).
- `SelfTriggerCounter` is step 1's measurement: with nobody talking, every utterance the segmenter emits while the body
  speaks is a self-trigger (`tts-check --listen`).

Body-agnostic: only Body events, AudioChunk and the segmenter's events. Nothing is written to disk.
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import logging
import re
import unicodedata
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from .. import obs
from ..body.base import Body
from ..body.streams import BodyStream
from ..body.types import AudioChunk, BodyEvent
from ..limits import (ECHO_TAIL_MS, ECHO_TAIL_MS_MAX, GATE_SPANS_KEPT, GATE_UNSENT_PLAYBACK_KEPT,
                      GATE_UNSENT_PLAYBACK_MAX_S, OWN_VOICE_LINES_KEPT, OWN_VOICE_MATCH_THRESHOLD,
                      OWN_VOICE_MIN_RUN_CHARS, OWN_VOICE_MIN_WORDS, OWN_VOICE_WINDOW_S, OWN_VOICE_WINDOW_S_MAX,
                      TTS_EST_S_PER_CHAR, TTS_EST_SLACK_S)
from ..transport.protocol import now_us
from .segmenter import Segmenter, SegmentEvent, SpeechStarted, Trigger, UtteranceAudio, UtteranceEnded

log = logging.getLogger("brain.voice.duplex")

PLAYBACK_STARTED = "playback_started"  # the names of protocol/v0.md section 4.10 (as in brain/voice/tts.py)
PLAYBACK_FINISHED = "playback_finished"

Say = Callable[[str, str], Awaitable[str | None]]
OnText = Callable[[str, str], Awaitable[None]]
Interrupt = Callable[[], Awaitable[bool | None]]  # Agent.interrupt, or Body.stop wrapped


# ---- the own-voice measure ---------------------------------------------------------------------------------------

def words(text: str) -> list[str]:
    """`text` as lower-case words: accents kept, apostrophes removed ("didn't" is "didnt"), punctuation dropped."""
    t = unicodedata.normalize("NFKC", text if isinstance(text, str) else "").lower()
    t = re.sub(r"['’`]", "", t)
    return re.findall(r"[^\W_]+", t)


def echo_score(heard: str, said: str | list[str], *, min_run: int = OWN_VOICE_MIN_RUN_CHARS) -> float:
    """How much of `heard` is an echo of `said`: the share of heard's letters (spaces not counted) that lie in runs of
    at least `min_run` characters (spaces counted) also found, in the same order, in `said`. Both are first reduced to
    `words` joined by single spaces; difflib's matching blocks over characters. Matching characters rather than whole
    words lets a misheard word ("lonely" for "lovely", "to day" for "today") cost only its own letters. 0.0 to 1.0;
    0.0 when either is empty."""
    h = " ".join(words(heard))
    s = " ".join(said if isinstance(said, list) else words(said))
    letters = len(h) - h.count(" ")
    if not letters or not s:
        return 0.0
    blocks = difflib.SequenceMatcher(None, h, s, autojunk=False).get_matching_blocks()
    shared = sum(b.size - h.count(" ", b.a, b.a + b.size) for b in blocks if b.size >= min_run)
    return shared / letters


# ---- the gate ----------------------------------------------------------------------------------------------------

@dataclass
class _Busy:
    since_us: int
    until_us: int  # given up at this time if no playback_finished comes
    unsent: bool = False  # known only from a playback_started (the gate was not told it was sent)


@dataclass
class _Line:
    text: str
    last_us: int  # when it was sent, or later when it finished playing
    sent_us: int = 0  # when it was sent (or first heard of)


class SpeakingGate:
    """See the module docstring. Times are brain microseconds (`now_us`, the clock AudioChunk.t_us is on).

    `on_speech`, if set, is called with the time whenever speech begins: a new line sent, or a `playback_started`
    (the pipeline uses it to cut off speech that begins while the push-to-talk button is held)."""

    def __init__(self, *, tail_ms: int = ECHO_TAIL_MS, window_s: float = OWN_VOICE_WINDOW_S,
                 threshold: float = OWN_VOICE_MATCH_THRESHOLD, min_words: int = OWN_VOICE_MIN_WORDS,
                 clock: Callable[[], int] = now_us) -> None:
        if (not 0 <= tail_ms <= ECHO_TAIL_MS_MAX or not 0 < window_s <= OWN_VOICE_WINDOW_S_MAX
                or not 0 < threshold <= 1 or not isinstance(min_words, int) or min_words < 1):
            raise ValueError(f"tail_ms 0 to {ECHO_TAIL_MS_MAX:,}, window_s above 0 to {OWN_VOICE_WINDOW_S_MAX:g}, "
                             "threshold above 0 to 1 and min_words at least 1")
        self.tail_us = int(tail_ms * 1000)
        self.window_us = int(window_s * 1e6)
        self.threshold = threshold
        self.min_words = min_words
        self.on_speech: Callable[[int], None] | None = None
        self._clock = clock
        self._busy: dict[str, _Busy] = {}
        self._spans: deque[tuple[int, int]] = deque(maxlen=GATE_SPANS_KEPT)
        self._lines: dict[str, _Line] = {}
        self._finished: dict[str, int] = {}  # utterance id -> its playback_finished time (bounded, newest last)
        self._last_until_us = 0
        self._count = 0

    # ---- what is said ----------------------------------------------------------------------------------------

    def note_sent(self, uid: str, text: str, t_us: int | None = None) -> None:
        """A line went to the body to be spoken (queued behind any before it)."""
        t = self._clock() if t_us is None else t_us
        uid = uid if isinstance(uid, str) and uid else self._new_id()
        text = text if isinstance(text, str) else ""
        until = max(t, self._last_until_us) + int((TTS_EST_SLACK_S + TTS_EST_S_PER_CHAR * len(text)) * 1e6)
        self._last_until_us = until
        old = self._busy.get(uid)
        self._busy[uid] = _Busy(t if old is None else old.since_us, until)
        self._remember(uid, text, t)
        if old is None:
            self._began(t)

    def wrap_say(self, say: Say) -> Say:
        """`say` (text, suggested id) -> id, with every line noted here first under the suggested id, then moved
        to the id the body used. A line that could not be said ends its span at once."""
        async def gated(text: str, suggested: str) -> str | None:
            t = self._clock()
            self.note_sent(suggested, text, t)
            try:
                uid = await say(text, suggested)
            except BaseException:  # broad-except: not handled here; the line's span is ended, then it propagates
                self._end(suggested, self._clock())
                raise
            if uid is None:
                self._end(suggested, self._clock())
            elif uid != suggested:
                self._rename(suggested, uid)
            return uid
        return gated

    def note_playback(self, ev: BodyEvent) -> None:
        """A `playback_started` or `playback_finished` event from the body (untrusted data: checked here)."""
        if ev.source == "adapter" or ev.name not in (PLAYBACK_STARTED, PLAYBACK_FINISHED):
            return
        uid = ev.data.get("utterance_id") if isinstance(ev.data, dict) else None
        if not isinstance(uid, str) or not uid:
            return
        t = ev.t_us
        self._expire()
        if ev.name == PLAYBACK_STARTED:
            b = self._busy.get(uid)
            if b is None:  # speech the gate was not told about: on until its finish, or the cap
                self._busy[uid] = _Busy(t, t + int(GATE_UNSENT_PLAYBACK_MAX_S * 1e6), unsent=True)
                unsent = [u for u, x in self._busy.items() if x.unsent]
                for old in unsent[:max(0, len(unsent) - GATE_UNSENT_PLAYBACK_KEPT)]:
                    self._end(old, t)  # a body that sends many: the oldest give way (bounded)
            else:  # it may have waited on the body: its estimate counts from now
                line = self._lines.get(uid)
                chars = len(line.text) if line is not None else 0
                b.until_us = max(b.until_us, t + int((TTS_EST_SLACK_S + TTS_EST_S_PER_CHAR * chars) * 1e6))
            self._began(t)
            return
        self._finished.pop(uid, None)
        self._finished[uid] = t
        while len(self._finished) > GATE_SPANS_KEPT:
            self._finished.pop(next(iter(self._finished)))
        self._end(uid, t)

    def note_cancel(self, t_us: int | None = None) -> None:
        """The speech was cancelled at `t_us` (now if None): every span that began at or before it ends then; the
        echo tail still follows. A line sent after it (it will be spoken) is left alone."""
        t = self._clock() if t_us is None else t_us
        for uid, b in list(self._busy.items()):
            if b.since_us <= t:
                self._end(uid, t)
        self._last_until_us = max([t, *(b.until_us for b in self._busy.values())])

    async def follow(self, body: Body) -> None:
        """Feed this gate from the body's playback events until cancelled or the body closes."""
        try:
            stream: BodyStream[BodyEvent] = body.events()
        except Exception as e:  # broad-except: without events the gate still covers what it sends, by estimate
            log.info("no body events for the gate (%s)", type(e).__name__)
            return
        try:
            async for ev in stream:
                self.note_playback(ev)
        finally:
            await stream.aclose()

    # ---- questions -------------------------------------------------------------------------------------------

    def speaking(self, t_us: int | None = None) -> bool:
        """True while the body is (or may be) speaking at `t_us`, or within the echo tail after."""
        t = self._clock() if t_us is None else t_us
        return self.overlaps(t, t)

    def overlaps(self, start_us: int, end_us: int) -> bool:
        """True if [start_us, end_us] meets a speaking span (its tail included), past or still open."""
        self._expire()
        if any(b.since_us <= end_us for b in self._busy.values()):
            return True
        return any(s <= end_us and start_us <= e for s, e in self._spans)

    def recent_words(self, t_us: int | None = None, *, sent_by_us: int | None = None) -> list[str]:
        """The words of the lines still playing at `t_us` (now if None) or finished within the window before it,
        oldest line first; with `sent_by_us`, only lines sent by then."""
        t = self._clock() if t_us is None else t_us
        self._prune(t)
        out: list[str] = []
        for uid, line in self._lines.items():
            if (uid in self._busy or line.last_us >= t - self.window_us) and (
                    sent_by_us is None or line.sent_us <= sent_by_us):
                out += words(line.text)
        return out

    def is_own_voice(self, text: str, t_us: int | None = None, *, until_us: int | None = None) -> tuple[bool, float]:
        """(True, score) if `text` closely matches what the body said: at least `min_words` words and a score of at
        least `threshold`. `t_us`: when the utterance's speech began (the window counts back from it; now if None);
        `until_us`: when it ended (a line sent after that cannot be in it)."""
        score = echo_score(text, self.recent_words(t_us, sent_by_us=until_us))
        return len(words(text)) >= self.min_words and score >= self.threshold, score

    # ---- internals -------------------------------------------------------------------------------------------

    def _new_id(self) -> str:
        self._count += 1
        return f"gate-{self._count}"

    def _began(self, t: int) -> None:
        hook = self.on_speech
        if hook is not None:
            try:
                hook(t)
            except Exception as e:  # broad-except: a listener must never stop the gate from recording speech
                log.info("the gate's on_speech hook failed (%s)", type(e).__name__)

    def _remember(self, uid: str, text: str, t: int) -> None:
        self._lines.pop(uid, None)
        self._lines[uid] = _Line(text, t, t)  # newest last
        while len(self._lines) > OWN_VOICE_LINES_KEPT:
            self._lines.pop(next(iter(self._lines)))

    def _rename(self, old: str, new: str) -> None:
        """The line noted under `old` is the body's `new`. The body may have reported `new` playing, or even
        finished, before `say` returned (it acks when it starts, and the answer can be slower than the event)."""
        b = self._busy.pop(old, None)
        line = self._lines.pop(old, None)
        if line is not None:
            self._lines[new] = line
        if b is None:
            return
        seen = self._busy.get(new)
        finished = self._finished.get(new)
        if seen is not None:  # its start came first: covered from the send, its estimate counted from that start
            chars = len(line.text) if line is not None else 0
            self._busy[new] = _Busy(min(seen.since_us, b.since_us), max(
                b.until_us, seen.since_us + int((TTS_EST_SLACK_S + TTS_EST_S_PER_CHAR * chars) * 1e6)))
        elif finished is not None:  # it started and finished before `say` returned: the span ends at that finish
            self._busy[new] = b
            self._end(new, finished)
        else:
            self._busy[new] = b

    def _end(self, uid: str, t: int) -> None:
        b = self._busy.pop(uid, None)
        if b is not None:
            self._spans.append((b.since_us, max(t, b.since_us) + self.tail_us))
        line = self._lines.get(uid)
        if line is not None:
            line.last_us = max(line.last_us, t)

    def _expire(self) -> None:
        t = self._clock()
        for uid, b in list(self._busy.items()):
            if b.until_us <= t:
                self._end(uid, b.until_us)

    def _prune(self, t: int) -> None:
        """Forget lines that finished more than the window before `t` (or before now, if that is earlier)."""
        self._expire()
        t = min(t, self._clock())
        for uid, line in list(self._lines.items()):
            if uid not in self._busy and line.last_us < t - self.window_us:
                del self._lines[uid]


# ---- the pipeline: segmenter events in, utterances for speech to text out ----------------------------------------


class VoicePipeline:
    """Microphone chunks in (`push`, `stall`, `end_of_stream`); kept utterances out through `submit(uid, chunks)`.

    Applies the gate (hands-free utterances whose speech overlaps the body's are dropped), push-to-talk barge-in
    (`interrupt` is awaited in its own task at each press, and again whenever speech begins while the button is held)
    and, through `guard(on_text)`, the own-voice guard on hands-free transcripts. `show`, if given, sees every
    segmenter event (mic-check prints them); `out` gets one line per drop or barge-in. It sets `gate.on_speech`."""

    def __init__(self, seg: Segmenter, gate: SpeakingGate, submit: Callable[[str, list[AudioChunk]], None], *,
                 interrupt: Interrupt | None = None,
                 show: Callable[[SegmentEvent], None] | None = None, out: Callable[[str], None] = print) -> None:
        self.seg, self.gate = seg, gate
        self._submit, self._interrupt, self._show, self._out = submit, interrupt, show, out
        self._ptt = False
        # Submitted hands-free utterances awaiting their text -> (speech start, speech end), oldest first (bounded).
        self._hands_free: dict[str, tuple[int, int]] = {}
        self._open: tuple[str, Trigger] | None = None  # the segmenter's open utterance, from its SpeechStarted
        self._takeover: tuple[str, int] | None = None  # (uid, press time) of a hands-free utterance the button took
        self._tasks: set[asyncio.Task[None]] = set()
        self.gated = 0  # hands-free utterances dropped by the half-duplex gate
        self.own_voice = 0  # transcripts dropped by the own-voice guard
        self.barge_ins = 0  # presses that came while the body was speaking, and speech begun while the button was held
        self.cut_before_press = 0  # utterances taken over by a press whose audio before the press was cut off
        gate.on_speech = self._speech_began

    def set_interrupt(self, interrupt: Interrupt | None) -> None:
        """What a push-to-talk press calls to cancel the body's speech (None: presses cancel nothing)."""
        self._interrupt = interrupt

    def push(self, chunk: AudioChunk) -> None:
        if chunk.ptt and not self._ptt:
            if self.seg.is_open and self._open is not None and self._open[1] is Trigger.VAD:
                self._takeover = (self._open[0], chunk.t_us)
            self._ptt = True
            t = now_us()
            self._barge_in(t, "press", self.gate.speaking(t))
        self._ptt = chunk.ptt
        self._handle(self.seg.push(chunk))

    def stall(self) -> None:
        self._handle(self.seg.stall())

    def end_of_stream(self) -> None:
        self._ptt = False
        self._handle(self.seg.end_of_stream())

    async def drain(self) -> None:
        """Wait for barge-ins still being handled."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def guard(self, on_text: OnText | None) -> OnText:
        """`on_text` (uid, text) behind the own-voice guard: a hands-free transcript that echoes the body is dropped.
        The guard's window is counted from the utterance's own speech, not from when its text arrived."""
        async def guarded(uid: str, text: str) -> None:
            at = self._hands_free.pop(uid, None)
            if at is not None:
                own, score = self.gate.is_own_voice(text, at[0], until_us=at[1])
                if own:
                    self.own_voice += 1
                    obs.emit("speech.own_voice", "a transcript matched what the body had just said; dropped",
                             utterance_id=uid, score=round(score, 2), words=len(words(text)))
                    self._out(f"{uid}: dropped: it matches what the body just said (own voice, score {score:.2f})")
                    return
            if on_text is not None:
                await on_text(uid, text)
        return guarded

    def _handle(self, events: list[SegmentEvent]) -> None:
        for ev in events:
            if self._show is not None:
                self._show(ev)
            if isinstance(ev, SpeechStarted):
                self._open = (ev.utterance_id, ev.trigger)
                continue
            self._open = None
            takeover, self._takeover = self._takeover, None
            if not ev.kept or ev.audio is None:
                continue
            start, end = ev.speech_window
            if ev.trigger is Trigger.VAD and self.gate.overlaps(start, end):
                self.gated += 1
                obs.emit("speech.gated", "a hands-free utterance overlapped the body's own speech; dropped",
                         utterance_id=ev.utterance_id, t_start_us=start, t_end_us=end, held_ms=ev.held_ms)
                self._out(f"  {ev.utterance_id} dropped: the body was speaking (half-duplex)")
                continue
            audio = ev.audio
            if takeover is not None and takeover[0] == ev.utterance_id and self.gate.overlaps(start, takeover[1]):
                audio = self._cut_before_press(ev.utterance_id, audio, takeover[1])
            if ev.trigger is Trigger.VAD:
                self._hands_free[ev.utterance_id] = (start, end)
                while len(self._hands_free) > GATE_SPANS_KEPT:
                    self._hands_free.pop(next(iter(self._hands_free)))
            self._submit(ev.utterance_id, audio.chunks())

    def _cut_before_press(self, uid: str, audio: UtteranceAudio, press_us: int) -> UtteranceAudio:
        """A press took over a hands-free utterance that the body's own speech had opened: what came before the
        press (less the pre-roll) is the body's voice, not the person's, so it is not transcribed."""
        cut = audio.starting_at(press_us - self.seg.settings.pre_roll_ms * 1000)
        self.cut_before_press += 1
        obs.emit("speech.gated", "a press took over a hands-free utterance during the body's speech; the audio before "
                 "the press was cut off", utterance_id=uid, t_start_us=audio.t_us, t_end_us=cut.t_us,
                 held_ms=round((cut.t_us - audio.t_us) / 1000))
        self._out(f"  {uid}: the audio before the press was the body speaking; cut off "
                  f"({(cut.t_us - audio.t_us) / 1000:.0f} ms)")
        return cut

    def _speech_began(self, t: int) -> None:
        """The gate's hook: speech began (a line sent, or a playback start). Held button: cut it off too."""
        if self._ptt:
            self._barge_in(t, "while held", True)

    def _barge_in(self, t: int, when: str, speaking: bool) -> None:
        if self._interrupt is None:
            return  # nothing here can stop the body's speech
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no event loop (a synchronous caller): nothing can be awaited here
            return
        if speaking:
            self.barge_ins += 1
        task = loop.create_task(self._do_barge_in(t, when, speaking))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _do_barge_in(self, t: int, when: str, speaking: bool) -> None:
        interrupt = self._interrupt
        if interrupt is None:
            return
        try:
            await interrupt()
        except Exception as e:  # broad-except: a failed interrupt must never stop the listening
            log.info("barge-in: the interrupt failed (%s)", type(e).__name__)
            if speaking:  # the body may still be speaking: the spans stay open, the gate keeps covering it
                obs.emit("speech.barge_in", "barge-in: the interrupt failed; the body may still be speaking",
                         when=when, outcome="failed", ms=round((now_us() - t) / 1000, 1))
                self._out(f"  barge-in ({when}): the interrupt FAILED ({type(e).__name__}); the body may still speak")
            return
        if speaking:
            self.gate.note_cancel(t)
            ms = (now_us() - t) / 1000
            obs.emit("speech.barge_in", "barge-in: the body's speech met the held button; the interrupt returned",
                     when=when, outcome="stopped", ms=round(ms, 1))
            self._out(f"  barge-in ({when}): the button was down while the body spoke; cancelled in {ms:.0f} ms")


# ---- step 1's measurement ------------------------------------------------------------------------------------------


@dataclass
class SelfTriggerCounter:
    """Counts what the segmenter emits while nobody talks (`tts-check --listen`): utterances overlapping the body's
    own speech are self-triggered (the gate drops them); others are noise the gate would let through."""

    gate: SpeakingGate
    started: int = 0
    during_speech: int = 0
    outside_speech: int = 0
    too_short: int = 0

    def on_event(self, ev: SegmentEvent) -> None:
        if isinstance(ev, SpeechStarted):
            self.started += 1
            return
        if not ev.kept:
            self.too_short += 1
        elif self.gate.overlaps(*ev.speech_window):
            self.during_speech += 1
            start, end = ev.speech_window
            obs.emit("speech.gated", "a hands-free utterance overlapped the body's own speech (counted by the check)",
                     utterance_id=ev.utterance_id, t_start_us=start, t_end_us=end, held_ms=ev.held_ms)
        else:
            self.outside_speech += 1

    def lines(self) -> list[str]:
        return [f"listening (hands-free; nobody should speak): {self.started} utterance(s) started; "
                f"{self.during_speech} overlapped the body's own speech (self-triggered: the half-duplex gate drops "
                f"them); {self.outside_speech} came outside it (the gate would let these through); {self.too_short} "
                f"too short to keep"]


async def run_follow(gate: SpeakingGate, body: Body) -> asyncio.Task[None]:
    """Start `gate.follow(body)` as a task; `stop_follow` ends it."""
    task = asyncio.get_running_loop().create_task(gate.follow(body))
    await asyncio.sleep(0)  # let it subscribe before speech starts
    return task


async def stop_follow(task: asyncio.Task[None] | None) -> None:
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


__all__ = ["SelfTriggerCounter", "SpeakingGate", "VoicePipeline", "echo_score", "run_follow", "stop_follow", "words"]
