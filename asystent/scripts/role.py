"""Which session is the assistant, and how it stays so.

The role belongs to a Claude session id under one herdr socket; a pane id and a
process id are only where it was last seen. The hooks decide here, so it stays
cheap to import.
"""
from __future__ import annotations

import os
import shlex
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
    pane_id = os.environ.get("HERDR_PANE_ID")
    try:
        found = herdr_api.agent(pane_id) if pane_id else None
    except herdr_api.HerdrError:
        found = None
    shown = herdr_api.session_id(found) if found else None
    # a `claude` started from a pane inherits the pane, not the session shown there
    return None if own and shown and own != shown else own or shown


def _same_herdr(assistant: dict | None) -> bool:
    return bool(assistant) and os.environ.get("HERDR_ENV") == "1" \
        and assistant.get("socket") == herdr_api.socket_path()


def require() -> None:
    assistant = store.load()["assistant"]
    if not (_same_herdr(assistant) and caller_id() == assistant["session_id"]):
        raise Refused("this session is not the assistant")


def _alive(assistant: dict) -> bool:
    """Whether the herdr the assistant registered under still shows its session."""
    socket = assistant.get("socket")
    if socket == herdr_api.socket_path():
        return herdr_api.resolve(assistant, herdr_api.agents()) is not None
    mine = os.environ.get("HERDR_SOCKET_PATH")
    os.environ["HERDR_SOCKET_PATH"] = socket
    try:
        return herdr_api.resolve(assistant, herdr_api.agents()) is not None
    except herdr_api.HerdrError:
        return False  # that server is gone, and its sessions with it
    finally:
        if mine is None:
            del os.environ["HERDR_SOCKET_PATH"]
        else:
            os.environ["HERDR_SOCKET_PATH"] = mine


def take() -> None:
    """Makes the calling session the assistant, unless another one is alive."""
    if os.environ.get("HERDR_ENV") != "1":
        raise Refused("the assistant runs only in a herdr pane")
    session_id = caller_id()
    if not session_id:
        raise Refused("herdr and Claude show no single session id for this session, "
                      "so it cannot be the assistant")
    previous = store.load()["assistant"]
    holder = previous and previous["session_id"]
    if holder and holder != session_id and _alive(previous):
        raise Refused(f"another session is the assistant (pane {previous.get('pane_id')}); "
                      "this one is read-only: use only `table`, `show` and `machine`")
    claude = claude_pid()

    def register(reg: dict) -> None:
        current = reg["assistant"]
        if current and current["session_id"] not in (session_id, holder):
            raise Refused("another session has just become the assistant")
        kept = current and current["session_id"] == session_id
        reg["assistant"] = {
            "session_id": session_id, "socket": herdr_api.socket_path(),
            "pane_id": os.environ.get("HERDR_PANE_ID"),
            "claude_pid": claude, "claude_start": claude and started(claude),
            "started": current["started"] if kept else store.now(),
        }

    store.update(register)


def rebind_assistant(hook_input: dict) -> bool:
    """Whether the hook's session is the assistant, after following it to where it is now.

    The registered session is the assistant in any pane. A new session id is it too
    when it comes from the registered, still running `claude` process: after
    `/clear`. Anyone else only reads the register.
    """
    session_id = hook_input.get("session_id")
    if not session_id or not _same_herdr(store.load()["assistant"]):
        return False
    claude = claude_pid()
    start = claude and started(claude)

    def holds(assistant: dict | None) -> bool:
        return _same_herdr(assistant) and (
            assistant["session_id"] == session_id
            or bool(claude) and claude == assistant.get("claude_pid")
            and start == assistant.get("claude_start"))

    if not holds(store.load()["assistant"]):
        return False

    def follow(reg: dict) -> bool:
        assistant = reg["assistant"]
        if not holds(assistant):
            return False
        assistant.update(
            session_id=session_id, claude_pid=claude, claude_start=start,
            pane_id=os.environ.get("HERDR_PANE_ID") or assistant.get("pane_id"))
        return True

    return store.update(follow)


def offer() -> str:
    """One line for another session in the assistant's pane, or ""."""
    assistant = store.load()["assistant"]
    if _same_herdr(assistant) and os.environ.get("HERDR_PANE_ID") == assistant.get("pane_id"):
        return ("asystent: the assistant ran in this pane and this session is not it; "
                "run /asystent:start to make this session the assistant.")
    return ""


def launcher() -> Path:
    """The one command path that outlives plugin updates; workers report through it."""
    return store.state_dir().absolute() / "bin" / "asystent"


def write_launcher() -> Path:
    path = launcher()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = shlex.quote(str(path.parent.parent))
    partial = path.with_name(f".asystent-{os.getpid()}")
    partial.write_text(
        f'#!/bin/sh\nASYSTENT_HOME={state} exec python3 {shlex.quote(str(SCRIPT))} "$@"\n',
        encoding="utf-8")
    partial.chmod(0o700)
    os.replace(partial, path)
    return path
