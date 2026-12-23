"""Card P2-05: text to speech with sentence streaming (brain/voice/tts.py, the agent loop's streamed speech and
interrupt, SimBody's timed speech, LinkBody's stop_audio_out, tts-check and mic-check --reply). docs/tts.md.

No phone, no audio device, no model call, no network beyond loopback. Timings measured here are on the simulator and
the loopback link; the real numbers come from the phone (`python -m brain tts-check --body phone`)."""

from __future__ import annotations

import asyncio
import random
from typing import Any

import pytest

from brain import obs
from brain.agent.body_tools import register_body_tools
from brain.agent.budget import SpendGuard, load_prices
from brain.agent.loop import FILLER_LINE, Agent, AgentSettings, TurnInput, load_system_prompt
from brain.agent.model import ModelReply, ModelRequest, TextSink, ToolCall, Usage
from brain.agent.scripted import StandInReplyModel, standin_reply
from brain.agent.tools import InputSource, ToolRegistry
from brain.body import BodyError, BodyTimeout
from brain.body.link import LinkBody
from brain.body.sim import SimBody
from brain.body.types import BodyEvent
from brain.config import CapsConfig
from brain.limits import (SIM_SPEECH_CHARS_PER_S, STANDIN_WORDS_MAX_CHARS, TTS_BODY_QUEUE_MAX, TTS_CHECK_TRIES_MAX,
                          TTS_EST_S_PER_CHAR, TTS_EST_SLACK_S, TTS_FILLER_AFTER_S, TTS_FIRST_AUDIO_TARGET_MS,
                          TTS_GAP_TARGET_MS, TTS_MERGE_MAX_CHARS, TTS_QUIET_WAIT_S, TTS_SENTENCE_MAX_CHARS,
                          TTS_SILENCE_TARGET_MS)
from brain.transport import protocol as p
from brain.transport.client import TestBodyClient
from brain.voice.tts import SentenceSpeech, SentenceSplitter, TtsEngine, speakable
from brain.voice.ttscheck import CHECK_REPLY, run_tts_check, stream_text
from fakes.models import FakeClock, FakeModel, text_reply, tool_reply

TOKEN = bytes(range(32))
FAST = 2_000.0  # simulated characters a second: speech that takes milliseconds, so tests stay quick
QUICK = 200.0  # simulated characters a second: a sentence plays for a few tenths of a second
CANCEL_CPS = 60.0  # the cancel tries' first sentence plays about 0.35 s, so a cancel 0.1 s in lands mid-sentence
QUICK_CHECK = {"cancel_after_s": 0.1, "first_s": 0.05, "piece_s": 0.005}  # tts-check paced for tests


def run(coro: Any) -> Any:
    return asyncio.run(asyncio.wait_for(coro, 60))


class Events:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def __enter__(self) -> Events:
        obs.LOG.reset_limits()
        obs.LOG.add_sink(self.items.append)
        return self

    def __exit__(self, *exc: object) -> None:
        obs.LOG.remove_sink(self.items.append)

    def of(self, t: str) -> list[dict[str, Any]]:
        return [e for e in self.items if e["type"] == t]


# ---- what can be spoken (T-P2-05-005, -006) -----------------------------------------------------------------------


@pytest.mark.parametrize("raw, spoken", [
    ("**Hello** there.", "Hello there."),
    ("# Heading", "Heading"),
    ("- first item", "first item"),
    ("2. second item", "second item"),
    ("See [the docs](https://example.com/x) now.", "See the docs now."),
    ("Go to https://example.com/a?b=c today.", "Go to today."),
    ("Use `code` here.", "Use code here."),
    ("```python", ""),
    ("Great job! \U0001F600\U0001F44D", "Great job!"),
    ("a -> b → c", "a b c"),
    ("| a | b |", "a b"),
    ("50% of $3 is 1.50 + tax = more", "50% of $3 is 1.50 + tax = more"),
    ("line\x00one\x1b[2J‮two", "line one 2J two"),
    ("***", ""),
    ("", ""),
])
def test_speakable_keeps_words_and_drops_what_a_voice_should_not_read(raw: str, spoken: str) -> None:
    assert speakable(raw) == spoken


def test_speakable_refuses_what_is_not_text() -> None:
    assert speakable(None) == ""  # type: ignore[arg-type]


# ---- sentences (T-P2-05-003, -004) --------------------------------------------------------------------------------


def split_all(text: str, pieces: list[int] | None = None, max_chars: int = TTS_SENTENCE_MAX_CHARS) -> list[str]:
    s = SentenceSplitter(max_chars)
    out: list[str] = []
    i = 0
    for n in pieces or [len(text)]:
        out += s.feed(text[i:i + n])
        i += n
    out += s.feed(text[i:])
    return out + s.flush()


