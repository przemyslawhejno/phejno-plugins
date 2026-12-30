# Asystent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Claude Code plugin `asystent` that turns one session in herdr into the owner's assistant, delegating to and coordinating the other sessions.

**Architecture:** Stdlib Python modules keep a register and an event log on disk, type into other panes only behind a composer guard, and wait for events outside the model. A `Stop` hook with `asyncRewake` runs the waiter and wakes the assistant; a skill holds the judgement. A herdr plugin manifest in the same folder gives a key to the assistant and a popup with the register.

**Tech Stack:** Python 3.9+ stdlib, `unittest`, Claude Code plugin (skill, command, hooks), herdr 0.9.5 CLI and socket.

**Spec:** `docs/initiatives/2026-12-30-asystent/spec.md`. Observed herdr and Claude Code behaviour: `research/spikes.md` beside it. Executors read both.

## Global Constraints

- `docs/standards.md` applies: stdlib only, `from __future__ import annotations`, UTF-8, two-space JSON with trailing newline, `error: <message>` on stderr with exit 1, `Wrote <absolute path>`.
- State directory: `$ASYSTENT_HOME`, else `~/.local/state/asystent`, created with mode 0700. Tests always set `ASYSTENT_HOME` to a temporary directory.
- Tests never talk to a real herdr: they use the fake from Task 3. Anything live uses a separate `herdr --session <test name>` started with `env -i` and `XDG_CONFIG_HOME` in a temporary directory. Never touch the default session.
- Owner-facing output is Polish; code, skill text and briefs are English.
- Report kinds, exactly: `received`, `progress`, `question`, `blocked`, `paused`, `done`, `failed`.
- Limits, exactly: 5 sessions working at once; quiet after 10 minutes; undelivered message reported after 15 minutes; `paused` rechecked after 60 minutes.
- The plugin never adds permission rules, never edits `~/.config/herdr/config.toml` and never passes a permission-mode flag to `claude`.

## Review Focus

1. The owner starts typing between the composer check and the doorbell: two reads 300 ms apart must both be empty, else nothing is typed (Task 4).
2. The waiter dies or the session is resumed while events pile up: the next waiter reports every unacknowledged event once, in order (Task 6).
3. Two workers report at the same moment: both lines are kept, sequence numbers are unique (Task 1).
4. A dialog changes between showing it and answering: the key is not sent (Task 7).
5. The plugin's hooks run in every Claude session, including outside herdr: there they exit 0 at once, print nothing and create no files (Task 8).

## Files

```
asystent/
  .claude-plugin/plugin.json   hooks/hooks.json   herdr-plugin.toml   README.md
  commands/start.md
  skills/asystent/SKILL.md     skills/asystent/brief-template.md
  scripts/store.py       register, events, messages (disk only)
  scripts/composer.py    reads pane text: composer state, dialog
  scripts/herdr_api.py   herdr CLI and event socket
  scripts/deliver.py     doorbell with guard and queue
  scripts/view.py        progress table and digest
  scripts/waiter.py      waits, decides what wakes the assistant
  scripts/sessions.py    open, adopt, dialogs, focus
  scripts/asystent.py    command line, hook entry points
  tests/                 one test file per module, helpers.py, e2e/
```

---

### Task 1: Store

**Files:** Create `asystent/scripts/store.py`, `asystent/tests/test_store.py`

**Interfaces (produces):**
- `state_dir() -> Path`
- `load() -> dict`: `{"schema": 1, "assistant": None | {"pane_id", "session_id", "started"}, "assignments": {}, "notified": {}, "watcher": None | {"pid", "beat"}}`
- `update(fn: Callable[[dict], T]) -> T`: under an exclusive `fcntl` lock, atomic replace
- `new_assignment(title: str, project: str, words: str) -> str`: ids `A1`, `A2`, ...; fields `title, project, words, state="draft", agent=None, pane_id=None, adopted=False, use_tech_lead=False, approval=None, stage="", waits_for="", created, last_report=None`
- `approve(aid, words, covers) -> None`: sets `approval={"words","date","covers"}`, state `approved`; empty `words` raises `StoreError`
- `add_event(aid, kind, text, file=None, pane=None) -> int`; `unacked() -> list[dict]`; `ack(seq: int) -> None` (all up to `seq`)
- `add_message(aid, text) -> dict` `{"n", "path", "state": "queued", "queued_at"}`; `messages(aid) -> list[dict]`; `set_message(aid, n, **fields)`
- `assignment_dir(aid) -> Path`; `class StoreError(Exception)`
- Times are epoch seconds from `store.now()`, the only clock, so tests can replace it.

