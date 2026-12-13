# Handoff: lane EmbodiedAgent

Written as in [`../LANE_RULES.md`](../LANE_RULES.md) section 3.

## 1. Written

13 Dec 2026 13:50, lane `EmbodiedAgent`, history about 180k. Branch `main` at `768e381` (pushed); about 29 files
changed since (section 5). Window colour: purple (remind Jeff: "Type: /color purple"). Model: Opus.

## 2. Read first

- STATUS.md "Now" (loaded): the 13 Dec entries on the camera switch, the front-camera capture-check, and face-check.
- [`../faces.md`](../faces.md): face models, `face-check`, the max-rule caution.
- [`../questions.html`](../questions.html): nothing waiting; today's answers are at the top of "Already answered".

## 3. Current work

The face test (`face-check`) is done on the phone (results in STATUS). Jeff left at about 13:50. Next, when he is
back, in this order:
1. Ask Jeff whether the face named Syd at 16 to 18 s of the third face-check run was his cat Sushi (he said Sushi
   was in view; the max rule said Syd 0.55, the mean rule 0.00). Record his answer in STATUS.
2. Ask `commit` for the work since `768e381` (or he may say it). A first `git commit` attempt this session was
   blocked by the auto-mode classifier (family names in DECISIONS.md); Jeff approved it then. Expect the same.
3. P1-01 sign-off: the back-camera `capture-check` (`--body phone --seconds 300 --rate 1 --wait 300`, Camera screen on
   back, phone turned once). Pass: every capture a still, capture-to-ready p50 < 150 ms, p95 < 250 ms, tracking ok.
   Then record in STATUS and the plan's P1-01.
4. Face cards P3-01 to P3-04 (Jeff: "faces may start before G2"), built on face-check's findings: P3-04 should use
   the mean or top-5 score with a margin, not the max alone.

## 4. Running or in flight

Nothing running. The third face-check run finished at about 13:51: 84 stills, 55 faces, 46 checked (9 too small),
named Jeff 42, Syd 2 (the likely Sushi), unknown 2; the three rules agreed on 43 of 46. Port 8765 is free.

## 5. Uncommitted changes (since 768e381)

- Front/back camera switch (Opus subagent): Kotlin `CameraActivity.kt`, `CameraHub.kt`, `Capture.kt`, `BrainLink.kt`,
  `Limits.kt`, `CaptureTest.kt`; brain `body/types.py`, `link.py`, `sim.py`, `vision/capturecheck.py`; protocol
  `v0.md` 4.6, schema, `tools/gen_hostile_corpus.py`, regenerated corpus; tests capture link and check,
  `test_hardening_batch2.py`; chaos manifest; README, `adding_a_body.md`, plan note under P1-01.
- UI fixes (Sonnet subagent): `MainActivity.kt` (Talk 112 dp, `Limits.TALK_BUTTON_HEIGHT_DP`; Camera under Save and
  connect), `CameraActivity.kt` (Stop camera; closes when the link drops), `CaptureTest.kt`, README Camera paragraph.
- face-check (Opus subagent): `brain/vision/facecheck.py`, `brain/__main__.py`, `brain/limits.py` (8 limits),
  `tests/test_face_check.py`, chaos manifest, `docs/faces.md`.
- Mine: chaos manifest entries and exemption for `brain/vision/facemodel.py`; STATUS, questions.html,
  testing/DECISIONS.md (digiKam full copy), this file.
- Not in git (data/): `data/digikam_source/` (whole databases, read-only), `data/faces/digikam_seed/`,
  `data/models/face/`.

## 6. Decisions (13 Dec, Jeff's words; all in questions.html "Already answered")

"install opencv and face models: yes"; "faces may start before G2"; "commit" (done as 768e381); "Please copy the
entirety of the database files into the local project"; "Anything in the c:\jeffsource root will be removed long before
this laptop needs to be returned."; "camera switch: front by default" (desk now; later "it will be the rear camera,
as I walk around"); "face test: yes"; UI: "That's better"; "yes, that was Syd" (first face-check run).
Subagent choices (not Jeff's): ARCore front session; `payload.camera` required, front stills carry no pose or
tracking keys; old messages without `camera` refused.

## 7. Pending work

1. Section 3, items 1 to 4.
2. The pairing record ("paired by adb"; refusal later).
3. Full pytest (not run since before P1-01; many targeted runs since). Full chaos not run.
4. Small gaps the face-check subagent left: `face-check` not in README's command list, not in
   `tests/test_port_in_use.py`'s list; its chaos card tag is P3-02 (assumed).
5. Still owed: Syd hint check (later); paid "10 real replies" and G1's live items (when Jeff turns on paid calls).

## 8. Open questions

- For Jeff: was the 16 to 18 s "Syd" in the third face-check run Sushi the cat? (No line to type; ask.)
- For Jeff: `commit` for the work since 768e381.

## 9. Checks

Each subagent ran its targeted tests (all passed except the known order-dependent `test_e1b_...` once, in a batch),
mypy clean (99 files), quick chaos PASS (38 s, over its 30 s budget as before), Android unit tests, both lints and the
debug build passed (installed on the phone 13:25). Full pytest and full chaos not run. On the phone: front-camera
capture-check 253 of 253 after the screen opened, p50 52 ms, p95 72 ms; three face-check runs (STATUS).

## 10. Only this session knows

- Phone: Wireless debugging at 192.168.1.121:42707; adb is at `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe`
  (not on PATH in PowerShell). Run `adb reverse tcp:8765 tcp:8765` before a check. The app reconnects by itself
  when a new check starts listening.
- To run checks back to back, wait for the previous python process to exit, then start the next (port 8765).
- PowerShell `git commit -F -` with a here-string as an argument fails (pathspec); use `-m @'...'@`.
