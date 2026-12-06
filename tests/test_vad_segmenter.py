"""Card P2-03: the utterance segmenter (brain/voice/segmenter.py) with a FAKE voice-activity model.

No model, no audio device, no network. The fake calls a frame speech when its samples are loud, so a script of
loud and quiet 80 ms chunks stands in for the plan's recorded files (none may be recorded yet: DEC-023).
"""

from __future__ import annotations

import asyncio
import inspect
import struct

import pytest

from brain import obs
from brain.body.streams import Subscription
from brain.body.types import AudioChunk
from brain.limits import (PTT_TAIL_MS, SEGMENT_GAP_MAX_MS, SEGMENT_NOMINAL_CHUNK_MS, SEGMENT_SEQ_RESTART_CHUNKS,
                          SEGMENT_STALL_S, UTTERANCE_MAX_BYTES, UTTERANCE_MAX_S, UTTERANCE_MIN_MS,
                          VAD_END_SILENCE_MS, VAD_END_THRESHOLD, VAD_PRE_ROLL_MS, VAD_START_THRESHOLD)
from brain.voice.segmenter import (FRAME_US, EndReason, Mode, Segmenter, Settings, SpeechStarted, State, Trigger,
                                   UtteranceEnded, segment_chunks, segment_stream)
from brain.voice.vad import FRAME_BYTES

CHUNK_SAMPLES = 1280  # 80 ms at 16 kHz, as the phone sends
CHUNK_US = 80_000
T0 = 5_000_000  # brain clock of the first chunk
B0 = 81_321_080_000  # body clock of the first chunk


class FakeVad:
    """Speech when the frame's first sample is loud. Counts calls and resets."""

    def __init__(self) -> None:
        self.calls = 0
        self.resets = 0

    def reset(self) -> None:
        self.resets += 1

    def probability(self, frame: bytes) -> float:
        assert len(frame) == FRAME_BYTES
        self.calls += 1
        return 0.9 if abs(struct.unpack_from("<h", frame)[0]) >= 1000 else 0.05


