# Plan review: asystent

Reviewed 2026-12-30 against spec.md, ledger.json, standards.md, spikes.md, coordinator-patterns.md, the CLI of herdr 0.9.5 (`--help`, `--skill`, API schema, `agent list`) and the Claude Code hooks reference (code.claude.com/docs/en/hooks). Read-only: nothing was run against live panes. Items marked "inferred" were not observed.

## Critical

**C1. Tasks 1, 4, 7: a message, including the owner's relayed approval, can go to the wrong session.**
An assignment stores `agent` and `pane_id`, and the plan never says which one is the target or that the occupant is still the same session. `flush` only knows `gone` (pane missing). If the worker exits and another Claude is started in that pane, or the pane's session is switched with `/resume`, the composer is empty and the doorbell with the approval is typed there. Names do not solve it alone: they are cleared when an agent exits, and the sessions running today have none, so adopted ones would be addressed by pane only. Also, a pane moved to another workspace gets a new id (`herdr --skill`), so the stored id then looks closed; the waiter subscribes to `pane.moved` but no task updates the register.
Fix: store `session_id` on the assignment (herdr returns it as `agent_session.value` in `agent list`; fill it on open/adopt, or at the first `received` when a trust prompt delayed the start). Add one `resolve(assignment, agents)` used by Tasks 4-8: find the agent by session id, refresh `pane_id`, otherwise return `held:changed` and wake the assistant. Rebinding after a worker's `/clear` is an explicit assistant command. Tests: replaced occupant, moved pane, missing session id: nothing typed.

**C2. Tasks 1, 6, 8: wakes can be lost or loop, against R13-R14.**
(a) Unacknowledged events have two contradictory rules: "the next waiter reports every unacknowledged event" and "wakes once until it clears". Read the first way, a turn that ends without `ack` is woken again at once, forever; read the second way, an interrupted turn loses the question.
(b) Blocked, closed and quiet panes and overdue messages are only in `notified`, never in the event log, so they cannot be acknowledged. Once marked, an interrupted turn loses them for good.
(c) The waiter exits on each wake and is re-armed only by `Stop`/`StopFailure`. `Stop` does not run after Esc (hooks reference; `asyncRewake` is ignored on `Interrupt`), nor on resume before the first turn. After either, nothing is watched, and a blocked, closed or quiet pane is not noticed. The coverage note "started by the hook at every turn end" is wrong.
Fix: (a) store `woken_at` per event; re-wake for an unacked event only after a fixed delay (for example 5 minutes), and test both cases. (b) The waiter appends each condition as an event with a dedupe key (`pane_blocked`, `pane_closed`, `quiet`, `undelivered`); `ack` covers them all. (c) Also arm on `SessionStart` (assistant only) and `UserPromptSubmit`, and use an `Interrupt` hook to record that watching stopped and notify the owner if no waiter is alive. Spike the arming points first, including whether `asyncRewake` works on `StopFailure`, whose exit code the reference says is ignored. Correct the R15 note.

## Important

**I1. Tasks 1, 8: the assistant's identity is only a pane id.**
- Any Claude started later in that pane counts as the assistant: it gets the waiter, the wakes and the right to `approve` and `answer`. A nested `claude -p` inherits `HERDR_PANE_ID` too. `hook-session-start` with `resume` stores whatever session id arrives, so an unrelated resumed conversation takes the role.
- The real assistant resumed in another pane is not recognised (R26). `start` refuses while any agent runs in the old pane, so an ordinary Claude there locks the role.
- Pane ids are scoped to one herdr server. A Claude in another named session with the same id would match the same state directory.
Fix: identity = session id plus `HERDR_SOCKET_PATH`; the pane is a cached address. Hooks compare the `session_id` from stdin, commands compare `CLAUDE_CODE_SESSION_ID` (present in Bash calls here). Rebind on `clear`/`compact` in the same pane from the registered session's process, or on `resume` with the same session id in any pane. `start` checks `agent_session.value` of live agents. Test each case.

**I2. Task 8: a report during the assistant's own turn raises a false alarm.**
The waiter exits to wake the assistant, so it is dead for that whole turn. Any `report` then sees a dead waiter and notifies the owner, against R24.
Fix: notify only when the waiter is dead and the assistant's agent is not `working` (or is gone). Add the test.

**I3. Task 6: `parent_pid` has no defined source.**
A hook's direct parent may be a shell, so `getppid()` can watch the wrong process (inferred). An orphan waiter would then hold the lock and keep the beat fresh, and every later waiter would leave with 0: no wakes and no alarm.
Fix: use the Claude process id (`CLAUDE_PID` is set in Bash calls; confirm it in hooks, otherwise walk up to the `claude` process), store pid and session id with the lock, and let a new session's waiter replace one owned by another session. Also state the beat interval (for example 15 s) against the 90 s limit.

**I4. Task 4: two flushes can type at once.**
The waiter's `flush_all` and the assistant's `send`/`open` can both pass the guard for one pane, giving a doubled or joined doorbell. A crash between typing and marking `sent` types it again.
Fix: a per-assignment `flock` around check, type and mark; set `sending` before typing; a message found in `sending` is never retyped, only checked and reported. Test with two processes.

**I5. Tasks 3, 4: the stalled-prompt recovery cannot trigger as specified.**
`agent_prompt_stalled` is returned only with `--wait` (CLI help and `--skill`). `prompt(target, text)` does not mention it, and plain `--wait` waits for the whole turn, beyond the 10 s call timeout.
Fix: specify `agent prompt <target> <text> --wait --until working --until blocked --timeout 8000`, treat `timeout` as "sent, unconfirmed" and never retype. For a worker already `working`, send without `--wait`.

