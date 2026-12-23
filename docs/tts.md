# Text to speech: replies streamed a sentence at a time (card P2-05)

The reply starts playing on the body while the model is still writing it. Built 6 Dec 2026.

## Jeff's decisions (6 Dec 2026)

- **"voice: phone"**: the body's own voice speaks (on the phone, Android's TextToSpeech through `speak_local`). No
  voice vendor. The card's steps 4 (vendor WebSocket path) and 8 (Android voice as fallback) are dropped: the body's
  voice is the engine.
- **"build with stand-in"**: no paid model call. Everything is built and tested against stand-ins that stream text
  the way the real model does (`StandInReplyModel` in `brain/agent/scripted.py`, and the test doubles).
- **"go P2-05"**, with a reduced P2-01: built are the immediate stop (`stop_audio_out`), the `playback_started` and
  `playback_finished` events with timestamps, and loudspeaker routing (already in `AndroidSpeech.kt`, checked). The
  PCM `audio_out` player (P2-01 steps 1 to 3) is **deferred** until a laptop or cloud voice is chosen.

## How it works

| Part | Where | What it does |
| --- | --- | --- |
| `speakable()` | `brain/voice/tts.py` | Removes what a voice should not read: markdown, bullets, links, code fences, HTML tags, emoji (with their variation selectors and keycaps) and other symbols, control characters. Symbols that carry meaning become words: "5 > 3" is "5 greater than 3", "2 * 3" "2 times 3", "2^3" "2 to the power of 3", "−5" "minus 5", "20°C" "20 degrees C", and ×, ÷, ±, ≥, ≤, ≠, ≈. A list number ("2. ") is dropped only at the start of a line. A code-side guard; the system prompt also asks for plain words |
| `SentenceSplitter` | same | Cuts the stream into sentences. Knows abbreviations ("Mr.", "e.g."; "No." only before a number), decimals, initials (after a capitalised word, and not before a common opener such as "Then"), numbered list items at the start of a line (a number on its own mid-line, "How many? 42.", is a sentence), ellipses, closing quotes, new lines. Waits for the next word before deciding (the whole word after an initial). No sentence is longer than `TTS_SENTENCE_MAX_CHARS` (250): a longer one is cut at a comma or space, whether or not it has an end |
| `TtsEngine` | same | The interface: `start`, `feed_text`, `flush`, `end_text`, `finish`, `cancel`, `spoke`, `pending`, `busy`. A laptop or cloud voice can be added behind it later |
| `SentenceSpeech` | same | The engine for the body's own voice: each complete sentence goes to the body, queued behind the one before (`interrupt: false`). What lies inside a ``` code block is not spoken (inline `code` is: a name in backticks is usually worth saying) |
| Agent loop | `brain/agent/loop.py` | Streams the model's text into the engine (`speech=`), flushes before a tool call, says "One moment." once per turn if a tool takes over `TTS_FILLER_AFTER_S` (1.5 s), and `interrupt()` cancels everything. The turn ends when the model's text is complete (`end_text`); handing the last sentences to the body goes on in the engine's own time, so a long reply on a slow body never runs past the turn's deadline |
| `chat` | `brain/chat.py` | Uses streamed speech for every reply |

Sentences go through the agent's `speak` tool (`Agent.speak_line`), so the registry's boundary and events apply to
each one, as they did to the whole reply before.

**Pacing.** At most `TTS_BODY_QUEUE_MAX` (3) sentences are on the body and not yet finished; the rest wait in the
brain, where a cancel drops them at once. Sentences that are waiting when the body has room are joined (up to
`TTS_MERGE_MAX_CHARS`, 400) into one request, which also sounds smoother. Pacing starts with the first sentence: a
sentence gives up its place when the body reports it finished or, failing that, when its estimated playing time is over
(`TTS_EST_S_PER_CHAR` a character plus `TTS_EST_SLACK_S`, generous, so a body that reports nothing never runs dry).

**Playback events that arrive early.** The phone acks `speak_local` when the sentence starts playing and sends
`playback_started` straight after, and the ack comes back through the `speak` tool's registry, so the event can arrive
before the engine knows the utterance id. Such events are kept (at most `TTS_EARLY_EVENTS_KEPT`, for
`TTS_EARLY_EVENT_KEEP_S`) and replayed when the sentence is registered. The echo gate (`brain/voice/duplex.py`) does the
same for a line whose playback was reported before its rename to the body's id.

**Cancel.** `Agent.interrupt()` is one call: it abandons the model call (its stream stops), drops the sentence
queue, and calls `Body.stop(motion=False, audio=True)`, which sends `stop_audio_out`; the phone cuts off what is
playing and drops its queue. It also stops a tool call that is running, and cuts short a wait before a retry (no
further model call is made). A turn still being written ends with outcome `cancelled`; a turn already
written only stops speaking. Either way the conversation keeps the sentences heard, marked `(interrupted)`
([`agent_loop.md`](agent_loop.md), "What is kept of a turn"). A turn that is ending with a failure says no fixed
apology once interrupted. An interrupted model call is charged its cautious input estimate (the stream may already
have billed). A reply already partly spoken is never retried after a failure, since the retry would say it again. A
cancel touches only what was on the body when it came: a new reply that starts while the stop is on its way keeps its
sentences, and a second cancel keeps the first one's time. The phone also stops its speech when the link to the brain
drops (`BrainLink.teardown`), since nothing could cancel it any more.

## Measuring (the card's acceptance)

Every number comes from the body's `playback_started` and `playback_finished` events (protocol/v0.md section 4.10),
put on the brain's clock with the link's clock offset:

