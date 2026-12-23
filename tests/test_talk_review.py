"""Fixes for docs/audits/2026-12-23-talk-review.md: M1 (words held while the person speaks again), M2 (one bad chunk),
L1 to L3 (the spend guard errs high and every reservation is settled once) and L6 (start-companion.ps1). No network,
no device, no spend."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import brain.talk as T
from brain.agent.budget import load_prices, worst_case_cost
from brain.agent.loop import estimate_input_tokens
from brain.agent.model import ModelRequest
from brain.limits import CONSOLE_MAX_CHARS, TALK_CHUNK_FAILURES_MAX
from brain.voice.segmenter import Mode, Segmenter, Settings
from fakes import run
from fakes.models import FakeModel, text_reply
from tests.test_agent_loop import Events, console, make
from tests.test_mic_check import _AlwaysSpeech, _mic_engine
from tests.test_talk import talk_run, timed, until

SCRIPT = Path(__file__).resolve().parents[1] / "start-companion.ps1"


def user_text(request) -> str:
    return request.messages[-1]["content"][0]["text"]


# ---- M1: a press after the release ------------------------------------------------------------------------------------


def test_words_followed_by_a_new_press_are_joined_to_the_next_words_in_one_paid_call(tmp_path, monkeypatch):
    model = FakeModel([], default=text_reply("Both heard."))

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        body.press()  # while the first words are still being decoded (0.3 s)
        await until(lambda: any("joined to your next words" in line for line in out))
        await asyncio.sleep(0.2)
        assert not model.requests and not body.spoken  # nothing paid for, nothing said over the person
        body.release()
        await until(lambda: timed(out))
        stop.set()

    code, _, _, body = talk_run(tmp_path, monkeypatch, script, model=model)
    assert code == 0 and len(model.requests) == 1
    assert user_text(model.requests[0]).count("hello there") == 2
    assert " ".join(text for _, text, _ in body.spoken) == "Both heard."


def session(model, out):
    agent, body, _, _ = make(model)
    seg = Segmenter(_AlwaysSpeech(), Settings(mode=Mode.PUSH_TO_TALK), id_prefix="talk")
    return T.TalkSession(agent, body, seg, _mic_engine()(None), live=False, thinking=True, out=out.append), body


def test_words_waiting_behind_another_turn_are_held_when_the_button_goes_down():
    async def go():
        model = FakeModel([])
        s, body = session(model, [])
        async with body:
            s._newest = "u1"
            async with s._turn_lock:  # another turn is ending
                task = asyncio.create_task(s.answer("u1", "first words"))
                await asyncio.sleep(0.05)
                s._newest = "u2"
            await asyncio.wait_for(task, 5)
            assert not model.requests and s._held == ["first words"]
            await s.close()

    run(go())


def test_words_cut_at_the_longest_utterance_wait_for_the_release_and_are_answered():
    async def go():
        model = FakeModel([])
        s, body = session(model, [])
        async with body:
            s._newest = "u1"
            s._set_button(True)
            task = asyncio.create_task(s.answer("u1", "a long story"))
            await asyncio.sleep(0.05)
            assert not model.requests
            s._set_button(False)
            await asyncio.wait_for(task, 5)
            assert len(model.requests) == 1 and "a long story" in user_text(model.requests[0])
            await s.close()

    run(go())


def test_held_words_are_bounded_and_the_newest_words_are_never_cut():
    async def go():
        model = FakeModel([])
        s, body = session(model, [])
        async with body:
            s._newest = "u9"
            for i in range(9):
                await s.answer(f"u{i}", f"part{i} " + "x" * 600)
            assert len(" ".join(s._held)) <= CONSOLE_MAX_CHARS and not model.requests
            await s.answer("u9", "the end")
            said = user_text(model.requests[0])
            assert "part0" not in said and "part8" in said and "the end" in said and not s._held
            await s.close()

    run(go())


# ---- M2: a chunk that cannot be processed ----------------------------------------------------------------------------


class _FailingSpeech(_AlwaysSpeech):
    """Raises on the frames numbered in `bad` (all of them when None)."""

    def __init__(self, bad):
        self.bad, self.n = bad, 0

    def probability(self, frame):
        self.n += 1
        if self.bad is None or self.n in self.bad:
            raise RuntimeError("the voice-activity model broke")
        return super().probability(frame)


def with_vad(monkeypatch, vad):
    monkeypatch.setattr("tests.test_talk._AlwaysSpeech", lambda: vad)


def test_one_bad_chunk_does_not_end_the_session(tmp_path, monkeypatch):
    with_vad(monkeypatch, _FailingSpeech({15}))  # in the middle of the first utterance

    async def script(body, out, stop):
        await until(lambda: body.streams)
        body.say()
        await until(lambda: timed(out))
        body.say()
        await until(lambda: len(timed(out)) == 2)
        stop.set()

    code, out, _, _ = talk_run(tmp_path, monkeypatch, script)
    assert code == 0 and len([line for line in out if "could not be processed" in line]) == 1


def test_a_microphone_path_that_fails_every_time_still_ends_talk(tmp_path, monkeypatch):
    vad = _FailingSpeech(None)
    with_vad(monkeypatch, vad)

    async def script(body, out, stop):
        await until(lambda: body.streams)
        for _ in range(TALK_CHUNK_FAILURES_MAX + 10):
            body.push(ptt=False)

    with pytest.raises(RuntimeError, match="voice-activity"):
        talk_run(tmp_path, monkeypatch, script)
    assert vad.n == TALK_CHUNK_FAILURES_MAX


# ---- L1 to L3: spend -------------------------------------------------------------------------------------------------


def test_the_input_estimate_is_above_the_vendors_characters_per_token():
    """Haiku 5.5's page (23 Dec 2026): 1M tokens is roughly 2.5M characters."""
    text = "word " * 50_000
    request = ModelRequest("claude-haiku-5-5", 1024, (), (), ({"role": "user", "content": text},))
    assert estimate_input_tokens(request) >= len(text) / 2.5
    # so a request the vendor would bill at the long-prompt rate is reserved at that rate
    price = load_prices().models["claude-haiku-5-5"]
    long = ModelRequest("claude-haiku-5-5", 0, (), (), ({"role": "user", "content": "x" * 252_500},))
    assert worst_case_cost(price, estimate_input_tokens(long), 0) > 100_000 * price.input * 5 / 1e6