**I6. Task 4: the doorbell is not guaranteed to be one recognisable line.**
Owner's words may hold newlines, and a long paste may be shown collapsed or wrapped in the middle of a path. Comparing with "whitespace collapsed" text then fails, and our own unsent doorbell is read as a draft (`held:draft`).
Fix: turn newlines in the quote into spaces, cap its length with the full words in the file, compare with all whitespace removed, and add wrapped and collapsed-paste fixtures.

**I7. Tasks 1, 4, 8: no way to relay an approval after the first message.**
The approval appears only in the first-message form. An adopted session whose requirements are later confirmed (R19e) has already had its first message, and a changed requirement (R19c) needs a new approval; both would get the plain "act on it" form, against R6.
Fix: give messages a `kind` (`brief`, `adoption`, `message`, `approval`); `approve` on a running assignment queues an `approval` message with the quoted form. Keep approvals as a list, for R20.

**I8. Tasks 1, 5, 6: open questions have no state.**
A worker that asks and goes on working (R11) then reports `progress`, which sets the state to `working` and replaces `last_report`. The unanswered question disappears from the table and digest. Nothing defines "unanswered", and `table(reg, agents, now)` receives no questions.
Fix: keep `questions: [{seq, text, answered_at}]` in the register, closed only by `send --answers <seq>`; `progress` does not close them. Table, digest and quiet rule read this list.

**I9. Tasks 1, 8: decisions and order are not recorded.**
R17 ("records the order"), R18 ("records them and lists them in the next summary") and R19d need storage, but the register and command list have none, so they are lost at compaction (R26).
Fix: `note <aid> decision|order <text>`, stored in the register and shown in the digest.

**I10. Task 2: a permission prompt can be read as an answerable question.**
`question` needs only `Ask ·` and `enter to select` "present". The visible screen includes the transcript, so a permission prompt below text holding both strings (likely in this repository) passes and its options become answerable, against R8. The look of permission prompts was never captured (spikes, "Not checked").
Fix: parse only the last dialog block, with `Ask ·` as its first line and the footer as its last; anything else is `other`. Capture real Bash, edit and plan-approval prompts as fixtures, plus one with both strings in the transcript. Treat free-text options ("Type something") as not answerable by key.

**I11. Tasks 7, 8, 9: the implementer has to guess the command contract.**
Only `report` has arguments. Undefined: arguments and output of the other commands; who writes the brief file and who queues it; whether `open` flushes; how `use_tech_lead` is set; what an adopted assignment holds for `words`; where `--force` and rebinding live. Task 9's texts depend on all of it.
Fix: add a table to Task 8: command, arguments, state change, output, module function. State that `open` refuses without a brief file, starts the agent, queues the brief and flushes once.

**I12. Tasks 3, 7, 8: R25 is not met.**
`label()` is defined, but no task calls it, so the sidebar tokens stay empty.
Fix: call it on open, adopt, `report` and close (clear), with a CLI test asserting the calls.

**I13. Tasks 9, 11: the release grant meets tech-lead's own stop.**
tech-lead's autopilot still stops for "a merge, push to a shared branch or publish" (its SKILL.md, step 9). The brief says merge is "covered" but does not address that stop, and the end-to-end scenario only checks that tech-lead starts. R19 is therefore unproven.
Fix: say in the brief that the relayed approval is the user's answer to that stop for this assignment; if tech-lead does not accept it, report `blocked` (R6a). Extend the scenario to a merge and push to a local bare repository.

**I14. Ledger: tasks 6 and 8 are underpowered and carry no risk.**
Task 8 decides who may approve, answer and type; Task 6 holds the hardest races and triggers typing through `flush_all`. Both are sonnet medium with no risk or lens.
Fix: Task 8: `risk: ["security"]`, lens `security`, effort high. Task 6: effort high, lens `errors` with a matching risk.

## Minor

- **M1. Task 4:** after the second empty read, a few milliseconds remain in which the owner can start typing. Also hold when the target pane is `focused` in the active workspace, and state the remaining window in the README.
- **M2. Task 6:** say "subscribe, then compare state", and resubscribe when the pane set changes (`pane.agent_detected`, `pane.created`, `pane.moved`); otherwise new sessions are seen only by the 60 s comparison.
- **M3. Tasks 4, 8:** `received` has no message number, so with two messages out it can mark the wrong one. Put `n` in the doorbell and in `report`.
- **M4. Task 8:** R12 accepts a release tag, but `done` refuses one without a commit or file. Accept `--tag`.
- **M5. Task 9:** the report path contains the plugin version. Long-lived workers depend on the old cache folder staying. Write a stable launcher in the state directory at `start`.
- **M6. Task 7:** the limit of 5 counts herdr `working`, but a session running only background shells shows `idle`. Count open assignments in state `working` too.
- **M7. Ledger and standards:** add `python3 -m unittest discover asystent/tests` to `checks` and to the `Suite` line of `docs/standards.md`.

## Checked, no finding

Every requirement id is claimed by a task (gaps in substance are above). Dependencies have no cycle, and tasks 1-3 and then 5-7 are parallel where files allow. File ownership does not overlap within a wave. The hygiene task is present and depends on every code task. `replaces` is empty, correct for a new plugin. The subscription names in Task 3 exist in the 0.9.5 schema. Lenses on tasks 4 and 7 match their risks.

PLAN NEEDS CHANGES
