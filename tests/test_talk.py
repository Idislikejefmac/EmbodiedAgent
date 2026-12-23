"""`python -m brain talk` (brain/talk.py; fitness finding U1), its per-turn times (U2) and the loopback rule (U12).
SimBody with a scripted button and microphone, a fake speech model and a fake or stand-in language model: no network,
no device, no spend."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import time

import pytest

import brain.__main__ as cli
import brain.talk as T
from brain import obs
from brain.agent.model import ModelFailure
from brain.agent.timing import TurnTiming, summary_lines
from brain.body.sim import SimBody
from brain.config import parse_config
from brain.transport.protocol import now_us
from brain.voice.segmenter import Mode, Segmenter, Settings
from fakes import run
from fakes.models import FakeModel, text_reply
from tests.test_mic_check import _AlwaysSpeech, _mic_engine, _sim_config, chunk

TOKEN = bytes(range(32))


class _Stream:
    def __init__(self) -> None:
        self.q: asyncio.Queue = asyncio.Queue()

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.q.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def aclose(self) -> None:
        pass


class ButtonBody(SimBody):
    """A SimBody whose microphone is scripted: `say()` is one press, some speech and the release."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.streams: list[_Stream] = []
        self.seq = 0
        self.released_us = 0

    def audio_in_stream(self):
        self.seq = 0
        self.streams.append(_Stream())
        return self.streams[-1]

    def push(self, *, ptt: bool) -> None:
        c = dataclasses.replace(chunk(self.seq, stream_id=len(self.streams), ptt=ptt), t_us=now_us())
        self.streams[-1].q.put_nowait(c)
        self.seq += 1

    def press(self) -> None:
        for _ in range(10):
            self.push(ptt=True)

    def release(self) -> None:
        self.released_us = now_us()
        for _ in range(8):
            self.push(ptt=False)

    def say(self) -> None:
        self.press()
        self.release()


