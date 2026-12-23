# Where the project stands

The current state. [`../CLAUDE.md`](../CLAUDE.md) is the entry point and loads this file. Last updated 13 Dec 2026.
Update it whenever a session ends with the state changed.

## Now

- **G1 is GO (Jeff, 13 Dec about 10:50, "G1 GO"), given without the real-model checklist** (paid calls still off;
  [`gates/G1.md`](gates/G1.md) lists what is carried to the first paid run). DEC-054, DEC-016 and DEC-040 answered 13 Dec
  (as recommended), plus Jeff's picture rule (shrunk, temporary, kept on the laptop; `testing/DECISIONS.md`). All of Phase 0 is built.
  **P2-02 (microphone) is built and heard on the phone on 6 Dec, not committed:** `python -m brain mic-check --body
  phone --seconds 12 --transcribe` gave 148 chunks, 0 lost, echo canceller and noise suppressor on, and the local
  speech model printed Jeff's words. The 5-minute loss run is closed (Jeff, 13 Dec: "mic run counts", the 6 Dec 300 s push-to-talk run, 0 of 3,729 lost). Still owed on P2-02: steps 5 and 8 (saved recordings wait
  for an encrypted store, DEC-023) and on-screen pairing (deferred by Jeff; only debug builds have a microphone). The
  README and the body documents were updated on 6 Dec. Next: P2-03 (segmenter), then the P2-04 wiring; gate G3 after P2-03. The real-model G1
  checklist is still owed ([`gates/G1.md`](gates/G1.md)). State of this work: [`lanes/EmbodiedAgent.md`](lanes/EmbodiedAgent.md).
- **Everything below, up to the 6 Dec evening work, is committed and pushed** to `main` (7 Dec, on Jeff's "commit").
  The "(uncommitted)" marks below are from before that commit. Commit and push only when Jeff asks.
- **The full chaos run passed on `7fbd7ca`** (25 Nov: seeds 1 to 5, 23,615 of 23,615 pass, all invariants held, about
  11 minutes), recorded in `gates/G1.md`. It stays valid while only documents change. Run
  `python -m brain chaos --full` when Jeff asks, with no Android build running (low memory stopped an earlier run).
- **The phone has the 6 Dec 19:00 debug build (P2-05 and its audit fixes), installed 13 Dec** over Wireless debugging
  (`adb pair` with the code and pairing port the phone shows, then `adb connect`; if `adb devices` lists the phone
  twice, `adb disconnect` the `_adb-tls-connect` entry or `adb reverse` fails). Launch the app with
  `adb shell monkey -p com.jmd.embodied.body -c android.intent.category.LAUNCHER 1`. Use `--wait 300` on phone checks:
  the default 30 s is too short to reach the phone.

- **Lane handoff and `/back` added on 6 Dec, not committed:** `LANE_RULES.md`, `tools/history_size.py` with its test,
  `.claude/skills/back/`, and a few lines in `CLAUDE.md`. This window is lane `EmbodiedAgent`
  (`lanes/EmbodiedAgent.md`); `/back` worked after a real clear on 6 Dec.

- **6 Dec, afternoon (uncommitted):** Jeff answered DEC-050 (utterance limit 30 s, now in `brain/limits.py`; the
  affected tests and mypy pass, the full pytest was not repeated) and DEC-051 for push-to-talk (listen until
  release, or 30 s). He approved the Silero voice-detection model (only its ONNX file, without PyTorch), said
  "button: ok" and "mic run: later", and set the face rule (stored as values only, no photographs unless needed and
  he is told; `testing/DECISIONS.md`). **P2-03 (segmenter) is built. Gate G3 is GO (Jeff, 6 Dec about 15:32), after three
  tries on the phone ([`gates/G3.md`](gates/G3.md)).** His ADJUST was built first and tried: a big green "LISTENING"
  button, decoding as soon as the button is released with a 250 ms tail (`PTT_TAIL_MS`), and `mic-check --echo`, where
  the phone says "I heard: ..." (free). Release to text took 0.3 to 0.45 s. Claude's spoken reply waits for paid
  calls; Jeff will set up the key "later".
- **6 Dec, after G3 (uncommitted):** P2-04's laptop-only parts are built: name hints from `data/stt_hints.txt`,
  timeout plus one retry and then a spoken "I didn't catch that.", and a `speech.release_to_text` event. Jeff chose
  "speech to text: laptop only" (DEC-024), so the plan's cloud steps are dropped. Two read-only Fable audits found
  13 medium or low defects and no high ones, in the mic link and phone and in the voice pipeline. All are fixed with
  tests. Full pytest then passed: 2,847 passed, 0 failed. Quick chaos passed (39 s). The Android unit tests, lints and
  build passed. The new phone build is installed, and try 4 on the phone was clean (`gates/G3.md`). P2-04's
  acceptance test was run on the phone (four tries, 6 Dec): small.en float16, 9 of 10 right, median 330 ms; Jeff
  accepted it ("accept small.en float16 at 330 ms"; `config.toml` and `stt.md` updated, uncommitted). Still owed on
  P2-04: the "Syd" hint check on the real model (needs Jeff's list of names). Open questions
  for Jeff live in [`questions.html`](questions.html). One order-dependent failure was seen once:
  `tests/test_lint.py::test_e1b_every_gate_has_its_edge_tests_or_is_in_the_baseline` failed after the chaos tests
  in a batch run and passed when rerun; cause not investigated.
- **6 Dec, evening (uncommitted): P2-05 (text to speech) is built** with Jeff's "voice: phone" (Android's own voice,
  no vendor) and "build with stand-in" (no paid call), and the reduced P2-01 (stop, playback events, loudspeaker; the
  PCM player is deferred). Replies are spoken a sentence at a time while they stream; pressing the button while it
  talks stops the stream, the queue and the phone together ([`tts.md`](tts.md)). Simulator: first audio 46 ms, gaps
  48 ms, 10 of 10 cancels silent. **A read-only audit's 16 findings (5 medium, 11 low) are all fixed** (6 Dec, about
  19:30, `tests/test_tts_audit.py`): among them, first audio and cancel timing were lost on the real agent path over
  the link, a model call could follow an interrupt, a long reply could end `timeout` with an apology; the phone now
  stops its speech when the link drops. After the fixes: full pytest 3,048 passed, 0 failed; mypy clean; quick chaos
  passed; Android tests, both lints and the debug build passed. **Tried on the phone 13 Dec, passed:**
  `mic-check --reply` (180 s, push-to-talk): 6 utterances heard, release to text 285 to 407 ms, 6 of 6 stand-in
  replies spoken in full, first audio 11 to 161 ms, gaps at most 137 ms, 3 of 3 barge-ins cancelled in 63 to 175 ms
  and silent 7 to 74 ms later, 0 of 2,242 chunks lost; Jeff: "that all worked". `tts-check --tries 10`: first audio
  180 ms, gap 94 ms, 10 of 10 cancels silent, median 54 ms, worst 147 ms. Still owed: the paid "10 real replies"
  check. Display quirk: one cancel showed "silent -11 ms" (phone and laptop clocks compared; within the offset error).
