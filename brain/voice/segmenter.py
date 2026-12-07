"""The utterance segmenter (card P2-03, docs/vad.md): microphone chunks in, utterances with exact times out.

    seg = Segmenter(SileroVad(), Settings(mode=Mode.PUSH_TO_TALK))
    for chunk in chunks:                    # AudioChunk from Body.audio_in_stream(), live or replayed
        for event in seg.push(chunk):       # SpeechStarted, then UtteranceEnded (with the audio, in memory)
            ...
    seg.end_of_stream()                     # the stream ended: an open utterance is ended, never left open

States (the plan's): silence -> speech_started -> speech <-> trailing_silence -> utterance_ended -> silence.

**Push-to-talk owns the utterance** (Jeff, 6 Dec 2026: "with push to talk it should continue listening until that
button is released (or 30 seconds until we get this worked out)"). `ptt` is a level on every chunk. The first
chunk with it set starts an utterance (with the pre-roll in front); the first chunk without it ends the utterance
after PTT_TAIL_MS more audio (the tail: people let go while the last syllable still sounds; reason `released`); no silence ends it while the button is held, and the outside end-of-turn hook is
refused for it. In hands-free mode the VAD starts an utterance on a speech frame and ends it after
VAD_END_SILENCE_MS of silence (provisional: DEC-051 is open for hands-free); a press during a hands-free
utterance hands it to the button.

**The 30 s cap** (UTTERANCE_MAX_S, DEC-050): the buffer never exceeds UTTERANCE_MAX_BYTES. When it is full the
utterance is ended, flagged `forced` (reason `max_length`), and nothing more is collected until the button is
released (push-to-talk) or the speaker falls silent for the end-silence time (hands-free). Whether a continuation
piece should follow was NOT decided by Jeff, so none is made: `_force_cut` is the one place to add it.

**Minimum length:** an utterance held (push-to-talk) or spoken (hands-free: first to last speech frame) for less
than UTTERANCE_MIN_MS is ended with `kept` false and no audio (a click or a cough). A forced cut is always kept.

**Never stuck open:** a `stream_id` change ends an open utterance (`stream_change`; if the button is still held on
the new stream, a new utterance starts); a hole in `seq` longer than SEGMENT_GAP_MAX_MS ends it (`gap`; each lost
chunk counts at least SEGMENT_NOMINAL_CHUNK_MS), a shorter one is bridged and counted in `lost_chunks`; a chunk that
is not 16 kHz mono pcm_s16le ends it (`bad_format`) and is skipped; a repeated or backward `seq` is ignored, but
SEGMENT_SEQ_RESTART_CHUNKS of them in a row mean the body's counter restarted (`seq_restart`: the stream is followed
again from that chunk); `end_of_stream()` ends it (`stream_end`); and a live driver ends it (`stalled`) when no audio
arrives for SEGMENT_STALL_S, by calling `stall()`: `segment_stream` does, and so does mic-check through
`listen(on_idle=...)`.

**Deterministic:** no clock is read. Times come only from the chunks: `t_us` (brain clock) and `t_body_us` (the
body's own clock) of the chunk an utterance starts in, plus the samples since (one frame is exactly 32,000 us).
The same chunks and calls in the same order give the same events, so replaying a recorded session gives what the
live run gave. Only `segment_stream`'s stall timer uses time, and a replay never stalls.

**Nothing is written to disk** (DEC-023: recordings are encrypted or not made, and no encrypted store exists): the
audio is held in memory in the UtteranceEnded event. Body-agnostic: only AudioChunk is consumed.
"""

from __future__ import annotations

