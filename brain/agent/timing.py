"""One spoken turn's times, on the brain's clock (fitness finding U2; the useful core of card P2-06 step 4).

    release -> transcript -> model request sent -> the model's first text -> its first sentence ready
            -> that sentence handed to the body -> first audio

`TurnTiming` travels with a `TurnInput`: the voice wiring (brain/talk.py) sets the release and the transcript, the
agent loop the turn id, the request and the first text, and the speech engine the last three. All shown times count from the
release of the button, which is known to one microphone chunk (80 ms) and, like first audio, to the error of the
body's clock estimate. No words are kept.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .. import obs

STEPS = (("heard_ms", "words"), ("request_ms", "model request sent"), ("first_delta_ms", "model's first text"),
         ("first_sentence_ms", "first sentence"), ("handed_ms", "handed to the body"), ("first_audio_ms", "first audio"))


# Field names avoid the word "text": the event log redacts any field named after content (brain/obs/redact.py).


@dataclass(eq=False)  # one live turn, not a value
class TurnTiming:
    utterance_id: str
    released_us: int | None = None
    text_us: int | None = None
    turn_id: str = ""
    first_text_us: int | None = None
    first_sentence_us: int | None = None
    first_audio_us: int | None = None
    outcome: str = ""  # set when the turn has ended
    speech_ended: bool = False  # the speech engine has reported this reply
    request_us: int | None = None  # the first model request was sent
    handed_us: int | None = None  # the first sentence was handed to the body

    def times(self) -> dict[str, float | None]:
        """Each step in ms from the release; None for one that did not happen (or was not reported)."""
        at = (self.text_us, self.request_us, self.first_text_us, self.first_sentence_us, self.handed_us,
              self.first_audio_us)
        start = self.released_us
        return {name: None if start is None or t is None else round((t - start) / 1000, 1)
                for (name, _), t in zip(STEPS, at, strict=True)}

    def line(self) -> str:
        times = self.times()
        return f"{self.turn_id} from release: " + ", ".join(
            f"{label} {_show(times[name])}" for name, label in STEPS)

    def emit(self, *, model: str, thinking: bool) -> None:
        fields: dict[str, Any] = dict(self.times())
        with obs.correlate(turn=self.turn_id):
            obs.emit("turn.timing", f"times of spoken turn {self.turn_id}", turn_id=self.turn_id,
                     utterance_id=self.utterance_id, outcome=self.outcome, model=model, thinking=thinking, **fields)


def summary_lines(turns: Sequence[TurnTiming], *, label: str) -> list[str]:
    """Median and worst of each step over the turns that ended `ok` (an interrupted or failed one says little)."""
    ok = [t.times() for t in turns if t.outcome == "ok"]
    if not ok:
        return []
    out = [f"times from release over {len(ok)} finished turn(s), {label}:"]
    for name, what in STEPS:
        values = [v for t in ok if (v := t[name]) is not None]
        out.append(f"  {what}: " + (f"median {_show(statistics.median(values))}, worst {_show(max(values))} "
                                    f"({len(values)} measured)" if values else "not measured"))
    return out


def _show(ms: float | None) -> str:
    return "not measured" if ms is None else f"{ms / 1000:.2f} s"


__all__ = ["STEPS", "TurnTiming", "summary_lines"]
