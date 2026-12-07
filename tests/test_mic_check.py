"""Card P2-02: the mic-check listening check (brain/voice/miccheck.py), against SimBody and made-up chunks.
No phone, no audio device, no speech model; it must write no file."""

import argparse
import asyncio
import struct

import pytest

from brain.__main__ import mic_check
from brain.body.sim import SimBody
from brain.body.types import AudioChunk
from brain.limits import MIC_CHECK_MAX_S, MIC_CHECK_SILENT_PEAK, UTTERANCE_MAX_BYTES, UTTERANCE_MAX_S
from brain.voice.miccheck import LiveDecoder, MicReport, listen


def chunk(seq, *, stream_id=1, samples=(1000, -2000) * 640, ptt=False):
    return AudioChunk(stream_id, seq, 16000, 1, struct.pack(f"<{len(samples)}h", *samples), ptt=ptt)


def report_of(chunks):
    report = MicReport()
    for c in chunks:
        report.add(c)
    return report


def test_gaps_in_seq_are_counted_as_lost_within_each_stream():
    r = report_of([chunk(0), chunk(1), chunk(4), chunk(0, stream_id=2), chunk(2, stream_id=2)])
    assert (r.chunks, r.lost, r.streams, r.out_of_order) == (5, 3, 2, 0)
    assert r.expected == 8 and r.lost_pct == pytest.approx(37.5)


def test_a_stream_that_does_not_start_at_zero_counts_the_missing_start():
    assert report_of([chunk(3)]).lost == 3


def test_repeats_and_backward_steps_are_out_of_order_not_lost():
    r = report_of([chunk(0), chunk(1), chunk(1), chunk(0), chunk(2)])
    assert (r.lost, r.out_of_order) == (0, 2)


def test_level_and_push_to_talk_are_measured():
    r = report_of([chunk(0, ptt=True), chunk(1)])
    assert r.peak == 2000 and r.rms == pytest.approx((2_500_000) ** 0.5) and r.ptt_chunks == 1
    assert r.audio_s == pytest.approx(0.16) and r.formats == {(16000, 1)} and not r.silent
    assert any("peak -24.3 dBFS" in line for line in r.lines())


def test_only_zeros_is_called_silence_and_nothing_at_all_is_called_no_audio():
    quiet = report_of([chunk(0, samples=(0, MIC_CHECK_SILENT_PEAK) * 640)])
    assert quiet.silent and any("ONLY SILENCE" in line for line in quiet.lines())
    assert not MicReport().silent and any("NO AUDIO ARRIVED" in line for line in MicReport().lines())


def test_the_full_scale_negative_sample_does_not_overflow_the_peak():
    assert report_of([chunk(0, samples=(-32768, 0))]).peak == 32768


def test_listen_measures_the_sim_microphone_and_keeps_only_what_was_asked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    async def go():
        async with SimBody() as body:
            none_kept = await listen(body, 0.6)
            some_kept = await listen(body, 0.6, keep_bytes=2 * 2560)
            return none_kept, some_kept

    none_kept, some_kept = asyncio.run(asyncio.wait_for(go(), 30))
    assert none_kept.chunks >= 4 and none_kept.lost == 0 and none_kept.kept == []
    assert none_kept.chunks_per_s == pytest.approx(12.5, rel=0.35)
    assert 1 <= len(some_kept.kept) <= 2 and sum(len(c.data) for c in some_kept.kept) <= 2 * 2560
    assert list(tmp_path.iterdir()) == []  # the check writes nothing


@pytest.mark.parametrize("seconds", [0, -1, MIC_CHECK_MAX_S + 1, True, "5", float("nan")])
def test_listen_refuses_a_bad_duration_before_touching_the_microphone(seconds):
    async def go():
        async with SimBody() as body:
            with pytest.raises(ValueError):
                await listen(body, seconds)

    asyncio.run(go())


def test_listen_refuses_to_keep_more_than_one_utterance():
    async def go():
        async with SimBody() as body:
            with pytest.raises(ValueError):
                await listen(body, 1, keep_bytes=UTTERANCE_MAX_BYTES + 1)

    asyncio.run(go())


def test_the_command_refuses_a_transcription_longer_than_one_utterance(capsys):
    args = argparse.Namespace(body="sim", seconds=UTTERANCE_MAX_S + 1.0, wait=0.0, transcribe=True)
    assert mic_check(args, None) == 2  # refused before the config, a body or a model is touched
    assert f"at most {UTTERANCE_MAX_S} seconds" in capsys.readouterr().out