@pytest.mark.parametrize("text, sentences", [
    ("Hello there. How are you? Fine!", ["Hello there.", "How are you?", "Fine!"]),
    ("Mr. Smith met Dr. Jones. They talked.", ["Mr. Smith met Dr. Jones.", "They talked."]),
    ("It costs 3.50 dollars. Cheap.", ["It costs 3.50 dollars.", "Cheap."]),
    ("Use e.g. this one. Or that.", ["Use e.g. this one.", "Or that."]),
    ("J. R. R. Tolkien wrote it. Yes.", ["J. R. R. Tolkien wrote it.", "Yes."]),
    ("Wait... what was that? Nothing.", ["Wait... what was that?", "Nothing."]),
    ("I wonder... Maybe not.", ["I wonder...", "Maybe not."]),
    ('She said "stop." Then left.', ['She said "stop."', "Then left."]),
    ("Really?! Yes.", ["Really?!", "Yes."]),
    ("First line\nSecond line", ["First line", "Second line"]),
    ("1. Eggs\n2. Milk", ["1. Eggs", "2. Milk"]),
    ("Version v1.2.3 is out. Go.", ["Version v1.2.3 is out.", "Go."]),
    ("No full stop at the end", ["No full stop at the end"]),
    ("The No. 5 bus. It is late.", ["The No. 5 bus.", "It is late."]),
])
def test_the_splitter_finds_sentence_ends_and_ignores_the_look_alikes(text: str, sentences: list[str]) -> None:
    assert split_all(text) == sentences


def test_the_splitter_gives_the_same_sentences_however_the_stream_is_chopped() -> None:
    text = ("Hello, Mr. Brown. The price is 2.75 pounds, e.g. cheap... but not free! Is it? Yes.\n"
            "A new line. And the end")
    whole = split_all(text)
    rng = random.Random(5)
    for _ in range(200):
        chops = [rng.randint(1, 6) for _ in range(len(text))]
        assert split_all(text, chops) == whole
    assert " ".join(whole).split() == text.split()  # nothing lost, nothing repeated


def test_a_sentence_waits_for_the_next_word_before_it_is_complete() -> None:
    s = SentenceSplitter()
    assert s.feed("Hello there.") == []  # "there." could be "there.5" or "Mr." still: wait
    assert s.feed(" ") == []
    assert s.feed("How") == ["Hello there."]
    assert s.pending == "How"


def test_a_long_run_with_no_full_stop_is_cut_at_a_comma_then_a_space_then_hard() -> None:
    commas = "word " * 30 + "clause, " + "more " * 60
    out = split_all(commas)
    assert all(len(x) <= TTS_SENTENCE_MAX_CHARS for x in out) and out[0].endswith("clause,")
    spaces = "word " * 120
    out = split_all(spaces)
    assert all(len(x) <= TTS_SENTENCE_MAX_CHARS for x in out) and all(not x.endswith("wor") for x in out)
    solid = "x" * (TTS_SENTENCE_MAX_CHARS * 2 + 7)
    out = split_all(solid)
    assert [len(x) for x in out] == [TTS_SENTENCE_MAX_CHARS, TTS_SENTENCE_MAX_CHARS, 7]
    with pytest.raises(ValueError):
        SentenceSplitter(5)


# ---- the engine over SimBody's timed speech (T-P2-05-001, -002, -007, -009, -012) -------------------------------------


async def started_sim(cps: float = FAST, **kw: Any) -> SimBody:
    body = SimBody(speech_chars_per_s=cps, **kw)
    await body.start()
    return body


def test_the_first_sentence_is_sent_before_a_three_sentence_reply_is_finished() -> None:
    async def go() -> None:
        body = await started_sim(cps=QUICK)
        speech = SentenceSpeech(body)
        speech.start("r1")
        sent_while_writing: list[int] = []

        async def feed() -> None:
            await stream_text(speech, CHECK_REPLY, first_s=0.0, piece_s=0.01, piece_chars=4)
            sent_while_writing.append(len(body.spoken))

        await feed()
        await speech.finish()
        assert sent_while_writing[0] >= 1  # the first sentence went out while the rest was still being written
        assert [t for _, t, _ in body.spoken] == split_all(CHECK_REPLY)
        assert all(not interrupt for _, _, interrupt in body.spoken)  # queued behind each other, never cutting in
        await speech.wait_quiet(TTS_QUIET_WAIT_S)
        r = speech.replies[-1]
        assert r.first_audio_ms is not None and r.first_audio_ms <= TTS_FIRST_AUDIO_TARGET_MS
        assert r.max_gap_ms is not None and r.max_gap_ms <= TTS_GAP_TARGET_MS
        await speech.aclose()
        await body.close()

    run(go())


