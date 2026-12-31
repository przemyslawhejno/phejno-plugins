# Lens re-review: security, wave 4, task 8, fix round 1

Scope: `13eb839..abe6741`, against `lens-security-4.md`. By reading only; tests were not re-run and no scenario was reproduced. Line numbers are those at `abe6741`, relative to `asystent/scripts/`.

**Verdict: APPROVED. 4 Important and 9 Minor findings addressed. No new Critical or Important breakage. 4 new Minor, not blocking.**

## Important

1. **Role moved through hook input: ADDRESSED.** `role.py:187-231`. The registered id counts only from the registered process (pid and start time) or once that process is gone; a new id only from that process with `source: clear`. It is checked again under the lock. While the assistant runs, the two-step takeover and the stolen waiter are both refused. For what remains once it is gone, see "Concern 3".
2. **Assistant-only gate passed by variables: ADDRESSED.** `role.py:67-109`. `CLAUDE_CODE_SESSION_ID` is required, and the caller's nearest `claude` ancestor must be the registered process. A tool that hides parent processes gets a refusal, not a pass. When no process was registered, only the variables are checked, as stated in the first review.
3. **A worker taking the role with `start`: ADDRESSED.** `role.py:112-184`, `commands.py:86-97`. Refused: a running registered process that is not the caller's, a session or pane of an open assignment, and a herdr that does not answer. Only a missing or refusing socket counts as gone. A takeover notifies the owner.
4. **Worker text without a data notice: ADDRESSED.** `view.DATA_NOTE` stands at the top of the digest, `show` and `dialog`, and in the wake text. It is in the digest's fixed head, so cutting cannot remove it.

## Minor

- Label imitating the owner's words in `answer`: ADDRESSED, `sessions.py:197-199`; owner's words first and uncut in the digest.
- `report --file` on any file: ADDRESSED, `commands.py:286`, `:299-303`; links are resolved and outside files are marked.
- Unexpected report marking a message `received`: ADDRESSED; its own kind `unexpected` wakes and applies to nothing, also when the log is replayed.
- `project` and `agent` raw in `show`: ADDRESSED.
- Control characters in errors and dialogs: ADDRESSED.
- Wording of the offer line: ADDRESSED.
- Report length: ADDRESSED for the text; see new Minor 2.
- Title in the approval file: ADDRESSED.
- Permissions of `bin`: ADDRESSED.

## Concern 3: two hook calls once the assistant's process is gone

Acceptable, Minor. It needs forged hook input on purpose, and only works while no assistant runs. `start` would give an unassigned session the same role, so what is lost is the notification to the owner.

One correction: it is not limited to unassigned sessions. `_assigned` (`role.py:209-210`) gets the assistant's id from the forged input and the pane from `HERDR_PANE_ID`, so a worker that unsets that variable passes too. In `start`, a worker can likewise pass by giving a false session id and no pane, but there the owner is notified. Both are deliberate evasion, in the same class as editing the register, and belong under the README's known limit.

Cheap improvement: when `rebind_assistant` changes `claude_pid`, notify the owner: "Asystent działa teraz w panelu X". An honest resume shows it once, and a silent takeover is no longer silent.

## Checked in the new code, no finding

- **`drop`:** assistant only. It changes a message only while `queued`, under the register lock that typing also claims it with, so it cannot report as dropped something that is then typed.
- **Replacing the notifier:** the pid is signalled only if it is above 1, its start time matches the record, and its command line holds both `asystent.py` and `notifier`. A reused pid fails. The gap between proof and signal is negligible. An unreadable or old record means nothing is ended. Only the assistant's hooks and an accepted `start` get there.
- **Failed register write in the hook** (`role.py:229`): gives the role to nobody; the waiter checks the register itself.

## New, Minor, not blocking

1. `commands.py` `drop`: dropping an `approval` message leaves the approval itself in the register. The digest still shows it as the owner's, and a later `brief` relays the latest approval. After compaction a withdrawn approval looks valid (R20). Fix: after dropping an `approval`, print that the approval is still recorded and that the withdrawal must be noted with `note <aid> decision`; Task 9's skill says the same.
2. `commands.py:282-312`: the length limit covers `text` only. `--tag` and `HERDR_PANE_ID` are unlimited, and a long pane value pushes the "file outside the project" mark past the digest's cut. Fix: limit the tag to about 200 characters and pass the pane through `one_line(..., 40)`.
3. After `/resume` of another conversation in the assistant's tab, the old waiter still runs (the implementer's concern 2). Its wake, "act on each event", can reach a conversation without the role. That conversation cannot run assistant commands, so the effect is confusion and a lost wake. Fix: `_wanted` leaves when herdr has shown another session id in the assistant's pane for some seconds.
4. `commands.py:94-97`: the takeover notification is sent after the role is taken; an `OSError` from it ends `start` with an error before the digest. Fix: catch it and print that the owner could not be notified.

## Still to check live (Task 11)

The process check from Claude's Bash tool; `/resume` followed by `start`; replacing a real notifier.
