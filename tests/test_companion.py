"""The 23 Dec forward audit, N5: one builder for `chat` and `talk` (brain/companion.py), and a console `talk` can ask."""

from __future__ import annotations

import asyncio
import dataclasses

import pytest

from brain import companion as C
from brain import obs
from brain.body.sim import SimBody
from brain.limits import CONSOLE_ASK_TIMEOUT_S, CONSOLE_LATE_ANSWER_S
from fakes import run
from fakes.models import FakeModel, text_reply
from tests.test_mic_check import _sim_config
from tests.test_talk import ButtonBody, talk_run, until


class Typed:
    def __init__(self) -> None:
        self.q: asyncio.Queue[str | None] = asyncio.Queue()
        self.shown: list[str] = []
        self.console = C.Console(C.queue_lines(self.q), out=self.shown.append)

    async def type(self, *lines: str | None) -> None:
        for line in lines:
            self.q.put_nowait(line)
        for _ in range(5):
            await asyncio.sleep(0)


def test_a_question_takes_the_next_line_and_the_command_gets_the_others():
    async def go():
        t = Typed()
        t.console.start()
        await t.type("yes")  # typed before the question: never its answer
        ask = asyncio.create_task(t.console.ask("Send this picture?"))
        await asyncio.sleep(0)
        assert t.shown == ["Send this picture?"] and not ask.done()
        await t.type("  no  ", "later")
        assert await ask == "no"
        await t.type(None)
        assert [x async for x in t.console.lines()] == ["yes", "later", None]
        assert await t.console.ask("Still there?") is None  # no more input: unanswered at once

    run(go())


@pytest.mark.parametrize("typed, ok", [("y", True), (" YES ", True), ("", False), ("n", False), ("yes please", False),
                                       ("ye", False), (None, False)])
def test_only_y_or_yes_confirms(typed, ok):
    async def go():
        t = Typed()
        t.console.start()
        task = asyncio.create_task(t.console.confirm("Delete?"))
        await asyncio.sleep(0)
        await t.type(typed)
        assert await task is ok

    run(go())


def test_silence_is_no_and_a_late_answer_does_not_answer_the_next_question():
    async def go():
        t = Typed()
        assert await t.console.ask("before start") is None
        t.console.start()
        assert await t.console.confirm("One?", timeout_s=0.02) is False
        await t.type("yes")
        assert await t.console.confirm("Two?", timeout_s=0.02) is False
        cancelled = asyncio.create_task(t.console.ask("Three?"))
        await asyncio.sleep(0.01)
        cancelled.cancel()
        await asyncio.gather(cancelled, return_exceptions=True)
        four = asyncio.create_task(t.console.ask("Four?"))  # a cancelled question leaves nothing behind
        await asyncio.sleep(0.01)
        await t.type("ok")
        assert await four == "ok"
        await t.console.aclose()

    run(go())
    assert 0 < CONSOLE_ASK_TIMEOUT_S <= 300


@pytest.mark.parametrize("how", ["timeout", "cancelled"])
def test_a_late_answer_is_not_a_typed_turn_but_commands_and_later_lines_are(monkeypatch, how):
    async def go():
        monkeypatch.setattr(C, "CONSOLE_LATE_ANSWER_S", 0.2)
        t = Typed()
        t.console.start()
        if how == "timeout":
            assert await t.console.ask("Send this picture?", timeout_s=0.02) is None
        else:
            asking = asyncio.create_task(t.console.ask("Send this picture?"))
            await asyncio.sleep(0.01)
            asking.cancel()
            await asyncio.gather(asking, return_exceptions=True)
        await t.type("yes", "/quit")
        assert sum("too late" in line for line in t.shown) == 1
        await asyncio.sleep(0.25)
        await t.type("hello", None)
        assert [x async for x in t.console.lines()] == ["/quit", "hello", None]

    run(go())
    assert 1 <= CONSOLE_LATE_ANSWER_S <= 10