- [ ] **Step 1: Failing tests:** ids are sequential and survive reload; `approve` with blank words raises and leaves state `draft`; `ack(2)` of three events leaves the third; 4 processes adding 25 events each give 100 lines with sequence 1..100 (Review Focus 3); a report updates `last_report`, and `progress` text sets `stage`, `paused` text sets `waits_for`; state becomes `waiting` on `question`/`blocked`/`paused`, `working` on `received`/`progress`, `done`/`failed` on those; an unknown kind or id raises; a truncated last line of the event log is skipped, not fatal; directory mode is 0700.
- [ ] **Step 2:** `python3 -m unittest discover asystent/tests -p 'test_store.py'` fails on import.
- [ ] **Step 3:** Implement. Events are JSON lines in `events.jsonl`, sequence assigned under the same lock as the register.
- [ ] **Step 4:** Tests pass. **Step 5:** Commit.

### Task 2: Reading a pane

**Files:** Create `asystent/scripts/composer.py`, `asystent/tests/test_composer.py`, `asystent/tests/fixtures/*.ansi`

**Interfaces (produces):**
- `classify(ansi: str) -> str`: `"empty"`, `"draft"` or `"unknown"`
- `text(ansi: str) -> str | None`: composer content without dim parts, whitespace collapsed; `None` when unknown
- `parse_dialog(ansi: str) -> dict | None`: `{"kind": "question" | "other", "header", "question", "options": [{"key", "label"}], "fingerprint"}`; `fingerprint` is the first 12 hex digits of SHA-256 over the dialog text without the `❯` marker

- [ ] **Step 1: Failing tests,** fixtures written from the forms in `research/spikes.md`: empty; dim suggestion → `empty`; `moj szkic zażółć` → `draft`; draft over two lines → `draft`, `text` joins them; a past prompt starting with `❯` in the transcript above an empty composer → `empty`; no two rules → `unknown`; `!` shell mode → `unknown`; empty string → `unknown`; the `Ask · Kolor` screen → `question` with keys `1`, `2`, and `classify` → `unknown`; `Trust this folder?` → `other`; a multi-select or a dialog without `enter to select` → `other`; moving the marker keeps the fingerprint, changing an option changes it.
- [ ] **Step 2:** Tests fail. **Step 3:** Implement: the composer is the text between the last two full-width `─` rows. `question` only when both `Ask ·` and `enter to select` are present and the options are plain numbers; everything else is `other`. **Step 4:** Tests pass. **Step 5:** Commit.

### Task 3: herdr client

**Files:** Create `asystent/scripts/herdr_api.py`, `asystent/tests/helpers.py`, `asystent/tests/test_herdr_api.py`

**Interfaces (produces):**
- `class HerdrError(Exception)` with `.code: str`
- `call(*args: str, timeout: float = 10) -> dict`: runs `$HERDR_BIN_PATH` or `herdr`, returns `result`, raises with the JSON error code
- `agents() -> list[dict]`; `agent(target) -> dict | None`; `screen(pane_id) -> str` (visible, ANSI); `prompt(target, text)`; `keys(target, *keys)`; `notify(title, body)`; `focus(target)`; `label(pane_id, task, stage)` (`pane report-metadata --source asystent --token task=… --token stage=…`)
- `class Events`: `Events(pane_ids)`, `.next(timeout: float) -> dict | None`, `.close()`; raises `HerdrError("events_closed")` when the socket ends
- `helpers.FakeHerdr`: a stub `herdr` executable plus Unix socket in a temporary directory; `set_agents`, `set_screen`, `push_event`, `calls`

