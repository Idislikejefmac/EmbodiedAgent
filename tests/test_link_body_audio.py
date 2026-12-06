"""Card P2-02, brain side: microphone audio over the link (LinkBody.audio_in_stream), with a scripted test
body playing the phone on loopback. No real phone, no audio device and no file: chunks are made here."""

import asyncio
import logging
from contextlib import aclosing

import pytest

from brain.body import Capability, NotYetImplemented
from brain.body import link as link_module
from brain.body.phone import PhoneBody
from brain.body.types import AudioChunk
from brain.limits import (AUDIO_IN_MAX_CHUNK_BYTES, AUDIO_IN_START_RETRY_MAX_S, AUDIO_IN_START_RETRY_S,
                          AUDIO_IN_UNWANTED_CLOSE_AFTER, AUDIO_IN_UNWANTED_STOP_AFTER, AUDIO_QUEUE)
from brain.transport import protocol as p
from brain.transport.client import TestBodyClient

TOKEN = bytes(range(32))
MIC = {"capabilities": ("event", "echo", "audio_in"), "commands": ("get_status", "start_audio_in", "stop_audio_in")}
CHUNK = bytes(2560)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


class MicBody(TestBodyClient):
    """A test body with a microphone: it records the commands and answers them as `refuse` says."""

    def __init__(self, url, *, stream_id=1, **kw):
        super().__init__(url, token=TOKEN, heartbeat_s=0.1, liveness_s=3.0, **{**MIC, **kw})
        self.commands_seen = []
        self.times = []  # loop time of each command, in step with commands_seen
        self.refuse = {}  # command name -> error code to answer with
        self.changed = asyncio.Event()
        self.stream_id = stream_id  # what the next accepted start_audio_in acknowledges, as the phone does

    async def _command(self, r):
        name = r.msg["payload"]["name"]
        self.commands_seen.append(name)
        self.times.append(asyncio.get_running_loop().time())
        self.changed.set()
        if name in self.refuse:
            await self.link.refuse(p.ProtocolError(self.refuse[name], "scripted", reply_to=r.msg["id"]), peer_fault=False)
        elif name == "start_audio_in":
            await self.link.send("ack", {"status": "ok", "result": {"stream_id": self.stream_id}}, reply_to=r.msg["id"])
        else:
            await self.link.send("ack", {"status": "ok", "result": {}}, reply_to=r.msg["id"])

    async def mic_state(self, *, muted):
        await self.link.send("event", {"name": "mic_state", "data": {
            "capturing": False, "muted": muted, "requested": False, "stream_id": self.stream_id,
            "echo_canceller": None, "noise_suppressor": None, "cause": "muted" if muted else "unmuted"}})

    async def seen(self, *names, timeout=5.0):
        async def wait():
            while self.commands_seen[-len(names):] != list(names):
                self.changed.clear()
                await self.changed.wait()
        await asyncio.wait_for(wait(), timeout)

    async def chunk(self, seq, *, stream_id=1, data=CHUNK, check=True, **extra):
        await self.link.send("audio_in", {"stream_id": stream_id, "seq": seq, "encoding": "pcm_s16le",
                                          "sample_rate": 16000, "channels": 1, "byte_length": len(data), **extra},
                             data=data, check=check)


async def with_mic(fn, **client_kw):
    body = PhoneBody(token=TOKEN, port=0, phone_link=False, heartbeat_s=0.1, liveness_s=3.0, status_timeout_s=0.4)
    await body.start()
    try:
        async with MicBody(f"ws://127.0.0.1:{body.port}/", **client_kw) as client:
            assert await body.wait_connected(5.0)
            return await fn(body, client)
    finally:
        await body.close()


async def until(cond, timeout=5.0):
    async def wait():
        while not cond():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), timeout)


async def take(stream, n, timeout=5.0):
    return [await asyncio.wait_for(anext(stream), timeout) for _ in range(n)]


