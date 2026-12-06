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

With `--echo` (it needs both `--segment` and `--transcribe`) the body speaks "I heard: <words>" (or "I heard nothing.") as soon as each utterance is decoded, through the body's own speech, interrupting any earlier echo; a failed speech request prints one line and listening carries on. No model call is made and nothing is written. Push-to-talk records only while the button is held, so the echo is not heard back; hands-free with `--echo` may hear itself (not fixed yet).

## Tests

- `tests/test_vad_segmenter.py`: the state machine with a fake voice-activity model (three scripted signals stand in
  for the plan's three recorded files, which may not be recorded yet), push-to-talk, the cap, the hook, gaps, stream
  changes, stalls, replay, events.
- `tests/test_vad_model.py`: the pins, refusals of changed or extra files, the caps, the fetch tool with fakes (no
  network).
- `tests/test_vad_real_model.py`, opt-in with `--run-real-model`: the real model on SAPI-synthesised sentences:
  probability high on speech and low on silence, five sentences give five hands-free utterances, push-to-talk keeps
  one across pauses, replay is identical, one changed byte is refused.

## Not built or not done

- Plan step 7 (WAV per utterance): skipped, DEC-023 (above).
- Continuation after the 30 s cap: not decided.
- No `config.toml` keys for tuning.
- Not connected to speech to text or the agent loop (P2-04 wiring, after gate G3).
- The plan's acceptance test (20 spoken sentences with natural pauses, 19 single and complete) and its check with
  real speech on the phone are Jeff's to run at G3. The probability plot of plan step 1 is replaced by the real-model
  test above (numbers, not a plot).
