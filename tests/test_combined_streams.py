"""Microphone, camera stills and speech running at once (audit 2026-12-23, N1): until the Camera screen got its own
hold-to-talk button the phone could not do this, so every check ran one sense at a time. Once on SimBody and once
over the real protocol on loopback, with a test body playing the phone. No real phone, no audio device, no model."""

import asyncio
from contextlib import aclosing
from typing import Any

from brain.body import Body
from brain.body.phone import PhoneBody
from brain.body.sim import SimBody
from tests.test_capture_link import image_answer
from tests.test_link_body import TOKEN, run
from tests.test_tts import SpeakingBody

CHUNKS = 25  # 2 s of microphone audio
CHUNK_S = 0.08
STILLS = 4
STILL_EVERY_S = 0.5  # the phone's own limit, 2 a second
SENTENCES = 4


async def all_at_once(body: Body) -> tuple[list[Any], list[Any], list[tuple[str, Any]]]:
    """Listen for CHUNKS chunks while taking stills and speaking; returns chunks, stills and playback events."""
    async def listen() -> list[Any]:
        async with aclosing(body.audio_in_stream()) as mic:
            return [await asyncio.wait_for(anext(mic), 5) for _ in range(CHUNKS)]

    async def look() -> list[Any]:
        stills = []
        for _ in range(STILLS):
            stills.append(await body.capture_image())
            await asyncio.sleep(STILL_EVERY_S)
        return stills

    async def speak() -> list[tuple[str, Any]]:
        seen: list[tuple[str, Any]] = []
        async with aclosing(body.events()) as events:
            for i in range(SENTENCES):
                await body.speak_text("A short sentence to say aloud.", utterance_id=f"u{i}")
            while sum(name == "playback_finished" for name, _ in seen) < SENTENCES:
                e = await asyncio.wait_for(anext(events), 5)
                if e.name.startswith("playback_"):
                    seen.append((e.name, e.data["utterance_id"]))
        return seen

    chunks, stills, played = await asyncio.gather(listen(), look(), speak())
    return chunks, stills, played


def check(chunks: list[Any], stills: list[Any], played: list[tuple[str, Any]]) -> None:
    assert [c.seq for c in chunks] == list(range(CHUNKS))  # nothing lost beside the stills and the speech
    assert len({c.stream_id for c in chunks}) == 1
    assert len({s.image_id for s in stills}) == STILLS
    assert played == [(name, f"u{i}") for i in range(SENTENCES) for name in ("playback_started", "playback_finished")]


def test_sim_body_listens_looks_and_speaks_at_once() -> None:
    async def go() -> None:
        async with SimBody(speech_chars_per_s=100.0) as body:
            check(*await all_at_once(body))

    run(go())


class SessionBody(SpeakingBody):
    """The phone with its Camera screen open: SpeakingBody's voice, a microphone (push-to-talk held) and a camera."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self.capabilities = ("event", "echo", "speak_local", "audio_in", "image")
        self.commands = ("get_status", "stop_audio_out", "start_audio_in", "stop_audio_in", "capture_image")
        self.mic: asyncio.Task[None] | None = None

    async def _command(self, r: Any) -> None:
        name = r.msg["payload"]["name"]
        if name == "capture_image":
            return await image_answer()(self, r)
        if name not in ("start_audio_in", "stop_audio_in"):
            return await super()._command(r)
        self.end_mic()
        await self._live.send("ack", {"status": "ok", "result": {"stream_id": 1}}, reply_to=r.msg["id"])
        if name == "start_audio_in":
            self.mic = asyncio.create_task(self._talk())

    def end_mic(self) -> None:
        if self.mic is not None:
            self.mic.cancel()

    async def _talk(self) -> None:
        for seq in range(10 * CHUNKS):
            await self._live.send("audio_in", {"stream_id": 1, "seq": seq, "encoding": "pcm_s16le", "sample_rate": 16000,
                                               "channels": 1, "byte_length": 2560, "ptt": True}, data=bytes(2560))
            await asyncio.sleep(CHUNK_S)


def test_the_link_carries_microphone_stills_and_speech_at_once() -> None:
    async def go() -> None:
        body = PhoneBody(token=TOKEN, port=0, phone_link=False, status_timeout_s=0.5)
        await body.start()
        try:
            async with SessionBody(f"ws://127.0.0.1:{body.port}/") as client:
                assert await body.wait_connected(5)
                voice = asyncio.create_task(client.serve_speech())
                try:
                    chunks, stills, played = await all_at_once(body)
                    check(chunks, stills, played)
                    assert all(c.ptt for c in chunks)  # the button's level survives beside the stills
                    assert body.connected
                finally:
                    voice.cancel()
                    client.end_mic()
        finally:
            await body.close()

    run(go())
