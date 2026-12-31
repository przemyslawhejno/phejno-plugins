# Asystent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Claude Code plugin `asystent` that turns one session in herdr into the owner's assistant, delegating to and coordinating the other sessions.

**Architecture:** Stdlib Python modules keep a register and an event log on disk, type into other panes only behind a composer guard, and wait for events outside the model. Hooks with `asyncRewake` run the waiter and wake the assistant; a skill holds the judgement. A herdr plugin manifest in the same folder gives a key to the assistant and a popup with the register.

**Tech Stack:** Python 3.9+ stdlib, `unittest`, Claude Code plugin (skill, command, hooks), herdr 0.9.5 CLI and socket.

**Spec:** `docs/initiatives/2026-12-30-asystent/spec.md`. Observed herdr and Claude Code behaviour: `research/spikes.md` beside it. Executors read both.

## Global Constraints

- `docs/standards.md` applies: stdlib only, `from __future__ import annotations`, UTF-8, two-space JSON with trailing newline, `error: <message>` on stderr with exit 1, `Wrote <absolute path>`.
- State directory: `$ASYSTENT_HOME`, else `~/.local/state/asystent`, created with mode 0700. Tests always set `ASYSTENT_HOME` to a temporary directory.
- Tests never talk to a real herdr: they use the fake from Task 3. Anything live uses a separate `herdr --session <test name>` started with `env -i` and `XDG_CONFIG_HOME` in a temporary directory. Never touch the default session.
- Owner-facing output is Polish; code, skill text and briefs are English.
- Report kinds, exactly: `received`, `progress`, `question`, `blocked`, `paused`, `done`, `failed`.
- Limits, exactly: 5 sessions working at once; quiet after 10 minutes; undelivered message reported after 15 minutes; `paused` rechecked after 60 minutes.
- A session is identified by its Claude session id (`agent_session.value` in herdr, `session_id` in hook input, `CLAUDE_CODE_SESSION_ID` in commands) together with `HERDR_SOCKET_PATH`. A pane id is only a cached address.
- The plugin never adds permission rules, never edits `~/.config/herdr/config.toml` and never passes a permission-mode flag to `claude`.

## Review Focus

1. The owner starts typing between the composer check and the doorbell: two reads 300 ms apart must both be empty, else nothing is typed (Task 4).
2. A wake is interrupted or the waiter dies: nothing is lost, and nothing wakes in a loop (Task 6).
3. Another Claude now runs in a worker's pane, or the pane moved: nothing is typed to the stranger, the moved worker is still found (Tasks 4, 7).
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
  scripts/notifier.py    clickable desktop notifications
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
- `load() -> dict`: `{"schema": 1, "assistant": None | {"session_id", "socket", "pane_id", "claude_pid", "started"}, "assignments": {}, "watcher": None | {"pid", "session_id", "beat"}}`
- `update(fn: Callable[[dict], T]) -> T`: under an exclusive `fcntl` lock, atomic replace
- `new_assignment(title, project, words, use_tech_lead=False, adopted=False) -> str`: ids `A1`, `A2`, ...; fields `title, project, words, state="draft", agent=None, session_id=None, pane_id=None, adopted, use_tech_lead, approvals=[], questions=[], notes=[], stage="", waits_for="", created, last_report=None`
- `approve(aid, words, covers) -> None`: appends `{"words","date","covers"}` to `approvals`; a `draft` becomes `approved`; empty `words` raises `StoreError`
- `note(aid, kind, text) -> None`: kind `decision` or `order`
- `add_event(aid: str | None, kind, text, file=None, pane=None, key=None) -> int`: report kinds, plus `pane_blocked`, `pane_closed`, `quiet`, `undelivered`, `pause_check`, `changed`; an event with the same `key` is never added again, acknowledged or not; the existing sequence is returned
- `unacked() -> list[dict]`; `mark_woken(seqs, now)`; `ack(seq) -> None` (all up to `seq` that have woken the assistant or never need to)
- `open_questions(aid) -> list[dict]` `{"seq","text","answered_at"}`; `answer_question(aid, seq)`
- `add_message(aid, kind, text) -> dict` `{"n","kind","path","state":"queued","queued_at"}`, kind `brief`, `adoption`, `message` or `approval`; `messages(aid)`; `set_message(aid, n, **fields)`
- `assignment_dir(aid) -> Path`; `class StoreError(Exception)`
- Times are epoch seconds from `store.now()`, the only clock, so tests can replace it.

