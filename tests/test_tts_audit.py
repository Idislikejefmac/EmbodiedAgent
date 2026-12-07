"""Card P2-05: the fixes for the read-only audit of 6 Dec 2026 (brain/voice/tts.py, ttscheck.py, the agent loop's
streamed speech and interrupt, brain/voice/duplex.py's gate). docs/tts.md. Each test is named after what it checks;
the audit item it covers is in its docstring.

No phone, no audio device, no model call, no network beyond loopback."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

import brain.agent.loop as loop_mod
import brain.voice.tts as tts_mod
import brain.voice.ttscheck as ttscheck_mod
from brain.agent.loop import FALLBACK, TurnInput
from brain.agent.model import ModelFailure, ModelReply, ModelRequest, TextSink
from brain.agent.scripted import StandInReplyModel
from brain.agent.tools import InputSource
from brain.body.sim import SimBody
from brain.body.types import BodyEvent
from brain.limits import (ECHO_TAIL_MS, MODEL_RETRY_BACKOFF_S, TTS_CHECK_EVENT_WAIT_S, TTS_EARLY_EVENTS_KEPT,
                          TTS_GONE_KEPT, TTS_SENTENCE_MAX_CHARS, TURN_GRACE_S)
from brain.voice.duplex import SpeakingGate
from brain.voice.tts import SentenceSpeech, SentenceSplitter, speakable
from brain.voice.ttscheck import run_tts_check
from fakes.models import FakeModel, text_reply, tool_reply
from tests.test_tts import (CANCEL_CPS, QUICK_CHECK, Events, FakeTts, StreamingModel, make_agent, split_all,
                            started_sim, with_speaking_body)

S = 1_000_000


def run(coro: Any) -> Any:
    return asyncio.run(asyncio.wait_for(coro, 60))


async def until(cond: Any, timeout_s: float = 5.0) -> bool:
    end = time.monotonic() + timeout_s
    while not cond():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.005)
    return True


# ---- item 1: playback events that arrive before the sentence is registered ------------------------------------------


def test_first_audio_and_cancel_are_measured_on_the_agent_path_over_the_link() -> None:
    """Audit item 1 (and 16): agent + tool registry + link (loopback) together. The body acks `speak_local` when it
    starts playing and sends `playback_started` straight after, so through the registry's extra hop the events reach
    the engine before `_send` knows the utterance id. Both first audio and the cancel's silence must be measured."""
    async def go(body: Any, client: Any) -> None:
        agent, _ = make_agent(StandInReplyModel(first_text_s=0.0, piece_s=0.005), body, filler=False)
        speech = SentenceSpeech(body, agent.speak_line)
        agent.speech = speech
        r = await agent.run_turn(TurnInput("hello", InputSource.BODY))
        assert r.outcome == "ok" and r.spoken
        assert await speech.wait_quiet(15)
        first = speech.replies[-1]
        assert first.said >= 1 and first.first_audio_ms is not None, "first audio lost on the agent path"
        assert first.unconfirmed == 0  # every sentence's finish was matched

        turn = asyncio.create_task(agent.run_turn(TurnInput("again please", InputSource.BODY)))
        assert await until(lambda: speech.current is not None and speech.current.reply_id != first.reply_id
                           and speech.current.first_audio_ms is not None)
        c = speech.current
        assert c is not None
        await asyncio.sleep(0.05)  # mid first sentence (it plays about half a second)
        await agent.interrupt()
        await turn
        assert await until(lambda: c.silence_measured)
        assert c.silence_ms is not None and c.silence_ms > 0.0 and c.late_starts == 0
        await speech.aclose()

    run(with_speaking_body(go, cps=CANCEL_CPS, start_s=0.02))


def test_early_playback_events_wait_for_their_sentence_and_are_bounded() -> None:
    """Audit item 1: an event for an id `_send` has not registered yet is kept (bounded) and replayed."""
    async def go() -> None:
        body = SimBody()
        await body.start()

        async def say(text: str, uid: str) -> str | None:
            await body.speak_text(text, utterance_id=uid)
            speech.on_playback(BodyEvent("playback_started", {"utterance_id": "body-1"}, tts_mod.now_us()))
            await asyncio.sleep(0.01)  # the hop back through the registry
            return "body-1"

        speech = SentenceSpeech(body, say)
        speech.start("r1")
        speech.feed_text("Only one.")
        await speech.finish()
        r = speech.current
        assert r is not None and r.first_audio_ms is not None
        for i in range(TTS_EARLY_EVENTS_KEPT + 10):  # events for ids that never come are dropped, oldest first
            speech.on_playback(BodyEvent("playback_started", {"utterance_id": f"nobody-{i}"}, 1))
        assert len(speech._early) == TTS_EARLY_EVENTS_KEPT and "nobody-0" not in speech._early
        await speech.aclose()
        await body.close()

    run(go())


