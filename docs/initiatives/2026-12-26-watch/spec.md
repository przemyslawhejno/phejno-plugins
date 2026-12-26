# tech-lead: watch (short design)

Approved by the owner 2026-12-26 ("tak, zatwierdzam z nazwą watch").

## Intent

Every session started with tech-lead keeps watch over its own work without being asked: on a schedule it checks what changed (agents, long jobs, the ledger, the machine) and acts on it. Today this exists only where a project's own document demands it; a long job that ends while the session is idle is otherwise noticed by nobody.

The owner's words: the function should be built into tech-lead as a skill, and every session started with tech-lead should use it automatically.

## Goals

- R1. A skill `tech-lead:watch` holds the check: what to look at, how to react, how to answer.
- R2. The main tech-lead skill sets the watch up at every start of work, new or resumed, once per session, with no question to the user.
- R3. A project can add its own checks in `docs/watch.md`; without that file the common list runs.
- R4. The user can stop the watch or change its interval with one sentence.
- R5. The watch survives context compaction: after it, the session checks that the schedule still exists and sets it again when it does not.

## Non-goals

- No status report for the owner: that stays the periodic report of `Owner decisions` (and `status-report`). The watch is for the session.
- No new script, hook or scheduler: the session schedules a recurring prompt with the harness's own tool.
- No change to `status-report`.

## Anti-goals

- A watch that produces a report on every firing. Nothing changed = one line.
- A watch that asks the user anything on its own schedule.
- Two schedules for one session.

## Constraints

- A hook cannot schedule anything; only the session can (CronCreate, or `/loop` where CronCreate is missing). "Automatic" therefore means an instruction in `Start of work`.
- `SKILL.md` of tech-lead must stay under 300 lines (242 today); the detail lives in the new skill.
- Repository standards: terse imperative English, no `model` or `effort` in frontmatter, one behaviour one test, stdlib `unittest`.

## Approaches

1. **A separate skill `tech-lead:watch`, set up by the main skill (chosen).** The check can be run by hand, the main skill gains a few lines, the recurring prompt is short and names the skill.
2. Put it into `status-report`. Rejected: a separate plugin that not every session has, and its reader is the owner, not the session.
3. Write the whole check into the main skill. Rejected: no way to invoke it by name, and the main skill grows towards its length limit.

## Design

### Skill `tech-lead/skills/watch/SKILL.md`

- **Setup** (once per session): list the session's scheduled prompts; when no watch prompt exists, schedule one recurring prompt, default every hour, off the full hour. The prompt names the skill and the initiative folder. Tell the user in one line that the watch is set and how to stop it. With no scheduling tool, say so once and run the check at each wave checkpoint instead.
- **Check** (each firing), facts read now, never from memory:
  1. own agents and background jobs: finished, stuck, superseded (model-manager's cleanup table);
  2. long runs the session started (CI, suites, releases): result read from the log or the service, not from a progress counter;
  3. `ledger.py next` for the initiative;
  4. the open-question queue: anything answered or newly blocking;
  5. the machine: free memory, free disk on the project's volume, mains power where the machine has a battery;
  6. the project's own checks from `docs/watch.md`, when present.
- **React**: act at once on what changed, within the session's standing rules (a finished run is read and its next step started; a stuck agent is stopped and re-dispatched; a machine limit pauses heavy local work and is said plainly). Record in `journal.md` only what changed the work.
- **Answer**: nothing changed = one line. Otherwise what changed and what was done, briefly.
- **Limits**: the watch never asks the user a question, never reports for the owner, never starts work outside the approved plan, and never treats its own firing as user input or approval.
- **Stop or change**: on the user's word, delete or replace the scheduled prompt and confirm in one line.

### `docs/watch.md` (project file, optional)

Free-form list of extra checks with their commands, and optional `Interval: <n> min`. Described in `layout.md`.

### Main skill

- `Start of work`: one new step — load `tech-lead:watch` and set the watch up, at every start, new or resumed, and after compaction.
- `Owner decisions` › Status report: one sentence saying the watch is separate from the periodic report.
- `Paths` / `layout.md`: `docs/watch.md`.

### Packaging

- Version 0.5.0 in `plugin.json` and the marketplace entry; descriptions mention the watch.
- `tech-lead/README.md` and the root `README.md`: a short section.
- Tests in `tech-lead/tests/test_skill_docs.py` and `test_packaging.py`: the new skill's frontmatter and required items; the main skill's `Start of work` names the watch; `layout.md` names `docs/watch.md`.

## Added after the review (2026-12-26)

- The last section of the skill is `Stop, change or end`: when the initiative is finished (Finish has run) and nothing the session started is still running, the session ends the watch itself; the main skill's Finish step says so. Reason: without it a finished initiative kept waking the session every hour.
- Scheduled prompts can expire: Setup is re-run at each wave checkpoint.
- A stop or a new interval is noted in `journal.md` as valid for that session only.

## Left to the builder

Wording of the skill, the exact recurring prompt text, the names of test methods.
