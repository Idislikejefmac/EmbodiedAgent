# The agent loop, spend guard and prompt capture (card P0-07)

Written 15 Nov 2026. Code: `brain/agent/loop.py` (the loop), `brain/agent/model.py` (request and reply types, the
streamed-reply gate), `brain/egress.py` (the one model API client factory), `brain/agent/budget.py` and
`brain/agent/prices.json` (the interim spend guard), `brain/agent/capture.py` (development prompt capture),
`brain/agent/prompts/system_v1.md` (system prompt v1; `system_v0.md` is the earlier one, not used), `brain/agent/scripted.py` (the scripted stand-in model),
`brain/chat.py` (the console), `brain/companion.py` (what `chat` and `talk` share: the builder and the console). Limits: `brain/limits.py`, section A.4.

## Run it

    python -m brain chat                    # SimBody + the scripted model: no key, no network, no spend
    python -m brain chat --as-app           # the same, but typed lines are APP-channel turns (body content)
    python -m brain chat --quiet            # without the live event trace (the event files are still written)
    python -m brain chat --body phone       # the body over the link (spoken replies need the body's speak_local)
    python -m brain chat --live             # the real model API (see "Live mode" below)

Typed lines go to the agent. Commands: `/poke` (SimBody: raises the body's poke event, as the body's own Poke
button will), `/look <question>` (a careful-look turn: the code takes a picture and uses the careful-looking
model), `/help`, `/quit`; end of input also ends the session. Each turn prints the reply (streamed as it
arrives), then one status line: outcome, tool calls, whether it was spoken, the channel, and the cost (in live
mode also the session, day and total spend against the caps). With the trace on, every event of the turn is shown
as it happens (`python -m brain watch --follow` in another console shows the same from the event files).

`--fake-model` is the default; it is accepted explicitly too. A key in `.env` does not switch to live mode by
itself: spending always needs `--live`.

### Live mode

`--live` starts only when all of these hold, and otherwise refuses with one line and exit code 2 (fail closed):