async def until(cond, timeout_s: float = 10.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not cond():
            await asyncio.sleep(0.01)


def talk_run(tmp_path, monkeypatch, script, *, model=None, body=None, thinking="on", engine=None, max_s=60.0):
    """Run `run_talk` with `script(body, out, stop)` as the person. Returns (exit code, printed lines, events, body)."""
    import brain.voice.stt

    monkeypatch.setattr(brain.voice.stt, "LocalWhisperEngine", engine or _mic_engine())
    config = _sim_config(tmp_path)
    if model is not None:
        config = dataclasses.replace(config, models=dataclasses.replace(config.models, allow_live_calls=True,
                                                                        live_thinking=thinking))

        async def fake_live(cfg, prices):
            return model, "sk-ant-test-key-0000000000"

        monkeypatch.setattr(T, "live_model", fake_live)
    body = body or ButtonBody(speech_chars_per_s=400.0, speech_start_ms=5)
    out: list[str] = []
    events: list[dict] = []

    async def go() -> int:
        stop = asyncio.Event()
        seg = Segmenter(_AlwaysSpeech(), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="talk")
        task = asyncio.create_task(T.run_talk(config, body, seg, stand_in=model is None, stop=stop, out=out.append,
                                              max_s=max_s))
        try:
            await script(body, out, stop)
            return await asyncio.wait_for(task, 30)
        finally:
            task.cancel()

    obs.LOG.reset_limits()
    obs.LOG.add_sink(events.append)
    try:
        code = run(go())
    finally:
        obs.LOG.remove_sink(events.append)
    return code, out, events, body


def timed(out):
    return [line for line in out if "from release:" in line]


# ---- refusals -------------------------------------------------------------------------------------------------------


def test_with_live_calls_off_talk_stops_at_once_with_one_line(tmp_path, monkeypatch, capsys):
    import brain.body
    import brain.voice.vad

    def never(*a, **k):
        raise AssertionError("nothing may be loaded or opened")

    monkeypatch.setattr(brain.body, "create_body", never)
    monkeypatch.setattr(brain.voice.vad, "SileroVad", never)
    cfg = _sim_config(tmp_path)
    cfg = dataclasses.replace(cfg, models=dataclasses.replace(cfg.models, allow_live_calls=False))
    assert cli.talk(argparse.Namespace(body="phone", stand_in=False), cfg) == cli.EXIT_REFUSED
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 1 and "allow_live_calls = true" in out and "--stand-in" in out
    # The wiring refuses by itself too, whoever calls it.
    lines: list[str] = []
    assert run(T.run_talk(cfg, SimBody(), None, out=lines.append)) == 2 and lines == [T.LIVE_CALLS_OFF]


def test_a_missing_speech_model_ends_talk_before_the_body_is_opened(tmp_path, monkeypatch):
    async def script(body, out, stop):
        pass

    code, out, _, body = talk_run(tmp_path, monkeypatch, script, engine=_mic_engine(loaded=False))
    assert code == 1 and any("could not be loaded" in line for line in out) and not body.streams


@pytest.mark.parametrize("command", ["talk", "mic-check", "tts-check", "body-check", "chat", "capture-check",
                                     "face-check"])
def test_every_command_that_opens_the_link_refuses_a_host_others_can_reach(command, tmp_path, monkeypatch, capsys):
    import brain.voice.vad
    from brain.transport.server import BrainServer

    async def never(self):
        raise AssertionError("the server must not be opened")

    monkeypatch.setattr(BrainServer, "start", never)
    monkeypatch.setattr(brain.voice.vad, "SileroVad", _AlwaysSpeech)
    monkeypatch.setattr(cli, "load_token", lambda *a, **k: (TOKEN, ""))
    monkeypatch.setattr("brain.vision.facecheck.load_seeds", lambda *a: [])
    monkeypatch.setattr("brain.vision.facecheck.load_engine", lambda *a: None)
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: "none")
    cfg = _sim_config(tmp_path)
    cfg = dataclasses.replace(cfg, network=dataclasses.replace(cfg.network, host="0.0.0.0"))
    args = argparse.Namespace(body="phone", seconds=1.0, wait=0.0, transcribe=False, segment=None, echo=False,
                              reply=False, tries=1, listen=False, as_app=False, quiet=True, live=False, rate=1.0,
                              max_edge=640, stand_in=True, threshold=None, seed_check=False)
    code = getattr(cli, command.replace("-", "_"))(args, cfg)
    out = capsys.readouterr().out
    assert code == cli.EXIT_REFUSED and "refusing to listen on 0.0.0.0" in out


@pytest.mark.parametrize("host, ok", [("127.0.0.1", True), ("localhost", True), ("::1", True), ("0.0.0.0", False),
                                      ("192.168.1.5", False), ("example.com", False)])
def test_the_link_body_is_made_only_for_a_loopback_address(host, ok):
    from brain.body import create_body

    def make():
        return create_body("phone", {}, token=TOKEN, host=host, port=0, phone_link=False)

    if ok:
        assert make().name == "phone"
    else:
        with pytest.raises(ValueError, match="refusing to listen"):
            make()


# ---- a conversation -------------------------------------------------------------------------------------------------


