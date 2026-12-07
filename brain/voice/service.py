"""One utterance to text, with one retry and a spoken fallback (card P2-04 step 8).

`UtteranceTranscriber.transcribe()` feeds the chunks of one utterance to an engine and waits for the result, each
attempt bounded by STT_UTTERANCE_TIMEOUT_S (a hung engine is cancelled, never waited for). On an engine error or a
timeout it tries once more; if that fails too it says "I didn't catch that." through `Body.speak_text` and returns
None. A bad-audio refusal is not retried (the same audio would fail the same way). Body-agnostic: only the Body
interface. The agent loop can reuse it later; today `LiveDecoder` (mic-check) does.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence

from .. import obs
from ..body.base import Body
from ..body.types import AudioChunk
from ..limits import STT_UTTERANCE_ATTEMPTS, STT_UTTERANCE_TIMEOUT_S, UTTERANCE_ID_MAX_CHARS
from .stt import SttBadAudio, SttCancelled, SttEngine, SttError, SttResult

STT_DIDNT_CATCH = "I didn't catch that."  # spoken through Body.speak_text when every attempt fails


class UtteranceTranscriber:
    def __init__(self, engine: SttEngine, body: Body | None = None, *, timeout_s: float = STT_UTTERANCE_TIMEOUT_S,
                 attempts: int = STT_UTTERANCE_ATTEMPTS, clock: Callable[[], float] = time.monotonic) -> None:
        self._engine, self._body, self._timeout_s, self._attempts, self._clock = engine, body, timeout_s, attempts, clock
        self.last_error = ""  # "Name: message" of the last failed attempt

    async def transcribe(self, uid: str, chunks: Sequence[AudioChunk]) -> SttResult | None:
        """The result, or None after the attempts failed (and the body was told to say it did not catch that)."""
        for attempt in range(1, self._attempts + 1):
            try:
                self._engine.start(uid)
                for chunk in chunks:
                    self._engine.feed(chunk)
                return await asyncio.wait_for(self._engine.finish(), self._timeout_s)
            except TimeoutError:
                self._failed(uid, attempt, "SttTimeout", f"no result within {self._timeout_s:g} s")
            except SttCancelled:
                self._clear()  # never leave the engine's utterance open for the next caller
                raise
            except SttError as e:
                self._failed(uid, attempt, type(e).__name__, str(e))
                if isinstance(e, SttBadAudio):
                    self._clear()  # an open utterance would make the NEXT utterance's first start fail
                    break
            except BaseException:  # broad-except: not handled here, only the engine is cleared before it propagates
                self._clear()
                raise
            self._clear()  # clear a hung or failed utterance before the next try
        await self._say_didnt_catch(uid)
        return None

    def _clear(self) -> None:
        try:
            self._engine.cancel()
        except SttError:  # swallowed: clearing a failed utterance; the next attempt starts clean anyway
            pass

    def _failed(self, uid: str, attempt: int, name: str, message: str) -> None:
        self.last_error = f"{name}: {message}"
        obs.emit("speech.stt_retry", "an utterance could not be transcribed", level="WARNING", utterance_id=uid,
                 attempt=attempt, of=self._attempts, code=name, will_retry=attempt < self._attempts and name != "SttBadAudio")

    async def _say_didnt_catch(self, uid: str) -> None:
        if self._body is None:
            return
        try:
            await self._body.speak_text(STT_DIDNT_CATCH, utterance_id=f"catch-{uid}"[:UTTERANCE_ID_MAX_CHARS],
                                        interrupt=True)
        except Exception as e:  # broad-except: a body that cannot speak must not stop the listening
            obs.emit("speech.stt_retry", "the 'I didn't catch that' line could not be spoken", level="WARNING",
                     utterance_id=uid, code=type(e).__name__)
