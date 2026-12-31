# Final review of the branch `asystent`

Range 50271c2..b906b1c. Read: all of `scripts/`, hooks, skill, brief template, `herdr-plugin.toml`, README, the e2e README and the test helpers; the other tests by name and where a finding touched them. Run once: `unittest discover asystent/tests`, 346 tests, OK (45 s at load 20). Probes with the tests' fake herdr in the scratchpad; no live herdr command, no end-to-end scenario.

**Verdict: with fixes.** 0 Critical, 6 Important, 10 Minor.

## Strengths

- The authority chain holds across modules. Every command that acts for the owner passes `role.require` (`role.py:120`), which checks the calling process, not only a session id. A worker's report can change only its own assignment, and one from elsewhere is recorded as `unexpected` and applied to nothing (`commands.py:384-396`).
- No path answers a permission or trust prompt. `answer` accepts only a dialog recognised as a question, in an adopted and unfocused session, with an unchanged fingerprint (`sessions.py:168`); the extra Enter needs the program's own line in a recognised composer (`deliver.py:254`).
- No text from a session reaches a shell. herdr is called with argument lists, typed lines lose control characters, and the digest, `show` and wake text keep session text on marked lines.
- Withdrawal is looked at last before typing, and a message caught between claim and typing is not put back.
- Events are written before anything wakes, so a lost wake is repeated from the log.
- The other sessions are left alone: see "The owner's own sessions".

## Issues

### Critical

None.

### Important

**I1. Every dialog in any session wakes the assistant at once, also one the owner is answering.** `scripts/waiter.py:73-81`, called right after each herdr event (`:303-304`).
There is no settling time, and `focused` is not looked at. Probe: a focused, unadopted session with status `blocked` gives a `pane_blocked` condition immediately. The owner working in their own session, answering a permission prompt or a series of choice dialogs (`status-report:questions` asks one by one), starts one assistant turn per dialog; by then `dialog` often says that none is open. That is the anti-goal "waking the assistant's model for events that need nothing". The plan asked for this (Task 6, Step 1), so it is a fault of the plan, not a deviation.
Fix: report a dialog only when it has stood for a while, for example 15 s, and 2 minutes in the focused pane; `missing` already has this pattern. The desktop notification comes after 1 s anyway.

**I2. A reopened session gets the old session's leftovers before its brief.** `scripts/deliver.py:152-156` (oldest queued first) with `scripts/sessions.py:61-110`.
SKILL.md's way on after `pane_closed` is `brief`, then `open`. Probe: brief typed, session gone, `send` held as `gone`, new `brief`, `open`. The new session is typed `[asystent A1/2] Read ... and act on it` first and `/tech-lead:run --auto [asystent A1/3] ...` second. A session with no context starts acting on an order that has no brief, no authority section and no approval beside it. The same happens with adoption rules that were never typed ("your current work and permissions stay as they are"), then the brief.
Fix: in `open_session`, drop what was queued before the newest brief and name it in the output, so that the assistant sends again what still holds.

**I3. The event log is read whole once a second and never shortened.** `scripts/store.py:222-233`, `:299-303`; `scripts/waiter.py:277-294`, `:351-353`.
Each one-second tick loads the register twice and parses all of `events.jsonl`; each `update`, also the 15 s beat, parses the log again under the lock. `acked`, `woken` and `sessions` in the register only grow too, and the hooks of all herdr sessions load that file. Measured CPU per tick: 6 ms at 500 events, 23 ms at 2,000, 62 ms at 5,000, 221 ms at 20,000. At an assumed 100 events a day that is about 2 % of a core after three weeks and over 20 % after seven months, all day, on a laptop whose power the plugin itself checks (R16).
Fix: in the waiter, read again only when size or mtime of the two files changed. Then move events that are acknowledged and older than some days to an archive file, and prune `acked` and `woken` with them.

**I4. A long report overtaken by the next one cannot be read by any command.** `scripts/view.py:156-183`, `scripts/waiter.py:391-392`, `skills/asystent/SKILL.md:48`.
The wake cuts a report at 300 characters and the digest at 200; the skill says `show` gives the full text, but `show` prints only the last report. Reports may have 4,000 characters, and the brief tells workers to go on with other work after reporting, so `blocked` followed by `progress` or `received` is normal. Probe: a 412-character `blocked`, then `progress`; the end of the text is in none of wake, `show` and digest. The text of an `unexpected` report is never in `show`. The assistant then acts on half a reason, or edits its way into `events.jsonl`, which the skill tells it not to rely on.
Fix: `show` prints the assignment's unacknowledged events, or its last ten, verbatim.

