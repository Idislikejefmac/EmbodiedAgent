"""mic-check: listen to a body's microphone for a few seconds and say what arrived (card P2-02).

It stands in for the plan's "write a WAV and play it back" check. Recordings may only be written
encrypted (DEC-023, answered 6 Dec 2026) and no encrypted store exists yet, so this check writes
nothing: it counts chunks and gaps, measures the level, and can hand the audio (held in memory, at most
one utterance long) to the local speech-to-text engine so the words can be read back on the console.

Body-agnostic: it uses only `Body.audio_in_stream()`.
"""

from __future__ import annotations

import array
import asyncio
import math
import sys
import time
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .. import obs
from ..body.base import Body
from ..body.types import AudioChunk
from ..limits import (ECHO_SPEAK_MAX_CHARS, MIC_CHECK_MAX_S, MIC_CHECK_SILENT_PEAK, SEGMENT_STALL_S, STT_UTTERANCE_TIMEOUT_S,
                      UTTERANCE_ID_MAX_CHARS, UTTERANCE_MAX_BYTES)

from .service import UtteranceTranscriber

if TYPE_CHECKING:
    from .duplex import SpeakingGate
    from .stt import SttEngine


@dataclass
class MicReport:
    """What one listen heard. Levels are of the 16-bit samples: 32,768 is full scale."""

    seconds: float = 0.0
    chunks: int = 0
    lost: int = 0  # chunks missing by the gaps in `seq`, within each stream
    out_of_order: int = 0  # chunks whose `seq` went backwards or repeated
    streams: int = 0  # how many `stream_id`s were seen (a mute and unmute makes a second)
    data_bytes: int = 0
    audio_s: float = 0.0
    ptt_chunks: int = 0
    peak: int = 0
    sum_squares: float = 0.0
    samples: int = 0
    formats: set[tuple[int, int]] = field(default_factory=set)  # (sample rate, channels)
    dropped_here: int = 0  # lost in this consumer's own queue (too slow), not by the body or the link
    ended_early: bool = False  # the stream ended before the time was up: the body ended capture (or closed)
    kept: list[AudioChunk] = field(default_factory=list, repr=False)
    _last_seq: dict[int, int] = field(default_factory=dict, repr=False)  # stream id -> highest seq seen

    @property
    def expected(self) -> int:
        return self.chunks + self.lost

    @property
    def lost_pct(self) -> float:
        return 100.0 * self.lost / self.expected if self.expected else 0.0

    @property
    def chunks_per_s(self) -> float:
        return self.chunks / self.seconds if self.seconds > 0 else 0.0

    @property
    def rms(self) -> float:
        return math.sqrt(self.sum_squares / self.samples) if self.samples else 0.0

    @property
    def silent(self) -> bool:
        """Nothing but (near) zeros: a blocked or muted microphone gives this, not an error."""
        return self.chunks > 0 and self.peak <= MIC_CHECK_SILENT_PEAK

    def add(self, chunk: AudioChunk) -> None:
        last_seq = self._last_seq
        if chunk.stream_id not in last_seq:
            self.streams += 1
            last_seq[chunk.stream_id] = -1
        previous = last_seq[chunk.stream_id]
        if chunk.seq > previous:
            self.lost += chunk.seq - previous - 1
            last_seq[chunk.stream_id] = chunk.seq
        else:
            self.out_of_order += 1
        self.chunks += 1
        self.data_bytes += len(chunk.data)
        self.audio_s += chunk.duration_s
        self.ptt_chunks += chunk.ptt
        self.formats.add((chunk.sample_rate_hz, chunk.channels))
        samples = array.array("h")
        samples.frombytes(chunk.data)
        if sys.byteorder == "big":
            samples.byteswap()  # the wire is little-endian
        if samples:
            self.peak = max(self.peak, max(abs(min(samples)), max(samples)))
            self.sum_squares += float(sum(s * s for s in samples))
            self.samples += len(samples)

    def lines(self) -> list[str]:
        def db(level: float) -> str:
            return f"{20 * math.log10(level / 32768):.1f} dBFS" if level > 0 else "silence"

        formats = ", ".join(f"{rate} Hz x{channels}" for rate, channels in sorted(self.formats)) or "none"
        out = [f"listened {self.seconds:.1f} s: {self.chunks} chunks ({self.chunks_per_s:.2f} a second; 12.5 expected), "
               f"{self.audio_s:.1f} s of audio, {self.data_bytes} bytes, format {formats}",
               f"lost {self.lost} of {self.expected} ({self.lost_pct:.2f} percent; the card allows under 0.5), "
               f"out of order {self.out_of_order}, streams {self.streams}, lost in this check's own queue {self.dropped_here}",
               f"level: peak {db(self.peak)}, average {db(self.rms)}; push-to-talk held on {self.ptt_chunks} chunks"]
        if self.ended_early:
            out.append(f"THE BODY ENDED CAPTURE BY ITSELF after {self.seconds:.1f} s (its recorder stopped); the listen "
                       "ended early and an open utterance was closed")
        if self.chunks == 0:
            out.append("NO AUDIO ARRIVED: is the microphone switched off on the body, or its permission missing?")
        elif self.silent:
            out.append("ONLY SILENCE ARRIVED: the body may be blocking the microphone (is its app on screen?)")
        return out