- **6 Dec, evening, after P2-05 (uncommitted): P2-07 steps 1 to 4 built early** with Jeff's go (they do not need
  P2-06): the half-duplex gate as the default, push-to-talk barge-in in the voice pipeline, the own-voice guard (last
  10 s) and `tts-check --listen` to count self-triggers (`brain/voice/duplex.py`, [`vad.md`](vad.md) "Echo
  handling"). On the phone 13 Dec: barge-in by button worked (above); `tts-check --listen` with nobody speaking
  gave 0 self-triggers (2 starts, both too short to keep, none during the body's speech), cancels median 18 ms. The
  own-voice guard was not exercised (no hands-free speech during replies). Also fixed: a command started while another brain
  holds the port now prints one line and exits 2 (was the crash barrier); the brain now notices the body ending
  capture by itself (`mic_state` "ended": streams end, open utterance closed, `body.mic_ended`, mic-check says so).
  The adb-pairing record was approved by Jeff on 13 Dec ("pairing record: yes, refuse later"); not built yet. **A read-only
  audit's 14 findings (1 high, 4 medium, 9 low) are fixed** (6 Dec, late evening; one was already fixed by the P2-05
  work; `tests/test_echo_audit.py`): a listener reopening at once after the body ended capture now gets the microphone
  back (was silent until reconnect); the gate tests the speech itself, so a reply that begins just after the 300 ms
  tail is kept; speech that begins while the button is held is cut off too; the own-voice guard's new rule (7 words or
  more and 0.85 of letters shared) never drops short replies, with its measured table in [`vad.md`](vad.md); Windows'
  refused port has its own message. No Kotlin changed. Checks after the last code change: full pytest 3,120 passed, 7 skipped, 29 deselected, 2 expected failures, 0 failed; mypy clean (93 files); quick chaos PASS (41.6 s, over its 30 s budget as before). Android not rebuilt (no Kotlin change). Full chaos not run.