def test_ten_cancels_in_a_row_each_silence_the_body_within_the_target() -> None:
    async def go() -> None:
        body = await started_sim(cps=CANCEL_CPS)
        with Events() as ev:
            report = await run_tts_check(body, tries=10, out=lambda line: None, **QUICK_CHECK)
        await body.close()
        assert report.cancels == 10 and report.cancels_silent == 10
        assert max(report.silence_ms) <= TTS_SILENCE_TARGET_MS
        assert report.ok, report.lines()
        assert len(ev.of("speech.reply_cancelled")) == 10
        ends = ev.of("speech.reply_end")
        assert ends and all(e["f"]["within_targets"] for e in ends)
        cancelled = [e for e in ends if e["f"]["cancelled"]]
        # Every cancel was measured from the body's `stopped` report for a sentence that had started, not from the
        # "nothing was playing" shortcut (which gives exactly 0.0 and no report).
        assert len(cancelled) == 10 and all(e["f"]["silence_measured"] for e in cancelled)
        stopped = [e for e in ev.of("speech.playback") if e["f"].get("outcome") == "stopped"]
        assert len(stopped) >= 10 and all(e["f"]["silence_ms"] > 0.0 for e in stopped)

    run(go())


def test_cancel_drops_the_queue_stops_the_body_and_nothing_more_is_said() -> None:
    async def go() -> None:
        body = await started_sim(cps=50.0)
        speech = SentenceSpeech(body, queue_max=1)
        speech.start("r1")
        speech.feed_text("One. Two. Three. Four. Five. Six.")
        speech.flush()
        for _ in range(100):
            if body.spoken:
                break
            await asyncio.sleep(0.01)
        ack_ms = await speech.cancel()
        assert ack_ms is not None and body.stops[-1] == (False, True)
        said = len(body.spoken)
        speech.feed_text("Seven. Eight. ")  # after a cancel the reply takes no more text
        speech.flush()
        await asyncio.sleep(0.2)
        assert len(body.spoken) == said < 6
        await speech.finish()  # returns at once after a cancel
        speech.start("r2")  # and a new reply plays
        speech.feed_text("New reply.")
        await speech.finish()
        assert body.spoken[-1][1] == "New reply."
        await speech.aclose()
        await body.close()

    run(go())


def test_the_body_queue_is_bounded_and_waiting_sentences_are_joined() -> None:
    async def go() -> None:
        body = await started_sim(cps=400.0)
        speech = SentenceSpeech(body)
        speech.reports_playback = True  # as after the body's first playback event
        speech.start("r1")
        most = 0
        speech.feed_text(" ".join(f"Sentence number {i}." for i in range(30)) + " End")
        speech.flush()
        for _ in range(600):
            most = max(most, len(speech._open))
            if not speech._pending and speech._drained.is_set():
                break
            await asyncio.sleep(0.005)
        await speech.finish()
        assert most <= TTS_BODY_QUEUE_MAX
        assert len(body.spoken) < 31  # waiting sentences went out together
        assert all(len(t) <= TTS_MERGE_MAX_CHARS for _, t, _ in body.spoken)
        assert " ".join(t for _, t, _ in body.spoken).count("Sentence number") == 30
        await speech.aclose()
        await body.close()

    run(go())


def test_a_body_that_reports_no_playback_is_paced_by_estimate_and_lost_events_expire() -> None:
    """Audit item 14: pacing starts with the first sentence (by its estimated end), not with the first playback
    event, so a body that never reports gets at most TTS_BODY_QUEUE_MAX requests at once; the rest are joined."""
    async def go() -> None:
        body = SimBody()  # speech recorded at once, no playback events
        await body.start()
        speech = SentenceSpeech(body)
        speech.start("r1")
        for letter in "ABCDEFGHI":
            speech.feed_text(f"{letter}.")
            speech.flush()
            await asyncio.sleep(0)
        await asyncio.sleep(0.05)
        assert len(body.spoken) == TTS_BODY_QUEUE_MAX  # paced: the rest wait for room
        # Room comes when the first one's estimated playing time is over.
        assert TTS_EST_SLACK_S + TTS_EST_S_PER_CHAR * 2 < 2.0
        await asyncio.wait_for(speech.finish(), 2.0)
        assert " ".join(t for _, t, _ in body.spoken) == "A. B. C. D. E. F. G. H. I."
        assert len(body.spoken) == TTS_BODY_QUEUE_MAX + 1  # the waiting ones went out together
        assert speech.spoke and not speech.reports_playback
        assert await speech.wait_quiet(0.5)  # nothing to wait for: playing cannot be known
        assert len(speech._open) == TTS_BODY_QUEUE_MAX  # tracked only until each one's estimated end
        speech._last_expected_end_us = 0
        for s in speech._open.values():
            s.expected_end_us = 0
        speech._expire()
        assert not speech._open
        await speech.aclose()
        await body.close()

    run(go())