def test_press_speak_release_and_the_real_wiring_answers_aloud_with_its_times(tmp_path, monkeypatch):
    model = FakeModel([(0.05, text_reply("Hello Jeff. It is sunny."))])

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await until(lambda: timed(out))
        stop.set()

    code, out, events, body = talk_run(tmp_path, monkeypatch, script, model=model, thinking="off")
    assert code == 0 and len(model.requests) == 1 and model.closed
    request = model.requests[0]
    assert request.thinking is False and request.model == "claude-haiku-5-5"
    said = request.messages[-1]["content"][0]["text"]
    assert said.startswith("[app") and "hello there" in said  # what is heard is APP content, never the console's
    assert " ".join(text for _, text, _ in body.spoken) == "Hello Jeff. It is sunny."
    (e,) = [e["f"] for e in events if e["type"] == "turn.timing"]
    assert e["outcome"] == "ok" and e["thinking"] is False and e["model"] == "claude-haiku-5-5"
    # the fake speech model takes 300 ms; the words precede the model's text, its first sentence and the sound
    assert 250 < e["heard_ms"] < e["first_delta_ms"] <= e["first_sentence_ms"] <= e["first_audio_ms"] < 5000
    assert "hello" not in str(e).lower()
    (end,) = [e["f"] for e in events if e["type"] == "model.call_end"]
    assert end["ok"] and end["first_delta_ms"] >= 40
    assert any("cost $" in line for line in out) and any("times from release over 1" in line for line in out)
    assert any(line.startswith("spend: ") for line in out)


def test_the_stand_in_needs_no_consent_and_records_no_spend(tmp_path, monkeypatch):
    async def never(*a, **k):
        raise AssertionError("the stand-in run must not build the real model")

    monkeypatch.setattr(T, "live_model", never)

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await until(lambda: timed(out))
        body.say()
        await until(lambda: len(timed(out)) == 2)
        stop.set()

    code, out, _, body = talk_run(tmp_path, monkeypatch, script)
    assert code == 0 and body.spoken and any("STAND-IN" in line for line in out)
    assert any("over 2 finished turn(s)" in line for line in out) and not any("cost $" in line for line in out)


def test_a_press_while_it_talks_stops_it_and_the_next_words_are_answered(tmp_path, monkeypatch):
    started = time.monotonic()
    long = "This is the first sentence of a long answer. " * 6
    model = FakeModel([text_reply(long), text_reply("Short.")])
    body = ButtonBody(speech_chars_per_s=20.0, speech_start_ms=5)

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await until(lambda: body.spoken)
        body.press()
        await asyncio.sleep(0.2)
        body.release()
        await until(lambda: any("Short." in text for _, text, _ in body.spoken))
        await until(lambda: len(timed(out)) == 2)
        stop.set()

    code, out, _, body = talk_run(tmp_path, monkeypatch, script, model=model, body=body)
    assert code == 0 and len(model.requests) == 2 and len(timed(out)) == 2
    assert time.monotonic() - started < 8.0 < len(long) / 20.0  # said in full, the first answer alone takes 13.5 s


def test_stopping_drops_waiting_words_so_no_further_paid_call_is_made(tmp_path, monkeypatch):
    model = FakeModel([], default=(30.0, text_reply("late")))

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await until(lambda: model.requests)
        stop.set()
        body.say()

    code, out, events, _ = talk_run(tmp_path, monkeypatch, script, model=model)
    assert code == 0 and len(model.requests) == 1 and model.closed
    assert [e for e in events if e["type"] == "cost.update"][-1]["f"]["usd"] > 0  # the abandoned call is charged


def test_talk_ends_by_itself_at_its_time_limit(tmp_path, monkeypatch):
    async def script(body, out, stop):
        pass

    code, out, _, _ = talk_run(tmp_path, monkeypatch, script, max_s=0.3)
    assert code == 0 and "stopping" in out


