"""tts-check: measure streamed speech on a body, free of charge (card P2-05; docs/tts.md).

No model is called. A fixed three-sentence reply is fed to the sentence-streaming voice (brain/voice/tts.py) in
small pieces at about a fast model's pace, then `tries` replies are each cancelled while the body is talking. The
body's `playback_started` and `playback_finished` events give the card's numbers:

- first audio: from the moment the first sentence was complete to the body starting to play it (target
  TTS_FIRST_AUDIO_TARGET_MS);
- the longest gap between two sentences that were already waiting on the body (target TTS_GAP_TARGET_MS);
- each cancel: from the cancel call to the body reporting the sentence stopped (target TTS_SILENCE_TARGET_MS),
  and whether it stopped at all ("cancel works every time in 10 tries"). A try counts only if the body was heard
  to start the reply and then reported a started sentence `stopped`; any other try measured nothing and fails the
  check.

Times on the body's clock are turned into brain time with the link's clock offset, so they are good to a few
milliseconds. A body that reports no playback events still speaks, but nothing can be measured: the check says so.

With a `segmenter` (`tts-check --listen`, card P2-07 step 1), the body's microphone is listened to the whole time
with hands-free segmenting, and every utterance it emits is counted (brain/voice/duplex.py SelfTriggerCounter): with
nobody talking, those that overlap the body's own speech are self-triggered (the half-duplex gate drops them). The
count is printed; it does not change whether the check passes.
Body-agnostic: only the Body interface.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from ..body.base import Body
from ..limits import (ECHO_TAIL_MS, STANDIN_FIRST_TEXT_S, STANDIN_PIECE_CHARS, STANDIN_PIECE_S,
                      TTS_CHECK_CANCEL_AFTER_S, TTS_CHECK_EVENT_WAIT_S, TTS_CHECK_SETTLE_S, TTS_CHECK_SPEECH_WAIT_S,
                      TTS_FIRST_AUDIO_TARGET_MS, TTS_GAP_TARGET_MS, TTS_SILENCE_TARGET_MS)
from .duplex import SelfTriggerCounter, SpeakingGate, run_follow, stop_follow
from .segmenter import Segmenter, segment_stream
from .tts import SentenceSpeech, TtsEngine, body_say

CHECK_REPLY = ("Hello, this is a speech check. The reply is spoken one sentence at a time while it is still being "
               "written. If you hear all three sentences with no long pauses, streaming works.")
CANCEL_REPLY = ("This is cancel try {n}. I will keep talking for a while, so that the stop can cut me off in the middle "
                "of a sentence. If you can still hear me after the stop, the cancel did not work.")


async def stream_text(speech: TtsEngine, text: str, *, first_s: float = STANDIN_FIRST_TEXT_S,
                      piece_s: float = STANDIN_PIECE_S, piece_chars: int = STANDIN_PIECE_CHARS) -> None:
    """Feed `text` to `speech` in pieces, paced like a model's stream (no model is called)."""
    await asyncio.sleep(first_s)
    for i in range(0, len(text), piece_chars):
        speech.feed_text(text[i:i + piece_chars])
        await asyncio.sleep(piece_s)