- **First audio**: from the moment the first sentence was complete to the body starting to play it. Target 400 ms
  (`TTS_FIRST_AUDIO_TARGET_MS`).
- **Gap**: from one sentence's end to the next one's start, when the next was already waiting on the body. Target
  under 500 ms (`TTS_GAP_TARGET_MS`). A gap because the model had not written the next sentence yet is reported
  separately (`max_wait_ms`).
- **Cancel to silence**: from the cancel call to the body reporting the playing sentence `stopped`, or 0 if nothing
  was known to be playing (`speech.reply_end` then says `silence_measured: false`). A sentence that starts after the
  cancel counts as a failed cancel. Target 200 ms (`TTS_SILENCE_TARGET_MS`).

Each sentence and reply logs `speech.sentence`, `speech.playback`, `speech.reply_end` (with `within_targets`) and
`speech.reply_cancelled` events: written to `data/logs` by `chat` (and shown in its live trace), so
`python -m brain watch --type "speech.*"` shows them afterwards. `tts-check` and `mic-check --reply` print the same
numbers as lines instead.

```powershell
.\.venv\Scripts\python -m brain tts-check --body phone          # 1 reply, then 10 cancels; prints the numbers
.\.venv\Scripts\python -m brain tts-check --body sim --tries 10  # the same on the simulator
```

`tts-check` needs no model and costs nothing: a fixed three-sentence reply is fed in pieces at a fast model's pace,
then each of `--tries` replies is cancelled 0.8 s after it starts. It ends `ok` only if every target is met and every
cancel went silent. A try counts as silent only if the body was heard to start the reply and then reported a started
sentence `stopped`; a try where nothing was heard, or no `stopped` came, measured nothing and fails the check.

### Hearing it on the phone (free)

```powershell
.\.venv\Scripts\python -m brain mic-check --body phone --seconds 120 --segment push-to-talk --transcribe --reply
```

Hold the button, speak, release. A **stand-in** (not the model: no call, no spend) answers with three sentences that
repeat what it heard, streamed a sentence at a time through the real agent loop. Press the button while it talks and
it stops (push-to-talk barge-in, now part of the voice pipeline in `brain/voice/duplex.py`; with `--segment hands-free`
the half-duplex gate and the own-voice guard also apply: docs/vad.md "Echo handling"). The console prints the timing of each reply ("first audio ... ms", "sentence 2 started ... ms after", "silent
... ms after the cancel").

## Measured on 6 Dec 2026 (simulators only)

| Where | First audio | Longest gap | Cancel to silence (10 tries) |
| --- | --- | --- | --- |
| SimBody (`tts-check --body sim`; its voice starts 40 ms after a request) | 46 ms | 48 ms | 10 of 10, 0 ms |
| Loopback link, a test body that answers like the phone with a voice of zero delay (brain and link overhead only) | 3 ms | 2 ms | 10 of 10, median 2 ms, worst 6 ms (stop acknowledged in a median 7 ms) |

**Owed:** the same on the phone (`tts-check --body phone`), where Android's voice adds its own start-up time to
first audio and to each gap; and the card's "10 real replies contain nothing unspeakable", which needs paid calls.

## Limits

`TTS_SENTENCE_MAX_CHARS`, `TTS_MERGE_MAX_CHARS`, `TTS_BODY_QUEUE_MAX`, `TTS_EST_S_PER_CHAR`, `TTS_EST_SLACK_S`,
`TTS_FILLER_AFTER_S`, the three targets, `TTS_CHECK_TRIES_MAX`, `TTS_QUIET_WAIT_S`, `STANDIN_WORDS_MAX_CHARS`,
`SIM_SPEECH_CHARS_PER_S`, `TTS_GONE_KEPT`, `TTS_EARLY_EVENTS_KEPT`, `TTS_EARLY_EVENT_KEEP_S`, the `tts-check` waits
(`TTS_CHECK_CANCEL_AFTER_S`, `TTS_CHECK_EVENT_WAIT_S`, `TTS_CHECK_SETTLE_S`, `TTS_CHECK_SPEECH_WAIT_S`) and the
stand-in's pace (`STANDIN_FIRST_TEXT_S`, `STANDIN_PIECE_S`, `STANDIN_PIECE_CHARS`) are in `brain/limits.py` (section
A.8; `TURN_GRACE_S` sits with `MAX_TURN_SECONDS`). The phone's speech queue limits are in `Limits.kt`
(`SPEECH_MAX_QUEUED`, `SPEECH_START_TIMEOUT_MS`, `SPEECH_BASE_MS`, `SPEECH_PER_CHAR_MS`, `SPEECH_MAX_MS`). All are
provisional.

## Known limits

- Android's TextToSpeech is given one sentence at a time, so each sentence pays the voice's start-up time after the one
  before ends: that is the gap the phone measurement will show.
- Each sentence is synthesised on its own, so a long reply may sound a little disjointed (the card's stated risk).
  Joining waiting sentences softens this.
- With the model's text arriving faster than speech, the first sentence's latency is what the listener notices; the
  prompt asks for a short first sentence.
- Sentences handed over after a turn has ended go through the `speak` tool with an app-channel caller (the least
  privileged), since the turn's own caller is gone; `speak` is allowed on both channels.
- The splitter's sentence-opener list (`SENTENCE_STARTERS`) is a heuristic: "Plan A. Then..." ends after "A.", while
  an initial before a name ("J. Smith") does not.

**Audit, 6 Dec 2026.** A read-only audit found 5 medium and 11 low defects in this card; all are fixed with tests
(`tests/test_tts_audit.py`, and tightened checks in `tests/test_tts.py`), including the first test that runs the agent,
the tool registry and the link together.
