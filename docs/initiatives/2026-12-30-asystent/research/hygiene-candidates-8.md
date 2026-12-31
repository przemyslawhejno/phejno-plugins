# Hygiene candidates 8: asystent plugin

Read-only inventory of `asystent/scripts`, `asystent/hooks` and `asystent/tests` (e2e excluded). Nothing was run, edited or installed. No `.claude/codemap` exists and no `vulture`/`knip` is installed, so the dead-code pass was a static scan (AST and token counts across scripts, hooks and tests). `(?)` marks candidates I am not sure about.

## Counts

- obsolete: 1 (1 uncertain)
- duplicate: 16 (9 uncertain)
- dead: 2 (2 uncertain)

## Obsolete

- tests/test_deliver.py:291 `test_a_message_taken_back_is_neither_typed_nor_overdue` (?): the name says neither typed nor overdue, but the body asserts message 2 is typed and overdue; only message 1 (dropped) is absent. The name describes a behaviour the test no longer checks. Rename or split.

## Duplicate

- tests/test_deliver.py:25, tests/test_notifier.py:48, tests/test_cli.py:40, tests/test_sessions.py:37, tests/test_view.py:15, tests/test_herdr_api.py:13, tests/test_waiter.py:26: seven `agent()` fixture builders, each with different defaults and fields. One shared builder in tests/helpers.py with keyword options would replace them.
- tests/test_deliver.py:62, tests/test_store.py:43, tests/test_cli.py:130, tests/test_sessions.py:86: the same `assignment(self, aid="A1")` method, identical body, in four test classes. Move to a shared base or helper.
- tests/test_cli.py:133 and tests/test_sessions.py:89: identical `calls(self, *prefix)` method. Same fix.
- tests/test_deliver.py:47 and tests/test_sessions.py:61: identical `patch(self, patcher)` method (start plus addCleanup).
- tests/test_deliver.py:33 `DeliverCase` and tests/test_sessions.py:48 `Case` both repeat the same fake-herdr setup patterns; check whether the setUp bodies can share a base (?).
- tests/test_deliver.py `RULE = "─" * 60` and tests/test_sessions.py `RULE = "─" * 60`: same constant twice (tests/test_composer.py has a variant). Move to helpers.py.
- tests/test_deliver.py `DRAFT = screen("mój szkic")` and `EMPTY = screen()`: a local `screen` duplicates `composer_screen` in tests/helpers.py:22, which tests/test_cli.py, tests/test_sessions.py and tests/test_waiter.py already use for the same DRAFT/EMPTY constants (?: check that the local `screen` builds the same frame).
- tests/test_store.py `SCRIPTS = Path(__file__)...` duplicates `SCRIPTS` in tests/helpers.py.
- `ROOT`/`PLUGIN` path constants: tests/test_packaging.py, tests/test_herdr_plugin.py, tests/test_skill_docs.py each compute the plugin root again.
- tests/test_cli.py:1120 `test_without_an_assistant_nothing_happens_and_nothing_is_created` vs tests/test_cli.py:1128 `test_another_session_gets_nothing_and_changes_nothing` (?): both run hook-arm and hook-session-start in outside-herdr and in-herdr cases and assert `(0, "", "")` with no state change; the first is a subset of the second's assertions.
- tests/test_waiter.py:490 `test_a_second_waiter_of_the_same_session_leaves` vs tests/test_waiter.py:508 `test_a_replaced_waiter_leaves_and_keeps_the_new_record` (?): both prove that a second waiter exits with `(0, "")` and keeps the first record.
- tests/test_notifier.py:363 `test_new_pane_is_subscribed`, tests/test_notifier.py:337 `test_a_pane_id_used_again_is_subscribed_again`, tests/test_waiter.py:605 `test_a_new_pane_is_subscribed`, tests/test_herdr_api.py:138 `test_subscribes_and_returns_pushed_events` (?): the same "a new pane gets a subscription" behaviour is asserted in four places, two of them at the same level.
- tests/test_deliver.py:366 `test_nothing_is_typed_or_overdue_for_a_closed_assignment` vs tests/test_deliver.py:375 `test_a_message_put_back_after_the_close_is_never_typed` (?): both close an assignment and assert flush `"nothing"` and `overdue == []`.
- tests/test_waiter.py:176 `test_an_unacknowledged_event_wakes_again_only_after_five_minutes` vs tests/test_waiter.py:666 `test_a_repeat_is_sat_out_and_wakes_five_minutes_after_the_last` (?): the five-minute re-wake is proved in `to_wake` and again through a full wait; the unit test may be enough.
- tests/test_skill_docs.py:77 `test_named_commands_exist` vs tests/test_skill_docs.py:85 `test_command_lines_parse` (?): both check that commands written in the docs exist and parse.
- tests/test_packaging.py:43 `test_hooks_run_existing_commands_and_outlast_the_waiter` vs tests/test_herdr_plugin.py:45 (?): both parse plugin command lines and assert the script file exists.

## Dead

- scripts/store.py:77 `"schema": 1` (?): written into every new register; the only reader is tests/test_store.py:55. No code path checks it. Remove it or add the check it was meant for.
- scripts/commands.py:94 `start(args)` and scripts/commands.py:476 `machine(args)` (?): `args` is never used. Both are entries of the `COMMANDS` dispatch that calls every handler with `args`, so the parameter is forced by the table, not dead. Listed only so the decision is explicit.

## Checked and not flagged

- Module constants and functions: every `def`/`class`/`UPPER` name in scripts/ and hooks/ is referenced at least once outside its definition (the lowest count is 2 tokens, def plus one use). No constant is defined and left unused.
- Register keys: `withdrawn`, `use_tech_lead`, `unwatched_told`, `terminal_title` and `events` each have a writer and a reader in the code.
- Comments: the comments that tell history were searched for (`used to`, `no longer`, `previously`, `was`, `changed`, version numbers). The hits are all "why" comments (e.g. scripts/deliver.py:21 explains the Claude Code paste limit; the 2.1.358 version is a reason, not history).
- Duplicated function bodies across modules: only the two identical `patch` methods above. Same-named functions in commands.py and their modules (`_assignment`, `_deliver`, `_text`, `running`) do different things.
- Comment restating code, low confidence: scripts/notifier.py:49-52 (`self.panes`, `self.sessions`, `self.pending` comments describe the type).

No candidate was verified by running tests. The e2e directory was not read.