def test_an_answered_question_ignores_nothing_afterwards():
    async def go():
        t = Typed()
        t.console.start()
        ask = asyncio.create_task(t.console.ask("Ready?"))
        await asyncio.sleep(0)
        await t.type("yes", "next", None)
        assert await ask == "yes" and [x async for x in t.console.lines()] == ["next", None]

    run(go())


def test_questions_are_asked_one_at_a_time():
    async def go():
        t = Typed()
        t.console.start()
        a = asyncio.create_task(t.console.ask("A?"))
        b = asyncio.create_task(t.console.ask("B?"))
        await asyncio.sleep(0.01)
        assert t.shown == ["A?"]
        await t.type("1")
        await asyncio.sleep(0.01)
        await t.type("2")
        assert (await a, await b) == ("1", "2")

    run(go())


def test_no_standard_input_ends_the_console_quietly(monkeypatch):
    async def go():
        monkeypatch.setattr("sys.stdin", None)
        return [x async for x in C.stdin_source()]

    assert run(go()) == [None]


async def typed_lines(q):
    async for x in C.queue_lines(q):
        yield x


def with_typed(monkeypatch, tmp_path, script, **kw):
    """talk_run, with `script(q, body, out, stop)` typing into `q`."""
    import brain.talk as T
    q: asyncio.Queue = asyncio.Queue()
    real = T.run_talk
    monkeypatch.setattr(T, "run_talk", lambda *a, **k: real(*a, lines=typed_lines(q), **k))

    async def go(body, out, stop):
        await script(q, body, out, stop)

    return talk_run(tmp_path, monkeypatch, go, **kw)


def test_talk_stops_on_quit_and_does_not_send_typed_words(tmp_path, monkeypatch):
    model = FakeModel([], default=text_reply("Hi."))

    async def script(q, body, out, stop):
        await until(lambda: body.streams)
        q.put_nowait("what time is it?")
        await until(lambda: sum("not sent to the agent" in line for line in out) == 2)
        q.put_nowait("/quit")

    code, _, _, _ = with_typed(monkeypatch, tmp_path, script, model=model)
    assert code == 0 and model.requests == [] and model.closed


def test_talk_goes_on_when_typed_input_ends(tmp_path, monkeypatch):
    model = FakeModel([], default=text_reply("Hi."))

    async def script(q, body, out, stop):
        q.put_nowait(None)
        await until(lambda: body.streams)
        body.say()
        await until(lambda: any(line.startswith("agent> ") for line in out))
        stop.set()

    code, out, events, _ = with_typed(monkeypatch, tmp_path, script, model=model)
    assert code == 0 and len(model.requests) == 1
    turn = next(e for e in events if e["type"] == "turn.end")["turn"]
    assert turn == f"{obs.LOG.run_id}-t-1"  # stored whole, shown short
    assert any("[t-1 ok" in line for line in out) and not any(obs.LOG.run_id in line for line in out)


def test_the_builder_wires_one_run_and_stops_its_files_if_it_fails(tmp_path, monkeypatch):
    config = _sim_config(tmp_path)
    basics = C.load_basics(config)

    async def go():
        model = FakeModel()
        c = C.build_companion(config, SimBody(), basics, model, live=False, capture=False, filler=False)
        assert c.run_id == obs.LOG.run_id and not c.capture.enabled and c.agent.filler is False
        assert c.agent.approve_picture is None  # every picture is still withheld (card P1-02 wires the approval)
        await c.aclose()
        assert model.closed

    run(go())
    stopped = []
    real_stop = C.ObsRuntime.stop
    monkeypatch.setattr(C.ObsRuntime, "stop", lambda self: (stopped.append(1), real_stop(self))[1])
    broken = dataclasses.replace(basics, prompt=None)
    with pytest.raises(AttributeError):
        C.build_companion(config, ButtonBody(), broken, FakeModel(), live=False, capture=False)
    assert stopped
