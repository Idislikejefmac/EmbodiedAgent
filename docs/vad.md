# Voice activity and the utterance segmenter (card P2-03)

Status: built 6 Dec 2026, not yet tried on the phone. Gate G3 falls after this card; the wiring into speech to text
and the agent loop (P2-04) is not started.

The segmenter turns the microphone's `AudioChunk`s into utterances: a `SpeechStarted` event, then an
`UtteranceEnded` event with exact start and end times and the audio held in memory. Code:
`brain/voice/segmenter.py` (the state machine), `brain/voice/vad.py` (the voice-activity model behind a small
interface), `brain/voice/vadmodel.py` (the pinned model file and its checks), `tools/fetch_vad_model.py` (the
one-time download). It reads only `AudioChunk`, so it works with any body.

## Jeff's decisions that shape it (6 Dec 2026)

| Topic | Decision | What the code does |
| --- | --- | --- |
| Push-to-talk first | "with push to talk it should continue listening until that button is released (or 30 seconds until we get this worked out)" (DEC-051, in part) | The button owns the utterance: the first chunk with `ptt` set starts it, the first without starts a tail: `PTT_TAIL_MS` (250 ms) more audio is kept, then it ends (`released`); a new press inside the tail ends it there and starts a new utterance. The tail adds that much to release-to-text time and does not count towards the minimum length. No silence ends it while the button is held, and the end-of-turn hook is refused for it |
| Utterance cap | "DEC-050: raise the cap to 30 seconds" | At `UTTERANCE_MAX_S` (30 s) the utterance is cut and ended, flagged `forced` (`max_length`) |
| After the cap | Not decided | No continuation piece. Nothing more is collected until the release (push-to-talk) or a silence (hands-free). `Segmenter._force_cut` is the one place to add one |
| Hands-free end silence | Not decided (DEC-051 open for hands-free) | The plan's 500 ms, as `VAD_END_SILENCE_MS`, marked provisional |
| Recordings | "DEC-023: as recommended": encrypted or not at all | Nothing is written. Plan step 7 (a WAV file per utterance) is skipped because no encrypted store exists; the audio stays in memory in the event |
| Silero VAD | "install silero-vad: yes"; PyTorch not approved | Only the ONNX model is taken from the pinned wheel and run with onnxruntime. The package's Python code and PyTorch are never installed |

## How it works

States, as in the plan: `silence`, `speech_started`, `speech`, `trailing_silence`, `utterance_ended`. Audio is cut
into 32 ms frames (512 samples, what Silero takes at 16 kHz); each frame gets a speech probability.

- **Push-to-talk mode** (the default): only the button starts an utterance. 300 ms of pre-roll is put in front, so
  a word begun a moment before the press is kept.
- **Hands-free mode**: a frame at or above `VAD_START_THRESHOLD` starts an utterance (with pre-roll); it ends after
  `VAD_END_SILENCE_MS` of frames below `VAD_END_THRESHOLD`. A press during it hands it to the button.
- **Too short**: held (push-to-talk) or spoken (hands-free, first to last speech frame) for less than
  `UTTERANCE_MIN_MS` gives `UtteranceEnded` with `kept` false and no audio. A forced cut is always kept.
