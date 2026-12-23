"""The work of tools/latency_report.py (card P2-06): the spoken turns' marks out of events, and the report.

Events come from files, so every value is treated as untrusted. Nothing here opens a file or writes one.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..agent.timing import STEPS
from ..limits import (LATENCY_ID_MAX_CHARS, LATENCY_MODEL_MAX_CHARS, LATENCY_OUTCOME_MAX_CHARS,
                      LATENCY_REPORT_TURNS_MAX)
from .events import without_run
from .redact import clean_text
from .viewer import _epoch

MARKS = tuple(name for name, _ in STEPS)
SHORT = {"heard_ms": "words", "request_ms": "request", "first_delta_ms": "1st text", "first_sentence_ms": "sentence",
         "handed_ms": "handed", "first_audio_ms": "audio"}
STAGES = (("speech to text", None, "heard_ms"), ("words to model request", "heard_ms", "request_ms"),
          ("model's first text", "request_ms", "first_delta_ms"),
          ("first sentence written", "first_delta_ms", "first_sentence_ms"),
          ("hand-off to the body", "first_sentence_ms", "handed_ms"),
          ("body starts speaking", "handed_ms", "first_audio_ms"),
          ("OVERALL release to first audio", None, "first_audio_ms"))


@dataclass
class Turn:
    run: str
    turn_id: str
    when: float
    outcome: str
    model: str
    marks: dict[str, float | None]
    cut: bool = False  # its speech was cancelled

    @property
    def counted(self) -> bool:
        return self.outcome == "ok" and not self.cut


def _number(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    try:
        x = float(v)
    except OverflowError:
        return None
    return x if math.isfinite(x) else None


def collect(events: Iterable[Mapping[str, Any]], *, run: str | None = None, since: float | None = None,
            until: float | None = None) -> tuple[list[Turn], dict[str, tuple[float, float]]]:
    """The spoken turns selected (oldest first, at most LATENCY_REPORT_TURNS_MAX) and, per run, the last clock
    estimate (offset_ms, best_rtt_ms). With neither a run nor a time, the newest run that has a turn."""
    turns: dict[tuple[str, str], Turn] = {}
    cancelled: deque[tuple[str, str]] = deque(maxlen=4 * LATENCY_REPORT_TURNS_MAX)
    clocks: dict[str, tuple[float, float]] = {}
    for e in events:
        etype, f, rid = e.get("type"), e.get("f"), e.get("run")
        if not isinstance(f, dict) or not isinstance(rid, str) or (run is not None and rid != run):
            continue
        if etype == "clock.estimate":
            offset, rtt = _number(f.get("offset_ms")), _number(f.get("best_rtt_ms"))
            if offset is not None and rtt is not None:
                clocks[rid] = (offset, rtt)
        elif etype == "speech.reply_end" and f.get("cancelled") is True and isinstance(f.get("reply_id"), str):
            cancelled.append((rid, f["reply_id"]))
        elif etype == "turn.timing" and isinstance(f.get("turn_id"), str):
            when = _epoch(e.get("ts"))
            if when is None or (since is not None and when < since) or (until is not None and when > until):
                continue
            turns[rid, f["turn_id"]] = Turn(rid, f["turn_id"], when, str(f.get("outcome")), str(f.get("model")),
                                            {m: _number(f.get(m)) for m in MARKS})
            while len(turns) > LATENCY_REPORT_TURNS_MAX:
                turns.pop(next(iter(turns)))
    for key in cancelled:
        if key in turns:
            turns[key].cut = True
    out = sorted(turns.values(), key=lambda t: t.when)
    if out and run is None and since is None and until is None:
        out = [t for t in out if t.run == out[-1].run]
    return out, clocks


def p90(values: Sequence[float]) -> float:
    """Nearest rank: the smallest value that at least 90% of the values do not exceed."""
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * 9 / 10) - 1]


def _cell(ms: float | None) -> str:
    return "-" if ms is None else f"{ms:.0f}"


def report(turns: Sequence[Turn], clocks: Mapping[str, tuple[float, float]]) -> list[str]:
    if not turns:
        return ["no spoken turns (turn.timing events) found"]
    runs = list(dict.fromkeys(t.run for t in turns))
    models = sorted({clean_text(t.model, LATENCY_MODEL_MAX_CHARS) for t in turns})
    out = [f"{len(turns)} spoken turn(s), run(s) {', '.join(clean_text(r, LATENCY_ID_MAX_CHARS) for r in runs)}; "
           f"model(s) {', '.join(models)}",
           "", "Per turn, ms from the button's release ('-': did not happen or not reported):",
           f"  {'turn':<10}" + "".join(f"{SHORT[m]:>10}" for m in MARKS) + "  outcome"]
    for t in turns:
        name = clean_text(without_run(t.turn_id, t.run), LATENCY_ID_MAX_CHARS)
        out.append(f"  {name:<10}" + "".join(f"{_cell(t.marks[m]):>10}" for m in MARKS)
                   + f"  {clean_text(t.outcome, LATENCY_OUTCOME_MAX_CHARS)}" + (" (speech cut off)" if t.cut else ""))
    counted = [t for t in turns if t.counted]
    out += ["", f"Per stage over {len(counted)} finished turn(s); {len(turns) - len(counted)} interrupted or failed "
            "left out:", f"  {'stage (ms)':<32}{'median':>8}{'p90':>8}{'turns':>7}"]
    for label, start, end in STAGES:
        values = [b - a for t in counted
                  if (b := t.marks[end]) is not None and (a := 0.0 if start is None else t.marks[start]) is not None]
        out.append(f"  {label:<32}" + (f"{statistics.median(values):>8.0f}{p90(values):>8.0f}" if values
                                       else f"{'-':>8}{'-':>8}") + f"{len(values):>7}")
    complete = sum(all(t.marks[m] is not None for m in MARKS) for t in counted)
    out += ["", f"All marks present: {complete} of {len(counted)} finished turn(s)."]
    for m in MARKS:
        missing = sum(t.marks[m] is None for t in counted)
        if missing:
            out.append(f"  missing '{SHORT[m]}' in {missing}")
    out.append("")
    for r in runs:
        if r in clocks:
            offset, rtt = clocks[r]
            out.append(f"Clock estimate, run {clean_text(r, LATENCY_ID_MAX_CHARS)}: offset {offset:.1f} ms, round trip {rtt:.1f} ms; "
                       f"body times (first audio, release) may be off by about {rtt / 2:.1f} ms.")
        else:
            out.append(f"Clock estimate, run {clean_text(r, LATENCY_ID_MAX_CHARS)}: none in the events; the error of body times "
                       "(first audio, release) is unknown.")
    out.append("The release is also only known to one microphone chunk (80 ms). No speaker-id mark yet.")
    return out