@dataclass
class TtsReport:
    first_audio_ms: float | None = None
    max_gap_ms: float | None = None
    sentences: int = 0
    said: int = 0
    cancels: int = 0
    cancels_silent: int = 0  # the body reported the sentence stopped
    silence_ms: list[float] = field(default_factory=list)
    stop_ack_ms: list[float] = field(default_factory=list)
    no_events: bool = False
    listened: SelfTriggerCounter | None = None  # tts-check --listen

    @property
    def ok(self) -> bool:
        if self.no_events or self.said == 0:
            return False
        return ((self.first_audio_ms is not None and self.first_audio_ms <= TTS_FIRST_AUDIO_TARGET_MS)
                and (self.max_gap_ms is None or self.max_gap_ms <= TTS_GAP_TARGET_MS)
                and self.cancels_silent == self.cancels
                and all(ms <= TTS_SILENCE_TARGET_MS for ms in self.silence_ms))

    def lines(self) -> list[str]:
        def show(ms: float | None) -> str:
            return "not measured" if ms is None else f"{ms:.0f} ms"

        out = [f"reply: {self.said} of {self.sentences} sentence(s) accepted; first audio {show(self.first_audio_ms)} "
               f"(target {TTS_FIRST_AUDIO_TARGET_MS}); longest gap between sentences {show(self.max_gap_ms)} "
               f"(target {TTS_GAP_TARGET_MS})"]
        if self.cancels:
            worst = max(self.silence_ms) if self.silence_ms else None
            median = sorted(self.silence_ms)[len(self.silence_ms) // 2] if self.silence_ms else None
            acks = sorted(self.stop_ack_ms)
            out.append(f"cancel: silent in {self.cancels_silent} of {self.cancels} tries; cancel to silence median "
                       f"{show(median)}, worst {show(worst)} (target {TTS_SILENCE_TARGET_MS}); stop acknowledged median "
                       f"{show(acks[len(acks) // 2] if acks else None)}")
        if self.listened is not None:
            out += self.listened.lines()
        if self.no_events:
            out.append("NO PLAYBACK EVENTS: the body speaks but does not report playback_started / playback_finished, "
                       "so nothing could be measured (an older body app?)")
        return out


async def _until(cond: Callable[[], bool], timeout_s: float) -> bool:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while not cond():
        if loop.time() >= end:
            return False
        await asyncio.sleep(0.01)
    return True


async def run_tts_check(body: Body, *, tries: int, out: Callable[[str], None] = print,
                        cancel_after_s: float = TTS_CHECK_CANCEL_AFTER_S, first_s: float = STANDIN_FIRST_TEXT_S,
                        piece_s: float = STANDIN_PIECE_S, piece_chars: int = STANDIN_PIECE_CHARS,
                        segmenter: Segmenter | None = None) -> TtsReport:
    """Run the check on a started, connected body that can speak. See the module docstring. The pacing arguments
    are for tests; a body that reports no playback ends the check after the first reply (nothing can be timed).
    `segmenter` (hands-free) listens to the body's microphone meanwhile and counts what it emits (raises
    NotSupported, before anything is said, if the body has no microphone)."""
    report = TtsReport()
    gate = SpeakingGate()
    listening = None
    if segmenter is not None:
        counter = report.listened = SelfTriggerCounter(gate)
        mic = body.audio_in_stream()
        follower = await run_follow(gate, body)
        listening = (mic, follower, asyncio.get_running_loop().create_task(segment_stream(mic, segmenter, counter.on_event)))
        out("listening to the body's microphone meanwhile (hands-free): nobody should speak")
    speech = SentenceSpeech(body, gate.wrap_say(body_say(body)), on_line=lambda line: out(f"  {line}"),
                            on_cancel=gate.note_cancel)
    try:
        await _speak_and_cancel(speech, gate, report, tries=tries, out=out, cancel_after_s=cancel_after_s,
                                first_s=first_s, piece_s=piece_s, piece_chars=piece_chars)
    finally:
        await speech.aclose()
        if listening is not None:
            mic, follower, task = listening
            await asyncio.sleep(ECHO_TAIL_MS / 1000)  # the last echo is still counted
            await mic.aclose()
            await asyncio.gather(task, return_exceptions=True)
            await stop_follow(follower)
    return report


async def _speak_and_cancel(speech: SentenceSpeech, gate: SpeakingGate, report: TtsReport, *, tries: int,
                            out: Callable[[str], None], cancel_after_s: float, first_s: float, piece_s: float,
                            piece_chars: int) -> None:
    out("streamed reply: three sentences, fed at a model's pace")
    speech.start("check")
    r = speech.current
    await stream_text(speech, CHECK_REPLY, first_s=first_s, piece_s=piece_s, piece_chars=piece_chars)
    await speech.finish()
    await speech.wait_quiet(TTS_CHECK_SPEECH_WAIT_S)
    if r is not None:
        report.first_audio_ms, report.max_gap_ms = r.first_audio_ms, r.max_gap_ms
        report.sentences, report.said = r.sentences, r.said
        report.no_events = r.said > 0 and r.first_audio_ms is None
    if report.no_events:
        return
    for n in range(1, tries + 1):
        out(f"cancel try {n} of {tries}")
        speech.start(f"cancel{n}")
        c = speech.current
        feeder = asyncio.create_task(stream_text(speech, CANCEL_REPLY.format(n=n), first_s=first_s,
                                                 piece_s=piece_s, piece_chars=piece_chars))
        try:
            heard = await _until(lambda: c is not None and c.first_audio_ms is not None, TTS_CHECK_EVENT_WAIT_S)
            if heard:
                await asyncio.sleep(cancel_after_s)
            ack_ms = await speech.cancel()  # tells the gate itself (on_cancel), once the body acknowledged the stop
        finally:
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)
        report.cancels += 1
        if ack_ms is not None:
            report.stop_ack_ms.append(ack_ms)
        # A try counts as silent only if the body was heard to start AND reported the sentence `stopped`: a cancel
        # that found nothing known to be playing measured nothing, and fails the check.
        if heard and c is not None:
            await _until(lambda: c.silence_measured, TTS_CHECK_EVENT_WAIT_S)
        await asyncio.sleep(TTS_CHECK_SETTLE_S)
        if c is None:
            out("  this try measured nothing")
        elif c.late_starts:
            out(f"  the body went on speaking after the cancel ({c.late_starts} sentence(s) started later)")
        elif not heard:
            out("  the body did not report that it started speaking; this try measured nothing")
        elif not c.silence_measured or c.silence_ms is None:
            out("  the body did not report the sentence stopped; this try measured nothing")
        else:
            report.cancels_silent += 1
            report.silence_ms.append(c.silence_ms)
        await speech.wait_quiet(TTS_CHECK_EVENT_WAIT_S)


__all__ = ["CANCEL_REPLY", "CHECK_REPLY", "TtsReport", "run_tts_check", "stream_text"]