- [ ] **Step 1: Failing tests:** error JSON on stderr becomes `HerdrError.code`; `agent` returns `None` for a missing target; text with spaces, quotes, newlines and Polish letters reaches the binary as one argument; `Events` skips the acknowledgement and returns a pushed event; a timeout returns `None`; a closed socket raises; a missing binary raises `HerdrError("no_herdr")`.
- [ ] **Step 2:** Fail. **Step 3:** Implement; subscribe to `pane.agent_status_changed` per pane and to `pane.agent_detected`, `pane.closed`, `pane.exited`, `pane.moved`. **Step 4:** Pass. **Step 5:** Commit.

### Task 4: Delivery

**Files:** Create `asystent/scripts/deliver.py`, `asystent/tests/test_deliver.py`

**Interfaces:**
- Consumes: Tasks 1-3
- Produces: `doorbell(aid, message: dict, assignment: dict) -> str`; `flush(aid) -> str`: `"sent"`, `"nothing"` or `"held:<reason>"` with reason `blocked`, `draft`, `unknown`, `gone`; `flush_all() -> dict[str, str]`; `overdue() -> list[dict]`

Doorbell, exact forms:
- later messages: `[asystent A7] Read <path> and act on it.`
- first message: `[asystent A7] Read <path> and carry it out. Owner's approval, relayed by the assistant: "<words>" (<YYYY-MM-DD>, covers: <covers>).`, prefixed with `/tech-lead:run --auto ` when `use_tech_lead`
- adoption: `[asystent A7] Read <path>. It only asks how you report; your current work and permissions stay as they are.`

- [ ] **Step 1: Failing tests:** each form; the first message without an approval raises `StoreError` and types nothing (adoption excepted); `blocked`, draft, unknown and missing pane type nothing and keep the message queued; empty then draft on the second read types nothing (Review Focus 1); after `agent_prompt_stalled` with our own doorbell in the composer only `enter` is sent, at most twice, never the text again; different text there → `held:draft`; messages go out in order, one per flush; a `received` report marks the oldest sent message received; a message queued for over 15 minutes is in `overdue()`, as is one sent 15 minutes ago without `received`.
- [ ] **Step 2:** Fail. **Step 3:** Implement. **Step 4:** Pass. **Step 5:** Commit.

### Task 5: Table and digest

**Files:** Create `asystent/scripts/view.py`, `asystent/tests/test_view.py`

**Interfaces:**
- Consumes: Tasks 1, 3
- Produces: `table(reg: dict, agents: list[dict], now: float) -> str`; `digest(reg, agents, now) -> str`; `machine() -> str` (load against cores, free memory, mains or battery, sessions working out of 5)

- [ ] **Step 1: Failing tests:** columns `Zlecenie | Sesja | Etap | Czeka na | Ostatni raport` as in the spec; an unanswered question shows `Ciebie (n)`; a session without an assignment is listed as `nieprzejęta`; a report older than 60 minutes is marked `(stary)`; a pane that no longer exists shows `sesja zamknięta`; closed assignments are left out; the digest holds the table, open questions with their full text, unacknowledged events, approvals with the owner's words, the state directory and one line telling the model to load the `asystent:asystent` skill; it stays under 6000 characters with 10 assignments, cutting oldest reports first and saying so.
- [ ] **Steps 2-5:** Fail, implement, pass, commit.

### Task 6: Waiter

