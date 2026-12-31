# Spikes, 2026-12-30

Run in a separate herdr session `asystent-test` (herdr 0.9.5, Claude Code 2.1.358, haiku and sonnet workers), since deleted. One run each, so these are observations, not guarantees.

| Question | Result |
|---|---|
| Event delivery | `pane.agent_status_changed` arrives as `{"event":"pane.agent_status_changed","data":{"pane_id","workspace_id","agent","agent_status"}}`; `blocked`, `idle`, `working`, `done` all seen |
| Prompt onto a draft | `herdr agent prompt` appends to the draft and submits both. The guard in R7 is necessary |
| Telling a draft from a suggestion | Composer row is `❯` + NBSP + text between two horizontal rules. Suggestions are wrapped in `ESC[2m`; typed text has no dim. Past prompts in the transcript also start with `❯` |
| Prompt right after `agent start` | Once, the text was pasted but not submitted: `agent_prompt_stalled`, text left in the composer. A single `enter` submitted it |
| Prompt while working | Queued by Claude Code and answered; composer reads empty meanwhile |
| Slash command | `agent prompt <name> "/status-report:questions"` runs the skill |
| Relayed approval | Sonnet in auto mode followed the brief, committed and pushed to a local bare repository. A real remote or a release was not tried |
| Reporting | Running the report script outside the project raised no permission prompt in auto mode |
| Question dialog | Pane `blocked`; screen has `Ask · <header>`, numbered options and `enter to select`; the digit key answered it. `agent prompt` is refused with `agent_blocked` |
| Untrusted folder | `agent start` returns `agent_not_ready`, pane `blocked`, screen `Trust this folder?` |
| Waking | A `Stop` hook with `asyncRewake: true` and exit 2 wakes the idle session with its stderr, also after `/compact`. The waiter armed before compaction survived it |

Not checked: the look of permission prompts, multi-select dialogs, sidebar rows, the plugin popup.
Caution: a herdr server started from a Claude session passes `CLAUDE_CODE_*` to its panes. Test servers start with `env -i`.

## Second round, after the plan review

| Question | Result |
|---|---|
| `asyncRewake` on `SessionStart` | Wakes a session that has had no turn yet |
| `asyncRewake` on `UserPromptSubmit` | Armed at the message, survived Esc and woke the session afterwards. The wake itself also triggers `UserPromptSubmit`, so the waiter re-arms at once |
| `Stop` after Esc | The hook did not run |
| Hook parent process | `sh`, not `claude`: walk up the process tree |
| Bash permission prompt | Pane `blocked`; no `Ask ·`; footer `tab to amend · ... · esc to cancel`. Captured in `fixtures/permission-bash.ansi` |
| herdr notifications on Linux | Source of v0.9.5, `src/platform/linux.rs`: `notify-send --app-name Herdr -- <title> <body>`, no action; the target is dropped. GNOME reports the `actions` capability; notify-send 0.8.8 has `--action` and `--activation-token-fd`. The click itself was not tried |

Not checked: a wake arriving in the middle of a turn; `StopFailure`; edit and plan-approval prompts.

## During wave 1

| Question | Result |
|---|---|
| Event names on the socket | `pane.agent_status_changed` with a dot; `pane_created`, `pane_focused`, `pane_closed` with an underscore |
| Subscribing with a pane that is gone | The whole request fails with `pane_not_found` |
| `report-metadata` | The pane id must come before the options; `--help` shows it last |
| `pane.focused` | Arrives on a focus change, so held messages can be retried on it |
| Prompt text starting with `-` | Accepted as the positional argument; a preceding `--` is rejected |

## 2026-12-31 status numbering (herdr 0.9.5, throwaway session, one run)
- `state_change_seq` went 1 (idle after start), 3 (`done` after one turn). `done` to `idle` by focusing the tab kept it at 3.
- After `server stop` and a new start the same Claude session id came back in the same pane, and `state_change_seq` started again at 0, then 1 (`unknown`), then 2 (`idle`). A key made of session id and `state_change_seq` can therefore repeat after a restart.
- One second after the restart the session was already listed. Shorter gaps were not measured.

## 2026-12-31 plugin hooks live (Claude Code 2.1.358, haiku, `--plugin-dir`, throwaway session, one run)
- Before `start` the hooks created nothing in the state directory.
- `start` run by Claude's Bash tool registered the session; the next Stop armed the waiter.
- A `question` event written while the assistant was idle woke it within the 12 s watched. It asked the owner instead of answering on its own.
- After `/clear` the register held the new session id with the same process, and a waiter was armed again.
- The notifier outlives `herdr server stop` and keeps trying to reconnect. A test must end it itself.

## 2026-12-31 role and gate live (same setup, two haiku sessions, one run)
- An "A" command from the assistant's Bash tool worked, so the process check sees its parents there. The same command from another session gave `error: this session is not the assistant`; `start` from it was refused.
- In that other session the auto-mode classifier blocked the first attempt to run `asystent.py start` until Claude had read the script. Whether it does this to a worker's `report` through the launcher is to be checked in the end-to-end run.
- After `/clear` the role and a waiter moved to the new session id. After `/resume <earlier id>` herdr showed the earlier id, the register kept the newer one, and the waiter of the newer one went on running.

## 2026-12-31 /resume live (a07ff63, one haiku session, one run)
- `/resume` of another conversation in the assistant's tab: the role stayed, the waiter's record was cleared and its process ended.
- `/resume` back: a waiter was armed again without `start`, and a `question` event woke the assistant.