- **End-of-turn hook**: `Segmenter.end_turn()` ends a hands-free utterance at once (for a speech vendor's own
  end-of-turn signal, the plan's fallback). It does nothing while the button is held.
- **Never stuck open**: a new `stream_id` ends an open utterance (`stream_change`; if the button is still held on the
  new stream, a new utterance starts); lost chunks (a gap in `seq`) of more than `SEGMENT_GAP_MAX_MS` end it (`gap`;
  each lost chunk counts at least `SEGMENT_NOMINAL_CHUNK_MS`, so a short chunk after a hole cannot hide it), a
  shorter gap is bridged and counted in `lost_chunks`; a chunk that is not 16 kHz mono `pcm_s16le` ends it
  (`bad_format`) and is skipped; a repeated or backward `seq` is ignored, but `SEGMENT_SEQ_RESTART_CHUNKS` of them in
  a row mean the body's counter restarted (`seq_restart`: the stream is followed again from that chunk);
  `end_of_stream()` ends it (`stream_end`); a live driver ends it (`stalled`) when no audio comes for
  `SEGMENT_STALL_S`: `segment_stream` does, and `mic-check` does through `listen(on_idle=...)`.
- **Times**: `t_start_us`, `t_end_us` on the brain clock and `t_body_start_us`, `t_body_end_us` on the body clock,
  each taken from the chunk the audio came from plus the samples since. The start is the first pre-roll sample; the
  end is just after the last sample collected (with push-to-talk, the last sample of the tail).
- **Replay equals live**: nothing reads a clock, so `segment_chunks(recorded_chunks, vad)` gives the same events
  as the live run (tested with the fake and with the real model). Only the stall timer is live-only.
- **Events**: `speech.started` and `speech.ended` go to the event log (`python -m brain watch`), with ids, times
  and lengths, never audio.
- `UtteranceAudio.chunks()` gives the audio as chunks the speech-to-text engine accepts (`SttEngine.feed`).

## Constants (`brain/limits.py`, section A.7)

| Name | Value | Note |
| --- | --- | --- |
| `VAD_START_THRESHOLD` | 0.5 | Silero's default |
| `VAD_END_THRESHOLD` | 0.35 | Silero's default (start minus 0.15) |
| `VAD_END_SILENCE_MS` | 500 | hands-free only; provisional, DEC-051 open for hands-free |
| `VAD_PRE_ROLL_MS` | 300 | rounded up to whole frames: 320 ms |
| `UTTERANCE_MIN_MS` | 300 | shared with speech to text |
| `UTTERANCE_MAX_S` | 30 | DEC-050 |
| `PTT_TAIL_MS` | 250 | audio kept after the push-to-talk release (G3 try 2: the last word was clipped) |
| `SEGMENT_GAP_MAX_MS` | 500 | provisional |
| `SEGMENT_STALL_S` | 1.0 | provisional |
| `SEGMENT_NOMINAL_CHUNK_MS` | 80 | the least a lost chunk counts for when a hole is measured |
| `SEGMENT_SEQ_RESTART_CHUNKS` | 4 | backward `seq` in a row taken as a restarted counter; provisional |
| `VAD_MODEL_MAX_BYTES`, `VAD_WHEEL_MAX_BYTES`, `VAD_LOCK_MAX_BYTES` | 16 MiB, 32 MiB, 16 KiB | file caps, checked before reading |

Tuning is the `Settings` dataclass in `segmenter.py` (each value range-checked). There are no `config.toml` keys
for it yet: they would be added to the config schema and the chaos manifest when tuning shows a need.

## The model

| | |
| --- | --- |
| Source | PyPI wheel `silero_vad-6.3-py3-none-any.whl`, SHA-256 `4ac390372ab796e13051684f3f61bb87e2ee49ed947626285f4d55a19e6a3b90` |
| File used | `silero_vad/data/silero_vad.onnx`, 2,204,103 bytes, SHA-256 `f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31` |
| Why this file | The package's own default ONNX model (opset 16; inputs `input`, `state`, `sr`). It runs on onnxruntime 1.32 and takes 16 kHz (and 8 kHz). The wheel's `silero_vad_16k_op15.onnx` (16 kHz only, opset 15) gives the same output on a test frame; it was not needed |
| Licence | MIT, "Copyright (c) 2020-present Silero Team" (the wheel's `LICENSE`, 1,075 bytes, SHA-256 `2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b`, installed next to the model) |
| Runtime | onnxruntime on the CPU, one thread, from the `stt` extra (already installed). No PyTorch |

Fetch it once (the brain itself never downloads anything):

    .\.venv\Scripts\python tools\fetch_vad_model.py           # downloads the pinned wheel with pip, takes out 2 files
    .\.venv\Scripts\python tools\fetch_vad_model.py --list    # is it installed and does it match the pins?

The tool runs `pip download --no-deps --only-binary=:all: silero-vad==6.3` into a new, empty folder, refuses a
wheel whose SHA-256 is not the pinned one, reads only the model and the licence out of it with `zipfile` (each
checked against its own pinned size and SHA-256), moves them into `data/models/vad/silero_vad-6.3/` and writes
`data/models/vad/lock.json`. `data/` is git-ignored. Every time the brain loads the model it checks the folder holds
exactly those two plain files, that the lock agrees with the pins in `brain/voice/vadmodel.py`, and the size and
SHA-256 of the bytes it then hands to onnxruntime.

## Trying it

    .\.venv\Scripts\python -m brain mic-check --body phone --seconds 60 --segment push-to-talk
    .\.venv\Scripts\python -m brain mic-check --body phone --seconds 60 --segment push-to-talk --transcribe

Each utterance's start and end is printed as it happens; with `--transcribe` the speech model is loaded and warmed before listening starts, and each kept utterance is
decoded the moment it ends (release, the 30 s cap, or hands-free end) while listening continues; its words and the
milliseconds from release to text print at once. Decodes run one at a time off the audio path, and the summary waits for any still running. `--segment hands-free` lets the voice-activity model start and end them.

    .\.venv\Scripts\python -m brain mic-check --body phone --seconds 60 --segment push-to-talk --transcribe --echo

With `--echo` (it needs both `--segment` and `--transcribe`) the body speaks "I heard: <words>" (or "I heard nothing.") as soon as each utterance is decoded, through the body's own speech, interrupting any earlier echo; a failed speech request prints one line and listening carries on. No model call is made and nothing is written. Push-to-talk records only while the button is held, so the echo is not heard back; hands-free utterances that start while the body speaks are dropped by the half-duplex gate (below).

## Echo handling (card P2-07 steps 1 to 4, built 6 Dec 2026)

Built ahead of P2-06 with Jeff's go on 6 Dec 2026, in `brain/voice/duplex.py`. `mic-check --segment ...` uses it.
Steps 5 to 8 (open-mic barge-in, choosing the default by numbers, wake word, conversation modes) are not built.
Revised the same evening after a read-only audit (14 findings; all fixed, one had already been fixed by the P2-05 work).

| Part | What it does |
| --- | --- |
| `SpeakingGate` | Knows when the body is speaking, on the brain's clock: from the moment a line is sent until the body's `playback_finished` for it, or, for a body that sends no playback events, until its estimated playing time (`TTS_EST_S_PER_CHAR` a character plus `TTS_EST_SLACK_S`, counted from the end of the line before). A `playback_started` for a line it was not told about ("I didn't catch that.") also counts, until its finish or `GATE_UNSENT_PLAYBACK_MAX_S` (30 s); at most `GATE_UNSENT_PLAYBACK_KEPT` (8) such lines are held, the oldest giving way. Every span is followed by `ECHO_TAIL_MS` (300 ms) for the room's echo. A cancel at time t ends every span that began at or before t; a line sent after it is left alone. The streamed speech tells the gate of each of its cancels once the body acknowledged the stop (`SentenceSpeech(on_cancel=gate.note_cancel)`), so sentences dropped on the body (they never report) do not hold the gate to their estimates |
| Half-duplex (the default) | A hands-free utterance whose **speech** overlaps a speaking span (tail included) is dropped before speech to text, counted and logged (`speech.gated`). The speech runs from the first frame the voice-activity model called speech to the end of the last one (`UtteranceEnded.t_speech_start_us`, `t_speech_end_us`), not the padded window with the pre-roll (320 ms) and the end silence (500 ms): with the padding, a reply that began up to about 600 ms after the body stopped was dropped whole. Now speech that begins more than `ECHO_TAIL_MS` after the body's finish is kept, and speech that begins inside the tail is still dropped. A push-to-talk utterance is never dropped |
| Push-to-talk barge-in | While the button is held the body's speech is cut off: at the press, and again whenever speech begins while it is still held (a line sent, or a `playback_started`: for example the reply to an earlier utterance that was still being prepared, or "I didn't catch that."). Each calls the pipeline's interrupt; only if it returned without an error are the gate's spans ended (a failed one leaves the gate covering the speech, and says so). `speech.barge_in` gives when (`press` or `while held`), the outcome (`stopped` or `failed`) and the time it took. With `--echo` the interrupt is `Body.stop`; with `--reply` it is the agent's `interrupt()` (model stream, sentence queue, its speech) and then `Body.stop`, so speech the agent does not own stops too. When a press takes over a hands-free utterance that the body's own speech had opened, the audio before the press (less the pre-roll) is cut off, so the body's words are not transcribed with the person's |
| Own-voice guard | The lines the body said are kept in memory for `OWN_VOICE_WINDOW_S` (10 s) after they finished. A hands-free transcript is dropped (`speech.own_voice`) only if it has at least `OWN_VOICE_MIN_WORDS` (7) words **and** at least `OWN_VOICE_MATCH_THRESHOLD` (0.85) of its letters lie in runs of `OWN_VOICE_MIN_RUN_CHARS` (5) or more characters (spaces counted) that also occur, in order, in those lines (`echo_score`: words lower-cased, punctuation and apostrophes dropped, joined by single spaces, compared character by character, so a misheard word costs only its own letters). The window is counted back from when the utterance's speech began, not from when its text arrived (a decode can wait in the queue or be retried), and a line sent after the utterance's speech ended is not compared |
| Self-trigger count (step 1) | `tts-check --listen` listens to the body's microphone with the hands-free segmenter while the check speaks, and prints how many utterances it emitted: those whose speech overlaps the body's (self-triggered; the gate drops them) and those outside it |

### The own-voice guard's rule, measured

The rule trades missed echoes against dropped replies. A dropped genuine reply is lost silently, while an echo that
gets past the guard only makes the agent answer itself; and the gate already drops echo while the body speaks, and
push-to-talk (the default) is never checked. So the rule prefers never dropping a genuine reply. Measured on the
cases below (`tests/test_echo_audit.py` holds the same table; the audit's examples are included). Old rule: 0.7 of the
words in runs of two or more words, any length. New rule: as above.

| | Echoes caught | Genuine replies kept |
| --- | --- | --- |
| Old rule | 9 of 12 | 14 of 22 |
| New rule | 11 of 12 | 21 of 22 |

| Kind | The body said | Heard | Words | Old rule | New rule |
| --- | --- | --- | --- | --- | --- |
| echo | The weather in Seattle is lovely today, with sunshine all afternoon. | The weather in Seattle is lovely today, with sunshine all afternoon. | 11 | 1.00, dropped | 1.00, dropped |
| echo | The weather in Seattle is lovely today, with sunshine all afternoon. | weather in Seattle is lovely to day with sunshine | 9 | 0.78, dropped | 1.00, dropped |
| echo | The weather in Seattle is lovely today, with sunshine all afternoon. | the weather in seattle is lonely to day | 8 | 0.62, kept (wrong) | 0.88, dropped |
| echo | The quick brown fox jumps over the lazy dog. | quick down fox jump over lazy dog | 7 | 0.29, kept (wrong) | 0.96, dropped |
| echo | I set a timer for ten minutes, starting now. | set a timer for ten minutes starting now | 8 | 1.00, dropped | 1.00, dropped |
| echo | Your next meeting is at three o'clock with the design team. | next meeting is at three o clock with the design team | 11 | 0.82, dropped | 1.00, dropped |
| echo | Did you say turn left at the lights? | did you say turn left at the lights | 8 | 1.00, dropped | 1.00, dropped |
| echo | I can't see anything in front of the camera right now. | i cant see anything in front of camera right now | 10 | 1.00, dropped | 1.00, dropped |
| echo | Sure, I will remind you tomorrow morning at eight. | sure will remind you tomorrow morning at eight | 8 | 0.88, dropped | 0.90, dropped |
| echo | Did you say turn left at the lights? | turn left | 2 | 1.00, dropped | 1.00, kept (wrong) |
| echo | Your next meeting is at three o'clock with the design team. | your next meeting is at tree o'clock with a design team | 11 | 0.82, dropped | 0.98, dropped |
| echo | I can't see anything in front of the camera right now. | i can see any thing in front of the camera right now | 12 | 0.58, kept (wrong) | 1.00, dropped |
| genuine | Did you say turn left at the lights? | turn left | 2 | 1.00, dropped (wrong) | 1.00, kept |
| genuine | Do you want me to set a timer for ten minutes? | set a timer for ten minutes | 6 | 1.00, dropped (wrong) | 1.00, kept |
| genuine | Do you mean the red one? | the red one | 3 | 1.00, dropped (wrong) | 1.00, kept |
| genuine | Say yes please if you agree. | yes please | 2 | 1.00, dropped (wrong) | 1.00, kept |
| genuine | The weather in Seattle is lovely today, with sunshine all afternoon. | Is the weather in London as nice? | 7 | 0.43, kept | 0.46, kept |
| genuine | The weather in Seattle is lovely today, with sunshine all afternoon. | Yes, lovely. Shall we go for a walk this afternoon? | 10 | 0.00, kept | 0.41, kept |
| genuine | The weather in Seattle is lovely today, with sunshine all afternoon. | the weather is fine thanks | 5 | 0.40, kept | 0.50, kept |
| genuine | Do you want me to set a timer for ten minutes? | yes set a timer for ten minutes please | 8 | 0.75, dropped (wrong) | 0.71, kept |
| genuine | Did you say turn left at the lights? | no I said turn right at the lights | 8 | 0.38, kept | 0.59, kept |
| genuine | The weather in Seattle is lovely today, with sunshine all afternoon. | what is the weather in seattle like tomorrow | 8 | 0.50, kept | 0.51, kept |
| genuine | Sure, I will remind you tomorrow morning at eight. | remind me tomorrow morning at eight | 6 | 0.67, kept | 0.93, kept |
| genuine | Do you want me to set a timer for ten minutes? | ten minutes | 2 | 1.00, dropped (wrong) | 1.00, kept |
| genuine | Do you want me to set a timer for ten minutes? | yes please set a timer for ten minutes thank you | 10 | 0.60, kept | 0.56, kept |
| genuine | The weather in Seattle is lovely today, with sunshine all afternoon. | will the sunshine in seattle last all afternoon tomorrow | 9 | 0.44, kept | 0.44, kept |
| genuine | The weather in Seattle is lovely today, with sunshine all afternoon. | is the weather in seattle always lovely in the afternoon | 10 | 0.40, kept | 0.74, kept |
| genuine | Your next meeting is at three o'clock with the design team. | can you move the design team meeting to three o'clock tomorrow | 11 | 0.27, kept | 0.25, kept |
| genuine | I can't see anything in front of the camera right now. | what can you see in front of the camera right now | 11 | 0.64, kept | 0.67, kept |
| genuine | Did you say turn left at the lights? | should I turn left at the lights or go straight | 10 | 0.50, kept | 0.50, kept |
| genuine | Sure, I will remind you tomorrow morning at eight. | will you remind me tomorrow morning at eight please | 9 | 0.44, kept | 0.65, kept |
| genuine | Do you want me to set a timer for ten minutes? | do you want to set a timer for ten minutes | 10 | 1.00, dropped (wrong) | 1.00, dropped (wrong) |
| genuine | Your next meeting is at three o'clock with the design team. | who is in the design team meeting at three | 9 | 0.33, kept | 0.38, kept |
| genuine | I can't see anything in front of the camera right now. | can you see anything in front of the camera now | 10 | 0.70, dropped (wrong) | 0.76, kept |

The two the new rule gets wrong: a two-word echo ("turn left") is let through (any transcript under seven words is),
and a person who repeats the agent's whole question back word for word within 10 s ("do you want to set a timer for
ten minutes") is dropped. On a full memory (64 long lines) one decision takes well under a second
(`test_the_guard_decision_is_fast_enough_on_a_full_memory`; about 0.13 s measured on a worst case).

Choices made here (not Jeff's; open to change): the guard checks hands-free transcripts only (a push-to-talk press is
deliberate, and a person may quote the agent); the guard's rule and numbers (above); speech that begins inside the
300 ms tail is still dropped whole (the tail was kept, as the audit fix asked, since no test showed it must change);
barge-in while held interrupts the new speech rather than holding it until the release (simpler, and the same path
as the press); a body that reports no playback and receives a line just after the stop can still play it during the
hold. With `--echo`, the body repeats the person's words, so saying the same seven or more words again hands-free
within 10 s is dropped as the body's own voice. The limits are provisional.

    .\.venv\Scripts\python -m brain tts-check --body phone --tries 10 --listen   # nobody speaks: counts self-triggers

**Not run on the phone** (6 Dec 2026): step 1's number, step 2's "zero self-triggered utterances in 2 minutes of TTS"
and step 3's "agent stops within 200 ms" are owed; they need the phone. The guard's table is text, not speech heard
by the phone's microphone and decoded: its numbers are a check of the rule, not of the room.

## Tests

- `tests/test_vad_segmenter.py`: the state machine with a fake voice-activity model (three scripted signals stand in
  for the plan's three recorded files, which may not be recorded yet), push-to-talk, the cap, the hook, gaps, stream
  changes, stalls, replay, events.
- `tests/test_echo_handling.py`: the gate (with and without playback events, unknown speech, cancel, bounds), the
  own-voice measure (exact echo, partial echo, genuine replies sharing words), the pipeline's gating and barge-in
  (also through the real streamed speech on the sim body), and `tts-check --listen` on the sim body.
- `tests/test_echo_audit.py`: the audit fixes: the gate tests the speech itself (replies just after the tail kept,
  speech inside it dropped), barge-in while the button is held, the guard's table and rule, its window counted from
  the speech, bounded unsent spans, the streamed speech's cancel closing the spans, a failed interrupt, a late cancel,
  a press taking over an echo, the refused Windows port, the named limits.
- `tests/test_vad_model.py`: the pins, refusals of changed or extra files, the caps, the fetch tool with fakes (no
  network).
- `tests/test_vad_real_model.py`, opt-in with `--run-real-model`: the real model on SAPI-synthesised sentences:
  probability high on speech and low on silence, five sentences give five hands-free utterances, push-to-talk keeps
  one across pauses, replay is identical, one changed byte is refused.

## Not built or not done

- Plan step 7 (WAV per utterance): skipped, DEC-023 (above).
- Continuation after the 30 s cap: not decided.
- No `config.toml` keys for tuning.
- Connected to speech to text and a stand-in agent only in `mic-check` (`--transcribe`, `--echo`, `--reply`); the
  real agent loop's voice wiring waits for P2-06.
- The plan's acceptance test (20 spoken sentences with natural pauses, 19 single and complete) and its check with
  real speech on the phone are Jeff's to run at G3. The probability plot of plan step 1 is replaced by the real-model
  test above (numbers, not a plot).
