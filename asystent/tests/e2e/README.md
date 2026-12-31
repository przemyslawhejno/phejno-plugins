# End-to-end check

Real Claude Code sessions (haiku) work through the plugin in a herdr server of their own. It costs tokens and takes several minutes, and `unittest discover` does not run it.

```bash
asystent/tests/e2e/run.sh              # every scenario, at most three sessions at once
asystent/tests/e2e/run.sh question     # one, or several, by name
asystent/tests/e2e/run.sh --list
```

Each scenario prints `PASS` or `FAIL <reason>` with its duration; a failed run in which the permission check denied a command says `denied by the permission check: <command>` first; `NOTE` lines record what was observed. The exit status is 1 when any fails. The register, event log, messages, transcripts, pane screens and git history of a failed scenario stay in the evidence folder it names under `/tmp`; a run with no failure removes the folder.

Needs `herdr`, `claude` (signed in, with the herdr integration hook installed), `git` and `python3`; `techlead` also needs the installed `tech-lead` plugin.

| Scenario | What has to happen | Sessions |
|---|---|---|
| `report` | from the owner's request to a commit, `done`, the wake and the acknowledgement; notes whether the classifier stopped the worker's `report` | 2 |
| `question` | a question wakes the assistant and the answer reaches the worker | 2 |
| `esc` | a report after Esc in the assistant wakes it | 1 |
| `midturn` | a report in the middle of the assistant's turn is not lost | 1 |
| `compact` | a report after `/compact` wakes it | 1 |
| `resume` | after `/exit` and `--resume` the register follows, the digest is given, the event left meanwhile arrives | 1 |
| `adopt` | a session at work is adopted by name: rules, reports, no approval, its work goes on; then `approve`, `brief`, `done`; a second session gets nothing typed | 3 |
| `draft` | a draft in the worker stays untouched and the message goes out once it is cleared; how a scrolled pane reads | 2 |
| `paste` | a doorbell left unsubmitted gets its Enter, also that of a 2000-character approval; the latter typed by `flush` arrives | 1 |
| `dialog` | a question with descriptions and a wrapped label parses, is shown and answered on the owner's word | 2 |
| `trust` | a folder-trust prompt is reported, the brief stays queued | 2 |
| `gone` | the worker's Claude exits: `pane_closed` wakes the assistant; notes what becomes of the session name | 2 |
| `withdraw` | a withdrawn approval stops the work | 2 |
| `techlead` | `/tech-lead:run --auto` ends merged and pushed to a local bare repository, or `blocked` with the reason (15 minutes) | 2 |

The scenarios with a fake worker (`esc`, `midturn`, `compact`, `resume`) use a plain shell pane that runs the real `report`.

## What is isolated, and what is not

- The herdr server is `herdr --session asy-e2e-...`, started with a bare environment, `XDG_CONFIG_HOME`, `ASYSTENT_HOME` and no desktop bus. The owner's herdr, its configuration and `~/.local/state/asystent` are not touched.
- Projects are made in `~/Developement/local/asystent-e2e-*` (`E2E_PROJECTS` sets another parent). The parent has to be trusted by Claude Code. Trust is not inherited by a git repository, so each session starts in a plain folder and the repository is its `repo` subfolder. `origin` is a bare repository under `/tmp`.
- `trust` uses a folder under `/tmp`. No trust or permission prompt is ever answered.
- On every exit (also Ctrl-C) the server is stopped and its session deleted, the notifier and hooks whose environment names this run's state directory are ended, and the temporary folders are removed. A script killed with `SIGKILL` leaves them behind.
- Claude Code's own records stay: transcripts under `~/.claude/projects/*asystent-e2e*`.
- The sessions use your Claude settings, permission mode and installed plugins.

## The `claude` wrapper

A wrapper named `claude` comes first in `PATH` of the test server, so both the script's sessions and those `asystent open` starts run it. It adds `--model haiku` and `--plugin-dir <this checkout>/asystent`, and sets `CLAUDE_CODE_SUBAGENT_MODEL=haiku` so that subagents cost little too. It adds no permission flag.

## Last result

2026-12-31, herdr 0.9.5, Claude Code 2.1.358, after the fourth fix round: `adopt` and `withdraw` 0 of 1, both ended because auto mode paused a plugin command again and again and the session gave up (`report` in the adopted session, `open` in the assistant). After the third fix round: `adopt` 2 of 3 (the third: auto mode paused the adopted session's `report received` twice and the session gave up), `compact`, `resume` and `report` 1 of 1. After the second fix round: `esc`, `question` and `midturn` 3 of 3, `withdraw` 1 of 1. The other scenarios were not run on this code.

The auto-mode classifier now and then stops a command, also the first one after Esc; a scenario can fail for that alone.
