# Lens re-review: security, wave 2, task 4, fix round 1

Scope: `5d01806..0de3db7`, `asystent/scripts/{deliver,store}.py` and their tests, against `lens-security-2.md`. By reading only; tests were not re-run. Line numbers are those at `0de3db7`.

**Verdict: APPROVED. All findings are addressed or ruled. No new Critical or Important breakage.**

## Important

1. **Stale checks before typing: ADDRESSED.** `deliver.py:136-149`. After the claim, `_recheck` reads `agents()` again (same session, same pane, status, focus), then the composer is read again, and `prompt` is the next call. `working` comes from the fresh reading.
   Every refusal, and a `HerdrError` during the recheck, goes through one `_move(sending -> queued)`. It changes the message only if it is still `sending`, so it is put back once and keeps its place in the order. Nothing has been typed at that point. A message put back after its assignment was closed is not typed, because `_next` refuses closed assignments. The remaining window is one `herdr` start, as accepted in plan review M1.
2. **Lock per assignment, not per pane: ADDRESSED.** `deliver.py:66-76`. The lock is named after the session id, so two assignments on one session share it. The message is re-read once the lock is held, and a rebind while waiting gives `held:changed`.
   No deadlock: the order is always typing lock, then register lock. No register callback takes a typing lock, and a flush holds only one typing lock at a time.
3. **Cut approval losing its condition: ADDRESSED.** `store.add_message` writes the approval's words, date and covers in full at the end of every `brief` and `approval` file, from the same copy the doorbell quotes. These are the only kinds that quote an approval, so every cut quote has a file with the full words, and the line says it was cut.

## Minor

- Blank `covers`: ADDRESSED.
- Old approval reused for a second brief: closed by ruling (allowed within the same assignment, R20).
- `"` imitating a second scope: ADDRESSED, typed as `'`; the file keeps the original.
- Unicode format characters: ADDRESSED, `Cf` is removed before the length check.
- `enter` without a session check: ADDRESSED, `deliver.py:206-216`. Session, pane, status and focus are read before each `enter`, then the composer.
- Withdrawing a queued approval: ADDRESSED, `store.drop_message`, only while `queued`; `overdue` skips dropped messages.

## New in the fix diff

Critical 0, Important 0, Minor 1.

- Minor, not blocking: a `rebind` that lands after the check at `deliver.py:117` is not noticed. The recheck compares with the session chosen at the start, not with the register, and `:126` can write the old session id back over the new one if the pane id also changed or no id was saved yet. It needs a rebind in under a second or so while the old session is still live. Fix, best with Task 7: `rebind` holds the old session's typing lock, or the claim in `_move` also requires the register's session id to be unchanged.