def test_the_gate_matches_playback_events_that_came_before_the_rename() -> None:
    """Audit item 1, same shape in duplex.py: `wrap_say` notes the line under the suggested id and renames it to the
    body's id only after `say` returns. A start and finish that came first must still end the span, so the gate does
    not stay on for the line's whole estimate."""
    clock_t = [100 * S]
    gate = SpeakingGate(clock=lambda: clock_t[0])

    async def say(text: str, suggested: str) -> str | None:
        gate.note_playback(BodyEvent("playback_started", {"utterance_id": "u-1"}, clock_t[0] + S // 10))
        gate.note_playback(BodyEvent("playback_finished", {"utterance_id": "u-1", "outcome": "done"},
                                     clock_t[0] + S // 2))
        return "u-1"

    async def go() -> None:
        assert await gate.wrap_say(say)("A rather long line that would take seconds by estimate.", "r-s0") == "u-1"

    run(go())
    t_end = clock_t[0] + S // 2 + ECHO_TAIL_MS * 1000
    clock_t[0] = t_end + 1
    assert not gate.speaking(), "the span stayed open after its playback_finished"
    assert gate.overlaps(clock_t[0] - S, t_end)  # the span itself was kept
    # A start seen before the rename, with the finish after it: the span ends at that finish.
    async def say2(text: str, suggested: str) -> str | None:
        gate.note_playback(BodyEvent("playback_started", {"utterance_id": "u-2"}, clock_t[0]))
        return "u-2"

    run(gate.wrap_say(say2)("Hello.", "r-s1"))
    gate.note_playback(BodyEvent("playback_finished", {"utterance_id": "u-2", "outcome": "done"}, clock_t[0] + S))
    clock_t[0] += S + ECHO_TAIL_MS * 1000 + 1
    assert not gate.speaking()


# ---- item 2: no model call after an interrupt ----------------------------------------------------------------------


def test_an_interrupt_during_the_retry_wait_makes_no_further_model_call() -> None:
    """Audit item 2: interrupt() while the loop waits to retry a failed call: no second (paid) call; the turn ends
    `cancelled` at once."""
    async def go() -> None:
        body = SimBody()
        await body.start()
        model = FakeModel([ModelFailure("overloaded", retryable=True), text_reply("Too late.")])
        agent, _ = make_agent(model, body, speech=FakeTts())
        turn = asyncio.create_task(agent.run_turn(TurnInput("hi", InputSource.LOCAL_CONSOLE)))
        assert await until(lambda: len(model.requests) == 1)
        await asyncio.sleep(0.05)  # now in the retry wait
        t0 = time.monotonic()
        assert await agent.interrupt() is True
        r = await turn
        assert r.outcome == "cancelled" and len(model.requests) == 1 and r.model_calls == 1
        assert time.monotonic() - t0 < MODEL_RETRY_BACKOFF_S / 2  # the wait itself was cut short
        await body.close()

    run(go())


# ---- item 3: a long reply that is still being handed over is not a timeout -----------------------------------------


def test_a_long_reply_still_being_handed_over_ends_ok_without_an_apology(monkeypatch: pytest.MonkeyPatch) -> None:
    """Audit item 3: once the model's text is complete the turn is over; handing the last sentences to a slow body
    continues in the engine's own task. Scaled limits: the hand-over takes longer than the whole turn may."""
    monkeypatch.setattr(loop_mod, "MAX_TURN_SECONDS", 0.5)
    monkeypatch.setattr(loop_mod, "TURN_GRACE_S", 0.1)
    reply = " ".join(f"This is sentence number {i} of the long reply." for i in range(20))

    async def go() -> None:
        body = await started_sim(cps=400.0)
        agent, _ = make_agent(StreamingModel([text_reply(reply)]), body, filler=False)
        speech = SentenceSpeech(body, agent.speak_line, queue_max=1)
        speech.reports_playback = True  # paced from the first sentence (as after audit item 14)
        agent.speech = speech
        t0 = time.monotonic()
        r = await agent.run_turn(TurnInput("talk", InputSource.LOCAL_CONSOLE))
        assert r.outcome == "ok" and r.spoken and agent.history_turns == 1
        assert time.monotonic() - t0 < 0.5
        assert await speech.wait_quiet(15)
        said = " ".join(t for _, t, _ in body.spoken)
        assert said.count("This is sentence number") == 20
        assert FALLBACK["timeout"] not in said
        await speech.aclose()
        await body.close()

    run(go())


# ---- item 4: tts-check never counts a cancel it could not measure ---------------------------------------------------


class MuteOnCancelBody(SimBody):
    """Reports playback for the check reply only: the cancel tries are never heard."""

    def _emit(self, name: str, data: dict[str, Any]) -> None:
        if name.startswith("playback") and not str(data.get("utterance_id", "")).startswith("check"):
            return
        super()._emit(name, data)


def test_tts_check_fails_a_cancel_try_whose_speech_was_never_heard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Audit item 4: a try where nothing was heard to start, or no `stopped` came, measured nothing: it is not
    silent, and the check fails."""
    monkeypatch.setattr(ttscheck_mod, "TTS_CHECK_EVENT_WAIT_S", 0.3)
    assert TTS_CHECK_EVENT_WAIT_S > 0.3

    async def go() -> None:
        body = MuteOnCancelBody(speech_chars_per_s=CANCEL_CPS)
        await body.start()
        lines: list[str] = []
        report = await run_tts_check(body, tries=2, out=lines.append, **QUICK_CHECK)
        await body.close()
        assert report.first_audio_ms is not None  # the check reply itself was heard
        assert report.cancels == 2 and report.cancels_silent == 0 and not report.ok, report.lines()
        assert sum("measured nothing" in line for line in lines) == 2

    run(go())


# ---- item 5: a sentence that is only a number ------------------------------------------------------------------------


@pytest.mark.parametrize("text, sentences", [
    ("How many? 42. That is the answer.", ["How many?", "42.", "That is the answer."]),
    ("Pick one. 3. Then stop.", ["Pick one.", "3.", "Then stop."]),
    ("1. Eggs\n2. Milk", ["1. Eggs", "2. Milk"]),  # a list item at the start of a line is still one sentence
])
def test_a_number_on_its_own_mid_line_is_a_sentence(text: str, sentences: list[str]) -> None:
    """Audit item 5."""
    assert split_all(text) == sentences


def test_a_number_mid_line_is_spoken_and_a_list_number_is_not() -> None:
    """Audit item 5: the number is never dropped from speech unless it numbers a list item at a line start."""
    async def go() -> None:
        body = SimBody()
        await body.start()
        speech = SentenceSpeech(body)
        speech.start("r1")
        speech.feed_text("How many? 42. That is the answer. Yes 7. things\n2. Second item")
        await speech.finish()
        said = " ".join(t for _, t, _ in body.spoken)
        assert said == "How many? 42. That is the answer. Yes 7. things Second item"
        await speech.aclose()
        await body.close()

    run(go())


# ---- item 6: symbols that carry meaning are said, and code is not read aloud ----------------------------------------


@pytest.mark.parametrize("raw, spoken", [
    ("5 > 3", "5 greater than 3"),
    ("x < 10 and y >= 2", "x less than 10 and y at least 2"),
    ("2 * 3 is 6", "2 times 3 is 6"),
    ("2×3", "2 times 3"),
    ("2^3 is 8", "2 to the power of 3 is 8"),
    ("−5 degrees", "minus 5 degrees"),
    ("It is 20°C outside.", "It is 20 degrees C outside."),
    ("±2", "plus or minus 2"),
    ("<b>bold</b> text", "bold text"),
    ("Keycap 1️⃣ and ✌️ done", "Keycap 1 and done"),
    ("a -> b → c", "a b c"),  # arrows are still dropped
    ("Café naïve", "Café naïve"),  # accents on kept letters stay
    ("Café", "Café"),
])
def test_speakable_says_symbols_that_carry_meaning(raw: str, spoken: str) -> None:
    """Audit item 6."""
    assert speakable(raw) == spoken


def test_a_code_block_is_not_read_aloud() -> None:
    """Audit item 6: what lies between ``` fences is not spoken, across sentences; inline `code` still is (a name
    in backticks is usually a word worth saying: my decision, docs/tts.md)."""
    async def go() -> None:
        body = SimBody()
        await body.start()
        speech = SentenceSpeech(body)
        speech.start("r1")
        for piece in ["Here it is:\n```py", "thon\nprint('hi'). x = 1\n", "y = 2\n```\nRun `chat` now.", " Done."]:
            speech.feed_text(piece)
        await speech.finish()
        assert " ".join(t for _, t, _ in body.spoken) == "Here it is: Run chat now. Done."
        speech.start("r2")  # a new reply starts outside any block
        speech.feed_text("```\nhidden\n")
        speech.start("r3")
        speech.feed_text("Shown.")
        await speech.finish()
        assert body.spoken[-1][1] == "Shown."
        await speech.aclose()
        await body.close()

    run(go())


# ---- item 7: a body that reports no playback still ends every reply -------------------------------------------------


def test_replies_on_a_body_with_no_playback_events_are_reported_and_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    """Audit item 7: `_open` empties by estimate (start, finish and busy all expire it), so each reply gets its
    `speech.reply_end` and the engine is not busy for ever."""
    monkeypatch.setattr(tts_mod, "TTS_EST_SLACK_S", 0.0)
    monkeypatch.setattr(tts_mod, "TTS_EST_S_PER_CHAR", 0.0)  # every estimate is over at once

    async def go() -> None:
        body = SimBody()
        await body.start()
        speech = SentenceSpeech(body)
        replies = []
        with Events() as ev:
            for i in range(30):
                speech.start(f"r{i}")
                replies.append(speech.current)
                speech.feed_text("One. Two. Three.")
                await speech.finish()
        assert all(r is not None and r.reported and r.open == 0 for r in replies)  # each got its reply_end
        assert ev.of("speech.reply_end")  # (the event log rate-limits a burst of one type)
        assert not speech.busy and not speech._open
        await speech.aclose()
        await body.close()

    run(go())


# ---- items 8 and 9: an interrupt stops a running tool and silences a failing turn -----------------------------------


def test_an_interrupt_during_a_tool_call_stops_the_tool() -> None:
    """Audit item 8."""
    async def go() -> None:
        body = SimBody()
        await body.start()
        model = StreamingModel([tool_reply(("get_body_status", {})), text_reply("Never said.")])
        agent, registry = make_agent(model, body, speech=FakeTts(), filler=False)
        state = {"started": False, "cancelled": False}

        async def slow(args: dict[str, Any], caller: Any) -> Any:
            state["started"] = True
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                state["cancelled"] = True
                raise
            return {}

        registry._handlers["get_body_status"] = slow
        turn = asyncio.create_task(agent.run_turn(TurnInput("battery?", InputSource.LOCAL_CONSOLE)))
        assert await until(lambda: state["started"])
        t0 = time.monotonic()
        assert await agent.interrupt() is True
        r = await turn
        assert r.outcome == "cancelled" and time.monotonic() - t0 < 1.0
        assert await until(lambda: state["cancelled"])
        assert len(model.requests) == 1 and agent._tool_task is None
        await body.close()

    run(go())


class HeldFinishTts(FakeTts):
    """`finish` waits until `cancel` is called (an engine still handing over a long reply)."""

    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()

    async def finish(self) -> None:
        self.calls.append(("finish", ""))
        await self.release.wait()

    async def cancel(self) -> float | None:
        self.release.set()
        return await super().cancel()


def test_an_interrupt_while_a_failed_turn_ends_skips_the_fixed_line() -> None:
    """Audit item 9."""
    async def go() -> None:
        body = SimBody()
        await body.start()
        tts = HeldFinishTts()
        agent, _ = make_agent(FakeModel([ModelFailure("internal")]), body, speech=tts)
        turn = asyncio.create_task(agent.run_turn(TurnInput("hi", InputSource.LOCAL_CONSOLE)))
        assert await until(lambda: ("finish", "") in tts.calls)
        await agent.interrupt()
        r = await turn
        assert r.outcome == "model_error" and not r.spoken
        assert all(FALLBACK["model_error"] not in t for _, t, _ in body.spoken)
        await body.close()

    run(go())


# ---- item 10: a slow stop does not disturb the next reply ----------------------------------------------------------


class SlowStopBody(SimBody):
    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()

    async def stop(self, *, motion: bool = True, audio: bool = True) -> None:
        await self.release.wait()
        await super().stop(motion=motion, audio=audio)


def test_a_slow_stop_touches_only_what_was_on_the_body_at_the_cancel() -> None:
    """Audit item 10: a new reply that starts while the stop is still on its way keeps its sentences; a second
    cancel of the same reply keeps the first cancel's time."""
    async def go() -> None:
        body = SlowStopBody()
        await body.start()
        speech = SentenceSpeech(body)
        speech.start("r1")
        speech.feed_text("One.")
        await speech.finish()
        r1 = speech.current
        assert r1 is not None and len(speech._open) == 1
        cancelling = asyncio.create_task(speech.cancel())
        await asyncio.sleep(0.02)  # the stop is on its way
        speech.start("r2")
        speech.feed_text("Two.")
        await speech.finish()
        r2 = speech.current
        assert r2 is not None and r2.open == 1
        body.release.set()
        await cancelling
        assert r1.open == 0 and r1.cancelled_us is not None
        assert r2.open == 1 and r2.cancelled_us is None and any(s.reply is r2 for s in speech._open.values())
        first = r1.cancelled_us
        await speech.cancel()
        assert r2.cancelled_us is not None
        speech._reply = r1
        await speech.cancel()
        assert r1.cancelled_us == first  # not overwritten
        await speech.aclose()
        await body.close()

    run(go())


# ---- items 12 and 13: sentence openers and the length cap ----------------------------------------------------------


@pytest.mark.parametrize("text, sentences", [
    ("No. That is wrong.", ["No.", "That is wrong."]),
    ("Plan A. Then plan B. Done.", ["Plan A.", "Then plan B.", "Done."]),
    ("The No. 5 bus. It is late.", ["The No. 5 bus.", "It is late."]),
    ("J. R. R. Tolkien wrote it. Yes.", ["J. R. R. Tolkien wrote it.", "Yes."]),
    ("John F. Kennedy spoke. Then he left.", ["John F. Kennedy spoke.", "Then he left."]),
])
def test_common_openers_end_the_sentence_before_them(text: str, sentences: list[str]) -> None:
    """Audit item 12: however the stream is chopped."""
    assert split_all(text) == sentences
    for size in (1, 2, 3, 7):
        assert split_all(text, [size] * len(text)) == sentences


def test_an_initial_waits_for_the_whole_next_word() -> None:
    s = SentenceSplitter()
    assert s.feed("Plan A. Th") == []  # "Th" could be "Thomas" or "Then"
    assert s.feed("en we go.") == ["Plan A."]


def test_no_sentence_is_longer_than_the_cap_even_with_an_end() -> None:
    """Audit item 13."""
    text = ("word " * 120).strip() + ". Next one."
    out = split_all(text)
    assert out and all(len(x) <= TTS_SENTENCE_MAX_CHARS for x in out)
    assert " ".join(out).split() == text.split()
    s = SentenceSplitter(20)
    got = s.feed("alpha beta gamma delta epsilon zeta. Next")
    assert got and all(len(x) <= 20 for x in got)


# ---- item 14: pacing from the first sentence -------------------------------------------------------------------------


def test_a_body_that_acks_at_once_is_paced_from_the_first_sentence() -> None:
    """Audit item 14: before, a body that acked at once got every sentence before its first playback event."""
    async def go() -> None:
        body = await started_sim(cps=400.0)  # reports playback, but only 40 ms after each start
        speech = SentenceSpeech(body)
        speech.start("r1")
        for i in range(40):
            speech.feed_text(f"Sentence {i} here. ")
            await asyncio.sleep(0)
        await asyncio.sleep(0.01)
        assert len(body.spoken) <= 3
        await speech.finish()
        assert await speech.wait_quiet(15)
        assert " ".join(t for _, t, _ in body.spoken).count("Sentence") == 40
        await speech.aclose()
        await body.close()

    run(go())


# ---- item 15: the limits live in brain/limits.py ---------------------------------------------------------------------


def test_the_speech_limits_are_named_in_limits() -> None:
    """Audit item 15: the constants moved from tts.py, ttscheck.py, scripted.py and loop.py."""
    import brain.agent.scripted as scripted_mod
    from brain import limits as L
    for mod, old in ((tts_mod, "GONE_KEPT"), (ttscheck_mod, "CANCEL_AFTER_S"), (ttscheck_mod, "EVENT_WAIT_S"),
                     (ttscheck_mod, "SETTLE_S"), (ttscheck_mod, "SPEECH_WAIT_S")):
        assert not hasattr(mod, old), old
    assert scripted_mod.STANDIN_FIRST_TEXT_S == L.STANDIN_FIRST_TEXT_S > 0
    assert scripted_mod.STANDIN_PIECE_S == L.STANDIN_PIECE_S > 0 and L.STANDIN_PIECE_CHARS >= 1
    assert loop_mod.TURN_GRACE_S == TURN_GRACE_S > 0
    assert TTS_GONE_KEPT >= 1 and TTS_EARLY_EVENTS_KEPT >= 1 and L.TTS_EARLY_EVENT_KEEP_S >= 5.0
    assert 0 < L.TTS_CHECK_CANCEL_AFTER_S < L.TTS_CHECK_EVENT_WAIT_S and L.TTS_CHECK_SETTLE_S > 0
    assert L.TTS_CHECK_SPEECH_WAIT_S >= 10
