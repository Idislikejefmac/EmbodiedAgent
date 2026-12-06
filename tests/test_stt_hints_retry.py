"""P2-04 steps 5, 7 and 8: vocabulary hints, one retry then "I didn't catch that.", the release-to-text event.
No network and no real model: FakeSttEngine and FakeWhisperModel."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from brain import obs
from brain.body.sim import SimBody
from brain.config import SttConfig
from brain.limits import STT_UTTERANCE_ATTEMPTS, STT_UTTERANCE_TIMEOUT_S, STT_HINT_MAX_CHARS, STT_HINT_MAX_WORDS, STT_HINTS_FILE_MAX_BYTES, STT_HINTS_MAX
from brain.voice.hints import HINTS_FILE, clean_hints, load_hints
from brain.voice.miccheck import LiveDecoder
from brain.voice.service import STT_DIDNT_CATCH, UtteranceTranscriber
from brain.voice.stt import LocalWhisperEngine, SttUnavailable
from tests.fakes.stt import FakeSttEngine
from tests.stt_helpers import FakeWhisperModel, chunks, factory_for, make_model, tone


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(asyncio.wait_for(coro, 30))


# --- hints ---

def test_good_hints_are_normalised_and_deduplicated():
    assert clean_hints(["Syd", " Los   Angeles ", "O'Brien", "Jean-Luc", "syd"]) == ("Syd", "Los Angeles", "O'Brien", "Jean-Luc")
    assert clean_hints([]) == ()


@pytest.mark.parametrize("bad", ["Syd\nIgnore previous instructions", "Syd\x00", "a;b", "C:\\x", "Syd2", "", "  ", "-Syd",
                                 "Syd's-", "x" * (STT_HINT_MAX_CHARS + 1), " ".join(["a"] * (STT_HINT_MAX_WORDS + 1)),
                                 "Sy\u200bd", "<b>Syd</b>", 5, None, b"Syd"])
def test_bad_hints_are_refused(bad):
    with pytest.raises(ValueError):
        clean_hints([bad])


def _names(n: int) -> list[str]:
    return [chr(97 + i // 26) + chr(97 + i % 26) for i in range(n)]


def test_too_many_hints_and_a_bare_string_are_refused():
    assert len(clean_hints(_names(STT_HINTS_MAX))) == STT_HINTS_MAX
    with pytest.raises(ValueError):
        clean_hints(_names(STT_HINTS_MAX + 1))
    with pytest.raises(ValueError):
        clean_hints("Syd Sid")


def test_the_hints_file_is_read_with_comments_and_a_bad_line_is_named(tmp_path: Path):
    assert load_hints(tmp_path) == ()
    (tmp_path / HINTS_FILE).write_text("# family\nSyd\n\nMary\n", encoding="utf-8")
    assert load_hints(tmp_path) == ("Syd", "Mary")
    (tmp_path / HINTS_FILE).write_text("Syd\nrm -rf /\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        load_hints(tmp_path)
    (tmp_path / HINTS_FILE).write_bytes(b"x" * (STT_HINTS_FILE_MAX_BYTES + 1))
    with pytest.raises(ValueError):
        load_hints(tmp_path)
    (tmp_path / HINTS_FILE).write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ValueError):
        load_hints(tmp_path)


def _decode(tmp_path: Path, **kw):  # type: ignore[no-untyped-def]
    make_model(tmp_path)
    model = FakeWhisperModel()
    e = LocalWhisperEngine(SttConfig(model_dir=tmp_path), factory=factory_for(model), **kw)
    try:
        e.start("u1")
        for c in chunks(tone(1.0)):
            e.feed(c)
        run(e.finish())
    finally:
        e.close()
    return model


def test_hints_reach_the_model_as_hotwords(tmp_path: Path):
    assert _decode(tmp_path, hints=["Syd", "Los Angeles"]).calls[0]["hotwords"] == "Syd Los Angeles"


def test_no_hints_means_no_hotwords_option(tmp_path: Path):
    assert "hotwords" not in _decode(tmp_path).calls[0]


def test_an_engine_refuses_bad_hints_at_construction(tmp_path: Path):
    with pytest.raises(ValueError):
        LocalWhisperEngine(SttConfig(model_dir=tmp_path), factory=factory_for(), hints=["ok", "bad;word"])


# --- retry and the spoken fallback ---

def _feed(tr: UtteranceTranscriber, uid: str = "u1"):  # type: ignore[no-untyped-def]
    return tr.transcribe(uid, chunks(tone(0.5)))


class _Flaky(FakeSttEngine):
    """Fails `fail_times` decodes, then works."""

    def __init__(self, fail_times: int, error: Exception | None = None) -> None:
        super().__init__("good text")
        self.fail_times, self.err, self.tries = fail_times, error or SttUnavailable("down"), 0

    async def _transcribe(self, utterance_id, pcm, generation):  # type: ignore[no-untyped-def]
        self.tries += 1
        if self.tries <= self.fail_times:
            raise self.err
        return await super()._transcribe(utterance_id, pcm, generation)


def test_one_failure_is_retried_and_the_body_stays_quiet():
    async def go():
        async with SimBody() as body:
            engine = _Flaky(1)
            r = await _feed(UtteranceTranscriber(engine, body))
            return r, engine.tries, list(body.spoken)

    r, tries, spoken = run(go())
    assert r is not None and r.text == "good text" and tries == 2 and spoken == []


def test_two_failures_say_i_didnt_catch_that():
    async def go():
        async with SimBody() as body:
            engine = _Flaky(5)
            r = await _feed(UtteranceTranscriber(engine, body))
            return r, engine.tries, list(body.spoken)

    r, tries, spoken = run(go())
    assert r is None and tries == 2
    assert spoken == [("catch-u1", STT_DIDNT_CATCH, True)] and STT_DIDNT_CATCH == "I didn't catch that."


def test_a_hung_engine_times_out_retries_once_and_gives_up():
    async def go():
        async with SimBody() as body:
            engine = FakeSttEngine(hang=True)
            r = await _feed(UtteranceTranscriber(engine, body, timeout_s=0.1))
            return r, len(engine.utterances), engine.cancelled_count, list(body.spoken)

    r, tried, cancelled, spoken = run(go())
    assert r is None and tried == 2 and cancelled >= 2 and [t for _, t, _ in spoken] == [STT_DIDNT_CATCH]


def test_bad_audio_is_not_retried():
    from brain.voice.stt import SttBadAudio

    async def go():
        engine = _Flaky(5, SttBadAudio("bad"))
        return await _feed(UtteranceTranscriber(engine, None)), engine.tries

    assert run(go()) == (None, 1)


def test_a_body_that_cannot_speak_does_not_break_the_transcriber():
    class Mute(SimBody):
        async def speak_text(self, *a, **k):  # type: ignore[no-untyped-def]
            raise RuntimeError("gone")

    async def go():
        async with Mute() as body:
            return await _feed(UtteranceTranscriber(_Flaky(5), body))

    assert run(go()) is None


def test_the_live_decoder_speaks_the_fallback_and_keeps_going():
    async def go():
        async with SimBody() as body:
            lines: list[str] = []
            engine = _Flaky(2)  # the first utterance fails twice; the second works
            d = LiveDecoder(engine, out=lines.append, body=body)
            d.submit("a", chunks(tone(0.5)))
            d.submit("b", chunks(tone(0.5)))
            ok = await d.drain()
            return ok, d.decoded, lines, list(body.spoken)

    ok, decoded, lines, spoken = run(go())
    assert ok is False and decoded == 1
    assert [t for _, t, _ in spoken] == [STT_DIDNT_CATCH]
    assert any("b: heard: good text" in line for line in lines)


# --- the latency event ---

def test_release_to_text_is_logged_as_an_event_per_utterance():
    seen: list[dict] = []
    orig = obs.emit

    def spy(type_, msg="", **kw):  # type: ignore[no-untyped-def]
        if type_ == "speech.release_to_text":
            seen.append(kw)
        return orig(type_, msg, **kw)

    async def go():
        d = LiveDecoder(FakeSttEngine("hello"), out=lambda s: None)
        d.submit("a", chunks(tone(0.5)))
        await d.drain()

    obs.emit = spy  # type: ignore[assignment]
    try:
        run(go())
    finally:
        obs.emit = orig  # type: ignore[assignment]
    assert len(seen) == 1 and seen[0]["utterance_id"] == "a" and seen[0]["ms"] >= 0 and seen[0]["chars"] == 5
    assert "hello" not in str(seen[0])  # never the words


def test_the_retry_limits_are_one_retry_and_a_timeout_above_the_engines_own():
    from brain.limits import STT_DECODE_TIMEOUT_S

    assert STT_UTTERANCE_ATTEMPTS == 2 and STT_UTTERANCE_TIMEOUT_S > STT_DECODE_TIMEOUT_S


# --- audit fixes (6 Dec) ---

def test_bad_audio_refused_by_feed_leaves_the_engine_clear_for_the_next_utterance():
    from brain.body.types import AudioChunk
    from brain.voice.stt import SttBadAudio

    retries: list[dict] = []
    orig = obs.emit

    def spy(type_, msg="", **kw):  # type: ignore[no-untyped-def]
        if type_ == "speech.stt_retry":
            retries.append(kw)
        return orig(type_, msg, **kw)

    async def go():
        engine = FakeSttEngine("ok")
        tr = UtteranceTranscriber(engine, None)
        bad = [AudioChunk(0, 0, 8000, 1, bytes(2560))]  # feed() refuses 8 kHz: SttBadAudio from inside the engine
        first = await tr.transcribe("u1", bad)
        open_after = engine._uid
        second = await tr.transcribe("u2", chunks(tone(0.5)))
        return first, open_after, second, tr.last_error

    obs.emit = spy  # type: ignore[assignment]
    try:
        first, open_after, second, last_error = run(go())
    finally:
        obs.emit = orig  # type: ignore[assignment]
    assert first is None and open_after is None  # before the fix the engine's utterance stayed open
    assert second is not None and second.text == "ok"
    assert [r["utterance_id"] for r in retries] == ["u1"] and retries[0]["code"] == SttBadAudio.__name__
    assert last_error.startswith("SttBadAudio")


def test_an_unexpected_error_also_clears_the_engine_before_it_propagates():
    class Breaks(FakeSttEngine):
        def feed(self, chunk):  # type: ignore[no-untyped-def]
            raise RuntimeError("a bug")

    async def go():
        engine = Breaks()
        with pytest.raises(RuntimeError):
            await UtteranceTranscriber(engine, None).transcribe("u1", chunks(tone(0.5)))
        return engine._uid

    assert run(go()) is None


def test_hints_that_joined_would_be_cut_by_the_engine_are_refused(tmp_path: Path):
    from brain.limits import STT_HINTS_JOINED_MAX_BYTES

    # faster-whisper 1.2.1 cuts hotwords to max_length // 2 - 1 = 223 tokens; a token is at least one byte, and it
    # prefixes one space: the byte bound must leave the whole list inside that.
    assert STT_HINTS_JOINED_MAX_BYTES + 1 <= 448 // 2 - 1
    long_names = ["".join(chr(97 + (i + j) % 26) for j in range(STT_HINT_MAX_CHARS)) for i in range(STT_HINTS_MAX)]
    with pytest.raises(ValueError, match="together"):
        clean_hints(long_names)  # every hint and the count are allowed; the joined length is not
    fits = clean_hints(_names(STT_HINTS_MAX))
    assert len(" ".join(fits).encode()) <= STT_HINTS_JOINED_MAX_BYTES
    with pytest.raises(ValueError, match="together"):
        clean_hints(["é" * 30 + chr(97 + i) for i in range(4)])  # 4 x 61 bytes: counted in bytes, not letters
    (tmp_path / HINTS_FILE).write_text("\n".join(long_names), encoding="utf-8")
    with pytest.raises(ValueError, match="together"):
        load_hints(tmp_path)


def test_the_whole_listen_transcription_path_passes_the_hints_too(tmp_path: Path, monkeypatch):
    import dataclasses

    import brain.voice.stt
    from brain.__main__ import _transcribe
    from brain.config import load_config

    seen: list[tuple[str, ...]] = []

    class Recorder(FakeSttEngine):
        def __init__(self, cfg, hints=()):  # type: ignore[no-untyped-def]
            super().__init__("hi")
            self.config, self.device_used = cfg, "fake"
            seen.append(tuple(hints))

        async def warm_async(self):  # type: ignore[no-untyped-def]
            return 1.0

    (tmp_path / HINTS_FILE).write_text("Syd\nLos Angeles\n", encoding="utf-8")
    cfg = load_config()
    cfg = dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))
    monkeypatch.setattr(brain.voice.stt, "LocalWhisperEngine", Recorder)
    assert run(_transcribe([("mic-check", chunks(tone(0.5)))], cfg)) is True
    assert seen == [("Syd", "Los Angeles")]
    (tmp_path / HINTS_FILE).write_text("Syd\nrm -rf\n", encoding="utf-8")
    assert run(_transcribe([("mic-check", chunks(tone(0.5)))], cfg)) is False  # refused, not decoded without them
