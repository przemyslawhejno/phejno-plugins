# Batch review, wave 4

## Task 8, command line, hooks, packaging: CHANGES_REQUIRED

Scope: `task-8.diff`, including the clean-up commit e1c7843 (no findings in it). The security lens is reviewed separately. Judged from the code; tests were not re-run and no herdr command was run. The three rulings already going to the implementer are left out.

Every command of the brief's table is present with its arguments. `hooks.json`, `plugin.json`, the marketplace entry and the Suite line match the brief. Outside herdr and in other sessions the hooks print and create nothing. Paths below are relative to `asystent/`.

### Important

1. **A failing register write leaves the assistant with no waiter, silently.** `scripts/role.py:168`, `scripts/asystent.py:104`.
   `rebind_assistant` ends in `store.update(follow)`, which rewrites the register on every hook, even when nothing changes. With a full or read-only disk (or any other `OSError` there), `_hook` catches it and returns 0 with no output, in the assistant's own session.
   The waiter's failure path (`waiter._failed`) is then unreachable for a new waiter. A running waiter wakes the assistant with "a new waiter starts when this turn ends", and the next `Stop` hook starts none. `hook-session-start` also loses the digest.
   Fix: once `holds` has said yes, a failed write must not turn into "not the assistant". Catch `OSError` around `store.update(follow)` and return True, or skip the write when no field changes and also catch it. The waiter then reports the broken disk. In `commands.session_start`, do not let a failing `write_launcher` suppress the digest. Test `hook-arm` with `store._write` raising.

2. **`ack` says it acknowledged events that stay unacknowledged.** `scripts/commands.py:175`.
   `store.ack` skips wake-kind events (question, blocked, done, failed, conditions) that have no `woken` mark. The command still prints `Acknowledged up to N.`.
   The digest of `start` and of the session-start hook lists such events with their `#seq` without marking them woken. An assistant that acts on the digest and runs `ack N` is told they are done, and the waiter wakes it with them again.
   Fix: after `store.ack`, list what is left at or below N, for example `Still unacknowledged, not yet shown to you by a wake: #2, #3.`, and add a test.

3. **`note` on a closed assignment answers `Noted for A1.` and the note never reaches the digest.** `scripts/commands.py:170`.
   The brief says a note is "stored, shown in the digest", and the digest lists open assignments only. So a decision or an agreed order recorded there is gone from the assistant's memory at the next compaction.
   Fix: call `_assignment(args.aid)` first, and add `note` to `test_nothing_is_recorded_for_a_closed_assignment`.

4. **After a plugin update the running notifier keeps the old folder, and `start()` never replaces it.** `scripts/notifier.py:127` and the loop at `:164`.
   The daemon holds the lock for as long as the login lasts, so every later `notifier.start()` returns at once. Its `CHILD` path is inside the old version folder. Claude Code removes orphaned version folders some days after an update (documented behaviour, not observed here). From then on each blocked and done notification fails into `DEVNULL`.
   Fix: in the watch loop, exit when `CHILD` is no longer a file, so that the next `hook-arm` starts the new one. Alternatively, record the script path in the lock file and replace a notifier started from another path.

### Minor