def test_a_microphone_the_body_ended_is_opened_again(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TALK_RETRY_S", 0.05)

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.streams[0].q.put_nowait(None)
        await until(lambda: len(body.streams) == 2)
        body.say()
        await until(lambda: timed(out))
        stop.set()

    code, out, _, _ = talk_run(tmp_path, monkeypatch, script)
    assert code == 0 and any("opening it again" in line for line in out)


def test_a_failed_answer_is_spoken_and_talk_goes_on(tmp_path, monkeypatch):
    model = FakeModel([ModelFailure("auth", maybe_billed=False), text_reply("Better now.")])

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await until(lambda: any("model_error" in line for line in out))
        await until(lambda: timed(out))
        body.say()
        await until(lambda: len(timed(out)) == 2)
        stop.set()

    code, _, events, body = talk_run(tmp_path, monkeypatch, script, model=model)
    assert code == 0 and any("Better now." in text for _, text, _ in body.spoken)
    first = [e["f"] for e in events if e["type"] == "turn.timing"][0]
    assert first["outcome"] == "model_error" and first["first_delta_ms"] is None


def test_stopping_does_not_wait_for_ever_on_a_stuck_decode(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TALK_STOP_WAIT_S", 0.3)
    base = _mic_engine()

    class Stuck(base):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.hang = True

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await asyncio.sleep(0.3)
        stop.set()

    started = time.monotonic()
    code, _, _, _ = talk_run(tmp_path, monkeypatch, script, engine=Stuck)
    assert code == 0 and time.monotonic() - started < 6.0


def test_the_run_and_the_kept_times_are_bounded(monkeypatch):
    import inspect

    from brain.limits import TALK_MAX_S, TALK_TIMINGS_KEPT
    from tests.test_agent_loop import make

    assert inspect.signature(T.run_talk).parameters["max_s"].default == TALK_MAX_S == 12 * 3600

    async def go():
        agent, body, _, _ = make(FakeModel())
        seg = Segmenter(_AlwaysSpeech(), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="talk")
        s = T.TalkSession(agent, body, seg, _mic_engine()(None), live=False, thinking=True, out=lambda line: None)
        for i in range(TALK_TIMINGS_KEPT + 1):
            t = TurnTiming(f"u{i}", 0, 1, f"t-{i}", outcome="ok", speech_ended=True)
            s._waiting.append(t)
            s._maybe_timed(t)
        assert len(s.timings) == TALK_TIMINGS_KEPT and s.timings[0].utterance_id == "u1" and not s._waiting
        await s.speech.aclose()

    run(go())


# ---- pieces ---------------------------------------------------------------------------------------------------------


def test_the_summary_uses_finished_turns_only_and_says_what_was_not_measured():
    good = TurnTiming("u1", 0, 400_000, "t1", 900_000, 1_000_000, None, "ok")
    cut = TurnTiming("u2", 0, 9_000_000, "t2", outcome="cancelled")
    lines = summary_lines([good, cut], label="x")
    assert "1 finished" in lines[0] and "median 0.40 s" in lines[1] and lines[-1].endswith("not measured")
    assert summary_lines([cut], label="x") == []


def test_the_command_line_takes_talk_and_its_choices(tmp_path):
    parser = cli.build_parser(_sim_config(tmp_path))
    args = parser.parse_args(["talk", "--body", "phone", "--stand-in"])
    assert (args.cmd, args.body, args.stand_in) == ("talk", "phone", True)
    assert parser.parse_args(["talk"]).stand_in is False


def test_live_thinking_takes_two_words_and_is_on_by_default(tmp_path):
    from brain.agent.budget import load_prices
    from brain.agent.loop import AgentSettings
    from brain.chat import StartRefused, live_model
    from brain.config import ConfigError

    assert AgentSettings.from_config(parse_config({}, base=tmp_path)).live_thinking is True
    off = parse_config({"models": {"live_thinking": "off"}}, base=tmp_path)
    assert AgentSettings.from_config(off).live_thinking is False
    with pytest.raises(ConfigError):
        parse_config({"models": {"live_thinking": "sometimes"}}, base=tmp_path)
    # "off" with a model that answers it with HTTP 400 is refused at start, not at the first question.
    bad = parse_config({"models": {"live_thinking": "off", "live_conversation": "claude-sonnet-5-5",
                                   "allow_live_calls": True}}, base=tmp_path)
    with pytest.MonkeyPatch.context() as m:
        m.setattr("brain.egress.anthropic_api_key", lambda *a, **k: "sk-ant-test-key-0000000000")
        with pytest.raises(StartRefused, match="live_thinking"):
            run(live_model(bad, load_prices()))
