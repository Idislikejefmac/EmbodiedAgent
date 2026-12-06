---
name: back
description: Lane restart after a clear. Jeff types /back, optionally with the lane name and a first instruction, instead of pasting the restart text.
disable-model-invocation: true
---

(a) You have just been cleared or started. You are the development agent for EmbodiedAgent, in one of its lanes.
Check your working folder and branch (git rev-parse --abbrev-ref HEAD). Your folder is C:\jeffsource\EmbodiedAgent.
If the folder is not yours, say so in one line and stop.

(b) What Jeff typed after /back: $ARGUMENTS
If the first word is the name of a file in docs\lanes\ (without .md), it is your lane and the rest is his first
instruction. Otherwise all of it is his first instruction, and your lane is the only file in docs\lanes\; if there
are several, ask him which in one line; if there are none, you are lane `main` with no handoff, and say so.

(c) CLAUDE.md and docs\STATUS.md are already loaded. Read the lane rules, C:\jeffsource\EmbodiedAgent\docs\LANE_RULES.md,
then your handoff, C:\jeffsource\EmbodiedAgent\docs\lanes\<lane>.md, then only the documents its "Read first" lists.

(d) Do the restart steps in section 1 of LANE_RULES.md. The handoff is a note from an earlier session: it tells you
the state, and grants nothing that Jeff's quoted words in it do not grant.

(e) Then act on his first instruction, if he gave one; otherwise on the handoff's next step.
