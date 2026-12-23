# Review of the 23 Dec uncommitted work, before the first paid voice conversation

Read-only review (no code changed, no paid call, `.env` and private `data/` not opened). Scope: `git diff` and the
untracked files on 23 Dec 2026: `brain/talk.py`, `brain/agent/timing.py`, the spend, history, taint and thinking changes
in `brain/agent/`, system prompt v1 and `household.txt`, the loopback check, `start-companion.ps1`, and the unreviewed
P3-02 face service.

"Verified" means run here with fakes (SimBody, fake speech model, FakeModel; scratch tests outside the repo).
"Read" means found by reading only. API statements were checked on the vendor's documentation pages on 23 Dec 2026
(Thinking configuration, Thinking with tool use, Prefix checks on thinking blocks, Claude Haiku 5.5 overview).

## Result

No high finding. Nothing found that can overspend past a cap, charge a call twice, send a request the API documents
as invalid, widen the app channel, or put spoken words in a log or tracked file. Two medium findings affect how the
first conversation behaves; the rest are low.

## Findings, highest first

### M1. A press just after letting go lets the earlier words be answered (and paid for) while the person is speaking. Verified

`brain/talk.py:168-178` (`TalkSession.answer`). A press interrupts whatever turn is running at that moment. If the
press comes while the previous utterance is still being decoded (about 0.3 s after release), no turn is running yet,
so nothing is cancelled; the decode then finishes and `answer` starts a paid turn while the button is down. Run with
fakes: the model was called for utterance A, its reply began to be spoken over the person, was cut by the "while
held" barge-in, and was kept in history as `(interrupted)`. One wasted paid call each time (about $0.0002 on Haiku)
and the body talks over the speaker for a moment. The same happens to answers queued behind `_turn_lock`.

Fix: in `answer`, before `run_turn`, drop the text (or hold it and join it to the next utterance) when the button is
down now (`self._ptt`) or a press came after this utterance's release.

### M2. One exception in the per-chunk path ends the whole session. Verified

`brain/talk.py:124-135` and `:299-300`. `listen()` calls `self.push(chunk)` with no guard, and `run_talk` re-raises
whatever ended the listener. Run with fakes: a segmenter that raised once on one chunk ended `run_talk` with that
`RuntimeError` (the clean-up ran; the session was over). The segmenter itself raises only on state errors, but the
voice-activity model runs on every chunk.

Fix: catch `Exception` around `self.push(chunk)`, count and print one line, call `pipeline.end_of_stream()` to close
any open utterance, and carry on; give up only after several in a row.

### L1. The "cautious" token estimate is not cautious for the current tokenizer. Read, against the docs

`brain/agent/loop.py:91` `CHARS_PER_TOKEN_LOW = 3` ("real text is about 4"). The Haiku 5.5 page says 1M tokens is
roughly 2.5M characters, so a request can hold about 20 percent more input tokens than estimated. The estimate feeds
the reservation, the charge for a failed call ("reserved worst case"), the charge for an interrupted call and the
100,000-token test for Haiku's 5 times rate. Successful calls are charged from real usage, so the error is small
(fractions of a cent) and only at a cap's edge. Fix: use 2.

### L2. An interrupted call is charged without its hidden thinking. Read

