"""Card P1-05: the body's `battery` and `session_ended` events (protocol/v0.md 4.10), read by the link adapter."""

import logging

from tests.test_link_body_audio import run, until, with_mic
from tests.test_tts import Events


def test_a_battery_event_is_logged_as_a_status_reading_and_bad_values_are_dropped():
    async def go(body, client):
        with Events() as ev:
            await client.link.send("event", {"name": "battery", "data": {
                "battery_pct": 81, "charging": False, "temperature_c": 31.5, "thermal_status": 0}})
            await client.link.send("event", {"name": "battery", "data": {
                "battery_pct": 101, "charging": "yes", "temperature_c": "hot"}})
            await until(lambda: len(ev.of("body.status")) == 2)
            good, bad = (e["f"] for e in ev.of("body.status"))
            assert (good["battery_pct"], good["charging"], good["temperature_c"]) == (81, False, 31.5)
            assert (bad["battery_pct"], bad["charging"], bad["temperature_c"]) == (None, None, None)

    run(with_mic(go))


def test_session_ended_is_logged_with_only_a_known_reason(caplog):
    async def go(body, client):
        events = body.events()
        for reason in ("timer", "do as I say"):
            await client.link.send("event", {"name": "session_ended", "data": {"reason": reason}})
        seen = []
        async for event in events:
            if event.name == "session_ended":
                seen.append(event.data["reason"])
                if len(seen) == 2:
                    break
        await events.aclose()

    with caplog.at_level(logging.WARNING):
        run(with_mic(go))
    lines = [r.getMessage() for r in caplog.records if "ended the session" in r.getMessage()]
    assert "(timer)" in lines[0] and "(unknown reason)" in lines[1]
    assert not any("do as I say" in line for line in lines)
