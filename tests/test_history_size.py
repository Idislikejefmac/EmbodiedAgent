"""tools/history_size.py: the history size a lane reads before asking for a clear (docs/LANE_RULES.md)."""

import importlib.util
import json

from brain.config import REPO_ROOT

_spec = importlib.util.spec_from_file_location("history_size", REPO_ROOT / "tools" / "history_size.py")
assert _spec and _spec.loader
history_size = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(history_size)


def _call(fresh, read=0, written=0, **extra):
    usage = {"input_tokens": fresh, "cache_read_input_tokens": read, "cache_creation_input_tokens": written}
    return json.dumps({"message": {"usage": usage}, **extra})


def test_the_size_is_the_input_of_the_last_main_thread_call(tmp_path):
    transcript = tmp_path / "s.jsonl"
    transcript.write_text(
        "\n".join(
            [
                _call(10, 1_000, 200),
                "not json",
                json.dumps({"message": "a string, not a call"}),
                _call(5, 90_000, 4_995),
                _call(3, 400_000, isSidechain=True),
                _call(0),
            ]
        ),
        encoding="utf-8",
    )
    assert history_size.history_tokens(transcript) == 95_000


def test_a_transcript_without_a_call_gives_no_size(tmp_path):
    transcript = tmp_path / "s.jsonl"
    transcript.write_text(json.dumps({"type": "user"}) + "\n", encoding="utf-8")
    assert history_size.history_tokens(transcript) is None


def test_the_transcript_is_found_by_id_or_as_the_newest(tmp_path):
    import os

    old, new = tmp_path / "old.jsonl", tmp_path / "new.jsonl"
    old.write_text("", encoding="utf-8")
    new.write_text("", encoding="utf-8")
    os.utime(old, (1, 1))
    assert history_size.find_transcript(tmp_path, "old") == old
    assert history_size.find_transcript(tmp_path, "missing") is None
    assert history_size.find_transcript(tmp_path, None) == new
    assert history_size.find_transcript(tmp_path / "nowhere", None) is None


def test_the_bands_match_the_lane_rules():
    assert history_size.band(149_999) == "carry on"
    assert history_size.band(150_000) == "carry on only if the next task is short"
    assert history_size.band(200_000) == "carry on only if the next task is short"
    assert history_size.band(200_001) == "hand off and ask for the clear"
    assert history_size.band(250_000).startswith("over the hard ceiling")
    rules = (REPO_ROOT / "docs" / "LANE_RULES.md").read_text(encoding="utf-8")
    assert "Under 150k" in rules and "Over 200k" in rules and "250k" in rules