- **13 Dec: P1-01 (camera stills) is built, committed, and accepted on the phone (about 15:45, back camera: 291 of 301 stills, the 10 misses all while the Camera screen was closed, one of them closed by accident; capture to ready median 42 ms, p95 68 ms; tracking ok after ARCore's 29 s start; full record in the plan's P1-01).** Phone: a "Camera" screen
  (ARCore preview; stills only while it is open, else `busy`), 2 Hz and one-at-a-time limits, pixels turned upright,
  shrunk never enlarged, JPEG 80, metadata stripped, pose and tracking from the same frame, `ready_ms`, a dropped still
  answered `busy`. Brain: `LinkBody.capture_image`, the media gate `brain/vision/jpeg.py` (structure only, no decode),
  unsolicited images counted and the link closed past 10 a minute, `capture-check`. Stills are kept in memory only.
  No picture reaches the model: `Agent(approve_picture=)` defaults to withholding every picture (also `/look`) until
  P1-02's console approval. Prerequisites (1) and (2) were already built in P0-05; (3) is P1-05. Phone run done
  (above). Checks: full pytest 3,195
  passed, 4 failed (one unmarked `except Exception`, now marked; those 4 rerun and pass, the full run was not
  repeated); mypy clean (96 files); quick chaos PASS (39 s, over budget as before); Android unit tests (17 new),
  both lints (0 errors) and the debug build passed. Full chaos not run.

- **13 Dec: digiKam face seed extracted (uncommitted).** Syd's catalogue copied whole into `data/digikam_source/`
  (read-only, gitignored; Jeff's request). Its face vectors are OpenCV SFace (128 float32, unit norm), so they can be
  reused. `tools/digikam_extract.py` (8 tests, mypy clean) wrote only Jeff (476 face boxes, 396 vectors) and Syd (569,
  441) to `data/faces/digikam_seed/`. digiKam does not link a vector to its face box, so they are separate lists.
  `tools/digikam_survey.ps1` fixed (failed on one matching file). Jeff, 13 Dec: "install opencv and face models:
  yes": installed 13 Dec, opencv-python-headless 5.1.0.95 (in the lockfile, numpy unchanged), YuNet (MIT, not Apache as
  the question said) and SFace (Apache 2.0) pinned in `data/models/face/` by `tools/fetch_face_models.py`
  ([`faces.md`](faces.md)); both load, SFace gives 128 float32 like the digiKam vectors. And "faces may start before G2" (P3-01 to P3-04 may run alongside P1-02 to P1-05).

- **13 Dec, about 12:31: front/back camera switch built** (Jeff: "camera switch: front by default"; later the back
  camera will be the main one, one constant `Limits.CAMERA_DEFAULT_FACING`). `payload.camera` is required; a front still
  has no pose or tracking. Uncommitted. Android tests, lints and build passed; mypy clean; quick chaos PASS (facemodel.py
  exempted in the manifest). **Front-camera `capture-check` on the phone, 13 Dec about 13:10:** 253 of 253 requests after
  the Camera screen opened gave a still (the 48 before it were refused `busy`, so the tool printed PROBLEM); capture to
  ready median 52 ms, p95 72 ms, max 618 ms; round trip on the brain median 209 ms, p95 346 ms; 480x640. The back-camera
  run and the shorter Talk button followed the same day (above and below).