def test_the_microphone_is_offered_only_when_the_body_offers_it_and_both_commands():
    async def offered(body, client):
        return body.capabilities

    assert Capability.AUDIO_IN in run(with_mic(offered))
    assert Capability.AUDIO_IN not in run(with_mic(offered, capabilities=("event", "echo")))
    assert Capability.AUDIO_IN not in run(with_mic(offered, commands=("get_status", "start_audio_in")))

    async def refused(body, client):
        with pytest.raises(NotYetImplemented, match="P2-02"):
            body.audio_in_stream()
        assert client.commands_seen == []

    run(with_mic(refused, capabilities=("event", "echo")))


def test_opening_a_stream_starts_the_microphone_and_closing_the_last_one_stops_it():
    async def go(body, client):
        assert client.commands_seen == []  # nothing is asked of the microphone until somebody listens
        first = body.audio_in_stream()
        await client.seen("start_audio_in")
        second = body.audio_in_stream()
        await client.chunk(0)
        assert [c.seq for c in await take(first, 1)] == [0] and [c.seq for c in await take(second, 1)] == [0]
        await first.aclose()
        await client.chunk(1)
        assert (await take(second, 1))[0].seq == 1
        assert client.commands_seen == ["start_audio_in"]  # one listener is left: the microphone stays on
        await second.aclose()
        await client.seen("start_audio_in", "stop_audio_in")

    run(with_mic(go))


def test_a_chunk_arrives_as_the_body_sent_it_with_brain_and_body_times():
    async def go(body, client):
        data = bytes(range(256)) * 10
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            await client.chunk(0, stream_id=7, data=data, ptt=True)
            await client.chunk(1, stream_id=7, data=data)
            await client.chunk(2, stream_id=7, data=data, ptt="yes", check=False)  # not a boolean: refused by the schema, never delivered
            await client.chunk(3, stream_id=7, data=data, ptt=False)
            a, b, c = await take(stream, 3)
        assert isinstance(a, AudioChunk) and a.data == data and (a.stream_id, a.seq) == (7, 0)
        assert (a.sample_rate_hz, a.channels, a.encoding) == (16000, 1, "pcm_s16le")
        assert a.ptt is True and b.ptt is False and (c.seq, c.ptt) == (3, False)
        assert a.t_body_us is not None and 0 < a.t_us <= p.now_us()

    run(with_mic(go))


def test_lost_chunks_show_as_a_gap_in_seq_and_a_new_stream_starts_again():
    async def go(body, client):
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            for seq in (0, 1, 5):
                await client.chunk(seq)
            await client.chunk(0, stream_id=2)  # for example after an unmute: not a loss
            got = await take(stream, 4)
        assert [(c.stream_id, c.seq) for c in got] == [(1, 0), (1, 1), (1, 5), (2, 0)]

    run(with_mic(go))


def test_a_chunk_that_is_not_whole_samples_is_dropped_and_the_stream_goes_on():
    async def go(body, client):
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            await client.chunk(0, data=bytes(2559))
            await client.chunk(1)
            assert (await take(stream, 1))[0].seq == 1

    run(with_mic(go))


def test_a_chunk_over_the_size_cap_never_reaches_the_stream():
    async def go(body, client):
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            await client.chunk(0, data=bytes(AUDIO_IN_MAX_CHUNK_BYTES + 2))
            await client.chunk(1)
            assert (await take(stream, 1))[0].seq == 1

    run(with_mic(go))


def test_a_slow_listener_loses_the_oldest_audio_not_the_newest():
    async def go(body, client):
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            for seq in range(AUDIO_QUEUE + 6):
                await client.chunk(seq)
            await client.chunk(AUDIO_QUEUE + 6)
            while stream.dropped < 7:
                await asyncio.sleep(0.01)
            assert (await take(stream, 1))[0].seq == 7

    run(with_mic(go))


