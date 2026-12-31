# Asystent: journal

## 2026-12-30 start
Request: one assistant session that delegates to and coordinates other Claude sessions in herdr, each using tech-lead, so the owner stops switching between sessions; use herdr plugins where they help.
Ruling: approach A (own `asystent` plugin in phejno-plugins over herdr and tech-lead, reusing marketplace plugins) — proposed with B (tsk) and C (herdr-board); the owner answered by starting `/tech-lead:run`, read as acceptance of the recommendation. Lead's reading, until the owner confirms it with the spec.
Mode: gated (no `--auto`).

## 2026-12-30 prior art and spikes
Ruling: namedrop as `pattern`, not a dependency — hooks and permission rules in every session, one reply per delivery, can type into a pane whose prompt box it cannot find; report: research/namedrop.md. Transport: watched inbox file (session to assistant) and `herdr agent prompt` behind our own draft guard (assistant to session).
Spike: `events.subscribe` with `pane.agent_status_changed` for w1:p1-p6 accepted (`subscription_started`); no event arrived within 4 s, so delivery itself is not yet proven.
Spike: Claude Code prompt suggestions render dim (`ESC[2m`) in w1:p2 and w1:p6; the look of a real typed draft is not yet checked.

Owner decision 2026-12-30, on release authority (asked with three options): "skłaniam sie ku 3 - chce ustalic wymagania a jak zatwierdzimy to do samego wydania kontroluje asystent". Lead's reading: requirements are approved together; after that no gate before release, including plan approval. Exceptions in spec R19c are the lead's proposal, to be confirmed with the spec.

Ruling: no marketplace viewer in the first version — herdr's sidebar with pane metadata covers the need; report: research/viewers.md. Patterns taken from tsk and firstmate: research/coordinator-patterns.md.
Spec drafted; builder check dispatched.

## 2026-12-30 builder check
Five questions. Answered by the owner's release decision: who passes tech-lead's gates (autopilot after approved requirements). Settled by the lead as proposals for the spec approval: relayed approvals (R6, R6a), dialogs (R8, R8a), permission rules (R10), sessions never adopted (R5).
Owner replied "ok" to the summary of R19-R19e and its exceptions; the spec as a whole is not approved yet.

## 2026-12-30 spec approved
Owner: "zatwierdzam specyfikację, przygotuj plan". Covers the four proposals named in the message: dialogs (R8), relayed approvals (R6, R6a), adoption only of named sessions (R5), limit of 5 (R16). The plan still needs its own approval before code.

## 2026-12-30 spikes and plan
Spikes done in a throwaway herdr session, since deleted: research/spikes.md. Findings that shaped the plan: `agent prompt` submits onto a draft (guard needed); a fresh session may keep the text unsent (retry Enter only); a `Stop` hook with `asyncRewake` wakes the session, also after compaction.
Ruling: waking by `asyncRewake` instead of the Monitor tool — re-arms itself at each turn end, observed to survive `/compact`.
Plan and ledger written, `ledger.py check` passes. Independent plan review dispatched on opus medium (types into live sessions).

## 2026-12-30 plan review, round 1
Findings: 2 Critical, 14 Important, 7 Minor. All Critical and Important applied; Minor applied except M1's extra guard beyond holding a focused pane (the remaining milliseconds are stated in the README). Differences from the proposed fixes: no `Interrupt` or `StopFailure` hook, because a waiter armed on `UserPromptSubmit` was observed to survive Esc.
Report: /home/przemyslaw-hejno/Developement/phejno-plugins/docs/initiatives/2026-12-30-asystent/research/plan-review.md
Requirement added by the owner: R28, clicking a GNOME notification opens the session ("gdy pojawia sie powiadomienie z herdr w gnome to klikniecie nie przekierowuje do sesji"). New Task 13.
Ruling (superseded in round 2): Claude Code's own cross-session `SendMessage` is a fallback for held ordinary messages, not the main channel — its tool description says messages are held for approval across permission modes and never carry the user's authority, and a script cannot call it. Not tried here.

