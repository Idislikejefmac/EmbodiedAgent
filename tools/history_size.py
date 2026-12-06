"""How large is this Claude Code session's history? Used by a lane to decide when to ask for a clear.

Reads only the token counts from the session's own transcript (docs/LANE_RULES.md, "When to ask for a clear").
The size is the input of the most recent model call: fresh, cache-read and cache-written tokens together.

    .venv\\Scripts\\python tools\\history_size.py            this session (or the newest one in this project)
    .venv\\Scripts\\python tools\\history_size.py <id>       a session by id
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# The bands of docs/LANE_RULES.md, in tokens. Change them there and here together.
CARRY_ON_BELOW = 150_000
HAND_OFF_ABOVE = 200_000
HARD_CEILING = 250_000


def project_folder(repo_root: Path = REPO_ROOT) -> Path:
    """Where Claude Code keeps this project's transcripts: the repo path with every other character made a dash."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(repo_root))


def find_transcript(folder: Path, session_id: str | None) -> Path | None:
    if session_id:
        named = folder / f"{session_id}.jsonl"
        return named if named.is_file() else None
    transcripts = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    return transcripts[-1] if transcripts else None


def history_tokens(transcript: Path) -> int | None:
    """Input tokens of the last main-thread model call, or None when the transcript records no call."""
    latest: int | None = None
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("isSidechain"):
                continue  # a subagent's context is not this session's history
            message = entry.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            if not isinstance(usage, dict):
                continue
            total = sum(
                value
                for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
                if isinstance(value := usage.get(key), int)
            )
            if total > 0:
                latest = total
    return latest


def band(tokens: int) -> str:
    if tokens >= HARD_CEILING:
        return "over the hard ceiling: hand off at the next safe point, even inside a task"
    if tokens > HAND_OFF_ABOVE:
        return "hand off and ask for the clear"
    if tokens >= CARRY_ON_BELOW:
        return "carry on only if the next task is short"
    return "carry on"


def main(argv: list[str]) -> int:
    session_id = argv[1] if len(argv) > 1 else os.environ.get("CLAUDE_CODE_SESSION_ID")
    transcript = find_transcript(project_folder(), session_id)
    if transcript is None and len(argv) <= 1:
        transcript = find_transcript(project_folder(), None)
    tokens = history_tokens(transcript) if transcript else None
    if tokens is None:
        print("unknown: no transcript with token counts found; ask Jeff to run /context")
        return 1
    print(f"{round(tokens / 1000)}k: {band(tokens)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
