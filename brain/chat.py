"""`python -m brain chat`: the agent loop with a typed console (card P0-07; docs/agent_loop.md).

    python -m brain chat                 # SimBody, the scripted model (no key, no network, no spend)
    python -m brain chat --as-app        # the same lines as APP-channel turns (body content, untrusted)
    python -m brain chat --live          # the real model API (needs the key, [models] allow_live_calls, caps)
    python -m brain chat --body phone    # the body over the link (speech needs the body's speak_local)

Typed lines are LOCAL_CONSOLE turns (the privileged channel), unless --as-app. Console commands:
`/poke` (SimBody: raise the body's poke event; a real body has its own button), `/look <question>` (a
careful-look turn: the code takes a picture and uses the careful-looking model), `/quit`. A picture is shown on this
screen and reaches the model only if approved here ("y" and its number; brain/vision/approval.py). End of input
also ends the session. The live trace of events is shown unless --quiet (the event files are written too:
`python -m brain watch --follow` in another console shows the same).

This module is a wiring point: it may name SimBody (for /poke). It never names a specific device body.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from . import obs
from .agent.budget import SpendGuard
from .agent.loop import Agent, PokeGate, TurnInput, TurnResult
from .agent.model import ModelClient
from .agent.tools import Caller, InputSource
from .companion import (Console, StartRefused, build_companion, live_model, load_basics, printable, queue_lines,
                        stdin_lines, stdin_source)
from .config import Config
from .body.base import Body
from .body.types import ADAPTER_EVENT_NAMES, Image
from .obs.viewer import format_event
from .vision.approval import Show

log = logging.getLogger("brain.chat")

HELP = "commands: /poke  /look <question>  /quit   (anything else is said to the agent)"


@dataclass
class ChatOptions:
    as_app: bool = False
    trace: bool = True
    live: bool = False


class ChatSession:
    """Feeds console lines and body pokes to the agent and shows what happens."""

    def __init__(self, agent: Agent, body: Body, guard: SpendGuard, *, options: ChatOptions,
                 out: Callable[[str], None] = print, poke_gate: PokeGate | None = None):
        self.agent = agent
        self.body = body
        self.guard = guard
        self.options = options
        self.out = out
        self.poke_gate = poke_gate or PokeGate()
        self.results: list[TurnResult] = []
        self._mid_line = False
        self._streamed = False  # reply text was shown as it streamed in this turn
        self._poke_tasks: set[asyncio.Task[None]] = set()
        agent.on_text = self.show_text

    # ---- output ------------------------------------------------------------------------------------------

    def _line(self, text: str) -> None:
        if self._mid_line:
            self.out("")
            self._mid_line = False
        self.out(text)

    def show_text(self, piece: str) -> None:
        """Streamed reply text, shown as it arrives."""
        text = printable(piece)
        if not text:
            return
        self._streamed = True
        if not self._mid_line:
            sys.stdout.write("agent> ")
            self._mid_line = True
        sys.stdout.write(text)
        sys.stdout.flush()

    def show_event(self, event: Mapping[str, Any]) -> None:
        if self.options.trace:
            self._line("  " + format_event(event))

    def show_result(self, r: TurnResult) -> None:
        if r.outcome != "ok" or not self._streamed:
            self._line(f"agent> {printable(r.reply)}")
        elif self._mid_line:
            self._line("")
        self._streamed = False
        spend = "scripted model: no real spend" if not self.options.live else self.guard.summary()
        self.out(f"  [{r.turn_id} {r.outcome}{f' ({r.code})' if r.code else ''}; {r.tool_calls} tool call(s); "
                 f"{'spoken' if r.spoken else 'not spoken'}; channel {r.channel}] cost ${r.cost_usd:.6f}; {spend}")

    # ---- input -------------------------------------------------------------------------------------------

    def _source(self) -> InputSource:
        return InputSource.BODY if self.options.as_app else InputSource.LOCAL_CONSOLE

    async def turn(self, inp: TurnInput) -> TurnResult:
        r = await self.agent.run_turn(inp)
        self.results.append(r)
        self.show_result(r)
        return r

    async def _look(self, question: str) -> TurnInput:
        """A careful-look turn: the code (not the model) takes the picture, through the registry."""
        r = await self.agent.registry.call("capture_image", {"reason": "a careful look was asked for"},
                                           Caller.for_turn([self._source()]))
        images: tuple[Image, ...] = r.attachments if r.ok else ()
        if not r.ok:
            self._line(f"  (no picture: {r.message})")
        return TurnInput(question or "What do you see?", self._source(), "look", images, careful=True)

    async def line(self, text: str) -> bool:
        """Handle one console line. False when the session should end."""
        cmd = text.strip()
        if not cmd:
            return True
        if cmd in ("/quit", "/exit"):
            return False
        if cmd == "/help":
            self.out(HELP)
            return True
        if cmd == "/poke":
            inject = getattr(self.body, "inject_event", None)
            if callable(inject):
                inject("poke", {})
                await asyncio.sleep(0.05)  # let the body's event reach the poke handler
            else:
                self.out("  (this body has its own Poke button)")
            return True
        if cmd == "/look" or cmd.startswith("/look "):
            await self.turn(await self._look(cmd[5:].strip()))
            return True
        await self.turn(TurnInput(text, self._source()))
        return True

    async def _poke(self) -> None:
        try:
            await self.turn(TurnInput("", InputSource.BODY, "poke"))
        finally:
            self.poke_gate.done()

    async def on_body_event(self, name: str, source: str) -> None:
        """A body event: a Poke starts a turn through the gate (at most one per POKE_MIN_INTERVAL_S)."""
        if name != "poke" or source == "adapter" or name in ADAPTER_EVENT_NAMES:
            return
        if not self.poke_gate.admit():
            log.info("poke dropped by the gate (%d dropped so far)", self.poke_gate.dropped)
            return
        task = asyncio.create_task(self._poke())
        self._poke_tasks.add(task)
        task.add_done_callback(self._poke_tasks.discard)

    async def watch_body(self) -> None:
        stream = self.body.events()
        try:
            async for ev in stream:
                await self.on_body_event(ev.name, ev.source)
        finally:
            await stream.aclose()

    async def run(self, lines: AsyncIterator[str | None]) -> int:
        """Until /quit or the end of input; then waits for a running Poke turn and returns 0."""
        watcher = asyncio.create_task(self.watch_body())
        try:
            async for text in lines:
                if text is None or not await self.line(text):
                    break
        finally:
            if self._poke_tasks:
                await asyncio.wait(set(self._poke_tasks), timeout=90)
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        return 0


async def run_chat(config: Config, body: Body, *, options: ChatOptions,
                   lines: AsyncIterator[str | None] | None = None, out: Callable[[str], None] = print,
                   show_picture: Show | None = None) -> int:
    """Build the agent (model, spend guard, capture, registry over `body`) and run the console session.
    `show_picture` puts a picture on this screen for approval (default: this computer's viewer, and only when standard
    input is a console). Returns 0, or EXIT_REFUSED (2) after a fail-closed refusal at start."""
    from .agent.budget import PriceError, speech_usage_line
    from .agent.loop import PromptError
    from .agent.scripted import ScriptedModel
    from .voice.tts import SentenceSpeech

    try:
        basics = load_basics(config)
    except (PromptError, PriceError) as e:
        obs.emit("startup.refused", "the agent cannot start", reason=type(e).__name__)
        out(f"chat refused to start: {e}")
        return 2
    secrets: list[str] = []
    model: ModelClient
    if options.live:
        try:
            model, key = await live_model(config, basics.prices)
        except StartRefused as e:
            obs.emit("startup.refused", "the live model loop refused to start", reason="live_check")
            out(f"chat refused to start: {e}")
            return 2
        secrets.append(key)
    else:
        model = ScriptedModel()
    try:
        companion = build_companion(config, body, basics, model, live=options.live, capture=config.logging.full_prompts,
                                    secrets=secrets)
    except BaseException:  # broad-except: whatever stopped the start, the model client is closed; then raised again
        await model.aclose()
        raise
    agent, guard = companion.agent, companion.guard

    def show(text: str) -> None:
        out(companion.short(text))

    speech = SentenceSpeech(body, agent.speak_line)  # replies are spoken a sentence at a time as they stream (P2-05)
    agent.speech = speech
    session = ChatSession(agent, body, guard, options=options, out=show)
    obs.LOG.add_sink(session.show_event)
    console: Console | None = None
    try:
        async with body:
            show(f"chat: model {'live ' + config.models.live_conversation if options.live else 'scripted (no key, no spend)'}"
                 f"; body {body.name}; typed lines are {'APP' if options.as_app else 'CONSOLE'} turns; prompt capture "
                 f"{'on (data/capture, private)' if companion.capture.enabled else 'off'}")
            if options.live:
                for line in guard.start_lines():
                    show(line)
            show(HELP)
            console = Console(stdin_source() if lines is None else lines, out=show)
            console.start()
            show(companion.ask_about_pictures(console, show_picture, typed_here=lines is None))
            return await session.run(console.lines())
    finally:
        obs.LOG.remove_sink(session.show_event)
        if console is not None:
            await console.aclose()
        await speech.aclose()
        await companion.aclose()
        if options.live:
            show(f"spend: {guard.summary()}")
            show(speech_usage_line(0.0, 0, agent.spoken_chars))


__all__ = ["HELP", "ChatOptions", "ChatSession", "StartRefused", "live_model", "printable", "queue_lines", "run_chat",
           "stdin_lines"]