def test_playback_events_are_data_and_odd_ones_are_ignored() -> None:
    async def go() -> None:
        body = await started_sim(cps=50.0)
        speech = SentenceSpeech(body)
        speech.start("r1")
        speech.feed_text("Hello there.")
        await speech.finish()
        uid = body.spoken[0][0]
        for data in ({"utterance_id": 5}, {}, {"utterance_id": "nobody"}, {"utterance_id": ["x"]}):
            speech.on_playback(BodyEvent("playback_started", data, 1))
        speech.on_playback(BodyEvent("playback_finished", {"utterance_id": uid, "outcome": "rm -rf"}, 2))
        assert uid not in speech._open  # closed, with the outcome recorded as "unknown"
        await speech.aclose()
        await body.close()

    run(go())


def test_a_sentence_the_body_will_not_take_is_counted_and_the_reply_goes_on() -> None:
    async def go() -> None:
        body = await started_sim()
        calls: list[str] = []

        async def say(text: str, uid: str) -> str | None:
            calls.append(text)
            if text.startswith("Bad"):
                raise BodyError("refused")
            await body.speak_text(text, utterance_id=uid)
            return uid

        speech = SentenceSpeech(body, say)
        speech.start("r1")
        with Events() as ev:
            speech.feed_text("Bad one.")
            speech.flush()
            await asyncio.sleep(0.05)
            speech.feed_text("Good one.")
            await speech.finish()
        assert calls == ["Bad one.", "Good one."] and speech.spoke
        assert [e["f"]["ok"] for e in ev.of("speech.sentence")] == [False, True]
        await speech.aclose()
        await body.close()

    run(go())


def test_a_start_on_its_way_at_the_cancel_is_not_a_failure_but_a_start_after_it_is() -> None:
    async def go() -> None:
        body = SimBody()  # no playback events of its own: the test plays the body's part
        await body.start()
        speech = SentenceSpeech(body)
        for case in ("in_flight", "late"):
            speech.start(case)
            speech.feed_text("Only sentence.")
            await speech.finish()
            uid = body.spoken[-1][0]
            r = speech.current
            assert r is not None
            await speech.cancel()
            assert r.silence_ms == 0.0  # nothing was known to be playing: silent at once
            assert r.cancelled_us is not None
            if case == "in_flight":  # it had started just before the cancel; the event was still on its way
                speech.on_playback(BodyEvent("playback_started", {"utterance_id": uid}, r.cancelled_us - 1000))
                assert r.silence_ms is None
                speech.on_playback(BodyEvent("playback_finished", {"utterance_id": uid, "outcome": "stopped"},
                                             r.cancelled_us + 40_000))
                assert r.silence_ms == 40.0 and r.late_starts == 0
            else:  # it started after the cancel: the cancel did not work
                with Events() as ev:
                    speech.on_playback(BodyEvent("playback_started", {"utterance_id": uid}, r.cancelled_us + 300_000))
                assert r.late_starts == 1 and ev.of("speech.playback")[0]["level"] == "WARNING"
        await speech.aclose()
        await body.close()

    run(go())


# ---- the agent loop with streamed speech (T-P2-05-001, -010, -012, -015, -017, -056) ----------------------------------