## 2026-12-30 plan review, round 2
Findings: 1 Critical, 5 Important; none changes the architecture. N1-N4 and N6 applied as proposed. N5 resolved by dropping the `SendMessage` fallback: with N4 held messages are retried every 15 s, and a second channel could deliver twice. This is the decision in force.
Round limit of 2 reached; the round 2 fixes themselves were not reviewed again.
Waiting for the owner's approval of the plan.

## 2026-12-30 gate
Approved by the user: "implementuj kompleksowo". Mode: gated. Covers local work on branch `asystent` and the end-to-end check with haiku sessions. Not covered, asked at the finish: installing, herdr config, merge to master, push.
Suite time: 3.5s, 174+ tests (measured, tech-lead 2.98s median + status-report 0.51s; ratchet 1.11s in standards.md, measured before status-report and on another machine load)

## 2026-12-30 wave 1
Tasks done: 1, 2, 3
Timing: Task 1 1.0s, Task 2 0.2s, Task 3 2.1s, checks 6.3s
Ruling: A — `messages` is a list in the assignment, default `[]` — the plan's functions need it — cheap to change.
Ruling: B — `view.digest` reads `store.unacked()` itself — keeps the signature — cheap.
Ruling: C — `label(pane_id, None, None)` clears both tokens with `--clear-token` — `close` needs it — cheap.
Ruling: D — clicking a notification sent by `notify` opens the assistant, where the owner answers; notifier's own ones open the session concerned — matches the one-session goal — cheap.
Ruling: E — tests of Tasks 1 and 2 add `../scripts` to `sys.path` themselves — no dependency on Task 3 — cheap.
Ruling: no hygiene inventory in wave 1 — every file is new in a new directory, nothing to duplicate — cheap.
Ruling: version 0.1.0 answers only single-choice, single-question dialogs; for the others the owner opens the tab — other keys and a submit step would be needed, and delegated sessions are told to report questions instead of opening dialogs — cost: some tab switches in adopted sessions.
Task 3: review clean (minors only). Ruling: fix its two robustness minors now (non-JSON input, XDG_CONFIG_HOME) — the waiter of Task 6 depends on HerdrError being the only failure.

## 2026-12-31 wave 2
Tasks done: 4, 5, 13
Timing: Task 4 16.6s, Task 5 1.9s, Task 13 24.8s, checks 69.1s
Attempt: Task 13 sonnet/medium failed, cause plan, notify-send actions are denied by Ubuntu's AppArmor profile for that binary
Task 13: Ruling: the notification child uses PyGObject (Gio) from the system python instead of notify-send — part of Ubuntu's desktop, one small file; changing AppArmor would alter system security, a hand-written D-Bus client is more code — cost: one exception to "stdlib only", limited to that child, no notifications where python3-gi is missing.
Task 13: Ruling: `idle` after a turn is not notified, only `done` and `blocked` — `idle` means the owner has seen it — cost: no notice when the tab is selected but the terminal window is behind others.
Ruling: commit trailers may name the model that did the work — more accurate than a fixed name — free.
Ruling: new command `show <aid>` in Task 8 prints one assignment in full (approvals, questions, notes, messages); the digest points to it — `table` has no room for full texts — small addition.
Ruling: the working-session count lives in view.py as a public function, used by Task 7 — one rule in one place — cheap.
Task 4: Ruling: a second brief under the same approval of the same assignment is allowed — the approval covers the assignment's requirements (R20) — cost: none seen.
Lens yield: security 3 Critical/Important, 7 Minor

## 2026-12-31 wave 3
Tasks done: 6, 7
Timing: Task 6 2.8s, Task 7 3.1s, checks 53.6s
Ruling: no inventory in wave 3 — both tasks create new files only — cheap.
Task 7: Ruling: `answer_dialog` refuses sessions without an open assignment — R5, sessions not adopted are only watched — cost: the owner opens those tabs.
Task 7: Ruling: `view.working` counts a live session whose brief is not typed yet — it holds a place — cost: the limit can be reached slightly early.
Task 7: Ruling: `rebind` only continues the same work (same session id, pane or name, cwd inside the project), no force option — an approval must not reach an unrelated session — cost: work moved to a wholly new session needs a new `open`.
Task 6: Ruling: keys of closed and changed sessions get an occurrence counter, departing from the brief — a resumed session that closes again must wake — cheap.
Task 6: Ruling: a delivery typed after a `done` or `failed` report also restarts `quiet` — new work was handed over — cost: one possible extra wake after ten quiet minutes.

