# Batch review, wave 6 (task 10: herdr plugin, commit 2fd7143)

## Task 10: CHANGES_REQUIRED

Paths are relative to `.worktrees/asystent-l1/asystent/`. Judged from the diff and code; no tests re-run, no herdr command but `--help` and `--default-config`.

### Important

1. **README toast step breaks the owner's config, and its undo leaves herdr notifications off** (`README.md:52-62`, `README.md:86`).
   - The owner's `~/.config/herdr/config.toml` already has `[ui.toast]` with `delivery = "system"` (also `[ui]`). The "add to it instead of repeating the header" note names only `[ui]` and `[ui.sidebar.agents]`, so pasting the block gives a duplicate `[ui.toast]` table.
   - `off` is herdr's default (`--default-config`). Removal says to delete "the lines you added"; deleting `delivery` does not bring back `system`, and the plugin's notifications are gone by then.
   - Fix: say to change the existing `delivery` value where `[ui.toast]` is already there, and to note the old value. In Removal: set `delivery` back to it (for example `"system"`), then `herdr server reload-config`.

2. **With no workspace open, the key does nothing visible** (`scripts/sessions.py:209-212`; report concern 1, seen live: `workspace_not_found`, visible only in `herdr plugin log list`).
   - Fix: in `open_assistant`, on `HerdrError` with code `workspace_not_found`, run `workspace create --label asystent --focus` and use its `root_pane`. Add a test with the stub answering that error to `tab create`.

3. **The key opens new assistant tabs although one is already there or on its way** (`scripts/commands.py:421-426`, `scripts/sessions.py:209-212`). Two paths:
   - After `/resume` of another conversation in the assistant's tab, `resolve` (by session id) finds nothing, so a tab is opened. Its `start` is refused because the registered process still runs (`role.take`: `not own and _running(previous)`), so it is read-only. Every further press opens one more and never goes to the assistant's tab, where the README says the fix is made.
   - A second press before the new session has run `/asystent:start` (claude starting, folder trust prompt, permission prompt) opens a second tab (report concern 2).
   - Fix: when the registered `claude` process is still running, focus its pane (`assistant["pane_id"]`) instead of opening. Remember the pane `open_assistant` created (state folder) and, while that pane exists with its start pending, focus it instead of creating another. Test both.

### Minor

- `README.md:22-28`: the herdr copy is installed and updated separately from the Claude plugin. Add that `herdr plugin update` is needed after a plugin update; an old herdr copy otherwise serves the key, the popup and the startup notifier.

### Checked, no finding

- Manifest matches the brief (ids, version, platforms, startup, action, popup size); the version equals `plugin.json` and the marketplace entry.
- `notifier --detach` goes through `start()`, which now creates the state folder (0700); herdr's copy and Claude's use the same state directory (`ASYSTENT_HOME` or default), not herdr's plugin state folder.
- `prefix+a` and `prefix+shift+a` are unbound by default and in the owner's config.
- `delivery = "off"` is offered only after a passed click test and as the owner's choice.
- `q` closes the table and the terminal mode is restored; the removed "no assistant" refusal left no dead code or test.

### Not verified (not blocking)

- The socket seen by the `[[startup]]` command: the live check proved the lock, pid and version, not `HERDR_SOCKET_PATH`. For the default session the fallback path is the same socket.
- A real Claude Code session running `claude "/asystent:start"`, and `herdr plugin install` from GitHub (nothing pushed). The report states both.

## Task 10, fix round 1 (2fd7143..7f484bc): CHANGES_REQUIRED

- Important 1 (README toast step and undo): ADDRESSED.
- Important 2 (no workspace): ADDRESSED.
- Important 3 (extra assistant tabs): ADDRESSED.
- Minor (`herdr plugin update`): ADDRESSED.

### New in this diff, Important

- **The refusal "the assistant runs in another herdr session" is not visible to the owner** (`scripts/sessions.py`, `bring_assistant`). The key runs a headless plugin action, so the `error:` line reaches only `herdr plugin log list` and the press does nothing on screen. Fix: before raising, notify the owner in Polish with `notifier.show` (as `role._tell` does; it does not depend on `[ui.toast]`), and assert the notification in `test_the_running_assistant_is_shown_whatever_conversation_its_tab_holds`.

### Checked, no finding

- Remembered pane: used only on the same socket and while the same `claude` pid is in its foreground, so an ended assistant, a reused pane and a herdr restart open a new tab; a gone pane (`pane_not_found`, closed tab seen live) does too. `role.take` drops it.
- Register: `opened` is written through `store.update` and popped inside `take`'s update callback, both under the register lock; `assistant.lock` only serialises key presses.

## Task 10, fix round 2 (7f484bc..8729a7d): APPROVED

- Important (refusal not visible to the owner): ADDRESSED. Any failure of the key run as a plugin action now sends a notification with the reason (Polish for the other-session refusal); a terminal run prints only; a failing notification changes nothing. Tested.
- No new Critical or Important breakage. The empty session id is safe in `notify_child.py`: the slot is `focus`, and a click finds no agent and does nothing.
- Not verified: the notification appearing on the owner's desktop (no notification bus in the live check, as the report states).