class FakeTts(TtsEngine):
    """A fake engine that records every call (the card's "a fake engine passes tests")."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.said = False

    def start(self, reply_id: str) -> None:
        self.calls.append(("start", reply_id))

    def feed_text(self, text: str) -> None:
        self.calls.append(("feed", text))
        self.said = True

    def flush(self) -> None:
        self.calls.append(("flush", ""))

    def end_text(self) -> None:
        self.calls.append(("end", ""))

    async def finish(self) -> None:
        self.calls.append(("finish", ""))

    async def cancel(self) -> float | None:
        self.calls.append(("cancel", ""))
        return 0.0

    @property
    def spoke(self) -> bool:
        return self.said

    def text(self) -> str:
        return "".join(t for k, t in self.calls if k == "feed")


class StreamingModel(FakeModel):
    """A FakeModel whose text replies stream in pieces through on_text, with a pause between them."""

    def __init__(self, steps: list[Any], *, pause_s: float = 0.0, **kw: Any):
        super().__init__(steps, **kw)
        self.pause_s = pause_s

    async def complete(self, request: ModelRequest, on_text: TextSink | None = None) -> ModelReply:
        reply = await super().complete(request, None)
        if on_text is not None:
            for i in range(0, len(reply.text), 5):
                on_text(reply.text[i:i + 5])
                await asyncio.sleep(self.pause_s)
        return reply


def make_agent(model: Any, body: SimBody, **kw: Any) -> tuple[Agent, ToolRegistry]:
    registry = ToolRegistry()
    register_body_tools(registry, body)
    clock = FakeClock()
    guard = SpendGuard(CapsConfig(), load_prices(), None, now=clock.now, today=clock.today)
    guard.start()
    return Agent(registry, model, guard, settings=AgentSettings(), prompt=load_system_prompt(), **kw), registry


def test_the_agent_streams_its_reply_to_the_engine_and_finishes_it() -> None:
    async def go() -> None:
        body = SimBody()
        await body.start()
        tts = FakeTts()
        agent, _ = make_agent(StreamingModel([text_reply("Hi there. How can I help?")]), body, speech=tts)
        r = await agent.run_turn(TurnInput("hello", InputSource.LOCAL_CONSOLE))
        assert r.outcome == "ok" and r.spoken
        # The turn ends when the text is complete; the engine hands the rest over in its own time (audit item 3).
        assert tts.calls[0] == ("start", r.turn_id) and tts.calls[-1] == ("end", "")
        assert tts.text() == "Hi there. How can I help?"
        assert body.spoken == []  # the engine speaks; the loop no longer says the whole reply at the end
        await body.close()

    run(go())


def test_text_before_a_tool_is_flushed_and_a_slow_tool_gets_one_filler() -> None:
    async def go() -> None:
        body = SimBody()
        await body.start()
        tts = FakeTts()
        model = StreamingModel([tool_reply(("get_body_status", {})), tool_reply(("get_body_status", {}, "toolu_2")),
                                text_reply("Done.")])
        agent, registry = make_agent(model, body, speech=tts)
        original = registry._handlers["get_body_status"]

        async def slow(args: dict[str, Any], caller: Any) -> Any:
            await asyncio.sleep(TTS_FILLER_AFTER_S + 0.3)
            return await original(args, caller)

        registry._handlers["get_body_status"] = slow
        with Events() as ev:
            r = await agent.run_turn(TurnInput("battery?", InputSource.LOCAL_CONSOLE))
        assert r.outcome == "ok"
        assert tts.text().count(FILLER_LINE) == 1  # once per turn, though two slow tools ran
        assert len(ev.of("speech.filler")) == 1
        kinds = [k for k, _ in tts.calls]
        assert kinds.index("flush") < [i for i, (k, t) in enumerate(tts.calls) if t == FILLER_LINE][0]
        await body.close()

    run(go())


def test_a_quick_tool_gets_no_filler() -> None:
    async def go() -> None:
        body = SimBody()
        await body.start()
        tts = FakeTts()
        agent, _ = make_agent(StreamingModel([tool_reply(("get_body_status", {})), text_reply("Fine.")]), body,
                              speech=tts)
        await agent.run_turn(TurnInput("battery?", InputSource.LOCAL_CONSOLE))
        assert FILLER_LINE not in tts.text()
        await body.close()

    run(go())


def test_interrupt_stops_the_model_stream_the_queue_and_the_body_together() -> None:
    async def go() -> None:
        body = await started_sim(cps=QUICK)
        model = StandInReplyModel(first_text_s=0.0, piece_s=0.02)
        agent, _ = make_agent(model, body, filler=False)
        speech = SentenceSpeech(body, agent.speak_line)
        agent.speech = speech
        turn = asyncio.create_task(agent.run_turn(TurnInput("what time is it", InputSource.BODY)))
        for _ in range(300):  # until the first sentence is on the body while the model is still writing
            if body.spoken:
                break
            await asyncio.sleep(0.01)
        assert body.spoken and not turn.done()
        assert await agent.interrupt() is True
        r = await turn
        assert r.outcome == "cancelled" and r.code == "interrupted"
        assert body.stops[-1] == (False, True)
        assert agent.history_turns == 1  # what was said and heard, marked (T-P2-05-017; tests/test_conversation_memory.py)
        said = len(body.spoken)
        await asyncio.sleep(0.3)
        assert len(body.spoken) == said  # the model stream really stopped: no more sentences
        assert agent._model_task is None
        assert await agent.interrupt() is False  # idle: harmless
        # The next turn plays normally.
        r2 = await agent.run_turn(TurnInput("hello", InputSource.BODY))
        assert r2.outcome == "ok" and r2.spoken
        await speech.aclose()
        await body.close()

    run(go())


def test_an_interrupted_live_call_is_charged_its_cautious_estimate() -> None:
    async def go() -> None:
        body = SimBody()
        await body.start()
        tts = FakeTts()
        agent, _ = make_agent(StandInReplyModel(first_text_s=5.0), body, speech=tts)
        turn = asyncio.create_task(agent.run_turn(TurnInput("hi", InputSource.LOCAL_CONSOLE)))
        await asyncio.sleep(0.2)
        await agent.interrupt()
        r = await turn
        assert r.outcome == "cancelled" and ("cancel", "") in tts.calls
        assert r.cost_usd > 0  # the stand-in reports no usage; the interrupted call is still charged the estimate
        await body.close()

    run(go())


def test_a_reply_already_partly_spoken_is_not_retried() -> None:
    class CutModel(StreamingModel):
        async def complete(self, request: ModelRequest, on_text: TextSink | None = None) -> ModelReply:
            self.requests.append(request)
            if on_text is not None:
                on_text("First sentence. Second ")
            from brain.agent.model import ModelFailure
            raise ModelFailure("truncated", retryable=True)

    async def go() -> None:
        body = SimBody()
        await body.start()
        tts = FakeTts()
        model = CutModel([])
        agent, _ = make_agent(model, body, speech=tts)
        r = await agent.run_turn(TurnInput("hi", InputSource.LOCAL_CONSOLE))
        assert r.outcome == "truncated" and len(model.requests) == 1
        assert ("finish", "") in tts.calls  # what was streamed is finished before the fixed line
        await body.close()

    run(go())


def test_without_an_engine_the_whole_reply_is_said_at_the_end_as_before() -> None:
    async def go() -> None:
        body = SimBody()
        await body.start()
        agent, _ = make_agent(StreamingModel([text_reply("One. Two.")]), body)
        r = await agent.run_turn(TurnInput("hi", InputSource.LOCAL_CONSOLE))
        assert r.outcome == "ok" and [t for _, t, _ in body.spoken] == ["One. Two."]
        await body.close()

    run(go())


def test_sentences_go_through_the_speak_tool_with_the_turns_channel() -> None:
    async def go() -> None:
        body = SimBody()
        await body.start()
        agent, registry = make_agent(StreamingModel([text_reply("**One.** Two!")]), body)
        agent.speech = SentenceSpeech(body, agent.speak_line)
        with Events() as ev:
            r = await agent.run_turn(TurnInput("hi", InputSource.BODY))
            assert await agent.speech.wait_quiet(5)  # the hand-over may go on after the turn
        calls = [e for e in ev.of("tool.call") if e["f"]["tool"] == "speak"]
        assert r.spoken and len(calls) >= 1 and all(e["f"]["channel"] == "app" for e in calls)
        assert " ".join(t for _, t, _ in body.spoken) == "One. Two!"
        await agent.speech.aclose()
        await body.close()

    run(go())


# ---- the stand-in model and tts-check (T-P2-05-002) ---------------------------------------------------------------


def test_the_stand_in_reply_repeats_the_words_and_says_what_it_is() -> None:
    reply = standin_reply("what is the weather\x1b[2J [x]")
    assert "stand-in" in reply and "You said: what is the weather" in reply and "\x1b" not in reply
    assert len(split_all(reply)) == 3
    long = standin_reply("word " * 500)
    assert len(long) < STANDIN_WORDS_MAX_CHARS + 200
    assert "did not catch" in standin_reply("")


def test_the_stand_in_streams_in_pieces_and_reports_no_spend() -> None:
    async def go() -> None:
        m = StandInReplyModel(first_text_s=0.0, piece_s=0.0)
        pieces: list[str] = []
        req = ModelRequest("m", 10, (), (), ({"role": "user", "content": [{"type": "text", "text": "[console]: hi"}]},))
        r = await m.complete(req, pieces.append)
        assert len(pieces) > 5 and "".join(pieces) == r.text and r.usage == Usage() and r.stop_reason == "end_turn"
        assert "You said: hi." in r.text and await m.list_models() == []

    run(go())


def test_tts_check_reports_and_fails_without_playback_events() -> None:
    async def go() -> None:
        body = SimBody()  # speaks, reports nothing
        await body.start()
        report = await run_tts_check(body, tries=1, out=lambda line: None, **QUICK_CHECK)
        await body.close()
        assert report.no_events and not report.ok and report.cancels == 0
        assert any("NO PLAYBACK EVENTS" in line for line in report.lines())

    run(go())


def test_cli_tts_check_on_the_simulator_and_its_argument_bounds(capsys: pytest.CaptureFixture[str],
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import brain.__main__ as cli
    from brain.__main__ import build_parser, tts_check
    from brain.config import load_config

    assert cli.SIM_SPEECH_CHARS_PER_S == SIM_SPEECH_CHARS_PER_S
    monkeypatch.setattr(cli, "SIM_SPEECH_CHARS_PER_S", QUICK)  # the real pace makes the check take seconds

    config = load_config()
    parser = build_parser(config)
    with pytest.raises(SystemExit):
        parser.parse_args(["tts-check", "--tries", str(TTS_CHECK_TRIES_MAX + 1)])
    with pytest.raises(SystemExit):
        parser.parse_args(["tts-check", "--body", "toaster"])
    args = parser.parse_args(["tts-check", "--body", "sim", "--tries", "2"])
    assert tts_check(args, config) == 0
    out = capsys.readouterr().out
    assert "tts-check: ok" in out and "cancel: silent in 2 of 2 tries" in out


@pytest.mark.parametrize("flags, needs", [(["--reply"], "--segment and --transcribe"),
                                          (["--reply", "--segment", "push-to-talk"], "--segment and --transcribe"),
                                          (["--reply", "--echo", "--segment", "push-to-talk", "--transcribe"],
                                           "not both")])
def test_mic_check_reply_is_refused_without_what_it_needs(flags: list[str], needs: str,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    from brain.__main__ import build_parser, mic_check
    from brain.config import load_config

    config = load_config()
    args = build_parser(config).parse_args(["mic-check", "--body", "sim", *flags])
    assert mic_check(args, config) == 2
    assert needs in capsys.readouterr().out


def test_mic_check_reply_answers_through_the_real_loop_and_the_button_interrupts() -> None:
    from brain.__main__ import _standin_agent
    from brain.config import load_config

    async def go() -> None:
        body = await started_sim(cps=SIM_SPEECH_CHARS_PER_S)
        agent, speech, answer = _standin_agent(load_config(), body)
        with Events() as ev:
            task = asyncio.create_task(answer("mic-1", "hello robot"))
            for _ in range(300):
                if body.spoken:
                    break
                await asyncio.sleep(0.01)
            assert body.spoken and "Hello, this is the stand-in." == body.spoken[0][1]
            await agent.interrupt()  # what a push-to-talk press does in mic-check --reply
            await task
        assert body.stops[-1] == (False, True)
        ends = ev.of("turn.end")
        assert [e["f"]["outcome"] for e in ends] == ["cancelled"]  # the press ended the turn, not just the speech
        await answer("mic-2", "")  # nothing heard: no turn
        await speech.aclose()
        await body.close()

    run(go())


# ---- LinkBody: stop_audio_out and playback events over the real protocol (loopback) --------------------------------


class SpeakingBody(TestBodyClient):
    """A loopback test body that speaks like a body with a voice queue: speak_local is acked when it starts playing
    (at once when it waits behind another), plays for `chars / cps` seconds, and reports playback_started and
    playback_finished; stop_audio_out stops it (as the body app's Speech.kt does)."""

    def __init__(self, url: str, *, cps: float = 200.0, start_s: float = 0.02, stop_answer: str = "ack", **kw: Any):
        super().__init__(url, token=TOKEN, heartbeat_s=0.2, liveness_s=5.0,
                         capabilities=("event", "echo", "speak_local"),
                         commands=("get_status", "stop_audio_out"), **kw)
        self.cps, self.start_s, self.stop_answer = cps, start_s, stop_answer
        self.queue: list[tuple[str, str, int]] = []
        self.playing: str | None = None
        self.player: asyncio.Task[None] | None = None
        self.stops = 0

    async def _command(self, r: Any) -> None:
        name = r.msg["payload"]["name"]
        if name != "stop_audio_out":
            return await super()._command(r)
        self.stops += 1
        if self.stop_answer == "silent":
            return
        if self.stop_answer == "ignore":  # acknowledges, but keeps talking
            await self._live.send("ack", {"status": "ok", "result": {"stopped": 0}}, reply_to=r.msg["id"])
            return
        if self.stop_answer == "refuse":
            await self._live.refuse(p.ProtocolError("busy", "scripted", reply_to=r.msg["id"]), peer_fault=False)
            return
        await self._stop_all()
        await self._live.send("ack", {"status": "ok", "result": {"stopped": 1}}, reply_to=r.msg["id"])

    async def _stop_all(self) -> None:
        self.queue.clear()
        if self.player is not None:
            self.player.cancel()
        if self.playing is not None:
            uid, self.playing = self.playing, None
            await self._event("playback_finished", {"utterance_id": uid, "outcome": "stopped"})

    async def _event(self, name: str, data: dict[str, Any]) -> None:
        await self._live.send("event", {"name": name, "data": data})

    async def serve_speech(self) -> None:
        while True:
            r = await self.next_message(30)
            if r.type != "speak_local":
                continue
            pl = r.msg["payload"]
            if pl["interrupt"]:
                await self._stop_all()
            self.queue.append((pl["utterance_id"], pl["text"], r.msg["id"]))
            if self.playing is not None or (self.player is not None and not self.player.done()):
                await self._live.send("ack", {"status": "ok"}, reply_to=r.msg["id"])  # waits behind: acked at once
                self.queue[-1] = (pl["utterance_id"], pl["text"], -1)
            if self.player is None or self.player.done():
                self.player = asyncio.create_task(self._play())

    async def _play(self) -> None:
        while self.queue:
            uid, text, ack_id = self.queue.pop(0)
            await asyncio.sleep(self.start_s)
            self.playing = uid
            if ack_id >= 0:
                await self._live.send("ack", {"status": "ok"}, reply_to=ack_id)
            await self._event("playback_started", {"utterance_id": uid})
            await asyncio.sleep(len(text) / self.cps)
            if self.playing == uid:
                self.playing = None
                await self._event("playback_finished", {"utterance_id": uid, "outcome": "done"})


async def with_speaking_body(fn: Any, **kw: Any) -> Any:
    body = LinkBody(token=TOKEN, port=0, status_timeout_s=0.5)
    await body.start()
    try:
        async with SpeakingBody(f"ws://127.0.0.1:{body.port}/", **kw) as client:
            assert await body.wait_connected(5)
            server = asyncio.create_task(client.serve_speech())
            try:
                return await fn(body, client)
            finally:
                server.cancel()
    finally:
        await body.close()


def test_link_stop_sends_stop_audio_out_only_when_the_body_offers_it() -> None:
    from fakes.loopback import wait_for

    async def offered(body: LinkBody, client: SpeakingBody) -> None:
        await body.stop(motion=False, audio=True)
        assert client.stops == 1
        await body.stop(motion=True, audio=False)  # nothing to stop: nothing sent
        assert client.stops == 1

    run(with_speaking_body(offered))

    async def not_offered() -> None:
        body = LinkBody(token=TOKEN, port=0)
        await body.start()
        try:
            async with TestBodyClient(f"ws://127.0.0.1:{body.port}/", token=TOKEN) as client:
                assert await body.wait_connected(5)
                await body.stop()
                assert await wait_for(lambda: True) and client.inbox.empty()
        finally:
            await body.close()

    run(not_offered())


@pytest.mark.parametrize("answer, error", [("refuse", BodyError), ("silent", BodyTimeout)])
def test_link_stop_that_is_refused_or_unanswered_raises(answer: str, error: type[Exception]) -> None:
    async def go(body: LinkBody, client: SpeakingBody) -> None:
        with Events() as ev:
            with pytest.raises(error):
                await body.stop(motion=False, audio=True)
        assert ev.of("body.request")

    run(with_speaking_body(go, stop_answer=answer))


def test_streamed_speech_over_the_link_measures_first_audio_gaps_and_cancel() -> None:
    """The brain's half of the card's acceptance, on loopback with a body that behaves like the body app: the numbers
    measured here are the link and brain overhead only (the body's own voice adds its synthesis time)."""
    async def go(body: LinkBody, client: SpeakingBody) -> None:
        with Events() as ev:
            report = await run_tts_check(body, tries=10, out=lambda line: None, **QUICK_CHECK)
        assert report.said >= 3 and report.cancels == 10 and report.cancels_silent == 10, report.lines()
        assert report.first_audio_ms is not None and report.first_audio_ms <= TTS_FIRST_AUDIO_TARGET_MS
        assert report.max_gap_ms is not None and report.max_gap_ms <= TTS_GAP_TARGET_MS
        assert max(report.silence_ms) <= TTS_SILENCE_TARGET_MS
        assert report.ok
        assert ev.of("speech.playback") and ev.of("speech.reply_end")

    run(with_speaking_body(go, cps=CANCEL_CPS, start_s=0.05))


def test_a_body_that_acknowledges_the_stop_but_keeps_talking_fails_the_check() -> None:
    async def go(body: LinkBody, client: SpeakingBody) -> None:
        report = await run_tts_check(body, tries=1, out=lambda line: None, **QUICK_CHECK)
        assert report.cancels == 1 and report.cancels_silent == 0 and not report.ok

    run(with_speaking_body(go, cps=CANCEL_CPS, start_s=0.05, stop_answer="ignore"))