**I5. The plugin notifies the end of every turn, also the assistant's own and those the assistant handles (R24 against R28).** `scripts/notifier.py:19`, `:54-68`.
When the owner is in another tab, a technical question from a worker gives: "Skończyła turę" for the worker, a wake, the assistant's own decision, "Skończyła turę" for the assistant. Nothing needed the owner. A question that does need them gives two notifications (`notify` and the turn end). R28 says "for every Claude session", so the code follows the letter; R24 says only when something needs the owner. No ruling settles this.
Suggested ruling: keep `blocked` for all sessions; leave out `done` for the assistant's session and, while a waiter is alive, for sessions with an open assignment. Needs the owner's or the lead's word before the code changes.

**I6. The final code has no full live run.** `asystent/tests/e2e/README.md`, "Last result".
On code after the fourth fix round `adopt` and `withdraw` are 0 of 1, both ended by the permission check, and nothing ran after wave 8. `draft`, `paste`, `dialog`, `trust`, `gone` and `techlead` last passed several rounds ago. The unit tests use a fake herdr, so they cannot replace this. Merge after a green run on the fixed code. Also unproven anywhere live: delivery of the brief after the owner accepts a trust prompt, and a real click in GNOME Shell. Both are for the owner's check.

### Minor

- **M1. A second reason for the same message is swallowed.** `scripts/waiter.py:118-119`, `scripts/deliver.py:133`. The key `undelivered:<aid>:<n>` has no state. Probe: a brief held for 16 minutes is reported; it is typed later, stays unconfirmed in `sending`, which is never retried, and no second event appears. `quiet` usually catches it after ten minutes, but not while a question is open. Fix: put the message's state into the key. One line, before merge.
- **M2. `withdraw` can say "Nothing carrying an approval was typed" while an order is being typed** (wave 8, Minor 1, confirmed by probe). `scripts/store.py:197-201`, `scripts/commands.py:299-303`. The skill then says `close`. Fix before merge.
- **M3. An answer that is dropped leaves its question answered** (wave 8, Minor 2, confirmed by probe). `scripts/store.py:179-203`. The table shows no question while the worker waits, and `quiet` may take ten minutes. Fix before merge: keep the question's number in the message and reopen it on a drop.
- **M4. A brief with unfilled placeholders is accepted.** `scripts/commands.py:164-173`. The unchanged template passes. A brief with `<state>/bin/asystent` leaves the worker with commands that fail. Fix: refuse a text that still has `<aid>` or `<state>`.
- **M5. `rebind` does not label the new pane** (R25). `scripts/sessions.py:132-156`; `adopt` and `open` do. The sidebar stays empty until the next report.
- **M6. A used-again pane id can block `start` or `adopt`.** `scripts/role.py:106-109`, `scripts/sessions.py:311-318`. After a herdr restart an unrelated session in the old pane of an assignment is refused as working on it. The message tells the way out, so rare and harmless.
- **M7. The README leaves out three facts.** The hooks run in every Claude session and what they do there; a click raises only Ptyxis (`scripts/notify_child.py:36`), with another terminal it only switches herdr's tab; auto mode can pause the plugin's own commands, and what the owner can do about it.
- **M8. `prefix+a` opens the assistant in the folder of whatever workspace is in front.** `scripts/sessions.py:238`, no `--cwd`. It then takes over that project's CLAUDE.md, hooks and permission settings, and project-level permission rules for the assistant do not hold from tab to tab. Fix: a fixed folder.
- **M9. `send` and `brief` with `--file` copy any file the owner can read.** `scripts/commands.py:55-59`. Harmless while a permission check sees the command; see the rule below.
- **M10. SKILL.md `undelivered` row** (wave 8, Minor 3): "a later `brief`" should say "that is not `dropped`". Trivial, take it along.

## Whole paths

