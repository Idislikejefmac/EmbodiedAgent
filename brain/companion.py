"""What `chat` and `talk` share: the agent's parts put together once, and the console it may ask (docs/agent_loop.md).

- `load_basics`: the system prompt, prices and household notes, read before anything is opened or paid for.
- `live_model`: the real model client, after every start check (consent, key, prices, egress, model list).
- `build_companion`: spend guard, private prompt capture, tool registry and agent over one body, all under this run's id.
- `Console`: the lines typed at this computer. `ask` puts one question to the person there and waits for the answer; it
  is the only road to a console confirmation while someone talks to the body (cards P1-02, P3-03). The other lines go to
  the command that owns the console.

The commands keep what differs: whose words go to the agent and on which channel, filler lines, and when the capture
is on. Body-agnostic: only the Body interface.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import threading
import unicodedata
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import obs
from .agent.body_tools import register_body_tools
from .agent.budget import PriceTable, SpendGuard, load_prices
from .agent.capture import PromptCapture
from .agent.loop import Agent, AgentSettings, SystemPrompt, load_household, load_system_prompt
from .agent.model import ModelClient
from .agent.tools import ToolRegistry
from .body.base import Body
from .config import Config, ConfigError
from .limits import CONSOLE_ASK_TIMEOUT_S, CONSOLE_LATE_ANSWER_S, CONSOLE_MAX_CHARS
from .obs.events import without_run
from .obs.runtime import ObsRuntime
from .vision.approval import ConsoleApproval, Show
from .vision.frames import FrameBroker
from .vision.showpicture import open_picture

log = logging.getLogger("brain.companion")

_NUMBERED = re.compile(r"(?P<word>y|yes|n|no)\s*(?P<number>[1-9][0-9]{0,8})?")
STDIN_READ_CHARS = CONSOLE_MAX_CHARS * 4  # one read; a longer line is cut here and its rest discarded


def printable(text: str) -> str:
    """Model or body text made safe for the terminal: control and invisible characters removed (new lines kept)."""
    return "".join(c for c in text if c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))


def stdin_lines(loop: asyncio.AbstractEventLoop, queue: asyncio.Queue[str | None]) -> threading.Thread:
    """Read lines from stdin in a daemon thread (so a blocked read never keeps the process alive); each line
    goes to `queue`, at most STDIN_READ_CHARS of it; None marks the end of input."""

    def read() -> None:
        try:
            while sys.stdin is not None:  # None: started without a console
                chunk = sys.stdin.readline(STDIN_READ_CHARS)
                if not chunk:
                    break
                if not chunk.endswith("\n") and len(chunk) >= STDIN_READ_CHARS:
                    while True:  # discard the rest of an over-long line
                        more = sys.stdin.readline(STDIN_READ_CHARS)
                        if not more or more.endswith("\n"):
                            break
                loop.call_soon_threadsafe(queue.put_nowait, chunk.rstrip("\r\n"))
        except (OSError, ValueError, UnicodeDecodeError) as e:
            log.warning("console input ended: %s", type(e).__name__)
        finally:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, None)
            except RuntimeError:  # swallowed: the event loop already closed; nothing waits for input any more
                pass

    thread = threading.Thread(target=read, name="console-input", daemon=True)
    thread.start()
    return thread


async def queue_lines(queue: asyncio.Queue[str | None]) -> AsyncIterator[str | None]:
    while True:
        item = await queue.get()
        yield item
        if item is None:
            return


class Console:
    """The lines typed at this computer, shared between questions (`ask`) and the command that reads the rest
    (`lines`). Only this computer's own input may feed it: an answer here counts as LOCAL_CONSOLE."""

    def __init__(self, source: AsyncIterator[str | None], *, out: Callable[[str], None] = print):
        self._source = source
        self.out = out
        self._rest: asyncio.Queue[str | None] = asyncio.Queue()
        self._answer: asyncio.Future[str | None] | None = None  # set while a question waits
        self._late_until = 0.0  # loop time until which a line is taken for a late answer and ignored
        self._one_at_a_time = asyncio.Lock()
        self._pump: asyncio.Task[None] | None = None
        self.ended = False  # no more input: a question is then unanswered at once

    def start(self) -> None:
        if self._pump is None:
            self._pump = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for line in self._source:
                if line is None:
                    break
                if self._answer is not None and not self._answer.done():
                    self._answer.set_result(line)
                elif asyncio.get_running_loop().time() < self._late_until and not line.lstrip().startswith("/"):
                    self.out("(ignored: too late to answer that question)")
                else:
                    self._rest.put_nowait(line)
        finally:
            self.ended = True
            if self._answer is not None and not self._answer.done():
                self._answer.set_result(None)
            self._rest.put_nowait(None)

    async def lines(self) -> AsyncIterator[str | None]:
        """Every line that answered no question, then None at the end of input. For CONSOLE_LATE_ANSWER_S after a
        question went unanswered, lines are dropped as late answers, except commands ("/quit")."""
        async for line in queue_lines(self._rest):
            yield line

    async def ask(self, question: str, *, timeout_s: float = CONSOLE_ASK_TIMEOUT_S) -> str | None:
        """Show `question` and return the next line typed, stripped; None if none came in time or input has ended.
        Lines typed before the question was shown never answer it. Questions are asked one at a time."""
        async with self._one_at_a_time:
            if self._pump is None or self.ended:
                return None
            self._answer = asyncio.get_running_loop().create_future()
            self.out(printable(question))
            try:
                line = await asyncio.wait_for(self._answer, timeout_s)
            except TimeoutError:
                self.out(f"(no answer within {timeout_s:g} s)")
                return None
            finally:
                if self._answer.cancelled():  # timed out, or the asker was cancelled: an answer may be on its way
                    self._late_until = asyncio.get_running_loop().time() + CONSOLE_LATE_ANSWER_S
                self._answer = None
            return None if line is None else line.strip()

    async def confirm(self, question: str, *, timeout_s: float = CONSOLE_ASK_TIMEOUT_S) -> bool:
        """True only for a typed "y" or "yes": silence, the end of input and anything else are no."""
        answer = await self.ask(f"{question} [y/N]", timeout_s=timeout_s)
        return answer is not None and answer.lower() in ("y", "yes")

    @property
    def listening(self) -> bool:
        """Could a question be answered at all?"""
        return self._pump is not None and not self.ended

    async def confirm_numbered(self, question: str, number: int, *, timeout_s: float = CONSOLE_ASK_TIMEOUT_S) -> bool | None:
        """`confirm` for questions that follow one another: only "y" with this question's number is a yes, so a late answer
        to an earlier one cannot approve this one. A plain "n" is a no; other words are asked again within the same time;
        a command ("/quit") is a no and goes to whoever reads the commands. None: no answer in time."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        how = f"Type y {number} to approve, n to refuse"
        text = f"{question}\n{how} [no answer within {timeout_s:g} s: refused]"
        try:
            while (left := deadline - loop.time()) > 0:
                answer = await self.ask(text, timeout_s=max(round(left, 1), 0.1))
                if answer is None:
                    return None
                if answer.startswith("/"):
                    self._rest.put_nowait(answer)
                    return False
                said = _NUMBERED.fullmatch(answer.lower())
                if said is not None and said["word"][0] == "n" and said["number"] in (None, str(number)):
                    return False
                if said is not None and said["word"][0] == "y" and said["number"] == str(number):
                    return True
                text = f"That does not answer question {number}. {how}"
            return None
        except asyncio.CancelledError:
            self.out(f"(question {number} is withdrawn)")
            raise

    async def aclose(self) -> None:
        if self._pump is not None:
            self._pump.cancel()
            await asyncio.gather(self._pump, return_exceptions=True)


def someone_types_here() -> bool:
    """Is standard input a console? A pipe, a file or none at all has nobody to ask."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except ValueError:  # closed
        return False


