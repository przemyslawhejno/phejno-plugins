# Batch review, wave 3 (Tasks 6 and 7)

Reviewed: `85a1598` (`asystent-l1`) and `f4f3a53` (`asystent-l2`). Diffs and code read; tests not re-run; no herdr command run. A trial merge of the two commits was made in a scratch clone.

| Task | Verdict |
|---|---|
| 6, Waiter | CHANGES_REQUIRED (3 Important, 1 Minor) |
| 7, Sessions and dialogs | APPROVED (2 Minor) |

The known `state_change_seq` restart collision is not repeated here.

## Task 6: Waiter

### Important 1. A report older than the last typed message still explains silence: the assistant can miss a stopped session for good

`asystent-l1/asystent/scripts/waiter.py:97-108`; meets `asystent-l2/asystent/scripts/sessions.py:94`.

`open_session` records the trust prompt with `store.add_event(aid, "blocked", ...)`. `blocked` is a report kind, so `store._apply_report` makes it the assignment's `last_report`. `_quiet_for` then returns 0 (`blocked` is in `EXPLAINED`) until the session itself reports, although the report predates the brief.

The only other safeguard is `undelivered`, whose key `undelivered:<aid>:<n>` fires once. Sequence:

1. The owner leaves the trust prompt for over 15 minutes. The assistant is woken with "not typed yet and will be retried" and acknowledges.
2. The owner accepts, the brief is typed, and it stays in `sending` (the stall seen in the spikes) or the session stops without `received`.
3. No `undelivered` (key used) and no `quiet` (synthetic report). Nothing ever wakes the assistant.

The same hole exists when a session reports `blocked` or `done`, the assistant sends a follow-up, and the session stops without acknowledging it: only the one-shot `undelivered` remains. The table also keeps showing the trust prompt under "Czeka na" until a real report.

Fix, in `_quiet_for`: a report explains silence only while nothing has been typed after it.

```python
typed = max((m.get("typed_at", 0) for m in assignment["messages"]), default=0)
explained = report and report["kind"] in EXPLAINED and report["time"] >= typed
...
since = max(since, typed)
```

Add a test: `blocked` report, a later typed message, idle for 10 minutes gives `quiet`. This narrows the brief's "unless that report is paused, blocked, done or failed".

### Important 2. One sighting of a missing session is enough, and it spends the key for good

`asystent-l1/asystent/scripts/waiter.py:68-73`.

- A single `agent list` without the session emits `pane_closed` or `changed`. While herdr restores, a partial list, or a Claude pane listed before its `agent_session` is known, gives a false wake for every open assignment (`changed` says "another session now runs in its pane"). The spikes measured the session back after one second; shorter gaps and a list without the session id were not measured.
- The key `gone:<aid>:<session>` is then used up. The session keeps its id across a herdr restart and a resume, so when it later really closes, the assistant is not woken. This needs no timing luck for a resume: close, wake, `claude --resume`, close again, silence.

Fix:

- Keep `gone_since[aid]` in the register, as `idle_since` is kept. Emit only when the session has been missing for about 30 s, and schedule the next compare for that moment.
- Emit nothing while the Claude agent in the pane has no session id.
- Clear `gone_since` when the session is found again, and put the first-missing time in the key (`gone:<aid>:<session>:<first>`), so a later closure is a new event. The brief gives the key as assignment + old session id, so this part needs a ruling.

### Important 3. The error suppression does not stop a wake loop when the disk or state directory fails

`asystent-l1/asystent/scripts/waiter.py:321-336`.

Every new waiter wakes the assistant again, and each turn end starts another, in two cases:

- The marker cannot be written (read-only file system, disk full): the `OSError` is swallowed and `(2, ...)` is returned every time. On a full disk the truncated, empty marker never matches the reason.
- The reason contains a random name. `store._write` uses `mkstemp(prefix=".tmp-")`, whose errors carry the full random path, so `previous == reason` is never true.

Fix: compare `type(error).__name__` plus `errno`, not the message; if the marker cannot be written in the state directory, write it under `$XDG_RUNTIME_DIR`, and if that fails too return `LEAVE`. Test with an error whose message differs on each call and with an unwritable marker.

### Minor 1. With no registered assistant any session becomes the waiter

`asystent-l1/asystent/scripts/waiter.py:192-194`. `not assistant or ...` lets any session claim the watcher and be woken with every event. The report says a session that is not the registered assistant leaves at once. Fix: `return bool(assistant) and assistant["session_id"] == self.session_id`.

## Task 7: Sessions and dialogs

