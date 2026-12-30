# Viewers: herdr-dagr, whosup, herdr-lantern

Read 2026-12-30 from shallow clones; nothing installed or run. Local herdr is 0.9.5, node v24.21.0, python3 present, cargo not found on PATH.

## Recommendation: none for the first version

For "which sessions need me", herdr's own sidebar is enough: set `agent_panel_sort = "priority"` (attention queue), and have the assistant label each pane with `herdr pane report-metadata --token task=...` shown through `[ui.sidebar.agents] rows` (`$task`). Both appear in herdr 0.9.5's `--default-config` / `--help`; not tried live.

If the owner later wants to see assignments, dependencies and "waiting on whom", add **herdr-dagr** (in a pane next to the assistant, local only, small footprint). Not whosup (browser page with input rights to every session) and not Lantern (a second assistant).

| | herdr-dagr | whosup | herdr-lantern |
|---|---|---|---|
| What it is | TUI pane drawing a task DAG from our file | Local web board of all sessions | LLM chat tab that drives herdr, plus readout panes |
| HEAD SHA | `52991f9a95a2b8c11518ed66f9530d938c1ba254` | `638468a807401affc09ca09dd397d06a8c7ef007` | `227bc814c4951136fa2460dcc0a93e8dbe34407f` |
| Latest tag | v0.3.1 (`c0f8b333`; HEAD differs) | v0.2.4 (= HEAD) | v0.21.0 (`73b5d870`); manifest says 0.23.0, untagged |
| License | MIT or Apache-2.0 | MIT (vendors xterm.js) | MIT |
| Linux | yes, x86-64/arm64 musl binaries | yes, needs Node 22.13+, herdr 0.9.0+ | yes, herdr 0.7.5+, Python 3.9+ |
| All sessions automatically | no, only what we write | yes, every herdr session | yes (Field Status) |
| LLM use | none found | none found in the server (local whisper only for voice) | yes, the whole chat; usage readouts call providers |
| Over the sidebar | tasks, deps, gates, attempts, evidence | question text shown, chat/terminal view, alerts, jump | chat, goals, usage, spawning |

## herdr-dagr

- **Installs outside itself:** nothing by the plugin; `scripts/install.sh` puts a binary into the plugin's `bin/`. The keybinding and the producer skill (`npx skills add ... -g`, writes into the agent's skills) are optional manual steps. It writes `messages.jsonl` next to the run file; `src/picker.rs` also writes a small list file (location not checked).
- **Network:** install downloads the release from GitHub and checks commit and checksum, else builds with cargo. Pin `--ref v0.3.1`: an install of HEAD would fall to the cargo build. At run time it talks to the herdr Unix socket (snapshot, events, focus, `agent.prompt`).
- **Caution:** pressing `m` sends an operator message with `agent.prompt` into `run.orchestrator`'s pane, that is into the assistant's composer. Omit `run.orchestrator` to disable messaging.
- **Data we supply** (`CONTRACT.md`, schema v3; found via `$DAGR_RUN`, then `.dagr/run.json`, then `run.json`):

```json
{"dagr": 3,
 "run": {"id": "r1", "title": "asystent", "orchestrator": {"pane": "...", "agent": "..."}},
 "generated_at": "2026-12-30T12:00:00Z",
 "tasks": [{"id": "A1", "title": "...", "kind": "ship", "owner": "lead-1",
   "state": "working", "deps": [],
   "attempts": [{"id": "A1·a1", "n": 1, "cause": {"type": "initial"}, "actor": "lead-1",
     "locator": {"pane": "...", "agent": "..."}, "state": "working",
     "started_at": "2026-12-30T11:00:00Z",
     "liveness": {"last_output_at": "2026-12-30T11:59:00Z"}}]}]}
```

  Required: `run.id`; task `id,title,kind,state`; attempt `id,n,state`; terminal attempts need `outcome{result,evidence}`. Task state must agree with the latest attempt (E150). Optional `projects[]` and `events[]`. Publish by writing a temp file, `dagr check --strict`, then atomic rename. It maps well onto our register; a generator script is better than having the model hand-write it.

## whosup

- **Installs outside itself (plugin path):** `setup.json`/`.env` in the plugin config dir, database, pid, log in the plugin state dir (`~/.config/whosup` when run by hand); a background Node server started by a herdr startup hook, not supervised by herdr, stopped with its `stop` action; may open a browser tab. The `curl | sh` installer can also install herdr, the Herdr or Ovis app, a private Node, and in standalone mode a `systemd --user` unit: use `herdr plugin install` only. A Codex session hook is a separate opt-in.
- **Network:** listens on 127.0.0.1:4790 with no login; "programs on this computer can use the local API, including changing `AGENT_CMD` and sending input to sessions" (README, "Trust model"). Optional Tailscale listener. No telemetry or LLM call found by grep. Browser speech API appears in `index.html`; whether it can send audio to a cloud service was not checked.
- **Data from us:** none; reads pane/agent lists every 3 s and session history (e.g. `~/.claude/projects`).
- **Over the sidebar:** real additions (questions verbatim, answer buttons, resume after reboot), but it is a second control surface that types into the same sessions our assistant steers, and it sits in a browser, not beside the assistant.

## herdr-lantern

- **Installs outside itself:** plugin config (`helper.conf`, `prompt.md`) and state dirs; its own "lantern" workspace with extra panes; optional `lantern-app` in `~/.local/bin`; the desktop path writes `.claude/settings.local.json` hooks inside its work folder (`bin/desktop.py`); Plan Usage may download the CodexBar CLI from GitHub into its state.
- **Network/LLM:** runs a chat on the owner's agent CLI (costs tokens); update check against raw.githubusercontent.com at launch; usage readouts read provider credential files (including `~/.claude/.credentials.json`, used to identify the account) and query provider usage. Codex is launched with `--dangerously-bypass-approvals-and-sandbox` (`launch.sh`).
- **Data from us:** none.
- **Over the sidebar:** much, but it overlaps `asystent` itself: two coordinators would act on the same panes. Reject.

## Not verified

No viewer was run, so rendering, Linux behaviour and width in a split pane are unchecked. "No LLM/network" for dagr and whosup rests on reading manifests, install scripts and grep, not a full source audit; whosup is large and was sampled. Release assets for dagr were not downloaded. Lantern was sampled, not audited.
