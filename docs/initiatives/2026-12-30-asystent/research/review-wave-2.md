# Batch review, wave 2

Scope: Task 13 (`c74a53a`, `983b7e4`) and the follow-ups `5d29577` (Task 2/3) and `a41e83c`. Diffs and code read; tests not re-run; no herdr command, no notification. Paths are under `.worktrees/asystent-l2/asystent/`.

| Task | Verdict |
|---|---|
| 13 Clickable notifications | CHANGES_REQUIRED |
| 2 follow-up (`a41e83c`, tests on captured dialogs) | APPROVED |
| 3 follow-up (`5d29577`, client robustness) | APPROVED |

## Task 13: CHANGES_REQUIRED

Spec R28, the rulings (PyGObject child, `blocked` and `done` only, one socket, `error:` without `gi`), the reconnect and resubscribe paths and the click lookup by session id match. The title is not read as markup and the body is escaped. No test can reach the real session bus or the real herdr: every test sets a fake `DBUS_SESSION_BUS_ADDRESS`, `HERDR_BIN_PATH`, `HERDR_SOCKET_PATH` and `ASYSTENT_HOME`.

### Important

1. **Waiting children accumulate** (`scripts/notifier.py:33-40`, `scripts/notify_child.py:41-69`). Every `blocked` or `done` starts a new `/usr/bin/python3` with `gi` that lives until a click, a close or 12 h; nothing replaces the previous one for the same session.
   - GNOME Shell does not limit this. In the installed 50.1 `notificationDaemon.js`, a sender with no app (no `Herdr.desktop`, no window) gets its own source keyed by `pid + appName`, so the limit of 10 per source never applies, and an unclicked, uncleared notification is never reported closed.
   - Measured: 28 MB max RSS for such an interpreter. With 10 sessions, 200 turns ending while the owner is away means 200 processes (up to about 5 GB RSS; less in private memory) and 200 tray entries, mostly stale.
   - Fix, in the child only: own a bus name per session (for example `pl.hejno.asystent.s<sha1 of session id>`) with `ALLOW_REPLACEMENT | REPLACE`; on name lost, call `CloseNotification(id)` and quit. This leaves at most one child and one entry per session, also across notifier restarts and for other callers of `show`. Test: a second `show` for the same session ends the first child and closes its notification (the fake server needs `CloseNotification`).

### Minor

1. `scripts/notifier.py:78-86`: `subscribed` is never pruned. If herdr gives a later pane the id of a closed one (not verified), it gets no status subscription and its notification waits for another event, up to 1 h. Fix: after computing the current Claude panes, `subscribed &= current` before looking for new ones.
2. `scripts/notifier.py:142-145`: only `HerdrError` is survived. `OSError` from `Popen` in `show` (fork or memory failure, more likely with Important 1) ends the notifier; so does the `KeyError` in Task 3's `agents()` (`scripts/herdr_api.py:64`) on empty output with exit 0. Fix: catch `OSError` around `show` in `show_due`; raise `HerdrError` from `agents()` when the key is missing.
3. `scripts/notifier.py:50-63`: `seen` is rebuilt from the current list only, so a session missing from one read (possible while herdr is restoring after a restart) is notified again when it returns as `blocked` or `done`.
4. `tests/test_notifier.py:200-208`: the pane does not move between the notification and the click, so the test would also pass if the pane were resolved when the notification is sent. Fix: call `set_agents` with a new pane id after `show`, before `signal(CLICK)`.
5. Plan, Task 13 (`plan.md`): the Files line names `tests/fake_desktop.py`, which does not exist (the fake is inline in `test_notifier.py`), and Step 1 still describes `notify-send` and `gdbus`. Update the plan.

Not proven by any test, left to the owner's click check (Step 6): that GNOME Shell's token raises Ptyxis. The installed Shell source does emit `ActivationToken` and `ActionInvoked` for a `default` action.

## Task 2 follow-up (`a41e83c`): APPROVED

The captured fixtures replace the hand-written one, which is removed with no reference left. `edited()` now fails when a mutation does not apply, so the tests are stronger. No findings.

## Task 3 follow-up (`5d29577`): APPROVED

Unparsable CLI output and socket lines, one deadline per `Events.next`, and the XDG socket fallback are each covered by a test against the fake. One gap, the missing-key case in `agents()`, is listed as Task 13 Minor 2.

## Task 13, scoped re-review of fix round 1 (`983b7e4..59c175a`): APPROVED

Fix diff and the implementer's evidence read; tests not re-run; no herdr command, no notification.

| Finding | Status |
|---|---|
| Important: waiting children accumulate | ADDRESSED: one child and one entry per session; sessions no longer multiply by turns |
| Minor 1: `subscribed` never pruned | ADDRESSED |
| Minor 2: `OSError` and `KeyError` end the notifier | ADDRESSED |
| Minor 3: a briefly missing session is notified again | ADDRESSED |
| Minor 4: the click test does not move the pane | ADDRESSED |
| Minor 5: plan text | left to the coordinator; `tests/fake_desktop.py` now exists |

No new Critical or Important breakage.

The replacement, checked by reading `notify_child.py`:

- The old child closes only the id its own `Notify` returned, so it cannot close the new notification. A `NameLost` that arrives before that reply waits for the main loop, when the id is set.
- A click cannot focus the wrong session: both children hold the same session id. A click on the old entry in the milliseconds between `NameLost` and its close can be lost; the new notification for the session is being shown then. Not significant.
- A hung old child does not delay the new one: the bus daemon moves the name itself (tested under `SIGSTOP`). The old entry stays until that child runs again.

Still unproven against the real GNOME Shell: replacement and `CloseNotification`.