import asyncio
import math
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .. import obs
from ..body.streams import BodyStream
from ..body.types import IDENTIFIER, AudioChunk
from ..limits import (AUDIO_IN_MAX_CHUNK_BYTES, AUDIO_IN_RATE_HZ, PTT_TAIL_MS, SEGMENT_GAP_MAX_MS,
                      SEGMENT_NOMINAL_CHUNK_MS, SEGMENT_SEQ_RESTART_CHUNKS, SEGMENT_STALL_S, UTTERANCE_MAX_S, UTTERANCE_MIN_MS, VAD_END_SILENCE_MS, VAD_END_THRESHOLD, VAD_PRE_ROLL_MS,
                      VAD_START_THRESHOLD)
from .vad import FRAME_BYTES, FRAME_SAMPLES, Vad, VadFrame

FRAME_US = FRAME_SAMPLES * 1_000_000 // AUDIO_IN_RATE_HZ  # 32,000: exact at 16 kHz
FRAME_MS = FRAME_US // 1000


class State(StrEnum):
    SILENCE = "silence"
    SPEECH_STARTED = "speech_started"
    SPEECH = "speech"
    TRAILING_SILENCE = "trailing_silence"
    UTTERANCE_ENDED = "utterance_ended"


class Mode(StrEnum):
    PUSH_TO_TALK = "push_to_talk"  # only the button starts an utterance (Jeff, 6 Dec 2026: push-to-talk first)
    HANDS_FREE = "hands_free"  # the VAD starts and ends utterances; the button still overrides it


class Trigger(StrEnum):
    PUSH_TO_TALK = "push_to_talk"
    VAD = "vad"


class EndReason(StrEnum):
    RELEASED = "released"  # the push-to-talk button was released
    END_SILENCE = "end_silence"  # hands-free: VAD_END_SILENCE_MS of silence
    MAX_LENGTH = "max_length"  # the 30 s cap: a forced cut
    END_OF_TURN = "end_of_turn"  # the outside hook (a speech vendor's own end-of-turn signal)
    STREAM_CHANGE = "stream_change"  # a new stream_id: the audio is not continuous
    GAP = "gap"  # more than SEGMENT_GAP_MAX_MS of chunks were lost
    BAD_FORMAT = "bad_format"  # a chunk that is not 16 kHz mono pcm_s16le
    STREAM_END = "stream_end"  # end_of_stream(): the stream closed
    SEQ_RESTART = "seq_restart"  # SEGMENT_SEQ_RESTART_CHUNKS chunks in a row went backwards: the body's counter restarted
    STALLED = "stalled"  # live only: no audio for SEGMENT_STALL_S


