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
