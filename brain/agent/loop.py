"""The agent loop (card P0-07): one turn in, a spoken reply out, tools in between. docs/agent_loop.md.

    agent = Agent(registry, model, guard, settings=AgentSettings.from_config(config), prompt=load_system_prompt())
    result = await agent.run_turn(TurnInput("what is your battery level?", InputSource.LOCAL_CONSOLE))

`run_turn` never raises (cancellation aside) and always returns a TurnResult; every failure becomes an
outcome code, an event and a short spoken line. Turns are serialised (one at a time).

**The channel rule** (docs/body_tools_egress_v0.md section 2): the `Caller` for every tool call is built by
`Caller.for_turn` from the sources of ALL the content in the model's context at that moment (earlier turns
kept in the conversation, this turn's input, pictures, and every tool result so far), never from anything
the model says. Only content typed at the local console is CONSOLE; one piece of body content (speech, a
picture, a Poke) or one tool result makes the turn APP. The model's choice of tool and arguments is
untrusted input: it goes to `ToolRegistry.call`, whose allowlist, channel rules and argument gate decide.

**Bounds** (brain/limits.py): MAX_TURN_TOOL_CALLS tool calls per turn (the loop breaker); MAX_TURN_SECONDS
per turn and MODEL_CALL_TIMEOUT_S per model call; MODEL_RETRIES_MAX retries of a retryable failure, each
through the spend guard; [caps] max_tokens on every request; at most MAX_IMAGES_IN_CONTEXT pictures in the
context (older ones become a short note); HISTORY_TURNS_MAX turns kept; CONSOLE_MAX_CHARS of input;
TOOL_RESULT_MAX_BYTES per tool result; the reply is cut to what the speak tool accepts.

**Models are chosen by code**: [models] live_conversation (low effort) for every turn, careful_looking only
for a turn the caller marks `careful` (an explicit "look carefully" request). The model never chooses.

**Caching**: the system prompt, the tool definitions and the memory block (an empty placeholder until card
P4-08) carry `cache_control`; the cost events show the cache reads and writes.

**Streamed speech** (card P2-05, docs/tts.md): with a `speech` engine (brain/voice/tts.py) the reply is spoken a
sentence at a time while the model is still writing it, through `speak_line` (the `speak` tool, so the same registry
path and boundary). Before a tool runs, the text so far is spoken as it stands and nothing more is said until the
model writes again; a tool that takes longer than TTS_FILLER_AFTER_S gets one "One moment." per turn. The turn ends
once the model's text is complete; the engine hands the last sentences to the body in its own time. `interrupt()`
stops the model stream (or a retry wait: no further call is made), a running tool call, the sentence queue and the
body's speech together (the turn ends `cancelled`; a turn already ending with a failure says no fixed line).
A reply already partly spoken is never retried, since the retry would say it again. Without an engine the whole
reply is said at the end, as before.

**What is kept of a finished turn**: its messages without the thinking blocks (`_finished`). The API ties a thinking
block to everything before it, so trimming old turns (HISTORY_TURNS_MAX) or replacing an old picture would make the kept
ones invalid and the request can be refused (HTTP 400). The turn in progress keeps its thinking, as the API requires
while tools run. An interrupted turn, or a finished one whose speech was cut off, is kept as the person's words and the
sentences they heard, marked INTERRUPTED_MARK, without its tool calls. A failed turn keeps nothing.

**The agent's world**: the system prompt and the owner's household notes (`load_household`) are fixed for the run, so they
stay cacheable; the local date and time change, so they go into each turn's own message (CLOCK_LABEL), written by code.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import itertools
import json
import logging
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import obs
from ..body.types import Image
from ..config import Config
from ..limits import (CONSOLE_MAX_CHARS, HISTORY_TURNS_MAX, HOUSEHOLD_FILE_MAX_BYTES, MAX_IMAGES_IN_CONTEXT,
                      MAX_TURN_SECONDS, MAX_TURN_TOOL_CALLS, MODEL_CALL_TIMEOUT_S, MODEL_RETRIES_MAX, MODEL_RETRY_BACKOFF_S,
                      POKE_MIN_INTERVAL_S, SYSTEM_PROMPT_MAX_BYTES, TOOL_RESULT_MAX_BYTES, TTS_FILLER_AFTER_S,
                      TURN_GRACE_S)
from ..obs.files import read_capped
from ..transport.protocol import now_us
from .budget import Refusal, SpendGuard
from .capture import PromptCapture
from .model import ModelClient, ModelFailure, ModelReply, ModelRequest, TextSink, ToolCall, Usage, describe_failure
from .timing import TurnTiming
from .tools import Caller, InputSource, ToolRegistry, ToolResult

if TYPE_CHECKING:
    from ..voice.tts import TtsEngine

log = logging.getLogger("brain.agent.loop")

SYSTEM_PROMPT_PATH = Path(__file__).parent / "prompts" / "system_v1.md"
HOUSEHOLD_FILE = "household.txt"  # in the data folder (git-ignored); optional
HOUSEHOLD_INTRO = "Notes about this home, written by its owner on the computer you run on:"
MEMORY_PLACEHOLDER = "Memory notes about people and places: none yet."
IMAGE_TOKENS_WORST = 3136  # (1568 / 28) squared: the most one picture can cost in input tokens
CHARS_PER_TOKEN_LOW = 2  # cautious, for the reservation: the vendor gives about 2.5 characters a token (Haiku 5.5 page, 23 Dec 2026)
IMAGE_REMOVED_NOTE = "(An earlier picture was removed from this conversation to keep its cost down.)"
CLOCK_LABEL = "[clock]"  # the local date and time, added to each turn by code
INTERRUPTED_MARK = "(interrupted)"  # ends what is kept of a reply that was cut off
FILLER_LINE = "One moment."  # said once per turn when a tool runs longer than TTS_FILLER_AFTER_S (streamed speech only)

FALLBACK = {
    "budget": "I have reached my spending limit, so I can't think about that right now.",
    "loop_limit": "Sorry, I got stuck going round in circles, so I stopped.",
    "timeout": "Sorry, that took me too long, so I stopped.",
    "refusal": "Sorry, I can't help with that.",
    "empty": "Sorry, I don't have an answer for that.",
    "truncated": "Sorry, my answer got cut off. Please ask again.",
    "malformed": "Sorry, something went wrong with my thinking. Please ask again.",
    "model_error": "Sorry, I can't think right now. Please try again in a moment.",
    "internal": "Sorry, something went wrong inside me.",
}
MODEL_FAILURE_OUTCOME = {"truncated": "truncated", "malformed": "malformed", "too_large": "malformed",
                         "stalled": "timeout", "timeout": "timeout", "cancelled": "cancelled"}
_LABEL = {InputSource.LOCAL_CONSOLE: "[console]", InputSource.REMOTE_CONSOLE: "[remote console]",
          InputSource.BODY: "[app | unknown speaker]", InputSource.TOOL_RESULT: "[tool result]"}
_MARKUP = re.compile(r"[*#_`~>|\\]+|\[|\]|\(|\)|https?://\S+")
_SPACES = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


class PromptError(ValueError):
    """The system prompt or household file cannot be used; the agent does not start (fail closed)."""


@dataclass(frozen=True)
class SystemPrompt:
    text: str
    sha256: str
    name: str


def load_system_prompt(path: Path | None = None) -> SystemPrompt:
    """Read and check the system prompt file (one file under version control). Missing, empty, larger than
    SYSTEM_PROMPT_MAX_BYTES, not UTF-8, or holding control characters other than new lines: PromptError."""
    p = path or SYSTEM_PROMPT_PATH
    data, why = read_capped(p, SYSTEM_PROMPT_MAX_BYTES)
    if data is None:
        raise PromptError(f"the system prompt {p.name} cannot be used ({why})")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise PromptError(f"the system prompt {p.name} is not UTF-8 text") from None
    if not text.strip():
        raise PromptError(f"the system prompt {p.name} is empty")
    if any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\r\t" for c in text):
        raise PromptError(f"the system prompt {p.name} holds control or invisible characters")
    return SystemPrompt(text.replace("\r\n", "\n").strip(), hashlib.sha256(data).hexdigest(), p.name)


def load_household(data_dir: Path) -> str:
    """The owner's notes about the home in `<data_dir>/household.txt` (who lives there, where), or "" when there is no
    such file. Trusted text: only someone at this computer can write it, no tool can. Lines starting with # are left out.
    Larger than HOUSEHOLD_FILE_MAX_BYTES, unreadable, not UTF-8 or with control characters: PromptError."""
    path = Path(data_dir) / HOUSEHOLD_FILE
    data, why = read_capped(path, HOUSEHOLD_FILE_MAX_BYTES)
    if data is None:
        if why == "missing":
            return ""
        raise PromptError(f"{HOUSEHOLD_FILE} cannot be used ({why})")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise PromptError(f"{HOUSEHOLD_FILE} is not UTF-8 text") from None
    if any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\r\t" for c in text):
        raise PromptError(f"{HOUSEHOLD_FILE} holds control or invisible characters")
    return "\n".join(line.rstrip() for line in text.splitlines() if not line.lstrip().startswith("#")).strip()


def local_now() -> datetime:
    return datetime.now().astimezone()


_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
           "December")


def clock_line(t: datetime) -> str:
    """`t` as the line each turn carries, in English whatever the computer's language."""
    return (f"{CLOCK_LABEL}: {_DAYS[t.weekday()]} {t.day} {_MONTHS[t.month - 1]} {t.year}, {t.hour % 12 or 12}:{t.minute:02d} "
            f"{'am' if t.hour < 12 else 'pm'} local time")


