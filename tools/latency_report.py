"""Where each spoken turn's time went (card P2-06; docs/agent_loop.md "Latency report").

    python tools/latency_report.py                       # the newest run that has spoken turns
    python tools/latency_report.py --run r-20261223-101500-ab12
    python tools/latency_report.py --since 2h [--until 2026-12-23T18:00]
    python tools/latency_report.py --logs PATH           # another data folder's logs (profiles)

It reads only the event files (`events-*.jsonl`, through the viewer's reader, which treats them as untrusted) and
writes nothing. The marks come from `turn.timing` events (brain/agent/timing.py), in ms from the release of the
push-to-talk button: the release stands for the plan's speech_end and utterance_ended. speaker_id_done has no source
yet (card P3-07), and the body speaks the text itself, so there is no tts_first_chunk mark.

Medians and 90th percentiles are over turns that ended `ok` and whose speech was not cut off.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from brain.obs.latency import collect, report  # noqa: E402
from brain.obs.viewer import Counts, event_files, parse_since, read_events  # noqa: E402


def main(argv: list[str] | None = None, out: Callable[[str], None] = print) -> int:
    p = argparse.ArgumentParser(description="Per-turn and per-stage times of spoken turns, from the event files.")
    p.add_argument("--logs", type=Path, default=REPO / "data" / "logs", help="folder of events-*.jsonl (or one file)")
    p.add_argument("--run", help="only this run id")
    p.add_argument("--since", help="only turns after this: 10s, 5m, 2h, 1d ago, or a time like 2026-12-23T10:00")
    p.add_argument("--until", help="only turns before this (same forms)")
    args = p.parse_args(argv)
    try:
        since = None if args.since is None else parse_since(args.since)
        until = None if args.until is None else parse_since(args.until)
    except ValueError as e:
        out(f"latency_report: {str(e).replace('--since', '--since and --until')}")
        return 2
    files = [args.logs] if args.logs.is_file() else event_files(args.logs)
    counts = Counts()
    turns, clocks = collect(read_events(files, counts), run=args.run, since=since, until=until)
    for line in report(turns, clocks):
        out(line)
    if counts.skipped_bad:
        out(f"{counts.skipped_bad} unreadable line(s) or file(s) skipped")
    return 0 if turns else 1


if __name__ == "__main__":
    sys.exit(main())
