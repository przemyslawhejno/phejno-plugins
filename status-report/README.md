# status-report

Two skills for the owner of long, autonomous Claude Code sessions.

- `status-report:status-report` answers "jaki progress?": overall % to release, expected finish, tasks in progress with stage, % and time left, what is done, what is next and what delays it. Also runs periodically and after a release or closed stage.
- `status-report:questions` answers "jakie pytania?": the open decisions one by one in a choice dialog, recommended answer first, with a sketch, frame or mockup where the matter is visual. Answers are recorded with their date.

The overall % counts the closing steps too (full tests, final review, merge, release), so 100% means released.

## Project config

`.claude/status-report.json` in the project root (all fields optional):

```json
{
  "language": "pl",
  "interval_hours": 3,
  "tag_pattern": "atlas-v*",
  "milestones": [
    {"label": "M1", "issue": 449},
    {"label": "M2", "issue": 450}
  ],
  "paused_labels": ["odłożone"],
  "in_progress_labels": ["in-progress"],
  "owner_labels": ["question"]
}
```

- `tag_pattern`: release tags; those newer than the last report are listed as done.
- `milestones`: issues whose `- [ ]` / `- [x]` checklist gives the %. A closed issue is 100% when its checklist is complete.
- `paused_labels`: a milestone carrying one of these shows as paused.
- `in_progress_labels`, `owner_labels`: open issues listed as in progress and as waiting on the owner.

## Scripts

`skills/status-report/scripts/facts.py --root <project>` prints the facts as JSON (needs `git` and an authenticated `gh`).
`--mark` saves now as the time of the last report, which is the default `--since` for the next run.

`skills/status-report/scripts/progress.py --done <n> --total <n> [--ledger <ledger.json>] [--closing-done <n>] [--start <ISO time>]` prints the overall % and the expected finish of the tasks as a range: 1 to 2.5 times what the pace so far suggests. It gives no estimate below 3 finished tasks, and reports when the ledger disagrees with the given counts.