def stdin_source() -> AsyncIterator[str | None]:
    """This process's standard input as lines (call with the event loop running)."""
    queue: asyncio.Queue[str | None] = asyncio.Queue()
    stdin_lines(asyncio.get_running_loop(), queue)
    return queue_lines(queue)


class StartRefused(Exception):
    """A deliberate fail-closed refusal to start the chat (the message says why and what to do)."""


async def live_model(config: Config, prices: PriceTable) -> tuple[ModelClient, str]:
    """The real model client for --live, after every start check; StartRefused if any fails. Returns the client
    and the key (for the prompt capture's redaction list; never shown)."""
    from .agent.model import THINKING_OFF_MODELS, AnthropicModel, ModelFailure
    from .egress import EgressDenied, anthropic_api_key, build_anthropic_client

    if not config.models.allow_live_calls:
        raise StartRefused("live model calls are not allowed: set [models] allow_live_calls = true in config.toml "
                           "to consent to paid calls (spend is capped by [caps])")
    profile = config.profile
    try:  # a named profile reads its own .env only (never the environment or the root .env): docs/profiles.md
        key = anthropic_api_key() if profile.is_default else profile.api_key("ANTHROPIC_API_KEY")
    except ConfigError as e:
        raise StartRefused(f"the .env file cannot be read: {e}") from None
    if not key:
        raise StartRefused("no ANTHROPIC_API_KEY in .env or the environment; add one (see docs/cost-estimate.md)"
                           if profile.is_default else
                           f"no ANTHROPIC_API_KEY in {profile.env_path}; put your key there (see docs/profiles.md). "
                           "A key set elsewhere on this computer is not used for a profile")
    for model_id in (config.models.live_conversation, config.models.careful_looking):
        if model_id not in prices.models:
            raise StartRefused(f"model {model_id!r} has no price in brain/agent/prices.json, so its cost cannot be "
                               "capped; add its prices first")
    if config.models.live_thinking == "off" and config.models.live_conversation not in THINKING_OFF_MODELS:
        raise StartRefused(f"[models] live_thinking = \"off\" is not known to work with "
                           f"{config.models.live_conversation!r}; set it to \"on\"")
    try:
        client = build_anthropic_client(key)
    except EgressDenied:
        raise StartRefused("api.anthropic.com is not in config.toml [egress] allowed_hosts") from None
    model = AnthropicModel(client)
    try:
        listed = await model.list_models()
    except ModelFailure as e:
        await model.aclose()
        raise StartRefused(f"the model list could not be read ({e.code}); not starting the live loop") from None
    missing = [m for m in (config.models.live_conversation, config.models.careful_looking) if m not in listed]
    if missing:
        await model.aclose()
        raise StartRefused(f"configured model(s) {missing} are not offered by the API for this key; check [models]")
    return model, key


