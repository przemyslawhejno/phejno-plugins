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

## First use

1. Open a new herdr tab for the assistant, in a folder where no other assignment runs, and start `claude`.
2. Run `/asystent:start`. It lists the sessions already running; name those it should take over. Nothing is restarted, and it types nothing into the others.
3. Say what you want done, answer its summary of the requirements with a yes, and ask "jaki progress?" whenever you like.

State is kept in `~/.local/state/asystent` (or `$ASYSTENT_HOME`), outside your projects.

## What you still do in other tabs

- Permission prompts and folder-trust prompts: the assistant takes you there and never answers them.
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
rm -rf ~/.local/state/asystent
```

Close the assistant's session first, and end the notification process if one is still running (`pgrep -af "asystent.py notifier"`). Workers that were given assignments can no longer report afterwards.

## Commands

The assistant runs them through `<state directory>/bin/asystent`. For you: `asystent table` (the register, `--follow` to keep it on screen), `asystent show <id>` (one assignment in full) and `asystent machine` (load, memory, power, working sessions).