- [ ] **Step 1: Failing tests:** ids are sequential and survive reload; `approve` with blank words raises and leaves state `draft`; 4 processes adding 25 events each give 100 lines with sequence 1..100; `ack(2)` of three woken events leaves the third, and an event added after the wake survives `ack`; the same `key` twice gives one event, also after it was acknowledged; a `progress` report after a `question` leaves the question open, `answer_question` closes it; `progress` text sets `stage`, `paused` text sets `waits_for`; state becomes `waiting` on `question`/`blocked`/`paused`, `working` on `received`/`progress`, `done`/`failed` on those; an unknown kind or id raises; a truncated last line of the event log is skipped, not fatal; directory mode is 0700.
- [ ] **Step 2:** `python3 -m unittest discover asystent/tests -p 'test_store.py'` fails on import.
- [ ] **Step 3:** Implement. Events are JSON lines in `events.jsonl`, sequence assigned under the same lock as the register; `woken_at` and acknowledgements live in the register.
- [ ] **Step 4:** Tests pass. **Step 5:** Commit.

### Task 2: Reading a pane

**Files:** Create `asystent/scripts/composer.py`, `asystent/tests/test_composer.py`, `asystent/tests/fixtures/*.ansi`

**Interfaces (produces):**
- `classify(ansi: str) -> str`: `"empty"`, `"draft"` or `"unknown"`
- `text(ansi: str) -> str | None`: composer content without dim parts, whitespace collapsed; `None` when unknown
- `parse_dialog(ansi: str) -> dict | None`: `{"kind": "question" | "other", "header", "question", "options": [{"key", "label"}], "fingerprint"}`; `fingerprint` is the first 12 hex digits of SHA-256 over the dialog text without the `❯` marker

- [ ] **Step 1: Failing tests,** fixtures copied from real screens where `research/fixtures/` has them (`permission-bash.ansi`), else written from the forms in `research/spikes.md`: empty; dim suggestion → `empty`; `moj szkic zażółć` → `draft`; draft over two lines → `draft`, `text` joins them; a past prompt starting with `❯` in the transcript above an empty composer → `empty`; no two rules → `unknown`; `!` shell mode → `unknown`; empty string → `unknown`; the `Ask · Kolor` screen → `question` with keys `1`, `2`, and `classify` → `unknown`; `Trust this folder?` → `other`; a multi-select or a dialog without `enter to select` → `other`; the captured Bash permission prompt → `other`, also when the transcript above it contains both `Ask ·` and `enter to select`; the free-text option (`Type something else`) is not in `options`; an own doorbell wrapped over two lines gives the same `text` once whitespace is removed, and a collapsed paste (`[Pasted text #1 +3 lines]`) → `draft`; moving the marker keeps the fingerprint, changing an option changes it.
- [ ] **Step 2:** Tests fail. **Step 3:** Implement: the composer is the text between the last two full-width `─` rows. Only the last dialog block counts, the lines after the last full-width rule. It is a `question` when its first line starts with `Ask ·`, its last holds `enter to select` and its options are plain numbers; everything else is `other`. **Step 4:** Tests pass. **Step 5:** Commit.

### Task 3: herdr client

**Files:** Create `asystent/scripts/herdr_api.py`, `asystent/tests/helpers.py`, `asystent/tests/test_herdr_api.py`

