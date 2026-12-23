"""tools/latency_report.py and the marks of card P2-06, against talk with the stand-in model on SimBody: no network,
no device, no spend."""

from __future__ import annotations

import json

import pytest

from brain import obs
from brain.limits import (LATENCY_ID_MAX_CHARS, LATENCY_MODEL_MAX_CHARS, LATENCY_OUTCOME_MAX_CHARS,
                          LATENCY_REPORT_TURNS_MAX)
from brain.obs import latency as L
from tests.test_talk import talk_run, timed, until
from tools import latency_report as R


def _say_two(body, out, stop):
    async def script():
        await until(lambda: body.streams)
        for n in (1, 2):
            body.say()
            await until(lambda: len(timed(out)) >= n)
        stop.set()

    return script()


def test_a_stand_in_talk_leaves_every_mark_in_the_event_files(tmp_path, monkeypatch):
    obs.LOG.ring.clear()  # start_files writes the ring first: keep other tests' turns out
    code, _, events, _ = talk_run(tmp_path, monkeypatch, _say_two)
    assert code == 0
    logs = next(tmp_path.rglob("events-*.jsonl")).parent
    lines: list[str] = []
    assert R.main(["--logs", str(logs)], out=lines.append) == 0
    text = "\n".join(lines)
    assert "2 spoken turn(s)" in text and "All marks present: 2 of 2 finished turn(s)." in text, text
    assert "OVERALL release to first audio" in text and "Clock estimate" in text
    for e in events:
        if e["type"] == "turn.timing":
            f = e["f"]
            assert f["heard_ms"] <= f["request_ms"] <= f["first_delta_ms"] <= f["first_sentence_ms"] <= f["handed_ms"]
            assert f["handed_ms"] <= f["first_audio_ms"]
    run_id = obs.LOG.run_id
    assert R.main(["--logs", str(logs), "--run", run_id], out=lambda s: None) == 0
    assert R.main(["--logs", str(logs), "--run", "r-20000101-000000-0000"], out=lambda s: None) == 1
    assert R.main(["--logs", str(logs), "--until", "2000-01-01T00:00"], out=lambda s: None) == 1


def _event(run, turn, ts, etype="turn.timing", **f):
    base = {"turn_id": turn, "outcome": "ok", "model": "m", **{m: 100.0 for m in L.MARKS}} if etype == "turn.timing" else {}
    return {"type": etype, "run": run, "ts": ts, "f": {**base, **f}}


def test_interrupted_turns_are_left_out_of_the_medians_and_the_newest_run_is_the_default():
    old, new = "r-20261223-100000-aaaa", "r-20261223-110000-bbbb"
    events = [_event(old, "t0", "2026-12-23T10:00:00Z")]
    events += [_event(new, f"{new}-t-{i}", f"2026-12-23T11:00:{i:02d}Z", first_audio_ms=1000.0 * i)
               for i in range(1, 11)]
    events += [_event(new, "x", "2026-12-23T11:01:00Z", outcome="cancelled", first_audio_ms=90000.0),
               _event(new, "y", "2026-12-23T11:01:01Z", first_audio_ms=90000.0),
               _event(new, "", "2026-12-23T11:01:02Z", "speech.reply_end", cancelled=True, reply_id="y"),
               _event(new, "", "2026-12-23T11:01:03Z", "clock.estimate", offset_ms=5.0, best_rtt_ms=20.0)]
    turns, clocks = L.collect(events)
    assert len(turns) == 12 and sum(t.counted for t in turns) == 10 and clocks[new] == (5.0, 20.0)
    overall = next(line for line in L.report(turns, clocks) if "OVERALL" in line)
    assert overall.split()[-3:] == ["5500", "9000", "10"]
    assert len(L.collect(events, since=0.0)[0]) == 13


def test_damaged_and_hostile_lines_are_skipped_not_fatal(tmp_path):
    path = tmp_path / "events-x-0001.jsonl"
    bad = _event("r", "t\x1b[2J", "2026-12-23T10:00:00Z", heard_ms="soon", request_ms=True, first_audio_ms=10**400)
    path.write_bytes(b"not json\n" + json.dumps(bad).encode() + b"\n" + b'{"type":"turn.timing","f":3}\n')
    lines: list[str] = []
    assert R.main(["--logs", str(tmp_path)], out=lines.append) == 0
    text = "\n".join(lines)
    assert "\x1b" not in text and "unreadable line(s)" in text and "missing 'words' in 1" in text
    assert R.main(["--since", "yesterday"], out=lines.append) == 2


def test_long_names_from_the_files_are_cut_in_the_report():
    turns, clocks = L.collect([_event("r" * 500, "t" * 500, "2026-12-23T10:00:00Z", model="m" * 500, outcome="o" * 500)])
    text = "\n".join(L.report(turns, clocks))
    for letter, limit in (("r", LATENCY_ID_MAX_CHARS), ("t", LATENCY_ID_MAX_CHARS), ("m", LATENCY_MODEL_MAX_CHARS),
                          ("o", LATENCY_OUTCOME_MAX_CHARS)):
        assert letter * limit + "..." in text and letter * (limit + 1) not in text, letter


@pytest.mark.parametrize("extra", [-1, 0, 1])
def test_only_the_newest_turns_up_to_the_limit_are_kept(extra):
    n = LATENCY_REPORT_TURNS_MAX + extra
    turns, _ = L.collect(_event("r", f"t{i}", "2026-12-23T10:00:00Z") for i in range(n))
    assert len(turns) == min(n, LATENCY_REPORT_TURNS_MAX) and turns[-1].turn_id == f"t{n - 1}"
