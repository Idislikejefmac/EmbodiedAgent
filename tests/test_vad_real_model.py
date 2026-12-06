"""Card P2-03: the REAL Silero VAD model on onnxruntime. Deselected in every normal run.

    .\\.venv\\Scripts\\python -m pytest tests\\test_vad_real_model.py --run-real-model

They need the model fetched once (python tools/fetch_vad_model.py). Local files only, no network. Test speech is
made by Windows' built-in SAPI synthesiser (the fixture in tests/test_stt_real_model.py): no real person, nothing
committed; without SAPI the speech tests skip.
"""

from __future__ import annotations

import random
import shutil
import struct
from pathlib import Path

import pytest
from test_stt_real_model import SENTENCES, speech  # noqa: F401  (the SAPI fixture)

from brain.body.types import AudioChunk
from brain.voice import vadmodel as vm
from brain.voice.segmenter import EndReason, Mode, Settings, UtteranceEnded, segment_chunks
from brain.voice.vad import DEFAULT_ROOT, FRAME_BYTES, SileroVad, VadUnavailable

pytestmark = [pytest.mark.real_model]

SILENCE_1S = b"\0\0" * 16000


def chunks_of(pcm: bytes, *, ptt: bool = False) -> list[AudioChunk]:
    out = []
    for seq, at in enumerate(range(0, len(pcm) - len(pcm) % 2560, 2560)):
        out.append(AudioChunk(1, seq, 16000, 1, pcm[at:at + 2560], 1_000_000 + seq * 80_000, ptt=ptt))
    return out


def probabilities(vad: SileroVad, pcm: bytes) -> list[float]:
    vad.reset()
    return [vad.probability(pcm[i:i + FRAME_BYTES]) for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]


def test_the_installed_model_matches_its_pins() -> None:
    assert len(vm.load_verified_model(DEFAULT_ROOT)) == vm.PINNED[vm.MODEL_FILE][1]


def test_one_changed_byte_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "vad"
    shutil.copytree(DEFAULT_ROOT, root)
    model = root / vm.FOLDER / vm.MODEL_FILE
    data = bytearray(model.read_bytes())
    data[len(data) // 2] ^= 1
    model.write_bytes(bytes(data))
    with pytest.raises(VadUnavailable, match="SHA-256"):
        SileroVad(root)


def test_the_probability_rises_on_speech_and_falls_on_silence(speech: list[bytes]) -> None:  # noqa: F811
    vad = SileroVad()
    silent = probabilities(vad, SILENCE_1S)
    rng = random.Random(7)
    hiss = struct.pack("<16000h", *(rng.randint(-60, 60) for _ in range(16000)))
    talk = probabilities(vad, speech[0])
    assert max(silent) < 0.1 and max(probabilities(vad, hiss)) < 0.5
    assert max(talk) > 0.9 and sum(p >= 0.5 for p in talk) > len(talk) // 3


def test_hands_free_cuts_five_spoken_sentences_into_five_utterances(speech: list[bytes]) -> None:  # noqa: F811
    pcm = SILENCE_1S + b"".join(s + SILENCE_1S for s in speech)
    events = segment_chunks(chunks_of(pcm), SileroVad(), Settings(mode=Mode.HANDS_FREE))
    kept = [e for e in events if isinstance(e, UtteranceEnded) and e.kept]
    assert len(kept) == len(SENTENCES) and all(e.reason is EndReason.END_SILENCE for e in kept)


def test_push_to_talk_keeps_one_utterance_across_pauses_and_replay_is_identical(speech: list[bytes]) -> None:  # noqa: F811
    held = b"".join(s + SILENCE_1S for s in speech[:3])
    chunks = chunks_of(SILENCE_1S) + chunks_of(held, ptt=True) + chunks_of(SILENCE_1S)
    chunks = [AudioChunk(1, i, 16000, 1, c.data, 1_000_000 + i * 80_000, ptt=c.ptt) for i, c in enumerate(chunks)]
    a = segment_chunks(chunks, SileroVad())
    b = segment_chunks(chunks, SileroVad())
    (end,) = [e for e in a if isinstance(e, UtteranceEnded)]
    assert end.reason is EndReason.RELEASED and end.kept
    assert [e.to_json() for e in a] == [e.to_json() for e in b]
