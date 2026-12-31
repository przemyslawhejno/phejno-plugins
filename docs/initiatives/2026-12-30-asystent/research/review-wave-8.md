# Review wave 8

Diff eca88c6..03869c8. Read only; no tests or scenarios run.

## Task 12, Hygiene pass: APPROVED

0 Critical, 0 Important, 4 Minor.

### Checked

- Faster tests still prove the same: notifier cases moved to `WatchTest` drive the real `run()` loop and settle past their due times; the real socket client, single instance and missing system Python stay as processes, and closed or refused subscriptions are covered in `test_herdr_api`. The removed `alive` sleeps are replaced by clicks that fail if a notification was replaced. Lifetime 0 still needs the timer to end the child. The two-process delivery tests now force the overlap instead of hoping for it. The 5 s to 20 s deadlines only bound failures.
- No behaviour change found in the clean-ups (`view` cell cutting, `unanswered`, `known_assignment`, `close_assignment` return, `notify` removal, `schema`).
- Withdrawal rules: every state change goes through the locked `store.update`; a claim after the withdrawal cannot happen to a dropped message, a claim before it is marked and dropped on the last check or on put-back; adoption is kept; later messages go out. The window between the last check and `herdr agent prompt` is older than this task.
- Waiter as a real process in unit tests: not a gap this task created or has to close. `waiter.wait` and the `hook-arm` command are tested in process, and the end-to-end scenarios run the real one.

### Minor

1. `asystent/scripts/store.py` `withdraw`: a message without an approval that is `sending` is marked `withdrawn` but is in neither returned list, so `commands.withdraw` does not name it, though it may still be typed (withdrawal after the last check) or be dropped silently. Fix: return such messages too and print "caught while being typed: ...".
2. `asystent/scripts/commands.py` `withdraw`, `send --answers`: a dropped answer leaves its question marked answered. `send` of the text again works, `--answers` is refused. Fix: reopen the question on drop, or say in SKILL.md to send the answer again without `--answers`.
3. `asystent/skills/asystent/SKILL.md`, `undelivered` row: "a later `brief`" also matches a dropped brief, which carries nothing. Fix: "a later `brief` that is not `dropped`".
4. `asystent/tests/test_deliver.py` `test_a_message_claimed_while_approvals_are_withdrawn_is_never_typed` repeats the scaffolding and three cases of `test_an_approval_withdrawn_after_the_claim_is_never_typed`. Different behaviour (the mark on a message without approval), so not a duplicate test. Fix: share the cases and the recheck/blocked helpers.