# --- LiveDecoder: each utterance is decoded as it ends, while listening goes on ---

class _Result:
    def __init__(self, uid, text):
        self.duration_s, self.decode_ms, self.empty_reason, self.text = 1.0, 5.0, "", text


class _FakeEngine:
    """Stands in for the speech model: no network, no model. finish() takes `delay` seconds."""

    def __init__(self, delay=0.0):
        self.delay, self.uid, self.fed, self.active, self.max_active, self.done = delay, None, 0, 0, 0, []

    def start(self, uid):
        self.uid, self.fed = uid, 0

    def feed(self, chunk):
        self.fed += 1

    def cancel(self):
        pass

    async def finish(self):
        uid = self.uid
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(self.delay)
        self.active -= 1
        self.done.append((uid, self.fed))
        return _Result(uid, "" if uid.endswith("silent") else f"words of {uid}")


class _FakeStream:
    dropped = 0

    def __init__(self, count, gap):
        self._it, self._gap = iter(range(count)), gap

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(self._gap)
        try:
            return chunk(next(self._it))
        except StopIteration:
            raise StopAsyncIteration from None

    async def aclose(self):
        pass


class _FakeBody:
    def __init__(self, count, gap):
        self._stream = _FakeStream(count, gap)

    def audio_in_stream(self):
        return self._stream


def test_an_utterance_is_decoded_and_printed_before_the_listen_ends_and_no_chunk_is_lost():
    lines, engine = [], _FakeEngine(delay=0.3)  # a decode much slower than the 0.02 s chunk gap
    decoder = LiveDecoder(engine, out=lines.append)
    seen, printed_at_chunk = [], {}

    def on_chunk(c):
        seen.append(c)
        if c.seq == 2:
            decoder.submit("mic-1", [c])
        if c.seq == 29:
            printed_at_chunk["lines"] = list(lines)

    async def go():
        report = await listen(_FakeBody(40, 0.02), 5, on_chunk=on_chunk)
        return report, await decoder.drain()

    report, ok = asyncio.run(asyncio.wait_for(go(), 30))
    assert ok and report.chunks == 40 and report.lost == 0 and len(seen) == 40  # intake never stalled
    assert any("mic-1: heard: words of mic-1" in line for line in printed_at_chunk["lines"])  # before the end
    assert any("ms from release to text" in line for line in lines)


def test_utterances_are_decoded_one_at_a_time_in_order_and_drain_waits_for_the_last():
    lines, engine = [], _FakeEngine(delay=0.05)
    decoder = LiveDecoder(engine, out=lines.append)

    async def go():
        for uid in ("a", "b", "c-silent"):
            decoder.submit(uid, [chunk(0), chunk(1)])
        assert engine.done == []  # nothing decoded yet; the caller was not blocked
        return await decoder.drain()

    assert asyncio.run(asyncio.wait_for(go(), 30))
    assert engine.done == [("a", 2), ("b", 2), ("c-silent", 2)] and engine.max_active == 1
    assert decoder.decoded == 3 and "c-silent: heard: (no words)" in lines


def test_a_failing_engine_is_reported_for_each_utterance_and_drain_says_false():
    from brain.voice.stt import SttUnavailable

    class Broken(_FakeEngine):
        async def finish(self):
            raise SttUnavailable("no model")

    lines = []
    decoder = LiveDecoder(Broken(), out=lines.append)

    async def go():
        decoder.submit("a", [chunk(0)])
        decoder.submit("b", [chunk(1)])
        return await decoder.drain()

    assert asyncio.run(asyncio.wait_for(go(), 30)) is False
    assert len([line for line in lines if "could not run" in line]) == 2  # each utterance: one retry, then given up


def test_drain_with_nothing_submitted_is_fine():
    assert asyncio.run(LiveDecoder(_FakeEngine(), out=lambda s: None).drain()) is True


# --- --echo: the body says back what each decode heard ---

def test_echo_without_segment_and_transcribe_is_refused(capsys):
    for kw in ({"segment": None, "transcribe": True}, {"segment": "push-to-talk", "transcribe": False},
               {"segment": None, "transcribe": False}):
        args = argparse.Namespace(body="sim", seconds=5.0, wait=0.0, echo=True, **kw)
        assert mic_check(args, None) == 2  # refused before the config, a body or a model is touched
        assert "--echo needs --segment and --transcribe" in capsys.readouterr().out


