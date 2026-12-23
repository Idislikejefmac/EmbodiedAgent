# Handoff: lane EmbodiedAgent

Written as in [`../LANE_RULES.md`](../LANE_RULES.md) section 3.

## 1. Written

23 Dec 2026, about 16:25, lane `EmbodiedAgent`, history about 120k. Branch `main`. Window colour: purple
("Type: /color purple"). Session name: "Embodied Agent".

## 2. Read first

- STATUS.md "Now" (loaded): the 23 Dec entries.
- [`../questions.html`](../questions.html): the questions waiting.
- For P1-03: `../audits/2026-12-23-forward.md` section 5, the P1-03 brief.

## 3. Current work

Nothing in hand. P1-04, P1-05, P2-06, P3-03, the brain half of P1-02 and their review fixes are committed.
**Next:** P1-03 (waits on Jeff's `recording:` answer), then P3-04.

## 4. Running or in flight

Nothing running.

## 5. Uncommitted changes

None after the commit of this file.

## 6. Decisions (23 Dec, Jeff's words)

"commit" (about 16:20). No push asked for.

## 7. Pending work

1. Section 3. Talk review L5, L7. Pairing record. `CLAUDE.md`'s document map still names `system_v0.md`.
2. Owed by Jeff: `chat` picture try (`look`, `y 1`); passphrase, consents, seed import and live enrolment;
   `face-sheet` photos; Syd hint check; paid "10 real replies", 20 turns for P2-06, G1 live items; read
   `privacy.md` and `licences.md`. New debug build built but not installed.

## 8. Open questions

All in `questions.html`, each with the line to type.

## 9. Checks

After the last code change: all 3,882 collected tests run in batches (low memory), all passed except `test_e1b`
(batching; its check run alone over the collection found nothing); mypy clean (109 files); quick chaos PASS
(51 s, over its 30 s budget). Android unit tests, lints and build passed after the last Kotlin change. Full chaos
not run. Nothing tried on the phone or with the real model.

## 10. Only this session knows

- Full pytest in the background can be killed for low memory (Unity running takes 2.6 GB); run in batches.
