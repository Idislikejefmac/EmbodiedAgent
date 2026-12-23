# Handoff: lane EmbodiedAgent

Written as in [`../LANE_RULES.md`](../LANE_RULES.md) section 3.

## 1. Written

23 Dec 2026 12:18, lane `EmbodiedAgent`, history about 140k. Branch `main` at `ada4958`; much uncommitted (section 5).
Window colour: purple ("Type: /color purple"). Session name: "Embodied Agent".

## 2. Read first

- STATUS.md "Now" (loaded): the 23 Dec entries.
- [`../questions.html`](../questions.html): 11 questions waiting.
- Only if the work calls for it: `../audits/2026-12-23-fitness.md` (priorities), `-talk-review.md`, `-review.md`.

## 3. Current work

`talk` and its follow-ups are built, reviewed and fixed. Nothing is in hand. Next step is Jeff's: a free phone try
(`.\start-companion.ps1 <ip:port>`, phone on Wireless debugging), then the paid test (API key,
`[models] allow_live_calls = true`), then `face-sheet` on his photos before P3-03.

## 4. Running or in flight

Nothing running.

## 5. Uncommitted changes (since ada4958)

Everything in `git status`: P3-02 (13 Dec), the 23 Dec audits, `talk`, start script, prompt v1, face fixes, spend and
history fixes, docs. All of it is this lane's.

## 6. Decisions (23 Dec, Jeff's words)

"talk: build it, and automatically proceed to the next item as is appropriate". "The Roomba isn't the most important
thing that we're looking at at the moment." Parts for the sled are listed in questions.html "Already answered";
no go-ahead for the sled. Later: "turn live calls on" and "commit" (both done; committed and pushed).
Section 5 is now empty of uncommitted work.

## 7. Pending work

1. Section 3.
2. P3-03 (Opus subagent, Fable review; passphrase and consent are Jeff's at the console), then P3-04 (mean or top-5
   with a margin) and a face-only "in view" line.
3. L4 before P1-02 approves pictures; L5, L7 in the talk review. Pairing record. `CLAUDE.md`'s document map still
   names `system_v0.md` (v1 is the prompt now).
4. Owed: Syd hint check; paid "10 real replies" and G1 live items; Jeff to read `privacy.md` and `licences.md`.

## 8. Open questions

All in `questions.html`, each with the line to type.

## 9. Checks

After the last code change: full pytest 3,575 passed, 0 failed, 8 skipped, 29 deselected, 2 xfailed; mypy clean (103
files); quick chaos PASS (44 s). Full chaos, Android builds: not run (no Kotlin change). Not tried: `talk` or the
start script on the phone, any real model call, the face fixes on real photos.

## 10. Only this session knows

- Phone: Wireless debugging port changes each time. adb is at `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe`.
- capture-check's clock starts when the phone connects, not when the command starts.
- Commits: `git commit -F -` with a bash heredoc works from the Bash tool.
- `test_tts_audit` cancel timing failed once on 23 Dec (-0.5 ms), passed since.
