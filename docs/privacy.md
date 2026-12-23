# Privacy: who the agent may recognise, and how to stop it

Card P3-01. Written 13 Dec 2026 for Jeff to read and edit. One page, plain words. Code: `brain/identity/`.

## What is stored

- **For each person:** a name (and how it is said), a relationship, a random id such as `p_3f9a...`, whether they
  agreed to face and voice recognition (when, how, who typed it, any witness), whether they have paused
  recognition, and whether they may be asked personal questions.
- **Faces and voices as numbers only.** A face is kept as 128 numbers from the SFace model (an "embedding"), a voice
  the same way later. No photograph and no recording is stored (Jeff's rule, 6 Dec 2026). If one ever becomes
  necessary, Jeff is told first.
- **Not stored:** anyone who has not agreed. An unknown face or voice is used in memory for the moment and never
  written down (the guest rule). Nothing goes to Claude or any other service from the registry.

## Where

- One file on this laptop: `data/identity/registry.vault`, encrypted (AES-256-GCM) with a key made from a passphrase
  Jeff types at the laptop. The passphrase and the key are never saved anywhere. The database inside exists only in
  memory while it is open; no unencrypted copy is ever written.
- When a new version of the program changes the registry's layout, it upgrades the file on the next opening and keeps
  one copy of the old file, `registry.vault.bak`, encrypted with the same passphrase. Deleting someone for good, or
  withdrawing consent, deletes that copy too, so it cannot keep what was meant to go.
- **If the passphrase is lost, the registry cannot be opened.** Re-enrolling takes minutes; that is better than
  keeping the key somewhere unsafe.
- The digiKam face numbers for Jeff and Syd (`data/faces/digikam_seed/`, extracted 13 Dec) are a separate,
  unencrypted development copy. `enrol seed` copies a selection into the registry (15 to 30 to match with, up to 60
  more kept as a test set) but does not delete the files: once both people are imported and the matcher no longer
  needs `face-check`, delete that folder.
- Each stored face number also records where it came from (digiKam or a live still), the model that made it, a short
  note (camera, pose, lighting), the date and, for live stills, a 0 to 1 quality score.
- `data/` is never committed to git. This is a company laptop: before it is returned, the data is moved and deleted
  ([`migration.md`](migration.md)).

## Pictures the agent looks at

- A picture from the camera goes to Claude only after Jeff has seen that exact picture on the laptop and typed yes to it,
  each time (13 Dec 2026). Nothing said to the body can approve one.
- Camera pictures are kept in memory for at most 10 minutes or until the session ends. The one written copy, in
  `data/look/`, exists while the question waits and is then deleted; if the program crashes in that moment, the copy
  stays until the next start of any `python -m brain` command for that setup (all but `chaos` and `profile`); a command started
  while another brain is still asking about a picture leaves that one alone. Windows' picture viewer may keep its own small preview or "recent" entry; that has not been checked.
- An approved picture stays in the conversation for up to 10 minutes and is sent again with each question in that time.
  What Anthropic keeps of it is under its own terms.

## Enrolling a face

Only at the laptop, after consent: `python -m brain enrol seed <id>` (from the digiKam numbers) or `enrol live <id>`
(the body speaks prompts and takes a few stills). A live still is measured in memory and dropped at once; no
photograph is written by either. See [`faces.md`](faces.md) "Enrolment".

## Who can be enrolled

- Only someone who is **at the laptop, in person, and says yes themselves**, with Jeff typing it at the console
  (`people consent`). The phone, speech or chat can suggest it, never record it.
- Today that is Jeff and Syd (an adult, who has agreed). Anyone else only after they read or hear the script below.
- A visitor (a guest) is never enrolled and never stored.

## Pausing and deleting

- **Pause:** anyone may say "stop recognising me" for themselves, without proving who they are. Recognition of them
  stops until the console turns it back on. (The registry flag exists now; the spoken request comes with card P3-11.)
  One use of their face numbers remains while paused: when a face is enrolled at the laptop, it is checked against
  everyone held, so that a paused person's face cannot be stored under someone else's name. A match only refuses the
  enrolment; it does not say who, and nothing about it is written down.
- **Delete:** at the laptop, `python -m brain people delete <id>`. Their data is set aside at once (no longer used)
  and can be brought back with `people restore <id>` for 30 days. After that it is deleted for good the next time
  the registry is opened, with a record that keeps only a scrambled form of the id. If the laptop's date has jumped
  forward more than 7 days, it asks first. `people purge <id>` deletes for good at once.
- Withdrawing consent for faces or voices (`people consent <id> --face no ...`) deletes those numbers at once.
- The 30-day purge runs only when the registry is next opened (any `people` command, which needs the passphrase); it
  does not happen by itself while the laptop sits unused.
- A purge also writes a scrambled form of the id to `data/identity/deletions.keyed` (no names). A migration restore
  merges that file instead of replacing it, so restoring an older backup does not bring a purged person back. A
  backup restored onto a fresh machine without that file can, so delete old backups after a purge.
- Names and ids typed in `people` commands are kept in PowerShell's command history
  (`(Get-PSReadLineOption).HistorySavePath`). To clear it: `Clear-History`, then delete or edit that file.

## The law (Arizona, USA)

Jeff lives in Arizona, USA (13 Dec 2026). **Whether any Arizona, US federal or other biometric-privacy law applies
to a household project like this has not been checked.** Several places regulate face and voice data; household use
may or may not be exempt. This page is not legal advice. If in doubt, ask a lawyer before enrolling anyone beyond
Jeff and Syd.

## Consent script

Read this to the person, at the laptop, before recording anything:

> "This is a home experiment. I'd like the computer to recognise your face, and later your voice, so it can greet you
> by name. It keeps your face as a list of numbers, not a photo, in an encrypted file on this laptop only. It is not
> sent anywhere. You can say no, and nothing changes. If you say yes, you can change your mind at any time: just say
> 'stop recognising me' to pause it, or tell me to delete it, and I will delete it at the laptop. Do you agree to
> face recognition? And to voice recognition?"

Each answer is recorded separately: `python -m brain people consent <id> --face yes --voice no --recorded-by Jeff`
(add `--witness NAME` if someone else is there). The console asks Jeff to confirm the person is present and said yes
themselves.

**To withdraw, one line:** say "Jeff, delete my face and voice data", and Jeff runs
`python -m brain people delete <id>` at the laptop.