| Path | Result |
|---|---|
| request, approve, brief, open, received, question, answer, done, close | Holds. Gaps: I4, M3 |
| Adoption, then approval and brief | Holds; the approval is recorded only until a brief exists, then the brief carries it |
| Withdrawal before the brief, while queued, while typing, after typing | Nothing old goes out. Gaps in what is said: M2, M3. After typing it is a request to stop; when the session cannot be typed into, the work goes on, and the assistant is told that the message is held |
| Session gone, work goes on | I2 |
| herdr restart | Numbers restarting, late listing and new pane ids are handled; M6 |
| Claude restart, `/clear`, `/resume`, compaction of the assistant | Role, digest and waiter follow. `/resume` of another conversation stops the watching and says so |
| `/clear` in a worker | Reports still count by pane; deliveries hold as `changed` until `rebind` |
| Esc in a turn whose waiter has already woken | No waiter until the next message. Reports then notify the owner; closed panes and quiet sessions wait. Accepted by design (R15) |
| Two assignments at once | Separate queues, one typist per session, one session per assignment. Nothing crosses |

## Authority

- Text from a worker, dialog, file name or notification cannot become a command. It reaches the model as data; that it is not obeyed rests on SKILL.md, as it must.
- Two things rest on the model alone: that `approve --words` and `answer --owner-words` hold what the owner said. The program cannot check either. This decides the permission rule below.
- `start` is open to any session without an assignment once the registered assistant is gone. The owner is notified of a takeover, but not of a first start. Acceptable with the permission check in place, not with a rule for the whole launcher.

## The owner's own sessions

- Outside herdr: the hook ends after an environment check; about 50 ms per call at load 20, asynchronous at message and turn end, one synchronous call at session start.
- In herdr, not the assistant: the register is read, nothing is written; about 180 ms at load 20, measured with an empty state directory.
- herdr absent, register broken or unreadable: exit 0 with no output (probed with a broken register). An unwritable state directory matters only to the assistant.
- Python missing: one hook error line per event from Claude Code; `python3` is a stated requirement.
- The real effect on those sessions is I1 and I5, not the hooks.

## Requirements

| | Result | Place or gap |
|---|---|---|
| R1 | met | SKILL.md:67 |
| R2 | met | sessions.py:61, :370 |
| R3 | met | `new --tech-lead`, deliver.py:44 |
| R4 | met | brief-template.md, store.py:32; M4 |
| R5 | met | sessions.py:113, view.py:128 |
| R6, R6a | met | deliver.py:33; SKILL.md:81 |
| R7 | met | deliver.py:159-214, :137 |
| R8, R8a | met | sessions.py:168; no mode flag is passed. Multiple choice goes to the tab (ruling) |
| R9 | met | commands.py:392; M1 |
| R10 | met | commands.py:354; that auto mode sometimes stops a report is the open rule question |
| R11 | met | brief-template.md:34, sessions.py:54 |
| R12 | met | commands.py:365; the check itself is SKILL.md:52 |
| R13 | **partly** | wakes for dialogs that need nothing (I1); a second `undelivered` is swallowed (M1) |
| R14 | **partly** | events are kept, but the full text of an overtaken one is not readable (I4) |
| R15 | met | hooks.json, commands.py:409 |
| R16 | met | view.py:371, sessions.py:84, SKILL.md:103 |
| R17 | met | SKILL.md:105 |
| R18 | met | SKILL.md:87 |
| R19, R19a-R19e | met | SKILL.md:74-92, brief-template.md:31-42; by instruction, not enforced |
| R20 | met | store.py:349-353, sessions.py:121 |
| R21 | met | brief-template.md:36, SKILL.md:92 |
| R22 | met | SKILL.md:110 |
| R23 | met | view.py:93-201 |
| R24 | **partly** | I5 |
| R25 | **partly** | M5 |
| R26 | met | view.py:272, commands.py:118 |
| R27 | met | role.py:161 |
| R28 | met for Ptyxis | notify_child.py:28; the click on the real desktop is still to be checked |

## Known and open: before merge or not

| Item | Before merge? |
|---|---|
| Composer: label in the top rule, reverse-video cursor (Task 2) | No, both fail safe |
| Gone pane told by message text (Task 3) | No; if the text changes, herdr is read every 15 s instead |
| Waiters adding up, `/clear` during a failure (Task 6) | No, only with a broken state directory |
| Accepted trust prompt still shown in the table (Task 7) | No, cosmetic |
| `withdraw` drops every queued message (Task 9) | Done in wave 8 |
| Auto mode pauses the launcher (Task 11) | The owner decides; needed for I6 |
| Wave 8 Minors 1, 2, 3 | Yes: M2, M3, M10 |
| Wave 8 Minor 4 (shared test scaffolding) | No |
| Rulings in progress.md | None has to be reversed. The one on `done` notifications needs an addition: I5 |

## The permission rule