- `scripts/commands.py:118`: an `approve` between `brief` and `open`, or after a failed start, is recorded but not typed, and the queued brief carries only the earlier approval. Say so in the output, for example that the session will not get this one unless `approve` is run again after `open`.
- `scripts/commands.py:74`: `is being typed right now` is also printed when the waiter typed the message and left it in `sending` for good (`flush` returns `nothing`, so `held` is None). Say "typing began and is not confirmed; it will not be retried; if it stays so, look at the tab".
- `scripts/commands.py:180`: `close` drops queued messages, possibly an approval, and prints only `A1 closed.`. Name the dropped ones.
- `scripts/commands.py:253`: a worker reporting on a closed assignment gets only `Recorded #n`. Add that the assignment is closed.
- `scripts/view.py:134`: `show` omits the last report (kind, text, file). After `ack`, the evidence file of a `done` report cannot be read from any command.
- `scripts/commands.py:220`: `Notification sent.` is printed even when `/usr/bin/python3` has no `gi`, and `start` does not say that the notifier cannot run (only `notifier.log` does).
- `scripts/commands.py:193`: prints `shows a other dialog`.
- `docs/standards.md`, `Suite time:` still reads 1.11 s and 174 tests, although the Suite line now includes asystent (277 tests, 55 s in the implementer's run).

## Re-review, fix round 1 (13eb839..abe6741): CHANGES_REQUIRED

Scope: `task-8-fix1.diff` against the findings above. The security findings are checked separately. Judged from the code; no tests re-run, no herdr command.

All 4 Important and all 8 Minor findings are ADDRESSED.

- Important 1 (register write), 2 (`ack`), 3 (`note` on closed), 4 (old notifier): ADDRESSED. A hook writes only on a change and an `OSError` keeps the role; `ack` names what is left; `note` checks the assignment; the notifier records folder and version and is replaced after proof of identity.
- Minor 1-8 (approve before `open`, `sending` wording, `close` drops, report on closed, `show` last report, no `gi`, dialog wording, Suite time): ADDRESSED.

Role and waiter in normal use: `/clear` (SessionStart `source: clear` from the same process), compaction (same id), stop and resume of the assistant (same id, old process gone) and a plugin update (same process and id) all keep the role and arm a waiter. From a Bash tool call on this machine `claude_pid()` does find the `claude` ancestor.

### New, Important (implementer's concern 2)

**After `/resume` of another conversation in the assistant's tab the old waiter keeps watching.** `asystent/scripts/role.py` (`rebind_assistant`, the `source` check), `asystent/scripts/waiter.py` (`_wanted`).
The role rightly stays with the old id, so `_wanted` stays true and the waiter goes on for up to 8 hours. Its beat makes worker reports count as watched, so the owner is not notified. If Claude Code delivers its wake into the conversation now shown (not observed), a session with no role is told to act on assistant events and to `ack` them, which is refused there; the events are marked woken and no new waiter starts. Before this round the role moved to the new id and the old waiter left, so this is new.
Fix, without depending on herdr: on a SessionStart with `source: resume` from the registered process under another id, clear `reg["watcher"]` and keep the role. The old waiter then leaves within a tick, reports notify the owner, and `/resume` back to the assistant arms a new one. Test both directions.

### Minor, not blocking

- `role.py`, `take` and `followed`: a resumed assistant whose new pane id equals the stored pane of an open assignment (ids can be reused) is silently not followed, and `start` there refuses. The refusal says to use another tab, which works.
- Implementer's concern 4 (register write fails only at the `/clear` rebind): the role is then lost silently until `/asystent:start`. Narrow enough to leave.

## Re-review, fix round 2 (abe6741..a07ff63): CHANGES_REQUIRED

Scope: `task-8-fix2.diff` against the open Important and the two Minors above, the four new Minors of `lens-security-4-fix1.md`, and the ruling on `drop`. No tests re-run, no herdr command. One probe of the store and delivery functions in a scratch state directory.

Earlier findings, all ADDRESSED:
- Important (waiter after `/resume`): ADDRESSED. `release_left` clears the watcher record, the old waiter leaves on its next loop, and `/resume` back (same id, same process) arms a new one. That `/resume` fires SessionStart with `source: resume` is not checked live.
- Minor, reused pane id: ADDRESSED. Minor, register write failing at the `/clear` rebind: ADDRESSED.
- Security new Minors 1 (withdrawn approval stays in the register), 2 (tag and pane length), 3 (waiter), 4 (`OSError` at the takeover notification): ADDRESSED.

### New, Important

**A withdrawn approval can still be typed to a worker.** `asystent/scripts/deliver.py:163` and `:172` (`_move`), `asystent/scripts/store.py:347` (`set_message`).
The guard "a message put back to `queued` after its approval was withdrawn is dropped" is in `store.set_message`. The delivery requeues through `deliver._move`, which does not call it, so the guard never runs in production. `test_a_message_put_back_after_its_approval_was_withdrawn_is_dropped` passes only because it calls `set_message`.
Sequence: the waiter claims a brief (`sending`), the assistant drops the approval message carrying the same approval, the recheck holds the delivery (draft, focus, blocked, herdr error), the brief returns to `queued` and is later typed with the withdrawn words as "Owner's approval". Reproduced in the probe: `in_force` is empty, `_next` returns the brief, and `doorbell` quotes the withdrawn approval.
Fix: apply the rule in `deliver._move` (or in one store function that both use), remove the copy from `set_message`, and test through `deliver.flush` with the drop made during the recheck.

A brief queued under the approval before the withdrawal, and not being delivered at that moment, is dropped with it. A brief or message already claimed or typed is named to the assistant.

Note for the coordinator, not a finding (outside the ruling): an approval that never became an `approval` message (given before `open`, carried by the brief only) or whose message is already typed cannot be withdrawn by any command; it stays in force until `close`.

## Re-review, fix round 3 (a07ff63..f66e437): APPROVED

Open Important (a claimed brief keeps a withdrawn approval): ADDRESSED. The rule is in `deliver._move`, through which every requeue goes, and the dead copy in `set_message` is gone. `_deliver` also looks for the withdrawal after the recheck, before typing. The new test drives `deliver.flush` through all three paths. The scratch probe repeated: both messages `dropped`, nothing next to type.

No new Critical or Important breakage in this diff. What remains, as the implementer says: text already being typed (stalled prompt) cannot be stopped, and `drop` names that message so the session can be told. No tests re-run; the live `/resume` result is the coordinator's.
