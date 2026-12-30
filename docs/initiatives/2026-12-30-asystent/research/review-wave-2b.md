# Batch review, wave 2b: tasks 4 and 5

By reading `task-4.diff` and `task-5.diff` (commits up to `5d01806`); no test was run and nothing below was reproduced. Paths are relative to `asystent/`. Findings of `lens-security-2.md` are not repeated.

| Task | Verdict | Critical | Important | Minor |
|---|---|---|---|---|
| 4 Delivery with guard and queue | CHANGES_REQUIRED | 0 | 1 | 1 |
| 5 Progress table and digest | CHANGES_REQUIRED | 0 | 2 | 2 |

## Task 4: CHANGES_REQUIRED

The doorbell forms, the order inside `flush`, the claim before typing, the `stalled` handling and the queue-time approval copy match the brief and the added requirements. The tests cover the brief's list and none was weakened.

### Important

1. **A message added to a closed assignment is queued and then lost without a word.** `scripts/store.py:261` (`add_message`), `scripts/deliver.py` `_next` and `overdue`.
   `add_message` does not look at the assignment's state. After `close_assignment`, a new message is stored as `queued`; `_next` never picks it, `flush` answers `nothing`, `flush_all` skips it and `overdue` excludes the whole assignment. Nobody is ever told. A `send` or `approve` on a closed assignment (Task 8) would look accepted. `tests/test_deliver.py:281` asserts exactly this silence.
   Fix: `add_message` raises `StoreError(f"{aid} is closed")` for a closed assignment, writing nothing. Change the test to expect the error, and keep its other assertions on the message sent before the close.

### Minor

- `scripts/deliver.py:64,114,129`: `held:unknown` means both "still queued, will be retried" (failure before typing) and "left in `sending`, never retried" (failure after). A caller that reports "held" will promise a retry that never comes; only `overdue` shows it, 15 minutes later. Fix: say so in `flush`'s docstring, and have Task 8 read the message state before wording the result.

## Task 5: CHANGES_REQUIRED

Columns, `Ciebie (n)`, `nieprzejęta`, `(stary)`, `sesja zamknięta`, closed assignments left out, the digest's contents and the length limit match the brief.

### Important

1. **A live dialog is hidden by any other thing the assignment waits for.** `scripts/view.py:77-86` (`_waits_for`).
   `okno w sesji` is the last fallback. A session with an open question keeps working (R11) and may then stop at a permission prompt: the table shows `Ciebie (1)` only. The same happens with a `paused` or `blocked` report text. The session is stuck and "Jaki progress?" does not show it.
   Fix: when `live` has status `blocked`, always show `okno w sesji`, together with the question count when there is one (for example `okno w sesji, Ciebie (1)`), ahead of report texts. Add a test with an open question and a `blocked` pane.

2. **Accumulated notes can push every unacknowledged event out of the digest.** `scripts/view.py:165-202` (`SECTIONS`, the claim loop).
   Notes claim room before events and only grow while assignments stay open (R18 records each technical decision). The notes loop has no `break`, so smaller older notes also fill the remaining gaps. A few dozen notes leave no room for even the newest `done`, `failed` or `blocked` report, with its evidence file. The later `ack <seq>` of a newer event also acknowledges the unseen ones that had already woken the assistant. The line then says "oldest unacknowledged events left out" when all of them are.
   Fix: events that need action (`store.WAKE_KINDS`) claim room before notes (after questions and approvals), newest first; other events may stay last. Add a test with enough notes to fill the limit that still expects the newest `done` event.

### Minor

- `scripts/view.py:193-200`: for notes, a long newer entry is skipped while older shorter ones are kept, yet the line says "oldest notes left out". A superseded `order` note can then stand alone. Fix: `break` for `notes` as for `events`.
- `scripts/view.py:131-138` (`_short_table`): rows are cut from the end, so the newest assignments go first, even with open questions, while finished ones stay; the 3000 cap applies even when the other sections are short. Fix: drop `nieprzejęta`, `done` and `failed` rows before rows that wait for the owner.

## Task 4: re-review of fix round 1 (`5d01806..0de3db7`)

Scoped to `task-4-fix1.diff`; by reading only. The security findings are checked by another reviewer.

- Important 1 (message added to a closed assignment): **ADDRESSED**. `add_message` raises `StoreError("<aid> is closed")` before writing the register or the file, and a test covers all four kinds. The silent-loss line in `test_deliver.py` is gone; its other assertions stay, and `test_a_message_put_back_after_the_close_is_never_typed` keeps the closed check in `_next` covered.
- Minor (`held:unknown` docstring): **ADDRESSED**.

New Critical or Important breakage: none found. Tests were not weakened: the changed assertions are replaced by equal or stronger ones, and the lock dropped from `test_two_processes_type_once` is now proven by `test_two_assignments_of_one_session_take_turns`.

New Minor: the check before `enter` (`scripts/deliver.py`, `_settle`) now also returns `held:focused`, `held:blocked`, `held:changed` or `held:gone` with the message left in `sending`, never retried (`held:draft` already did). The docstring and the implementer's note for Task 8 name only `held:unknown`. Fix: word both as "after any `held:` result, read the message state". `overdue` still reports such a message after 15 minutes.

## Task 5: re-review of fix round 1 (`0de3db7..bd05ada`)

Scoped to `task-5-fix1.diff`; by reading only.

- Important 1 (dialog hidden): **ADDRESSED**. A `blocked` pane always shows `okno w sesji`, with the question count when there is one.
- Important 2 (notes push events out): **ADDRESSED**. Events in `store.WAKE_KINDS` claim room after questions and approvals and before notes; a test covers it.
- Minor (notes break): **ADDRESSED**.
- Minor (table cut order): **ADDRESSED**. `nieprzejęta`, `done` and `failed` rows go first, rows waiting for the owner last.

New Critical or Important breakage: none found. Every section with anything left out still gets a line with the count (wake events are counted within the events line). The digest stays under 6000: an item is kept only if the whole text stays below the limit, and the text with nothing chosen (table up to 3000 plus four short lines with assignment ids) is well below it at any realistic number of assignments. The changed test assertions follow the new wording; none is weaker. The `asystent show <aid>` pointer depends on Task 8 adding the command.
