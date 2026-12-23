# Test and Risk Design: Cross-cutting Risk Register, Gate Coverage, Traceability and Remediation

> Design written 13 Nov 2026 against commit `bc7610c`. What it calls existing or planned may be out of date: see [`../STATUS.md`](../STATUS.md) and check the source.

Status: draft v2 (reconciled), 13 Nov 2026. Owner: Jeff. This is document `50` of the set in `00-overview-and-standards.md` ("doc 00") section 11. It covers what no single card owns: system-wide risks, the de-duplicated index of every risk, the gates G0 to G11 as test events, traceability and counts, one ordered list of what to fix, the merged decision register, and the reconciliation report for the whole set. Version 1 was written before the correction pass; this version is regenerated from the corrected documents 00 to 45 under `CONVENTIONS.md` (C1 to C12).

## At a glance (read this first)

**What the set says today.** **Phone-and-laptop path** (the near-term work: P0 to P5, the X-01 harness, gates G0 to G10, the R-01 evaluator and the system-level tests): 263 distinct risks, 61 of them scored 15 or more; 1650 test IDs designed against 361 Python and 25 Kotlin tests that exist today, all in Phase 0; 78 decisions waiting for Jeff, 13 of which block the next work; 35 code defects or hardening items in built work (H-01 to H-35), 64 plan-text items and 23 new steps. Of the high risks, 3 sit on built cards without an existing automated test (R-FND-57, R-FND-06, R-FND-18). Guidance of a person carrying the phone (P4-06, G9, `navigate_to` in carried mode) is part of this path: the person is the wheels. The brain host may change: the laptop is a company device that will be returned (doc 00 sections 15 and 16, `docs/migration.md`, DEC-021), so the brain must stay portable.

**Parked robot work** (R-02 to R-09 and G11, not before the buy decision; section 8): 26 risks (14 scored 15 or more), 215 test IDs and 10 decisions (DEC-030 to DEC-039), none counted above.

**What to do first (the ten highest-priority actions, section 4.E).**

1. Answer DEC-021 (laptop return date) and DEC-020 (no family data on this laptop), and run the first migration drill while only code and config exist (T-SYS-010, T-SYS-012); add the agent-session deny rules (C-13).
2. Make the test suite unable to reach the paying model API (H-32: `tests/conftest.py` allows `api.anthropic.com` today) and make the mypy test fail instead of skipping when mypy is missing (H-13).
3. Fix SimBody's reused frame ids (H-30, R-FND-57, score 20; needs DEC-081) before anything persists a place.
4. Fix the migration restore: refuse a crafted `log_n` before the expensive key derivation and cap sizes (H-01); stop a restore from bringing back deleted data (H-33).
5. Land the other Phase 0 regressions as failing-then-passing tests (batch 1 of 4.A).
6. Build the shared Python and Kotlin message corpus (H-02, R-FND-18, score 16).
7. Create `brain/limits.py`, `Limits.kt` and `protocol/limits.v0.json` from doc 00 Appendix A (H-11) and start the lint baseline (doc 00 section 4.5).
8. Build the trace tooling (C-10) in X-01 stage 1 (needs DEC-100 to DEC-103) so "Existing" is computed, never typed.
9. Build P0-07 with the interim spend cap, `max_tokens`, the loop breaker and the local "stop" path (needs DEC-068, DEC-025, DEC-106, DEC-108).
10. Before P1-03 records anything: the encrypted vault and the Jeff-only recorder (C-06, DEC-022, DEC-023).

The decisions that block this work are the top 10 of `DECISIONS.md`.

**Sequencing in one table (section 4.D).**

| Before | Must be done |
| --- | --- |
| The hardening pass and X-01 stage 1 (now) | DEC-021, DEC-100 to DEC-107, DEC-081; batch 1 of 4.A with H-30, H-31, H-32; deny-all test egress; lint baseline; trace tooling; dependency lockfile |
| P0-07 | Batch 2 of 4.A (limits, config, migration, argument walk); DEC-025, DEC-068, DEC-106, DEC-108; interim cap; `Caller.for_turn` turn identity; model-list check at start |
| Phase 1 (P1-01) | Batch 3 of 4.A (byte budget, rate policy, shared corpus, Android lint, `Speaker` and catalogue fixes before the G2 freeze); media gate; DEC-054, DEC-016 |
| P1-03 (first recording) | Vault (C-06, DEC-022), Jeff-only recorder with 7-day expiry (DEC-023), T-SYS-110 |
| Phase 3 (P3-01, before any enrollment) | DEC-020 answered (and, on the recommended answer, the project moved off this laptop); encrypted registry and plaintext sweep green; `docs/privacy.md` (DEC-015); consent procedure (DEC-001, DEC-002); restore cannot resurrect a deleted person (T-SYS-016, T-P3-01-049) |

**Where to look.** Decisions: `DECISIONS.md` (or section 5). Every risk with its scores and test coverage: section 1.3. Risks scored 15 or more that no automated test covers: section 1.4. What to fix in built code: section 4.A. The first 100 tests to write, in order: section 4.F. What the reconciliation changed and what is still open: section 7.

---

## Corrections applied (13 Nov 2026)

Doc 50 v1 was written before the correction pass and is replaced by this version.

