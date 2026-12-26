# Whole-branch review: tech-lead-watch (c697744, c24f3e6)

**Verdict: CHANGES REQUIRED** - Critical 0, Important 2, Minor 7

Suites, run on the branch:
- `python3 -m unittest discover tech-lead/tests`: Ran 179 tests in 1.156s, OK
- `python3 -m unittest discover status-report/tests`: Ran 3 tests in 0.044s, OK

`W` = `tech-lead/skills/watch/SKILL.md`, `M` = `tech-lead/skills/tech-lead/SKILL.md`.

## Important

### I1. Nothing ends the watch when the work ends (M:178-183, W:60-62)

After Finish, the schedule keeps firing on a completed initiative: every hour a turn of the top model that reports "nothing changed". This contradicts the point of `Turn economy`. W:14 replaces the prompt only if another initiative starts in the same session.

Handle it in the main skill's Finish (step 12), with a fallback in the watch for a finish that left a long run going.

M, step 12, last paragraph, after "...then `superpowers:finishing-a-development-branch`.":

> Then end the watch as `tech-lead:watch` says (End), unless a run you started, such as CI or a release, is still going.

W, rename the last section `## Stop, change or end` and append:

> **End.** When the initiative is finished and nothing you started is still running, delete the scheduled prompt yourself and say so in one line. This is not a stop by the user: do not note it as one, so the next initiative sets the watch again.

The last sentence matters: without it, W:15 could keep the watch off for the next initiative in the same session. "Finished" must mean that Finish has run, not that `ledger.py next` prints `all tasks complete`, which is already true before the final review. The section test (`test_skill_docs.py:340`) changes with the heading.

### I2. The tests do not pin R2/R5 or the anti-goals (test_skill_docs.py:137-152, 219-223, 334-336)

Checked by mutation on a scratch copy; the whole suite stayed green both times:
- M:32 cut to "Load `tech-lead:watch` without asking the user." (every start, resume and compaction removed). `new or resumed` already occurs in step 4 and `after compaction` in step 1, both on master, so those two assertions prove nothing. The plan's Review Focus item 2 names `after compaction` as the pin.
- In W: the list-before-scheduling step removed, "Nothing changed: one line" changed to "a full report", and the limits on the status report and on unapproved work removed. `one line` occurs 4 times and `when present` twice, so they match elsewhere.

Fix the first by asserting on the step itself:

```python
    def test_watch_is_set_at_every_start(self):
        start = read(SKILL).split("## Start of work")[1].split("## Process")[0]
        step = [l for l in start.splitlines() if "tech-lead:watch" in l]
        self.assertEqual(len(step), 1)
        for s in ("new or resumed", "after compaction", "without asking"):
            self.assertIn(s, step[0])
        self.assertIn("docs/watch.md", read(LAYOUT))
```

Fix the second in `REQUIRED_IN_WATCH`: replace `one line` with `Nothing changed: one line`, and add `List the session's scheduled prompts`, `never produces the owner's status report` and `never starts work outside the approved plan`. When I1 lands, also pin its Finish sentence.

## Minor

- **m1. A stop or a new interval is not reliably remembered (W:15, W:62).** The journal is shared by all sessions of the initiative, but the note need not say which session it belongs to. A changed interval is not noted at all, so a re-created schedule falls back to the default. Proposed W:62: "Note a stop or a new interval in `journal.md` with the date and time, as valid for this session only: a setup after compaction follows it, a new session ignores it." Proposed W:15: "When the user stopped the watch earlier in this session (the conversation or its note in `journal.md`), leave it off; when they changed the interval, use theirs." With no scheduling tool, a stop must also end the wave-checkpoint checks.
- **m2. Schedules expire (W:12-22).** CronCreate's own description says recurring jobs auto-expire (7 days in some local transcripts, 30 in others), with a last firing marked as such. A long session then loses the watch silently. Add to Setup: "When a firing says it is the last run, schedule the prompt again."
- **m3. No initiative folder yet (W:14, W:19).** At session start or after compaction there may be no initiative, so the prompt has no path. Add: "Set it up once the initiative folder exists."
- **m4. Conflict with Turn economy (M:207, W:32, W:19).** M allows one `ledger.py next` per wave; the watch runs it at each firing. Add to M:207: "the watch's own `next` is the exception". Every firing also reloads the skill text; the prompt could say "load tech-lead:watch unless its text is in context".
- **m5. React is looser than the rules it cites (W:41-44).** The Cleanup table says to read a stuck agent's output first, and to stop superseded work without re-dispatching; the main skill classifies each failed attempt. Proposed W:42: "A stuck agent: read its output, stop it, then re-dispatch by the main skill's Escalation. Superseded work: stop it only."
- **m6. Limits against the wave-checkpoint report (W:55-56, M:168, M:183).** A firing may complete a wave, and the main skill then wants a short report, followed by questions. Add to W:56: "A checkpoint, release or gate reached while reacting follows the main skill as usual." This keeps the ban on reports and questions caused by the schedule alone.
- **m7. Near-duplicate tests.** `test_packaging.py:79` (watch file exists) repeats what `WatchSkillTest` already proves by reading the file; `"tech-lead:watch"` in `REQUIRED_IN_SKILL` (`test_skill_docs.py:75`) repeats the start-of-work test. Both came from the plan; drop them. More useful: run the existing `../../scripts/` reference check of `test_packaging.py:77` over W as well.

## Checked

**1. Spec coverage**

| Req | Result |
|---|---|
| R1 | Covered (W) |
| R2 | Covered (M:32, W:12-22); weakly tested, I2 |
| R3 | Covered (W:16, W:35, layout.md) |
| R4 | Covered (W:62); m1 |
| R5 | Covered (M:32, W:14); weakly tested, I2; m2 |

No contradiction with the non-goals or anti-goals: no script or hook, `status-report` untouched, no questions, one watch schedule. The separate status-report schedule existed before and M:167 tells them apart.

**2. As instructions.** Setup, a firing, compaction and "stop the watch" can each be followed from the file alone, apart from the minors above. A firing cannot pass a gate (W:58). The description lists triggers only and does not summarise the workflow.

**3. The four added rules**

| Rule | Judgement |
|---|---|
| Stop noted in `journal.md` | Sound and needed for R4 with R5; tighten per m1 |
| Prompt naming another initiative is replaced | Sound; keeps one schedule per session |
| Nearest expressible interval | Sound; cron cannot express e.g. 45 or 90 minutes evenly |
| `ledger.py next` only with a ledger | Sound; there is none before planning |

None is over-reach.

**4. Finish gap.** Confirmed: I1.

**5. Portability.** Met: W:34 names facts, not commands or paths, and has "where the machine has a battery".

**6. Packaging.** Version 0.5.0 and the description match in both manifests; the README strings are present.

**7. Standards.** Terse imperative English; frontmatter exactly `name` and `description`; M is 243 lines, W 62.

Not tested: a live session setting up, firing and compacting. The judgement on model behaviour comes from reading.