Lens yield: errors 6 Critical/Important, 3 Minor; security 3 Critical/Important, 8 Minor

## 2026-12-31 wave 4
Tasks done: 8
Timing: Task 8 46.5s, checks 51.8s
Task 8: Ruling: only a SessionStart with source `clear` moves the role to a new session id; `/resume` of another conversation does not — it is another conversation with other approvals — cost: after such a resume the owner runs `/asystent:start`.
Task 8: Ruling: new command `drop <aid> <n>` takes back a queued message (`store.drop_message`) — a withdrawn approval must be stoppable — small addition.
Task 8: Ruling: hook-arm stays silent in the assistant's pane for another session; the offer comes from session-start only.
Task 8: Ruling: `start` is refused while the registered process still runs, stricter than the brief's "when it is gone" — a worker must not become the assistant because herdr lost sight of it — cost: a hung assistant must be closed before another tab can take over.
Task 8: Ruling: an unexpected report is recorded and wakes, but changes no stage, state, question or message — it may come from another session — cost: the assistant sorts it out by hand.
Task 8: Ruling: when the assistant's pane shows another session of the same process, the waiter ends with 0 and one desktop notification that nobody watches until `/asystent:start` — waking the other conversation would give it the assistant's events.
Task 8: Ruling: dropping an approval message withdraws the approval itself — otherwise a later brief would relay it — cost: the owner gives it again if that was a mistake.

Lens yield: security 4 Critical/Important, 13 Minor

## 2026-12-31 wave 5
Tasks done: 9
Timing: Task 9 0.6s, checks 68.7s
Task 9: Ruling: new command `withdraw <aid>` for taking an approval back in every state — three cases in the text were too easy to get wrong — small change in commands.py and store.py, reviewed with this task.
Task 9: Ruling: when a session does not accept the relayed approval, the owner types it there; the assistant never repeats or rewords it (R6a).

## 2026-12-31 wave 6
Tasks done: 10
Timing: Task 10 0.4s, checks 60.8s
Task 10: Ruling: two copies of the plugin (herdr's and Claude's) may replace each other's notifier once per herdr start — one runs at a time and it settles at the next hook — cost: none seen.
Task 11: Ruling: the run never accepts a folder-trust prompt; it only checks that the prompt is reported — trust is the owner's decision — cost: delivery after acceptance is proven by the unit test only. Throwaway projects go under ~/Developement/local, which is trusted.

## 2026-12-31 session
- Tasks 11 and 12 are implemented, reviewed and merged into `asystent`; the final review and its one fix wave are closed (research/final-review.md).
- Full live run on 4dcdc80 without a permission rule: 13 of 14 PASS; `trust` was denied by the auto-mode permission check and passed when run alone. Waves 7 and 8 are not marked: that needs one green run.
- Nothing installed, linked, configured, merged to `master` or pushed.

## Open questions
- Q1. A trial in the owner's own herdr from the branch, with the joint click test. Blocks: the click check of R28, then merge and release. Recommended: yes, for one new session, no config change.
- Q2. A narrow permission rule for the launcher (research/final-review.md, "The permission rule"). Blocks nothing; without it auto mode pauses commands at times. Recommended: decide after the trial.
- Q3. After the trial: merge to `master`, push, install, switch off herdr's own system notifications, key bindings.

## 2026-12-31 install
Owner: "zainstaluj asystenta na stałe". Installed for the user from a local copy of the branch (code 03d2695): marketplace `phejno-local` in `/home/przemyslaw-hejno/.local/share/phejno-local-plugins`, plugin `asystent@phejno-local` 0.1.0.
Ruling: a local copy, not GitHub — the merge to `master` and the push are not approved yet — at the release uninstall `asystent@phejno-local`, remove the marketplace `phejno-local` and its folder, install `asystent@phejno-plugins`. The copy does not follow the branch: a fix needs a new copy.
Not done, still open in Q1 and Q3: the click check, herdr plugin and keys, herdr's own notifications, merge, push.