@dataclass(frozen=True)
class Basics:
    prompt: SystemPrompt
    prices: PriceTable
    household: str


def load_basics(config: Config) -> Basics:
    """Raises PromptError or PriceError: the caller refuses to start."""
    return Basics(load_system_prompt(), load_prices(), load_household(config.paths.data_dir))


@dataclass
class Companion:
    """One run's agent and its parts. The caller owns the body and whatever speaks; `aclose` closes the rest."""

    agent: Agent
    guard: SpendGuard
    registry: ToolRegistry
    capture: PromptCapture
    rt: ObsRuntime
    run_id: str
    frames: FrameBroker
    data_dir: Path
    live: bool
    approval: ConsoleApproval | None = None

    def ask_about_pictures(self, console: Console, show: Show | None, *, typed_here: bool) -> str:
        """Let the person at `console` approve pictures one by one (card P1-02), shown with `show` (default: this
        computer's viewer). Without `show`, and unless `typed_here`, nobody can be asked and every picture stays
        withheld. Returns the line that says which."""
        if show is None and not (typed_here and someone_types_here()):
            return "pictures: all withheld (nobody can be asked at this console)"
        self.approval = ConsoleApproval(self.data_dir, console, show or open_picture, live=self.live, run_id=self.run_id,
                                        on_ask=self.agent.asking_about_picture)
        self.agent.approve_picture = self.approval
        return "pictures: each one is shown on this screen and goes to the model only if you approve it here"

    def short(self, text: str) -> str:
        """`text` for the screen: this run's prefix taken off the ids in it."""
        return without_run(text, self.run_id)

    async def aclose(self) -> None:
        self.agent.approve_picture = None
        self.frames.close()
        for path in self.approval.close() if self.approval is not None else []:
            print(f"a temporary picture could not be deleted; close its window and delete it: {path}")
        try:
            await self.agent.model.aclose()
        finally:
            self.rt.stop()


def build_companion(config: Config, body: Body, basics: Basics, model: ModelClient, *, live: bool, capture: bool,
                    filler: bool = True, secrets: Sequence[str] = ()) -> Companion:
    """Start the run's files and guard and wire the agent. `live`: spend is real, so it is persisted. If this raises,
    the model is still the caller's to close."""
    run_id = obs.LOG.run_id
    data_dir = config.paths.data_dir
    rt = ObsRuntime(data_dir, log=obs.LOG, board=obs.HEALTH, session_id="")
    rt.start()
    try:
        guard = SpendGuard(config.caps, basics.prices, rt.state, persist=live)
        guard.start()
        kept = PromptCapture(data_dir, enabled=capture, max_mb=config.logging.capture_max_mb,
                             max_days=config.logging.capture_max_days, secrets=list(secrets))
        registry = ToolRegistry()
        frames = FrameBroker(body)
        register_body_tools(registry, body, run_id=run_id, frames=frames)
        agent = Agent(registry, model, guard, settings=AgentSettings.from_config(config), prompt=basics.prompt,
                      capture=kept, filler=filler, household=basics.household, run_id=run_id)
    except BaseException:  # broad-except: whatever stopped the start, the run's files are closed; then it is raised again
        rt.stop()
        raise
    return Companion(agent, guard, registry, kept, rt, run_id, frames, data_dir, live)
