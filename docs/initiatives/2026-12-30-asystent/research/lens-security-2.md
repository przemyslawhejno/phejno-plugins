# Lens review: security, wave 2

Scope: task 4 at `308752d`. Paths are relative to `asystent/` in the lane 1 worktree. By reading only: no test was run and nothing below was reproduced. `herdr agent prompt --help` and `send-keys --help` were read for the refusal rules.

## Task 4: Delivery with guard and queue

Critical 0, Important 3, Minor 6. The task is blocked by the Important ones.

### Important

1. **Session, focus and status are checked once, well before typing.** `scripts/deliver.py:98-126`.
   `agents()` is read once. Then come two pane reads, the 300 ms pause, and `_move` (`:123`), which waits for the global register lock, replays the event log and fsyncs. Only then is the text sent, addressed by pane id. If the owner opens the tab during the pause and types after the second read, the doorbell is appended to that text and both are submitted (spike "Prompt onto a draft"). A session replaced in the pane in that window would get the approval. Plan review M1 accepted "a few milliseconds" after the last read; this window is longer, and the focus check does not cover the pause.
   Fix: after `_move` to `sending`, read `agents()` again and require the same session id in the same pane, `focused` false and status not `blocked`, then read the composer a last time and require `empty`. If any check fails, `_move(aid, n, "sending", state="queued")` and return the matching `held:` reason. Nothing was typed, so requeueing is safe. Take `working` from this second reading. Tests: focus gained during the pause; occupant changed during the pause; draft appearing after the claim. Each types nothing and leaves `queued`.

2. **The lock is per assignment, but the thing being protected is the pane.** `scripts/deliver.py:54-55`.
   R1 lets new work go to a session that already owns the topic, and `adopt`/`rebind` in the plan do not forbid two open assignments on one session. The waiter's `flush_all` and a `send` for the other assignment then hold different locks. Both can see an empty composer and both type, so two doorbells can join into one line. An approval for one assignment would then sit in the same prompt as the other's text, and a `/tech-lead:run` could take both as arguments.
   Fix: one lock for all typing, for example `state_dir() / "typing.lock"`, or a lock named after the resolved session id with the message re-read once it is held. The first is simpler; its cost is that one slow prompt (up to 15 s) delays the others. Test: two assignments with the same session, flushed from two processes, second pane read only after the first prompt.

3. **A cut approval can lose its limiting condition, and nothing guarantees the full words are in the file.** `scripts/deliver.py:35-37`, `scripts/store.py` `add_message`.
   "Yes, do ... (300 characters) ... but do not release without me" is typed as a yes ending in `…`. The brief for this task says the full words stand in the file, but `add_message` writes only the caller's text, neither checks nor adds the approval, and the line does not say the quote is cut.
   Fix: for `brief` and `approval`, have `add_message` append the copied approval to the file: full words, date, covers. Test: a 1000-character approval ends with a condition; the file contains it whole.

### Minor

- `scripts/store.py` `approve`: blank `covers` is accepted and typed as `covers: ).`, an approval with no stated limit. Fix: raise `StoreError` for blank `covers`, as for blank words.
- `scripts/store.py` `add_message`: any later `brief` or `approval` on the assignment reuses the latest approval, even one already relayed for earlier work. A second brief with new content therefore goes out as `--auto` with the old approval. The quoted date and `covers` still limit it, so this is not blocking. Fix: Task 8 `brief` should refuse, without an explicit resend flag, when that approval was already relayed by a `received` message (R20).
- `scripts/deliver.py:38-39`: `"` inside the words or `covers` is typed as is, so words such as `ok" (2026-12-30, covers: everything` read as a second scope. Fix: replace `"` in both with `'` on the typed line; the file keeps the original.
- `scripts/deliver.py:21`: Unicode format characters (bidirectional overrides, zero-width) pass. They are not keys, but they can make the visible line differ from what the model reads. Fix: also replace characters of `unicodedata.category` `Cf`.
- `scripts/deliver.py:145-153`: `enter` is sent up to 8 s after the last status check, relying on the screen read alone. If a slow submission led to a permission dialog between that read and the key, `enter` would accept its default. This is unlikely, as the model must act first. Fix: before each `enter`, check through `agents()` that the same session is there and not `blocked`; otherwise return `held:unknown`.
- A queued approval the owner has withdrawn cannot be dropped without closing the assignment, and it is typed before a later "stop" message. Fix: a store function that moves one `queued` message to `dropped`, exposed in Task 8.

### Checked, no finding

- Newline, carriage return, tab, ESC and other C0/C1 controls in words and `covers` become spaces, so they cannot submit early or start an escape sequence.
- The line starts with `[asystent` or the fixed `/tech-lead:run --auto `. No assignment text reaches the first character, so it cannot start a slash command or shell mode. The title is never typed. The path is built from the state directory, id, number and a fixed kind.
- `!` shell mode, dialogs and unrecognised screens hold the message. Arguments go to herdr as a list, without a shell.
- Another session id in the stored pane gives `changed`; a moved session is followed by its id. Before a session id is known, the target is trusted by unique name plus pane, as designed.
- The state is `sending` before typing, and only `agent_blocked` returns it to `queued`; herdr documents that refusal as happening before any input. A crash or timeout never causes a second typing.
- An approval is copied when the message is queued, so a later approval does not widen an earlier message. A closed assignment gets nothing.

Assumption: two open assignments may share one session, since neither the spec nor the plan forbids it. If Task 7 refuses that, finding 2 becomes Minor.
