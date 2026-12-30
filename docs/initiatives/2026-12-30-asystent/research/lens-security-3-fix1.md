# Lens re-review: security, wave 3, task 7, fix round 1

Scope: `f4f3a53..d9d47e4`, `asystent/scripts/{sessions,composer}.py`, against `lens-security-3.md` and Minor 1 of Task 7 in `review-wave-3.md`. By reading only; tests were not re-run. Line numbers are those at `d9d47e4`.

**Verdict: APPROVED. All findings are addressed. No new Critical or Important breakage.**

## Important

1. **`rebind` to any free session: ADDRESSED.** `sessions.py:129-153`. It needs an earlier session, no other live session of the assignment, the same id, pane or name, and a cwd inside the project; a missing cwd refuses.
   - Reused pane: a stranger in another folder is refused. A new Claude in the same pane and the same project still passes. herdr shows nothing that tells it from `/clear`, so this is the accepted remainder: Task 9 must have the assistant confirm each `rebind` with the owner.
   - Name taken over: refused while the old session is live, or while any agent sits in the old pane and the old id is gone. It passes only when the old session and its pane are both gone and the new holder of the name works in the project. That is also what a real resume looks like; the same confirmation covers it.
   - Nothing is handed over without an explicit `rebind`: with a saved session id, delivery follows only that id.
2. **An answer reaching a later dialog: ADDRESSED.** `sessions.py:165-194`, `:316-334`. `state_change_seq` is in the fingerprint and required. The lock is held until the dialog has gone or changed, for about 3 s.
   - Between the last screen read and the key there is only in-memory checking and the start of one `herdr` process. Nothing waits there, and the focus check comes just before the read. A collision needs the owner to enter the tab and answer within that moment; accepted, as for delivery.
   - Remainder: if the old dialog still stands after 3 s, an answer already waiting on the lock can press once more. The first caller is told not to repeat it.
3. **Option descriptions not shown: ADDRESSED.** `composer.py:57-97`. A line is attached only to the option above it, in the label's column, by colour.
   - Text cannot move to another option. A line starting with a number counts as an option, and since the real numbers 1..n and the free-text row are all present, any extra one breaks the sequence and gives `other`.
   - Uncertain cases give `other`: equal number and label colours, a third colour, another column, a label line after a description, text under the free-text row. Colour codes the parser does not know leave the colours equal, so they also give `other`.
   - Task 8 must print `description`; until then the owner still does not see it.

## Minor

- `adopt` into an assignment with approvals or messages: ADDRESSED, `:119`.
- Second session after `/clear`: ADDRESSED, `_live` and `_refuse_second_session`, `:239-253`.
- `focused` before answering: ADDRESSED, `:178`.
- Relative project: ADDRESSED, `:73`.
- Left tab without cwd: ADDRESSED, `:292`.
- Exact question footer: ADDRESSED, `composer.py:59`.
- Assistant recognised by pane: ADDRESSED, `:270`.
- Control characters in the title: ADDRESSED, `:347`.
- `review-wave-3.md` Minor 1, unnamed adopted session after `/clear`: ADDRESSED. `_live` falls back to the pane when the saved id is listed nowhere, and `_free_session` refuses, naming `rebind`. A pane id reused by an unrelated session is refused too, which is the safe side.

## New in the fix diff

Critical 0, Important 0.

Still to check live in Task 11: the colours under the owner's theme, `state_change_seq` in `agent list`, and `pane read --source visible` on a scrolled pane.