def echo_line(text: str) -> str:
    """What the body says back for one decoded utterance: "I heard: <words>" or "I heard nothing."
    Control characters become spaces (the protocol refuses them); the line is cut to ECHO_SPEAK_MAX_CHARS."""
    words = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()
    return f"I heard: {words}"[:ECHO_SPEAK_MAX_CHARS] if words else "I heard nothing."


def make_echo(body: Body, gate: SpeakingGate | None = None) -> Callable[[str, str], Awaitable[None]]:
    """The `on_text` for LiveDecoder: speak the echo line through the body, interrupting any earlier one.
    The utterance id of the speech is "echo-" plus the utterance's. `gate`, if given, is told first (the
    half-duplex gate and the own-voice guard, brain/voice/duplex.py). Raises whatever speak_text raises."""
    async def echo(uid: str, text: str) -> None:
        line, sid = echo_line(text), f"echo-{uid}"[:UTTERANCE_ID_MAX_CHARS]
        if gate is not None:
            gate.note_cancel()  # the interrupting line cuts off the one before
            gate.note_sent(sid, line)
        await body.speak_text(line, utterance_id=sid, interrupt=True)
    return echo


class LiveDecoder:
    """Decodes each utterance as soon as it ends, while listening goes on (mic-check --segment --transcribe).

    `submit()` (called on the event loop when an utterance ends) queues it; one worker task decodes the
    queue in order, one at a time, through `engine` (whose `finish()` runs off the loop), so the audio
    intake never waits on a decode. `drain()` waits for what is still in flight. In memory only."""

    def __init__(self, engine: SttEngine, out: Callable[[str], None] = print,
                 clock: Callable[[], float] = time.monotonic,
                 on_text: Callable[[str, str], Awaitable[None]] | None = None, body: Body | None = None,
                 timeout_s: float = STT_UTTERANCE_TIMEOUT_S) -> None:
        self._transcriber = UtteranceTranscriber(engine, body, timeout_s=timeout_s)  # one retry, then "I didn't catch that."
        self._out = out
        self._clock = clock
        self._on_text = on_text  # awaited in its own task after each decode (mic-check --echo); text may be ""
        self._pending: set[asyncio.Task[None]] = set()
        self._queue: asyncio.Queue[tuple[str, list[AudioChunk], float] | None] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self.decoded = 0
        self.heard_s = 0.0  # seconds of audio decoded (the session summary's speech meter)
        self.ok = True

    def submit(self, uid: str, chunks: list[AudioChunk]) -> None:
        self._ensure_worker()
        self._queue.put_nowait((uid, chunks, self._clock()))

    def _ensure_worker(self) -> None:
        """Start the worker, or replace one that has ended (it should not: `_run` catches per utterance), so nothing
        is ever queued to a dead task."""
        w = self._worker
        if w is not None and not w.done():
            return
        if w is not None:
            problem = "cancelled" if w.cancelled() else type(w.exception()).__name__
            self._out(f"speech to text: the decode worker had stopped ({problem}); started again")
            self.ok = False
        self._worker = asyncio.get_running_loop().create_task(self._run())

    async def drain(self) -> bool:
        """Wait for every submitted utterance to be decoded and printed; False if the engine failed."""
        if self._worker is not None:
            self._ensure_worker()
            self._queue.put_nowait(None)
            await self._worker
            self._worker = None
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)
        return self.ok

    async def _notify(self, uid: str, text: str) -> None:
        if self._on_text is None:
            return
        try:
            await self._on_text(uid, text)
        except Exception as e:  # broad-except: a failed echo never stops the listening
            self._out(f"{uid}: echo failed: {type(e).__name__}: {e}")

    async def _run(self) -> None:
        while (item := await self._queue.get()) is not None:
            uid, chunks, ended = item
            try:
                r = await self._transcriber.transcribe(uid, chunks)
            except Exception as e:  # broad-except: one utterance's failure (SttCancelled, a bug) must not end the worker
                self._out(f"{uid}: speech to text could not run: {type(e).__name__}: {e}")
                self.ok = False
                continue
            if r is None:  # both attempts failed; the body has said it did not catch that
                self._out(f"{uid}: speech to text could not run: {self._transcriber.last_error}")
                self.ok = False
                continue
            self.decoded += 1
            self.heard_s += r.duration_s
            self._out(f"{uid}: {r.duration_s:.1f} s decoded in {r.decode_ms:.0f} ms"
                      + (f" (empty: {r.empty_reason})" if r.empty_reason else ""))
            self._out(f"{uid}: heard: {r.text}" if r.text else f"{uid}: heard: (no words)")
            release_to_text_ms = (self._clock() - ended) * 1000
            self._out(f"{uid}: {release_to_text_ms:.0f} ms from release to text")
            obs.emit("speech.release_to_text", "an utterance went from release to text", utterance_id=uid,
                     ms=round(release_to_text_ms, 1), decode_ms=round(r.decode_ms, 1), audio_s=round(r.duration_s, 2),
                     chars=len(r.text))
            if self._on_text is not None:  # its own task: the next decode never waits for the speech request
                task = asyncio.get_running_loop().create_task(self._notify(uid, r.text or ""))
                self._pending.add(task)
                task.add_done_callback(self._pending.discard)


