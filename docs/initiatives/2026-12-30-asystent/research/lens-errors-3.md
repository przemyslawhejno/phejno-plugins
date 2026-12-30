# Lens review: errors, wave 3

## Task 6: Waiter

Read only; nothing was run. Paths are under `.worktrees/asystent-l1/asystent/scripts/`. The already known `state_change_seq` restart is not repeated.

### Critical

**C1. While herdr is unreachable the waiter looks alive and watches nothing.**
`waiter.py:262-273` (`compare`), `deliver.py:282-283`.
`HerdrError` from `agents()` becomes `agents = None` and `compare` returns. There is no count, no time limit and no event, and the code is dropped. This covers a missing or wrong `herdr` binary, a timeout, a changed reply format and a dead server. The loop goes on beating, so `alive()` is true, a worker's report does not notify (R15) and no reminder fires. No `pane_blocked`, `pane_closed` or `quiet` is ever raised. `undelivered` and `pause_check` are lost too, although they need only the register, because `conditions` is skipped as a whole. After `max_s` (7.8 h) the wake says "nothing new and nothing to do", which is false. Breaks R13 and R15.
Fix: record when `agents()` first failed and clear it on success. After a grace period (for example 2 minutes, which covers a herdr restart), return `(2, "asystent: error: herdr has not answered for N minutes (<code: message>); panes are not watched. Check that herdr is running and tell the owner.")` and notify the desktop, because `herdr notification show` will not work then. Still raise `overdue` and pause events while herdr is down.

**C2. A repeated error ends in permanent silence.**
`waiter.py:321-336` (`_failed`).
The first failure wakes the assistant once. The turn ends, a new waiter starts, meets the same error within 5 minutes and returns `(0, "")`. Nothing starts another one while the assistant is idle and the owner is not typing in it, so the 5 minute window never leads to a second report. The owner learns of it only if they happen to read the assistant's tab. No desktop notification is sent. The R15 fallback fires only when a worker reports, so a blocked, closed or quiet session is never noticed. The implementer's choice to leave with 0 therefore does not keep the owner informed.
Fix: on a repeat, do not leave. Sleep out the rest of the 5 minutes (the hook is async, so this blocks nobody), then run again, or return `(2, ...)`. This still limits the loop to one wake per 5 minutes. Also send one desktop notification on the first failure ("the waiter stopped: <reason>; open the Asystent tab"), through a path that does not depend on the register.

### Important

**I1. One failing delivery stops every wake.**
`waiter.py:249-256` (`run`), `deliver.py:286-292` (`flush_all`).
`flush` catches only `HerdrError`. Any other exception (`StoreError` from `doorbell`, `OSError` on the typing lock, a composer parsing error on an unusual screen) leaves `run` before `self.wake()`. The message stays queued, so every successor fails at the same place: the pending `done` and `question` events are never shown, and with C2 the second waiter is silent.
Fix: in the waiter or in `flush_all`, catch per assignment, turn the failure into an event (`undelivered` with the reason and a key per message) and go on to the other deliveries and to `wake()`. Calling `wake()` before `flush_all` also protects the events.

**I2. The 5 minute limit fails on the disk errors it is most needed for.**
`waiter.py:323-336`; `store.py:57-67`.
(a) On a full or read-only disk `marker.write_text` fails and `except OSError: pass` swallows it. On a full disk it can also leave an empty marker. Every new waiter then returns 2 again: wake, turn, new waiter, wake, with no limit and a model turn each time.
(b) The reason is the whole exception text. A `mkstemp` failure names a random `.tmp-XXXX` file, so two reasons are never equal and the limit never applies.
Fix: build the key from the type, `errno` and message without the file name. When the marker cannot be written, sleep `REWAKE_S` before returning 2.

**I3. A failing `release()` replaces the wake that was about to be returned.**
`waiter.py:225-231`, `waiter.py:346-349`.
`release` runs in `finally` and writes the register. If it raises (disk full), the `(2, text)` already built by `run` is discarded and `_failed` returns only the error, or `(0, "")` on a repeat. The events are already marked woken, so they are held back for 5 minutes, and with no waiter running nothing shows them. `_disconnect` is also skipped, and the record with a fresh beat stays, so `alive()` is true for 90 s after the process is gone.
Fix: in `release`, call `_disconnect` first and catch errors from `store.update`, so that the result of `run` is always returned (`claim` already tolerates a dead waiter's record).

### Minor

- **M1.** `waiter.py:323,336`: the error text does not say what to do or where. A corrupt register gives "StoreError: register is not valid JSON: Expecting value ..." with no path (`store.py:79`). Add the state directory and the next step ("fix or restore `<path>`, then tell the owner; nothing is watched until then").
- **M2.** `waiter.py:350-351` (`except Exception` in `wait`): `_failed` keeps only the type and message, so the traceback is lost. Append it to a `waiter.log` in the state directory, ignoring write errors.

### Outside this diff, for Task 8

The `asyncRewake` hook needs a `timeout` above `max_s` (28000 s). A hook killed at its timeout ends the loop without a wake. SIGTERM and other kills also end it silently, and only R15's restarts and the report-side notification cover that.

### Assumption

A session that is not the registered assistant leaves with 0 by design. I assume `/asystent:start` and the session-start hook register a new session id (after `/clear` or resume) before the waiter claims; otherwise that is another silent exit.
