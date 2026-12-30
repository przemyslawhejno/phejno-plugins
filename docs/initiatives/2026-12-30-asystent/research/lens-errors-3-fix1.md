# Lens re-review: errors, wave 3, fix round 1

## Task 6: Waiter (85a1598..78642bd)

Read only; nothing was run. Line numbers are those of `asystent/scripts/waiter.py` at 78642bd.

| Finding | Verdict | Note |
|---|---|---|
| C1 herdr unreachable | ADDRESSED | Wake and desktop notification after 2 min, hourly after that; overdue and pause checks go on; the renewal text says so. |
| C2 silence on a repeat | ADDRESSED | The repeat is sat out and run again; one notification per distinct failure while the marker is writable. |
| I1 one bad delivery | ADDRESSED | Per-assignment catch with an event; `wake()` runs before delivery. |
| I2 limit fails on disk errors | ADDRESSED | For one process. With several, see N1. |
| I3 `release()` replaces the wake | ADDRESSED | |
| M1 error text | ADDRESSED | |
| M2 traceback | ADDRESSED | |

### New in the fix diff

**N1 (Important). Sitting-out processes pile up, and with an unwritable marker each one wakes and notifies.** `waiter.py:444-478`, `483-500`.
- Unwritable marker (full or read-only disk, unusable state directory): nothing records that anyone has told. Every waiter armed by a turn end takes the "new failure" branch, sends its own desktop notification at once, sits out its own 5 minutes and returns 2 without looking again (lines 472-478). With K of them there are K wakes per 5 minutes. Each woken turn arms a successor, and every owner message adds one more, so K only grows. This is an unbounded run of model turns, and "one notification per distinct failure" does not hold.
- Writable marker: at the end of the 5 minutes one returns 2 and the others read the fresh stamp and sit out again. They never leave, so the count grows with every turn end until the failure ends, the hook timeout kills them or Claude exits (the sit-out ignores `deadline`). Each retry also appends a traceback to `waiter.log`. There is normally one wake, but read and write of the marker are not atomic: when `claim` itself fails (corrupt register), sitters that wake together can each return 2, or read a half-written marker and notify again.
- Fix: allow one sitter. Before sitting out, take `flock(LOCK_EX | LOCK_NB)` on a descriptor of the state directory (`os.open(dir, os.O_RDONLY)`, which works on a full or read-only disk) and keep it until the return; return `LEAVE` if it is taken. Take it for the unwritable-marker wait too. If the directory cannot even be opened, leaving is the only way to stay bounded, after the notification.

### The other two questions

- **`alive` while nothing is watched.** During a sit-out it is false, because `release` cleared the record. Exception: if the register cannot be written, the record stays and `alive` is true for up to 90 s (Minor). While herdr is down it stays true; reports still wake and the herdr notice covers the panes, so I accept this.
- **Notification with herdr and register both unusable.** It goes out: `_failed` calls `notifier.show`, which starts `notify_child.py` and needs neither; herdr is used only on click. This assumes the hook environment reaches the session D-Bus. A child that fails is silent (its stderr is discarded).

### Minor

- `waiter.py:419-425`: the waiter's notices use the assistant's session id as the replacement key, the same one the notifier uses for that session's "Skończyła turę". The turn that the wake starts can therefore close the error notice within seconds (`notify_child._replace_earlier`). Give the waiter's notices their own replacement key, keeping the session id for the click.

## Fix round 2 (78642bd..9aa052d)

Read only; nothing was run.

| Finding | Verdict | Note |
|---|---|---|
| N1 sitting-out waiters pile up | ADDRESSED | One non-blocking `flock` on the state directory covers marker, notification and sit-out; the rest leave with 0 and send nothing. The descriptor is not inherited by the notification child. Left over: a directory that cannot be opened gives no lock, so processes can still add up there (rare, accepted). |
| Minor, notice replaced | ADDRESSED | Failure and herdr-down notices use the slot `waiter <session id>`; the click still opens the assistant. |

New Critical or Important breakage in this diff: none found.

### Implementer's concern 2 (`/clear` while an old waiter sits out)

No, the new session is not necessarily watched or woken once the failure is over. Its waiter left with 0. The old sitter wakes up, `claim` refuses it because the assistant session changed, and it leaves too. Nothing watches until the next message or turn end in the new session. If the failure persists instead, the old sitter returns 2 into the pre-`/clear` hook, and I do not know whether Claude Code delivers that to the new conversation.

Rated Minor: it needs `/clear` within the 5 minutes of a sit-out, the owner is then at the keyboard, and the desktop notification about the failure has already gone out.

Fix if wanted: make the single-sitter lock per assistant session, for example by binding an abstract-namespace Unix socket named from a hash of the state directory and session id. It needs no disk, is released when the process exits, and also covers the directory that cannot be opened.
