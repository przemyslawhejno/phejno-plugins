"""Command line of the asystent plugin, and the entry points of its hooks.

The hooks run in every Claude session on the machine, so they import nothing they
can do without until the session turns out to be the assistant's; `argparse`
alone would double their start.
"""
from __future__ import annotations

import os
import sys

HOOKS = ("hook-arm", "hook-session-start")


def parser():
    import argparse

    import store

    class Parser(argparse.ArgumentParser):
        def error(self, message: str) -> None:
            print(f"error: {message}", file=sys.stderr)
            raise SystemExit(1)

    root = Parser(prog="asystent")
    commands = root.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, *arguments: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name)
        for argument in arguments:
            sub.add_argument(argument)
        return sub

    add("start")
    sub = add("new")
    for option in ("--title", "--project", "--words"):
        sub.add_argument(option, required=True)
    sub.add_argument("--tech-lead", action="store_true")
    sub = add("approve", "aid")
    sub.add_argument("--words", required=True)
    sub.add_argument("--covers", required=True)
    add("brief", "aid").add_argument("--file", required=True)
    sub = add("open", "aid")
    sub.add_argument("--name", required=True)
    sub.add_argument("--workspace", required=True)
    sub.add_argument("--force", action="store_true")
    add("adopt", "target").add_argument("--title", required=True)
    add("rebind", "aid", "target")
    sub = add("send", "aid")
    text = sub.add_mutually_exclusive_group(required=True)
    text.add_argument("--text")
    text.add_argument("--file")
    sub.add_argument("--answers", type=int, metavar="SEQ")
    sub = add("note", "aid")
    sub.add_argument("kind", choices=store.NOTE_KINDS)
    sub.add_argument("text")
    add("ack").add_argument("seq", type=int)
    add("drop", "aid").add_argument("n", type=int)
    add("withdraw", "aid")
    add("close", "aid")
    add("dialog", "target")
    sub = add("answer", "target")
    for option in ("--fingerprint", "--key", "--owner-words"):
        sub.add_argument(option, required=True)
    add("notify", "aid", "text")
    sub = add("report", "aid")
    sub.add_argument("kind", choices=tuple(store.REPORT_STATES))
    sub.add_argument("text")
    sub.add_argument("--message", type=int, metavar="N")
    sub.add_argument("--file")
    sub.add_argument("--tag")
    add("show", "aid")
    where = add("focus").add_mutually_exclusive_group(required=True)
    where.add_argument("target", nargs="?")
    where.add_argument("--assistant", action="store_true")
    add("table").add_argument("--follow", action="store_true")
    add("notifier").add_argument("--detach", action="store_true")
    for name in ("machine", *HOOKS):
        add(name)
    return root


def _error(error: Exception) -> str:
    import view

    # herdr's messages and folder names can carry what a session chose
    text = view.one_line(str(error), 1000)
    # what the modules raise on purpose reads as it is; anything else says what it was
    if type(error).__name__ in ("HerdrError", "StoreError", "Refused"):
        return text
    return f"{type(error).__name__}: {text}"


def _hook(command: str) -> int:
    """Exit 0 with no output in every session but the assistant's."""
    if os.environ.get("HERDR_ENV") != "1":
        return 0
    try:
        import json

        import role

        hook_input = json.load(sys.stdin)
        if not role.rebind_assistant(hook_input):
            line = ""
            if command == "hook-session-start" and hook_input.get("session_id"):
                role.release_left(hook_input)
                line = role.offer()
            if line:
                print(line)
            return 0
    except Exception:
        # whose session this is cannot be told, so none is disturbed; a running waiter
        # reports a broken register to the assistant
        return 0
    try:
        if command == "hook-session-start":
            import commands

            commands.session_start(hook_input["session_id"])
            return 0
        import notifier
        import waiter

        try:
            notifier.start()
        except OSError as error:
            print(f"error: the notifier did not start: {error}", file=sys.stderr)
        code, text = waiter.wait(hook_input["session_id"])
        if text:
            print(text, file=sys.stderr)
        return code
    except Exception as error:
        print(f"error: {_error(error)}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # before the parser: it costs more than the whole of a hook that has nothing to do
    if len(argv) == 1 and argv[0] in HOOKS:
        return _hook(argv[0])
    try:
        args = parser().parse_args(argv)
    except SystemExit as stop:
        return stop.code
    try:
        if args.command == "notifier":
            import notifier

            if not args.detach:
                return notifier.run()
            notifier.start()
            return 0
        import commands

        commands.run(args)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # a traceback never reaches the owner
        print(f"error: {_error(error)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