**What `Bash(<state dir>/bin/asystent *)` would open.** Not a shell: arguments are never evaluated, the only files written are in the state directory, and permission and trust prompts stay unanswerable. According to Claude Code's documentation the rule does not cover a joined command, nor a leading variable other than known-safe ones, so `HERDR_BIN_PATH=... asystent` is not let through. The documentation does not say how an allow rule treats `$(...)` inside an argument; I did not test it.

It does take away the only check outside the model on:

1. a made-up approval: `approve --words`, then `brief` and `open`, starts a session with "Owner's approval" for merge and release;
2. a made-up answer: `answer --owner-words` presses a key in a question dialog;
3. `send` and `brief` with `--file`, which copy any file the owner can read, past a `Read` deny rule, to where a worker reads it (M9);
4. in the user settings it covers every session: with no assistant running, any unassigned session may `start`, become the assistant and do 1 to 3.

It also lets whoever can edit the launcher file run anything under the rule.

**Narrow wording.** Leave to the check what creates the owner's word or moves it: `approve`, `answer`, `start`, `adopt`, `rebind`, `send`, `brief`.

User settings, for the workers. A false `report` is only data, so this opens practically nothing:

```json
"allow": ["Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent report *)"]
```

Only in `.claude/settings.local.json` of the folder the assistant is started in (see M8):

```json
"allow": [
  "Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent open *)",
  "Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent show *)",
  "Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent ack *)",
  "Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent note *)",
  "Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent table)",
  "Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent machine)"
],
"ask": ["Bash(/home/przemyslaw-hejno/.local/state/asystent/bin/asystent open * --force*)"],
"deny": ["Edit(~/.local/state/asystent/bin/**)"]
```

`open` is safe to allow because the program refuses it without a recorded approval, and `approve` stays checked. These are the commands that were paused (`report`, `open`) plus those that only read or keep notes. For the test projects the same rules with the test state directory. If `send` is still paused too often, first limit `--file` to the scratchpad and the state directory in the code, then add `send`.

## Needless complexity

Nothing here blocks the merge. About 300 to 400 of 3,740 lines could go (an estimate from reading, not tried):

- **The approval as a message of its own** (`store.overtaken`, `_without_brief`, half of `drop_message`, the branches in `commands.approve` and `commands.drop`, `deliver._move`), about 100 lines and the hardest part to reason about; it came back in several fix rounds. `approve` could always only record, and a changed approval always go out with a new brief, which already works.
- **The waiter's own failures** (`_failed`, `_only_sitter`, `_sit_out`, the marker file), about 80 lines: one notification and one wake would do.
- **Digest packing** (`CLAIMS`, `_short_table`), about 60 lines: a fixed number of items per section.
- **Replacing an outdated notifier** (`_record`, `_outdated`, `_proven`, `_end`), about 45 lines: only needed because two copies of the plugin may start it.
- **Reusing a tab left by a failed start, and the tab on its way** (`_left_tab`, `opened`), about 50 lines, for rare cases.

The first one is worth its own small task after release. The checks in `role.py` and `deliver._deliver` look heavy but each covers a case that was observed or reviewed; leave them.

## Declined to judge

- A program running as the owner that edits the register or the scripts: stated as a limit in the README.
- Remote herdr machines, other agents, several herdr servers sharing one state directory: non-goals, or not mentioned in the spec.
- Whether a worker's model accepts a relayed approval: behaviour of the model; R6a covers a refusal.
- An assistant that records words the owner did not say: cannot be enforced by code; raised only for the permission rule.
- Wake every 7.8 hours to renew the waiter: a limit of hook timeouts, cheap.
- Two versions of the plugin (herdr's copy and Claude's) reading one register: same format today; there is no format number in the register, which matters at the first change of it.
- Milliseconds between the last check and typing: stated in the README.
- Quality of the Polish texts and of the e2e rig's code: not reviewed in depth.

## Recommendations

1. One fix wave: I1 to I4, M1 to M4, M10, each with a unit test; the owner's word on I5 and the rule; then the full live run (I6), then merge.
2. Add an end-to-end or unit scenario for "session gone, message waiting, brief, open": the case behind I2 has no test.
3. Before the first change of the register's format, add a version number to it.

## Assessment

**Ready to merge? With fixes.** The design is sound and its authority checks hold across modules; what is missing is quieter waking, a clean start of a reopened session, a log that does not grow into a constant load, readable reports, and one full live run on the final code.

# Re-review of the fix wave

