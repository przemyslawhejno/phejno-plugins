"""Which session is the assistant, and how it stays so.

The role belongs to a Claude session id under one herdr socket, held by one `claude`
process; the pane is only where it was last seen. A session id is no secret and an
environment variable is anyone's to set, so it is the process that says who calls.
The hooks decide here, so it stays cheap to import.
"""
from __future__ import annotations

import os
import shlex
import socket
from pathlib import Path

import herdr_api
import store

PROC = Path("/proc")
# what the launcher runs: the plugin folder this module was loaded from
SCRIPT = Path(__file__).resolve().with_name("asystent.py")


class Refused(Exception):
    pass


def _stat(pid: int) -> tuple[str, list[str]] | None:
    """(name, the fields after it) of a running process."""
    try:
        text = (PROC / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
        # the name is in brackets and may hold spaces and brackets itself
        head, tail = text.rsplit(")", 1)
        return head.split("(", 1)[1], tail.split()
    except (OSError, ValueError, IndexError):
        return None


def process(pid: int) -> tuple[str, int] | None:
    """(name, parent) of a running process."""
    stat = _stat(pid)
    try:
        return (stat[0], int(stat[1][1])) if stat else None
    except (ValueError, IndexError):
        return None


def started(pid: int) -> int | None:
    """When the process started, in ticks since boot: a process id alone gets reused."""
    stat = _stat(pid)
    try:
        return int(stat[1][19]) if stat else None
    except (ValueError, IndexError):
        return None


def claude_pid() -> int | None:
    """The nearest ancestor named `claude`; the hook's own parent is a shell."""
    found = process(os.getpid())
    while found:
        pid = found[1]
        found = process(pid)
        if found and found[0] == "claude":
            return pid
    return None


def caller_id() -> str | None:
    """The session id of whoever runs this command, or None when it cannot be told for sure."""
    own = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
    if not own:
        return None
    pane_id = os.environ.get("HERDR_PANE_ID")
    try:
        found = herdr_api.agent(pane_id) if pane_id else None
    except herdr_api.HerdrError:
        found = None
    shown = herdr_api.session_id(found) if found else None
    # a `claude` started from a pane inherits the pane, not the session shown there
    return None if shown and shown != own else own


def _same_herdr(assistant: dict | None) -> bool:
    return bool(assistant) and os.environ.get("HERDR_ENV") == "1" \
        and assistant.get("socket") == herdr_api.socket_path()


def _own(assistant: dict, claude: int | None) -> bool:
    """Whether `claude` is the process the assistant registered."""
    return bool(claude) and claude == assistant.get("claude_pid") \
        and started(claude) == assistant.get("claude_start")


def _running(assistant: dict) -> bool:
    """Whether the process the assistant registered is still there."""
    pid = assistant.get("claude_pid")
    return bool(pid) and process(pid) is not None and started(pid) == assistant.get("claude_start")


def _assigned(reg: dict, session_id: str, pane_id: str | None) -> str | None:
    """The open assignment this session, or whatever runs in this pane, works on."""
    return next((aid for aid, a in reg["assignments"].items() if a["state"] != "closed"
                 and (a["session_id"] == session_id or pane_id and a["pane_id"] == pane_id)), None)


def require() -> None:
    assistant = store.load()["assistant"]
    if not (_same_herdr(assistant) and caller_id() == assistant["session_id"]
            and (not assistant.get("claude_pid") or _own(assistant, claude_pid()))):
        raise Refused("this session is not the assistant")


def _serving(path: str) -> bool:
    """False only when no server can be behind this socket."""
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(2)
        try:
            probe.connect(path)
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        except OSError:
            pass  # cannot be told
    return True


def _alive(assistant: dict) -> bool:
    """Whether the herdr the assistant registered under still shows its session."""
    registered = assistant.get("socket")
    mine = os.environ.get("HERDR_SOCKET_PATH")
    elsewhere = registered != herdr_api.socket_path()
    if elsewhere and not _serving(registered):
        return False
    try:
        if elsewhere:
            os.environ["HERDR_SOCKET_PATH"] = registered
        return herdr_api.resolve(assistant, herdr_api.agents()) is not None
    except herdr_api.HerdrError as error:
        raise Refused(f"herdr did not answer ({error}), so it cannot be told whether "
                      "the assistant is gone") from None
    finally:
        if mine is None:
            os.environ.pop("HERDR_SOCKET_PATH", None)
        else:
            os.environ["HERDR_SOCKET_PATH"] = mine


def take() -> str | None:
    """Makes the calling session the assistant, unless another one may still be.

    Returns the session id the role passed from, when that was another one.
    """
    if os.environ.get("HERDR_ENV") != "1":
        raise Refused("the assistant runs only in a herdr pane")
    session_id = caller_id()
    if not session_id:
        raise Refused("herdr and Claude show no single session id for this session, "
                      "so it cannot be the assistant")
    claude, pane_id = claude_pid(), os.environ.get("HERDR_PANE_ID")
    reg = store.load()
    previous = reg["assistant"]
    own = bool(previous) and _own(previous, claude)
    same = bool(previous) and previous["session_id"] == session_id
    if previous and (not own and _running(previous) or not same and _alive(previous)):
        raise Refused(f"another session is the assistant (pane {previous.get('pane_id')}); "
                      "this one is read-only: use only `table`, `show` and `machine`")
    aid = None if own and same else _assigned(reg, session_id, pane_id)
    if aid:
        raise Refused(f"this session or its pane works on {aid}, so it cannot be the "
                      "assistant; start the assistant in a tab of its own")

    def holder(assistant: dict | None) -> tuple:
        return (assistant or {}).get("session_id"), (assistant or {}).get("claude_pid")

    def register(reg: dict) -> None:
        current = reg["assistant"]
        if holder(current) != holder(previous):
            raise Refused("another session has just become the assistant")
        reg["assistant"] = {
            "session_id": session_id, "socket": herdr_api.socket_path(), "pane_id": pane_id,
            "claude_pid": claude, "claude_start": claude and started(claude),
            "started": current["started"] if same else store.now(),
        }

    store.update(register)
    return previous["session_id"] if previous and not same else None


def rebind_assistant(hook_input: dict) -> bool:
    """Whether the hook's session is the assistant, after following it to where it is now.

    Hook input alone moves nothing: anyone can write it. The registered session id
    counts from the registered process, or once that is gone; a new id only from
    that process after `/clear`. The register is written only when something changed.
    """
    session_id = hook_input.get("session_id")
    if not session_id or not _same_herdr(store.load()["assistant"]):
        return False
    claude, pane_id = claude_pid(), os.environ.get("HERDR_PANE_ID")

    def followed(reg: dict) -> dict | None:
        """The assistant's record as this hook leaves it; None for anyone else."""
        assistant = reg["assistant"]
        if not _same_herdr(assistant):
            return None
        same = assistant["session_id"] == session_id
        if _own(assistant, claude):
            # `/resume` brings another conversation into the same process
            if not (same or hook_input.get("source") == "clear"):
                return None
        elif not same or assistant.get("claude_pid") and (
                not claude or _running(assistant) or _assigned(reg, session_id, pane_id)):
            return None
        return {**assistant, "session_id": session_id, "claude_pid": claude,
                "claude_start": claude and started(claude),
                "pane_id": pane_id or assistant.get("pane_id")}

    reg = store.load()
    found = followed(reg)
    if found is None:
        return False
    if found != reg["assistant"]:
        def follow(reg: dict) -> bool:
            found = followed(reg)
            if found:
                reg["assistant"] = found
            return bool(found)

        try:
            return store.update(follow)
        except OSError:
            pass  # still the assistant's: its waiter has to start, and it reports the disk
    return True


def offer() -> str:
    """One line for another session in the assistant's pane, or ""."""
    assistant = store.load()["assistant"]
    if _same_herdr(assistant) and os.environ.get("HERDR_PANE_ID") == assistant.get("pane_id"):
        return ("asystent: the assistant ran in this pane and this session is not it. Only if "
                "the owner asks for it: /asystent:start makes this session the assistant.")
    return ""


def launcher() -> Path:
    """The one command path that outlives plugin updates; workers report through it."""
    return store.state_dir().absolute() / "bin" / "asystent"


def write_launcher() -> Path:
    path = launcher()
    store.private_dir(path.parent)
    state = shlex.quote(str(path.parent.parent))
    partial = path.with_name(f".asystent-{os.getpid()}")
    partial.write_text(
        f'#!/bin/sh\nASYSTENT_HOME={state} exec python3 {shlex.quote(str(SCRIPT))} "$@"\n',
        encoding="utf-8")
    partial.chmod(0o700)
    os.replace(partial, path)
    return path
