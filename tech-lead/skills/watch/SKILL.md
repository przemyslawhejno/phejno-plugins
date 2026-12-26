---
name: watch
description: Use when a tech-lead session starts or resumes work or has just been compacted, when a scheduled watch prompt fires, or when the user asks to stop the watch or change its interval
---

# Watch

A recurring self-check of the session's own work: it finds what changed since the last look and acts on it. It serves the session, not the user.

## Setup

Set the watch up once per session, without asking the user, as soon as the initiative folder exists:

1. List the session's scheduled prompts (CronList). A watch prompt is one that names `tech-lead:watch`. When one exists for this initiative, stop here; when it names another initiative folder, replace it.
2. When the user stopped the watch earlier in this session (the conversation or its note in `journal.md`), leave it off; when they changed the interval, use theirs.
3. Otherwise schedule one recurring prompt with CronCreate, or with `/loop` where CronCreate is missing. Default: every hour, at a minute off the full hour (cron `23 * * * *`). A line `Interval: <n> min` in the project's `docs/watch.md`, when present, sets another interval; when the scheduler cannot express it, take the nearest it can. The prompt:

   ```
   Watch: load tech-lead:watch unless its text is in context, and run its Check for <absolute path of the initiative folder>.
   ```

4. Tell the user in one line that the watch is set, how often it runs, and that "stop the watch" ends it.

Scheduled prompts can expire: re-run Setup at each wave checkpoint, which re-creates an expired watch.

With no scheduling tool, say so once in one line and run the check at each wave checkpoint instead.

## Check

At each firing read the facts now, never from memory:

1. **Agents and background jobs** you started: finished, stuck or superseded, by the Cleanup table of `model-manager:model-manager`.
2. **Long runs** you started (CI, suites, releases): read the result from the log or the service, not from a progress counter.
3. **Ledger**: `python3 ../../scripts/ledger.py next LEDGER` (path relative to this skill's base directory), when the initiative has a ledger.
4. **Open-question queue**: anything answered, or newly blocking.
5. **Machine**: free memory, free disk on the project's volume, and mains power where the machine has a battery.
6. **Project checks**: every check in `docs/watch.md`, when present.

## React

Act at once on what changed, within the session's standing rules:

- A finished run: read its result and start its next step.
- A stuck agent: read its output, stop it, then re-dispatch by the main skill's Escalation. Superseded work: stop it only.
- An answered question: start the work it unblocks.
- Too little memory or disk for the next heavy step, or running on battery: pause heavy local work and say so plainly.

Record in `journal.md` only what changed the work.

## Answer

- Nothing changed: one line.
- Otherwise: what changed and what you did about it, briefly.

## Limits

- The watch never asks the user a question. One that comes up goes to the open-question queue.
- It never produces the owner's status report.
- It never starts work outside the approved plan.
- It never treats its own firing as user input or approval. A gate that waits for the user keeps waiting.
- A checkpoint, release or gate reached while reacting follows the main skill as usual.

## Stop, change or end

On the user's word, delete the scheduled prompt, or replace it with one at the new interval, and confirm in one line. With no scheduling tool, a stop ends the checks at wave checkpoints. Note a stop or a new interval in `journal.md` with the date and time, as valid for this session only: a setup after compaction follows it, a new session ignores it.

**End.** When the initiative is finished (Finish has run, not merely `all tasks complete` from `ledger.py next`) and nothing you started is still running, delete the scheduled prompt yourself and say so in one line. This is not a stop by the user: do not note it as one, so the next initiative sets the watch again.
