# Handoff: lane EmbodiedAgent

Written as in [`../LANE_RULES.md`](../LANE_RULES.md) section 3.

## 1. Written

7 Dec 2026 07:17 (first written 6 Dec 19:50), lane `EmbodiedAgent`, history 72k. Branch `main` at `bfba196`
(pushed; holds all the 6 Dec work and the 7 Dec status update). Since then only this file and STATUS.md "How to
work here" changed, not committed. Window colour: purple (remind Jeff: "Type: /color purple"). Model: Opus.
Jeff, 7 Dec about 07:15: he will pick this up later and asked that all pending work, questions and learnings be
kept in the documents.

## 2. Read first

- [`../questions.html`](../questions.html): what waits for Jeff now.
- STATUS.md "Now" (already loaded) for P2-05 and P2-07.
- Only if reworking that code: [`../tts.md`](../tts.md), [`../vad.md`](../vad.md) "Echo handling", and the four
  reports in [`../audits/`](../audits/) dated 2026-12-06.

## 3. Current work

The evening's work is built, audited by Fable twice and fixed, and all checks pass. It was **committed and pushed on
7 Dec** on Jeff's "commit" (message from a file with `git commit -F`, because PowerShell 5.1 mangles a here-string
piped to git), and is **not tried on the phone**. Next step: wait for Jeff. Then the phone
checks when he has time (below), or new work: the voice cards run out after these; everything else waits on G1's
real-model test and decisions DEC-054, DEC-016, DEC-040 (STATUS "Next").

Phone checks owed (Jeff deferred them, 6 Dec about 17:15: "I don't have time to check on the phone, can you presume
success and continue on to the next set of logic"): install
`body-android\app\build\outputs\apk\debug\app-debug.apk` (built about 19:00, not installed; adb saw no device at
17:10, so Jeff must plug in or enable Wireless debugging), Jeff taps "Save and connect", then
`python -m brain mic-check --body phone --seconds 120 --segment push-to-talk --transcribe --reply`,
`python -m brain tts-check --body phone --tries 10`, and `tts-check --listen` for P2-07 step 1's self-trigger count.

## 4. Running or in flight

Nothing running. All subagents have reported.

## 5. Uncommitted changes

Only two, from 7 Dec after `bfba196`: this file (refreshed), and `STATUS.md` "How to work here" (two working notes
moved in from section 10). Everything else was committed and pushed in `bfba196`, which holds (45 entries, all this
lane's):
- P2-05: `brain/voice/tts.py`, `ttscheck.py`, `brain/agent/loop.py`, `scripted.py` (stand-in model), `chat.py`,
  `__main__.py`, `body/link.py`, `body/sim.py`, Kotlin `Speech.kt`, `AndroidSpeech.kt`, `BrainLink.kt`, `Limits.kt`,
  tests `test_tts.py`, `test_tts_audit.py`, `SpeechTest.kt`; protocol 4.8 to 4.10.
- P2-07 steps 1 to 4 and fixes: `brain/voice/duplex.py`, `miccheck.py`, `transport/server.py` (port in use),
  `body/streams.py`, `limits.py` A.8 and A.9, `obs/events.py`, `tools/chaos/manifest.toml`, tests
  `test_echo_handling.py`, `test_echo_audit.py`, `test_mic_ended.py`, `test_port_in_use.py`, `test_mic_check.py`.
- `config.toml`: `[stt]` small.en float16 (Jeff's choice). Was committed in `4f864fb`.
- Docs: `tts.md` (new), `vad.md`, `agent_loop.md`, `observability.md`, `adding_a_body.md`,
  `body_tools_egress_v0.md`, `README.md`, `protocol/v0.md`, `STATUS.md`, `questions.html`, the plan (Changed notes
  under P2-01, P2-05, P2-07), `CLAUDE.md` (rows for `tts.md` and `docs/audits/`), new `docs/audits/` (4 reports).

## 6. Decisions

Jeff, 6 Dec, all quoted in `questions.html`: "accept small.en float16 at 330 ms" (16:18); "voice: phone, build with
stand-in", Syd "later" (16:35); "go P2-05" with reduced P2-01 (PCM `audio_out` player deferred); the 17:15 quote
above, which also asked for a Fable audit. Committing and pushing `4f864fb` was on his word ("after committing and
pushing", 16:35); it does not cover later work.
Subagents' choices, not Jeff's (details in `docs/audits/` fix reports): at most 3 sentences queued on the body; a
turn ends when the model text is done, the last sentences are handed over afterwards; the filler is off in
`--reply`; barge-in is by button only and re-interrupts speech that starts while the button is held; own-voice guard
drops a hands-free transcript only with at least 7 words and 0.85 of letters in shared runs (11 of 12 echoes, 21 of
22 genuine replies kept on 34 cases); port in use exits 2; all new limits provisional.

## 7. Pending work

1. (Done 7 Dec: committed and pushed.)
2. The phone checks (section 3).
3. P2-04's "Syd" check (Jeff: later; needs his names for `data/stt_hints.txt`).
4. The 5-minute mic run question; the adb-pairing question (both in `questions.html`).
5. Owed chaos experiments (hints and VAD model store exempted in the manifest). Full chaos not run since `7fbd7ca`.

## 8. Open questions

For Jeff, in `questions.html`: `mic run counts` or `mic run later`; `pairing record: yes, refuse later` or
`pairing record: wait` (my recommendation: the first). Whether to commit the two small document edits made after `bfba196`: `commit`.
For myself: `test_lint.py::test_e1b` fails only in subset runs (built for the full collection); passes in full runs.

## 9. Checks

After the last code change (P2-07 audit fixes, about 19:40): full pytest 3,120 passed, 0 failed, 7 skipped, 29
deselected, 2 xfailed; mypy clean (93 files); quick chaos PASS (41.6 s, over its 30 s budget as always). Android
unit tests (76), both lints and the debug build passed after the P2-05 fixes (about 19:00); no Kotlin changed since.
Full chaos not run. Nothing tried on the phone since P2-04's acceptance trials.

## 10. Only this session knows

- The port-8765 hold and `python -u` notes now live in STATUS.md "How to work here".
- The handoff said 44 changed entries on 6 Dec; there were 45 (48 files once `docs/audits/` was expanded). Nothing was
  missing; the count was simply off.
- Use the Monitor tool with an until-loop to wait for "listening for" in a check's output; `Start-Sleep` chains are
  blocked.