**Interfaces (produces):**
- `class HerdrError(Exception)` with `.code: str`
- `call(*args: str, timeout: float = 10) -> dict`: runs `$HERDR_BIN_PATH` or `herdr`, returns `result`, raises with the JSON error code
- `agents() -> list[dict]`; `agent(target) -> dict | None`; `screen(pane_id) -> str` (visible, ANSI); `prompt(target, text, working: bool) -> str`: `"started"`, `"stalled"` or `"unconfirmed"`; `resolve(assignment: dict, agents: list[dict]) -> dict | None` (the live agent with the assignment's session id; while that id is empty, the agent with the assignment's unique name in the stored pane; else `None`); `keys(target, *keys)`; `notify(title, body)`; `focus(target)`; `label(pane_id, task, stage)` (`pane report-metadata --source asystent --token task=… --token stage=…`)
- `class Events`: `Events(pane_ids)`, `.next(timeout: float) -> dict | None`, `.close()`; raises `HerdrError("events_closed")` when the socket ends
- `helpers.FakeHerdr`: a stub `herdr` executable plus Unix socket in a temporary directory; `set_agents`, `set_screen`, `push_event`, `calls`

- [ ] **Step 1: Failing tests:** error JSON on stderr becomes `HerdrError.code`; `agent` returns `None` for a missing target; `prompt` passes `--wait --until working --until blocked --timeout 8000` to an idle agent and no `--wait` to a working one, maps `agent_prompt_stalled` to `stalled` and `timeout` to `unconfirmed`; `resolve` finds a session whose pane id changed, and returns `None` for another session in the old pane or an assignment with neither a session id nor a matching name; text with spaces, quotes, newlines and Polish letters reaches the binary as one argument; `Events` skips the acknowledgement and returns a pushed event; a timeout returns `None`; a closed socket raises; a missing binary raises `HerdrError("no_herdr")`.
- [ ] **Step 2:** Fail. **Step 3:** Implement; subscribe to `pane.agent_status_changed` per pane and to `pane.created`, `pane.agent_detected`, `pane.closed`, `pane.exited`, `pane.moved`, `pane.focused`. **Step 4:** Pass. **Step 5:** Commit.

### Task 4: Delivery

**Files:** Create `asystent/scripts/deliver.py`, `asystent/tests/test_deliver.py`

**Interfaces:**
- Consumes: Tasks 1-3
- Produces: `doorbell(aid, message: dict, assignment: dict) -> str`; `flush(aid) -> str`: `"sent"`, `"nothing"` or `"held:<reason>"` with reason `blocked`, `draft`, `unknown`, `gone`, `changed`, `focused`; `flush_all() -> dict[str, str]`; `overdue(now) -> list[dict]`

Doorbell, one line, exact forms by message kind (`<n>` is the message number):
- `message`: `[asystent A7/<n>] Read <path> and act on it.`
- `brief`: `[asystent A7/<n>] Read <path> and carry it out. Owner's approval, relayed by the assistant: "<words>" (<YYYY-MM-DD>, covers: <covers>).`, prefixed with `/tech-lead:run --auto ` when `use_tech_lead`
- `approval`: `[asystent A7/<n>] Read <path>. Owner's approval, relayed by the assistant: "<words>" (<YYYY-MM-DD>, covers: <covers>).`
- `adoption`: `[asystent A7/<n>] Read <path>. It only asks how you report; your current work and permissions stay as they are.`

In quotes, line breaks become spaces; when the line would pass 700 characters the quotes are cut with `…` to the room left, and the line says that the missing part may limit the approval and that the whole file must be read first (ruling of wave 7; it was 300 characters per quote).

Order inside `flush`, under a lock per target session: `resolve` (another session in the pane → `changed`, pane gone → `gone`; a new pane id is saved, and a missing session id is saved before typing; no session id yet → `gone`) → status → pane not the focused one → two reads 300 ms apart, both `empty` → state `sending` → type → `sent`.