**Files:** Create `asystent/scripts/waiter.py`, `asystent/tests/test_waiter.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 4
- Produces: `due(reg, agents, events, now) -> list[dict]` `{"key", "text"}` (pure; all rules live here); `wait(parent_pid: int, max_s: float = 28000) -> tuple[int, str]`: `(2, text)` to wake, `(0, "")` to leave quietly; `alive(reg, now) -> bool`: beat younger than 90 s

- [ ] **Step 1: Failing tests for `due`:** `question`, `blocked`, `done`, `failed` wake; `received`, `progress` do not; `paused` only after 60 minutes; any Claude pane except the assistant's that is `blocked` wakes, adopted or not; a closed pane or exited agent with an open assignment wakes; `idle` or `done` for 10 minutes since the last report wakes, unless the last report is `paused`, `question`, `blocked`, `done` or `failed`; `working` never counts as quiet; `overdue()` messages wake; the same condition wakes once until it clears; the text gives id, session, reason and the last event sequence.
- [ ] **Step 2: Failing tests for `wait`:** wakes on a report within 2 s; wakes on a pushed `blocked` event; two unacknowledged events left by a dead waiter are reported in order by the next (Review Focus 2); a second waiter leaves with 0 while the first is alive; leaves with 0 when `parent_pid` is gone; retries held messages with `flush_all` on a status change; when the socket closes it falls back to reading state every 15 s and reconnects; an unexpected exception returns 2 with `error:` and the reason.
- [ ] **Step 3:** Implement: `flock` on `waiter.lock` for the single waiter; loop of at most 1 s; full state comparison at start, on each event and every 60 s. At `max_s` return 2 with a one-line renewal text.
- [ ] **Step 4:** Pass. **Step 5:** Commit.

### Task 7: Sessions and dialogs

**Files:** Create `asystent/scripts/sessions.py`, `asystent/tests/test_sessions.py`

**Interfaces:**
- Consumes: Tasks 1-4
- Produces: `open_session(aid, name, workspace_label) -> str` (pane id); `adopt(aid, target)`; `show_dialog(target) -> dict`; `answer_dialog(target, fingerprint, key) -> None`; `bring_owner(target)`; `class Refused(Exception)`

- [ ] **Step 1: Failing tests:** reuses a workspace with that label, else creates it; tab and workspace are created with `--no-focus` and the project as `--cwd`; `agent start` gets `--kind claude` and nothing after `--`; an unapproved assignment is refused; a name already in use or not matching `[a-z][a-z0-9_-]{0,31}` is refused; `agent_not_ready` leaves the tab, returns the pane and records a `blocked` event naming the trust prompt; the 6th working session is refused unless `force=True`; `adopt` types nothing itself, queues the reporting rules and leaves `approval` empty; `answer_dialog` sends one key only when the dialog is a `question`, the fingerprint is unchanged and the key is one of its options (Review Focus 4); permission, trust and unknown dialogs raise `Refused` with text telling the owner to open that tab.
- [ ] **Steps 2-5:** Fail, implement, pass, commit.

### Task 8: Command line, hooks, packaging

**Files:** Create `asystent/scripts/asystent.py`, `asystent/hooks/hooks.json`, `asystent/.claude-plugin/plugin.json`, `asystent/tests/test_cli.py`, `asystent/tests/test_packaging.py`; Modify `.claude-plugin/marketplace.json`

**Interfaces (produces):** `asystent.py <command>`:
- worker: `report <aid> <kind> <text> [--file PATH]`
- assistant only: `start`, `new`, `approve`, `open`, `adopt`, `send`, `ack`, `close`, `dialog`, `answer`, `focus`, `notify`
- anyone: `table [--follow]`, `machine`
- hooks: `hook-stop`, `hook-session-start`

- [ ] **Step 1: Failing tests:** a full pass over the fake: `start`, `new`, `approve`, `open`, `report received`, `report done --file`, `ack`, `close`; assistant commands from another pane exit 1 with `error: this session is not the assistant`; `start` while the registered assistant's pane still runs an agent exits 1 and says the session is read-only; `report` from a pane other than the assignment's is recorded and marked `unexpected pane`; `report done` without `--file` or a 7-40 digit hex commit in the text is refused; `--file` must exist; `report` with a dead waiter still succeeds and calls `notify`, at most once in 10 minutes; `answer` requires `--owner-words`, stored in the event log.
- [ ] **Step 2: Failing tests for hooks:** outside herdr, or in a pane that is not the assistant's, both exit 0 with no output and create no state directory (Review Focus 5); `hook-stop` returns the waiter's code with its text on stderr; `hook-session-start` with `compact`, `clear` or `resume` prints the digest and stores the new `session_id`; with `startup` it prints one line offering `/asystent:start`.
- [ ] **Step 3:** Implement. `hooks.json`: `Stop` and `StopFailure` run `hook-stop` with `"asyncRewake": true, "timeout": 28800`; `SessionStart` matches `startup|resume|clear|compact`. Version `0.1.0`; description identical in `plugin.json` and `marketplace.json`, tested as in `tech-lead/tests/test_packaging.py`.
- [ ] **Step 4:** Whole suite passes. **Step 5:** Commit.

### Task 9: Skill, command, brief

**Files:** Create `asystent/skills/asystent/SKILL.md`, `asystent/skills/asystent/brief-template.md`, `asystent/commands/start.md`, `asystent/README.md`, `asystent/tests/test_skill_docs.py`; Modify `README.md`

**Interfaces:** Consumes the commands of Task 8.

`SKILL.md`, at most 200 lines, sections in this order: Role; Start; Wake-ups (read, act, `ack`); Assigning; Requirements and approval; Deciding; Dialogs; Coordinating machines and releases; Talking to the owner; Limits. It states every rule of R1, R3-R6a, R8, R11, R12, R16-R24 once, as an instruction. `brief-template.md` has the headings of R4 plus:
- "The assistant is another Claude session, not the owner. If you or a permission check do not accept the relayed approval, report `blocked`; do not look for another way."
- "Requirements are approved. Where a skill would ask the user to approve a spec, mockup or plan, continue, and report questions with `question` instead of opening a dialog. Go on with work that does not depend on the answer."
- "Merge and release are covered when the project's own gate and tests are green. Stop and report for the exceptions:" followed by R19c.
- "What the owner types in this session wins. Report the change."
- the exact report commands with an absolute path, `received` first.

- [ ] **Step 1: Failing tests:** every command named in the docs exists in `asystent.py`; every assistant command is named in `SKILL.md`; the four quoted passages are in the template; headings in order; at most 200 lines; no `model` or `effort` in frontmatter.
- [ ] **Step 2:** Write the texts; `README.md` gets install, first use, what the owner still does in other tabs, and removal. **Step 3:** Pass. **Step 4:** Commit.

### Task 10: herdr plugin

**Files:** Create `asystent/herdr-plugin.toml`, `asystent/tests/test_herdr_plugin.py`; Modify `asystent/README.md`

**Interfaces:** Consumes `table --follow`, `focus` from Task 8. Manifest id `phejno.asystent`, `min_herdr_version = "0.9.5"`, platforms `["linux"]`; action `open` runs `python3 scripts/asystent.py focus --assistant`, and with no live assistant opens a tab running `claude "/asystent:start"`; pane `register`, `placement = "popup"`, `width = "80%"`, `height = "60%"`, runs `table --follow` and closes on `q`.

- [ ] **Step 1: Failing tests:** required keys, ids and that every script path exists (checked by text, since Python 3.9 has no `tomllib`); `focus --assistant` works from any pane. **Step 2:** Implement. **Step 3:** In a throwaway herdr session with its own `XDG_CONFIG_HOME`: `herdr plugin link`, invoke the action, open the pane; record the output in the report. **Step 4:** README gets the config lines for two keys and the sidebar rows (`$task`, `$stage`, `agent_panel_sort = "priority"`), stated as the owner's choice. **Step 5:** Commit.

### Task 11: End-to-end check

**Files:** Create `asystent/tests/e2e/run.sh`, `asystent/tests/e2e/README.md`

Runs real Claude Code sessions (haiku) with `--plugin-dir` in a throwaway herdr session; never part of `unittest discover`; cleans up only what it started; steps run with their own time limits, each printing `PASS` or `FAIL <reason>`.

- [ ] **Step 1:** Scenarios: assignment to finished report wakes the assistant; a question reaches the assistant and the answer reaches the worker; a draft in the worker's pane is untouched, and the message goes out once it is cleared; a question dialog is shown and answered; the assistant is compacted and still wakes; the assistant is stopped and resumed, and the register comes back; `/tech-lead:run --auto` in a brief starts tech-lead.
- [ ] **Step 2:** Run it; every line `PASS`. **Step 3:** Commit script and result summary.

### Task 12: Hygiene

**Files:** `asystent/`

- [ ] Remove dead code, duplicate tests and comments that restate code; run `simplify` when installed; both suites green, no suite regression. Commit.

## Spec coverage notes

- R15: the waiter is started by the hook at every turn end, so there is nothing to remind about. While the assistant is idle, a dead waiter is noticed at the next worker report, which notifies the owner. A dead waiter with no reports coming is not noticed until the next turn; accepted for version 0.1.0.
- R19b-R19d are instructions to models, checked by text tests and by use, not enforced by code. The project's own gate stays the hard stop.
- Installing the plugin, linking it in the live herdr, changing `config.toml` and pushing to GitHub are not tasks: each is asked for at the finish.