def watched(guard):
    """Records each reservation's worst case and each settle's id."""
    held, settled = [], []
    reserve, settle = guard.reserve, guard.settle

    def watch_reserve(*a, **k):
        r = reserve(*a, **k)
        held.append(r.usd)
        return r

    def watch_settle(r, *a, **k):
        settled.append(r.rid)
        return settle(r, *a, **k)

    guard.reserve, guard.settle = watch_reserve, watch_settle
    return held, settled


def test_an_interrupted_call_is_charged_its_worst_case_once_because_thinking_is_not_shown():
    async def go():
        model = FakeModel([], default=(30.0, text_reply("late")))
        agent, body, guard, _ = make(model)
        held, settled = watched(guard)
        async with body:
            turn = asyncio.create_task(agent.run_turn(console("hi")))
            await until(lambda: model.requests)
            await agent.interrupt()
            r = await turn
        assert r.outcome == "cancelled" and len(held) == len(settled) == 1
        assert guard.counters.session == pytest.approx(held[0]) and guard.outstanding() == 0
        price = load_prices().models["claude-haiku-5-5"]
        assert held[0] >= model.requests[0].max_tokens * price.output / 1e6  # all the thinking it may have done

    run(go())


def test_a_client_that_returns_something_else_is_a_failed_call_charged_once():
    async def go():
        agent, body, guard, _ = make(FakeModel([lambda request: {"not": "a reply"}]))
        held, settled = watched(guard)
        with Events() as ev:
            async with body:
                r = await agent.run_turn(console("hi"))
        assert r.outcome == "malformed" and guard.outstanding() == 0
        assert len(settled) == len(ev.types("cost.update")) == 1
        assert guard.counters.session == pytest.approx(held[0])

    run(go())


def test_a_failure_before_the_request_is_sent_gives_the_reservation_back_free():
    class BrokenCapture:
        def request(self, call_id, request):
            raise RuntimeError("disk")

    async def go():
        model = FakeModel([])
        agent, body, guard, _ = make(model, capture=BrokenCapture())
        _, settled = watched(guard)
        async with body:
            r = await agent.run_turn(console("hi"))
        assert r.outcome == "internal" and not model.requests
        assert guard.outstanding() == 0 and guard.counters.session == 0 and len(settled) == 1

    run(go())


# ---- L6: the start script --------------------------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt" or not shutil.which("powershell"), reason="Windows PowerShell only")
def test_the_start_script_drops_only_this_phones_duplicate_entry(tmp_path):
    """Runs the script's own Find-DuplicateEntry (taken out of its syntax tree; the script itself is not run)."""
    own = "adb-SERIAL1-abCd12._adb-tls-connect._tcp"
    serials = ["10.0.0.9:5555", own, "adb-SERIAL2-abCd12._adb-tls-connect._tcp", "adb-SERIAL10-x._adb-tls-connect._tcp",
               "emulator-5554"]
    probe = tmp_path / "probe.ps1"
    probe.write_text("""param($Script, $Serials, $Serial, $Hardware)
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$null, [ref]$null)
$f = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Find-DuplicateEntry' }, $true)
. ([scriptblock]::Create($f.Extent.Text))
$devices = @($Serials -split ',' | ForEach-Object { [pscustomobject]@{ Serial = $_; State = 'device' } })
ConvertTo-Json -Compress @(Find-DuplicateEntry $devices $Serial $Hardware)
""", encoding="ascii")

    def drops(serial: str, hardware: str) -> list[str]:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe), str(SCRIPT),
                            ",".join(serials), serial, hardware], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and not r.stderr, r.stderr
        return json.loads(r.stdout)

    assert drops("10.0.0.9:5555", "SERIAL1") == [own]
    assert drops(own, "SERIAL1") == []
    assert drops("10.0.0.9:5555", "") == []  # not known which are this phone's: none is touched
