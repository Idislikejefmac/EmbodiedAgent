# Handoff: lane EmbodiedAgent

Written as in [`../LANE_RULES.md`](../LANE_RULES.md) section 3.

## 1. Written

6 Dec 2026 16:02, lane `EmbodiedAgent`, history about 165k. Branch `main` at `21a0c5f`. Window colour: purple
(remind Jeff: "Type: /color purple"). Model: Opus.

## 2. Read first

- [`../gates/G3.md`](../gates/G3.md): G3 GO and tries 1 to 4.
- [`../questions.html`](../questions.html): one open question (paid replies, "later").
- For P2-04's acceptance test: the plan, search "### P2-04 Speech to text" (read about 30 lines), and
  [`../stt.md`](../stt.md).

## 3. Current work

G3 is GO (Jeff, 6 Dec about 15:32). The next card is **P2-04**, whose laptop-only parts are built and audited.
Still owed on P2-04, and needing Jeff with the phone:
1. The acceptance test: 20 scripted sentences at 1 m, at least 18 fully correct, and a median time to final under
   300 ms. Try 4 measured 71 to 418 ms from release, which includes the 250 ms tail, and decodes took 245 to 414 ms
   for sentences. The median may miss 300 ms, so measure it and report plainly; do not change the target without Jeff.
2. The "Syd" hint check: put names in `data/stt_hints.txt` with Jeff's names, ask him first.
Command for phone tries: `.\.venv\Scripts\python -u -m brain mic-check --body phone --wait 90 --seconds 60
--segment push-to-talk --transcribe --echo`, run in the background with output to the scratchpad. Jeff must open the
app and tap "Save and connect" after any reinstall. The phone only connects while a check runs.
After P2-04: P2-05 (text to speech with sentence streaming; Opus). Ask before any paid voice service.

**Working style, Jeff 6 Dec:** delegate to subagents on the cheapest model the rubric allows. Subagents must run
`tests/chaos`, `tests/test_hardening_batch1.py` and `tests/test_lint.py` as well as their own tests, because
earlier agents missed static-lint failures. Keep `questions.html` current. Jeff on plan changes (6 Dec): "I don't
necessarily want to make changes to the plan unless you think that those changes are necessary or positive".

## 4. Running or in flight

Nothing running.

## 5. Uncommitted changes

Commits wait for Jeff's word. There are 62 entries in `git status`: everything in the previous handoff (lanes, P2-02,
P2-03), plus today's additions:
- the G3 adjustments: the big talk button (`MainActivity.kt`), `LiveDecoder`, `--echo` and `PTT_TAIL_MS`;
- P2-04: `brain/voice/hints.py`, `service.py`, `tests/test_stt_hints_retry.py`;
- the audit fixes, across `brain/body/link.py`, `brain/transport/link.py`, `Mic.kt`, `BrainLink.kt`,
  `SendQueue.kt`, `LinkService.kt`, `Limits.kt`, `MicTest.kt`, `tests/test_link_body_audio.py`, the segmenter,
  miccheck, `__main__.py`, `limits.py` and `protocol/v0.md` 4.7;
- documents: `gates/G3.md`, `STATUS.md`, `questions.html`, `testing/DECISIONS.md` (DEC-024), and the plan's P2-04
  note.
`CLAUDE.md` gained `G3.md` in the document map.

## 6. Decisions

All quoted with times in `questions.html` (answered list): G3 ADJUST, then GO; echo back; "paid replies" later;
"speech to text: laptop only" (DEC-024, also in `testing/DECISIONS.md` and the plan).
The subagents chose these; they are not Jeff's decisions:
- The warm-up timing out with the model loaded carries on.
- Hints are a cap of 200 bytes joined, in `data/stt_hints.txt`.
- A failed decode no longer stops later ones.
- The phone's stream ids are seeded from the clock.

## 7. Pending work

1. The P2-04 acceptance test and the Syd check (above).
2. P2-05.
3. The 5-minute mic run ("mic run: later").
4. Owed chaos experiments: hints and the VAD model store are exempted in the manifest, not covered.
5. The brain does not notice when the body ends capture by itself (a `mic_state` "ended"); noted by the audit, not
   fixed.
6. The P2-02 test-design items (STATUS open items).

## 8. Open questions

For Jeff: `paid replies: yes` or `not yet` (he said "later"). Whether to commit today's work: he would type `commit`.
For myself: the e1b lint test fails in subset runs, because it is built for the full collection (cause found by a
subagent). It passed in the full run.

## 9. Checks

These were run after all the fixes, around 15:50 to 16:00, and are still valid:
- Full pytest: 2,847 passed, 0 failed, 7 skipped, 29 deselected, 2 expected failures.
- Quick chaos: PASS, 2,479 cases, 39 s (over its 30 s budget, as before).
- mypy clean on 90 files (the subagents' runs).
- Android unit tests (66), both lints and the debug build passed (subagent). That build is installed on the phone.
- Try 4 on the phone was clean.
Full chaos has not been run today.

## 10. Only this session knows

- Python output redirected to a file is buffered; use `python -u` to see it as it is written.
- The phone's mute is remembered across restarts; Jeff forgot it once (try 2).
- Jeff dictates with Win+H, so odd words may be dictation errors ("1.121:38003" was the phone's adb address).
