"""Card P2-07 steps 1 to 4, built early (Jeff's go, 6 Dec 2026): the half-duplex gate, push-to-talk barge-in, the
own-voice guard and the self-trigger count (brain/voice/duplex.py; docs/vad.md "Echo handling"). No phone, no model,
no network: the sim body, scripted VADs and fake speech engines."""

import argparse
import asyncio
import struct

import pytest

from brain.body.sim import SimBody
from brain.body.types import AudioChunk, BodyEvent
from brain.limits import (ECHO_TAIL_MS, ECHO_TAIL_MS_MAX, GATE_SPANS_KEPT, GATE_UNSENT_PLAYBACK_KEPT,
                          GATE_UNSENT_PLAYBACK_MAX_S, OWN_VOICE_LINES_KEPT, OWN_VOICE_MATCH_THRESHOLD,
                          OWN_VOICE_MIN_RUN_CHARS, OWN_VOICE_MIN_WORDS, OWN_VOICE_WINDOW_S, OWN_VOICE_WINDOW_S_MAX,
                          SIM_SPEECH_START_MS, TTS_EST_S_PER_CHAR, TTS_EST_SLACK_S, UTTERANCE_ID_MAX_CHARS)
from brain.voice.duplex import SelfTriggerCounter, SpeakingGate, VoicePipeline, echo_score, words
from brain.voice.segmenter import Mode, Segmenter, Settings
from brain.voice.tts import SentenceSpeech, body_say
from tests.test_tts import CANCEL_CPS, QUICK_CHECK, Events

S = 1_000_000  # microseconds in a second


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


class Clock:
    def __init__(self, t=100 * S):
        self.t = t

    def __call__(self):
        return self.t


def finished(uid, t, outcome="done"):
    return BodyEvent("playback_finished", {"utterance_id": uid, "outcome": outcome}, t)


def started(uid, t):
    return BodyEvent("playback_started", {"utterance_id": uid}, t)


# ---- the own-voice measure ------------------------------------------------------------------------------------

SAID = "The weather in Seattle is lovely today, with sunshine all afternoon."


def test_an_exact_echo_scores_one_and_is_dropped():
    assert echo_score(SAID, SAID) == 1.0
    gate = SpeakingGate(clock=Clock())
    gate.note_sent("s1", SAID)
    assert gate.is_own_voice("the weather in seattle is lovely today with sunshine all afternoon")[0]


def test_a_partial_echo_with_a_misheard_word_is_dropped():
    heard = "weather in Seattle is lovely to day with sunshine"  # a fragment, "today" heard as "to day"
    score = echo_score(heard, SAID)
    assert OWN_VOICE_MATCH_THRESHOLD <= score <= 1.0
    gate = SpeakingGate(clock=Clock())
    gate.note_sent("s1", SAID)
    assert gate.is_own_voice(heard)[0]


def test_a_genuine_reply_that_shares_a_few_words_is_kept():
    for reply in ("Is the weather in London as nice?", "Yes, lovely. Shall we go for a walk this afternoon?",
                  "the weather is fine thanks", "Seattle"):
        own, score = SpeakingGate(clock=Clock()).is_own_voice(reply)  # nothing said yet: never own voice
        assert not own and score == 0.0
        gate = SpeakingGate(clock=Clock())
        gate.note_sent("s1", SAID)
        own, score = gate.is_own_voice(reply)
        assert not own, (reply, score)
        if len(words(reply)) >= OWN_VOICE_MIN_WORDS:
            assert score < OWN_VOICE_MATCH_THRESHOLD, (reply, score)


def test_only_runs_of_several_characters_count():
    assert OWN_VOICE_MIN_RUN_CHARS == 5
    assert echo_score("in the at all", SAID) == 0.0  # three shared short words, none in a run of five characters
    assert echo_score("lovely today", SAID) == 1.0  # one run
    assert echo_score("", SAID) == 0.0 and echo_score(SAID, "") == 0.0
    assert words("Didn't it RAIN, Mr. O’Brien?") == ["didnt", "it", "rain", "mr", "obrien"]


