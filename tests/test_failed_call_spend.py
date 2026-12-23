"""Code audit M1 (23 Dec 2026): a model call that failed after it was sent is charged at its reserved worst case, never
recorded as free; one that certainly never ran costs nothing. The real SDK over an in-memory transport; no network."""

from __future__ import annotations

import asyncio

import httpx2
import pytest

import brain.agent.loop as L
from brain.agent.budget import SpendGuard, load_prices
from brain.agent.model import AnthropicModel, ModelFailure, Usage
from brain.config import CapsConfig
from brain.egress import EgressPolicy, build_anthropic_client
from fakes import run
from fakes.anthropic_fake import FakeAnthropic, error, raw, sse_events, stall, text
from fakes.models import FakeModel, text_reply
from tests.test_agent_loop import Events, console, make
from tests.test_model_client import CANARY_KEY, client, request

HALF = sse_events(text("cut short here"), stop_event=False)
SSE_ERROR = b'event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}\n\n'


def spent(model, monkeypatch, *, calls: int = 1) -> tuple[float, float, list[dict]]:
    """One turn on `model`: (session spend, worst case of one request, cost events)."""
    monkeypatch.setattr(L, "MODEL_RETRY_BACKOFF_S", 0.01)
    held: list[float] = []

    async def go():
        agent, body, guard, _ = make(model)
        reserve = guard.reserve

        def watch(*a, **k):
            r = reserve(*a, **k)
            held.append(r.usd)
            return r

        guard.reserve = watch  # type: ignore[method-assign]
        async with body:
            await agent.run_turn(console("hi"))
        assert len(held) == calls
        assert guard.outstanding() == 0
        return guard.counters.session

    with Events() as ev:
        session = run(go())
    return session, held[0], [e["f"] for e in ev.types("cost.update")]


@pytest.mark.parametrize("steps, calls", [
    ([raw(HALF)] * 2, 2),  # dropped mid-stream; retried or not, every attempt sent is charged
    ([raw(SSE_ERROR)] * 2, 2), ([error(500, "api_error")] * 2, 2), ([error(504, "timeout_error")] * 2, 2),
])
def test_a_call_that_may_have_run_is_charged_its_worst_case(steps, calls, monkeypatch):
    session, held, costs = spent(client(FakeAnthropic(list(steps))), monkeypatch, calls=calls)
    assert held > 0 and session == pytest.approx(held * calls)
    assert all(c["estimated"] is True for c in costs)


@pytest.mark.parametrize("step, calls", [(error(401, "authentication_error"), 1), (error(400, "invalid_request_error"), 1),
                                         (error(429, "rate_limit_error"), 2), (error(529), 2)])
def test_a_request_the_api_turned_away_costs_nothing(step, calls, monkeypatch):
    session, _, _ = spent(client(FakeAnthropic([step] * calls)), monkeypatch, calls=calls)
    assert session == 0


@pytest.mark.parametrize("exc, billed", [(httpx2.ConnectError("no route"), False), (httpx2.ConnectTimeout("slow"), False),
                                         (httpx2.ReadTimeout("slow"), True), (httpx2.ReadError("reset"), True)])
def test_only_a_connection_never_made_is_known_to_be_free(exc, billed):
    def handler(req):
        raise exc

    async def go():
        m = AnthropicModel(build_anthropic_client(CANARY_KEY, policy=EgressPolicy.from_hosts(["api.anthropic.com"]),
                                                  transport=httpx2.MockTransport(handler)))
        with pytest.raises(ModelFailure) as e:
            await m.complete(request())
        assert e.value.maybe_billed is billed

    run(go())


def test_a_timed_out_call_and_a_client_that_breaks_are_charged(monkeypatch):
    monkeypatch.setattr(L, "MODEL_CALL_TIMEOUT_S", 0.1)
    session, held, _ = spent(client(FakeAnthropic([stall(5.0, HALF[:200])] * 2)), monkeypatch, calls=1)
    assert held > 0 and session == pytest.approx(held)

    def broken(req):
        raise RuntimeError("bug")

    session, held, _ = spent(FakeModel([broken]), monkeypatch)
    assert held > 0 and session == pytest.approx(held)


def test_a_turn_cancelled_from_outside_still_charges_its_call():
    async def go():
        model = FakeModel([], default=(30.0, text_reply("late")))
        agent, body, guard, _ = make(model)
        async with body:
            t = asyncio.create_task(agent.run_turn(console("hi")))
            while not model.requests:
                await asyncio.sleep(0.01)
            t.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t
        assert guard.counters.session > 0

    run(go())


def test_repeated_failures_reach_the_cap_and_stop_the_calls():
    guard = SpendGuard(CapsConfig(session_usd=0.01), load_prices(), None)
    guard.start()
    r = guard.reserve("claude-haiku-5-5", 5_000, 1_024)
    cost, _ = guard.settle(r, Usage(input_tok=10), failed=True)
    assert cost == pytest.approx(r.usd)  # the little that was reported does not lower the charge
    big = Usage(input_tok=90_000, output_tok=5_000)
    r = guard.reserve("claude-haiku-5-5", 10, 10)
    assert guard.settle(r, big, failed=True)[0] > r.usd  # and more than the worst case is charged as reported


def test_thinking_off_goes_on_the_wire_only_when_asked():
    assert "thinking" not in AnthropicModel.params(request())
    assert AnthropicModel.params(request(thinking=False))["thinking"] == {"type": "disabled"}


def test_a_careful_look_keeps_its_thinking_when_the_conversation_has_none():
    import dataclasses

    async def go():
        model = FakeModel()
        agent, body, _, _ = make(model)
        agent.settings = dataclasses.replace(agent.settings, live_thinking=False)
        async with body:
            await agent.run_turn(console("hi"))
            await agent.run_turn(dataclasses.replace(console("look"), careful=True))
        assert [r.thinking for r in model.requests] == [False, True]

    run(go())