No Critical or Important finding. Checks, order of locks and the failed-start paths match the brief; a half-open assignment (name and pane, no session id) is not reported as closed by the waiter, and a retry reuses or replaces its tab.

### Minor 1. An unnamed adopted session can get a second assignment after `/clear`

`asystent-l2/asystent/scripts/sessions.py:221-223`. The "by name and pane" check needs `agent`; hand-started sessions usually have none, so after `/clear` the pane can be adopted into a new assignment while the old one still points at it. `test_refusals` covers only the named case. Fix: also refuse when the other assignment's `pane_id` is the target's pane and its session is listed nowhere, naming `rebind`.

### Minor 2. After the merge the test repeats the composer screen builder

`asystent-l2/asystent/tests/test_sessions.py:19-20`. Task 6 moves it to `helpers.composer_screen`. Fix after the merge: `EMPTY = composer_screen()`.

## How the two fit

- Merge: one textual conflict, the import block of `asystent/scripts/deliver.py`. Keep `from contextlib import contextmanager` and `from typing import Callable, Iterator`. `view.py` and `helpers.py` merge cleanly.
- `flush_all(before_each=...)` and `typing_lock` do not interfere.
- An assignment with `session_id` None is handled (`waiter.py:68`). The one real gap between the tasks is Important 1.
- For Task 11 (unverified live): that herdr still lists the name after `agent_not_ready`. If it does not, the brief stays queued and only `undelivered` reports it, once.

## Task 6, fix round 1: scoped re-review (`85a1598..78642bd`)

Verdict: CHANGES_REQUIRED. Diff and code read, tests not re-run. The new finding was reproduced with the pure functions (`python3 -B`, nothing written to the worktree).

| Finding | State |
|---|---|
| Important 1, report older than a typed message | ADDRESSED: `_quiet_for` compares with `_typed`, and the delivery time is part of the `quiet` key |
| Important 2, one sighting and a spent key | ADDRESSED: 10 s of absence, held while the pane's Claude has no session id, episode in the key |
| Important 3, wake loop when the disk or state directory fails | NOT ADDRESSED for an unwritable marker (below); the random-path half is fixed |
| Minor 1, no registered assistant | ADDRESSED |
| `state_change_seq` restarts with herdr | ADDRESSED: the epoch in `blocked` and `quiet` keys grows on a lower number or a new socket |

The missing-session episode is kept in the register, so it survives a waiter restart and a herdr restart, does not change while the session stays missing, and is renewed only after the session has been seen again.

### Important 3, what remains

`waiter.py`, `_failed`. With a full or read-only disk `claim` fails for every waiter, so none excludes another, and the 5 minute limit of an unwritable marker lives inside one process. Each wake arms new waiters (`UserPromptSubmit` and `Stop`); each sits out its own 5 minutes, notifies and returns 2, so their number can grow with every round.

Fix: before sitting out, take `flock(LOCK_EX | LOCK_NB)` on an `os.open(state_dir, os.O_RDONLY)` descriptor, which needs no write; return `LEAVE` when another waiter holds it. Test two waiters with an unwritable marker.

### New Important: one session id in two panes wakes on every compare

`waiter.py`, `_observed`. The record is keyed by session id, and two agents can carry the same one (`claude --resume` or `--continue` of a session still open elsewhere). The second agent's lower `state_change_seq` overwrites the first's and counts as a restart, on every reading:

```
['blocked:s:1:10']
['blocked:s:2:10']
['blocked:s:3:10']
['blocked:s:4:10']
```

While either is blocked, each compare adds a new event and wakes the assistant. `stopped` is also reset on each reading, so `quiet` never fires for that session.

Fix: take one agent per key in each reading (skip a key already recorded in this pass), or key the record by session id and pane. Add a test with two agents sharing an id and different numbers.

## Task 6, fix round 2: scoped re-review (`78642bd..9aa052d`)

Verdict: APPROVED. Diff read, tests not re-run. Both reproductions repeated on a scratch copy of `9aa052d`.

| Finding | State |
|---|---|
| Waiters multiplying on a full or read-only disk | ADDRESSED: one non-blocking `flock` on the state directory covers the whole handling of a failure. With the directory read-only, a second process did not get the lock while the first held it |
| One session id in two panes | ADDRESSED: the record and the `blocked` and `quiet` keys use session and pane. Four readings gave each blocked pane one key, unchanged |

No new Critical or Important finding in this diff. The limits the implementer lists under "What remains" are accurate; none of them can loop on a full disk.
