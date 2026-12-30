# Batch review, wave 1

| Task | Verdict |
|---|---|
| 1, Store | CHANGES_REQUIRED |
| 2, Reading a pane | APPROVED |
| 3, herdr client and test fake | APPROVED |

Paths are relative to `asystent/`. Tasks 1 and 2 were read at `0e75e29`, task 3 at `621f5d0`. Tests were not re-run. The two Important findings were reproduced with a throwaway `ASYSTENT_HOME`.

## Task 1: Store — CHANGES_REQUIRED

### Important

1. **A crash between the two writes loses the report's effect for good.** `scripts/store.py:182-190`. The event is appended first and the register is written afterwards. If the writer dies in between, a retry with the same `key` returns the existing sequence and never applies the report. Reproduced for a `question`: after the retry the state is still `draft`, `open_questions` is `[]`, and `answer_question` would raise. Without a `key`, the register stays stale unless the report is sent again, which adds a second event.
   Fix: keep an `applied` sequence in the register. At the start of `add_event` (under the lock), run `_apply_report` for every report event with `seq > applied`, then advance it, including when the call returns early on a known `key`. Add a test that makes `_write` fail once after the append, retries, and expects the open question.

2. **A lost log tail makes later events disappear unseen.** `scripts/store.py:149-156` and `:186`. The log is not fsynced, while the register is (`_write`). After a power loss the log can be shorter than the register knows. The next event takes `max(seq in log) + 1`, a number already in `acked`, so `unacked()` hides it. Reproduced by truncating the log after `ack(1)`: a new `done` got sequence 1 and `unacked()` returned `[]`.
   Fix: `log.flush(); os.fsync(log.fileno())` in `_append_event`, and take the next sequence above the log, `reg["acked"]` and `reg["woken"]` together. Test the second with a truncated log.

### Minor

- `scripts/store.py:169`: `question` or `blocked` after `paused` leaves the old `waits_for` text on an assignment that now waits for something else. Fix: clear `waits_for` for every report kind except `paused`.

## Task 2: Reading a pane — APPROVED

No path was found where `classify` returns `empty` over a typed draft or one of the dialog fixtures, or where the permission or trust prompt returns `question`. A `question` needs `Ask ·` first and `enter to select` last in the block; the permission footer and the trust footer do not hold it.

### Minor (all fail safe; check against real screens in the end-to-end run)

- `scripts/composer.py:52-65`, `tests/fixtures/question.ansi`: the question fixture is written by hand. If the real dialog draws a full-width rule inside it, every question reads `other` and R8 answering never works. If it lists an extra free-text row such as "Chat about this" above the footer, that row is offered as an option. Capture a real `AskUserQuestion` screen as a fixture before relying on answering.
- `scripts/composer.py:92-94`: a label in the composer's top rule (believed possible for renamed sessions, not observed) makes the composer `unknown`, so delivery would stay queued. A row with more code points than the rule (combining characters) does the same: probed, gives `unknown`.
- `scripts/composer.py:30-39`: a cursor drawn in reverse video, not dim, on the first character of a suggestion reads as `draft` (probed with a synthetic row). R7 wants suggestions to count as empty. No capture of a real suggestion exists; add one.

## Task 3: herdr client and test fake — APPROVED

### Minor

- `scripts/herdr_api.py:46`, `:151`, `:173-175`: non-JSON output or a socket message without `event` raises `ValueError` or `KeyError`, which callers catching `HerdrError` will not handle. Fix: convert to `HerdrError("failed")`, or `HerdrError("events_closed")` on the socket.
- `scripts/herdr_api.py:129`: dropping gone panes depends on the message text `pane <id> not found`. The spike records only the code `pane_not_found`, and `FakeHerdr` copies the assumed text. Confirm the live message in the end-to-end run.
- `scripts/herdr_api.py:118-120`: the fallback socket path ignores `XDG_CONFIG_HOME`, which the plan uses for isolated live runs. Without `HERDR_SOCKET_PATH` this could subscribe to the default session. Fix: build the path from `XDG_CONFIG_HOME` when set.

## Task 1: re-review of fix round 1 (`0e75e29..38000ef`) — APPROVED

- Important 1 (crash between the two writes): ADDRESSED. `update()` replays report events above `applied` under the lock, before `fn`.
- Important 2 (lost log tail): ADDRESSED. The log is fsynced and the next sequence is above the log, `applied`, `acked` and `woken`.
- Minor (`waits_for`): ADDRESSED.
- Replay: one event cannot be applied twice, and replay cannot undo a later answer. The report's effects and `applied` are saved in the same atomic register write, and `answer_question` replays before it marks the answer.
- No new Critical or Important breakage in the fix diff. Tests were not re-run.
