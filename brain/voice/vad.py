"""Voice-activity detection (card P2-03, docs/vad.md): how likely one short frame of audio is to be speech.

The segmenter (brain/voice/segmenter.py) depends only on the small `Vad` interface below, so tests use a fake
and never need the model. `SileroVad` is the real one: the Silero VAD ONNX model (MIT licence) run with
onnxruntime on the CPU, no PyTorch. Its file is checked against the pinned SHA-256 before every load
(brain/voice/vadmodel.py).

Silero at 16 kHz takes exactly 512 new samples (32 ms) per call, plus the last 64 samples of the previous frame
as context, and carries a small recurrent state from call to call; `reset()` clears both. The same frames in the
same order give the same probabilities: nothing here reads a clock.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, NewType, Protocol

from ..limits import AUDIO_IN_RATE_HZ
from .vadmodel import VadModelError, load_verified_model

FRAME_SAMPLES = 512  # what Silero takes per call at 16 kHz (a fixed property of the model, not a tuning value)
FRAME_BYTES = FRAME_SAMPLES * 2
CONTEXT_SAMPLES = 64  # the tail of the previous frame Silero sees in front of each new one (16 kHz)
STATE_SHAPE = (2, 1, 128)
VadFrame = NewType("VadFrame", bytes)  # exactly FRAME_BYTES of 16 kHz mono s16le; made by the segmenter
DEFAULT_ROOT = Path(__file__).resolve().parent.parent.parent / "data" / "models" / "vad"


class Vad(Protocol):
    """One speech probability per frame of FRAME_SAMPLES 16 kHz mono s16le samples."""

    def reset(self) -> None:
        """Forget everything heard so far (a new stream, or audio that is not contiguous with the last frame)."""

    def probability(self, frame: VadFrame) -> float:
        """The chance, 0 to 1, that this frame is speech. `frame` is exactly FRAME_BYTES bytes."""


class VadUnavailable(RuntimeError):
    """The real model cannot be used (not installed, failed its check, or onnxruntime is missing)."""


class SileroVad:
    """The Silero VAD ONNX model on onnxruntime, single-threaded on the CPU."""

    def __init__(self, root: Path = DEFAULT_ROOT) -> None:
        try:
            model = load_verified_model(root)
        except VadModelError as e:
            raise VadUnavailable(str(e)) from None
        try:
            import numpy as np  # lazy: the [stt] extra; tests with a fake VAD never import it
            import onnxruntime as ort
        except ImportError as e:
            raise VadUnavailable(f"onnxruntime and numpy are needed for the voice-activity model ({e.name} is "
                                 'missing; pip install -e ".[stt]")') from None
        self._np: Any = np
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        try:
            self._session: Any = ort.InferenceSession(model, sess_options=opts, providers=["CPUExecutionProvider"])
        except Exception as e:  # broad-except: onnxruntime raises its own types for a bad model; one message, no trace
            raise VadUnavailable(f"onnxruntime could not load the voice-activity model ({type(e).__name__})") from None
        names = {i.name for i in self._session.get_inputs()}
        if names != {"input", "state", "sr"}:
            raise VadUnavailable(f"the voice-activity model has unexpected inputs {sorted(names)}")
        self._sr = np.array(AUDIO_IN_RATE_HZ, dtype=np.int64)
        self._state: Any = None
        self._context: Any = None
        self.reset()

    def reset(self) -> None:
        np = self._np
        self._state = np.zeros(STATE_SHAPE, dtype=np.float32)
        self._context = np.zeros(CONTEXT_SAMPLES, dtype=np.float32)

    def probability(self, frame: VadFrame) -> float:
        if len(frame) != FRAME_BYTES:
            raise ValueError(f"a VAD frame is {FRAME_BYTES} bytes, not {len(frame)}")
        np = self._np
        x = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768.0
        inp = np.concatenate([self._context, x])[np.newaxis, :]
        out, state = self._session.run(None, {"input": inp, "state": self._state, "sr": self._sr})
        self._state = state
        self._context = inp[0, -CONTEXT_SAMPLES:]
        p = float(out.reshape(-1)[0])
        return min(1.0, max(0.0, p)) if math.isfinite(p) else 0.0