def test_the_guard_forgets_what_was_said_after_the_window():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    gate.note_sent("s1", SAID)
    gate.note_playback(finished("s1", clock.t + 2 * S))
    clock.t += 2 * S + int(OWN_VOICE_WINDOW_S * S) - 1
    assert gate.is_own_voice(SAID)[0]  # just inside the window after it finished
    clock.t += 2
    assert not gate.is_own_voice(SAID)[0]  # just outside
    assert OWN_VOICE_WINDOW_S == 10.0  # the card's number


def test_the_guard_holds_a_bounded_number_of_lines():
    gate = SpeakingGate(clock=Clock())
    for i in range(OWN_VOICE_LINES_KEPT + 10):
        gate.note_sent(f"s{i}", f"this is spoken line number {i} of the test")
    assert len(gate._lines) == OWN_VOICE_LINES_KEPT
    assert gate.is_own_voice(f"this is spoken line number {OWN_VOICE_LINES_KEPT + 9} of the test")[0]
    assert echo_score("line number 0", gate.recent_words()) < 1.0  # the oldest lines are gone


# ---- the gate ------------------------------------------------------------------------------------------------

def test_speech_is_on_from_the_send_until_the_finish_and_the_echo_tail():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    t0 = clock.t
    assert not gate.speaking()
    gate.note_sent("s1", "Hello there.")
    assert gate.speaking()
    gate.note_playback(started("s1", t0 + S // 10))
    clock.t = t0 + 2 * S
    assert gate.speaking()
    gate.note_playback(finished("s1", t0 + 2 * S))
    assert gate.speaking(t0 + 2 * S + ECHO_TAIL_MS * 1000)  # the tail: the room still echoes
    assert not gate.speaking(t0 + 2 * S + ECHO_TAIL_MS * 1000 + 1)
    assert gate.overlaps(t0 - S, t0)  # an utterance that ran into the start of the speech
    assert not gate.overlaps(t0 - 2 * S, t0 - 1)


def test_a_body_that_reports_no_playback_is_covered_by_the_estimate():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    t0 = clock.t
    text = "x" * 20
    gate.note_sent("a", text)
    gate.note_sent("b", text)  # queued behind the first: its estimate counts from the first one's end
    est = int((TTS_EST_SLACK_S + TTS_EST_S_PER_CHAR * len(text)) * S)
    clock.t = t0 + 2 * est - 1
    assert gate.speaking()
    clock.t = t0 + 2 * est + ECHO_TAIL_MS * 1000 + 1
    assert not gate.speaking()
    assert gate.overlaps(t0 + est, t0 + est)  # the past span is still known


def test_speech_the_gate_was_not_told_about_is_covered_from_its_start_event():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    t0 = clock.t
    gate.note_playback(started("catch-mic-1", t0))  # "I didn't catch that." went straight to the body
    clock.t = t0 + int(GATE_UNSENT_PLAYBACK_MAX_S * S) - 1
    assert gate.speaking()
    clock.t = t0 + int(GATE_UNSENT_PLAYBACK_MAX_S * S) + ECHO_TAIL_MS * 1000 + 1
    assert not gate.speaking()  # never stuck on when the finish is lost


def test_bad_playback_events_and_the_adapters_own_events_are_ignored():
    gate = SpeakingGate(clock=Clock())
    for ev in (BodyEvent("playback_started", {"utterance_id": 7}, 1), BodyEvent("playback_started", {}, 1),
               BodyEvent("playback_started", {"utterance_id": ""}, 1), BodyEvent("button", {"utterance_id": "x"}, 1),
               BodyEvent("playback_started", {"utterance_id": "x"}, 1, source="adapter")):
        gate.note_playback(ev)
    assert not gate.speaking()


def test_a_cancel_ends_every_span_at_once_and_the_tail_follows():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    gate.note_sent("a", "x" * 100)
    gate.note_sent("b", "x" * 100)
    gate.note_cancel()
    assert gate.speaking(clock.t + ECHO_TAIL_MS * 1000)
    assert not gate.speaking(clock.t + ECHO_TAIL_MS * 1000 + 1)
    gate.note_playback(finished("a", clock.t + S, "stopped"))  # a late finish changes nothing
    assert not gate.speaking(clock.t + 2 * S)


def test_wrap_say_notes_the_line_moves_it_to_the_bodys_id_and_ends_a_failed_one():
    clock = Clock()
    gate = SpeakingGate(clock=clock)

    async def say_as(text, suggested):
        return "body-7" if text == "renamed" else None

    async def go():
        wrapped = gate.wrap_say(say_as)
        assert await wrapped("renamed", "r-s0") == "body-7"
        assert "body-7" in gate._busy and "r-s0" not in gate._busy
        assert await wrapped("refused", "r-s1") is None
        assert "r-s1" not in gate._busy

    run(go())
    gate.note_playback(finished("body-7", clock.t))
    assert not gate.speaking(clock.t + ECHO_TAIL_MS * 1000 + 1)


def test_the_spans_kept_are_bounded():
    clock = Clock()
    gate = SpeakingGate(clock=clock)
    for i in range(GATE_SPANS_KEPT + 5):
        gate.note_sent(f"s{i}", "hi")
        gate.note_playback(finished(f"s{i}", clock.t))
        clock.t += S
    assert len(gate._spans) == GATE_SPANS_KEPT


@pytest.mark.parametrize("kw", [{"tail_ms": -1}, {"tail_ms": ECHO_TAIL_MS_MAX + 1}, {"window_s": 0},
                                {"window_s": OWN_VOICE_WINDOW_S_MAX + 1}, {"threshold": 0}, {"threshold": 1.5},
                                {"min_words": 0}])
def test_the_gate_refuses_settings_out_of_range(kw):
    with pytest.raises(ValueError):
        SpeakingGate(**kw)


# ---- the pipeline: gating, barge-in, the guard -------------------------------------------------------------------

class ScriptVad:
    """Speech for the frames whose index is in `speech` (0-based), silence otherwise."""

    def __init__(self, speech):
        self.speech, self.n = set(speech), -1

    def reset(self):
        pass

    def probability(self, frame):
        self.n += 1
        return 0.9 if self.n in self.speech else 0.05


def pcm_chunk(seq, t_us, *, ptt=False):
    # 80 ms = 1,280 samples; times on the brain clock
    return AudioChunk(1, seq, 16000, 1, struct.pack("<1280h", *([500] * 1280)), t_us, None, ptt=ptt)


def feed(pipeline, n, t0, *, ptt=lambda i: False, step=80_000):
    for i in range(n):
        pipeline.push(pcm_chunk(i, t0 + i * step, ptt=ptt(i)))


def hands_free(vad_speech):
    return Segmenter(ScriptVad(vad_speech), Settings(mode=Mode.HANDS_FREE), id_prefix="t")


def test_a_hands_free_utterance_during_the_bodys_speech_is_dropped_counted_and_logged():
    with Events() as ev:
        clock = Clock(10 * S)
        gate = SpeakingGate(clock=clock)
        submitted, lines = [], []
        p = VoicePipeline(hands_free(range(0, 30)), gate, lambda uid, c: submitted.append(uid), out=lines.append)
        gate.note_sent("s1", "x" * 100, t_us=10 * S)  # the body talks for ~11 s by estimate
        feed(p, 40, 10 * S)  # ~0.96 s of "speech" from the microphone, then silence: the utterance ends
    assert submitted == [] and p.gated == 1
    assert any("dropped: the body was speaking" in line for line in lines)
    assert len(ev.of("speech.gated")) == 1 and ev.of("speech.gated")[0]["f"]["utterance_id"] == "t-000001"


def test_a_hands_free_utterance_after_the_speech_and_its_tail_goes_to_speech_to_text():
    clock = Clock(10 * S)
    gate = SpeakingGate(clock=clock)
    submitted = []
    p = VoicePipeline(hands_free(range(0, 30)), gate, lambda uid, c: submitted.append(uid), out=lambda s: None)
    gate.note_sent("s1", "hi", t_us=5 * S)
    gate.note_playback(finished("s1", 6 * S))
    feed(p, 40, 6 * S + ECHO_TAIL_MS * 1000 + 400_000)  # starts well after the tail (the pre-roll included)
    assert submitted == ["t-000001"] and p.gated == 0


def test_push_to_talk_during_the_bodys_speech_is_barge_in_and_its_speech_is_transcribed():
    async def go():
        clock = Clock(10 * S)
        gate = SpeakingGate(clock=clock)
        submitted, interrupts = [], []

        async def interrupt():
            interrupts.append(True)
            return True

        seg = Segmenter(ScriptVad(range(100)), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
        p = VoicePipeline(seg, gate, lambda uid, c: submitted.append(uid), interrupt=interrupt, out=lambda s: None)
        gate.note_sent("s1", "x" * 100)
        import brain.voice.duplex as duplex
        real_now = duplex.now_us
        duplex.now_us = lambda: 10 * S + 1  # the press, on the gate's clock
        try:
            feed(p, 20, 10 * S, ptt=lambda i: i < 12)  # held for 12 chunks, then released (tail taken)
            await p.drain()
        finally:
            duplex.now_us = real_now
        return submitted, interrupts, p.barge_ins, gate

    submitted, interrupts, barge_ins, gate = run(go())
    assert interrupts == [True] and barge_ins == 1  # one press, one interrupt
    assert submitted == ["t-000001"]  # the press's own speech is NOT dropped by the gate
    assert not gate._busy  # the gate knows the speech was cancelled


def test_a_press_with_nothing_to_interrupt_changes_nothing_and_is_not_counted():
    async def go():
        gate = SpeakingGate(clock=Clock())
        seg = Segmenter(ScriptVad(range(100)), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
        submitted = []
        p = VoicePipeline(seg, gate, lambda uid, c: submitted.append(uid), out=lambda s: None)  # no interrupt
        feed(p, 20, 10 * S, ptt=lambda i: i < 12)
        await p.drain()
        return submitted, p.barge_ins

    assert run(go()) == (["t-000001"], 0)


def test_a_failing_interrupt_is_contained_and_listening_goes_on():
    async def go():
        gate = SpeakingGate()
        gate.note_sent("s1", "x" * 100)

        async def broken():
            raise RuntimeError("body gone")

        seg = Segmenter(ScriptVad(range(100)), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
        submitted = []
        p = VoicePipeline(seg, gate, lambda uid, c: submitted.append(uid), interrupt=broken, out=lambda s: None)
        feed(p, 20, 10 * S, ptt=lambda i: i < 12)
        await p.drain()
        return submitted

    assert run(go()) == ["t-000001"]


def test_the_guard_drops_a_hands_free_echo_but_never_a_push_to_talk_transcript_or_a_genuine_reply():
    async def go():
        gate = SpeakingGate(clock=Clock())
        gate.note_sent("s1", SAID)
        heard, lines = [], []
        p = VoicePipeline(hands_free(()), gate, lambda uid, c: None, out=lines.append)

        async def on_text(uid, text):
            heard.append((uid, text))

        guarded = p.guard(on_text)
        now = gate._clock()
        p._hands_free.update({"hf-1": (now, now), "hf-2": (now, now)})  # as _handle records them (speech times)
        await guarded("hf-1", "the weather in Seattle is lovely today")  # an echo: dropped
        await guarded("hf-2", "is the weather in London as nice")  # a genuine reply: kept
        await guarded("ptt-1", "the weather in Seattle is lovely today")  # push-to-talk: never checked
        return heard, p.own_voice, lines

    heard, own_voice, lines = run(go())
    assert heard == [("hf-2", "is the weather in London as nice"), ("ptt-1", "the weather in Seattle is lovely today")]
    assert own_voice == 1 and any("own voice" in line for line in lines)


def test_barge_in_through_the_real_streamed_speech_stops_the_sim_body():
    """The pipeline's barge-in with the real SentenceSpeech: a press while a reply plays stops the body's speech."""

    async def go():
        async with SimBody(speech_chars_per_s=20.0, speech_start_ms=5.0) as body:
            gate = SpeakingGate()
            speech = SentenceSpeech(body, gate.wrap_say(body_say(body)))
            follower = asyncio.get_running_loop().create_task(gate.follow(body))
            await asyncio.sleep(0)
            speech.start("r1")
            speech.feed_text("This is a long first sentence for the body to say. And a second one. ")
            await asyncio.sleep(0.3)
            assert gate.speaking()
            seg = Segmenter(ScriptVad(range(100)), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
            submitted = []
            p = VoicePipeline(seg, gate, lambda uid, c: submitted.append(uid), interrupt=speech.cancel,
                              out=lambda s: None)
            from brain.transport.protocol import now_us
            feed(p, 20, now_us(), ptt=lambda i: i < 12)
            await p.drain()
            stops = list(body.stops)
            await speech.aclose()
            follower.cancel()
            await asyncio.gather(follower, return_exceptions=True)
            return stops, submitted, p.barge_ins, gate.speaking(now_us() + ECHO_TAIL_MS * 1000 + 1)

    stops, submitted, barge_ins, still = run(go())
    assert (False, True) in stops and barge_ins == 1 and submitted == ["t-000001"] and not still


# ---- step 1's measurement: tts-check --listen --------------------------------------------------------------------

class AlwaysSpeech:
    def reset(self):
        pass

    def probability(self, frame):
        return 0.9


def test_the_counter_splits_utterances_into_self_triggered_and_others():
    from brain.voice.segmenter import Trigger, UtteranceEnded

    clock = Clock(10 * S)
    gate = SpeakingGate(clock=clock)
    gate.note_sent("s1", "x" * 10, t_us=10 * S)
    gate.note_playback(finished("s1", 11 * S))
    c = SelfTriggerCounter(gate)

    def ended(uid, start, kept=True):
        return UtteranceEnded(uid, "end_silence", kept, False, Trigger.VAD, start, start + S // 2, None, None, 500, 400, 0,
                              None)

    for ev in (ended("a", 10 * S + S // 2), ended("b", 20 * S), ended("c", 30 * S, kept=False)):
        c.on_event(ev)
    assert (c.during_speech, c.outside_speech, c.too_short) == (1, 1, 1)
    assert "1 overlapped the body's own speech" in c.lines()[0]


def test_tts_check_listen_counts_self_triggers_on_the_sim_body():
    from brain.voice.ttscheck import run_tts_check

    async def go():
        async with SimBody(speech_chars_per_s=CANCEL_CPS) as body:
            seg = Segmenter(AlwaysSpeech(), Settings(mode=Mode.HANDS_FREE), id_prefix="self")
            lines = []
            report = await run_tts_check(body, tries=1, out=lines.append, segmenter=seg, **QUICK_CHECK)
            return report, lines

    report, lines = run(go())
    assert report.listened is not None and report.listened.started >= 1
    assert report.listened.during_speech >= 1  # the sim's microphone "hears" all the while the body talks
    assert any("overlapped the body's own speech" in line for line in report.lines())


def test_tts_check_listen_on_a_body_without_a_microphone_is_refused_before_anything_is_said(tmp_path, monkeypatch, capsys):
    import dataclasses

    import brain.body
    import brain.voice.vad
    from brain.__main__ import tts_check
    from brain.body.types import Capability
    from brain.config import load_config

    cfg = load_config()
    cfg = dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))
    bodies = []
    real = brain.body.create_body

    def create(*a, **k):
        b = real(*a, capabilities=[c for c in Capability if c is not Capability.AUDIO_IN], **k)
        bodies.append(b)
        return b

    monkeypatch.setattr(brain.voice.vad, "SileroVad", AlwaysSpeech)
    monkeypatch.setattr(brain.body, "create_body", create)
    args = argparse.Namespace(body="sim", tries=0, wait=1.0, listen=True)
    assert tts_check(args, cfg) == 1
    assert "--listen needs a body with a microphone" in capsys.readouterr().out
    assert bodies[0].spoken == []