# ---- input and output text ---------------------------------------------------------------------------------


def clean_input(text: str) -> tuple[str, bool]:
    """Typed or body text as model input: control and invisible characters removed (new lines kept as spaces),
    square brackets turned into round ones (a label is the system's alone, so none can be forged in the text),
    cut to CONSOLE_MAX_CHARS. Returns (text, was it cut)."""
    if not isinstance(text, str):
        return "", False
    kept = "".join(" " if c in "\n\r\t" else c for c in text
                   if c in "\n\r\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))
    kept = kept.replace("[", "(").replace("]", ")").strip()
    return kept[:CONSOLE_MAX_CHARS], len(kept) > CONSOLE_MAX_CHARS


def speech_text(text: str, max_chars: int) -> str:
    """Model text as words to speak: markup symbols, links and control characters removed, white space
    collapsed, cut at the last sentence end within `max_chars` (else at `max_chars`)."""
    kept = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn") or c in "\n\t")
    kept = _SPACES.sub(" ", _MARKUP.sub(" ", kept)).strip()
    if len(kept) <= max_chars:
        return kept
    head = kept[:max_chars]
    ends = [m.end() for m in _SENTENCE_END.finditer(head)]
    return head[: ends[-1]] if ends else head


# ---- turns ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnInput:
    """One thing that starts a turn. `source` is where it came from (never from a model); `kind` is text,
    poke or look; `careful` selects the careful-looking model (code decides, never the model)."""

    text: str
    source: InputSource
    kind: str = "text"
    images: tuple[Image, ...] = ()
    careful: bool = False
    timing: TurnTiming | None = None  # a spoken turn's clock (brain/talk.py): the loop fills in its turn id and first text


@dataclass(frozen=True)
class TurnResult:
    turn_id: str
    outcome: str  # ok, budget, loop_limit, timeout, refusal, empty, truncated, malformed, model_error, internal,
    #   cancelled (interrupted: nothing more said)
    reply: str  # what was said (or printed when it could not be said)
    spoken: bool
    tool_calls: int
    model_calls: int
    channel: str
    cost_usd: float
    code: str | None = None  # the failure's code (a model error code, the cap that stopped it)
    warning: str | None = None  # a spend warning said with the reply


@dataclass
class AgentSettings:
    live_model: str = "claude-haiku-5-5"
    careful_model: str = "claude-sonnet-5-5"
    max_tokens: int = 1024
    live_effort: str | None = "low"
    careful_effort: str | None = "medium"
    live_thinking: bool = True  # [models] live_thinking; the careful-looking model always keeps its own default

    @classmethod
    def from_config(cls, config: Config) -> AgentSettings:
        return cls(config.models.live_conversation, config.models.careful_looking, config.caps.max_tokens,
                   live_thinking=config.models.live_thinking == "on")


class PokeGate:
    """At most one Poke turn per POKE_MIN_INTERVAL_S, and none while one is waiting or running; the rest are
    dropped and counted (doc 10 PokeGate)."""

    def __init__(self, min_interval_s: float = POKE_MIN_INTERVAL_S, now: Callable[[], float] = time.monotonic):
        self.min_interval_s = min_interval_s
        self._now = now
        self._last: float | None = None
        self.busy = False
        self.admitted = 0
        self.dropped = 0

    def admit(self) -> bool:
        t = self._now()
        if self.busy or (self._last is not None and t - self._last < self.min_interval_s):
            self.dropped += 1
            return False
        self._last, self.busy = t, True
        self.admitted += 1
        return True

    def done(self) -> None:
        self.busy = False


@dataclass
class _Turn:
    turn_id: str
    inp: TurnInput
    deadline: float
    messages: list[dict[str, Any]] = field(default_factory=list)
    sources: list[InputSource] = field(default_factory=list)
    tool_calls: int = 0
    model_calls: int = 0
    cost: float = 0.0
    spoke: bool = False
    warning: str | None = None
    interrupted: bool = False
    heard: str = ""  # the streamed sentences the person had heard when interrupted
    said: list[str] = field(default_factory=list)  # what the model said through the speak tool
    filler_said: bool = False
    wake: asyncio.Event = field(default_factory=asyncio.Event)  # set by interrupt(): cuts a retry wait short

    def remaining(self) -> float:
        return self.deadline - time.monotonic()


@dataclass
class _Streamed:
    """What one model call has streamed so far."""

    chars: int = 0  # of text already handed on (and maybe spoken)
    first_at: float | None = None  # monotonic time of the first text


@dataclass
class _Kept:
    turn_id: str
    messages: list[dict[str, Any]]
    sources: list[InputSource]  # of everything the turn's text can derive from: its own content and all before it
    said: list[str]
    cut: bool = False  # already kept as interrupted


def _finished(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A finished turn's messages as they are kept: every thinking block out (all of them, never some: the API allows
    no gap), and no empty text or empty message, which it refuses."""
    out = []
    for m in messages:
        content = m["content"]
        if m["role"] == "assistant":
            content = [b for b in content if b.get("type") not in ("thinking", "redacted_thinking")
                       and not (b.get("type") == "text" and not b["text"].strip())]
            content = content or [{"type": "text", "text": "(no words)"}]
        out.append({**m, "content": content})
    return out


def _cut_short(user: dict[str, Any], words: list[str]) -> list[dict[str, Any]]:
    """An interrupted turn as it is kept: what the person said, and the words they heard, marked."""
    text = " ".join([w for w in words if w.strip()] + [INTERRUPTED_MARK])
    return [user, {"role": "assistant", "content": [{"type": "text", "text": text}]}]


def _image_block(image: Image) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": image.media_type,
                                        "data": base64.b64encode(image.data).decode("ascii")}}


PictureApproval = Callable[[Image], bool]


def _withheld_block(image: Image) -> dict[str, Any]:
    return {"type": "text", "text": f"[picture {image.image_id} was taken but is not shown to you: no picture goes to "
                                    "the model without Jeff's approval for that picture, given at the console]"}


def _walk_strings(value: Any, depth: int = 0) -> tuple[int, int]:
    """(characters of text, number of images) in a request part, without looking at image data."""
    if depth > 40:
        return 0, 0
    if isinstance(value, dict):
        if value.get("type") == "image":
            return 0, 1
        chars, images = 0, 0
        for k, v in value.items():
            c, i = _walk_strings(v, depth + 1)
            chars, images = chars + c + len(str(k)), images + i
        return chars, images
    if isinstance(value, list | tuple):
        chars, images = 0, 0
        for v in value:
            c, i = _walk_strings(v, depth + 1)
            chars, images = chars + c, images + i
        return chars, images
    return len(str(value)), 0


def estimate_input_tokens(request: ModelRequest) -> int:
    """A cautious upper estimate of a request's input tokens, for the spend reservation."""
    chars, images = _walk_strings([request.system_blocks, request.tools, request.messages])
    return chars // CHARS_PER_TOKEN_LOW + 1 + images * IMAGE_TOKENS_WORST


class Agent:
    """See the module docstring. `on_text` gets the reply's text as it streams (for a console display)."""

    def __init__(self, registry: ToolRegistry, model: ModelClient, guard: SpendGuard, *, settings: AgentSettings,
                 prompt: SystemPrompt, capture: PromptCapture | None = None, on_text: TextSink | None = None,
                 speech: TtsEngine | None = None, filler: bool = True,
                 approve_picture: PictureApproval | None = None, household: str = "",
                 clock: Callable[[], datetime] = local_now):
        self.registry = registry
        # Pictures to the model (Jeff, 13 Dec 2026: "look: ask me each time"): a picture goes into a request only
        # if this says yes for that picture. None (the default) says no to every picture: the console approval is
        # not built yet (card P1-02), so until then no picture reaches the model.
        self.approve_picture = approve_picture
        self.model = model
        self.guard = guard
        self.settings = settings
        self.prompt = prompt
        self.household = household  # load_household(); fixed for the run
        self.clock = clock
        self.capture = capture
        self.on_text = on_text
        self.speech = speech  # streamed speech (card P2-05); None: the whole reply is said at the end
        self.filler = filler
        self._current: _Turn | None = None
        self._model_task: asyncio.Task[ModelReply] | None = None
        self._tool_task: asyncio.Task[ToolResult] | None = None
        self._kept: list[_Kept] = []
        self._lock = asyncio.Lock()
        self._turn_numbers = itertools.count(1)
        self._call_numbers = itertools.count(1)
        spec = registry.catalogue.tools.get("speak")
        schema = spec.input_schema if spec is not None and spec.input_schema else {}
        self.speak_max_chars = int(schema.get("properties", {}).get("text", {}).get("maxLength", 2000))
        log.info("agent ready: system prompt %s sha256 %s (%d chars); live model %s; careful model %s",
                 prompt.name, prompt.sha256[:16], len(prompt.text), settings.live_model, settings.careful_model)

    # ---- context ----------------------------------------------------------------------------------------

    @property
    def history_turns(self) -> int:
        return len(self._kept)

    def context_sources(self) -> list[InputSource]:
        """Sources of everything kept in the conversation (earlier turns)."""
        return [s for k in self._kept for s in k.sources]

    def reset(self) -> None:
        """Forget the conversation (used after a request the API refused as malformed)."""
        self._kept.clear()

    def _system_blocks(self) -> tuple[dict[str, Any], ...]:
        notes = ({"type": "text", "text": f"{HOUSEHOLD_INTRO}\n{self.household}"},) if self.household else ()
        return ({"type": "text", "text": self.prompt.text}, *notes,
                {"type": "text", "text": MEMORY_PLACEHOLDER, "cache_control": {"type": "ephemeral"}})

    def _tools(self, caller: Caller) -> tuple[dict[str, Any], ...]:
        tools = [dict(t) for t in self.registry.model_tools(caller.channel)]
        if tools:
            tools[-1]["cache_control"] = {"type": "ephemeral"}
        return tuple(tools)

    def _enforce_image_rule(self, messages: list[dict[str, Any]]) -> int:
        """Keep the newest MAX_IMAGES_IN_CONTEXT pictures; replace older ones (in place) with a short note.
        Returns how many pictures remain."""
        seen = 0

        def visit(blocks: list[Any]) -> None:
            nonlocal seen
            for i in range(len(blocks) - 1, -1, -1):
                b = blocks[i]
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "image":
                    seen += 1
                    if seen > MAX_IMAGES_IN_CONTEXT:
                        blocks[i] = {"type": "text", "text": IMAGE_REMOVED_NOTE}
                elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                    visit(b["content"])

        for msg in reversed(messages):
            if isinstance(msg.get("content"), list):
                visit(msg["content"])
        return min(seen, MAX_IMAGES_IN_CONTEXT)

    def _request(self, t: _Turn, caller: Caller) -> ModelRequest:
        messages = [m for k in self._kept for m in k.messages] + t.messages
        self._enforce_image_rule(messages)
        careful = t.inp.careful
        s = self.settings
        return ModelRequest(s.careful_model if careful else s.live_model, s.max_tokens, self._system_blocks(),
                            self._tools(caller), tuple(messages), s.careful_effort if careful else s.live_effort,
                            thinking=careful or s.live_thinking)

    def _user_message(self, inp: TurnInput) -> tuple[dict[str, Any], int]:
        if inp.kind == "poke":
            text, cut = "The poke button on my body was pressed.", False
            label = "[app event]"
        else:
            text, cut = clean_input(inp.text)
            label = _LABEL.get(inp.source, "[app | unknown speaker]")
        content: list[dict[str, Any]] = [{"type": "text", "text": f"{label}: {text or '(nothing was said)'}"},
                                         {"type": "text", "text": clock_line(self.clock())}]
        content += [self._picture_block(img) for img in inp.images]
        return {"role": "user", "content": content}, len(text) + (1 if cut else 0)

    # ---- one turn ---------------------------------------------------------------------------------------

    async def run_turn(self, inp: TurnInput) -> TurnResult:
        """Run one turn to its end. Never raises (cancellation aside)."""
        async with self._lock:
            turn_id = f"t-{next(self._turn_numbers)}"
            with obs.correlate(turn=turn_id):
                return await self._guarded(turn_id, inp)

    async def _guarded(self, turn_id: str, inp: TurnInput) -> TurnResult:
        t0 = time.monotonic()
        t = _Turn(turn_id, inp, t0 + MAX_TURN_SECONDS)
        try:
            source = InputSource(inp.source)
        except ValueError:
            source = InputSource.BODY  # an unknown source is treated as the least privileged
        images = tuple(i for i in inp.images if isinstance(i, Image))
        t.inp = TurnInput(inp.text if isinstance(inp.text, str) else "", source, inp.kind, images, bool(inp.careful),
                          inp.timing)
        if inp.timing is not None:
            inp.timing.turn_id = turn_id
        t.sources = [source] + [InputSource.BODY] * len(images)
        self._current = t
        if self.speech is not None:
            self.speech.start(turn_id)
        obs.emit("turn.start", f"turn {turn_id} ({t.inp.kind})", turn_id=turn_id, kind=t.inp.kind,
                 sources=sorted({s.value for s in self.context_sources() + t.sources}), images=len(images),
                 chars=len(t.inp.text), careful=t.inp.careful, history_turns=len(self._kept))
        try:
            result = await asyncio.wait_for(self._turn(t), MAX_TURN_SECONDS + TURN_GRACE_S)
        except TimeoutError:
            result = await self._fail(t, "timeout", "turn_deadline")
        except Exception as e:  # broad-except: a turn must end with a result and a spoken line, never an exception
            log.exception("turn %s failed unexpectedly", turn_id)
            result = await self._fail(t, "internal", type(e).__name__)
        finally:
            self._current = None
        obs.emit("turn.end", f"turn {turn_id} {result.outcome}", turn_id=turn_id, outcome=result.outcome,
                 code=result.code, tool_calls=result.tool_calls, model_calls=result.model_calls, spoken=result.spoken,
                 channel=result.channel, cost_usd=round(result.cost_usd, 8),
                 ms=round((time.monotonic() - t0) * 1000, 1),
                 level="INFO" if result.outcome in ("ok", "cancelled") else "WARNING")
        return result

    def _caller(self, t: _Turn) -> Caller:
        return Caller.for_turn(self.context_sources() + t.sources)

    async def _turn(self, t: _Turn) -> TurnResult:
        message, _ = self._user_message(t.inp)
        t.messages.append(message)
        while True:
            if t.interrupted:
                return self._cancelled(t)
            if t.remaining() <= 0:
                return await self._fail(t, "timeout", "turn_deadline")
            caller = self._caller(t)
            request = self._request(t, caller)
            reply = await self._call_model(t, request)
            if t.interrupted or (not isinstance(reply, ModelReply) and reply[0] == "cancelled"):
                return self._cancelled(t)
            if not isinstance(reply, ModelReply):
                return await self._fail(t, *reply)
            calls = reply.tool_calls
            if calls and reply.stop_reason != "tool_use":
                return await self._fail(t, "truncated" if reply.stop_reason == "max_tokens" else "malformed",
                                        f"tool calls with stop reason {reply.stop_reason}")
            if reply.stop_reason == "tool_use":
                if not calls:
                    return await self._fail(t, "malformed", "tool_use without a tool call")
                if t.tool_calls + len(calls) > MAX_TURN_TOOL_CALLS:
                    log.warning("turn %s: the model asked for more than %d tool calls; the turn stops", t.turn_id,
                                MAX_TURN_TOOL_CALLS)
                    return await self._fail(t, "loop_limit", f"{t.tool_calls + len(calls)} calls asked")
                t.messages.append({"role": "assistant", "content": list(reply.blocks)})
                if self.speech is not None:
                    self.speech.flush()  # the text before the tool call is said as it stands; then speech holds
                results = await self._run_tools(t, calls)
                if t.interrupted:
                    return self._cancelled(t)
                if results is None:
                    return await self._fail(t, "timeout", "turn_deadline")
                t.messages.append({"role": "user", "content": results})
                continue
            if reply.stop_reason == "refusal":
                return await self._fail(t, "refusal", "refusal")
            if reply.stop_reason not in ("end_turn", "stop_sequence", "pause_turn", "max_tokens"):
                return await self._fail(t, "malformed", f"stop reason {reply.stop_reason}")
            words = speech_text(reply.text, self.speak_max_chars)
            if not words and not t.spoke:
                return await self._fail(t, "empty" if reply.stop_reason != "max_tokens" else "truncated", "no text")
            if reply.blocks:
                t.messages.append({"role": "assistant", "content": list(reply.blocks)})
            else:
                t.messages.append({"role": "assistant", "content": [{"type": "text", "text": "(no words)"}]})
            self._commit(t)
            spoken = t.spoke
            if self.speech is not None:
                if t.warning:
                    self.speech.flush()
                    self.speech.feed_text(f" {t.warning}")
                # The turn is over once its text is complete; handing the last sentences to the body goes on in the
                # engine's own time (a long reply on a paced body would otherwise outlast the turn's deadline).
                self.speech.end_text()
                spoken = spoken or self.speech.spoke or self.speech.pending
            elif words:
                spoken = await self._say(t, words + (f" {t.warning}" if t.warning else ""))
            return TurnResult(t.turn_id, "ok", words, spoken, t.tool_calls, t.model_calls,
                              self._caller(t).channel.value, t.cost, None, t.warning)

    async def _run_tools(self, t: _Turn, calls: tuple[ToolCall, ...]) -> list[dict[str, Any]] | None:
        """Run the calls in order; None when the turn ran out of time. With streamed speech, a filler line is said
        once per turn if the tools take longer than TTS_FILLER_AFTER_S."""
        filler: asyncio.Task[None] | None = None
        if self.speech is not None and self.filler and not t.filler_said:
            filler = asyncio.create_task(self._filler_after(t))
        try:
            results = []
            for call in calls:
                result = await self._run_tool(t, call)
                if result is None or t.interrupted:
                    return None
                results.append(result)
            return results
        finally:
            if filler is not None:
                filler.cancel()

    async def _filler_after(self, t: _Turn) -> None:
        await asyncio.sleep(TTS_FILLER_AFTER_S)
        if self.speech is None or t.interrupted:
            return
        t.filler_said = True
        obs.emit("speech.filler", "a tool is slow: a filler line is said", after_s=TTS_FILLER_AFTER_S)
        self.speech.feed_text(FILLER_LINE)
        self.speech.flush()

    def _cancelled(self, t: _Turn) -> TurnResult:
        """End an interrupted turn: nothing more is said (the caller wanted silence). What the person said and heard is
        kept; the unfinished reply's thinking and tool calls are not."""
        log.info("turn %s interrupted", t.turn_id)
        t.messages = _cut_short(t.messages[0], [*t.said, t.heard])
        self._commit(t, cut=True)
        return TurnResult(t.turn_id, "cancelled", "", False, t.tool_calls, t.model_calls, self._caller(t).channel.value,
                          t.cost, "interrupted", None)

    async def interrupt(self) -> bool:
        """Barge-in: stop the reply now. One call stops the model stream (the call is abandoned), the sentence
        queue and the body's speech. A turn that was still writing ends `cancelled`; one already written only stops
        speaking. Returns True if a turn was running. Never raises."""
        t = self._current
        if t is not None:
            if not t.interrupted:
                t.heard = self._heard(t.turn_id)[0]
            t.interrupted = True
            t.wake.set()
        self._keep_only_heard()
        for task in (self._model_task, self._tool_task):  # the model stream, or a tool call that is running
            if task is not None and not task.done():
                task.cancel()
        if self.speech is not None and (t is not None or self.speech.busy):
            try:
                await self.speech.cancel()
            except Exception as e:  # broad-except: an interrupt must always return
                log.warning("interrupt: the speech could not be cancelled (%s)", type(e).__name__)
        return t is not None

    def _heard(self, turn_id: str) -> tuple[str, bool]:
        """(the streamed sentences of a turn heard so far, is there nothing more to come)."""
        try:
            h = self.speech.heard(turn_id) if self.speech is not None else None
        except Exception as e:  # broad-except: an interrupt must always return
            log.warning("what was heard is not known (%s)", type(e).__name__)
            h = None
        return ("", True) if h is None else (h.text, h.complete)

    def _keep_only_heard(self) -> None:
        """A reply is often written long before it has been spoken. One cut off now, though its turn is finished, is
        kept as what was heard. No thinking follows it in the conversation, so this edit is safe (see `_finished`)."""
        for k in self._kept:
            if not k.cut:
                heard, complete = self._heard(k.turn_id)
                if not complete:
                    k.messages, k.cut = _cut_short(k.messages[0], [*k.said, heard]), True

    async def speak_line(self, text: str, suggested_id: str = "") -> str | None:
        """Say one line through the `speak` tool with the current turn's Caller (the streamed-speech `Say`).
        Returns the body's utterance id, or None if it was not said."""
        t = self._current
        caller = self._caller(t) if t is not None else Caller.for_turn([InputSource.BODY])
        r = await self.registry.call("speak", {"text": text[: self.speak_max_chars]}, caller)
        if not r.ok or r.content is None:
            return None
        uid = r.content.get("utterance_id")
        return uid if isinstance(uid, str) else None

    def _commit(self, t: _Turn, *, cut: bool = False) -> None:
        # The reply may repeat anything it was made from, so the turn carries the sources of its whole context: when an
        # older turn is trimmed, app content repeated in a later one still counts as app content.
        sources = list(dict.fromkeys(self.context_sources() + t.sources))
        self._kept.append(_Kept(t.turn_id, t.messages if cut else _finished(t.messages), sources, t.said, cut))
        while len(self._kept) > HISTORY_TURNS_MAX:
            self._kept.pop(0)

    async def _run_tool(self, t: _Turn, call: ToolCall) -> dict[str, Any] | None:
        """Run one tool call through the registry with the turn's Caller. None when the turn ran out of time."""
        t.tool_calls += 1
        caller = self._caller(t)
        remaining = t.remaining()
        if remaining <= 0:
            return None
        task = asyncio.ensure_future(asyncio.wait_for(self.registry.call(call.name, call.arguments, caller), remaining))
        self._tool_task = task
        try:
            r = await task
        except TimeoutError:
            obs.emit("tool.timeout", "a tool call outlasted the turn", tool=call.name[:64], timeout_s=round(remaining, 2))
            return None
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if not t.interrupted or (me is not None and me.cancelling()):
                raise  # this turn itself is being cancelled, not interrupted
            log.info("turn %s: a tool call was stopped by an interrupt", t.turn_id)
            return None
        finally:
            self._tool_task = None
        t.sources.append(InputSource.TOOL_RESULT)
        if call.name == "speak" and r.ok:
            t.spoke = True
            if isinstance(call.arguments, dict):
                t.said.append(str(call.arguments.get("text", "")))
        return self._tool_result_block(call, r)

    def _picture_block(self, image: Image) -> dict[str, Any]:
        """The picture itself only when approved for this picture; otherwise a note saying it was withheld."""
        approved = False
        if self.approve_picture is not None:
            try:
                approved = self.approve_picture(image) is True
            except Exception:  # broad-except: any failure of the approval callback is a refusal (the picture is withheld)
                log.exception("picture approval failed; the picture is withheld")
        obs.emit("agent.picture", "picture sent to the model" if approved else "picture withheld from the model",
                 image_id=image.image_id, sent=approved)
        return _image_block(image) if approved else _withheld_block(image)

    def _tool_result_block(self, call: ToolCall, r: ToolResult) -> dict[str, Any]:
        text = json.dumps(r.to_json(), ensure_ascii=False)
        failed = not r.ok
        if len(text.encode("utf-8")) > TOOL_RESULT_MAX_BYTES:
            failed = True
            text = json.dumps({"ok": False, "status": "error", "code": "result_too_large",
                               "message": "That result was too large to use."})
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        content += [self._picture_block(a) for a in r.attachments[:MAX_IMAGES_IN_CONTEXT]]
        block: dict[str, Any] = {"type": "tool_result", "tool_use_id": call.call_id, "content": content}
        if failed:
            block["is_error"] = True
        return block

    async def _call_model(self, t: _Turn, request: ModelRequest) -> ModelReply | tuple[str, str]:
        """One model call with at most MODEL_RETRIES_MAX retries; (outcome, code) when it gives no reply."""
        attempt = 0
        while True:
            if t.interrupted:
                return "cancelled", "interrupted"
            est = estimate_input_tokens(request)
            res = self.guard.reserve(request.model, est, request.max_tokens)
            if isinstance(res, Refusal):
                t.warning = None
                return "budget", res.cap
            call_id = f"m-{next(self._call_numbers)}"
            failure: ModelFailure | None = None
            reply: ModelReply | None = None
            streamed = _Streamed()
            sent = settled = False
            try:  # whatever happens in here, the reservation is settled exactly once
                t.model_calls += 1
                obs.emit("model.call_start", f"{request.model} request", model=request.model, call=call_id,
                         attempt=attempt, est_in_tok=est, max_out_tok=request.max_tokens, tools=len(request.tools),
                         messages=len(request.messages), client=self.model.name, thinking=request.thinking)
                if self.capture is not None:
                    self.capture.request(call_id, request)
                t0 = time.monotonic()
                timeout = min(MODEL_CALL_TIMEOUT_S, t.remaining())
                try:
                    if timeout <= 0:
                        raise ModelFailure("timeout", maybe_billed=False)  # never sent
                    sent = True
                    task = asyncio.ensure_future(self.model.complete(request, self._sink(t, streamed)))
                    self._model_task = task
                    try:
                        got = await asyncio.wait_for(task, timeout)
                    finally:
                        self._model_task = None
                    if not isinstance(got, ModelReply):
                        raise ModelFailure("malformed")
                    reply = got
                except ModelFailure as e:
                    failure = e
                except TimeoutError:
                    failure = ModelFailure("timeout")
                except asyncio.CancelledError:
                    me = asyncio.current_task()
                    if not t.interrupted or (me is not None and me.cancelling()):
                        raise  # this turn itself is being cancelled, not interrupted
                    # Interrupted. Thinking and tool-call text are billed as output but never reach the sink, so how
                    # much was produced is unknown: charged like any other call that gave no usable reply.
                    failure = ModelFailure("cancelled")
                except Exception as e:  # broad-except: a model client bug is one failed call, not a crashed turn
                    log.warning("the model client raised %s; treated as a failed call", type(e).__name__)
                    failure = ModelFailure("internal")
                settled = True  # before the call, so that nothing can charge it a second time
                if reply is not None:
                    cost, warning = self.guard.settle(res, reply.usage)
                else:  # a failed call may still be billed: the reserved worst case, unless it certainly never ran
                    cost, warning = self.guard.settle(res, failure.usage if failure else None,
                                                      failed=failure is None or failure.maybe_billed)
            finally:
                if not settled:  # leaving by an exception: free only if the request was never sent
                    self.guard.settle(res, None, failed=sent)
            t.cost += cost
            if warning and not t.warning:
                t.warning = warning
            ms = round((time.monotonic() - t0) * 1000, 1)
            first_delta_ms = None if streamed.first_at is None else round((streamed.first_at - t0) * 1000, 1)
            if reply is not None:
                u = reply.usage
                obs.emit("model.call_end", f"{request.model} {reply.stop_reason}", model=request.model, call=call_id,
                         ok=True, stop=reply.stop_reason, in_tok=u.input_tok, out_tok=u.output_tok,
                         cache_read_tok=u.cache_read_tok, cache_write_tok=u.cache_write_tok, ms=ms,
                         first_delta_ms=first_delta_ms,
                         blocks=len(reply.blocks), tool_calls=len(reply.tool_calls), dropped=reply.dropped,
                         text_cut=reply.text_cut)
                if self.capture is not None:
                    self.capture.reply(call_id, reply)
                return reply
            if failure is None:  # cannot happen; keeps the types honest
                failure = ModelFailure("internal")
            obs.emit("model.call_end", f"{request.model} failed: {failure.code}", model=request.model, call=call_id,
                     ok=False, ms=ms, first_delta_ms=first_delta_ms, attempt=attempt,
                     level="INFO" if failure.code == "cancelled" else "WARNING",
                     **describe_failure(failure))
            if self.capture is not None:
                self.capture.failure(call_id, failure)
            if failure.code == "bad_request":
                self.reset()  # the conversation itself may be what the API refused: start it afresh
            wait = min(max(failure.retry_after_s or 0.0, MODEL_RETRY_BACKOFF_S), MODEL_RETRY_BACKOFF_S * 4)
            if failure.retryable and streamed.chars and self.speech is not None:
                log.info("turn %s: the failed call had already been partly spoken; not retried", t.turn_id)
            elif failure.retryable and attempt < MODEL_RETRIES_MAX and t.remaining() > wait + 1.0:
                attempt += 1
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(t.wake.wait(), wait)  # an interrupt ends the wait at once
                if t.interrupted:
                    return "cancelled", "interrupted"  # and no further (paid) call is made
                continue
            return MODEL_FAILURE_OUTCOME.get(failure.code, "model_error"), failure.code

    def _sink(self, t: _Turn, streamed: _Streamed) -> TextSink:
        """The text callback for one model call: the console display (`on_text`) and the streamed speech."""
        def sink(piece: str) -> None:
            streamed.chars += len(piece)
            if streamed.first_at is None:
                streamed.first_at = time.monotonic()
                if t.inp.timing is not None and t.inp.timing.first_text_us is None:
                    t.inp.timing.first_text_us = now_us()
            if self.on_text is not None:
                try:
                    self.on_text(piece)
                except Exception:  # broad-except: a display callback must never break the reply
                    log.warning("the text display callback failed; the reply continues")
            if self.speech is not None and not t.interrupted:
                self.speech.feed_text(piece)
        return sink

    async def _say(self, t: _Turn, words: str) -> bool:
        """Speak through the speak tool (the same path, schema and boundary as a model's call). True if said."""
        if not words:
            return False
        r = await self.registry.call("speak", {"text": words[: self.speak_max_chars]}, self._caller(t))
        if not r.ok:
            log.info("turn %s: the reply could not be spoken (%s); it is shown on the console only", t.turn_id, r.code)
        return r.ok

    async def _fail(self, t: _Turn, outcome: str, code: str) -> TurnResult:
        """End a turn that did not finish: nothing of it is kept in the conversation, a fixed line is said."""
        line = FALLBACK.get(outcome, FALLBACK["internal"])
        if outcome == "budget":
            line = FALLBACK["budget"]
        log.warning("turn %s ended: %s (%s)", t.turn_id, outcome, code)
        if self.speech is not None and not t.interrupted:
            try:  # what was already streamed is said to its end; the fixed line follows it
                await asyncio.wait_for(self.speech.finish(), MODEL_CALL_TIMEOUT_S)
            except TimeoutError:
                log.warning("turn %s: the streamed speech did not finish in time", t.turn_id)
        t.messages = []
        caller = Caller.for_turn(self.context_sources() + t.sources)
        spoken = False
        if t.interrupted:  # the person asked for silence: the fixed line is not said
            log.info("turn %s: interrupted while ending; the fixed line is not said", t.turn_id)
        else:
            try:
                spoken = (await asyncio.wait_for(self.registry.call("speak", {"text": line}, caller),
                                                 MODEL_CALL_TIMEOUT_S)).ok
            except TimeoutError:
                spoken = False
        return TurnResult(t.turn_id, outcome, line, spoken, t.tool_calls, t.model_calls, caller.channel.value,
                          t.cost, code, None)