- [ ] **Step 1: Failing tests:** each form, with newlines and a 1000-character quote; `brief` or `approval` without an approval raises `StoreError` and types nothing; every `held` reason types nothing and keeps the message queued; empty then draft on the second read types nothing (Review Focus 1); a replaced occupant gets nothing, a moved pane gets the message (Review Focus 3); after `stalled` with our own doorbell in the composer, compared without whitespace, only `enter` is sent, at most twice, never the text again; different text there → `held:draft`; a message found in `sending` is never typed again, but reported by `overdue`; two processes flushing at once type once; messages go in order, one per flush; `overdue` lists messages queued, or sent without `received`, for over 15 minutes.
- [ ] **Step 2:** Fail. **Step 3:** Implement. **Step 4:** Pass. **Step 5:** Commit.

### Task 5: Table and digest

**Files:** Create `asystent/scripts/view.py`, `asystent/tests/test_view.py`

**Interfaces:**
- Consumes: Tasks 1, 3
- Produces: `table(reg: dict, agents: list[dict], now: float) -> str`; `digest(reg, agents, now) -> str`; `machine() -> str` (load against cores, free memory, mains or battery, sessions working out of 5)

- [ ] **Step 1: Failing tests:** columns `Zlecenie | Sesja | Etap | Czeka na | Ostatni raport` as in the spec; open questions show `Ciebie (n)`, also after a later `progress`; a session without an assignment is listed as `nieprzejęta`; a report older than 60 minutes is marked `(stary)`; a pane that no longer exists shows `sesja zamknięta`; closed assignments are left out; the digest holds the table, open questions with their full text, unacknowledged events, approvals with the owner's words, decisions and agreed order from the notes, the state directory and one line telling the model to load the `asystent:asystent` skill; it stays under 6000 characters with 10 assignments, cutting oldest reports first and saying so.
- [ ] **Steps 2-5:** Fail, implement, pass, commit.

### Task 6: Waiter