def test_a_refused_start_is_asked_again_until_it_works():
    async def go(body, client):  # a muted body answers `busy`; unmuted, the next retry gets the microphone
        client.refuse["start_audio_in"] = "busy"
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            await client.seen("start_audio_in", "start_audio_in", timeout=AUDIO_IN_START_RETRY_S + 3)
            del client.refuse["start_audio_in"]
            before = len(client.commands_seen)
            await asyncio.sleep(2 * AUDIO_IN_START_RETRY_S + 1)  # the wait has doubled after the second refusal
            assert client.commands_seen[before:] == ["start_audio_in"]  # accepted once: no more asking
            await client.chunk(0)
            assert (await take(stream, 1))[0].seq == 0

    run(with_mic(go))


def test_a_body_that_keeps_refusing_is_asked_less_and_less_often_up_to_a_cap(monkeypatch):
    monkeypatch.setattr(link_module, "AUDIO_IN_START_RETRY_S", 0.1)
    monkeypatch.setattr(link_module, "AUDIO_IN_START_RETRY_MAX_S", 0.4)
    assert AUDIO_IN_START_RETRY_S < AUDIO_IN_START_RETRY_MAX_S  # the real values: 2 s rising to 30 s

    async def go(body, client):
        client.refuse["start_audio_in"] = "busy"
        async with aclosing(body.audio_in_stream()):
            await client.seen(*["start_audio_in"] * 6, timeout=10)
        gaps = [b - a for a, b in zip(client.times, client.times[1:])][:5]
        assert gaps[0] < 0.3 and 0.15 < gaps[1] < 0.5  # 0.1 s, then 0.2 s
        assert all(0.35 < g < 0.9 for g in gaps[2:]), gaps  # 0.4 s, 0.4 s, 0.4 s: capped

    run(with_mic(go))


def test_an_expected_busy_is_logged_once_per_episode_not_on_every_retry(monkeypatch, caplog):
    monkeypatch.setattr(link_module, "AUDIO_IN_START_RETRY_S", 0.05)
    monkeypatch.setattr(link_module, "AUDIO_IN_START_RETRY_MAX_S", 0.05)
    caplog.set_level(logging.DEBUG)

    async def go(body, client):
        client.refuse["start_audio_in"] = "busy"
        async with aclosing(body.audio_in_stream()):
            await client.seen(*["start_audio_in"] * 5, timeout=10)

    run(with_mic(go))
    brain = [r for r in caplog.records if r.name != "brain.transport.client"]  # not the test body's own log
    loud = [r for r in brain if r.levelno >= logging.WARNING and "busy" in r.getMessage()]
    quiet = [r for r in brain if r.levelno == logging.DEBUG and "busy" in r.getMessage()]
    assert len(loud) == 1, [r.getMessage() for r in loud]
    assert "start_audio_in" in loud[0].getMessage() and len(quiet) >= 4


def test_the_body_saying_it_is_no_longer_muted_asks_again_at_once(monkeypatch):
    monkeypatch.setattr(link_module, "AUDIO_IN_START_RETRY_S", 20.0)  # so only the event can explain a quick retry

    async def go(body, client):
        client.refuse["start_audio_in"] = "busy"
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in")
            await client.mic_state(muted=True)  # still muted: no reason to ask again
            await asyncio.sleep(0.3)
            assert client.commands_seen == ["start_audio_in"]
            del client.refuse["start_audio_in"]
            await client.mic_state(muted=False)
            await client.seen("start_audio_in", "start_audio_in", timeout=2)
            await client.chunk(0)
            assert (await take(stream, 1))[0].seq == 0

    run(with_mic(go))


