# Batch review, wave 5

## Task 9, skill, command, brief template, README: CHANGES_REQUIRED

Scope: `task-9.diff`. The texts were read as the assistant and the worker would follow them and checked against `asystent.py` and `commands.py`. Tests were not re-run and no herdr command was run. Two cases (changed requirements with a queued brief, `open` after `changed`) were tried on the fake herdr with a temporary `ASYSTENT_HOME`. Paths are relative to `asystent/`.

Every command named exists and takes the arguments shown. The six passages, the headings, the README items and the wave 3 and 4 additions are in place.

### Important

1. **Changed requirements while the brief is still queued: the old brief is typed first, under the old approval.** `skills/asystent/SKILL.md:77`.
   "A new `approve`; then `send` the changed requirements" is right only once the brief is typed. While it is queued (trust prompt, draft, focused tab) the queue becomes brief (old approval), approval (new), message. The worker starts `/tech-lead:run --auto` on requirements the owner has replaced. Seen on the fake herdr. `approve` says only "run `approve` again after `open`", and that does not remove the old brief.
   Fix: "If `show` says the brief is still `queued`: `drop <aid> <brief n>`, `approve`, write the brief again, `brief`. Otherwise `approve`, then `send`. `--covers` states all the requirements as now agreed, not only the change." The last sentence matters because a later brief relays only the newest approval.

2. **A relayed approval that is not accepted has no concrete next action.** `skills/asystent/SKILL.md:50`, `:78`, `:88` (case 4).
   "Ask the owner" plus "Relay the owner's answer as theirs, in their words" leads naturally to: owner says yes, then `approve` again (types it again) or `send` it. R6a forbids both. The text never says where the owner's word has to go.
   Fix, in one place (`:78`), with `:50` only pointing to it: "Do not `approve` or `send` it again. Tell the owner which step was not accepted, and on their word `asystent focus <session>`, so that they give the go-ahead or do the step in that tab."

3. **Withdrawal with a held stop message has no way to finish.** `skills/asystent/SKILL.md:83`, against `:115` (case 3).
   "Wait until `show` says it is `sent` or `received`" contradicts "Never poll ... End the turn; you are woken", and nothing wakes on delivery or on a `received` report. A stop that stays queued leaves the assignment open, its approval listed as in force in the digest and no record of the withdrawal, so after compaction the assistant carries on. The first two bullets also read as exclusive with an earlier brief already typed: dropping a queued newer `approval` leaves the older one in force at the worker.
   Fix: "Once any message carrying an approval has been typed, `send` the stop, telling the worker to report `blocked` when it has stopped (and `drop` any queued `approval`). If `send` prints `typed into the session`, `close`. Otherwise `note <aid> decision 'owner withdrew the approval; close once message <n> is typed'` and end the turn; the report wakes you."

4. **`focus` on a permission prompt can put the owner's keystrokes into it.** `skills/asystent/SKILL.md:96` (case 5).
   "Say what is asked, then `asystent focus <session>`" runs on a wake, while the owner may be typing in the assistant's tab. The view jumps and the next Enter answers the prompt. `:57` already says "when the owner is ready".
   Fix: "Say what is asked and end the turn; `asystent focus <session>` when the owner says so."

### Minor

- `SKILL.md:55`: "`brief`, then `open` again" fails after `changed` while the other session sits in the pane (`error: A1 already has a session in w9:p1; use rebind if it goes on there`, seen on the fake). Add: the owner has to close that session first. The owner may also have closed a session to stop the work, so ask that before reopening with the release grant.
- `SKILL.md:68`: "fill `<aid>` and `<state>`" against "leave the placeholders inside the report commands" (which contain both). Write: "fill every `<aid>` and `<state>`, also in the report commands; leave the quoted texts and `<n>`".
- `SKILL.md:116` (also R5 doubled with `:19`): "never into one that is not adopted" can be read to cover sessions the assistant opened itself, which are never "adopted", and then contradicts `:97`. Drop the clause or say "without an open assignment".
- `SKILL.md:95-96`: for a session without an assignment, `dialog` still prints an `answer` command, which is then refused, and `notify` has no `<aid>` to take. Say: there, only say what is asked and offer `focus`; no `notify` (the blocked pane already raises its own notification).
- `SKILL.md:45`: "For each: ... `ack <seq>` with the number the wake-up gives" acknowledges all events after the first one. `ack` covers everything up to the number: say "act on all, then `ack` once".
- `SKILL.md:17`: say what to do with the unacknowledged events the digest lists after compaction (act on them; `ack` works once a wake has shown them), so that the later wake does not repeat the action.
- `SKILL.md:87-88`: a worker's product question that the requirements do not answer is neither "technical" nor one of the three exceptions, so R18 and R20 pull apart. Add: "an answer that adds to the requirements is a changed requirement". For `:88`, also say that the relayed answer is marked as relayed by you (R6a).
- `SKILL.md:101-103` (case 6): nothing tells the assistant that a release or a heavy run is about to start, as workers are not asked to report it and `progress` and `paused` do not wake. Either add a line to "Shared machines" in the template or have the assistant settle the order at `open` time. Record a machine order with `note <aid> order` too; now only file overlap and waiting are recorded, so it is lost at compaction.
- `SKILL.md:56`: a request for state answered with `progress` wakes `quiet` again ten minutes later. Ask for `paused`, `blocked`, `done` or `failed` with the reason.
- `SKILL.md:51`: where the project releases, `done` should also be checked for the release before `close`.
- `brief-template.md:37`: merge and release are granted unconditionally. Say (in `SKILL.md:68`) that when the owner excluded either, "Out of scope" names it.
- `README.md:21`: "in a folder where no other assignment runs" has no basis in the program, which checks the session and the pane (`role.take`). Say "a tab of its own".

