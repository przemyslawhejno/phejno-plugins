# Asystent: design

Status: approved by the owner on 2026-12-30. Lines marked **[lead's call]** were decided by the lead, not by the owner.

## Intent

The owner runs 5-10 long Claude Code sessions in herdr, most of them leading an initiative with `tech-lead`, and today switches between them to give work, answer questions, ask for progress and keep them from overloading shared machines. The owner wants one session to talk to: an assistant that delegates to dedicated sessions, coordinates them and brings back only what needs the owner.

Success: during a normal day the owner types only in the assistant's session, and no question, finished job or failure waits unnoticed in another tab.

## Goals

- One conversation for assigning work, progress, questions and decisions across all sessions and projects.
- Delegated sessions keep using `tech-lead` as it is; the assistant assigns goals, never tasks inside an initiative.
- Works with sessions that are already running, without restarting them.
- Survives restart and compaction of the assistant and of herdr.
- Uses herdr's own features: agents, tabs, workspaces, events, sidebar metadata, notifications, plugin actions, panes and keys.

## Non-goals

- No second planning, review or model-choice layer above `tech-lead`.
- No lease engine for test machines: projects keep their own tools (Atlas: `przebieg.sh`, lanes, `tablica.md`). The assistant decides order and tells sessions.
- No phone, browser or Telegram access; no remote herdr machines; no agents other than Claude Code in the first version.

## Anti-goals

- Typing over the owner's draft, or answering a dialog without the owner's explicit answer.
- Presenting the assistant's own opinion to a session as the owner's decision.
- Reporting work as finished because a pane went quiet.
- Waking the assistant's model for events that need nothing.

## Facts checked on herdr 0.9.5 (2026-12-30)

- No herdr plugin is installed here; the marketplace works through `herdr plugin install` and is unreviewed.
- `events.subscribe` accepts `pane.agent_status_changed` per pane plus `pane.created`, `pane.closed` and `pane.exited`. The subscription was accepted; delivery of an event was not yet observed.
- Sessions waiting only for background subagents showed `working`. Sessions with only background shells left (long tests) showed `idle` or `done`. So `done` never proves completion.
- `herdr agent prompt` refuses a `blocked` agent. What it does to a pane holding a draft is documented nowhere we found.
- Claude Code's prompt suggestions are dim (`ESC[2m`) in the ANSI pane text, so they can be told from typed text.

## How it works

```
owner <-> assistant session (tab "Asystent")
             |  send: message file + one-line doorbell typed into the pane
             v
        worker sessions (tech-lead) -> their own subagents
             |  report: one appended line, optional report file
             v
        events file <- watcher <- herdr status events
             |
             '-> wakes the assistant only when something needs it
```

### Parts

A new plugin `asystent/` in this repository, holding:

1. **Skill `asystent`**: the assistant's role, routing, briefs, authority and reporting rules.
2. **Command `/asystent:start`**: turns the current session into the assistant, or resumes it.
3. **Script `asystent.py`** (stdlib Python): register, send, report, watch, digest.
4. **Hooks**, active only in the assistant's session: at session start and after compaction, inject the digest; at the end of a turn, remind once when assignments are open and no watcher is alive.
5. **herdr plugin manifest** `herdr-plugin.toml`, linked locally: an action that focuses the assistant (starting it when absent) and a popup showing the register, both bindable to keys. Changes to the owner's `config.toml` are shown and applied only on a yes.

State lives in `~/.local/state/asystent/`, outside any project: register, events, one folder per assignment with its brief, messages and reports.

## Requirements

**Assigning**
- R1. From a request in plain words the assistant picks the project and either a running session that already owns the topic or a new one, and says which and why in one line.
- R2. A new session opens in a new tab of the project's herdr workspace (created when missing), without taking focus, under a readable unique agent name.
- R3. Work that needs planning is started with `/tech-lead:run`; a small, clear change is given directly, without `tech-lead`. **[lead's call]**
- R4. Every assignment has a brief file: the owner's words verbatim; the assistant's reading, marked as such; out of scope; the approved requirements; proof required; how to report.
- R5. Running sessions can be adopted: the assistant sends the reporting rules and asks for the current state. Nothing is restarted. `/asystent:start` lists the sessions it finds and adopts only those the owner names; the others are watched by status only, appear in the progress table as "nieprzejęta", count toward the limit in R16, and nothing is typed into them. **[lead's call]**

**Talking to sessions**
- R6. The content goes in a file; only a constant one-line doorbell naming the assignment and the file is typed. One exception: the owner's approval is typed as well, quoted verbatim with its date and what it covers, and marked as relayed by the assistant. (Clarified 2026-12-31: Claude Code collapses a typed line above 800 characters, so an approval that does not fit is typed shortened, with a note that the missing part may limit it and that the whole file must be read first; the file always holds the full words.)
- R6a. The assistant never presents itself as the owner. When a session or its permission check does not accept a relayed approval, that step goes to the owner; it is never worked around, reworded or retried another way. **[lead's call]**
- R7. Before typing, the script checks the pane: not `blocked`, input field recognised and empty (dim suggestions count as empty). Otherwise nothing is typed, the message stays queued and is retried on the next status change; after 15 minutes the owner is told.
- R8. Dialogs in other sessions. **[lead's call]** A question with choices is shown to the owner in the assistant's session, and the assistant enters the owner's explicit answer after checking that the same dialog is still open. A permission or folder-trust prompt is never answered by the assistant: it shows what is asked and brings the owner to that tab. Interrupt and exit keys are sent only on the owner's word.
- R8a. New sessions start in the permission mode the owner normally uses, never a looser one. **[lead's call]**
- R9. A delivered message counts as received only after the session acknowledges it with a report line.

**Reporting back**
- R10. A session reports with one command given by absolute path, so it needs no plugin: `progress`, `question`, `blocked`, `paused` (with what it waits for), `done` or `failed`, plus an optional report file. Reports are for phase changes, not routine steps. The plugin adds no permission rule on its own: if the trial shows that reporting raises prompts, the owner is shown one narrow rule for this command and decides. **[lead's call]**
- R11. A delegated session sends its questions as reports, with options and a recommendation, instead of opening a dialog, and goes on with work that does not depend on the answer.
- R12. `done` needs evidence: a commit, a release tag, a test log or a file. The assistant checks that it exists before telling the owner.

**Watching**
- R13. A watcher outside the model follows herdr events and the events file, and wakes the assistant only for: a question, blocked, done or failed report; a pane that became `blocked`; a pane that closed or whose agent exited; a session quiet for 10 minutes without a report explaining it; a message that cannot be delivered.
- R14. Events are kept until acknowledged, so an interrupted turn loses none. After reconnecting, the watcher compares the current state instead of trusting missed events.
- R15. When the watcher dies the owner is not left without notice: a new watcher is started at every session start, message and turn end, and a worker's report notifies the owner when none is alive.

**Coordinating**
- R16. Before heavy work is started or released, the assistant checks machine load, power and the project's own rules (`docs/watch.md` and the board it names), and orders sessions when they compete. At most 5 sessions work at once unless the owner says otherwise. **[lead's call]**
- R17. When two sessions touch the same files or wait for each other, the assistant tells both and records the order.

**Deciding**
- R18. The assistant settles technical matters by the recommended option, records them and lists them in the next summary. The exceptions in R19c go to the owner.
- R19. **Approved requirements carry the work to release** (owner, 2026-12-30: "chce ustalic wymagania a jak zatwierdzimy to do samego wydania kontroluje asystent"). Before work starts, the assistant agrees the requirements with the owner and gets an explicit approval, recorded with the owner's words. From then on the assistant runs the assignment without further gates: plan approval, technical questions, order of tests, merge and release. The worker's `tech-lead` runs in autopilot, and the brief carries the merge and release grant.
- R19a. For a small change the assistant repeats its reading in one or two sentences; the owner's yes is the approval.
- R19b. It releases only when the project's own release gate and tests are green. A red result is fixed and rerun by the session, never waived.
- R19c. The work returns to the owner before release only when a requirement has to change or cannot be met, when it would spend money, delete data that cannot be restored, or touch security or access rights, or when two assignments contradict each other. **[lead's call: the list of exceptions]**
- R19d. After each release the owner gets a short note: what changed against the approved requirements, decisions taken on the way, evidence, and how to undo it. **[lead's call]**
- R19e. Adopted sessions keep the permissions the owner gave them; the new rule covers them only after their requirements are confirmed with the owner.
- R20. An approval covers only the requirements it was given for. It is never inferred, widened or carried over to another assignment.
- R21. What the owner types directly in a worker's session is valid and wins; the session reports the change to the assistant.

**Talking to the owner**
- R22. Questions come one at a time, most blocking first, each understandable on its own, with a recommendation.
- R23. "Jaki progress?" gives one table for all sessions: goal, stage, what it waits for, open questions. It is built from the register, reports and current herdr state; a stale report is shown as stale, with its age.
- R24. The assistant notifies the owner only when something needs the owner. (Clarified by the lead 2026-12-31, the owner may change it: also once when an assignment is finished or released. The end of a turn is notified for sessions without an assignment, not for the assistant's own session nor, while the assistant is being woken, for sessions with an open assignment. A waiting dialog is notified for every session.)
- R28. Clicking a notification about a session brings the terminal forward and opens that session (owner, 2026-12-30: "gdy pojawia sie powiadomienie z herdr w gnome to klikniecie nie przekierowuje do sesji"). herdr 0.9.5 on Linux calls `notify-send` with no action and drops the target, so the plugin sends these notifications itself, for every Claude session. herdr's own system notifications are then switched off in the owner's config, on the owner's yes, to avoid doubles.
- R25. Each pane shows its assignment and stage in herdr's sidebar.

**Keeping state**
- R26. The register is the source of truth and is rebuilt into the conversation after a restart or compaction, reconciled with the sessions that really exist.
- R27. Only one assistant session is active; a second one starts read-only.

## What the owner sees

```
You:        zrób eksport listy kabli do CSV
Asystent:   Rozumiem tak: przycisk „CSV” na liście kabli, wszystkie widoczne kolumny,
            z zachowaniem filtrów. Bez zmian w wydruku. Zatwierdzasz?
You:        tak
Asystent:   Zlecam nowej sesji „eksport-csv” (tech-lead). Prowadzę do wydania.
...
Asystent:   Wydane: Atlas 21.122, eksport CSV. Testy zielone. Po drodze przyjąłem
            średnik jako separator. Cofnięcie: powrót do 21.121.
...
Asystent:   #710 pyta: czy trasa ukryta ma być na wydruku?
            Polecam: tak, linią przerywaną. (1) tak  (2) nie
```

Popup with the register:

```
Zlecenie       Sesja         Etap              Czeka na        Ostatni raport
A3 #707        wymiary       testy końcowe     Latitude        4 min
A4 #710        trasy         fala 3/5          -               12 min
A7 CSV         eksport-csv   plan              Ciebie (1)      1 min
```

## Approaches considered

- **A. Own thin plugin over herdr and tech-lead (chosen, see journal).** Keeps `tech-lead`, one conversation. Cost: we write the skill and the script.
- **B. `tsk` with its coordinator.** Least to build, but brings its own task, worktree and review process beside `tech-lead`.
- **C. `herdr-board`.** Automatic kanban, but the board drives the work instead of a conversation.

Marketplace plugins: `namedrop` is taken as a pattern, not installed (hooks and permission rules in every session, one reply per delivery). No viewer in the first version: herdr's sidebar plus R25 covers it; `herdr-dagr` v0.3.1 is the candidate if a dependency graph is wanted. Reasons in `research/`.

## Left to the builder

File formats, script internals, wording of briefs, and how the watcher wakes the session (Claude Code's Monitor tool, or a Stop hook with `asyncRewake`). These are settled by spikes, first in the plan, in a separate named herdr session so that live work is not touched: event delivery, recognising a typed draft, sending a slash command, whether reporting raises permission prompts, whether a worker accepts a relayed approval, and the watcher surviving compaction.