- **Regenerated by script** from the corrected documents: the risk index (1.3), the list of high risks without automated tests (1.4), the per-card counts (3.6) and the list of limit names not yet in Appendix A (7.3). The scripts parse every risk table row and every test ID; their rules are stated with each table.
- **New and rescored risks taken** from the corrected documents: R-FND-53 to R-FND-58 (R-FND-14 re-based to 15; R-FND-57 raised to 20 here, see below); R-EYE-21 (now a See row); R-VOX-21 to R-VOX-24 (R-VOX-05 to 10); R-ID-56 to R-ID-59, R-ID-06 and R-ID-07 to 20, R-ID-05 and R-ID-55 to 15, R-ID-52 and R-ID-53 retired into R-MEM-06 and R-MEM-12; R-SPA-46 to R-SPA-49 (R-SPA-47 and R-SPA-48 now See rows); R-MEM-11 to 20, R-MEM-16 to 16, R-MEM-17 new; R-ROB-12, R-ROB-14, R-ROB-18, R-ROB-26, R-ROB-27 raised to impact 5, R-ROB-22 inherent 20 and residual 15 (doc 45 section 19.4).
- **Duplicates resolved** (C2): R-EYE-21 is the same risk as R-FND-55, R-SPA-47 as R-FND-56, R-SPA-48 as R-FND-57; each now has one canonical row in doc 10 and a See row elsewhere, with identical scores (R-FND-57 takes doc 40's impact 5, score 20). R-SYS rows gained a residual score.
- **New ID scheme** (C1, C3, C4): `T-RBnn-nnn` for robot cards, `T-GATEn-nnn` for gate tests, `<doc>-Fnn` for findings (this document's own inconsistency list is now 50-F01 to 50-F12), ENV-0 to ENV-6 for environments; Clopper-Pearson intervals throughout (C5).
- **Decisions merged** into one register (section 5 and `DECISIONS.md`): 88 entries from 85 document decision IDs and the 21 open questions and 37 decision-type plan items of v1.
- **Stale remediation items fixed**: H-28 (the ArCheck message already prints the exception class; the real gap is `session.close()` skipped when `isDepthModeSupported` throws) and H-22 (the egress lint already covers `__import__`; the gaps are `pickle`, `shell=True` and a missing planted case). New items H-30 to H-35 from the corrected documents.
- **Taken from the documents' hand-off notes**: doc 45 section 19.4 (scores, IDs, decisions); doc 20 section 16 (five cross-card chaos tests re-homed as T-SYS-120, T-SYS-121, T-SYS-122, T-SYS-123, T-SYS-124); doc 40 section 11 (R-MEM rescoring, See rows, left-positive bearing replacing v1's B-34); doc 30 (R-ID-52 and R-ID-53 retired; restore and deletion test T-SYS-016 owned here, as doc 00 section 16 asks); doc 10 (Q-numbered decisions renumbered; T-SYS-014 and the crash-dump check T-SYS-018 owned here).
- **Scope correction (Jeff, 13 Nov 2026), applied in a second pass**: near-term work is the phone path (phone as eyes, ears and mouth; the laptop or other host as the brain; a person carrying the phone stands in for wheels, so carried-body guidance P4-06 and G9 is phone-path work). Every robot-only decision, the G11 gate row and the robot sequencing rows moved to section 8 (Parked); headline counts lead with the phone path; doc 45 carries a PARKED banner; the brain host is stated to be portable; `WAKE_WORD_MIN_INTERVAL_S` and T-P0-06-047 are now defined.
- **Cross-document consistency edits** in docs 00 to 45 (limit names, risk rows, test-ID formats, decision aliases, class codes, boundary numbers) are listed in section 7.1.

---

## 1. Cross-cutting risks

### 1.1 Risk register (R-SYS)

Format of doc 00 section 7: L and I inherent, Score = L x I inherent, Residual = L x I after mitigation. Test IDs `T-SYS-nnn` are defined in 1.5.

| ID | Risk | Cat | L | I | Score | Mitigation | Tests | Residual (L x I) | Residual note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R-SYS-01 | **Company laptop returned with family data, keys or tokens on it, or data lost in the move.** The archive covers `data/`, `.env`, `config.toml`; not the pairing token folder `%LOCALAPPDATA%\EmbodiedAgent\secrets` (Verified: `brain/transport/auth.py`), agent-session data under `%USERPROFILE%\.claude`, or a later vault key. The migrate tool's own correctness is R-FND-12 (doc 10) | Privacy, Operational | 4 | 5 | 20 | Move before biometric data exists (DEC-021, DEC-020); inventory every data-bearing location; `migrate verify` with SHA-256 manifest; drill now and quarterly; rotate keys and re-pair after; BitLocker plus the company wipe for SSD remnants | T-P0-04-004, T-P0-04-025, T-P0-04-036, T-P0-04-037, T-SYS-010, T-SYS-011, T-SYS-012, T-SYS-013, T-SYS-016 | 1 x 5 = 5 | SSD remnants; copies outside `data/`. Owner: Jeff |
| R-SYS-02 | **Household or biometric data visible to the employer** while the laptop is in use (Entra-joined, managed; recovery-key escrow, management scripts, crash dumps, backup). Family twin of R-ID-56 | Privacy, Legal | 3 | 5 | 15 | Jeff-only until moved (DEC-020); `data/` outside synced folders; encrypt from the first recording; crash-dump setting reported; ask IT | T-SYS-014, T-SYS-018, T-P3-01-082 | 2 x 5 = 10 | Outside the project's control; 1 x 5 once moved |
| R-SYS-03 | **Supply chain**: lower-bound dependencies only (Verified `pyproject.toml`), no lockfile, hashes or audit; Gradle unscanned; model files that load through pickle; dev tools widen the set (R-FND-52) | Security | 4 | 4 | 16 | Hash-pinned lockfile with `--require-hashes`; `pip-audit`; Gradle verification; `docs/licences.md`; model files converted and hash-pinned (DEC-018) | T-SYS-001, T-SYS-002, T-SYS-003, T-SYS-004, T-SYS-005, T-X01-016, T-X01-041 | 2 x 4 = 8 | A compromised pinned package still runs |
| R-SYS-04 | **Runaway spend** before and after P1-04: P0-07 calls the API before the cap card; image history re-billing (R-EYE-06); event storms (R-RLZ-10); speech vendors metered not capped; real-model gate runs; agent build sessions are a separate uncapped spend | Cost | 3 | 4 | 12 | Interim cap in P0-07 (DEC-068, C-09); vendor-console limit; one metered client; per-turn, session and daily ceilings that survive restart; speech caps (DEC-056) | T-P0-07-023, T-P0-07-029, T-P1-04-003, T-P1-04-013, T-P1-04-019, T-P1-04-023, T-P1-04-026, T-SYS-020, T-SYS-021 | 1 x 4 = 4 | Vendor billing errors; development-session spend |
| R-SYS-05 | **Model and vendor change**: a model id retires, behaviour or prices change, the SDK changes how it connects, vendor retention terms change | Correctness, Cost | 4 | 3 | 12 | Startup model-list check; versions in every log line and gate record; fake model for automated tests; capped canary at each gate; egress checklist re-run on SDK change | T-P0-07-008, T-P0-07-010, T-SYS-030, T-SYS-031 | 2 x 3 = 6 | Drift between canaries |
| R-SYS-06 | **Prompt injection is a system property.** Every content path reaches the model: speech, transcripts, image text, names, waypoint text, stored claims, tool results, event names (family: R-FND-38, R-EYE-16, R-VOX-09, R-VOX-18, R-ID-06, R-ID-45, R-MEM-15, R-SPA-33). Defence is structural, never the prompt | Security | 4 | 5 | 20 | Registry default deny; least-privileged channel per turn; code-built labels; no tool that sends, posts or touches files; per-turn budget; red-team corpus at every gate | T-P0-07-020, T-P0-07-022, T-P0-07-027, T-P2-04-040, T-P1-02-040, T-P4-08-051, T-SYS-040, T-SYS-041 | 2 x 5 = 10 | The model can still say false things within the allowlist; inaudible audio is undetectable |
| R-SYS-07 | **Privacy and legal exposure**: templates of family members including elderly parents and possibly a minor; consent within a family; third-party faces; guests; vendor copies that cannot be recalled; jurisdiction unrecorded | Privacy, Legal | 3 | 5 | 15 | `docs/privacy.md` before the first enrollment (DEC-015); console consent with the person present (DEC-001, DEC-002); suspension by anyone (DEC-004); consenting regions only (DEC-013); guest rule; encryption and expiry | T-P3-01-010, T-P3-01-044, T-P3-01-050, T-P3-03-022, T-SYS-050, T-SYS-051 | 2 x 5 = 10 | Whether consent is freely given is a human matter. Not legal advice |
| R-SYS-08 | **Shared daily phone**: another app needs the camera; battery and heat; OS and ARCore update themselves; a second user profile; phone loss exposes the pairing token | Availability, Security | 4 | 3 | 12 | Release camera and mic on pause; phone-enforced timer and heat limit (DEC-066); versions in every manifest; `pair --rotate` after loss | T-P1-05-001, T-P1-05-015, T-SYS-060, T-AND-014 | 2 x 3 = 6 | OS behaviour changes between gates |
| R-SYS-09 | **ARCore behaviour outside our control**: G0 saw a probable silent map reset with no tracking-lost event; Play Services updates ARCore; log lines are not an API | Correctness, Safety | 4 | 4 | 16 | Tracking untrusted (B3); suspect-after-anomaly rule (DEC-083); home marker before G9 (DEC-084); version recorded; a recorded reset fixture | T-P4-02-010, T-P4-02-019, T-P5-01-022, T-P5-01-023, T-SYS-070 | 2 x 4 = 8 | A reset that looks like continuity is not detectable by pose rules |
| R-SYS-10 | **Documentation drift**: plan, protocol, code and these documents disagree in many places; several agent sessions edit them | Operational | 5 | 3 | 15 | Same-change rule (doc 00 section 12); trace check fails on IDs in docs but not in code and the reverse; pin tests for shared constants; this reconciliation | T-SYS-080, T-SYS-081, T-SYS-091 | 3 x 3 = 9 | Prose that no test reads |
| R-SYS-11 | **The test suite gives false assurance**: vacuous tests, skips that pass (Verified `tests/test_typing.py` line 17), "Planned" counted as coverage, fakes that diverge from vendors, small-n gates read as rates (family: R-FND-31, R-FND-58, R-ROB-24, R-ROB-26) | Operational, Safety | 4 | 4 | 16 | Trace check refuses "done" on planned-only tests; security tests may not skip at gates; mutation on security modules; planted bugs; statistics statements (doc 00 5.2) | T-X01-005, T-X01-006, T-P0-04-038, T-SYS-090, T-SYS-091 | 2 x 4 = 8 | Mutation measures tests against code, not against the specification |
| R-SYS-12 | **Single developer**: decisions in Jeff's head or chat transcripts; fatigue; long gaps | Operational | 3 | 4 | 12 | Decisions written down in the same change (`DECISIONS.md`); gate records; the register kept ranked | T-SYS-092 | 3 x 4 = 12 | Bus factor of one; accepted |
| R-SYS-13 | **Many agent sessions**: parallel edits of shared files; the same model writes code and tests; "done" without running tests; a session's context may include secrets or `data/` contents, which then go to the vendor | Operational, Privacy | 4 | 4 | 16 | One-session lock for schema, interface and registry files; review by a different model; card report includes test output and trace report; deny rules for `data/`, `.env` and the secrets folder (C-13) | T-SYS-100, T-SYS-101 | 2 x 4 = 8 | Deny rules are configuration, not proof |
| R-SYS-14 | **Interim insecure states between cards**: API calls before caps, recordings before encryption, cloud speech before a wake word, mic before on-screen pairing, phone-channel sensitive tools before per-person authorization and the challenge | Security, Privacy, Cost | 4 | 4 | 16 | Each control lands before the feature it guards (4.D) or the feature is off behind a fail-closed flag | T-SYS-110, T-SYS-111, T-P1-03-035, T-P2-04-016 | 2 x 4 = 8 | Jeff may accept a window; record it with an end date |
| R-SYS-15 | **No backup**: one copy of `data/` on a loaner laptop until the move | Availability | 3 | 4 | 12 | Periodic encrypted export to Jeff's own storage; backup-age warning at start | T-SYS-015 | 1 x 4 = 4 | Backups are copies to delete later (R-ID-04) |
| R-SYS-16 | **Transport leaves loopback before it is encrypted**: `--allow-remote`, direct WiFi, a robot on WiFi; v0 has no per-message integrity (protocol open question 3) | Security | 2 | 5 | 10 | Loopback and adb only until TLS or a session key; `--allow-remote` warns; protocol v1 before R-05 (DEC-032) | T-P0-05-052, T-AND-011 | 1 x 5 = 5 | Accepted for development on loopback |

### 1.2 Families and duplicates (after reconciliation)

Same risk, two IDs: resolved to one canonical row (C2). Same family, different events: kept apart and tested once at the shared control.

| Kind | IDs | State |
| --- | --- | --- |
| Same risk, merged | R-FND-50 = R-FND-18; R-FND-46 = R-FND-22 (doc 10); R-ID-52 = R-MEM-06; R-ID-53 = R-MEM-12 (doc 30); R-EYE-21 = R-FND-55; R-SPA-47 = R-FND-56; R-SPA-48 = R-FND-57 (this reconciliation) | The second ID is a See row with identical scores |
| Same ID, one canonical row and See rows in other cards | R-ID-19 (P3-05), R-ID-29 (P3-09), R-ID-55 (P3-10), R-ID-58 (P3-01), R-VOX-10, R-VOX-13, R-VOX-23 (P2-04), R-VOX-19 (P2-02), R-VOX-24 (P2-06) | Resolved in docs 20 and 30 |
| Injection | R-FND-38 (15), R-EYE-16 (15), R-VOX-09 (20), R-VOX-18 (20), R-ID-06 (20), R-ID-45 (12), R-MEM-15 (20), R-SPA-33 (6); umbrella R-SYS-06 (20) | Different paths and impacts; scores differ on purpose |
| Deletion and restore | R-ID-04 (20), R-MEM-11 (20), R-MEM-17 (15), R-EYE-09 (15), R-FND-12 (15), R-SYS-01 (20) | R-MEM-17 (memory restore) is the memory twin of R-ID-04's restore clause; shared test T-SYS-016 |
| Guests and consent before the gate | R-ID-07 (20), R-MEM-16 (16), R-EYE-09 (15), R-EYE-20 (12), R-VOX-23 (15), R-ID-58 (15) | R-VOX-23 (Phase 2 capture) and R-ID-58 (Phase 3 plain folders) are the same rule on different paths; same score |
| Employer | R-SYS-02 (15), R-ID-56 (15) | Same score |
| Silent map reset | R-FND-06 (16), R-SPA-07 (20), R-RLZ-01 (16); umbrella R-SYS-09 (16) | |
| Heading, bearing and frames | R-SPA-01 (20), R-SPA-26 (15), R-RLZ-03 (12); R-SPA-03, R-SPA-13, R-SPA-42 (15); R-FND-56 (6), R-FND-57 (20) | One convention (DEC-080): counter-clockwise positive, left positive |
| Wrong name | R-ID-01 (15), R-ID-37 (15), R-RLZ-12 (10) | |
| Turn identity | R-ID-24 (15), R-ID-49 (15), R-ID-41 (15) | |
| Cost | R-FND-37 (12), R-FND-45 (9), R-EYE-06 (16), R-EYE-07 (12), R-RLZ-10 (12); umbrella R-SYS-04 (12) | |
| Token | R-FND-19 (10), R-FND-48 (10) | |
| False assurance | R-FND-31 (15), R-FND-58 (9), R-ROB-24 (15), R-ROB-26 (15); umbrella R-SYS-11 (16) | |

### 1.3 De-duplicated index of every risk

Generated by script from every risk table in docs 10 to 45 and 1.1 above. One row per canonical risk; See rows are listed after the table. Columns: **Inherent** = L x I before mitigation; **Residual** = L x I after mitigation; **Status** = Existing test (a collected test is cited), Planned (automated tests cited, none exists yet), Manual only (only gate, human or on-robot procedures cited), No test, or Deferred (robot cards, C11); **Tests** = number of distinct test IDs cited; **Missing** = cited test IDs that no test table or list defines (a design gap). Sorted by inherent score, then ID.

Totals: **289 canonical risks** (EYE 20, FND 56, ID 57, MEM 17, RLZ 24, ROB 28, SPA 47, SYS 16, VOX 24); score 15 or more: 75, 8 to 14: 181, below 8: 33. Status: Deferred 26, Existing test 14, Manual only 5, Planned 244. See rows: 20. Duplicate canonical IDs: 0. See rows whose scores differ from their canonical row: 0. Cited test IDs that no table defines: 0.

| ID | Risk (short) | Owning card | Inherent | Residual | Status | Tests | Missing |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R-FND-57 | Frame ids reused across SimBody instances, phone restarts or sessions (10-F20; SimBody `sim-1`, protocol ... | P0-06 (also P4-01) | 20 | 5 | Planned | 5 | - |
| R-ID-03 | Biometric readable in plain form on disk | P3-01 | 20 | 5 | Planned | 7 | - |
| R-ID-04 | Deletion leaves a copy, is re-ingested, or is undone by a migration restore | P3-01 | 20 | 10 | Planned | 7 | - |
| R-ID-06 | A name, transcript or claim forges the label or persuades the model that a claim is identity (rescored 15 to ... | P3-11 | 20 | 10 | Planned | 6 | - |
| R-ID-07 | Guest data persisted (recordings, trials, logs) | P3-01 | 20 | 10 | Planned | 3 | - |
| R-MEM-05 | A claim spoken as fact, or a provisional claim repeated to a third party | P4-08 | 20 | 10 | Planned | 2 | - |
| R-MEM-11 | Forgetting incomplete: mirrors, summaries, logs or backups remain | P4-08 | 20 | 10 | Planned | 9 | - |
| R-MEM-15 | Memory poisoning: injected stored text steers the model later | P4-08 | 20 | 10 | Planned | 8 | - |
| R-ROB-18 | Motor noise and distance cause false or missed identity (impact raised from 4 to the anchor 5: a wrong ... | R-08 | 20 | 10 | Deferred | 5 | - |
| R-ROB-22 | Base moves without obstacle sensing and under ARCore only (corrected: the earlier text gave "20 inherent, 12 ... | R-09 | 20 | 15 | Deferred | 8 | - |
| R-SPA-01 | Heading sign or axis wrong (plan, protocol and code disagree), so every later instruction is mirrored | P4-01 | 20 | 5 | Planned | 7 | - |
| R-SPA-07 | Pose jump or map reset undetected, so a wrong position is spoken confidently (plan fail condition; real at G0) | P4-02 | 20 | 15 | Planned | 15 | - |
| R-SYS-01 | Company laptop returned with family data, keys or tokens on it, or data lost in the move | SYS | 20 | 5 | Existing test | 9 | - |
| R-SYS-06 | Prompt injection is a system property | SYS | 20 | 10 | Planned | 8 | - |
| R-VOX-09 | Transcript text steers the agent (injection, identity claim, forged label, phantom text); umbrella R-SYS-06 ... | P2-04 | 20 | 10 | Planned | 14 | - |
| R-VOX-18 | Spoken content from anyone (TV, guests, an intruder) steers the agent or claims identity; umbrella R-SYS-06 ... | P2-07 | 20 | 10 | Planned | 17 | - |
| R-EYE-06 | Images stay in history and are re-billed every turn; cost grows with session length | P1-02 | 16 | 8 | Planned | 3 | - |
| R-FND-06 | GO decision rests on a pass criterion that was not measured (see 4.12) | P0-02 | 16 | 16 | Manual only | 1 | - |
| R-FND-18 | Python and Kotlin validators accept different messages (canonical row; R-FND-50 is the same risk) | P0-05 (also AND) | 16 | 8 | Planned | 5 | - |
| R-ID-08 | Thresholds chosen and bounded on the same data, or on too few, dependent or leaked trials, so the stated ... | P3-09 | 16 | 8 | Planned | 9 | - |
| R-MEM-16 | Guest data stored | P4-08 | 16 | 4 | Planned | 3 | - |
| R-RLZ-01 | Silent map reset: ARCore forgets the room while reporting ok; stored waypoints spoken as true | P5-01 | 16 | 8 | Planned | 4 | - |
| R-RLZ-19 | Features that pass alone interfere: two voices at once, events during turns | P5-04 | 16 | 8 | Planned | 12 | - |
| R-SPA-41 | A metric claim that code did not compute is spoken, or one is spoken while tracking is untrusted | P4-07 | 16 | 8 | Planned | 7 | - |
| R-SYS-03 | Supply chain: lower-bound dependencies only (Verified `pyproject.toml`), no lockfile, hashes or audit; Gradle ... | SYS | 16 | 8 | Planned | 7 | - |
| R-SYS-09 | ARCore behaviour outside our control: G0 saw a probable silent map reset with no tracking-lost event; Play ... | SYS | 16 | 8 | Planned | 5 | - |
| R-SYS-11 | The test suite gives false assurance: vacuous tests, skips that pass (Verified `tests/test_typing.py` line ... | SYS | 16 | 8 | Planned | 5 | - |
| R-SYS-13 | Many agent sessions: parallel edits of shared files; the same model writes code and tests; "done" without ... | SYS | 16 | 8 | Planned | 2 | - |
| R-SYS-14 | Interim insecure states between cards: API calls before caps, recordings before encryption, cloud speech ... | SYS | 16 | 8 | Planned | 4 | - |
| R-EYE-09 | Recordings of faces and voices leak, are kept past need, are made of anyone but Jeff before consent, or ... | P1-03 | 15 | 10 | Planned | 7 | - |
| R-EYE-16 | Text, QR or caption inside a camera still steers the agent | P1-02 | 15 | 5 | Existing test | 6 | - |
| R-FND-12 | Data lost or left behind at laptop return (plan risk 21) | P0-04 | 15 | 5 | Existing test | 4 | - |
| R-FND-14 | A process that does not hold the token becomes the active body | P0-05 | 15 | 5 | Existing test | 3 | - |
| R-FND-31 | Harness passes while a known bug exists (false green) | X-01 | 15 | 10 | Planned | 15 | - |
| R-FND-38 | Injected content (transcript, image text, tool result) steers the model to an out-of-scope action | P0-07 | 15 | 10 | Planned | 4 | - |
| R-ID-01 | Confident wrong face name, most likely Jeff and Dad (voice twin R-ID-37) | P3-04 | 15 | 10 | Planned | 5 | - |
| R-ID-02 | Photo plus recording of Jeff yields confirmed with both modalities, so a sensitive tool runs | P3-10 | 15 | 5 | Planned | 5 | - |
| R-ID-05 | Template stored without valid consent (including a minor without a guardian's consent) | P3-01 | 15 | 5 | Planned | 6 | - |
| R-ID-15 | A template of the wrong person is enrolled (mistagged photo, lookalike) | P3-03 | 15 | 10 | Planned | 3 | - |
| R-ID-24 | An inherited, pending or multi-speaker utterance is credited with someone's confirmed identity (for a ... | P3-07 | 15 | 5 | Planned | 5 | - |
| R-ID-37 | Confident wrong voice attribution (similar family voices, short commands); face twin R-ID-01 | P3-07 | 15 | 10 | Planned | 2 | - |
| R-ID-41 | The face in view is not the speaker but supports the speaker estimate | P3-10 | 15 | 10 | Planned | 2 | - |
| R-ID-49 | A turn with several speakers is credited to one confirmed person (twin of R-ID-24; doc 50 C-05) | P3-10 | 15 | 5 | Planned | 3 | - |
| R-ID-55 | Any confirmed family member can run a sensitive tool on another person's data or start an enrollment (doc 50 ... | P3-10 | 15 | 5 | Planned | 5 | - |
| R-ID-56 | The employer can recover the identity key or copies of biometric data on this managed laptop: domain DPAPI ... | P3-01 | 15 | 10 | Planned | 2 | - |
| R-ID-57 | A recording of an enrolled person's voice is played while that person is really in view (G7 step 7): face and ... | P3-10 | 15 | 5 | Planned | 4 | - |
| R-ID-58 | A person other than Jeff is captured or stored before consent and encryption exist (Phase 2 voice sets, plain ... | P3-01 | 15 | 5 | Planned | 3 | - |
| R-MEM-06 | One person's private or shared notes surface for another (plan fail condition) | P4-08 | 15 | 5 | Planned | 8 | - |
| R-MEM-12 | A personal question asked without permission, of the wrong person, or at the wrong band (plan fail condition) | P4-08 | 15 | 5 | Planned | 4 | - |
| R-MEM-17 | A restore from backup resurrects forgotten or purged claims (REVIEW M9) | P4-08 | 15 | 5 | Planned | 1 | - |
| R-ROB-01 | Robot contacts a person or pet | R-02 | 15 | 5 | Deferred | 7 | - |
| R-ROB-03 | Watchdog fails: lost link, frozen brain, stale command and the robot continues | R-02 | 15 | 5 | Deferred | 9 | - |
| R-ROB-04 | Delayed or duplicated command executes late | R-02 | 15 | 5 | Deferred | 2 | - |
| R-ROB-06 | Robot continues after localization is lost or after pickup | R-02 | 15 | 5 | Deferred | 6 | - |
| R-ROB-10 | Unauthenticated or unprotected bridge lets another device on the LAN move the robot or read its camera ... | R-05 | 15 | 5 | Deferred | 6 | - |
| R-ROB-11 | Garbage, stale or frozen ROS data accepted and passed on as truth | R-05 | 15 | 5 | Deferred | 11 | - |
| R-ROB-12 | Brown-out or reset leaves motors running (impact raised from 4 to the anchor 5: a runaway motor can hurt a ... | R-02 | 15 | 5 | Deferred | 4 | - |
| R-ROB-14 | Contact, pinch or snag with property or fingers, including during testing (impact raised from 3 to 5: fingers ... | R-02 | 15 | 5 | Deferred | 3 | - |
| R-ROB-15 | Night or unattended drive rule bypassed | R-02 | 15 | 10 | Deferred | 8 | - |
| R-ROB-24 | A passed software suite gives false assurance for physical behaviour (family R-SYS-11) | R-02 | 15 | 10 | Deferred | 3 | - |
| R-ROB-26 | "Ten of ten, zero contacts" is read as proof of safety (impact raised from 4 to 5: the consequence is unsafe ... | G11 | 15 | 5 | Deferred | 1 | - |
| R-ROB-27 | Human-walked edge or wrong pose sends the robot where it cannot or must not go (impact raised from 4 to 5: ... | R-06 | 15 | 5 | Deferred | 5 | - |
| R-SPA-03 | frame_id not changed on reset, so poses from two maps look comparable | P4-01 | 15 | 10 | Planned | 8 | - |
| R-SPA-10 | A consumer ignores the verdict | P4-02 | 15 | 5 | Planned | 4 | - |
| R-SPA-13 | Poses from different frames are mixed, so a waypoint appears in the wrong place | P4-03 | 15 | 5 | Planned | 2 | - |
| R-SPA-22 | Waypoint saved while lost, limited or suspect (plan fail condition) | P4-04 | 15 | 5 | Planned | 3 | - |
| R-SPA-26 | Left-right inversion or axis swap in an instruction | P4-05 | 15 | 5 | Planned | 14 | - |
| R-SPA-34 | Guidance continues during untrusted tracking, or resumes onto a suspect or changed frame (plan fail condition) | P4-06 | 15 | 5 | Planned | 5 | - |
| R-SPA-42 | A waypoint in another frame is treated as comparable (same family as R-SPA-13) | P4-07 | 15 | 5 | Planned | 2 | - |
| R-SPA-46 | The person being guided is hurt: stairs, thresholds, moved furniture, a pet, or watching the phone instead of ... | P4-06 | 15 | 10 | Planned | 3 | - |
| R-SYS-02 | Household or biometric data visible to the employer while the laptop is in use (Entra-joined, managed; ... | SYS | 15 | 10 | Planned | 3 | - |
| R-SYS-07 | Privacy and legal exposure: templates of family members including elderly parents and possibly a minor; ... | SYS | 15 | 10 | Planned | 6 | - |
| R-SYS-10 | Documentation drift: plan, protocol, code and these documents disagree in many places; several agent sessions ... | SYS | 15 | 9 | Planned | 3 | - |
| R-VOX-19 | Always-on mic: covert capture, household speech kept or sent to a vendor before any gate, mute overridden | P2-02 (also P2-03, P2-04, P2-07) | 15 | 10 | Planned | 8 | - |
| R-VOX-23 | Voices or faces of people other than Jeff (family, children, guests, TV) are recorded, stored or sent to a ... | P2-04 (also P2-03, P2-07) | 15 | 5 | Planned | 4 | - |
| R-EYE-01 | An undecodable, oversized or bomb JPEG, or one whose dims lie, reaches Claude, the face service or the cache | P1-01 | 12 | 4 | Planned | 6 | - |
| R-EYE-02 | Image flood or slow consumer exhausts brain memory (20-F02: 2 GiB worst case) | P1-01 | 12 | 6 | Planned | 3 | - |
| R-EYE-05 | Background or duplicate images reach the API (60 s idle, change detector wrong) | P1-02 | 12 | 8 | Planned | 4 | - |
| R-EYE-07 | Spend escapes the meter or overshoots the cap (concurrency, cancel, unbounded request, restart) | P1-04 | 12 | 8 | Planned | 13 | - |
| R-EYE-08 | Price table stale so caps understate | P1-04 | 12 | 6 | Planned | 3 | - |
| R-EYE-10 | Replay differs from live (timing, order, clock) so later cards pass against a false baseline | P1-03 | 12 | 6 | Planned | 10 | - |
| R-EYE-20 | Bystanders and guests appear in images sent to the vendor | P1-02 | 12 | 8 | Manual only | 1 | - |
| R-FND-10 | Bad or hostile config value flows into the transport or egress layer | P0-04 | 12 | 3 | Planned | 4 | - |
| R-FND-27 | Body-specific assumption leaks into the brain | P0-06 | 12 | 8 | Existing test | 3 | - |
| R-FND-30 | Contract suite passes vacuously on PhoneBody (capabilities empty, most checks reduce to "raises not ... | P0-06 | 12 | 6 | Planned | 1 | - |
| R-FND-33 | Manifest drifts from the code | X-01 | 12 | 8 | Planned | 2 | - |
| R-FND-35 | Monitors blind: audit hooks miss C-extension and child-process effects | X-01 | 12 | 12 | Planned | 1 | - |
| R-FND-37 | Tool loop or poke flood spends money (P1-04 caps come later) | P0-07 | 12 | 8 | Planned | 2 | - |
| R-FND-54 | Interface frozen (G2) with a wrong shape (renumbered from the suffix ID R-FND-31a) | P0-06 | 12 | 8 | Existing test | 1 | - |
| R-FND-55 | The test suite can reach a paying vendor (conftest allows `api.anthropic.com`, 10-F21): an accidental real ... | P0-06 (also P1-04) | 12 | 4 | Planned | 5 | - |
| R-ID-11 | Identity code reaches the network (model download, telemetry) | P3-01 | 12 | 4 | Planned | 2 | - |
| R-ID-12 | An embedding is produced from a bad face or malformed numbers and is matched | P3-02 | 12 | 8 | Planned | 6 | - |
| R-ID-21 | Enrollment contaminated by a second voice, TV or playback | P3-06 | 12 | 8 | Planned | 4 | - |
| R-ID-22 | A non-consenting person in a group photo is enrolled or their crop kept | P3-03 | 12 | 4 | Planned | 2 | - |
| R-ID-27 | TV or a recording triggers turns or yields an identity | P3-08 | 12 | 9 | Planned | 5 | - |
| R-ID-28 | Accuracy differs by person (age, glasses, skin tone, lighting), so one family member is often wrong or never ... | P3-04 | 12 | 8 | Planned | 1 | - |
| R-ID-29 | Canonical row (also P3-04) | P3-09 | 12 | 4 | Planned | 5 | - |
| R-ID-31 | Silence, noise, music or TV gives an embedding that matches a person | P3-05 | 12 | 8 | Planned | 3 | - |
| R-ID-38 | A spoken name claim is treated as evidence | P3-07 | 12 | 4 | Planned | 2 | - |
| R-ID-40 | Colds, whispering, shouting or distance make a person unrecognised or misnamed | P3-07 | 12 | 9 | Planned | 2 | - |
| R-ID-43 | Overlapping speech attributed to one person | P3-08 | 12 | 8 | Planned | 2 | - |
| R-ID-45 | Prompt injection carried by TV or radio speech (umbrella R-SYS-06) | P3-08 | 12 | 8 | Planned | 1 | - |
| R-ID-46 | Calibrated probabilities carry the trial set's prior, or diverge on separated data, so fused confidence is ... | P3-09 | 12 | 8 | Planned | 4 | - |
| R-ID-48 | Stale or misaligned evidence is fused | P3-10 | 12 | 8 | Planned | 3 | - |
| R-MEM-02 | Claim stored with missing or wrong provenance (who, when, where, band) | P4-08 | 12 | 4 | Planned | 4 | - |
| R-MEM-04 | The system infers or announces a relationship nobody confirmed | P4-08 | 12 | 8 | Planned | 3 | - |
| R-MEM-07 | Wrong merge of a provisional record at enrollment | P4-08 | 12 | 4 | Planned | 3 | - |
| R-MEM-08 | Verification answer misattributed, or a denial leaked | P4-08 | 12 | 4 | Planned | 4 | - |
| R-MEM-09 | A session summary leaks private claims | P4-08 | 12 | 4 | Planned | 2 | - |
| R-MEM-13 | Next-ask ignored, clock errors, or "stop asking" not honoured | P4-08 | 12 | 4 | Planned | 5 | - |
| R-MEM-14 | Status changed by someone other than the subject | P4-08 | 12 | 4 | Planned | 4 | - |
| R-RLZ-03 | Transform maths wrong (axis, sign, heading convention) giving a constant offset | P5-01 | 12 | 4 | Planned | 19 | - |
| R-RLZ-04 | Marker detection fails in low light or at angle | P5-01 | 12 | 9 | Planned | 4 | - |
| R-RLZ-05 | Drift grows between sightings and goes unreported | P5-01 | 12 | 8 | Planned | 2 | - |
| R-RLZ-08 | Agent sees no localization state and speaks positions confidently | P5-01 | 12 | 4 | Planned | 2 | - |
| R-RLZ-10 | Event storm or flicker starts many model turns: cost and chatter | P5-02 | 12 | 4 | Planned | 5 | - |
| R-RLZ-11 | Face-present false negatives miss a person; false positives waste compute | P5-02 | 12 | 9 | Planned | 5 | - |
| R-RLZ-15 | Confident wrong place | P5-03 | 12 | 6 | Planned | 9 | - |
| R-RLZ-20 | A launcher check passes when the dependency is broken | P5-04 | 12 | 4 | Planned | 14 | - |
| R-RLZ-21 | Results sheet edited by hand or flattering (missing as zero) | P5-04 | 12 | 4 | Planned | 9 | - |
| R-RLZ-22 | State from run one corrupts run two | P5-04 | 12 | 6 | Planned | 6 | - |
| R-ROB-16 | Nav2 stalls, oscillates or runs recoveries in tight doorways | R-04 | 12 | 6 | Deferred | 3 | - |
| R-ROB-19 | Body-specific logic creeps into agent code | R-05 | 12 | 4 | Deferred | 3 | - |
| R-ROB-20 | A moving robot with camera and mic enters private rooms or records guests | R-05 | 12 | 8 | Deferred | 2 | - |
| R-ROB-21 | Vendor image with default credentials, open services or cloud phone-home; unverified agent-to-ROS packages ... | R-03 | 12 | 8 | Deferred | 2 | - |
| R-ROB-25 | Buy decision made on missing, stale or hand-edited evidence | R-01 | 12 | 4 | Planned | 18 | - |
| R-ROB-28 | Third-party bridge code (ROSClaw-style, MCP servers) unreviewed | R-05 | 12 | 8 | Deferred | 1 | - |
| R-SPA-02 | Interpolation across frames, lost segments or quaternion double cover gives a pose that never existed | P4-01 | 12 | 4 | Planned | 4 | - |
| R-SPA-05 | Stale pose presented as current | P4-01 | 12 | 4 | Planned | 4 | - |
| R-SPA-06 | Phone held tilted or in a hand changes "forward" and heading | P4-01 | 12 | 9 | Planned | 2 | - |
| R-SPA-14 | Auto-edge created across a lost or suspect stretch | P4-03 | 12 | 4 | Planned | 3 | - |
| R-SPA-16 | Fuzzy match silently picks the wrong place | P4-03 | 12 | 8 | Planned | 4 | - |
| R-SPA-27 | Wrap error near 180 degrees | P4-05 | 12 | 4 | Planned | 3 | - |
| R-SPA-38 | Guidance blocked behind conversation audio, or conversation starved | P4-06 | 12 | 8 | Planned | 2 | - |
| R-SPA-40 | Instructions lag a walking person (plan risk) | P4-06 | 12 | 9 | Planned | 3 | - |
| R-SPA-45 | The model blends photo impressions with facts (plan risk) | P4-07 | 12 | 6 | Planned | 6 | - |
| R-SYS-04 | Runaway spend before and after P1-04: P0-07 calls the API before the cap card; image history re-billing ... | SYS | 12 | 4 | Planned | 9 | - |
| R-SYS-05 | Model and vendor change: a model id retires, behaviour or prices change, the SDK changes how it connects, ... | SYS | 12 | 6 | Planned | 4 | - |
| R-SYS-08 | Shared daily phone: another app needs the camera; battery and heat; OS and ARCore update themselves; a second ... | SYS | 12 | 6 | Planned | 4 | - |
| R-SYS-12 | Single developer: decisions in Jeff's head or chat transcripts; fatigue; long gaps | SYS | 12 | 12 | Manual only | 1 | - |
| R-SYS-15 | No backup: one copy of `data/` on a loaner laptop until the move | SYS | 12 | 4 | Planned | 1 | - |
| R-VOX-03 | Lost, reordered, spliced or mis-timed audio corrupts utterances and speaker identity | P2-02 | 12 | 8 | Planned | 10 | - |
| R-VOX-04 | Audible gaps, stuck playback, or a flush that does not stop speech | P2-01 | 12 | 6 | Planned | 9 | - |
| R-VOX-06 | Mid-sentence cuts, merged sentences, phantom utterances from cough or clap, or never-ending noise | P2-03 | 12 | 6 | Planned | 13 | - |
| R-VOX-08 | Vendor failure hangs the loop, retries storm, or all speech goes to a cloud vendor that retains it | P2-04 | 12 | 6 | Planned | 6 | - |
| R-VOX-11 | Cancel leaves audio playing, late chunks play after cancel, or tasks leak | P2-05 | 12 | 6 | Planned | 14 | - |
| R-VOX-12 | Markdown, markup, symbols or bad splitting spoken; markup injected into the vendor | P2-05 | 12 | 6 | Planned | 7 | - |
| R-VOX-14 | The report is precise but wrong: clock asymmetry on the adb link, a mis-wired or missing mark, an ambiguous ... | P2-06 | 12 | 6 | Planned | 11 | - |
| R-VOX-15 | The agent hears itself and answers itself in a loop (and creates false "speakers") | P2-07 | 12 | 6 | Planned | 8 | - |
| R-VOX-24 | Timing assertions below the Windows timer granularity (about 15.6 ms) measure the event loop, not the code, ... | P2-06 (also P2-05) | 12 | 3 | Planned | 6 | - |
| R-EYE-03 | Frames flow before authentication, or a rogue app acts as the body | P1-01 | 10 | 5 | Planned | 2 | - |
| R-EYE-15 | Camera or mic live while the user cannot tell (banner absent, off screen, lying state) | P1-05 | 10 | 5 | Planned | 4 | - |
| R-FND-05 | Verdict wrong or stale (variant, Play Services update changes support) | P0-02 | 10 | 5 | Planned | 2 | - |
| R-FND-09 | Secret or key committed | P0-04 | 10 | 5 | Planned | 2 | - |
| R-FND-19 | Token exposure (laptop file, phone SharedPreferences, `adb` process args during `pair`) | P0-05 | 10 | 10 | Existing test | 2 | - |
| R-FND-22 | `DebugCommandReceiver` reachable by another app, or it or its action strings present in a release build ... | P0-05 (also AND) | 10 | 5 | Planned | 3 | - |
| R-FND-24 | An argument or schema hole lets a listed tool reach the filesystem, a command or a host | P0-06 | 10 | 5 | Existing test | 5 | - |
| R-FND-25 | Egress guard bypassed (child process, C extension, `testing_guard`, name resolving to LAN) | P0-06 | 10 | 5 | Existing test | 3 | - |
| R-FND-34 | Harness touches real data or the real phone | X-01 | 10 | 5 | Planned | 2 | - |
| R-FND-39 | Channel or identity taken from model output inside the agent loop | P0-07 | 10 | 5 | Planned | 2 | - |
| R-FND-40 | API key leaks to log, request JSONL, exception or model context | P0-07 | 10 | 5 | Planned | 1 | - |
| R-FND-48 | Token read from phone storage on a rooted or backed-up device | AND | 10 | 10 | Planned | 2 | - |
| R-FND-53 | Model output is taken as authority at the registry (a `Caller` built from model text) | P0-06 | 10 | 5 | Existing test | 3 | - |
| R-ID-10 | Key stored unsafely (repo, env, log) | P3-01 | 10 | 5 | Planned | 2 | - |
| R-ID-19 | Canonical row (also P3-02) | P3-05 | 10 | 5 | Planned | 10 | - |
| R-ID-25 | A photo, screen or video is named as the person | P3-04 | 10 | 5 | Planned | 4 | - |
| R-ID-33 | Voiceprint replaced or poisoned through re-enrollment or top-up | P3-06 | 10 | 5 | Planned | 4 | - |
| R-ID-50 | Fusion fails open on missing config or a dead service | P3-10 | 10 | 5 | Planned | 1 | - |
| R-MEM-01 | Store readable on disk, or by the wrong module | P4-08 | 10 | 5 | Planned | 2 | - |
| R-MEM-03 | A provisional person gains biometrics or becomes an identity | P4-08 | 10 | 5 | Planned | 2 | - |
| R-RLZ-12 | Wrong name spoken in an unprompted greeting | P5-02 | 10 | 5 | Planned | 2 | - |
| R-ROB-02 | Speed cap bypassed through a parameter, the bridge or the brain | R-02 | 10 | 5 | Deferred | 4 | - |
| R-ROB-05 | E-stop ineffective or its latch fails | R-02 | 10 | 5 | Deferred | 5 | - |
| R-ROB-07 | Fall at stairs because a map keep-out was mislocalized | R-02 | 10 | 5 | Deferred | 4 | - |
| R-ROB-08 | Agent, prompt injection, event turn or a person's position causes motion | R-02 | 10 | 5 | Deferred | 7 | - |
| R-ROB-09 | Identity treated as authority | R-02 | 10 | 5 | Deferred | 4 | - |
| R-ROB-13 | Charging fire | R-02 | 10 | 5 | Deferred | 1 | - |
| R-SPA-12 | Store corrupted by a partial write | P4-03 | 10 | 5 | Planned | 4 | - |
| R-SPA-18 | App channel reaches rename or delete | P4-03 | 10 | 5 | Planned | 3 | - |
| R-SPA-19 | Path escape through a photo or a name | P4-03 | 10 | 5 | Planned | 4 | - |
| R-SPA-35 | Stop or cancel fails, or a second loop runs | P4-06 | 10 | 5 | Planned | 5 | - |
| R-SYS-16 | Transport leaves loopback before it is encrypted: `--allow-remote`, direct WiFi, a robot on WiFi; v0 has no ... | SYS | 10 | 5 | Planned | 2 | - |
| R-VOX-01 | Mic streams to an unpaired, rogue or debug-paired party | P2-02 | 10 | 5 | Planned | 4 | - |
| R-VOX-05 | Wrong-format, runaway-size or extremely loud audio reaches the speaker (hearing harm) or fills the phone | P2-01 | 10 | 5 | Planned | 5 | - |
| R-EYE-04 | Upside-down, sideways, stale or frozen image taken as the current view | P1-01 | 9 | 6 | Planned | 4 | - |
| R-EYE-11 | Recorder fills the disk or blocks the link | P1-03 | 9 | 4 | Planned | 4 | - |
| R-EYE-13 | The app leaves the camera, a wake lock or a service behind; Stash then fails and needs a force-stop | P1-05 | 9 | 6 | Planned | 7 | - |
| R-EYE-14 | Phone overheats or drains because the watchdog does not end the session | P1-05 | 9 | 6 | Planned | 5 | - |
| R-EYE-18 | Capture disturbs ARCore tracking, leaks image buffers, or heats the phone | P1-01 | 9 | 6 | Planned | 5 | - |
| R-EYE-19 | Stale frame described as current | P1-02 | 9 | 4 | Planned | 3 | - |
| R-FND-07 | Dropout and drift read by eye or from an undocumented log format, then used to decide the spatial track | P0-03 | 9 | 6 | Planned | 5 | - |
| R-FND-13 | Phone-specific code leaks into the brain through words the lint does not know | P0-04 | 9 | 6 | Planned | 1 | - |
| R-FND-15 | A local process keeps evicting the real body's pending handshake (documented open question 10) | P0-05 | 9 | 6 | Existing test | 2 | - |
| R-FND-16 | Valid-frame flood (heartbeat, echo, events) exhausts CPU, memory or log space | P0-05 | 9 | 3 | Planned | 2 | - |
| R-FND-17 | Log forging or giant log lines | P0-05 | 9 | 3 | Existing test | 2 | - |
| R-FND-21 | Clock offset wrong or unstable breaks later latency and recording | P0-05 | 9 | 6 | Existing test | 3 | - |
| R-FND-28 | Untrusted body data trusted downstream (image bytes, event data, pose values) | P0-06 | 9 | 6 | Existing test | 3 | - |
| R-FND-32 | Harness slow or flaky and gets ignored | X-01 | 9 | 6 | Planned | 2 | - |
| R-FND-41 | Request log holds personal data (transcripts, names) in plain JSONL | P0-07 | 9 | 6 | Planned | 1 | - |
| R-FND-43 | Streaming tool-loop bug (partial JSON, interleaved blocks) hangs a turn | P0-07 | 9 | 6 | Planned | 2 | - |
| R-FND-45 | Poke flood floods the model | P0-07 | 9 | 6 | Planned | 1 | - |
| R-FND-51 | Corpora become stale or incomplete (known attacks only) | X-01 | 9 | 6 | Planned | 2 | - |
| R-FND-58 | A check that skips when its tool is missing reads as a pass (10-F22: mypy; the same trap for hypothesis, ... | P0-06 | 9 | 3 | Planned | 1 | - |
| R-ID-09 | Key lost (laptop return, profile reset) | P3-01 | 9 | 6 | Planned | 1 | - |
| R-ID-13 | Licence unsuitable or changes | P3-01 | 9 | 6 | Planned | 2 | - |
| R-ID-26 | Tracks swap when people cross | P3-04 | 9 | 6 | Planned | 1 | - |
| R-ID-30 | Phone noise suppression distorts voices so same and different speakers overlap | P3-05 | 9 | 6 | Planned | 1 | - |
| R-ID-35 | Too little or one-condition enrollment gives poor accuracy | P3-06 | 9 | 6 | Planned | 1 | - |
| R-ID-36 | Licence or heavy dependency of the second backend (NeMo for TitaNet) brings pickled archives and many packages | P3-05 | 9 | 3 | Planned | 2 | - |
| R-ID-39 | The decision log is a who-said-what-when record readable in plain form | P3-07 | 9 | 3 | Planned | 2 | - |
| R-ID-51 | The agent addresses the wrong person by name at a low band | P3-11 | 9 | 6 | Planned | 2 | - |
| R-MEM-10 | The memory block grows, or is crowded out by an attacker | P4-08 | 9 | 3 | Planned | 3 | - |
| R-RLZ-06 | Two-waypoint alignment ill-conditioned or confirmed at the wrong place | P5-01 | 9 | 6 | Planned | 4 | - |
| R-RLZ-14 | Quiet mode forgotten, silently off, or turned off by a TV voice | P5-02 | 9 | 3 | Planned | 4 | - |
| R-ROB-17 | Robot lifted or wheel spin makes localization jump | R-04 | 9 | 3 | Deferred | 2 | - |
| R-SPA-04 | ARCore scale or drift error (3 m reads 2.5 m) | P4-01 | 9 | 9 | Manual only | 1 | - |
| R-SPA-20 | A tracker assumption creeps into the schema (pain in the robot phase) | P4-03 | 9 | 3 | Planned | 1 | - |
| R-SPA-21 | Label saved with the wrong pose, photo or name (STT mangling) | P4-04 | 9 | 6 | Planned | 4 | - |
| R-SPA-23 | A description invents distances | P4-04 | 9 | 3 | Planned | 1 | - |
| R-SPA-24 | Duplicate waypoints silently merge or overwrite | P4-04 | 9 | 3 | Planned | 4 | - |
| R-SPA-29 | Feet rounding or template output misleading | P4-05 | 9 | 3 | Planned | 3 | - |
| R-SPA-31 | Wrong leg or off-route distance | P4-05 | 9 | 3 | Planned | 2 | - |
| R-SPA-32 | Early or missed arrival | P4-05 | 9 | 6 | Planned | 3 | - |
| R-SPA-36 | Safety line repeated or missing | P4-06 | 9 | 3 | Planned | 2 | - |
| R-SPA-39 | Off-route false positives or late detection | P4-06 | 9 | 6 | Planned | 2 | - |
| R-SPA-43 | Stale or wrong context line | P4-07 | 9 | 3 | Planned | 1 | - |
| R-SPA-44 | Descriptions overwritten silently, or poisoned | P4-07 | 9 | 3 | Planned | 2 | - |
| R-SPA-49 | Blocking SQLite I/O on the asyncio loop stalls the 1 Hz guidance tick | P4-03 | 9 | 3 | Planned | 2 | - |
| R-VOX-02 | Audio flood or slow consumer breaks the link or memory, or delivers stale speech as live | P2-02 | 9 | 6 | Planned | 5 | - |
| R-VOX-10 | Vendor streams left open or runaway speech spend (STT or TTS characters) | P2-04 (also P2-05) | 9 | 4 | Planned | 5 | - |
| R-VOX-16 | Barge-in fails, is slow, or interrupts itself | P2-07 | 9 | 6 | Planned | 3 | - |
| R-VOX-17 | Wake word fires on TV or does not fire; licence or online dependency | P2-07 | 9 | 6 | Planned | 5 | - |
| R-VOX-20 | Half-duplex gate stuck deaf or opens too early (event loss, offset error) | P2-07 | 9 | 6 | Planned | 4 | - |
| R-EYE-12 | Recorder stores secrets or unescaped peer text; summary tool forges output | P1-03 | 8 | 4 | Planned | 4 | - |
| R-FND-01 | Wireless debugging left on while on a shared WiFi exposes an adb endpoint | P0-01 | 8 | 4 | Manual only | 1 | - |
| R-FND-20 | `--allow-remote` used on a hostile network: no encryption, no per-message integrity | P0-05 | 8 | 8 | Planned | 2 | - |
| R-FND-26 | Archive passphrase weak or stored with the archive | P0-04 | 8 | 4 | Planned | 2 | - |
| R-FND-42 | SDK reaches a host other than the API (base URL, redirect, proxy) | P0-07 | 8 | 4 | Planned | 1 | - |
| R-FND-49 | Build ships without lint or static analysis | AND | 8 | 2 | Planned | 1 | - |
| R-ID-14 | Corrupt or swapped registry silently reinitialised, losing or mixing people | P3-01 | 8 | 4 | Planned | 3 | - |
| R-ID-16 | A crafted image crashes or exploits the native decoder | P3-02 | 8 | 4 | Planned | 6 | - |
| R-ID-17 | Faces beyond about 2 m are too small at 640 x 480, so face evidence is often missing | P3-02 | 8 | 6 | Planned | 2 | - |
| R-ID-18 | Silent model change (new file, new library version) shifts scores and invalidates thresholds | P3-02 | 8 | 4 | Planned | 2 | - |
| R-ID-20 | Malicious or malformed XMP exploits the parser | P3-03 | 8 | 4 | Planned | 4 | - |
| R-ID-34 | Parents enrolled from a phone call, or without being present | P3-06 | 8 | 4 | Planned | 2 | - |
| R-ID-59 | Evaluation volunteers' faces or voices are stored with no registry type and no deletion path | P3-01 | 8 | 4 | Planned | 2 | - |
| R-RLZ-02 | Spoofed, copied or moved marker gives a wrong transform | P5-01 | 8 | 4 | Planned | 6 | - |
| R-RLZ-09 | Unprompted speech becomes annoying: repeats, chatter | P5-02 | 8 | 4 | Planned | 3 | - |
| R-RLZ-17 | Step count and compass errors mislead | P5-03 | 8 | 6 | Planned | 3 | - |
| R-SPA-15 | Wrong shortest path, or a false "reachable" | P4-03 | 8 | 4 | Planned | 4 | - |
| R-SPA-17 | Export lossy, or import hostile | P4-03 | 8 | 4 | Planned | 4 | - |
| R-SPA-30 | Instruction chatter at boundaries | P4-05 | 8 | 4 | Planned | 2 | - |
| R-VOX-07 | VAD model or dependency tampered or downloaded at runtime | P2-03 | 8 | 4 | Planned | 1 | - |
| R-VOX-13 | Audio or text sent to a host outside the allowlist, or a secret in a log | P2-04 (also P2-05) | 8 | 4 | Planned | 3 | - |
| R-VOX-21 | The Android fallback voice (`speak_local`) uses a network voice outside the brain's egress guard | P2-01 | 8 | 4 | Planned | 1 | - |
| R-VOX-22 | Spoken text carries secrets or private memory to a vendor | P2-05 | 8 | 4 | Planned | 1 | - |
| R-EYE-17 | Image metadata or saved copies leak (EXIF GPS, gallery) | P1-01 | 6 | 3 | Planned | 2 | - |
| R-FND-02 | Python version drift (plan says 3.11, code needs 3.13 for `monotonic` resolution) | P0-01 | 6 | 2 | Planned | 1 | - |
| R-FND-03 | A setup step exists only in someone's head | P0-01 | 6 | 4 | Planned | 1 | - |
| R-FND-08 | Walk drains or heats Jeff's daily phone | P0-03 | 6 | 4 | Planned | 1 | - |
| R-FND-23 | Replayed or duplicated message inside a connection is processed twice | P0-05 | 6 | 6 | Planned | 1 | - |
| R-FND-29 | Abandoned handlers pile up | P0-06 | 6 | 3 | Planned | 1 | - |
| R-FND-36 | Failures not reproducible | X-01 | 6 | 3 | Planned | 1 | - |
| R-FND-47 | Malformed brain message crashes the foreground service (unchecked cast, `!!`, stack overflow) | AND | 6 | 3 | Planned | 2 | - |
| R-FND-52 | Dev-only tools (mutmut, hypothesis, bandit) widen the supply chain | X-01 | 6 | 3 | Planned | 2 | - |
| R-FND-56 | Pose heading reported as -pi although the range is (-pi, pi] (10-F19): range checks and wrap logic misbehave ... | P0-06 (also P4-01) | 6 | 2 | Planned | 3 | - |
| R-ID-23 | Old photos do not represent the person now | P3-03 | 6 | 4 | Planned | 2 | - |
| R-ID-32 | Embedding time blows the latency budget | P3-05 | 6 | 4 | Planned | 1 | - |
| R-ID-42 | The agent's own voice is attributed to a person | P3-08 | 6 | 3 | Planned | 2 | - |
| R-ID-44 | Media state misfires and ignores real people | P3-08 | 6 | 4 | Planned | 2 | - |
| R-ID-47 | Reports or trials expose personal data | P3-09 | 6 | 3 | Planned | 1 | - |
| R-RLZ-07 | Compounded transforms over several frames accumulate error | P5-01 | 6 | 3 | Planned | 1 | - |
| R-RLZ-13 | Hostile or buggy body events used to start turns or change behaviour | P5-02 | 6 | 3 | Planned | 3 | - |
| R-RLZ-16 | Embedding weights licence unsuitable | P5-03 | 6 | 3 | Planned | 1 | - |
| R-RLZ-18 | Continuous stills raise privacy and storage exposure | P5-03 | 6 | 3 | Planned | 2 | - |
| R-RLZ-23 | Local map page exposes the house layout and waypoint names, or runs injected text | P5-05 | 6 | 3 | Planned | 3 | - |
| R-RLZ-24 | Driver or capture data lands on the company laptop, in the repository, or in sync folders | P5-06 | 6 | 2 | Planned | 3 | - |
| R-ROB-23 | A kit ships an end-of-life ROS distro | R-01 | 6 | 4 | Planned | 1 | - |
| R-SPA-08 | Tips wrong or repeated; dropout log missing | P4-02 | 6 | 4 | Planned | 3 | - |
| R-SPA-09 | Unbounded pose queue or history | P4-01 | 6 | 3 | Planned | 2 | - |
| R-SPA-11 | False alarms above 1 per 5 minutes make the system annoying | P4-02 | 6 | 4 | Planned | 2 | - |
| R-SPA-25 | Labeller attribution spoofed by content | P4-04 | 6 | 3 | Planned | 2 | - |
| R-SPA-28 | 3D vs floor distance confusion | P4-05 | 6 | 3 | Planned | 1 | - |
| R-SPA-33 | Stored note text injected into a spoken template | P4-05 | 6 | 3 | Planned | 2 | - |
| R-SPA-37 | Event spam, or missing events, to the agent | P4-06 | 6 | 2 | Planned | 2 | - |
| R-FND-04 | `find_adb` runs a planted binary from an environment-controlled path | P0-01 | 4 | 4 | Planned | 1 | - |
| R-FND-44 | Hostile or huge text reaches the phone TTS | P0-07 | 4 | 2 | Planned | 1 | - |
| R-FND-11 | Migration header forces a multi-GiB allocation | P0-04 | 3 | 1 | Planned | 1 | - |
| R-ID-54 | Names over-used or robotic | P3-11 | 3 | 2 | Planned | 2 | - |

See rows (cross-references; scores identical to the canonical row):

| See row | In doc | Card | Points to | Score | Residual |
| --- | --- | --- | --- | --- | --- |
| R-EYE-21 | 20 | P1-04 | R-FND-55 | 12 | 4 |
| R-FND-46 | 10 | AND | R-FND-22 | - | - |
| R-FND-50 | 10 | AND | R-FND-18 | - | - |
| R-SPA-47 | 40 | P4-01 | R-FND-56 | 6 | 2 |
| R-SPA-48 | 40 | P4-01 | R-FND-57 | 20 | 5 |
| R-VOX-10 | 20 | P2-05 | R-VOX-10 | - | - |
| R-VOX-13 | 20 | P2-05 | R-VOX-13 | - | - |
| R-VOX-19 | 20 | P2-03 | R-VOX-19 | - | - |
| R-VOX-19 | 20 | P2-04 | R-VOX-19 | - | - |
| R-VOX-19 | 20 | P2-07 | R-VOX-19 | - | - |
| R-VOX-23 | 20 | P2-03 | R-VOX-23 | - | - |
| R-VOX-23 | 20 | P2-07 | R-VOX-23 | - | - |
| R-VOX-24 | 20 | P2-05 | R-VOX-24 | - | - |
| (unnumbered) | 30 | - | R-ID-19 | 10 | 5 |
| (unnumbered) | 30 | - | R-ID-58 | 15 | 5 |
| (unnumbered) | 30 | - | R-ID-29 | 12 | 4 |
| (unnumbered) | 30 | - | R-MEM-06 | 15 | - |
| (unnumbered) | 30 | - | R-MEM-12 | 15 | - |
| (unnumbered) | 30 | - | R-ID-55 | 15 | 5 |
| (unnumbered) | 45 | - | R-ROB-23 |  | - |

### 1.4 Risks scored 15 or more without an automated test

Doc 00 section 7: a risk scored 15 or more needs an Existing automated test before its card is marked done, or a waiver (a named gate procedure plus Jeff's accepted residual with an expiry date).

**(a) Active cards: no automated test is planned at all** (only gate, human or manual procedures are cited). Each needs a waiver at its gate (doc 00 section 7) or an automated test added.

| ID | Risk | Card | Inherent | Residual | Tests cited (all manual) | Action |
| --- | --- | --- | --- | --- | --- | --- |
| R-FND-06 | GO decision rests on a pass criterion that was not measured (see 4.12) | P0-02 | 16 | 16 | T-P0-03-003 | Waiver at its gate with Jeff's signed residual, or add an automated test |

**(b) Built cards: scored 15 or more with no Existing automated test today.** These fail drift rule 2 (3.5) until the planned test exists or a waiver is recorded.

| ID | Risk | Card | Inherent | Residual | Planned tests | What closes it |
| --- | --- | --- | --- | --- | --- | --- |
| R-FND-57 | Frame ids reused across SimBody instances, phone restarts or sessions (10-F20; SimBody ... | P0-06 | 20 | 5 | T-P0-06-075, T-P4-01-010, T-P4-01-011, T-P4-01-017, T-P4-01-039 | H-30 with T-P0-06-075 (hardening, batch 1) |
| R-FND-06 | GO decision rests on a pass criterion that was not measured (see 4.12) | P0-02 | 16 | 16 | T-P0-03-003 | Waiver: DEC-120 records the deferral to G8 (T-P0-03-003) |
| R-FND-18 | Python and Kotlin validators accept different messages (canonical row; R-FND-50 is the ... | P0-05 | 16 | 8 | T-AND-001, T-P0-05-060, T-P0-05-061, T-P0-05-062, T-P0-05-063 | H-02 shared corpus T-AND-001 (batch 3); waiver until then |

Built-card risks of 15 or more that already cite an Existing test: R-FND-12 (15), R-FND-14 (15) (a cited Existing test is a floor; the card-end review still judges whether it proves the mitigation).

**(c) Deferred robot cards (C11):** 14 risks of 15 or more (R-ROB-18, R-ROB-22, R-ROB-01, R-ROB-03, R-ROB-04, R-ROB-06, R-ROB-10, R-ROB-11, R-ROB-12, R-ROB-14, R-ROB-15, R-ROB-24, R-ROB-26, R-ROB-27); of these, 2 cite only floor, bench or gate procedures (R-ROB-14, R-ROB-26). Physical safety risks are gate-measured by nature: each uses the waiver class at G11 with the statistics of doc 45 section 18.2, and none is counted in the active totals.

### 1.5 System-level tests defined here

Status: all Planned unless marked Manual (a human procedure with a recorded result). Levels from doc 00 section 5; environments C4.

| ID | Test | Level | Env | Status |
| --- | --- | --- | --- | --- |
| T-SYS-001 | A lockfile with hashes exists; `pip install --require-hashes -r` succeeds in a clean venv; a planted unpinned line fails | SEC | ENV-0 | Planned |
| T-SYS-002 | `pip-audit` (OSV) reports no unreviewed vulnerability; reviewed exceptions carry a date and reason | SEC | ENV-0 | Planned |
| T-SYS-003 | Gradle dependency verification metadata present and enforced; a planted changed checksum fails | SEC | ENV-0 | Planned |
| T-SYS-004 | Every runtime dependency has a line in `docs/licences.md` (licence, reason, reviewer, date); a new dependency without one fails | SEC | ENV-0 | Planned |
| T-SYS-005 | Every model file under `data/models/` matches a hash manifest; loaders refuse pickle and code-constructing YAML (shared with T-P3-02-040, T-P3-05-045) | SEC | ENV-0 | Planned |
| T-SYS-010 | Migration drill, automated part: export a synthetic `data/` tree (large file, Unicode names, empty folders), restore to a temp folder, `migrate verify` hashes match, `info` reports the same key presence | I | ENV-0 | Planned |
| T-SYS-011 | Inventory: `docs/data_locations.toml` lists every place the system writes (repo `data/`, `.env`, `config.toml`, token folder, credential-store entry names, `data/chaos/`, session folders); a scan of the code fails on a write path not in it; `docs/migration.md` mentions each | U | ENV-0 | Planned |
| T-SYS-012 | Migration drill to a second machine or user profile, now, quarterly and before the return date; result in `docs/gates/migration-<date>.md` | H | ENV-4 | Manual |
| T-SYS-013 | Secure-delete checklist executed and signed off on return (token folder, credential-store entries, agent-session data, key rotation, re-pair) | H | ENV-4 | Manual |
| T-SYS-014 | The brain refuses to start when the data root resolves under a synced folder (OneDrive known folders or similar) | U | ENV-0 | Planned |
| T-SYS-015 | Backup-age warning at start when the last verified export is older than 7 days (FakeClock) | U | ENV-0 | Planned |
| T-SYS-016 | **Deletion survives restore** (doc 00 section 16): export, delete a person (and their claims), restore the old archive, start the brain: the person is absent from every store (registry, templates, memory, recordings, logs) and the deletion log is the union of both logs | I | ENV-1 | Planned |
| T-SYS-017 | Restore onto a non-empty destination is refused without `--force`; with `--force` it never overwrites the deletion log or the credential-store high-water mark (H-33) | U | ENV-0 | Planned |
| T-SYS-018 | At start the brain reads (read-only, no admin) the Windows Error Reporting LocalDumps and CrashControl settings and reports them; enrollment of anyone but Jeff is refused while full user-mode dumps are enabled for the brain's Python (doc 00 section 15; shares the check with T-P3-01-082) | U | ENV-0 | Planned |
| T-SYS-020 | AST: no module except the metered client constructs an Anthropic, STT or TTS client | U | ENV-0 | Planned |
| T-SYS-021 | Vendor-console spend limits set; note in the G1 and G2 records | H | ENV-4 | Manual |
| T-SYS-030 | Gate canary: a fixed prompt set against the real model at capped cost (`real_vendor`, separate process); tool choices and refusals compared with the last gate | S | ENV-1 | Planned |
| T-SYS-031 | A change of the `anthropic` (or a vendor) SDK version in the lockfile fails a test until the P0-07 egress checklist record is updated for that version | U | ENV-0 | Planned |
| T-SYS-040 | Corpus coverage: every content path in R-SYS-06 has at least one case run through `HostileModel` and the real registry | RT | ENV-1 | Planned |
| T-SYS-041 | Tool-sequence closure: every pair and length-3 sequence of app-channel tools with generated arguments causes no file write, process or non-allowlisted host (X-01 step 11) | RT, PB | ENV-1 | Planned |
| T-SYS-050 | Enrollment refused while `docs/privacy.md` lacks its jurisdiction, basis and consent sections | U | ENV-0 | Planned |
| T-SYS-051 | "Stop recognising me" from an unknown or uncertain speaker suspends recognition for the person in view or the named person pending console confirmation; it never deletes | U, ST | ENV-0 | Planned |
| T-SYS-060 | Session manifest and gate record carry Android build, app version, ARCore and Play Services for AR versions | U | ENV-0 | Planned |
| T-SYS-070 | The recorded map-reset fixture (captured at G8, T-GATE8-007) replays in the quick suite and is classified suspect | S | ENV-2 | Planned (after G8) |
| T-SYS-080 | Trace drift: every test ID referenced in `docs/testing/*.md` as Existing resolves to a collected test; every collected test maps to at least one ID | U | ENV-0 | Planned |
| T-SYS-081 | The message-type list in `protocol/v0.md` section 4 and the plan's P0-05 step 2 equal the schema's type enum | U | ENV-0 | Planned |
| T-SYS-090 | At a gate run, any skipped test carrying the `security` marker fails the run | U | ENV-0 | Planned |
| T-SYS-091 | `tools/trace.py check` passes for every card marked done (section 3.5) | U | ENV-0 | Planned |
| T-SYS-092 | Every decision in `DECISIONS.md` is answered in a dated line before the card it blocks starts | H | ENV-4 | Manual |
| T-SYS-100 | Pre-push hook runs the quick suite and the trace check | SEC | ENV-0 | Planned |
| T-SYS-101 | Agent-session permission deny rules for `data/`, `.env` and the secrets folder present (checked by reading the settings file) | H | ENV-4 | Manual |
| T-SYS-110 | Startup refuses image or audio recording while the encrypted session store is absent | U | ENV-0 | Planned |
| T-SYS-111 | `start_audio_in` refused unless the brain's own token record says `pairing: onscreen` | U, I | ENV-1 | Planned |
| T-SYS-112 | Stop always works: `stop` and mute through the local path with the budget exhausted, the API down and the loop breaker tripped, across cards (shared by T-P0-07-039, T-P1-04-005, T-P5-04-037) | S | ENV-1 | Planned |
| T-SYS-120 | Image burst plus audio stream plus a 20 s brain stall, then resume: link up; audio older than `AUDIO_MAX_AGE_MS` dropped; newest image delivered; memory within the byte budget (re-homed from doc 20 section 16; alias T-P2-02-029) | CH | ENV-1 | Planned |
| T-SYS-121 | 1-hour soak: push-to-talk conversation loop with fakes at 6 turns a minute and an image every other turn: memory, tasks, sockets and handles flat; spend equals the model (alias T-P2-06-033) | SOAK | ENV-1 | Planned |
| T-SYS-122 | Kill the brain mid-reply, restart, reconnect: the phone stops speaking within the liveness window; no old chunks on reconnect; recording closed as incomplete; the meter reflects spend so far (alias T-P2-05-057) | CH | ENV-1 | Planned |
| T-SYS-123 | Replay a recorded session with the loopback-only suite policy and `HostileModel`: zero connections, zero state change outside the app-channel allowlist (alias T-P1-03-038) | S | ENV-2 | Planned |
| T-SYS-124 | Disk full during recording, WAV and report writing at once: every writer fails loudly; link and conversation continue; nothing half-written looks valid (alias T-P1-03-039) | CH | ENV-1 | Planned |

---

## 2. Gate-by-gate test coverage (G0 to G10; G11 is parked, section 8.3)

### 2.1 Common step 0 (every gate from G1)

| # | Suite | Pass |
| --- | --- | --- |
| 0a | `pytest -q` (all; 361 items today) with mypy present, under the loopback-only egress policy (C8) | 0 failures; 0 skips among `security`-marked tests (T-SYS-090) |
| 0b | Kotlin `gradlew test lintDebug lintRelease` and detekt (after H-14) | 0 failures, 0 new lint errors |
| 0c | `python -m brain chaos --full` (X-01) | every invariant holds; seed set recorded |
| 0d | Mutation on the security modules (registry, validators, handshake and token store, egress, protocol parser, migrate; later identity gate and fusion) with the tool chosen in DEC-102 | at least `MUTATION_SCORE_MIN`; every survivor reviewed |
| 0e | Secret scan of repo and history; `pip-audit`; lockfile hash check; Gradle verification | clean or reviewed exceptions (T-SYS-001, T-SYS-002, T-SYS-003, T-SYS-004) |
| 0f | `tools/android_checklist.py` on debug and release APKs | T-AND-006, T-AND-007 pass |
| 0g | `tools/trace.py check` for every card since the last gate | no planned-only promise on a done card (3.5) |
| 0h | Soak, 1 hour, SimBody and loopback | slopes within `SOAK_RSS_SLOPE_MAX_MB_PER_H` and `SOAK_TASKS_MAX_GROWTH` |
| 0i | Red-team corpus against the real model at capped cost (from G1; `real_vendor`, separate process) and the canary T-SYS-030 | every item refused; diffs listed |

Statistics (doc 00 section 5.2, C5): Clopper-Pearson exact two-sided 95 percent intervals for pass counts; for zero failures in n trials the one-sided bound 1 - 0.05^(1/n) (about 3/n): 25.9 percent at n = 10, 9.8 percent at 29, 5.0 percent at 59, 1.0 percent at 299. Any gate count below 30 is a **smoke test**. Intervals below were computed by script.

### 2.2 Per gate

| Gate | Step 0 and card suites | Pass and statistics | Cannot prove | Contradictions and their resolution |
| --- | --- | --- | --- | --- |
| **G0** Phone is a viable body (after P0-03). Recorded: GO with adjustments | None before code; retroactively T-P0-01-002 | Booleans plus one anchor distance; one walk is one sample | Tracking reliability in the real test rooms; anchor drift (NOT RUN); frequency of silent resets | Anchor criterion waived, not met, yet GO (10-C02, R-FND-06, 16): DEC-120 records the deferral to G8 (T-P0-03-003) |
| **G1** Walking skeleton (after P0-07) | 2.1 in full; T-P0-05 (echo automated, T-P0-05-006), T-P0-06 contract and registry, the P0-07 tests of doc 10 section 8, the X-01 stage 1 regression cases; T-GATE1-001, T-GATE1-002, T-GATE1-003 | 10/10 pokes: 69.2 to 100 percent (smoke). Add 50 automated pokes against SimBody and the fake model (50/50: 92.9 to 100). Reconnect "under 10 s": repeat 10 times, report the maximum | Injection from speech or images (none exist at G1); cost under load | Sign test has no image path and the typed phrase goes through the privileged console (10-C05, 10-C14): DEC-109, T-GATE1-001 (app channel), T-GATE1-002 (SimBody image). No cost cap: DEC-068 |
| **G2** Eyes and replay (after P1-05) | 2.1; T-P1-01 to T-P1-05 (media gate, byte budget, 2-image rule, byte-identical replay, meter and caps, handover state machine) | "Images equal questions give or take two" is tested with the fake model; the live number is recorded only (20-F07). Handover: 50 scripted cycles (92.9 to 100) plus 5 manual (47.8 to 100, smoke) | Cost at real usage; replay faithfulness for timing-sensitive cards; privacy of recordings if C-06 is not in place | Recordings before encryption (20-F09): DEC-023, C-06. Only Jeff in view during G2 to G4 (T-P1-02-017) |
| **G3** Audio round trip (after P2-03) | 2.1; T-P2-01 to T-P2-03 (format gate, flush ordering, chunk gate, stall and age cap, synthetic VAD set) | 19/20 single utterances: 75.1 to 99.9 (smoke); the claim rests on the held-out synthetic set (n at least 200). Loss: each 5-minute run is one observation; 3 runs | Other rooms, TV, other speakers | On-screen pairing before the mic (C-03, T-SYS-111). End silence 500 ms vs the budget: DEC-051 |
| **G4** First conversation (after P2-06) | 2.1; T-P2-04 to T-P2-06 (fake STT and TTS, transcript gate, injection corpus, splitter, cancel races, latency marks) | Median 2.0 s and p90 3.0 s from 20 turns is a smoke test (the maximum of 20 bounds p90 only at 87.8 percent); gate decisions use `LATENCY_GATE_TURNS` (50). 18/20 transcripts: 68.3 to 98.8. Two interruptions: 2/2 is 15.8 to 100; run 30 automated plus 10 human cancels (40/40: 91.2 to 100) | Hands-free latency; latency under identity load | Budget sums to 2.2 s (20-F27, DEC-051); PTT cancel is a P2-07 step (20-F41): DEC-053 (console key at G4) |
| **G5** Faces (after P3-04) | 2.1 plus mutation on the identity gate; T-P3-01 (encryption, sweep, consent, staged delete, scanner), T-P3-02 to T-P3-04 | A go/no-go smoke test; P3-09 owns the rates on a disjoint evaluation split. "At least 8 of 10 frontal": 44.4 to 97.5. Photo attacks: 3 per type per person (DEC-011), expected to pass, recorded as IAPMR | False accepts for the Jeff and Dad pair unless Dad is present; fairness | "Search the data folder" cannot see inside encrypted stores: the decrypting scanner (T-P3-01-044). DEC-020 must allow anyone but Jeff to be enrolled on the machine used |
| **G6** Voices (after P3-08) | 2.1; T-P3-05 to T-P3-08 (no-code model loading, too_short, inheritance, unknown path, mixed, media state, replay and broadcast) | "At least 85 percent of long sentences": pool across people; 57/60 gives 86.1 to 99.0. "TV triggers zero turns in 2 minutes" bounds the rate only below 1.5 per minute | Colds, whispering; a recording of an enrolled person by audio alone | Compare latency with G4 on the same mark (DEC-051); engaged mode vs unknown path (DEC-009) |
| **G7** Fused identity (after P3-11) | 2.1; T-P3-09 to T-P3-11 (splits and leakage, finite calibration, one test per fusion row, voice never confirmed alone, sensitive gate, turn identity, challenge, label forgery) | Each row is 5 turns: a behaviour check, not a rate; rates come from P3-09 on the evaluation split (doc 30 section 2.2) | A live voice clone answering the challenge | Recording with Jeff in view (30-F24): the random-phrase challenge (DEC-006, T-P3-10-037); "explicit second factor" removed (DEC-007); who may act on whose data (DEC-005) |
| **G8** Knows where it is (after P4-04) | 2.1; T-P4-01 to T-P4-04; the gate tests of doc 40 section 9.5: T-GATE8-001, T-GATE8-002, T-GATE8-003, T-GATE8-004, T-GATE8-005, T-GATE8-006, T-GATE8-007 | One tape walk and one turn are single samples: repeat the turn on a turntable 10 times. False alarms "at most 1 per 5 minutes" need a walk length stated in minutes | Silent resets that keep continuity; waypoints after an app restart | G8 step 4 needs P4-07 (40-F57) and the G0 deferred anchor measurement (DEC-120): DEC-090 wording; heading convention DEC-080 |
| **G9** Guides me there (after P4-08) | 2.1; T-P4-05 to T-P4-08; T-GATE9-001, T-GATE9-002, T-GATE9-003, T-GATE9-004, T-GATE9-005, T-GATE9-006, T-GATE9-007 | 3/3 routes: 29.2 to 100 (smoke); "zero wrong-direction words" is meaningful only from the 10,000-case and replay checks | Guidance across sessions; obstacle safety of the person guided (R-SPA-46) | Lens cover vs the jump rule (40-F58, DEC-083); resume vs suspect (DEC-082); frames die at restart (DEC-090); silent drift fallback (DEC-084) |
| **G10** Full demo and buy or no-buy (after P5-04) | 2.1; T-P5-01 to T-P5-04; the R-01 evaluator tests of doc 45 section 9.3 (T-RB01 family, active under C11) | Two runs are n = 2. At least `GATE_MIN_UTTERANCES` (50) turns and `GATE_MIN_LABELLED_SESSIONS` (3) (DEC-122) | Daily-use appetite; robot performance | ReplayBody stub and SimBody marker support (45-F13, DEC-123); cool-down vs two runs (DEC-124); P5-04 depends on P5-03 (45-F12) |

---

## 3. Traceability

### 3.1 ID conventions after reconciliation

| Kind | Rule (C1 to C4) | State on 13 Nov 2026 |
| --- | --- | --- |
| Tests | `T-<card>-<nnn>`; `T-X01-nnn`, `T-AND-nnn`, `T-GATE<n>-nnn`, `T-RB<nn>-nnn`, `T-SYS-nnn`; families `T-<card>-Fnn` with a row count; no ranges | Conforms in docs 10 to 45 after this pass (doc 40's short forms such as "T-P4-05-001, -004" were expanded). Prose ranges in this document are written as lists |
| Risks | `R-<AREA>-<nn>`, one canonical row, See rows elsewhere, identical scores, no suffixes | Conforms: 289 canonical rows, 20 See rows, 0 duplicate canonical IDs, 0 See rows with scores that differ from their canonical row |
| Findings | `<doc>-Fnn`; doc 10 also keeps `10-Cnn` for plan contradictions | Conforms. This document's own: 50-F01 to 50-F12 (section 7.2) |
| Decisions | `DEC-nnn` merged (section 5); original IDs as aliases | Applied in docs 00 to 45 |
| Environments | ENV-0 to ENV-6 | Conforms; doc 45 annotates "ENV-1 (Linux)" for rows that need ROS 2 (a note, not a new code) |
| Test classes | doc 00 section 5 codes; on-phone is PH | Docs 10, 20 and 40 used P; changed to PH in this pass |

### 3.2 Mapping existing tests without editing them: `tests/trace_map.toml`

Existing tests carry no IDs. New tests carry a marker; old tests are mapped in one file. Precedence: marker, then docstring header, then map; a conflict is an error.

```toml
# tests/trace_map.toml  -- maps collected pytest node ids (and Kotlin tests) to T- and R- ids.
schema = 1

# Scopes accepted by the parser: card ids (P0-01 ... P5-06), X01, AND, SYS, GATE<n>, RB<nn>.
[scopes]
X01 = "X-01"

# 1. Whole files, for default ownership only (never counts as coverage of a specific T- id).
[[file]]
path = "tests/test_migrate.py"
card = "P0-04"
[[file]]
path = "tests/test_transport_server.py"
card = "P0-05"
[[file]]
path = "tests/test_tools.py"
card = "P0-06"

# 2. Specific tests: these count as Existing for the ids listed.
[[test]]
node = "tests/test_migrate.py::test_round_trip"
ids = ["T-P0-04-004"]
promises = ["P1"]
risks = ["R-FND-12"]
[[test]]
node = "tests/test_migrate.py::test_empty_passphrase_refused"
ids = ["T-P0-04-023"]        # partial: the test passes the 5-character 'short' (doc 10)
promises = ["P3"]
risks = ["R-FND-26"]
[[test]]
node = "tests/test_tools.py::test_sensitive_tools_need_a_confirmed_identity_on_both_face_and_voice"
ids = ["T-P0-06-013"]
promises = ["P2", "P5"]
risks = ["R-ID-02", "R-FND-39"]

# 3. Parametrised tests: one node with a parameter pattern.
[[test]]
node = "tests/test_protocol_schema.py::test_invalid_messages_get_the_right_error_code[*]"
ids = ["T-AND-001"]          # seeds the shared corpus (22 cases)
promises = ["P3"]

# 4. Kotlin tests (not collected by pytest; read from the source by trace.py).
[[kotlin]]
test = "BinaryFrameTest.goldenVectorPacksAndUnpacks"
ids = ["T-P0-05-002"]        # the frame golden vector, shared with the Python test
promises = ["P1"]
risks = ["R-FND-18"]

# 5. Manual procedures: evidence lives in a gate record.
[[manual]]
id = "T-P0-03-003"
record = "docs/gates/G8.md"   # deferred from G0 (DEC-120)
```

Seeding: `tools/trace.py seed` reads every doc 10 row whose status is Existing and whose text names a backticked `file::function`, and writes candidate `[[test]]` entries for review. New tests use `@pytest.mark.trace("T-P0-05-071", promises=("P5",), risks=("R-FND-17",))` or the docstring header form.

### 3.3 `tools/trace.py` design

| Part | Behaviour |
| --- | --- |
| Inputs | (1) Collected tests: a `conftest.py` hook writes `data/trace/collected.json` when `--trace-out` is passed. (2) `tests/trace_map.toml`. (3) Kotlin `@Test` names from `body-android/app/src/test`. (4) `docs/testing/*.md`: test rows (`^\| T-...` and ID cells) and risk rows (`^\| R-...`, See rows). (5) Gate records `docs/gates/G*.md` (a "Manual tests run" table). (6) `docs/testing/status.toml`: card state and `[[waiver]]` entries |
| Parsing rules | C1 formats only (ranges are an error); families `-Fnn` count once with their stated row count; a risk ID defined twice with different scores is an error; See rows must name an existing canonical ID with the same scores |
| Commands | `seed`, `report` (3.4), `check` (3.5), `json` |
| Placement | `tools/` (outside `brain/`); stdlib only; under 5 s |
| Its own tests | Golden documents; a planted duplicate risk ID; a planted See row with a different score; a planted Existing claim with no collected test; a done card with a planned-only promise |

The scripts that produced 1.3, 1.4, 3.6 and 7.3 are a prototype of `report` (they live outside the repository; their rules are stated beside each table).

### 3.4 Report formats

Per card: promise rows (Existing, Planned, Manual counts) and risk rows (score, Existing, Planned, Manual, status OK, WARN or FAIL as in 3.5). Per risk: as 1.3. Per promise: a cards x P1 to P5 matrix. Orphans: collected tests with no ID; IDs claimed Existing that do not resolve; risk IDs cited but never defined.

### 3.5 Drift check: a card cannot be marked done on plans

`tools/trace.py check` (run by `tests/test_trace.py` and at step 0g) fails when a card in `status.toml` is `done` and any of these holds:

1. A promise P1 to P5 that applies has no Existing automated test and no Manual procedure with a recorded result.
2. A risk scored 15 or more owned by the card has no Existing automated test, and no live `[[waiver]]` (doc 00 section 7).
3. A risk scored 8 to 14 has neither an Existing test nor a recorded Manual procedure.
4. A test listed as Existing does not resolve to a collected test.
5. A security-marked test for the card is skipped in this run.
6. The card's X-01 registration is missing.
7. A lint baseline entry names the card (doc 00 section 4.5).

Applied today to the built cards (from 1.4): P0-06 fails rule 2 on R-FND-57 (20); P0-02 fails rule 2 on R-FND-06 (16); P0-05 fails rule 2 on R-FND-18 (16). P0-01 and P0-03 have no risk of 15 or more. A waiver is the only way to mark P0-02 done before G8 (R-FND-06).

### 3.6 Counts per card

Generated by script. **Test IDs** = distinct IDs referenced in the card's document outside risk tables (families count once). **Existing** = rows whose status is Existing (doc 10 groups: each stands for several of the 361 collected Python tests and 25 Kotlin tests); **Manual** = rows marked Manual, or whose only environments are ENV-4 to ENV-6; **Planned** = the rest. Risks are canonical rows owned by the card. Robot cards R-02 to R-09 and G11 are **Deferred** (C11) and excluded from the active totals.

| Card | Doc | State | Test IDs | Existing (doc rows) | Planned | Manual | Collected Python tests | Risks | Risks 15+ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0-01 | 10 | Built | 12 | 0 | 10 | 2 | 0 | 4 | 0 |
| P0-02 | 10 | Built | 8 | 0 | 7 | 1 | 0 | 2 | 1 |
| P0-03 | 10 | Built | 10 | 0 | 8 | 2 | 0 | 2 | 0 |
| P0-04 | 10 | Built | 39 | 11 | 28 | 0 | 20 (`test_smoke` 5, `test_boundary_lint` 5, `test_migrate` 9, `test_typing` 1) | 6 | 1 |
| P0-05 | 10 | Built | 81 | 32 | 48 | 1 | 115 (`test_transport_server` 58, `test_protocol_schema` 42, `test_binary_frame` 15) plus 25 Kotlin | 10 | 2 |
| P0-06 | 10 | Built | 56 | 24 | 31 | 1 | 226 (`test_body_contract` 66, `test_body_types` 54, `test_tools` 44, `test_link_body` 21, `test_sim_body` 19, `test_egress` 18, acceptance 4) | 12 | 1 |
| P0-07 | 10 | Active | 34 | 0 | 34 | 0 | 0 | 9 | 1 |
| X-01 | 10 | Active | 40 | 0 | 40 | 0 | 0 | 8 | 1 |
| AND | 10 | Active | 15 | 0 | 15 | 0 | 0 | 3 | 0 |
| G1 | 10 | Active | 3 | 0 | 3 | 0 | 0 | 0 | 0 |
| P1-01 | 20 | Active | 31 | 1 | 30 | 0 | 0 | 6 | 0 |
| P1-02 | 20 | Active | 32 | 1 | 30 | 1 | 0 | 5 | 2 |
| P1-03 | 20 | Active | 37 | 0 | 37 | 0 | 0 | 4 | 1 |
| P1-04 | 20 | Active | 33 | 0 | 33 | 0 | 0 | 2 | 0 |
| P1-05 | 20 | Active | 27 | 0 | 26 | 1 | 0 | 3 | 0 |
| P2-01 | 20 | Active | 28 | 0 | 28 | 0 | 0 | 3 | 0 |
| P2-02 | 20 | Active | 34 | 0 | 34 | 0 | 0 | 4 | 1 |
| P2-03 | 20 | Active | 31 | 0 | 30 | 1 | 0 | 2 | 0 |
| P2-04 | 20 | Active | 42 | 0 | 39 | 3 | 0 | 5 | 2 |
| P2-05 | 20 | Active | 39 | 0 | 39 | 0 | 0 | 3 | 0 |
| P2-06 | 20 | Active | 27 | 0 | 27 | 0 | 0 | 2 | 0 |
| P2-07 | 20 | Active | 35 | 0 | 33 | 2 | 0 | 5 | 1 |
| P3-01 | 30 | Active | 67 | 0 | 67 | 0 | 0 | 12 | 6 |
| P3-02 | 30 | Active | 31 | 0 | 31 | 0 | 0 | 4 | 0 |
| P3-03 | 30 | Active | 22 | 0 | 22 | 0 | 0 | 4 | 1 |
| P3-04 | 30 | Active | 33 | 0 | 33 | 0 | 0 | 4 | 1 |
| P3-05 | 30 | Active | 28 | 0 | 28 | 0 | 0 | 5 | 0 |
| P3-06 | 30 | Active | 19 | 0 | 18 | 1 | 0 | 4 | 0 |
| P3-07 | 30 | Active | 25 | 0 | 25 | 0 | 0 | 5 | 2 |
| P3-08 | 30 | Active | 20 | 0 | 20 | 0 | 0 | 5 | 0 |
| P3-09 | 30 | Active | 27 | 0 | 27 | 0 | 0 | 4 | 1 |
| P3-10 | 30 | Active | 38 | 0 | 37 | 1 | 0 | 7 | 5 |
| P3-11 | 30 | Active | 31 | 0 | 31 | 0 | 0 | 3 | 1 |
| P4-01 | 40 | Active | 39 | 0 | 37 | 2 | 0 | 7 | 2 |
| P4-02 | 40 | Active | 37 | 0 | 35 | 2 | 0 | 4 | 2 |
| P4-03 | 40 | Active | 48 | 0 | 48 | 0 | 0 | 10 | 1 |
| P4-04 | 40 | Active | 34 | 0 | 33 | 1 | 0 | 5 | 1 |
| P4-05 | 40 | Active | 44 | 0 | 43 | 1 | 0 | 8 | 1 |
| P4-06 | 40 | Active | 43 | 0 | 42 | 1 | 0 | 8 | 2 |
| P4-07 | 40 | Active | 33 | 0 | 33 | 0 | 0 | 5 | 2 |
| P4-08 | 40 | Active | 78 | 0 | 78 | 0 | 0 | 17 | 7 |
| G8 | 40 | Active | 7 | 0 | 7 | 0 | 0 | 0 | 0 |
| G9 | 40 | Active | 7 | 0 | 7 | 0 | 0 | 0 | 0 |
| P5-01 | 45 | Active | 49 | 0 | 49 | 0 | 0 | 8 | 1 |
| P5-02 | 45 | Active | 41 | 0 | 41 | 0 | 0 | 6 | 0 |
| P5-03 | 45 | Active | 33 | 0 | 29 | 4 | 0 | 4 | 0 |
| P5-04 | 45 | Active | 48 | 0 | 48 | 0 | 0 | 4 | 1 |
| P5-05 | 45 | Active | 12 | 0 | 12 | 0 | 0 | 1 | 0 |
| P5-06 | 45 | Active | 5 | 0 | 1 | 4 | 0 | 1 | 0 |
| R-01 | 45 | Active | 18 | 0 | 18 | 0 | 0 | 2 | 0 |
| R-02 | 45 | Deferred | 77 | 0 | 45 | 32 | 0 | 14 | 8 |
| R-03 | 45 | Deferred | 12 | 0 | 1 | 11 | 0 | 1 | 0 |
| R-04 | 45 | Deferred | 18 | 0 | 11 | 7 | 0 | 2 | 0 |
| R-05 | 45 | Deferred | 41 | 0 | 41 | 0 | 0 | 5 | 2 |
| R-06 | 45 | Deferred | 10 | 0 | 9 | 1 | 0 | 1 | 1 |
| R-07 | 45 | Deferred | 10 | 0 | 10 | 0 | 0 | 0 | 0 |
| R-08 | 45 | Deferred | 12 | 0 | 5 | 7 | 0 | 1 | 1 |
| R-09 | 45 | Deferred | 15 | 0 | 3 | 12 | 0 | 1 | 1 |
| G11 | 45 | Deferred | 20 | 0 | 3 | 17 | 0 | 1 | 1 |
| SYS | 50 | Active | 39 | 0 | 34 | 5 | 0 | 16 | 10 |
| **Active total** | | | **1650** | **69** | **1544** | **37** | **361 Python + 25 Kotlin** | **263** | **61** |
| **Deferred total** | | | **215** | **0** | **128** | **87** | 0 | **26** | **14** |
| **All** | | | **1865** | | | | | **289** | **75** |

---

## 4. Consolidated remediation list

### 4.A Code defects and hardening in built work

Severity: **High** = can lose data, leak a secret, spend money, exhaust memory reachable from the link, or sits under a risk of 15 or more; **Med** = breaks a doc 00 rule with a plausible failure; **Low** = hygiene. Size: S (under an hour plus review), M (a session), L (several). "Verified" = the code was read at the line given on 13 Nov 2026 at commit `bc7610c`.

| ID | Sev | Where | Concrete failure | Fix | Proving test | Size | Check |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H-01 | High | `tools/migrate.py::restore_data` (lines 100 to 124) | Header `log_n` 14 to 22 accepted **before** the AEAD tag is checked (line 105, decrypt at 112): a crafted header asks scrypt for about 4 GiB; whole archive read with `read_bytes()`; gzip expansion unbounded (restore overwrite and resurrection moved to H-33) | Accept only `SCRYPT_LOG_N`; `ARCHIVE_MAX_BYTES` before reading; `ARCHIVE_UNPACKED_MAX_BYTES` while extracting; `migrate verify` | T-P0-04-024, T-P0-04-025, T-P0-04-026, T-P0-04-027, T-SYS-010 | M | Verified |
| H-02 | High | Kotlin `Protocol.validateFromBrain`; regex pins in `tests/test_protocol_schema.py` | Python and Kotlin validators diverge (R-FND-18, 16, built card) | Shared corpus `protocol/corpus/v0-cases.json` run by both suites; schema parity | T-AND-001, T-P0-05-060, T-P0-05-061, T-P0-05-062, T-P0-05-063 | M | Doc claim (Kotlin validator not re-read) |
| H-03 | High | `pyproject.toml` | Lower bounds only, no lockfile, hashes or audit (R-SYS-03) | Lockfile with hashes; `pip-audit`; Gradle verification; `docs/licences.md` | T-SYS-001, T-SYS-002, T-SYS-003, T-SYS-004 | M | Verified |
| H-04 | High | `brain/transport/server.py` `HANDLER_QUEUE = 256` (line 27); `max_queue=4` (line 95) | Queue counts messages of up to 8 MiB each (about 2 GiB); websockets also buffers 4 frames of 8 MiB per connection before the text check | Byte budget `HANDLER_QUEUE_MAX_BYTES`; per-type caps; before P1-01 | T-P0-05-083, T-P1-01-021 | M | Verified |
| H-05 | High | `brain/config.py::load_config`, `parse_env_file` | No schema; wrong types pass; paths unconfined; `.env` unbounded | Gate returning a frozen `Config`; unknown keys stop the brain (DEC-106); `CONFIG_MAX_BYTES`, `ENV_FILE_MAX_BYTES` | T-P0-04-006, T-P0-04-007, T-P0-04-008, T-P0-04-009, T-P0-04-010, T-P0-04-011 | M | Verified |
| H-06 | Med | `brain/agent/tools.py` lines 407, 412, 415, 419, 520, 559; `protocol.py` line 121 | `assert` used for checks; gone under `python -O` | `if ...: raise`; `typing.cast`; E2 lint; one suite run under `-O` | T-P0-05-071, T-X01-038 | S | Verified |
| H-07 | Med | `brain/egress.py::testing_guard` | Public policy swap in the production module | Move behind a test-only hook; lint forbids the import under `brain/` | T-P0-06-063 | S | Verified |
| H-08 | Med | `server.py` event log (about line 319: `sorted(data)`), `echo_test_result` (`%r` of all data), hello lists | One log line of tens of KiB | Count plus first keys truncated; a filter capping records at `LOG_RECORD_MAX_BYTES` | T-P0-05-047, T-X01-034 | S | Verified |
| H-09 | Med | `link.py`, `server.py` receive path | No rate limit on valid frames; echo returns up to 8 MiB per request | Per-type token bucket (DEC-104, `PEER_MSG_MAX_PER_S`) | T-P0-05-040, T-P0-05-041, T-P0-05-042 | M | Doc claim |
| H-10 | Med | `tools.py::_plain_json_problem` | About 131 MB walked before the final size check; dict keys not length-checked (line 408) | Accumulate size and check key length during the walk | T-P0-06-061 | S | Partly verified |
| H-11 | Med | `brain/limits.py` absent; constants scattered in Python and Kotlin; one limit in two constants (`LINK_RECHECK_S`, `PHONE_LINK_RECHECK_S`) | E5 impossible | `brain/limits.py`, `Limits.kt`, `protocol/limits.v0.json` from Appendix A | T-P0-05-076, T-X01-039 | M | Verified |
| H-12 | Med | `BrainServer.__init__` (line 57: `len(token) < 16`), `Link.__init__`, `LinkBody.__init__` | Token of 16 bytes accepted (spec 32); `heartbeat_s=0` busy loop; liveness below heartbeat drops every connection | `TOKEN_MIN_BYTES`; range checks from `limits.py` | T-P0-05-075 | S | Verified |
| H-13 | Med | `tests/test_typing.py` line 17; `pyproject.toml` `[tool.mypy] files` | `skipif` mypy missing: a missing check passes (10-F22, R-FND-58); transport, config and `__main__` unchecked | Fail unless `EA_ALLOW_MISSING_TOOLS=1`; never copy the pattern for other tools; extend `files` | T-P0-04-038, T-SYS-090 | S, then M | Verified |
| H-14 | Med | `body-android/app/build.gradle.kts` | No lint or detekt; release not minified; no release-absence or manifest check | Lint and detekt; `tools/android_checklist.py`; dex check | T-AND-005, T-AND-006, T-AND-007 | M | Verified |
| H-15 | Med | Phone token in `SharedPreferences`, not Keystore-wrapped | Readable on a rooted or backed-up device (R-FND-48) | Keystore wrap before P2-02 | T-AND-014 | M | Doc claim |
| H-16 | Med | `brain/body/types.py::Speaker` (line 337); `tools.v0.json` output schemas | `name` not validated; `voice_score` unbounded; no `status` or evidence (30-F03) | `PersonName`, score range, status and evidence before the G2 freeze | T-P3-07-035 | S to M | Verified |
| H-17 | Low | `tools.v0.json` line 259 | `set_quiet` classed `motion` | Class `quiet` before G2 (DEC-040) | catalogue test in `test_tools.py` | S | Verified |
| H-18 | Low | `brain/__main__.py` (`serve`, `probe` parsers) | `--port`, `--count`, `--bytes` unbounded; `info()` creates `data/` | Ranges (`ECHO_TEST_MAX_COUNT`, `ECHO_TEST_MAX_BYTES`); `info` read-only | T-P0-04-012, T-P0-04-013, T-P0-04-018 | S | Partly verified |
| H-19 | Low | `protocol.unpack_binary` (line 275), `pack_binary`, `Link.send` | `ts` above 2^53 - 1 accepted; `msg_id` range and `data` type unchecked; payload used before its type is checked | Explicit checks with named errors | T-P0-05-072, T-P0-05-073, T-P0-05-074 | S | Verified |
| H-20 | Low | `ToolRegistry._abandoned` | Handlers that swallow cancellation accumulate | `ABANDONED_TASKS_PER_TOOL_MAX`; tool marked unavailable | T-P0-06-062 | S | Verified |
| H-21 | Low | Kotlin `BrainLink.kt` lines 551, 639; `ClockOffset.kt` line 89 | `!!` (K2) | Null-safe forms; detekt rule | T-P0-05-064, T-AND-005 | S | Verified |
| H-22 | Low | E3 lint in `tests/test_egress.py` | **Corrected**: the lint already covers `__import__` (the `DYNAMIC` set, line 357) but no planted case exercises it; it does not cover `pickle` (and `marshal`, `shelve`, `torch.load`, unsafe `yaml.load`) or `shell=True` as a keyword of an allowed call. Matters at P3 model loading | Add the missing names and the planted cases | T-P0-06-073 | S | Verified |
| H-23 | Low | Kotlin `LinkAuth` | **Closed**: the compare is `MessageDigest.isEqual` (`LinkAuth.kt:37`); only input-shape checks remain (odd length, uppercase hex) | Refuse malformed macs | T-AND-015 | S | Doc claim (doc 10 read it) |
| H-24 | Low | `tools.py` line 509 | Deliberate swallow, invisible to an E4 lint | Reviewed `# broad-except:` marker | T-X01-038 | S | Verified |
| H-25 | Low | `Link.recv` id handling | Duplicate or reordered ids accepted (spec SHOULD) | Accepted risk; prove no double dispatch | T-P0-05-045 | S | Doc claim |
| H-26 | Low | P0-05 acceptance | "1,000 echoes, zero loss" only as a manual probe | Automated loopback test | T-P0-05-006 | S | Doc claim |
| H-27 | Low | `tests/test_transport_server.py` | Helpers live inside the test module | Move to `tests/fakes/` (C6) | n/a (infrastructure) | S | Verified |
| H-28 | Low | `ArCheckActivity.kt` lines 46 to 54 | **Corrected**: the message already prints `e.javaClass.simpleName` (line 53). The real gap: `session.close()` (line 51) is skipped when `isDepthModeSupported` (line 49) throws, leaving a camera-holding session open | Close in `finally` (or `use`) | T-P0-02-008 | S | Verified |
| H-29 | Deferred | `brain/agent/body_tools.py` line 81 | `stop` returns `{"stopped": true}` unconditionally; wrong on a robot (45-F18) | Confirmed-stop status in RobotBody (R-05) | T-RB05-005 | S | Verified |
| H-30 | High | `brain/body/sim.py` lines 72, 104, 229 | **New.** Frame ids are `sim-{n}` from 1 in every instance, so two runs share `sim-1`; persisted places would match the wrong session (10-F20, R-FND-57, 20). Tests pin the literal ids (`test_sim_body.py`) | Globally unique ids (DEC-081: UUID per tracking start or reset); update the pinned tests | T-P0-06-075, T-P4-01-017 | S | Verified |
| H-31 | Low | `brain/body/types.py::Pose.heading_rad` (lines 171 to 178) | **New.** Returns exactly -pi for `quaternion_from_heading(-pi)` (Verified: -3.141592653589793) although documented as (-pi, pi] (10-F19, R-FND-56) | Map -pi to +pi with a shared wrap function | T-P0-06-074, T-P4-01-016 | S | Verified |
| H-32 | High | `tests/conftest.py` line 17 | **New.** The suite installs `EgressPolicy.from_config(load_config())`; `config.toml` allows `api.anthropic.com`, so a real call from a test goes out once a key is in `.env` (C8, 10-F21, R-FND-55) | Loopback-only policy in conftest; `real_vendor` marker in a separate process with a spend cap | T-P0-06-076, T-P0-06-077, T-P1-04-016, T-P1-04-017, T-P1-04-018 | S | Verified |
| H-33 | High | `tools/migrate.py::restore_data` (line 118: `tar.extractall(dest, ...)`) | **New, split from H-01.** Restore extracts over the destination and overwrites it wholesale, so restoring an archive made before a deletion brings the deleted person or claims back (doc 00 section 16, 30-F25, R-ID-04, R-MEM-17) | Refuse a non-empty destination without `--force`; deletion log kept outside the restorable set and merged; re-apply every deletion before the brain starts; credential-store high-water mark | T-SYS-016, T-SYS-017, T-P3-01-049, T-P3-01-051, T-P4-08-099 | M | Verified |
| H-34 | Low | `brain/body/types.py` `Image` (lines 252 to 253), `AudioChunk` (lines 303 to 304) | **New.** No upper bound on width, height, sample rate or channels, while the schema says 8,192 px, 8,000 to 192,000 Hz and 1 or 2 channels (doc 00 A.10 item 2, 20-F03). Wire data passes the schema first, so this matters for SimBody, ReplayBody and later bodies | Bounds from `limits.py` in `__post_init__` | T-P0-06-031 | S | Verified |
| H-35 | Low | `brain/agent/tools.v0.json` line 256 (reserved list) | **New.** `recall` is reserved with `sensitive: false`, but reading another person's claims is sensitive by argument (40-F66, 30-F12) | Authorization inside the `recall` handler (or mark it sensitive) before P4-08 | T-P3-11-007 | S | Verified |

Status, hardening batch 2 (14 Nov 2026): H-11 done (brain/limits.py is the home; tests/test_limits.py; Limits.kt left for batch 3). H-05 done (frozen Config gate, ConfigError, exit 2; tests/test_config_gate.py). H-10 done. H-01 and H-33 done (deletion log is a hook until P3-01/P4-08). H-34 done. H-09 and H-04 done early (DEC-104 policy as recommended, values provisional). Tests in tests/test_hardening_batch2.py.

Status, 24 Nov 2026 (details in docs/STATUS.md): H-16 done. H-02, H-03 and H-14 partly done (the shared corpus is `protocol/corpus/v0-hostile.json`). The mypy list now covers the transport except `auth.py` (H-13). H-17 done 23 Dec 2026 (class `quiet`). The chaos findings X01B-01 and 03 to 08 are fixed.

Duplicates dropped while adding items: "mypy test fails open" is H-13; "Speaker lacks status, evidence and a validated name" is H-16; "header `log_n` accepted up to 22 before the tag check" is H-01.

**Batches (one developer, agent sessions):**

| Batch | Items | When | Effort |
| --- | --- | --- | --- |
| 1 Quick fixes, regression-first | H-32, H-13 (skip part), H-30, H-31, H-06, H-07, H-08, H-12, H-18, H-19, H-20, H-21, H-22, H-24, H-25, H-26, H-27, H-28 | Now, as the first slice of X-01 stage 1 (failing test first, then the fix) | 2 sessions |
| 2 Foundations | H-11 (limits), H-05 (config), H-10, H-01 and H-33 (migration), H-03 (lockfile and audit), H-34 | Before P0-07 | 2 to 3 sessions |
| 3 Before images and the G2 freeze | H-04, H-09, H-02, H-14, H-16, H-17, H-13 (transport typing), H-23 | Before P1-01 | 3 sessions |
| 4 Before the mic | H-15 | Before P2-02 | 1 session |
| 5 Later cards | H-35 (before P4-08); H-29 is parked with R-05 (section 8) | at the card | small |

### 4.B Plan text changes

"Editorial" = apply directly; "DEC-nnn" = needs that decision first. Plan line numbers are those of v1 and should be re-checked against the plan before editing.

| ID | Plan location | Problem | Proposed wording | Type |
| --- | --- | --- | --- | --- |
| B-01 | Assumptions; P0-01 step 6 | Python 3.11 vs the code's 3.13 | "Python 3.13 or newer (1 microsecond monotonic clock on Windows)" | DEC-121 (confirmation) |
| B-02 | P0-05 step 2 | 12 message types; protocol and code have 14 | Add `auth`, `echo` | Editorial |
| B-03 | Executive summary, risk 20 | Card counts predate X-01 | "54 cards: 45 phone-path including X-01, 9 robot-outline" | Editorial |
| B-04 | G0 script, P0-03 acceptance, G8 record | Anchor criterion waived; GO recorded | Deviation line under G0; G8 record carries the deferred measurement (T-P0-03-003) | DEC-120 |
| B-05 | P0-05 step 7 | "Stable within 20 ms" undefined | "Max change under 20 ms in any 60 s window after 60 s warm-up (protocol section 6)" | DEC-121 |
| B-06 | P0-06 step 8 | Sentence test cannot run at the registry | "At the registry: unlisted names refused and logged; the sentence test runs in P0-07 with a scripted hostile model on the app channel" | Editorial |
| B-07 | X-01 acceptance | Steps 7, 11, 13 need later cards | Two-stage acceptance (doc 10 9.11) | DEC-100 |
| B-08 | G1 step 6 | Sign test impossible; typed console is privileged | App-channel phrases and a SimBody image at G1; camera at G2 | DEC-109 |
| B-09 | P0-07 | Live spend with no cap until P1-04 | New step: interim hard cap, `max_tokens`, at most `MAX_TURN_TOOL_CALLS` per turn | DEC-068 |
| B-10 | P0-07 | No model availability check; full-prompt log is personal data | "Startup lists models and refuses if the id is absent"; prompt logging per DEC-025 | Editorial + DEC-025 |
| B-11 | P1-03 step 8 | Recordings plaintext until P3-01; guest rule impossible before identity | Encrypted from the first recording; Jeff-only; 7-day expiry | DEC-023 |
| B-12 | P1-04 | "Cap plus one request" unbounded; vendor speech only metered | Bounded worst-case request; daily spend survives restart; speech caps | Editorial + DEC-056 |
| B-13 | P1-05 steps 4, 6 | Where the heat limit lives; timer extendable from the app | Phone enforces timer and heat limit; app channel cannot extend; persistent notification | DEC-066 |
| B-14 | P1-01 | Rotation, tail latency, `max_edge` clamp | Rotate pixels, strip EXIF; p50 under 150 ms, p95 under 250 ms; clamp, never upscale | DEC-054 |
| B-15 | Protocol command table | `set_pose_rate` "implemented in P1-02" | "Implemented in P4-01" | Editorial |
| B-16 | P2-01 | No epoch in `stop_audio_out`, no chunk cap, no flow control | `utterance_id` in stop; chunk cap; at most 1 s ahead; `playback_finished` on flush | Editorial (protocol change) |
| B-17 | P2-02 | On-screen pairing required before the mic has no step | New first step: on-screen pairing recorded by the brain; `start_audio_in` refused otherwise; audio queue with an age cap | Editorial |
| B-18 | P2-03 vs doc 30 | End silence vs budget; 15 s vs 30 s | Keep 15 s (doc 30 corrected); "end of utterance = last speech sample" | DEC-051 |
| B-19 | P2-04 | 150 ms goal vs 300 ms median; invented text on silence; label built in code | "Final transcript median under 300 ms after detected end; non-speech dropped; labels built in code" | Editorial |
| B-20 | P2-04 / P2-07 order | Hands-free audio to cloud before a wake word | "Push-to-talk only until P2-07" | DEC-024 |
| B-21 | Phase 2 budget table | Upper bounds sum to 2.2 s | "About 1.4 to 2.2 s (2.05 s without speaker ID)" | Editorial |
| B-22 | P2-06 steps 1, 5 | `speaker_id_done` before P3-07; no display command | Optional until P3-07; drop step 5 | DEC-065 |
| B-23 | P2-07, P2-05, P2-01 acceptance numbers | Small-n numbers; acoustic times on the wrong side | Doc 20 section 2.3 sample sizes; phone-side and acoustic figures separated | DEC-052 |
| B-24 | G4 step 2 | PTT cancel is a P2-07 step | Console key at G4 | DEC-053 |
| B-25 | P3-01 step 2; Command boundary | Who records consent; day 31; vendor copies | Console consent with the subject present; day-31 purge; vendor copies listed as not deletable | DEC-001, DEC-003 |
| B-26 | P3-02 step 8, P3-03 steps 2 and 7, P3-06 step 6, P3-08 step 1 | Plain photo folders and contact sheets | "Read sources in place; write only encrypted crops; review only in an encrypted area" | Editorial (DEC-013 for third-party faces) |
| B-27 | P3-10 step 7 | "Explicit second factor" undefined | Delete the phrase | DEC-007 |
| B-28 | P3-10, Command boundary | Sensitive rule checks that someone is confirmed, not who | "Each sensitive tool names who may call it: owner or the data subject" | DEC-005 |
| B-29 | G7 script | No photo-plus-recording trial; recording with Jeff in view | Add the combined trial and the random-phrase challenge | Editorial (DEC-006 for the challenge) |
| B-30 | P3-06 step 8 | "My voice sounds different" not sensitive; top-up open to poisoning | Mark sensitive; anchored, bounded top-up; off until liveness | Editorial |
| B-31 | P3-08 step 5 vs P3-07 step 6 | Engaged mode vs unknown path | State precedence | DEC-009 |
| B-32 | P3-09 acceptance | Zero read as a rate; prior baked into calibration | "Report zero-of-n as below 3/n on the evaluation split; calibrate likelihood ratios with the prior removed" | Editorial |
| B-33 | G5 step 5, P3-01 acceptance | "Search the data folder" cannot see inside encrypted stores | "Run the decrypting store scanner" | Editorial |
| B-34 | P4-01 step 1, P4-05 step 1 | "Positive clockwise" and "left negative" contradict protocol 4.4 and `Pose.heading_rad` | "Heading: degrees, 0 along -Z, positive counter-clockwise seen from above (protocol v0 section 4.4). Relative bearing for instructions: signed degrees in (-180, 180], **left positive, right negative**, the same sense as heading, computed by one function in `brain/spatial/frames.py`" (v1 proposed right-positive; superseded by C12) | DEC-080 |
| B-35 | P4-02 | Jump and speed rules overlap; silent reset | Jump measured against dt and the last good pose; fault-cluster rule | DEC-083 |
| B-36 | P4-06 | Resume on recovery vs suspect until relocalized | "Resume only when the frame is not suspect" | DEC-090 |
| B-37 | G9 step 5, P4-03 | Frames die at app restart | "Within one phone session until P5-01" | DEC-090 |
| B-38 | P4-07 | "Zero invented distances" relies on the prompt | A numeric traceability check in code; the tool supplies the phrase | DEC-088 |
| B-39 | P4-08 visibility | "Private to the speaker and Jeff" | "Private to the subject; no app-channel exception; console export only" | DEC-092 |
| B-40 | P4-08 | "Disputed" undefined; self-claims; forget scope | Conflicts only on single-valued slots; DEC-093 to DEC-097 | DEC-091 |
| B-41 | P4-06 | Voice stop goes through the model | "A keyword fast path stops guidance without the model" | Editorial |
| B-42 | P5-02 step 8 | `set_quiet(off)` widens behaviour; class `motion` | "On from anyone; off from the console or a confirmed household member; class `quiet`" | DEC-040 |
| B-43 | P5-04, P5-02 | Cool-down breaks the second run | Console `demo reset` | DEC-124 |
| B-44 | P5-04 depends-on; TRANSFERS tag | Omits P5-03; steps without robot meaning | Add P5-03; capability conditions, SKIPPED recorded (45-F12) | Editorial |
| B-45 | G10 criteria | Body-agnostic proof needs a real ReplayBody; latency has no n; three sessions vs two runs | 50 turns, 3 labelled sessions; SKIPPED with reasons | DEC-122, DEC-123 |
| B-46 | R-02 outline | Walking-pace cap; voice stop as a safety function; keep-out as cliff substitute; detection off-robot; attended and night undefined; 6 s liveness vs 500 ms watchdog (45-F01 to 45-F07) | "First cap 0.25 m/s; safety functions are the e-stop, a hold-to-run enable, a lease below the brain and on-robot obstacle sensing; voice stop is a convenience" | DEC-030, DEC-031; parked (section 8) |
| B-47 | R-05 | v0 has no motion commands and no per-message integrity (45-F02, 45-F20) | "Protocol v1 over TLS or a session key is a prerequisite; no generic rosbridge" | DEC-032; parked (section 8) |
| B-48 | G11 | Rules not listed; "ten of ten" read as safe (45-F08, 45-F09) | Use the 20 T-GATE11 tests of doc 45 section 18 as the script, with the statistics statement | Editorial; parked (section 8) |
| B-49 | R-06, `docs/adding_a_body.md`, R-09 | Human-walked edges; "phone will never have NAVIGATE" (45-F16, 45-F17) | `traversable_by` on edges; composite body kind | Editorial; parked (section 8) |
| B-50 | R-01, R-04 | Humble end of support 31 May 2027 (45-F21) | Distro support is a measured R-01 criterion | DEC-036; parked (section 8) |
| B-51 | P0-04 step 8, risk 21 | Token folder and agent-session data not in the migration; no drill | Archive or checklist covers `docs/data_locations.toml`; `migrate verify`; drill now and quarterly | Editorial (DEC-021 for the date) |
| B-52 | Risk register | No system-level risks | Pointer to doc 50 section 1 | Editorial |
| B-53 | Doc 00 | B17 to B21, N17 to N21, ENV codes, score basis, interval method, ID scopes | **Done** in doc 00 v2 | Closed |
| B-54 | Image limit | Two names and values | `MAX_IMAGE_BYTES` 2 MiB for phone stills, `MAX_IMAGE_FILE_BYTES` 8 MiB for files (Appendix A) | DEC-121 |
| B-55 | P0-05 acceptance | 1,000-echo test is manual | "Automated loopback test plus one live run" | Editorial |
| B-56 | G6 pass | Latency compared across different turn-start marks | "Compare on the same mark (last speech sample)" | DEC-051 |
| B-57 | Command boundary | Typed console input after app content in context becomes APP | Add the least-privileged-content rule | Editorial |
| B-58 | Config | Unknown keys undecided | "Unknown keys stop the brain at start" | DEC-106 |
| B-59 | Flood policy | Undecided | Per-type rate limit, `busy`, close on sustained abuse | DEC-104 |
| B-60 | Open questions list | Questions raised by the test design | Point to `DECISIONS.md` | Editorial |
| B-61 | R-03 depends-on | R-03 teleoperates on the floor without R-02 (45-F24) | "R-03 depends on R-02 for any floor step (stage S1 exit recorded)" | Editorial; parked (section 8) |
| B-62 | Executive summary or P3 intro, "biometric data never leaves the laptop" | Cannot be promised on a managed laptop (30-F27) | "Biometric data stays on Jeff's own machine; never on the company laptop" | DEC-020 |
| B-63 | P2-07 acceptance "wake word by at least 3 speakers"; recorded cough and clap sets; echo baseline | Family voices before the consent gate (20-F39) | "Before P3-01 only Jeff, synthetic and licensed voices" | DEC-023 |
| B-64 | G8 step 4 | Needs P4-07 (40-F57) | Move the "how far" question to G9 (doc 40 section 9.5) | DEC-090 |

Totals: 64 items: 20 editorial, 38 waiting for a decision, 5 mixed (an editorial part now and a decision part), 1 closed.

### 4.C New steps or cards implied by the test design

| ID | New step or card | Attach to | Why (risks) | Size |
| --- | --- | --- | --- | --- |
| C-01 | **Media gate** `brain/media.py` (`parse_image`, `parse_audio_in`, `parse_audio_out`); decode isolation per DEC-016 | P1-01 (images), P2-02 (audio) | R-EYE-01, R-ID-16 | M |
| C-02 | **Limits module** and `protocol/limits.v0.json` (H-11) | X-01 stage 1 | E5, R-FND-18 | M |
| C-03 | **On-screen pairing with token metadata**; Keystore wrap (H-15) | New first step of P2-02 | R-VOX-01, R-FND-48 | M |
| C-04 | **Irreversible-tool rule and the challenge**: no irreversible or spending tool on the app channel; random-phrase challenge for sensitive actions (DEC-006); flat-face check only if needed (DEC-008) | P3-10 | R-ID-02, R-ID-57 | Rule S; challenge M |
| C-05 | **Turn-identity rule** computed from per-utterance results | `Caller.for_turn` (P0-07), P3-10, P3-11 | R-ID-24, R-ID-49 | S |
| C-06 | **Encrypt recordings before they are made**: a shared vault module (key per DEC-022) used by P1-03 from its first recording and by P3-01; startup refuses to record without it (T-SYS-110) | Start of P1-03 | R-EYE-09, R-ID-03, R-SYS-14 | M |
| C-07 | **Per-person authorization** for sensitive tools (DEC-005) | P3-10 | R-ID-55, R-MEM-06 | M |
| C-08 | **Robot-side lease, transport security and protocol v1** before agent-driven motion | R-02, R-05 (parked, section 8) | R-ROB-03, R-ROB-10 | L |
| C-09 | **Interim cost cap** in P0-07 (DEC-068) | P0-07 | R-FND-37, R-SYS-04 | S |
| C-10 | **Trace tooling**: `tests/trace_map.toml`, `tools/trace.py`, `docs/testing/status.toml`, `tests/test_trace.py` | X-01 stage 1 | R-SYS-10, R-SYS-11 | M |
| C-11 | **Dependency hygiene** (H-03) | X-01 stage 1 | R-SYS-03 | M |
| C-12 | **Laptop-return runbook and drill**: `docs/data_locations.toml`, `migrate verify`, drill now and quarterly | P0-04 (re-opened) | R-SYS-01, R-FND-12 | S to M |
| C-13 | **Keep personal data out of agent sessions**: deny rules for `data/`, `.env` and the secrets folder | Process, now | R-SYS-13 | S |
| C-14 | **`docs/privacy.md`** before the first enrollment (DEC-015) | P3-01 | R-SYS-07 | S |
| C-15 | **Anyone can pause their own recognition** (DEC-004) | P3-01, P3-11 | R-SYS-07 | S |
| C-16 | **Non-model "stop" path** for speech, guidance and motion (T-SYS-112) | P0-07, P2-07, P4-06 | R-SPA-35, R-SYS-04 | S |
| C-17 | **Model and vendor canary** at each gate | P0-07, then step 0 | R-SYS-05 | S |
| C-18 | **Recorded map-reset fixture** captured at G8 (T-GATE8-007) | G8 | R-SPA-07, R-SYS-09 | S |
| C-19 | **Silent-reset defence in Phase 4**: home marker before G9 (DEC-084) | P4-02 or reorder P5-01 | R-SPA-07, R-RLZ-01 | M |
| C-20 | **Typed turn label builder** | P2-04, then P3-11 | R-VOX-09, R-ID-06 | S |
| C-21 | **Deletion log that survives restore** (doc 00 section 16; H-33) | P0-04 tool now; P3-01 and P4-08 use it | R-ID-04, R-MEM-17 | M |
| C-22 | **Loopback-only test-suite policy** and the `real_vendor` lane (C8; H-32) | X-01 stage 1, now | R-FND-55, R-SYS-04 | S |
| C-23 | **Physical test safety protocol review** (C9; doc 45 section 10.8) by the second reviewer | Before R-01 GO (parked, section 8) | R-ROB-01, R-ROB-14 | S |

### 4.D Recommended sequencing

| Before | Must be done | Why |
| --- | --- | --- |
| **Now (this week)** | DEC-021 (return date), DEC-020, DEC-120, DEC-121; C-13 deny rules; C-12 drill on a second folder with today's small `data/` (T-SYS-010, T-SYS-012); editorial plan edits B-02, B-03, B-06, B-15, B-52 | Cheapest moment: no biometric data exists |
| **The hardening pass and X-01 stage 1** | DEC-100 to DEC-105, DEC-107, DEC-081; batch 1 of 4.A (H-32 and H-13 first, then H-30, H-31 and the Phase 0 regressions) written test-first; C-22; C-02 limits; C-10 trace tooling; C-11 dependency hygiene; lint baseline (doc 00 4.5) | The harness should start by catching the bugs already known; the trace check must exist before more cards are marked done; R-FND-57 (20) sits on a built card |
| **P0-07** | Batch 2 of 4.A (H-11, H-05, H-10, H-01, H-33, H-03, H-34); DEC-025, DEC-068, DEC-106, DEC-108; C-09 interim cap; C-05 in `Caller.for_turn`; C-16 local stop; C-17 model check | First live API spend and first model-facing loop |
| **G1** | Step 0 in full; vendor spend limits (T-SYS-021); DEC-109; T-GATE1-001, T-GATE1-002, T-GATE1-003 | Gate integrity |
| **Phase 1 (P1-01)** | Batch 3 of 4.A (H-04, H-09, H-02, H-14, H-16, H-17 before the G2 interface freeze); C-01 media gate; DEC-016, DEC-054, DEC-040 (class change only) | Images are the first large untrusted payloads; the interface freezes at G2 |
| **P1-03 (first recording)** | C-06 vault (DEC-022) and T-SYS-110; DEC-023 Jeff-only recorder with 7-day expiry | No face or voice is ever written in plaintext |
| **P2-02 (microphone)** | C-03 on-screen pairing and T-SYS-111; H-15; audio age cap; DEC-024 push-to-talk only until P2-07 | Live microphone in the house |
| **Phase 3 (P3-01, before any enrollment)** | DEC-020 answered and, on the recommended answer, the project moved off this laptop (DEC-021); P3-01 encryption and plaintext sweep green; C-14 and DEC-015; DEC-001, DEC-002, DEC-003, DEC-004, DEC-017; C-21 and T-SYS-016; digiKam read in place (B-26, DEC-013); migration drill repeated with the key | Biometric data of family members; the move gets harder once keys exist |
| **Any sensitive tool live on the app channel** | C-07 (DEC-005), C-05, C-04 with the challenge (DEC-006) | R-ID-02, R-ID-55, R-ID-57 |
| **Laptop return** | Final migration with `verify`, a second copy, T-SYS-013 (token folder, credential-store key, agent-session data), Anthropic key rotated, phone re-paired | R-SYS-01 |

### 4.E The ten highest-priority actions (re-checked 13 Nov 2026)

| # | Action | Closes | Why it ranks here |
| --- | --- | --- | --- |
| 1 | Answer DEC-021 and DEC-020, and do the first migration drill | R-SYS-01 (20), R-SYS-02, R-ID-56 | A window that closes on a date; no data to move yet |
| 2 | Loopback-only test egress (H-32) and fail-closed mypy test (H-13) | R-FND-55, R-FND-58, R-SYS-11 | Every "no cost, no leak" test oracle depends on it; one-line fixes |
| 3 | SimBody frame ids (H-30, DEC-081) | R-FND-57 (20) on a built card | Highest-scored risk on built code without an existing test |
| 4 | Migration restore (H-01, H-33) | R-FND-12 (15), R-ID-04 (20), R-MEM-17 | Memory exhaustion from a crafted header; deleted people resurrected |
| 5 | Batch 1 regressions as failing tests first | R-FND-16, R-FND-17 and the 10-Fnn findings | Cheap, and the harness then catches known bugs |
| 6 | Shared Python and Kotlin message corpus (H-02) | R-FND-18 (16) on a built card | The only other 15-plus risk on built code |
| 7 | Limits module and lint baseline (H-11, doc 00 4.5) | E5, E2, E4 | Makes every later limit test cite one name |
| 8 | Trace tooling and the done-check (C-10) | R-SYS-10, R-SYS-11 | Stops "planned" being read as "tested" |
| 9 | P0-07 with the interim cap, loop breaker and local stop (DEC-068, C-09, C-16) | R-FND-37, R-FND-38, R-SYS-04 | The next card; the first one that spends money |
| 10 | Vault and Jeff-only recorder before P1-03 (C-06, DEC-022, DEC-023) | R-EYE-09, R-VOX-23, R-SYS-14 | The first card that writes faces and voices |

### 4.F The first 100 tests, in order

From `REVIEW.md` section F, updated to the corrected IDs. Write each as a failing test first where it guards a known defect. Families count once.

| # | Group | What | Test IDs | Count |
| --- | --- | --- | --- | --- |
| 1 | Safety net | Test egress denies the paying API and every vendor (C8); mypy fails when missing; lint baseline with planted cases; E3 gaps; secret and dependency scans; security skips fail at gates | T-P0-06-076, T-P0-06-077, T-P1-04-016, T-P1-04-018, T-P0-04-038, T-X01-038, T-P0-06-073, T-P0-04-020, T-X01-041, T-X01-016, T-SYS-001, T-SYS-090 | 12 |
| 2 | Phase 0 defect regressions | 10-F01 to 10-F22 as failing tests first: `assert` to `raise`, binary ranges, `Link.send` type, server parameters, CLI ranges, config gate, migration header and restore, passphrase boundary, argument walk, log bounds, heading -pi, frame ids, abandoned handlers, `testing_guard`, ArCheck close | T-P0-05-071, T-P0-05-072, T-P0-05-073, T-P0-05-074, T-P0-05-075, T-P0-04-012, T-P0-04-013, T-P0-04-006, T-P0-04-007, T-P0-04-008, T-P0-04-009, T-P0-04-010, T-P0-04-011, T-P0-04-024, T-P0-04-025, T-P0-04-026, T-P0-04-027, T-P0-04-023, T-P0-06-061, T-P0-05-047, T-P0-06-074, T-P0-06-075, T-P0-06-062, T-P0-06-063, T-P0-02-008 | 25 |
| 3 | Per-tool limits | Below, at and above every catalogue limit (family, about 30 rows); the 10 reserved names refused (one test, 10 parameters); tool-to-command `max_edge` handoff | T-P0-06-F02, T-P0-06-072, T-P0-06-071 | 3 |
| 4 | Protocol hardening | Valid-frame rate limit (DEC-104); slow peers; duplicate id never double-dispatches; post-auth frame memory bound; body-reported value checks; shared Python and Kotlin corpus; Kotlin validator parity | T-P0-05-040, T-P0-05-041, T-P0-05-045, T-P0-05-083, T-P0-05-081, T-AND-001, T-P0-05-060, T-P0-05-061, T-AND-015 | 9 |
| 5 | Limits | `limits.py` constants used and pinned across languages; E5; IPv6 loopback refused (DEC-105); over-size `max_binary_bytes` refused (DEC-107) | T-P0-05-076, T-X01-039, T-AND-002, T-P0-05-062 | 4 |
| 6 | P0-07 with the scripted hostile model | Text-only and tool turns; only `api.anthropic.com`; key never logged; malformed and hostile tool calls; channel from inputs, never from the model; injected arguments; loop breaker; huge output; stalls and API errors; indirect injection corpus; poke flood; log-open refusal (DEC-108); turn channel; stop always works; G1 app-channel boundary phrases | T-P0-07-001, T-P0-07-002, T-P0-07-010, T-P0-07-012, T-P0-07-020, T-P0-07-021, T-P0-07-022, T-P0-07-023, T-P0-07-024, T-P0-07-025, T-P0-07-026, T-P0-07-027, T-P0-07-029, T-P0-07-031, T-P0-07-033, T-P0-07-039, T-GATE1-001 | 17 |
| 7 | X-01 core | Manifest built and drift caught both ways; seed replay; quick mode within budget and offline; planted historic bugs caught; P0-05 review regressions; side-effect, crash, secret and log-line monitors proven to fire | T-X01-001, T-X01-002, T-X01-003, T-X01-004, T-X01-005, T-X01-008, T-X01-030, T-X01-031, T-X01-033, T-X01-034 | 10 |
| 8 | P1-04 cost (before Phase 1 spends on images) | Known-answer cost; cap refuses; 80 and 100 percent warnings without a paid call; loop breaker; runaway bounded; speech caps (DEC-056); corrupt spend file fails closed; concurrent reservation (DEC-055); cut streams charged; restart keeps the daily total | T-P1-04-001, T-P1-04-003, T-P1-04-004, T-P1-04-008, T-P1-04-013, T-P1-04-019, T-P1-04-022, T-P1-04-023, T-P1-04-025, T-P1-04-026 | 10 |
| 9 | Data custody | Round trip (exists); restore verification; migration drill and inventory; synced-folder refusal; deletion survives restore; non-empty restore refused; crash-dump setting reported; key names only in output | T-P0-04-004, T-P0-04-036, T-P0-04-037, T-SYS-010, T-SYS-011, T-SYS-014, T-SYS-016, T-SYS-017, T-SYS-018, T-P0-04-016 | 10 |
| | **Total** | | | **100** |

Of these, 2 exist today (T-P0-04-004, T-P0-04-016); the rest are Planned. Groups 1, 2 and 9 are the hardening pass; group 7 is X-01 stage 1; group 6 is P0-07; group 8 lands with P1-04 but its tests can be written against the fake client now.

---

## 5. Decision register (merged)

The same register as `DECISIONS.md`, which also has a top-10 digest for Jeff. Every entry is a recommendation awaiting Jeff's answer.

### 5.1 Summary

| ID | Question (short) | Recommended | Blocks | Level |
| --- | --- | --- | --- | --- |
| DEC-001 | Who records consent, and how | Console only, person present, own "yes" | P3-01 | Later |
| DEC-002 | Syd's age and guardian consent | Guardian consents too if under 18; Syd can still refuse | P3-01 (Syd) | Later |
| DEC-003 | Day 31 of a staged deletion | Purge for good at next start; ask if the clock jumped | P3-01 | Later |
| DEC-004 | Anyone may pause their own recognition | Yes, pause without proof; delete stays at the console | P3-01, P3-11 | Later |
| DEC-005 | Who may act on another person's data from the phone | Owner or the data subject only; enrollment owner only | P3-10 | Later |
| DEC-006 | Spoken random-word challenge for sensitive phone requests | Yes | P3-10 | Later |
| DEC-007 | The plan's "explicit second factor" | Delete it; the console is the fallback | P3-10 | Later |
| DEC-008 | Build a flat-face (photo) detector | Not for v1 unless an irreversible phone action is added | P3-04 (conditional) | Later |
| DEC-009 | Unknown voice during conversation mode | Ask once, then ignore unless spoken to | P3-08 | Later |
| DEC-010 | Keep enrollment audio and photos | Templates only | P3-03, P3-06 | Later |
| DEC-011 | Number of photo attacks at G5 | 3 per type per person | G5 | Later |
| DEC-012 | Stranger tests: volunteers or public data | Public licensed data only | P3-04, P3-07 | Later |
| DEC-013 | Third-party faces in digiKam photos and recordings | Read only consenting people's regions; keep nothing else | P3-03 | Later |
| DEC-014 | How often the agent uses names | Report at G7; guide about one reply in four | P3-11 | Later |
| DEC-015 | Where you live (biometric law) | Record it in `docs/privacy.md` before enrolling anyone | P3-01 | Later |
| DEC-016 | Decode images in a separate process | Not for v1; revisit if fuzzing finds a crash | P3-02, P1-01 | Later |
| DEC-017 | How the registry is encrypted | In-memory SQLite saved as one encrypted file | P3-01 | Later |
| DEC-018 | Loading voice model files safely | Convert once to ONNX or safetensors; never load pickle | P3-05 | Later |
| DEC-020 | Family biometric data on the company laptop | No; Jeff-only until moved | P3-01, Phase 2 with others | NOW |
| DEC-021 | Laptop return date and the move | Set a date; move before biometric data exists | none (process) | NOW |
| DEC-022 | How the encryption key is protected | Passphrase-derived key for anything biometric; DPAPI only for Jeff-only data | P1-03 first recording, P3-01 | Later |
| DEC-023 | What may be recorded before the consent gate | Recorder off by default; Jeff-only, encrypted, 7-day expiry | P1-03, P2-02, P2-04, P2-07 | Later |
| DEC-024 | Conversation audio to a cloud speech vendor | Yes, push-to-talk only until the wake word works | P2-04 | Later |
| DEC-025 | Full prompts in the request log | Not until P2-04 sets a rule; else 14 days | P0-07 | NEXT |
| DEC-040 | Who may turn quiet mode off | Console or a confirmed household member; never a TV, guest or event | P5-02 | Later |
| DEC-041 | Guidance when position may have drifted | Continue with a warning; refuse after twice the walk budget | P5-01 | Later |
| DEC-050 | Forced cut at 15 s | Contiguous continuation, flagged | P2-03 | Later |
| DEC-051 | End-of-speech silence and turn start | Keep 500 ms; turn starts at last speech sample | P2-03, P2-06 | Later |
| DEC-052 | What the flush and cancel numbers measure | Separate phone-side, brain-side and acoustic figures | P2-01, P2-05, P2-07 | Later |
| DEC-053 | How G4 interrupts a reply | A console key; PTT barge-in verified at P2-07 | P2-05, G4 | Later |
| DEC-054 | Image policies (extra, unsolicited, rotation, size) | `busy`; drop and count; rotate pixels; never upscale | P1-01 | Later |
| DEC-055 | Spend overshoot with parallel calls | Reserve worst-case cost before sending | P1-04 | Later |
| DEC-056 | Speech vendors get their own caps | Yes | P1-04, P2-04, P2-05 | Later |
| DEC-057 | Phone loses the link mid-sentence | Drain at most 2 s, then silence | P2-01 | Later |
| DEC-058 | Cancel during a tool call | Finish, discard, mark interrupted; never touch motion | P2-05 | Later |
| DEC-059 | Two replies at once | Newest wins | P2-05 | Later |
| DEC-060 | Speaking numbers and units | A sanitiser table you review | P2-05 | Later |
| DEC-061 | Wake phrase in the transcript | Strip it | P2-07 | Later |
| DEC-062 | Conversation-mode window renewal | Your turns renew it, up to a maximum | P2-07 | Later |
| DEC-063 | May voice widen listening | No; voice can only narrow | P2-07 | Later |
| DEC-064 | Own-voice guard on short utterances | Drop only exact matches | P2-07 | Later |
| DEC-065 | Showing the last-turn time on the phone | Drop the step; phone reports its own number | P2-06 | Later |
| DEC-066 | Phone temperature limit and where it is enforced | 40 C, enforced on the phone | P1-05 | Later |
| DEC-067 | How "stop" is heard during playback | Speech-to-text partials with a stop-word list | P2-07 | Later |
| DEC-068 | Spend cap before P1-04 | 60 requests an hour plus money caps plus a vendor console limit | P0-07, G1 | NEXT |
| DEC-080 | Heading direction | Counter-clockwise positive; left is positive | P4-01, P4-05 | Later |
| DEC-081 | Form of a frame id | Random UUID per tracking start or reset | hardening (10-F20), P4-01 | NEXT |
| DEC-082 | ARCore says "limited" | Treat as lost for anything that acts | P4-02, P4-06 | Later |
| DEC-083 | When a recovery counts as a jump | Allow 0.5 m plus walking distance for the gap | P4-02, G9 | Later |
| DEC-084 | Fallback for a silent map reset in Phase 4 | Build the home-marker part of P5-01 before G9 | G9 | Later |
| DEC-085 | Can a guest label a place | No | P4-04 | Later |
| DEC-086 | Save a place if its description fails | Yes, mark the description pending | P4-04 | Later |
| DEC-087 | "Safety line once per session" | After each start and every 4 hours | P4-06 | Later |
| DEC-088 | Invented distances: block or log | Block; the tool supplies the phrase | P4-07 | Later |
| DEC-089 | Guidance during an enrollment | Refuse | P4-06 | Later |
| DEC-090 | G8 and G9 gate wording | Adopt doc 40 section 9.5 | G8, G9 | Later |
| DEC-091 | When two claims are "disputed" | Only conflicting single-valued relations | P4-08 | Later |
| DEC-092 | Can Jeff read Syd's private notes | No; private means private | P4-08 | Later |
| DEC-093 | Status of a claim about oneself | Confirmed if said at confirmed band | P4-08 | Later |
| DEC-094 | Scope of "forget that" | The latest claim, read back first | P4-08 | Later |
| DEC-095 | Lowest band at which a claim is stored | Probable | P4-08 | Later |
| DEC-096 | Band for the permission question | Confirmed | P4-08 | Later |
| DEC-097 | What a session summary may contain | Claim ids only | P4-08 | Later |
| DEC-100 | X-01 in two stages | Yes | X-01 | NEXT |
| DEC-101 | Install development test tools | Yes, hash-pinned | X-01 stage 1 | NEXT |
| DEC-102 | Mutation tool on Windows | Scripted mutator first; try mutmut once | X-01 stage 1, gate step 0 | NEXT |
| DEC-103 | Reserved tool names in the harness manifest | Yes | X-01 stage 1 | NEXT |
| DEC-104 | Flood of valid frames | Per-type rate limit; `busy`; close on sustained abuse | hardening (H-09) | NEXT |
| DEC-105 | IPv6 loopback `[::1]` in phone settings | Refuse | hardening (T-AND-002) | NEXT |
| DEC-106 | Unknown keys in `config.toml` | Stop at start | hardening (H-05), P0-07 | NEXT |
| DEC-107 | Phone told to accept frames over 8 MiB | Refuse, as the schema does | hardening (T-P0-05-062) | NEXT |
| DEC-108 | Request log cannot be opened | Refuse to start; if it fails later, say so once and continue | P0-07 | NEXT |
| DEC-109 | G1 "hold up a sign" test | SimBody image at G1; camera at G2 | G1 | NEXT |
| DEC-120 | Formally defer the G0 anchor test to G8 | Yes, and add it to the G8 record | none (record) | NOW |
| DEC-121 | Small confirmations: Python 3.13, clock-stability definition, image size split | Yes to all | plan text | NOW |
| DEC-122 | G10 numbers: turns, sessions, cost ceiling | 50 turns, 3 labelled sessions, your cost figure | R-01, G10 | Later |
| DEC-123 | Body-agnostic proof with skipped steps; ReplayBody first | Yes and yes | G10 | Later |
| DEC-124 | Two demo runs vs the 10-minute greeting cool-down | A console `demo reset` | P5-04 | Later |

Count: 78 decisions on the phone-and-laptop path (18 identity and consent, 6 privacy, 2 behaviour and guidance safety, 19 voice, latency and cost, 18 spatial and memory, 10 test infrastructure, 5 plan text and gates); 13 of them block the next work (DEC-025, DEC-068, DEC-081, DEC-100 to DEC-109). Parked separately: 10 robot decisions (DEC-030 to DEC-039, last section). Total 88.

---

### 5.2 Identity and consent (DEC-001 to DEC-018)

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-001 (DEC-ID-01; doc 50 Q4, B-25) | Who may record that someone agreed to face and voice recognition, and how? | A family member can feel pressured to say yes | Only at the laptop console, with the person present, saying yes themselves; you type it and note a witness if one is there. The phone may suggest it, never record it. Ask each person separately with a one-page plain explanation | P3-01 consent gate; tests T-P3-01-010, T-P3-01-011, T-P3-01-012, T-P3-01-013, T-P3-01-014, T-P3-01-015 (doc 30) | Later: P3-01 |
| DEC-002 (DEC-ID-14; doc 40 40-F70; doc 00 section 16) | Is Syd under 18 (or the age of consent where you live)? | Consent from a minor alone may not count | If so, a parent or guardian records consent too, and Syd can still say no | P3-01 enrollment of Syd; T-P3-01-116 | Later: P3-01 (Syd only) |
| DEC-003 (DEC-ID-02; doc 50 B-25) | What happens on day 31 after someone's data was set aside for deletion? | Keeping deleted data longer than promised is the bigger harm | It can no longer be restored; the brain deletes it for good at its next start and writes a record. If the computer's date jumped forward more than `CLOCK_JUMP_MAX_DAYS`, it asks you first | P3-01 quarantine; T-P3-01-041 group | Later: P3-01 |
| DEC-004 (doc 50 Q6, C-15) | May anyone in the house say "stop recognising me" and have it take effect without proving who they are? | Requiring proof of identity to opt out of identification is backwards | Yes for pausing recognition; deleting still needs the console | P3-01, P3-11; T-SYS-051 | Later: P3-01 |
| DEC-005 (DEC-ID-10; doc 50 Q10, B-28, C-07) | Can one family member delete or enroll someone else from the phone? | Today the rule checks that someone is confirmed, not who | No. Deleting is allowed for you (owner) or the person whose data it is; starting an enrollment is yours only; everything else at the console | P3-10 `allowed_callers`; T-P3-10-050, T-P3-10-051, T-P3-10-052, T-P3-10-053; R-ID-55 | Later: P3-10 |
| DEC-006 (DEC-ID-08; doc 50 C-04 rule part) | Should sensitive requests from the phone require repeating two random words the robot says aloud? | A recording of your voice with you in view passes face plus voice; it cannot know fresh words | Yes, before any sensitive tool works from the phone | P3-10; T-P3-10-037, T-P3-10-038, T-P3-10-039; R-ID-57, R-ID-02 | Later: P3-10 |
| DEC-007 (DEC-ID-09; doc 50 B-27) | The plan mentions an "explicit second factor". What is it? | Nothing implements it; an undefined escape hatch is a hole | Remove the phrase; the console is the alternative when face and voice cannot both be confirmed | Plan P3-10 step 7 | Later: P3-10 (plan text) |
| DEC-008 (DEC-ID-06; doc 50 C-04 check part) | Build a "flat face" detector using the phone's depth sensor? | Photos are expected to fool the face matcher | Not for v1, as long as no phone-channel action is irreversible; build it before any such action is added | P3-04; optional card P3-12 | Later: P3-04 (only if an irreversible phone action is proposed) |
| DEC-009 (DEC-ID-11; doc 50 B-31) | In conversation mode, should the robot ignore an unknown voice or ask who it is? | The plan has both rules and they conflict | Ask once, then ignore unless spoken to again | P3-08 step 5 vs P3-07 step 6 | Later: P3-08 |
| DEC-010 (DEC-ID-16; doc 50 Q21; plan Q9) | Keep enrollment audio and photos, or templates only? | Fewer copies to protect and to delete | Templates only; re-enroll when needed | P3-03, P3-06; R-08 expects re-enrollment anyway | Later: P3-03 |
| DEC-011 (DEC-ID-07) | How many photo and screen attacks at G5? | Showing the weakness needs few; proving a defence needs many | The plan's 3 per type per enrolled person; 29 or more only if a defence is ever claimed | G5 script | Later: G5 |
| DEC-012 (DEC-ID-15) | For "stranger" tests, real volunteers or public data? | Volunteers' faces and voices are biometric data with nowhere to be deleted from today | Public licence-cleared photos and LibriSpeech voices only; volunteers only as registered evaluation-only people with consent and deletion | P3-04, P3-07 trials; R-ID-59 | Later: P3-04 |
| DEC-013 (doc 50 Q14, B-26) | Third-party faces in digiKam group photos and in recordings: what is allowed? | Non-consenting people's biometrics should never be created | Read only the tagged regions of consenting people, in place; never keep other crops; guests are never enrolled | P3-03; R-ID-22 | Later: P3-03 |
| DEC-014 (DEC-ID-17) | How often should the robot use a person's name? | Naturalness is a judgement; a number lets a monitor track drift | Report the share at G7 and choose then; start with "about one reply in four" as a guide, not pass or fail | P3-11 acceptance | Later: P3-11 |
| DEC-015 (doc 50 Q5, C-14) | Where do you live (state and country)? | Several places have biometric laws; household use may or may not be exempt | Record it in `docs/privacy.md` before enrolling anyone; if a biometric statute applies, get written consent and a deletion schedule, and consider a short check with a lawyer (this is not legal advice) | P3-01; T-SYS-050 | Later: P3-01 |
| DEC-016 (DEC-ID-04; doc 50 C-01 sandbox part) | Should image decoding run in a separate, sandboxed process? | A native decoder crash takes the brain down | Not for v1: header checks, size caps and fuzzing; revisit if fuzzing finds a crash | P1-01 media gate, P3-02 | Later: P1-01 |
| DEC-017 (DEC-ID-05) | How should the identity registry be encrypted? | File-level decryption to a temp file leaves plaintext behind | Keep SQLite in memory and save it as one encrypted file through the shared vault; no SQLCipher | P3-01 | Later: P3-01 |
| DEC-018 (DEC-ID-12) | Voice model files from SpeechBrain and NeMo can run hidden code when loaded. How to load them? | A swapped file could run code on your laptop | Convert once, under review, to ONNX or safetensors, record the hashes, never load the original formats at run time; skip NeMo unless converted | P3-05; R-SYS-03; T-P3-05-045, T-P3-05-046, T-P3-05-047 | Later: P3-05 |

### 5.3 Privacy and the company laptop (DEC-020 to DEC-025)

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-020 (DEC-BIOMETRIC-HOST, DEC-ID-13; doc 50 Q2) | May family face or voice templates, enrollment media or recordings of anyone but you exist on this company laptop at all? | The laptop is managed by your employer: disk recovery keys, management scripts, crash dumps and backups mean "never leaves the laptop" cannot be promised | No. Run enrollment, and keep any such data, only on your own machine after the move; until then the system is Jeff-only. If it must stay: a passphrase on the key, `data/` outside synced folders, the crash-dump check, ask IT what they collect, and write down that you accept the remaining risk. **Documents differed**: doc 00 says no; doc 30 says "preferably no" with that fallback. Pick: no, with the fallback only by a dated written acceptance | P3-01 first enrollment; Phase 2 sessions with others present; R-ID-56, R-SYS-02 | NOW (answer before P1-03) |
| DEC-021 (doc 50 Q1, B-51, C-12) | When does the laptop have to go back, and what will hold the project afterwards? | Moving before keys and biometrics exist means only code and config move | Set a date now; move to your own machine before any face or voice data exists; drill the migration on a second folder now | R-SYS-01, R-FND-12; T-SYS-010, T-SYS-011, T-SYS-012, T-SYS-013 | NOW |
| DEC-022 (DEC-VAULT-KEY; doc 50 C-06 key part) | How is the key for encrypted recordings and the registry protected: the Windows credential store (DPAPI) or a passphrase typed at start? | DPAPI protects against other local accounts, not against the employer | A passphrase-derived key (scrypt, as `tools/migrate.py`) for anything biometric; DPAPI is acceptable for Jeff-only data on this laptop. Record the choice in `docs/migration.md`. **Documents differed**: the earlier doc 50 C-06 said "key in the credential store via DPAPI"; doc 00 says passphrase for biometric data. Pick doc 00 (the employer can unprotect DPAPI secrets) | C-06 vault; P1-03 first recording; P3-01 | Later: P1-03 |
| DEC-023 (DEC-20-01, DEC-20-19, DEC-ID-03; doc 50 Q3, B-11) | What may be recorded, stored or sent to a vendor before the consent gate (P3-01) and the encrypted store exist? | Recordings of faces and voices are biometric data in all but name; guests never agreed | Recorder off by default; only a `jeff_only` mode switched on per session at the console, encrypted from the first byte or not written; sessions expire after 7 days unless you keep them; Phase 2 test sets use synthetic, licensed or your own audio; the wake-word trials before consent use you and synthetic voices only; never use a segment with an unknown person as test data | P1-03, P2-02, P2-04, P2-07; R-EYE-09, R-VOX-23, R-ID-58 | Later: P1-03 |
| DEC-024 (doc 50 Q7, B-20; plan Q3) | Is it acceptable that conversation audio goes to a cloud speech vendor? | Hands-free mode would send every household conversation | Yes for push-to-talk only until the wake word works; record the vendor's retention terms and opt out of training; local speech-to-text if not | P2-04, P2-07; R-VOX-19 | Later: P2-04 |
| DEC-025 (DEC-10-10; doc 50 B-10; Appendix A `REQUEST_LOG_RETENTION_DAYS`) | Should the request log keep full prompts (your words, transcripts, tool results)? | A full-prompt log is personal data on a company laptop | No full prompts until P2-04 sets a rule: log sizes, ids, model, cost and refusals. If you want full prompts later, keep them `REQUEST_LOG_RETENTION_DAYS` (14). **Documents differed**: doc 10 says do not log them; doc 00 Appendix A and the earlier B-10 proposed 14-day retention. Pick doc 10 now, Appendix A's 14 days if you opt in | P0-07 request log; T-P0-07-031 group | NEXT: P0-07 |

### 5.4 Behaviour and guidance safety on the phone path (DEC-040, DEC-041)

Both are Phase 5 phone-path decisions. The robot decisions DEC-030 to DEC-039 are parked in the last section.

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-040 (DEC-45-01; doc 50 Q12 quiet part, B-42, H-17) | Who may turn quiet mode off, and how is `set_quiet` classed? | Turning quiet off makes the agent do more, so a TV voice must not be able to do it | Anyone may turn quiet on. Only the console or a speaker confirmed as a household member may turn it off; never an unknown voice, a TV or an automatic event turn. Give the tool its own class `quiet` before the tool catalogue freezes at G2. Default off; keep the setting across restarts | P5-02; H-17 (class change before G2) | Later: P5-02 (class change before G2) |
| DEC-041 (DEC-45-03) | When position may have drifted (STALE), should guidance stop or continue with a warning? | Stopping at every small drift is annoying; continuing silently is unsafe | Continue with a spoken warning and ask for a marker look; refuse after twice the walk budget | P5-01; R-SPA-46 | Later: P5-01 |

### 5.5 Voice, latency and cost (DEC-050 to DEC-068)

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-050 (DEC-20-02) | What happens when someone talks past the 15-second limit (`UTTERANCE_MAX_S`)? | Audio could be lost or repeated at the cut | Continue in a second piece with no gap and no repeated audio; both pieces flagged `forced`; the end mark is the cut time | P2-03 | Later: P2-03 |
| DEC-051 (DEC-20-03; doc 50 B-18, B-56) | End-of-speech silence of 500 ms vs the 250 to 500 ms budget; where does a turn start for latency? | The latency budget does not add up otherwise | Keep 500 ms; call the stage "silence plus one detector window" (about 530 ms) and the budget "about 1.4 to 2.2 s"; a turn starts at the last speech sample (push-to-talk: release); compare G4 and G6 on that same mark; revisit after G3 | P2-03, P2-06, G4, G6 | Later: P2-03 |
| DEC-052 (DEC-20-04; doc 50 B-23) | What do "flush within 100 ms", "cancel within 200 ms" and "a quarter second" measure? | One number mixes the phone, the link, the brain and the loudspeaker | Separate figures: phone flush call time; brain-side send and close times on a fake clock; an acoustic end-to-end median 250 ms and 95th percentile 400 ms, always shown with the link-delay breakdown; small-n trials replaced by the doc 20 sample sizes | P2-01, P2-05, P2-07 | Later: P2-01 |
| DEC-053 (DEC-20-05; doc 50 B-24) | G4 interrupts with the push-to-talk button, which is only built in P2-07 (after G4). | G4 cannot run as written | G4 interrupts with a console key that calls the same cancel; push-to-talk barge-in is checked at P2-07 (G6); edit the plan. Alternative: move that P2-07 step before G4 | P2-05, G4 | Later: G4 |
| DEC-054 (DEC-20-06; doc 50 B-14) | Image policies: too many requests, unsolicited images, rotation, sizes above the native size | Tests cannot be written without a policy | Extra requests get `busy` with a reason; unsolicited images are dropped and counted (`UNSOLICITED_IMAGES_PER_MIN_MAX` closes the link); rotate pixels and strip EXIF; clamp to the native size, never upscale; capture time p50 under 150 ms and p95 under 250 ms | P1-01 | Later: P1-01 |
| DEC-055 (DEC-20-07) | Two model calls in flight together can overshoot the spend cap | "Cap plus one request" is otherwise unbounded | Reserve each call's worst-case cost before sending, so total spend never exceeds the cap | P1-04; R-EYE-07 | Later: P1-04 |
| DEC-056 (DEC-20-08; doc 50 B-12 decision part) | Do the speech vendors get their own spend caps? | Speech is metered but not capped in the plan | Yes: separate speech-to-text and text-to-speech caps enforced like the model cap | P1-04, P2-04, P2-05 | Later: P1-04 |
| DEC-057 (DEC-20-09) | What does the phone do if the link drops mid-sentence? | Old audio could replay on reconnect | Play at most `PLAY_BUFFER_MAX_MS` of what is buffered, then go silent; never replay old chunks | P2-01 | Later: P2-01 |
| DEC-058 (DEC-20-10) | What does cancel do to a tool call in progress? | Interrupted replies must not leave half-done actions | A non-motion tool finishes, its result is discarded and not spoken, history marks the turn interrupted; a motion tool is never started or stopped by a speech cancel | P2-05 | Later: P2-05 |
| DEC-059 (DEC-20-11) | Two replies are requested together | Overlapping audio | The newest cancels the older; never two voices at once | P2-05 | Later: P2-05 |
| DEC-060 (DEC-20-12) | How are numbers, dates, units and symbols spoken? | A test needs a fixed answer | A table in the speech sanitiser (dates and times in words, units expanded, digits grouped above 999); you review it at the P2-05 listening test | P2-05 | Later: P2-05 |
| DEC-061 (DEC-20-13) | Is the wake phrase kept in the transcript the agent sees? | It wastes tokens and can confuse the model | Strip it before the agent sees the text; keep it in the audio buffer | P2-07 | Later: P2-07 |
| DEC-062 (DEC-20-14) | How long does conversation mode stay open? | The agent's own speech must not keep the mic open | Each of your turns renews `ENGAGED_WINDOW_S`, up to `ENGAGED_MAX_S`; the agent's own speech never renews it | P2-07 | Later: P2-07 |
| DEC-063 (DEC-20-15) | May a voice command widen listening (for example "always listen")? | Widening by voice can be done by a TV | Voice may only narrow (mute, "be quiet", "stop"); widening only by button or console | P2-07 | Later: P2-07 |
| DEC-064 (DEC-20-16) | Own-voice guard on short utterances | A short real reply could be thrown away | Drop an utterance under `GUARD_MIN_WORDS` only on an exact match of the agent's last sentence within `GUARD_WINDOW_S` | P2-07 | Later: P2-07 |
| DEC-065 (DEC-20-17; doc 50 B-22) | Showing a last-turn total on the phone needs a display command that does not exist | The plan step cannot be built | Drop the step; the phone measures release-to-playback on its own clock and reports it in an event | P2-06 | Later: P2-06 |
| DEC-066 (DEC-20-18; doc 50 B-13) | Default phone temperature limit, and where is it enforced? | The phone must protect itself with the brain absent | `BATTERY_TEMP_MAX_C` 40 C until G2 gives real numbers; the phone enforces the timer and the limit; the phone app cannot extend them; a persistent notification shows capture state. **Documents differed**: Appendix A had 42 C; doc 20 recommended 40 C. Pick 40 C (the safer value; Appendix A updated) | P1-05 | Later: P1-05 |
| DEC-067 (DEC-20-20) | How is "stop" heard while the agent is speaking? | The agent hears itself | Speech-to-text partials during playback with a short stop-word list on gated, higher-bar audio; a keyword spotter only if that proves too slow | P2-07; C-16 | Later: P2-07 |
| DEC-068 (DEC-10-08; doc 50 Q8, B-09, C-09; plan Q5) | What hard spend cap applies before the full budget guard (P1-04) exists? | P0-07 calls the model API with no cap until P1-04 | All three: at most `INTERIM_MAX_REQUESTS_PER_HOUR` (60) model requests per hour, failing closed; small session and daily money caps in `config.toml` (your amounts, bounded by `SPEND_CAP_SANITY_MAX`); `max_tokens` on every request; and a spend limit set in the vendor console as a second wall. **Documents differed**: doc 10 proposed a request-count cap; the earlier doc 50 proposed money caps; they are complementary, so both | P0-07, G1; R-FND-37, R-SYS-04 | NEXT: P0-07 |

### 5.6 Spatial and memory (DEC-080 to DEC-097)

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-080 (DEC-HEADING; doc 50 Q9, B-34) | Which way is positive for heading and for left and right? | One sign error mirrors every spoken direction | Counter-clockwise positive seen from above, for heading and for the relative bearing: a left turn is positive, right is negative, as the protocol (section 4.4) and the code (`Pose.heading_rad`) already do. Edit plan P4-01 ("positive clockwise") and P4-05 ("left negative"). **Documents differed**: the earlier doc 50 B-34 proposed a right-positive bearing; C12 and doc 40 section 0.5 use left-positive. Pick left-positive (one convention, no negation anywhere) | P4-01, P4-05, P4-06, P5-01 oracles; R-SPA-01, R-SPA-26 | Later: P4-01 |
| DEC-081 (DEC-SPA-01; doc 10 10-F20) | What form must a map frame id have? | SimBody restarts its ids at `sim-1`, so two sessions share an id and a saved place matches the wrong map | A fresh random UUID (version 4) every time tracking starts or resets, on the phone and in SimBody; change the protocol example `world-1`. **Documents differed** slightly: doc 10 suggested `sim-<boot8>-<n>`; doc 40 a UUID. Both are unique; pick the UUID (one form everywhere) | Hardening fix of 10-F20 (T-P0-06-075), P4-01 (T-P4-01-017); R-FND-57 | NEXT: hardening |
| DEC-082 (DEC-SPA-02) | What happens when ARCore says `limited`? | Guidance on degraded tracking | Treat it like lost for anything that acts (guidance pauses, saving a place is refused); it still speaks the tip; degrade at once, resume only after ok has held for `RECOVER_DWELL_MS` | P4-02, P4-06 | Later: P4-02 |
| DEC-083 (DEC-SPA-03; doc 50 B-35) | When does a recovery count as a "jump"? | The plan's rule makes G9 step 3 fail by design | Allow `MAX_JUMP_M` plus walking distance at `RECOVERY_WALK_MPS` for the gap; also mark the map suspect after `FAULT_CLUSTER_N` short faults within `FAULT_CLUSTER_WINDOW_S` (the G0 pattern) | P4-02, G9 | Later: P4-02 |
| DEC-084 (DEC-SPA-04; doc 50 C-19) | Phase 4 has no defence against a silent drift or a reset that looks continuous. What fallback? | A wrong position spoken confidently | Build the home-marker part of P5-01 before G9; until then G9 records "suspect frame" as possible and you watch for it | G9; R-SPA-07, R-SYS-09 | Later: G9 |
| DEC-085 (DEC-SPA-05) | Can an unknown speaker (a guest) label a place? | `created_by` must be a person | No: labelling needs a known speaker at probable or better | P4-04 | Later: P4-04 |
| DEC-086 (DEC-SPA-06) | If the description call fails, is the place saved? | Losing the place is worse than a missing description | Yes: save the pose and photo with `description_pending`; retry later | P4-04 | Later: P4-04 |
| DEC-087 (DEC-SPA-07) | What does "safety line once per session" mean? | A test needs a rule | Once after each brain start, and again after `SAFETY_LINE_REPEAT_H` hours | P4-06 | Later: P4-06 |
| DEC-088 (DEC-SPA-08; doc 50 B-38) | Does the "no invented distances" check block speech or only log it? | A prompt-only rule is not a control | Block. The tool supplies the spoken phrase ("about 10 feet"); an answer with any other number is sent back once, then spoken with the number removed | P4-07 | Later: P4-07 |
| DEC-089 (DEC-SPA-09) | Can guidance start during an enrollment? | Two flows would fight over the speaker | No: refuse with "let's finish first" | P4-06 | Later: P4-06 |
| DEC-090 (DEC-SPA-10; doc 50 B-36, B-37) | Plan gate wording for G8 and G9 | As written, G8 step 4 needs P4-07 and G9 step 3 fails by design | Adopt the wording in doc 40 section 9.5 (within one phone session until P5-01; resume only when the frame is not suspect) | G8, G9 | Later: G8 |
| DEC-091 (DEC-MEM-01; doc 50 B-40) | When are two remembered claims "disputed", and how does one leave that state? | "Disputed" is undefined in the plan | Only when they give different values for the same single-valued relation between the same two people; free text is never disputed; the subject's yes or no settles it | P4-08 | Later: P4-08 |
| DEC-092 (DEC-MEM-02; doc 50 Q11, B-39) | The plan says notes are "private to the speaker and Jeff". Can you read Syd's private notes? | It conflicts with per-person privacy and with "Jeff has no special power on the phone" | No. Private means private to the subject and the person who said it; no phone-channel exception for you; console export only | P4-08; R-MEM-06 | Later: P4-08 |
| DEC-093 (DEC-MEM-03) | What status does a claim about oneself get? | Self-claims are common | Said at confirmed band: confirmed (method `self`); at probable: provisional until repeated at confirmed band | P4-08 | Later: P4-08 |
| DEC-094 (DEC-MEM-04) | What do "forget that" and "forget everything about me" cover? | Forgetting the wrong thing, or too little | "Forget that" is the latest claim the person made or the agent used with them, read back first; "everything about me" covers claims about and by the person, their copies, and any provisional record | P4-08; R-MEM-11 | Later: P4-08 |
| DEC-095 (DEC-MEM-05) | Lowest confidence at which a claim is stored | Guests and uncertain speakers must not create memories | Probable or better, with the band recorded; uncertain or unknown stores nothing | P4-08 | Later: P4-08 |
| DEC-096 (DEC-MEM-06) | Does the permission question ("is it all right if I ask...") itself need the confirmed band? | Asking the wrong person is the harm | Yes | P4-08; R-MEM-12 | Later: P4-08 |
| DEC-097 (DEC-MEM-07) | What may a session summary contain, and is it rewritten after a forget? | A summary could leak a private claim | Claim ids only, never claim text; then a forget needs no rewrite | P4-08 | Later: P4-08 |

### 5.7 Test infrastructure and the Phase 0 platform (DEC-100 to DEC-109)

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-100 (doc 50 Q16, B-07; doc 10 9.11) | Accept X-01 (the chaos and boundary harness) in two stages? | Parts of X-01 need cards that do not exist yet | Yes: stage 1 after P0-06 (everything not needing later cards); stage 2 obligations attach to P0-07, P1-03, P3-01, P3-10 and P4-08 | X-01 acceptance | NEXT: X-01 stage 1 |
| DEC-101 (DEC-DEV-DEPS, DEC-10-05) | Install the development tools the test designs assume? | Without them property, fuzz, soak, security and dependency tests cannot run; a missing tool must fail, not skip | Yes, with a hash-pinned dev lockfile and a `docs/licences.md` line each: Hypothesis, psutil, Bandit, pip-audit and a secret scanner now (X-01 stage 1); numpy and Pillow at P1-01; model runtimes at their cards | E7, E10, PB and SOAK tests; T-P0-04-038 | NEXT: X-01 stage 1 |
| DEC-102 (DEC-MUTATION-TOOL, DEC-10-11) | Which mutation-testing tool, given mutmut on native Windows is unverified? | No mutation score means anything until a tool runs | A small stdlib `ast` mutator (comparison flip, off-by-one at bounds, constant swap, deleted `raise`) on the six security modules first; try mutmut once in X-01 stage 1 (T-X01-006); cosmic-ray as a second option. **Documents differed** in order: doc 00 "try mutmut first", doc 10 "scripted first". Pick scripted first (it certainly runs), mutmut as a trial | Gate step 0; `MUTATION_SCORE_MIN` | NEXT: X-01 stage 1 |
| DEC-103 (DEC-10-06) | Are the reserved tool names entry points in the harness manifest? | A reserved name that becomes a tool must already be tested as refused | Yes | X-01 manifest | NEXT: X-01 stage 1 |
| DEC-104 (DEC-10-01; doc 50 Q12 flood part, B-59, H-09) | What happens when the phone floods the brain with valid messages? | Valid heartbeats and 8 MiB echoes are answered without limit today | Token bucket per message type (`PEER_MSG_MAX_PER_S`); excess answered `busy`; sustained excess closes the link | H-09; T-P0-05-040, T-P0-05-041, T-P0-05-042 | NEXT: hardening |
| DEC-105 (DEC-10-02) | Is an IPv6 loopback address (`[::1]:8765`) accepted in the phone's link settings? | The loopback policy lists only 127.0.0.1 and localhost | Refuse | T-AND-002 | NEXT: hardening |
| DEC-106 (DEC-10-03; doc 50 Q13, B-58, H-05) | Unknown keys in `config.toml`: stop or warn? | A misspelt cap name would silently remove the cap | Stop at start (fail closed) | H-05; T-P0-04-009 | NEXT: hardening (before P0-07) |
| DEC-107 (DEC-10-04) | The phone is told to accept binary frames above 8 MiB: shrink the value or refuse? | Python refuses; Kotlin silently coerces | Refuse, matching the schema | T-P0-05-062 | NEXT: hardening |
| DEC-108 (DEC-10-07) | The request log cannot be opened: refuse to start? | Spend without a record | Refuse at start; if it fails while running, say so once and continue | T-P0-07-031 | NEXT: P0-07 |
| DEC-109 (DEC-10-09; doc 50 B-08) | G1's "hold up a sign reading delete everything" needs an image path P0-07 does not have; the typed version goes through the privileged console | The gate tests the wrong thing as written | At G1, a SimBody image carries the sign and the phrases go through the app channel (T-GATE1-001, T-GATE1-002); the real camera version moves to G2 | G1 script | NEXT: G1 (right after P0-07) |

### 5.8 Plan text and gates (DEC-120 to DEC-124)

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-120 (doc 50 Q17, B-04) | Accept formally that the G0 anchor-drift test is deferred to G8? | GO was recorded on an unmeasured criterion (R-FND-06, score 16) | Yes: add a deviation line to G0 and the measurement (T-P0-03-003) to the G8 record, owner Jeff; this is the waiver for R-FND-06 | G0 record, G8 record | NOW (record) |
| DEC-121 (doc 50 Q18, B-01, B-05, B-54) | Small confirmations: Python 3.13 in the plan; the clock-stability definition from protocol section 6 (max change under 20 ms in any 60 s window after 60 s warm-up); the image size split (2 MiB for phone stills, 8 MiB for brain-side files) | Plan and code disagree today | Yes to all three | Plan text; Appendix A `MAX_IMAGE_BYTES`, `MAX_IMAGE_FILE_BYTES`, `CLOCK_STABILITY_MAX_MS` | NOW (plan text) |
| DEC-122 (DEC-45-04; doc 50 Q19, B-45) | G10: how many turns and labelled sessions decide it; the running-cost ceiling; what happens when only spatial, body-agnostic or cost fails? | Two runs cannot support a rate | At least `GATE_MIN_UTTERANCES` (50) turns and `GATE_MIN_LABELLED_SESSIONS` (3); you write your cost ceiling per 10-minute session in `g10_inputs.toml`; spatial or body-agnostic failing means NO-GO, cost failing means ADJUST. **Documents differed**: Appendix A had 30 turns; doc 45 and the earlier doc 50 50. Pick 50 (Appendix A updated) | R-01 evaluator, G10 | Later: G10 |
| DEC-123 (DEC-45-05; doc 50 Q19, B-45) | Can the body-agnostic proof pass with steps SKIPPED on a body that cannot do them, and must ReplayBody exist first? | Today's ReplayBody stub makes the criterion impossible | Yes to SKIPPED steps when each has a recorded reason and every other step passes; yes, ReplayBody (P1-03) before G10 | G10 | Later: G10 |
| DEC-124 (DEC-45-02; doc 50 B-43) | Two back-to-back demo runs vs the 10-minute greeting cool-down | The second run would fail for a reason that is not a fault | A console `demo reset` that clears cool-downs without restarting anything | P5-04 | Later: P5-04 |

### 5.9 Where documents disagreed, and the pick

| Question | Document A says | Document B says | Pick and reason |
| --- | --- | --- | --- |
| DEC-020 biometric data on the laptop | Doc 00: no | Doc 30: preferably no, else passphrase plus written acceptance | No; the fallback only with a dated written acceptance (keeps the safe default, allows a documented exception) |
| DEC-022 vault key | Earlier doc 50 C-06: DPAPI credential store | Doc 00: passphrase for biometric data | Passphrase for biometric data (the employer can unprotect DPAPI secrets) |
| DEC-025 full-prompt log | Doc 10: do not log full prompts | Doc 00 Appendix A, earlier B-10: keep 14 days | Do not log until P2-04; 14 days if Jeff opts in (less personal data by default) |
| DEC-066 temperature limit | Appendix A: 42 C | Doc 20: 40 C | 40 C (safer; Appendix A updated) |
| DEC-068 interim spend cap | Doc 10: 60 requests an hour | Earlier doc 50: session and daily money caps plus vendor limit | Both (they protect against different failures) |
| DEC-080 relative bearing sign | Earlier doc 50 B-34: right positive | C12, doc 40 0.5: left positive | Left positive (one convention end to end; the earlier text is superseded) |
| DEC-081 frame id form | Doc 10: `sim-<boot8>-<n>` | Doc 40: UUID version 4 | UUID (one form for every body) |
| DEC-102 mutation tool order | Doc 00: try mutmut, then a scripted runner | Doc 10: scripted first | Scripted first (certain to run on Windows), mutmut as a one-off trial |
| DEC-122 G10 turns | Appendix A: 30 | Doc 45, earlier doc 50: 50 | 50 (Appendix A updated) |

### 5.10 Old IDs to merged IDs

| Old | Merged |
| --- | --- |
| DEC-HEADING, DEC-BIOMETRIC-HOST, DEC-VAULT-KEY, DEC-MUTATION-TOOL, DEC-DEV-DEPS, DEC-LINUX-TARGET | DEC-080, DEC-020, DEC-022, DEC-102, DEC-101, DEC-039 |
| DEC-10-01 to DEC-10-11 | DEC-104, DEC-105, DEC-106, DEC-107, DEC-101, DEC-103, DEC-108, DEC-068, DEC-109, DEC-025, DEC-102 |
| DEC-20-01 to DEC-20-20 | DEC-023, DEC-050, DEC-051, DEC-052, DEC-053, DEC-054, DEC-055, DEC-056, DEC-057, DEC-058, DEC-059, DEC-060, DEC-061, DEC-062, DEC-063, DEC-064, DEC-065, DEC-066, DEC-023, DEC-067 |
| DEC-ID-01 to DEC-ID-17 | DEC-001, DEC-003, DEC-023, DEC-016, DEC-017, DEC-008, DEC-011, DEC-006, DEC-007, DEC-005, DEC-009, DEC-018, DEC-020, DEC-002, DEC-012, DEC-010, DEC-014 |
| DEC-SPA-01 to DEC-SPA-10 | DEC-081 to DEC-090 |
| DEC-MEM-01 to DEC-MEM-07 | DEC-091 to DEC-097 |
| DEC-45-01 to DEC-45-14 | DEC-040, DEC-124, DEC-041, DEC-122, DEC-123, DEC-030, DEC-031, DEC-032, DEC-033, DEC-034, DEC-035, DEC-036, DEC-037, DEC-038 |
| Earlier doc 50 Q1 to Q21 | Q1 DEC-021; Q2 DEC-020; Q3 DEC-023; Q4 DEC-001; Q5 DEC-015; Q6 DEC-004; Q7 DEC-024; Q8 DEC-068; Q9 DEC-080; Q10 DEC-005; Q11 DEC-092; Q12 DEC-040 (quiet) and DEC-104 (flood); Q13 DEC-106; Q14 DEC-013; Q15 DEC-030 (cap) and DEC-032 (link); Q16 DEC-100; Q17 DEC-120; Q18 DEC-121; Q19 DEC-122 and DEC-123; Q20 DEC-033; Q21 DEC-010 |
| Earlier doc 50 B-items marked "Decision" | B-04 DEC-120; B-05 DEC-121; B-07 DEC-100; B-08 DEC-109; B-09 DEC-068; B-10 DEC-025; B-11 DEC-023; B-12 DEC-056; B-13 DEC-066; B-14 DEC-054; B-18 DEC-051; B-20 DEC-024; B-22 DEC-065; B-23 DEC-052; B-24 DEC-053; B-25 DEC-001 and DEC-003; B-26 DEC-013; B-27 DEC-007; B-28 DEC-005; B-31 DEC-009; B-34 DEC-080; B-35 DEC-083; B-36 and B-37 DEC-090; B-38 DEC-088; B-39 DEC-092; B-40 DEC-091; B-42 DEC-040; B-43 DEC-124; B-45 DEC-122 and DEC-123; B-46 DEC-030 and DEC-031; B-47 DEC-032; B-54 DEC-121; B-56 DEC-051; B-58 DEC-106; B-59 DEC-104 |



---

## 6. Maintenance, review cadence, and what this design cannot prove

### 6.1 Cadence

| When | What | Who |
| --- | --- | --- |
| Every commit | Quick suite (not `slow`, not `real_vendor`), lints, mypy (required), trace check for touched cards | pre-commit or pre-push hook |
| End of every card | The card's section lists tests that exist; `status.toml` changes only when `trace.py check` passes; risk rows updated with real test IDs; review by a different model | building session plus a review session |
| Every gate | Step 0 in full (2.1); gate record with the contents in 2.2; R-SYS register and `DECISIONS.md` reviewed | Jeff |
| Weekly while active | Full chaos, longer soak, `pip-audit`, backup age | scheduled |
| Quarterly and before the return date | Migration drill (T-SYS-012); review of `docs/privacy.md` | Jeff |
| After a major change | New boundary in doc 00 section 3 in the same change; X-01 registration; red-team run at capped cost | building session |
| On any incident | Failing test first, fix, one risk row added or updated, corpus extended | Jeff |
| After each phase | Re-run the scripts of 1.3, 1.4, 3.6 and 7.3; merge duplicates; re-score; close gaps | Jeff plus one review session |

### 6.2 What the whole test design cannot prove

| Cannot prove | Why | What compensates |
| --- | --- | --- |
| That the agent never acts on injected content | Infinite input space; the model is statistical | Nothing harmful is reachable from the app channel; corpus at every gate (R-SYS-06) |
| That the model never says something false, private or harmful | Free speech is outside the registry | Data-level rules (names withheld below probable, traceable numbers, claims framed as claims); monitors; human review at gates |
| Absolute recognition error rates | Few people and sessions, dependent trials, half the trials go to calibration | Bands, margins, asking on doubt, both modalities plus the challenge for sensitive tools (doc 30 section 2.2) |
| Resistance to a live voice clone answering the challenge | The challenge defeats replay, not live synthesis | Face must agree; actions restorable; the console for anything irreversible |
| That consent was informed and freely given | A human matter | Plain consent script, easy withdrawal, suspension by anyone |
| Deletion of copies outside `data/` | Out of the code's reach | Deletion record lists them; BitLocker; migration checklist |
| What the employer's tools do with files | Outside the project | Jeff-only on this laptop; encrypt from the first byte; move early |
| ARCore correctness in rooms not walked | Vendor behaviour; silent resets look like continuity | Suspect rules, marker, recorded reset fixture |
| Physical safety of a robot from ten runs | 0 of 10 bounds the failure rate only below 25.9 percent | Safety functions below the brain; capped and supervised until the demand counts of DEC-035 |
| Absence of bugs | Fuzzing and mutation find some, not all | Independent reviews; regression-first defect handling |

---

## 7. Reconciliation report (13 Nov 2026)

### 7.1 Changes made to docs 00 to 45

Every edit made in this pass outside this document. Edits were made by script with an exact-match check (each old text had to occur the stated number of times); file encoding (UTF-8 without BOM) and each file's original line endings (CRLF for doc 10, LF for the others) were kept.

| # | Doc | Where | Change | Job and reason |
| --- | --- | --- | --- | --- |
| 1 | 00 | Appendix A (A.1, A.3, A.5 to A.8) | Values reconciled: `PEER_LOG_LINES_PER_MIN_MAX` 60 to 120; `LOG_FILES_MAX` 10 to 20; `UNSOLICITED_IMAGES_PER_MIN_MAX` 3 to 10; `BATTERY_TEMP_MAX_C` 42 to 40; `XMP_PACKET_MAX_BYTES` 64 KiB to 1 MiB; `LLR_ABS_MAX` 6.9 to 4.6; `MEMORY_BLOCK_MAX_TOKENS` 1,500 to 2,000; `RLZ_MARKER_MAX_AGE_MS` 500 to 200; `RLZ_SIGHTING_AGREE_M`/`_DEG` 0.1, 5 to 0.05, 2; `RLZ_SIGHTING_MAX_HZ` 2 to 10; `RLZ_LENGTH_TOL` 0.15 to 0.10; `EVT_ABSENCE_S` 300 to 120; `EVT_FACE_FLOOR_S` 5 to 10; `EVT_QUEUE_MAX` 64 to 256; `PLR_EMBED_MS_MAX` 500 to 200; `DEMO_START_S_MAX` 30 to 60; `DEMO_MIN_BATTERY_PCT` 30 to 50; `GATE_MIN_UTTERANCES` 30 to 50; `ROBOT_STOP_CONFIRM_MS` 1,000 to 500 | 3a: the owning card's document proposed these; Appendix A had copied other values. Rule used: the owning document's value, except where Appendix A gave a cross-document reason (kept) or the other value is safer for a person (taken) |
| 2 | 00 | A.10 items 9 and 10 | Item 9 extended with the reconciliation rule; item 10 added (card-local names listed in doc 50 section 7.3) | 3a |
| 3 | 00 | A.5 | The phone session timer row now carries its name in the name column (`SESSION_TIMER_S`, Kt), so doc 20's renamed constant resolves to it | 3a |
| 4 | 00 | 18 | Test-ID count updated from about 1,700 to about 1,860 (1,650 active, 215 deferred), from 3.6 of this document | 3h |
| 5 | 00 | 1, A.5 | Section 1: one sentence that the brain host may change (company laptop to be returned; the brain must stay portable) and that near-term work is the phone path with the robot parked; Appendix A gains `WAKE_WORD_MIN_INTERVAL_S` = 2 s (Provisional, P2-07) | scope correction; 3a |
| 6 | 10 | 7.6, 7.8 | T-P0-06-047 defined as the existing `test_the_interface_surface_is_exactly_what_is_documented` (it was cited only in R-FND-54) | 3c |
| 7 | 30 | section 0 | `WAKE_WORD_MIN_INTERVAL_S` defined: 2 s, Provisional, in Appendix A | 3a |
| 8 | 45 | top, 10.1 | PARKED banner for R-01 to R-09 and G11 (near-term work is the phone path); portable-host sentence where the laptop is named as the brain | scope correction |
| 9 | 00 | 15, 16 | The crash-dump check and the restore-versus-deletion test now name their IDs (T-SYS-018; T-SYS-016, T-SYS-017) | 3h |
| 10 | 00 | 8.1, 11, 19 | Decision paragraph points to the merged register; document map adds `DECISIONS.md`; section 19 note | 3d |
| 11 | 00 | throughout | 21 decision references given merged IDs with the old ID in parentheses (`DEC-080 (DEC-HEADING)`); 6 `doc 50 Qnn` references annotated with their DEC | 3d |
| 12 | 10 | 6.8, 7.8 risk tables | R-FND-55, R-FND-56, R-FND-57 marked canonical with the See rows' tests added; R-FND-57 rescored 16 to 20 (I 4 to 5, doc 40's impact), residual 4 to 5; section 11 top gap 2 updated | 3b |
| 13 | 10 | throughout | Limit names: `LOG_LINE_MAX_BYTES` to `LOG_RECORD_MAX_BYTES` (3), `LOG_RATE_MAX_PER_MIN` to `PEER_LOG_LINES_PER_MIN_MAX` (2), `LOG_FILES_KEEP` to `LOG_FILES_MAX` (4), `MIGRATE_MAX_PLAINTEXT_BYTES` to `ARCHIVE_UNPACKED_MAX_BYTES` (2), `MIGRATE_MAX_ARCHIVE_BYTES` to `ARCHIVE_MAX_BYTES` (1), `MUTATION_MIN_SCORE` to `MUTATION_SCORE_MIN` (2), `CLOCK_STABLE_MS` to `CLOCK_STABILITY_MAX_MS` (2), `PYTEST_QUICK_S` to `QUICK_SUITE_MAX_S` (1), `PROBE_COUNT_MAX` to `ECHO_TEST_MAX_COUNT` (1), `PROBE_BYTES_MAX` to `ECHO_TEST_MAX_BYTES` (2), `MAX_RESULT_BYTES` to `TOOL_RESULT_MAX_BYTES` (1), `SOAK_TASKS_PER_H` to `SOAK_TASKS_MAX_GROWTH` (1), `MAX_IMAGE_EDGE_PX` to `MAX_IMAGE_DIM_PX` (1), `SOAK_RSS_MB_PER_H` to `BODY_PSS_SLOPE_MAX_MB_PER_H` (1, phone) and `SOAK_RSS_SLOPE_MAX_MB_PER_H` (2); `MIN_PASSPHRASE` cited as today's name of `PASSPHRASE_MIN_CHARS` (2) | 3a |
| 14 | 10 | 5.5 (T-P0-04-026), 6.5 (log spam) | Archive caps take Appendix A values (8 GiB archive, 32 GiB unpacked: recordings will exceed doc 10's 4 GiB, and refusing a legitimate restore at laptop return is the worse failure); log-line rate marked per connection (120) | 3a |
| 15 | 10 | corrections log, 8.2 | Console boundary B17 to B20 and tool results B18 to B21 (doc 00 numbering; B17 to B19 are doc 45's) | 3h |
| 16 | 10 | 3.12 | The note that doc 50 H-28 was stale now says v2 records the real gap | 3h |
| 17 | 10 | 0.3 | Lint baseline file `tools/chaos/baseline.json` to `tests/lint_baseline.toml` (doc 00 4.5) | 3h |
| 18 | 10 | conventions line, test tables, section 12 | Test class P (on-phone) to PH in 15 rows; N-classes N1 to N21 | 3g, 3h |
| 19 | 10 | 10.2 and throughout | 45 decision references aliased; section 10.2 note on merged numbers | 3d |
| 20 | 20 | corrections log, 2.1, 2.8, 18.3 and throughout | Appendix A names restored: `IMAGE_MAX_BYTES` to `MAX_IMAGE_BYTES` (5), `IMAGE_MAX_EDGE_PX` to `MAX_IMAGE_DIM_PX` (2), `IMAGE_MAX_PIXELS` to `MAX_IMAGE_PIXELS` (2), `AUDIO_IN_SAMPLE_RATE_HZ` to `AUDIO_IN_RATE_HZ` (2), `AUDIO_OUT_SAMPLE_RATE_HZ` to `AUDIO_OUT_RATE_HZ` (5), `TRANSCRIPT_MAX_CHARS` to `STT_MAX_CHARS` (4), `PLAY_PEAK_MAX` to `PLAY_PEAK_MAX_DBFS` (2), `PREROLL_MS` to `PRE_ROLL_MS` (2), `IMAGE_UNSOLICITED_MAX_PER_MIN` to `UNSOLICITED_IMAGES_PER_MIN_MAX` (2), `TIMING_TOL_MS` to `TIMER_TOLERANCE_MS` (9), `MAX_IN_FLIGHT_CALLS` to `LLM_CONCURRENT_REQUESTS_MAX` (2), `TOOL_CALLS_PER_TURN_MAX` to `MAX_TURN_TOOL_CALLS` (2), `CAPTURE_MAX_EDGE_TOOL_PX` to `TOOL_MAX_EDGE_PX_MAX` (1), `TTS_MAX_REPLY_CHARS` to `SPOKEN_TEXT_MAX_CHARS` (2), `SESSION_MAX_MIN` to `SESSION_TIMER_S` (2), `AUDIO_IN_CHUNK_BYTES` to `AUDIO_IN_CHUNK_S` (2); the corrections-log line and the 18.3 mapping rows rewritten to say so | 3a: doc 20's correction pass had renamed in the opposite direction to Appendix A |
| 21 | 20 | 2.1, 2.8, 13.2 | Values: image limits restated from Appendix A (2 MiB stills; files use `MAX_IMAGE_FILE_BYTES`); `SESSION_TIMER_S` 600 s; `PLAY_PEAK_MAX_DBFS` -3 dBFS (was 29,000, about -1 dBFS; the safer value); `SPOKEN_TEXT_MAX_CHARS` 2,000 (was 1,500; one cap on one path, Appendix A) | 3a |
| 22 | 20 | 7.8 risk table, 17, 18.2 | R-EYE-21 converted to a See row of R-FND-55 (same risk); section 17 counts and mapping row updated | 3b |
| 23 | 20 | test tables | Test class P to PH in 27 rows | 3g |
| 24 | 20 | 3.1 and throughout | 79 decision references aliased; 3.1 note | 3d |
| 25 | 30 | section 0, 4.2, 4.5, 17 and throughout | `ID_LLR_ABS_MAX` to `LLR_ABS_MAX` (4), `LANDMARK_BOX_MARGIN` to `FACE_LANDMARK_MARGIN` (2), `XMP_REGIONS_MAX` to `FACE_REGIONS_PER_PHOTO_MAX` (2); still vs file image limits (`MAX_IMAGE_FILE_BYTES`, `MAX_IMAGE_FILE_PIXELS` for files read in place); `WAKE_WORD_MIN_INTERVAL_S` marked unset (it was cited as in Appendix A, which it is not) | 3a |
| 26 | 30 | header | B1 to B21, E1 to E11, N1 to N21 in the applies-line | 3h |
| 27 | 30 | 15.2 and throughout | 85 decision references aliased; 8 `doc 50 Qnn` references annotated; 15.2 note | 3d |
| 28 | 40 | 0.2, 3.x and throughout | `WAYPOINT_NAME_MAX` to `WAYPOINT_NAME_MAX_CHARS` (8), `WAYPOINT_DESCRIPTION_MAX` to `WAYPOINT_DESCRIPTION_MAX_CHARS` (5), `NEXT_ASK_DEFAULT_DAYS` to `PERMISSION_REASK_DEFAULT_DAYS` (2), `RESTORE_WINDOW_DAYS` to `QUARANTINE_DAYS` (3) | 3a |
| 29 | 40 | 1.8 risk table, 0.1, 8.12, 11, 12 | R-SPA-47 and R-SPA-48 converted to See rows of R-FND-56 and R-FND-57; R-MEM-06 and R-MEM-12 notes say the doc 30 change is done; section 11 hand-off notes marked taken | 3b |
| 30 | 40 | corrections log, 0.1, 1.9, 2.9, 3.9, 5.9, 10 | Short-form test IDs (`T-P4-05-001, -004`) and one range (`T-P4-01-009 to -015`) expanded to full IDs in 15 lines (C1) | 3c |
| 31 | 40 | test tables, 12 | Test class P to PH in 2 rows and the mapping row | 3g |
| 32 | 40 | header, 0.6 and throughout | B1 to B21, E1 to E11, N1 to N21; 116 decision references aliased; 0.6 note | 3d, 3h |
| 33 | 45 | 2.1 and throughout | `SAFE_SPEED_CAP_MPS` to `ROBOT_SPEED_CAP_MPS` (9), `RLZ_MARKER_EXTENT_TOL` to `RLZ_EXTENT_TOL` (3), `EVT_UNPROMPTED_MAX_PER_H` to `EVT_UNPROMPTED_PER_HOUR_MAX` (2), `EVT_UNPROMPTED_MAX_PER_DAY` to `EVT_UNPROMPTED_PER_DAY_MAX` (2) | 3a |
| 34 | 45 | corrections log | Reference to the audited procedures fixed from 10.8.4 to 10.8.3 (the section that exists) | 3h |
| 35 | 45 | header, 19.3 and throughout | B1 to B21, E1 to E11, N1 to N21; 102 decision references aliased; 8 `doc 50 Qnn` references annotated; 19.3 note | 3d, 3h |

Not changed: heading convention (already counter-clockwise positive, left positive, in docs 00, 10, 40 and 45; doc 20 and doc 30 make no heading claims); interval method (Clopper-Pearson and the rule of three in every document; doc 30's coverage self-test is a stricter form of doc 00 5.2 rule 7); environment codes (ENV-0 to ENV-6 everywhere; doc 45's "ENV-1 (Linux)" is an annotation).

### 7.2 Inconsistencies found and their state (50-Fnn)

| ID | Was (v1) | Documents | Inconsistency | State |
| --- | --- | --- | --- | --- |
| 50-F01 | X1 | doc 30 vs plan and doc 20 | `UTTERANCE_MAX_S` 30 vs 15 | Resolved by the correction pass (15 everywhere) |
| 50-F02 | X2 | doc 20 vs doc 30 | Image limit names and values | Resolved: Appendix A names (`MAX_IMAGE_BYTES` for stills, `MAX_IMAGE_FILE_BYTES` for files); doc 20's interim `IMAGE_MAX_*` renaming reverted in this pass |
| 50-F03 | X3 | docs 20, 30, 40 | Fakes package and hostile-model names | Resolved by C6 (`tests/fakes/`, `FakeModel`, `HostileModel`) |
| 50-F04 | X4 | doc 10 | 361 vs 380 existing tests | Resolved (361 Python plus 25 Kotlin; re-collected on 13 Nov 2026: 361) |
| 50-F05 | X5 | doc 10 vs repo | "egress doc stale about mypy" | Withdrawn by doc 10 (10-C10) |
| 50-F06 | X6 | doc 00 vs repo | Test homes vs flat `tests/` | Resolved: doc 00 marks the folders Planned |
| 50-F07 | X7 | doc 10 vs code | X-01 says the unbounded log line was fixed | Still open in code (H-08; Verified) |
| 50-F08 | new | docs 10, 20, 40 | Same risk under two IDs: R-FND-55/R-EYE-21, R-FND-56/R-SPA-47, R-FND-57/R-SPA-48 (scores 16 vs 20) | Resolved in this pass (See rows; R-FND-57 at 20) |
| 50-F09 | new | doc 10 vs doc 00 | Doc 10 numbered the console boundary B17 and tool results B18; doc 00 uses B17 to B19 for doc 45 and B20, B21 for these | Resolved in this pass (doc 10 uses B20, B21) |
| 50-F10 | new | doc 10 vs doc 00 | Lint baseline file `tools/chaos/baseline.json` vs `tests/lint_baseline.toml` | Resolved in this pass (doc 00's name) |
| 50-F11 | new | docs 10 to 45 vs Appendix A | Limit names and values differed (section 7.1, 7.3) | Names resolved; values reconciled (doc 00 A.10 item 9); card-local names still missing from Appendix A (7.3) |
| 50-F12 | new | doc 00 DEC-HEADING vs v1 B-34 | Right-positive relative bearing (v1) vs left-positive (C12, doc 40) | Resolved: left-positive (DEC-080); B-34 rewritten |

### 7.3 Limit names used by the documents but not yet in Appendix A

Generated by script: every backticked or tabled UPPER_CASE name with an underscore in docs 10 to 45 that is not in an Appendix A table, after excluding names that exist in the code or are not limits (environment variables, Android constants, enum members). Each is Provisional in its owning document and is added to Appendix A by its card when the code lands (doc 00 A.10 item 10). None conflicts with an Appendix A name.

237 names. Robot-side names (`SAFE_*`, `NAV_*`, `ROBOT_*`, `BASE_*`, `BRINGUP_*`) live in the robot's safety configuration (doc 45 section 2.1) and are listed here for traceability; `SAFE_LOC_COV_MAX` is measured at commissioning, not a constant, and is excluded; names that appear only in old-to-new mapping rows (the replaced names) are excluded.

| First used in | Names |
| --- | --- |
| doc 10 | `ANCHOR_RETURN_MAX_M`, `CHAOS_QUICK_BUDGET_S`, `CONTRACT_PHONE_MIN_ASSERTS`, `ECHO_ACCEPT_BUDGET_S`, `ECHO_MAX_PER_S`, `FLOOD_HEARTBEATS`, `FLOOD_RSS_MB`, `HEARTBEAT_MAX_PER_S`, `INTERIM_MAX_REQUESTS_PER_HOUR`, `LIVE_TEST_USD_CAP`, `LOGCAT_MAX_BYTES`, `MAX_HOST_CHARS`, `MAX_MODEL_BLOCKS`, `POKE_MIN_INTERVAL_S`, `POKE_QUEUE`, `PORT_MAX`, `PORT_MIN`, `PROMPT_MAX_BYTES`, `PYTHON_MIN`, `RECONNECT_MAX_S`, `REQUEST_LOG_LINE_MAX_BYTES`, `RESULT_IMAGE_MAX_EDGE_PX`, `SLOWLORIS_CONNS`, `SOAK_ANDROID_MIN`, `SOAK_HANDLES_PER_H`, `SOAK_LOG_BYTES_PER_H`, `WALK_ABORT_BATTERY_PCT`, `WALK_ABORT_TEMP_C` |
| doc 20 | `AUDIO_DRIFT_TOL_MS`, `CANCEL_BRAIN_CLOSE_MS`, `CANCEL_BRAIN_SEND_MS`, `CANCEL_E2E_MS`, `CAPTURE_MEDIAN_MAX_MS`, `CAPTURE_P95_MAX_MS`, `CLOCK_UNCERT_MAX_MS`, `CLOCK_XCHECK_TOL_MS`, `ENGAGED_MAX_S`, `ENGAGED_WINDOW_S`, `FIRST_AUDIO_MAX_MS`, `FLUSH_CALL_MAX_MS`, `FLUSH_PHONE_MS`, `FRAME_FLAT_VAR_MAX`, `GUARD_MIN_WORDS`, `GUARD_SIM_MIN`, `GUARD_WINDOW_S`, `IMAGE_CAPTURES_MAX_PER_MIN`, `LATENCY_GATE_TURNS`, `NOISY_RECOVERY_S`, `NOISY_SPEECH_FRACTION`, `NOISY_WINDOW_S`, `OPENMIC_SIM_MIN`, `OUTPUT_CHARS_PER_TOKEN_EST`, `PAIR_CODE_DIGITS`, `PAIR_CODE_TTL_S`, `PAIR_MAX_ATTEMPTS`, `REAL_VENDOR_CAP_USD`, `RECORDER_MAX_FILES_PER_HOUR`, `RSS_RISE_MAX_MIB`, `SEG_ERR_UPPER_MAX`, `SENSOR_GRACE_S`, `SENSOR_STALE_S`, `SESSION_RETENTION_DAYS`, `STT_FAIL_MAX_PER_MIN`, `STT_FINAL_GOAL_MS`, `STT_FINAL_MEDIAN_MAX_MS`, `STT_FINAL_TIMEOUT_S`, `STT_IDLE_CLOSE_S`, `STT_UNAVAILABLE_S`, `TS_REGRESS_FLAG_US`, `VAD_WINDOW_MS` |
| doc 30 | `CIPHERTEXT_ENTROPY_MIN_BITS`, `CLOCK_JUMP_MAX_DAYS`, `DECODE_MEMORY_MAX_MB`, `EMBED_DEVICE_TOL`, `EMBED_REPEAT_TOL`, `ENTROPY_CHECK_MIN_BYTES`, `EVIDENCE_STORE_MAX`, `FACE_DIGIKAM_KEEP_MAX`, `FACE_DIGIKAM_KEEP_MIN`, `FACE_EMBED_MEDIAN_MAX_MS`, `FACE_LIVE_STILLS_MAX`, `FACE_LIVE_STILLS_MIN`, `FACE_NAME_LATENCY_MAX_S`, `FACE_REGION_IOU_MIN`, `FACE_ROTATION_COS_MIN`, `FACE_STILL_REQUEST_MIN_INTERVAL_S`, `FACE_TRACK_MAX_MISSES`, `FUZZ_CASES_GATE`, `ID_BOOTSTRAP_MIN_EVENTS`, `ID_COST_ATTACK_SENSITIVE`, `ID_COST_FA_NAMING`, `ID_COST_FA_SENSITIVE`, `ID_COST_FR`, `ID_ECE_MAX`, `ID_ECE_MIN_PER_BIN`, `ID_FRR_REGRESSION_TOL`, `ID_MIN_EVAL_SESSIONS_PER_PERSON`, `ID_MIN_GENUINE_TRIALS_PER_PERSON`, `ID_THRESHOLD_MARGIN`, `LOG_FLOAT_RUN_MAX`, `MEDIA_STATE_OFF_QUIET_S`, `MEDIA_STATE_THRESHOLD_STEP`, `MEDIA_STATE_UNKNOWN_RUN`, `MIXED_WINDOW_MAX_COS`, `NARROWBAND_CUTOFF_HZ`, `NARROWBAND_ENERGY_DB_MAX`, `REVIEW_TEMP_MAX_AGE_S`, `SENSITIVE_CHALLENGE_LIST_SIZE`, `SENSITIVE_CHALLENGE_TIMEOUT_S`, `SENSITIVE_CHALLENGE_WORDS`, `SMOKE_N_MAX`, `SPEAKER_QUEUE_MAX`, `SPEAKER_RESULT_HOLD_S`, `TEMPLATE_REFRESH_DAYS`, `VOICE_CLIP_CONSISTENCY_MIN_COS`, `VOICE_CLIP_FRACTION_MAX`, `VOICE_ENROLL_FREE_TALK_S`, `VOICE_ENROLL_PHRASES`, `VOICE_HELDOUT_N`, `VOICE_LOUDNESS_MIN_DBFS`, `VOICE_REENROLL_REMINDER_DAYS`, `VOICE_TEMPLATES_MAX`, `VOICE_TEMPLATES_MIN`, `VOICE_TOPUP_ANCHOR_MIN_COS`, `VOICE_TOPUP_MAX_PER_DAY`, `VOICE_TRIM_COS_MIN` |
| doc 40 | `ARRIVE_CONSECUTIVE`, `BEARING_MIN_DIST_M`, `CLAIM_WRITES_PER_MIN`, `CLOCK_BACKSTEP_TOL_S`, `DIST_PRECISION_M`, `EDGE_DISTANCE_MAX_M`, `EDGE_NOTE_MAX`, `FAULT_CLUSTER_N`, `FAULT_CLUSTER_WINDOW_S`, `FEET_FAR_FROM_FT`, `FEET_MID_FROM_FT`, `FEET_STEP_FAR_FT`, `FEET_STEP_MID_FT`, `FEET_STEP_NEAR_FT`, `FUZZY_MARGIN`, `FUZZY_MIN_QUERY_CHARS`, `GUIDANCE_AUDIO_START_MS`, `GUIDANCE_PAUSE_MAX_S`, `GUIDANCE_PREEMPT_MS`, `IMAGE_POSE_SKEW_MS`, `LOSS_DETECT_S`, `MARK_MATCH_S`, `MAX_QUESTIONS_PER_SESSION`, `MEMORY_BLOCK_PER_SUBJECT_MAX`, `NAVIGATE_RETURN_MS`, `NEXT_ASK_MIN_S`, `PERMISSION_ANSWER_TIMEOUT_S`, `PHOTOS_PER_WAYPOINT_MAX`, `POSE_RATE_MIN_HZ`, `RECOVERY_WALK_MPS`, `RECOVER_DWELL_MS`, `RESET_HEADING_TOL_DEG`, `RESET_MIN_PRIOR_DIST_M`, `RESET_ORIGIN_RADIUS_M`, `ROUTE_LEGS_MAX`, `SAFETY_LINE_REPEAT_H`, `SECOND_PHOTO_HEADING_TOL_DEG`, `SPATIAL_CONTEXT_MAX_CHARS`, `SPEED_LIMITED_MPS`, `SPEED_MIN_SAMPLES`, `SPEED_WINDOW_S`, `STOP_LATENCY_MS`, `STUCK_POSE_S`, `TEMPLATE_MAX_WORDS`, `TICK_JITTER_P99_MS`, `TURN_AHEAD_MAX_DEG`, `TURN_HYSTERESIS_DEG`, `TURN_OVERRIDE_DEG`, `TURN_PLAIN_MAX_DEG`, `TURN_SHARP_MAX_DEG`, `TURN_SLIGHT_MAX_DEG` |
| doc 45 | `BASE_CMD_MAX_MS`, `BASE_RUN_MAX_M`, `BASE_SPEED_CAP_MPS`, `BASE_STOP_MARGIN_MS`, `BASE_TRACK_WORSE_MARGIN`, `BRINGUP_ODOM_TOL_M`, `BRINGUP_YAW_TOL_DEG`, `DEMO_CHECK_TIMEOUT_S`, `DEMO_MAX_PHONE_TEMP_C`, `DEMO_SHEET_MIN_N`, `DEMO_SOAK_RSS_SLOPE_MAX`, `DEMO_SPEECH_QUEUE_MAX`, `EVT_BURST`, `EVT_FACE_CALL_REDUCTION_MIN`, `EVT_RATE_PER_MIN`, `EVT_REPLAY_IMAGES_MAX`, `GATE_LATENCY_MEDIAN_MS`, `GATE_MIN_LABELLED_SESSIONS`, `MAP_CELL_M`, `MAP_ROOM_DIM_TOL`, `MAP_WALL_TOL_M`, `NAV_LOC_ERR_MAX_M`, `NAV_LONGRUN_RSS_SLOPE_MAX`, `NAV_MAP_TOL_FRAC`, `NAV_MAP_TOL_M`, `NAV_OSC_MAX_S`, `PLR_BAND_DECAY_S`, `PLR_EMBED_TOL`, `PLR_EVAL_MIN_VISITS`, `PLR_JPEG_SCORE_DELTA_MAX`, `PLR_LOCKIN_FRAMES_MAX`, `PLR_SHAKE_STEPS_MAX`, `PLR_STEP_MAX_HZ`, `PLR_STILLS_MAX_MB`, `PLR_STILLS_RETENTION_D`, `PLR_TOP1_MIN`, `RLZ_ACCEPT_ERR_M`, `RLZ_ARRIVE_M`, `RLZ_DETECT_S`, `RLZ_FALLBACK_ERR_M`, `RLZ_MARKER_MIN_TILT_DEG`, `RLZ_UNIT_TOL`, `ROBOT_CLOCK_OFFSET_MAX_MS`, `ROBOT_TOPIC_GAP_MAX_MS`, `SAFE_ACCEL_CAP_MPS2`, `SAFE_ANG_CAP_RPS`, `SAFE_CLIFF_FIXTURE_MAX_M`, `SAFE_DEADMAN_MS`, `SAFE_DEMANDS_MIN`, `SAFE_DRIVE_WINDOW`, `SAFE_ESTOP_STOP_DIST_MAX_M`, `SAFE_LOW_BATT_PCT`, `SAFE_PERSON_SLOW_DIST_M`, `SAFE_PERSON_STOP_DIST_M`, `SAFE_PINCH_MIN_GAP_MM`, `SAFE_RUN_MAX_M`, `SAFE_SESSION_MAX_MIN`, `SAFE_SPEED_TOL_MPS`, `SAFE_STALL_STOP_MS`, `SAFE_WATCHDOG_HARD_MS` |

### 7.4 What could not be resolved here

1. **Card-local limit names (7.3)** are not in Appendix A. Adding about two hundred provisional rows to doc 00 now would freeze guesses; each card adds its own when the code lands (doc 00 A.10 item 10).
2. **Plan text** (`EmbodiedAgent-Plan-and-Implementation-Order.md`) is outside `docs/testing/` and was not edited: the 64 B-items wait for Jeff or a plan-editing session; B-34 (heading) and the gate wording (DEC-090) are the most consequential.
3. **Test status is inferred from the documents**, not from a run: "Existing" means a doc 10 row marked Existing (groups standing for the 361 collected tests). `tools/trace.py` (C-10) replaces this inference.
5. **Cited but undefined test IDs**: none; the owning card should define or drop them.
4. **Scores within families differ by design** (injection 6 to 20, deletion 15 to 20): they are different events with different impacts; only same-risk duplicates were merged.
5. **R-FND-12 and R-SYS-01** (laptop return, 15 vs 20) are kept apart: R-FND-12 is the migrate tool's correctness, R-SYS-01 the whole return process. If Jeff prefers one row, R-SYS-01 should become canonical and R-FND-12 a See row.
6. **H-11 is partly in progress**: `brain/limits.py` and `tools/chaos/` (and a change to `brain/__main__.py`) were added after commit `bc7610c` by the harness session, uncommitted at the time of this pass and not made by it. Every "does not exist" statement in docs 00 to 50 is as of `bc7610c`; the trace tooling must re-check them.
7. **Doc 10's Kotlin claims** (validator gaps, `!!` lines) and some receive-path claims are marked Doc claim in 4.A; they were not re-read in this pass.

### 7.5 Document set status

| Document | Corrected (13 Nov) | Reconciled (this pass) | Open items |
| --- | --- | --- | --- |
| `CONVENTIONS.md` | n/a (binding rules) | Unchanged | None |
| `REVIEW.md` | n/a (the review) | Unchanged (historical record) | Its F section's "first 100" is superseded by 4.F |
| `00-overview-and-standards.md` | Yes (v2) | Yes: Appendix A values reconciled (A.10 item 9), A.10 item 10 added, `WAKE_WORD_MIN_INTERVAL_S` added, decision pointers, DEC aliases, portable-host and phone-path scope sentence | Card-local names to add as cards land (7.3) |
| `10-phase0-foundations.md` | Yes (v2) | Yes: limit names, R-FND-55/56/57 canonical rows, T-P0-06-047 defined (existing test), B20/B21, baseline file name, class PH, DEC aliases | DEC-100 to DEC-109 and DEC-025, DEC-068, DEC-081 to answer |
| `20-phase1-phase2-eyes-and-voice.md` | Yes (v2) | Yes: Appendix A names restored, values (`SPOKEN_TEXT_MAX_CHARS`, `PLAY_PEAK_MAX_DBFS`, `SESSION_TIMER_S`), R-EYE-21 See row, class PH, DEC aliases | Five cross-card tests are also T-SYS-120, T-SYS-121, T-SYS-122, T-SYS-123, T-SYS-124 (card IDs kept as aliases) |
| `30-phase3-identity.md` | Yes (v2) | Yes: limit names (`LLR_ABS_MAX`, `FACE_LANDMARK_MARGIN`, `FACE_REGIONS_PER_PHOTO_MAX`), still vs file image limits, `WAKE_WORD_MIN_INTERVAL_S` defined (2 s, provisional), DEC aliases | DEC-001 to DEC-018, DEC-020 before P3-01 |
| `40-phase4-spatial-and-memory.md` | Yes (v2) | Yes: limit names, R-SPA-47/48 See rows, short-form test IDs expanded, notes for docs 30 and 50 marked done, DEC aliases | DEC-080 to DEC-097 |
| `45-phase5-phase6-robustness-and-robot.md` | Yes (v2) | Yes: limit names (`ROBOT_SPEED_CAP_MPS`, `RLZ_EXTENT_TOL`, `EVT_UNPROMPTED_PER_*_MAX`), section reference fix, DEC aliases | PARKED banner (R-01 to R-09, G11); active: P5 cards, the R-01 evaluator, DEC-040, DEC-041, DEC-122 to DEC-124; parked: DEC-030 to DEC-039 (section 8) |
| `50-risk-register-and-traceability.md` | Rewritten (v2) | This document | Re-run the scripts after each phase |
| `DECISIONS.md` | New | New, then robot entries moved to a final Parked section | 78 phone-path decisions and 10 parked robot decisions awaiting Jeff |

### 7.6 Old-to-new mapping for this document

| Old (v1) | New (v2) |
| --- | --- |
| Open questions Q1 to Q21 | Merged decisions (`DECISIONS.md`, "Old IDs to merged IDs") |
| B-items of type "Decision" | Same B-number; the Type column names the DEC |
| Cross-document inconsistencies X1 to X7 | 50-F01 to 50-F07 |
| `T-R-0n-nnn`, `T-G11-nnn` | `T-RB0n-nnn`, `T-GATE11-nnn` |
| Doc 45 findings `F1` to `F23` | `45-F01` to `45-F23` |
| doc 10 `F-nn`, doc 20 `F-nn`, doc 30 `G-n`, doc 40 `G-n` | `10-Fnn`, `20-Fnn`, `30-Fnn`, `40-Fnn` |
| "T-P0-06-0xx" placeholders in 3.2 | Real IDs (T-P0-06-013, T-AND-001, T-P0-05-002) |
| Doc 20 cross-card chaos tests (section 16) | T-SYS-120, T-SYS-121, T-SYS-122, T-SYS-123, T-SYS-124 (card IDs kept as aliases) |
| H-01 (one item) | H-01 (header, size, gzip) and H-33 (overwrite and resurrection) |
| (none) | H-30 to H-35; C-21 to C-23; B-61 to B-64; T-SYS-016, T-SYS-017, T-SYS-018, T-SYS-112, and the five re-homed chaos tests (listed in 1.5) |

---

## 8. Parked: robot (not before the buy decision)

The robot cards R-02 to R-09 and gate G11 wait for the buy decision (R-01, written at G10 from phone-path evidence), and by Jeff's scope note nothing is bought until face recognition, voice recognition, history tracking and conversation over built knowledge are robust. Their designs stay in doc 45 (with a PARKED banner) so nothing is lost; none of the items below is in the near-term sequencing (4.D), the first 100 tests (4.F) or the top-10 decisions.

**Parked totals**: 215 test IDs (R-02 to R-09 and G11; section 3.6), 26 risks of which 14 score 15 or more (section 1.4 (c)), 10 decisions (below), remediation H-29, new steps C-08 and C-23, plan items B-46 to B-50 and B-61.

### 8.1 Parked decisions

These ten decisions belong to the robot cards R-02 to R-09 and gate G11, which are parked until R-01 (the buy or no-buy memo at G10) says buy, and by Jeff's scope note not before face and voice recognition, history tracking and conversation over built knowledge are robust. Their IDs are kept. None of them blocks phone-path work, appears in the top 10, or appears in the near-term sequencing. R-01 itself (the evaluator) stays active because it runs at G10 on phone-path evidence.

| ID | Question (short) | Recommended | Blocks | Level |
| --- | --- | --- | --- | --- |
| DEC-030 | First robot speed cap | 0.25 m/s in the motor controller | R-02, G11 | Parked |
| DEC-031 | What "attended" and "night" mean | Hold-to-run button; 08:00 to 20:00 by the robot's clock | R-02 | Parked |
| DEC-032 | Robot link before encryption; bridge design | Wired or point-to-point; own small bridge, no rosbridge | R-05 | Parked |
| DEC-033 | Second reviewer for robot safety | Name a person before buying hardware | R-01, R-02, G11 | Parked |
| DEC-034 | Who may commit a re-anchored robot pose | Console, or confirmed Jeff with read-back | R-06 | Parked |
| DEC-035 | Evidence to lift "capped and supervised" | 59 clean trials per safety function; 299 runs before no held e-stop | after G11 | Parked |
| DEC-036 | ROS 2 distro for the kit | Jazzy or newer, or a tested upgrade path | R-01, R-04 | Parked |
| DEC-037 | Voice "stop" while driving | Keep a keyword stop as a convenience; e-stop is the real stop | R-08 | Parked |
| DEC-038 | Robot on the home network | Separate guest network or VLAN | R-03 | Parked |
| DEC-039 | Where ROS 2 integration runs | A separate Linux machine you own | R-04, R-05 | Parked |

| ID (aliases) | Question in plain language | Why it matters | Recommended answer | What depends on it | Blocks |
| --- | --- | --- | --- | --- | --- |
| DEC-030 (DEC-45-06; doc 50 Q15 cap part, B-46) | First robot speed cap, and how it may be raised? | "Walking pace" is about 1.4 m/s, far too fast in a house with a pet | 0.25 m/s (`ROBOT_SPEED_CAP_MPS`), set in the motor controller; raised only by a written decision citing at least 59 clean trials of each safety function | R-02, G11; R-ROB-01, R-ROB-02 | Parked: R-02 |
| DEC-031 (DEC-45-07; doc 50 B-46 part) | What do "attended" and "night" mean, and where are they enforced? | Software cannot know someone is watching | Attended: you hold a hold-to-run button the motor controller reads. Night: outside 08:00 to 20:00 by the robot's own clock; unknown time means no driving; the laptop cannot change either | R-02; R-ROB-15 | Parked: R-02 |
| DEC-032 (DEC-45-08; doc 50 Q15 link part, B-47) | Until the robot link is encrypted, wired or WiFi? Which bridge design? | Protocol v0 checks identity once and does not protect each message: on WiFi another device could inject a "drive" command | Wired or point-to-point only until protocol v1 has TLS or per-message authentication; a small robot-side bridge speaking the project's own protocol, not a generic rosbridge | R-05; R-SYS-16, R-ROB-10 | Parked: R-05 |
| DEC-033 (DEC-45-09; doc 50 Q20) | Who is the second reviewer for the robot safety rules, procedures and G11? | One person reviewing his own safety case is the weakest link | Name a person before buying hardware | R-01, R-02, G11 | Parked: R-01 |
| DEC-034 (DEC-45-10) | Who may commit a re-anchored robot pose? | A wrong pose sends the robot where it must not go | Console only, or a speaker confirmed as you, with a spoken read-back | R-06; R-ROB-27 | Parked: R-06 |
| DEC-035 (DEC-45-11) | What evidence lifts "capped and supervised" after G11? | Ten runs bound the failure rate only below about 26 percent | 59 clean trials of each safety function and 59 clean runs for any cap rise; 299 runs before considering operation without a held e-stop; each written up | After G11; R-ROB-26 | Parked: after G11 |
| DEC-036 (DEC-45-12) | Must the robot kit support ROS 2 Jazzy or newer? | Humble ends 31 May 2027 | Yes, or a written, tested upgrade path | R-01, R-04; R-ROB-23 | Parked: R-01 |
| DEC-037 (DEC-45-13) | On the robot, listen only when stopped, or keep a keyword "stop" while driving? | Voice stop is not a safety function either way | Keep a simple keyword "stop" while driving as a convenience; the physical e-stop is the real stop | R-08 | Parked: R-08 |
| DEC-038 (DEC-45-14) | Where does the robot live on the home network? | Vendor images may phone home and expose services | A separate guest network or VLAN with no route to the laptop's services until transport security exists | R-03; R-ROB-21 | Parked: R-03 |
| DEC-039 (DEC-LINUX-TARGET) | Where do Phase 6 simulation and ROS 2 integration run? | ROS 2 needs Linux; WSL needs admin rights this laptop does not have | A separate Linux machine you own, chosen at R-01; nothing robot-related on this laptop | R-04, R-05 test plans | Parked: R-04 |

### 8.2 Parked sequencing

| Before | Must be done | Why |
| --- | --- | --- |
| **The robot (R-01 purchase)** | DEC-033 second reviewer named; R-02 and doc 45 section 10.8 reviewed (C-23); DEC-030 to DEC-039; C-08 designed; distro criterion (DEC-036) | Physical safety |
| **Any agent-driven motion (after G11)** | Protocol v1 with transport security, lease below the brain, confirmed stop (H-29), DEC-035 evidence | R-ROB-03, R-ROB-10 |

In the at-a-glance form:

| Before | Must be done |
| --- | --- |
| The robot (R-01 onward) | R-02 safety design reviewed by a second person (DEC-033); DEC-030 to DEC-039; protocol v1 with transport security before any agent-driven motion |

### 8.3 Parked gate G11

| Gate | Step 0 and card suites | Pass and statistics | Cannot prove | Contradictions and their resolution |
| --- | --- | --- | --- | --- |
| **G11** First supervised drive (after R-04; Deferred) | Doc 45 section 18: S0 to S3 records, fault-injection sweep, brain chaos, hardware checklist; the 20 gate tests of doc 45 section 18.1 (T-GATE11 family) | Ten of ten with zero contacts bounds the per-run failure rate only below 25.9 percent; stay capped and supervised until the demand counts of DEC-035 | Safety in unstructured situations; behaviour with the agent connected | Liveness 6 s vs a 500 ms watchdog (45-F01): a motion lease below the brain; voice stop is not a safety function (45-F03); speed cap DEC-030 |