### The eight cases

| Case | Result |
|---|---|
| 1. Large change to close | Works with the commands as written; minor `ack`, `done` and product-question points |
| 2. One-line fix | Works |
| 3. Change of mind | Important 1 and 3 |
| 4. Relayed approval not accepted | Important 2 |
| 5. Permission prompt, session not adopted | Important 4; minor on `dialog` and `notify` |
| 6. Shared test machine | Minor: no trigger before the release, order not recorded |
| 7. Instruction inside a report | Works: data only (`:117`), and the wake and digest say so |
| 8. After compaction | Works: the digest loads the skill and names the state directory; minor on listed events |

### Rules

R1, R3, R4, R6, R6a, R8, R11, R12, R16-R24 are all present and match the spec. Doubled: R5 ("nothing typed into a session not adopted", `:19` and `:116`, the second distorted as above) and, lightly, R6a (`:50` and `:78`, covered by Important 2). R19a, R19b, R19d and R19e are correct.

### Tests

`tests/test_skill_docs.py` proves the brief's Step 1 list and duplicates nothing. Bare command names (`drop`, `close` without `asystent`) are not checked (implementer's concern 5); all those in the texts exist.

## Re-review, fix round 1 (52dac61..239455e): APPROVED

Scope: `task-9-fix1.diff`, judged from the code and texts; no tests re-run, no herdr command. All 4 Important and all 12 Minor findings are ADDRESSED. No new Critical or Important breakage.

| Finding | Result |
|---|---|
| I1 old brief typed under the old approval | ADDRESSED: drop the queued brief, `approve`, brief again; `--covers` states everything |
| I2 relayed approval not accepted | ADDRESSED: nothing approved or sent again, the owner gives it in that tab |
| I3 withdrawal cannot finish | ADDRESSED: `withdraw`, a stop that asks for `failed`, `close` on that report; no waiting on `show` |
| I4 `focus` on a permission prompt | ADDRESSED: only on the owner's word, never straight after a wake-up |
| 12 Minor | ADDRESSED: `pane_closed`/`changed`, placeholders, "not adopted", session without assignment, one `ack`, digest events, answers that add requirements, machine order, `quiet`, release check, excluded merge or release, README |

### `withdraw`

- Still typed: no queued `brief` or `approval` survives the one locked update. A message in `sending` is re-checked before typing and dropped (`deliver._deliver`, `_move`); the test covers it for `withdraw`. It is reported as typed or being typed, so the stop follows. What remains is the instant between the last check and the prompt, and the Enter retry of `_settle` (implementer's concern 2); in both the stop is queued behind it.
- Shown as in force: no. The digest uses `in_force`, `show` marks each approval as withdrawn, and `approved` goes back to `draft`.
- Opening a session: no. `open_session` requires an approval in force and a queued brief, and both are gone. No later `brief` can relay a withdrawn approval.
- Only the assistant: yes, `withdraw` is in `ASSISTANT_ONLY` and in the gate test.

### Implementer's concern 1: clean enough

With the brief queued in a started session, the worker gets the new approval, then the new brief carrying it. The replaced brief is never typed, so the result is right. The one side effect is that the bare approval message may stay unacknowledged and wake the assistant as `undelivered`. Minor below.

### Cases walked again

- 3, change of mind: one path. `withdraw`, then `close`, or stop and `close` on `failed`. Changed rather than withdrawn: I1's path.
- 4, approval not accepted: one path, no retry.
- 5, permission prompt in a session not adopted: say what is asked, offer `focus`, no `answer`, no `notify`, `ack`.

### New, Minor

- `asystent/scripts/commands.py`, `withdraw`: queued ordinary messages survive and are typed before the stop, so a held change of requirements can still reach the worker after the withdrawal. Drop them in `withdraw`, or have `SKILL.md` say to `drop` them before the stop.
- `asystent/skills/asystent/SKILL.md`, Requirements: add that an `approval` message typed ahead of the new brief may show as `undelivered`, and that the owner need not be told once the brief is `received`.