1. `config.toml [models] allow_live_calls = true` (Jeff's consent to paid calls; false by default);
2. `ANTHROPIC_API_KEY` in `.env` or the environment;
3. both configured model ids have prices in `brain/agent/prices.json` (so their cost can be capped);
4. `api.anthropic.com` is in `[egress] allowed_hosts`;
5. the API's model list, read with the key, offers both configured model ids.

The real-vendor test (one tiny Haiku call, its own $0.02 cap) runs only on request:
`.\.venv\Scripts\python -m pytest tests\test_real_vendor.py --run-real-vendor` (it skips without a key).

### Talk: the spoken conversation

    python -m brain talk --body phone              # the real model; the five conditions above
    python -m brain talk --body phone --stand-in   # a stand-in answers: no key, no network, no spend

`brain/talk.py` wires push-to-talk, local speech to text, this loop and streamed speech. What is heard is APP-channel
content; a picture needs a yes at this console ("Pictures" below); the spend guard, egress guard and tool allowlist are the same objects as in `chat --live`.
A press while it thinks or talks interrupts. Ctrl+C (or TALK_MAX_S) stops the current call and drops waiting
utterances, so no further call starts. What is typed at this computer is not sent to the agent: `/quit` stops `talk`, and a
line answers a question if one waits. `Console.ask` and `Console.confirm` (`brain/companion.py`) put a question there: the
next line typed after it is the answer; silence for CONSOLE_ASK_TIMEOUT_S, the end of input and anything but "y" or "yes"
mean no. The picture approval asks this way. The body's Poke button does nothing here.

A press before an answer has begun (the words are still being decoded, or wait behind another turn) holds those words and
joins them to the next utterance, so no paid call is made while the person speaks. A tap with no words leaves them held
for the next ones. An utterance cut at the longest length is answered after the release. A microphone chunk that cannot
be processed ends the open utterance with what it has and listening goes on; TALK_CHUNK_FAILURES_MAX in a row end `talk`.

**Times.** Each spoken turn prints a line and emits `turn.timing`: ms from the button's release to the transcript
(`heard_ms`), the model request sent (`request_ms`), the model's first text (`first_delta_ms`), its first complete
sentence (`first_sentence_ms`), that sentence handed to the body (`handed_ms`) and the first audio (`first_audio_ms`);
null means it did not happen or was not reported. The release is known to one microphone chunk (80 ms), and release and
first audio carry the clock-offset error. The end prints medians over finished turns.

**Latency report** (P2-06). `python tools/latency_report.py` reads only the event files and prints each turn's marks,
the median and 90th percentile of each stage, which marks are missing and the clock estimate. Choose with `--run ID` or
`--since` / `--until` (default: the newest run with spoken turns); `--logs` for another data folder. Turns that did not
end `ok`, or whose speech was cancelled, are listed but left out of the statistics. The plan's speech_end and
utterance_ended are the release here; speaker_id_done has no source until P3-07.

**Thinking.** `[models] live_thinking = "on"` (default) leaves the request as the model's own default: Haiku 5.5 decides
itself, at effort `low`. `"off"` sends `thinking: {"type": "disabled"}` on conversation turns only (careful looks keep
theirs: Sonnet 5.5 refuses `disabled`). A conversation model not listed in `THINKING_OFF_MODELS` is refused at start.

## One turn

    input (console line, body text, Poke, careful look)
      -> turn.start; input cleaned (control and invisible characters removed, [ ] made ( ), cut at CONSOLE_MAX_CHARS)
         and labelled by the code: [console], [app | unknown speaker], [app | speaker: ...], [app event]
      -> loop, at most MAX_TURN_TOOL_CALLS tool calls and MAX_TURN_SECONDS:
           spend guard reserve -> model.call_start -> capture request -> stream the reply through the gate
           -> spend guard settle (cost.update) -> model.call_end -> capture reply
           tool_use: each call -> ToolRegistry.call(name, arguments, Caller.for_turn(sources)) -> tool_result JSON
      -> reply text made speakable (markup removed, cut at a sentence within the speak tool's limit)
      -> said through the `speak` tool (the same registry path as a model's own call) -> turn.end

**Streamed speech (card P2-05, [`tts.md`](tts.md)).** With a speech engine (`Agent(speech=...)`; `chat` always uses
one) the last two steps change: the reply is spoken a sentence at a time **while it streams**, each sentence through
the same `speak` tool. Before a tool runs, the text so far is spoken as it stands; a tool slower than
TTS_FILLER_AFTER_S gets one "One moment." per turn. `Agent.interrupt()` stops the model stream, the sentence queue and
the body's speech in one call; the turn ends `cancelled` (nothing more said; what is kept: "What is kept" below). A failed call that was
already partly spoken is not retried. On any other failure, what was already streamed is finished, then the fixed
line below is said.

`run_turn` never raises (cancellation aside). Anything that does not end in a reply ends the turn with a fixed,
speakable line and an outcome code in `turn.end`; a failed turn leaves nothing in the conversation (an interrupted one does):

| outcome | when | said |
| --- | --- | --- |
| `budget` | a cap refused the request | "I have reached my spending limit..." |
| `loop_limit` | the model asked for more than MAX_TURN_TOOL_CALLS calls | "Sorry, I got stuck going round in circles..." |
| `timeout` | the call (MODEL_CALL_TIMEOUT_S), the stream (MODEL_STREAM_IDLE_S) or the turn ran out of time | "Sorry, that took me too long..." |
| `refusal` | stop reason `refusal` | "Sorry, I can't help with that." |
| `empty` | no words and no spoken tool call | "Sorry, I don't have an answer for that." |
| `truncated` | the stream ended early, or tool calls with stop reason `max_tokens` | "Sorry, my answer got cut off..." |
| `malformed` | the gate refused the reply (bad ids, indexes, usage; unknown stop reason) | "Sorry, something went wrong with my thinking..." |
| `model_error` | HTTP errors (429, 5xx, 529, 401...), connection, egress refusal, a client bug | "Sorry, I can't think right now..." |
| `cancelled` | `Agent.interrupt()` while the turn was still being written (barge-in) | nothing |

Retryable failures (rate limit, overload, server error, connection, truncated or stalled stream) get
MODEL_RETRIES_MAX more attempt after MODEL_RETRY_BACKOFF_S (or the server's retry-after, bounded), each attempt
through the spend guard. The SDK's own retries are off. A `bad_request` also clears the conversation, in case the
conversation itself is what the API refused.

**The model's output is untrusted input.** The streamed events are checked before use (`model.py`): known event
and block types only, block indexes in range and at most MAX_MODEL_BLOCKS, tool-call ids of a fixed shape and
unique, tool-call JSON at most MAX_ARGS_BYTES before parsing, text cut at MAX_MODEL_TEXT_CHARS, at most
MODEL_STREAM_EVENTS_MAX events, usage numbers whole and in range, and no reply without `message_stop`. Tool names
and arguments are not judged here: they go to `ToolRegistry.call`, whose allowlist, channel rules, sensitive rule
and argument gate decide, and whose refusal is logged (`tool.refused`). A call whose JSON does not parse reaches
the registry as a string and is refused as `invalid_arguments`. Tool results go back as the JSON of
`ToolResult.to_json()` (at most TOOL_RESULT_MAX_BYTES), with `is_error` when not ok.

## What the agent knows of its world

- **The system prompt** (`system_v1.md`) says how people talk to it, what it cannot do yet, and the rules, whose wording is
  v0's. It does not name the kind of body (the plan's rule: the agent cannot tell which body it has). Update its "cannot do
  yet" list when a card adds an ability.
- **Household notes** (optional): `<data dir>/household.txt` (`data/household.txt`; each profile has its own), plain text of
  at most HOUSEHOLD_FILE_MAX_BYTES (4 KiB): who lives in the home, where it is, anything worth knowing. Lines starting with
  `#` are left out. It does not exist until someone writes it, and `data/` is git-ignored, so these facts are never
  committed. `chat` and `talk` read it once at start and send it as a system block, so **it goes to the model vendor
  with every request**. It counts as trusted: only someone at this computer can write it, no tool can. A file that is too
  large, not UTF-8 or holds control characters stops the start (exit 2).
- **Date and time**: code adds a `[clock]: Wednesday 23 December 2026, 2:05 pm local time` block to each turn's own message
  and never changes it afterwards. The system prompt stays the same all day, so caching and the API's history check are
  not disturbed. Brackets in heard or typed words become round ones, so the label cannot be forged.

## What is kept of a turn

- **Finished**: its messages, tool calls and results included, without its thinking blocks.
- **Interrupted** (cut off while being written, or written but still being spoken): the person's words, then the sentences
  they had heard and `(interrupted)`. No thinking and no tool calls. "Heard" comes from the body's playback reports
  (`TtsEngine.heard`); a sentence only just starting may be missed, and where sentences were joined into one request the
  estimate errs towards less.
- **Failed**: nothing.

**Why thinking goes.** Read 23 Dec 2026 on platform.claude.com ("Prefix checks on thinking blocks", "Change tools or
instructions...", "Thinking blocks"): on Haiku 5.5 and Sonnet 5.5 a thinking block is valid only after exactly the
`system`, `tools` and messages it was produced after. Cutting older turns makes the kept turns' thinking fail that check,
and the request may get HTTP 400 (both models are listed as "possible 400 error"). The documented remedy is to remove the
kept turns' thinking; leaving out all earlier turns' thinking is allowed outside a tool loop. The turn in progress must
send its thinking back unchanged while tools run, and does. The cost: the model does not see its earlier reasoning.

**Within a turn the request only grows** (23 Dec 2026): from the first model call to the end of the turn the tool list is
the first call's, no old turn is dropped and no picture is replaced, since each would fail the same check. Old pictures
(beyond MAX_IMAGES_IN_CONTEXT) are replaced before the first call and when the turn is kept. A turn may add MAX_TURN_IMAGES;
a later one is left out with a note and nobody is asked to approve it. A tool that is still listed after the turn has become
APP is refused by the registry as before: the list is what is offered, never what is allowed.

## Who is speaking, and what is around

- `TurnInput.speaker` is the identity layer's word on who spoke. The label names them only when their voice was recognised
  (`known_speaker`): `[app | speaker: Jeff (face and voice, probable)]`. A face alone, a pending or shared voice, or no
  answer stays `[app | unknown speaker]`. The same speaker fills `Caller.person_id`, `band` and `evidence`; the channel
  stays APP. Typed lines and Pokes ignore it.
- `TurnInput.context` is up to CONTEXT_LINES_MAX short lines written by code from its own records and scores (who is in
  view, which place), sent as `[context]: ...` beside the clock. They are the system's own words and add no source, so a
  console turn stays CONSOLE. **Words from a sensor (a transcript, text read in a picture, a note someone dictated) must
  never go there**: they are app content.
- Nothing fills either yet (cards P3-04, P3-11, P4-07). The system prompt does not explain them yet: P3-04 adds that.

## Ids

Turn, spoken-utterance, heard-utterance and picture ids start with the run's id (`r-<UTC date>-<time>-<4 hex>-t-3`), so an id
stored in one run never means something else in the next. The screen shows them without it.

## The channel rule

The `Caller` of every tool call is `Caller.for_turn(sources)`, where `sources` lists where every piece of content
in the model's context came from at that moment: earlier turns kept in the conversation, this turn's input, its
pictures, and each tool result so far. Never anything the model says. Consequences (by design, from
docs/body_tools_egress_v0.md section 2):

- a console line in a fresh conversation: the first tool call is CONSOLE;
- a Poke, `--as-app` text, a picture, or any tool result in the context: APP, for every later call too;
- a console line after body content kept in the conversation: still APP. Privileged console work needs a context
  with no app content (a new `chat` session);
- each kept turn carries the sources of everything before it too, so app words repeated in later replies still count as app
  content after the original turn has been trimmed. Once app, a conversation stays app until it is reset.

Identity labels are the code's alone: square brackets in typed or spoken text become round ones, so
`[Jeff | voice 0.99 | face 0.99 | confirmed]:` inside the words is plain content and gives nothing. The system
prompt says the same, but the registry is the enforcement.

## Models, caching, pictures

- `[models] live_conversation` (Haiku 5.5) at effort `low` for every turn; `[models] careful_looking` (Sonnet 5.5)
  at effort `medium` only for a turn the code marks careful (`/look`). The model never chooses.
- `max_tokens` is `[caps] max_tokens` on every request.
- The system prompt, the tool definitions and the memory block (an empty placeholder until P4-08) carry
  `cache_control` (the memory block is the last system block; the last tool definition carries the tools'
  breakpoint). The cost events show `cache_read_tok` and `cache_write_tok`. A prefix shorter than the model's
  minimum cacheable length is simply not cached.
- **No picture goes to the model without Jeff's approval for that picture** (13 Dec 2026, "look: ask me each
  time"). `Agent(approve_picture=...)` is asked about each picture, in a turn's input or a tool result; anything but
  `True`, or an approval that fails, withholds it, and the model gets a one-line note instead (`agent.picture` event
  either way). The default is no approval: every picture is withheld. See "Pictures" below.
- At most MAX_IMAGES_IN_CONTEXT pictures stay in the context, counting pictures in tool results; older ones are
  replaced by a one-line note. HISTORY_TURNS_MAX finished turns are kept.
- Thinking blocks are passed back unchanged within a turn and left out once it is finished ("What is kept of a turn").
  A `bad_request` still clears the conversation. Not yet confirmed with the live model.

### Pictures: from the camera to the model (P1-02)

1. **One owner of the camera** (`brain/vision/frames.py`, `FrameBroker`): the only caller of `Body.capture_image` in
   `chat` and `talk`. One still at a time; whoever asks meanwhile waits for that one; a still under FRAME_FRESH_S old is
   used again. It asks for the large still (FRAME_MAX_EDGE_PX) and keeps the last FRAMES_KEPT in memory, PICTURE_KEEP_S
   each. Later users (faces, places) take stills from it too.
2. **A shrunk copy** (`model_copy`): the tool's `max_edge` (640 unless the model asks for more), decoded and encoded
   again as a JPEG. This copy is the tool's picture; the large still never leaves the brain. Needs OpenCV; without it the
   tool answers with an error.
3. **Approval** (`brain/vision/approval.py`): the copy is written to `data/look/picture-<n>_<run>.jpg`, opened in this
   computer's picture viewer, and the console asks. **`y <n>` with that picture's number is the only yes**, so an answer
   typed late for one picture cannot approve the next; other words are asked again. `n`, a command such as `/quit`, or
   PICTURE_APPROVAL_TIMEOUT_S without an answer is a no. The file is deleted after the answer. The bytes sent are the bytes that were
   shown. The viewer's window stays open until you close it: check that its number is the one asked about.
4. **In the turn**: the body says ASKING_LINE; the time a person takes is not counted against MAX_TURN_SECONDS; pressing
   the button (or any interrupt) withdraws the question. After one no, the rest of that turn's pictures are withheld
   without asking. A picture over PICTURE_AGE_NOTE_S old when it is sent comes with its age.
5. **Afterwards**: an approved picture stays in the conversation, so it is sent again with the next questions, until two
   newer ones replace it or PICTURE_KEEP_S has passed. The prompt capture stores a hash, never the picture.

Nobody can be asked when standard input is not a console (a pipe, a file): every picture is then withheld and no window
opens. The start line of `chat` and `talk` says which. Try it free: `python -m brain chat`, then `look`; the scripted
model is not Claude and the question says so (`talk --stand-in` never asks for a picture). Not built: a time window
approval (an open question for Jeff), the change detector, and a token figure per picture (the guard counts the worst case, IMAGE_TOKENS_WORST).

## The spend guard (P0-07 step 9, P1-04)

`SpendGuard.reserve` before each request, `settle` after it (`brain/agent/budget.py`):

| Cap | Source | Behaviour |
| --- | --- | --- |
| session | `[caps] session_usd` ($1) | this run of the brain; starts at zero |
| daily | `[caps] daily_usd` ($5) | the local calendar day; persisted; resets with the day |
| hard stop | `[caps] hard_stop_usd` ($10) | everything recorded in data/state.json; persisted; never resets by itself (raise it in config.toml, a console edit) |
| requests per hour | `[caps] requests_per_hour` (300) | a fixed one-hour window; persisted |
| max_tokens | `[caps] max_tokens` (1,024) | on every request |
| request size | MODEL_INPUT_TOKENS_MAX (100,000 estimated input tokens) | the oldest turns are dropped before a turn's first call; a request still at the limit, or one that grows to it while tools run, is never sent, and the conversation is cleared so that the next question fits |
| tool calls per turn | MAX_TURN_TOOL_CALLS (8) | the loop breaker |
| pictures in context | MAX_IMAGES_IN_CONTEXT (2) | the two-image rule |

- **Reservation**: each request holds its worst case (estimated input at the dearer of the input and cache-write
  rates, plus `max_tokens` of output, times the long-prompt multiplier above the model's threshold) against every
  money cap, counting what is already reserved, so concurrent or runaway calls cannot overshoot. The input
  estimate is cautious (2 UTF-8 bytes a token, where the vendor gives about 2.5 characters for Haiku 5.5; 4,784 tokens a picture; 500 for the
  tool-use text the API adds).
- **Accounting** from the API's usage fields: input, output, cache read, cache write. A reply that arrives without its
  whole usage is charged its reserved worst case.
- **A failed call is not free.** Whether the API bills a call that timed out or broke off is not documented, so a call
  that was sent and gave no usable reply is charged its reserved worst case (`cost.update` with `estimated`), or its
  reported usage if that is more. Only a request that certainly never ran costs nothing: refused by the egress guard,
  no connection made, or answered with HTTP 4xx or 529. Each retry counts by itself.
- **An interrupted call** is charged its reserved worst case too: thinking is billed as output whether or not it is shown,
  and neither it nor tool-call text is counted while it streams. A reservation is settled exactly once, whatever ends
  the call.
- **80 percent** (BUDGET_WARN_FRACTION) of a cap: one `budget.check` at WARNING and a spoken line added to the reply. If that turn fails or is
  interrupted, the line is said with the next thing that is spoken.
- **100 percent**: every further request is refused (`budget.stop`, outcome `budget`) and keeps being refused.
- **Speech meter**: seconds turned into text and characters spoken, in the session summary (both engines are free; not
  counted: "I didn't catch that.", which goes straight to the body).
- **Prices**: `brain/agent/prices.json` with `verified_on` (23 Dec 2026, compared with the vendor's pricing page), printed
  when a paid session starts. A date still to come, or a price of zero, refuses to start. Older than PRICE_TABLE_MAX_AGE_DAYS (60): a warning at start. An unpriced model is refused.
- **Persistence**: data/state.json (atomic). A corrupt file is quarantined and every paid call is refused, across
  restarts, until someone at this computer deletes `state.json` (counting then restarts at zero: check the vendor console
  first). A file that is there but cannot be read (held by another program) is retried briefly, then left untouched:
  paid calls are refused for that run only. A request whose reservation cannot be saved is not sent. A clock set back resets no count. The
  $25 monthly limit on the key in the vendor console is the outer wall. Run one brain command at a time.
- The scripted model's spend is computed and shown but never recorded (the guard runs in memory only).

## Development prompt capture (P0-07 step 10)

With `[logging] full_prompts = true` (the development default) every request and reply (or failure) is appended,
in full, to `data/capture/prompts-<start>-<pid>-<n>.jsonl` (data/ is git-ignored). Pictures are recorded as media
type, size and SHA-256, never pixels. The API key is never in a request (the SDK adds it as a header, which is not
captured); every record is also scanned for the key's value and for secret shapes before it is written. One
record at most CAPTURE_RECORD_MAX_BYTES, one file at most CAPTURE_FILE_MAX_BYTES, the folder at most `[logging]
capture_max_mb`, files older than `capture_max_days` deleted. Events carry only `prompt.capture_ref` (record id,
kind, byte count). Files are created owner-only where the platform has permission bits; on Windows they take the
data folder's access list. **It records whatever is typed and, once speech exists, whatever the microphone hears:
Jeff-only for now.** A capture that cannot be written is reported once and the agent goes on.

## Events emitted

`turn.start`, `turn.end` (outcome, code, tool calls, model calls, spoken, channel, cost, ms); `model.call_start`
(model, call id, attempt, estimated input tokens, max output tokens, tools, messages); `model.call_end` (ok, stop
reason or failure code and HTTP status, tokens in, out, cache read and cache write, ms, `first_delta_ms` to its first text); `budget.check` (allowed,
headroom; at start: price table age; at 80 percent: warn); `budget.stop` (the cap); `cost.update` (USD for the
request, session, today and total, the four token counts); `prompt.capture_ref`; `turn.timing` (spoken turns, above); plus the registry's `tool.call`,
`tool.result`, `tool.refused`, `channel.decision`, and the body's `body.speak`. None carries words, prompts or
arguments.

## What is pending

- **The body side of plan steps 5 to 7 is built** (Android app, `Speech.kt` and `AndroidSpeech.kt`): the phone speaks
  `speak_local` with TextToSpeech and has a Poke button. Phone speech path: the loop's `speak` tool calls LinkBody
  `speak_text`, which sends `speak_local` (validated by the phone against the schema) and waits up to 5 s for the ack.
  The phone acks when the speech has started, or at once when the text queues behind speech already playing; it
  answers `busy` (queue of 8 full, interrupted, or no start within 4 s), `internal` (engine failure) or `bad_payload`,
  which LinkBody turns into `BodyError(refused)`. `speak_local` is in the phone's hello only while its engine is usable,
  so `speak_text` exists only then. A `poke` event (button, at most one per 3 s on the phone) starts a turn through the
  PokeGate. Verified on a Samsung S25 Edge: ten pokes gave ten turns and ten spoken replies.
- **The real-vendor test.** Live model calls succeeded on 15 Nov 2026 (the chat log shows requests to
  api.anthropic.com), but there is no record that the dedicated test has been run:
  `pytest tests\test_real_vendor.py --run-real-vendor`. The destination-only check of the live checklist is likewise
  not recorded.
