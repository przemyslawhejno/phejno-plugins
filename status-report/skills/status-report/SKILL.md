---
name: status-report
description: Use when the owner asks where the work stands ("jaki progress", "progress?", "status", "podsumowanie", "ile zostało", "kiedy koniec", "what's going on"), on a schedule in a long autonomous session, or right after a release or a closed stage. Gives one overall % to release, an expected finish, the tasks in progress with stage, % and time left, what is done, what is next and what delays it.
---

# Status report

The owner reads this instead of the scrollback. The first line must answer: how far, is it released, when does it end. Every number comes from a source you just checked, never from memory.

## When

- **On request.** Always the full report, however short the question ("jaki progress?") and however recent the previous one.
- **Periodic.** In a long autonomous session, every `interval_hours` from the config (default 3). Schedule a recurring prompt "status report" once (CronCreate or `/loop`) when the owner asks for periodic reports or the session turns autonomous. Say once that it is set and how to stop it.
- **On a stage.** After a release, a merged stage or a closed milestone: the first line and what was done.

## Scope

Report the work of this session. When the owner asks about all projects, or the session runs several, use the several-projects form. Name other sessions' work only where it delays yours, or say that you have no current data on it.

## Gather facts

1. `python3 <skill dir>/scripts/facts.py --root <project root>`: releases since the last report, milestone checklists, issues in progress and waiting on the owner. The config is `.claude/status-report.json`; its fields are in this plugin's `README.md`.
2. Tasks really done: compare the ledger or plan with the branch (merged commits) and the issue checklist. A ledger lags when work runs outside its checkpoints. Use what is merged, and say in one line when the sources disagree.
3. Running agents, CI runs and background jobs, with their current state.
4. Open questions for the owner. Drop those already answered in the conversation or the issue.
5. `python3 <skill dir>/scripts/progress.py --done <n> --total <n> --closing-done <n> --start <ISO time work began>` (add `--ledger <path>` to compare with the ledger): overall % and the expected finish.

After a full report, run `facts.py --mark` so the next one starts from now.

## Percent

- **Overall % counts to the release.** Units are the tasks plus the closing steps still needed: full tests, final review, merge, release (4 by default; `--closing-total` when the project has others). 100% means released, never "code ready".
- A task's own % is an estimate, marked `~`, from its stage: code, review, fixes, tests, merged.
- Without a task list, use the issue checklist. With neither, give `~` and say what it rests on.

## Time

- Always give an expected finish: clock time within a day, otherwise days. `progress.py` returns a range, because past work took 1 to 2.5 times what its pace suggested. Give the range, not its lower end.
- Prefer a measured time (the last run of the same suite, frames per minute) to the pace when you have one.
- Tasks and release may end at different times. Give both.
- No basis: write that the time is unknown and what it depends on. Never invent one.
- When an earlier estimate turned out wrong, say so and give the new one.

## Format

The owner's language (the config's `language`, else the conversation's). Plain console Markdown: bold labels, short tables, numbered lists. No emoji or status icons; write the state in words. One project:

```
**<Name> (#<issue>): <pct>% do wydania, jeszcze niewydane.**
Zadania: <done> z <total>, koniec ok. <from>–<to>. Wydanie: <time, or unknown and why>.
Podgląd: <url, when there is one>

| W toku | Etap | % | Do końca |
|---|---|---|---|
| <task in owner terms> | <concrete step, e.g. "poprawki, runda 3 z 5"> | ~70 | 1–3 h |

**Zrobione od ostatniego raportu:** <short list, with releases>
**Do wydania zostało:** 1. …, 2. …
**Co opóźnia:** <the real cause, or leave the line out>
**Pytania do Ciebie:** <count and whether any blocks>. Napisz „pytania”.
```

Several projects: one opening line for the whole, then one table with a row per project (project, stage, %, expected finish, what is left), most advanced first. Paused projects go in one line below. Then the same closing lines.

- When everything is finished, the first line says 100%, released in which version, and whether the session can be closed.
- When nothing moved, still give the full report and say what it is waiting for.
- Keep it under one screen. Detail lives in the issues.
- Codes (rooms, elements) come with a human name.
- A red run is written as red and a skipped step as skipped.

End with one line saying whether you keep working on your own.

## Questions

The report gives only their number. Open them at once with `status-report:questions` only when one blocks the work; otherwise wait until the owner asks.
