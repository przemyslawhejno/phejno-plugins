# asystent

One Claude Code session in herdr, the assistant, takes your requests, hands them to other Claude sessions, watches them and brings back only what needs you: questions, dialogs, finished or failed work. You agree the requirements with it once; from your yes it runs the work to release, and comes back only for a changed requirement, money, unrestorable deletion, security or access rights, or two assignments that contradict each other.

## Requirements

- Linux, herdr 0.9.5, Claude Code, `python3` 3.9+
- `/usr/bin/python3` with `gi` (`python3-gi`) for clickable desktop notifications
- `tech-lead` in the sessions that do larger work

## Install

```bash
claude plugins install asystent@phejno-plugins
```

The plugin adds no permission rules and does not edit herdr's configuration.

### In herdr (optional)

```bash
herdr plugin install przemyslawhejno/phejno-plugins/asystent
```

herdr keeps its own copy: after each update of the Claude plugin run `herdr plugin update` too, or the key, the popup and the start of the notification process stay with the old one.

It adds an action that goes to the assistant (and opens one in a new tab, in a new workspace if none is open, when none is running or starting), a popup with the progress table (`q` closes it) and the start of the notification process with herdr. Lines for `~/.config/herdr/config.toml`, yours to add; pick other keys if these are taken, then run `herdr server reload-config`.

```toml
[[keys.command]]
key = "prefix+a"
type = "plugin_action"
command = "phejno.asystent.open"
description = "assistant"

[[keys.command]]
key = "prefix+shift+a"
type = "shell"
command = '"$HERDR_BIN_PATH" plugin pane open --plugin phejno.asystent --entrypoint register'
description = "assistant: progress"

# each pane's assignment and stage in the sidebar, the ones that need you first
[ui]
agent_panel_sort = "priority"

[ui.sidebar.agents]
rows = [["state_icon", "machine", "workspace", "tab"], ["$task", "$stage"], ["agent"]]
```

A header that is already in the file, such as `[ui]` or `[ui.sidebar.agents]`, is not repeated: add the lines under it, and change a value that is already set there.

herdr's own system notifications cannot be clicked and double the plugin's. Switching them off is your choice, and worth making only after a click on one of the plugin's notifications has opened its session. Where `[ui.toast]` is already in the file, change its `delivery` value instead of adding the block, and note the old value: removal puts it back.

```toml
[ui.toast]
delivery = "off"
```

## First use

1. Open a herdr tab of its own for the assistant and start `claude`.
2. Run `/asystent:start`. It lists the sessions already running; name those it should take over. Nothing is restarted, and it types nothing into the others.
3. Say what you want done, answer its summary of the requirements with a yes, and ask "jaki progress?" whenever you like.

State is kept in `~/.local/state/asystent` (or `$ASYSTENT_HOME`), outside your projects.

## In your other sessions

The plugin's hooks run in every Claude Code session on the machine, at its start and at each message and turn end. Outside herdr they end after a look at the environment. In a herdr session other than the assistant's they read the assistant's state and write and print nothing. The exceptions concern the assistant's own tab: another session started in its pane is told in one line that it could take the role, and `/resume` of another conversation there stops the watching and notifies you.

A click on one of the plugin's notifications switches herdr to the session and raises the window only of Ptyxis; in another terminal it only switches herdr's tab.

Claude Code's auto mode can pause the plugin's commands. Whether to add a permission rule for them is your choice.

## What you still do in other tabs

- Permission prompts and folder-trust prompts: the assistant takes you there and never answers them. The first `open` in a repository Claude Code has not been told to trust, also one under a trusted folder, stops at its trust prompt: answer it in that tab, and the brief is typed after that.
- Dialogs it cannot answer (multiple choice, several questions at once), and any dialog in a session it has not adopted.
- Anything a session or its permission check will not do on your relayed approval.

What you type in a worker's session is valid and wins.

## Typing into other sessions

Before typing into a pane the plugin reads its input field twice, 300 ms apart, and types nothing when it holds text, shows a dialog or has focus. A few milliseconds remain after the last check in which you can start typing; your text would then be submitted together with the assistant's line.

## Limits

- A program running as your user can change the plugin's files and its state. The checks protect against mistakes and misled sessions, not against such a program.
- Only one session is the assistant. A hung assistant must be closed before another tab can take over.
- After `/resume` of another conversation in the assistant's tab nothing is watched until you return to the assistant's conversation or run `/asystent:start`.
- Claude Code only; no remote machines, phone or browser access.

## Removal

```bash
claude plugins uninstall asystent@phejno-plugins
herdr plugin uninstall phejno.asystent
rm -rf ~/.local/state/asystent
```

In `~/.config/herdr/config.toml` take out the lines you added. If you switched herdr's notifications off, set `delivery` in `[ui.toast]` back to the value you noted (take the line out if there was none), or you are left with no notifications. Then run `herdr server reload-config`.

Close the assistant's session first, and end the notification process if one is still running (`pgrep -af "asystent.py notifier"`). Workers that were given assignments can no longer report afterwards.

## Commands

The assistant runs them through `<state directory>/bin/asystent`. For you: `asystent table` (the register, `--follow` to keep it on screen until `q`), `asystent show <id>` (one assignment in full) and `asystent machine` (load, memory, power, working sessions).