- **13 Dec, about 13:40: `face-check` (Jeff: "face test: yes") built and tried on the phone, front camera.** A
  laptop-only test before P3-01 to P3-04 (`brain/vision/facecheck.py`, 28 tests, [`faces.md`](faces.md)); saves
  nothing, no model call. digiKam's SFace vectors DO match OpenCV's on live stills: Jeff alone, 43 stills, 0.51 to
  0.72 (Syd under 0.31); Syd ("yes, that was Syd") 0.52 to 0.72, Jeff under 0.31; with both in view, Jeff 0.37 to
  0.54 (2 "unknown" at 0.33 and 0.35). No wrong name in 58 faces; the max, mean and top-5 rules agreed on all 58.
  Detection 9 ms, embedding 5 ms. Third run (distance, angles, back camera for a while, Jeff's cat Sushi in view):
  faces under 40 px (about 2 m and more) are skipped; turned away scores 0.37 to 0.41 or "unknown". **A false
  match:** at 16 to 18 s a face was named Syd by the max rule (0.55, 0.51) while its mean score was 0.00 and 0.12 and
  top-5 0.26 and 0.30. Jeff, 13 Dec: Syd was not in the third run (only at the end of the first and the start of the
  second), Jeff was in all three, and not Sushi ("a cat, so not a human"). So the max rule gave a wrong name; the
  face was most likely Jeff's at an angle (not confirmed; nothing is saved). The max rule alone is not safe; P3-04
  should use the mean or top-5 score with a margin. Also built: shorter Talk button, Camera button under Save and
  connect (Jeff: "That's better"), Stop camera, camera closes when the laptop disconnects. Committed as `131ac84`.

- **13 Dec, about 17:10: P3-01 (person registry) is built, uncommitted** (Jeff: "faces next", "face key: passphrase",
  "people rules: as recommended", "home: Arizona, USA"; `testing/DECISIONS.md`). `python -m brain people ...` at the
  console only; SQLite in memory saved as one encrypted file `data/identity/registry.vault` (scrypt from a passphrase
  typed at the laptop, never stored; AES-256-GCM, `brain/vault.py`, shared with `tools/migrate.py`); consent gate;
  staged delete, restore, console purge, day-31 purge on the next open with a clock-jump question; pause by anyone
  (DEC-004); keyed-hash deletion records kept outside the vault so a restore cannot bring a purged person back
  (except onto a fresh machine; documented). No photographs. [`privacy.md`](privacy.md) and [`licences.md`](licences.md)
  for Jeff to read (licence pages not re-read; OpenCV's written from memory). A Fable review found 1 high, 3 medium,
  4 low; all fixed with tests. The plan's command-boundary row for staged delete is now console only (DEC-004). Also
  fixed the two older face-check test failures. Checks after the last change: full pytest 3,358 passed, 0 failed,
  7 skipped, 29 deselected, 2 expected failures; mypy clean (99 files); quick chaos PASS (40.7 s). No registry exists
  yet: Jeff sets the passphrase on the first `people add`. Next: P3-02 (face service), then P3-03 (enrol from digiKam
  and the camera).

- **13 Dec, about 19:40: P3-02 (face service) is built, uncommitted** (Sonnet subagent, on Jeff's "hand P3-02 to a
  subagent after 19:01"). `brain/vision/faceservice.py` (`FaceBackend`, `load_service`, `analyse`: box, landmarks,
  quality, status ok / too_small / low_quality / error, embedding only when ok), `opencvface.py` (YuNet + SFace,
  alignCrop as face-check), `python -m brain face-sheet --folder PATH` (contact sheet into a new `data/face_sheet_<time>/`,
  for Jeff to delete after looking; never run on real photos yet). 10.7 ms per 640x480 image. Minimum face width 60 px;
  quality floors provisional. `[faces] backend` accepts only "opencv". Deferred: InsightFace (research licence; needs
  Jeff), the 20-photo acceptance (needs Jeff's photos through `face-sheet`), the larger-still request (P1-02).
  Checks: full pytest 3,427 passed, 1 failed (`test_config_gate` did not know `[faces]`; fixed, that file and the new
  tests rerun green, full run not repeated); mypy clean (102 files); quick chaos PASS. No independent review yet.

- **23 Dec: Roomba sled proposed; code and design audited, then checked by Fable (uncommitted).** Jeff: "I have a
  Roomba 650 and the hardware required to enable the ESP32 to control the device's features and function as a sled
  for the phone." No sled card or go-ahead yet; questions in `questions.html`. Read
  [`audits/2026-12-23-review.md`](audits/2026-12-23-review.md) first (verdicts and priority), then `-design.md` and
  `-code.md`. Cheap fixes due: YuNet misses or misplaces faces of about 600 px and up (before real photos or P3-03),
  blur check accepts noisy blurred faces (before enrolment), `delete_person_data` open to the app channel, failed
  model calls counted as $0 (before paid calls). Before any motion: link `stop` can say "stopped" with nothing sent,
  no local stop word, one body per link, no motion in the interface (settle before G2). Full pytest 23 Dec: 3,427
  passed, 1 failed (`test_tts_audit` cancel timing, -0.5 ms; passed 5 of 5 alone), mypy clean, quick chaos PASS.
  Jeff then: the Roomba "isn't the most important thing" now, and asked for a Fable audit for fitness of use:
  [`audits/2026-12-23-fitness.md`](audits/2026-12-23-fitness.md) (main finding: no command joins voice to the real
  Claude; recommended next: a `talk` command).
- **23 Dec: `talk` and the follow-ups are built; committed and pushed with P3-02 and the audits** (Jeff: "commit").
  **Paid calls are on** (Jeff: "turn live calls on"); a key is present; no paid call made yet. Built (Jeff: "talk: build it, and automatically proceed to
  the next item as is appropriate"). `python -m brain talk --body phone [--stand-in]`; `.\start-companion.ps1`
  (free unless `-Live`); reply timing; `[models] live_thinking`; failed or interrupted calls charged to the caps;
  interrupted turns kept; finished turns drop thinking; prompt v1 with a clock line and optional
  `data/household.txt` (sent to Anthropic); large-face and blur fixes (blur floor 35, provisional);
  `delete_person_data` console only; loopback check. Reviewed by Fable
  ([`audits/2026-12-23-talk-review.md`](audits/2026-12-23-talk-review.md)), findings fixed except L4 (before P1-02),
  L5, L7. Full pytest 3,575 passed, 0 failed; mypy clean; quick chaos PASS (44 s). **Not tried on the phone or with
  the real model.** Next needs Jeff: a free phone try, then the paid test, then photos (`face-sheet`) before P3-03.

- **23 Dec, afternoon (uncommitted, while Jeff was away):** P1-04 spend guard (100k-token refusal, damaged counter
  refuses), P1-05 phone watchdog (a session ends 10 minutes after Connect, on heat or battery under 15%), Talk button
  on the Camera screen, and the groundwork from [`audits/2026-12-23-forward.md`](audits/2026-12-23-forward.md)
  (registry layout v2 with upgrade, turn speaker/context, run-prefixed ids, `brain/companion.py`,
  `pause_recognition` reserved, old-picture trimming). Targeted tests passed except `test_e1b` (needs the whole
  suite); mypy clean; quick chaos PASS; Android build passed. **Full pytest not run; no independent review; nothing
  tried on the phone.** Next, per that audit: P2-06 with P3-03; P1-03 with the brain half of P1-02; P3-04.

- **23 Dec, late afternoon (uncommitted): P2-06 (latency report, `tools/latency_report.py`) and P3-03 (face enrolment,
  `python -m brain enrol seed|live|list`, [`faces.md`](faces.md)) are built.** A Fable review of all the uncommitted
  work found 2 medium (a face already enrolled could be saved under another id; the phone's session banner stayed up)
  and 6 low; all fixed with tests or checked. After the fixes: full pytest 3,795 passed, 0 failed; mypy clean; quick
  chaos PASS (44 s, over budget); Android unit tests, lints and debug build passed. **Not tried on the phone, on real
  faces or with the real model; the new debug build is not installed.** Owed by Jeff: passphrase, both consents, the
  real import and live stills; 20 real turns for P2-06 (step 5, the time on the phone screen, is not built). Next:
  P1-03 with the brain half of P1-02, then P3-04.

- **23 Dec, evening (uncommitted): the brain half of P1-02 is built** (one camera owner; a picture reaches the model
  only after `y <number>` at the laptop for that exact picture; [`agent_loop.md`](agent_loop.md) "Pictures"). A Fable
  review found no way round the approval; the crash leftovers, SDK debug logging and prompt wording it raised are
  fixed. Open for Jeff: how long one yes lasts, the paused-person screening, the recording format (which P1-03
  waits on). After the fixes the tests ran in batches (low memory): all 3,882 collected ran, all passed except
  `test_e1b` (batching; its check run alone found nothing); mypy clean; quick chaos PASS (51 s, over budget). Not
  tried with a real viewer window, the phone or the real model. Free try: `python -m brain chat`, `look`, `y 1`.
  Next: P1-03 (after Jeff's recording answer), then P3-04.

## Next, in order

1. Voice: P2-05 and P2-07 steps 1 to 4 built and passed on the phone (13 Dec). The P2-04 "Syd" check is owed. P2-07 steps 5 to 8 wait for P2-06.
   G4 needs P2-06, which also depends on P1-03 (blocked behind P1). Jeff, 6 Dec, wants to press,
   speak, release and hear Claude answer: the echo does this for free now; the real answer needs paid calls
   ("later"). P2-02's owed items stay (above).
   G1 is GO (13 Dec); its real-model checks are carried to the first paid run (`gates/G1.md`), which needs Jeff to
   set `[models] allow_live_calls = true`.
2. Before P1-01: DEC-054, DEC-016, DEC-040 answered 13 Dec. Pictures go to Claude only with Jeff's approval each
   time ("look: ask me each time", 13 Dec). Temporary pictures: deleted after 10 min or at session end,
   face pictures once embedded ("picture keep: as recommended", 13 Dec). A picture with a person may be offered;
   Jeff's console approval of the exact picture is the only gate ("people: my approval is enough", 13 Dec). The image media gate is built in P1-01 (`brain/vision/jpeg.py`); H-17 (`quiet` tool class) is due before G2.
3. P1-01 accepted on the phone 13 Dec; then P1-02 to P1-05 (gate G2), as in the plan's implementation order.

## Built

| Card or area | State | Doc |
| --- | --- | --- |
| G0 phone viability | GO with adjustments; anchor drift not measured | [`gates/G0.md`](gates/G0.md) |
| P0-01 to P0-04 | Built | the plan, [`migration.md`](migration.md) |
| P0-05 link protocol | Built; re-checked on the phone 15 Nov. Clock-stability definition awaits Jeff | [`gates/P0-05-phone-recheck.md`](gates/P0-05-phone-recheck.md) |
| P0-06 body interface, tools, egress guard | Built | [`body_tools_egress_v0.md`](body_tools_egress_v0.md), [`adding_a_body.md`](adding_a_body.md) |
| P0-07 agent loop, phone speech, Poke | Built; live model calls succeeded on 15 Nov | [`agent_loop.md`](agent_loop.md) |
| X-01 chaos harness | Stages 1a and 1b; `tests/trace_map.toml` says in progress | [`chaos.md`](chaos.md) |
| X-02 live trace and crash barrier | Built | [`observability.md`](observability.md) |
| Profiles | Built | [`profiles.md`](profiles.md) |
| P1-01 camera stills (Camera screen, capture_image, media gate, `capture-check`) | Built 13 Dec; accepted on the phone 13 Dec (back and front camera) | [`../protocol/v0.md`](../protocol/v0.md) section 4.6 |
| P3-01 person registry, consent, encrypted store | Built 13 Dec, reviewed and fixed; uncommitted | [`privacy.md`](privacy.md) |
| P3-02 face service (YuNet + SFace, quality, `face-sheet`) | Built 13 Dec; uncommitted; 20-photo acceptance owed | [`faces.md`](faces.md) |
| P2-02 microphone over the link | Built 6 Dec; owed items in "Now" | [`../protocol/v0.md`](../protocol/v0.md) section 4.7 |
| P2-03 segmenter (Silero VAD on onnxruntime, push-to-talk and hands-free) | Built 6 Dec; G3 GO 6 Dec | [`vad.md`](vad.md), [`gates/G3.md`](gates/G3.md) |
| P2-05 text to speech, sentence streaming, cancel (with P2-01's stop and playback events) | Built 6 Dec; passed on the phone 13 Dec | [`tts.md`](tts.md) |
| P2-04 speech to text (local half) | Built ahead of order | [`stt.md`](stt.md) |
| P2-07 echo handling, steps 1 to 4 (half-duplex gate, push-to-talk barge-in, own-voice guard, `tts-check --listen`) | Built 6 Dec ahead of P2-06 (Jeff's go); passed on the phone 13 Dec | [`vad.md`](vad.md) |

## 24 Nov 2026 session

- **Seven chaos defects fixed** (X01B-01, 03 to 08): WAV reading and writing validate and raise ValueError; deeply
  nested data files raise ValueError; `check_gates` reports odd gate names; `LinkBody(status_timeout_s=)` is checked;
  chaos `--seed` takes ASCII digits only; `icacls.exe` is found through Windows, not the `SystemRoot` variable. Their
  cases are now permanent regression cases (`tests/chaos/test_chaos_known_defects.py`).
- **H-16 done:** `PersonName`, `SpeakerStatus`, evidence, score range -1 to 1, bounded names in the tool catalogue. A
  `Speaker` that gives no status is `unavailable`.
- **H-02 partly:** the phone no longer throws on a frame without `type`, and checks binary id and timestamp ranges.
- **H-14 partly:** Android lint (`lintDebug`, `lintRelease`) passes after declaring the camera feature optional.
- **H-03 partly:** `requirements.lock` and `tools/make_lockfile.py`, checked by `tests/test_lockfile.py`.

Verification on 6 Dec after P2-02, the `ptt` schema change and the `mic_blocked` change: pytest 2,713 passed, 7
skipped, 24 deselected, 2 expected failures; mypy clean (84 files); Android unit tests, both lints and the debug build
passed. The history bands were raised to 150k and 200k after that run started; `tests/test_history_size.py` passed
afterwards. Quick chaos passed (38 s, over its 30 s budget as before). Full chaos was not run.

Verification on 24 Nov: pytest 2,673 passed, 7 skipped, 24 deselected, 2 expected failures; mypy clean; hostile
corpus up to date; quick chaos 2,479 of 2,479; Android unit tests, both lints and the debug build passed. Pytest and
mypy ran after the last code change.

## Open items

| Item | Detail |
| --- | --- |
| Phone and Python disagree (H-02) | 61 listed corpus cases in `HostileCorpusTest.kt`: org.json accepts malformed JSON (16), duplicate keys (4), payloads not checked against the schema (39), two stricter cases. Plus one token-trimming case |
| Android checks (H-14) | No detekt; no release-absence or manifest checklist (`tools/android_checklist.py` does not exist) |
| Lockfile (H-03) | An install from it has never been completed (a trial was stopped for downloading too slowly). Hashes came from this laptop's configured package feed. `pip-audit` waits on DEC-101; no `docs/licences.md` |
| Microphone (P2-02) | On-screen pairing not built (deferred by Jeff, 6 Dec). No encrypted recording store, so nothing is saved (DEC-023). The phone's `mic_blocked` event now comes from Android's own word that it is silencing the recorder (6 Dec; before, it counted zero samples and fired in a quiet room); unit tested, never seen firing on the phone, and the brain does nothing with it yet. Refusing `start_audio_in` for an adb-paired token (docs/testing/20, T-P2-02-011, 019) Jeff, 13 Dec: "pairing record: yes, refuse later": record "paired by adb" with the token now (to build after P1-01, which is changing the link authentication); the refusal waits for on-screen pairing |
| Other hardening | H-15 (phone token in the Keystore), not done before P2-02; H-17 on DEC-040; H-35 before P4-08. List and older status: docs/testing/50 section 4.A |
| Traceability | `tools/trace.py check` fails with 18 or 19 problems: risks without tests, and 9 mismatches between trace markers and docstrings in the P0-07 tests. Commit `0520566` shows the same 18. Run `tools/trace.py collect` first: `check` reuses `data/trace/collected.json` even when it is stale. The count varies because the owner of R-SYS-16 is a tie broken by hash order |
| Quick chaos is slow | About 42 s against its 30 s budget on 24 Nov; cause not investigated |
| Outdated text in code | The `brain/obs/state.py` docstring calls the spend counters placeholders. Fix with the next code change |
| Real-vendor pytest | No record that `tests/test_real_vendor.py --run-real-vendor` has been run |
| Step 0 scope | docs/testing/50 section 2.1 asks more of a gate than the plan; proposal in `gates/G1.md`, not agreed |
| Company laptop | It will be returned: data must be moved off and securely deleted first (DEC-020, DEC-021 open). The migration tool leaves out `profiles/` (see [`migration.md`](migration.md)) |

## How to work here

- `.\.venv\Scripts\python -m pytest -q` (about 7 minutes), `-m mypy`, `-m brain chaos` (quick), `-m brain chaos --full`.
- Android, from `body-android` with `JAVA_HOME` set to Android Studio's `jbr`:
  `.\gradlew.bat testDebugUnitTest lintDebug lintRelease assembleDebug --offline`, then `.\gradlew.bat --stop`. The
  Kotlin compiler process stays running after `--stop` (about 2 GB); on this 16 GB laptop end it before a full chaos run,
  checking first that it is not another project's (`PersonalAssistant` also builds here).
- A phone check (`mic-check`, `tts-check`) holds port 8765 for its full `--seconds`, even after the phone
  disconnects: stop it before starting the next (a second one exits 2 with a one-line message). Python output
  redirected to a file is buffered: use `python -u`.
- The documents in `docs/testing/` (apart from short later status notes) are the 13 Nov test design, written against commit `bc7610c`. Their "exists" and
  "planned" statements are older than the code: verify in the source before relying on them.