Range 6c54cae..03d2695 (`asystent-l1`), only this diff. `unittest discover asystent/tests` run once: OK, 32 s. Probes with the real `store` and `waiter` in the scratchpad; nothing live.

**Verdict: APPROVED.** 12 of 12 addressed, 0 Critical, 0 Important, 4 Minor. The full live run (I6) is still required before merge.

| Finding | Result |
|---|---|
| I1 dialogs wake at once | ADDRESSED: 15 s, 120 s in the focused pane; the start time is in the register |
| I2 leftovers before the brief | ADDRESSED: dropped under the old session's typing lock and named, also when the start fails |
| I3 log read each second, growing | ADDRESSED: read after a change only, archive after 7 days, `acked`, `woken` and `sessions` pruned |
| I4 overtaken reports not readable | ADDRESSED: `show` prints unacknowledged events and the last ten in full |
| I5 turn-end notifications | ADDRESSED, in line with R24 as clarified |
| M1, M2, M3, M4, M5 | ADDRESSED |
| M7, M10 | ADDRESSED |

## The questions asked

**Archive.** No event is lost, no number is used again.
- Writers and the archive take the same lock, and the log is read inside it. Probe: three processes adding 120 questions while the parent read, acknowledged and archived: 120 handled, numbers up to 120, none shown again, none in both files.
- Crash after the archive was written, before the log was replaced: the events are in both files, still acknowledged; the next archiving writes them to the archive a second time and `show` prints each once. Crash before the register was written: `applied` keeps the numbers; five numbers stay in `acked` for good, harmless. Both probed.
- Told twice: only a condition that stops holding, loses its event to the archive after a week and then holds again under the same key. One extra wake, acceptable.
- Missed change: not found. The stamp is taken before the read, a log append changes the size, and every register write gets a later time than the one before. A reader can see an old register with a new log, never the reverse, and the next tick corrects it.

**Settling time.** Renewing or replacing the waiter does not restart it: a dialog first seen by one waiter was due at once for the next, 40 s later (probe). Focus changes move the due time and trigger a new look. A redraw matters only if herdr gives it a new `state_change_seq`: with a new number every 10 s the probe never reported the dialog in 110 s. herdr was seen to number changes of status, not redraws, so this is unlikely, and the desktop notification still comes after 1 s. See R1.

**`open` dropping older messages.** It cannot drop an approval in force unnamed. The approval stays recorded, and the kept brief carries the newest one in force when it was written; an approval message queued after that brief is kept. An older queued brief goes too, which is right, and is named. Order between sessions or adoption rules are named, and the brief has its own reporting section.

**`quiet` off after a reopened question.** Acceptable. `open` says that the question is open again, `table` and the digest show it, and a `send` without `--answers` names it with the command that closes it. Closed panes, dialogs, overdue messages and reports still wake. See R2.

**Silence while the assistant is `working`.** Acceptable. A turn end is not a report: questions, blocked, done and failed are events and are kept, and dialogs notify for all. A worker that stopped without a report is found by `quiet` ten minutes after the next waiter sees it. The premise is only half right: according to `spikes.md` a wake of an idle assistant also triggers `UserPromptSubmit`, so a waiter does live during that turn; the branch matters for a wake in the middle of a turn. After Esc no waiter may be left, but the owner is then in the assistant's tab, and their next message starts one.

## Minor, none blocks the merge

- **R1.** `scripts/waiter.py:186-191`: a dialog that herdr renumbers more often than every 15 s (120 s focused) never wakes the assistant. Check in the live `dialog` run that a standing dialog keeps its `state_change_seq`.
- **R2.** `scripts/waiter.py` `_quiet_for` with `scripts/notifier.py:45-63`: with a question open, a session that stops without a report now reaches nobody, as `quiet` is off and its turn end is no longer notified. The question itself stays visible as waiting. Possible later fix: let only questions asked since the last typed brief explain the silence.
- **R3.** `scripts/sessions.py:109` with `scripts/waiter.py:86-91`: a trust prompt at `open` now gives two wakes, the `blocked` event at once and `pane_blocked` 15 s later; before, they came together. One turn too many per untrusted repository.
- **R4.** `scripts/store.py:371-382`: `show` reads the whole archive, which is never shortened. Only on demand, so slow after years at most.

## Declined to judge

- Whether herdr shows the assistant as `working` during a woken turn, and `focused` as assumed: needs the live run.
- An owner who works directly in an adopted session no longer gets its turn-end notification: that is R24 as clarified.
