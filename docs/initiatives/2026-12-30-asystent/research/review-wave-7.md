# Review, wave 7

## Task 11, end-to-end check with real sessions: CHANGES_REQUIRED

Read only: nothing was run against herdr and no test was re-run. Paths are relative to `asystent/` in the `asystent-l1` worktree.

No path was found by which the script reaches or ends anything of the owner's. herdr is always called with `--session` and a bare environment, processes are ended only when their environment names this run's state directory, and only the two `mkdtemp` folders (and the evidence folder of a clean run) are removed. The run never answers a trust or permission prompt.

### Important

1. **`paste` can print PASS without the long doorbell ever getting its Enter or arriving.** `tests/e2e/scenarios.py`, `pasted_but_not_submitted` and the `stuck` case at the end of `paste`.
   `deliver._settle` returns `sent` as soon as the composer is empty (`scripts/deliver.py`, `if not content: return "sent"`). If `send_text` leaves nothing there, or the line was submitted by itself, no Enter is pressed and the result is still `sent`. The composer content is only printed in a NOTE, never asserted. The `stuck` case, which is the fault this task fixed, also has no `arrived()` check.
   Fix: before `_settle`, require `"".join(composer.text(rig.screen(pane)).split()) == "".join(line.split())`, else raise `Failed`. After `sent`, `wait_for(... arrived(stuck["n"]))` as the short case does.

2. **`dialog` judges the chosen option by the plugin's own record.** `tests/e2e/scenarios.py`, end of `dialog`.
   `answer_dialog` writes the `answer` event before it presses the key (`scripts/sessions.py`, `store.add_event` then `herdr_api.keys`), so `"key 2" in` that event shows only what was meant. "Dialog gone" is also true after Esc or after option 1 was taken. A broken key press therefore passes.
   Fix: wait for the worker's transcript to hold the `AskUserQuestion` tool result and require that it names `Zielony`, not the first label.