def test_echo_speaks_what_was_heard_or_nothing_after_each_decode():
    from brain.voice.miccheck import make_echo

    async def go():
        async with SimBody() as body:
            decoder = LiveDecoder(_FakeEngine(), out=lambda s: None, on_text=make_echo(body))
            for uid in ("mic-000001", "mic-000002-silent"):
                decoder.submit(uid, [chunk(0)])
            ok = await decoder.drain()
            return ok, list(body.spoken)

    ok, spoken = asyncio.run(asyncio.wait_for(go(), 30))
    assert ok
    assert spoken == [("echo-mic-000001", "I heard: words of mic-000001", True),
                      ("echo-mic-000002-silent", "I heard nothing.", True)]


def test_echo_line_is_cut_to_the_limit_and_has_no_control_characters():
    from brain.limits import ECHO_SPEAK_MAX_CHARS
    from brain.voice.miccheck import echo_line

    assert echo_line("a\nb\x00c") == "I heard: a b c"
    assert echo_line(" \n ") == "I heard nothing."
    assert len(echo_line("x" * 5000)) == ECHO_SPEAK_MAX_CHARS


def test_a_failing_echo_is_reported_and_listening_and_decoding_go_on():
    spoken, lines = [], []

    async def flaky(uid, text):
        if uid == "a":
            raise RuntimeError("body gone")
        spoken.append((uid, text))

    async def go():
        decoder = LiveDecoder(_FakeEngine(), out=lines.append, on_text=flaky)
        for uid in ("a", "b"):
            decoder.submit(uid, [chunk(0)])
        return await decoder.drain(), decoder.decoded

    ok, decoded = asyncio.run(asyncio.wait_for(go(), 30))
    assert ok and decoded == 2 and spoken == [("b", "words of b")]
    assert len([line for line in lines if "echo failed" in line]) == 1


# --- audit fixes (6 Dec): the stall guard in the live path, a worker that survives, the end-of-listen utterance ---

class _AlwaysSpeech:
    def reset(self):
        pass

    def probability(self, frame):
        return 0.9


class _BurstThenQuiet:
    """A body whose microphone sends `chunks` then nothing more until the listen ends (the link stalls)."""

    def __init__(self, chunks):
        self._stream = _ScriptedStream(chunks)

    def audio_in_stream(self):
        return self._stream


class _ScriptedStream:
    dropped = 0

    def __init__(self, chunks):
        self._chunks = list(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._chunks:
            await asyncio.sleep(0)
            return self._chunks.pop(0)
        await asyncio.sleep(3600)  # silence: no chunk, no end

    async def aclose(self):
        pass


def test_the_live_listen_ends_an_utterance_left_open_when_the_audio_stops():
    from brain.limits import SEGMENT_STALL_S
    from brain.voice.segmenter import EndReason, Segmenter, UtteranceEnded

    import inspect

    # Held for 10 chunks, released, then the audio stops before the 250 ms tail is in: only a stall can end it.
    script = [chunk(i, ptt=True) for i in range(10)] + [chunk(10)]
    seg = Segmenter(_AlwaysSpeech())
    events, ended_at = [], {}

    def on_idle():
        for ev in seg.stall():
            events.append(ev)
            ended_at.setdefault("t", asyncio.get_running_loop().time())

    async def go():
        t0 = asyncio.get_running_loop().time()
        report = await listen(_BurstThenQuiet(script), 2.0, on_chunk=lambda c: events.extend(seg.push(c)),
                              on_idle=on_idle, idle_s=0.1)
        return t0, report

    t0, report = asyncio.run(asyncio.wait_for(go(), 30))
    (end,) = [e for e in events if isinstance(e, UtteranceEnded)]
    assert end.reason is EndReason.STALLED and end.kept and report.chunks == 11
    assert ended_at["t"] - t0 < 1.0  # ended by the stall, long before the listen's 2 s were up
    assert inspect.signature(listen).parameters["idle_s"].default == SEGMENT_STALL_S


def test_without_on_idle_the_listen_waits_the_whole_time_for_a_chunk():
    async def go():
        return await listen(_BurstThenQuiet([chunk(0)]), 0.3)

    assert asyncio.run(asyncio.wait_for(go(), 30)).chunks == 1


def test_a_cancelled_decode_does_not_kill_the_worker_and_drain_does_not_raise():
    from brain.voice.stt import SttCancelled

    class CancelsFirst(_FakeEngine):
        n = 0

        async def finish(self):
            CancelsFirst.n += 1
            if CancelsFirst.n == 1:
                raise SttCancelled("cancelled from outside")
            return await super().finish()

    lines = []
    decoder = LiveDecoder(CancelsFirst(), out=lines.append)

    async def go():
        decoder.submit("a", [chunk(0)])
        await asyncio.sleep(0.05)
        decoder.submit("b", [chunk(1)])  # before the fix: queued to a dead worker, never decoded
        return await decoder.drain()

    assert asyncio.run(asyncio.wait_for(go(), 30)) is False  # a failure is reported, not raised
    assert decoder.decoded == 1 and "b: heard: words of b" in lines
    assert any(line.startswith("a: speech to text could not run: SttCancelled") for line in lines)


def test_a_worker_that_died_is_replaced_on_the_next_submit():
    lines = []
    decoder = LiveDecoder(_FakeEngine(), out=lines.append)

    async def go():
        async def boom():
            raise RuntimeError("worker bug")

        dead = asyncio.get_running_loop().create_task(boom())
        await asyncio.sleep(0)
        decoder._worker = dead
        decoder.submit("a", [chunk(0)])
        return await decoder.drain()

    assert asyncio.run(asyncio.wait_for(go(), 30)) is False
    assert decoder.decoded == 1 and any("worker had stopped (RuntimeError)" in line for line in lines)


# --- the command end to end: sim body, fake VAD, fake speech engine; no network, no model ---

class _HalfVad:
    """Speech for frames 0 to 29, silence for 30 to 59, then speech to the end: one utterance ends by silence
    while listening, the second is still open when the listen ends."""

    def __init__(self):
        self.n = 0

    def reset(self):
        pass

    def probability(self, frame):
        self.n += 1
        return 0.05 if 30 < self.n <= 60 else 0.9


def _mic_engine(loaded=True):
    from tests.fakes.stt import FakeSttEngine

    class MicEngine(FakeSttEngine):
        def __init__(self, cfg, hints=()):
            super().__init__("hello there", latency_s=0.3)  # still decoding when the listen ends
            self.config, self.hints, self.device_used = cfg, tuple(hints), "fake"
            self.loaded = loaded

        async def warm_async(self):
            return 1.0 if loaded else None

    return MicEngine


def _sim_config(tmp_path):
    import dataclasses

    from brain.config import load_config

    cfg = load_config()
    return dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))


