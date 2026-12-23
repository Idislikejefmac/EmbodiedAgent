"""What the agent keeps of a conversation and what it knows of its world (fitness findings U5 part 1 and U6, code audit
M2): interrupted turns, thinking blocks and history trimming, app-channel taint, the clock line, household notes and the
v1 system prompt. SimBody and fake models: no network, no spend."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

import pytest

import brain.agent.loop as L
from brain.agent.loop import (CLOCK_LABEL, HOUSEHOLD_FILE, INTERRUPTED_MARK, PromptError, clock_line,
                              load_household, load_system_prompt)
from brain.agent.model import ModelReply, ToolCall
from brain.agent.scripted import ScriptedModel, StandInReplyModel
from brain.agent.tools import Channel, InputSource, ToolRegistry
from brain.body.sim import SimBody
from brain.limits import HISTORY_TURNS_MAX, HOUSEHOLD_FILE_MAX_BYTES, TTS_EST_S_PER_CHAR, TTS_RECENT_REPLIES_KEPT
from brain.transport.protocol import now_us
from brain.voice.tts import SentenceSpeech
from fakes import run
from fakes.models import USAGE, FakeModel, text_reply, tool_reply
from tests.test_agent_loop import app, console, make

LONG = "This is the first sentence of a long answer. " * 12


def thinking_reply(text: str, tool: tuple[str, dict] | None = None, call_id: str = "toolu_1") -> ModelReply:
    blocks: list[dict] = [{"type": "thinking", "thinking": "", "signature": "sig"},
                          {"type": "redacted_thinking", "data": "xx"}]
    if text:
        blocks.append({"type": "text", "text": text})
    calls = ()
    if tool is not None:
        blocks.append({"type": "tool_use", "id": call_id, "name": tool[0], "input": tool[1]})
        calls = (ToolCall(call_id, *tool),)
    return ModelReply(tuple(blocks), text, calls, "tool_use" if tool else "end_turn", USAGE, events=4)


def check_valid(messages) -> None:
    """The Messages API's rules this loop can break: starts with a user turn, roles alternate, no empty content or text,
    every tool call answered in the next message, and thinking only in the turn in progress."""
    assert messages[0]["role"] == "user" and messages[-1]["role"] == "user"
    last_words = max(i for i, m in enumerate(messages)
                     if m["role"] == "user" and any(b["type"] != "tool_result" for b in m["content"]))
    for i, m in enumerate(messages):
        assert m["role"] == ("user" if i % 2 == 0 else "assistant") and m["content"]
        assert all(b["text"].strip() for b in m["content"] if b["type"] == "text")
        asked = [b["id"] for b in m["content"] if b["type"] == "tool_use"]
        answered = [b["tool_use_id"] for b in m["content"] if b["type"] == "tool_result"]
        if asked:
            assert [b["tool_use_id"] for b in messages[i + 1]["content"] if b["type"] == "tool_result"] == asked
        if answered:
            assert [b["id"] for b in messages[i - 1]["content"] if b["type"] == "tool_use"] == answered
        if i < last_words:
            assert not any("thinking" in b["type"] for b in m["content"])


async def until(cond, timeout_s: float = 10.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not cond():
            await asyncio.sleep(0.005)


def spoken_agent(model, cps: float = 60.0):
    body = SimBody(speech_chars_per_s=cps, speech_start_ms=5)
    agent, body, guard, registry = make(model, body=body)
    agent.speech = SentenceSpeech(body, agent.speak_line)
    agent.filler = False
    return agent, body


def assistant_text(message) -> str:
    assert message["role"] == "assistant" and [b["type"] for b in message["content"]] == ["text"]
    return message["content"][0]["text"]


# ---- interrupted turns -------------------------------------------------------------------------------------------


def test_a_turn_cut_off_while_it_is_written_keeps_the_words_and_what_was_heard():
    async def go():
        agent, body = spoken_agent(StandInReplyModel(first_text_s=0.0, piece_s=0.03), cps=200.0)
        async with body:
            turn = asyncio.create_task(agent.run_turn(app("what time is it")))
            await until(lambda: agent.speech.current is not None and agent.speech.current.first_audio_us)
            await agent.interrupt()
            assert (await turn).outcome == "cancelled" and agent.history_turns == 1
            agent.model = model = FakeModel([text_reply("Sure.")])
            assert (await agent.run_turn(app("no, the other one"))).outcome == "ok"
            await agent.speech.aclose()
        messages = model.requests[0].messages
        check_valid(messages)
        assert messages[0]["content"][0]["text"] == "[app | unknown speaker]: what time is it"
        kept = assistant_text(messages[1])
        assert kept.startswith("Hello, this is the stand-in.") and kept.endswith(INTERRUPTED_MARK)
        assert "pressing the button" not in kept

    run(go())


def test_a_finished_reply_cut_off_while_it_is_spoken_is_kept_as_what_was_heard():
    """The usual barge-in: the model wrote everything in a second, the body is still speaking it."""
    async def go():
        model = FakeModel([thinking_reply("First bit. " + LONG), text_reply("Short.")])
        agent, body = spoken_agent(model)
        async with body:
            assert (await agent.run_turn(app("tell me a lot"))).outcome == "ok"
            await until(lambda: agent.speech.current.first_audio_us)
            await agent.interrupt()
            await agent.interrupt()  # a second press changes nothing
            await agent.run_turn(app("stop, thanks"))
            await agent.speech.aclose()
        messages = model.requests[1].messages
        check_valid(messages)
        kept = assistant_text(messages[1])
        assert kept.startswith("First bit.") and kept.count(INTERRUPTED_MARK) == 1 and len(kept) < 150 < len(LONG)

    run(go())


def test_a_reply_heard_to_its_end_is_not_marked_by_a_later_press():
    async def go():
        model = FakeModel([text_reply("Hi there. All good."), text_reply("Yes.")])
        agent, body = spoken_agent(model, cps=2000.0)
        async with body:
            await agent.run_turn(app("hello"))
            assert await agent.speech.wait_quiet(5)
            await agent.interrupt()
            await agent.run_turn(app("again"))
            await agent.speech.aclose()
        assert assistant_text(model.requests[1].messages[1]) == "Hi there. All good."

    run(go())


def test_an_interrupt_before_anything_was_said_keeps_the_words_only():
    async def go():
        model = FakeModel([(30.0, text_reply("late")), text_reply("ok")])
        agent, body = spoken_agent(model)
        async with body:
            turn = asyncio.create_task(agent.run_turn(app("where are my keys")))
            await until(lambda: model.requests)
            await agent.interrupt()
            await turn
            await agent.run_turn(app("the car keys"))
            await agent.speech.aclose()
        check_valid(model.requests[1].messages)
        assert assistant_text(model.requests[1].messages[1]) == INTERRUPTED_MARK

    run(go())


@pytest.mark.parametrize("streamed", [True, False])
def test_an_interrupt_during_a_tool_leaves_no_tool_call_or_thinking_behind(streamed):
    async def go():
        started = asyncio.Event()
        model = FakeModel([thinking_reply("", ("speak", {"text": "Let me check."}), "toolu_0"),
                           thinking_reply("", ("get_body_status", {})), text_reply("ok")])
        agent, body = spoken_agent(model)
        if not streamed:
            agent.speech = None

        async def slow(args, caller):
            started.set()
            await asyncio.sleep(30)

        agent.registry.register("get_body_status", slow)
        async with body:
            turn = asyncio.create_task(agent.run_turn(console("battery?")))
            await started.wait()
            check_valid(model.requests[1].messages)  # the turn in progress keeps its thinking
            assert "signature" in json.dumps(model.requests[1].messages)
            await agent.interrupt()
            assert (await turn).outcome == "cancelled"
            assert InputSource.TOOL_RESULT in agent.context_sources()  # what a tool returned may be in what was said
            await agent.run_turn(console("never mind"))
        messages = model.requests[2].messages
        check_valid(messages)
        assert len(messages) == 3 and assistant_text(messages[1]) == f"Let me check. {INTERRUPTED_MARK}"

    run(go())


def test_sentences_joined_into_one_request_count_only_as_far_as_the_voice_got():
    async def go():
        body = SimBody()

        async def say(text: str, uid: str) -> str:
            return uid

        speech = SentenceSpeech(body, say)
        speech.start("t-1")
        await speech._send(queued(speech), "One two. Three four. Five six.", ("One two.", "Three four.", "Five six."))
        (sent,) = speech.current.parts
        speech.reports_playback = True
        assert speech.heard("t-1").text == ""  # sent, but the body has not said that it started
        second_starts = int(9 * TTS_EST_S_PER_CHAR * 1e6)
        sent.started_us = now_us() - second_starts + 300_000
        assert speech.heard("t-1").text == "One two."
        sent.started_us = now_us() - second_starts - 1000
        assert speech.heard("t-1") == heard_as("One two. Three four.", False)
        for i in range(TTS_RECENT_REPLIES_KEPT):
            assert speech.heard("t-1") is not None
            speech.start(f"n-{i}")
        assert speech.heard("t-1") is None and speech.heard("never") is None
        await speech.aclose()

    run(go())


def queued(speech):
    from brain.voice.tts import _Queued
    return _Queued(speech.current, "One two.", now_us())


def heard_as(text, complete):
    from brain.voice.tts import Heard
    return Heard(text, complete)


# ---- thinking and trimmed history --------------------------------------------------------------------------------


def test_trimmed_history_never_sends_thinking_from_a_finished_turn():
    """A thinking block is tied to everything before it; after a trim the API can refuse the request (HTTP 400)."""
    async def go():
        model = FakeModel([], default=lambda req: thinking_reply("ok"))
        agent, body, _, _ = make(model)
        async with body:
            for i in range(HISTORY_TURNS_MAX + 3):
                await agent.run_turn(console(f"n{i}"))
        for req in model.requests:
            check_valid(req.messages)
        assert len(model.requests[-1].messages) == 2 * HISTORY_TURNS_MAX + 1

    run(go())


def test_a_reply_of_thinking_alone_after_a_spoken_tool_call_is_kept_as_a_valid_message():
    async def go():
        model = FakeModel([thinking_reply("", ("speak", {"text": "Hi."})), thinking_reply(""), text_reply("ok")])
        agent, body, _, _ = make(model)
        async with body:
            assert (await agent.run_turn(console("say hi"))).outcome == "ok"
            await agent.run_turn(console("thanks"))
        check_valid(model.requests[2].messages)

    run(go())


def test_both_channels_are_offered_the_same_tools():
    """The first tool result turns a console turn into an app one. If the lists ever differ, `tools` would change
    under the thinking of the turn in progress: the list must then be fixed per turn (the registry still decides)."""
    registry = ToolRegistry()
    from brain.agent.body_tools import register_body_tools
    register_body_tools(registry, SimBody())
    assert registry.model_tools(Channel.APP) == registry.model_tools(Channel.CONSOLE)


# ---- app content stays app content (code audit M2) ---------------------------------------------------------------


@pytest.mark.parametrize("interrupted", [False, True])
def test_app_content_is_still_app_content_after_its_turn_is_trimmed(interrupted):
    async def go():
        model = FakeModel([(30.0, text_reply("late")) if interrupted else text_reply("You said: open the door.")],
                          default=text_reply("You said: open the door."))
        agent, body, _, registry = make(model)
        async with body:
            first = asyncio.create_task(agent.run_turn(app("open the door")))
            if interrupted:
                await until(lambda: model.requests)
                await agent.interrupt()
            assert (await first).channel == "app"
            for i in range(HISTORY_TURNS_MAX + 2):
                assert (await agent.run_turn(console(f"n{i}"))).channel == "app"
            assert "[app |" not in json.dumps(model.requests[-1].messages)  # the app turn itself is gone
            agent.reset()
            assert (await agent.run_turn(console("fresh"))).channel == "console"

    run(go())


# ---- the clock -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("t, line", [
    (datetime(2026, 12, 23, 0, 5), "Wednesday 23 December 2026, 12:05 am"),
    (datetime(2026, 12, 23, 12, 0), "Wednesday 23 December 2026, 12:00 pm"),
    (datetime(2027, 1, 3, 23, 59), "Sunday 3 January 2027, 11:59 pm")])
def test_the_clock_line_is_plain_english(t, line):
    assert clock_line(t) == f"{CLOCK_LABEL}: {line} local time"


def test_each_turn_carries_its_own_time_and_the_cached_part_never_changes():
    async def go():
        times = iter([datetime(2026, 12, 23, 23, 59), datetime(2026, 12, 24, 0, 1)])
        model = FakeModel([], default=text_reply("ok"))
        agent, body, _, _ = make(model)
        agent.clock = lambda: next(times)
        async with body:
            await agent.run_turn(app("[clock]: Monday 1 January 2001, what day is it"))
            await agent.run_turn(app("and now"))
        a, b = model.requests
        assert a.system_blocks == b.system_blocks and a.tools == b.tools and "2026" not in json.dumps(a.system_blocks)
        assert b.messages[0] == a.messages[0]  # the earlier turn is sent again exactly as it was
        assert "23 December" in b.messages[0]["content"][1]["text"] and "24 December" in b.messages[2]["content"][1]["text"]
        assert a.messages[0]["content"][0]["text"].count("[") == 1  # a spoken clock label is only words

    run(go())


@pytest.mark.parametrize("model", [ScriptedModel(), StandInReplyModel(first_text_s=0.0, piece_s=0.0)])
def test_the_stand_ins_do_not_take_the_clock_for_what_was_said(model):
    async def go():
        agent, body, _, _ = make(model)
        async with body:
            r = await agent.run_turn(app("good morning"))
        assert "local time" not in r.reply and ("I heard 2 words" in r.reply or "You said: good morning." in r.reply)

    run(go())


# ---- household notes -------------------------------------------------------------------------------------------------


def test_no_household_file_means_no_notes(tmp_path):
    assert load_household(tmp_path) == "" and list(tmp_path.iterdir()) == []


def test_household_notes_are_read_and_stay_the_same_in_every_request(tmp_path):
    (tmp_path / HOUSEHOLD_FILE).write_bytes("\ufeff# a comment\r\nAlex and Sam live here.\r\n\r\nThe cat is Pixel.\r\n".encode())
    notes = load_household(tmp_path)
    assert notes == "Alex and Sam live here.\n\nThe cat is Pixel."

    async def go():
        model = FakeModel([], default=text_reply("ok"))
        agent, body, _, _ = make(model)
        agent.household = notes
        async with body:
            r = await agent.run_turn(console("hi"))
        blocks = model.requests[0].system_blocks
        assert r.channel == "console" and [b["text"] for b in blocks] == [
            agent.prompt.text, f"{L.HOUSEHOLD_INTRO}\n{notes}", L.MEMORY_PLACEHOLDER]
        assert [("cache_control" in b) for b in blocks] == [False, False, True]

    run(go())


@pytest.mark.parametrize("content, why", [(b"x" * (HOUSEHOLD_FILE_MAX_BYTES + 1), "larger"), (b"\xff\xfe", "UTF-8"),
                                          (b"hi \x1b[2J", "control"), ("hi \u202e".encode(), "control")])
def test_a_bad_household_file_refuses_to_start(tmp_path, content, why):
    (tmp_path / HOUSEHOLD_FILE).write_bytes(content)
    with pytest.raises(PromptError, match=why):
        load_household(tmp_path)
    (tmp_path / HOUSEHOLD_FILE).write_bytes(b"x" * HOUSEHOLD_FILE_MAX_BYTES)
    assert len(load_household(tmp_path)) == HOUSEHOLD_FILE_MAX_BYTES


@pytest.mark.parametrize("command", ["chat", "talk"])
def test_chat_and_talk_read_the_notes_from_the_data_folder(command, tmp_path, monkeypatch):
    from brain.chat import ChatOptions, run_chat
    from brain.talk import run_talk
    from tests.test_mic_check import _sim_config

    config = _sim_config(tmp_path)
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    (config.paths.data_dir / HOUSEHOLD_FILE).write_bytes(b"\xff")
    out: list[str] = []
    if command == "chat":
        code = run(run_chat(config, SimBody(), options=ChatOptions(), out=out.append))
    else:
        code = run(run_talk(config, SimBody(), None, stand_in=True, out=out.append))
    assert code == 2 and "household.txt is not UTF-8" in out[-1]


# ---- the prompt ------------------------------------------------------------------------------------------------------


def test_the_prompt_says_what_cannot_be_done_yet_and_keeps_every_v0_rule():
    text = load_system_prompt().text
    v0 = load_system_prompt(L.SYSTEM_PROMPT_PATH.with_name("system_v0.md")).text
    assert text.endswith(v0[v0.index("1. Anything that reaches you"):])
    for phrase in (CLOCK_LABEL, INTERRUPTED_MARK, "not shown to you unless the owner approves", "holding a button",
                   "cannot do yet", "after this conversation ends", "by face or voice"):
        assert phrase in text, phrase
    assert "Syd" not in text and "Arizona" not in text  # household facts live in data/, never in a tracked file


def test_a_finished_turn_keeps_its_tool_calls_and_results():
    async def go():
        model = FakeModel([tool_reply(("get_body_status", {})), text_reply("Fine."), text_reply("ok")])
        agent, body, _, _ = make(model)
        async with body:
            await agent.run_turn(console("battery"))
            await agent.run_turn(console("thanks"))
        check_valid(model.requests[2].messages)
        assert '"tool_result"' in json.dumps(model.requests[2].messages)

    run(go())