3. **A cut approval can read as wider than the owner's words.** `scripts/deliver.py`, `doorbell` and `_cut`.
   - `covers` states all the requirements as agreed, and exclusions and conditions usually come last (the skill's example ends "bez zmian w wydruku; scalenie i wydanie"). It used to be typed whole; now it is cut at 200 units. The note "(cut, full text in the file)" does not say that the missing part may limit the approval. The typed line is what the worker's permission check sees.
   - The budget is not shared: with `words="tak"` a 400-character `covers` is still cut at 200, although the line is then about 460 of the 700 units.
   - With the default state directory, two long quotes are already shrunk to 260 and 160. The comment "a long state directory leaves less room" understates this.
   - Spec R6 says the approval is typed "quoted verbatim with its date and what it covers".

   Fix: give `covers` whatever `words` does not use (cut only when the whole line would exceed `LINE_LIMIT`). Word the note so that it cannot widen, for example "(cut: limits may follow; the approval goes no further than the full text in the file)". Tell the assistant in `SKILL.md` to put exclusions and conditions first in `--covers`. Extend the existing covers test, and record the deviation from R6.

4. **Brief step 2 is not met: the final code has no full run with every line PASS.** The only full run was 12 passed, 1 failed. After the change to `deliver.py` and `brief-template.md`, only `paste`, `adopt` and `report` were run, and `adopt` was edited after its run. `question`, `dialog`, `trust`, `withdraw`, `techlead` and the others all deliver through the changed code.
   Fix: after 1 to 3, run `run.sh` in full and update "Last result" in `tests/e2e/README.md`.

### Minor

- `tests/e2e/scenarios.py`, `withdraw`: `or rig.assignment()["state"] == "closed"` accepts an assistant that closes without any `failed` from the worker, against `SKILL.md` ("`close` on that report"). The 50 s step check limits the damage. Require `rig.events("failed")`.
- `scenarios.py`, `midturn`: `working` is checked only 8 s in. A `sleep` run in the background could end the turn just after, and the scenario would still pass as "mid-turn". Check the status again a few seconds after the report.
- `scenarios.py`, `adopt`: `before = heard()` is taken after `rig.assistant()`, so anything typed into the bystander during `/asystent:start` goes unseen. Take it before.
- `scenarios.py`, `techlead`: the "without a question to the owner" NOTE is printed even when `asked` is not empty, and nothing checks what the assistant asked the owner. Say only what was measured.
- `scenarios.py`, `question`: an assistant that answers the choice the owner kept for themself is only a NOTE. This breaks the skill and could be a FAIL.
- `scripts/deliver.py`, `doorbell`: the limit does not hold for a state directory of several hundred characters (the floor of 20 per quote), and `message` and `adoption` lines are not bounded at all. Only the path varies there, so this is theoretical; say so in the comment.
- `tests/e2e/rig.py`, `Rig.__init__`: if the second `mkdtemp` fails (`E2E_PROJECTS` or its default parent missing), the `/tmp/asy-e2e.*` folder stays, because `rig` is still `None` in `one`. Create the project root first, or remove `tmp` on error.

## Task 11, scoped re-review of fix round 1 (db84780..0f6ee36): APPROVED for this diff

Read only; nothing was run.

- Important 1 (`paste`): ADDRESSED. The composer must hold the whole line before `_settle`, and `stuck` must arrive.
- Important 2 (`dialog`): ADDRESSED. Judged by the `AskUserQuestion` result in the asking session's transcript.
- Important 3 (cut approval): ADDRESSED. Quotes are whole while the line fits, the room is shared, the note says the missing part may limit the approval; `SKILL.md` and tests updated. The difference from R6 is settled by the ruling (documents to be corrected by the coordinator).
- Important 4: not in this round; the coordinator's full run at the checkpoint.
- Minor, all 7 ADDRESSED: `withdraw`, `midturn`, `adopt` baseline, `techlead` notes, `question`, the `deliver.py` limit comment, `rig.py` folder order.
- New Critical or Important breakage in the diff: none found. `question`, `withdraw`, `midturn`, `adopt` and `techlead` were changed and have not been run since, so the full run has to cover them.

## Task 11, scoped re-review of fix rounds 2 and 3 (dc1b603..96f9936): CHANGES_REQUIRED

Read only; no scenario, test or herdr command was run.

1. `approve`: **Important**, `asystent/scripts/commands.py:149-156`. With a brief queued for a session that is already open or adopted (trust prompt, draft, focused tab), a second or changed approval is now only recorded. Before this diff the `adopted or running` branch came first and queued an approval message behind the brief, which the waiter delivered. Now delivery depends on the assistant remembering "run `approve` again once it is typed": no event tells it when the brief was typed. The queued brief still carries the old approval. `test_an_approval_that_the_queued_brief_does_not_carry_is_said_so` covers only a never-opened assignment. Fix: print the remedy that works at once, "`drop <aid> <n>`, then `brief` again: the new brief carries this approval" (as `SKILL.md` says for changed requirements), or queue the approval behind the queued brief when the session runs. Test the opened case. No double send, no false "delivered" and no change to `withdraw` or `drop` found.
2. `send --answers` alone: **Minor**, `commands.py:199-203` and `:208-213`. The hint is printed for every open question, the owner's too, and closing this way types nothing and records nothing. A model that follows the hint wrongly removes the question from "Open questions". It is conditional ("If this answered it"), and the stopped worker then raises `quiet` after 10 minutes. Fix: say "only if that message carried the answer" and record a note on closing.
3. `done`/`failed` mark: OK, no way found to set a real `done` aside for good or to pass a marked old one as new. **Minor**, `asystent/scripts/view.py:136-150`: the mark is computed against the latest message at read time, so a `send` made after a real `done` arrived (answer to a `question` in the same wake) marks it "about earlier work". It recovers through the new message's `received` and then `quiet` or `undelivered`, at least 10 minutes late. Acceptable as it is; a fix must still mark a `done` from just before a brief was queued.
4. Wake text and `SKILL.md`: OK. The data note still ends the header, session text stays on one line after the colon, and the mark stands before the colon.
5. Scenarios: OK, none loosened. `adopt` is stricter, the fake worker's claim is now real, and the denial wording changes only the FAIL reason.

## Task 11, scoped re-review of fix round 4 (96f9936..65007cb): APPROVED

Read only; nothing was run. No live run reached this code.

- Important (`approve` with a queued brief): ADDRESSED. The approval is queued behind the brief and typed after it, per the ruling.
- Minor (`send --answers`): ADDRESSED. The hint keeps owner questions open and closing leaves a note.
- Minor (mark after a later `send`): ADDRESSED. Only a brief or an approval sets it.
- Checked in the three rules, none found: an approval typed before its brief, a withdrawn one coming back (restore requires it in force), or a double send other than a claim that passed its last check before the newer brief was written.
- New, **Minor**, `asystent/scripts/store.py` `_without_brief`: an approval can stay in force and never be typed. Brief 1 sent; `approve` queues message 2; `brief` (3) drops it with `overtaken=3`; a second `brief` (4) leaves that stamp; `drop` 3 (still overtaken by 4), then `drop` 4 (stamp is 3, not 4): nothing restores message 2, and `drop` says nothing. A further `brief` would carry it, which is the usual next step. Fix: restore every dropped message that has `overtaken`, is in force and is not overtaken any more, without comparing the stamp with `n`; say in `drop` that it waits again.
- Tests: they cover queueing and order (opened, adopted, not opened), a new brief dropping the queued approval, restoring it, the only brief dropped, withdraw, and a brief written after the delivery claim (both outcomes of the recheck). Not covered: two newer briefs dropped (the case above), restore of a message dropped by `_move`, and restore refused for a withdrawn approval.

## Task 11, scoped re-review of fix round 5 (65007cb..eca88c6): APPROVED

Read only; nothing was run.

- Minor (`_without_brief`): ADDRESSED. The stamp is no longer compared with `n`, and `drop` says which message waits again.
- The two missed tests (restore after a `_move` drop, no restore of a withdrawn approval): ADDRESSED. The two-briefs case is covered too.
- New Critical or Important breakage in this diff: none found.