class Script:
    """Builds chunks: `speech(ms)` and `quiet(ms)` in 80 ms steps, with the button level `ptt`."""

    def __init__(self, stream_id: int = 1) -> None:
        self.chunks: list[AudioChunk] = []
        self.stream_id = stream_id
        self.seq = 0
        self.t = T0
        self.tb = B0

    def _add(self, ms: int, level: int, ptt: bool) -> Script:
        for _ in range(-(-ms // 80)):  # whole 80 ms chunks, rounded up
            data = struct.pack(f"<{CHUNK_SAMPLES}h", *([level, -level] * (CHUNK_SAMPLES // 2)))
            self.chunks.append(AudioChunk(self.stream_id, self.seq, 16000, 1, data, self.t, self.tb, ptt=ptt))
            self.seq += 1
            self.t += CHUNK_US
            self.tb += CHUNK_US
        return self

    def speech(self, ms: int, *, ptt: bool = False) -> Script:
        return self._add(ms, 5000, ptt)

    def quiet(self, ms: int, *, ptt: bool = False) -> Script:
        return self._add(ms, 0, ptt)


def run(chunks: list[AudioChunk], mode: Mode = Mode.PUSH_TO_TALK, **kw: object) -> list[SpeechStarted | UtteranceEnded]:
    return segment_chunks(chunks, FakeVad(), Settings(mode=mode, **kw))  # type: ignore[arg-type]


def ended(events: list[SpeechStarted | UtteranceEnded]) -> list[UtteranceEnded]:
    return [e for e in events if isinstance(e, UtteranceEnded)]


# ---- push-to-talk: the button owns the utterance ---------------------------------------------------------------


def test_press_starts_and_release_ends_at_once_with_exact_times_and_the_pre_roll():
    s = Script().quiet(800).speech(1200, ptt=True).quiet(400)
    events = run(s.chunks)
    assert [type(e) for e in events] == [SpeechStarted, UtteranceEnded]
    start, end = events
    assert isinstance(start, SpeechStarted) and isinstance(end, UtteranceEnded)
    assert start.trigger is Trigger.PUSH_TO_TALK and end.reason is EndReason.RELEASED and end.kept
    pre_roll_frames = -(-VAD_PRE_ROLL_MS * 1000 // FRAME_US)  # 10 frames, 320 ms: at least VAD_PRE_ROLL_MS
    press_us = T0 + 800_000
    assert start.t_us == end.t_start_us == press_us - pre_roll_frames * FRAME_US
    assert end.t_body_start_us == B0 + 800_000 - pre_roll_frames * FRAME_US
    tail_us = PTT_TAIL_MS * 1000  # the release ends it PTT_TAIL_MS after the last held sample
    assert end.t_end_us == press_us + 1_200_000 + tail_us
    assert end.t_body_end_us == B0 + 800_000 + 1_200_000 + tail_us
    assert end.held_ms == 1200 + PTT_TAIL_MS and end.speech_ms > 0
    assert end.audio is not None and len(end.audio.pcm) == (1_200_000 + tail_us + pre_roll_frames * FRAME_US) * 32 // 1000
    assert end.audio.t_us == end.t_start_us


def test_silence_while_the_button_is_held_never_ends_the_utterance():
    s = Script().speech(400, ptt=True).quiet(3040, ptt=True).speech(400, ptt=True).quiet(400)
    (end,) = ended(run(s.chunks, end_silence_ms=VAD_END_SILENCE_MS))
    assert end.reason is EndReason.RELEASED and end.held_ms == 3840 + PTT_TAIL_MS


def test_a_press_shorter_than_the_minimum_is_dropped_without_audio():
    s = Script().quiet(400).speech(240, ptt=True).quiet(400)
    (end,) = ended(run(s.chunks))
    assert 240 < UTTERANCE_MIN_MS and not end.kept and end.audio is None and end.reason is EndReason.RELEASED


def test_push_to_talk_mode_ignores_speech_without_the_button():
    assert run(Script().speech(2000).quiet(1000).chunks) == []


def test_the_30_s_cap_forces_a_cut_and_nothing_follows_until_the_release():
    s = Script().speech((UTTERANCE_MAX_S + 4) * 1000, ptt=True).quiet(400).speech(800, ptt=True).quiet(400)
    events = run(s.chunks)
    first, second = ended(events)
    assert first.forced and first.reason is EndReason.MAX_LENGTH and first.kept
    assert first.audio is not None and len(first.audio.pcm) == UTTERANCE_MAX_BYTES
    assert second.reason is EndReason.RELEASED and not second.forced and second.held_ms == 800 + PTT_TAIL_MS
    assert [e.utterance_id for e in events if isinstance(e, SpeechStarted)] == ["u-000001", "u-000002"]


def test_the_tail_after_the_release_is_included_then_the_utterance_ends():
    # distinct audio: held chunks are loud 5000, the 400 ms after the release is 3000 for 250 ms then 0 is not kept
    s = Script().speech(800, ptt=True)
    s._add(400, 3000, False)
    events = run(s.chunks)
    (end,) = ended(events)
    assert end.reason is EndReason.RELEASED and end.kept
    assert end.held_ms == 800 + PTT_TAIL_MS and end.t_end_us == T0 + 800_000 + PTT_TAIL_MS * 1000
    assert end.audio is not None
    samples = struct.unpack(f"<{len(end.audio.pcm) // 2}h", end.audio.pcm)
    assert abs(samples[-1]) == 3000 and abs(samples[-1 - PTT_TAIL_MS * 16]) == 5000  # the tail is exactly PTT_TAIL_MS


def test_the_tail_does_not_count_towards_the_minimum_length():
    s = Script().speech(240, ptt=True).quiet(800)
    (end,) = ended(run(s.chunks))
    assert not end.kept and end.audio is None


def test_a_press_within_the_tail_ends_the_first_utterance_there_and_starts_a_new_one():
    s = Script().speech(800, ptt=True).quiet(80).speech(800, ptt=True).quiet(800)
    events = run(s.chunks)
    first, second = ended(events)
    assert first.reason is EndReason.RELEASED and first.held_ms == 800 + 80 and first.t_end_us == T0 + 880_000
    assert second.reason is EndReason.RELEASED and second.held_ms == 800 + PTT_TAIL_MS
    assert second.t_start_us >= first.t_end_us - 400_000  # only the pre-roll may overlap; no merge
    assert len([e for e in events if isinstance(e, SpeechStarted)]) == 2


def test_the_stream_ending_during_the_tail_ends_the_utterance_then():
    s = Script().speech(800, ptt=True).quiet(80)
    (end,) = ended(run(s.chunks))  # segment_chunks ends the stream after the last chunk
    assert end.reason is EndReason.STREAM_END and end.kept and end.held_ms == 880


def test_the_cap_still_holds_including_the_tail():
    s = Script().speech(UTTERANCE_MAX_S * 1000 - 80, ptt=True).quiet(800)
    (end,) = ended(run(s.chunks))
    assert end.forced and end.reason is EndReason.MAX_LENGTH
    assert end.audio is not None and len(end.audio.pcm) == UTTERANCE_MAX_BYTES


# ---- hands-free: the VAD starts and ends it ----------------------------------------------------------------------


@pytest.mark.parametrize("script, count", [
    (Script().quiet(400).speech(1200).quiet(1000), 1),  # one sentence
    (Script().speech(800).quiet(240).speech(800).quiet(1000), 1),  # a pause shorter than the end silence: no split
    (Script().speech(800).quiet(800).speech(640).quiet(800).speech(960).quiet(800), 3),  # three sentences
])
def test_three_scripted_recordings_give_the_expected_utterance_count(script, count):
    kept = [e for e in ended(run(script.chunks, Mode.HANDS_FREE)) if e.kept]
    assert len(kept) == count and all(e.reason is EndReason.END_SILENCE for e in kept)


def test_hands_free_ends_after_the_end_silence_and_a_cough_is_ignored():
    (cough,) = ended(run(Script().quiet(400).speech(160).quiet(1000).chunks, Mode.HANDS_FREE))
    assert not cough.kept and cough.audio is None
    (end,) = ended(run(Script().quiet(400).speech(800).quiet(1000).chunks, Mode.HANDS_FREE))
    assert end.kept and end.trigger is Trigger.VAD
    speech_end = T0 + 1_200_000
    assert speech_end + VAD_END_SILENCE_MS * 1000 <= end.t_end_us < speech_end + (VAD_END_SILENCE_MS + 64) * 1000


def test_hands_free_cap_then_no_new_utterance_until_a_silence():
    s = Script().speech((UTTERANCE_MAX_S + 4) * 1000).quiet(1000).speech(800).quiet(1000)
    first, second = ended(run(s.chunks, Mode.HANDS_FREE))
    assert first.forced and second.kept and not second.forced and second.reason is EndReason.END_SILENCE
    assert second.t_start_us >= T0 + (UTTERANCE_MAX_S + 4) * 1_000_000  # no continuation piece of the monologue


def test_a_press_hands_a_hands_free_utterance_to_the_button():
    s = Script().speech(400).quiet(2000, ptt=True).quiet(400)
    (end,) = ended(run(s.chunks, Mode.HANDS_FREE))
    assert end.reason is EndReason.RELEASED and end.trigger is Trigger.PUSH_TO_TALK


def test_thresholds_have_hysteresis():
    assert 0 < VAD_END_THRESHOLD < VAD_START_THRESHOLD <= 1
    with pytest.raises(ValueError):
        Settings(start_threshold=0.3, end_threshold=0.4)


# ---- the outside end-of-turn hook ----------------------------------------------------------------------------------


def test_the_end_of_turn_hook_ends_a_hands_free_utterance_early_but_not_a_held_one():
    seg = Segmenter(FakeVad(), Settings(mode=Mode.HANDS_FREE))
    for c in Script().speech(800).chunks:
        seg.push(c)
    (end,) = seg.end_turn()
    assert isinstance(end, UtteranceEnded) and end.reason is EndReason.END_OF_TURN and end.kept
    assert seg.end_turn() == []

    held = Segmenter(FakeVad())
    for c in Script().speech(800, ptt=True).chunks:
        held.push(c)
    assert held.end_turn() == [] and held.is_open


# ---- nothing is left open ------------------------------------------------------------------------------------------


def test_a_new_stream_ends_the_open_utterance_and_a_still_held_button_starts_another():
    a = Script(stream_id=1).speech(800, ptt=True)
    b = Script(stream_id=2)
    b.t = a.t + 500_000
    b.speech(800, ptt=True).quiet(400)
    first, second = ended(run(a.chunks + b.chunks))
    assert first.reason is EndReason.STREAM_CHANGE and second.reason is EndReason.RELEASED


def test_a_short_gap_is_bridged_and_counted_and_a_long_one_ends_the_utterance():
    s = Script().speech(1600, ptt=True).quiet(400)
    short = s.chunks[:5] + s.chunks[7:]  # 160 ms lost
    (end,) = ended(run(short))
    assert end.reason is EndReason.RELEASED and end.lost_chunks == 2
    lost = SEGMENT_GAP_MAX_MS // 80 + 1
    long_gap = s.chunks[:3] + s.chunks[3 + lost:]
    assert len(s.chunks) > 3 + lost
    first = ended(run(long_gap))[0]
    assert first.reason is EndReason.GAP


def test_repeated_chunks_are_ignored_and_a_bad_format_ends_the_utterance():
    s = Script().speech(800, ptt=True)
    seg = Segmenter(FakeVad())
    for c in s.chunks[:5] + s.chunks[2:4]:
        seg.push(c)
    assert seg.out_of_order == 2 and seg.is_open
    bad = AudioChunk(1, 5, 48000, 1, b"\0\0" * 3840, ptt=True)
    (end,) = seg.push(bad)
    assert isinstance(end, UtteranceEnded) and end.reason is EndReason.BAD_FORMAT and seg.skipped_format == 1


def test_a_restarted_seq_on_the_same_stream_ends_the_utterance_and_is_followed_again():
    # The audit's case: seq 50..59 held, then the body's counter restarts at 0 and the button is released. Before the
    # fix every later chunk was ignored as out of order and the utterance stayed open for ever.
    held = Script().speech(800, ptt=True).chunks
    held = [AudioChunk(c.stream_id, c.seq + 50, 16000, 1, c.data, c.t_us, c.t_body_us, ptt=True) for c in held]
    after = Script().quiet(800).chunks  # seq 0.. again, button up
    seg = Segmenter(FakeVad())
    events = [e for c in held + after for e in seg.push(c)]
    (end,) = ended(events)
    assert end.reason is EndReason.SEQ_RESTART and end.kept and not seg.is_open
    assert seg.out_of_order == SEGMENT_SEQ_RESTART_CHUNKS - 1  # the run before the restart was seen; the rest is taken
    assert seg.chunks == len(held) + len(after) - (SEGMENT_SEQ_RESTART_CHUNKS - 1)
    # A short run of repeats (fewer than the constant) is still only ignored.
    seg2 = Segmenter(FakeVad())
    for c in held + held[-(SEGMENT_SEQ_RESTART_CHUNKS - 1):]:
        seg2.push(c)
    assert seg2.is_open and seg2.out_of_order == SEGMENT_SEQ_RESTART_CHUNKS - 1


def test_a_long_hole_followed_by_an_empty_or_short_chunk_still_ends_the_utterance():
    s = Script().speech(800, ptt=True)
    lost = SEGMENT_GAP_MAX_MS // SEGMENT_NOMINAL_CHUNK_MS + 1  # just over the limit at the nominal length
    for data in (b"", s.chunks[0].data[:64]):  # an empty chunk, and a 32-sample one
        seg = Segmenter(FakeVad())
        for c in s.chunks:
            seg.push(c)
        after = AudioChunk(1, s.chunks[-1].seq + lost + 1, 16000, 1, data, ptt=True)
        (end,) = ended(seg.push(after))
        assert end.reason is EndReason.GAP and seg.lost_chunks == lost


def test_end_of_stream_ends_an_open_utterance():
    seg = Segmenter(FakeVad())
    for c in Script().speech(800, ptt=True).chunks:
        seg.push(c)
    (end,) = seg.end_of_stream()
    assert isinstance(end, UtteranceEnded) and end.reason is EndReason.STREAM_END and not seg.is_open


def test_the_live_driver_ends_a_stalled_utterance_and_matches_the_replay():
    script = Script().quiet(400).speech(800, ptt=True).quiet(80).speech(640, ptt=True)  # the last is left held

    async def live(stall_s: float) -> list[SpeechStarted | UtteranceEnded]:
        stream: Subscription[AudioChunk] = Subscription(1000)
        for c in script.chunks:
            stream.push(c)
        got: list[SpeechStarted | UtteranceEnded] = []
        seg = Segmenter(FakeVad())
        task = asyncio.create_task(segment_stream(stream, seg, got.append, stall_s=stall_s))
        while len(got) < 4:
            await asyncio.sleep(0.01)
        stream._end()
        await task
        return got

    got = asyncio.run(live(0.05))
    assert ended(got)[-1].reason is EndReason.STALLED
    assert inspect.signature(segment_stream).parameters["stall_s"].default == SEGMENT_STALL_S
    replay = run(script.chunks)
    assert [e.to_json() for e in got[:3]] == [e.to_json() for e in replay[:3]]  # live equals replay up to the stall


# ---- determinism, events, state ----------------------------------------------------------------------------------


def test_replaying_the_same_chunks_gives_the_same_utterances():
    s = Script().quiet(400).speech(800).quiet(800).speech(400, ptt=True).quiet(1000).speech(1200).quiet(800)
    a, b = run(s.chunks, Mode.HANDS_FREE), run(s.chunks, Mode.HANDS_FREE)
    assert [e.to_json() for e in a] == [e.to_json() for e in b]
    assert [(e.audio.pcm if e.audio else None) for e in ended(a)] == [(e.audio.pcm if e.audio else None) for e in ended(b)]
    assert len(ended(a)) == 3


def test_speech_started_and_ended_reach_the_event_log():
    got: list[dict[str, object]] = []
    obs.LOG.reset_limits()
    obs.LOG.add_sink(got.append)
    try:
        run(Script().quiet(160).speech(800, ptt=True).quiet(400).chunks)
    finally:
        obs.LOG.remove_sink(got.append)
    kinds = [e["type"] for e in got if str(e["type"]).startswith("speech.")]
    assert kinds == ["speech.started", "speech.ended"]
    fields = got[[e["type"] for e in got].index("speech.ended")]["f"]
    assert isinstance(fields, dict) and fields["utterance_id"] == "u-000001" and fields["reason"] == "released"


def test_the_states_follow_the_plan():
    seg = Segmenter(FakeVad(), Settings(mode=Mode.HANDS_FREE))
    seen = []
    for c in Script().quiet(160).speech(400).quiet(1000).chunks:
        seg.push(c)
        seen.append(seg.state)
    assert seen[0] is State.SILENCE and State.SPEECH in seen and State.TRAILING_SILENCE in seen
    assert State.UTTERANCE_ENDED in seen or seen[-1] is State.SILENCE


def test_utterance_audio_splits_into_chunks_the_stt_engine_accepts():
    (end,) = ended(run(Script().speech(2000, ptt=True).quiet(80).chunks))
    assert end.audio is not None
    parts = end.audio.chunks()
    assert b"".join(p.data for p in parts) == end.audio.pcm and parts[0].t_us == end.t_start_us
    from brain.voice.stt import check_chunk
    for p in parts:
        check_chunk(p)


def test_settings_are_range_checked():
    for bad in ({"max_s": UTTERANCE_MAX_S + 1}, {"start_threshold": 1.5}, {"end_silence_ms": 0}, {"min_ms": -1},
                {"pre_roll_ms": True}):
        with pytest.raises(ValueError):
            Settings(**bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Segmenter(FakeVad(), id_prefix="bad/prefix")


def test_without_pre_roll_the_start_is_the_first_speech_frame_or_the_press():
    (start, end) = run(Script().speech(800).quiet(1000).chunks, Mode.HANDS_FREE, pre_roll_ms=0)
    assert isinstance(start, SpeechStarted) and isinstance(end, UtteranceEnded)
    assert start.t_us == end.t_start_us == T0 and end.audio is not None and end.audio.t_us == T0
    (start, end) = run(Script().quiet(240).speech(800, ptt=True).quiet(80).chunks, pre_roll_ms=0)
    assert isinstance(end, UtteranceEnded) and end.t_start_us == T0 + 240_000 - 16_000  # the partial frame before the press
    assert end.audio is not None and len(end.audio.pcm) == (end.t_end_us - end.t_start_us) * 32 // 1000
