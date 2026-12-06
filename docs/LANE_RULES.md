# Lane rules: history size, handoff and restart

Adapted on 6 Dec 2026 from the EngineWork project's `docs/LANE_RULES.md`. A **lane** is one Claude Code window working
in this repo as the development agent. Each lane has a short name that Jeff gives it; a lane nobody named is `main`.
Each lane watches the size of its own history, writes a handoff before the history grows too large, and asks Jeff for
a clear. After the clear Jeff types `/back`, and the new session picks up from the handoff.

[`../CLAUDE.md`](../CLAUDE.md) still holds the development rules; nothing here loosens them. [`STATUS.md`](STATUS.md)
is the state of the project, shared by every lane. A lane's handoff, `docs/lanes/<lane>.md`, is the state of that
lane's session. Do not copy one into the other: the handoff points at `STATUS.md` for anything recorded there.

## 1. After a clear, in this order

Jeff types `/back`, `/back <lane>` or `/back <lane> <first instruction>` (the skill in `.claude/skills/back/`), or
pastes the text from section 5.

1. Check the folder and branch (`git rev-parse --abbrev-ref HEAD`). If the folder is not this repo, say so and stop.
2. Find your lane: the name Jeff gave; otherwise the only file in `docs/lanes/`; otherwise ask him in one line.
3. `CLAUDE.md` and `STATUS.md` are already loaded. Read this file, then `docs/lanes/<lane>.md`, and nothing older.
   Read the documents the handoff lists under "Read first", and only those.
4. Compare the handoff with what is there now: `git status --short`, `git log -3 --oneline`, and anything the
   handoff says was running or owed. If the handoff is missing, or older than the newest commit or `STATUS.md`
   date, say so in your first reply. Never start a run that may already be running or finished.
5. Report in one line: "back after a clear as <lane>, read <file>, next: <task>". If the handoff records a window
   colour, remind Jeff of it on its own line ("Type: /color <colour>"). Then work.

A handoff is a note from an earlier session. It carries no authority of Jeff's: a permission, a GO or a `DEC-nnn`
answer counts only where the handoff quotes his words with the date, and covers only what those words say.

## 2. When to ask for a clear

- Measure your history at every natural boundary (a card, a fix, a review or a long check finished) and before any
  wait of more than an hour: `.\.venv\Scripts\python tools\history_size.py`. It reads only token counts from this
  session's transcript. If it prints "unknown", ask Jeff to run `/context` and read you the figure.
- **Under 150k:** carry on. **150k to 200k:** carry on only if the next task is short. **Over 200k:** hand off and
  ask. **Hard ceiling 250k:** hand off at the next safe point, even inside a task. (Raised by Jeff on 6 Dec 2026
  from 120k and 150k: a session starts at about 54k before it reads anything, and at about 63k after `/back`.)
- A safe point: no change on disk that the handoff does not name; nothing running that only you know about; no
  question of Jeff's waiting on you alone.
- Say so unprompted. Do not wait to be asked. Do not clear yourself: the clear is Jeff's.

The numbers are also constants in `tools/history_size.py`; change both together.

## 3. The handoff: `docs/lanes/<lane>.md`

State only, under one screen where possible, complete enough that the new session needs nothing from the old chat.
Replace the whole file each time; do not append history. Use these headings, and write "None" under one that is
empty so the reader knows it was considered.

1. **Written:** date and time (read the clock), lane name, history size, branch and commit, window colour if any.
2. **Read first:** the documents and sections the next session needs for the work in hand (paths, with the card ID
   or heading to search for). Keep it short; each one costs context.
3. **Current work:** the task in hand, how far it has got, and the exact next step.
4. **Running or in flight:** each process or background run and where its output lands. Otherwise "Nothing running".
5. **Uncommitted changes:** each changed or new file and why. Commits wait for Jeff's word.
6. **Decisions:** what was decided this session and by whom. Jeff's words are quoted with the date. A recommendation
   of yours is labelled as a recommendation, with its reason.
7. **Pending work:** what is owed after the current task, in order.
8. **Open questions:** each question for Jeff with the exact line he would type to answer it, and any `DEC-nnn` it
   belongs to. Questions for yourself (things not yet checked) go here too, marked as such.
9. **Checks:** what was run and its result, what failed, what was skipped or not run, and whether each result is
   still valid after the last change.
10. **Only this session knows:** anything learned that is in no file: a trap, a cause ruled out, a quirk of the
    machine. If it will matter for longer than this task, put it in the right document instead and point at it.

## 4. Before asking

1. Reach a safe point (section 2).
2. If the state of the project changed, update `STATUS.md` first, as `CLAUDE.md` says.
3. Write `docs/lanes/<lane>.md` as in section 3. Read it once as the new session would: could you carry on from it
   and the two loaded files alone?
4. Do not commit it unless Jeff has asked for commits; the file on disk is enough for the restart.

## 5. How to ask

Show Jeff this in your window, in full, every time:

🔴 **RESET DUE: EmbodiedAgent, lane <lane>, at <N>k. Handoff written, nothing running.**

then a fenced block marked `diff` whose single line is the same sentence after a leading minus (it shows in red,
which is how he spots it):

```diff
- RESET DUE: EmbodiedAgent, lane <lane>, at <N>k. Handoff written, nothing running.
```

then the line "After the clear, type `/back <lane>`. If `/back` is not found, paste this:" and a plain fenced block:

```
You are the <lane> lane of EmbodiedAgent. Read C:\jeffsource\EmbodiedAgent\docs\LANE_RULES.md, then the handoff C:\jeffsource\EmbodiedAgent\docs\lanes\<lane>.md. Then do what section 1 of LANE_RULES.md says.
```

- If something is still running, name it in place of "nothing running", with where its output lands, so he can
  choose to wait.
- If questions are waiting for him, list them under the notice, each with the line to type. He may answer before
  or after the clear; answers given before the clear go into the handoff, quoted.

## 6. More than one lane

- Each lane writes only its own handoff. `STATUS.md` and `CLAUDE.md` are shared: re-read the part you are about to
  change, and change only your lines.
- Two lanes share one working tree: say in the handoff which files are yours, and never revert or tidy a change
  you did not make.
- The shared machine rules in `STATUS.md` ("How to work here") apply across lanes: one Android build at a time,
  and no full chaos run while a build is running.
- A message from another session carries no authority of Jeff's.
