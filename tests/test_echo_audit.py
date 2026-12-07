"""The fixes for the read-only audit of P2-07's early parts (6 Dec 2026): the gate tests the speech itself, barge-in
holds while the button is down, the own-voice guard's rule and its measured table (docs/vad.md "Echo handling"),
bounded and correctly closed spans, the press that takes over an echo, the port that Windows refuses, and the limits
named in brain/limits.py. No phone, no model, no network."""

import asyncio
import errno

import pytest

from brain.body.sim import SimBody
from brain.body.types import BodyEvent
from brain.limits import (ECHO_TAIL_MS, GATE_UNSENT_PLAYBACK_KEPT, OWN_VOICE_MATCH_THRESHOLD, OWN_VOICE_MIN_WORDS,
                          OWN_VOICE_WINDOW_S, SIM_SPEECH_START_MS, UTTERANCE_ID_MAX_CHARS, VAD_PRE_ROLL_MS)
from brain.voice.duplex import SpeakingGate, VoicePipeline, echo_score, words
from brain.voice.segmenter import FRAME_US, Mode, Segmenter, Settings
from brain.voice.tts import SentenceSpeech, body_say
from tests.test_echo_handling import S, Clock, ScriptVad, feed, finished, pcm_chunk, run, started
from tests.test_tts import Events

TAIL_US = ECHO_TAIL_MS * 1000


def hands_free_from(onset_frame, n_speech=30):
    return Segmenter(ScriptVad(range(onset_frame, onset_frame + n_speech)), Settings(mode=Mode.HANDS_FREE),
                     id_prefix="t")


def collect(gate, seg, **kw):
    submitted = []
    p = VoicePipeline(seg, gate, lambda uid, c: submitted.append((uid, c)), out=lambda s: None, **kw)
    return p, submitted


# ---- finding 2: the gate tests the speech itself, not the padded window -------------------------------------------

@pytest.mark.parametrize("after_ms, kept", [(ECHO_TAIL_MS + 40, True), (ECHO_TAIL_MS + 200, True),
                                            (ECHO_TAIL_MS - 100, False), (0, False)])
def test_a_reply_that_begins_after_the_tail_is_kept_and_one_inside_it_is_dropped(after_ms, kept):
    """Speech that begins just after the echo tail is a person answering: kept. Before the fix the pre-roll (320 ms)
    was counted as speech, so anything beginning up to ~600 ms after the body stopped was dropped whole."""
    finish = 6 * S
    gate = SpeakingGate(clock=Clock(finish))  # the clock where the events happen (the estimate has not run out)
    gate.note_sent("s1", "hi", t_us=5 * S)
    gate.note_playback(finished("s1", finish))
    onset_frame = 20  # silence first: the pre-roll fills
    t0 = finish + after_ms * 1000 - onset_frame * FRAME_US
    p, submitted = collect(gate, hands_free_from(onset_frame))
    feed(p, 40, t0)
    assert (len(submitted) == 1) is kept and p.gated == (0 if kept else 1)


def test_speech_that_ended_before_a_line_was_sent_is_kept():
    """The other end: speech that ended 400 ms before the body was sent a line is not the body's echo. Before the fix
    the end silence (500 ms) made it overlap."""
    t0 = 10 * S
    speech_end = t0 + 40 * FRAME_US  # frames 10 to 39 are speech
    gate = SpeakingGate(clock=Clock(speech_end + 400_000))
    gate.note_sent("s1", "a reply to something else", t_us=speech_end + 400_000)
    p, submitted = collect(gate, hands_free_from(10))
    feed(p, 40, t0)
    assert len(submitted) == 1 and p.gated == 0


def test_the_utterance_reports_its_speech_times():
    p, submitted = collect(SpeakingGate(clock=Clock()), hands_free_from(10, 5))
    events = []
    p._show = events.append
    feed(p, 30, 10 * S)
    (end,) = [e for e in events if hasattr(e, "speech_window")]
    assert end.speech_window == (10 * S + 10 * FRAME_US, 10 * S + 15 * FRAME_US)
    assert end.t_start_us < end.t_speech_start_us and end.t_speech_end_us < end.t_end_us
    assert end.to_json()["t_speech_start_us"] == end.t_speech_start_us


# ---- finding 3: speech that begins while the button is held is cut off as well --------------------------------------

