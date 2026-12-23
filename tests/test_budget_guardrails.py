"""Card P1-04: what the full spend guard adds to the interim one (tests/test_spend_guard.py).

The input limit (every request under 100,000 tokens), usage the API did not report, a lost or unwritable spend record,
a clock set back, a warning that outlives a failed turn, the price table's date, and the speech meter.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from brain.agent.budget import (SPOKEN, PriceError, Refusal, Reservation, SpendGuard, load_prices, parse_prices,
                                speech_usage_line, worst_case_cost)
from brain.agent.loop import FALLBACK, TurnInput, estimate_input_tokens
from brain.agent.model import ModelFailure, ModelReply, ModelRequest, Usage, _Accumulator
from brain.agent.tools import Channel, InputSource
from brain.config import CapsConfig
from brain.limits import CHARS_PER_TOKEN_LOW, IMAGE_TOKENS_WORST, MODEL_INPUT_TOKENS_MAX, MODEL_OVERHEAD_TOKENS
from brain.obs.state import StateStore
from fakes import run
from fakes.models import FakeClock, FakeModel, text_reply, tool_reply
from test_agent_loop import make

pytestmark = pytest.mark.trace("T-P1-04-010", "T-P1-04-013", "T-P1-04-020", "T-P1-04-022", "T-P1-04-024",
                               risks=("R-EYE-07", "R-EYE-08"))

HAIKU = "claude-haiku-5-5"
PRICES = load_prices()


def guard(store: StateStore | None = None, clock: FakeClock | None = None, **caps: Any) -> tuple[SpendGuard, FakeClock]:
    clock = clock or FakeClock()
    g = SpendGuard(CapsConfig(**caps), PRICES, store, now=clock.now, today=clock.today)
    g.start()
    return g, clock


def loaded(folder: Path) -> StateStore:
    s = StateStore(folder)
    s.load()
    return s



# ---- the input limit -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tokens, allowed", [(MODEL_INPUT_TOKENS_MAX - 1, True), (MODEL_INPUT_TOKENS_MAX, False),
                                             (MODEL_INPUT_TOKENS_MAX + 1, False)])
def test_the_guard_sends_nothing_at_or_over_the_input_limit(tokens, allowed):
    g, _ = guard()
    for model in PRICES.models:
        g, _ = guard(session_usd=100, daily_usd=100, hard_stop_usd=100)
        r = g.reserve(model, tokens, 1024)
        assert isinstance(r, Reservation) is allowed
        assert allowed or (isinstance(r, Refusal) and r.cap == "request_too_large" and g.stopped_by is None)


def test_the_limit_never_reaches_a_models_dearer_rate():
    for name, price in PRICES.models.items():
        assert price.long_context_tokens is None or guard()[0].input_limit(name) <= price.long_context_tokens


def test_old_turns_are_dropped_so_that_every_request_stays_under_the_limit():
    async def go():
        model = FakeModel([], default=text_reply("word " * 780))
        agent, body, _, _ = make(model)
        async with body:
            await agent.run_turn(TurnInput("from the room", InputSource.BODY))
            kept = agent._kept[0]
            kept.messages[0]["content"][0]["text"] = "x" * (2 * MODEL_INPUT_TOKENS_MAX)  # a turn with a huge tool result
            r = await agent.run_turn(TurnInput("and now?", InputSource.LOCAL_CONSOLE))
        assert r.outcome == "ok" and r.channel == Channel.APP.value  # what was dropped still counts for the channel rule
        assert "xxxx" not in json.dumps(model.requests[-1].messages)
        assert estimate_input_tokens(model.requests[-1]) < MODEL_INPUT_TOKENS_MAX

    run(go())


def test_a_turn_that_grows_too_large_is_refused_says_why_and_the_next_one_works(monkeypatch):
    async def go():
        model = FakeModel([text_reply("Hello."), tool_reply(("get_body_status", {})), text_reply("Fine.")])
        agent, body, guard_, _ = make(model)
        async with body:
            await agent.run_turn(TurnInput("hi", InputSource.BODY))

            async def huge(_turn, call, r):
                return {"type": "tool_result", "tool_use_id": call.call_id, "content": "x" * (2 * MODEL_INPUT_TOKENS_MAX)}

            monkeypatch.setattr(agent, "_tool_result_block", huge)
            r = await agent.run_turn(TurnInput("status?", InputSource.BODY))
            assert (r.outcome, r.code, r.reply) == ("budget", "request_too_large", SPOKEN["too_large"])
            assert len(model.requests) == 2 and guard_.outstanding() == 0
            assert agent.history_turns == 1  # only the turn that grew too large is forgotten
            assert (await agent.run_turn(TurnInput("again", InputSource.BODY))).outcome == "ok"
        sent = json.dumps(model.requests[-1].messages)
        assert "Hello." in sent and "status?" not in sent and "xxxx" not in sent

    run(go())


def test_the_estimate_counts_bytes_and_the_vendors_largest_picture():
    def est(content: Any) -> int:
        return estimate_input_tokens(ModelRequest(HAIKU, 1, (), (), ({"role": "user", "content": content},)))

    assert est("\u6f22" * 1000) - est("") == 3000 // CHARS_PER_TOKEN_LOW  # a script with about one token a character is not halved
    assert est([{"type": "image", "source": {}}]) - est([]) == IMAGE_TOKENS_WORST == 4784
    assert estimate_input_tokens(ModelRequest(HAIKU, 1, (), (), ())) == MODEL_OVERHEAD_TOKENS + 1


def test_a_first_call_refused_as_too_large_starts_the_conversation_afresh(monkeypatch):
    async def go():
        model = FakeModel([], default=text_reply("Hello."))
        agent, body, guard_, _ = make(model)
        async with body:
            await agent.run_turn(TurnInput("hi", InputSource.BODY))
            real = guard_.reserve
            monkeypatch.setattr(guard_, "reserve", lambda m, _tok, out: real(m, MODEL_INPUT_TOKENS_MAX, out))
            r = await agent.run_turn(TurnInput("and?", InputSource.BODY))
        assert r.code == "request_too_large" and agent.history_turns == 0

    run(go())


# ---- usage the API did not report -------------------------------------------------------------------------------------


@pytest.mark.parametrize("start, end, known", [
    ({"input_tokens": 10, "output_tokens": 1}, {"output_tokens": 5}, True),
    ({"input_tokens": 0, "cache_read_input_tokens": 10}, {"output_tokens": 5}, True),
    ({"input_tokens": 10, "output_tokens": 1}, None, False), (None, {"output_tokens": 5}, False), (None, None, False),
    ({"input_tokens": 0}, {"output_tokens": 5}, False)])
def test_a_reply_without_its_whole_usage_is_marked(start, end, known):
    acc = _Accumulator()
    for ev in ({"type": "message_start", "message": {"usage": start}},
               {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": end}, {"type": "message_stop"}):
        acc.feed(ev)
    assert acc.finish().usage_known is known


def test_a_reply_without_its_whole_usage_is_charged_its_worst_case():
    async def go():
        reply = ModelReply(({"type": "text", "text": "Hi."},), "Hi.", (), "end_turn", Usage(), usage_known=False)
        model = FakeModel([reply])
        agent, body, g, _ = make(model)
        async with body:
            r = await agent.run_turn(TurnInput("hi", InputSource.BODY))
        worst = worst_case_cost(PRICES.models[HAIKU], estimate_input_tokens(model.requests[0]), 1024)
        assert r.outcome == "ok" and g.counters.session == pytest.approx(worst)

    run(go())


# ---- the spend record ------------------------------------------------------------------------------------------------


def test_a_damaged_spend_record_refuses_paid_calls_until_the_file_is_deleted(tmp_path):
    (tmp_path / "state.json").write_text('{"schema": 1, "spend_usd_total": 9', encoding="utf-8")
    other = loaded(tmp_path)  # another command finds it first and saves its own fresh state
    assert other.save()
    for _ in range(2):  # and restarts change nothing
        g, _ = guard(loaded(tmp_path))
        r = g.reserve(HAIKU, 10, 10)
        assert isinstance(r, Refusal) and r.cap == "spend_unknown"
        assert any(str(tmp_path / "state.json") in line for line in g.start_lines())
    (tmp_path / "state.json").unlink()
    g, _ = guard(loaded(tmp_path))
    assert isinstance(g.reserve(HAIKU, 10, 10), Reservation) and len(g.start_lines()) == 1


def test_a_spend_record_that_cannot_be_read_refuses_this_run_and_keeps_the_count(tmp_path, monkeypatch):
    g, _ = guard(loaded(tmp_path))
    g.settle(g.reserve(HAIKU, 10, 10), Usage(input_tok=20_000))  # type: ignore[arg-type]
    before = (tmp_path / "state.json").read_bytes()
    with monkeypatch.context() as m:
        m.setattr("brain.obs.state.read_capped", lambda *_: (None, "unreadable (Permission denied)"))
        m.setattr("brain.obs.state.time.sleep", lambda _s: None)
        store = loaded(tmp_path)
    g, _ = guard(store)
    r = g.reserve(HAIKU, 10, 10)
    assert isinstance(r, Refusal) and r.cap == "spend_unknown"
    assert "could not be read" in g.start_lines()[-1] and "delete" not in g.start_lines()[-1]
    assert (tmp_path / "state.json").read_bytes() == before
    g, _ = guard(loaded(tmp_path))  # the next start reads it again
    assert isinstance(g.reserve(HAIKU, 10, 10), Reservation) and g.counters.hard_stop == pytest.approx(0.002)


def test_a_request_that_cannot_be_recorded_is_not_sent(tmp_path, monkeypatch):
    store = loaded(tmp_path)
    g, _ = guard(store)
    monkeypatch.setattr(store, "save", lambda: False)
    r = g.reserve(HAIKU, 10, 10)
    assert isinstance(r, Refusal) and r.cap == "not_recorded"
    assert g.outstanding() == 0 and g.counters.requests_this_hour == 0
    monkeypatch.undo()
    assert isinstance(g.reserve(HAIKU, 10, 10), Reservation)  # it works again once the file can be written


def test_a_clock_set_back_resets_neither_the_day_nor_the_hour(tmp_path):
    g, clock = guard(loaded(tmp_path), daily_usd=0.001, requests_per_hour=2)
    g.settle(g.reserve(HAIKU, 10, 10), Usage(input_tok=20_000))  # type: ignore[arg-type]
    clock.advance(seconds=-90_000, days=-1)
    r = g.reserve(HAIKU, 10, 10)
    assert isinstance(r, Refusal) and r.cap == "daily" and g.counters.requests_this_hour == 1
    again, _ = guard(loaded(tmp_path), clock, daily_usd=0.001)  # nor does a restart
    assert again.counters.daily == pytest.approx(0.002)
    clock.advance(days=2)
    assert isinstance(again.reserve(HAIKU, 10, 10), Reservation)


# ---- what is said ----------------------------------------------------------------------------------------------------


def test_the_warning_of_a_failed_turn_is_still_said_once():
    async def go():
        model = FakeModel([ModelFailure("malformed"), text_reply("Hello."), text_reply("Hello.")])
        agent, body, g, _ = make(model, caps=CapsConfig(session_usd=0.01))
        g.counters.session = 0.0079
        async with body:
            first = await agent.run_turn(TurnInput("hi", InputSource.BODY))
            second = await agent.run_turn(TurnInput("hi", InputSource.BODY))
        assert first.outcome == "malformed" and first.reply == FALLBACK["malformed"]
        assert first.warning == SPOKEN["warn"] and second.warning is None

    run(go())


def test_the_warning_of_an_interrupted_turn_waits_for_the_next_one():
    async def go():
        agent, body, _, _ = make(FakeModel([text_reply("Hello."), text_reply("Hello.")]))
        agent._warning = SPOKEN["warn"]  # as an interrupted turn leaves it
        async with body:
            assert (await agent.run_turn(TurnInput("hi", InputSource.BODY))).warning == SPOKEN["warn"]
            assert (await agent.run_turn(TurnInput("hi", InputSource.BODY))).warning is None
        assert agent.spoken_chars == len(f"Hello. {SPOKEN['warn']}") + len("Hello.")

    run(go())


def test_the_hourly_limit_has_its_own_words():
    async def go():
        agent, body, _, _ = make(FakeModel([], default=text_reply("Hello.")), caps=CapsConfig(requests_per_hour=1))
        async with body:
            await agent.run_turn(TurnInput("hi", InputSource.BODY))
            r = await agent.run_turn(TurnInput("hi", InputSource.BODY))
        assert (r.outcome, r.code, r.reply) == ("budget", "requests_per_hour", SPOKEN["rate"])

    run(go())


# ---- prices and the speech meter -------------------------------------------------------------------------------------


def test_a_price_of_zero_or_a_date_to_come_is_refused(tmp_path):
    good = {"input": 1, "output": 1, "cache_read": 1, "cache_write": 1}
    with pytest.raises(PriceError, match="above 0"):
        parse_prices(json.dumps({"verified_on": "2026-11-13", "models": {"m": {**good, "output": 0}}}))
    p = tmp_path / "prices.json"
    p.write_text(json.dumps({"verified_on": str(date.today() + timedelta(days=2)), "models": {"m": good}}), encoding="utf-8")
    with pytest.raises(PriceError, match="future"):
        load_prices(p)


def test_the_start_lines_give_the_price_tables_date():
    fresh, _ = guard(clock=FakeClock(day=PRICES.verified_on))
    assert fresh.start_lines() == [f"prices: verified on {PRICES.verified_on}"]
    old, _ = guard(clock=FakeClock(day=PRICES.verified_on + timedelta(days=61)))
    assert "WARNING" in old.start_lines()[0]


def test_the_speech_meter_line():
    line = speech_usage_line(12.34, 3, 40)
    assert "12.3 s" in line and "3 utterance" in line and "40 characters" in line