**Files:** Create `asystent/scripts/waiter.py`, `asystent/tests/test_waiter.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 4
- Produces: `conditions(reg, agents, now) -> list[dict]` `{"key","kind","aid","text"}` (pure); `to_wake(events, now) -> list[dict]` (pure); `wait(session_id: str, max_s: float = 28000) -> tuple[int, str]`: `(2, text)` to wake, `(0, "")` to leave quietly; `alive(reg, now) -> bool`: beat younger than 90 s, written every 15 s; `claude_pid() -> int | None`: nearest ancestor named `claude`, from `/proc`

Every cause of a wake is an event in the log. `wait` turns `conditions` into events by `key`, then wakes for `to_wake`.

- [ ] **Step 1: Failing tests for the pure functions.** `conditions`: any Claude pane except the assistant's that is `blocked`, adopted or not; a closed pane, exited agent or changed session with an open assignment; `idle` or `done` for 10 minutes since the last report, unless that report is `paused`, `blocked`, `done` or `failed` or a question is open; `paused` for 60 minutes; overdue messages; `working` never counts as quiet. Keys: blocked = session id (else pane id) + `state_change_seq`; closed or changed = assignment + old session id; quiet = assignment + last report sequence + `state_change_seq`; pause = sequence of the `paused` report + full hours passed; undelivered = assignment + message number. `to_wake`: `question`, `blocked`, `done`, `failed` and all condition kinds; never `received`, `progress` or a fresh `paused`; an unacknowledged event that already woke the assistant wakes again only after 5 minutes; a condition acknowledged and still true does not wake again.
- [ ] **Step 2: Failing tests for `wait`:** wakes on a report within 2 s; wakes on a pushed `blocked` event; events left by a dead waiter or an interrupted turn are reported in order by a later one, and not in a loop (Review Focus 2); a second waiter of the same session leaves with 0; a waiter of a new assistant session replaces the old one, which leaves with 0; leaves with 0 when the `claude` process is gone; retries held messages on a status change, on `pane.focused`, and every 15 s while anything is queued (test: a draft is cleared with no event, the message goes out); a new pane is subscribed; when the socket closes it reads state every 15 s and reconnects; an unexpected exception returns 2 with `error:` and the reason. The wake text gives id, session, reason and the last event sequence.
- [ ] **Step 3:** Implement: subscribe first, then compare state; loop of at most 1 s; full comparison at start, on each event and every 60 s. At `max_s` return 2 with a one-line renewal text.
- [ ] **Step 4:** Pass. **Step 5:** Commit.

### Task 7: Sessions and dialogs

**Files:** Create `asystent/scripts/sessions.py`, `asystent/tests/test_sessions.py`

**Interfaces:**
- Consumes: Tasks 1-4; Task 5 (`view.working(agents) -> int`, `view.MAX_WORKING`)
- Produces: `open_session(aid, name, workspace_label, force=False) -> dict` `{"pane_id","status"}`; `adopt(aid, target)`; `rebind(aid, target)` (after `/clear` or resume in a worker); `show_dialog(target) -> dict`; `answer_dialog(target, fingerprint, key) -> None`; `bring_owner(target)`; `class Refused(Exception)`

- [ ] **Step 1: Failing tests:** reuses a workspace with that label, else creates it; tab and workspace are created with `--no-focus` and the project as `--cwd`; `agent start` gets `--kind claude` and nothing after `--`; refused without an approval or without a `brief` message; a name in use or not matching `[a-z][a-z0-9_-]{0,31}` is refused; the session id is stored, or left empty when the start is held by a trust prompt, and the brief then goes out once the owner has accepted it; `agent_not_ready` leaves the tab and records a `blocked` event naming the prompt; a 6th working session is refused unless `force=True`, counting both herdr's `working` and assignments in state `working`; `rebind` takes the typing lock of the old session, so that a flush under way cannot write the old session id back; `adopt` stores the session id, queues an `adoption` message and leaves `approvals` empty; `label` is called on open and adopt; `answer_dialog` sends one key only when the dialog is a `question`, the fingerprint is unchanged and the key is one of its options (Review Focus 4); permission, trust and unknown dialogs raise `Refused` with text telling the owner to open that tab.
- [ ] **Steps 2-5:** Fail, implement, pass, commit.

### Task 8: Command line, hooks, packaging

**Files:** Create `asystent/scripts/asystent.py`, `asystent/hooks/hooks.json`, `asystent/.claude-plugin/plugin.json`, `asystent/tests/test_cli.py`, `asystent/tests/test_packaging.py`; Modify `.claude-plugin/marketplace.json`, `docs/standards.md` (Suite line)

**Interfaces (produces):** `asystent.py <command>`. "A" = only the assistant's session.

| Command | Who | Effect |
|---|---|---|
| `start` | any | registers this session, writes the launcher `<state>/bin/asystent`, starts the notifier, prints the digest and the sessions not adopted |
| `new --title --project --words [--tech-lead]` | A | prints the id |
| `approve <aid> --words --covers` | A | adds the approval; on a running or adopted assignment also queues an `approval` message and flushes |
| `brief <aid> --file PATH` | A | copies the brief written by the assistant into the assignment and queues it |
| `open <aid> --name --workspace [--force]` | A | `open_session`, then one flush; prints pane and flush result |
| `adopt <target> --title` / `rebind <aid> <target>` | A | adopt creates the assignment, queues the rules, flushes |
| `send <aid> --text or --file [--answers SEQ]` | A | queues a `message`, closes the question, flushes |
| `note <aid> decision or order <text>` | A | stored, shown in the digest |
| `ack <seq>`, `close <aid>` | A | `close` clears the pane's label |
| `dialog <target>`, `answer <target> --fingerprint --key --owner-words` | A | the owner's words are stored in the event log |
| `withdraw <aid>` | A | withdraws every approval, drops queued briefs and approvals, says whether one was already typed |
| `drop <aid> <n>` | A | takes back a queued message; for an `approval` it withdraws the approval |
| `notify <aid> <text>` | A | clickable notification |
| `report <aid> <kind> <text> [--message N] [--file PATH] [--tag TAG]` | worker | updates the pane's label |
| `show <aid>` | any | prints one assignment in full: approvals, questions, notes, messages with their state |
| `focus <target>` or `--assistant`, `table [--follow]`, `machine`, `notifier` | any | |
| `hook-arm`, `hook-session-start` | hooks | |

- [ ] **Step 1: Failing tests:** a full pass over the fake: `start`, `new`, `approve`, `brief`, `open`, `report received`, `report question`, `send --answers`, `report done --file`, `ack`, `close`; an "A" command from another session, also one in the same pane with another session id, exits 1 with `error: this session is not the assistant`; `start` while herdr shows the registered session id alive exits 1 and says the session is read-only; when it is gone, `start` takes over, whatever runs in the old pane; `report` from a pane other than the assignment's is recorded and marked `unexpected pane`; `report done` needs `--file` (existing), `--tag` or a 7-40 digit hex commit in the text; `received --message N` marks exactly message N; `report` succeeds with a dead waiter, and notifies, at most once in 10 minutes, only when the assistant is also not `working`; the launcher works after the plugin folder in its path is replaced by a newer version and `start` runs again.
  From the wave 2 reviews: `approve`, `brief` and `send` check that the assignment is open before they record anything; after any `held:` result the printed text follows the message's state (`queued` = will be retried, `sending` = will not, look at the tab); `close` calls `store.close_assignment`.
  From the wave 3 reviews: `adopt` sets the assignment's project to the pane's folder (`rebind` compares it); `dialog` prints every option with its description; the hook timeout stays above the waiter's 28000 s; a session that is not the registered assistant never becomes the waiter, so `start` and the session-start hook register it first.
- [ ] **Step 2: Failing tests for hooks:** outside herdr, under another herdr socket, or in any session but the assistant's, also one in the assistant's pane, both exit 0 with no output and create no state directory (Review Focus 5); `hook-arm` returns the waiter's code with its text on stderr, and starts the notifier when it is not running; both hooks first call one locked `rebind_assistant(hook_input)`, tested in both orders because `SessionStart` hooks run in parallel: the registered session id in any pane updates pane and `claude_pid`; a new session id from the registered, still running `claude_pid` (after `/clear`) replaces the old id; `hook-session-start` then prints the digest; another session in that pane gets one line offering `/asystent:start` and no role.
- [ ] **Step 3:** Implement. `hooks.json`: `SessionStart` (`startup|resume|clear|compact`) runs `hook-session-start`, and separately `hook-arm`; `UserPromptSubmit` and `Stop` run `hook-arm`; `hook-arm` always with `"asyncRewake": true, "timeout": 28800`. Version `0.1.0`; description identical in `plugin.json` and `marketplace.json`, tested as in `tech-lead/tests/test_packaging.py`.
- [ ] **Step 4:** Whole suite passes. **Step 5:** Commit.

### Task 9: Skill, command, brief

**Files:** Create `asystent/skills/asystent/SKILL.md`, `asystent/skills/asystent/brief-template.md`, `asystent/commands/start.md`, `asystent/README.md`, `asystent/tests/test_skill_docs.py`; Modify `README.md`

**Interfaces:** Consumes the commands of Task 8.

`SKILL.md`, at most 200 lines, sections in this order: Role; Start; Wake-ups (read, act, `ack`); Assigning; Requirements and approval; Deciding; Dialogs; Coordinating machines and releases; Talking to the owner; Limits. It states every rule of R1, R3-R6a, R8, R11, R12, R16-R24 once, as an instruction. `brief-template.md` has the headings of R4 plus:
- "The assistant is another Claude session, not the owner. If you or a permission check do not accept the relayed approval, report `blocked`; do not look for another way."
- "Requirements are approved. Where a skill would ask the user to approve a spec, mockup or plan, continue, and report questions with `question` instead of opening a dialog. Go on with work that does not depend on the answer."
- "Merge and release are covered when the project's own gate and tests are green. Stop and report for the exceptions:" followed by R19c.
- "tech-lead stops before a merge, a push to a shared branch and a release. For this assignment the relayed approval is the user's answer to that stop, within the approved requirements. If you do not accept it as such, report `blocked`."
- "Carry out each message number once."
- "What the owner types in this session wins. Report the change."
- the exact report commands through the launcher `<state>/bin/asystent`, `received` first.

From the wave 3 reviews, `SKILL.md` also says: confirm every `rebind` with the owner first, because a new session in the same pane and project cannot be told from one after `/clear`; show the owner each option's description, not only its name.

From the wave 4 reviews, `SKILL.md` also says: subagents of the assistant share its role, so a subagent that reads workers' files never runs `asystent` commands; when the owner withdraws an approval, `drop` the message while it is queued, otherwise first `send` the session an instruction to stop, then `close` (a closed assignment takes no messages); after `/resume` of another conversation in this tab nobody watches until the owner returns or runs `/asystent:start`. `README.md` also says: a program of the same user can change the plugin's files, so the checks protect against mistakes and misled sessions, not against such a program; a hung assistant must be closed before another tab can take over.

- [ ] **Step 1: Failing tests:** every command named in the docs exists in `asystent.py`; every assistant command is named in `SKILL.md`; the six quoted passages are in the template; headings in order; at most 200 lines; no `model` or `effort` in frontmatter.
- [ ] **Step 2:** Write the texts; `README.md` gets install, first use, the few milliseconds in which typing can still collide, what the owner still does in other tabs, and removal. **Step 3:** Pass. **Step 4:** Commit.

### Task 10: herdr plugin

**Files:** Create `asystent/herdr-plugin.toml`, `asystent/tests/test_herdr_plugin.py`; Modify `asystent/README.md`

**Interfaces:** Consumes `table --follow`, `focus` from Task 8. Manifest id `phejno.asystent`, `min_herdr_version = "0.9.5"`, platforms `["linux"]`; action `open` runs `python3 scripts/asystent.py focus --assistant`, and with no live assistant opens a tab running `claude "/asystent:start"`; `[[startup]]` runs `python3 scripts/asystent.py notifier --detach`; pane `register`, `placement = "popup"`, `width = "80%"`, `height = "60%"`, runs `table --follow` and closes on `q`.

- [ ] **Step 1: Failing tests:** required keys, ids and that every script path exists (checked by text, since Python 3.9 has no `tomllib`); `focus --assistant` works from any pane. **Step 2:** Implement. **Step 3:** In a throwaway herdr session with its own `XDG_CONFIG_HOME`: `herdr plugin link`, invoke the action, open the pane; record the output in the report. **Step 4:** README gets the config lines for two keys and the sidebar rows (`$task`, `$stage`, `agent_panel_sort = "priority"`), and `[ui.toast] delivery = "off"` against double notifications, to be set only after the owner's click test has passed, stated as the owner's choice. **Step 5:** Commit.

### Task 11: End-to-end check

**Files:** Create `asystent/tests/e2e/run.sh`, `asystent/tests/e2e/README.md`

Runs real Claude Code sessions (haiku) with `--plugin-dir` in a throwaway herdr session; never part of `unittest discover`; cleans up only what it started; steps run with their own time limits, each printing `PASS` or `FAIL <reason>`.

- [ ] **Step 1:** Scenarios: assignment to finished report wakes the assistant; a question reaches the assistant and the answer reaches the worker; the assistant interrupted with Esc still wakes; a report arriving in the middle of the assistant's turn is not lost; a draft in the worker's pane is untouched, and the message goes out once it is cleared; a question dialog is shown and answered; the assistant is compacted and still wakes; the assistant is stopped and resumed, and the register comes back; `/tech-lead:run --auto` with a one-line change in a throwaway repository goes to a merge and push to a local bare repository without a question to the owner, or ends in `blocked` with the reason (recorded either way).
  From the reviews, also observed live and recorded: a worker's first `report` through the launcher is not stopped by the auto-mode classifier; a message that is pasted but not submitted (`stalled`) gets its Enter, and a long doorbell that collapses to "[Pasted text]" is still delivered; a dialog with descriptions and a wrapped label parses in the default theme; a folder-trust prompt is reported and the brief stays queued (the run never accepts the prompt); the name of a session after its Claude exits; `pane read --source visible` on a scrolled pane; a withdrawn approval stops the work.
  The script ends the notifier of its own state directory, which outlives the herdr server. It uses its own `ASYSTENT_HOME` and never the owner's herdr, state directory or desktop bus.
- [ ] **Step 2:** Run it; every line `PASS`. **Step 3:** Commit script and result summary.

### Task 13: Clickable notifications

**Files:** Create `asystent/scripts/notifier.py`, `asystent/scripts/notify_child.py`, `asystent/tests/test_notifier.py`, `asystent/tests/fake_desktop.py`

**Interfaces:**
- Consumes: Task 3 (`Events`, `agents`, `focus`)
- Produces: `show(title: str, body: str, session_id: str) -> None` (returns at once, a detached child waits for the click); `run() -> int`: single instance, notifies for every Claude pane that becomes `blocked` or `done`; `running() -> bool`; in `scripts/notify_child.py`: `on_click(bus, session_id, token) -> None`

Ruling during execution: Ubuntu's AppArmor profile denies `notify-send` its actions, so the child (`/usr/bin/python3`, PyGObject) talks to the notification service over D-Bus, waits for the click, focuses the session and raises Ptyxis through `org.freedesktop.Application.Activate` with the activation token.

- [ ] **Step 1: Failing tests** on a private `dbus-daemon` with a fake notification service and a fake Ptyxis: a click focuses the right session, also after its pane moved, and passes the token; no click or a dismissed notification does nothing; a session that is gone does nothing and leaves no process; titles and bodies with quotes, `<`, `&` and a leading `-` arrive as text (body escaped); a status lasting under 1 s is not shown; the same pane and state is shown once; a second `run` exits 0; a new pane is subscribed; a closed socket or herdr restart is followed by reconnecting every 15 s and comparing state; missing `gi` or `/usr/bin/python3` gives `error:` and exit 1; a second notification for one session replaces the first and leaves one child; without Ptyxis on the bus only the focus happens.
- [ ] **Step 2:** Fail. **Step 3:** Implement. **Step 4:** Pass. **Step 5:** Commit.
- [ ] **Step 6: Owner's check at the finish** (a click cannot be scripted): one test notification; clicking it must bring the terminal forward on that session.

### Task 12: Hygiene

**Files:** `asystent/`

- [ ] Remove dead code, duplicate tests and comments that restate code; run `simplify` when installed; both suites green, no suite regression. Commit.

## Spec coverage notes

- R15: the waiter is armed at session start, at every message and at every turn end. Observed: one armed by a message still wakes after Esc, when `Stop` does not run. If it is killed while the assistant is idle, the next worker report notifies the owner; with no reports coming, nobody notices until the next message. Accepted for version 0.1.0.
- R28: notifications are also sent for the focused tab, because the API does not tell whether the terminal window itself is in front.
- R19b-R19d are instructions to models, checked by text tests and by use, not enforced by code. The project's own gate stays the hard stop.
- Installing the plugin, linking it in the live herdr, changing `config.toml` and pushing to GitHub are not tasks: each is asked for at the finish.
