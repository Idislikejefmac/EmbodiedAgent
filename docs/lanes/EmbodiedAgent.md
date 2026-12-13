# Handoff: lane EmbodiedAgent

Written as in [`../LANE_RULES.md`](../LANE_RULES.md) section 3.

## 1. Written

13 Dec 2026 11:40, lane `EmbodiedAgent`, history about 170k. Branch `main` at `8551da8` (pushed); a lot is uncommitted
(section 5). Window colour: purple (remind Jeff: "Type: /color purple"). Model: Opus.

## 2. Read first

- STATUS.md "Now" (loaded): the 13 Dec P1-01 entry and the voice phone results.
- [`../questions.html`](../questions.html): one question open (OpenCV download).
- `testing/DECISIONS.md`: search "13 Dec 2026" for the rows answered today (pictures, look, digiKam, Syd).
- Only when the digiKam stick arrives: `tools/digikam_survey.ps1` (what it copied).

## 3. Current work

P1-01 camera stills is built (by an Opus subagent), installed on the phone (13 Dec 11:35) and NOT yet tried there.
The first `capture-check` run timed out: the phone did not connect within 300 s (Jeff was busy). Next step: when Jeff
is ready, re-run
`.\.venv\Scripts\python -u -m brain capture-check --body phone --seconds 300 --rate 1 --wait 300`
(background, output to the scratchpad), launch the app with
`adb -s 192.168.1.121:42707 shell monkey -p com.jmd.embodied.body -c android.intent.category.LAUNCHER 1`;
Jeff: Camera (grant permission), back, Save and connect, Camera again and leave open; turn the phone once. Pass:
every capture gives a still, p50 under 150 ms, p95 under 250 ms, tracking ok; on screen "long gaps" near 0, images
acquired = closed. Record the result in STATUS and the plan's P1-01.

digiKam seed: done 13 Dec (STATUS "Now"). Jeff asked for the whole databases locally ("Please copy the entirety of
the database files into the local project", 13 Dec): `data/digikam_source/`. Jeff and Syd extracted by
`tools/digikam_extract.py` into `data/faces/digikam_seed/`; vectors are SFace. Nothing more owed on it.

## 4. Running or in flight

Nothing running. The P1-01 subagent has reported. The Kotlin compiler daemon from its Android build may still be
running (about 2 GB): end it before any full chaos run, checking it is not another project's.

## 5. Uncommitted changes

All of this session's work (commits wait for Jeff's word):
- P1-01 (subagent): Kotlin `Capture.kt`, `CameraHub.kt`, `CameraActivity.kt`, `CaptureTest.kt` (new), `BrainLink.kt`,
  `Limits.kt`, `MainActivity.kt`, manifest; brain `brain/vision/` (new, `jpeg.py`), `body/link.py`, `sim.py`,
  `types.py`, `agent/loop.py` (pictures withheld from Claude by default, `approve_picture`), `__main__.py`
  (`capture-check`), `limits.py`, `obs/events.py`; protocol `v0.md` 4.6, schema, hostile corpus; tests
  `test_capture_link.py`, `test_capture_check.py`, `tests/corpora/images/`, edits to four other tests;
  `tools/chaos/manifest.toml`, `pyproject.toml`; README, `agent_loop.md`, `adding_a_body.md`, plan note under P1-01.
- Mine: `STATUS.md` (voice phone results, G1 GO, decisions), `gates/G1.md` (GO), `questions.html`,
  `testing/DECISIONS.md`, `tools/digikam_survey.ps1` (new), this file.

## 6. Decisions

All 13 Dec, quoted in `questions.html` (answered list) and `testing/DECISIONS.md`: P2-05/P2-07 phone checks "that all
worked"; "G1 GO" (without the real-model checklist; its live items carried to the first paid run); "picture rules: as
recommended" (DEC-054); "picture decoding: in the brain for now" (DEC-016); "quiet mode: as recommended" (DEC-040);
picture rule (shrunk, temporary, stays on the laptop; only a face crop may ever leave); "look: ask me each time";
"picture keep: as recommended" (10 min or session end); "pairing record: yes, refuse later"; "mic run counts";
"people: my approval is enough"; digiKam seed scoped to Jeff and Syd; "Syd is my wife, she is 60 years old, and you
have her permission ... nothing leaves this machine or the one-or-two devices". Subagent's choices (not Jeff's): camera
only while the Camera screen is open; stills in memory only; JPEG structure check without full decode.

## 7. Pending work

1. P1-01 phone acceptance run (section 3).
2. The pairing record ("paired by adb" next to the token; `pair --rotate` resets it); refusal later.
4. Full pytest once more (the last full run had 4 failures fixed by one comment line; only the affected tests were
   rerun: 58 passed, 1 skipped).
5. Then P1-02 (Opus: image transport, console approval of each picture, shrink to the smallest size that face and
   body recognition still read), P1-03, P1-04, P1-05, gate G2. Face cards P3-01 to P3-04 after G2 unless Jeff
   says "faces may start before G2" (he wants faces tried early; ask).
6. Still owed: Syd hint check (later); paid "10 real replies" and G1's live items (when Jeff turns on paid calls).

## 8. Open questions

- For Jeff: `install opencv and face models: yes` or `opencv: later` (questions.html 1).
- For Jeff, not yet in questions.html: `faces may start before G2`. And `commit` for today's work.
- For myself: the subagent's "sign test" question is moot (G1 is GO); `/look` withholds pictures until P1-02.

## 9. Checks

After the last code change (P1-01): full pytest 3,195 passed, 4 failed (fixed by one marker comment; affected tests
then 58 passed, 1 skipped; full suite not rerun); mypy clean (96 files); quick chaos PASS (39 s); Android unit tests,
both lints and the debug build passed. Full chaos not run. On the phone 13 Dec: mic-check --reply, tts-check
--tries 10, tts-check --listen all passed (numbers in STATUS).

## 10. Only this session knows

- Phone: Wireless debugging at 192.168.1.121:42707 (port changes when Jeff toggles it). Pair with
  `adb pair <ip>:<pairing port> <code>`; `adb mdns services` shows the pairing port while the phone's pairing dialog
  is open. If `adb devices` lists it twice, `adb disconnect` the `_adb-tls-connect` entry (otherwise `adb reverse`
  fails). These notes are also in STATUS "Now".
- Monitor: `tr` has no `--line-buffered`; use `tail -n +1 -f file | grep -a --line-buffered ...`.