def test_each_start_ack_begins_a_new_count_under_the_acknowledged_stream_id():
    async def go(body, client):  # a body that restarted may give an id again: the gap count must start afresh
        client.stream_id = 5
        stream = body.audio_in_stream()
        await client.seen("start_audio_in")
        for seq in range(10):
            await client.chunk(seq, stream_id=5)
        await take(stream, 10)
        await stream.aclose()
        await client.seen("start_audio_in", "stop_audio_in")
        async with aclosing(body.audio_in_stream()) as stream:
            await client.seen("start_audio_in", "stop_audio_in", "start_audio_in")
            await until(lambda: body._mic_on is not None)
            assert (body._mic_stream_id, body._mic_next_seq, body._mic_lost) == (5, 0, 0)
            await client.chunk(0, stream_id=5)
            await client.chunk(3, stream_id=5)
            await take(stream, 2)
            assert body._mic_lost == 2  # seq 1 and 2; before the reset the old count (next 10) hid them

    run(with_mic(go))


def test_a_refused_stop_keeps_the_microphone_on_and_is_asked_again(monkeypatch):
    monkeypatch.setattr(link_module, "AUDIO_IN_START_RETRY_S", 0.1)

    async def go(body, client):
        client.refuse["stop_audio_in"] = "internal"
        stream = body.audio_in_stream()
        await client.seen("start_audio_in")
        await stream.aclose()
        await client.seen("start_audio_in", "stop_audio_in", "stop_audio_in", timeout=5)
        await until(lambda: body._mic_on is not None)  # not stopped as far as the brain knows
        n = len(client.commands_seen)
        del client.refuse["stop_audio_in"]
        await until(lambda: len(client.commands_seen) > n)
        await asyncio.sleep(0.5)
        assert client.commands_seen[n:] == ["stop_audio_in"] and body._mic_on is None  # stopped: no more asking

    run(with_mic(go))


def test_a_stream_left_open_gets_the_microphone_of_the_body_that_reconnects():
    async def go():
        body = PhoneBody(token=TOKEN, port=0, phone_link=False, heartbeat_s=0.1, liveness_s=3.0, status_timeout_s=0.4)
        await body.start()
        try:
            url = f"ws://127.0.0.1:{body.port}/"
            async with MicBody(url) as first:
                assert await body.wait_connected(5.0)
                stream = body.audio_in_stream()
                await first.seen("start_audio_in")
                await first.chunk(0)
                await first.chunk(1)
                await take(stream, 2)
            while body.connected:
                await asyncio.sleep(0.01)
            assert body._mic_next_seq == 2
            async with MicBody(url, stream_id=1) as second:  # restarted: it uses stream id 1 again
                await second.seen("start_audio_in")
                await until(lambda: body._mic_on is not None)
                assert (body._mic_stream_id, body._mic_next_seq, body._mic_lost) == (1, 0, 0)
                await second.chunk(0, stream_id=1)
                await second.chunk(1, stream_id=1)
                assert [c.seq for c in await take(stream, 2)] == [0, 1]
                assert body._mic_lost == 0
            await stream.aclose()
        finally:
            await body.close()

    run(go())


def test_audio_nobody_asked_for_is_dropped_then_stopped_then_the_link_is_closed():
    async def go(body, client):
        for seq in range(AUDIO_IN_UNWANTED_STOP_AFTER):
            await client.chunk(seq)
        await client.seen("stop_audio_in")  # the brain never started it, and tells the body to stop
        for seq in range(AUDIO_IN_UNWANTED_STOP_AFTER, AUDIO_IN_UNWANTED_CLOSE_AFTER):
            await client.chunk(seq)
        while body.connected:
            await asyncio.sleep(0.01)

    run(with_mic(go))


def test_closing_the_body_ends_an_open_stream():
    async def go():
        body = PhoneBody(token=TOKEN, port=0, phone_link=False, heartbeat_s=0.1, liveness_s=3.0, status_timeout_s=0.4)
        await body.start()
        async with MicBody(f"ws://127.0.0.1:{body.port}/") as client:
            assert await body.wait_connected(5.0)
            stream = body.audio_in_stream()
            await client.seen("start_audio_in")
            await body.close()
            assert [c async for c in stream] == []

    run(go())
