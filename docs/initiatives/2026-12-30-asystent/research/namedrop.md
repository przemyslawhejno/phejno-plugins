# Prior art: namedrop as assistant <-> lead message transport

Date: 2026-12-30. Method: static reading of a shallow clone. Nothing was built, installed or run. No `herdr` command was run that changes anything, and nothing was sent to a pane.
Code and line numbers are from tag **v1.14.3**, commit `2497895ecc949e0f0e868907365a3d4a9996b293`, unless marked otherwise.
Local tools: herdr 0.9.5, Claude Code 2.1.358.

## Recommendation: `pattern` (do not take it as a dependency)

It does the hard part (waking a pane without clobbering a draft) better than a naive `herdr agent prompt`. But it is a large, young, fast-moving multi-agent collaboration product, and our need is a small part of it:

- Its unit is one request and one reply. Several messages per assignment do not fit that model directly.
- It changes the behaviour of every Claude session on the machine (hooks, `@name` interception of the owner's prompts, permission rules, shell PATH, herdr keys).
- Already-running leads need at least `/reload-plugins`.
- For the assistant's inbound side we do not need to type into a pane at all (see the comparison).

Copy these ideas: the draft check before typing, "between turns" detection from a Stop hook, a short pointer line with the body delivered by file or hook, and a durable queue with a 24 h hold.

If the owner prefers to adopt it anyway, pin `v1.14.3` / `2497895ecc949e0f0e868907365a3d4a9996b293` with `herdr plugin install ericbust/namedrop --ref <sha>`, not the README's `--ref main`. A full-commit pin also turns off update checks (docs/herdr.md, "Update Namedrop").

## Facts

| Item | Value |
|---|---|
| Latest release | v1.14.3 (2026-12-24), commit `2497895ecc949e0f0e868907365a3d4a9996b293` |
| `main` | `0c2b248a4527324b49c48a362a5dc53b3d105ce7`. Cargo.toml and CHANGELOG say 1.15.0 (Windows beta), but I found no 1.15.0 tag or release |
| License | MIT (LICENSE) |
| Language, size | Rust, about 170k lines under `src/` including inline tests; about 4k lines of Python and shell in `scripts/`; a TypeScript Channels UI in `experimental/channels` |
| Age and use | Repo created 2026-10-10, 43 tag refs, 65 stars, 2 forks |
| herdr requirement | `min_herdr_version = "0.7.5"` (herdr-plugin.toml); 0.9.5 satisfies it |

## The six needs

| # | Need | Verdict |
|---|---|---|
| 1 | Send to a named session in another workspace | Met |
| 2 | Several messages back per assignment, across hours and turns | Partly |
| 3 | Assistant woken in its own pane | Met, with limits |
| 4 | Never type over a draft or an open dialog | Partly (good, not guaranteed) |
| 5 | Works with already-running sessions | Partly |
| 6 | Survives restarts and compaction | Partly |

### 1. Addressed send across workspaces: met
- `#label @name` reaches another workspace and replies return to the sender (README, "Mention agents in other workspaces").
- Each workspace must be activated ("Activation applies to the current workspace only", docs/herdr.md) and each pane named.
- `send` returns once committed; a per-space mailbox worker delivers later (docs/operations.md:64).

### 2. Several messages per assignment: partly
- A delivery is finished **once**, with one `reply` or `complete --no-reply` (integrations/SKILL.md:44 onwards).
- In tracked coordination, `needs_continuation` means "Progress only. The worker is ending its turn and needs another request to continue" (docs/operations.md:654). Progress is not a stream.
- A lead can issue extra, separate `send`s to `@assistant` with `author_kind: agent_session`. They are independent messages, not tied to the assignment unless it repeats IDs or text itself. We would have to instruct every lead to do this. Not tested.
- Final message with background work: held until the turn that the task's notice starts (README, Channels section; `src/final_reply.rs` `awaited`). This suits our leads.
- The assistant's mailbox is serial: "An unfinished delivery blocks later messages to the same agent, including the final report" (docs/operations.md:689; `src/store.rs:5236`). With 5-10 leads, the assistant must finish each delivery. A received but unfinished one settles by itself 30 s after submission if the agent is idle.
- Queued messages are held as expired after 24 h (`src/delivery.rs:15`) and then need a human action.

### 3. Waking the assistant: met, with limits
- Delivery types a short note with `herdr agent prompt` (`src/mux/herdr.rs:117-135`); the body arrives through the UserPromptSubmit hook. Fallback: `namedrop delivery inbox`.
- It waits while the pane is working, blocked or drafting. Held drafts are re-read every 2 to 10 s (`src/delivery.rs:1314`, `src/main.rs` `DRAFT_RECHECK_DELAYS_MS`).
- Turn ended while background work still runs: a Claude session that herdr reports `working` but whose Stop hook fired is treated as "between turns" and can receive (`src/delivery.rs:1219`, `src/stop_hook.rs:257`). This needs namedrop's hooks loaded.
- The wake is a user turn in the assistant's pane.

### 4. Drafts and dialogs: partly
What is good:
- Before typing, it reads the pane's ANSI screen and parses Claude's prompt box; non-faint text or shell mode counts as a draft (`src/delivery.rs:1511`). It reads twice, under a per-pane lock.
- `working`, `blocked` and unknown states are closed (`src/delivery.rs:1219`); `herdr agent prompt` also refuses a blocked agent.

Holes:
- If herdr reports idle/done and the box is **not recognised** on screen, it types anyway: `PromptBox::Unseen if opening == Opening::Settled => None` (`src/delivery.rs:1305`). A question or permission dialog that herdr fails to mark `blocked` would receive the text and Enter.
- Screen reading is heuristic and tied to Claude Code's current rendering (fixtures are 2.1.322; we run 2.1.358).
- There is a window between the screen read and the keystroke.
- Open issue #158: a `!cmd` turn fires no UserPromptSubmit, so mail can be typed into a running turn (queued, not lost).
- Open issue #103: the first delivery into a fresh session can be swallowed by a first-run dialog and still be recorded as `settled`.

### 5. Already-running sessions: partly
- Claude Code: "Start a new session, or run `/reload-plugins`" (docs/herdr.md:75; `src/install.rs:307`). So no restart, but one command in each lead pane, typed by the owner or by us.
- Such a session never ran SessionStart, so it has no roster or usage rules: "start a fresh session after either" (docs/operations.md:114). "Updating packages doesn't reload a running session's instructions or hooks" (docs/operations.md:873).
- Naming connects a Claude session without a prompt (docs/operations.md:341), using herdr's native session id, so herdr's Claude integration must be installed.
- Not verified: that `/reload-plugins` picks up a newly created `~/.claude/skills/namedrop` plugin in a long-running 2.1.358 session.

### 6. Restart and compaction: partly
- Messages, names and bindings are in SQLite and survive restarts (schema 8).
- Compaction, resume and clear: the session is told which deliveries it still owes (docs/operations.md:124; `src/hook.rs:39-90`).
- Deliveries are pinned to the exact session: "A replacement session cannot settle the previous session's work" (docs/operations.md:474). A restarted lead-of-coordination must run `handoff adopt`, which **cancels** worker replies still queued for the old session (docs/operations.md:738). For us the coordination owner is the assistant, so a new assistant session can lose queued replies.
- Not verified: whether `/clear` in our version changes the session id (if it does, the rule above applies), and what happens to an untracked reply queued for a replaced session.

## What it installs or changes outside its own directory
- `~/.claude/skills/namedrop/`: a skills-dir plugin with skill and hooks (`src/install.rs:181`, `:1231`).
- Hooks, in every Claude session: SessionStart, UserPromptSubmit, SubagentStart, SubagentStop, Stop, SessionEnd (`src/install.rs:78-88`). No PreToolUse or PostToolUse.
- The UserPromptSubmit hook can **block the owner's own prompt**: a mention at column zero is relayed and blocked locally (integrations/SKILL.md:61). Claude Code then puts the text back and namedrop may clear it with keystrokes (`src/delivery.rs`, `clear_sent_prompt`).
- `~/.claude/settings.json`: adds `permissions.allow` Bash rules (22 command prefixes) and one `Read` rule, so agents message each other without prompting (`src/install.rs:799`; docs/operations.md:21).
- Codex: `~/.codex/rules/namedrop.rules`, plugin, `~/.agents/skills/namedrop` if codex is present.
- `~/.local/bin/namedrop`, PATH lines in zsh and bash startup files (`src/install.rs:217`; docs/herdr.md), `~/.config/namedrop/`, state directory.
- herdr `config.toml`: key bindings (with a backup).
- herdr startup and event hooks on pane create/move/close/exit and agent status changes (herdr-plugin.toml).
- Detached processes: mailbox and status workers, reminder clock, Channels server when used.

## Network and telemetry
- I saw no telemetry in my greps of `src/` and `scripts/`. This is not a full audit, and I did not audit the Rust dependencies.
- Update check at most daily against GitHub (`scripts/check-update.py:154,194,230`). Off with `{"check_for_updates":false}` or a full-SHA pin.
- Model calls on your account: agent-status summaries, persona suggestions and channel routing run `claude --print` or codex (`src/agent_status_model.rs:916`; docs/operations.md:317). Routing can be turned off with `NAMEDROP_CHANNEL_ROUTER=off`.
- A remote relay exists for Rex (`src/relay.rs`); I did not examine it.

## Channels browser page
- Binds `127.0.0.1` only (`src/dashboard.rs:481,493`). Session cookie, one-time link, CSRF checks (docs/operations.md, Channels).
- Remote access is opt-in through `tailscale serve`, never Funnel.
- README: any local process running as your user that can open the page can post as you, create channels and start agents. "Type to agent" sends real input to panes.
- It runs only after `namedrop channels`; idle stop after 10 minutes without tailnet.

## Build at install
- herdr runs `sh ./scripts/build.sh`: `cargo build --locked --release` (Rust 1.97+, C compiler; bundled SQLite), then copies to `bin/namedrop`. The script does not install toolchains.
- Release archives with a prebuilt binary and `.sha256` exist; they are unsigned.
- Dependencies (Cargo.toml): clap, rusqlite, serde, serde_json, sha2, toml_edit, libc, memchr, unicode-width, serde_yaml_ng, semver, qrcode.

## Open issues that matter
- #158 shell-mode turn can be typed into.
- #103 first delivery can be lost and recorded as settled.
- #26 `@example` inside `user@example.com` refuses a send.
- #49 an open tour popup blocks activation.
- The rest of the open list (13 issues) is mostly about the Herdr app host and testbed, not the herdr plugin.

## Compared with `herdr agent prompt` plus an inbox file

| Need | Simple version | namedrop |
|---|---|---|
| Send to a lead | Works today with no restart. But `agent prompt` refuses only `blocked`; it types into a working pane and **onto an owner's draft**, submitting both. We need our own guard | Guarded |
| Several replies | Natural: append any number of records with an assignment id | Awkward |
| Wake the assistant | A watcher in the assistant session on the inbox file (background command or Monitor). Nothing is typed, so need 4 is met by construction on this side | Types a note, after checks |
| Running leads | Nothing to load: the assignment text says where and how to append | `/reload-plugins` and naming per pane |
| Restart, compaction | The file and a read offset survive. The watcher must be re-armed after an assistant restart | SQLite, but pinned to sessions |
| Footprint | A small script and one file | Hooks, settings, PATH, daemons, 170k lines |

What the simple version must still build:
1. A send guard: check `herdr agent list`/`get` status, read the screen for a draft, otherwise queue and retry. namedrop's `prompt_box` rules are a good reference.
2. A rule for appends: one JSON line per message written in a single append, or one file per message.
3. Re-arming the watcher on assistant start (SessionStart hook or startup instruction).
4. A check that leads do append. Nothing enforces it; `herdr` status can serve as a fallback signal.

Simplest robust split: inbox files inbound (no typing), a guarded `herdr agent prompt` outbound.

## Not verified
- Nothing was executed: no build, install, delivery, draft detection or `/reload-plugins` test.
- Whether herdr 0.9.5 reliably reports `blocked` for Claude Code 2.1.358 question dialogs.
- Whether a Claude Code background watcher survives compaction and wakes an idle 2.1.358 session in our setup. Test this before building on it.
- Behaviour of extra `send`s as progress messages, and reply limits across them.
- `/clear` and session id effects (see need 6).
- Dependency audit and relay code.
- Claude Code's own cross-session messaging was out of scope; it may deserve its own check.