def test_mic_check_segment_transcribe_echo_end_to_end_on_the_sim_body(tmp_path, monkeypatch, capsys):
    import brain.body
    import brain.voice.stt
    import brain.voice.vad

    bodies = []
    real_create = brain.body.create_body

    def create(*a, **k):
        body = real_create(*a, **k)
        speak = body.speak_text

        async def speak_while_open(*sa, **sk):  # a real link refuses speech once closed; the sim must too, here
            if not body._running:
                raise RuntimeError("the body is closed")
            await speak(*sa, **sk)

        body.speak_text = speak_while_open
        bodies.append(body)
        return body

    monkeypatch.setattr(brain.voice.vad, "SileroVad", _HalfVad)
    monkeypatch.setattr(brain.voice.stt, "LocalWhisperEngine", _mic_engine())
    monkeypatch.setattr(brain.body, "create_body", create)
    args = argparse.Namespace(body="sim", seconds=3.5, wait=5.0, transcribe=True, segment="hands-free", echo=True)
    assert mic_check(args, _sim_config(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "mic-000001 ended: end_silence, kept" in out
    assert "mic-000002 ended: stream_end, kept" in out  # ended by the listen's end
    # The second utterance began while the first echo was (by estimate: the sim reports no playback) still being
    # said, so the half-duplex gate (card P2-07) dropped it before speech to text: hands-free hears itself otherwise.
    assert "mic-000002 dropped: the body was speaking (half-duplex)" in out
    assert "mic-000002: heard" not in out and "mic-check: ok" in out
    assert "echo handling: 1 hands-free utterance(s) dropped while the body spoke" in out
    assert [s for s in bodies[0].spoken] == [("echo-mic-000001", "I heard: hello there", True)]


def test_mic_check_refuses_to_listen_when_the_speech_model_cannot_be_loaded(tmp_path, monkeypatch, capsys):
    import brain.voice.stt
    import brain.voice.vad

    monkeypatch.setattr(brain.voice.vad, "SileroVad", _HalfVad)
    monkeypatch.setattr(brain.voice.stt, "LocalWhisperEngine", _mic_engine(loaded=False))
    args = argparse.Namespace(body="sim", seconds=3.0, wait=5.0, transcribe=True, segment="push-to-talk", echo=False)
    assert mic_check(args, _sim_config(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "could not be loaded" in out and "listening for" not in out