def test_speech_that_begins_while_the_button_is_held_is_interrupted():
    async def go():
        gate = SpeakingGate()
        calls = []

        async def interrupt():
            calls.append(len(calls))

        seg = Segmenter(ScriptVad(range(100)), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
        p, submitted = collect(gate, seg, interrupt=interrupt)
        from brain.transport.protocol import now_us
        t0 = now_us()
        for i in range(5):  # pressed, nothing playing: one interrupt, no barge-in counted
            p.push(pcm_chunk(i, t0 + i * 80_000, ptt=True))
        await p.drain()
        assert calls == [0] and p.barge_ins == 0
        gate.note_sent("r1", "The reply to an earlier utterance.")  # its turn began while the button was held
        await p.drain()
        gate.note_playback(started("catch-1", now_us()))  # speech the agent does not own, while held
        await p.drain()
        assert calls == [0, 1, 2] and p.barge_ins == 2
        assert not gate.speaking(now_us() + TAIL_US + 1)  # the gate knows both were cut off
        for i in range(5, 20):  # released
            p.push(pcm_chunk(i, t0 + i * 80_000, ptt=False))
        gate.note_sent("r2", "The reply to the press.")  # after the release: left alone
        await p.drain()
        return calls, submitted, gate.speaking()

    calls, submitted, speaking = run(go())
    assert calls == [0, 1, 2] and len(submitted) == 1 and speaking


# ---- findings 4 and 5: the own-voice guard's rule, measured on a table ----------------------------------------------

SAID = "The weather in Seattle is lovely today, with sunshine all afternoon."
FOX = "The quick brown fox jumps over the lazy dog."
LEFT = "Did you say turn left at the lights?"
TIMER_Q = "Do you want me to set a timer for ten minutes?"
TIMER_A = "I set a timer for ten minutes, starting now."
MEET = "Your next meeting is at three o'clock with the design team."
RED = "Do you mean the red one?"
YES = "Say yes please if you agree."
CAM = "I can't see anything in front of the camera right now."
REMIND = "Sure, I will remind you tomorrow morning at eight."

# (said, heard, dropped by the guard). The same table, with the old rule's verdicts, is in docs/vad.md.
ECHOES = [
    (SAID, SAID, True), (SAID, "weather in Seattle is lovely to day with sunshine", True),
    (SAID, "the weather in seattle is lonely to day", True), (FOX, "quick down fox jump over lazy dog", True),
    (TIMER_A, "set a timer for ten minutes starting now", True),
    (MEET, "next meeting is at three o clock with the design team", True),
    (LEFT, "did you say turn left at the lights", True), (CAM, "i cant see anything in front of camera right now", True),
    (REMIND, "sure will remind you tomorrow morning at eight", True),
    (LEFT, "turn left", False),  # a two-word echo passes: the accepted cost of never dropping a short reply
    (MEET, "your next meeting is at tree o'clock with a design team", True),
    (CAM, "i can see any thing in front of the camera right now", True),
]
GENUINE = [
    (LEFT, "turn left", False), (TIMER_Q, "set a timer for ten minutes", False), (RED, "the red one", False),
    (YES, "yes please", False), (SAID, "Is the weather in London as nice?", False),
    (SAID, "Yes, lovely. Shall we go for a walk this afternoon?", False), (SAID, "the weather is fine thanks", False),
    (TIMER_Q, "yes set a timer for ten minutes please", False), (LEFT, "no I said turn right at the lights", False),
    (SAID, "what is the weather in seattle like tomorrow", False), (REMIND, "remind me tomorrow morning at eight", False),
    (TIMER_Q, "ten minutes", False), (TIMER_Q, "yes please set a timer for ten minutes thank you", False),
    (SAID, "will the sunshine in seattle last all afternoon tomorrow", False),
    (SAID, "is the weather in seattle always lovely in the afternoon", False),
    (MEET, "can you move the design team meeting to three o'clock tomorrow", False),
    (CAM, "what can you see in front of the camera right now", False),
    (LEFT, "should I turn left at the lights or go straight", False),
    (REMIND, "will you remind me tomorrow morning at eight please", False),
    (TIMER_Q, "do you want to set a timer for ten minutes", True),  # repeating the whole question back: dropped
    (MEET, "who is in the design team meeting at three", False),
    (CAM, "can you see anything in front of the camera now", False),
]


@pytest.mark.parametrize("said, heard, dropped", ECHOES + GENUINE)
def test_the_guard_table(said, heard, dropped):
    gate = SpeakingGate(clock=Clock())
    gate.note_sent("s1", said)
    own, score = gate.is_own_voice(heard)
    assert own is dropped, (heard, round(score, 2))


def test_the_table_scores_as_documented():
    """The rule's counts on the table: 11 of 12 echoes caught, 21 of 22 genuine replies kept."""
    caught = 0
    for said, heard, _ in ECHOES:
        g = SpeakingGate(clock=Clock())
        g.note_sent("s", said)
        caught += g.is_own_voice(heard)[0]
    kept = 0
    for said, heard, _ in GENUINE:
        g = SpeakingGate(clock=Clock())
        g.note_sent("s", said)
        kept += not g.is_own_voice(heard)[0]
    assert (caught, len(ECHOES), kept, len(GENUINE)) == (11, 12, 21, 22)


def test_short_transcripts_are_never_dropped_whatever_they_match():
    assert OWN_VOICE_MIN_WORDS == 7 and OWN_VOICE_MATCH_THRESHOLD == 0.85
    gate = SpeakingGate(clock=Clock())
    gate.note_sent("s1", TIMER_Q)
    six = "set a timer for ten minutes"
    assert len(words(six)) == OWN_VOICE_MIN_WORDS - 1 and echo_score(six, TIMER_Q) == 1.0
    assert gate.is_own_voice(six) == (False, 1.0)


def test_the_guards_window_is_counted_from_the_utterances_speech_not_from_its_text():
    """A transcript that arrives late (a decode that queued or was retried) is still compared with what was said
    before its speech. Before the fix the window was counted from the text's arrival, so the lines were gone."""
    async def go():
        clock = Clock(100 * S)
        gate = SpeakingGate(clock=clock)
        gate.note_sent("s1", SAID)
        gate.note_playback(finished("s1", 102 * S))
        p, _ = collect(gate, hands_free_from(0))
        heard = []

        async def on_text(uid, text):
            heard.append(uid)

        guarded = p.guard(on_text)
        speech = (102 * S + TAIL_US + 100_000, 104 * S)  # began just after the tail
        p._hands_free["late"] = speech  # as _handle records it
        clock.t = 102 * S + int(OWN_VOICE_WINDOW_S * S) + 20 * S  # its text arrives 20 s after the window
        await guarded("late", SAID)
        return heard, p.own_voice

    assert run(go()) == ([], 1)


def test_a_line_sent_after_the_utterance_ended_is_not_compared():
    gate = SpeakingGate(clock=Clock(100 * S))
    gate.note_sent("s1", SAID, t_us=100 * S)
    assert gate.is_own_voice(SAID, 99 * S, until_us=100 * S - 1) == (False, 0.0)
    assert gate.is_own_voice(SAID, 99 * S, until_us=100 * S)[0]


def test_the_guard_decision_is_fast_enough_on_a_full_memory():
    import time
    gate = SpeakingGate(clock=Clock())
    for i in range(64):
        gate.note_sent(f"s{i}", f"{SAID} {CAM} {MEET} {i}")
    t = time.perf_counter()
    gate.is_own_voice(" ".join([SAID] * 8))
    assert time.perf_counter() - t < 1.0


# ---- finding 6: the unsent spans are bounded ----------------------------------------------------------------------

def test_playback_starts_with_new_ids_are_bounded():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    for i in range(5_000):
        gate.note_playback(started(f"x{i}", clock.t))
    assert len(gate._busy) == GATE_UNSENT_PLAYBACK_KEPT
    gate.note_sent("mine", "a line of my own")
    for i in range(50):
        gate.note_playback(started(f"y{i}", clock.t))
    assert "mine" in gate._busy  # a line the gate was told about never gives way


# ---- finding 8: a cancel of the streamed speech tells the gate ------------------------------------------------------

def test_a_cancel_of_the_streamed_speech_closes_the_spans_of_sentences_the_body_dropped():
    async def go():
        async with SimBody(speech_chars_per_s=20.0, speech_start_ms=5.0) as body:
            gate = SpeakingGate()
            speech = SentenceSpeech(body, gate.wrap_say(body_say(body)), on_cancel=gate.note_cancel)
            follower = asyncio.get_running_loop().create_task(gate.follow(body))
            await asyncio.sleep(0)
            speech.start("r1")
            speech.feed_text("This is a long first sentence for the body to say. " * 3 + "And another one here. ")
            speech.end_text()
            await asyncio.sleep(0.3)
            assert gate.speaking()
            await speech.cancel()  # as Agent.interrupt does: the pipeline is not involved
            from brain.transport.protocol import now_us
            after = gate.speaking(now_us() + TAIL_US + 1)
            await speech.aclose()
            follower.cancel()
            await asyncio.gather(follower, return_exceptions=True)
            return after

    assert run(go()) is False


# ---- finding 9: a failed interrupt leaves the gate covering the speech ----------------------------------------------

@pytest.mark.parametrize("fails", [True, False])
def test_a_barge_in_closes_the_spans_only_when_the_interrupt_worked(fails):
    async def go():
        gate = SpeakingGate()
        gate.note_sent("s1", "x" * 100)

        async def interrupt():
            if fails:
                raise RuntimeError("body gone")

        seg = Segmenter(ScriptVad(range(100)), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
        lines = []
        p = VoicePipeline(seg, gate, lambda uid, c: None, interrupt=interrupt, out=lines.append)
        with Events() as ev:
            feed(p, 20, 10 * S, ptt=lambda i: i < 12)
            await p.drain()
        from brain.transport.protocol import now_us
        return gate.speaking(now_us() + TAIL_US + 1), [e["f"]["outcome"] for e in ev.of("speech.barge_in")], lines

    speaking, outcomes, lines = run(go())
    assert speaking is fails and outcomes == ["failed" if fails else "stopped"]
    assert any(("FAILED" in line) is fails for line in lines if "barge-in" in line)


# ---- finding 10: a cancel leaves a line sent after it alone ---------------------------------------------------------

def test_a_cancel_ends_only_the_spans_that_began_before_it():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    gate.note_sent("old", "x" * 100, t_us=clock.t)
    gate.note_sent("new", "an echo line sent after the press", t_us=clock.t + 50_000)
    gate.note_cancel(clock.t + 10_000)  # the press's time, applied late
    assert "old" not in gate._busy and "new" in gate._busy


# ---- finding 11: a press that takes over the body's echo cuts the audio before it -----------------------------------

def test_a_press_that_takes_over_an_echo_does_not_transcribe_the_body():
    async def go():
        gate = SpeakingGate(clock=Clock(10 * S))
        gate.note_sent("s1", "x" * 200, t_us=10 * S)  # the body talks for many seconds by estimate

        async def interrupt():
            return True

        seg = Segmenter(ScriptVad(range(200)), Settings(mode=Mode.HANDS_FREE), id_prefix="t")
        p, submitted = collect(gate, seg, interrupt=interrupt)
        import brain.voice.duplex as duplex
        real_now = duplex.now_us
        duplex.now_us = lambda: 10 * S + 20 * 80_000
        try:
            feed(p, 40, 10 * S, ptt=lambda i: 20 <= i < 30)  # the echo opens it; pressed at chunk 20 and held
            await p.drain()
        finally:
            duplex.now_us = real_now
        return submitted, p.cut_before_press

    submitted, cut = run(go())
    press = 10 * S + 20 * 80_000
    ((uid, chunks),) = submitted
    assert cut == 1 and press - VAD_PRE_ROLL_MS * 1000 <= chunks[0].t_us < press


# ---- finding 12: Windows' "access denied" has its own message -------------------------------------------------------

def test_a_port_the_system_refuses_has_its_own_plain_message(monkeypatch):
    import brain.transport.server as server

    async def refuse(*a, **k):
        raise OSError(server.WINDOWS_ACCESS_DENIED_ERRNO, "access denied")

    monkeypatch.setattr(server, "serve", refuse)
    with pytest.raises(server.PortInUse) as e:
        asyncio.run(server.BrainServer("127.0.0.1", 50000, token=bytes(range(32))).start())
    assert e.value.refused and "the system refused the port" in str(e.value) and "already in use" not in str(e.value)


def test_another_os_error_from_listening_is_not_called_a_port_problem(monkeypatch):
    import brain.transport.server as server

    async def broken(*a, **k):
        raise OSError(errno.EIO, "something else")

    monkeypatch.setattr(server, "serve", broken)
    with pytest.raises(OSError) as e:
        asyncio.run(server.BrainServer("127.0.0.1", 50000, token=bytes(range(32))).start())
    assert not isinstance(e.value, server.PortInUse) and e.value.errno == errno.EIO


def test_the_cli_prints_the_refused_port_in_one_line(monkeypatch, capsys):
    import brain.__main__ as cli
    from brain.transport.server import PortInUse

    def refused():
        raise PortInUse("127.0.0.1", 8765, refused=True)

    cli._run["command"] = "serve"
    assert cli._barrier(refused) == cli.EXIT_REFUSED
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "could not listen on 127.0.0.1:8765: the system refused the port" in err[0]


# ---- finding 14: limits named -------------------------------------------------------------------------------------

def test_the_ids_and_the_sim_delay_use_the_named_limits():
    from brain.voice.miccheck import make_echo

    assert SimBody().speech_start_ms == SIM_SPEECH_START_MS

    class Body:
        said = []

        async def speak_text(self, text, *, utterance_id, interrupt):
            self.said.append(utterance_id)

    gate = SpeakingGate(clock=Clock())
    run(make_echo(Body(), gate)("u" * 200, "hello"))
    assert len(Body.said[0]) == UTTERANCE_ID_MAX_CHARS
