"""`python -m brain talk`: press, speak, release, and hear the answer (docs/agent_loop.md, "Talk").

    python -m brain talk --body phone                # the real model: key, [models] allow_live_calls, [caps]
    python -m brain talk --body phone --stand-in     # a stand-in answers: no key, no network, no spend

The wiring of `mic-check --reply` with the real model of `chat --live`: push-to-talk segmenter -> local speech to text ->
agent loop -> replies streamed to the body a sentence at a time; a press while it talks (or thinks) stops it. It runs until
Ctrl+C, `/quit` typed here, or TALK_MAX_S. A body that goes away and comes back is listened to again.

Words are never answered over the person's next ones: if the button went down again before their answer began, they are
held and joined to the next utterance, one model call for both.

Every safeguard is the agent loop's own and unchanged: `chat.live_model`'s start checks, the persisted spend guard, the
egress guard, the tool allowlist (what is spoken is APP-channel content) and no picture without approval at this console.
Audio is never written. With `[logging] full_prompts` the words go to the private prompt capture, as in `chat --live`.
Each turn's times are printed and emitted as `turn.timing` (brain/agent/timing.py).

The parts are put together in brain/companion.py, as for `chat`. Lines typed here are read only so that the brain can ask
this computer a question (`Console.ask`), such as whether a picture may go to the model; typed words are not sent to the agent (`chat` does that).

Body-agnostic: only the Body interface.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

from . import obs
from .agent.budget import PriceError, speech_usage_line
from .agent.loop import Agent, PromptError, TurnInput
from .agent.model import ModelClient
from .agent.scripted import StandInReplyModel
from .agent.timing import TurnTiming, summary_lines
from .agent.tools import InputSource
from .body.base import Body, NotSupported
from .body.types import AudioChunk
from .companion import (Companion, Console, StartRefused, build_companion, live_model, load_basics, printable,
                        stdin_source)
from .config import Config
from .limits import (CONSOLE_MAX_CHARS, SEGMENT_STALL_S, TALK_CHUNK_FAILURES_MAX, TALK_MAX_S, TALK_RETRY_S,
                     TALK_STOP_WAIT_S, TALK_TIMINGS_KEPT)
from .transport.protocol import now_us
from .voice.duplex import SpeakingGate, VoicePipeline, run_follow, stop_follow
from .voice.miccheck import LiveDecoder
from .voice.segmenter import EndReason, Segmenter, SegmentEvent, SpeechStarted, UtteranceEnded
from .voice.stt import SttEngine
from .vision.approval import Show
from .voice.tts import SentenceSpeech

log = logging.getLogger("brain.talk")

LIVE_CALLS_OFF = ("talk: paid model calls are switched off; set [models] allow_live_calls = true in config.toml to allow "
                  "them (spend is capped by [caps]), or add --stand-in to try it free")

READY = "ready: hold the button, speak, let go. Ctrl+C stops"
HELP = "typed here: /quit stops. Typed words are not sent to the agent; hold the button and speak"


@contextlib.contextmanager
def stop_on_signal(stop: asyncio.Event) -> Iterator[None]:
    """Ctrl+C (and a polite kill) sets `stop`; a second Ctrl+C interrupts at once."""
    loop = asyncio.get_running_loop()

    def on_signal(signum: int, frame: object) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        loop.call_soon_threadsafe(stop.set)

    previous: dict[signal.Signals, Any] = {}
    for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            with contextlib.suppress(ValueError, OSError):  # no handler for this signal here (not the main thread, or Windows)
                previous[sig] = signal.signal(sig, on_signal)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


class TalkSession:
    """Microphone in, answers out, over an agent whose speech is `self.speech`. `listen()` runs until cancelled."""

    def __init__(self, agent: Agent, body: Body, seg: Segmenter, engine: SttEngine, *, live: bool, thinking: bool,
                 out: Callable[[str], None] = print):
        self.agent, self.body, self.out = agent, body, out
        self.live, self.thinking = live, thinking
        self.gate = SpeakingGate()
        self.speech = SentenceSpeech(body, self.gate.wrap_say(agent.speak_line), on_cancel=self.gate.note_cancel,
                                     on_reply_end=self._speech_ended)
        self.speech.on_first_sent = self._sentence_handed
        agent.speech = self.speech
        self.pipeline = VoicePipeline(seg, self.gate, self._submit, interrupt=self._interrupt, show=self._segment, out=out)
        self.decoder = LiveDecoder(engine, out=out, on_text=self.pipeline.guard(self.answer), body=body)
        self.timings: deque[TurnTiming] = deque(maxlen=TALK_TIMINGS_KEPT)  # finished turns, oldest first
        self._waiting: list[TurnTiming] = []  # turns whose end or speech report is still to come
        self._released: dict[str, int] = {}  # utterance id -> when the button was let go
        self._last_release_us: int | None = None
        self._ptt = False
        self._button_up = asyncio.Event()
        self._button_up.set()
        self._newest = ""  # the utterance begun last: words of an older one are held for it, not answered
        self._held: list[str] = []  # words waiting to be joined to the next utterance (at most CONSOLE_MAX_CHARS)
        self._chunk_failures = 0
        self._turn_lock = asyncio.Lock()
        self.stopping = False

    # ---- microphone ------------------------------------------------------------------------------------------

    async def listen(self) -> None:
        """Keep a microphone stream open whenever the body is there; every chunk goes to the segmenter."""
        said = ""
        failed_in_a_row = 0

        def say_once(text: str) -> None:
            nonlocal said
            if text != said:
                self.out(text)
                said = text

        while True:
            if not await self.body.wait_connected(TALK_RETRY_S):
                say_once("waiting for the body to connect")
                continue
            try:
                stream = self.body.audio_in_stream()
            except NotSupported as e:
                say_once(f"the body offers no microphone ({e}): allow the microphone on it, then connect it again")
                await asyncio.sleep(TALK_RETRY_S)
                continue
            say_once(READY)
            try:
                while True:
                    try:
                        chunk = await asyncio.wait_for(anext(stream), SEGMENT_STALL_S)
                    except TimeoutError:
                        self.pipeline.stall()
                        if not self.body.connected:
                            say_once("the body went away; waiting for it to come back")
                        continue
                    except StopAsyncIteration:
                        break
                    say_once(READY)
                    try:
                        self.push(chunk)
                        failed_in_a_row = 0
                    except Exception as e:  # broad-except: one bad chunk must not end the session
                        failed_in_a_row += 1
                        self._chunk_failed(e)
                        if failed_in_a_row >= TALK_CHUNK_FAILURES_MAX:
                            raise
            finally:
                await stream.aclose()
                self._set_button(False)
                if not self.stopping:
                    self._close_utterance()
            say_once("the body stopped its microphone; opening it again")
            await asyncio.sleep(TALK_RETRY_S)

    def push(self, chunk: AudioChunk) -> None:
        if self._ptt and not chunk.ptt:
            self._last_release_us = chunk.t_us  # the button is a level on each chunk: known to one chunk
        self._set_button(chunk.ptt)
        self.pipeline.push(chunk)

    def _set_button(self, down: bool) -> None:
        self._ptt = down
        if down:
            self._button_up.clear()
        else:
            self._button_up.set()

    def _chunk_failed(self, e: Exception) -> None:
        """A chunk could not be processed: end the open utterance with what it has, and say so (ever more rarely)."""
        self._chunk_failures += 1
        n = self._chunk_failures
        if n & (n - 1) == 0:  # the 1st, 2nd, 4th, 8th...
            log.warning("a microphone chunk could not be processed (%s); %d so far", type(e).__name__, n)
            self.out(f"a piece of sound could not be processed ({type(e).__name__}; {n} so far); still listening")
        self._close_utterance()

    def _close_utterance(self) -> None:
        try:
            self.pipeline.end_of_stream()
        except Exception as e:  # broad-except: the voice-activity model may be what is broken; listening goes on
            log.warning("the open utterance could not be closed (%s)", type(e).__name__)

    def _segment(self, ev: SegmentEvent) -> None:
        if isinstance(ev, SpeechStarted):
            self._newest = ev.utterance_id
        if not isinstance(ev, UtteranceEnded):
            return
        if not ev.kept:
            self.out(f"{ev.utterance_id}: too short, ignored")
            return
        if ev.forced:
            self.out(f"{ev.utterance_id}: cut at the longest utterance; the rest is not heard until the next press")
        released = self._last_release_us if ev.reason is EndReason.RELEASED else None
        self._released[ev.utterance_id] = ev.t_end_us if released is None else released
        while len(self._released) > TALK_TIMINGS_KEPT:  # those never turned into text
            self._released.pop(next(iter(self._released)))

    def _submit(self, uid: str, chunks: list[AudioChunk]) -> None:
        self.decoder.submit(uid, chunks)

    # ---- one answer ------------------------------------------------------------------------------------------

    async def answer(self, uid: str, text: str) -> None:
        timing = TurnTiming(uid, self._released.pop(uid, None), now_us())
        if not text.strip():
            return
        async with self._turn_lock:  # the agent serialises turns too; here a waiting one can still be dropped at the stop
            if uid == self._newest:
                await self._button_up.wait()  # cut at the longest utterance with the button still down
            if self.stopping:
                return
            if self._newest and uid != self._newest:  # the button went down again since: the person is not finished
                self._held.append(text)
                self.out(f"{uid}: you spoke again before the answer began; joined to your next words")
                self._joined("")
                return
            text = self._joined(text)
            self._held.clear()
            for t in [t for t in self._waiting if t.outcome]:  # an answer whose speech was never reported
                self._maybe_timed(t, final=True)
            self._waiting.append(timing)
            r = await self.agent.run_turn(TurnInput(text, InputSource.BODY, timing=timing))
        if r.outcome == "cancelled":
            self.out(f"{uid}: answer interrupted")
        else:
            self.out(f"agent> {printable(r.reply)}")
        spend = self.agent.guard.summary() if self.live else "stand-in: no spend"
        self.out(f"  [{r.turn_id} {r.outcome}{f' ({r.code})' if r.code else ''}; {r.tool_calls} tool call(s)] "
                 + (f"cost ${r.cost_usd:.6f}; " if self.live else "") + spend)
        timing.outcome = r.outcome
        self._maybe_timed(timing)

    def _joined(self, text: str) -> str:
        """The held words and then `text`, within what one turn takes: the oldest held words give way."""
        while self._held and len(" ".join([*self._held, text])) > CONSOLE_MAX_CHARS:
            self._held.pop(0)
        return " ".join([*self._held, text])

    def _sentence_handed(self, reply_id: str, at_us: int) -> None:
        for t in self._waiting:
            if t.turn_id == reply_id:
                t.handed_us = at_us
                return

    def _speech_ended(self, reply_id: str, first_ready_us: int | None, first_audio_us: int | None) -> None:
        for t in self._waiting:
            if t.turn_id == reply_id:
                t.first_sentence_us, t.first_audio_us, t.speech_ended = first_ready_us, first_audio_us, True
                self._maybe_timed(t)
                return

    def _maybe_timed(self, t: TurnTiming, *, final: bool = False) -> None:
        """Report a turn's times once both its end and its speech's end are known (`final`: with what is known)."""
        if t not in self._waiting or not (final or (t.outcome and t.speech_ended)):
            return
        self._waiting.remove(t)
        if not t.outcome:
            t.outcome = "stopped"
        self.timings.append(t)
        self.out(f"  {t.line()}")
        t.emit(model=self.agent.settings.live_model if self.live else self.agent.model.name, thinking=self.thinking)

    async def _interrupt(self) -> None:
        # The agent's own speech (model stream, queue, body), then the body's whole speech: "I didn't catch that." is
        # said straight through the body.
        await self.agent.interrupt()
        await self.body.stop(motion=False, audio=True)

    # ---- the end ---------------------------------------------------------------------------------------------

    async def close(self) -> None:
        """Stop talking and thinking now; no further model call starts. Bounded by TALK_STOP_WAIT_S a step."""
        self.stopping = True
        self._button_up.set()  # an answer waiting for the release ends now
        for step in (self._interrupt, self.pipeline.drain, self.decoder.drain, self.speech.aclose):
            try:
                await asyncio.wait_for(step(), TALK_STOP_WAIT_S)
            except Exception as e:  # broad-except: a body that is gone, or a stuck decode, must not stop the clean-up
                log.info("stopping: %s", type(e).__name__)
        for t in list(self._waiting):
            self._maybe_timed(t, final=True)


async def _typed(console: Console, stop: asyncio.Event) -> None:
    """What is typed while talking and answers no question. The end of input does not end the talk."""
    async for line in console.lines():
        words = (line or "").strip()
        if words in ("/quit", "/exit"):
            stop.set()
        elif words:
            console.out(HELP)


async def run_talk(config: Config, body: Body, seg: Segmenter, *, stand_in: bool = False, max_s: float = TALK_MAX_S,
                   stop: asyncio.Event | None = None, lines: AsyncIterator[str | None] | None = None,
                   out: Callable[[str], None] = print, show_picture: Show | None = None) -> int:
    """Check, load, connect and talk until `stop` (Ctrl+C, /quit) or `max_s`. `lines`: what is typed (default:
    standard input). `show_picture`: as in `run_chat`. Returns 0, 1 (no speech model) or 2 (refused)."""
    from .voice.hints import load_hints
    from .voice.stt import LocalWhisperEngine, SttError

    live = not stand_in
    if live and not config.models.allow_live_calls:
        obs.emit("startup.refused", "live model calls are not allowed", reason="live_check")
        out(LIVE_CALLS_OFF)
        return 2
    try:
        basics = load_basics(config)
        engine = LocalWhisperEngine(config.stt, hints=load_hints(config.paths.data_dir))
    except (PromptError, PriceError, ValueError) as e:
        obs.emit("startup.refused", "talk cannot start", reason=type(e).__name__)
        out(f"talk: refused to start: {e}")
        return 2
    model: ModelClient | None = None
    companion: Companion | None = None
    console: Console | None = None
    typed: asyncio.Task[None] | None = None
    try:
        secrets: list[str] = []
        if live:
            try:
                model, key = await live_model(config, basics.prices)
            except StartRefused as e:
                obs.emit("startup.refused", "the live model loop refused to start", reason="live_check")
                out(f"talk: refused to start: {e}")
                return 2
            secrets.append(key)
        else:
            model = StandInReplyModel()
        out("loading the speech model")
        try:
            await engine.warm_async()
        except SttError as e:
            out(f"talk: speech to text could not run: {type(e).__name__}: {e}")
            return 1
        if not engine.loaded:
            out(f"talk: the speech model {engine.config.model} could not be loaded. Fetch it once with: python "
                "tools/fetch_stt_model.py")
            return 1
        companion = build_companion(config, body, basics, model, live=live, capture=live and config.logging.full_prompts,
                                    filler=live, secrets=secrets)
        agent, guard, settings = companion.agent, companion.guard, companion.agent.settings
        short = companion.short

        def show(text: str) -> None:
            out(short(text))

        who = (f"{settings.live_model} (paid), thinking {config.models.live_thinking}" if live
               else "a STAND-IN, not the model (no call, no spend)")
        session = TalkSession(agent, body, seg, engine, live=live, thinking=settings.live_thinking, out=show)
        stop = asyncio.Event() if stop is None else stop
        with stop_on_signal(stop):
            async with body:
                out(f"talk: {who} answers; body {body.name}; prompt capture "
                    f"{'on (data/capture, private: it holds what you say)' if companion.capture.enabled else 'off'}; stops by itself "
                    f"after {max_s / 3600:g} h")
                if live:
                    for line in guard.start_lines():
                        out(line)
                show(HELP)
                console = Console(stdin_source() if lines is None else lines, out=show)
                console.start()
                show(companion.ask_about_pictures(console, show_picture, typed_here=lines is None))
                typed = asyncio.create_task(_typed(console, stop))
                follower = await run_follow(session.gate, body)
                listener = asyncio.create_task(session.listen())
                stopper = asyncio.create_task(stop.wait())
                try:
                    done, _ = await asyncio.wait({listener, stopper}, timeout=max_s, return_when=asyncio.FIRST_COMPLETED)
                    if listener in done:
                        listener.result()  # it never returns by itself: raises what ended it
                    out("stopping")
                finally:
                    session.stopping = True
                    for task in (listener, stopper):
                        task.cancel()
                    await asyncio.gather(listener, stopper, return_exceptions=True)
                    await session.close()
                    await stop_follow(follower)
        for line in summary_lines(list(session.timings), label=who):
            out(line)
        out(speech_usage_line(session.decoder.heard_s, session.decoder.decoded, agent.spoken_chars))
        if live:
            out(f"spend: {guard.summary()}")
        return 0
    finally:
        engine.close()
        if typed is not None:
            typed.cancel()
            await asyncio.gather(typed, return_exceptions=True)
        if console is not None:
            await console.aclose()
        if companion is not None:
            await companion.aclose()
        elif model is not None:
            await model.aclose()


__all__ = ["LIVE_CALLS_OFF", "TalkSession", "run_talk", "stop_on_signal"]
