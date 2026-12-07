"""The body ends microphone capture by itself (`mic_state` with cause "ended", protocol/v0.md section 4.7): the brain
ends the open microphone streams, withdraws its request (stop_audio_in), logs `body.mic_ended`, a segmenter closes the
open utterance, and mic-check says so. On the link body (a scripted test body on loopback) and the sim body."""

import argparse
import asyncio

from brain.body.sim import SimBody
from brain.voice.miccheck import listen
from brain.voice.segmenter import EndReason, Mode, Segmenter, Settings, UtteranceEnded, segment_stream
from tests.test_link_body_audio import run, take, until, with_mic
from tests.test_tts import Events


async def ended(client, *, stream_id=1):
    await client.link.send("event", {"name": "mic_state", "data": {
        "capturing": False, "muted": False, "requested": True, "stream_id": stream_id, "echo_canceller": None,
        "noise_suppressor": None, "cause": "ended"}})


class AlwaysSpeech:
    def reset(self):
        pass

    def probability(self, frame):
        return 0.9


def test_link_body_ends_the_open_streams_withdraws_the_request_and_logs_it():
    async def go(body, client):
        with Events() as ev:
            first, second = body.audio_in_stream(), body.audio_in_stream()
            await client.seen("start_audio_in")
            await client.chunk(0, ptt=True)
            await ended(client)
            assert [c.seq for c in await take(first, 1)] == [0]  # what was queued is still delivered
            for s in (first, second):
                async def drained(s=s):
                    return [c async for c in s]
                assert len(await asyncio.wait_for(drained(), 5)) <= 1  # then the stream ends
            await client.seen("start_audio_in", "stop_audio_in")  # the brain withdraws its request
            await until(lambda: bool(ev.of("body.mic_ended")))
            assert ev.of("body.mic_ended")[0]["f"]["streams_ended"] == 2
            # A new listener asks for the microphone again.
            third = body.audio_in_stream()
            await client.seen("start_audio_in", "stop_audio_in", "start_audio_in")
            await third.aclose()

    run(with_mic(go))


def test_a_listener_that_reopens_at_once_after_an_end_gets_the_microphone_again():
    """Audit P2-07 finding 1: a consumer that reopens in the same step as its stream's end (before the mic loop has
    run) must still cause stop_audio_in then start_audio_in, and its new stream must get audio."""
    async def go(body, client):
        first = body.audio_in_stream()
        await client.seen("start_audio_in")
        await client.chunk(0)
        await ended(client)
        async for _ in first:
            pass
        second = body.audio_in_stream()  # same step as the end: no await in between
        await client.seen("start_audio_in", "stop_audio_in", "start_audio_in")
        await client.chunk(0, stream_id=2)
        assert [c.stream_id for c in await take(second, 1)] == [2]
        await second.aclose()

    run(with_mic(go))


def test_a_reopen_before_the_ended_event_is_handled_still_restarts():
    """The same, with the reopen made synchronously right after the brain handled the end (fully deterministic)."""
    async def go(body, client):
        first = body.audio_in_stream()
        await client.seen("start_audio_in")
        await until(lambda: body._mic_on is body._link)  # the ack is in
        body._mic_ended({"stream_id": 1, "cause": "ended", "capturing": False})
        second = body.audio_in_stream()  # first has ended; nothing awaited since
        assert [c async for c in first] == []
        await client.seen("start_audio_in", "stop_audio_in", "start_audio_in")
        await second.aclose()
        await client.seen("stop_audio_in")
        assert client.commands_seen == ["start_audio_in", "stop_audio_in", "start_audio_in", "stop_audio_in"]

    run(with_mic(go))


def test_link_body_ignores_ended_when_its_microphone_is_not_on():
    async def go(body, client):
        await ended(client)  # nothing is listening: nothing to end, nothing to send
        await asyncio.sleep(0.2)
        assert client.commands_seen == []
        stream = body.audio_in_stream()
        await client.seen("start_audio_in")
        await client.mic_state(muted=True)  # a mute is not an end: the stream stays open
        await client.chunk(0)
        assert [c.seq for c in await take(stream, 1)] == [0]
        await stream.aclose()

    run(with_mic(go))


def test_a_segmenter_on_the_link_closes_the_open_utterance_when_capture_ends():
    async def go(body, client):
        stream = body.audio_in_stream()
        await client.seen("start_audio_in")
        seg = Segmenter(AlwaysSpeech(), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="t")
        events = []
        task = asyncio.get_running_loop().create_task(segment_stream(stream, seg, events.append))
        for i in range(8):
            await client.chunk(i, ptt=True)  # the button is held: only a release (or an end) ends it
        await until(lambda: seg.is_open)
        await ended(client)
        await asyncio.wait_for(task, 5)
        return events

    events = run(with_mic(go))
    (end,) = [e for e in events if isinstance(e, UtteranceEnded)]
    assert end.reason is EndReason.STREAM_END and end.kept


def test_sim_body_end_capture_ends_streams_and_reports_mic_state():
    async def go():
        async with SimBody() as body:
            events = body.events()
            mic = body.audio_in_stream()
            first = await asyncio.wait_for(anext(mic), 5)
            assert body.end_capture() == 1
            rest = [c async for c in mic]  # ends (after anything already queued)
            ev = await asyncio.wait_for(anext(events), 5)
            await events.aclose()
            again = body.audio_in_stream()  # a new stream works
            more = await asyncio.wait_for(anext(again), 5)
            await again.aclose()
            return first, rest, ev, more, body.end_capture()

    first, rest, ev, more, second_end = run(go())
    assert first.seq == 0 and len(rest) <= 2
    assert ev.name == "mic_state" and ev.data["cause"] == "ended" and ev.data["capturing"] is False
    assert more.seq == 0 and second_end == 0  # nothing open the second time


def test_listen_reports_an_early_end_and_mic_check_calls_it_a_problem(tmp_path, monkeypatch, capsys):
    async def go():
        async with SimBody() as body:
            loop = asyncio.get_running_loop()
            loop.call_later(0.5, body.end_capture)
            return await listen(body, 5.0)

    report = run(go())
    assert report.ended_early and report.seconds < 2.0 and report.chunks > 0
    assert any("THE BODY ENDED CAPTURE BY ITSELF" in line for line in report.lines())

    import brain.body
    import brain.voice.vad
    from brain.__main__ import mic_check
    from tests.test_mic_check import _sim_config

    real = brain.body.create_body

    def create(*a, **k):
        body = real(*a, **k)
        start = body.start

        async def start_then_end():
            await start()
            asyncio.get_running_loop().call_later(0.5, body.end_capture)
        body.start = start_then_end
        return body

    monkeypatch.setattr(brain.voice.vad, "SileroVad", AlwaysSpeech)
    monkeypatch.setattr(brain.body, "create_body", create)
    args = argparse.Namespace(body="sim", seconds=5.0, wait=1.0, transcribe=False, segment="push-to-talk", echo=False)
    assert mic_check(args, _sim_config(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "THE BODY ENDED CAPTURE BY ITSELF" in out and "mic-check: PROBLEM" in out