def _check_number(value: object, what: str, low: float, high: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise ValueError(f"{what} must be a number from {low:g} to {high:g}, got {value!r:.40}")


@dataclass(frozen=True)
class Settings:
    """Tuning. Defaults are the named limits; every value is range-checked."""

    mode: Mode = Mode.PUSH_TO_TALK
    start_threshold: float = VAD_START_THRESHOLD
    end_threshold: float = VAD_END_THRESHOLD
    end_silence_ms: int = VAD_END_SILENCE_MS
    pre_roll_ms: int = VAD_PRE_ROLL_MS
    min_ms: int = UTTERANCE_MIN_MS
    max_s: int = UTTERANCE_MAX_S
    gap_max_ms: int = SEGMENT_GAP_MAX_MS

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", Mode(self.mode))
        _check_number(self.start_threshold, "start_threshold", 0.0, 1.0)
        _check_number(self.end_threshold, "end_threshold", 0.0, self.start_threshold)
        _check_number(self.end_silence_ms, "end_silence_ms", FRAME_MS, 10_000)
        _check_number(self.pre_roll_ms, "pre_roll_ms", 0, 2_000)
        _check_number(self.min_ms, "min_ms", 0, 10_000)
        _check_number(self.max_s, "max_s", 1, UTTERANCE_MAX_S)
        _check_number(self.gap_max_ms, "gap_max_ms", 0, 10_000)

    @property
    def max_bytes(self) -> int:
        return int(self.max_s) * AUDIO_IN_RATE_HZ * 2

    @property
    def pre_roll_frames(self) -> int:
        return math.ceil(self.pre_roll_ms * 1000 / FRAME_US)


def _later(t_us: int | None, samples: int) -> int | None:
    return None if t_us is None else t_us + samples * 1_000_000 // AUDIO_IN_RATE_HZ


@dataclass(frozen=True)
class UtteranceAudio:
    """An utterance's audio, 16 kHz mono pcm_s16le, held in memory only. `t_us` is its first sample."""

    pcm: bytes = field(repr=False)
    t_us: int
    t_body_us: int | None

    @property
    def duration_s(self) -> float:
        return len(self.pcm) / 2 / AUDIO_IN_RATE_HZ

    def starting_at(self, t_us: int) -> UtteranceAudio:
        """The audio from `t_us` on (brain clock): what came before is cut off (none if `t_us` is at or before the
        first sample; all of it if `t_us` is past the end)."""
        samples = max(0, min(len(self.pcm) // 2, (t_us - self.t_us) * AUDIO_IN_RATE_HZ // 1_000_000))
        if samples == 0:
            return self
        return UtteranceAudio(self.pcm[samples * 2:], self.t_us + samples * 1_000_000 // AUDIO_IN_RATE_HZ,
                              _later(self.t_body_us, samples))

    def chunks(self, stream_id: int = 0) -> list[AudioChunk]:
        """The audio as AudioChunks of at most AUDIO_IN_MAX_CHUNK_BYTES, ready for SttEngine.feed()."""
        out: list[AudioChunk] = []
        for seq, at in enumerate(range(0, len(self.pcm), AUDIO_IN_MAX_CHUNK_BYTES)):
            out.append(AudioChunk(stream_id, seq, AUDIO_IN_RATE_HZ, 1, self.pcm[at:at + AUDIO_IN_MAX_CHUNK_BYTES],
                                  _later(self.t_us, at // 2) or 0, _later(self.t_body_us, at // 2)))
        return out


@dataclass(frozen=True)
class SpeechStarted:
    utterance_id: str
    trigger: Trigger
    t_us: int  # the first sample of the utterance's audio (the pre-roll included)
    t_body_us: int | None
    stream_id: int

    def to_json(self) -> dict[str, Any]:
        return {"event": "speech_started", "utterance_id": self.utterance_id, "trigger": self.trigger.value,
                "t_us": self.t_us, "t_body_us": self.t_body_us, "stream_id": self.stream_id}


@dataclass(frozen=True)
class UtteranceEnded:
    utterance_id: str
    reason: EndReason
    kept: bool  # False: shorter than the minimum; no audio
    forced: bool  # the 30 s cap cut it
    trigger: Trigger  # who owned it at the end
    t_start_us: int
    t_end_us: int  # just after the last sample collected
    t_body_start_us: int | None
    t_body_end_us: int | None
    held_ms: int  # audio collected after the start (the pre-roll not counted)
    speech_ms: int  # frames the VAD called speech
    lost_chunks: int  # chunks missing inside the utterance (bridged holes)
    audio: UtteranceAudio | None = field(repr=False)
    # The speech itself (brain clock): the start of the first frame the VAD called speech and the end of the last one.
    # None when no frame was speech (push-to-talk silence). The echo gate tests these, not the padded window above.
    t_speech_start_us: int | None = None
    t_speech_end_us: int | None = None

    @property
    def speech_window(self) -> tuple[int, int]:
        """(start, end) of the speech itself, or of the whole utterance when no frame was speech."""
        if self.t_speech_start_us is None or self.t_speech_end_us is None:
            return self.t_start_us, self.t_end_us
        return self.t_speech_start_us, self.t_speech_end_us

    def to_json(self) -> dict[str, Any]:
        return {"event": "utterance_ended", "utterance_id": self.utterance_id, "reason": self.reason.value,
                "kept": self.kept, "forced": self.forced, "trigger": self.trigger.value,
                "t_start_us": self.t_start_us, "t_end_us": self.t_end_us, "t_body_start_us": self.t_body_start_us,
                "t_body_end_us": self.t_body_end_us, "held_ms": self.held_ms, "speech_ms": self.speech_ms,
                "lost_chunks": self.lost_chunks, "audio_bytes": 0 if self.audio is None else len(self.audio.pcm),
                "t_speech_start_us": self.t_speech_start_us, "t_speech_end_us": self.t_speech_end_us}


SegmentEvent = SpeechStarted | UtteranceEnded


@dataclass
class _Frame:
    pcm: bytes
    t_us: int
    t_body_us: int | None


@dataclass
class _Open:
    uid: str
    trigger: Trigger
    t_us: int
    t_body_us: int | None
    end_us: int
    end_body_us: int | None
    buf: bytearray = field(default_factory=bytearray)
    held_samples: int = 0
    speech_span_samples: int = 0  # held samples up to the end of the last speech frame
    speech_frames: int = 0
    silence_ms: int = 0
    lost_chunks: int = 0
    tail_left: int | None = None  # push-to-talk, after the release: samples of tail still to collect
    tail_taken: int = 0  # tail samples collected (not counted towards the minimum length)
    speech_start_us: int | None = None  # the first speech frame's start (brain clock)
    speech_end_us: int | None = None  # the last speech frame's end


class Segmenter:
    """Turns AudioChunks into SpeechStarted and UtteranceEnded events. Not thread-safe; one stream at a time."""

    def __init__(self, vad: Vad, settings: Settings | None = None, *, id_prefix: str = "u") -> None:
        if not isinstance(id_prefix, str) or len(id_prefix) > 48 or not IDENTIFIER.match(id_prefix):
            raise ValueError("id_prefix must be an identifier of at most 48 characters")
        self.vad = vad
        self.settings = settings or Settings()
        self._prefix = id_prefix
        self._count = 0
        self._state = State.SILENCE
        self._open: _Open | None = None
        self._stream: int | None = None
        self._last_seq = -1
        self._last_frames = 0  # samples in the last chunk taken
        self._backward = 0  # chunks in a row whose seq was not above the last
        self._residue = bytearray()  # samples not yet a whole frame
        self._res_t = 0
        self._res_tb: int | None = None
        self._preroll: deque[_Frame] = deque(maxlen=self.settings.pre_roll_frames)
        self._hold: Trigger | None = None  # after a forced cut: wait for the release (ptt) or silence (vad)
        self._hold_silence_ms = 0
        # counters, for checks and the doc
        self.chunks = 0
        self.skipped_format = 0
        self.out_of_order = 0
        self.lost_chunks = 0

    @property
    def state(self) -> State:
        return self._state

    @property
    def is_open(self) -> bool:
        return self._open is not None

    # ---- input ------------------------------------------------------------------------------------------------

    def push(self, chunk: AudioChunk) -> list[SegmentEvent]:
        """Feed one chunk; returns the events it caused, in order."""
        out: list[SegmentEvent] = []
        if (chunk.sample_rate_hz != AUDIO_IN_RATE_HZ or chunk.channels != 1 or chunk.encoding != "pcm_s16le"):
            self.skipped_format += 1
            out += self._break(EndReason.BAD_FORMAT)
            self._stream = None
            return out
        if chunk.stream_id != self._stream:
            if self._stream is not None:
                out += self._break(EndReason.STREAM_CHANGE)
            self._stream = chunk.stream_id
            self._backward = 0
        elif chunk.seq <= self._last_seq:
            self.out_of_order += 1
            self._backward += 1
            if self._backward < SEGMENT_SEQ_RESTART_CHUNKS:
                return out  # a repeat or a late chunk: ignored
            out += self._break(EndReason.SEQ_RESTART)  # the body's counter restarted: follow it from here
            self.out_of_order -= 1  # this chunk is taken as the new stream's first
            self._backward = 0
        elif chunk.seq > self._last_seq + 1:
            lost = chunk.seq - self._last_seq - 1
            self.lost_chunks += lost
            # Each lost chunk counts at least the nominal length: a short or empty chunk after a hole never hides it.
            per_chunk = max(chunk.frames, self._last_frames, SEGMENT_NOMINAL_CHUNK_MS * AUDIO_IN_RATE_HZ // 1000)
            if lost * per_chunk * 1000 // AUDIO_IN_RATE_HZ > self.settings.gap_max_ms:
                out += self._break(EndReason.GAP)
            else:
                self._residue.clear()  # a partial frame never straddles a hole
                if self._open is not None:
                    self._open.lost_chunks += lost
        self._backward = 0
        self._last_seq = chunk.seq
        self._last_frames = chunk.frames
        self.chunks += 1

        # The button's edges, before this chunk's audio: a press starts, a release ends at once.
        if chunk.ptt:
            if self._open is not None and self._open.tail_left is not None:
                self._flush_residue()  # pressed again within the tail: the first utterance ends here, no merge
                out += self._end(EndReason.RELEASED)
            if self._open is None and self._hold is None:
                at = (self._res_t, self._res_tb) if self._residue else (chunk.t_us, chunk.t_body_us)
                out += self._start(Trigger.PUSH_TO_TALK, *at)
            elif self._open is not None:
                self._open.trigger = Trigger.PUSH_TO_TALK  # the button now owns a hands-free utterance
        else:
            if self._hold is Trigger.PUSH_TO_TALK:
                self._hold = None
            if self._open is not None and self._open.trigger is Trigger.PUSH_TO_TALK and self._open.tail_left is None:
                # The tail starts; the audio flows on. The held partial frame (residue) is completed by tail samples, so it
                # is added to the allowance and counted as held, not as tail.
                self._open.tail_left = PTT_TAIL_MS * AUDIO_IN_RATE_HZ // 1000 + len(self._residue) // 2
                self._open.tail_taken = -(len(self._residue) // 2)

        if not self._residue:
            self._res_t, self._res_tb = chunk.t_us, chunk.t_body_us
        self._residue += chunk.data
        while len(self._residue) >= FRAME_BYTES:
            frame = _Frame(bytes(self._residue[:FRAME_BYTES]), self._res_t, self._res_tb)
            del self._residue[:FRAME_BYTES]
            self._res_t += FRAME_US
            self._res_tb = None if self._res_tb is None else self._res_tb + FRAME_US
            out += self._frame(frame, ptt_held=chunk.ptt)
        return out

    def end_turn(self) -> list[SegmentEvent]:
        """The outside end-of-turn hook (a speech vendor's own end signal): ends a hands-free utterance now.
        Refused (returns no events) while the push-to-talk button owns the utterance: only the release ends it."""
        if self._open is None or self._open.trigger is Trigger.PUSH_TO_TALK:
            return []
        return self._end(EndReason.END_OF_TURN)

    def stall(self) -> list[SegmentEvent]:
        """No audio for too long (the live driver's timer): end an open utterance."""
        return self._break(EndReason.STALLED) if self._open is not None else []

    def end_of_stream(self) -> list[SegmentEvent]:
        """The stream ended: end an open utterance and forget the stream."""
        out = self._break(EndReason.STREAM_END)
        self._stream = None
        return out

    # ---- the state machine ------------------------------------------------------------------------------------

    def _start(self, trigger: Trigger, t_us: int, t_body_us: int | None) -> list[SegmentEvent]:
        """Open an utterance with the pre-roll in front; (t_us, t_body_us) is where its own audio begins. A
        push-to-talk start's partial frame (residue) flows into the next frame by itself, so it is not copied here."""
        self._count += 1
        uid = f"{self._prefix}-{self._count:06d}"
        t, tb = (self._preroll[0].t_us, self._preroll[0].t_body_us) if self._preroll else (t_us, t_body_us)
        o = _Open(uid, trigger, t, tb, t, tb)
        for f in self._preroll:
            o.buf += f.pcm
            o.end_us, o.end_body_us = f.t_us + FRAME_US, _later(f.t_body_us, FRAME_SAMPLES)
        self._preroll.clear()
        self._open = o
        self._state = State.SPEECH_STARTED
        ev = SpeechStarted(uid, trigger, t, tb, self._stream if self._stream is not None else 0)
        obs.emit("speech.started", f"utterance {uid} started ({trigger.value})", utterance_id=uid,
                 trigger=trigger.value, t_us=t, t_body_us=tb, stream_id=ev.stream_id)
        return [ev]

    def _append(self, pcm: bytes, t_us: int, t_body_us: int | None) -> bool:
        """Add held audio to the open utterance, never past the cap. True when the cap is reached."""
        o = self._open
        if o is None:
            raise RuntimeError("no utterance is open (segmenter state error)")
        take = pcm[:max(0, self.settings.max_bytes - len(o.buf))]
        if o.tail_left is not None:
            take = take[:o.tail_left * 2]
            o.tail_left -= len(take) // 2
            o.tail_taken += len(take) // 2
        o.buf += take
        o.held_samples += len(take) // 2
        o.end_us, o.end_body_us = t_us + len(take) // 2 * 1_000_000 // AUDIO_IN_RATE_HZ, _later(t_body_us, len(take) // 2)
        return len(o.buf) >= self.settings.max_bytes

    def _flush_residue(self) -> None:
        if self._open is not None and self._residue:
            self._append(bytes(self._residue), self._res_t, self._res_tb)
        self._residue.clear()

    def _frame(self, frame: _Frame, *, ptt_held: bool) -> list[SegmentEvent]:
        st = self.settings
        p = self.vad.probability(VadFrame(frame.pcm))
        speech = p >= st.start_threshold
        if self._state is State.UTTERANCE_ENDED:
            self._state = State.SILENCE
        if self._open is None:
            if self._hold is Trigger.VAD:
                self._hold_silence_ms = self._hold_silence_ms + FRAME_MS if p < st.end_threshold else 0
                if self._hold_silence_ms >= st.end_silence_ms:
                    self._hold, self._hold_silence_ms = None, 0
            elif self._hold is None and st.mode is Mode.HANDS_FREE and speech and not ptt_held:
                out = self._start(Trigger.VAD, frame.t_us, frame.t_body_us)
                return out + self._held(frame, p)
            self._preroll.append(frame)
            return []
        return self._held(frame, p)

    def _held(self, frame: _Frame, p: float) -> list[SegmentEvent]:
        """One frame inside the open utterance."""
        st, o = self.settings, self._open
        if o is None:
            raise RuntimeError("no utterance is open (segmenter state error)")
        full = self._append(frame.pcm, frame.t_us, frame.t_body_us)
        if p >= st.start_threshold:
            o.speech_frames += 1
            o.speech_span_samples = o.held_samples
            if o.speech_start_us is None:
                o.speech_start_us = frame.t_us
            o.speech_end_us = frame.t_us + FRAME_US
            o.silence_ms = 0
            self._state = State.SPEECH
        elif p < st.end_threshold or self._state is State.TRAILING_SILENCE:
            o.silence_ms += FRAME_MS
            self._state = State.TRAILING_SILENCE
            if o.trigger is Trigger.VAD and o.silence_ms >= st.end_silence_ms:
                return self._end(EndReason.END_SILENCE)  # never with push-to-talk: only the release ends that
        elif self._state is State.SPEECH_STARTED:
            self._state = State.SPEECH
        if full:
            return self._force_cut()
        if o.tail_left == 0:
            return self._end(EndReason.RELEASED)  # the tail is complete
        return []

    def _force_cut(self) -> list[SegmentEvent]:
        """The 30 s cap. THE one place a continuation piece would start, if Jeff decides for one (DEC-050 left it
        open): today nothing more is collected until the release (push-to-talk) or a silence (hands-free)."""
        o = self._open
        if o is None:
            raise RuntimeError("no utterance is open (segmenter state error)")
        if o.tail_left is None:  # in the tail the button is already up: nothing to wait for
            self._hold, self._hold_silence_ms = o.trigger, 0
        return self._end(EndReason.MAX_LENGTH, forced=True)

    def _end(self, reason: EndReason, *, forced: bool = False) -> list[SegmentEvent]:
        o = self._open
        if o is None:
            raise RuntimeError("no utterance is open (segmenter state error)")
        self._open = None
        self._state = State.UTTERANCE_ENDED
        held_ms = o.held_samples * 1000 // AUDIO_IN_RATE_HZ
        length_ms = (o.held_samples - o.tail_taken) * 1000 // AUDIO_IN_RATE_HZ if o.trigger is Trigger.PUSH_TO_TALK else o.speech_span_samples * 1000 // AUDIO_IN_RATE_HZ
        kept = forced or length_ms >= self.settings.min_ms
        audio = UtteranceAudio(bytes(o.buf), o.t_us, o.t_body_us) if kept else None
        ev = UtteranceEnded(o.uid, reason, kept, forced, o.trigger, o.t_us, o.end_us, o.t_body_us, o.end_body_us,
                            held_ms, o.speech_frames * FRAME_MS, o.lost_chunks, audio, o.speech_start_us,
                            o.speech_end_us)
        obs.emit("speech.ended", f"utterance {o.uid} ended ({reason.value}{', kept' if kept else ', too short'})",
                 utterance_id=o.uid, reason=reason.value, kept=kept, forced=forced, trigger=o.trigger.value,
                 t_start_us=o.t_us, t_end_us=o.end_us, held_ms=held_ms, speech_ms=ev.speech_ms,
                 lost_chunks=o.lost_chunks, audio_bytes=len(o.buf) if kept else 0)
        return [ev]

    def _break(self, reason: EndReason) -> list[SegmentEvent]:
        """The audio stops being continuous: end an open utterance (with its partial frame) and start clean."""
        out: list[SegmentEvent] = []
        if self._open is not None:
            self._flush_residue()
            out = self._end(reason)
        self._residue.clear()
        self._preroll.clear()
        self.vad.reset()
        if self._hold is Trigger.VAD:
            self._hold, self._hold_silence_ms = None, 0
        return out


def segment_chunks(chunks: Iterable[AudioChunk], vad: Vad, settings: Settings | None = None, *,
                   id_prefix: str = "u") -> list[SegmentEvent]:
    """Replay: run a fresh segmenter over recorded chunks, then end the stream. Gives what the live run gave."""
    seg = Segmenter(vad, settings, id_prefix=id_prefix)
    out: list[SegmentEvent] = []
    for chunk in chunks:
        out += seg.push(chunk)
    return out + seg.end_of_stream()


async def segment_stream(stream: BodyStream[AudioChunk], seg: Segmenter, on_event: Callable[[SegmentEvent], None],
                         *, stall_s: float = SEGMENT_STALL_S) -> None:
    """The live driver: feed `stream` to `seg` until the stream ends, calling `on_event` for each event. While an
    utterance is open and no chunk arrives for `stall_s`, it is ended (`stalled`). Does not close the stream."""
    try:
        while True:
            try:
                if seg.is_open:
                    chunk = await asyncio.wait_for(anext(stream), stall_s)
                else:
                    chunk = await anext(stream)
            except TimeoutError:
                for ev in seg.stall():
                    on_event(ev)
                continue
            except StopAsyncIteration:
                break
            for ev in seg.push(chunk):
                on_event(ev)
    finally:
        for ev in seg.end_of_stream():
            on_event(ev)