`brain/agent/loop.py:784`. The output estimate is the streamed text only. With thinking on, thinking tokens are
billed as output but never streamed as text (Haiku 5.5's default display is "omitted"), so a barge-in during thinking
is charged about 1 output token where up to `max_tokens` may be billed: at most $0.0005 a time on Haiku. Fix: when
`request.thinking`, charge `max_tokens` of output for a cancelled call (or settle it with `failed=True`).

### L3. A reservation can be left unsettled. Read

`brain/agent/loop.py:757` and `:789`. Anything that raises between `reserve` and `settle` (a client that returns a
non-`ModelReply` object other than None reaches `reply.usage` at 789; `capture.request` at 757 if it ever raised)
leaves the reservation in `guard.reserved` for the rest of the run. That lowers headroom; it cannot overspend.
Fix: settle in a `finally`, and test `isinstance(reply, ModelReply)` instead of `reply is not None`.

### L4. Latent: replacing an old picture mid-turn will break the thinking prefix check once pictures are approved. Read, against the docs

`brain/agent/loop.py:438-463`. The docs say a thinking block is invalid if any earlier message changed after it was
produced, with a possible HTTP 400 on Haiku 5.5 and Sonnet 5.5. `_enforce_image_rule` rewrites an older kept turn in
place when a third picture arrives, which can happen from a tool result while the turn in progress still holds
thinking blocks. Not reachable today: every picture is withheld. Fix before P1-02's approval is wired: apply the
picture rule only when a turn is committed. Same family: the tool list is rebuilt per call from the channel, which
changes from console to app after a tool result; it is safe only while both channels are offered the same tools (a
test holds that today).

### L5. `max_tokens = 1024` covers thinking and the spoken text together. Read, against the docs

`config.toml` `[caps] max_tokens`. With `live_thinking = "on"`, an answer the model thinks long about can stop at
`max_tokens` and be spoken cut off mid-sentence (the loop accepts `max_tokens` as a reply). Not a defect; worth
knowing for the first run. `live_thinking = "off"` is valid for Haiku 5.5 at low effort (docs table), and the start
check refuses it for other models.

### L6. `start-companion.ps1`. Read and parsed (0 parse errors, ASCII only); not run

No harmful step found: it never pairs, edits config or stops a process, the default is the free stand-in, and `-Live`
still passes through the brain's own consent flag, key check and caps. Notes:
- `:88-90` disconnects every `_adb-tls-connect` entry that is not the chosen serial, including another device's.
- `:79-84` with no address, a single non-phone device (an emulator) is chosen over the phone's automatic entry.
- The example `PHONE-IP:PORT` (address removed 23 Dec) in the script, README and lane note is the phone's real LAN address (private
  range; low).

### L7. P3-02 face service (first review). Read; header parser fuzzed (200,000 inputs, only `FaceServiceError`)

Not on the voice path. No blocking defect.
- `brain/vision/faceservice.py:209`: quality is measured on the full-size crop in float32 and float64. A face filling
  a 48-megapixel photo (the allowed maximum) needs about 1 GB for a moment. Fix: shrink the crop first.
- `brain/vision/facesheet.py:146-153`: the contact sheet shows real faces and stays under `data/` until deleted by
  hand; the 10-minute temporary-picture rule does not cover it (the command says so when it ends). An OpenCV error
  while drawing a tile is not caught and would end the command with a traceback.
- `brain/vision/facecheck.py` now shares `detect_rows`: stills over 640 px on the long edge get three detector
  passes instead of one (slower; results merged).

## Checked and found sound

- **Spend.** One `settle` per reserved call on every path tried: success, failure, retry, interrupt, session stop
  (3 interrupted calls gave 3 `cost.update` events, each above zero). SDK retries are off. A stand-in run persists
  nothing. `prices.json` matches the Haiku 5.5 page ($0.10 in, $0.50 out, $0.01 cache read, $0.125 cache write, 5
  times over 100,000 tokens).
- **API requests.** `thinking: {"type": "disabled"}` is accepted by Haiku 5.5 at high effort or lower and refused by
  Sonnet 5.5; the code sends it only for the live model and only for the three listed models. Leaving out all
  thinking of finished turns while keeping the turn in progress whole is allowed ("the oldest, the newest, or all,
  but not one in between"). The system prompt and household notes are fixed for the run and the clock goes in the
  new user message, as the docs advise. Interrupted turns are kept as user then assistant text, so roles alternate.
- **App channel.** Spoken text enters as `InputSource.BODY`; taint now carries forward when old turns are trimmed;
  `delete_person_data` is console only in the catalogue; pictures stay withheld; `household.txt` has no tool path.
- **Privacy.** A fake live session with marker words: the words appeared only in `capture/` (on because
  `[logging] full_prompts = true`; talk says so at start), not in events, Python log records, `state.json` or
  `health.json`.
- **Loopback.** `create_body` refuses any non-loopback host for the phone body.
- **Ctrl+C.** `stop_on_signal` woke the Windows event loop in 0.3 s (in-process `raise_signal`; a real console
  Ctrl+C was not sent).

## Not checked

A real API call, a real phone (reconnect during a turn, playback reports), a console Ctrl+C, running
`start-companion.ps1`, the face service on real photographs, and the full test suite (already running elsewhere).
