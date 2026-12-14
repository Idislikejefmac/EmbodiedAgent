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
- **If the passphrase is lost, the registry cannot be opened.** Re-enrolling takes minutes; that is better than
  keeping the key somewhere unsafe.
- The digiKam face numbers for Jeff and Syd (`data/faces/digikam_seed/`, extracted 13 Dec) are a separate,
  unencrypted development copy. They should move into the registry, with consent recorded, or be deleted.
- `data/` is never committed to git. This is a company laptop: before it is returned, the data is moved and deleted
  ([`migration.md`](migration.md)).

## Who can be enrolled

- Only someone who is **at the laptop, in person, and says yes themselves**, with Jeff typing it at the console
  (`people consent`). The phone, speech or chat can suggest it, never record it.
- Today that is Jeff and Syd (an adult, who has agreed). Anyone else only after they read or hear the script below.
- A visitor (a guest) is never enrolled and never stored.

## Pausing and deleting

- **Pause:** anyone may say "stop recognising me" for themselves, without proving who they are. Recognition of them
  stops until the console turns it back on. (The registry flag exists now; the spoken request comes with card P3-11.)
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