async def listen(body: Body, seconds: float, *, keep_bytes: int = 0,
                 on_chunk: Callable[[AudioChunk], None] | None = None,
                 on_idle: Callable[[], None] | None = None, idle_s: float = SEGMENT_STALL_S) -> MicReport:
    """Open the body's microphone stream for `seconds` and measure what arrives. Up to `keep_bytes` of
    the audio are kept in the report (in memory only) for a caller that wants to transcribe it.
    `on_chunk`, if given, sees every chunk as it arrives (`mic-check --segment` feeds the segmenter with it).
    `on_idle`, if given, is called each time no chunk has arrived for `idle_s` (`mic-check --segment` ends a
    stalled utterance with it, as `segment_stream` does: never left open until the audio resumes).
    Raises NotSupported when the body has no microphone, ValueError for a bad duration."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= MIC_CHECK_MAX_S:
        raise ValueError(f"mic-check listens for more than 0 and at most {MIC_CHECK_MAX_S} seconds")
    if not 0 <= keep_bytes <= UTTERANCE_MAX_BYTES:
        raise ValueError(f"mic-check keeps at most {UTTERANCE_MAX_BYTES} bytes (one utterance)")
    report = MicReport()
    kept = 0
    stream = body.audio_in_stream()
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        while (left := started + seconds - loop.time()) > 0:
            wait = left if on_idle is None else min(left, idle_s)
            try:
                chunk = await asyncio.wait_for(anext(stream), wait)
            except StopAsyncIteration:  # the body ended capture by itself (or closed)
                report.ended_early = True
                break
            except TimeoutError:
                if on_idle is not None and wait < left:  # quiet for idle_s, and the time is not up yet
                    on_idle()
                    continue
                break  # the time is up
            report.add(chunk)
            if on_chunk is not None:
                on_chunk(chunk)
            if kept + len(chunk.data) <= keep_bytes:
                report.kept.append(chunk)
                kept += len(chunk.data)
    finally:
        report.seconds = loop.time() - started
        report.dropped_here = stream.dropped
        await stream.aclose()
    return report
